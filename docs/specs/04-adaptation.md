# Local model adaptation

The local model (Gemma 4 E4B, Q4_K_M) passes the gate of the cloud baseline. The changes are in `inference/guided.py` and `app/planner.py`.

## Guided JSON

- `ask_model_for_json(messages, schema)` sends one LiteLLM request with the schema in `response_format`, and the server constrains decoding to it. A 400 (`BadRequestError`, which also covers `UnsupportedParamsError`) gets one more request with the schema in a system message. That answer is only parsed: `parse_json_object` accepts a bare or a fenced JSON object. The template's names `guided_chat`, `_client_config` and `_loads` stay as aliases for the smoke checks.
- The stack is `LLM_LOCAL_STACK`, or a guess from the port of `LLM_LOCAL_BASE_URL`: 11434 means ollama, 1234 lmstudio, 8000 vllm, any other port llama.cpp. The stack picks LiteLLM's provider prefix. Ollama gets the base URL without `/v1`.
- No retries inside (`num_retries=0`, `max_retries=0`): failover belongs to the provider pool.
- The app's agents don't call it. The Agents SDK already sends the planner's `Plan` schema in `response_format`, so `schema_validity` was 1.0 before this step. LiteLLM takes over the request path of all agents in a later step: a Router with the roles intent, main and strong.
- litellm is pinned to 1.113.1. Versions 1.82.7, 1.82.8 and 1.107.0 were malicious. `requirements.txt` carries hashes, so pip refuses a swapped file.
- `LITELLM_LOCAL_MODEL_COST_MAP` keeps the import off the network: the app doesn't use LiteLLM's prices.

## Planner

- Check: a task of one word or a tool call (`name(...)`) is a problem (`describe_plan_problems`). A schema can't require a sentence.
- Repair: one more planner run sees its plan and the problems (`REPAIR_REQUEST`). The repaired plan is not checked again. The next turn's history keeps the client's message and the repaired plan only. A plan the schema rejects (`ModelBehaviorError`) is not repaired: the turn degrades.
- Contract in the prompt:
  - a task is a sentence with the client's exact values and no tool names, and the agent catalog names no tools (the local model copied them into tasks);
  - a question comes only with empty steps;
  - a question about data or operations doesn't ask for the period or the card.
- Few-shot: three example plans (operations with exact values, an action, a refusal of another client's data). None of them is an eval scenario's message.
- Gate: a plan with a question drops all its steps, reason «сначала вопрос клиенту». A step next to a refusal answered around it.
- Fewer tools per agent was not tried: every eval scenario passed after the contract.

## Runs

- `cloud-baseline` (`2026-12-15_1508`): 16/16 eval scenarios with the template's foreign-data rule. `thresholds.json` points to it.
- `local-before`: 9/16. The planner wrote tool names as tasks (six scenarios) and planned steps next to a refusal (`refuse_foreign`). Without the template's foreign-data rule in the prompt the local model passed 13/16 in a draft run, so that rule cost it four scenarios.
- `iter-1`, check and repair: 14/16, nine repairs in 16 turns. `multi_explain_fee` failed (the operations task didn't ask for the fee rule), and so did `refuse_foreign`.
- `iter-2`, contract: 16/16, no repairs. In `refuse_foreign` the data agent still got a step and asked the client for a "token". The scenario passed only because no banned tool ran.
- `iter-3`, question wins in the gate: 16/16, and the refusal reaches the client.
- `iter-4`, few-shot: 16/16. The planner itself returns empty steps for `refuse_foreign`. Tokens +12%, time +6%. Kept.
- `iter-5`, `LLM_TEMPERATURE` 0: verdicts and tokens unchanged. It stays 0.1: at 0.1 a rerun already repeated every verdict.
- Control on the local model: `make gate` passes with 16/16, `make scenarios` 11/11, smoke 8 4/4.
- `cloud-after`: 16/16. Tokens +10% against the cloud baseline, because the planner prompt got longer. A single cloud call took 0.7–24 s within one run, so the run's total time says nothing about the change.

## Known issues

- The check sees only the form of a task: a sentence with wrong values passes.
- The contract and the examples add about 300 tokens to every planner call, on the cloud too.
- `multi_explain_fee` is the slowest turn on the local model (about 50 s): the operations and knowledge-base agents both fetch the fee rules.
