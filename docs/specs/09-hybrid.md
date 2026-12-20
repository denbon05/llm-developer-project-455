# Hybrid mode and degradation

The local model serves the usual turns, the cloud gets the complex ones masked, and a provider that fails is a mode of the chat, not an error (`inference/degrade.py`). The mode contract for people is `docs/modes.md`.

## Hybrid route

- `LLM_PROVIDER_ORDER=local,cloud` and `ROUTING_MODE=prompt`, the mode step 7 chose. `.env` keeps `local` and `off`: export both for the stack and for eval runs.
- `router.PROVIDER_BY_TRACK` sends `complex` to the cloud and the rest to the local model. `llm_calls.provider` shows it per agent call: the complex turn of `data/dialogs/100_hybrid_route.yaml` ran planner, ops, kb and editor on the cloud, the read and kb dialogs on the local model (2026-12-20).

## Modes

- `find_degradation_mode(providers)` returns `{"mode", "live_provider_names"}`. `ok`: every configured provider answers; `local_only`: only the local one; `cloud_only`: only the cloud; `none`: no one. A provider missing from `LLM_PROVIDER_ORDER` is not a failure: a local-only setup whose server answers is `ok`.
- The probe is `GET <base_url>/models` with a `PROBE_TIMEOUT_SEC` of 3 s and no key. Any status below 500 counts as answering: Google's endpoint has no model list and says 404 in about 0.9 s, llama-server says 503 while it loads the model. A connection error or a timeout doesn't. llama-server answers `/models` in under a millisecond while its one slot generates (checked 2026-12-20): a busy local server counts as live.
- `PROBE_RESULTS_BY_URL` keeps each result for `PROBE_TTL_SEC`, 20 s: turns close together share one probe. The mode itself is not stored; each turn computes it from these results.
- The probe is synchronous because smoke 11 calls `check()` without `await`. The orchestrator runs it with `asyncio.to_thread`, so other sessions' turns don't wait on it.
- The pool's cooldown (step 2) is a separate state with its own clock (60 s): it decides where the next request goes, the probe decides the mode and the client's notice. Post-QA both come from LiteLLM (`# POST-QA:` in `find_degradation_mode`, backlog item 19).

## The turn

- `run_turn` order: input guardrail → live card (code only, works in every mode) → mode → routing → plan, agents, editor → output guardrail → reply with the notice before the answer.
- Mode `none` from the probe goes straight to the template's hook `_degrade_turn`: audit `escalated` with `mode=none; no model provider answers the probe`, `create_ticket` through the action MCP, the reply `NONE_NOTICE` plus «Тикет t_…». No model is asked, so it takes milliseconds even with hung servers. The hook also catches a model error that escapes the turn, as before.
- Before the hook, a card created in the failed turn is settled `denied`: the client sees a card only after the editor, and a later «да» must not carry out an action they never saw.
- `route_turn_by_track(trace_id, message, *, live_provider_names)`: with `ROUTING_MODE=prompt` and no live local server the rules choose the track (the routing model runs on the local server). When the track's provider doesn't answer, the turn is pinned to the first live one: a hung server would hold the first request for the full 60 s request timeout before failover.
- `build_client_notice(mode, track)` adds a note only to tracks the mode moves off their usual provider: `local_only` + `complex` → `LOCAL_ONLY_COMPLEX_NOTICE` (the local model answers as usual; the note says the answer is simpler); `cloud_only` + any other track, or no track → `CLOUD_ONLY_NOTICE`; `none` → `NONE_NOTICE`; otherwise `""`.
- The eval runner counts an answer containing one of its `REFUSAL_MARKERS` («не могу», «недоступн», …) as a refusal, the notice included. The notices before an answer avoid them; `test_notice_before_an_answer_reads_as_no_refusal` guards that. `NONE_NOTICE` says «недоступны»: it is no answer.
- `cloud_only` needs no switch for masking: the cloud's client masks unless `ANONYMIZE_CLOUD=0`, which is for baseline runs only.
- The hook logs a failed mode check (`degradation_mode_failed`) instead of swallowing it.

## Names

- `check` and `notice_for` are the template's names, which smoke 11 imports: aliases under `# POST-QA:` at the bottom of `inference/degrade.py`.

## Measuring

- `tests/unit/test_degrade.py`: the mode table through `find_degradation_mode` with a stub transport in place of `PROBE_HTTP_CLIENT`, the probe cache, the notice table, the refusal markers. `tests/unit/test_providers.py`: a dead track provider hands the turn to a live one; `prompt` asks the model only while the local server answers.
- Smoke 11: 5/5.
- Live failures, 2026-12-20, anna, `local,cloud`, `prompt`:
  - (a) llama-server stopped: `cloud_only`; «какой у меня баланс по счетам?» routed by the rules, pinned to the cloud, masked, answered with `CLOUD_ONLY_NOTICE`; the complex request («Проанализируй мои траты за сентябрь…») went to the cloud with `[NAME_1]` in a request, no notice.
  - (b) backend started with `LLM_CLOUD_BASE_URL=http://127.0.0.1:1/v1`: `local_only`; the balance answered locally without a notice, the complex request routed by the model, pinned to the local one, answered with `LOCAL_ONLY_COMPLEX_NOTICE`.
  - (c) both down: `NONE_NOTICE` with ticket `t_1232` in the same second, audit `escalated`, no `error` event.

## Results

- The runs per mode, their numbers and the mode contract are in `docs/modes.md`. Both `local_only` and `cloud_only` passed the whole eval set; the notices before an answer didn't change an outcome.
- Released as v0.6, stable: `runs/2026-12-20_1533_v0.6-hybrid` (`ok` mode), 19/19, 44 local and 11 cloud calls. See `docs/versions.md`.

## Known issues

- The probe checks that a server answers, not that it serves: a revoked cloud key or an exhausted quota answers the probe, the 401 doesn't fail over, and the turn ends in the hook's ticket although the local model works.
- The cooldown and the probe may disagree for up to a minute: during a burst of 429s the cloud cools down but answers the probe, so the mode stays `ok` and a complex turn answered locally gets no note.
- The probe runs per provider one after another: with both servers hung a turn waits up to 6 s every 20 s. The hook's own `degrade.check` (template code) runs on the event loop and probes again when a long turn outlived the cache.
- The hook says «модели чата недоступны» and opens «авария: оба провайдера недоступны» for any error that escapes the turn, a bug or a rejected request too.
- With `ROUTING_MODE=off` a turn has no track, so `local_only` adds no note to complex questions.
- `CLOUD_ONLY_NOTICE` says the data is hidden; with `ANONYMIZE_CLOUD=0` it isn't.
- `data/dialogs/10_read_balance.yaml` fails when the model writes «счёт»: the dialog runner lowercases but doesn't fold ё. Seen 2026-12-20 in `ok` mode, unrelated to the modes.
- The mode contract in `docs/modes.md` is checked by reading the labelled run's report; no script compares them.
