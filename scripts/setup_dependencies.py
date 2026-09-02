"""Install BLITZ PULSE dependencies only when the environment needs it.

``setup.bat`` is intentionally safe to run more than once.  pip probes any
``rustc`` found on PATH while constructing its network user-agent; a damaged,
unrelated rustup installation can therefore show a Windows "Bad Image" dialog
even though BLITZ PULSE neither builds nor uses Rust.  We avoid invoking pip for
an already healthy environment and hide only rustup/cargo PATH entries when an
installation is genuinely required.
"""

from __future__ import annotations

import hashlib
import importlib
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements.txt"
MARKER = Path(sys.prefix) / ".blitz-requirements.sha256"
REQUIRED_IMPORTS = (
    "fastapi",
    "uvicorn",
    "pyrekordbox",
    "yaml",
    "aiosqlite",
    "rapidfuzz",
    "shazamio",
    "soundcard",
    "numpy",
    "websockets",
    "dotenv",
    "requests",
    "pydantic",
)


def supported_python(version: tuple[int, int], pointer_bits: int) -> bool:
    return (3, 11) <= version < (3, 14) and pointer_bits == 64


def requirements_digest(path: Path = REQUIREMENTS) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sanitized_path(value: str) -> str:
    """Remove only broken-Rust candidates; preserve every unrelated tool."""
    parts = value.split(os.pathsep)
    return os.pathsep.join(
        part
        for part in parts
        if ".cargo" not in part.lower() and ".rustup" not in part.lower()
    )


def environment_is_healthy() -> bool:
    try:
        for module in REQUIRED_IMPORTS:
            importlib.import_module(module)
    except Exception:  # noqa: BLE001 - any broken dependency requires repair
        return False
    return True


def main() -> int:
    import struct

    if not supported_python(sys.version_info[:2], 8 * struct.calcsize("P")):
        print("[ERROR] Python 3.11～3.13の64bit版が必要です。Python 3.14は未対応です。")
        return 2
    digest = requirements_digest()
    marker_digest = MARKER.read_text(encoding="ascii").strip() if MARKER.exists() else ""
    healthy = environment_is_healthy()

    if healthy and (not marker_digest or marker_digest == digest):
        MARKER.write_text(digest, encoding="ascii")
        print("[2/6] 依存パッケージは準備済みです。再インストールを省略します。")
        return 0

    print("[2/6] 依存パッケージをインストールしています...")
    env = os.environ.copy()
    env["PATH"] = sanitized_path(env.get("PATH", ""))
    commands = (
        [sys.executable, "-m", "pip", "install", "--upgrade", "pip"],
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--only-binary=:all:",
            "-r",
            str(REQUIREMENTS),
        ],
    )
    for command in commands:
        completed = subprocess.run(command, cwd=ROOT, env=env, check=False)
        if completed.returncode:
            print("[ERROR] 依存パッケージのインストールに失敗しました。")
            return completed.returncode

    if not environment_is_healthy():
        print("[ERROR] インストール後の動作確認に失敗しました。")
        return 1
    MARKER.write_text(digest, encoding="ascii")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
