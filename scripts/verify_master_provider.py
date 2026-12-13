"""Verify the value the bridge will actually publish, using the bridge's own code.

The discovery rule reproduced across a restart, so the *address* is trusted. What
has not been checked is the thing that matters to a user: that the number
DirectMemoryProvider publishes behaves like the master deck's play position.

So this does not re-implement anything. It builds the real provider, runs its
real ``_discover`` and its real ``_poll``, and checks three claims about what
comes back:

1. **playing** — the position advances at roughly one second per second.
2. **stopped** — it holds still.
3. **MASTER moved** — the block address changes without a rediscovery, because
   the pointer quorum is re-read every poll. This is the claim that makes the
   design viable: rediscovery costs about forty seconds and cannot run per poll.

A failure here means the layout must not be marked validated, whatever the
discovery statistics looked like.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge.windows_process import running_version
from bridge.providers.direct_memory import DirectMemoryProvider, NEW_DECK_CONFIRMATIONS  # noqa: E402
from observe_master_state import _beep, _prompt, _write  # noqa: E402

RATE_TOLERANCE = 0.25
STOPPED_EPSILON = 0.05


def _sample(provider: DirectMemoryProvider, seconds: float, interval: float = 0.1) -> list:
    # The production loop polls continuously. During interactive prompts we
    # pause it, so give a new deck its normal confirmation polls before timing.
    for _ in range(NEW_DECK_CONFIRMATIONS):
        provider._poll()
        time.sleep(interval)
    readings = []
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        reading = provider._poll()
        readings.append((round(time.monotonic() - started, 3), reading))
        time.sleep(interval)
    return readings


def _describe(readings: list) -> dict:
    """Shape only: elapsed time, advance, and the block. Never a raw position."""
    usable = []
    for at, reading in readings:
        if reading is None:
            continue
        master, positions = reading
        if master is not None and master in positions:
            usable.append((at, (master, positions[master])))
    if len(usable) < 2:
        return {"samples": len(readings), "usable": len(usable), "resolved": False}
    first_at, (first_master, first_position) = usable[0]
    last_at, (last_master, last_position) = usable[-1]
    elapsed = last_at - first_at
    advance = last_position - first_position
    return {
        "samples": len(readings),
        "usable": len(usable),
        "resolved": len(usable) == len(readings) and all(
            master == first_master for _, (master, _) in usable
        ),
        "elapsed_seconds": round(elapsed, 3),
        "advance_seconds": round(advance, 3),
        "rate": round(advance / elapsed, 3) if elapsed > 0 else None,
        "master_block": f"0x{first_master:X}",
        "master_block_changed": first_master != last_master,
        "blocks_seen": sorted({f"0x{master:X}" for _at, (master, _p) in usable}),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--layout", type=Path)
    parser.add_argument("--test-version", choices=["7.3.0"],
                        help="Trial only, test the earlier discovery rule without publishing events")
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--seconds", type=float, default=4.0)
    args = parser.parse_args()

    layout_path = args.layout or (_ROOT / "bridge" / "layouts" / "7.2.18.json")
    layout = json.loads(layout_path.read_text(encoding="utf-8"))

    target = args.test_version or layout["rekordbox_version"]
    if running_version() != target:
        parser.error(f"rekordbox {target} を起動してください。")
    if args.test_version:
        # Only the historical hypothesis is being tested. No layout file is created.
        layout = {"validated": False, "rekordbox_version": target,
                  "discovery": layout["discovery"], "runtime": layout["runtime"]}

    class _NullSink:
        async def observe_provider_packet(self, *a, **k): ...
        async def observe_master_position(self, *a, **k): ...
        async def set_provider_connected(self, *a, **k): ...

    provider = DirectMemoryProvider(_NullSink(), rekordbox_version=target, root=_ROOT)
    # The flag is what this run exists to justify, so the layout is applied
    # directly rather than through the gate that reads it.
    provider._layout = layout

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "discovering",
        "question": "does the published master position behave correctly",
        "target_version": target,
        "rule_source": layout_path.name,
        "layout_validated_flag": layout.get("validated"),
    }
    _write(args.output, report)

    print("本番コードの探索を実行しています（約40秒、操作不要）…", flush=True)
    started = time.monotonic()
    state = provider._discover()
    if state is None:
        report["status"] = "invalid_discovery_failed"
        _write(args.output, report)
        raise RuntimeError("discovery failed; the provider would stay disconnected")
    provider._state = state
    report["discovery"] = {
        "pid": state.pid,
        "candidates": len(state.candidates),
        "pointer_slots": [f"0x{value:X}" for value in state.pointer_slots],
        "quorum": state.quorum,
        "elapsed_seconds": round(time.monotonic() - started, 1),
    }
    print(
        f"探索完了: PID {state.pid}, 候補 {len(state.candidates)}, "
        f"MASTERポインタ {len(state.pointer_slots)} 本 "
        f"({report['discovery']['elapsed_seconds']} 秒)",
        flush=True,
    )
    _write(args.output, report)

    _prompt(
        "【MASTERデッキを再生してください】MASTERになっているデッキを再生し、"
        "そのまま維持してください",
        args.countdown,
    )
    playing = _describe(_sample(provider, args.seconds))
    report["playing"] = playing
    _write(args.output, report)
    print(f"  再生中: {playing}", flush=True)

    _prompt("【停止してください】再生を止めて、そのまま維持してください", args.countdown)
    stopped = _describe(_sample(provider, args.seconds))
    report["stopped"] = stopped
    _write(args.output, report)
    print(f"  停止中: {stopped}", flush=True)

    _prompt(
        "【MASTERをもう一方のデッキに切り替えてください】MASTERボタンだけ操作してください",
        args.countdown,
    )
    switched = _describe(_sample(provider, args.seconds))
    report["after_master_switch"] = switched
    print(f"  MASTER切替後: {switched}", flush=True)

    checks = {
        "playing_advances_at_one_second_per_second": bool(
            playing.get("resolved")
            and playing.get("rate") is not None
            and abs(playing["rate"] - 1.0) <= RATE_TOLERANCE
        ),
        "same_master_before_switch": playing.get("master_block") == stopped.get("master_block"),
        "stopped_holds_still": bool(
            stopped.get("resolved")
            and abs(stopped.get("advance_seconds") or 0.0) <= STOPPED_EPSILON
        ),
        "master_switch_changes_the_block": bool(
            switched.get("resolved")
            and switched.get("master_block") != stopped.get("master_block")
        ),
        "no_rediscovery_was_needed": provider._state is state,
    }
    report["checks"] = checks
    report["all_checks_passed"] = all(checks.values())
    report["status"] = "trial_passed" if report["all_checks_passed"] else "complete_failed"
    _write(args.output, report)

    print("", flush=True)
    for name, passed in checks.items():
        print(f"  {'OK  ' if passed else 'FAIL'} {name}", flush=True)
    print(
        "検証結果: " + ("合格" if report["all_checks_passed"] else "不合格"),
        flush=True,
    )
    provider._close_process()
    _beep(1300, 500)
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
