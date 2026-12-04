# Model providers

`inference/providers.py`. The rest of the app calls `setup_model_providers` (exported as `setup_pool`, the name Hexlet's tests import), `resolve` and `run` and never learns which provider answers.

- The app uses the providers of `LLM_PROVIDER_ORDER` that have a base URL and a model in `.env`. With none of them it doesn't start.
- Failover is per model request, not per agent run: a rerun would repeat tool calls and could create a second confirmation card.
- 429, 5xx, timeouts and connection errors move the request to the next provider and put the failed one on a cooldown (`LLM_FAILOVER_COOLDOWN_SEC`). Any other error is raised at once.
- A turn (`trace_id`) stays on the provider that answered it last, also after another provider's cooldown ends.
- When every provider is cooling down, all of them are tried again. Otherwise a lone provider, which measurements use, would refuse everything for a minute after one failure.
- Gemini answers 400 to a history whose tool calls carry no signature of its own. `sign_tool_calls_for_gemini` adds Google's placeholder signature to the calls other models made.
- `llm_calls` records the provider of the run's last answer.

## Cloud model

Gemini on Google's Agent Platform, through its OpenAI-compatible endpoint. The platform accepts an API key only in the `x-goog-api-key` header and answers 401 when `Authorization` is sent too, so every HTTP client that calls the cloud needs the `use_google_key_header` hook. Keys of AI Studio belong to another endpoint (`generativelanguage.googleapis.com`) and work without it.

## Local model

Gemma 4 E4B, Q4_K_M GGUF, served by `llama-server`: the release scripts launch only llama.cpp and check the sha256 of one GGUF file. LM Studio still serves the embeddings of the knowledge base search.

Start it with the flags of `scripts/launch_local.py` plus `--reasoning off`. With reasoning on, the same chat turns produced three to five times more tokens and took about three times longer. A release passes the flag as `--launch-args="--reasoning off"`.

## Logging

Log through `get_logger` of `core/logging.py`; every line of a turn carries its `trace_id`. Client texts, tool arguments and tool results go to debug only. `make api` runs at `LOG_LEVEL=DEBUG`, everything else at `WARNING`.

## Known issues

- With `--reasoning off` and a one-line system prompt, the local model answers a tool result with empty text. The app's agent prompts are longer and didn't trigger it in about 40 logged calls; the eval battery of step 3 should watch for empty answers.
- A 402 (the provider's credits ran out) is raised like a bad request and does not move the request to the next provider.
- A server that hangs instead of refusing the connection holds a request for `REQUEST_TIMEOUT_SEC` before it moves to the next provider.
- `TRACE_PROVIDERS` keeps one entry per turn until the next restart.
