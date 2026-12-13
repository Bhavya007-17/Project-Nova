# Dependencies

One line each: what, version, why. Ask before adding anything over ~50 MB or a new runtime.

## Runtime (Python 3.12 via uv)
- **pyside6-essentials** 6.12 (~78 MB wheel) — tray and the QML island (SPEC §6; Qt Quick, D3D11 on the Intel iGPU, "basic" render loop: 10-19 ms key -> first frame vs 37-79 ms threaded; ~70 MB RAM, ~40 of it the D3D11 device). "Essentials" skips the Addons wheel (WebEngine, 3D…) Nova doesn't use.
- **pyyaml** 6.0 — reads `config/*.yaml`; safe loader only, duplicate keys rejected.
- **sounddevice** 0.5 — PortAudio mic capture (MME Sound Mapper, raw float32 callback into a ring; measured cheaper than WASAPI auto-convert here).
- **nvidia-ml-py** 13.615 (`pynvml`) — free/total VRAM via NVML, so the LLM can pick GPU or CPU (SPEC §7.4, §15).
- **numpy** 2.5 (~12 MB wheel) — audio buffers; needed by onnx-asr and ONNX Runtime anyway.
- **onnxruntime** 1.31 (CPU, ~15 MB wheel) — runs Silero VAD (1 thread) and Parakeet (4 threads, spinning off). Telemetry events disabled at load.
- **onnx-asr** 0.12 (~4 MB, pure Python) — Parakeet TDT loader/decoder for the local int8 files; no hub extra, so it can't download.
- **rapidfuzz** 3.14 (~2 MB) — fuzzy spelling for the vocab fix-up; word-level Levenshtein for WER.
- **jellyfish** 1.3 (~0.2 MB) — metaphone sound keys for the vocab fix-up ("crow labs" ≈ "CroLabs").
- **sherpa-onnx** 2.0.1 (Apache-2.0; 2.2 MB wheel + sherpa-onnx-core 16.7 MB, which bundles its own `onnxruntime.dll`) — Stage 07a candidate only: the same Parakeet through a beam-search decoder with hotwords (`nova/stt/sherpa.py`, `nova bench-stt --backend sherpa`). Not on the live path.
- **mss** 10.2 (~0.3 MB, pure Python, MIT) — screen pixels (BitBlt): scroll / click receipts, screenshots and the OCR input (07c). Imported lazily.
- **winrt-windows-media-ocr** 10.0.28000 + its **graphics-imaging**, **storage-streams**, **globalization**, **foundation(+collections)** and **winrt-runtime** 4.2 (~1.1 MB together, MIT) — Windows' own on-device OCR (`Windows.Media.Ocr`, the language packs Windows already has) names what UI Automation can't see, for numbers and click by name (07c): grab 50 + bitmap 20 + recognize 76 ms for a window.

## Windows APIs (ctypes, no new packages)
- **WH_KEYBOARD_LL + raw input** (user32) — Copilot key / chord / Esc (`nova/hook.py`); raw input (RIDEV_INPUTSINK) counts keys so a hook Windows silently dropped is reinstalled.
- **SendInput** (user32) — replays a swallowed Win/Alt release behind the unassigned key 0xE8 so Start / menu bars don't open; never inside the hook callback (measured 4-20 ms there).
- **SetWindowDisplayAffinity** (user32, WDA_EXCLUDEFROMCAPTURE) — screenshots and screen shares never show the island (`NOVA_CAPTURABLE=1` turns it off for layout checks). **DwmSetWindowAttribute** (DWMWA_TRANSITIONS_FORCEDISABLED) — no Windows fade on top of the island's own drop-down. Click-through (WS_EX_LAYERED | WS_EX_TRANSPARENT), no-activate and the input region (SetWindowRgn) come through Qt window flags / `setMask`.
- **Fonts** (built into Windows 11) — Segoe UI Variable (text), Segoe Fluent Icons (✓ ✗ ⚡ ⚠ mic).
- **MMDevice API** (COM: IAudioSessionManager2, IAudioMeterInformation) — "another app is recording" and "speakers playing" for the gate (`nova/detect.py`). SPEC's ConsentStore `LastUsedTimeStop` stopped updating on this laptop on 2026-10-28, for every app.
- **Start-menu catalog** (PowerShell `Shell.Application` AppsFolder: name, AUMID, shortcut target) — the app list (`nova/actions/catalog.py`), ~1 s, below-normal priority, at start and every 10 min; cached in `data/catalog.json`.
- **Window identity** (`GetApplicationUserModelId`, `SHGetPropertyStoreForWindow` → `System.AppUserModel.ID`, `QueryFullProcessImageNameW`) — which app a window belongs to, never by its title (Chrome: window AUMID; Claude / ChatGPT / Notepad: process AUMID; Fusion: same folder as its shortcut).
- **IApplicationActivationManager** (COM) — launches packaged apps (Claude, ChatGPT, Calculator…); other apps via `explorer shell:AppsFolder\<AUMID>`.
- **SetForegroundWindow** escalation — plain first; then Nova becomes the last input source (SendInput of the unassigned key 0xE8) and tries again; then `AttachThreadInput`. Each command's trace says which one worked.
- **SetWindowPos + DWMWA_EXTENDED_FRAME_BOUNDS** (dwmapi) — snaps and layouts land edge to edge (invisible resize borders compensated); per-monitor DPI aware (`SetThreadDpiAwarenessContext`), `GetDpiForMonitor` for moving between monitors.
- **SendInput** Unicode / key chords (marked with NOVA_MARK so Nova's own hook lets them through) and a **clipboard borrow** (all formats saved and put back ~300 ms after Ctrl+V; kept out of Win+V history) for text over 20 characters.
- **UI Automation** (COM `CUIAutomation`, on its own thread with a deadline) — the focused control's type and `IsPassword` before typing (SPEC §14). Chrome answers "pane" to its first question while it builds its tree, so Nova asks twice.
- **IAudioEndpointVolume / IAudioMeterInformation** (COM) — exact volume (read back) and "is anything playing" before pause / play; media keys via SendInput.
- **UI Automation TextPattern** (same COM object; `IUIAutomationTextPattern` / `TextRange` vtables in `nova/actions/uia.py`) — dictation reads the text just before the caret (spacing / capitals at joins, "did the paste land", "scratch that" only takes back its own text). Checked on RichEdit (`RICHEDIT50W`, what Notepad is built on): ~9 ms warm.
- **UI Automation tree** (same hand-written vtables; `nova/actions/uitree.py`) — a window's elements in one subtree cache request (`ElementFromHandleBuildCache` + cached children, ~0.6 ms per node; `FindAllBuildCache` is 3x slower), then Invoke / Toggle / SelectionItem / ExpandCollapse / LegacyIAccessible / Scroll patterns: click by name, numbers, the scroll cascade (07c).
- **SendInput absolute mouse** (`MOUSEEVENTF_VIRTUALDESK`) — clicks, drags and wheel at a point, when no pattern can do it (07c).
- **LockWorkStation**, **GetPwrCapabilities / SetSuspendState** (powrprof), **SHGetKnownFolderPath** (shell32) — lock, sleep, his own folders (07c).

## Chrome (Stage 06; no new Python packages)
- **Nova's Chrome extension** (`extension/`, MV3, plain JS, no libraries) — worker keeps a native-messaging port to Nova, content script in every frame maps / clicks / fills / scrolls; permissions tabs, scripting, nativeMessaging, storage, alarms (retry every 30 s while Nova is down), host `<all_urls>`. Stable id `dnhapjgbmkmjofkmgpjoaidnhadgnkhf` from the manifest `key`; its private key (`extension/key.pem`, git-ignored) was made once with Node 24's `crypto`.
- **Native-messaging host** (`extension/host/nova_host.bat` -> `nova_host.py`, standard library) — Chrome's stdio frames <-> Nova's named pipe (`multiprocessing.connection`, 256-bit key in `data/chrome-bridge.json`); registered under HKCU by `nova chrome --install` (`winreg`). No TCP port.
- **Chrome for Testing 149** (Playwright's copy, already on this laptop) — only for `extension/test/selftest.py`: it still honours `--load-extension` (Chrome 137+ doesn't). Nova never uses it.

## Dictation (Stage 07; no new packages)
- Rules are plain Python (`nova/dictation/rules.py`). Cleanup reuses Tier 1's model through the same governor (GPU only; rules only on the CPU): it lists misheard words as schema-forced JSON and Nova applies them. Measured: ~1.0-1.25 s per call, ~0.8 s of it Ollama's per-request overhead, so text is typed first and a fix lands in place later.
- History: `data/dictation_history.jsonl` (last 50, local). Google Docs: the extension's `docsReady` / `caret` (Docs draws text on a canvas: only its cursor element is readable).

## Dev
- **pytest** 9.2 — unit tests for pure logic.
- **pytest-cov** 7.1 — coverage (80 % target; GUI shell omitted, checked by live demo).
- **Pillow** (not a project dependency) — only `scripts/island_screenshots.py` (README images / GIF), pulled in for that run with `uv run --with pillow`.
- **GitHub Actions** (`.github/workflows/tests.yml`) — `uv sync --frozen` + `uv run pytest` on a Windows runner for every PR and push to main.

## Models and data (in the repo folder, git-ignored; Nova itself never downloads)
- `models/parakeet/` — Parakeet TDT 0.6B v3, int8 ONNX for onnx-asr (`nemo-parakeet-tdt-0.6b-v3`, ~639 MB, CC-BY-4.0). STT (SPEC §4). `scripts/get_models.py` fetches it from huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx at commit 8f23f0c (SHA-256 checked; identical to the copy voicebar used).
- `models/silero/silero_vad.onnx` — Silero VAD v6.2 (~2.2 MB, MIT). Speech start/end. Same script, from github.com/snakers4/silero-vad tag v6.2.
- `models/sherpa-parakeet/` (optional, `get_models.py --sherpa`) — the same Parakeet v3 int8 in sherpa-onnx's layout (encoder / decoder / joiner + tokens, ~670 MB on disk, 487 MB download). From the `asr-models` release of github.com/k2-fsa/sherpa-onnx; archive and files SHA-256 pinned. Stage 07a name-biasing candidate; delete it if not adopted.
- `fixtures/command-set/` — the 30 commands Bhavya reads once (`nova record-set`, git-ignored): app-name and wake-name errors for `nova bench-stt --set`.
- `fixtures/voicebar-recordings/` — Bhavya's private recordings (4 sessions with `manifest.json`, 134 audio files), kept off GitHub; doctor shows them as optional. STT WER eval. Only the "check" session is clean: in "quiet" and "noise" the old recorder started late, so most files begin mid-word (`nova bench-stt` flags them).
- `fixtures/voicebar-reference/` — voicebar phrasing fixtures (committed).

## Local LLM (Stage 05; Ollama models, pulled once, never by Nova)
- No new Python package: the Ollama client is `http.client` (`nova/brain/llm.py`), NVML comes from `nvidia-ml-py` above.
- **qwen3.5:4b** (Q4_K_M, ~2.7 GB VRAM) — GPU model: the only candidate ≥ 90 % (94.9 % on every phrasing, 91.6 % behind Tier 0). **qwen3.5:2b-q4_K_M** (1.3 GB) — CPU model: the only one inside the 2.5 s CPU budget.
- Qwen prompts are rendered by Nova and sent raw to /api/generate: Ollama 0.30.10's /api/chat with `think: false` ignores `format` for Qwen 3.5. Every request also pays ~0.4-0.7 s of Ollama overhead (it re-reads the model header) — half of Tier 1's time.
- `nova bench-llm` 2026-11-04 (334 eval cases on GPU, 40 on CPU / Arc; "false" = conversation acted on with no gate in front):

| model | device | alone | behind Tier 0 | false | p50 ms | p95 ms | overhead ms | cold ms | GB |
|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:4b | GPU | 94.9% | 91.6% | 5.2% | 1132 | 1417 | 724 | 8714 | 2.7 |
| qwen3.5:4b | CPU | 89.7% | 93.1% | 0.0% | 3290 | 4530 | 672 | 34765 | 2.9 |
| qwen3.5:2b-q4_K_M | GPU | 62.4% | 81.4% | 15.5% | 1010 | 1199 | 733 | 8394 | 1.3 |
| qwen3.5:2b-q4_K_M | CPU | 62.1% | 89.7% | 18.2% | 1842 | 2374 | 599 | 17791 | 1.5 |
| gemma4:e2b | GPU | 62.4% | 79.7% | 11.3% | 1265 | 1426 | 977 | 16325 | 0.1 |
| gemma4:e2b | CPU | 58.6% | 89.7% | 27.3% | 2004 | 3863 | 829 | 9372 | 1.0 |
| qwen2.5:7b (baseline) | GPU | 86.1% | 87.8% | 36.1% | 935 | 1169 | 440 | 8706 | 4.4 |
| qwen3.5:4b | Arc (Vulkan) | 93.1% | 93.1% | 0.0% | 986 | 1333 | 546 | 73874 | 2.7 |
| qwen3.5:2b-q4_K_M | Arc (Vulkan) | 65.5% | 89.7% | 18.2% | 865 | 1130 | 555 | 10011 | 1.3 |
| gemma4:e2b | Arc (Vulkan) | 48.3% | 86.2% | 27.3% | 1095 | 8021 | 751 | 27425 | 0.1 |

## Vision (fix F6; no new packages, no new download for candidate A)
- **A: qwen3.5:4b's own vision projector** — the second `FROM` in `ollama show --modelfile qwen3.5:4b` (mmproj, 645 MB, already pulled with the model). llama-server loads it with `--mmproj` when `llm.vision` is on (on by default since 2026-12-11, his call, though it scored below the bar: verdict below); ~0.9 GB more VRAM.
- Pictures: `mss` grabs (already a dependency), numpy shrinks, `zlib` writes the PNG in memory (`nova/brain/eyes.py`). Nothing goes to disk at runtime.
- `fixtures/screens/` — his recordings from `nova record-screens` (pictures + UIA truth boxes, git-ignored, never committed); `config/screen_targets.yaml` lists what to click. `nova bench-vision` scores them and writes `fixtures/screens/bench.json` (no words, no pictures).
- B (MAI-UI-2B GGUF, 1.55 GB) and C are downloaded only if A misses the bar, and only after he says yes. He said yes to B on 2026-12-11.
- `nova bench-vision` on A (2026-12-11, RTX laptop GPU, 40 pictures of his screens; 18 truths are his own clicks, 22 were placed on his live windows and checked against the UIA box under them). Bar: >= 85 % hits, p95 <= 1.5 s.

  | side | hits | no-name hits | p50 ms | p95 ms | tokens | verdict |
  |---|---|---|---|---|---|---|
  | 1024 | 27/40 (67.5 %) | 8/13 | 1111 | 1313 | 696 | fail (hits) |
  | 1280 | 28/40 (70.0 %) | 7/13 | 1453 | 1751 | 1015 | fail (hits, p95) |

  Cold: ready + first look 7.1 s. VRAM 3.76 GB with the projector (the governor counts 3.96 GB). Misses cluster on Chrome's toolbar (0-1/3) and Spotify (2-3/7, several 1000+ px off); near misses with a UIA box landed on the next control over (a wrong click). Three without a box were 26-33 logical px off, against the 24 px allowed: counting them as hits it is still 77.5 % at best.
- B on the same 40 pictures (2026-12-11): MAI-UI-2B Q4_K_M + mmproj-Q8_0 from `mradermacher/MAI-UI-2B-GGUF` (Apache-2.0, base `Tongyi-MAI/MAI-UI-2B`; sha256 b94cb301... and abeaacca...), on its own llama-server from Ollama's build with the CUDA path. Prompt: MAI-UI's own grounding prompt (Tongyi-MAI/MAI-UI `evaluation/grounding/models/MAI_UI.py`). "think" lets it reason first; "direct" prefills the answer up to the coordinate. Points read as 0-1000 units (reading them as pixels hit almost nothing). VRAM 2.2-2.4 GB on its own, ready in ~3 s.

  | side | ask | hits | no-name hits | p50 ms | p95 ms | verdict |
  |---|---|---|---|---|---|---|
  | 1024 | direct | 26/40 (65.0 %) | 5/13 | 499 | 584 | fail (hits) |
  | 1280 | direct | 30/40 (75.0 %) | 8/13 | 714 | 857 | fail (hits) |
  | 1536 | direct | 28/40 (70.0 %) | 7/13 | 1050 | 1352 | fail (hits) |
  | 1024 | think | 25/40 (62.5 %) | 5/13 | 786 | 899 | fail (hits) |
  | 1280 | think | 29/40 (72.5 %) | 8/13 | 1015 | 1221 | fail (hits) |
  | 1536 | think | 30/40 (75.0 %) | 7/13 | 1338 | 1495 | fail (hits) |

  With `--image-min-tokens 1024` (llama-server's advice for Qwen-VL grounding) it did no better: 27-28/40. Spotify stays 1-2/7 and Chrome's toolbar 1-2/3, as with A.
- C (`qwen3.5:9b` + projector in place of the 4B) is not on the laptop and does not fit: 9B weights plus the ~0.9 GB projector come to about 6.5 GB or more, against ~5.9 GB usable (8 GB card, ~1.3 GB taken by the desktop, `headroom_gb` 1.0). That is an estimate; it was not downloaded.
- Verdict (F6 rule: the first of A, B, C with >= 85 % and p95 <= 1.5 s): none passes. On 2026-12-11 he chose to turn vision on anyway, accepting about 75 %, so A ships at 1024 px, on by default (`llm.vision: true`, `eyes.LONG_SIDE` 1024; 1280 px breaks the 1.5 s budget). Why A and not B: step 1c only looks when steps 1-1b found no row, which mostly means a control with no UIA name. On those 13, A at 1024 and B at its best both hit 8. B's higher total comes from named controls that the UIA rungs click before vision looks. A is one model with its projector: no second server, and ~1.4 GB less VRAM than the planner plus MAI-UI-2B. The cost: the projector loads with the planner every time (~0.9 GB), and about a third of looks point at the wrong spot, so the ring, the UIA check at the point, the password rule and the risk check all stay. The MAI-UI files were deleted from `models/mai-ui-2b/` afterwards (1.55 GB back); re-download them only to bench again.

## Vision inside the rung (fix F8; nothing new ships)
- Bench 2026-12-13, plugged in, RTX laptop GPU, the same 40 pictures, novaw stopped (marks: asked of novaw's running server). Bar unchanged: >= 85 % hits, <= 2 % wrong clicks, p95 <= 1.5 s.

  | approach (qwen3.5:4b's projector) | hits | p50 ms | p95 ms | verdict |
  |---|---|---|---|---|
  | direct, 1024 px (the rung as it is) | 27/40 (67.5 %) | 882 | 1018 | fail (hits) |
  | direct, 1280 px | 28/40 (70 %) | 1066 | 1284 | fail (hits) |
  | direct, 1536 px | 28/40 (70 %) | 1351 | 1658 | fail (hits, p95) |
  | A zoom: 1024 look, then a 320 logical px crop at full resolution | 26/40 | 1422 | 1647 | fail |
  | A zoom, 480 px crop | 26/40 | 1714 | 2030 | fail |
  | A zoom, 640 px crop | 26/40 | 1837 | 2273 | fail |
  | B marks: detector boxes (conf >= 0.15, median 89 a window), outline + number | 11/40 | 623 + finder | 714 + finder | fail |
  | B marks, number tag only | 7/40 | 625 + finder | 727 + finder | fail |
  | C snap: the 1280 px point moved to the finder's box under or next to it | 26–29/40 | | | fail |

- **The finder:** `icon_detect_v3` from `microsoft/OmniParser-v2.0` (MIT, `LICENSE` beside it; YOLO, TorchScript `model.pt` 281,182,680 bytes, sha256 `11c6cbb77f22569fab22d86c76407a83ec81ab89dbfe28279854822d6e3fb00c`). It needs torch to load, so it was exported once to ONNX (232 MB) in a throwaway torch env, outside Nova's venv. The older `icon_detect` is AGPL: not used. onnxruntime 1.31.1 CPU, a hit when a box holds the truth box's centre (his click if no box):

  | input side | p50 ms | max ms | found, conf >= 0.05 | >= 0.15 | >= 0.3 | boxes at 0.15 |
  |---|---|---|---|---|---|---|
  | 640 | 378 | 2264 | 36/40 | 29/40 | 20/40 | 55 |
  | 800 | 768 | 2913 | 38/40 | 36/40 | 28/40 | 72 |
  | 1024 | 1877 | 5199 | 39/40 | 38/40 | 24/40 | 88 |
  | 1280 | 4335 | 6344 | 38/40 | 34/40 | 23/40 | 82 |

  The CPU times were taken while another job loaded the CPU: upper bounds.
- VRAM with model + projector 3.64 GB (the governor counts 3.96); 3.41 GB stayed free with Chrome, Spotify and WhatsApp open. Ready + first look after a start 5.9 s (the look 1.4 s).
- **Why nothing passed:** of the 13 direct misses at 1024 px, 7 land 450–1800 logical px away (the model didn't know the icon) and 6 land 33–44 px off (the next control over). A zoomed second look can't fix the first kind; snapping moves the second kind to a wrong box as often as to the right one; and with ~90 numbers on a window the 4B mostly reads the wrong one, though the finder boxes almost every target.
- **Verdict:** none passes. On 2026-12-13 he chose to close F8 without a new approach: the vision rung stays as F6 left it. What F8 ships is upstream of vision: the names rung reads icons the way he says them (`config/icon_words.yaml`, SPEC §8.1), so in apps that name their controls the click never reaches vision. The finder files stay in `models/omniparser/icon_detect_v3/` (git-ignored, unused) until he says to delete them.

## Outside Python (already on this laptop)
- **uv** ≥ 0.12 recommended — 0.11 makes venvs whose `pythonw.exe` is a console exe (uv #19226); `nova doctor` checks this. The first `uv` on PATH here is a pip install (Python 3.11 Scripts); a second 0.11.19 sits in `~/.local/bin`.
- **Ollama** 0.30.10–0.40.19 — model store and fallback LLM runtime (Stage 05). Since fix F1 Nova reads the store from disk and needs neither the app nor `ollama serve` running. Only local tags are allowed; `*-cloud` tags never.
- **llama-server** (llama.cpp's server, the copy Ollama ships in `lib/ollama`; no download, no new package) — Tier 1's runtime since Stage 07a: 437 vs 716 ms warm p50 against Ollama's API on the same model (`nova bench-llm --runtime`). Ollama 0.40.19 ships build 1.0.0-dev (52f6e0247): warm p50 469–498 ms, p95 679–707, cold 3.9–4.2 s on the RTX (2026-12-01). Load flags come from its own `--help` (they changed between builds). `llm.runtime: auto | ollama | llama-server`.
