"""Where BLITZ PULSE keeps the files the DJ grows.

Two roots, deliberately separate:

* **install root** — the folder the EXE (or the source tree) lives in. Replaced
  wholesale by an upgrade, so nothing the DJ owns may live here.
* **data root** — config.yaml, mapping.json, blacklist.json, the SQLite cache,
  logs, videos, assets and the now-playing output. Chosen once, on the first
  run of the portable build, and remembered outside both folders.

The pointer lives under ``%ProgramData%`` rather than ``%APPDATA%`` because the
portable build restarts itself elevated: on a standard user account the person
approving the UAC prompt can be a *different* administrator, whose ``%APPDATA%``
and Documents folder are not the ones the DJ sees. ProgramData is the same for
both.

Nothing here prompts. Resolution is pure lookup, so importing the configuration
never opens a window — which matters because the bridge child process imports it
too. ``portable_main`` is what asks, once, before anything else starts.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parent.parent

# Highest priority, and the only way tests (and anyone scripting a second
# instance) can move the data root without touching the machine's pointer.
DATA_ROOT_ENV = "BLITZ_PULSE_DATA_ROOT"

POINTER_DIRECTORY = "BLITZ PULSE"
POINTER_NAME = "data_root.json"

# Copied into a newly chosen data root, so a DJ who already had files beside the
# EXE keeps them. Only names that are the DJ's own; never code or bundled assets.
MIGRATED_FILES = ("config.yaml", ".env", "mapping.json", "blacklist.json")
MIGRATED_DIRECTORIES = ("data", "videos", "assets", "output", "logs")


def install_root() -> Path:
    """The folder that an upgrade replaces."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return SOURCE_ROOT


def pointer_path() -> Path:
    base = os.environ.get("ProgramData") or os.environ.get("ALLUSERSPROFILE")
    root = Path(base) if base else Path.home()
    return root / POINTER_DIRECTORY / POINTER_NAME


def read_pointer() -> Path | None:
    """The remembered data root, or None if there is nothing usable recorded.

    A recorded folder that no longer exists counts as nothing: the DJ moved or
    deleted it, and silently recreating it somewhere they are not looking is how
    a mapping goes missing twice.
    """
    try:
        payload = json.loads(pointer_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    value = payload.get("data_root") if isinstance(payload, dict) else None
    if not value:
        return None
    path = Path(str(value))
    return path if path.is_dir() else None


def write_pointer(path: Path) -> bool:
    target = pointer_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"data_root": str(path)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        # Not fatal: this run still uses the folder, it simply has to be chosen
        # again next time rather than the DJ being locked out of starting.
        return False
    return True


def default_data_root() -> Path:
    """Where the picker starts, and what is used if nobody ever chooses.

    Documents is where a DJ looks for their own files; falling back to the
    install root keeps the pre-existing portable behaviour when there is no
    profile to speak of.
    """
    profile = os.environ.get("USERPROFILE")
    if profile:
        documents = Path(profile) / "Documents"
        if documents.is_dir():
            return documents / "BLITZ PULSE"
    return install_root()


def resolve_data_root() -> Path:
    """The folder every user-owned path is resolved against."""
    override = os.environ.get(DATA_ROOT_ENV)
    if override:
        return Path(override).resolve()
    if getattr(sys, "frozen", False):
        remembered = read_pointer()
        if remembered is not None:
            return remembered.resolve()
    # Source checkouts keep working from the repository, and a frozen build that
    # has never been asked keeps its original beside-the-EXE behaviour.
    return install_root()


def ensure_data_folders(root: Path | None = None) -> None:
    """Make the folders the DJ puts files into, every start.

    A data root chosen before this existed has no ``assets`` folder, and that is
    where fallback.mp4 belongs — leaving nowhere obvious to put it and nothing
    to hint that the place exists.
    """
    base = root or resolve_data_root()
    for name in MIGRATED_DIRECTORIES:
        try:
            (base / name).mkdir(parents=True, exist_ok=True)
        except OSError:
            continue


def migrate_existing_data(source: Path, destination: Path) -> list[str]:
    """Move a DJ's existing files into a newly chosen data root.

    Copy, never move: if anything goes wrong the originals are still where they
    were. Nothing already present at the destination is overwritten — the
    destination is the newer truth, and a half-finished copy must never be able
    to undo it.
    """
    copied: list[str] = []
    if source.resolve() == destination.resolve():
        return copied
    for name in MIGRATED_FILES:
        origin = source / name
        target = destination / name
        if not origin.is_file() or target.exists():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, target)
        except OSError:
            continue
        copied.append(name)
    for name in MIGRATED_DIRECTORIES:
        origin = source / name
        if not origin.is_dir():
            continue
        for item in origin.rglob("*"):
            if not item.is_file() or item.name == ".gitkeep":
                continue
            target = destination / name / item.relative_to(origin)
            if target.exists():
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
            except OSError:
                continue
            copied.append(str(Path(name) / item.relative_to(origin)))
    return copied


def prepare_data_root(path: Path, *, migrate_from: Path | None = None) -> list[str]:
    """Create the folder, seed it from an older location, and remember it."""
    path.mkdir(parents=True, exist_ok=True)
    # Make every folder the DJ is expected to put files into, even the empty
    # ones. ``assets`` in particular is where fallback.mp4 goes, and with no
    # folder there was nowhere obvious to put it and nothing to suggest one —
    # so the fallback silently stayed a missing file, which on screen is a black
    # rectangle indistinguishable from a broken switch (reported 2026-09-02).
    for name in MIGRATED_DIRECTORIES:
        try:
            (path / name).mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
    copied = migrate_existing_data(migrate_from, path) if migrate_from else []
    write_pointer(path)
    return copied
