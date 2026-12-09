# Fix F1b: F1's loose ends

**Read:** CLAUDE.md, SPEC §7.4, §15, §17; GOTCHAS "Local LLM (Ollama 0.30–0.40)"; DEPS (llama-server); `F1-brain.md` (what F1 was asked). Needs F1 (merged, PR #36).
**Goal:**
- The brain has no rough edges left from F1: no "Warming up…" on every wake and no slow failure in dictation or rewrite when the brain is offline.
- No 17 s first answer after the GPU fills up or frees up.
- His settings stop living in a tracked file.
- Nova starts at login.

**Branch:** `fix/f1b-loose-ends` from `origin/main` (`5862457`).
- His settings are uncommitted edits in `config/settings.yaml`, so `git switch` refuses: `git stash push config/settings.yaml`, create the branch, `git stash pop` (his hunks don't overlap #37's).
- The first commit is the prompt docs that were edited on the laptop but not committed (`docs/prompts/fix/`, `docs/prompts/README.md`, `07f-…`, `09b-…`, `09-…` to `12-…`): `docs: fix track after F1; stages 07f + 09b`.

F1's report (2026-12-02, on AC, Ollama 0.40.19, llama-server 1.0.0-dev `52f6e0247`):
- **Tier 1 with the Ollama app quit:** p50 490 ms, p95 592 ms, 0 Ollama calls.
- **The 4B, cold:**
  - ready in 2.4–3.0 s with `-lm dio -fit off`, first answer 4.0–4.4 s;
  - a start on AC with `plugged`: loaded and the prefix read in 4.2 s.
- **The 2B on the CPU, cold:** ready in 2.0 s, then ~17 s reading the static prefix (~22 s on 0.30.10). Warm: 1.0–1.2 s.
- **VRAM:** the 4B takes ~2.99 GB. 4.27 GB stays free with it loaded and nothing else. Fusion takes only ~0.45 GB next to it.
- **Open items in that report:**
  1. Dictation cleanup and rewrite don't check the brain status. While it's offline, each fails after ~0.25 s.
  2. GPU model not pulled but the CPU model is → the status says ready, and every GPU request fails.
  3. After the VRAM watch unloads the GPU model, the next request pays the CPU prefix read (17–22 s).
  4. `plugged` on AC means "24h": after a day without a request the model unloads.
  5. Not measured on 0.40.19: a cold start on battery.
- **Seen in his log during #37:** the status goes "warming up" → "ready" on every wake, even with the model loaded.
- **F1's prompt was wrong about one thing:** it said `config/settings.yaml` is git-ignored. It is tracked, and it is also his live file. So:
  - his choices sit there as uncommitted edits;
  - `git switch` refuses while they're there;
  - `test_session_idle_s_default_and_range` fails on his laptop only (it checks that the tracked file equals `DEFAULT_YAML`). F1's session first blamed a real CI failure on that.
- **Nova doesn't start at login:** on Dec 2 it hadn't run since Nov 27.

## What is already there (main @ 5862457; find things by name)
- **Settings:**
  - `nova/paths.py`: `SETTINGS = CONFIG / "settings.yaml"`.
  - Every command reads it through `ConfigStore(paths.SETTINGS)`. The tray's "Open settings" opens `store.path`, and tray toggles write it (`ConfigStore.save_value`).
  - `ConfigStore.load()` writes `DEFAULT_YAML` when the file is missing. `build()` gives missing keys their defaults.
  - `.gitignore` already lists the personal files `CLAUDE.local.md` and `.claude/settings.local.json`.
- **`nova/brain/status.py`:**
  - `Status.loading()` reports "warming" while a load runs.
  - `assess()` says ready when any configured model is in the store (`Found.stored`).
- **`nova/brain/tier1.py`:**
  - `warm()` wraps every load in `self._loading()`, even when the model is resident. That covers `_preload` on the wake (`WARM_AGAIN_S` 60) and `keep_warm` when a talk opens.
  - `_ask()` gates on `Status.gate()` and counts as loading only when `not self._loader.resident(...)`. That's the pattern to copy.
- **`nova/brain/upkeep.py`:** one 15 s beat runs:
  - `Governor.squeeze()`: unload the idle GPU model when NVML free < `headroom_gb`;
  - AC / battery for `plugged`;
  - the status every 30 s.
- **`nova/governor.py`:**
  - `choose()`, `decide()` and `need_gb()` (the store's size).
  - `squeeze()` with `IDLE_S` 60. `REUSE_S` 120.
  - `llm.simulate_free_vram_gb` fakes free VRAM in `decide()` only, not in `squeeze()`.
- **`nova/power.py`:** `keep_alive_for("plugged", ac)` returns "24h" or "10m".
- **`nova/dictation/cleanup.py` `Cleaner` and `nova/brain/rewrite.py` `Rewriter`:**
  - Both are built in `Brain.__init__` without the status, and both call the model directly.
  - Cleanup has a rules-only path (`dictation.cleanup: false`).
- **`nova/brain/llama_server.py`:** `LlamaServer` runs one child process (`server_args`, `server_flags`) in a job object. This build also lists `--slot-save-path`; not used.
- **His Startup folder:** `Copilot to E.lnk`, `Ollama.lnk`, `Send to OneNote.lnk` and `Voicebar.lnk` (its target is gone). No Nova.

## Decided: build it this way
0. **Nova at login (no code; ask once).**
   - First, `nova doctor`'s "No-console run" row must be green. uv 0.11 makes `pythonw` a console exe (GOTCHAS).
   - Then put `Nova.lnk` in his Startup folder → `C:\dev\nova\.venv\Scripts\novaw.exe`, starting in `C:\dev\nova`.
   - Ask whether to delete `Voicebar.lnk`.
   - Stage 10 replaces this shortcut with the real setting.
1. **His settings out of git.**
   - `paths.SETTINGS` becomes `config/settings.local.yaml`; add it to `.gitignore`.
   - `config/settings.yaml` stays as the shipped copy, equal to `DEFAULT_YAML`; the test keeps checking that.
   - **First run without a local file:** copy `config/settings.yaml`. On his laptop that copy still holds his edits, so they carry over. If there's no shipped copy, write `DEFAULT_YAML`.
   - **Tests:** seeding from the shipped copy, seeding from `DEFAULT_YAML`, and an existing local file left alone.
   - **Once Nova on this branch has made his local file** and he has checked his values in it (ask): `git restore config/settings.yaml`, so the tree is clean before F2 changes that file. `nova doctor` names the file it read.
   - **Docs that name the file:** README, CONTRIBUTING, the AGENTS repo map, SPEC §17.
2. **No warming flicker.** `warm()` counts as loading only when the model isn't resident, or when a load is already under way. Test: a preload on a resident model publishes no status.
3. **Cleanup and rewrite check the status first.**
   - Offline → cleanup runs rules only (as with `cleanup: false`), and rewrite answers the offline note at once.
   - Pass them the same `Status` that Tier 1 has. Tests with a fake status.
4. **The status describes the model that will actually run.**
   - `Governor.choose()` never picks a device whose model isn't in the store (unless Ollama answers for it).
   - The status says "Brain ready (CPU only: qwen3.5:4b isn't pulled)" for that case. It's offline only when neither model is there.
   - Tests.
5. **The watch moves the model instead of leaving it cold.** Plugged in and on AC only; on battery, today's unload stays.
   - **GPU → CPU:** right after `squeeze()` unloads the GPU model, warm the CPU model in the background. Run its llama-server child at below-normal priority (~17 s of CPU).
   - **CPU → GPU:** when the CPU model is loaded and NVML says the GPU model fits with headroom on two beats in a row (30 s), warm the GPU model in the background. The CPU model goes once the GPU one is ready.
   - **When it never moves:** during a request or a talk session. There is only ever one model (non-negotiable 2); the child swap already guarantees it.
   - `squeeze()` reads `simulate_free_vram_gb` like `decide()` does, so the move can be shown without filling the GPU.
   - This is Stage 10's "Governor → Fusion" item, done early: 10 skips it.
   - **Tests** (fake NVML, fake clock):
     - the order of the moves;
     - the two-beat rule;
     - no move during a request or a session;
     - on battery, no move.
6. **`plugged` means plugged.** On AC, a resident model's keep-alive is renewed every 12 h (`keep_warm(only_if_resident=True)`). Test with a fake clock.

Not in this stage: saving the prompt cache to disk (`--slot-save-path`) so a CPU cold start skips its 17 s. Stage 11 can measure it.

## Probe first
- a. **Cold start on battery on 0.40.19** (3 runs, `-lm dio -fit off`): ready, and the first answer. He has to unplug once: ask.
- b. **The CPU warm at below-normal priority:**
  - Its wall time.
  - Whether the audio path keeps up while it runs: finals count and STT p95 from the traces, with a podcast playing (ask once). F2's health line doesn't exist yet.
- c. **VRAM in real use:** with Chrome playing YouTube, Fusion open and the 4B loaded, how close does free VRAM get to `headroom_gb`? He opens Fusion: ask.

## Build
Tests first. Order: 1, 2, 3, 4, 6, 5, then docs (GOTCHAS: the probe numbers and the move). Step 0 whenever he's at the laptop.

## Verify yourself
- `uv run pytest` passes on his laptop too.
- `nova doctor` shows the brain line, the settings file it read and the llama-server version.
- After a wake with the model warm, the log has no "Brain warming up" line.
- With `OLLAMA_MODELS` pointed at an empty folder:
  - dictation with cleanup on types the raw text at once;
  - "make this more formal" says the offline note at once.

## Live demo (Bhavya, 4 min)
1. Restart Windows. Nova is running when the desktop is up, and the tray tooltip says "Brain ready".
2. "Nova, make this window full screen". Wait a minute, then "Nova, open Notepad". Neither shows "Warming up…".
3. Add `simulate_free_vram_gb: 0.5` under `llm:` in his settings and leave Nova alone. Within about a minute (the watch waits for 60 s of idle) the log says "GPU needed elsewhere", and ~20 s later the CPU model is warm. "Nova, put Notepad on the left" answers in ~1–2 s. Remove the line: within a minute the log shows the GPU model back.
4. Tray → Open settings opens `config/settings.local.yaml` with his values. `git status` is clean.

## If usage runs short
Stop after any of these, with its demo line working:
1. Settings out of git.
2. No flicker + the cleanup / rewrite gate.
3. The status per device.
4. The keep-alive renewal.
5. The watch moves the model.

Commit as you go; close with `fix F1b: loose ends`. Report.
