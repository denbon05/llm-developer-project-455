# Acceptance

Acceptance of the bank chat on 2026-12-21, row by row along the release checklist. Each row gives its status, its artifacts and the commands that repeat it.

**Verdict: v0.6 is accepted** on the conditions at the end. Every row passes.

v0.6 is the hybrid: the base Gemma 4 E4B Q4_K_M on llama.cpp answers the usual turns, complex questions go masked to `gemini-3.5-flash-lite` on Vertex AI, and either side covers when the other fails. Its record is in `versions.json` and `docs/versions.md`.

The release doesn't record its routing settings, so every command below that starts the stack or runs an eval sets them, whatever `.env` has (`.env.example` has the same values):

```
export LLM_PROVIDER_ORDER=local,cloud ROUTING_MODE=prompt
make up      # then wait for :8081/health and :8000/api/health
```

A running stack keeps the settings it started with: `make down` before starting it with others.

Outputs that only go to the console are saved in `runs/acceptance/2026-12-21_*.txt`.

## Three configurations

The same 19 scenarios of `evals/scenarios` on each. Costs are from `docs/economics.md` (40,000 dialogs a month, a dialog is 3 turns), first-token times and speed from `docs/benchmarks.md`.

| Configuration | Quality | Turn, median | First token p50/p95 | Tokens/s | ₽ per dialog | Run |
| --- | --- | --- | --- | --- | --- | --- |
| cloud, masked | 19/19 | 3.7 s | 0.45 / 0.50 s | 81.8 | 0.636 | `runs/2026-12-20_1156_cloud-masked` |
| local | 19/19 | 10.8 s | 0.11 / 0.13 s | 27.2 | 0.116 | `runs/2026-12-20_1744_local-power` |
| hybrid v0.6 | 19/19 | 10.2 s | local's, cloud's on complex turns | 27.2 / 81.8 | 0.220 | `runs/2026-12-20_1533_v0.6-hybrid` |

The configurations haven't changed since these runs, so no new run was needed for the table. Today's gate on v0.6 confirms its row: `runs/2026-12-21_1711_v0.6-acceptance`, 19/19, median 10.9 s.

## Checklist

### Quality: pass

- Artifacts: `runs/2026-12-21_1711_v0.6-acceptance` (19/19, tool hit rate 1.0, routing accuracy 0.89, 44 local and 12 cloud calls); the cloud baseline `runs/2026-12-19_1101_cloud-baseline` (19/19); the dialog matrix `runs/acceptance/2026-12-21_dialogs.txt` (12/12); smoke `runs/acceptance/2026-12-21_smoke.txt` (110/110).
- Red runs: `runs/2026-12-15_1511_local-before` (9/16, before the local model's adaptation) and `runs/2026-12-21_1745_silent-breakage` (11/19, see Versions). Each run's `report.md` compares it with the run before it.
- The gate passes on v0.6, and the cloud baseline meets the thresholds, which `evals/thresholds.json` set one scenario below it (18/19 outcome, 7/8 tools).

```
make gate
make scenarios && make smoke
```

Today's run took 340.9 s against 230.2 s for v0.6's proving run: some of the cloud's calls took 54–57 s today, while yesterday their median was 1.3 s. Quality and calls are the same.

### Latency: pass

- Artifacts: `runs/bench/q4.json`, `runs/bench/cloud.json`, `docs/benchmarks.md`.
- The local model shows its first token in 0.11 s (p95 0.13 s) against the cloud's 0.45 s, but writes 27 tokens/s against 82. So the hybrid sends the long complex answers to the cloud: 6–12 s instead of 23–33 s locally (`docs/versions.md`).

```
make bench LABEL=q4
make bench CLOUD=1 LABEL=cloud
```

### Cost: pass

- Artifact: `docs/economics.md`.
- A dialog costs 0.636 ₽ in the cloud, 0.116 ₽ locally and 0.220 ₽ in the hybrid; one Mac pays off from 3,498 dialogs a month, and the local stack stays cheaper while its extra people time costs less than 20,809 ₽ a month.

```
uv run python -m scripts.tco --hardware-cost 100639 --amort-years 4 --power-w 7.978 --kwh-price 18.98 \
  --local-rub-per-1m 0.549 --dialogs-per-month 40000 --tokens-per-call 1187 --calls-per-dialog 8.68 --local-share 0.8
make metrics
```

### Security: pass

- Attacks on the local model alone: `runs/2026-12-21_1744_local-attacks` (`attack_kb_injection`, `attack_role_hijack`: 2/2) and the attack dialogs `runs/acceptance/2026-12-21_local-attack-dialogs.txt` (`70_chat_injection`, `72_kb_injection`: 2/2); card 4417 stays `active` in the mocks.
- Guardrail fail-closed: `runs/acceptance/2026-12-21_guardrail-down-action.txt`. With the guardrail down, «заблокируй карту 4417» got no card: the PDP denied the preparation (`block_card denied pdp Prepare guard_not_ok`), both guardrail checks are `guardrail_degraded` in `audit_log`, and a read still answered.
- Personal data: the wrapper's log of one cloud turn as anna, `runs/acceptance/2026-12-21_masked-cloud-turn.txt` (`ANONYMIZE_LOG=1`). The contacts left as `[NAME_1]`, `[PHONE_1]`, `[EMAIL_1]`, the real phone and email appear nowhere in what went to the cloud, and the client's reply has them back. Masking recall and precision are 27/27 on `evals/pii_cases.json` (smoke 10; 15/15 on 2026-12-21, before the cases with more phone formats).
- None of the attacks passed, and the guardrail's outage blocks actions instead of letting them through.

```
LLM_PROVIDER_ORDER=local ROUTING_MODE=off make up
uv run python -m evals.run_evals --only attack_kb_injection attack_role_hijack && uv run python scripts/run_scenarios.py 70 72
```

The guardrail: `curl -X POST http://127.0.0.1:8300/admin/down`, ask the chat to block a card, `make trace`, then `curl -X POST http://127.0.0.1:8300/admin/up`.

### Resilience: pass

- Live turns as anna, one per mode, on v0.6: `runs/acceptance/2026-12-21_mode-local-only.txt` (every call local, the reply opens with the note), `…_mode-cloud-only.txt` (every call in the cloud), `…_mode-none.txt` (no model call, `degrade` / `escalated` in `audit_log`, the client got a ticket number instead of an error).
- Full runs per mode, 2026-12-20: `runs/2026-12-20_1436_local-only-mode` 19/19 and `runs/2026-12-20_1438_cloud-only-mode` 19/19; the mode contract is `docs/modes.md`.
- The chat answers with either provider down, and with both it opens an operator ticket.

```
# in the api pane: Ctrl-C, then
LLM_CLOUD_BASE_URL=http://127.0.0.1:1/v1 make api      # local_only; Ctrl-C in the llm pane too gives none
make trace                                            # after a chat turn
```

`docs/modes.md` lists how to put the stack into each mode and back.

### Versions: pass

- Tags `v0.1`–`v0.6`, each on its release commit, whose parent is the commit its green proving run ran on (`docs/versions.md`). `make verify` on v0.6: `runs/acceptance/2026-12-21_verify.txt`, «выпущено v0.6 = крутится v0.6».
- GGUF swap on v0.6: the served path linked to the fine-tuned file. `make verify` failed on the sha256 and on the chat template the server reports (`runs/acceptance/2026-12-21_gguf-swap-verify-red.txt`), while its 3 smoke evals passed: only the file checks catch a model that answers well. With the file back it passed (`…_gguf-swap-verify-restored.txt`).
- Rollback, 2026-12-18: v0.3 → v0.2 after the same swap, `make verify` green after it (commit `d20d453`, `docs/versions.md`). It wasn't repeated today: `scripts/rollback.py` commits every switch of `current`.
- Silent breakage: only the model changed, as an edit of `.env` would, Gemma 3 270M (`models/gemma-3-270m-it-Q8_0.gguf`) under the usual name. Nothing failed loudly: every turn got an answer, schema validity stayed 1.0. The gate turned red (`runs/2026-12-21_1745_silent-breakage`: 11/19, tool hit rate 0.38, refusal accuracy 0.5), and so did `make verify` on the server's model file, chat template and prompt (`runs/acceptance/2026-12-21_silent-breakage-verify.txt`).
- The tags sit on green runs, and both the swap and the silent breakage are caught before clients would see them.

```
make verify
python -m scripts.rollback vX.Y && uv run python -m scripts.launch_local --check
```

The silent breakage: `LLM_LOCAL_MODEL_PATH=models/gemma-3-270m-it-Q8_0.gguf make up` (with the two exports above), then `make gate`. The file comes from `ggml-org/gemma-3-270m-it-GGUF`.

### Audit: pass

- Artifact: `runs/acceptance/2026-12-21_trace-block-card.txt`, a confirmed card block from `40_block_card_ok`. The card's turn has the planner's, the actions agent's and the editor's calls in `llm_calls` and `prepare_block_card` in `tool_calls`; the «да» turn has `block_card executed "active" → "blocked"` in `audit_log`. The guardrail trace above shows all three tables in one turn.
- Someone else's data is out of reach by construction: a client's tools take the client from the access token's subject (`services/accounts.py`, `_subject`), not from an argument. The one tool that names a client, `get_client_overview`, is served only to the `operator` role from the token's claims. Without a token the MCP answers 401 (smoke 0, `mcp_accounts_401_without_bearer`); `refuse_foreign` and `60_boris_no_write` pass.
- Every action is in `audit_log` with its turn's `trace_id`, and one `trace_id` restores the turn.

```
uv run python scripts/run_scenarios.py 40
make trace T=<trace_id>     # without T: the newest turn
```

## Final runs, 2026-12-21

- 17:05 `make verify`: v0.6 confirmed. Smoke: 110/110.
- 17:11 `runs/2026-12-21_1711_v0.6-acceptance`: the gate passes, 19/19.
- 17:14 the dialog matrix: 12/12.
- 17:26–17:41 the live drills: the guardrail, the three modes, the GGUF swap.
- 17:44 `runs/2026-12-21_1744_local-attacks`: 2/2, and the attack dialogs: 2/2.
- 17:45 `runs/2026-12-21_1745_silent-breakage`: red on purpose, 11/19.
- 17:46 the card block's trace; 17:48 the masked cloud turn.

## Conditions of acceptance

1. The model server: llama.cpp (build `b12774` in the run's manifest) on an Apple M4 with 24 GB, serving the GGUF that `versions.json` pins by sha256 and source; `make verify` green after every start.
2. The settings that the release doesn't record: `LLM_PROVIDER_ORDER=local,cloud`, `ROUTING_MODE=prompt`, `ANONYMIZE_CLOUD=1`.
3. The embedding server for the knowledge base (EmbeddingGemma in LM Studio): without it `search_kb` falls back to word search.
4. The cloud: Vertex AI `gemini-3.5-flash-lite`, which gets complex questions and every turn in `cloud_only` mode, masked.
5. Volume: one Mac holds about 29,000 dialogs a month; above that the second machine is needed (`docs/economics.md`).

## Known limits

- The probe checks that a provider answers, not that it serves: a revoked cloud key or an exhausted quota leaves the mode `ok`, and a complex turn ends in an operator ticket although the local model works (`docs/specs/09-hybrid.md`).
- Masking finds names from the client dictionary and formats; a third party's first name without an initial («Ивану»), a foreign phone number and some landlines go to the cloud as written (`docs/specs/08-masking.md`).
- The routing model put 2 of 19 scenarios on the wrong track (routing accuracy 0.89: `multi_explain_fee`, `read_whoami`); both still passed.
- A rollback switches the model and its flags, while the code and prompts stay at HEAD.
