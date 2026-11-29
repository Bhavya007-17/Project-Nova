# Baselines (Stage 01)

Every later stage reports before / after against these, on the **frozen test split** (`docs/eval/splits.yaml`) and the
**frozen catalog** (`docs/eval/catalog.yaml`) unless a row says otherwise. Compare a change with
`uv run nova eval --compare <ref>`; judge by the McNemar p-value and the 95 % CI, never by single rows.

Baseline code: `main` at 5299600 (Stage 07e) plus Stage 01a, which changes no behaviour (`--compare origin/main`:
0 row diffs on intents and talk sessions).

## Reference: Windows laptop, qwen3.5:4b on the GPU — pending

These are the numbers stages are judged by. They need the reference laptop (AGENTS.md); run each command there and
paste the result here.

| Metric | Command (on the Windows laptop) | Value |
|---|---|---|
| Intent accuracy, test split (Tier 0 → Tier 1) | `uv run nova eval --split test` | pending: run on Windows |
| False actions on negatives, test split (router fed every sentence / past the follow-up gate) | same run | pending: run on Windows |
| Tier 1 latency p50 / p95, test split | same run | pending: run on Windows |
| Talk-session clause accuracy, 0 actions on small talk | `uv run nova eval --sessions` | pending: run on Windows |
| GUI tasks, per step and whole task | `uv run nova eval --tasks` | pending: run on Windows |
| Speech set: WER, bare-ack rate, empty-final rate, vocab fix-up repairs / breaks, decode p50 / p95 | `uv run nova record-set --count 300` (≈ 30 min of reading), then `uv run nova bench-stt --set fixtures/command-set --backend both` | pending: record on Windows |
| End-to-end latency p50 / p95 per path (Tier 0, Tier 1, click, dictation, task step) | `uv run nova latency` after a day of normal use | pending: run on Windows |

Numbers published before Stage 01 (07e: intents 96.2 %, false actions 9.0 % / 0.9 %, sessions 40/40, tasks 48.5 % of
steps) used all rows, the laptop's live Start menu, the 3 rows that also sit in the Tier 1 prompt and a duplicated
row. They are not comparable with test-split numbers.

## Deterministic, any machine (CI runs these)

Tier 0 only, no LLM, frozen catalog. Same on Windows, a Mac or CI (`uv run nova eval --tier0 --split <s>`).

| Split | Plans correct (Tier 0 alone) | False actions on negatives |
|---|---|---|
| test | 60 / 96 = 62.5 % [53.1 %, 71.9 %] | 0 / 33 = 0.0 % |
| dev | 60 / 95 = 63.2 % [53.7 %, 72.6 %] | 0 / 33 = 0.0 % |
| all | 204 / 318 = 64.2 % [58.8 %, 69.5 %] | 0 / 111 = 0.0 % |

Talk sessions, Tier 0 only (`uv run nova eval --compare <ref> --tier0 --sessions`): 30 / 38 lines fully right
(78.9 % [65.8 %, 92.1 %]). The rest need Tier 1.

## Dev-only: MacBook Air M3, 8 GB, qwen3.5:2b (not the reference)

For development on a Mac only. The 2B model and Apple hardware are not what stages are judged by.

| Metric | Command | Value |
|---|---|---|
| Intent accuracy / false actions, test split, Tier 0 → Tier 1 (qwen3.5:2b-q4_K_M, mostly CPU) | `uv run nova eval --frozen --split test` | 82 / 96 = 85.4 % [78.1 %, 91.7 %] plans correct; 7 / 33 = 21.2 % [9.1 %, 36.4 %] false actions with every sentence fed to the router (no follow-up gate); Tier 1 p50 2,989 ms / p95 8,047 ms (65 calls; CPU, not a latency reference) |
| Synthesized speech set (72 lines, macOS `say`; aliases + vocab only, no Start menu) | `uv run nova record-set --synth --count 72` then `uv run nova bench-stt --set fixtures/command-set-synth` | WER 4.2 %; bare acks 0 / 72 decodes; empty 0 / 72; vocab fix-up 9 repaired / 0 broken; app names wrong 9 / 88; wake missed 0 / 36; decode p50 99 ms / p95 156 ms (idle machine; 155 / 235 ms with an LLM eval running on the CPU) |

A synthetic voice measures the tooling, not his voice: never report it as the speech-set baseline.
