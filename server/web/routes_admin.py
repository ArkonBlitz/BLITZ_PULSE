from __future__ import annotations

import asyncio
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from server.config import persist_local_video_directory, persist_scalar
from server.detection.base import TrackInfo
from server.detection.apple_collection import read_apple_tracks
from server.logging_setup import get_logger
from server.matching.normalize import track_key
from server.matching import niconico
from server.matching.youtube_api import YoutubeApiError, is_playable
from server.matching.youtube_search import (
    SearchUnavailable,
    manual_query,
    manual_search,
    search_candidates,
)
from server.models import Candidate
from server.web.live_fx import router as fx_router

log = get_logger("web.admin")
router = APIRouter()
router.include_router(fx_router)

_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _browse_for_directory(
    initial_directory: str,
    title: str = "ローカル映像フォルダを選択",
    *,
    must_exist: bool = True,
) -> str | None:
    """Show the operating system's folder picker on the machine running BLITZ PULSE.

    The admin page is local-only, but a browser is not allowed to reveal an absolute
    folder path. Opening the picker in the local Python process keeps the normal
    Windows folder-selection workflow without weakening browser security.

    ``must_exist`` is False when choosing a data folder: it is normal to make one
    on the spot, and a picker that refuses to is just an obstacle.
    """
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        selected = filedialog.askdirectory(
            parent=root,
            title=title,
            initialdir=initial_directory,
            mustexist=must_exist,
        )
    finally:
        root.destroy()
    return selected or None


@router.get("/admin")
async def admin_page():
    return FileResponse(_STATIC_DIR / "admin.html")


@router.get("/api/state")
async def api_state(request: Request):
    ctx = request.app.state.ctx
    provider = getattr(ctx, "link_provider", None)
    if provider is not None:
        ctx.state.link_connected = provider.connected
        age = provider.last_packet_age_ms
        ctx.state.link_last_packet_ms = round(age, 0) if age is not None else None
    return ctx.state.snapshot()


@router.get("/api/config")
async def api_config(request: Request):
    ctx = request.app.state.ctx
    video = ctx.config.video
    return {
        "niconico_enabled": ctx.config.youtube.niconico_enabled,
        "auto_search_enabled": ctx.config.youtube.auto_search_enabled,
        "auto_search_available": ctx.config.youtube.enabled and ctx.youtube_client.available,
        "scaling_mode": video.scaling_mode,
        "background": video.background,
        "crossfade_ms": video.crossfade_ms,
        "dissolve_curve": video.dissolve_curve,
        "ghost_opacity": video.ghost_opacity,
        "ghost_max_seconds": video.ghost_max_seconds,
        "idle_fallback_seconds": video.idle_fallback_seconds,
        "youtube_overscan": video.youtube_overscan,
    }


class AutoSearchRequest(BaseModel):
    enabled: bool


@router.post("/api/youtube/auto")
async def set_auto_search(body: AutoSearchRequest, request: Request):
    ctx = request.app.state.ctx
    settings = ctx.config.youtube
    if body.enabled and not (settings.enabled and ctx.youtube_client.available):
        raise HTTPException(400, "自動検索にはYouTube連携と保存先の.envにAPIキーが必要です。")
    try:
        persisted = persist_scalar("youtube", "auto_search_enabled", body.enabled)
    except OSError:
        persisted = False
    settings.auto_search_enabled = body.enabled
    return {"enabled": body.enabled, "persisted": persisted}


@router.post("/api/niconico/auto")
async def set_nico_search(body: AutoSearchRequest, request: Request):
    settings = request.app.state.ctx.config.youtube
    try:
        persisted = persist_scalar("youtube", "niconico_enabled", body.enabled)
    except OSError:
        persisted = False
    settings.niconico_enabled = body.enabled
    return {"enabled": body.enabled, "persisted": persisted}


class CrossfadeRequest(BaseModel):
    ms: int


@router.post("/api/crossfade")
async def api_set_crossfade(body: CrossfadeRequest, request: Request):
    """Set the video crossfade/mix duration live. New deck switches carry this value in their
    switch message immediately; also persisted so it survives a restart.

    The ceiling is ten seconds because that is how long a blend takes. It used
    to be four, which is shorter than the mixes this is meant to cover — asked
    for 2026-09-02 as "曲のつなぎで映像切り替わる時に映像もミックスできるように".

    The dissolve begins at the MASTER change, and that needs no button: MASTER
    follows the channel fader. Measured over 72 blends in one day's log, it
    moved a median of 3.5 seconds after the incoming deck started playing —
    the moment the fader came up, at the front of the transition. So a dissolve
    set to the length of the blend overlaps it without the DJ doing anything.
    """
    ms = max(0, min(10000, body.ms))
    ctx = request.app.state.ctx
    ctx.config.video.crossfade_ms = ms
    persisted = persist_scalar("video", "crossfade_ms", ms)
    # Push to already-open output pages so a value tweak is felt without reloading.
    await ctx.state.broadcast({"type": "config", "crossfade_ms": ms})
    return {"ok": True, "crossfade_ms": ms, "persisted": persisted}


class SelectRequest(BaseModel):
    video_id: str
    playback_checked_id: str | None = None
    save_mapping: bool = False


@router.post("/api/select")
async def api_select(body: SelectRequest, request: Request):
    ctx = request.app.state.ctx
    state = ctx.state
    if state.current_track is None:
        raise HTTPException(400, "no track currently detected")

    track = state.current_track
    generation = ctx.deck_manager.stop_generation
    _check_video_id(ctx, body.video_id)
    await _validate_selection(ctx, body.video_id, body.playback_checked_id)
    if state.current_track is not track or generation != ctx.deck_manager.stop_generation:
        raise HTTPException(409, "再生曲が変わりました。選び直してください。")
    candidate = next((c for c in state.candidates if c.video_id == body.video_id), None)
    if candidate is None:
        candidate = Candidate(
            video_id=body.video_id, title=body.video_id, channel="", channel_id=None, score=0
        )

    source = await ctx.resolver.confirm_choice(track, candidate, body.save_mapping)
    if state.current_track is not track or generation != ctx.deck_manager.stop_generation:
        return {"ok": True, "applied": False}
    await ctx.apply_source(source, state.candidates, "Manual select")
    return {"ok": True}


@router.post("/api/research")
async def api_research(request: Request):
    ctx = request.app.state.ctx
    state = ctx.state
    if state.current_track is None:
        raise HTTPException(400, "no track currently detected")

    track = state.current_track
    generation = ctx.deck_manager.stop_generation
    try:
        source, candidates = await ctx.resolver.force_search(track)
    except SearchUnavailable as exc:
        if state.current_track is track and generation == ctx.deck_manager.stop_generation:
            state.last_youtube_error = str(exc)
            await state.broadcast_state()
        raise HTTPException(503, str(exc)) from exc
    if state.current_track is not track or generation != ctx.deck_manager.stop_generation:
        return {"ok": True, "applied": False}
    state.last_youtube_error = None
    await ctx.apply_source(source, candidates, "Manual re-search")
    return {"ok": True}


class FaderOrder(BaseModel):
    swapped: bool


@router.post("/api/flx4/order")
async def api_fader_order(request: Request, body: FaderOrder):
    state = request.app.state.ctx.state
    state.flx4_swapped = body.swapped
    await state.broadcast_state()
    return {"ok": True}


class ForceTrackRequest(BaseModel):
    artist: str
    title: str


@router.post("/api/decks/show/{deck}")
async def api_show_ready_deck(request: Request, deck: int, body: ForceTrackRequest):
    key = track_key(body.artist, body.title)
    if not await request.app.state.ctx.deck_manager.show_ready_deck(deck, key):
        raise HTTPException(409, "曲が変わったか映像の準備ができていません。")
    return {"ok": True}


@router.post("/api/force_track")
async def api_force_track(body: ForceTrackRequest, request: Request):
    """The admin 'crossfader' control: rekordbox's History doesn't record which physical deck
    a track played on (see detection/rekordbox_history.py), so with 2 decks the automatic "most
    recently started" pick can land on the wrong side. This lets the DJ manually pin whichever
    of the last 2 detected tracks is actually audible right now."""
    ctx = request.app.state.ctx
    track = TrackInfo(artist=body.artist, title=body.title, source="manual")
    ctx.detection_manager.force_confirm(track)
    await ctx.on_track_change(track)
    return {"ok": True}


@router.post("/api/fallback")
async def api_fallback(request: Request):
    ctx = request.app.state.ctx
    source = ctx.resolver.fallback_source()
    await ctx.apply_source(source, ctx.state.candidates, "Manual fallback")
    return {"ok": True}


@router.post("/api/stop")
async def api_stop(request: Request):
    ctx = request.app.state.ctx
    ctx.deck_manager.stop_output()
    await ctx.state.broadcast({"type": "stop"})
    await ctx.state.broadcast_state()
    return {"ok": True}


@router.post("/api/enable")
async def api_enable(request: Request):
    await request.app.state.ctx.state.broadcast({"type": "enable"})
    return {"ok": True}


@router.post("/api/decks/swap")
async def api_swap_decks(request: Request):
    """Ask the bridge to turn Deck 1 and Deck 2 around.

    The bridge owns the deck numbering, so this forwards rather than deciding.
    It then pushes the swap back over the event stream, which is what updates
    this page — no reload, and no restart.
    """
    bridge = request.app.state.ctx.config.bridge
    url = f"http://{bridge.host}:{bridge.port}/api/decks/swap"

    def call() -> dict:
        payload = urllib.request.Request(url, data=b"", method="POST")
        with urllib.request.urlopen(payload, timeout=3.0) as response:
            return json.load(response)

    try:
        result = await asyncio.to_thread(call)
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as error:
        raise HTTPException(503, f"Rekordbox Bridgeに接続できません: {error}") from error
    return result


@router.post("/api/decks/calibrate/{deck}")
async def api_calibrate_deck(request: Request, deck: int, expected: int | None = None):
    """Forward explicit current-MASTER deck numbering to the bridge."""
    bridge = request.app.state.ctx.config.bridge
    url = f"http://{bridge.host}:{bridge.port}/api/decks/calibrate/{deck}"
    if expected is not None:
        url += f"?expected={expected}"

    def call() -> dict:
        payload = urllib.request.Request(url, data=b"", method="POST")
        with urllib.request.urlopen(payload, timeout=3.0) as response:
            return json.load(response)

    try:
        return await asyncio.to_thread(call)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(detail).get("detail", detail)
        except ValueError:
            pass
        raise HTTPException(error.code, detail) from error
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as error:
        raise HTTPException(503, f"Rekordbox Bridgeに接続できません: {error}") from error


@router.post("/api/decks/place_waiting/{deck}")
async def api_place_waiting_track(request: Request, deck: int):
    """Forward "the waiting track is on this deck" to the Bridge state owner."""
    return await _place_track(request, deck)


class PlaceTrackRequest(BaseModel):
    key: str
    collection: bool = False


@router.post("/api/decks/place_named/{deck}")
async def api_place_named(request: Request, deck: int, body: PlaceTrackRequest):
    tracks = (await apple_music_collection(request) if body.collection
              else request.app.state.ctx.state.unassigned_tracks)
    track = next((t for t in tracks if t["key"] == body.key), None)
    if not track:
        raise HTTPException(409, "候補が変わりました。曲を選び直してください。")
    return await _place_track(request, deck, track)


async def _place_track(request, deck, track=None):
    bridge = request.app.state.ctx.config.bridge
    action = "place_named" if track else "place_waiting"
    url = f"http://{bridge.host}:{bridge.port}/api/decks/{action}/{deck}"
    data = json.dumps({"artist": track["artist"], "title": track["title"]}).encode() if track else b""

    def call() -> dict:
        payload = urllib.request.Request(url, data=data, method="POST",
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(payload, timeout=3.0) as response:
            return json.load(response)

    try:
        return await asyncio.to_thread(call)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(detail).get("detail", detail)
        except ValueError:
            message = detail
        raise HTTPException(error.code, message) from error
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as error:
        raise HTTPException(503, f"Rekordbox Bridgeに接続できません: {error}") from error


@router.post("/api/decks/clear/{deck}")
async def api_clear_deck(request: Request, deck: int):
    """Forward an explicit stale-title clear to the Bridge state owner."""
    bridge = request.app.state.ctx.config.bridge
    url = f"http://{bridge.host}:{bridge.port}/api/decks/clear/{deck}"

    def call() -> dict:
        payload = urllib.request.Request(url, data=b"", method="POST")
        with urllib.request.urlopen(payload, timeout=3.0) as response:
            return json.load(response)

    try:
        return await asyncio.to_thread(call)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(detail).get("detail", detail)
        except ValueError:
            message = detail
        raise HTTPException(error.code, message) from error
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as error:
        raise HTTPException(503, f"Rekordbox Bridgeに接続できません: {error}") from error


@router.get("/api/local_videos")
async def api_local_videos(request: Request):
    ctx = request.app.state.ctx
    directory = ctx.config.resolve_path(ctx.config.local_video.directory)
    if not directory.exists():
        return []
    ctx.local_index.refresh_if_due(0)
    return [
        p.relative_to(directory).as_posix()
        for p in sorted(ctx.local_index.paths())
    ]


@router.get("/api/local_dir")
async def api_local_dir(request: Request):
    ctx = request.app.state.ctx
    return {
        "directory": ctx.config.local_video.directory,
        "resolved": str(ctx.config.resolve_path(ctx.config.local_video.directory)),
    }


class LocalDirRequest(BaseModel):
    directory: str


def _set_local_directory(ctx, raw: str) -> dict:
    raw = raw.strip().strip('"')
    if not raw:
        raise HTTPException(400, "フォルダパスを入力してください")
    resolved = ctx.config.resolve_path(raw)
    if not resolved.is_dir():
        raise HTTPException(404, f"フォルダが見つかりません: {resolved}")
    ctx.config.local_video.directory = raw
    ctx.local_index.refresh()
    persisted = persist_local_video_directory(raw)
    if not persisted:
        log.warning("could not persist local_video.directory to config.yaml (in-memory only)")
    return {"ok": True, "resolved": str(resolved), "persisted": persisted}


@router.post("/api/local_dir")
async def api_set_local_dir(body: LocalDirRequest, request: Request):
    ctx = request.app.state.ctx
    return _set_local_directory(ctx, body.directory)


@router.post("/api/local_dir/browse")
async def api_browse_local_dir(request: Request):
    """Open a native folder picker on the local BLITZ PULSE machine."""
    ctx = request.app.state.ctx
    initial = str(ctx.config.resolve_path(ctx.config.local_video.directory))
    try:
        selected = await asyncio.to_thread(_browse_for_directory, initial)
    except Exception as exc:
        log.exception("could not open local video folder picker")
        raise HTTPException(503, f"フォルダ選択画面を開けませんでした: {exc}") from exc
    if selected is None:
        return {"ok": False, "cancelled": True}
    return _set_local_directory(ctx, selected)


@router.post("/api/local_rescan")
async def api_local_rescan(request: Request):
    request.app.state.ctx.local_index.refresh()
    return {"ok": True}


@router.get("/api/data_root")
async def api_data_root(request: Request):
    """Where the DJ's own files live, and whether this build can move them.

    Only the portable build offers moving it. A source checkout keeps its data
    in the repository, which is what a developer expects and what the tests
    assume — but every build reports the paths, because "where do I put the
    fallback video" has no answer anywhere else in the UI.
    """
    from server import config as config_module
    from server import paths

    ctx = request.app.state.ctx
    fallback = ctx.config.resolve_path(ctx.config.fallback.video)
    frozen = getattr(sys, "frozen", False)
    return {
        "path": str(config_module.REPO_ROOT),
        "install_root": str(config_module.INSTALL_ROOT),
        "changeable": bool(frozen),
        "fallback_video": str(fallback),
        "fallback_exists": fallback.is_file(),
        "videos_dir": str(ctx.config.resolve_path(ctx.config.local_video.directory)),
        "note": (
            "新しい版へ更新しても、このフォルダの内容は引き継がれます。"
            if paths.read_pointer() is not None
            else "現在はプログラムと同じフォルダに保存しています。"
        ),
    }


@router.post("/api/data_root/browse")
async def api_data_root_browse():
    """Choose a new data folder, copy the current one into it, and remember it.

    The running process keeps using the folder it started with — every path was
    resolved at import — so this deliberately does not try to switch live. It
    prepares the destination and reports that a restart is what applies it.
    Copying rather than moving means an interrupted change leaves the working
    folder untouched.
    """
    from server import config as config_module
    from server import paths

    if not getattr(sys, "frozen", False):
        raise HTTPException(400, "この版ではデータ保存先を変更できません")
    current = config_module.REPO_ROOT
    try:
        selected = await asyncio.to_thread(
            _browse_for_directory,
            str(current),
            "BLITZ PULSE のデータ保存先フォルダを選択",
            must_exist=False,
        )
    except Exception as exc:
        log.exception("could not open the data folder picker")
        raise HTTPException(503, f"フォルダ選択画面を開けませんでした: {exc}") from exc
    if selected is None:
        return {"ok": False, "cancelled": True}
    destination = Path(selected)
    try:
        copied = await asyncio.to_thread(
            paths.prepare_data_root, destination, migrate_from=current
        )
    except OSError as exc:
        raise HTTPException(400, f"フォルダを準備できませんでした: {exc}") from exc
    log.info("data folder changed to %s (%d file(s) copied)", destination, len(copied))
    return {
        "ok": True,
        "path": str(destination),
        "copied": len(copied),
        "restart_required": True,
    }


class SelectLocalRequest(BaseModel):
    path: str
    save_mapping: bool = False


@router.post("/api/select_local")
async def api_select_local(body: SelectLocalRequest, request: Request):
    ctx = request.app.state.ctx
    state = ctx.state
    if state.current_track is None:
        raise HTTPException(400, "no track currently detected")

    directory = ctx.config.resolve_path(ctx.config.local_video.directory)
    full_path = (directory / body.path).resolve()
    if directory not in full_path.parents or not full_path.exists():
        raise HTTPException(404, "local file not found")

    track = state.current_track
    generation = ctx.deck_manager.stop_generation
    await ctx.cache.upsert_local(track.artist, track.title, str(full_path))
    if body.save_mapping:
        ctx.mapping.set(
            track.artist, track.title,
            {"type": "local", "path": body.path},
        )
    if state.current_track is not track or generation != ctx.deck_manager.stop_generation:
        return {"ok": True, "applied": False}
    source = ctx.resolver.local_source(full_path)
    await ctx.apply_source(source, state.candidates, "Manual local select")
    return {"ok": True}


_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _extract_video_id(value: str) -> str | None:
    """Accepts a bare 11-char video id or any common YouTube URL form
    (watch?v=, youtu.be/, shorts/, embed/, live/)."""
    value = value.strip()
    if nico := niconico.extract(value):
        return nico
    if _YT_ID_RE.match(value):
        return value
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    candidate = ""
    if host == "youtu.be":
        candidate = parsed.path.lstrip("/").split("/")[0]
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        if parsed.path == "/watch":
            candidate = parse_qs(parsed.query).get("v", [""])[0]
        else:
            parts = parsed.path.strip("/").split("/")
            if len(parts) == 2 and parts[0] in ("shorts", "embed", "live"):
                candidate = parts[1]
    return candidate if _YT_ID_RE.match(candidate) else None


@router.get("/api/collection/apple-music")
async def apple_music_collection(request: Request):
    try:
        tracks = await asyncio.to_thread(read_apple_tracks)
    except Exception as exc:
        log.warning("Apple Music collection unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "rekordboxのコレクションを読み込めません。DBの設定を確認してください。") from None
    mapping = request.app.state.ctx.mapping
    return [dict(t, key=track_key(t["artist"], t["title"]),
                 mapped=bool(mapping.get(t["artist"], t["title"]))) for t in tracks]


@router.get("/api/mappings")
async def api_mappings(request: Request):
    ctx = request.app.state.ctx
    return [
        {
            "key": key,
            "type": entry.get("type"),
            "path": entry.get("path"),
            "video_id": entry.get("video_id"),
            "artist": entry.get("artist"),
            "title": entry.get("title"),
        }
        for key, entry in sorted(ctx.mapping.items().items())
    ]


class MappingSearchRequest(BaseModel):
    provider: str = "youtube"
    artist: str = ""
    title: str = ""
    # Free text, for when the artist and title alone do not find it — "化物語 ED
    # ノンクレジット" reaches the video that "supercell 君の知らない物語" buries.
    query: str = ""


@router.post("/api/mapping/search")
async def api_mapping_search(body: MappingSearchRequest, request: Request):
    """Search selected catalogs without altering playback or cache."""
    ctx = request.app.state.ctx
    artist, title = body.artist.strip(), body.title.strip()
    query = body.query.strip() or manual_query(artist, title)
    if not query:
        raise HTTPException(400, "検索語かArtist/Titleを入力してください")
    if body.provider not in ("youtube", "niconico", "both"):
        raise HTTPException(400, "検索先が不明です")
    cfg = ctx.config.youtube
    yt = nico = None
    if body.provider != "niconico" and cfg.enabled:
        if cfg.search_backend != "api" and not (cfg.auto_search_enabled and ctx.youtube_client.available):
            yt = asyncio.to_thread(manual_search, ctx.config, query, ctx.blacklist, limit=20)
        elif ctx.youtube_client.available:
            yt = asyncio.to_thread(search_candidates, ctx.config, artist, title, ctx.blacklist,
                                   ctx.youtube_client, query=query)
    if body.provider != "youtube":
        nico = asyncio.to_thread(niconico.search, artist, title, ctx.blacklist, ctx.youtube_client, query)
    if not yt and not nico:
        raise HTTPException(400, "YouTube連携とAPIキーの設定を確認してください")
    try:
        candidates = await niconico.combined(yt, nico)
    except SearchUnavailable as exc:
        ctx.state.last_youtube_error = str(exc)
        await ctx.state.broadcast_state()
        raise HTTPException(503, str(exc)) from exc
    ctx.state.last_youtube_error = None
    await ctx.state.broadcast_state()
    # A JSON array, as this endpoint has always returned. The admin page is
    # normally left open on a second monitor across restarts, so a reply the
    # already-loaded script cannot read is not a cosmetic problem: wrapping the
    # list in an object made a stale page report "no candidates found" for a
    # search that had in fact returned ten (observed 2026-09-02). New fields go
    # on the items, where an older script simply ignores them.
    return [
        {
            "video_id": c.video_id,
            "title": c.title,
            "channel": c.channel,
            "score": round(c.score, 1),
            "embeddable": False if ctx.youtube_client.output_rejected(c.video_id) else c.embeddable,
            "thumbnail": c.thumbnail,
            "duration": c.duration,
            "views": c.views,
            "live": c.live,
        }
        for c in candidates
    ]


def _check_video_id(ctx, video_id: str) -> None:
    if not _YT_ID_RE.fullmatch(video_id) and niconico.extract(video_id) != video_id:
        raise HTTPException(400, "YouTube・ニコニコのURLまたは動画IDを認識できません")
    if ctx.youtube_client.output_rejected(video_id):
        raise HTTPException(422, "この動画は直近のOutputで再生できませんでした。別の動画を選んでください。")


class PreviewRequest(BaseModel):
    video: str


@router.post("/api/mapping/preview")
async def api_mapping_preview(body: PreviewRequest, request: Request):
    video_id = _extract_video_id(body.video) or ""
    _check_video_id(request.app.state.ctx, video_id)
    return {"video_id": video_id}


async def _validate_selection(ctx, video_id: str, checked_id: str | None) -> None:
    """Browser playback is checked in the admin player. Older API callers
    without a player still have to pass a server-side metadata check."""
    if checked_id is not None and checked_id != video_id:
        raise HTTPException(409, "確認した動画と登録対象が異なります。確認し直してください。")
    if video_id.startswith("nico:"):
        _check_video_id(ctx, video_id)
        if checked_id != video_id:
            raise HTTPException(409, "ニコニコのテスト再生を完了してください。")
        return
    client = ctx.youtube_client
    if client.available:
        try:
            records = await asyncio.to_thread(client.verify, [video_id])
        except YoutubeApiError as exc:
            if checked_id == video_id:
                _check_video_id(ctx, video_id)
                return
            raise HTTPException(503, "再生可否を確認できません。管理画面を更新して再試行してください。") from exc
        if not is_playable(records.get(video_id) or {}):
            raise HTTPException(422, "非公開・削除済み・埋め込み制限などで再生できません。")
    elif checked_id is None:
        raise HTTPException(409, "管理画面を更新し、再生確認後に登録してください。")
    _check_video_id(ctx, video_id)


class AddMappingRequest(BaseModel):
    playback_checked_id: str | None = None
    artist: str
    title: str
    type: str  # "local" | "youtube" | "niconico"
    path: str | None = None  # local: videos/ からの相対パス
    video: str | None = None  # youtube: URLまたは動画ID


@router.post("/api/mapping")
async def api_add_mapping(body: AddMappingRequest, request: Request):
    ctx = request.app.state.ctx
    generation = ctx.deck_manager.stop_generation
    artist, title = body.artist.strip(), body.title.strip()
    if not artist and not title:
        raise HTTPException(400, "ArtistかTitleを入力してください")

    if body.type == "local":
        if not body.path:
            raise HTTPException(400, "ローカル動画を選択してください")
        directory = ctx.config.resolve_path(ctx.config.local_video.directory)
        full_path = (directory / body.path).resolve()
        if directory not in full_path.parents or not full_path.exists():
            raise HTTPException(404, "ローカル動画が見つかりません")
        entry = {"type": "local", "path": body.path, "artist": artist, "title": title}
    elif body.type in ("youtube", "niconico"):
        video_id = _extract_video_id(body.video or "")
        if not video_id:
            raise HTTPException(400, "YouTube・ニコニコのURLまたは動画IDを認識できません")
        _check_video_id(ctx, video_id)
        await _validate_selection(ctx, video_id, body.playback_checked_id)
        entry = {"type": "niconico" if video_id.startswith("nico:") else "youtube", "video_id": video_id, "artist": artist, "title": title}
    else:
        raise HTTPException(400, "type は local / youtube / niconico を指定してください")

    ctx.mapping.set(artist, title, entry)
    key = track_key(artist, title)
    if generation != ctx.deck_manager.stop_generation:
        return {"ok": True, "key": key, "reresolved": False, "applied": False}
    # すでにデッキにロード済みの曲なら、その場でプリロードし直して反映する
    reresolved, switching = await ctx.deck_manager.reresolve_key(key, registered=True)
    applied = generation == ctx.deck_manager.stop_generation and (
        switching or await _show_now_if_current(ctx, key))
    return {"ok": True, "key": key, "reresolved": reresolved, "applied": applied}


async def _show_now_if_current(ctx, key: str) -> bool:
    """Put a just-registered video on screen when it is the song playing now.

    The deck path only switches for the MASTER deck, and identity often comes
    from History instead, so the song on screen frequently belongs to no MASTER
    deck at all. Registering a mapping for it then changed nothing visible, and
    where the picture had been the fallback that reads as a black screen that
    only a browser-source reload repairs (reported 2026-09-02).

    Resolution goes through the normal chain, which now hits the mapping first,
    so this costs no search.
    """
    current = ctx.state.current_track
    if current is None or track_key(current.artist, current.title) != key:
        return False
    generation = ctx.deck_manager.stop_generation
    source, candidates = await ctx.resolver.resolve(current)
    if ctx.state.current_track is not current or generation != ctx.deck_manager.stop_generation:
        return False
    await ctx.apply_source(source, candidates, "Manual mapping")
    return True


class DeleteMappingRequest(BaseModel):
    key: str


@router.post("/api/mapping/delete")
async def api_delete_mapping(body: DeleteMappingRequest, request: Request):
    ctx = request.app.state.ctx
    if not ctx.mapping.delete_key(body.key):
        raise HTTPException(404, "mapping not found")
    # Removing the mapping for the song on screen has to take effect there too,
    # for the same reason registering one does.
    generation = ctx.deck_manager.stop_generation
    _, switching = await ctx.deck_manager.reresolve_key(body.key)
    if not switching and generation == ctx.deck_manager.stop_generation:
        await _show_now_if_current(ctx, body.key)
    return {"ok": True}


class BlacklistRequest(BaseModel):
    video_id: str | None = None
    channel_id: str | None = None
    reason: str = ""


@router.post("/api/blacklist")
async def api_blacklist(body: BlacklistRequest, request: Request):
    ctx = request.app.state.ctx
    if body.video_id:
        ctx.blacklist.add_video(body.video_id, body.reason)
    if body.channel_id:
        ctx.blacklist.add_channel(body.channel_id, body.reason)
    ctx.state.candidates = [c for c in ctx.state.candidates if c.video_id != body.video_id]
    await ctx.state.broadcast_state()
    return {"ok": True}
