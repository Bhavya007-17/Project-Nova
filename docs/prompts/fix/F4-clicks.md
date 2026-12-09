# Fix F4: clicks that land

**Read:** CLAUDE.md, SPEC §8, §9, §16; GOTCHAS "Chrome extension", "Control anything (07c)" and "Guide + loop (07d)"; `docs/prompts/07c-control-anything.md`, `07d-guide-and-loop.md`; `DIAGNOSIS.md` cause 7. Needs F1b merged. In the order it runs after F3, but it doesn't depend on F2 or F3: it can move up if clicks bother him most.
**Goal:** "click on X" lands in ≤ 1.5 s in Chrome and ≤ 1.0 s in other apps, including when he says numbers as words. It never takes a slow detour that ends in a number overlay for something plainly on the page.
**Branch:** `fix/f4-clicks` from `origin/main`.

Measured on his laptop:
- **Nov 27,** "click on forty hours?" on YouTube:
  1. The page map couldn't find it: the page says "40 hours".
  2. It fell back to UI Automation.
  3. Click by meaning failed (no brain that day; fixed in F1).
  4. The number overlay came up after 3.2 s.
- **Nov 24,** "click on inbox" in Gmail: it worked, but took 3.4 s in total.
- **Nov 4–14,** before 07c, clicks went to the page map at 117 ms p50 / 169 ms p95.
- At least 18 of his 165 logged real commands are clicks. Since 07c they all parse as `ui_click`.
- **Dec 2** (F1's session, his laptop): with the brain warm, Tier 1 answers in p50 490 ms / p95 592 ms. A model pick over page rows fits the 1.5 s budget when the rows are few.

## What is already there (main @ 5862457 + the fix stages before this one; find things by name)
- **Tier 0:** "click (on) X" → `ui_click{name}`. It was `page_click` before 07c.
- **`Hands._resolve_click`** (`nova/actions/hands.py`):
  - With Chrome in front, it tries the page first: `Chrome.resolve(Step("page_click", …))` → `_resolve_element` (`pagemap.rank` + `decide`).
  - A miss raises "Couldn't find “…” on this page.", and hands logs "page map: …; trying UI Automation".
  - Then `Pointer.locate` (`nova/actions/pointing.py`) takes over: UIA with warm snapshots (up to ~1 s), OCR (WinRT), click by meaning (`brain/meaning.py`, where the model picks a row), and finally numbers ("I don't see “…” — say a number").
- **`pagemap._match`** (`nova/chrome/pagemap.py`): exact, plural, prefix (≥ 4 letters), synonyms, or `fuzz.ratio` ≥ 80 (≥ 4 letters, not digits). Number words never match digits, and nothing maps "first" to "1st".
- **The router:**
  - Its page path (non-Tier-0 phrasing): `self._page(text, ctx)` gives `direct` on a plain match. Otherwise Tier 1 sees the top page rows.
  - Outside Chrome, `Hands.button_named` turns a bare button name ("don't save") into a `ui_click` with no LLM.
- **GOTCHAS:** "Chromium builds its accessibility tree only when asked" (the first UIA snapshot is slow), and "Don't query UIA on every command (it turns Chrome's accessibility tree on)".

## Decided: build it this way (all of 07c–07e stays on, per his decision)
1. **Spoken numbers match written ones.**
   - "forty" ↔ "40", "forty four" ↔ "44", "first" ↔ "1st" (ordinals), "three" ↔ "3".
   - Trailing punctuation from speech ("?", ".") is never part of a name.
   - One normalizer, applied to both sides, in `pagemap` (words and matching) and in UIA name matching.
   - Number words are data (a small YAML under `config/` or `nova/data/`), not code branches.
2. **The Chrome ladder:**
   1. the page map;
   2. Chrome's own UI through UIA: tab strip, toolbar, bookmarks bar, and never the web-contents subtree;
   3. the model picks from the page rows (the router's page path with his words and the top rows), time-boxed to the 1.5 s page-click budget;
   4. numbers (07c).

   UIA on the web contents only when the page map is empty: Chrome's PDF viewer, `chrome://` pages.
3. **Other windows:** UIA by name (≤ 1.0 s), then click by meaning (07d), then numbers (07c), as today. Only the timing is measured and tightened.
4. **Every click logs** which rung answered and each rung's ms (trace `click_rung`). That makes `nova latency` show the ladder.

## Probe first
- a. **Per-rung timings today** on YouTube results, the Gmail inbox and the Canvas dashboard, logged in in his Chrome: page map, UIA cold and warm on Chrome, the model pick. Ask once; nothing here takes focus.
- b. On those pages, how many element names contain digits (counts only).
- c. Can Chrome's browser UI be walked through UIA without switching on web-content accessibility? Check `chrome://accessibility` before and after.

## Build
Tests first. Order:
1. The normalizer, with made-up names.
2. The Chrome ladder order.
3. The `click_rung` traces.
4. The selftest page cases.
5. GOTCHAS: rung timings and the Chrome UIA answer.

## Verify yourself
- `uv run pytest`. The normalizer cases use made-up names: "40 hours" ↔ "forty hours", "Episode 3" ↔ "episode three", "1st place" ↔ "first place". Plus rank tests on fixture maps.
- `uv run python extension/test/selftest.py --llm` (Chrome for Testing). Add digit-named elements to `extension/test/page.html`:
  - "click on forty hours" clicks in ≤ 0.3 s;
  - a paraphrase the map misses is picked by the model in ≤ 1.5 s.
- `nova latency` click rows, before and after.

## Live demo (Bhavya, 3 min)
1. YouTube search results: "Nova, click on the first video" → plays.
2. Anything showing a number (a video length, "40 hours"): "click on forty hours".
3. Gmail: "click on inbox" in ≤ 1.5 s.
4. Windows Settings: "click on Bluetooth" in ≤ 1.0 s.
5. "show numbers" → "three" → clicks number 3.

## If usage runs short
Stop after any of these, with its demo line working:
1. The normalizer (fixes the logged miss).
2. The Chrome ladder order.
3. The `click_rung` traces.

Commit as you go; close with `fix F4: clicks that land`. Report.
