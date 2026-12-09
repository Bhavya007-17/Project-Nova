# Fix F2: ears that stay light and sharp

**Read:** CLAUDE.md, SPEC §4, §5, §16; GOTCHAS "Audio and speech-to-text" and "Windows input and focus"; `DIAGNOSIS.md` causes 3–5. Needs F1b merged (his settings in `config/settings.local.yaml`).
**Goal:**
- With nobody talking to Nova, it costs almost nothing, however much the room or a video talks.
- "Nova, …" is heard the first time.
- The keyboard hook never drops under load.
- The Copilot key stays his "e".

**Branch:** `fix/f2-ears` from `origin/main`.

Measured on his laptop (logs Nov 2–28):
- **Nov 27 14:32 → Nov 28 12:13, on "USB PnP Audio Device".** Windows switched the default mic at a screen unlock.

  | | USB mic | Laptop array |
  |---|---|---|
  | Utterances decoded / accepted | 972 / 1 | |
  | Hit the 10 s cap | ~200 | |
  | STT p95 | 1.16–1.19 s | 0.31–0.35 s |
  | Finals queued, p95 | 1.30–1.32 s | |
  | Final, p95 | 1.42–1.56 s | 0.74 s |
- **Un-named commands accepted: 6 in a month**, out of ~9,300 decoded utterances. None since Nov 13. Every utterance still gets partials every 0.4 s and a final.
- **The 07d prefetch ran UI Automation snapshots on background speech 5×** on Nov 27–28 (Terminal, Chrome, Claude; 36–405 ms each).
- **Nov 28 00:25, during that load:** "keyboard hook reinstalled: a key event reached the hook late", then "raw input saw keys the hook missed". Windows had dropped the hook until the watchdog put it back.
- **Since Dec 2** his settings pin the laptop mic and turn always-listening off. The shipped defaults still say `default` and `true`.

## What is already there (main @ 5862457 + F1b; find things by name)
- `nova/audio.py`:
  - MME input. `"default"` follows the Windows default, polled every 2 s (`POLL_DEFAULT_S`), and reopens when it changes.
  - Any other value is matched against part of a mic's name. If nothing matches, it logs "no mic matches …; using the Windows default" and uses the default.
- `nova/speech.py`:
  - **Partial lane:** every utterance gets a `_Talk` at `SpeechStarted` and partials every `PARTIAL_EVERY` (0.4 s) over a window of ≤ `PARTIAL_WINDOW` (5 s).
  - **Final lane:** finals.
  - **State from triggers:** `set_held`, `set_attentive`, `set_dictating`, `set_talking`.
  - **Cap:** speech nobody addressed is capped at 10 s (`vad.unaddressed`).
- **The wake name comes from partials:** `triggers.py` turns a `PartialTranscript` into `WakeHeard`, and `state._wake_heard` goes to LISTENING ("heard the name") with `Preload("wake")`. The name counts within the first 3 words (07a).
- `nova/brain/brain.py`: the `Prefetcher` hears every `PartialTranscript` while Nova is idle (`prefetch.wants_snapshot`: "click…", "show me…", "where's…", "turn on/off…"). Whether anyone addressed Nova isn't checked.
- `nova/hook.py`:
  - LL hook on its own thread. The raw-input watchdog and the late-callback check (`LATE_MS` 150) reinstall it. A reinstalled hook is first in the chain again, ahead of AutoHotkey's.
  - `HookStats` has `late`, `raw`, `reinstalls` and `mean_ms`.
  - Every part of Nova (audio, VAD, two Parakeet lanes, UIA, OCR, Qt) shares this process and its GIL.
- `nova/keys.py`: `VK_F23`. With `copilot` off, F23 falls through to the chord, Esc and `_answer` checks. `_answer` takes every key while a card is asking. Ctrl + Copilot is the pin (`_pin_down`).
- **The brain's status (F1):** `Brain.status.said`, shown as `BrainStatus.line`. `nova/brain/upkeep.py` beats every 15 s on its own thread.
- `fixtures/command-set/`: his 30 read commands (31 files with the manifest), half of them starting "Nova, …". Local only, git-ignored.

## Decided: build it this way
1. **Health line,** written to `nova.log` every 60 s:
   - process CPU % of one core (`time.process_time()`) and RSS MB (`GetProcessMemoryInfo`);
   - partial and final decodes per minute, and decode-seconds per minute;
   - hook `late` / `reinstalls` since the last line;
   - the mic in use;
   - the brain status (F1).

   One line of `key=value`, from a thread that isn't the audio thread. No new dependency. This is the meter for this stage and for F5's soak; Stage 11's soak line extends it later.
2. **Mic surprises are visible.**
   - If the configured mic isn't found, the island says so once ("Laptop mic not found: using <name>"), not just a log line. Nova goes back to the configured mic as soon as it reappears.
   - With a named mic configured, a change of the Windows default does nothing (it's logged only).
   - The tray shows the mic in use.
3. **Speech nobody addressed** means: no key held, no session open, not dictating, no follow-up window open, no question or confirm waiting, and `always_listening: false`. The state machine already knows all of these; push one `expecting` flag to speech the way `set_attentive` is pushed. For that speech:
   - **Partials:** decode them only while the name can still come, i.e. until `W` seconds after speech start.
     - Measure `W` on `fixtures/command-set`: the latest time the name shows up in a partial, plus one partial interval.
     - Store it in settings with the date and its source; GOTCHAS gets the numbers. A reasoned guess is ~1.5–2 s: check.
   - **Name heard in time:** the utterance is addressed from there on, through today's path.
   - **No name by `W`:** no more partials. No final either, unless the utterance ended within `W`.
     - So short utterances ("Nova?", "Nova, open Chrome") keep today's final. Hearing them never depends on a partial landing.
     - Long chatter costs a few partials and nothing else.
   - **`always_listening: true`:** exactly today's behaviour.
   - **Shipped default:** `always_listening: false` (`DEFAULT_YAML` and `config/settings.yaml`). SPEC §4 says so, and that a named mic stays pinned.
4. **Prefetch only for claimed speech:** a key held, a session open, or the name heard. Nothing on un-addressed partials.
5. **The hook under load is a measured decision.**
   - With 3–4 in, run the load test below. If `late` or `reinstalls` is above 0, move the hook and its raw-input watchdog into a small child process: `nova/keyhost.py`.
     - It runs under `pythonw` and talks over a named pipe.
     - It swallows only the keys Nova has armed: the chord, Esc, the card keys.
     - Nova pushes the armed set to it.
   - If both stay 0, keep the hook where it is and write the numbers in GOTCHAS.
6. **The Copilot key is his.** With `copilot_key: false`, nothing in Nova may swallow `F23` or mask `LWin`. That includes Ctrl + Copilot, a card that is asking, and the moment after a hook reinstall. Write a test for that verdict.

## Probe first
- a. **Baseline.** His settings, Nova idle. Play a talk video or podcast he picks through the laptop speakers for 10 min (ask once). Record the health lines: CPU %, decodes per minute, decode-s per minute, hook stats.
- b. **Wake timing.** Feed `fixtures/command-set` through the live speech path (`nova listen --wav`, not the bench). Measure, per "Nova, …" file, the time from speech start to the first partial that shows the name. This gives `W`. Don't print the texts.
- c. **Today's `W` exposure.** In the traces (counts only), how many un-addressed utterances run longer than the `W` you found?

## Build
1. The health line.
2. The decision of which decodes run for un-addressed speech: a pure function, tested first. Then wire it into `speech.py`, and change the shipped default.
3. The prefetch gate.
4. The island and tray mic notices.
5. The load test. If it demands it, `keyhost.py`.
6. GOTCHAS:
   - the `W` measurement;
   - CPU before and after;
   - hook stats under load;
   - "MME `default` follows the Windows default; a named mic doesn't".

## Verify yourself
- `uv run pytest`. Cover:
  - the decode decision table (addressed flags × utterance length × name seen);
  - the prefetch gate;
  - the `copilot_key: false` verdict;
  - the mic-missing notice.
- **Command-set replay** with the new gating: the same number of `WakeHeard` as before (count it), the same Tier 0 plans, and STT p50/p95 within ±20 ms.
- **Load test:** the same 10 min as probe a. Decode-seconds per minute at least halved (check: it's a target, not a measurement). CPU % reported. Hook `late` 0 and `reinstalls` 0.

## Live demo (Bhavya, 3 min)
1. The podcast plays for 10 min while he does something else. Then "Nova, open Notepad" → it acts the first time.
2. In Notepad, the Copilot key types "e" while Nova runs. Ctrl+Alt+N opens a talk session (the listening face); Esc closes it.
3. If he has a USB mic or headset: plug it in. Nova stays on the laptop mic, and the tray says so.

## If usage runs short
Stop after any of these, with its demo line working:
1. Health line + un-addressed gating.
2. Prefetch gate.
3. Mic notices.
4. `keyhost.py`: only if the load test demands it.

Commit as you go; close with `fix F2: light ears`. Report the before/after table.
