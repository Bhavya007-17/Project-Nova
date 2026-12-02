# Nova — why it got slow and deaf (diagnosis, 2026-12-01)

Copied from the claude.ai NOVA project (`claude/DIAGNOSIS-2026-12-01.md`). Read-only evidence for the fix track; numbers only, no transcripts.

Sources: Bhavya's laptop, read-only. `logs/traces.jsonl*` (Nov 2–28: 9,353 utterances, 9,280 gate decisions, 329 commands), `logs/nova.log`, `logs/llama-server.log`, Ollama's app/server logs, the Startup folder, audio endpoints. Code at `1af1c6a` (his checkout: `stage-07e-rewrite`, clean). Replay of his 165 real spoken commands + 22 fragments through Tier 0 at `1827de5` (stage 07) vs `1af1c6a` (07e). No transcripts are quoted here.

## Timeline
- **Nov 24 08:20** — last session with a working brain (the 07e Notepad demo).
- **Nov 26 23:59 → Nov 28 12:13** — Nova running. Nov 27 00:00 demo: 12 commands, 5 worked (all Tier 0), 7 failed with "Ollama isn't answering", each after a 2.0 s wait.
- **Nov 27 14:32** — after a screen unlock the mic reopened on "Microphone (USB PnP Audio Device)" (the Windows default had changed). Next 22 h: 972 utterances decoded, 1 accepted.
- **Nov 28 12:13** — "Nova?" opened a talk session, stop button 3.5 s later, Nova quit. Not run since.

## Root causes, ranked
1. **The brain is offline.** The Ollama app logged no start between Nov 21 and Nov 28 15:20 — not after the Nov 22 reboot, despite `Ollama.lnk` in Startup. A server was up on Nov 24 (most likely one a build session started; Nova never starts it), none on Nov 27–28; the app ran from Nov 28 15:20 until at least 16:43 on Dec 1 and was down again that evening. The 07a llama-server runtime still calls Ollama's `/api/show` for the GGUF path on every load (`llama_server._file` → `show`), so with Ollama down every Tier 1 call, preload, keep-warm, dictation cleanup and click-by-meaning fails after ~2 s. 26 % of his real keyed commands need Tier 1 (38 % un-named). Ollama **0.40.19 is downloaded and waiting to install** — it replaces the bundled llama-server Nova borrows.
2. **Copilot key conflict.** `Documents\AutoHotkey\copilot-to-e.ahk` (written Nov 20, running since Nov 25, in Startup) remaps Win+Shift+F23 → "e" because the E key is broken. Nova's low-level hook swallows the same key. Whichever hook Windows calls first wins: Nova gets the key and "e" can't be typed, or AHK types "e" and Nova never hears the key.
3. **Mic follows the Windows default** (`audio.device: default`). On the USB mic: ~200 utterances hit the 10 s cap, STT p95 1.16–1.19 s (0.31–0.35 s on the laptop array), finals queued p95 1.30–1.32 s, final p95 1.42–1.56 s (0.74 s). An iPhone hands-free mic is also present and can become the default.
4. **One Python process does everything** — mic, Silero every 32 ms, two Parakeet lanes (partials every 400 ms + finals), UIA tree walks, OCR, Qt and the low-level keyboard hook callback. Nov 28 00:25, under decode load: "keyboard hook reinstalled: a key event reached the hook late", then "raw input saw keys the hook missed" — Windows had dropped the hook, so the Copilot key was dead until the watchdog noticed. The 07d prefetch fired 5× on background speech (UIA snapshots of Terminal, Chrome, Claude: 36–405 ms each).
5. **Always-listening is pure cost.** 6 un-named commands accepted in a month out of ~9,300 decoded utterances; 0 since Nov 13.
6. **Tap changed meaning (07b).** Tap now opens a 30 s session cut into clauses, and each fragment goes to Tier 1 (the Nov 27 demo sent "type", "Dictation mode", a name, single words). All 22 fragment-type utterances in the replay reach Tier 1 (0.4–1 s each warm, 2 s fail when down). Before 07b a tap = one command until silence.
7. **Click path (07c).** "click on X" became `ui_click`: page map → UIA → numbers. "click on forty hours?" missed "40 hours" (number words + "?"), fell to UIA, number overlay after 3.2 s. Before 07c the same miss failed fast ("Couldn't find …"); neither version matches number words to digits or asks the model to pick from the page rows on a Tier 0 click miss.
8. **Cold model.** `keep_alive: 10m`; cold start = llama-server 7.9 s, first answer 9.7 s (Nov 24). Prompt prefix grew 3.1k → 4.3k tokens (07c, 07e).
9. **Process.** 07c, 07d and 07e merged Nov 24 with their live demos still open (AGENTS.md status); 07d's task eval 48.5 % of steps vs a 90 % target. `nova/` grew 19.8k → 30.8k lines in three weeks.

**Not the cause:** Tier 0. The replay takes < 1 ms per phrase and 07e sends *fewer* of his real commands to Tier 1 than 07 (43 vs 47 of 165 keyed); the only behaviour change is 18 clicks → `ui_click`. Shaashwat's Nov 29 commits (branch `stage-01a-eval-layout`, not merged into `main`) aren't on his laptop.

## What changed after this diagnosis
Bhavya's decisions (2026-12-01) and the stages that fix the causes above are in `README.md` next to this file. In short: the Copilot key stays his "e" key (Nova leaves it alone), laptop mic only, always-listening off, every trigger opens a session, the model stays loaded while plugged in, all of 07c–07e stays, vision comes in F6.

## Local screen understanding (research, Dec 2026)
- **How screen readers do it:** NVDA, Narrator and Voice Access read the accessibility tree (UI Automation; browsers expose a DOM-derived tree). No vision. Nova already has both (UIA + the Chrome extension). Tools built the same way: Windows-Use (UIA tree, "no computer vision model required", Ollama supported), UFO² (UIA + OmniParser hybrid), agent-desktop (Rust CLI, accessibility tree, deterministic element refs). The approach is right; Nova's slowness is the implementation (Python tree walks next to the audio path, Chrome's accessibility tree cold start).
- **"AI screen readers":** NVDA 2026.1's on-device captioner (vit-gpt2, ~230 MB) describes images only and testers report poor accuracy. Voice Access natural-language commanding needs Snapdragon Copilot+ PCs and fluid dictation needs Copilot+; the Core Ultra 9 285H laptop isn't one. Classic Voice Access (click by name, numbers, grid) runs locally on any Windows 11 and remains the baseline.
- **Local vision grounding that fits 8 GB:**

| Option | Size | ScreenSpot-Pro / v2 | License | Fit |
|---|---|---|---|---|
| qwen3.5:4b + its own vision projector (already on disk: 2.65 GB model + 0.68 GB mmproj) | no new download | 2B sibling 54.5 / — (4B not published) | Apache-2.0 | first try: no second model, no swapping |
| MAI-UI-2B (Tongyi, Qwen3-VL-2B base) | ~1.5 GB Q4 | 57.4 leaderboard (73.5 on its card) / — | Apache-2.0 | best small specialist |
| Holo2-4B (H Company, Qwen3-VL-4B base) | ~2.5 GB Q4 | 57.2 / 93.2 | Apache-2.0 | strong on web/desktop clicks |
| Qwen3-VL-4B-Instruct | official GGUF | 59.5 / — | Apache-2.0 | general VLM |
| OmniParser v2 (YOLO detector + Florence-2 captions) | small | element list only, needs an LLM to choose | detector AGPL (v3 detector MIT) | 0.6–0.8 s/frame on A100/4090; two-step |
| UI-TARS-1.5-7B / UI-TARS Desktop | ~4.5 GB Q4 | 61.6 / — | Apache-2.0 | full agent loop, seconds per step; background jobs only |

ScreenSpot-Pro is 4K professional apps (hard); ScreenSpot-v2 is everyday web/desktop. **Recommendation:** vision as rung 3 of the click ladder only (Chrome DOM → UIA → vision → numbers), starting with qwen3.5:4b's own projector at ~1440×900; target ≤ 1 s (unmeasured — check). No agent loop for basic control.
