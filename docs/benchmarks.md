# Inference benchmarks

Measured with `make bench` on an Apple M4 with 24 GB of memory. Each row is one run in `runs/bench/<label>.json`.

| Label | Server | Model | Clients | TTFT p50/p95, s | Tokens/s per client | RAM, GB |
| --- | --- | --- | --- | --- | --- | --- |
| `q4` | llama.cpp, 1 slot | Gemma 4 E4B, Q4_K_M | 1 | 0.11 / 0.13 | 27.2 | 5.2 |
| `q4-2clients` | llama.cpp, 1 slot | Gemma 4 E4B, Q4_K_M | 2 | 1.10 / 1.20 | 17.3 | 5.2 |
| `q4-2clients-2slots` | llama.cpp, 2 slots | Gemma 4 E4B, Q4_K_M | 2 | 0.26 / 0.30 | 17.3 | 5.6 |
| `cloud` | Google Agent Platform | gemini-3.5-flash-lite | 1 | 0.44 / 0.54 | 88.0 | — |

TTFT is the time to the first token. A slot is one request the server handles at a time; the others wait in line. The cloud run is four requests, so treat its speed as a rough figure.

## Parallel clients

Two. Memory allows more: the weights take about 5 GB, a second slot added 0.4 GB, and roughly 14 GB are free for the model. Speed is the limit: two clients share about 34 tokens/s, and a turn makes three or four model calls of about 100 tokens each.

## Choice

Gemma 4 E4B, Q4_K_M: it fits in memory with room to spare and starts answering in 0.1 s. The cloud writes about three times faster (88 tokens/s against 27). Quality is measured separately.
