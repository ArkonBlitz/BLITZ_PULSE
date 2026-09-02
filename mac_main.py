"""Finder entry point for the macOS app, with an explicit stop button."""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser


DATA_ENV = "BLITZ_PULSE_DATA_ROOT"


def prepare_runtime() -> Path:
    """Keep writable files outside the signed app, including on first launch."""
    default = Path.home() / "Library" / "Application Support" / "BLITZ PULSE"
    root = Path(os.environ.get(DATA_ENV) or default).expanduser().resolve()
    os.environ[DATA_ENV] = str(root)
    resources = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for name in ("data", "videos", "assets", "output", "logs"):
        (root / name).mkdir(parents=True, exist_ok=True)
    for template, name in (("config.example.yaml", "config.yaml"), (".env.example", ".env")):
        destination = root / name
        if not destination.exists():
            content = (resources / template).read_bytes()
            # Exclusive creation also protects settings during simultaneous launches.
            try:
                with destination.open("xb") as output:
                    output.write(content)
            except FileExistsError:
                pass
    return root


def self_test() -> None:
    from bridge.app import build_bridge_app
    from bridge.compatibility import deck_link_supported
    from server.config import RESOURCE_ROOT, load_config
    from server.detection.rekordbox_history import _import_pyrekordbox
    from server.main import build_app
    import sqlcipher3
    import tkinter

    if sys.platform != "darwin" or deck_link_supported():
        raise RuntimeError("macOS self-test must run on macOS without memory deck link")
    config = load_config()
    _import_pyrekordbox()
    build_bridge_app(config)
    build_app(config)
    connection = sqlcipher3.connect(":memory:")
    try:
        if not connection.execute("PRAGMA cipher_version").fetchone():
            raise RuntimeError("SQLCipher is not available in the app")
    finally:
        connection.close()
    # A GUI-less import test misses a broken bundled Tcl/Tk installation.
    window = tkinter.Tk()
    window.withdraw()
    window.update_idletasks()
    window.destroy()
    for relative in ("server/web/static/admin.html", "bridge/web/diagnostic.html", "config.example.yaml"):
        if not (RESOURCE_ROOT / relative).is_file():
            raise RuntimeError(f"Missing bundled resource: {relative}")
    print("BLITZ PULSE macOS self-test: OK", flush=True)


def service_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--service"]
    return [sys.executable, str(Path(__file__).resolve()), "--service"]


def server_is_ready(base_url: str) -> bool:
    try:
        request = urllib.request.Request(base_url + "/", headers={"Accept": "application/json"})
        # A system HTTP proxy should never handle this local readiness check.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=0.3) as response:
            payload = json.load(response)
        return payload == {"ok": True, "output": "/output", "admin": "/admin"}
    except (OSError, ValueError, urllib.error.URLError):
        return False


def stop_service(process: subprocess.Popen | None) -> None:
    """Signal only our child's process group, never a service we found running."""
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except ProcessLookupError:
        pass
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=3)


def run_window(data_root: Path) -> None:
    import tkinter as tk
    from tkinter import ttk
    from server.config import load_config

    config = load_config()
    host = config.server.host
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    if ":" in host:
        host = f"[{host}]"
    base_url = f"http://{host}:{config.server.port}"
    window = tk.Tk()
    window.title("BLITZ PULSE")
    window.resizable(False, False)
    frame = ttk.Frame(window, padding=24)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="BLITZ PULSE", font=("Helvetica", 21, "bold")).pack(anchor="w")
    status = tk.StringVar(value="起動しています…")
    ttk.Label(frame, textvariable=status, wraplength=440).pack(anchor="w", pady=(14, 12))
    ttk.Label(frame, text="Mac版は曲のロード時に映像を切り替えます。\n画面からMASTERを読むテストを試せます。").pack(anchor="w")
    ttk.Label(frame, text=f"OBSのブラウザソース: {base_url}/output").pack(anchor="w", pady=(12, 16))
    admin = ttk.Button(frame, text="管理画面を開く", command=lambda: webbrowser.open(base_url + "/admin"))
    admin.pack(fill="x", pady=3)
    admin.state(["disabled"])
    screen_test = ttk.Button(frame, text="MASTER画面テストを開く", command=lambda: webbrowser.open(base_url + "/static/screen-master.html"))
    screen_test.pack(fill="x", pady=3)
    screen_test.state(["disabled"])
    ttk.Button(frame, text="設定・映像フォルダを開く", command=lambda: subprocess.Popen(["/usr/bin/open", str(data_root)])).pack(fill="x", pady=3)
    process = None
    output = None

    def close():
        try:
            stop_service(process)
        finally:
            if output is not None:
                output.close()
            window.destroy()

    window.protocol("WM_DELETE_WINDOW", close)
    window.createcommand("::tk::mac::Quit", close)
    window.createcommand("::tk::mac::ReopenApplication", window.deiconify)
    ttk.Button(frame, text="終了", command=close).pack(fill="x", pady=(12, 0))

    if server_is_ready(base_url):
        status.set("すでに起動しています。この画面を閉じても既存の起動は継続します。")
        admin.state(["!disabled"])
        screen_test.state(["!disabled"])
        webbrowser.open(base_url + "/admin")
    else:
        log_path = data_root / "logs" / "mac-launcher.log"
        output = log_path.open("w", encoding="utf-8")
        process = subprocess.Popen(
            service_command(),
            cwd=data_root if getattr(sys, "frozen", False) else Path(__file__).resolve().parent,
            env=os.environ.copy(),
            stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True,
        )
        started = time.monotonic()

        def check():
            if process.poll() is not None:
                status.set("起動できなかったか、動作を終了しました。\n設定フォルダ内の logs/mac-launcher.log を確認してください。")
                admin.state(["disabled"])
                screen_test.state(["disabled"])
                return
            if server_is_ready(base_url):
                status.set("起動中です。終了ボタンで映像サーバーも停止します。")
                admin.state(["!disabled"])
                screen_test.state(["!disabled"])
            elif time.monotonic() - started > 45:
                status.set("起動に時間がかかっています。\n設定フォルダ内の logs/mac-launcher.log を確認できます。")
                admin.state(["disabled"])
                screen_test.state(["disabled"])
            window.after(1500, check)

        window.after(300, check)
    try:
        window.mainloop()
    finally:
        stop_service(process)
        if output is not None:
            output.close()


def main() -> None:
    if sys.platform != "darwin":
        raise SystemExit("This entry point is for macOS only.")
    args = sys.argv[1:]
    if "--self-test" in args and not os.environ.get(DATA_ENV):
        raise SystemExit("Self-test requires an isolated BLITZ_PULSE_DATA_ROOT.")
    root = prepare_runtime()
    if "--self-test" in args:
        self_test()
    elif "--bridge" in args:
        sys.argv = [sys.argv[0]]
        from bridge.__main__ import main as bridge_main
        bridge_main()
    elif "--service" in args:
        from bridge.parent_watch import exit_when_parent_does
        # The app owns the service, and the service owns the bridge.
        exit_when_parent_does(os.getppid())
        sys.argv = [sys.argv[0]]
        from server.launcher import main as launch
        launch()
    else:
        try:
            run_window(root)
        except Exception:
            import traceback
            from tkinter import messagebox
            log_path = root / "logs" / "mac-launcher.log"
            with log_path.open("a", encoding="utf-8") as output:
                traceback.print_exc(file=output)
            messagebox.showerror("BLITZ PULSE", f"起動できませんでした。\nログ: {log_path}")
            raise


if __name__ == "__main__":
    main()
