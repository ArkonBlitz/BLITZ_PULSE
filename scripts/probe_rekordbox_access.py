from __future__ import annotations

import json
from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from bridge.windows_process import ReadOnlyWindowsProcess


def probe() -> dict:
    result = {
        "process": "rekordbox.exe",
        "access": "DENIED",
        "mode": "READ_ONLY",
        "pid": None,
        "path": None,
        "error": None,
    }
    try:
        with ReadOnlyWindowsProcess("rekordbox.exe") as process:
            result["pid"] = process.pid
            result["access"] = "AVAILABLE"
            result["path"] = str(process.image_path())
    except OSError as exc:
        result["error"] = str(exc)
    return result


def main() -> int:
    result = probe()
    target = _ROOT / "logs" / "rekordbox_access_probe.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["access"] == "AVAILABLE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
