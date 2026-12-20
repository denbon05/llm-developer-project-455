# Versions

A version is a git tag plus a record in `versions.json`: the model file with its sha256 and source, the launch flags, the commit of the code and prompts, and the eval run that proves this combination. `current` in `versions.json` names the version the stack should serve. Now it is **v0.6**: a release makes its version current, a candidate too.

| Version | Contents | Code | Proving run | Metrics | Status |
| --- | --- | --- | --- | --- | --- |
| v0.1 | Cloud: `google/gemini-3.5-flash-lite` | `1ffe558` | `runs/2026-12-18_1405_v0.1-cloud` | 16/16; 40 cloud calls, 51,203 tokens, 53.6 s | baseline |
| v0.2 | Base Gemma 4 E4B Q4_K_M from `lmstudio-community/gemma-4-E4B-it-GGUF` at commit `99210a7`, `--reasoning off` | `52f835b` | `runs/2026-12-18_1449_v0.2-base` | 16/16; 44 local calls, 51,615 tokens, 208.9 s | stable |
| v0.3 | Gemma 4 E4B Q4_K_M fine-tuned with LoRA (step 5), `denbon05/bank-chat-gemma-4-E4B-it-GGUF` at tag `v1`, `--reasoning off` | `9767ca5` | `runs/2026-12-18_1523_v0.3-finetuned` | 16/16; 41 local calls, 48,157 tokens, 271.6 s | candidate |
| v0.4 | The v0.2 model with routing: `ROUTING_MODE=prompt`, `LLM_PROVIDER_ORDER=local,cloud`, so `complex` requests go to the cloud | `e208a8d` | `runs/2026-12-19_1139_v0.4-hybrid` | 19/19; 44 local and 11 cloud calls, 68,346 tokens, 229.0 s | candidate |
| v0.5 | v0.4 with personal data masked in cloud requests and restored in answers and tool calls; masking recall 15/15, precision 15/15 on `evals/pii_cases.json` | `c83d5cf` | `runs/2026-12-20_1256_v0.5-hybrid` | 19/19; 44 local and 12 cloud calls, 67,542 tokens, 244.4 s | stable |
| v0.6 | v0.5 with degradation modes: when a provider doesn't answer the probe, the chat runs on the other one with a note for the client; with neither, it opens an operator ticket | `99f55f5` | `runs/2026-12-20_1533_v0.6-hybrid` | 19/19; 44 local and 11 cloud calls, 65,303 tokens, 230.2 s | stable |

Every run scores 1.0 on the outcome, tool hit rate, schema validity and refusal accuracy. A time is the sum of the scenarios, each measured from the client's message to the reply. v0.1–v0.3 ran on 16 scenarios, v0.4–v0.6 on 19, so their numbers compare only with the 19-scenario runs below.

- **baseline**: the reference the others are compared with.
- **candidate**: proven by its run, not yet served to clients.
- **stable**: served to clients.

v0.3 stays a candidate. On the 16 scenarios it needs fewer calls and tokens than v0.2, but one run each doesn't separate the two models, and the time differs between runs of the same model.

`runs/2026-12-18_1445_v0.2-base` repeats the v0.2 run on the same commit: 16/16, 44 local calls, 53,649 tokens, 202.4 s.

The 19 scenarios without routing: `runs/2026-12-19_1101_cloud-baseline` 52 cloud calls, 63,686 tokens, 67.9 s; `runs/2026-12-19_1127_local-only` 56 local calls, 66,712 tokens, 306.6 s. v0.4 saves a quarter of the local-only time on the same model; the three `complex` scenarios it sent to the cloud took 6–12 s each instead of 23–33 s.

v0.4 stayed a candidate: a routed turn sent the client's request and data to the cloud as they are. v0.5 masks them and is stable. Its run took 244.4 s against 229.0 s for v0.4; one run each doesn't separate the two, and the time differs between runs of the same model.

v0.6 runs the same model and settings as v0.5. Its run in `ok` mode took 230.2 s with 11 cloud calls, against 244.4 s and 12 for v0.5; one run each doesn't separate the two. Its runs with one provider down are in `docs/modes.md`: both pass 19/19.

The 19 scenarios on the cloud with masking, routing off: `runs/2026-12-20_1156_cloud-masked` 19/19, 52 cloud calls, 64,214 tokens, 66.6 s, against 63,686 tokens and 67.9 s for the cloud baseline without masking.

## Rollback drill, 2026-12-18

1. v0.3 was served. The fine-tuned GGUF was replaced at its path with a link to the base file.
2. `make verify` failed on two checks: the sha256 of the file, and the chat template the server reports (`74a88f94c57c` in the run, `603a42db292c` on the server), so the server had loaded the swapped file. The smoke evals still passed: the base model answers those 3 scenarios as well, and only the file and settings checks catch the swap.
3. `python -m scripts.rollback v0.2` switched `current` (commit `d20d453`). The stack restarted on the v0.2 file, and `python -m scripts.launch_local --check` passed every check.
4. The fine-tuned file is back, and its sha256 matches the v0.3 record again.

## Commands

- Release: commit the code, run `make eval LABEL=<label>`, then right away
  `python -m scripts.release vX.Y --status candidate --notes "..."`. A local version adds `--local --launch-args="..." --model-source hf://<repo>@<revision>`.
- Serve the current version and check it: `python -m scripts.launch_local --check`.
- Check what the stack serves: `make verify`.
- Roll back: `python -m scripts.rollback vX.Y`, restart the model with `launch_local --check`.
