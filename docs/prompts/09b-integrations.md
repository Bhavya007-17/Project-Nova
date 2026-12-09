# Stage 09b — Integrations: local MCP servers + their spoken shortcuts

**Read:** CLAUDE.md / AGENTS.md (non-negotiables 1, 2, 4 and 5), SPEC §7.2, §7.4–7.6, §8, §14, §15, §16, §17; GOTCHAS "Local LLM". Needs 05 (plan → validate → risk → executor), 03 (the island's Confirm / Clarify cards) and the fix track (`stable-2026-12`, F5). Independent of 09; part B needs 09.
**Goal:** drop a folder into `data/integrations/` and Nova can use it by voice. A phrase the integration declared ("note that the lab moved to Thursday") runs its tool in about Tier 0 time, with no LLM. Looser wording reaches the same tools through Tier 1. Anything not marked safe asks first.
**Branch:** `stage-09b-integrations` from `origin/main`.

Added 2026-12-02. Commercial assistants ship integrations as local MCP servers plus a manifest that declares:
- the tools, and which ones need a yes;
- the words speech-to-text should spell right;
- spoken shortcuts ("ask Claude to {prompt}" → one tool).

They match the shortcuts and plan on their own servers. Nova does both on the laptop.

**Reference code** (standard library, ~79 tests; read it before planning): `C:\dev\nova-ports\` on Bhavya's laptop; if it isn't there, ask him where his `nova-ports` copy is. `manifest.py`, `intents.py` and `mcp_host.py` are this stage. Copy them in and adapt; never import from that folder.
- Its docstrings name another product and its source lines: leave those out of Nova's copy.
- Its manifest file name becomes `nova.integration.json`.
- On another machine, build from this prompt plus the port's docstrings, which Bhavya can paste in.

## What is already there (read 2026-12-02 on `main` @ 5862457; find things by name)
- **Plans:**
  - `plan.py` lists every action (`page_read`, `rewrite`, …), and `validate.py` turns model output into steps.
  - `risk.py` decides confirms.
  - `executor.py` runs steps and asks through `Asker.confirm(question) -> bool | None`. `Asker.choose(question, choices) -> int | None` is the numbered Clarify card.
- **Warming:** `tier1.py` `PRELOAD_REASONS = {"key", "wake", "speech", "follow-up", "say", "session"}`; `PreloadHint` on the bus warms the model. With `keep_alive: plugged` (F1) the model is usually warm already.
- **Speech:** after F2, un-addressed speech never reaches a plan. After F3, chatter inside a talk session is skipped quietly.
- **No MCP, integration or manifest code anywhere in `nova/`.**
- Stages 10, 11 and 12 already list what they check if 09b is built (added 2026-12-02).

## Decided — build it this way
1. **Folder and manifest.** `data/integrations/<name>/nova.integration.json` plus the server's files.
   - **Fields:**
     - `id`, `name`, `version`, `runtime {kind, command, args}`;
     - `tools[] {name, description, inputSchema, confirmation, disabled}`;
     - `intents[] {name, tool, utterances{lang:[…]}, slots{key:{type string|number|enum, required, values}}, fixedArgs, response{lang}}`;
     - `asr.vocabulary`, `permissions[]`, `preferences[]`.
   - Validation is the port's `validate()`. A bad manifest is skipped, with its reasons in `nova doctor`.
2. **Local only.** `runtime.kind: local-mcp` (stdio) only; `remote-mcp` is refused with a plain message (non-negotiable 1). Python servers run with Nova's own venv interpreter and `-I`.
3. **Network is an exception Bhavya approves in words.**
   - A manifest with a `network` permission loads disabled until its id is in his settings' `integrations.approved_network`: the same rule as Stage 12A.
   - A preference of type `password` lives in Windows Credential Manager (Stage 12A's helper if built; otherwise a small `CredReadW` / `CredWriteW` ctypes wrapper), never in a settings file or a log. It reaches the server as an environment variable.
   - Nothing Nova starts listens on a debug port or takes code from environment variables. `nova doctor` lists everything Nova runs from `data/`.
4. **Routing order:** Tier 0 → manifest intents (`IntentIndex.match`) → Tier 1.
   - Intents are a fast path, never the only path (non-negotiable 4): every intent's tool is also offered to Tier 1, so loose wording still works.
   - Whole-utterance template matches only. A tie between two integrations → the Clarify card with both. Slot-only templates (`"{prompt}"`) are refused at load.
   - The intent's `response` line is the island receipt ("Noted.").
   - Inside a talk session the same order runs per clause, under F3's rules.
5. **One new plan action:** `integration{id, tool, args}`. `validate.py` checks `args` against the tool's `inputSchema` (types, `required`, `enum`; nothing fancier) and drops unknown keys. A tool the manifest doesn't declare is refused.
6. **Confirm by default.**
   - A tool runs without asking only if its manifest says `"confirmation": false`.
   - A missing `confirmation`, or `true`, goes through the Confirm card with the exact action ("Notes: add “buy milk”?"). In the port: `IntegrationHost(confirm_unmarked=True)`.
   - `risk.py` gets an `integration` row: send / submit / delete / buy / post words in the tool's name or description force a confirm even when marked false (non-negotiable 5).
7. **Tier 1 sees the tools,** as one compact line each: `id.tool(arg: type, …) — first sentence of the description`.
   - Sorted, so the static prefix stays byte-identical and the prompt cache holds. A change to the set re-warms.
   - Cap the lines (start at 40) and count tokens before and after. If the prefix grows past budget, offer only the tools of integrations whose name or vocabulary appears in the utterance.
   - Two examples teach the action.
8. **Lifecycle** (non-negotiable 2, SPEC §15):
   - A server starts on first use, or on `PreloadHint` for an integration used in the last hour.
   - It stops after 10 idle minutes, and at most 3 run at once (the least recently used one stops).
   - A crash restarts it once per call. Its stderr tail goes to the log.
   - Started with `CREATE_NO_WINDOW`, so there is no console flash under pythonw.
   - F2's health line counts the running servers and their memory.
9. **Host methods:** Nova answers only `ping` and `roots/list` (empty). There are no file pickers, shell or clipboard methods in this stage.
10. **Logs:** integration id, tool, ms, ok / declined / error. Never the arguments or the result text (payload rule).
11. **Vocabulary:** every loaded manifest's `asr.vocabulary` joins the cleanup terms (`cleanup.prefix(terms)`). If 07a adopted sherpa hotwords, it joins the hotwords file too.
12. **First integration, bundled: `notes`** — local, no network. A Python MCP server that appends to `Documents\Nova notes.md` and reads the last N notes.
    - Intents: "note that {text}", "add {text} to my notes", "what are my last notes" / "read my notes".
    - `add` is marked `confirmation: false` (it only appends); a future `clear` would be true.
13. **Docs, when it works:**
    - **SPEC §7.2a "Integration intents":** phrases declared by loaded integrations, compiled to whole-utterance templates with string / number / enum slots. A unique match runs the tool with no LLM; a tie asks; no match falls through to Tier 1, which also sees every integration tool.
    - **SPEC §7.5:** the `integration{id, tool, args}` action.
    - **SPEC §14:** local stdio servers only; confirm unless marked `confirmation: false`; undeclared tools refused; network approved per integration in words; secrets in Credential Manager; tool results are data.
    - **SPEC §17:** `data/integrations/<name>/` and `integrations: {enabled, approved_network, idle_stop_min, max_running}`.

## Probe first
- a. Cold start of a Python stdio MCP server (`python -I server.py` → `initialize` → `tools/list`) and a warm `tools/call` round trip on this laptop. If the cold start is over 300 ms, make `PreloadHint("key")` start the integrations used in the last hour.
- b. Tier 1 prompt tokens and warm latency before / after adding 10 / 40 tool lines.
- c. Which `notes` phrases Tier 0 already claims (counts only), and how long loading 10 manifests takes at start.
- d. Part B only: `claude --version`, and whether `claude -p --input-format stream-json --output-format stream-json --permission-prompt-tool stdio` starts on this laptop.

## Build
1. Copy `manifest.py`, `intents.py` and `mcp_host.py` (as `host.py`) into `nova/integrations/`, and their tests (including the fake stdio server) into `tests/integrations/`. Swap in Nova's logging and settings. Run the ported tests first.
2. Settings: `integrations: {enabled: [], approved_network: [], idle_stop_min: 10, max_running: 3}`. `nova doctor` lists loaded / skipped (with reasons) / collisions.
3. The `notes` integration and its server tests.
4. Router: intents between Tier 0 and Tier 1; the `integration` action in `plan.py` / `validate.py` / `risk.py` / `executor.py`; the island receipt from the intent's `response`.
5. Tier 1 tool lines + two examples; count tokens.
6. Lifecycle: `PreloadHint` start, idle stop, LRU cap, crash restart.
7. `nova integrations` (list, tools, and `--check`, which runs `initialize` + `tools/list` on each).
8. Docs.

### Part B — Claude Code by voice (after 09, and only if Bhavya says yes in words)
Claude Code can run as `claude -p --input-format stream-json --output-format stream-json --verbose --include-partial-messages --permission-prompt-tool stdio`:
- `--session-id <id>` starts a task; `--resume <id>` (or `--fork-session`) continues it.
- Claude's questions and permission prompts come back over stdio and can be answered by voice.

**Non-negotiable 5 says "never run shell commands from voice", and Claude Code runs commands.** So part B is Bhavya's call, and it changes that line in AGENTS.md if he says yes. If built:
- The permission mode is `plan` or `default`, never `bypassPermissions`.
- It works only in folders he lists in settings.
- Every tool permission Claude asks for goes to the Confirm card with the exact command.
- Progress goes to 09's job chips and done notice.

## Verify yourself
- The ported tests, plus routing tests: a declared phrase → the intent path, no Tier 1 call; a loose phrase → Tier 1 → an `integration` step.
- Ambiguous → Clarify; an undeclared tool → refused; an unmarked tool → Confirm; a crashed server → the next call works.
- `nova eval` stays at or above its current score, with ≥ 10 integration rows and ≥ 5 negatives (phrases that must NOT reach an integration: "note the time", "open my notes app").
- `nova latency`: intent path p50 ≤ Tier 0 p50 + the probe-a warm call. `--check` (F5) stays green.

## Live demo (Bhavya, 3 min)
1. "Nova, note that the lab moved to Thursday" → "Noted." in about Tier 0 time; the line is in `Nova notes.md`.
2. "Jot down: buy filament" (not a declared phrase) → Tier 1 → noted.
3. "What are my last notes?" → read in the island.
4. A test manifest whose tool has no `confirmation` → asks first; saying no does nothing.
5. Kill the notes server in Task Manager → the next note still works.

## If usage runs short
Stop after any of these with its demo line working: (1) loader + intents + `notes` through the intent path; (2) Confirm / Clarify / refusals; (3) Tier 1 tool lines; (4) lifecycle (preload, idle stop, cap); (5) part B.

Commit as you go; close with `stage 09b: integrations`. Report.
