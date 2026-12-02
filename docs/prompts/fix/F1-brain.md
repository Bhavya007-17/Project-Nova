# Fix F1: a brain that's always there

**Read:** CLAUDE.md, SPEC §7.4, §15, §16; GOTCHAS "Local LLM (Ollama 0.30)"; DEPS (llama-server, the bench table); `DIAGNOSIS.md` cause 1 and cause 8.
**Goal:** a loosely worded request works whether or not the Ollama app is running. When the model really can't run, Nova says so once, instantly, and simple commands keep working. While plugged in, there's no 10 s "Warming up…" after he's been idle.
**Branch:** `fix/f1-brain` from `origin/main`. The first commit adds `docs/prompts/fix/` (untracked on the laptop) as `docs: fix track prompts`.

Measured on his laptop (logs Nov 2–28, files checked 2026-12-01):
- **Nov 27 demo:** 7 of 12 commands failed with "Ollama isn't answering at http://127.0.0.1:11434 — is it running?", each after 2.0 s. On Nov 28 the preload, keep-warm and unload all failed the same way.
- **The Ollama app logged no start between Nov 21 and Nov 28 15:20,** although `Ollama.lnk` is in his Startup folder. It's down again as of the evening of Dec 1. Ollama **0.40.19 is downloaded and waiting** (`%LOCALAPPDATA%\Ollama\updates_v2`); it installs on the app's next start and replaces `lib\ollama`.
- **Cold start, Nov 24:** "llama-server ready … in 7906 ms", then "LLM warm (key) … in 9654 ms". `llm.keep_alive: 10m`.
- **The model files are on disk and readable without any server:**
  - The manifest is at `%USERPROFILE%\.ollama\models\manifests\registry.ollama.ai\library\qwen3.5\4b`. Its layers are `application/vnd.ollama.image.model` (`model.gguf`, 2,648,593,216 B), `…image.projector` (`mmproj.gguf`, 675,569,120 B), `…image.template` (`{{ .Prompt }}`) and `…image.params`.
  - The config blob holds `{"model_family":"qwen35","file_type":"Q4_K_M","renderer":"qwen3.5","parser":"qwen3.5","requires":"0.30.0"}`.
  - Blobs live at `blobs\sha256-<hex>`. `OLLAMA_MODELS` is unset; Ollama's own log confirms the default directory.
- **The server binary:** `%LOCALAPPDATA%\Programs\Ollama\lib\ollama\llama-server.exe` reports `version: 1 (74ade5274)`. Next to it are `cuda_v12`, `cuda_v13`, `vulkan` and `libmtmd.dll`.

## What is already there (main @ 5299600; find things by name)
- `nova/brain/llama_server.py`:
  - `find_exe()` (the path above); `server_env()` (puts `cuda_v13` on PATH); `gguf_path(modelfile)` (the first FROM; the second is the projector, left out).
  - `LlamaServer`: one child process, a job object, stopped when idle through `used(keep_alive)`.
  - `LlamaClient`: Ollama's surface. `_file()` asks `self.show(model)`, i.e. Ollama's `/api/show`, for the GGUF path. `_drop_from_ollama()` sends an HTTP unload to Ollama before every child load. `loaded()` is HTTP-free unless Ollama served something.
  - `llm.runtime`: `auto | ollama | llama-server`.
- `nova/brain/llm.py`: `Ollama` client with `CONNECT_S = 3.0`. `_call()` raises "Ollama isn't answering…". Also `show()`, `models()` (`/api/tags`), `loaded()` (`/api/ps`), and `Loader` (a load is never aborted).
- `nova/brain/tier1.py` and `nova/dictation/cleanup.py`: `dialect_for(client.show(model))` uses `details.family` and `capabilities` ("thinking"). Tier 1 also has `preload(reason)` and `keep_warm()`.
- `nova/governor.py`: picks GPU or CPU once, at choose time, from NVML free VRAM plus `headroom_gb`. Model sizes come from `client.models()`. Nothing watches VRAM while a model stays loaded.
- `nova/doctor.py`: `check_ollama` notes that "Windows takes ~2 s to refuse a loopback connect".
- Settings live in `config/settings.yaml`, which is git-ignored and local. `config.with_value` / `ConfigStore.save_value` edit it.

## Decided: build it this way
0. **His settings first (5 minutes, no code).** Ask him once, then set these in his local `config/settings.yaml`:
   - `triggers.copilot_key: false`. With it off, `keys.py` lets `LWin+LShift+F23` through, and AutoHotkey types his "e". Check this with `nova keys --probe`.
   - `triggers.always_listening: false`.
   - `audio.device: Microphone Array` (part-of-name matching already exists).

   Nova picks these up live. This alone gives him a usable Nova after this stage.
1. **Model files straight from disk.** Add a new pure module, `nova/brain/store.py`:
   - `resolve("qwen3.5:4b") -> Local(model, projector | None, size, family, file_type, params)`, read from the manifest and config blob.
   - It reads the directory in `OLLAMA_MODELS`, else `%USERPROFILE%\.ollama\models`.
   - It follows Ollama's naming: default tag `latest`, and `registry.ollama.ai/library/` for bare names.
   - No HTTP. Tests use fake manifest trees in temp dirs.
2. **Store first; Ollama only when the store lacks the model and Ollama answers.** This covers `LlamaClient` (`_file`, sizes), `dialect_for` (in Tier 1 and in cleanup) and the governor's sizes.
   - The dialect for a store model has to equal what `show()` gives today. Record `show()`'s output for both installed models once, while the app is running, and write the family/renderer → dialect mapping into GOTCHAS.
3. **Never wait on a dead Ollama.**
   - Loopback connects use a connect timeout of ≤ 0.25 s. A listening loopback port answers in milliseconds; check that number.
   - `_drop_from_ollama` runs only if Ollama answered recently. It's never on a request's path.
   - Nothing on the Tier 1 path may touch `:11434` when the store has the model.
4. **One brain status:** `ready | warming | offline(why)`.
   - The island shows "Brain offline: simple commands still work" once per change, never once per command. The tray tooltip and `nova doctor` show the same line.
   - While offline, a Tier 1 request returns at once with that note. There are no timeouts, and no preloads that fail every key press.
   - Re-check every 30 s, and on the next request. The checks are cheap: the exe exists, the files exist, NVML.
5. **Warm while plugged in** (his choice).
   - Add `llm.keep_alive: plugged` as a new value and make it his setting. On AC power, nothing unloads for being idle. On battery, it unloads after 10 m. The power state comes from `GetSystemPowerStatus`.
   - At Nova start on AC, the model loads in the background without the island saying so.
   - **VRAM watch:** while a model is loaded and Nova is idle, the governor polls NVML every 15 s. If free VRAM is below `headroom_gb`, it unloads the model and logs "GPU needed elsewhere: unloaded". The next request picks GPU or CPU afresh.
6. **Ollama updates can move the binary under Nova.**
   - `nova doctor` runs `llama-server --version` and reports it.
   - If `find_exe()` or `cuda_v13` disappears, the status goes to `offline("Ollama's update changed its files")`. Ollama's own API then answers, if the app is running.
   - Don't block the update. Re-run `nova bench-llm --runtime llama-server` once it lands, and put the new numbers in DEPS.

## Probe first
- a. With the Ollama app quit: how long does a connect to `127.0.0.1:11434` take with today's timeout, and with 0.25 s?
- b. With the app running: `ollama show qwen3.5:4b` vs what `store.resolve` derives. They should give the same GGUF, the same projector and the same dialect inputs.
- c. Split the 7.9 s cold start into spawn, model load and prefix eval (the prefix is ~4.3k tokens).
- d. VRAM with the model resident (`nvidia-smi`), alone and with Fusion open. Does NVML free VRAM fall below 1 GB?
- e. Does the app apply 0.40.19 on its next start? If it does, repeat b and c afterwards.
- f. With Fusion holding the GPU, the CPU path runs `qwen3.5:2b` (62.4 % on his bench) where `qwen3.5:4b` on the CPU scored 89.7 % at 3.3 s p50. Report which one answers today. Don't change it in this stage.

## Build
1. Step 0 (his settings).
2. `store.py` and its tests.
3. The client, the dialect and the governor use the store, plus the fast loopback connect.
4. Brain status: island line, tray, doctor.
5. `keep_alive: plugged` and the VRAM watch.
6. GOTCHAS:
   - Windows refuses a loopback connect only after ~2 s.
   - The store layout and the dialect mapping.
   - The cold-start split.

## Verify yourself
- `uv run pytest`: store parsing, dialect equality, status transitions, `keep_alive: plugged` on AC and battery (fake power source), VRAM-watch decisions (fake NVML).
- **With the Ollama app quit:**
  - `nova doctor` → "brain ready (llama-server from disk)".
  - 20 loose phrases through `nova say --dry`, cold then warm. p50/p95 within ±50 ms of the same run with the app running, and no `Ollama` line in `nova.log`.
- **Offline:** point `OLLAMA_MODELS` at an empty dir for one `nova say --dry`. The note comes back in ≤ 50 ms, and a Tier 0 command still runs.
- `nova latency` before and after.

## Live demo (Bhavya, 3 min)
1. Quit the Ollama app (tray → Quit). Start Nova. Say "Nova, can you get canvas up for me" → it acts. The first time may show "Warming up…".
2. Leave it plugged in for 15 min. Say "Nova, make this window take the whole screen" → it acts in ~1 s, with no warming.
3. Open Fusion and work for a minute. Nova still answers: the model either stays or was unloaded and comes back. `nova.log` says which.

## If usage runs short
Stop after any of these, with its demo line working:
1. Step 0 + the store + no Ollama on the Tier 1 path (the big win).
2. Fast fail + brain status.
3. `keep_alive: plugged` + VRAM watch.

Commit as you go; close with `fix F1: brain without the Ollama app`. Report.
