"""Find the *other* deck's transport block, so both decks can be tracked.

Switching video the instant a deck becomes MASTER needs one more thing than the
master pointer gives. The pointer says which block is master; it does not say
which track that deck holds, and no pointer path to a title exists (§4.11). The
join has to be made in time instead: watch both decks' positions, notice which
one restarts, and attach the name History publishes a few seconds later to that
deck. Then a MASTER change is an instant switch to an already-resolved video.

That needs both deck blocks, and discovery currently yields only the master one,
because the non-master deck is indistinguishable by referrer spread — it has two
referrers and one granule, like hundreds of other candidates.

Two ways to find it are tested here against the same run:

* **offset** — the two deck blocks were 0x960 apart in both processes measured
  so far. Two instances is not a rule; the 0x780 stride was believed on exactly
  this much evidence and had to be retracted. It is recorded as a prediction and
  checked, not assumed.
* **behaviour** — with both decks playing, a deck's position advances at the
  track's rate. This cannot run at startup, but it is ground truth here, and it
  is what the offset rule has to agree with to be believed.

The behavioural answer is authoritative; the offset claim is only accepted if it
picks out exactly the same block.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge.observation import (  # noqa: E402
    TRANSPORT_WATCH_TARGET_MAX,
    watch_transport_candidates,
)
from bridge.providers.direct_memory import DirectMemoryProvider  # noqa: E402
from observe_master_state import _beep, _prompt, _write  # noqa: E402

PREDICTED_OFFSET = 0x960


def _run_with_heartbeat(label: str, call):
    started = time.monotonic()
    outcome: dict[str, object] = {}

    def work() -> None:
        try:
            outcome["value"] = call()
        except BaseException as error:  # noqa: BLE001 - re-raised on the main thread
            outcome["error"] = error

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    while worker.is_alive():
        worker.join(2.0)
        if worker.is_alive():
            print(f"  {label}… {round(time.monotonic() - started, 1)} 秒経過", flush=True)
    if "error" in outcome:
        raise outcome["error"]
    print(f"  {label}完了: {round(time.monotonic() - started, 1)} 秒", flush=True)
    return outcome["value"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--offset", type=lambda value: int(value, 0), default=PREDICTED_OFFSET)
    parser.add_argument("--samples", type=int, default=12)
    args = parser.parse_args()

    class _NullSink:
        async def observe_provider_packet(self, *a, **k): ...
        async def observe_master_position(self, *a, **k): ...
        async def set_provider_connected(self, *a, **k): ...

    layout = json.loads(
        (_ROOT / "bridge" / "layouts" / "7.2.18.json").read_text(encoding="utf-8")
    )
    provider = DirectMemoryProvider(_NullSink(), rekordbox_version="7.2.18", root=_ROOT)
    provider._layout = layout

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "discovering",
        "question": "how is the non-master deck's transport block identified",
        "predicted_offset": f"0x{args.offset:X}",
    }
    _write(args.output, report)

    print("本番コードの探索を実行しています（操作不要）…", flush=True)
    state = _run_with_heartbeat("探索", provider._discover)
    if state is None:
        report["status"] = "invalid_discovery_failed"
        _write(args.output, report)
        raise RuntimeError("discovery failed")
    provider._state = state
    reading = provider._poll()
    if reading is None:
        report["status"] = "invalid_poll_failed"
        _write(args.output, report)
        raise RuntimeError("the master pointer did not resolve")
    master, _position = reading

    candidates = sorted(state.candidates)
    report["source_pid"] = state.pid
    report["master_block"] = f"0x{master:X}"
    report["transport_candidates"] = len(candidates)

    predicted = [
        value
        for value in (master + args.offset, master - args.offset)
        if value in state.candidates
    ]
    report["offset_predictions"] = [f"0x{value:X}" for value in predicted]
    print(f"MASTER: 0x{master:X}", flush=True)
    print(
        f"  ±0x{args.offset:X} の位置にある候補: "
        f"{[f'0x{v:X}' for v in predicted] or 'なし'}",
        flush=True,
    )

    watched = candidates[:TRANSPORT_WATCH_TARGET_MAX]
    entries = [
        {
            "frames_address": f"0x{base + state.frames_offset:X}",
            "seconds_address": f"0x{base + state.seconds_offset:X}",
            "sample_rate": 44100.0,
        }
        for base in watched
    ]
    report["watched_candidates"] = len(entries)
    report["status"] = "observing"
    _write(args.output, report)

    _prompt(
        "【両方のデッキを再生してください】Deck 1 と Deck 2 の両方を再生状態にし、"
        "そのまま維持してください",
        args.countdown,
    )
    watch = watch_transport_candidates(
        entries, samples=args.samples, interval=0.25, expected_pid=state.pid
    )
    rising = [
        int(row["frames_address"], 16) - state.frames_offset
        for row in watch["candidates"]
        if row["rising_position"]
    ]
    report["behavioural"] = {
        "samples": watch["samples"],
        "candidates_observed": watch["candidates_observed"],
        "rising": [f"0x{value:X}" for value in sorted(rising)],
        "rising_count": len(rising),
    }
    print(f"  位置が進んだ候補: {len(rising)} 件 {[f'0x{v:X}' for v in sorted(rising)]}", flush=True)

    others = [value for value in rising if value != master]
    report["master_is_rising"] = master in rising
    report["other_rising_blocks"] = [f"0x{value:X}" for value in sorted(others)]
    report["offsets_from_master"] = [
        ("-" if value < master else "") + f"0x{abs(value - master):X}" for value in sorted(others)
    ]
    agrees = bool(predicted) and sorted(predicted) == sorted(others)
    report["offset_rule_agrees_with_behaviour"] = agrees
    report["status"] = (
        "complete_offset_rule_holds" if agrees else "complete_offset_rule_rejected"
    )
    _write(args.output, report)

    print("", flush=True)
    print(f"MASTER自身も進んだ: {report['master_is_rising']}", flush=True)
    print(f"MASTER以外で進んだブロック: {report['other_rising_blocks']}", flush=True)
    print(f"  MASTERからの距離: {report['offsets_from_master']}", flush=True)
    print(
        f"0x{args.offset:X} 規則は挙動と一致した: {agrees}",
        flush=True,
    )
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
