# Fix F3: sessions everywhere

**Read:** CLAUDE.md, SPEC §5 (talk sessions), §11, §16; GOTCHAS "Talk sessions (07b)"; `docs/prompts/07b-sessions.md`; `DIAGNOSIS.md` cause 6. Needs F1 and F2 merged.
**Goal:** a trigger opens a session every time; nothing else does. Inside it he talks naturally: commands act in order, and chatter does nothing and shows nothing. The session pill makes it obvious that Nova is listening and how to stop it.
**Branch:** `fix/f3-sessions` from `origin/main`.

**His decision (2026-12-01): every trigger opens a session.** That means "Nova", "Nova, <command>", a key tap and a key hold. There's no separate one-command mode.

Measured on his laptop:
- **Nov 27 demo** (a session opened by "Nova"): every clause went to the model, including "type", "Dictation mode", a sentence with his name, and single words. Each failed after 2 s because Ollama was down (fixed in F1). He was trying to dictate.
- **Nov 28:** "Nova?" opened a session, and he closed it with the stop button 3.5 s later.
- **AGENTS.md status:** the 07b session pill has never been seen on a real screen. Known issue: "a session opened by name while a tap-closed session's clauses still run mixes their context".

## What is already there (main @ 5299600; find things by name)
- **Sessions:** `Talk` in `nova/state.py` (SPEC §5).
  - Opened by a key tap, "Nova" alone, or "Nova, <command>".
  - Closed by a closing phrase ("that's all", "thanks, that's all", "stop listening"), a key tap, Esc, or `session.idle_s` (30 s) without an accepted command. The pill shrinks over the last 5 s.
  - A key hold is push-to-talk for one command, ending on release.
  - While a session is open, speech is attentive (VAD every frame).
- **Clauses:** `nova/clauses.py` turns one final into ordered clauses, strips polite and discourse frames, and marks small talk. `Skipped` covers clauses that don't act.
- `nova eval --sessions [--replay N]` uses `docs/eval/sessions.yaml`, `nova/session_eval.py` and `nova/tts.py` (a SAPI voice into a WAV). It reported 40/40 and 0 actions on small talk at 07b.
- **Dictation:** Tier 0 catches "start dictation", "dictate", "type this…" and "open X and type this". A bare "type" or "dictation mode" goes to Tier 1 today.
- **Keys:** on his machine the key is the chord (`ctrl+alt+n`), because Copilot is off (F1 step 0). Teammates keep Copilot. Same semantics for both.

## Decided: build it this way
1. **A hold opens a session too.** The held speech is the first command, and the session stays open after the release.
   - A tap opens a session, or closes the one that's open (as today).
   - A hold inside an open session is push-to-talk for one clause; it doesn't close anything.
   - Same semantics for the chord and for Copilot. SPEC §5 changes to say so.
2. **Non-commands are quiet.** A clause that doesn't plan shows nothing: no error state, no "That didn't sound like a command for me." That covers Tier 0 none plus Tier 1 ignore or no plan. The trace keeps `skipped`.
   - Skipped clauses don't extend the idle clock.
   - A real failure is still said: the brain offline (once per session, F1), an app not found, a click that missed.
3. **Dictation inside a session.**
   - A bare "type", "dictation mode" or "start typing" starts dictation. Extend Tier 0's existing dictation entry; don't add a new list.
   - Dictation pauses the session. When dictation ends (tap, "stop dictation", 10 s of silence), the session resumes with a fresh idle clock.
4. **Fix the context mix.** A new session cancels whatever clauses of a closed session are still queued, and their context goes with them (the known 07b issue).
5. **Order and speed.**
   - Clauses run in order.
   - **Budget, nothing queued ahead (SPEC §16):** end of clause to action ≤ 0.8 s for Tier 0, ≤ 1.5 s for Tier 1.
   - **With chatter queued ahead:** the next real command may wait for at most one chatter clause's model call. Measure this. If it's over budget, propose the fix in the report; don't guess.
6. **The pill shows the session plainly:**
   - that it's open and listening, with the live words;
   - which clause it's working on;
   - how to close it ("that's all · Esc").

   Look at it on a real screen (ask once) and fix what's unreadable at 200 %.

## Probe first
- a. With the brain up (F1): `nova eval --sessions --replay 3`. Get the baseline numbers: pass count, actions on small talk, p50/p95 per tier.
- b. **Chatter replay.**
  - Add 5 scripted sessions to `sessions.yaml`. Each has 3–6 commands with made-up chatter clauses between them: talking to a friend, reading something aloud, half sentences.
  - Replay them through TTS.
  - Record the real-command latency after chatter, and the actions taken on chatter (target 0).
- c. **Today's state for each trigger:**
  - what a hold does;
  - what a bare "type" does;
  - what shows on the screen for a skipped clause.

## Build
Tests first: the pure state machine and `clauses.py`. Order:
1. Hold → session.
2. Quiet skips + idle clock.
3. Dictation inside a session.
4. Cancel on a new session.
5. The pill on a real screen.
6. SPEC §5 and §11 text.

## Verify yourself
- `uv run pytest`.
- `nova eval --sessions` → all pass (≥ 40/40 plus the 5 new), with 0 actions on small talk.
- The chatter replay meets the budget in Decided 5, or reports the gap.
- `nova eval` (intents) holds ≥ the 07e number (96.2 %).

## Live demo (Bhavya, 3 min)
1. "Nova, open Notepad". The session stays open. Then:
   - "type" … "hello this is a test" … tap to stop dictation;
   - "make it full screen";
   - talk to someone for 10 s (nothing happens, nothing shows);
   - "close it" → "don't save";
   - "that's all" closes the session.
2. Hold Ctrl+Alt+N, say "open YouTube", release. The session is open. Say "search lofi hip hop", then press Esc to close.
3. Say "Nova" alone, wait 30 s: the pill shrinks and closes.

## If usage runs short
Stop after any of these, with its demo line working:
1. Hold → session + quiet skips.
2. Dictation inside a session.
3. The context-mix fix.
4. The pill pass.

Commit as you go; close with `fix F3: sessions everywhere`. Report.
