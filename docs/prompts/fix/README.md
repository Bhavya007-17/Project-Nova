# Fix track (December 2026): make Nova work again

Nova got slow and stopped hearing him after 07a–07e. `DIAGNOSIS.md` (next to this file) has the measured causes from his laptop's logs, Nov 2–28. These stages fix them before any new feature. Each one fits in one Claude Code session.

**Status (2026-12-13):** F1 (PR #36), F1b (#38), F2 (#39), F3 (#40) and F4 (#41) are merged, each after its live demo; #37 put talk sessions back on the usual island faces. F4b (#42) turned talk sessions off: one command per name or key. F5 (#43) is closed without its live runs, his call: `config/latency_budgets.yaml` and `nova latency --since <time> --check` are built and green on the demo traces, and the docs are true. F6 (#44) is merged without its live demo: no model reached the 85 % bar (qwen3.5:4b's projector 67.5 %, MAI-UI-2B 75 %), and he turned vision on anyway with the 4B's projector at 1024 px. F8 (`fix/f8-see-any-app`) is closed without a new vision approach (zoom, marks and snapping all missed the bar); it ships icon names the way he says them and a sleep fix. **Next: F7** (`F7-live-runs.md`): the rest of its runs: the 30-min soak with commands, F5's live script, F4b's demo and F6's demo, then the `stable-2026-12` tag. Open from F4: a one-word clause once made the model press `media:play`.

## Bhavya's decisions: settled
- **Base:** `main` @ `5862457` (F1 + #37). `stage-01a-eval-layout`, `mac_shaashwat_test` and `docs/next-stage-prompts` are parked. Don't merge, cherry-pick or follow them in this track.
- **Copilot key = his "e" key.** His E key is broken, and `Documents\AutoHotkey\copilot-to-e.ahk` (in Startup) types "e" from the Copilot key. Nova never uses or swallows it (`triggers.copilot_key: false`). Nova's key is the chord (`ctrl+alt+n`; he can change it in settings).
- **Laptop mic only** (`audio.device: Microphone Array`).
- **Always-listening on** (F4b, 2026-12-10; was off): with no name only safe Tier 0 commands run, and the island shows nothing until one is accepted.
- **One command per trigger, no talk sessions** (F4b, 2026-12-10; F3 had every trigger open one): "Nova, <command>", "Nova" then a command, a key tap or a key hold each give one command, and the island closes 1.5 s after it. The 8 s follow-up window carries a run of commands. The talk code is dormant until a cleanup stage removes it.
- **Other apps keep their volume** (F4b): the laptop's own speakers don't drown him; F4's turn-down ran only for talks.
- **The model stays loaded while the laptop is plugged in** (`llm.keep_alive: plugged`, F1). It steps aside when the GPU fills up. On battery it unloads after 10 min.
- **All of 07c, 07d and 07e stays on.**
- **Vision is on (F6, 2026-12-11):** local only, the last rung before numbers, GPU only. `qwen3.5:4b`'s own projector in the same llama-server at 1024 px (`llm.vision: true` as shipped): 67.5 % of his 40 screens, p95 1,313 ms, below the 85 % bar; he took it anyway. MAI-UI-2B was benched (75 % at best, no better on controls with no name) and deleted. Table in `docs/DEPS.md`.
- **Model:** `qwen3.5:4b` stays the brain: 94.9 % of his phrasings in his bench (`docs/DEPS.md`), against 62.4 % for `qwen3.5:2b` and `gemma4:e2b` and 86.1 % for `qwen2.5:7b`. Warm p50 469–498 ms through Ollama 0.40.19's llama-server (F1). One model: F6's bench found no second one worth its VRAM.

## His settings
His choices above are in his own settings file, not in git:
- **Before F1b** they were uncommitted edits in `config/settings.yaml`. If an old branch still shows edits there, they are his: never commit them, never reset them.
- **Since F1b (PR #38)** they live in `config/settings.local.yaml` (git-ignored). `config/settings.yaml` goes back to being the shipped defaults.

## Order
| File | Fixes | The live demo proves |
|---|---|---|
| `F1-brain.md` | **Done** (PR #36): the brain without the Ollama app, one brain status, warm while plugged in, the VRAM watch | |
| `F1b-loose-ends.md` | **Done** (PR #38): F1's open items: "warming up" on every wake, slow failures in cleanup and rewrite, the GPU-or-CPU edge cases, the 17 s CPU first answer; his settings out of git; Nova at login | Nova is running after a reboot, and loose commands never show "Warming up…" while plugged in |
| `F2-ears.md` | **Done** (PR #39): background audio decoded nonstop, prefetch on chatter, the hook dropped under load, mic surprises | A podcast plays for 10 min, then "Nova, …" works the first time; the Copilot key still types "e" |
| `F3-sessions.md` | **Done** (PR #40): holds open sessions too; chatter does nothing and asks nothing; dictation inside a session; the 07b context mix | A 2-minute session with chatter in the middle |
| `F4-clicks.md` | **Done** (PR #41): "forty hours" vs "40 hours"; the slow UI Automation detour in Chrome | Clicks in Chrome land in ≤ 1.5 s |
| `F4b-one-command.md` | **Done** (PR #42; its demo runs in F7): sessions off, his call after F4: the island stayed up and showed everything said in the room | 5 min of music and talk with no words on the island; "Nova, open Notepad and type hi" is one command; a run of commands needs the name once |
| `F5-gate.md` | **Closed** (PR #43; live runs moved to F7, his call): stages merged without their live demo | 30-min soak + live script + docs + a stable tag |
| `F6-eyes.md` | **Done** (PR #44; its demo runs in F7): things on screen with no name to click; vision on below the bar, his call | "click the shuffle button", "where's the settings gear?" |
| `F7-live-runs.md` | **Paused** (2026-12-11, his call, after its first runs found 4 faults, fixed on `fix/f7-live-runs`): the live runs F4b, F5 and F6 merged without; fix only what they break; tag `stable-2026-12` | F6's demo, F4b's demo, F5's live script, the 30-min soak, `nova latency --check` green |
| `F8-see-any-app.md` | **Closed** (2026-12-13, his call after the bench): zoom, marks on a local icon finder and snapping all missed the 85 % bar with qwen3.5:4b, so the vision rung is unchanged; shipped instead: the names rung reads icons the way he says them, and the model can't put Nova to sleep | Icon clicks in the apps he names, Spotify repeat, WhatsApp icons |

F1 → F6 are merged and F8 is closed. Next: the rest of F7's runs and the tag.

**After the track:** the main track resumes (`docs/prompts/README.md`). 07f (dictation context) and 09b (integrations) were added on 2026-12-02. Both wait for the `stable-2026-12` tag (F7). The dormant talk code goes in a cleanup stage about a week after F4b.

## Running a stage
1. PowerShell in `C:\dev\nova`, run `claude`, then `/clear`.
2. Use one plain session. No Foreman, no sub-agents, no worktrees: 07b–07e lost the thread over dozens of context compactions.
3. Paste this (replace `F7-live-runs` with the stage's file name):
   ```
   Read CLAUDE.md, docs/SPEC.md, docs/GOTCHAS.md, docs/prompts/fix/README.md and docs/prompts/fix/DIAGNOSIS.md, then docs/prompts/fix/F7-live-runs.md. Before writing code:
   1. Open every file the prompt names. Check each "What is already there" line against today's code and list what moved.
   2. Do the prompt's "Probe first" on this laptop and show me the numbers.
   3. Write the plan: files, order, the tests you write first, what you measure before and after, and anything in the prompt you think is wrong (say why).
   Wait for my OK. Then build on the stage's branch from origin/main, tests first, committing as you go. If the prompt turns out wrong halfway, stop and tell me instead of working around it. Stop when the stage is done and report: Works / Doesn't yet / Numbers / Risks for next stage.
   ```
4. Do the live demo at the bottom of the stage file. When it works: PR → CI green → his approval (or his admin merge) → merge. Pull `main` on the laptop before the next stage.
5. Out of usage mid-stage: `Continue docs/prompts/fix/<file> from where it stopped — check git status and the last report first.`

## Rules for this track
- Find code by name, not line number. "What is already there" was read from `main` @ `5862457` on 2026-12-02.
- "Decided" is settled: build it that way, and if it looks wrong, say so in the plan. "Check" means it was reasoned, not measured: measure it on the laptop and write the answer into `docs/GOTCHAS.md`.
- Measure before and after every change: `nova latency`, the health line (from F2 on), and the stage's own probe.
- Nothing on a request's path may call Ollama (`:11434`). F1 made the brain independent of the app; keep it that way.
- Nova runs from this checkout. Before a live demo: Quit Nova from the tray, then start `.venv\Scripts\novaw.exe` (from F1b on, it also starts at login).
- `uv run pytest` passes on his laptop as well as on CI. A failure is never "just his settings" (from F1b on, his settings can't touch the tests).
- No transcripts in tests, fixtures, reports, PRs or commits. His logs, `fixtures/command-set/` and any screens he records stay on the laptop.
- Ask once before anything that takes focus, sends keys, plays audio, or downloads more than 50 MB.
- No new runtime. A new dependency needs one line in `docs/DEPS.md` and must be under ~50 MB, or ask first.
- Generic code paths, no per-phrase branches. Word lists are seed data in config/data files.
- "If usage runs short" gives the order to stop in. Every stop leaves a working demo.
