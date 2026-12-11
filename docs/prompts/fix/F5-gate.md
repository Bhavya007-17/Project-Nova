# Fix F5: the live gate

**Read:** CLAUDE.md, SPEC §16; AGENTS.md (status table); README.md; `DIAGNOSIS.md` cause 9. Needs F1b–F4 merged.
**Goal:** prove on his laptop that Nova works all day before calling it fixed. Make the docs say what's true, and leave a tag to roll back to. No stage merges again without its live demo.
**Branch:** `fix/f5-gate` from `origin/main`.

**Status (2026-12-10): closed without its live runs, his call.** Built: `config/latency_budgets.yaml`, `nova latency --since <time> --check`, and the docs made true after F1–F4b. A 57-min podcast run held up (hook 0 late, RSS flat, 2.2 decode-s/min) but carried no commands, so the soak is not passed. The 30-min soak, the live script below and F4b's demo run together in F7 (`F7-live-runs.md`); the `stable-2026-12` tag waits for them. This breaks this stage's own rule ("no stage merges again without its live demo") for F4b and F5, by his choice.

Why this stage exists:
- 07c, 07d and 07e were merged on Nov 24 with their live demos still open (AGENTS.md status).
- 07d's own task eval was 48.5 % of steps against a 90 % target.
- F1 (#36) and #37 were merged on Dec 2 by admin bypass. In his log, F1's demo lines 1–2 passed ("get canvas up" 1.15 s, full screen 383 ms); the Fusion line wasn't reported.
- He hadn't had a working session from Nov 24 until F1.

## What is already there (main after F4; find things by name)
- `nova latency` (`nova/latency.py`): p50/p95 per command type over all of `logs/traces.jsonl`. There's no time filter and no budget check.
- SPEC §16 is the budget table, as prose.
- The health line comes from F2. Click rungs come from F4.
- **Docs as of Dec 2:**
  - AGENTS.md status still describes 07c–07e as of Nov 24, plus #37's note on 07b. There are no fix-track rows.
  - GOTCHAS has F1's facts; DEPS has Ollama 0.40.19's numbers.
  - SPEC §7.4 still says `keep_alive` 10m and `num_ctx` 4096 (it's 6144). Neither §7.4 nor §15 mentions the store, `plugged` or the VRAM watch.
  - `docs/prompts/README.md` lists the fix track and stages 07f / 09b (2026-12-02).
- Nova starts at login from F1b's Startup shortcut.

## Decided: build it this way
1. **Budgets as data.** `config/latency_budgets.yaml` holds SPEC §16 as p95 per path. It's tracked in git, not part of his settings.
   - `nova latency --since <time> --check` prints the table and exits non-zero when a path with ≥ 5 samples is over its p95 budget.
   - SPEC §16 points to the file.
2. **The soak: 30 min,** plugged in, his settings. A podcast or video plays through the speakers the whole time, and he works normally. Every ~5 min he gives one "Nova, …" command.
   - **Pass:** every command acts, and the health lines show:
     - hook `late` = 0 and `reinstalls` = 0;
     - RSS growth ≤ 50 MB;
     - decode-s per minute at F2's level;
     - 0 actions without a trigger (from the traces).
3. **The live script (~12 min, Bhavya).** Each line is one command (fix F4b: no sessions). Lines 2, 10 and 13 have no name: each comes within 8 s of the line before it (the follow-up window). Lines 4, 11 and 14 use a key hold, line 6 a tap; the rest start with "Nova, …". Between lines the island shows nothing. Pass/fail per line and latency from the traces, compared with the budgets. No transcripts in the report.
   - **Core:**
     1. open Chrome
     2. open YouTube
     3. search YouTube for lofi hip hop
     4. click on <a few words of a video's title> ("first video" moved to F6)
     5. pause, then play
     6. volume down
     7. new tab
     8. go back, then close the tab
     9. open Notepad
     10. type hello world
     11. make it full screen
     12. Chrome on the left and Claude on the right
     13. start dictation … stop dictation
     14. scroll down on a page
     15. close Notepad → don't save
   - **Extras, kept per his decision:**
     1. Select a sentence → "make this more formal" → "undo that" (07e).
     2. "show numbers" → a number (07c).
     3. A PDF in Chrome: "scroll down" (07c).
     4. "take a screenshot" (07c).
     5. "open the camera" (07c).
     6. "show me how to turn on dark mode" → a ring → "next" (07d).
     7. "do it for me" on a ≤ 5-step Settings task (07d).
   - **Gate:**
     - core: 15/15;
     - extras: each one works, or is listed under "Doesn't yet" with its cause;
     - `--check` green for the session;
     - `uv run pytest` green on his laptop and on CI.
4. **Docs say what's true:**
   - AGENTS.md: status rows for 07c–07e (this script's results) and one row for the fix track (F1–F5).
   - SPEC:
     - §7.4 and §15: the brain from Ollama's files on disk, warm while plugged in, the VRAM watch that moves the model (F1, F1b);
     - §4 and §5: check what F2 and F3 wrote (a named mic stays pinned, Copilot is optional, always-listening is off by default, every trigger gives one command and talks are off (F4b));
     - §16: points at the YAML;
     - §17: his settings in `config/settings.local.yaml` (F1b).
   - README: the numbers, and how Nova starts (at login, or `.venv\Scripts\novaw.exe`).
   - GOTCHAS: every fact F1b–F4 found. Each stage should have added its own; fill the gaps.
   - `docs/prompts/README.md`: the fix track's state.
5. **Tag `stable-2026-12`** on `main` after the merge. The tag message carries the gate numbers. If a later stage breaks Nova, `git switch --detach stable-2026-12` is the way back.

## Probe first
- a. `nova latency` over the F1b–F4 demo sessions: which paths have enough samples, and which are near their budget.

## Build
Tests first: budget parsing, `--since`, and the `--check` exit code on fixture traces. Order:
1. The budgets file + `--check`.
2. Docs.
3. The soak and the script with him (ask once, then run them).
4. Tag.

## Verify yourself
- `uv run pytest`.
- `nova latency --check` on fixture traces: green, then red after a fixture is made slow.

## Live demo (Bhavya): the soak + the script above
Pass → merge → tag.

## If usage runs short
Stop after any of these, with its demo line working:
1. The budgets file + `--check`.
2. Docs.
3. Soak and script. These need him, so they can be the next session.

Commit as you go; close with `fix F5: live gate`. Report the gate table.
