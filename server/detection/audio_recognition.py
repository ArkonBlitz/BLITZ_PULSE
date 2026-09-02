from __future__ import annotations

import asyncio
import tempfile
import wave
from pathlib import Path

import numpy as np

from server.config import AppConfig
from server.detection.base import TrackInfo
from server.logging_setup import get_logger

log = get_logger("detect.audio")

_SAMPLE_RATE = 44100


class AudioRecognitionDetector:
    """Audio fingerprint detector (Method E in ARCHITECTURE.md). Can run as the sole detector
    (`rekordbox.detection_method: audio`) or as a fallback for when the rekordbox History DB is
    unavailable (`detection_method: auto` + `recognition.enabled: true`).

    Records a short clip from a loopback/virtual audio device (via `soundcard`) and fingerprints
    it with shazamio. Set `recognition.loopback_device` to a (partial, case-insensitive) device
    name — e.g. "CABLE Output" for VB-Audio Virtual Cable — to target the exact device the DJ
    mix is routed through, rather than whatever happens to be the Windows default output.

    Recording is a blocking call (`soundcard`), so it always runs via `asyncio.to_thread` to
    avoid stalling the server's event loop (WebSocket/API) for the whole capture duration —
    this matters a lot once this detector is polled continuously as the primary method, not just
    as an occasional fallback.
    """

    def __init__(self, config: AppConfig):
        self._config = config
        self._last_track: TrackInfo | None = None
        self._warned_once = False

    def _find_speaker(self):
        import soundcard as sc

        name = self._config.recognition.loopback_device
        if name:
            for mic in sc.all_microphones(include_loopback=True):
                if name.lower() in mic.name.lower():
                    return mic
            log.warning(
                "recognition.loopback_device=%r not found among audio devices; "
                "falling back to the default speaker", name,
            )
        return sc.get_microphone(id=str(sc.default_speaker().name), include_loopback=True)

    def _capture_wav(self) -> Path:
        import soundcard as sc  # noqa: F401  (import ensures backend init before use)

        seconds = self._config.recognition.capture_seconds
        mic = self._find_speaker()
        frames = mic.record(samplerate=_SAMPLE_RATE, numframes=int(_SAMPLE_RATE * seconds))
        mono = frames.mean(axis=1) if frames.ndim > 1 else frames
        pcm16 = np.clip(mono * 32767, -32768, 32767).astype(np.int16)

        tmp = Path(tempfile.gettempdir()) / "blitzpulse_capture.wav"
        with wave.open(str(tmp), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(_SAMPLE_RATE)
            wav_file.writeframes(pcm16.tobytes())
        return tmp

    async def poll(self) -> TrackInfo | None:
        try:
            wav_path = await asyncio.to_thread(self._capture_wav)
        except Exception as exc:  # noqa: BLE001
            if not self._warned_once:
                log.warning("audio capture failed (%s)", exc)
                self._warned_once = True
            return None

        try:
            from shazamio import Shazam

            shazam = Shazam()
            result = await shazam.recognize(str(wav_path))
        except Exception as exc:  # noqa: BLE001
            if not self._warned_once:
                log.warning("shazam recognition failed (%s)", exc)
                self._warned_once = True
            return None

        track_data = result.get("track") if isinstance(result, dict) else None
        if not track_data:
            return None

        title = track_data.get("title")
        artist = track_data.get("subtitle")
        if not title or not artist:
            return None

        self._warned_once = False
        track = TrackInfo(artist=artist, title=title, source="audio_recognition")
        self._last_track = track
        return track
