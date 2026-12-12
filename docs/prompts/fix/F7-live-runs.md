# Fix F7: the live runs, then the tag

**Read:** CLAUDE.md, SPEC §5, §8.1, §16; GOTCHAS "Audio and speech-to-text" (external speakers), "Vision on llama-server (fix F6)", "Working on someone's real laptop"; `F5-gate.md` (Decided 2 and 3: the soak and the live script), `F4b-one-command.md` ("Live demo proves"), `F6-eyes.md` ("Live demo"). Needs F6 merged (PR #44, `main` @ `c0b8c45`).
**Goal:** run on his laptop the live checks that F4b, F5 and F6 merged without. Fix only what they break. Then tag `stable-2026-12`, the version to roll back to.
**Branch:** `fix/f7-live-runs` from `origin/main`, for the fixes and the docs. If nothing breaks, the branch carries only the docs.

**Status (2026-12-11): paused after its first live runs, his call; F8 (`F8-see-any-app.md`) comes first, then the rest of these runs and the tag.** Fixed on this branch, each found live:
- **Vision never clicked:** UI Automation's element-at-point answers the whole window in Spotify, Chrome and other Chromium/Electron apps, so every point was refused and the click ended in numbers. The control under the point now comes from the snapshot the click already took; a window with no controls at all (WhatsApp) is clicked at the point itself; password fields are still refused.
- **His call:** vision right after the names miss. Other windows: uia → vision → ocr → meaning → numbers. Chrome: page → chrome_ui → vision → model → numbers.
- **A half-built Chromium tree** (Spotify: 4 controls, then 159) is asked again on a miss.
- **Dictation kept typing** "Stop dictation mode.", "End session." and "Stop.": all three are stop phrases now.

Seen working live: Spotify shuffle (UIA, after the re-ask), three vision clicks (1.9–2.5 s a rung on battery, over the 1.5 s budget: retime plugged in), "open Notepad and type …" (STT missed a two-word "type hi" first), dictation, two "where is" rings, "show numbers". **Not good enough:** he says vision still can't see icons in his other apps (wrong rings). That is F8's job. Left here: the rest of F4b's demo, F5's live script, the soak, `nova latency --check`, docs, the tag.

Why this stage exists: F4b (#42), F5 (#43) and F6 (#44) were merged without their live runs, his call each time. Until they run, nobody has seen one-command mode, the latency budgets or vision work on his laptop with his voice.

## What is already there (`main` @ `c0b8c45`, 2026-12-11; find things by name)
- **One command per trigger** (F4b): the name, a tap or a hold gives one command; the island closes 1.5 s after it; the 8 s follow-up window carries a run. Always-listening is on in his `config/settings.local.yaml` (safe Tier 0 only, hidden until accepted). The talk code is dormant behind `Machine(talks=True)`.
- **Budgets** (F5): `config/latency_budgets.yaml`; `nova latency --since <time> --check` exits non-zero when a path with ≥ 5 samples is over its p95. Rows include `tier 0` 500, `tier 1 GPU` 1200, `click` 1500, `native click` 1000, `click rung vision` 1500, `dictation segment` 1000.
- **Vision** (F6): `llm.vision: true` as shipped; `nova/brain/eyes.py` (`LONG_SIDE` 1024). The projector loads with the planner (~0.9 GB more VRAM, first look after a start ~1.2 s). GPU only: on the CPU it says "Vision needs the GPU: say “show numbers”".
- **The health line** (F2, `nova/health.py`): CPU, memory, decodes, hook, mic and brain in `nova.log` once a minute.
- **Self-test:** `uv run python extension/test/selftest.py [--llm]` drives the real brain against a local test page through its own pipe; his Chrome can stay open.

## Decided: run it this way
1. **Speakers:** the laptop's own speakers or headphones, never the monitor's (HDMI) speakers. The laptop mic hears those as nonstop speech (GOTCHAS).
2. **Order, riskiest first:**
   1. **F6's demo** (3 min): vision has never been seen live.
   2. **F4b's demo** (~8 min): one command per trigger.
   3. **F5's live script** (~12 min): 15 core lines and 7 extras, one command per line.
   4. **The soak** (30 min): plugged in, a podcast or video on the laptop speakers, a "Nova, …" every ~5 min, his normal work.

   Write down the start time of each run for `--since`.
3. **Pass bars** (no new ones):
   - **F6:** "click the shuffle button" rings the spot, then clicks the right control. "where's the settings gear?" rings without clicking. A page name is answered by the page-map rung, not vision. "show numbers" still works. A wrong ring that the guards stop from clicking counts as a miss, not a failure of the stage: write it down.
   - **F4b:** the five items in its "Live demo proves".
   - **F5:** its gate: core 15/15; each extra works or is listed under "Doesn't yet" with its cause.
   - **The soak:** F5's Decided 2: every command acts; hook `late` = 0 and `reinstalls` = 0; RSS growth ≤ 50 MB; decode-s per minute at F2's level; 0 actions without a trigger.
   - **Numbers:** `nova latency --since <first start> --check` green.
4. **A failure:** stop and show him the line and the trace (times and verdicts, no words). Fix the cause on the branch, test first, then rerun that line and the core script. No new features, and no loosening a budget to pass (F4b's risk: `tier 1 GPU` was 1,358 ms in sessions against 1,200).
5. **Watch for the open items:**
   - a one-word clause that made the model press `media:play` (F4, on HDMI speakers);
   - "Nova" said in passing still brings the island up;
   - vision's first look after a start, and VRAM with the projector loaded next to Chrome.
6. **Docs say what's true:**
   - AGENTS.md: the 07c–07e rows (the extras' results) and the fix-track row (F7's results).
   - README: the numbers table from the one-command runs (today's rows are from talk sessions, Dec 9–10), and vision's live numbers.
   - `docs/prompts/fix/README.md` and `docs/prompts/README.md`: the track is done.
   - GOTCHAS: anything new the runs found.
7. **Tag `stable-2026-12`** on `main` after the merge, annotated, with the gate table in its message. Ask him before pushing the tag.

## Probe first
- a. `nova latency --since 2026-12-10T18:30 --check`: which one-command paths already have ≥ 5 samples from his own use since F4b merged, and how near their budgets they are.
- b. Idle with vision on: one health line, VRAM with the planner and projector loaded and Chrome open, and the brain status (vision needs the planner on the GPU).
- c. `uv run pytest` and the self-test (`--llm` too) on `main`, before any run.

## Build
1. Probes. Ask him once for the runs (they take focus, send keys and play audio), then run them in the order above, him speaking.
2. Fixes, only for what a run broke, each with its test first.
3. Docs.
4. PR → CI green → his admin merge → tag.

## Verify yourself
- `uv run pytest` green on his laptop and on CI.
- `nova latency --since <first start> --check` green.
- No transcripts in the report, the PR, commits or docs. Never print `nova.log` `command '...'` lines: filter to times and verdicts.

## Live demo (Bhavya)
The runs above are the demo. Pass → merge → tag.

## If usage runs short
Stop after any of these:
1. F6's and F4b's demos, with results written down.
2. F5's live script.
3. The soak. It needs him and 30 min, so it can be the next session.
4. Docs, merge and the tag.

Commit as you go; close with `fix F7: live runs`. Report the gate table: each run, pass or fail, and the latency rows against their budgets.
