# Request routing

Before a turn's first model call the message gets a track, and the track picks the provider: `simple_read`, `kb` and `action` go to the local model, `complex` to the cloud (`PROVIDER_BY_TRACK` in `inference/router.py`). `ROUTING_MODE` picks how the track is chosen: `off` (no track, the pool's order), `rule`, `prompt`.

## Tracks

- `TRACK_PROMPT` in `inference/router.py` defines the four tracks; the held-out labels were written from the same definitions, so change them in one place.
- The tracks are the `Track` enum. Priority when several match: `action > complex > kb > simple_read`, the order of its members. The template's hint was `action > kb > complex`; kb words (terms, fee, rate) are in most bank questions, so `complex` would rarely win.
- Several questions in one message are `complex`, two lookups included: `read_whoami` («Кто я и какие у меня есть услуги в банке?») is labelled `complex`.

## Choosing the track

- `RULES_BY_TRACK`: Russian regular expressions and one predicate per track (`# I18N:`). `find_matching_tracks` returns every track with a matching rule, in priority order. «Лимит» as the card's name is renamed before matching, so it doesn't read as a limit.
- `choose_track_by_rules`: the first match, `simple_read` when none match (template name `classify`). `simple_read` has no rules of its own.
- `ask_model_for_track`: the local model through `inference.guided` with the schema `{track: enum}`, at most `MODEL_TIMEOUT_SEC` (5 s) and `MODEL_MAX_TOKENS` (32); raises on a failed or late call and on an unknown track. A track takes about 14 tokens, so an answer cut at the limit means the model started reasoning, which it does on hard requests: the track is `complex`.
- `choose_track_with_model`: `ask_model_for_track`, and the rules' track on any error (template name `classify_with_model`).
- The cascade (sure rules, otherwise the model) lives in `evals/routing_check.py` only, with its test `find_decisive_track` and the words of a plain lookup (`SIMPLE_READ_PATTERNS`): the rules are sure when one track matches, `simple_read` only when nothing else does. `ROUTING_MODE` has no value for it.
- `choose_track_in_mode(message, *, mode)`: the one place that maps `rule` and `prompt` to a choice; `off` stops before it. `setup_model_providers` refuses an unknown `ROUTING_MODE` at startup.
- The model in `prompt` is the local chat model (`LLM_LOCAL_*`), not a separate small one. A role for a small router model comes with the LiteLLM Router after QA.

## Pinning a turn

- `route_turn_by_track(trace_id, message)` in `inference/providers.py` (template name `route_turn`, now async) puts the track's provider into `TRACE_PROVIDERS`, so `order_providers` asks it first for every model call of the turn: planner, agents, editor. Failover is unchanged: a failing provider cools down and the other one answers.
- The next message gets its own track. History goes to the planner as before, whoever wrote it.
- The pin is an entry in `TRACE_PROVIDERS`, removed when the turn ends (`app/main.py`). It lives in the app process's memory: that holds while a turn runs in one process, agents in other processes would need a shared store with expiry.
- `off`, or a track whose provider isn't in the pool, pins nothing. `off` returns before choosing a track and logs nothing; every other turn logs `turn_routed` with mode, track and provider.
- The orchestrator calls it after the input guardrail and after the live-card branch: an unsafe message never reaches a model, and «да»/«нет» to a card needs no routing call. A routing error is logged as `routing_failed` and the turn goes by the pool's order.
- Routing changes anything only with both providers in the pool: `LLM_PROVIDER_ORDER=local,cloud`. `scripts/up.sh` passes an exported `ROUTING_MODE` to the panes.

## Measuring

- `evals/routing/`: `seen.json` and `held_out.json`, each with `cases` of `text` and `track`. Every rule has at least one seen phrase. Held-out phrases were written by an agent that saw the track definitions but not the rules, and by the developer after the rules were written; the rules are never tuned on them. `held_out.json` only grows: a phrase used to change the rules or the prompt moves to `seen.json` in the same commit, so the move shows in review.
- `python -m evals.routing_check [--modes rule prompt cascade]` adds the eval scenarios' messages with `expect.track` to the seen phrases, counts phrases that are the same for the rules (`prepare_for_patterns`) once, refuses unknown labels, and prints per mode: track and provider accuracy on seen and held-out phrases, model calls, failed model calls, median time per phrase, and the misses. A failed model call is a miss, with no fallback. `rule` needs no model server.
- Eval scenarios: every one has `expect.track`. The runner (template code) asks the router in its own `ROUTING_MODE`: the rules for `rule`, the model for `prompt`. `routing_accuracy` is in the metrics and the chosen track in the report's «трек» column. With `off` no turn is routed, so the runner counts no track: no `routing_accuracy`, no «трек» column.
- Class `complex` (`complex_compare_cards`, `complex_spending_advice`, `complex_limit_and_overrun`), plus `multi_explain_fee` and `read_whoami` labelled `complex`: without them a routed run sends nothing to the cloud.

## Results

`routing_check`, local model v0.2. Held-out phrases are the fair comparison: the seen ones were written with the rules. Provider accuracy is what routing changes for the client.

- 2026-12-18, 86 phrases (54 seen, 32 held-out), after an independent review of the rules, 5 s model timeout: `rule` providers 54/54 and 30/32; `prompt` 48/54 and 29/32, 2 calls past the timeout; cascade 53/54 and 29/32. The review dropped `ретро` and `архивн`, written for one scenario's message, which costs one held-out phrase. `rule` was chosen then.
- 2026-12-19, five held-out phrases from the developer, all `complex`: long requests for an analysis or a calculation. `rule` caught one («выгодней»): providers 31/37 on held-out; `prompt` 33/37 with 3 calls past the timeout.
- The late calls: Gemma 4 E4B writes a «Thinking Process» of 276–350 tokens (10–13 s) on hard phrases although llama-server runs with `--reasoning off`; llama.cpp puts it into `reasoning_content`. With `MODEL_MAX_TOKENS` the call stops in about 1.2 s and gives `complex`. In two runs the model reasoned on the same 2 phrases, both held-out `complex`, and on none of the seen ones.
- With that and one example of two questions in `TRACK_PROMPT`, two runs: `prompt` providers 49/54 and 36/37, then 49/54 and 37/37, no failed call, median 0.54 s a phrase; `rule` 54/54 and 31/37; cascade 53/54 and 30/37.
- A review found three examples of `TRACK_PROMPT` worded like held-out phrases («что выгоднее: … или …», «сколько я потратил на … и …», «какой дневной лимит…»). Reworded, two runs gave the same: 49/54 and 37/37, then 49/54 and 36/37.
- Chosen: `prompt`, with the rules' track when the model call fails. On held-out phrases it sends 36–37 of 37 to the right provider against 31 for the rules, for about 0.5 s on top of a local turn of 9–30 s. The rules miss requests that use no word of their lists. The cascade is worse than the rules alone: their misses are phrases where exactly one track's rules match, which the cascade takes as sure.
- `prompt` misses on seen phrases: two lookups in one message («Кто я и какие у меня есть услуги в банке?», «Какой у меня баланс и сколько я потратила в сентябре?»), a fee or a charge to explain («Почему списали 590 рублей за обслуживание карты?», «что за списание 399 рублей»), advice on a card. `read_whoami` and `multi_explain_fee` therefore run on the local model in a routed eval run.
- `rule` misses on held-out phrases: a wish without an infinitive («хочу чтобы вы заблокировали»), a card named without digits («по карте всё про»), a product name without a kb word («карту Ретро»), «почему?» after the facts, «составь план», requests for a calculation or a trend.
- The held-out labels and the model's prompt come from the same track definitions.

Eval scenarios, 19 of them, 5 with `expect.track` `complex`, local model v0.2, 2026-12-19:

- `local-only` (`LLM_PROVIDER_ORDER=local`, routing off): 19/19, 56 local calls, 306.6 s.
- `v0.4-hybrid` (`local,cloud`, `prompt`): 19/19, `routing_accuracy` 0.89, 44 local and 11 cloud calls, 229.0 s. The two misses are the seen ones above: `read_whoami` went `simple_read` and `multi_explain_fee` `kb`, so both ran on the local model and passed there. The other three `complex` scenarios ran on the cloud in 6–12 s each, against 23–33 s on the local model alone.
- Released as v0.4, a candidate: see `docs/versions.md`.

## Known issues

- The eval scenarios check tools and outcome, not how good an answer is: «the local model passes complex scenarios» means it calls the right tools and answers.
- The turn's id comes from `session.trace_id`, as in the template's events: two turns at once in one session would share it, and the first to end would drop the other's pin. The web chat blocks input while a turn runs.
- Since step 9 `prompt` asks the local model only while its server answers the degradation probe and is in `LLM_PROVIDER_ORDER`, otherwise the rules choose (`docs/specs/09-hybrid.md`). A server that answers the probe but cools down in the pool is still asked.
- The track comes from the current message alone: «а по второй?» after a request about card 4417 has no rule and goes `simple_read`.
- `versions.json` doesn't record `ROUTING_MODE`; a release names it only in `--notes`, so verify and rollback can't restore it (`# POST-QA:` in `scripts/release.py`).
- The runner reads `ROUTING_MODE` from its own shell, the app from its panes: when they differ, `routing_accuracy` describes routing that didn't happen.
- The local model may reason on any request despite `--reasoning off` (see Results); that slows the app's other local calls too, not only routing.
- «Reasoning means `complex`» rests on 2 phrases. A plain request the model reasons about goes to the cloud; fresh held-out phrases would show how often.
- `prompt` is not deterministic (`LLM_TEMPERATURE`, 0.1 by default): two runs differed on one held-out phrase, «какая комисия была у моего последнего перевода?» went `complex` once.
