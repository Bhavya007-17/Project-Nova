# Gotchas

Hard-won facts from building Nova, measured on the reference laptop (see `AGENTS.md`). Each one cost real debugging
time. Read the section you're about to touch. **Found a new one? Add it here in the same PR** — agents' private
memories aren't shared, this file is.

## Windows input and focus
- **Copilot key** sends a real key-up (taps 112–190 ms, holds 1.0–1.4 s), so hold = push-to-talk works. F23
  auto-repeats ~30/s while held: ignore repeats. Events aren't marked injected.
- **Keyboard-hook budget (< 10 ms):** `SendInput` *inside* the `WH_KEYBOARD_LL` callback takes 4–20 ms (Windows runs
  every LL hook synchronously). Swallow the Win/Alt key-up after a trigger and replay mask-key + key-up from the hook
  thread's message loop instead. Swallowed keys never reach raw input, so the "hook dropped" watchdog counts only
  passed keys.
- **The hook holds up under speech load, not always at startup (fix F2).** Two 10-min runs of the real app with the
  STT busy (a talk WAV as the mic) and VK `0xE8` injected every 250 ms (9,600 events): 0 late and 0 reinstalls in the
  steady minutes, mean 58–80 µs, max 4–16 ms. One run had 1 late event and 2 reinstalls in the first 4 s after start,
  while the models loaded; the watchdog reinstalled and it stayed clean. His own log: 2 reinstalls in five weeks, both
  mid-session. A hook in its own process (`keyhost.py`) isn't needed for that; installing the hook after the models
  load would be the cheap next step if startup misses show up in use.
- **The island can never take focus** (it's `WS_EX_NOACTIVATE`; `SetForegroundWindow` fails). While it asks
  (confirm / clarify), the hook swallows Enter / 1–4 / Esc. Bringing *other* apps forward works with plain
  `SetForegroundWindow`; `nova/actions/native.activate` still escalates (unassigned VK `0xE8` → retry →
  `AttachThreadInput`) and each trace's `steps[].method` says which one worked.
- **Chrome's first UIA question lies:** the first `GetFocusedElement` on a fresh Chrome returns a Pane with
  `IsPassword` false; later ones say Edit + `IsPassword` true. Nova re-asks after 150 ms and treats unclear focus as
  unknown → asks before typing. Don't query UIA on every command (it turns Chrome's accessibility tree on): only before
  typing.
- **Synthesized Win+L does nothing** (Windows blocks it): lock with `LockWorkStation`. Print Screen isn't in Nova's
  key table yet.
- **Mic-in-use detection:** the registry `ConsentStore\microphone` timestamps stopped updating on Windows 11 25H2. Use
  WASAPI capture sessions (`IAudioSessionManager2`, state Active + another pid) — see `nova/detect.py`.

## Audio and speech-to-text
- **Parakeet TDT 0.6B v3 int8 sometimes returns `""` for clear speech.** Re-decoding with 0.3 s of silence padded on
  both sides recovers ~70 %; `nova/stt/parakeet.py` retries once.
- **Parakeet invents "Yeah." on tiny clips.** 12.6 % of a week's finals were a bare "yeah / okay / yes", and a Copilot
  key release often starts a new ~200 ms utterance. One answered a Confirm 262 ms after it appeared. Never take a
  yes from an utterance that began before the question or is shorter than ~400 ms.
- **Name mishearings are normal:** "Chrome" → "foam"/"home", "Claude" → "Claire", "close the tab" → "clothes the stab".
  Tier 0 offers sound-alikes only for names in `config/aliases.yaml` and *asks* in keyed sessions; always-listening
  stays strict and ignores them. Never "fix" this with phrase lists.
- **Never let the model put Nova to sleep** (live, 2026-12-13): a bare "stop" in the follow-up window came back from
  Tier 1 as `listening{sleep}`, and asleep drops every command without the name until "wake", so always-listening
  looked broken for the rest of the day. Only Tier 0's own phrases ("stop listening", "go to sleep") sleep now.
- **Live mic tests transcribe whoever is talking nearby** into the console and `logs/traces.jsonl`
  (`logs.transcripts: true` by default). Prefer `nova listen --wav <file>` / `nova bench-stt --live N`; if you must use
  the live mic, don't print transcripts and delete the trace lines your test created.
- **Idle CPU:** measure with cycle counts (`nova/cpu.py`, `QueryProcessCycleTime`), not `GetProcessTimes` (15.6 ms tick
  billing misreads 32 ms audio callbacks). Thread wake-ups dominate idle cost. Mic noise suppression makes "quiet" swing
  −96…−58 dB, so the energy gate uses p80 of the last 3 s + 15 dB, clamped −75…−45 dB.
- **sherpa-onnx hotwords on Parakeet TDT (2.0.1)** work only with `modeling_unit="bpe"` plus a SentencePiece vocab,
  which the export lacks: `nova/stt/sherpa.py` writes one from `tokens.txt` (score = −id). With the default
  "cjkchar" every name fails to encode (stderr says so; decoding goes on unbiased). Boost 2.0 fixed names on synthetic
  speech where 1.5 didn't. Boosting every installed app (180) raised WER on "check" from 14.4 % to 19.0 %; his own
  names only (32): 14.4 % vs 13.7 % greedy onnx-asr. Its wheel brings its own `onnxruntime.dll` (1.28); it loads
  next to `onnxruntime` 1.31 in either import order (the Python package links ORT into its own `.pyd`).
  2026-11-13, "check" session through Nova's own path (segmented, 40 recordings): sherpa + hotwords 15.7 % WER,
  p95 196 ms; Parakeet as shipped 14.4 %, p95 156 ms; no empty outputs on either. Not adopted on that — the decision
  waits for `nova record-set` (his voice, his app names): `nova bench-stt --set fixtures/command-set --backend both`.
- **A Silero restarted from zero after every skipped frame misses soft speech.** The energy gate skips frames in the
  middle of quiet words. 134 fixture recordings at −30 dB: 14 with no speech start when `skip` reset the state, 7
  when it keeps it — the same 7 as with no gate at all (normal level: 4 → 3). The gate still skips ~55 % of frames.
- **The padded empty-output retry belongs on finals only.** On partials it doubled the decode and held up the next
  one: live stt p95 800 ms against 339 ms in the bench. `transcribe(pcm, retry_empty=False)` for live words.
- **Judge the follow-up window by when he started speaking.** The text arrives 0.3–2 s after he stops; judged by
  arrival, a command begun inside the 8 s window was rejected. Speech that began before the window opened is not a
  follow-up either (chatter from before the command).
- **Un-addressed speech is capped at 10 s** (no key, no session): room chatter ran to the 30 s cap 148 times in a
  week, each one a 30 s decode. A key or the name lifts the cap, also mid-utterance.
- **The name lands early: `W` = 1.25 s (fix F2).** `fixtures/command-set` through the live path: the first partial
  showing the name came 0.42 / 0.62 / 0.83 s (min / median / max, 14 of 14) after speech start; partials run every
  0.4 s, so one more look past the latest gives 1.25 s. In the traces 54 % of un-addressed utterances run longer than
  that. Speech nobody addressed gets partials only up to `W` and a final only if it is ≤ 2.5 s (`audio.short_s`) or
  the last look at `W` heard the name; the rest is a `skipped` trace record (no text).
- **MME `default` follows the Windows default; a named mic doesn't.** Windows moves its default input when a USB mic
  or headset is plugged in (often at the next unlock), so `audio.device: default` moved with it. A named `audio.device` now
  stays put (the change is only logged). winmm (`waveInGetDevCapsW`) sees a re-plugged mic at once; PortAudio's list
  only after a restart, and MME names are cut at 31 characters, so the setting is matched as a substring.
- **What the un-addressed gating saves (fix F2).** The real app on his settings, a 10-min synthesized talk (no name)
  as the mic, minutes 2–10: decode time 31.5 → 12.6 s per minute (partials 25.3 → 10.2, finals 6.2 → 2.5), process
  CPU 115 % → 53 % of one core (cycle counts), working set 1,099 → 995 MiB. "Before" is the same build with every
  utterance claimed (main's decoding).
- **Replay before changing the gate.** A week of logged decisions (7,050) through the Stage 07a gate: accepted
  314 → 326 (follow-up 9 → 14, name 110 → 116, always-listening 5 → 6), none that ran before is rejected now. The
  throwaway script rebuilds each situation from the logged `via`; counts only, never the text.
- **Recordings:** in the private voicebar sessions only "check" is clean; "quiet"/"noise" start mid-word (~46 % WER that
  says nothing about STT). `expected_text` is the WER reference. Score WER after normalizing case and punctuation.
- **External speakers drown the name and the talk (fix F4 demo, 2026-12-09).** On the laptop's own speakers music
  never bothered him; on a monitor's speakers (HDMI) the laptop mic heard it as nonstop speech. No pause, so:
  unaddressed stretches of 4.1 s and 9.7 s (cap) were never decoded and "Nova" inside them was lost (the name is
  looked for only in the first 1.25 s of a stretch, fix F2); inside a session, with the music turned down to 20 %,
  his words still merged with it into 16.2 s and 22.5 s utterances (one 60 s minute: CPU 99.9 %, 96 partials).
  His call: use the laptop speakers or headphones to talk to Nova. If external speakers matter later: mute
  (`audio.duck_to: 0`) plus a sliding name window while the speakers play (~15-20 % of a core), or echo
  cancellation against the speakers (SPEC §4).
- **A leftover process can hold the mic, and then Nova acts as if he were on a call** (F4 demo, 2026-12-09 21:59): an
  old Claude Code exe (`claude.exe.old.*`) still had an active capture session, so the gate read the mic as busy
  (`skipped` reason `mic-busy` names the app): speech without the name or key is ignored and a session's clauses are
  safe-only (SPEC §5). Check that reason first when Nova seems deaf to plain speech; ending the process clears it.

## Island (Qt Quick)
- **Use the "basic" render loop** (`QSG_RENDER_LOOP=basic`, set in `nova/island/window.py`): key → first frame
  10–19 ms vs 37–79 ms threaded.
- **Never run Python on the render thread.** A `DirectConnection` slot on `frameSwapped` deadlocked `grabWindow()` (GUI
  thread waits on the render thread while holding the GIL). Queued connections only.
- The island hides when idle (0 frames) and warm-starts the D3D device at launch (first show otherwise ~165 ms).
- **Screenshots don't see the island** (`WDA_EXCLUDEFROMCAPTURE`). Set `NOVA_CAPTURABLE=1` to check layouts, or use
  `scripts/island_screenshots.py` (grabs Qt's own frames). With `QT_QPA_PLATFORM=offscreen` it renders with nothing
  on screen, but needs `QT_QPA_FONTDIR=C:/Windows/Fonts` too or every glyph is a box.
- A `ScaleAnimator`'s `item.scale()` reads 1.0 from Python until the animator ends (it animates on the render
  thread). An offscreen `QQuickView` does run Animators: test the end value, not the middle.

## Talk sessions (07b)
- **Talks are off since fix F4b (his call, 2026-12-10).** Between commands a session's island showed a live
  transcript of everything in the room, music included. `Machine.talks` is False in the app: the name, a hold and a
  tap give one command, a finished command opens the 8 s follow-up window, and the F4 turn-down never runs (only a
  talk opening called it). The talk code below is dormant: `tests/test_state.py`, the trigger rig and the session
  eval build their machine with `talks=True`; `tests/test_one_command.py` covers the app's behaviour. Don't fix a
  talk bug without asking whether talks are coming back; a cleanup stage is meant to remove them.
- **`TalkChanged(paused)` goes out before the clause's `Gated`** (the clock pauses, then the state moves, then the
  brain gets the clause). Anything that keys off `Gated` sees a paused clock already.
- **Tier 0 heard "great" as the verb "write"**: "Great great. Okay." became "Type 'great. Okay'?" until
  acknowledgements were kept out of its verb guess. Every ack word must stay out of the guessers.
- **`nova eval --sessions`** (2026-11-14, qwen3.5:4b on the GPU, 7 sessions / 38 lines): 34/41 clauses right
  (82.9 %), 1 action on 10 small-talk lines — "hold on" went to Tier 1, which opened Calculator again (the session
  context said "launch the calculator: Opened Calculator"). On his Start menu "the notes app" is Sticky Notes to
  Tier 1, and the next clause then builds on Sticky Notes. "go ahead and minimize this window" splits after
  "go ahead" (a clause of its own, which Tier 1 acted on).
- **SAPI pauses at commas long enough for the 300 ms talk endpoint.** Replay of the recording (28 s WAV): "Alright,
  can you open up the notes app…" came out as two finals and "Cool, thank you. That's all." as three. Harmless
  there (the ack pieces drop) — expect the same from real speech with pauses at commas. Every final landed
  321–482 ms after the speech ended.
- **Replay timings, fake hands** (same run): end of clause → action start p50 323 ms on Tier 0 (3 clauses), 1,006 ms
  on Tier 1 (4); nothing queued ahead of any of them. The fake hands take ~0 ms, so a real queue wait is longer by
  the steps ahead.
- The session context costs ~12–13 prompt tokens per `before` entry on qwen3.5:4b; five add ~64 tokens and
  10–16 ms. llama-server's `prompt_tokens` counts only what isn't cached: 42–82 per Tier 1 clause in the replay,
  the static prefix not included.
- **Chatter in a session does nothing and asks nothing (fix F3).** `nova eval --sessions` 72/78 → 77/78 clauses
  right, actions on the 28 small-talk lines 3 → 0. The five TTS chatter replays (sessions 8–12: a friend in the room,
  reading aloud, half sentences, asking a person, a phone call) act on no chatter line and ask no question. End of
  clause → action start p50 0.32–0.47 s on Tier 0 (replays 1, 2, 8–12), 1.13–1.17 s on Tier 1 (replays 1–2).
- **A command behind chatter waits one model call (fix F3).** Reading aloud with 400 ms pauses, SAPI's endpoint merges
  four lines into one final: one long clause (80 prompt tokens) goes to Tier 1, and the next command waited
  2,544 → 1,696 ms behind it (Tier 0 itself 2 ms). Cutting that further means not asking the model at all about a
  clause that is no request and names nothing Nova knows.
- **One line in `_RULES` moves every Tier 1 answer, not only the ones it is for.** The `statement` rule (F3) changed
  keyed requests too: `nova eval` 96.2 → 96.6 %, false actions on negatives 11 → 9 of 111, but past the follow-up gate
  1 → 2 (a verb-first conversation line now autoscrolls). Rerun `nova eval` after any change to the prompt.
- **Turning other apps down (fix F4): Windows remembers an app's own volume.** A level set through
  `ISimpleAudioVolume` sticks to the app (its session identifier, the same for every session and process of that
  exe) and comes back on its next launch: a test left python.exe at 0.01 in the next python process. So what Nova
  turned down is written to `data/ducked.json` and put back at the next start; a level he moved since is left alone.
  `CoTaskMemFree` must not go through `OleDLL` (it returns void, read as an HRESULT). The speakers' peak meter reads
  after the app's volume (0.25 tone: 0.005 at level 0.02, 0.0025 at 0.01), so the speaker threshold scales with
  `duck_to`. On his laptop: down 26 ms, back 8 ms. `speaker_peak` is None until `refresh_speakers` has run.
- **A dismissed talk question ends its command without a result.** `Cancelled("dismissed")` goes out as
  `SessionCancelled`; the asker returns None and the brain publishes nothing for a cancelled command, so nothing from
  the old command lands on the clause that dismissed it.
- **Open (F4 demo, HDMI speakers): a one-word clause made the model press `media:play`.** In one talk, "stop the
  video" ran (Tier 0 `media:stop` + `media:pause`, ~0.74 s), then a one-word clause 5 s later went to Tier 1 on the
  GPU and came back `media:play` (1,039 ms), undoing the stop. Not yet reproduced on the laptop speakers. A one-word
  clause that isn't a known command probably shouldn't reach the model in a talk; not fixed.

## Local LLM (Ollama 0.30–0.40)
- **Never pick a `*-cloud` tag** — Ollama lists cloud models next to local ones. `is_cloud()` filters them.
- **`/api/chat` with `think: false` ignores `format` for qwen3.5.** Nova renders ChatML itself (+ empty
  `<think></think>`) and calls `/api/generate` with `raw: true` + `format` → schema enforced from token 1
  (`nova/brain/tier1.py`).
- **Ollama's API costs ~0.3 s per request and re-reads the whole prompt** (3,090 tokens every time on the GPU).
  The `llama-server.exe` it ships (`lib/ollama`), talked to directly with `cache_prompt`, reads ~50: warm p50
  437 vs 716 ms, p95 ~660 vs 954, cold 7.2–8.0 vs 8.5–10.6 s (2026-11-13, same GGUF / prompt / schema, 36 cases × 2).
  Nova runs it as a child (`nova/brain/llama_server.py`, `llm.runtime`). Re-measure after an Ollama upgrade:
  `nova bench-llm --runtime ollama,llama-server`.
- **That llama-server finds CUDA only with `lib/ollama/cuda_v13` on `PATH` and
  `GGML_BACKEND_PATH=…/cuda_v13/ggml-cuda.dll`** — without them it runs on the CPU and says nothing. The model is
  the first absolute `FROM` in `ollama show --modelfile` (the second is the vision projector: leave it out).
- **A child that holds 3 GB of VRAM must die with Nova, however Nova ends:** a job object with
  `KILL_ON_JOB_CLOSE` (checked: `taskkill /F` on the parent → child gone, VRAM back). `atexit` alone leaks it.
- **One command per process can't keep a child warm:** `nova say` uses Ollama when `llm.runtime` is `auto`
  (Ollama keeps the model between runs). With the tray app's model on the GPU, `nova say` may get the CPU model.
- **Ollama 0.30 can leave the "GPU" model on the CPU:** its fit reserved ~5.3 GB for qwen3.5's vision projector
  and put 0 of 33 layers on an RTX with 6.9 GB free — 11–20 tokens/s, warm calls of 1.8–3.2 s. Nova sends
  `num_gpu: 99` for the GPU choice (0 for CPU): 80 tokens/s, with or without the schema (the grammar is free).
- **qwen3.5 is hybrid-recurrent:** it can only resume from context checkpoints. A prefix-only warm-up request
  (`num_predict: 1`) cut CPU prompt eval from 2.6 s to 0.3 s.
- qwen3.5's Modelfile sets `presence_penalty 1.5` / `repeat_penalty 1.1` even at temp 0; Nova overrides them
  (`nova/brain/llm.py`). Compact few-shot JSON keeps grammar decoding at full speed.
- **Ollama 0.30.10 rejects `keep_alive: "-1"` as a string** (HTTP 400 "missing unit"): keep a model for a whole
  talk session with `"24h"`.
- Ollama ignores the Intel Arc iGPU unless `OLLAMA_IGPU_ENABLE=1`. Re-run `nova bench-llm` after any Ollama upgrade.
- **A cold load outlasts the request timeout** (qwen3.5:4b on the RTX: 7–15 s; `llm.timeout_s` is 8), and dropping
  the request drops the load. Loading is its own step on its own client (`llm.Loader`): a cold request waits for
  it ("Warming up…"), Esc stops the wait, never the load; the timeout covers the answer only.
- **Two callers with different `num_ctx` make Ollama reload the model on every switch** (planner 4096 vs cleanup 2048:
  10–27 s each time in `nova.log`). One set of load options per model.
- **Warm Tier 1: 418 ms p50 / 669 ms p95 through llama-server, 765 / 1,159 ms through Ollama** (2026-11-13, GPU,
  196 eval calls in-process; 1.8–3.2 s before the two fixes above). Plans correct: 259/270 on both.
- **qwen3.5 resumed from a cached prefix isn't bit-identical to a full re-read:** a near-tie flips (one eval
  negative: p(act) 0.38 / p(ignore) 0.29 cached, 0.32 / 0.36 re-read). Don't chase single-case eval diffs
  between runtimes; compare totals.
- **Windows takes ~2 s to refuse a connect to a dead loopback port** (2,055 ms at a 3 s timeout, 261 ms at 0.25 s;
  2026-12-01). With the Ollama app quit, every Tier 1 request paid it once per Ollama call. Nothing on a request's
  path may call Ollama: the model files and their dialect come from Ollama's store on disk (`nova/brain/store.py`,
  0.2–1.2 ms vs 260–700 ms for `/api/show`); the old Ollama copy is dropped in the background.
- **llama-server cold start: don't memory-map, don't fit.** On Ollama 0.30.10 `--no-mmap -fit off` took
  qwen3.5:4b from 7.8–9.6 s to 3.6–3.9 s ready on AC, and 11.3–12.8 s to 4.6 s on battery. The mapped file paged
  onto the GPU slowly; Nova already sizes the layers itself, so the fit pass only cost time (2026-12-01).
- **Ollama 0.40.19's llama-server (1.0.0-dev, 52f6e0247) refuses `--no-mmap`** ("error: invalid argument") and
  exits before it opens its port: the flag became `-lm/--load-mode auto|none|mmap|mlock|mmap+mlock|dio`. Ready on
  AC: mmap 5.3–5.5 s, `none` 2.9–3.1 s, `dio` 2.4–3.0 s (first answer 4.0–4.4 s). Nova reads `--help` once per
  build (~80 ms, `server_flags`) and passes only the flags listed there. The first start after the update took
  36 s ready and 98 s to a first answer, once (new DLLs; likely the CUDA kernel cache or Defender).
- **The brain status is one disk check (~1 ms):** llama-server.exe, `lib/ollama/cuda_v13`, the store files, NVML.
  Ollama is asked (0.25 s connect) only when the disk isn't enough. Offline → Tier 1 answers in ~1 ms with "Brain
  offline", Tier 0 still runs (`nova/brain/status.py`).
- **`llm.keep_alive: plugged`** = "24h" on AC, "10m" on battery (`GetSystemPowerStatus`, ~1 µs; `nova/power.py`).
  The upkeep thread (15 s) also unloads the idle GPU model when free VRAM drops under `headroom_gb` (NVML ~7 µs;
  the unload ~160 ms). Fusion itself takes only ~0.45 GB of VRAM next to the model.
- **qwen3.5:2b on the CPU, cold: the child is ready in 2.0 s, then reading the static prefix takes ~22 s** (~17 s
  on 0.40.19); warm asks 1.0–1.2 s (2026-12-01). On battery, after the VRAM watch unloads the GPU model, the next
  request pays that once. On AC (`plugged`) the watch moves the model instead (fix F1b, below).
- **The VRAM watch's move (fix F1b, 2026-12-09, 0.40.19, real llama-server, `simulate_free_vram_gb`):** GPU → CPU
  19.6–20.3 s after the unload (child ready at 2.6–2.7 s; the rest is the prefix read); CPU → GPU 4.1–4.3 s, two
  beats (30 s) after room comes back. There is only one child, so a move is a swap: for those seconds nothing is
  loaded and a request waits for the new model. "Keep the CPU model until the GPU one is ready" would need two.
- **Below-normal priority has to cover the prefix read, not just the start.** Raised at "ready" (2.6 s), the ~17 s
  of prefix read ran at normal (probe). The child stays below normal until the warm-up's request ends or someone
  else asks for the model (`LlamaServer.hurry`, called by a `Loader` join). Cost when the CPU is idle: 19.9/19.7 s
  below normal vs 19.0/19.3 s normal. During a replay of his command set: 20.6/19.8 vs 19.2/20.1 s, STT p95
  318/158 ms (below) vs 274/247 (normal) vs 150/368 (no warm), 11/11 finals every run: noise-level both ways.
- **A warm-up of a model that is already resident must not say "warming":** the wake preload and the keep-alive
  renewals are prefix reads of ~0.1 s, and `nova.log` had "Brain warming up" ×10 against "LLM warm (wake)" ×21
  (fix F1b: `Tier1.warm` sets the status only for a cold load).

### Vision on llama-server (fix F6)
- **The projector comes from Ollama's own blob:** `ollama show --modelfile qwen3.5:4b` has a second `FROM` (the
  mmproj, 645 MB); `--mmproj` loads it. It costs ~0.9 GB more VRAM (free 4.08 -> 0.30 GB with the model loaded;
  the governor counts the file × 1.35) and the child's ready time goes to 2.8–3.2 s.
- **The media marker is random per server start** in this build: read `media_marker` from GET `/props` and put it
  in `prompt_string`; the picture goes in `multimodal_data` as base64. A hard-coded `<__media__>` is only the
  fallback for builds without the field.
- **qwen3.5:4b answers `{"point_2d": [x, y]}` in 0–1000 units of the picture,** not pixels (~17 tokens out). A
  1280 px picture is ~976 prompt tokens; `--image-max-tokens 1600` caps a bigger one.
- **Times (RTX 4050 laptop, 2026-12-10):** a warm look ~810 ms request + ~60 ms shrink (separable bilinear; the
  first numpy version took ~250 ms) + ~11–15 ms PNG. The first look after a server start ~1.2 s (4.3 s with the
  load); a 12 s first look was a one-off on the first-ever start. CPU: 8–20 s a look, so vision is GPU-only.
- **One slot (`-np 1`) is fine:** `--cache-ram` (default 8192 MiB) restores the planner's prompt prefix after a
  look (next plan's prompt_n ~510, not the whole prefix).
- **Python's `open()` on Windows defaults to cp1252:** the repo's files are UTF-8 with CRLF, so scripts that edit
  them must pass `encoding="utf-8"` and keep the newlines.
- **UI Automation's element-at-point is no use in Chromium windows** (Spotify, Electron apps, Chrome; live, fix F7):
  `ElementFromPoint` answers the whole-window pane (0,0,2880,1798) even at a button's exact centre, and in Chrome
  never the snapshot's element. Read the control under a point from the window's own snapshot (`Pointer._under`).
- **A Chromium window's tree arrives in pieces:** a snapshot past the cold test held 4 controls in Spotify, the next
  one 159. Ask once more on a miss (`Pointer._grown`); a window that didn't grow is trusted after that.
- **WhatsApp (WinUI + WebView2) gives UI Automation nothing:** the top-level read times out (5 s) and its WebView2
  child (`Chrome_WidgetWin_0`) reads empty in ~100 ms. Only vision or the grid reach it.
- **Live accuracy (2026-12-11, 2880 px screen):** 6/11 Spotify icons at 1024 px, 9/11 at 1536 px (2–8 s a look on
  battery); "repeat" points at shuffle at both sizes. On battery a look takes 1.2–2.1 s and the rung 1.9–2.5 s,
  over its 1.5 s budget.

### Seeing icons (fix F8)
- **Names first is the real fix for named apps:** Spotify calls repeat "Enable repeat" (a checkbox) and its bell
  "What's New"; Chrome's puzzle piece is "Extensions" and its kebab menu is named after the browser. The names rung
  missed them on the words he uses, not on the tree. State words and icon looks are seed data in
  `config/icon_words.yaml`; keep "menu" out of the dots aliases ("three dots" then hit Chrome's "Menu containing
  hidden bookmarks").
- **Zoom doesn't help qwen3.5:4b:** a second look at a full-resolution crop around the first point scored 26/40
  against 27/40 for one look, at 1.4–1.8 s p50. Its misses are either 450–1800 logical px off (it didn't know the
  icon) or 33–44 px off (the next control over); a crop fixes neither.
- **Numbered marks need a stronger model than the 4B:** OmniParser's `icon_detect_v3` boxes almost every target
  (39/40), but with ~90 tags on a window the 4B names the right one 7–11 times in 40.
- **`icon_detect_v3` is TorchScript only:** loading it needs torch; ONNX export needs torch once
  (`torch.onnx.export`, opset 17, `dynamo=False`). Per stride (8, 16, 32) it gives a class-logit map and an l-t-r-b
  map in grid units × stride; sigmoid, decode, then NMS (IoU 0.45). The older `icon_detect` is AGPL.
- **A minimized Electron window reads 0 UIA elements** (Spotify, `IsIconic`): probe its names while it's open.

## Control anything (07c)
- **Chromium builds its accessibility tree only when asked.** The first UIA snapshot of a Claude / Chrome / VS Code
  window from a fresh process held only Minimize / Maximize / Close; the same window seconds later had 199 elements,
  131 clickable. `uitree.warm_snapshot` (numbers, click by name, PDF fit width) re-asks every 150 ms for up to 1 s
  while a `Chrome_WidgetWin_*` window shows ≤ 3 clickable elements.
- **The subtree cache costs ~0.6 ms per node** (Chrome 202 nodes 142–168 ms, Claude 475 nodes 210–271 ms, Explorer
  ~110 ms). Win32 controls reached through the MSAA proxy cost ~11 ms each: a window with 300 classic buttons takes
  3–4 s by any method. OCR of a window: grab 50 + bitmap 20 + recognize 76 ms.
- **This laptop has no S3 sleep, only Modern Standby** (`GetPwrCapabilities`: S3 false, AoAc true). There is no call
  that enters Modern Standby, and `SetSuspendState` there hibernates — "go to sleep" turns the screen off
  (`SC_MONITORPOWER`), which is how standby starts.
- **`open_path` checks at the sink, not only in the planner:** the path must exist, sit under one of his known
  folders (resolved through `SHGetKnownFolderPath`, so OneDrive moves follow) and not be something that runs
  (`risky`: .exe/.bat/.ps1/.lnk… are refused, folders are fine).
- **Tier 1's static prefix grew 3,313 → 3,743 tokens** with the 07c rules and examples (qwen3.5 tokenizer, before
  his aliases), ~3,900 with them; `NUM_CTX` went 4096 → 6144 so a 40-row page map, a talk session's `before` and
  the answer still fit. Every caller must send the same `num_ctx`, or Ollama reloads the model.
- **Greedy number words in Tier 0 regexes:** "drag five over to nine" read "five over" as the first number. The
  first number group is lazy (`??`) and "over" optional.
- **Eval rows must not repeat a Tier 1 prompt example** (a test checks): the model has the answer in front of it,
  so the row measures nothing.
- `nova numbers --dump [--title T]` saves what "show numbers" would tag (JSON) and the window's pixels (PNG) to
  `data/`, nothing clicked. A window that isn't in front shows whatever covers it in the picture.
- **Chrome's PDF viewer (measured live, CfT 149):** `#page=N` on the URL is ignored once the PDF is open; the
  viewer's UIA subtree arrives ~1 s after the page; the fit button is a toggle (a second "fit to width" undoes the
  first, so read its state); with the omnibox focused its dropdown covers the toolbar (Esc first); UIA `SetFocus`
  on the page box reports success while keyboard focus stays put — click it for real and check; Left / Right
  scroll sideways when zoomed, so page turns go through the page box (its UIA value is the current page, ±1).
- **Win11 Notepad restores unsaved tabs:** closing the window (WM_CLOSE) keeps them, no dialog, and they come back
  next start (`LocalState\TabState`). Ctrl+W on a dirty tab is what asks to save — an in-app XAML dialog inside the
  main window, which Tier 1 never sees. A bare button name ("don't save") is matched against the front window's
  buttons before Tier 1 (`marks.button_named`, tier "screen").
- **Tab keys follow the window in front:** "close the tab" with Notepad / Explorer / Terminal in front went to
  Chrome (or failed "Chrome isn't open"). A front window with UIA tab items gets the keys; Windows Terminal needs
  Ctrl+Shift+W / T (Ctrl+W deletes a word in the shell).
- **Not every tab item is a document tab:** Word / Excel ribbons and property sheets are UIA tab items too, and
  Ctrl+W in Word closes the document. Tabs count when one names what the title names (`marks.doc_tabs`: the title
  before " - ", Explorer's "and 2 more tabs" dropped). Windows Terminal always counts: a program in the shell
  (Claude Code) retitles the window but not the tab, so title and tab name can share no word. "close this" /
  "close it" closes the tab in such an app (and in a browser); "close this window" / "quit this" close the window.

## Guide + loop (07d)
- **Click by meaning costs ~12 tokens a row, read on top of the cached planner prefix:** 20 / 40 / 60 rows =
  230 / 482 / 742 prompt tokens, 0.82–0.88 / 0.92–1.13 / 1.11–1.17 s on the RTX (qwen3.5:4b through llama-server,
  2026-11-22, synthetic Notepad rows, 12 of 12 right picks). Answer decoding is a flat ~0.63 s; row reading grows.
- **The model's confidence on a pick is the few-shot examples' number** (0.85 on all 12, right or not). The 0.7 gate
  (`pointing.SURE`) only catches the model saying it found nothing; a wrong row comes back just as sure. Read the
  resolved row's real name for the risk check (`label`), never the words he said.
- **The `auto` / `llama-server` runtime still needs Ollama running:** the GGUF path comes from `ollama show`. With
  Ollama down every call fails after ~2 s with "Ollama isn't answering" even though llama-server would serve it.
- **The task loop's pick rule lives in the request (`prompt.pick_request`'s `next`), not the system prompt:** the
  system prompt stays the planner's, so plans and picks share one cached prefix. A task step adds ~90 prompt tokens.
- **Tier 0 looks for a task before it splits clauses** ("turn on word wrap and zoom in" is one goal, not two plans).
  "how do I …" with no app named goes to Tier 1; "where's … on maps" stays a search, not a point. Tier 1 turns
  some chatter into a task goal: watch `nova eval`'s misses for it.
- **Guide mode can't hook the user's click:** a step counts as done when the rows or the focus change *and* the
  cursor is inside the ring's box. Hover alone never counts (menus open on hover). Enter / Space don't move the
  cursor: ask UIA for the focused control instead. A key press while Nova is ACTING supersedes the step (he took over).
- **The ring is its own overlay layer, not the island's window:** it never takes focus and the island's hit-test
  region stays the pill. "Where is X" leaves it up `POINT_S` (5 s); the next task takes it down first.
- **Steering a running task by voice** ("just do it", "let me do it", "next", "where?") goes through `gate.steers` with
  `Env.task` set. Check Ignored before Steered, or stray speech steers. Heard over the speakers, a steer needs the
  name ("Nova, next"). The Narrator publishes `TaskRunning` on every step, since the mode can change mid-task.
- **`nova eval --tasks` rows are hand-built** (`docs/eval/tasks.yaml`, `source: hand-built`) from Windows 11 /
  Chrome layouts in the row format, until someone records them with `nova rows --dump --title …` (takes focus).
  Each step is scored on its own, with the wanted steps before it as history. First full run (qwen3.5:4b, RTX,
  2026-11-23): 50 / 103 steps (48.5 %), 5 / 30 whole tasks, pick p50 655 / p95 888 ms. Most misses are "done" a
  step or two early and Settings paths (System → Display → Night light) the model doesn't know.
- **The JSON-schema grammar makes the model write every string the schema offers.** A required `ask` won every
  pick (5.8 % of eval steps right); an optional free `text` on a click echoed the instructions back. The pick schema
  is one of three exclusive shapes — `{step}`, `{done, say}`, `{ask}` — and text exists only on type / scroll. The
  first pick (nothing in "did") has no `done` shape: the model said done on 21 of 30 first steps (35.9 → 45.6 %).
- **Pick wording moves the 4B model a lot, in odd ways** (same 103 steps, 2026-11-23): "a verb (type: …" made it
  type everywhere; "right" alone read as "correct" (spell out "right-click"); naming `"step": null` in the rule made
  it say done early (32 %). Measure every wording change with `nova eval --tasks`; don't reason about it.
- **qwen3.5:4b repeats the last step in "did" and misses "done"** at the last step of a task (clicks Bluetooth
  again, which flips it back). The loop asks “X” again? before repeating its last click; "no" ends the task as done.
- **Prefetch saves the first look's snapshot, not more** (2026-11-23, warm trees): `rows()` took 27 ms (Terminal),
  98 ms (Claude), 208 ms (Chrome); after a prefetch 0–2 ms. A cold Chromium tree saves up to `COLD_WAIT_S` more.
  It fires only on "show me / how do I / click / where's / turn on…" partials, idle only (no command, no dictation),
  and is reused once, within 3 s, same window, same frame, no snapshot in between: a prefetch that replaced a running
  command's snapshot would make its Invoke refs stale.
- **Live Notepad demo (2026-11-24, typed commands, no mic) — the model says "done" after a wrong click** ("What's new",
  "Right-click Close Tab" for word wrap; "Word wrap" for the status bar). The loop now doubts a done when no step's
  label shares a word with the goal (`task.proven`): one more pick with no done shape; still no step → exit `unsure`
  ("Not sure that did it — last step: …"), nothing kept for "do that again". Cost: a right task whose clicks never name
  the goal ("Zoom in" for "make the text bigger") ends unsure too. The fix lives in code: rewording the pick (a
  menu-bar hint, a "none" answer) dropped `nova eval --tasks` from 50 to 46–47 / 103 and doubled its asks.
- **qwen3.5:4b never opens a menu to find a setting** (View → Word wrap / Status bar): it picks a visible row that
  sounds close, or text in an open panel (Notepad 11's Settings page and What's new panel stay open between commands,
  and their rows outnumber the menu bar's). Biggest remaining wrong-pick source; needs learned skills (08) or a menu walk.
- **Click by meaning has to vouch for its row:** its confidence is the few-shot number, so a wrong row came back sure.
  Now a row that shares no word with what he said *or* the model's step name drops to 0 → numbers. Live: "System" for
  "Settings" and "Back" for "a new file" became numbers, not clicks. Fooled if the step name copies the wrong row.
- **The planner turns outcomes into blind clicks** ("turn off word wrap" → ui_click "Word wrap", a row it never saw).
  `validate` keeps a ui_click only when he said a click word (click, tap, press, select, open, …); else it's a task.
- **First pick after a cold start took 11.7 s** (warming 4.4 → 12.4 s, ring at 13.2 s after the command); a warm
  click → settle → next step took 1.3 s. A demo harness that publishes typed commands needs one blank `SendInput` mouse event (no move, no
  button) before it brings a window forward — the Copilot key press gives the real app that right.

## Rewrite (07e)
- **The rewrite runs on Tier 1's model with its own prefix** (`rewrite.static()`), read into the cache once per model
  (`Rewriter.prime`, fired as soon as a rewrite is on its way). The planner's next request after a rewrite measured
  ~+150 ms. Don't give the rewrite a second model (one model on the 8 GB GPU).
- **How long a selection fits the ~3 s budget** (`limit_words`): RTX qwen3.5:4b writes ~80 tok/s → ~156 words of a
  tone change; CPU qwen3.5:2b ~32 tok/s → ~53 words. Longer: "That's too long to rewrite here" — the spec's
  "~300 words" doesn't fit on this laptop. The 2B CPU model sometimes hands "shorter" back barely shorter.
- **Ollama's default `num_ctx` (4096) truncates without an error.** Count prompt tokens with `num_ctx` 16384. The
  Tier 1 prefix is now 4266 tokens of `NUM_CTX` 6144.
- **Reading the selection:** UIA TextPattern's empty selection is trusted as "nothing selected"; Ctrl+C is only the
  fallback where the field can't say (WinForms, some Electron). That copy lands in Windows clipboard history (Win+V)
  even though Nova puts the clipboard back.
- **Chrome:** the selection comes from the content script's `caret(limit, {selected, whole})` (script version 3 adds
  `selected`, `whole`, `readonly`): after pulling, reload the unpacked extension or the old script answers without them. Inside an iframe the
  editability is unknown and treated as editable (the paste read-back still checks it landed).
- **Where the paste can't be read back** (Google Docs' canvas), the rewrite reports success unchecked.
- **Dictation's "make that more formal"** (`tier0.rewrite_that`, ≤ 12 words, must point at "that / this / it")
  rewrites the segment just typed through the same in-place swap as cleanup's fixes; an odd-length answer is saved,
  never typed. A dictated sentence like "make it better." is taken as a rewrite, not words.
- Live test harness: Windows 11 Notepad restores its tabs — paste into an empty raw RichEdit, not Notepad.
- **Erase-then-paste in a Win32 Edit / RichEdit** (cleanup fixes, "make that more formal", a joined period, scratch):
  the landing check is "the length grew by the pasted text" from the length read before the backspaces, so it never
  passed — every swap waited the full 3 s and said it didn't land (live: 4.6 s for a 1.4 s rewrite). `Target.erase`
  now waits for the backspaces to land and hands back the spot with the new length (1.7 s). Never make the check
  true before Ctrl+V lands: his clipboard goes back the moment it passes, and the app pastes his text instead.
- **Where a prompt example sits moves the planner on conversation.** Two rewrite examples placed just before the
  "ignore" examples raised false actions on the eval's negatives from 11.3 % to 17.1 % (past the follow-up gate 1 → 3,
  none of them rewrites: "stop it, that tickles" ended the session). One example placed with the typing examples:
  9.0 % raw, 0.9 % past the gate. A/B a prompt change on the negatives against `main` (a `git worktree` with `models/`
  and `data/` as junctions — remove the junctions with `rmdir` before `git worktree remove`). "put that in French"
  moved to Tier 0 (a language after "in / into" only) when its example went.
- Measured (RTX, qwen3.5:4b, llama-server, model time only): tone 38 words 0.6–0.9 s, grammar 21 words 0.4–0.5 s,
  translate 38 words 0.7–0.8 s, shorter 89 → 34 words 0.7–0.9 s, bullets 89 words 1.2–1.4 s. Cold load + prefix
  6.4–7.3 s.

## Chrome extension
- **Branded Chrome 137+ ignores `--load-extension`**: loading `extension/` unpacked is a one-time manual step.
  Chrome for Testing (Playwright's copy) still honours it (+ `--disable-features=DisableLoadExtensionCommandLineSwitch`,
  temp `--user-data-dir`).
- CfT reads native hosts from `HKCU\Software\Google\Chrome for Testing\NativeMessagingHosts`:
  `nova chrome --install --browser testing`. `extension/test/selftest.py` does all of this; quit the tray app first
  (it owns the pipe). Extend the self-test instead of asking a human to load things. CfT 149 also started the host
  registered under `Google\Chrome`, so a test harness sets `NOVA_BRIDGE_FILE` to make whichever host starts read
  its bridge.
- **A test harness serves its own pipe, never the tray app's.** On the shared pipe his Chrome's extension connects
  too, and the bridge sends each command to whichever Chrome has focus: a self-test run opened the test page in his
  Chrome and read its map from there. `selftest.py` writes a throwaway bridge file and starts CfT with
  `NOVA_BRIDGE_FILE` pointing at it, so only CfT's host finds the test's pipe and his Chrome can stay open.
- **A click in Chrome climbs a ladder (fix F4), each rung timed** (trace `click_rung`; `nova latency` "click rung"
  and "click by" rows):
  1. The page map: median 42 ms on YouTube, 45 ms on Canvas, 91 ms on Gmail (his Chrome), 5–15 ms on the test page.
  2. Chrome's own controls (tabs, toolbar, bookmarks) from the prefetch UIA snapshot: a full read takes 69–144 ms
     and finds 37–46 clickables outside the page.
  3. The model picks a page row, only when it is already loaded on the GPU and only in what is left of 1.5 s
     (27–37 rows: 447–813 ms). A click never waits for a load. Shown only page rows, qwen3.5:4b still answered
     `ui_click` with a page row's number, so both count. A pick whose row shares no word with his words or the
     model's asks first ("mailing list options" → "Manage newsletter": 753 ms, then the question).
  4. Numbers.

  Spoken numbers match written ones on both sides ("forty hours" ↔ "40 hours", "first place" ↔ "1st place"), so
  a digit name no longer falls through to numbers: about 0.34 s end to end in the self-test.
- **A mail list names a row's checkbox by the whole row** (fix F4, Gmail): "click on <sender>" matched the box and
  ticked it. Unless his words name a toggle ("tick", "select", "check"...; `pagemap.toggles`), a click on a checkbox,
  radio or switch inside a list row is sent with `openRow`: content.js clicks the row's own content instead (half-way
  across, then 60/40/70/30 %, the first spot that isn't a toggle), so the mail opens. That is content script v4: after
  pulling, reload the unpacked extension, or v3 answers and ticks the box.
- **Chrome's own UI can't be read through UIA without turning web accessibility on.** Any UIA access to a Chrome
  window switches the page's tree on (CfT 149, `chrome://accessibility`). A cold CfT didn't expose the page within
  2.8 s of asking. Nova already reads the whole Chrome window for the prefetch, so the Chrome-UI rung reuses that
  snapshot and drops anything whose centre lies inside the page's document element (UIA control type 50030). It
  never waits for the page tree: F4's planned wait in `warm_snapshot` was dropped on that evidence.

- **Chrome's built-in PDF viewer can't be scripted.** The content script finds nothing scrollable and reports
  `ok: true, moved: false`, which Nova reads as "Already at the bottom". Send real keys or the wheel to the focused
  PDF instead (07c does; see "Chrome's PDF viewer" above).

## Dictation
- A RichEdit (what Notepad is built on) silently ignores Ctrl+V when the clipboard holds only `"\r\n\r\n"`: hold
  line breaks and paste them in front of the next words.
- Editors drop Ctrl+V when another process has the clipboard open: probe it (`_clipboard_free()`, ≤ 150 ms) before
  pasting. Don't auto-retry (a busy app may still process the first paste → double text).
- UIA TextPattern works on raw `RICHEDIT50W`, **not** on WinForms TextBox — don't test text features with WinForms.
- **How he ends it (said live, fix F7):** "Stop dictation mode.", "End session." and a bare "Stop." were all typed
  until F7 made them stop phrases. He calls it "dictation mode"; any stop phrase may carry "mode".
- Google Docs draws on a canvas: only `.kix-cursor` / `.kix-appview-editor` are readable, so no text-before-cursor
  context and no in-place LLM fixes there.
- Test dictation without a mic: SAPI TTS to a 16 kHz WAV (`<break time="1300ms"/>` between sentences) + `WavFeed`
  replay + a raw Win32 RichEdit window (`GetModuleHandleW.restype = HMODULE`, or 64-bit handles truncate).

## Tooling
- **uv 0.11 makes `.venv\Scripts\pythonw.exe` a console exe** (uv #19226, fixed in 0.12) → `novaw` pops a console.
  `nova doctor`'s "No-console run" row catches it: `uv self update`, delete `.venv`, `uv sync`.
- `.venv\Scripts\python.exe` is uv's launcher: `Popen(...).kill()` leaves the real interpreter running. Use
  `taskkill /F /T /PID <pid>`.
- Bash heredocs eat backslashes on Windows (`"\\0"` became a NUL byte in a .py file): write files that contain
  backslashes with an editor tool, not heredocs.
- Bare `python` in Git Bash can be the Microsoft Store stub: it hangs instead of failing, and `a || b` never reaches
  `b`. Always `uv run python`. Give pytest a `timeout` when its output goes through a pipe.
- A git worktree has no `models/` (git-ignored): link it with a directory junction
  (`mklink /J models C:\dev\nova\models`), and remove the junction before removing the worktree.
- `nova eval --sessions --replay N` writes its WAV, SSML and traces to `.foreman/scratch/replay/`; SAPI speaks into
  the file, never the speakers. Set `PYTHONIOENCODING=utf-8` when redirecting its output (the console code page
  turns "…" and "≥" into "?").
- **His settings are `config/settings.local.yaml` (git-ignored, fix F1b).** The first run copies the shipped
  `settings.yaml` there; after that Nova reads only the local file, so an edit to the shipped one changes nothing on a
  laptop that has one. Tell him to change the local file (the tray's "Open settings" opens it).
- **On his laptop Nova starts at login** from `Nova.lnk` in the Startup folder (`.venv\Scripts\novaw.exe`, start in
  `C:\dev\nova`; made by hand in F1b, no code writes it). A named mutex (`Local\Nova.VoiceLayer`) keeps it to one
  copy, so a second start, from a test or `uv run nova`, says "Nova is already running" and exits: quit the tray app
  first, or run checks that don't need the real app.
- **`nova latency` puts click commands on rows of their own** (fix F5: `click`, `native click`, `click → numbers`),
  out of the tier rows, because a click's time is mostly the ladder's, not the tier's. `--check` holds every row with
  5+ samples to `config/latency_budgets.yaml`; the shipped numbers are SPEC §16's.

## Working on someone's real laptop
- Anything that sends keys, pastes or takes focus goes to whatever window is in front. Run focus-free checks first,
  batch the focus-taking ones, and ask the person once ("~2 min of your screen?") before running them.
