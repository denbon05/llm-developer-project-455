# Degradation modes

The chat keeps answering when a model provider fails. Before each turn `inference/degrade.py` probes the configured providers (`GET <base_url>/models`, 3 s timeout, result reused for 20 s) and picks the mode. When the mode moves a turn off its usual provider, the reply starts with a note for the client.

| Mode | When | What the client gets |
| --- | --- | --- |
| `ok` | every configured provider answers | the usual route: `complex` in the cloud, masked; the rest on the local model |
| `local_only` | the cloud doesn't answer | everything on the local model; a `complex` answer starts with «Сейчас я работаю без облачной модели, поэтому на сложный вопрос отвечу проще обычного…» |
| `cloud_only` | the local model doesn't answer | everything in the cloud, masked as always (`ANONYMIZE_CLOUD=1`); an answer outside `complex` starts with «Сейчас отвечает резервная облачная модель: личные данные скрыты перед отправкой.» |
| `none` | no provider answers | no model is asked: a ticket for an operator through the action MCP, an `escalated` audit record, and «Сейчас не получается ответить: модели чата недоступны. Я передал ваше обращение оператору, он свяжется с вами. Тикет t_…» |

A confirmation card works in every mode: «да» and «нет» are handled by code, not a model. An `error` event in the chat's SSE stream is a defect in any mode.

## Mode contract

Which checks must pass in each mode. Outside `ok` the gate is not the criterion: the mode's list is.

- `ok`: `make gate` on the whole eval set (19 scenarios in `evals/scenarios`) and every dialog in `data/dialogs`, `100_hybrid_route` included.
- `local_only`: every scenario of the eval set reaches its expected outcome and tools; the three `complex` ones answer with the note. `100_hybrid_route` is left out: it expects the cloud.
- `cloud_only`: every scenario of the eval set, and `100_hybrid_route`.
- `none`: no scenario can pass. Required instead: the reply is `NONE_NOTICE` with a ticket number, the ticket is open in the action MCP, `audit_log` has `degrade` / `escalated` for the turn's `trace_id`, and the stream has no `error` event. «да» and «нет» to a card shown earlier are handled before the mode check and need no model.

## Putting the stack into a mode

Start from `ok`: `LLM_PROVIDER_ORDER=local,cloud ROUTING_MODE=prompt make up`. The backend logs the mode of each turn as `degradation_mode_found`.

- `local_only`: in the `api` pane press Ctrl-C, then run `LLM_CLOUD_BASE_URL=http://127.0.0.1:1/v1 make api`.
- `cloud_only`: press Ctrl-C in the `llm` pane; `make llm` there brings the model back.
- `none`: both.

An eval run reads the same variables for its manifest: export them in the runner's shell too, for example `LLM_PROVIDER_ORDER=local,cloud ROUTING_MODE=prompt LLM_CLOUD_BASE_URL=http://127.0.0.1:1/v1 make eval LABEL=local-only-mode`.

## Runs

2026-12-20, `local,cloud`, `ROUTING_MODE=prompt`, masking on, the v0.5 model:

- `runs/2026-12-20_1436_local-only-mode` (cloud down): 19/19, tool hit rate 1.0, 56 local calls, 68,968 tokens, 409.0 s. The same scenarios without routing took 306.6 s (`runs/2026-12-19_1127_local-only`) with the same number of calls; the three `complex` ones account for 70 s of the difference. One run each doesn't separate the routing model's call per turn from the spread between runs.
- `runs/2026-12-20_1438_cloud-only-mode` (local model down): 19/19, tool hit rate 1.0, 52 cloud calls, 64,787 tokens, 77.0 s; the rules chose every track, `routing_accuracy` 1.0.
- The `none` checks: a live turn as anna got ticket `t_1232` in the same second, with the audit record and no `error` event.
