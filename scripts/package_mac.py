"""Build and verify a native macOS app. Source-package gates stay separate."""
from __future__ import annotations

import ast
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PRIVATE_NAMES = {".env", "config.yaml", "mapping.json", "blacklist.json", "deck_swap.json"}


def audit_analysis(manifest: Path, root: Path, build_env: Path) -> None:
    """Only runtime project files and the dedicated build environment may enter."""
    root = root.resolve()
    build_env = build_env.resolve()
    allowed_roots = {"server", "bridge"}
    allowed_files = {"mac_main.py", "config.example.yaml", ".env.example"}

    def visit(value):
        if isinstance(value, (tuple, list)):
            for item in value:
                visit(item)
        elif isinstance(value, str):
            candidate = Path(value)
            if not candidate.is_absolute():
                return
            candidate = candidate.resolve()
            if candidate.is_relative_to(build_env):
                return
            if not candidate.is_relative_to(root):
                return
            if candidate == (manifest.parent / "base_library.zip").resolve():
                return  # PyInstaller's generated standard-library archive.
            relative = candidate.relative_to(root)
            if candidate == root:  # Analysis records its search path too.
                return
            if relative.parts[0] in allowed_roots:
                if relative.name in PRIVATE_NAMES or candidate.suffix in {".db", ".log", ".exe", ".dll"}:
                    raise RuntimeError(f"Unexpected runtime data in analysis: {relative}")
                return
            if relative.as_posix() not in allowed_files:
                raise RuntimeError(f"Non-runtime project input in analysis: {relative}")

    visit(ast.literal_eval(manifest.read_text(encoding="utf-8")))


def audit_bundle(bundle: Path) -> None:
    base = bundle.resolve()
    for item in bundle.rglob("*"):
        if item.is_symlink() and not item.resolve().is_relative_to(base):
            raise RuntimeError(f"Bundle link escapes the app: {item}")
        if not item.is_file():
            continue
        if item.name in PRIVATE_NAMES or item.suffix.lower() in {".exe", ".dll", ".db", ".log"}:
            raise RuntimeError(f"Private data or foreign binary in app: {item}")
    for relative in (
        "Contents/MacOS/BLITZ_PULSE", "Contents/Info.plist",
        "Contents/Resources/config.example.yaml", "Contents/Resources/.env.example",
        "Contents/Resources/server/web/static/admin.html",
        "Contents/Resources/server/web/static/screen-master.html",
        "Contents/Resources/server/web/static/screen-master-core.mjs",
        "Contents/Resources/server/web/static/screen-master.mjs",
        "Contents/Resources/server/web/static/screen-master.css",
        "Contents/Resources/bridge/web/diagnostic.html",
    ):
        if not (bundle / relative).is_file():
            raise RuntimeError(f"Missing app resource: {relative}")


def main() -> None:
    if sys.platform != "darwin":
        raise SystemExit("Build on the Mac with: bash build_mac.command")
    build_env = ROOT / ".venv-mac-build"
    if Path(sys.prefix).resolve() != build_env.resolve():
        raise SystemExit("Use build_mac.command to build in the dedicated environment.")
    arch = platform.machine()
    if arch not in {"arm64", "x86_64"}:
        raise SystemExit(f"Unsupported architecture: {arch}")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    build_parent = ROOT / "build"
    build_parent.mkdir(exist_ok=True)
    # Each build has a new directory; existing distributions are never removed.
    work = Path(tempfile.mkdtemp(prefix="mac_app_", dir=build_parent))
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", str(work / "dist"), "--workpath", str(work / "work"),
        str(ROOT / "scripts" / "BLITZ_PULSE_Mac.spec"),
    ], cwd=ROOT, check=True)
    manifests = list((work / "work").rglob("Analysis-00.toc"))
    if not manifests:
        raise RuntimeError("Missing PyInstaller analysis manifest")
    for manifest in manifests:
        audit_analysis(manifest, ROOT, build_env)
    bundle = work / "dist" / "BLITZ PULSE.app"
    audit_bundle(bundle)
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
    with tempfile.TemporaryDirectory(prefix="blitz_mac_selftest_") as test_root:
        result = subprocess.run(
            [str(bundle / "Contents/MacOS/BLITZ_PULSE"), "--self-test"],
            env={**os.environ, "BLITZ_PULSE_DATA_ROOT": test_root},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
        )
        print(result.stdout)
        result.check_returncode()
        if "BLITZ PULSE macOS self-test: OK" not in result.stdout:
            raise RuntimeError("The frozen self-test did not confirm success")
    audit_bundle(bundle)
    name = f"BLITZ_PULSE_Mac1.0.0a_App_{arch}_{stamp}"
    stage = work / name
    stage.mkdir()
    subprocess.run(["/usr/bin/ditto", str(bundle), str(stage / bundle.name)], check=True)
    for guide in ("Readme_Mac_App.txt", "Readme_Master_Screen.txt"):
        shutil.copy2(ROOT / "docs" / guide, stage / guide)
    for name_to_copy in ("LICENSE", "THIRD_PARTY_NOTICES.md", "requirements.txt"):
        shutil.copy2(ROOT / name_to_copy, stage / name_to_copy)
    (stage / "build-info.json").write_text(json.dumps({
        "architecture": arch, "build_macos": platform.mac_ver()[0],
        "python": platform.python_version(), "built_at": stamp,
        "frozen_self_test": "passed", "rekordbox_hardware_test": "pending",
        "master_detection": "screen_diagnostic_only", "notarized": False,
    }, indent=2) + "\n", encoding="utf-8")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    archive = dist / f"{name}.zip"
    subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(stage), str(archive)], check=True)
    with archive.open("rb") as archive_file:
        digest = hashlib.file_digest(archive_file, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(f"\n作成完了: {archive}\nSHA-256: {digest}")
    print("Python不要の.appです。配布前にFinderからの起動・ロード検知・終了を確認してください。")
    subprocess.run(["/usr/bin/open", "-R", str(archive)], check=False)


if __name__ == "__main__":
    main()
