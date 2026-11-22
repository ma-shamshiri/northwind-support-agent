# Voice latency (one call, real model and speech)

Turns: 8; answered: 8.

| Stage | Budget p50 (s) | Measured p50 (s) | p95 (s) | n |
|---|---|---|---|---|
| end_of_turn_delay | 0.6 | 1.20 | 2.50 | 8 |
| transcription_delay | 0.8 | 1.01 | 1.41 | 8 |
| llm_node_ttft | 4.2 | 2.65 | 3.06 | 8 |
| llm_node_ttfs | 4.6 | 2.65 | 3.06 | 8 |
| tts_node_ttfb | 0.7 | 1.01 | 1.92 | 8 |
| e2e_latency | 6.7 | 5.31 | 6.38 | 8 |
| first audio, customer's clock | 3.1 (any) / 6.7 (answer) | 6.07 | 7.10 | 8 |

Replies talked over: 1 (expected 1, the last).
