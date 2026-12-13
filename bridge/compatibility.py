from __future__ import annotations

import json
import os
import plistlib
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


_VERSION_RE = re.compile(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)")

# The implemented MASTER provider reads memory on Windows. macOS task-port
# access depends on the target's protection and entitlements; signing our app
# alone does not grant access to a protected target. No Mac memory layout has
# been verified. Other ways of reading MASTER (for example its visible UI)
# remain unimplemented, not proven impossible. See MAC_MASTER_REVIEW.md.
# Load detection works independently, so Mac video switches on load.
DECK_LINK_PLATFORM = "win32"

# The tag a layout definition carries. The first entry is what we write; the
# rest are older names still accepted, so a layout file from before the rename
# to BLITZ PULSE keeps validating.
LAYOUT_FORMATS = ("blitzpulse-rekordbox-layout-v1", "autovj-rekordbox-layout-v1")


def deck_link_supported() -> bool:
    return sys.platform == DECK_LINK_PLATFORM


def version_triplet(value: str | None) -> tuple[int, int, int]:
    match = _VERSION_RE.search(value or "")
    if not match:
        return (0, 0, 0)
    return tuple(int(part) for part in match.group(1).split("."))


def normalized_version(value: str | None) -> str | None:
    parts = version_triplet(value)
    if parts == (0, 0, 0):
        return None
    return ".".join(str(part) for part in parts)


@dataclass(frozen=True)
class CompatibilityReport:
    state: str
    ready: bool
    target_version: str | None
    definition_file: str | None
    definition_validated: bool
    installed_versions: tuple[str, ...]
    message: str

    def as_dict(self) -> dict:
        result = asdict(self)
        result["installed_versions"] = list(self.installed_versions)
        return result


def find_macos_versions(applications: Path | None = None) -> tuple[str, ...]:
    """rekordbox installs under /Applications, versioned in the bundle's plist.

    The folder name there is "rekordbox 7", not "7.2.18", so unlike Windows the
    version has to be read out of Info.plist rather than off the directory.
    """
    base = applications or Path("/Applications")
    versions: set[str] = set()
    try:
        children = list(base.iterdir())
    except OSError:
        return ()
    for child in children:
        if not child.name.casefold().startswith("rekordbox"):
            continue
        bundle = child if child.suffix == ".app" else child / "rekordbox.app"
        try:
            payload = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError):
            continue
        value = normalized_version(payload.get("CFBundleShortVersionString"))
        if value:
            versions.add(value)
    return tuple(sorted(versions, key=version_triplet, reverse=True))


def find_installed_versions(program_files: Path | None = None) -> tuple[str, ...]:
    if sys.platform == "darwin" and program_files is None:
        return find_macos_versions()
    base = program_files
    if base is None:
        value = os.environ.get("ProgramFiles")
        base = Path(value) if value else Path(r"C:\Program Files")
    root = base / "rekordbox"
    versions: set[str] = set()
    try:
        children = list(root.iterdir())
    except OSError:
        return ()
    for child in children:
        if not child.is_dir() or not (child / "rekordbox.exe").is_file():
            continue
        value = normalized_version(child.name)
        if value:
            versions.add(value)
    return tuple(sorted(versions, key=version_triplet, reverse=True))


def inspect_compatibility(
    root: Path,
    *,
    expected_version: str | None,
    installed_versions: tuple[str, ...] | None = None,
    deck_link: bool | None = None,
    active_version: str | None = None,
    require_running: bool = False,
) -> CompatibilityReport:
    """Whether deck link can run here, and if not, which step is missing.

    ``deck_link`` overrides the platform check, the same way ``installed_versions``
    overrides the disk scan: the layout rules below hold on every platform and
    are worth testing there, even though only Windows can act on them.
    """
    configured = normalized_version(expected_version)
    active = normalized_version(active_version)
    target = active or configured
    installed = installed_versions if installed_versions is not None else find_installed_versions()
    if active and active not in installed:
        installed = (active, *installed)
    definition = root / "bridge" / "layouts" / f"{target}.json" if target else None
    validated = False
    if definition and definition.is_file():
        try:
            payload = json.loads(definition.read_text(encoding="utf-8"))
            validated = (
                payload.get("format") in LAYOUT_FORMATS
                and normalized_version(payload.get("rekordbox_version")) == target
                and payload.get("validated") is True
            )
        except (OSError, json.JSONDecodeError, AttributeError):
            validated = False

    common = dict(
        target_version=target,
        definition_file=str(definition) if definition else None,
        definition_validated=validated,
        installed_versions=installed,
    )
    if not (deck_link_supported() if deck_link is None else deck_link):
        # Not a failure to report as one: load detection still runs here, so the
        # video still changes by itself. Say which part is missing and what
        # takes its place, rather than leaving "not ready" to be guessed at.
        return CompatibilityReport(
            state="PLATFORM_UNSUPPORTED", ready=False,
            message=("このOSではMASTER連動（メモリ読み取り）は使えません。"
                     "曲をロードした瞬間に映像を切り替えるモードで動作します。"),
            **common,
        )
    if require_running and not active:
        return CompatibilityReport(
            state="WAITING_FOR_REKORDBOX", ready=False,
            message="起動中のrekordboxのバージョンを確認できません。MASTER連動を保留しています。",
            **common,
        )
    if not target:
        return CompatibilityReport(
            state="NOT_CONFIGURED", ready=False,
            message="対象のrekordboxバージョンが未設定です。", **common
        )
    if target not in installed:
        return CompatibilityReport(
            state="TARGET_NOT_INSTALLED", ready=False,
            message=f"rekordbox {target}のインストールを確認できません。", **common
        )
    # The original shipped config persists in portable users' data directories.
    # Let that default follow the new release only with its own verified layout.
    upgrade = configured == "7.2.18" and active == "7.3.0"
    if validated and active and active != configured and not upgrade:
        return CompatibilityReport(
            state="VERSION_MISMATCH", ready=False,
            message=(f"起動中のrekordbox {active}はMASTER連動の設定対象外です。"
                     "曲のロードを検知した時点で映像を切り替えます。"),
            **common,
        )
    if not validated:
        return CompatibilityReport(
            state="OBSERVATION_REQUIRED", ready=False,
            message=(f"rekordbox {target}のMASTER連動は未検証です。"
                     "曲のロードを検知した時点で映像を切り替えます。"),
            **common,
        )
    return CompatibilityReport(
        state="READY", ready=True,
        message=f"rekordbox {target}用の検証済み独自レイアウトを確認しました。", **common
    )
