# Fix F4b: one command at a time (sessions off)

Design agreed with Bhavya on 2026-12-10, before the F5 gate. Status: **approved by him on 2026-12-10; built on `fix/f4b-one-command`. Merged (PR #42) without its live demo, his call: he runs it with F5's soak and live script in F7 (`F7-live-runs.md`).**

## Why
A talk session keeps the island on screen and shows a live transcript of everything said in the room between
commands: his talk to other people, half sentences, music playing out loud. When he is looking at the screen and
not talking to Nova, that is annoying. He wants Nova always ready in the background with nothing on screen; when he
gives a command, the island pops up, shows that command, does it, and closes. "Session" is a word he doesn't want to
think about: nothing to start, nothing to close.

## Goals
1. **"Nova, <command>" or a key hold = one command.** The island comes up when the name is heard (the partial-based
   `WakeHeard`, as today), shows his words live, does the command and closes `DONE_S` (1.5 s) after Done. An answer
   to read still stays up to `MAX_HOLD_S`. Several steps in one breath ("open Notepad and type hi") are one command
   planned as several steps (in the intent eval: "open notepad and type hello").
2. **"Nova" alone or a key tap = listen for one command**, then as 1 (`WAKE_WAIT_S` 8 s, `TAP_WAIT_S` 6 s).
3. **Without the name** (his option A):
   - the 8 s follow-up window after every command comes back, renewed after each one, so a run of commands flows
     without the name;
   - always-listening is on in his `settings.local.yaml`: strict Tier 0 safe commands any time (apps, sites, media,
     volume, scroll, tabs); typing, clicking and closing out of nowhere still need the name;
   - nothing shows until the gate accepts it (the island shows partials only while Listening or Dictating), then the
     island shows what it heard and acts. Always-listening keeps its 1-px glow (SPEC §6).
4. **Other apps keep their volume.** On the laptop's own speakers Nova hears him over music (F4 demo 3); only external
   speakers drowned him (GOTCHAS), and he uses the laptop speakers. The F4 turn-down ran only when a talk opened, so
   with talks off it never runs: nothing to build.
5. **Nothing opens a talk session.** Not the name, not the key, not a phrase.

## Non-goals
- Deleting the session code. It stays, unreachable, with its tests; a later cleanup stage removes it once he has used
  one-command mode for about a week and still wants it.
- The model judging every sentence for commands without the name (his option B, rejected: the GPU model busy on every
  sentence in the room, fans and battery, VRAM next to Fusion, more wrong actions on talk and podcasts).
- Detecting a run of commands and turning it into a session. A "start a session" phrase.
- Turning other apps down at any point (his call: the laptop speakers don't reach the mic).
- Changing always-listening's safe list, the speakers rule, or the shipped default (always-listening ships off, F2).

## Anti-goals (a failure even if it works)
- The island shows words for speech nobody addressed to Nova.
- Music or a podcast does anything beyond media and volume (the existing speakers rule).
- A type, click or close without the name outside the follow-up window.

## Approaches
- **What runs without the name:** A, limited (strict safe list any time + any command in the 8 s window): **picked.**
  B, the model judges every sentence: rejected (above).
- **How to build it:**
  1. Switch sessions off and keep the code: small, reversible, dead code to step around.
  2. Delete sessions now: the code matches the behaviour, but a big rewrite of the state machine core (≈190
     mentions in `state.py`, 60 in `speech.py`, the brain, the island, the gate, the 760-line session eval, 22 test
     files), hard to undo.
  3. **Switch off now, delete later: picked.** The behaviour he wants quickly and reversibly; the risky deletion
     happens alone, once the behaviour is settled.
- Rejected on the way: sessions only from a key tap (the bubble problem comes back on every tap); a "start a session"
  phrase; an automatic session for a run of commands (the bubble would come up by itself, and a run with music or
  talk in it would fool the guess).

## Design
- **State machine (`nova/state.py`).** The places that open a talk (`_opening` after a hold's command, "Nova,
  <command>", the wake session's command; `_open_talk` on a tap) don't, unless the machine is built with talks on.
  A tap goes back to Listening for one command with `TAP_WAIT_S`. With no talk open, a finished command sets
  `follow_up_until` (the existing path for `talk_command` false). The talk code paths stay as they are.
- **His settings.** `triggers.always_listening: true` in his `config/settings.local.yaml` (the tray's "Always
  listening" item writes it). The shipped `settings.yaml` stays off.
- **Latency.** Commands go back to the `tier 0` / `tier 1 GPU` rows and their budgets (500 / 1200 ms).
- **Docs.** SPEC §5 (sessions off: one command per name or key, the follow-up window, always-listening; the
  turn-down goes dormant with talks), §6 (the
  island), §16 if a row changes; README (Try it, the key); AGENTS (status row); GOTCHAS (why sessions are off);
  `F5-gate.md`'s live script lines that assume sessions, rewritten for one-command mode.
- **Tests first:** the state machine for each path (name + command, name alone, hold, tap, follow-up chain, a
  no-name safe command, a no-name type outside the window), no turn-down on any of them, and the island view showing
  nothing for an always-listening final until it is accepted.

## Left to the builder
- How talks are kept reachable for their own tests (a `Machine` field, not a user setting).
- The test layout and the exact docs wording.

## Live demo proves
1. Five minutes of music on the laptop speakers while he talks normally: the island shows no words unless he says
   "Nova" or a command is accepted.
2. "Nova, open Notepad and type hi": one command, then the island closes.
3. Four commands in a row, the last three without the name, each within 8 s of the one before.
4. A tap, then a command: one command, then closed.
5. A safe command with no name a minute after the last one (always-listening): hidden until it acts.

## Risks
- `tier 1 GPU` p95 was 1,358 ms in sessions; the one-command budget is 1,200 ms, so the F5 check may fail on that
  row. Report it; don't loosen the budget.
- Always-listening transcribes every sentence: about half a core more (F2's numbers).
- "Nova" said in passing still brings the island up (as before sessions).
