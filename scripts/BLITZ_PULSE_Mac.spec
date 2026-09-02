"""Build on macOS; no Windows memory reader is bundled."""
from pathlib import Path
import os
import platform
import sys

from PyInstaller.utils.hooks import collect_all

if sys.platform != "darwin":
    raise SystemExit("Build the Mac app on macOS.")

root = Path(SPECPATH).resolve().parent
datas = [
    (str(root / "server" / "web" / "static"), "server/web/static"),
    (str(root / "bridge" / "web"), "bridge/web"),
    (str(root / "config.example.yaml"), "."),
    (str(root / ".env.example"), "."),
]
binaries = []
hiddenimports = []
for package in ("pyrekordbox", "sqlcipher3", "soundcard", "shazamio"):
    package_datas, package_binaries, package_hidden = collect_all(package, include_py_files=False)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hidden

a = Analysis(
    [str(root / "mac_main.py")], pathex=[str(root)], binaries=binaries,
    datas=datas, hiddenimports=hiddenimports, hookspath=[], hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter.test", "unittest", "test", "tests", "bridge.windows_process", "bridge.file_watch", "bridge.observation", "bridge.providers.direct_memory"],
    noarchive=False, optimize=1,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="BLITZ_PULSE",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, disable_windowed_traceback=False, argv_emulation=False,
    target_arch=platform.machine(), codesign_identity=os.environ.get("BLITZ_MAC_SIGN_IDENTITY"),
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="BLITZ_PULSE")
app = BUNDLE(
    coll, name="BLITZ PULSE.app", bundle_identifier="com.blitzpulse.desktop",
    info_plist={
        "CFBundleDisplayName": "BLITZ PULSE",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1.0.0",
        "NSHighResolutionCapable": True,
        # Do not advertise compatibility with an older OS we have not built on.
        "LSMinimumSystemVersion": platform.mac_ver()[0],
        "NSMicrophoneUsageDescription": "音声認識を有効にしたとき、曲を特定するために音声を使用します。",
    },
)
