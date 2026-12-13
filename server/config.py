from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

from server.paths import SOURCE_ROOT, install_root, resolve_data_root

# A frozen portable build keeps code/assets under PyInstaller's resource root.
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", SOURCE_ROOT)).resolve()
# Where the DJ's own files live. Beside the EXE by default, or the folder chosen
# on the portable build's first run — see server/paths.py. Everything an upgrade
# replaces is under INSTALL_ROOT instead, so the two must not be conflated.
INSTALL_ROOT = install_root()
REPO_ROOT = resolve_data_root()
CONFIG_PATH = REPO_ROOT / "config.yaml"
# The template ships with the program, not with the DJ's data, so it is looked
# up where the program is. Falling back to REPO_ROOT keeps a hand-placed copy
# working for anyone who has one.
CONFIG_EXAMPLE_PATH = (
    INSTALL_ROOT / "config.example.yaml"
    if (INSTALL_ROOT / "config.example.yaml").exists()
    else REPO_ROOT / "config.example.yaml"
)

# Loads YOUTUBE_API_KEY (etc.) from .env in the data root, if present. Never overrides variables
# already set in the real environment (e.g. set by the user in Windows env vars).
load_dotenv(REPO_ROOT / ".env", override=False)


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    # Open the admin page and the bridge diagnostic page once the server is
    # actually listening. Set false for a machine that starts BLITZ PULSE
    # unattended, or where the browser is opened by hand anyway.
    open_browser: bool = True


@dataclass
class RekordboxConfig:
    detection_method: str = "auto"  # auto | history_db | audio
    db_path: str | None = None
    poll_interval_seconds: float = 3.0


@dataclass
class RecognitionConfig:
    enabled: bool = False
    interval_seconds: float = 8.0
    capture_seconds: float = 5.0
    loopback_device: str | None = None


@dataclass
class TrackDetectionConfig:
    confirmation_seconds: float = 2.0


@dataclass
class RealtimeConfig:
    # BLITZ PULSE consumes the standalone Bridge event stream.
    enabled: bool = True
    provider: str = "bridge"
    bridge_url: str = "ws://127.0.0.1:8766/events"


@dataclass
class BridgeConfig:
    """Standalone Rekordbox Bridge settings (video-independent service on port 8766)."""

    host: str = "127.0.0.1"
    port: int = 8766
    provider: str = "direct_memory"  # direct_memory | mock
    decks: int = 4
    metadata_settle_ms: int = 50
    play_position_epsilon_seconds: float = 0.003
    play_max_forward_step_seconds: float = 1.5
    play_start_samples: int = 2
    play_stop_seconds: float = 0.35
    history_fallback_enabled: bool = True
    # MASTERを押した瞬間に、そのデッキがまだ再生前でも映像を切り替えます
    # （ロード→MASTER→再生の使い方向け）。falseにすると再生開始まで待つので、
    # 前の曲が鳴っている間に次の映像が出ることはありません。
    switch_on_master_before_play: bool = True
    # Which transport block is Deck 1 is a labelling heuristic, not something
    # rekordbox tells us: the pair is numbered by address, lower first. If the
    # decks come out the wrong way round on your machine, set this to true.
    # It only swaps the labels — which deck the video follows is unaffected.
    swap_decks: bool = False
    # Retained only so older user config files keep loading; the clean-room provider ignores it.
    memory_fallback_enabled: bool = False
    expected_rekordbox_version: str | None = None


@dataclass
class YoutubeConfig:
    niconico_enabled: bool = False
    enabled: bool = True
    # Deliberately manual by default. Automatic ranking was not predictable
    # enough for live use; a DJ-confirmed mapping is more valuable than a
    # plausible but wrong video. Existing cache entries are still reused, and
    # the API remains available from the admin UI for unseen tracks.
    auto_search_enabled: bool = False
    # Name of the environment variable holding the API key (never the key itself).
    api_key_env: str = "YOUTUBE_API_KEY"
    # How a hand-typed search from the admin page is answered. "scrape" reads
    # the public results page: no key to create, no daily quota, no 429 in the
    # middle of a set, and the order is YouTube's own — which is the order the
    # person who just typed the song name is expecting. "api" keeps the old
    # Data API path for anyone who has a key and prefers the ranked shortlist.
    search_backend: str = "scrape"
    # Verify a few extra hits before displaying up to twenty candidates.
    manual_results: int = 20
    max_results_per_query: int = 25
    max_candidates: int = 20
    region_code: str = "JP"
    auto_accept_score_threshold: float = 6.0
    minimum_search_interval_seconds: float = 30.0
    verification_ttl_days: int = 30
    max_search_stages: int = 1


@dataclass
class LocalVideoConfig:
    directory: str = "./videos"
    extensions: list[str] = field(
        default_factory=lambda: [".mp4", ".mkv", ".mov", ".webm", ".m4v"]
    )
    fuzzy_match_threshold: int = 82


@dataclass
class VideoConfig:
    resolution_width: int = 1920
    resolution_height: int = 1080
    scaling_mode: str = "fit"  # fit | fill | crop (local/fallback <video> only)
    background: str = "blur"  # blur | black (local/fallback <video> only, see ARCHITECTURE 1.6)
    crossfade_ms: int = 250  # short by default — realtime deck switching favours low latency
    switch_mode: str = "immediate"  # immediate | next_beat | next_bar (only immediate implemented)
    loop_current: bool = True

    # How the incoming layer's opacity travels from 0 to 1. "soft" rises quickly
    # to about a third and then crawls, so the new video is faintly there from
    # the moment MASTER moves and takes over gradually — a dissolve rather than
    # a wipe. "linear" is the plain ramp this used to be.
    dissolve_curve: str = "soft"  # soft | linear

    # What is left of the outgoing video while its deck is still playing. The
    # music is mixed for as long as both decks run, so the picture is too; this
    # is how much of the old one stays in it. 0 disables the effect.
    ghost_opacity: float = 0.15

    # ...and how long that residue may last. Measured over 72 blends, the deck
    # being mixed out kept playing a median of 28 seconds past the MASTER change
    # — and a DJ who simply lets the outgoing track run out never stops it at
    # all, which without a cap would leave the ghost up for the rest of the set.
    ghost_max_seconds: float = 45.0

    # How long every deck has to be stopped before the screen goes back to the
    # fallback. A track that runs to its end leaves the video looping over
    # silence, which is the accident this prevents; a brief pause or a cue jump
    # is well inside the grace period and changes nothing. 0 disables it.
    #
    # Deliberately "no deck is playing" rather than "this track ended": nothing
    # readable gives a track's length, and if any deck is still running there is
    # still music. Pausing the player instead is not an option — a paused
    # YouTube embed draws its play button, which is the thing this must not do.
    idle_fallback_seconds: float = 1.0

    # How far to blow a YouTube embed up beyond its frame, as a percentage.
    #
    # YouTube's own overlays — the title and uploader across the top, the play
    # and pause affordances — cannot be turned off. There is no player parameter
    # for it: controls:0 removes the control bar, `modestbranding` was
    # deprecated in 2023, and the branding shown while a video is cued or paused
    # is required by YouTube's terms. What BLITZ PULSE can do is never show the
    # states that draw them (the switch waits for playback, and nothing here
    # ever pauses) and refuse pointer events so hovering cannot summon them.
    #
    # This is the last resort for what is left: enlarge the embed so its
    # overlays fall outside the visible frame. It crops the picture by the same
    # amount, which is why it is off unless asked for. 12 or so clears the title.
    youtube_overscan: float = 0.0  # percent, 0-25


@dataclass
class FallbackConfig:
    video: str = "./assets/fallback.mp4"
    directory: str | None = None  # optional: rotate multiple fallback videos
    mode: str = "single"  # single | random | sequential


@dataclass
class CacheConfig:
    db_path: str = "./data/cache.db"


@dataclass
class MappingConfig:
    path: str = "./mapping.json"


@dataclass
class BlacklistConfig:
    path: str = "./blacklist.json"


@dataclass
class NowPlayingFiles:
    artist: str = "Artist.txt"
    title: str = "Title.txt"
    combined: str = "ArtistTitle.txt"


@dataclass
class NowPlayingConfig:
    output_dir: str = "./output"
    files: NowPlayingFiles = field(default_factory=NowPlayingFiles)
    combined_format: str = "{artist} - {title}"


@dataclass
class LoggingConfig:
    dir: str = "./logs"
    level: str = "INFO"
    max_bytes: int = 2_000_000
    backup_count: int = 5


@dataclass
class AppConfig:
    server: ServerConfig = field(default_factory=ServerConfig)
    rekordbox: RekordboxConfig = field(default_factory=RekordboxConfig)
    recognition: RecognitionConfig = field(default_factory=RecognitionConfig)
    track_detection: TrackDetectionConfig = field(default_factory=TrackDetectionConfig)
    realtime: RealtimeConfig = field(default_factory=RealtimeConfig)
    bridge: BridgeConfig = field(default_factory=BridgeConfig)
    youtube: YoutubeConfig = field(default_factory=YoutubeConfig)
    local_video: LocalVideoConfig = field(default_factory=LocalVideoConfig)
    video: VideoConfig = field(default_factory=VideoConfig)
    fallback: FallbackConfig = field(default_factory=FallbackConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)
    mapping: MappingConfig = field(default_factory=MappingConfig)
    blacklist: BlacklistConfig = field(default_factory=BlacklistConfig)
    nowplaying: NowPlayingConfig = field(default_factory=NowPlayingConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)

    def resolve_path(self, relative: str) -> Path:
        p = Path(relative)
        return p if p.is_absolute() else (REPO_ROOT / p).resolve()

    def youtube_api_key(self) -> str | None:
        return os.environ.get(self.youtube.api_key_env) or None


def persist_local_video_directory(new_directory: str, path: Path | None = None) -> bool:
    """Rewrite only the `directory:` line inside the `local_video:` block of config.yaml so the
    admin-UI folder change survives a restart, without touching comments or formatting elsewhere.
    Returns False (config untouched) if the block or line can't be located."""
    target = path or CONFIG_PATH
    if not target.exists():
        return False
    lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
    in_block = False
    for i, line in enumerate(lines):
        stripped = line.rstrip("\r\n")
        if stripped and not stripped[0].isspace() and not stripped.startswith("#"):
            in_block = stripped.split(":", 1)[0].strip() == "local_video"
            continue
        if not in_block:
            continue
        m = re.match(r"^(\s+)directory:\s*[^#]*?(\s*#.*)?$", stripped)
        if m:
            # JSON string escaping is valid YAML double-quoted style, so Windows
            # backslash paths round-trip safely.
            value = json.dumps(new_directory, ensure_ascii=False)
            comment = m.group(2) or ""
            lines[i] = f"{m.group(1)}directory: {value}{comment}\n"
            target.write_text("".join(lines), encoding="utf-8")
            return True
    return False


def persist_scalar(block: str, key: str, value, path: Path | None = None) -> bool:
    """Rewrite a single `key: value` scalar line inside a named top-level block of config.yaml,
    preserving indentation, trailing comments, and everything else. Returns False if the block
    or key can't be located (caller keeps the in-memory change either way)."""
    target = path or CONFIG_PATH
    if not target.exists():
        return False
    lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
    in_block = False
    for i, line in enumerate(lines):
        stripped = line.rstrip("\r\n")
        if stripped and not stripped[0].isspace() and not stripped.startswith("#"):
            in_block = stripped.split(":", 1)[0].strip() == block
            continue
        if not in_block:
            continue
        m = re.match(rf"^(\s+){re.escape(key)}:\s*[^#]*?(\s*#.*)?$", stripped)
        if m:
            rendered = json.dumps(value, ensure_ascii=False) if isinstance(value, (str, bool)) else value
            comment = m.group(2) or ""
            lines[i] = f"{m.group(1)}{key}: {rendered}{comment}\n"
            target.write_text("".join(lines), encoding="utf-8")
            return True
    if block == "youtube" and key == "niconico_enabled":
        for i, line in enumerate(lines):
            if re.match(r"^youtube:\s*(#.*)?$", line):
                indent = next((re.match(r"^ +", s)[0] for s in lines[i+1:]
                               if re.match(r"^ +\w", s)), "  ")
                lines.insert(i+1, f"{indent}{key}: {json.dumps(value)}\n")
                target.write_text("".join(lines), encoding="utf-8")
                return True
    return False


def _build(cls, data: dict | None):
    data = data or {}
    kwargs = {}
    for f in cls.__dataclass_fields__.values():
        if f.name not in data:
            continue
        value = data[f.name]
        if f.name == "files" and cls is NowPlayingConfig:
            value = _build(NowPlayingFiles, value)
        kwargs[f.name] = value
    return cls(**kwargs)


def load_config(path: Path | None = None) -> AppConfig:
    target = path or CONFIG_PATH
    if not target.exists():
        if CONFIG_EXAMPLE_PATH.exists():
            shutil.copyfile(CONFIG_EXAMPLE_PATH, target)
        else:
            return AppConfig()

    with open(target, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    return AppConfig(
        server=_build(ServerConfig, raw.get("server")),
        rekordbox=_build(RekordboxConfig, raw.get("rekordbox")),
        recognition=_build(RecognitionConfig, raw.get("recognition")),
        track_detection=_build(TrackDetectionConfig, raw.get("track_detection")),
        realtime=_build(RealtimeConfig, raw.get("realtime")),
        bridge=_build(BridgeConfig, raw.get("bridge")),
        youtube=_build(YoutubeConfig, raw.get("youtube")),
        local_video=_build(LocalVideoConfig, raw.get("local_video")),
        video=_build(VideoConfig, raw.get("video")),
        fallback=_build(FallbackConfig, raw.get("fallback")),
        cache=_build(CacheConfig, raw.get("cache")),
        mapping=_build(MappingConfig, raw.get("mapping")),
        blacklist=_build(BlacklistConfig, raw.get("blacklist")),
        nowplaying=_build(NowPlayingConfig, raw.get("nowplaying")),
        logging=_build(LoggingConfig, raw.get("logging")),
    )
