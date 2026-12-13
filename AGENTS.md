# AGENTS.md — BLITZ PULSE / Rekordbox Bridge

Read this before touching anything under `bridge/`, `scripts/observe_*`, or the
packaging script. Detailed findings live in `docs/REKORDBOX_BRIDGE_REPORT.md`;
the current task list lives in `docs/HANDOFF.md`.

## Absolute rules (clean room)

The Rekordbox Bridge is a **clean-room reimplementation**. These are not
preferences:

1. **Do not use, read, or reference `rkbx_link`** — not its code, data formats,
   memory offsets, or the old rekordbox 7.2.2 structures. `tools/rkbx_link/`
   exists on disk as a historical artifact and is isolated from every execution
   and packaging path. Leave it isolated.
2. **The target is observed as a black box.** Only structures derived from our
   own observation of rekordbox 7.2.18 may be used.
3. **READ ONLY Windows API.** `OpenProcess` may request
   `PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ` and nothing else.
   `PROCESS_VM_WRITE` and `WriteProcessMemory` are forbidden.
4. **Observation output carries addresses, counters and region attributes only.**
   Never return, log, or write to disk the memory content itself, neighbouring
   bytes, or decoded strings. This is what keeps a result from being a
   redistributable copy of someone else's data. There are unit tests asserting
   that known marker values never appear in a report; keep them passing.
5. **No unverified address reaches a production provider.** A layout may be
   marked `validated: true` only when **everything it claims** has been verified
   on real hardware across multiple rekordbox restarts, and everything it does
   not claim is named in `does_not_provide`. A layout must never publish a value
   it has not earned, and must never quietly imply one by omission.

   *This clause was rewritten on 2026-08-30.* It previously required Deck LOAD /
   PLAY / MASTER to each be verified before any layout could be validated. That
   became impossible to satisfy rather than merely demanding: track identity is
   **not reachable from memory at all** — six independent routes were tested and
   closed (`docs/REKORDBOX_BRIDGE_REPORT.md` §4.11) — so a rule written that way would
   have kept a fully verified MASTER capability permanently switched off. The
   scope moved to what a layout claims; the prohibition on claiming the
   unverified did not weaken.

   `7.2.18.json` is validated for **master transport block and master position
   only**. It provides no deck number, no track identity and no play state, and
   says so. Identity therefore still comes from History / audio recognition, and
   `HistoryProvider` keeps polling regardless of whether `DirectMemoryProvider`
   is connected — a bridge that reports CONNECTED is still `DEGRADED` by design.

## Platforms

Every rule above is about **process memory**, and process memory is read on
Windows only. macOS would need `task_for_pid`, which needs SIP disabled or a
signed entitlement, so `DirectMemoryProvider` and the observation endpoints are
not built there at all — `bridge/compatibility.deck_link_supported()` is the
single switch, and `bridge/app.py` guards the imports themselves because
`ctypes.wintypes` cannot be imported off Windows.

Load detection runs on both and is **outside the clean-room rules on both**: it
never opens rekordbox as a process. Windows is pushed the open by
`ReadDirectoryChangesW`; macOS polls rekordbox's open-*file table* with `lsof`
(`bridge/mac_open_files.py`). Reading a process's file table is not reading its
memory — if that ever changes, this section is what has to change with it.

macOS therefore switches video on the **load**, not on the MASTER change. When
adding a provider, assume it may be the only one running.

## Environment

- Windows 11, PowerShell. Python is the venv at `.venv\Scripts\python.exe`
  (a bare `python` is not on PATH).
- Tests: `.\.venv\Scripts\python.exe -m unittest discover -s tests`
  (212 passing as of 2026-08-30). Everything under `bridge/observation.py` is
  covered by fakes, so the suite runs without rekordbox. The Windows-only
  modules raise `unittest.SkipTest` at import so the suite is green on macOS.
- macOS wiring is verifiable from Windows: fake `sys.platform` and block the
  Windows-only imports, then build the app (see `tests/test_mac_open_files.py`
  for the lsof logic, which is pure text handling and runs anywhere).
- Packaging: `.\scripts\package_dist.ps1`. It refuses to build if a third-party
  tool reference survives anywhere in the staged tree — it scans **content**, not
  just paths — or if a `.exe`/`.dll` slips in. Do not weaken that gate.

## You cannot elevate; the user must

Reading rekordbox memory requires **administrator rights**. Unelevated
`OpenProcess` fails with `[Errno 5]`. An agent cannot accept the UAC prompt, so
the workflow is:

1. Write a `.ps1` that does the whole observation run unattended.
2. Hand the user one ready-made line:
   `Start-Process pwsh -Verb RunAs -ArgumentList '-NoProfile','-NoExit','-ExecutionPolicy','Bypass','-File','<script>'`
3. Poll for the output file the script writes.

Batch the work: each run costs the user a UAC prompt and minutes of waiting.
Get the parameters right before asking.

Other practical constraints:

- Japanese titles must be passed **base64-encoded** (`--needle-base64`) or via
  `--titles-file`; the console code page corrupts them otherwise.
- While an observation series is running, rekordbox must not be restarted,
  ejected, or reloaded — heap addresses become void.
- Heap addresses are valid only for one rekordbox process. Only the **rules**
  carry over. Never write an observed address into production code.

## Method — how to not fool yourself

Every one of these was learned by getting it wrong in this project. Re-read them
before claiming a structure has been found.

- **Compare against chance, always.** "20 of 43 targets pair at 0x780" means
  nothing on its own. Compute the pair count expected from the target density in
  that window and report the **enrichment ratio**. Skipping this produced a
  confident "discovery" of a deck table that does not exist.
- **Do not go looking for a value you already know.** The 0x780 stride was
  "found" only because the gap between two known deck objects was 0x780; equally
  strong candidates (0x180, 0x300, 0x480, 0x600 — all the same lattice) were
  never considered. Enumerate all candidates, then rank.
- **Two samples are not a rule.** The title padding was called 2-byte because the
  first two titles both had `len(utf8) % 4 == 2`, where 2- and 4-byte alignment
  agree. Always test a sample from a different residue class.
- **With two decks, "contiguous" is vacuous.** Any two candidates from different
  decks are evenly spaced at their own difference. A grouping needs either an
  independently observed stride or three or more members.
- **Reference counts are state, not structure.** The referrer count for the same
  block base swapped between 2 and 23 across observations. Never use it as a
  discriminator.
- **A cap must limit what is kept, never what is scanned.** Breaking a region
  walk when `max_matches` is reached silently skips every higher-addressed
  region — this bug was written three separate times here, and each time it
  produced a false negative. Scan to completion, cap the retained list, and
  report truncation as a flag.
- **Validate the instrument before trusting a null result.** Run a control that
  is known to produce output. A "nothing found" from an unverified tool is
  worthless.
- **Keep search windows tight.** A `[frames-0x200, frames+8]` window pulled in 59
  spurious referrers where the true count was 2.

## Retracted — do not resurrect

- Engine objects form a `0x780`-stride array constituting a deck table.
- A contiguous 5-entry deck table was confirmed.
- Array index 0 = Deck 2, index 1 = Deck 1.
- Deck transport blocks share a `0x1E0` lattice, or a nearby transport-looking
  block can be used as the partner deck. Small gaps at x1/x3/x5/x7 were real
  observations but not a rule: the same 2026-08-31 process had its two actual
  MASTER-selected blocks `0x819B3F0` apart (not divisible by `0x1E0`), while a
  nearby lookalike was not a deck. Only a block selected by the MASTER-pointer
  majority may earn a deck number.

See `docs/REKORDBOX_BRIDGE_REPORT.md` §4.3 for why each is wrong.

## Ruled out — do not re-explore

- **PRO DJ LINK.** rekordbox binds UDP 50000/50001/50002/50004/50111/60011 but
  broadcasts no status. A full-UDP `pktmon` capture (with a passing control
  capture) saw zero packets on the DJ Link ports. §4.8.
- **identity ↔ engine pointer path.** A full-heap scan in both directions
  (1805 and 206 referrers, neither truncated) found zero mutual references. The
  display side and the audio side are independent hierarchies.
- **Ableton Link.** Tempo and beat phase only; no track identity, no deck number.
