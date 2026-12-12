# Fix F6: eyes (local vision as a fallback)

**Read:** CLAUDE.md, SPEC §8, §9, §14, §15, §16; GOTCHAS "Local LLM (Ollama 0.30–0.40)", "Control anything (07c)", "Guide + loop (07d)", "Chrome extension"; `docs/prompts/07c-control-anything.md`, `07d-guide-and-loop.md`; `DIAGNOSIS.md` "Local screen understanding". Needs F1b–F5 merged (the `stable-2026-12` tag turned out not to be needed: it waits for F7).
**Goal:** Nova can click things that have no usable name (icon-only buttons, drawn UIs) and answer "where's X?" with a ring. All of it is local and fast, and it only runs when the page map and UI Automation have nothing.
**Branch:** `fix/f6-eyes` from `origin/main`.

**Status (2026-12-11): merged (PR #44) without its live demo, which runs in F7.** Built: `nova record-screens`, `nova bench-vision`, `nova/brain/eyes.py`, the vision rung, "where is" rings and the task-loop first pick. No candidate met the rule: A (the 4B's projector) 67.5 % at 1024 px (p95 1,313 ms), B (MAI-UI-2B, downloaded with his OK) 75 % at best, C doesn't fit in 8 GB (estimate). He chose A anyway, on by default at 1024 px: on the 13 controls with no name, which is what the rung really sees, A and B both hit 8. Table in `docs/DEPS.md`; the MAI-UI files are deleted.

**His decision (2026-12-01):** vision is in. The approach and the model are picked by measuring on his own screens. This lifts AGENTS non-negotiable 2 ("No vision model in v1"); update it in this stage.

Facts (checked 2026-12-01 and 2026-12-02):
- **His `qwen3.5:4b` already includes its vision half:** the manifest layer `application/vnd.ollama.image.projector`, 675,569,120 B. F1's `store.resolve()` returns its path as `Local.projector`. Nova starts llama-server without it (`server_args`).
- **Ollama 0.40.19** (installed Dec 1) ships llama-server `1.0.0-dev (52f6e0247)` with `libmtmd.dll` (llama.cpp's multimodal library). Its `--help` lists:
  - `--mmproj FILE`;
  - `--mmproj-offload` / `--no-mmproj-offload` and `--mmproj-device`;
  - `--image-min-tokens` / `--image-max-tokens` and `--mtmd-batch-max-tokens`.

  Nova already reads this build's flags from `--help` (`server_flags`, F1); add these the same way.
- **VRAM** (F1, on AC): the 4B takes ~2.99 GB, and 4.27 GB stays free with it loaded and nothing else. Fusion takes only ~0.45 GB next to it. `Governor.need_gb` counts the model layer only, not the projector.
- **Warm planner:** p50 469–498 ms, cold ready in 2.4–3.0 s (F1).
- **ScreenSpot-Pro** (4K professional apps; hard; his screens are easier):

  | Model | Size | ScreenSpot-Pro | License / base | Note |
  |---|---|---|---|---|
  | Qwen3.5-2B | 2B | 54.5 | | the 4B isn't published |
  | MAI-UI-2B | 2B | 57.4 (73.5 on its own card) | Apache-2.0, Qwen3-VL-2B | |
  | Holo2-4B | 4B | 57.2 | Apache-2.0, Qwen3-VL-4B | 93.2 on ScreenSpot-v2 (everyday UIs) |
  | Qwen3-VL-4B-Instruct | 4B | 59.5 | | |
  | UI-TARS-1.5-7B | 7B | 61.6 | | seconds per step as an agent |

  OmniParser v2 (0.6–0.8 s per frame on A100/4090) only lists elements; a model still has to choose.
- **His planner bench:** `qwen3.5:4b` is the only model ≥ 90 % on his phrasings.

## What is already there (main after F5; find things by name)
- **Capture:** `nova/actions/capture.py` and `screen.py` (mss).
- **Pointing:** `Pointer` in `pointing.py` (UIA locate, WinRT OCR, numbers) and `brain/meaning.py` (the model picks among rows).
- **07d:** the ring overlay and the task loop (`brain/task.py`).
- **F1 / F1b:** the store, the brain status, and the VRAM watch that moves the model between GPU and CPU.
- **F4:** the click ladder with `click_rung` traces.
- `risk.py` (risky targets, password fields).

## Decided: build it this way
1. **Vision is a fallback rung, nothing more.** It is used only in three places:
   - **Click ladder:** the last rung before numbers. In Chrome that's after the page map, Chrome's UI and the page-row pick; elsewhere after UIA and click by meaning.
   - **"where's X?" / "where is the …":** a ring on the spot, no click.
   - **07d task loop:** the pick, when UIA has no matching row.

   It's never used for commands that don't point at the screen, and never on un-addressed speech.
2. **The model is picked by bench on his screens,** with the rule fixed now:
   - **Candidates:**
     - **A:** `qwen3.5:4b` + its own projector, in the same llama-server. One model, no swap. The projector loads with the model every time (llama-server can't add it later), so it costs VRAM and load time even when vision isn't used: measure both. `need_gb` and F1b's move logic must count it.
     - **B:** a 2–4B GUI-grounding specialist (MAI-UI-2B, else Holo2-4B) as a second llama-server next to the 4B. Only a GGUF this llama-server loads. Both together must leave `headroom_gb` free with Chrome open.
     - **C:** `qwen3.5:9b` + its projector, replacing the 4B. Only if A and B fail and it fits with headroom. It must also hold `nova eval` ≥ the current planner.
   - **Rule:** take the first of A → B → C that hits ≥ 85 % of his targets with p95 ≤ 1.5 s on the GPU (SPEC's click-by-meaning budget). If none does, ship no rung and report the table.
   - B and C mean downloads over 50 MB: ask him first.
3. **His test set:** a new `nova record-screens`.
   - The island names a target ("Shuffle", "the search icon", "Settings gear"), he clicks it, and Nova saves the front window's screenshot plus the click point to `fixtures/screens/`. Add that folder to `.gitignore` in this stage; it's never committed.
   - **Targets:** ~40, across Chrome (YouTube, Gmail, Canvas), File Explorer, Settings, Spotify, the Claude desktop app, Notepad and one icon-heavy app. About 5 min of his time.
   - **No Fusion:** his rule is that Fusion is never voice-controlled.
   - **Hit:** the model's point lands inside the clicked element's UIA box, or within 24 px at 100 % scale when there's no box.
4. **Speed and privacy.**
   - Only the front window is captured, downscaled to a long side of 1280–1536 px (the bench picks accuracy vs ms). Cap image tokens with `--image-max-tokens`; count and log them.
   - One call returns one point. It's mapped image → window → screen, with 200 % DPI and multi-monitor offsets.
   - Nothing is written to disk at runtime. Traces keep ms, the rung and whether he accepted the click; never the image.
5. **Safety.**
   - The 07d ring shows the spot for ~300 ms before the click.
   - Risky names go through `risk.py` like any click.
   - Never click into a password field: check with UIA at the point.
   - With the GPU full (the watch has moved the model to the CPU), vision runs on the CPU only if its p95 is ≤ 3 s. Otherwise it says "Vision needs the GPU: say 'show numbers'".
6. **Docs:**
   - AGENTS non-negotiable 2: "At most two small local models (≤ 4B each, 4-bit); vision only as a fallback rung".
   - SPEC: the rung and "where is"; §15 ("One LLM at most") if B wins.
   - DEPS: the bench table and the chosen files.
   - GOTCHAS: llama-server multimodal facts.

## Probe first
- a. Does this llama-server serve images for `qwen35` with `--mmproj`, and on which endpoint (`/completion` with multimodal data, or `/v1/chat/completions` with `image_url`)? Measure VRAM and the cold ready time with the projector loaded, against F1's numbers.
- b. **The point format:** does qwen3.5 answer in pixels or in 0–1000 units? Which prompt makes it answer only a point? Try 5 targets.
- c. Do GGUFs for MAI-UI-2B and Holo2-4B exist and load in this build? What size are they?
- d. Latency per image size and per `--image-max-tokens`, on the GPU and on the CPU.

## Build
1. `nova record-screens` and the fixture loader (pure, tested). Record with him (ask once).
2. `nova bench-vision`: A first, then B/C only if needed. The table goes into DEPS.
3. **Integrate the winner:**
   - `--mmproj` on the same server, or a second server;
   - `nova/brain/eyes.py`: the pure prompt, point parsing and coordinate mapping, all tested;
   - the ladder rung, the "where is" ring, and the task-loop pick.
4. Docs.

## Verify yourself
- `uv run pytest`: coordinate mapping (DPI, window offset, a second monitor), point parsing, the ladder order (vision only after every other rung), the risk path.
- The bench: ≥ 85 % hits and p95 ≤ 1.5 s on his set, or the stage reports no-go with the table.
- `nova latency --check` green (F5).
- F5's live script core still 15/15 (the projector must not slow the planner).

## Live demo (Bhavya, 3 min)
1. Spotify: "Nova, click the shuffle button" → a ring, then the click.
2. An app with an icon-only gear: "where's the settings gear?" → a ring, no click.
3. A web page where the name is on the page: "click on <it>". The trace shows the page-map rung, not vision.
4. "show numbers" still works as the last resort.

## If usage runs short
Stop after any of these, with its demo line working:
1. Probe + bench table: the decision.
2. The winner as the click rung.
3. "where is".
4. The task-loop pick.

Commit as you go; close with `fix F6: eyes`. Report the bench table.
