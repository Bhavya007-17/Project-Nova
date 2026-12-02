# Fix track (December 2026): make Nova work again

Nova got slow and stopped hearing him after 07a–07e. `DIAGNOSIS.md` (next to this file) has the measured causes from his laptop's logs, Nov 2–28. These six stages fix them before any new feature. Each one fits in one Claude Code session.

## Bhavya's decisions (2026-12-01): settled
- **Base:** the code on his laptop: `stage-07e-rewrite` @ `1af1c6a`, which has the same tree as `main` @ `5299600`. `stage-01a-eval-layout`, `mac_shaashwat_test` and `docs/next-stage-prompts` are parked. Don't merge, cherry-pick or follow them in this track.
- **Copilot key = his "e" key.** His E key is broken, and `Documents\AutoHotkey\copilot-to-e.ahk` (in Startup) types "e" from the Copilot key. Nova never uses or swallows it (`triggers.copilot_key: false`). Nova's key is the chord (`ctrl+alt+n`; he can change it in settings).
- **Laptop mic only** (`audio.device: Microphone Array`).
- **Always-listening off.** Nova acts on "Nova …" or the key.
- **Every trigger opens a talk session:** "Nova", "Nova, <command>", a key tap or a key hold. There is no one-command mode.
- **The model stays loaded while the laptop is plugged in.** It steps aside when Fusion needs the GPU. On battery it unloads after 10 min.
- **All of 07c, 07d and 07e stays on.**
- **Vision is in (F6):** local only. The approach and model are picked by measuring on his own screens.
- **Model:** `qwen3.5:4b` stays the brain. His bench (2026-11-04, `docs/DEPS.md`): 94.9 % of his phrasings, against 62.4 % for `qwen3.5:2b` and `gemma4:e2b` and 86.1 % for `qwen2.5:7b`. It answers in ~0.44 s warm through llama-server. A second model comes only if F6's bench says so.

## Order
| File | Fixes | The live demo proves |
|---|---|---|
| `F1-brain.md` | Every loose request fails after 2 s whenever the Ollama app isn't running; 10 s cold starts; his settings | Loose commands work with the Ollama app quit, and again after 15 min idle |
| `F2-ears.md` | Background audio decoded nonstop, prefetch on chatter, the hook dropped under load, mic surprises | A podcast plays for 10 min, then "Nova, …" works the first time; the Copilot key still types "e" |
| `F3-sessions.md` | Sessions everywhere; non-commands stay quiet; dictation inside a session; the 07b context mix | A 2-minute session with chatter in the middle |
| `F4-clicks.md` | "forty hours" vs "40 hours"; the slow UI Automation detour in Chrome | Clicks in Chrome land in ≤ 1.5 s |
| `F5-gate.md` | Stages merged without their live demo | 30-min soak + live script + docs + a stable tag |
| `F6-eyes.md` | Things on screen with no name to click | "click the shuffle button", "where's the settings gear?" |

F1 → F5 in order. F6 only after F5 is merged.

## Running a stage
1. PowerShell in `C:\dev\nova`, run `claude`, then `/clear`.
2. Use one plain session. No Foreman, no sub-agents, no worktrees: 07b–07e lost the thread over dozens of context compactions.
3. Paste this (replace `F1-brain` with the stage's file name):
   ```
   Read CLAUDE.md, docs/SPEC.md, docs/GOTCHAS.md, docs/prompts/fix/README.md and docs/prompts/fix/DIAGNOSIS.md, then docs/prompts/fix/F1-brain.md. Before writing code:
   1. Open every file the prompt names. Check each "What is already there" line against today's code and list what moved.
   2. Do the prompt's "Probe first" on this laptop and show me the numbers.
   3. Write the plan: files, order, the tests you write first, what you measure before and after, and anything in the prompt you think is wrong (say why).
   Wait for my OK. Then build on the stage's branch from origin/main, tests first, committing as you go. If the prompt turns out wrong halfway, stop and tell me instead of working around it. Stop when the stage is done and report: Works / Doesn't yet / Numbers / Risks for next stage.
   ```
4. Do the live demo at the bottom of the stage file. When it works: PR → one approval → merge. Pull `main` on the laptop before the next stage.
5. Out of usage mid-stage: `Continue docs/prompts/fix/<file> from where it stopped — check git status and the last report first.`

## Rules for this track
- Find code by name, not line number. "What is already there" was read from `main` @ `5299600` on 2026-12-01.
- "Decided" is settled: build it that way, and if it looks wrong, say so in the plan. "Check" means it was reasoned, not measured: measure it on the laptop and write the answer into `docs/GOTCHAS.md`.
- Measure before and after every change: `nova latency`, the health line (from F2 on), and the stage's own probe.
- No transcripts in tests, fixtures, reports, PRs or commits. His logs, `fixtures/command-set/` and any screens he records stay on the laptop.
- Ask once before anything that takes focus, sends keys, plays audio, or downloads more than 50 MB.
- No new runtime. A new dependency needs one line in `docs/DEPS.md` and must be under ~50 MB, or ask first.
- Generic code paths, no per-phrase branches. Word lists are seed data in config/data files.
- "If usage runs short" gives the order to stop in. Every stop leaves a working demo.
