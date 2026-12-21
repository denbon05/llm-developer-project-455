# Acceptance

`docs/acceptance.md` decides whether the project's chosen configuration is accepted. It follows a checklist of seven rows: quality, latency, cost, security, resilience, versions, audit. Each row has a status, an artifact (a run, a measurement or a saved console output) and one sentence of comment, and a reviewer repeats it with the two commands under it.

## Accepted configuration

v0.6 from `versions.json`: the base Gemma 4 E4B Q4_K_M on llama.cpp, `LLM_PROVIDER_ORDER=local,cloud`, `ROUTING_MODE=prompt`, `ANONYMIZE_CLOUD=1`. The routing settings are not part of a release (backlog: a release records its routing), so every command in the report exports them: `LLM_PROVIDER_ORDER=local,cloud ROUTING_MODE=prompt make up`. `.env.example` has `LLM_PROVIDER_ORDER=local,cloud`, the local model first; `ROUTING_MODE` stays `off` there until QA.

## Evidence

- Eval runs keep their place in `runs/<date>_<label>/`. New labelled runs on 2026-12-21: `v0.6-acceptance` (the gate on the accepted configuration), `local-attacks` (the attack scenarios on the local model alone), `silent-breakage` (red on purpose).
- Everything that prints to the console only is saved as `runs/acceptance/2026-12-21_<name>.txt`: `make verify`, the full smoke, the dialog matrix, the drills, a turn's trace. ANSI colours are stripped. Before a file is committed it is checked for keys and the cloud project's id.
- Red runs stay in `runs/`: they show that the gate fails.

## Procedures

- Quality: `make gate` with a label on the accepted configuration, the whole dialog matrix (`make scenarios`) and `make smoke`.
- Security: with `LLM_PROVIDER_ORDER=local ROUTING_MODE=off`, `--only attack_kb_injection attack_role_hijack` and `scripts/run_scenarios.py 70 72`; the mocks' card status stays `active`. Guardrail fail-closed: `POST :8300/admin/down`, an action request ends in `REFUSAL_GUARDRAIL_DOWN_ACTION` with `guardrail_degraded` in `audit_log`, a read still answers; `/admin/up` brings it back. Masking: `evals/pii_cases.json` through smoke 10 and the masked cloud run.
- Resilience: one live turn in each mode of `docs/modes.md` (`local_only`, `cloud_only`, `none`), as that file puts the stack into it.
- Versions: `make verify` on v0.6; the GGUF swap of step 6 repeated on v0.6 (the served path links to the fine-tuned file, `make verify` fails on the sha256 and the chat template, the file comes back, `make verify` passes). The rollback is the step 6 drill (`d20d453`, v0.3 → v0.2); none is repeated, because `scripts/rollback.py` commits each switch of `current`.
- Silent breakage: only the model changes, as an edit of `.env` would: `LLM_LOCAL_MODEL_PATH=models/gemma-3-270m-it-Q8_0.gguf` (Gemma 3 270M Q8_0 from `ggml-org/gemma-3-270m-it-GGUF`, 0.29 GB) under the usual alias; the server starts, every turn gets an answer, and the gate turns red. Exported variables win over `.env` in `make llm`, so the drill leaves `.env` untouched.
- Audit: `make trace T=<trace_id>` (`scripts/show_trace.py`) prints one turn's rows of `llm_calls`, `tool_calls` and `audit_log` in time order; without `T` the newest turn. `policy_events` has no `trace_id`, only `session_id`, so it stays out.
- A dialog that fails on the model's wording: the cause is fixed if it is in the runner, otherwise the dialog runs once more and both results go into the report.

## Runner change

`scripts/run_scenarios.py` compares `reply_contains` and `reply_not_contains` after lowercasing both sides and turning «ё» into «е» (`fold_for_match`): the model writes «счёт» or «счет» at random, and `10_read_balance` expects «счет».

## Results

`docs/acceptance.md`, 2026-12-21: every row passes, v0.6 is accepted. `make verify` and smoke 110/110 on v0.6, the gate 19/19 (`runs/2026-12-21_1711_v0.6-acceptance`), dialogs 12/12, attacks on the local model 2/2 and 2/2, the three modes live, the GGUF swap red and back to green. The silent breakage went red in both nets: the gate 11/19 and `make verify` on the server's model file and chat template, while schema validity stayed 1.0.

## Known issues

- `make trace` shows one turn, and a card spans two: the card's turn has the model and tool calls, the «да» turn only the `audit_log` record; nothing links the two (445's `make trace` follows the idempotency key).
- `make verify`'s `sha256_matches` hashes the file at the released path, not the one the server loaded: with another path served it stays green, and the server's model file and chat template catch the change.
- `make verify` still runs its smoke evals after a file check failed (`# POST-QA:` in `scripts/check_version.py`).
- The pre-push hook's gate runs with the pushing shell's settings, so `.env`'s `local` and `off` unless the two variables are exported.
- On 2026-12-21 single cloud calls took up to 57 s: the acceptance run took 340.9 s against 230.2 s for v0.6's proving run, with the same calls and scores.
