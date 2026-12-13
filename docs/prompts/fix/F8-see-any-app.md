# Fix F8: see any app

**Read:** CLAUDE.md, SPEC §8.1, §11, §16; GOTCHAS "Vision on llama-server (fix F6)", "Control anything (07c)"; `F6-eyes.md` (the bench and its rule), `F7-live-runs.md` (Status: what the live runs found); `docs/DEPS.md` "Vision"; `nova/island/overlay.py`. Needs PR #46 (F7's fixes) merged, or branch from `fix/f7-live-runs` if it isn't yet.
**Goal:** Nova finds and clicks the right icon in any app on his laptop, including apps where Windows lists no controls, all on the laptop. Show it only while Nova acts.
**Branch:** `fix/f8-see-any-app` from `origin/main` once #46 is merged.

**Status (2026-12-13): closed without a new vision approach, his call after the bench.** Zoom (A), marks on `icon_detect_v3`'s boxes (B) and snapping the point to a box (C) all missed the bar with qwen3.5:4b; the table is in DEPS "Vision inside the rung (fix F8)". Shipped instead, ahead of vision: the names rung reads icons the way he says them (state words like "Enable" don't count, icon looks map to control names, `config/icon_words.yaml`), and the model can no longer put Nova to sleep (a bare "stop" in a follow-up did, and always-listening looked broken). Not built: `--approach` in `nova bench-vision` (the probes ran as scratch scripts), detector tags for "show numbers". WhatsApp still reads 0 controls: vision or the grid.

## Why this stage exists
F7's first live runs (2026-12-11) made vision click at all: UI Automation answers "the whole window" at every point in Chromium/Electron apps, so every point used to be refused. Since F7 the control under the point comes from the window's own snapshot, and vision runs right after the name rungs miss. **His verdict after trying other apps: "it's clearly not able to see anything."** The points are wrong too often. F6's bench said the same: 67.5 % at 1024 px, Spotify icons 2–3/7, Chrome's toolbar 0–1/3.

**His idea was a transparent, click-through overlay app that Nova lives on.** Nova already has that layer: the island, the numbers and the guide ring are frameless, always on top, click-through, never focused and hidden from screen capture (`nova/island/overlay.py`, `window.py`). A layer on top can't see the app under it any better than a screenshot does. The seeing has to get better. His answers (2026-12-11):
- **Seeing any app comes first** (not an always-there home for Nova).
- **Local only:** no screen picture leaves the laptop, no cloud vision model.
- **The layer shows only while Nova acts:** marks or a ring appear, then go. Nothing stays on screen.

## Facts (checked 2026-12-11)
- **Live, on his 2880 × 1800 screen (200 %):**
  - qwen3.5:4b found 6/11 Spotify icons at 1024 px and 9/11 at 1536 px (2–8 s a look on battery). "Repeat" points at shuffle at both sizes; "queue" points at the Queue tab's label.
  - On battery a look takes 1.2–2.1 s and the vision rung 1.9–2.5 s, over its 1.5 s budget (`config/latency_budgets.yaml`, `click rung vision`). Plugged in, F6 measured p95 1,313 ms at 1024 px.
  - WhatsApp (WinUI + WebView2) gives UI Automation 0 controls. Today the fallback there is the 3 × 3 grid.
- **The bench set:** `fixtures/screens/` holds 40 pictures with truth boxes (git-ignored, never committed); 13 are controls with no name. `nova bench-vision` scores a candidate on them. F6's table and the B try (MAI-UI-2B, 75 % at best, deleted) are in DEPS.
- **onnxruntime 1.31.1 is already in the venv** (for speech-to-text), CPU provider only. A GPU provider means `onnxruntime-gpu` or `onnxruntime-directml`: a new package, ask first.
- **OmniParser v2** (Microsoft, `microsoft/OmniParser-v2.0` on Hugging Face) finds the clickable regions of a screenshot:
  - The original `icon_detect` weights are YOLOv8 fine-tunes, so they are **AGPL-3.0: don't use them.**
  - `icon_detect_v3` is a YOLOv9-E fine-tune under **MIT**: that's the candidate.
  - The `icon_caption` model (Florence-2, MIT) isn't needed: qwen3.5 reads the marks itself.
  - Full parse with captions: ~0.6 s a frame on an A100, ~0.8 s on a 4090. Detection alone is a fraction of that. Measure it here.
- **Zoom-in grounding** (training-free; preprints, numbers not checked). Look once, crop around the point at full resolution, look again:
  - Iterative Narrowing, arXiv 2411.13591;
  - ZoomClick, arXiv 2512.05941;
  - AdaZoom-GUI, arXiv 2603.17441 (zoom only when the target is small);
  - UI-Zoomer (2026; icons gain more than text).
- **AGENTS non-negotiable 2:** "At most two small local models (≤ 4B each, 4-bit) … vision only as a fallback rung". A detector is a third model, and since F7 vision is the rung right after the names. Both lines change in this stage, after he OKs it.

## Decided: build it this way
1. **The stage is about seeing.** The ladder order stays as F7 left it:
   - other windows: uia → vision → ocr → meaning → numbers;
   - Chrome: page → chrome_ui → vision → model → numbers.

   Only what happens inside the vision rung changes. "where is" and the task loop's first pick go through `Pointer.see` and get the winner for free.
2. **Candidates, picked by bench on his screens:**
   - **A, zoom (no download):** a first look at 1024 px; then a second look on a crop at full resolution centred on the first point. Try crop sizes and "zoom only when the first point's control is small or there's none". One model, two calls.
   - **B, marks (Set-of-Mark):**
     - `icon_detect_v3` finds the boxes on the window picture. Merge them with the snapshot's UIA boxes and OCR lines; drop duplicates.
     - Draw numbered marks on a copy of the picture, in memory, and ask qwen3.5:4b for the mark's number.
     - Click the chosen box's centre. A box can't miss its control by a few pixels the way a point can.
     - The same boxes give "show numbers" real tags in windows UI Automation can't read (WhatsApp) instead of the grid.
   - **C, both:** marks to choose, then a zoomed look inside a box that's too big. Only if A and B each miss the bar.
   - **Not again:** F6's other candidates (MAI-UI-2B tried at 75 %; qwen3.5:9b doesn't fit 8 GB). No cloud model (his call).
3. **The bar** stays F6's rule:
   - ≥ 85 % hits on the bench (the 40 plus his new targets, below);
   - wrong clicks (a point or box on another control) ≤ 2 %;
   - p95 ≤ 1.5 s plugged in, on the GPU.

   **Take the first of A → B → C that passes.** If one passes on hits but not on time, show him the table: a budget change is his call, never made to pass.
4. **His new targets:**
   - **Ask him which apps it failed in.** Record 10–15 targets there with `nova record-screens` (Ctrl+click is the answer, F6). Include WhatsApp, Spotify's repeat and queue, and Chrome's toolbar.
   - Truth boxes come from UIA where it reads. In WhatsApp, from his click (24 px at 100 % scale, F6's rule).
   - Never record Fusion: his rule is that Fusion is never voice-controlled.
5. **Runtime and size:**
   - B's detector runs in onnxruntime: CPU first (already installed). The GPU only if the CPU misses the time, and the new package only after he says yes.
   - Weights over 50 MB: ask first. Note the license file and the sha256 in DEPS.
   - The detector loads with vision and is unloaded when idle, like the planner. VRAM with planner + projector + detector + Chrome open must leave `headroom_gb`.
6. **The layer (his overlay idea):** reuse `overlay.py`. No new window, nothing always on screen.
   - Marks show only for "show numbers" and for "Which one?" asks. The ring shows for ~300 ms before a vision click, as now.
   - Everything Nova draws stays out of screen capture, so the next look never sees Nova's own marks.
7. **Safety and privacy (unchanged):**
   - risky names go through `risk.py`; password fields found in the tree are never clicked;
   - pictures stay in memory; traces keep ms, the rung, the approach and the box count, never images or words.
8. **Docs:**
   - DEPS: the bench table, the files, licenses and hashes.
   - SPEC §8.1: what the vision rung does inside.
   - AGENTS non-negotiable 2, after his OK.
   - GOTCHAS: detector and zoom facts.
   - The fix README row.

## Probe first
- a. **His apps:** ask which apps and targets failed. Record them (ask once: it takes focus).
- b. **Zoom on the bench:** hits and ms for one extra look at 2–3 crop sizes, always vs. only when small.
- c. **`icon_detect_v3`:**
  - its size, its license file, and whether it exports or loads as ONNX in this onnxruntime;
  - ms per 1024 px picture on the CPU;
  - **recall:** the share of truth boxes a detected box overlaps. If the finder doesn't box a target, marks can't win it.
- d. **Marks:** does qwen3.5:4b answer the right number on a marked picture? Try 2 mark styles (number tags on the boxes, or tags plus a short list).
- e. **VRAM and the first look after a start,** with everything loaded and Chrome open, plugged in.

## Build
1. `nova bench-vision --approach direct|zoom|marks`: one table, A first, then B and C only if needed. The table goes into DEPS.
2. The winner inside `Pointer.see` and `eyes.py`: pure, tested crop mapping (crop → window → screen at 200 %, a second monitor); for B, box merge and mark drawing.
3. If B wins: "show numbers" in a window with no controls shows the detector's boxes, not the grid.
4. Docs.

## Verify yourself
- `uv run pytest`:
  - crop and mark coordinates (DPI, window offset, a second monitor);
  - box merge and duplicates;
  - the ladder order is unchanged;
  - the risk and password paths.
- The bench passes the bar, or the stage reports the table and his choice.
- `nova latency --since <first start> --check` green, plugged in.
- F7's fixes still pass (Spotify shuffle by UIA; dictation stop words).

## Live demo (Bhavya, 5 min, plugged in)
1. In each app he named: "Nova, click the <icon>". A ring, then the right control.
2. Spotify: "click repeat", then "where's the queue button?" (a ring, no click).
3. WhatsApp: click an icon. With B, "show numbers" shows tags on its buttons, not the grid.
4. A Chrome page link by its label: the trace shows the page rung, not vision.

## If usage runs short
Stop after any of these, with its demo line working:
1. The probes and the bench table: the decision.
2. The winner in the vision rung.
3. Marks for "show numbers" in unreadable windows (if B).
4. Docs.

Commit as you go; close with `fix F8: see any app`. Report the bench table. After the merge, F7's runs resume and the `stable-2026-12` tag follows them.
