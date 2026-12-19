"""Live session controls. Only direct children of the overlays folder are served."""
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/live-fx")
TYPES = {".webm": "video/webm", ".png": "image/png", ".gif": "image/gif"}


class LiveFX(BaseModel):
    visual: Literal["off", "random", "spectrum", "tunnel", "laser", "kaleido", "particles", "shader"] = "off"
    visual_mode: Literal["missing", "always", "overlay"] = "missing"
    visual_opacity: int = Field(default=55, ge=0, le=100)
    fx_target: Literal["both", "video", "generated"] = "both"
    effect: Literal["off", "zoom", "rgb", "glitch", "vhs"]
    strength: int = Field(ge=0, le=100)
    overlay: str = Field(max_length=255)
    opacity: int = Field(ge=0, le=100)
    sync: Literal["off", "deck", "manual"] = "off"
    bpm: float = Field(default=120, ge=40, le=300)
    interval: Literal[1, 2, 4, 8, 16, 32] = 4
    auto: bool = False
    anchor: int = Field(default=0, ge=0, le=9007199254740991)


def _folder(request: Request) -> Path:
    folder = request.app.state.ctx.config.resolve_path("overlays")
    folder.mkdir(exist_ok=True)
    return folder


def _allowed(path: Path) -> bool:
    return (path.suffix.lower() in TYPES and not path.name.startswith(".")
            and not path.is_symlink() and path.is_file() and path.resolve().parent == path.parent)


def _asset(request: Request, name: str) -> Path:
    if not name or any(c in name for c in "/\\:\x00") or Path(name).name != name:
        raise HTTPException(404)
    path = _folder(request) / name
    if not _allowed(path):
        raise HTTPException(404)
    return path


@router.get("/assets")
def assets(request: Request):
    folder = _folder(request)
    return {"folder": str(folder), "files": sorted(p.name for p in folder.iterdir() if _allowed(p))}


@router.get("/assets/{name}")
def asset(name: str, request: Request):
    path = _asset(request, name)
    return FileResponse(path, media_type=TYPES[path.suffix.lower()],
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})


@router.post("")
async def update(body: LiveFX, request: Request):
    if body.overlay:
        _asset(request, body.overlay)
    state = request.app.state.ctx.state
    state.live_fx = body.model_dump()
    settings = state.visual_settings()
    await state.broadcast({"type": "live_fx", "live_fx": settings})
    return settings
