"""Windows portable entry point for BLITZ PULSE."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys


BRIDGE_FLAG = "--bridge"
ELEVATED_FLAG = "--elevated"
NO_ELEVATE_FLAG = "--no-elevate"
SELF_TEST_FLAG = "--self-test"


def choose_data_root() -> None:
    """Ask once where the DJ's own files should live, then remember it.

    Everything the DJ grows — config.yaml, mapping.json, blacklist.json, the
    cache, logs, videos — used to sit beside the EXE, where an upgrade extracted
    over the folder could overwrite it. Keeping it somewhere of their choosing
    makes that structurally impossible rather than a rule the packagers have to
    remember.

    Asked here, before anything imports the configuration, because the answer
    decides what the configuration resolves against. The chosen path is exported
    so the bridge child process — which re-enters this same EXE — inherits it
    instead of looking it up again and possibly asking a second time.

    Never asked in the bridge child, during the self-test, or from a source
    checkout: a dialog nobody is waiting for would simply hang the run.
    """
    from server import paths

    if os.environ.get(paths.DATA_ROOT_ENV):
        return
    remembered = paths.read_pointer()
    if remembered is None:
        remembered = _ask_for_data_root()
    os.environ[paths.DATA_ROOT_ENV] = str(remembered)


def _ask_for_data_root():
    from server import paths

    install = paths.install_root()
    suggestion = paths.default_data_root()
    selected = None
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox

        window = tk.Tk()
        window.withdraw()
        window.attributes("-topmost", True)
        try:
            messagebox.showinfo(
                "BLITZ PULSE",
                "設定・マッピング・キャッシュ・映像を保存するフォルダを選んでください。\n"
                "ここで選んだフォルダは、次に新しい版へ更新しても引き継がれます。\n\n"
                f"キャンセルすると、これまでどおり {install} に保存します。",
                parent=window,
            )
            suggestion.parent.mkdir(parents=True, exist_ok=True)
            selected = filedialog.askdirectory(
                parent=window,
                title="BLITZ PULSE のデータ保存先フォルダを選択",
                initialdir=str(suggestion.parent),
                mustexist=False,
            )
        finally:
            window.destroy()
    except Exception:  # noqa: BLE001 - a machine without a usable display
        selected = None

    from pathlib import Path

    chosen = Path(selected) if selected else install
    copied = paths.prepare_data_root(chosen, migrate_from=install)
    print(f"[BLITZ PULSE] data folder: {chosen}")
    if copied:
        print(f"[BLITZ PULSE] copied {len(copied)} existing file(s) into it")
    return chosen


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def request_elevation(arguments: list[str]) -> bool:
    parameters = subprocess.list2cmdline([ELEVATED_FLAG, *arguments])
    try:
        result = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, parameters, None, 1
        )
    except (AttributeError, OSError):
        return False
    return int(result) > 32


def main() -> None:
    args = list(sys.argv[1:])
    if SELF_TEST_FLAG in args:
        from pathlib import Path

        from bridge.app import build_bridge_app
        from server.config import RESOURCE_ROOT, load_config
        from server.detection.rekordbox_history import _import_pyrekordbox
        from server.main import build_app

        config = load_config()
        _import_pyrekordbox()
        build_bridge_app(config)
        build_app(config)
        required = (
            RESOURCE_ROOT / "bridge" / "layouts" / "7.2.18.json",
            RESOURCE_ROOT / "bridge" / "layouts" / "7.3.0.json",
            RESOURCE_ROOT / "bridge" / "web" / "diagnostic.html",
            RESOURCE_ROOT / "server" / "web" / "static" / "admin.html",
        )
        missing = [str(path) for path in required if not Path(path).is_file()]
        if missing:
            raise SystemExit(f"portable resources missing: {missing}")
        print("BLITZ PULSE portable self-test: OK")
        return
    if BRIDGE_FLAG in args:
        args.remove(BRIDGE_FLAG)
        sys.argv = [sys.argv[0], *args]
        from bridge.__main__ import main as bridge_main

        bridge_main()
        return

    elevated_retry = ELEVATED_FLAG in args
    no_elevate = NO_ELEVATE_FLAG in args
    args = [arg for arg in args if arg not in (ELEVATED_FLAG, NO_ELEVATE_FLAG)]
    if not elevated_retry and not no_elevate and not is_admin():
        if request_elevation(args):
            return
        print("[WARN] Administrator permission was declined. Deck link will be unavailable.")

    sys.argv = [sys.argv[0], *args]
    if getattr(sys, "frozen", False):
        choose_data_root()
    from server.launcher import main as launcher_main

    launcher_main()


if __name__ == "__main__":
    main()
