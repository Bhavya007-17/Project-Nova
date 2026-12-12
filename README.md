<div align="center">

# Nova

**Talk to your Windows laptop. It does it at hand speed — entirely on your machine.**

A Dynamic-Island pill at the top of the screen that listens, understands loose phrasing, and acts:
apps, windows, tabs, web pages, Canvas, dictation. No cloud, no API keys, $0.

![Windows 11](https://img.shields.io/badge/Windows-11-0078D4?logo=windows11&logoColor=white)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Local first](https://img.shields.io/badge/100%25-local-2ea44f)
![Cost](https://img.shields.io/badge/cost-%240-2ea44f)
![Status](https://img.shields.io/badge/status-07e%20built%2C%20fix%20track%20at%20F7-orange)
[![tests](https://github.com/Bhavya007-17/Project-Nova/actions/workflows/tests.yml/badge.svg)](https://github.com/Bhavya007-17/Project-Nova/actions/workflows/tests.yml)

<img src="docs/images/island.gif" alt="The Nova island: listening, a confirm, dictation, background jobs" width="800">

</div>

---

## Why Nova

Voice assistants are either cloud services that are slow and send everything you say off your machine, or rigid
command lists you have to memorize. Nova is neither:

- **Hand-speed.** The target is how long you'd take by hand: obvious commands start in ~0.3 s.
- **Loose phrasing.** "Fusion on the left, Claude on the right" works without a phrase list. A small local LLM handles
  what the fast path misses.
- **Asks instead of guessing.** Unsure? It shows a question with numbered choices in the island. Risky? It confirms first.
- **Local and free.** Speech-to-text, understanding, dictation cleanup and every action run on your laptop.
- **Light.** Idle Nova is a mic plus a voice-activity detector (~2 % of one core). The LLM loads on demand and unloads
  after 10 min unused (or stays warm while plugged in: `llm.keep_alive: plugged`), and moves to the CPU when a
  GPU-heavy app like Autodesk Fusion needs the VRAM.

## Features

### Listens the way you want
Hold the Copilot key (or Ctrl + Alt + N) while you say a command, tap it and then say one, say "Nova, …", or turn
always-listening on for plain, safe commands like "open Chrome". Each trigger gives one command; the island shows it,
does it and closes 1.5 s later. For 8 s after a command the next one needs no name, so a run of commands needs it
once. Live words show while you speak.

<img src="docs/images/listening.png" alt="Listening: waveform and live words" width="640">

### Does things, step by step
Opens, switches, closes and arranges apps; snaps and maximizes windows; manages tabs; types; presses keys; controls
volume and media; runs web searches. Each step shows in the island as it runs.

<img src="docs/images/acting.png" alt="Acting: Chrome, Canvas, Thermo, HW 5" width="640">
<img src="docs/images/done.png" alt="Done: Opened HW 5 – Thermo" width="640">

### Exact clicks on web pages, and Canvas
A Chrome extension maps the page's real elements (no screenshots): "press the submit button",
"type physics into the search box", "scroll to the comments". Canvas is read from your own logged-in tab:
"what's due today", "open my assignment for today".

### Clicks things in any app, even with no name
Outside Chrome, UI Automation finds controls by name; "show numbers" tags everything clickable and "show grid" reaches
any pixel. A control with no usable name (an icon-only button) gets a look from the local model's own vision as a last
try before numbers: a ring shows on the spot first, and it never clicks into a password field. It's on by default but
right only about 2 times in 3 on the reference laptop's screens (below the 85 % bar; `llm.vision: false` turns it off).
"Where's the settings gear?" rings the spot without clicking.

### Asks when it isn't sure
<img src="docs/images/clarify.png" alt="Clarify: Which Chrome? with four numbered choices" width="640">

### Confirms anything risky
Send, submit, delete, buy and post always wait for a yes: say it, click it, or press Enter (Esc = no).

<img src="docs/images/confirm.png" alt="Confirm: Submit HW 5 – Thermo on Canvas? No / Yes" width="640">

### Dictation
Double-tap the Copilot key (or say "type this …") and clean text lands at the cursor sentence by sentence: fillers
removed, "scratch that" and "new paragraph" understood, self-corrections applied, spacing and capitals fitted to the
text already there. Works in Notepad, Word, Electron apps, Chrome and Google Docs ("open a Google Doc and type this").

<img src="docs/images/dictating.png" alt="Dictating: orange ring and the last sentence typed" width="640">

### Plain-language errors
<img src="docs/images/error.png" alt="Error: Couldn't find a window called the thing, with Try again / Show me" width="640">

### Coming next (UI ready, shown with demo data)
| Learned skills ⚡ and "Show me?" teaching (Stage 08) | Handoff to Claude / ChatGPT with job chips (Stage 09) |
|---|---|
| <img src="docs/images/skill.png" alt="Skill ran" width="400"><br><img src="docs/images/teaching.png" alt="Recording a skill" width="400"> | <img src="docs/images/chips.png" alt="Job chips" width="400"><br><img src="docs/images/passthrough.png" alt="Claude voice mode passthrough" width="400"> |

## How it works

```mermaid
flowchart LR
    MIC[Mic] --> VAD[Silero VAD]
    VAD --> STT[Parakeet TDT 0.6B<br/>int8 ONNX, CPU]
    KEY[Copilot key / chord] --> TRG
    STT --> TRG[Triggers + gate<br/>state machine]
    TRG --> T0[Tier 0<br/>fast patterns ≤ 5 ms]
    T0 -- missed --> T1[Tier 1<br/>local LLM, llama-server]
    T0 --> PLAN[Plan]
    T1 --> PLAN
    PLAN --> RISK{Risk check}
    RISK -- risky / unsure --> ISL[Island:<br/>confirm / ask]
    RISK -- safe --> EXE[Executor]
    ISL -- yes --> EXE
    EXE --> WIN[Windows hands<br/>Win32, UI Automation]
    EXE --> EXT[Chrome extension<br/>native messaging]
    EXE --> DIC[Dictation<br/>text at the cursor]
    EXE --> ISL
```

- **Speech:** Silero VAD finds speech; NVIDIA's Parakeet TDT 0.6B v3 (int8, onnx-asr) transcribes it on the CPU.
- **Understanding:** Tier 0 handles obvious commands with patterns and the Start-menu app catalog (sound-alike names
  like "Claire" → Claude are offered as a question, never acted on blindly). Anything else goes to Tier 1: qwen3.5:4b
  on the GPU, or qwen3.5:2b on the CPU when VRAM is tight, with schema-forced JSON plans that are validated before
  anything runs. Nova starts the llama-server that ships with Ollama on the model files Ollama already pulled, so
  nothing on a request's path calls the Ollama app and it doesn't have to be running.
- **Hands:** Win32 + UI Automation for apps, windows, keys and text; a Manifest V3 Chrome extension over native
  messaging (a named pipe, no TCP port) for web pages. A click climbs a ladder and stops at the first answer: the page
  map or UI Automation → the model picks among named rows → the model looks at the window (qwen3.5:4b's own vision
  projector, GPU only) → numbers.
- **Island:** PySide6 / Qt Quick, click-through, never steals focus, hidden from screenshots and screen shares.

Full design: [`docs/SPEC.md`](docs/SPEC.md).

## Quick start

**Needs:** Windows 11 · [Git](https://git-scm.com/) · [uv](https://docs.astral.sh/uv/) ·
[Ollama](https://ollama.com/download/windows) · Chrome · ~6 GB of disk for models. An NVIDIA GPU makes the LLM path
faster but isn't required.

```powershell
git clone https://github.com/Bhavya007-17/Project-Nova.git
cd Project-Nova
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1   # deps, models, LLMs, Chrome bridge, doctor
```

Then load the Chrome extension once: `chrome://extensions` → **Developer mode** → **Load unpacked** → the repo's
`extension` folder. Start Nova:

```powershell
uv run nova            # tray app; the island appears when you talk
.venv\Scripts\novaw.exe   # the same tray app without a console window
```

To start Nova at login, put a shortcut to `.venv\Scripts\novaw.exe` (start in: the repo folder) in your Startup
folder (`Win + R` → `shell:startup`). That's how it runs on the reference laptop. Only one Nova runs at a time:
quit it from the tray before starting another.

No Copilot key? Use the chord **Ctrl + Alt + N** (hold or tap, same as the Copilot key), or just say "Nova, …".

### Try it
| Say | Nova |
|---|---|
| "Open Spotify" / "close Chrome" / "switch to Claude" | opens, closes, switches apps |
| "Fusion on the left, Claude on the right" | arranges windows side by side |
| "New tab" / "go to the YouTube tab" / "go back" | tabs and navigation |
| "What's due today?" | reads your Canvas and answers in the island |
| "Press the blue button" / "scroll to the comments" | exact clicks on the current page |
| "Pause the music" / "volume 30" | media and volume |
| "Open a Google Doc and type this: …" | a new doc, your words land cleaned up |
| *double-tap Copilot* | dictation into whatever has the cursor |

No mic handy? `uv run nova say "fusion on the left, claude on the right"` runs the whole brain on typed text
(`--dry` shows the plan without doing it).

## Commands

| Command | What it does |
|---|---|
| `uv run nova` | tray app (the default) |
| `uv run nova doctor` | checks the laptop: mic, GPU, Ollama, models, Chrome, keyboard hook… |
| `uv run nova listen` | live transcription with timings (`--wav file` replays audio, `--gate` shows trigger verdicts) |
| `uv run nova island --demo [scene]` | every island state with fake data |
| `uv run nova say "<text>"` | run a command from text (`--dry`: plan only) |
| `uv run nova eval` | intent accuracy, false actions and Tier 1 latency on `docs/eval/intents.yaml` |
| `uv run nova latency` | p50 / p95 per command type from your own logs (`--since <time>`; `--check` fails a path over its budget in `config/latency_budgets.yaml`) |
| `uv run nova bench-stt` / `bench-llm` | speech-to-text WER; candidate local LLMs × GPU / CPU / Arc |
| `uv run nova record-screens` / `bench-vision` | click ~40 things in your apps once, then score local vision on those screens (kept on your laptop) |
| `uv run nova numbers` / `rows` | what "show numbers" tags on a window; the rows the model would pick from |
| `uv run nova keys --probe` | what the Copilot key sends |
| `uv run nova chrome --install` | registers the extension's native-messaging host |
| `uv run pytest` | unit tests (3,100+) |

## Configuration

Everything is in `config/`, reloaded within a second of saving:

- `settings.local.yaml` — wake name, triggers, fallback chord, mic, LLM models and device, keep-alive, vision on or
  off, whether logs keep transcripts, dictation cleanup. Your own copy, git-ignored: the first run makes it from the shipped
  `settings.yaml` (the defaults), so edit `settings.local.yaml` and leave `settings.yaml` alone. The tray's
  "Open settings" and `nova doctor` name it.
- `aliases.yaml` — short names for apps and sites ("canvas" → your Canvas URL, "fusion" → Autodesk Fusion).
- `vocab.yaml` — names speech-to-text should spell right.

Local data stays local: `logs/traces.jsonl` (timings and commands per utterance), `data/` (app catalog, dictation
history), `models/`. All git-ignored.

## Numbers

Measured on the reference laptop (Core Ultra 9 285H, RTX 5070 Laptop 8 GB) in the fix track's live demos
(Dec 9–10, 2026; every command inside a talk session), in ms from the end of speech
(`uv run nova latency --since 2026-12-09T14:00 --check`; budgets in `config/latency_budgets.yaml`):

| Path | First action p50 | p95 | Done p50 | p95 budget |
|---|---|---|---|---|
| Tier 0 (no AI), 43 commands | 361 | 414 | 398 | 800 |
| Tier 1 local LLM on GPU, 13 commands | 972 | 1358 | 1053 | 1500 |
| Click in Chrome (page map → Chrome's controls → model), 8 commands | 462 | 1331 | 833 | 1500 |
| Speech → final text, 2250 utterances | 354 | 468 | | |

Dictation segment lands 79 ms p50 / 359 ms p95 after the pause (21 segments, November).
Intent eval (`nova eval`): **95.8 %** plans correct (251 / 262); **0 false actions** behind the follow-up gate.
Island: key press → first frame 10–19 ms. Idle (no speech): ~1.7 % of one core, 0.8–0.9 GB. 57 min of a podcast on the laptop
speakers: ~12 % of one core, 2.2 s of decoding per minute, no keyboard-hook misses.
Vision (`nova bench-vision`, 40 pictures of the reference laptop's own apps): 67.5 % of its points land on the right control at 1024 px,
p50 1,111 / p95 1,313 ms a look on the GPU; the projector adds ~0.9 GB of VRAM. Since fix F4b each trigger gives one
command (no talk sessions); its live numbers come with fix F7.

## Roadmap

| Stage | Feature | Status |
|---|---|---|
| 00 | Tray app, `nova doctor` | ✅ |
| 01 | Ears: mic → VAD → Parakeet → text (~0.4 s) | ✅ |
| 02 | Triggers: Copilot key, "Nova …", always-listening, follow-up window | ✅ |
| 03 | The island | ✅ |
| 04 | Windows hands + Tier 0 | ✅ |
| 05 | Local brain (Tier 1 LLM, asks when unsure) | ✅ |
| 06 | Chrome extension + Canvas | ✅ |
| 07 | Dictation | ✅ — *except the AI misheard-word fix* |
| 07a | Fast + hearing: reacts every time, loose requests in about a second | ✅ — *built and measured; live demo open* |
| 07b | Talk sessions: open the mic once, talk naturally, each clause acts | ⏸ — *built, then switched off in fix F4b: one command per "Nova" or key, the island closes after it* |
| 07c | Control anything: scroll PDFs, click by name or number, grid, camera, screenshot | ✅ — *built; live demo in fix F7* |
| 07d | Guide + loop: click by meaning, "show me how" rings, "do it for me" | 🟡 — *built; the loop gets about half its steps right in `nova eval --tasks`; live demo in fix F7* |
| 07e | Rewrite: selected text rewritten in place ("make this more formal") | ✅ — *built; live demo in fix F7* |
| 07f | Dictation context: misheard names fixed from what's around the cursor | ⏳ — *after the fix track* |
| Fix | F1–F7: make Nova fast and hearing again, one command per trigger, clicks that land, local vision | 🟡 — *F1–F6 merged; F7 (the live runs) next, then the `stable-2026-12` tag* |
| 08 | Teach + learn: "Show me?", auto-learned shortcuts ⚡ | ⏳ |
| 09 | Handoff to the Claude / ChatGPT apps, voice mode, done notifications | ⏳ |
| 09a | Talk back: spoken answers (off by default), stops the moment you say so | ⏳ |
| 09b | Integrations: local MCP servers with spoken shortcuts ("note that …") | ⏳ — *after the fix track* |
| 10 | Safety + polish: central risk audit, settings panel, start with Windows, crash watchdog | ⏳ |
| 11 | Speed + soak: every latency budget met, stable all day | ⏳ |
| 12 | Optional: Todoist / Notion / Calendar hooks, Nova as an MCP server | ⏳ |

**Not implemented yet, in detail:**
- **AI text fix (dictation).** The local model should fix misheard words ("meat" → "meet") after a sentence lands.
  The code, schema and divergence guard exist (`nova/dictation/cleanup.py`, unit-tested), but it doesn't work live
  yet: 0 of 1 live attempts landed.
- **Teach + learn** (Stage 08). Anything the LLM does successfully becomes an instant shortcut; anything Nova can't do,
  you show it once (it records Chrome and native steps with your narration) and it replays next time.
- **Handoff** (Stage 09). "Put my homework for today on Claude", "ask ChatGPT …", "on Claude, turn on voice" — through
  the desktop apps, with a toast when the answer is ready.
- **Safety + polish** (Stage 10). Settings panel, start with Windows from Nova itself (today you add the Startup
  shortcut above), crash watchdog.
- **Speed + soak** (Stage 11). Every budget in `config/latency_budgets.yaml` met over real use, and a 2-hour
  always-listening soak with zero risky false actions (fix F7 runs a 30-min one first).
- **Vision that's right more often.** No local model that fits next to the planner reached 85 % on the reference laptop's screens
  (qwen3.5:4b's projector 67.5 %, MAI-UI-2B 75 %; table in [`docs/DEPS.md`](docs/DEPS.md)). Chrome's toolbar and
  Spotify are the usual misses.
- **Portability.** Built and measured on one laptop. Needs testing on machines without a Copilot key, without an
  NVIDIA GPU, at other display scales and with multiple monitors. Chrome is the only browser with page actions today.

## Built with AI agents

Nova is built stage by stage with Claude Code: each stage is a prompt in [`docs/prompts/`](docs/prompts/), done in its
own session, demoed live, then committed. The December fix track has its own prompts in
[`docs/prompts/fix/`](docs/prompts/fix/). The agent guide is [`AGENTS.md`](AGENTS.md) (Claude Code reads it via
[`CLAUDE.md`](CLAUDE.md)); measured facts that saved days are in [`docs/GOTCHAS.md`](docs/GOTCHAS.md).

## Project layout

```
nova/            the app: speech, triggers, island, brain (tier 0 / tier 1), actions, chrome, dictation
extension/       Chrome extension (MV3) + native-messaging host + self-test
config/          settings.yaml (shipped defaults), settings.local.yaml (yours), aliases.yaml, vocab.yaml
docs/            SPEC.md, stage prompts, DEPS.md, GOTCHAS.md, intent eval, images
scripts/         setup.ps1, get_models.py, island_screenshots.py
tests/           unit tests for the pure logic
fixtures/        phrasing fixtures (voice recordings stay private and local)
```

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md): setup, picking a stage, branches and pull requests (`main` is protected,
one approval + green CI).

## Team

- **Bhavya Dosi** — [@Bhavya007-17](https://github.com/Bhavya007-17) (owner)
- **Nischay Rawat** — [@nischayrawat17](https://github.com/nischayrawat17)
- **Shaashwat Mishra** — [@shaashwatmishra203-creator](https://github.com/shaashwatmishra203-creator)

## Acknowledgements

[Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) by NVIDIA (CC-BY-4.0), as ONNX via
[onnx-asr](https://github.com/istupakov/onnx-asr) ·
[Silero VAD](https://github.com/snakers4/silero-vad) (MIT) · [Ollama](https://ollama.com) ·
[Qwen 3.5](https://huggingface.co/Qwen) · [PySide6 / Qt](https://doc.qt.io/qtforpython-6/) ·
[ONNX Runtime](https://onnxruntime.ai).

No license has been chosen yet, so all rights are reserved by the authors.
