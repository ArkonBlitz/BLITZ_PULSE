from pathlib import Path
import os

from PyInstaller.utils.hooks import collect_all


root = Path(os.getcwd()).resolve()
datas = [
    (str(root / "server" / "web" / "static"), "server/web/static"),
    (str(root / "bridge" / "web"), "bridge/web"),
    (str(root / "bridge" / "layouts"), "bridge/layouts"),
]
binaries = []
hiddenimports = []
for package in ("pyrekordbox", "sqlcipher3", "soundcard", "shazamio"):
    # Package modules belong in PyInstaller's bytecode archive. Keeping their
    # original .py files as data would expose redundant source in the tester
    # distribution and make the portable audit fail.
    package_datas, package_binaries, package_hidden = collect_all(
        package, include_py_files=False
    )
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hidden

a = Analysis(
    [str(root / "portable_main.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter.test", "unittest", "test", "tests"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BLITZ_PULSE",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="BLITZ_PULSE",
)
