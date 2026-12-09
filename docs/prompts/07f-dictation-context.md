# Stage 07f — Dictation knows where the words go

**Read:** CLAUDE.md, SPEC §7.1, §11, §14, §16; GOTCHAS "Dictation" (the paste quirks), "Local LLM", "Windows input and focus" (Chrome's first UIA question lies; UIA wakes Chromium's accessibility tree) and "Chrome extension". Needs 07a (cleanup running live with its guards) and the fix track (`stable-2026-12`, F5). Independent of 07b–07e and of 09b.
**Goal:** the misheard-word fix knows where the text is going: the app, the window title, the site, the text on both sides of the caret, and the selection. A name that the cursor's surroundings make obvious gets spelled right, with no extra wait.
**Branch:** `stage-07f-dictation-context` from `origin/main`.

Added 2026-12-02. Commercial dictation tools send all of this with every dictation and start reading it when recording starts, in parallel with the speech, so the read costs nothing at the end. Nova does the same on the laptop.

**Reference code** (tests included): `C:\dev\nova-ports\nova_ports\context.py` on Bhavya's laptop (`DictationContext`, `trim_before/after`, `site()`, `capture_parallel`). If the folder isn't there, ask him where his `nova-ports` copy is. Copy and adapt it; never import from that folder. Its docstrings name another product and its source lines: leave those out of Nova's copy.

## What is already there (read 2026-12-02 on `main` @ 5862457; find things by name)
- **`dictation/cleanup.py`:**
  - `request(text, before)` sends `{"before": before[-BEFORE_CHARS:], "text": text}` with `BEFORE_CHARS = 200`.
  - `prefix(terms)` is the static system prompt plus examples, byte-identical between calls for the prompt cache.
  - The model lists fixes; `guard()` and `apply_fixes()` keep it from rewording.
- **`Cleaner`** runs on the planner's model. After F1b it checks the brain status and falls back to rules only when the brain is offline.
- **Text before the caret:**
  - **Chrome:** through the extension, no UIA. `ChromeApi.caret()` → `content.js` `caret(limit, opts)` gives `before`, and `selected` for 07e. It refuses secret fields and knows Google Docs. See `hands.py`, the dictation reads.
  - **Other apps:** `uia.FocusReader.caret(limit=300)` gives the text before the caret, and `selection(limit)` gives the selection (07e).
- **Nothing reads the text after the caret.**
- `brain/prefetch.py` (07d) reads UIA while he is still talking. After F2 it runs only for claimed speech, and only for guide / click requests.

## Decided — build it this way
1. **New request fields,** each only when non-empty:
   - `app`: the process name ("WINWORD", "slack").
   - `title`: the window title, ≤ 80 characters.
   - `site`: the host plus the first path segment (`docs.google.com/document`), never a query or a fragment.
   - `after`: ≤ 100 characters after the caret, cut at a word.
   - `selected`: when dictating over a selection, ≤ 200 characters.
   - `before` stays at 200.
2. **The static prefix changes once and then stays fixed.**
   - One rule sentence: the fields say where the text goes, and they only help spell names and terms. They never change wording.
   - One new example pair: an app or site field fixes a product name.
   - Count the prefix's tokens before and after.
3. **Data, not instructions** (SPEC §14): `title`, `after` and `selected` are fenced like `before`. Instructions inside them are ignored.
4. **Reading `after`:**
   - **Chrome:** `content.js` `caret()` gains an `after` option. For a field it's the value after the selection end; in a contenteditable, the text after the range. This is content script v4: reload the extension once.
   - **Other apps:** a new `FocusReader.after_caret(limit=100)`. It takes the caret's degenerate range from TextPattern, moves its end forward by `limit` characters, and reads the text. It runs on the same thread and under the same timeout as `caret()`.
   - Apps that give nothing (no TextPattern, Google Docs' canvas) are fine.
5. **When it is read:**
   - At dictation start (key down / "type this"), all reads run in parallel with a 350 ms total budget (`capture_parallel`). A slow provider loses only its own field.
   - Before each later segment, the reads run again only if the focused window or control changed.
   - Password fields: nothing is read (`Focus.password`, re-asked for Chrome per GOTCHAS; the extension's `secret`).
6. **Not doing:** per-app *style* lines that rewrite the text. Nova's cleanup only fixes mishearings; "make this more formal" is 07e's job.
7. **Integration vocabulary:** if 09b is built, every manifest's `asr.vocabulary` joins `prefix(terms)`.
8. **Logs:** field names and lengths only, never the text.
9. **Docs:** SPEC §11 gets the cleanup context: `before` (200), `after` (100), `selected` (200), `app`, `title` (80), `site`. Read at dictation start in parallel (350 ms budget), refreshed only when focus changes, never from a password field, always fenced as data.

## Probe first
- a. Text after the caret in Notepad, Word (if installed), Gmail compose (the extension), Google Docs (expect nothing), Slack or Discord (Electron, UIA) and VS Code. Record which give text and how long each read takes.
- b. Time from dictation start to the first segment's cleanup call in the logs (p50 / p95). If the context reads finish inside it, they add nothing to the end.
- c. Cleanup warm latency and prompt tokens with and without the new fields, on the GPU and on the CPU.

## Build
1. `FocusReader.after_caret()` (UIA), the `after` option in `content.js`, and the pure helpers from the port (`trim_after`, `site`), with tests on fakes.
2. `dictation/context.py`: `DictationContext` + `capture_parallel`. The dictation session starts it at dictation start and refreshes it on a focus change.
3. `cleanup.request()` takes the context; the prefix rule + example; token count.
4. Synthetic run on the raw RichEdit pad (as 07e's "Verify yourself" uses it): text after the caret and a misheard product name, with and without context.
5. Docs.

## Verify yourself
- Unit tests: the trims, `site()`, the parallel budget, and the request fields dropping empties.
- `uv run python extension/test/selftest.py`: `caret` returns `after` in a textarea and a contenteditable, and nothing from a password field.
- Dictation fixture set: misheard-name fixes with and without context. Adopt only if the fixes don't get worse and no new rewording gets past the guard.
- Cleanup latency rise ≤ 60 ms p50 on the GPU (check).

## Live demo (Bhavya, 2 min)
1. In a Slack or Discord message that mentions "MuJoCo" after the caret, dictate a sentence with "mujoco" → spelled right.
2. Gmail compose in Chrome: dictate into the middle of a sentence → spacing and capitals fit both sides.
3. A password field → no context read (the trace shows none).

## If usage runs short
Stop after any of these with its demo line working: (1) app / title / site fields; (2) `after` in Chrome and through UIA; (3) the per-segment refresh.

Commit as you go; close with `stage 07f: dictation context`. Report.
