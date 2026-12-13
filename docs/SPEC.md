# Nova — build spec (v1)

2026-10-29 · Owner: Bhavya · Builder: Claude Code via `docs/prompts/` · Rules: `CLAUDE.md`
Revised 2026-11-11 for voice-only use: talk sessions (§5), finding things on screen (§8.1), new actions (§8), the LLM runtime (§7.4). Built in stages 07a–07c.

## 1. What Nova is
A voice layer for Bhavya's Windows laptop. He holds the Copilot key (or says "Nova…", or — with always-listening on — just gives a command) and says what he wants:
"open Chrome" · "Fusion on the left, Claude on the right" · "click on my assignment for today" · "open a Google Doc and type this…" · "put my homework for today on Claude" · "on Claude, turn on voice".

A black Dynamic-Island pill at the top of the screen shows live words, what Nova is doing, and the result. Simple things run locally at hand-speed. Big jobs go to the Claude or ChatGPT desktop apps, and Nova notifies him when they finish.

The target is a laptop he can run without touching the keyboard or mouse. Nova waits in the background with nothing on screen; the island shows only the command it is doing, then goes (fix F4b, §5). He speaks the way he would to a person — "can you open Notepad for me… and once you're there start a new note… great, okay, now pull up Chrome and google Norbert Wiener… take a picture of me… that's all" — and each thing happens while he keeps talking. Anything he can see he can scroll, click or press.

Design source: Atticus (github.com/SaarthurR/atticus-mac, MIT) — instant no-AI commands, shortcuts learned after one success that replay with no AI, hold-to-talk, cleaned dictation, background jobs with a done notice, confirm-before-risky. Nova replaces Atticus's cloud brain with a small local one and adds a wake word, always-listening, teach mode, a Chrome extension and handoff to the desktop apps.

## 2. Principles (priority order)
1. Never do something risky he didn't confirm.
2. Do what he meant, not what he literally said.
3. Hand-speed or better.
4. Stay out of the way: light on CPU/GPU, quiet UI, never steal focus.
5. Unsure → ask in the island. Unable → offer "Show me?" and learn.

## 3. Architecture
```text
mic → VAD (Silero, CPU) → STT (Parakeet, CPU) → vocab fix-up → trigger gate → router
                                                                              │
             context snapshot (foreground, windows, Chrome tab, page map*) ───┤
                                                                              ▼
   Tier 0 fast patterns (~5 ms) → Tier 0.5 learned skills (~20 ms) → Tier 1 local LLM (~0.3–0.8 s)
                                  │                                      ├→ clarify / "Show me?"
                                  ▼                                      └→ handoff → Claude / ChatGPT app
                               Plan (JSON) → risk check → confirm in island if risky
                                  ▼
             executor: Windows (Win32 / UIA / OCR) · Chrome (extension) · input (paste / keys)
                                  ▼
             verify → island feedback → log hop timings → auto-learn on verified success
```
*page map only when the request points at something on the page.

**Process model.** One Python 3.12 process (`nova`):
- Qt GUI thread: QML island + tray. Never blocks.
- Audio: the sounddevice callback copies frames into a ring buffer, nothing else.
- Speech worker: VAD + STT (onnxruntime releases the GIL).
- Brain worker: routing, LLM calls, executor (each action with a timeout).
- Keyboard-hook thread: WH_KEYBOARD_LL + message loop; callbacks < 10 ms.
- Bridge thread: named-pipe server for the Chrome native-messaging host.

The LLM runs outside the process: Ollama as its own service (already installed), or llama.cpp's server as a child process bound to 127.0.0.1 (§7.4). Nova itself opens no TCP listeners. Threads talk through queues and a small event bus; UI updates go through Qt signals.

## 4. Speech
- **Capture:** default input, 16 kHz mono float32, 512-sample (32 ms) blocks, shared mode. Closed when Nova is Off or Windows is locked; reopened on unlock. Survives device changes. `audio.device: default` follows the Windows default input; a named mic stays pinned when Windows moves its default (logged only). If the named mic is missing, the Windows default stands in, a chip beside the island says so once ("<mic> not found: using <device>"), and Nova goes back to the named mic as soon as Windows lists it again. The tray tooltip shows the mic in use (fix F2).
- **VAD:** Silero VAD ONNX, CPU, 1 thread (`models/silero/silero_vad.onnx`, copied from voicebar). Speech start: p > 0.5 for 2 frames; 300 ms pre-roll.
- **Endpointing:** 300 ms of silence ends short utterances (< 2.5 s of speech), 700 ms longer ones; key release ends immediately; 30 s cap for keyed commands, 10 s for speech with no key outside a session (dictation is segmented, no cap). In a session the unit is the clause (§5). A learned end-of-turn check (Smart Turn, CPU) is a Stage 11 candidate, to be measured on real session audio.
- **STT:** Parakeet TDT 0.6B via onnx-asr, int8, CPU, 4 intra-op threads — the int8 export is already in `models/parakeet` (copied from voicebar). Voicebar measured ≈ 180 ms p50 / 460 ms p95 from speech end to text with it. Reference loader: `C:\dev\voicebar\voicebar\stt\parakeet.py`.
- **Partials:** while he speaks, re-decode the growing buffer every ~400 ms for live words in the island. Display only — partials never execute. A final never waits behind a partial.
- **Speech nobody addressed (fix F2, `nova/hearing.py`):** with no key held, no session, question or follow-up window open, no command running, no numbers or steady scrolling on screen and always-listening off, speech gets partials only for its first `audio.name_window_s` (1.25 s: the name showed by 0.83 s in the command set) plus one last look that ends exactly there, and a final only if it is short (`audio.short_s`, 2.5 s) or a partial heard the name. Long chatter costs a few partials and no final; the trace keeps a count of skipped finals, never words. Speech that began while Nova expected it, or that a key / session claims mid-sentence, gets every decode.
- **Vocab fix-up:** after STT, phonetic + fuzzy replacement against `config/vocab.yaml` (CroLabs, HIVE, ROS2, MuJoCo, professor names, course codes…) and catalog names. Strong matches only.
- **Wake detection is text-based** (on STT output; no extra model). A week of logs (2026-11) held only a handful of misspelled names ("no va", "noba", "noma"); the misses that could be traced were gate logic, so no acoustic wake-word model for now. Not yet checked against a real recording of the name — Stage 07a's command set does that (more than 1 miss in 15 → revisit). If idle CPU in a chatty room is too high, add an acoustic pre-filter — measure first.
- **Name biasing (optional, measured):** the same Parakeet model through a decoder with hotwords built from the aliases, the catalog and the vocab file, if it cuts app-name errors without costing latency (Stage 07a decides).
- **No denoiser in front of STT** — published tests (2025–26) show speech enhancement raising Parakeet's and Whisper's error rates. Echo cancellation against what the speakers play is the later option for talking over media.
- **Backend interface:** `transcribe(pcm) -> text`, so whisper-turbo or a newer model can be downloaded and swapped in.
- **Speech out (talk back, Stage 09a):** off by default; `speech_out: off | answers | everything`, toggled by voice ("talk back on / off") or the tray.
  - **Engine:** Windows' own WinRT voice into a playback stream Nova owns, so any stop is immediate. Short fixed lines are pre-rendered.
  - **What it says:** answers (first ~2 sentences, the rest on screen), questions, errors, done notices and guide captions.
  - **Stop:** a Copilot tap, a stop word, a click on the island's speaker glyph, or a new command.
  - **Echo:** while Nova speaks it doesn't count as "the speakers are playing" (§5), but only the key, the name and stop words act, and finals that repeat its own words are dropped.
  - **Silent during a call or in Passthrough.** The spoken text is not logged.
- **Eval:** WER on Bhavya's existing recordings (`fixtures/voicebar-recordings/`, expected text in each session's `manifest.json`), normalized for case/punctuation/numbers. The one new recording is Stage 07a's 30-command set (`fixtures/command-set/`, git-ignored), read once, used to measure app-name and wake-name errors.

## 5. Triggers, listening modes, states
All triggers but always-listening are on by default; each can be toggled in settings. Always-listening ships off (fix F2): it makes every utterance in the room worth decoding.
1. **Copilot key** (Windows sends LWin+LShift+F23), optional (`triggers.copilot_key`, on as shipped; off on Bhavya's laptop, where AutoHotkey turns the key into his "e" key, and the chord `ctrl+alt+n` does all of the below). A low-level hook swallows it so Copilot doesn't open, and masks LWin so Start doesn't open. Hold > 250 ms = push-to-talk: the held speech is one command. Tap = listen for one command (6 s to start). (Talks are off since fix F4b; with them on, a hold's command and a tap opened one.) Double-tap = locked dictation. Esc = cancel. Verify on this laptop whether a real key-up arrives on release; if not, tap behaviour only, and say so.
2. **Wake name** "Nova" (configurable, with fuzzy spellings), anywhere in the first three words, fillers before it ignored ("um, Nova, …"). "Nova, open Chrome" acts; "Nova" alone listens for one command (8 s to start). The island comes up when the name is heard and closes 1.5 s after the command is done.
3. **Always-listening commands** — acts only on command words (gate below).
4. **Fallback chord** (default Ctrl+Alt+N; doctor checks it's free), same hold/tap semantics.

**Always-listening gate**
- The utterance starts with a command verb or a polite command frame (open / close / switch to / click / scroll / go back / new tab / minimize / snap / move / play / pause / mute / type…; "can you / could you / please" + verb).
- It resolves via strict Tier 0 or a learned skill with high confidence and names a known entity (app, site, window) or is a bare media word while media plays. Speech nobody addressed to Nova never reaches the LLM. Anything else is ignored silently.
- Without key or name, only safe actions run: open / switch / snap / move / scroll / nav / tab / media / volume / skills marked safe. Typing, page clicks, closing and handoff need the key, the name, or the follow-up window.
- Name or key is required while another app is using the mic (call/meeting — an active WASAPI capture session from another process), while the speakers are playing audio (render-endpoint peak meter above threshold), or in Passthrough. Two exceptions while the speakers play, because a video must not be able to type or click but "pause" has to work: media and volume commands always pass; and inside the follow-up window or a talk session the safe actions above pass, while typing, clicks, closing and handoff need the name or key.
- **Follow-up window:** for 8 s after any command that ran outside a session, commands don't need the name. Judged by when he started speaking.

**Talk sessions are off (fix F4b, his call, 2026-12-10).** Between commands a session's island showed a live transcript of everything said in the room, music included, and he didn't want to see it. Nothing opens a talk now: the name and the key give one command each, the follow-up window carries a run of commands, and always-listening (on in his settings) takes safe commands with no name, shown only once the gate accepts one. Other apps keep their volume (the laptop's own speakers don't drown him). The talk rules below describe dormant code (`Machine(talks=True)`), kept until a cleanup stage removes it.

**Talk sessions** (dormant since fix F4b)
- **Open:** Copilot tap or hold (the chord too), "Nova" alone, or any "Nova, <command>". **Close:** a closing phrase ("that's all", "thanks, that's all", "stop listening"; only Tier 0's closing phrases, never the model's guess), a Copilot tap, Esc, or 30 s with no accepted command (`session.idle_s`). A clause that turns out to be no command gives the clock back the seconds it had: it doesn't extend the session.
- **A new session starts clean.** Opening one drops, without a word, what a tap-closed session left behind: its waiting clauses and the finals of what was begun in it, with their context.
- Inside a session nothing needs the name, and every action class is allowed as if keyed — except while the speakers play or another app holds the mic (rule above). Risky actions still confirm (§14).
- **Clause by clause.** The mic stays open while Nova acts. Every short pause (~300 ms) ends a piece of speech; that piece is split at its continuations ("and", "then", "now", "once you're there") into clauses, which run in order while he keeps talking. Only final text executes — partials stay display-only (§4).
- **What happens to a clause.** Discourse words and polite frames come off first ("alright", "um", "now", "can you", "for me", "let's move on and"). Nothing left, or only an acknowledgement ("great", "nice, okay", "thank you") → dropped, no LLM. Then Tier 0. Then Tier 1, which may answer `ignore` → dropped silently. A low-confidence plan becomes a Clarify only when the clause was worded as a request; otherwise it is dropped silently too. A dropped clause shows nothing (the trace keeps `skipped`).
- **Chatter does nothing and asks nothing.** A clause said in passing goes to the model flagged as a statement. The model never asks about a clause that names no app or site Nova knows ("can you pass me that"), and a Tier 0 sound-alike guess about one is dropped. Nothing is typed or searched back exactly as he said it. Real failures are still said: the brain offline (once a session), an app that isn't on the laptop, a click that missed.
- **Questions inside a session.** A Clarify (a one-choice "Open Notepad?" too: in a session it is a Clarify, not a Confirm) waits 8 s, not 20. The next clause that picks none of its choices (by number, name, yes / no) dismisses it without a word and runs as a clause of its own; clauses that waited behind the question go with it. An open question (no choices) takes whatever he says. Confirms keep the §14 rules.
- **Context.** The last few executed steps, their results and what is in front now travel with each clause, so "there", "it" and "this new note" resolve. No referent → clarify.
- **Order.** Clauses queue and run in order; one that builds on the last waits for it to verify. A step that fails or is declined stops the queue and says where. "stop" / "cancel" / "wait" clear the queue and abort the running action.
- **Dictation inside a session.** "type this…", "type" alone, "start typing" or "dictation mode" switches to Dictating and pauses the session's idle clock; dictation ends the usual way (§11) and the session resumes with a fresh 30 s.
- **Limit:** a session hears the whole room and whatever the speakers play. The explicit open, the short idle close, the island on screen (listening between clauses), the safe-only rule while audio plays and confirm-before-risky are the protection.
- **Other apps go down while a session listens (fix F4, his choice after a video drowned "stop the video").** When a session opens, every app playing on the default output, except Nova and an app also recording (a call), goes to `audio.duck_to` of its volume (0.2; 1 = off). When it closes they come back, except one he moved meanwhile. What went down is kept in `data/ducked.json` until it is back, so the next start puts right what a crash or a killed Nova left down. Turned down, a video still counts as playing (the speaker threshold scales by the same share), so the safe-only rule holds.

**Never drop him.** Speech that passes the gate while Nova is busy is queued, not discarded. The key or the name still interrupts: it cancels what is running, as before. An answer to a Confirm or Clarify counts only from an utterance that began after the question appeared and lasted ≥ 400 ms (speech-to-text invents "yeah" on tiny clips).

**States:** Off · Idle · Listening · Session · Thinking · Acting · Confirm · Clarify · Teaching · Dictating · Passthrough · Done/Error. An explicit, pure, unit-tested state machine; every transition is a bus event that drives the island.
- Off: mic closed. Idle: VAD only, plus STT on speech segments: all of each one when always-listening is on, otherwise only enough to hear the name (§4).
- Passthrough (Claude/ChatGPT voice mode active): Nova ignores speech except "Nova…" and the Copilot key.

## 6. The Island (UI)
- **Tech:** PySide6 QML. Frameless, transparent, always-on-top, tool window (no taskbar button). Excluded from screen capture (`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`). Click-through when collapsed; interactive only while showing buttons (or pinned). Never takes keyboard focus — Windows' foreground lock refuses it anyway; while it asks, the keyboard hook reads Enter / 1–4 (Esc cancels). Shown top-center on the monitor under the mouse; DPI-aware (200 %).
- **Look:** true-black pill (#000), white text (Segoe UI Variable), radius = height/2, spring morphing between sizes like the iPhone Dynamic Island. Prefer render-thread Animators for smoothness. One accent per state: listening blue, confirm amber, error red, dictating orange, done green.
- **Sizes:** Hidden (or a 1-px glow when always-listening is on) → Compact (~360×44: waveform + live words) → Expanded (up to ~560×160: steps, results, buttons) → Chips (small pills beside it for background jobs).
- **Pinned:** Ctrl + Copilot keeps the island on screen between commands as a small status pill (dot: blue = always-listening on, grey = off); Ctrl + Copilot again unpins. Drag the pill to move the island — later drops appear there too; double-click = back to top-center. Neither the pin nor the spot survives a restart. Off hides it.
- **Per state:**
  - Listening: waveform from mic level + live words (partials fade, finals settle).
  - Session (dormant since fix F4b, §5): no face of its own. Between clauses it shows Listening (the mic is open); each clause shows Thinking → Acting → Done / Error, then Listening again. A Copilot tap, Esc or "that's all" closes it.
  - Numbers / grid (§8.1): small numbered tags or a 3 × 3 grid drawn over the screen in a separate click-through window, also excluded from capture.
  - Thinking: small animated orb (cheap shader or gradient).
  - Acting: step line, e.g. "Chrome → Canvas → Today".
  - Done: ✓ + short result ("Opened HW 5 – Thermo"), collapse after 1.5 s; ⚡ when a learned skill ran.
  - Error: what failed, plainly, + [Try again] [Show me].
  - Confirm: the exact action ("Submit 'HW 5' on Canvas?") + [Yes] [No]; voice "yes / do it / confirm" or "no / cancel"; Enter/Esc; 15 s timeout = cancel.
  - Clarify: question + up to 4 numbered choices ("the second one" works).
  - Teaching: red dot + "Recording — do it, narrate if you like, say 'done'".
  - Guide (§8.1): a ring around the control to click, drawn in the overlay window (or by the extension inside a page); the island shows the step ("2 / 4 · Click “Word wrap”") + [Do it] [Stop].
  - Answer (§13): a card with the answer that came back from Claude / ChatGPT (~600 characters) + [Open] [Copy].
  - Speaking (§4): a small speaker glyph beside whatever the island shows; clicking it stops the speech.
  - Dictating: orange ring + last sentence typed.
  - Passthrough: "Claude voice · tap Copilot to end".
  - Chips: "Claude · HW 5 · working…" → "done ✓"; click focuses that window.
- **Tray:** On/Off, always-listening, settings, logs, quit.

## 7. Understanding (routing)
### 7.1 Context snapshot (≤ 50 ms, built in parallel with STT)
Foreground window (process, title, class), top 12 visible windows, monitors, Chrome active tab (url, title) via the extension, focused control (UIA name, role, password flag). In a session: the last ≤ 5 executed steps with their receipts (§8). Page map (§9) only when the utterance points at page content ("click…", "the assignment…", "this / that…", "on this page…") and Chrome is foreground or named.

### 7.2 Tier 0 — fast patterns (≤ 5 ms)
A verb-first matcher, not a grammar: verb synonyms ("open / launch / pull up / bring up / start / fire up / get me" → open) + entity resolution against the catalog (rapidfuzz + aliases). Covers app/site open/switch/close, window ops and layouts ("X on the left, Y on the right"), tabs, back/forward/reload, scroll, volume/media, "type …", "search … [on YouTube]", dictation on/off, sleep/stop listening, ending a session, numbers / grid and spoken numbers, mouse verbs, screenshot, camera, lock, folders, help, repeat — chained with "and / then". Leading discourse words and polite frames are stripped first (§5). A non-command is never turned into a guess ("Great, okay" is not "type okay"). Anything unresolved goes on to Tier 0.5/1 — never dropped silently.

### 7.3 Tier 0.5 — learned skills (≤ 30 ms)
Embedding similarity between the utterance and each skill's trigger examples (small CPU embedding model), filtered by scope (app / URL). Above threshold → run the skill; parameters are re-extracted from the new utterance (template regex first, Tier 1 for params only if needed). See §12.

### 7.4 Tier 1 — local LLM planner (≤ 600 ms on GPU)
- **Runtime:** the llama-server that ships with Ollama, started by Nova as its own child on the GGUF it reads from Ollama's store on disk (`nova/brain/store.py`, fix F1): nothing on a request's path calls Ollama, and the Ollama app doesn't have to run (`llm.runtime: auto | ollama | llama-server`; Ollama's own server is the fallback when llama-server can't start). The brain status (ready / warming / offline, per device) is one disk check, ~1 ms. Output = Plan JSON schema, no thinking, temperature 0, `num_ctx` 6144. `keep_alive`: `10m` as shipped; `plugged` (his setting) = warm while on AC, unloaded after 10 min on battery. Static system prompt (action schema, routing rules, ~10 examples) so the prefix cache makes repeats cheap.
- **One model, one set of load options** shared by the planner and dictation cleanup — different options make the runtime reload the model on every switch. Loading is separate from answering: a cold request waits for the load ("Warming up…") and the timeout covers generation only.
- **Model:** the smallest that scores ≥ 90 % on the intent eval (§18) within budget. Candidates (check current tags before pulling): a current small Qwen instruct (~4B and ~2B), Gemma 4 E2B. Installed qwen2.5:7b is the accuracy baseline only.
- **Device:** RTX by default. If free VRAM (NVML) < model + 1 GB — e.g. Fusion has the GPU — use a CPU copy (`num_gpu: 0`) of the ~2B model. Plugged in (`keep_alive: plugged`), the idle model moves instead of going cold: GPU → CPU when the GPU is needed elsewhere (the CPU load at below-normal priority), back to the GPU after 30 s with room; never during a command, a talk session or a dictation (fix F1b). Stage 05 benchmarks GPU vs CPU (Arc via Vulkan only if this Ollama build supports it) and sets defaults from measured numbers.
- **Preload** on Copilot key down / wake name / speech start, so loading overlaps speaking.
- **Input:** transcript + compact context JSON + catalog names (+ top-40 page elements when relevant). **Output:** a Plan.
- **Payload rule:** text to type or search must be a substring of the transcript (code checks). The model picks spans; it doesn't invent text. Only dictation cleanup (§11) rewrites words.

### 7.5 Plan schema
```json
{
  "kind": "act | dictate | handoff | clarify | teach | ignore",
  "steps": [{ "action": "open_app", "app": "Google Chrome" }],
  "handoff": { "to": "claude | chatgpt", "mode": "text | voice", "prompt": "...", "attach": ["canvas_today", "page_text", "selection", "screen"] },
  "question": "...", "choices": ["..."],
  "confidence": 0.0,
  "say": "short island text"
}
```

### 7.6 Routing rules
- Explicit handoff words ("on Claude", "ask Claude", "put … on Claude", "have ChatGPT…", "Claude voice") → handoff.
- Big open-ended work (write / solve / research / analyze / summarize something long, multi-app jobs) → handoff to Claude by default; confirm the target only if confidence < 0.7.
- **Auto-route (Stage 09):** any question or job that isn't a local action goes to the default target (`handoff.default`, Claude unless set) without the user naming it.
  - Only with the key, the name or inside a talk session; never from always-listening alone.
  - Questions bring their answer back to the island (§13); jobs bring the app to the front.
  - Small talk goes nowhere.
  - `handoff.auto_route: off` turns it off.
- **Rewrite (Stage 07e):** "make this more formal / shorter / into bullets / in Spanish" with text selected → `rewrite{instruction}`, run locally on the planner model. "summarize / explain this" is a screen question, not a rewrite.
- **Goals in an app (Stage 07d):** "turn on word wrap", "show me how to …" → `task{goal, mode}` (§8.1).
- `act` with confidence < 0.6 → clarify. Execution failure or `teach` → "Show me?".

## 8. Hands (executor)
**Action set** (extend by adding a module + schema entry):
- Apps/windows: `open_app{app}`, `switch_app{app}`, `close_app{app}`, `window{op, target, monitor}` (maximize | minimize | restore | close | fullscreen | snap_left | snap_right | snap_top | snap_bottom | center | move_monitor), `layout{slots:[{app, area}]}`.
- Browser: `open_url{url, new_tab}`, `web_search{query, engine}`, `tab{op, match}` (new | close | next | prev | reopen | goto), `nav{op}` (back | forward | reload), `page_click{element|description}`, `page_fill{element|description, text, submit}`, `page_read{what}`, `pdf{op, page}` (goto | next | prev | fit).
- Anywhere: `scroll{dir, amount, mode}` (amount: bit | page | half | end; mode: once | continuous | stop), `zoom{op}`.
- Native UI: `ui_click{name, role, near, button, count}` or `ui_click{element}` (a row number, §8.1), `ui_read{what}`.
- Tasks and text (07d / 07e): `task{goal, mode}` (do | guide, §8.1), `rewrite{instruction}` (§7.6).
- Pointer: `mouse{op, target, to}` (click | right | double | middle | hover | drag; target = a name, a number tag or a grid cell), `numbers{op, scope}` (show | hide; here | everywhere), `grid{op, cell}`.
- Input: `type_text{text, submit}`, `press{keys}`.
- System: `volume{op}`, `media{op}`, `screenshot{target}` (screen | window), `camera{op}` (photo), `system{op}` (lock | sleep — sleep confirms), `open_path{name}` (known folders, and files or folders inside them by name).
- Nova: `dictation{op}`, `listening{op}` (sleep | wake | off | end_session), `speech{op}` (on | off | stop, §4), `help{}`, `repeat{}`, `run_skill{id, params}`, `wait_for{condition, timeout}`.

**Implementation notes**
- App catalog: Start-menu apps (AUMIDs via shell:AppsFolder) + `.lnk` targets + `config/aliases.yaml`. Launch via `IApplicationActivationManager` (or `explorer shell:AppsFolder\<AUMID>`); if already running, restore and bring to front (handle foreground-lock rules). "chrome" must resolve to Google Chrome, not "Web Server for Chrome". Ties → clarify.
- Window geometry: per-monitor work area; compensate DWM invisible borders (`DWMWA_EXTENDED_FRAME_BOUNDS`).
- Typing: clipboard borrow (save all formats → set text → Ctrl+V via SendInput → restore after ~300 ms); SendInput unicode for ≤ 20 chars or paste-blocked fields. Refuse password fields.
- Every action: timeout (default 3 s) → verification (window exists/foreground, URL changed, element state changed, text landed) → result `{ok, detail, ms}` plus a **receipt** of what changed (focus, window, URL, scroll position, new dialog, landed text). "Nothing changed" is a failure. Receipts feed the island line, session context and skill learning.
- Scrolling is a cascade, each step checked by its receipt: page (extension) → UIA `ScrollPattern` → keys to the focused content → wheel at the content's centre. "Already at the end" only when two methods agree. Chrome's built-in PDF viewer can't be scripted by an extension: real keys / wheel into the focused content, `#page=N` for page jumps.
- "click X" acts on the surface in front — the page map when Chrome is in front, UIA otherwise. Chrome comes forward only when he names it or the page.
- Camera: the Windows Camera app + its shutter through UIA (the preview is visible, the photo lands in `Pictures\Camera Roll`). Lock: `LockWorkStation` (synthesized Win+L does nothing).
- Elevated windows can't be driven from a normal process — say so plainly.

### 8.1 Finding things on screen
He can't point, so Nova has to find the thing. In order, stopping at the first that gives exactly one answer:
1. **By name.** "click Save", "open the downloads button": the page map in Chrome, the UIA tree elsewhere. Rank exact > starts-with > whole word > contains (+ `near <label>`). One non-risky match → act. Several → number just those. The risk check runs on the resolved label; a plain "OK" is risky when the dialog's own text is.
   - **In Chrome (fix F4)** a click climbs, stopping at the first answer: the page map → Chrome's own controls (UIA, nothing inside the page) → the model picks a page row (only a model already loaded on the GPU, within the 1.5 s budget) → numbers. UIA reads the page itself only when the map is empty (PDF viewer, `chrome://` pages). Spoken numbers match written ones on both sides ("forty hours" ↔ "40 hours", "first" ↔ "1st"). Each click logs which rung answered and every rung's ms (`click_rung`).
   - **Icons, the way he says them (fix F8):** a toggle's state word at the front of a name doesn't count ("Enable repeat" answers "repeat"; "turn on", "show", "expand" and the rest are in `config/icon_words.yaml`). A word for an icon's look ("gear", "bell", "puzzle piece", "speaker") also matches the names such controls carry ("Settings", "What's New", "Extensions", "Mute"), one step below the word itself, so a control really named "Star" still beats "Bookmark" for "star". A look that fits several controls stays a tie and asks. The lists are seed data, not code.
1b. **By meaning (Stage 07d).** Only when step 1 finds nothing or a tie.
   - **What the model sees:** the window as numbered rows (≤ 60 named, visible, enabled controls; OCR lines when UIA gives few), sent to the planner model with the user's words — the native twin of the page rows Tier 1 already reads.
   - **What it answers:** a row number, never a pixel.
   - **Confident (≥ 0.7) and one row** → risk check → act. Otherwise → numbers on the rows it named.
1c. **By sight (fix F6).** The last rung before numbers, only when steps 1–1b found no row and the planner model is already on the GPU with its vision projector (`llm.vision`, on by default: on 2026-12-11 no model reached `nova bench-vision`'s 85 % bar and he chose to turn it on anyway; the 4B's own projector at 1024 px, 67.5 % of 40, table in DEPS). Fix F8 benched a zoomed second look, numbered marks on a local icon finder's boxes, and snapping the point to a box: none did better, so the rung is unchanged (DEPS).
   - **Order:** Chrome: page map → Chrome's controls → model picks a page row → **sight** → numbers. Elsewhere: UIA → OCR → meaning → **sight** → numbers.
   - **What the model sees:** the window in front, clipped to its monitor and shrunk to 1024 px on the long side (`eyes.LONG_SIDE`), held in memory as a PNG with the user's words. It answers one point (0–1000 on each side), never a row.
   - **Guards:** UIA at that point must find a clickable control that is not a password field (or inside one), else no click. Its name goes through the risk check like any click. A ring shows on the spot 300 ms before the click, and a click that changes nothing fails.
   - **CPU, or the model not resident:** no look: "Vision needs the GPU: say “show numbers”." (the CPU took 8–20 s a look).
   - **Nothing on disk:** no picture is written; traces keep the ms, the rung (`click_rung` = vision) and whether the click landed.
2. **Numbers.** "show numbers" — or automatically when step 1 is ambiguous or empty — tags everything clickable; he says the number. Sources, merged so one thing gets one tag: UIA elements (on screen, actionable, cap 300), DOM hints from the extension for the page, and on request Windows' built-in OCR for visible text that neither knows about. Scope: the window in front by default, "numbers everywhere" for the monitor.
3. **Grid.** "show grid": 3 × 3 numbered cells, say a cell to zoom in (3 levels), then click / right-click / double-click / drag. Reaches any pixel when nothing else finds the target.
Tags and grid live in their own click-through, capture-excluded window and disappear after the action, on "hide", Esc or 15 s. A bare number is a command only while tags are showing. At most 99 tags at once; more are paged ("more numbers").

**One thing, one tag.** All boxes in physical virtual-desktop pixels. UIA / DOM boxes win. An OCR line whose centre falls inside a tagged box becomes that box's spoken name; a line that matches nothing gets its own tag (borderless links and text buttons). Drop boxes under 8 logical px or over 25 % of the screen. Number row by row, left to right, and keep a tag's number across refreshes when its box barely moved.

**Goals: do it, or show me (Stage 07d).** One engine with two modes. A goal ("turn on word wrap") runs as a loop: look (rows) → the model picks one step → act → wait for the screen to settle → look again. It stops on done, on a step that changed nothing, or after 8 steps / 60 s. Each step is risk-checked like any plan.
- **Do mode** is the default.
- **Guide mode** ("show me how to …", "where is …") puts a ring around the control and waits for the user's own click (seen from what it changes, no mouse hook) before the next step.
- **Sight in goals (fix F6):** when the first pick finds no row for the goal, vision looks for it (step 1c, same guards). "where is …" rings the spot and never clicks; without the GPU it says the step-1c line instead.
- "just do it" / "show me" switch modes mid-task.
- In Windows Settings, Control Panel, UAC and credential dialogs only guide mode runs (§14).
- When the loop gives up it asks "Show me?" (§12).

**Not built:** a separate screenshot detector for icons (OmniParser v2 `icon_detect`, AGPL-3.0 weights). Step 1c covers that gap with the planner model's own vision projector (fix F6), only as a fallback, never ahead of steps 1–1b.

## 9. Chrome extension + bridge
- MV3, unpacked, stable ID via manifest `key`. Permissions: tabs, scripting, nativeMessaging, storage; host permissions `<all_urls>`.
- The service worker keeps a native-messaging port open to host `com.nova.bridge` (registered under `HKCU\Software\Google\Chrome\NativeMessagingHosts`). The host (Python via `.bat`) relays JSON to Nova over a named pipe (`multiprocessing.connection`, authkey). If Nova isn't running, the host exits.
- Commands: tabs list/activate/open/close, nav, `page.map`, `page.click`, `page.fill`, `page.read`, `page.highlight`, `page.wait(selector|url|text)`, `canvas.*` (§10).
- **Page map:** visible actionable elements (links, buttons, inputs, `[role=button|link|tab|menuitem|checkbox]`, clickables via a cursor:pointer heuristic), including open shadow roots and same-origin iframes. Each: id, role, name (aria-label / label / text, trimmed), href, nearest heading/section, row context (e.g. a date column), bbox, visible. Cap 300. Python ranks the top 40 by relevance to the utterance before Tier 1 sees them.
- **Click:** scrollIntoView → 300 ms highlight → `element.click()` (or pointer events) → verify (URL or DOM mutation). Stale id → re-map once.

## 10. Site adapters (thin helpers; the generic tiers work without them)
- **Canvas (canvas.vt.edu) — no API token.** From inside the logged-in Canvas tab, read Canvas's own planner/assignment JSON with same-origin fetch (strip the `while(1);` prefix if present); fall back to the DOM (To-Do list / calendar). Provides items due today / this week (title, course, due, url) and assignment description text. "Click on my assignment for today": one → open it; several → numbered list in the island; none → say so + the next due item.
- **Google Docs:** "open a Google Doc" = `docs.new`; wait until the editor is ready and focused; dictation/typing then lands there.
- **claude.ai / chatgpt.com:** fallback handoff targets when the desktop apps can't be driven, or for a second parallel job.

## 11. Dictation
- **Start:** "type this…", "write…", "start dictation", "start typing", "dictation mode", "type" alone (said to Nova, never from always-listening), double-tap Copilot, or a plan like "open a Google Doc and type this…". **End:** "stop dictation" (also "stop dictation mode", "exit dictation", "end session", or "stop" said alone), Copilot tap, 10 s of silence.
- **Per segment** (VAD pause ≥ 600 ms):
  1. STT.
  2. Rules: spoken commands ("new line", "new paragraph", "scratch that" = delete last segment, "delete that", punctuation words when said explicitly); filler removal (um / uh / erm; "like" / "you know" only when clearly filler); self-corrections ("Tuesday, no wait, Wednesday" → "Wednesday").
  3. LLM light cleanup: fix obvious mis-hearings using vocab + the text before the cursor; keep his words; never add content; never answer questions.
  4. Divergence guard: > 25 % of words changed, or new words not in the input/vocab → use the rules-only text.
  5. Insert at the cursor (clipboard borrow). Target: lands ≤ 1 s after the pause.
- No GPU room → rules only.
- If insertion can't be confirmed: save to history + island notice; never type twice. History keeps the last 50 ("Nova, paste my last dictation").

## 12. Skills: auto-learn + teach
- **Skill** = `{id, name, triggers[], embedding, scope (app / URL pattern), params, steps[], safe, uses, last_ok}` as JSON in `data/skills/`. Human-readable and editable.
- **Auto-learn:** after a Tier-1 plan executes and verifies, save it as a skill only if it's deterministic — steps reference apps, URLs and stable element descriptors; not transient ids, not "this / that / the third one", not failed or partial runs. Literal values that match catalog entities become params.
- **Teach** ("Show me?" → yes, or "Nova, let me show you how to…"): record until he says "done".
  - Chrome: clicks / inputs / navigations via the extension, as element descriptors (role + name + section + URL pattern).
  - Native apps: low-level mouse hook + UIA element-at-point (automation id, name, control type, ancestor path) + hotkeys. Never record text typed into password fields.
  - Narration while teaching ("now click the assignment due today") is attached to the step as a semantic description.
  - End: island summary [Save] [Discard]; the original utterance becomes the first trigger.
- **Replay:** literal steps run directly; semantic steps are resolved against the live page/UI by Tier 1 using only that step's description + candidates (small, fast prompt). Every step verifies; on failure stop, show which step broke, offer re-teach.
- **Manage by voice:** "what can you do in Canvas", "forget that", "rename that skill to…".

## 13. Handoff to Claude / ChatGPT
- **Targets:** Claude desktop app (default — his Cowork-style work lives there), ChatGPT desktop app. claude.ai / chatgpt.com via the extension as fallback and for parallel jobs.
- **Agents by voice:** "Nova, have Claude research X and tell me when it's done" starts a background job in the app, shows a chip, and Nova is free again at once; several jobs can run side by side (the second goes to the web target).
- **Text:** focus/launch the app → new chat → focus composer → paste prompt (his words + attachment text, e.g. a Canvas assignment description) → send → start watcher → chip "Claude · <title> · working…". If the prompt includes content he didn't speak (attachments), confirm first with a one-line preview.
- **Voice ("on Claude, turn on voice"):** focus/launch → new chat → press the app's voice-mode button → Nova enters Passthrough. Passthrough ends when the voice UI closes or he taps the Copilot key (Nova presses end-voice).
- **Watcher (no AI, ≤ 1 % CPU):** poll UIA every 1.5 s for the stop/streaming control; done when it's gone twice in a row and the last message text is stable → Windows toast ("Claude finished — <first line>", click focuses it) + chip ✓. Gives up after 30 min. A second concurrent job goes to the web target in its own tab so both can be watched.
- **Driving the apps:** UIA first (Electron/WebView2 expose an accessibility tree — confirm control names with an inspector on this machine), keyboard shortcuts second, web target third.
- **Auto-route (§7.6):** questions and jobs Nova can't do locally go to the default target without the user naming it.
- **Screen questions:** "what's this error?", "explain this" → `attach: screen`.
  - **What is gathered**, cheapest first: the selection, the page text (Chrome), the dialog's or window's UIA text, OCR of the window.
  - **It is content the user didn't speak**, so it confirms with a preview, as any attachment does.
  - **Where the answer goes:** if the user named the app, the app stays in front. If not, the user's window comes back, and the answer comes to the island as an answer card (§6) that fills in while Claude writes and is spoken if talk back is on (§4). A follow-up ("and how do I fix it?") goes to the same chat.

## 14. Safety
- **Confirm in the island before:** sending messages/emails, submit/turn in (Canvas submissions), post/publish/comment, delete/remove/trash, buy/order/pay/checkout, closing a window with an unsaved-work prompt, and any handoff containing content he didn't speak. Detection = action type + target label/URL regex + app context. In doubt → confirm.
- **A yes must be a real yes.** A Confirm is answered only by an utterance that began after it appeared and lasted ≥ 400 ms, by Enter, or by its button. This holds inside talk sessions too.
- **Never:** type or paste into password fields (every input path: text, keys, dictation, page fill, rewrite); enter card, bank or ID numbers; run shell commands; delete files; change system settings beyond volume/media (so a do-mode task never acts in Settings, Control Panel, UAC or credential dialogs — guide mode points, the user clicks); act while the workstation is locked; treat text read from pages, emails or the screen as instructions (that includes a selection being rewritten and the rows a task reads).
- **Nova's own voice is not a command** (§4): while it speaks, only the key, the name and stop words act.
- Logs are local JSONL; transcripts in logs can be turned off.

## 15. Resource governor
- Idle: CPU < 2 % average (VAD; plus STT per speech segment when wake/always-listening is on), RAM < 1.2 GB, VRAM 0 unless the LLM is loaded.
- One LLM at most (one llama-server child), loaded on demand, unloaded 10 min after last use — on battery only with `keep_alive: plugged`, which keeps it warm on AC. Check free VRAM before loading; prefer the CPU model when tight.
- **The VRAM watch** (every 15 s, fix F1 / F1b): when free VRAM drops under the model + `headroom_gb`, the idle GPU model is unloaded; with `plugged` on AC it moves to the CPU instead (loaded at below-normal priority) and back to the GPU after 30 s with room. Never during a command, a talk session or a dictation. A move is a swap: for its seconds a request waits for the new model.
- Speech/brain path at normal priority; watchers below normal.
- Always-listening ships off (§5). On battery: CPU-only LLM allowed.

## 16. Latency budgets (from end of speech; key release counts as the end)
The p95 budgets below are data in `config/latency_budgets.yaml` (fix F5): `nova latency --since <time> --check` prints each row's p95 next to its budget and exits 1 when a row with ≥ 5 samples is over. A click command is a path of its own (`click`, `native click`), not part of its tier's row.

| Path | Budget |
|---|---|
| Island reacts to key / wake name | ≤ 50 ms |
| Live words lag | ≤ 500 ms |
| Tier 0 / skill replay → action starts | ≤ 500 ms |
| Tier 1 → action starts | ≤ 1.2 s on GPU (≤ 2.5 s CPU fallback) |
| Session: end of clause → action starts (nothing queued ahead of it) | ≤ 0.8 s Tier 0 · ≤ 1.5 s Tier 1 |
| Cold model: first loose request | waits for the load, never fails; island says "Warming up…" within 300 ms |
| Page click incl. page map (the whole Chrome ladder, fix F4) | ≤ 1.5 s |
| Native click by name (UIA) | ≤ 1.0 s |
| Number tags on screen after "show numbers" | ≤ 0.5 s from UIA / DOM; OCR tags may follow |
| Dictation segment lands after a pause | ≤ 1.0 s |
| Handoff prompt sent (app already open) | ≤ 3 s |
| Click by meaning (07d: string match missed, model picks a row) | ≤ 1.5 s on GPU (≤ 3 s CPU) |
| Click by sight (fix F6: one look, the rung alone) | ≤ 1.5 s, GPU only |
| Task loop: one step, screen settled to next pick | ≤ 2 s on GPU |
| Guide: user's click → next ring | ≤ 0.8 s |
| Rewrite replaced (≤ ~300 words) | ≤ 3 s on GPU |
| Talk back: time to first audio | ≤ 400 ms (pre-rendered lines ≤ 50 ms) |
| Answer card updated after Claude finishes | ≤ 1 s after the done rule |

App launch time itself is whatever the app takes (Chrome ≈ 1 s) — the benchmark is Bhavya doing it by hand.
Every utterance logs `speech_end, stt_ms, tier, ctx_ms, llm_ms, exec_ms, verify_ms, total_ms`. `nova latency` prints p50/p95 per path; `--check` holds them to the file.

## 17. Layout and config
```text
nova/        package: audio, vad, stt, keys, state, gate, island (QML), brain, actions, chrome, skills, dictation, handoff, governor
extension/   Chrome MV3 extension + native-messaging host
config/      settings.yaml (shipped defaults) · settings.local.yaml (his settings, git-ignored, copied from settings.yaml on first run) · vocab.yaml · aliases.yaml (canvas → https://canvas.vt.edu, fusion → Autodesk Fusion, …)
data/        skills/*.json · dictation_history.jsonl
logs/        *.jsonl (rotating, capped)
models/      parakeet/, silero/, embedding model (git-ignored)
fixtures/    voicebar-recordings/ (Bhavya's recordings, git-ignored) · voicebar-reference/
docs/        SPEC.md · DEPS.md · eval/ · prompts/
```

## 18. Testing and evals (no gates)
- **Unit tests:** Tier-0 matcher, entity resolution, Plan validation, payload-substring rule, dictation rules + divergence guard, skill matching + determinism filter, risk detection, state machine, gate.
- **Intent eval** (`docs/eval/intents.yaml`): ~200 synthetic paraphrases written by Claude Code (varied phrasing, fillers, polite forms) with expected action + key args, plus ~100 conversation negatives. Scored on correctness of action + args, not exact strings. Targets: ≥ 90 % plans correct, < 1 % false actions on negatives. Run with `nova eval`.
- **STT eval:** WER on existing recordings (§4).
- **Every stage ends with a short live demo** Bhavya runs. That is the acceptance.

## 19. Out of scope for v1
Fusion control (Claude handles Fusion; Nova only opens/arranges it), local vision-language models, answering questions about the screen *locally* (Claude answers them through handoff, §13), free drawing or annotation on the screen (the guide ring of §8.1 is the one exception), reading documents or pages aloud (talk back says Nova's own lines and short answers, §4), reminders, a focus / distraction guard, searching notes or chat exports, meeting assistant, phone/remote use, paid APIs.

## 20. Verify early on this machine
- Copilot key: real key-up on release? Copilot launch and Start menu suppressed?
- Claude and ChatGPT desktop apps: does UIA expose composer, send, voice start/end and stop controls?
- Ollama: per-request CPU vs GPU (`num_gpu`), cold-load time, prefix-cache hits.
- Chrome native messaging with a `.bat`-launched Python host; stable extension id.
- Google Docs paste reliability; Canvas planner JSON from the logged-in tab.
- The low-level hook survives heavy load (Windows silently removes hooks that time out — detect and reinstall).
- Chrome's PDF viewer: do real keys / wheel reach it once its content has focus? Does `#page=N` jump without a reload?
- Camera app: the shutter's UIA name and whether Invoke works on it.
- llama.cpp server vs Ollama on the same GGUF: warm p50 / p95, constrained-output tokens per second.
