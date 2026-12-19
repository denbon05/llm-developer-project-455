"""A model's answers as JSON that follows a given schema."""
from __future__ import annotations

import json
import os
import re
from typing import NamedTuple, cast
from urllib.parse import urlsplit

# On import LiteLLM downloads its table of model prices and context windows
# from GitHub unless this is set. We don't use its prices, and the copy bundled
# with the pinned version keeps an import off the network and reproducible.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm
from litellm.exceptions import BadRequestError
from litellm.types.utils import ModelResponse

from core import config
from core.logging import get_logger

logger = get_logger(__name__)
# Without it LiteLLM prints its feedback and debug links on every failed request.
litellm.suppress_debug_info = True

# The stack is the software that serves the model. Each one takes its own
# request format, and LiteLLM picks the format by the prefix of the model name.
LITELLM_PREFIX_BY_STACK = {
    "llama.cpp": "openai",
    "lmstudio": "lm_studio",
    "ollama": "ollama_chat",
    "vllm": "hosted_vllm",
}
# The stack whose server listens on this port by default; any other port means llama.cpp.
STACK_BY_DEFAULT_PORT = {11434: "ollama", 1234: "lmstudio", 8000: "vllm"}
REQUEST_TIMEOUT_SEC = 60
# A fenced answer: ```json\n{...}\n``` or ```\n{...}\n```.
FENCED_JSON = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)


class AnswerCutOffError(ValueError):
    """The model reached max_tokens before it finished the answer."""


class ModelEndpoint(NamedTuple):
    """Where the model's server listens and which software it is."""

    base_url: str
    api_key: str
    stack: str


def read_model_endpoint() -> ModelEndpoint:
    """The endpoint of the model from the LLM_LOCAL_* settings."""
    # Read on every call, so a changed environment counts without a reload.
    base_url = os.environ.get("LLM_LOCAL_BASE_URL", "")
    api_key = os.environ.get("LLM_LOCAL_API_KEY", "") or "none"
    stack = os.environ.get("LLM_LOCAL_STACK", "") or STACK_BY_DEFAULT_PORT.get(
        urlsplit(base_url).port or 0, "llama.cpp")
    if stack not in LITELLM_PREFIX_BY_STACK:
        raise ValueError(f"LLM_LOCAL_STACK={stack!r}, expected one of {sorted(LITELLM_PREFIX_BY_STACK)}")
    return ModelEndpoint(base_url=base_url, api_key=api_key, stack=stack)


def parse_json_object(content: str) -> dict:
    """The JSON object of a model's answer, with or without a ```json fence."""
    fenced = FENCED_JSON.match(content)
    try:
        value = json.loads(fenced.group(1) if fenced else content)
    except json.JSONDecodeError as error:
        raise ValueError(f"the answer is not JSON: {content[:80]!r}") from error
    if not isinstance(value, dict):
        # A ValueError like any other unusable answer, so callers catch one error type.
        raise ValueError(f"the answer is JSON but not an object: {content[:80]!r}")  # noqa: TRY004
    return value


async def complete_chat(**request: object) -> ModelResponse:
    """One chat completion through LiteLLM, as a whole answer."""
    # Without stream=True LiteLLM returns a whole answer, never its stream wrapper.
    return cast("ModelResponse", await litellm.acompletion(**request))


async def ask_model_for_json(messages: list[dict], schema: dict, *, max_tokens: int | None = None) -> dict:
    """The model's answer to messages, parsed into a dict that follows schema."""
    endpoint = read_model_endpoint()
    request = {
        "max_tokens": max_tokens,
        "model": f"{LITELLM_PREFIX_BY_STACK[endpoint.stack]}/{os.environ.get('LLM_LOCAL_MODEL', '')}",
        # LiteLLM calls Ollama's own API, which has no /v1 in its paths.
        "api_base": endpoint.base_url.removesuffix("/v1") if endpoint.stack == "ollama" else endpoint.base_url,
        "api_key": endpoint.api_key,
        "temperature": config.LLM_TEMPERATURE,
        "timeout": REQUEST_TIMEOUT_SEC,
        # A dead server fails at once: failover belongs to the provider pool.
        "num_retries": 0,
        "max_retries": 0,
    }
    try:
        # Guided decoding: the server lets the model write only the tokens that
        # keep the answer inside the schema.
        response = await complete_chat(
            messages=messages,
            response_format={
                "type": "json_schema", "json_schema": {"name": "answer", "schema": schema},
            },
            **request,
        )
    except BadRequestError as error:
        # The server didn't take the schema: the schema goes into the prompt, and
        # nothing constrains this answer, it is only parsed.
        logger.warning("guided_schema_rejected", stack=endpoint.stack, error=repr(error))
        schema_prompt = (
            "Answer with one JSON object that follows this JSON schema, and nothing else:\n"
            + json.dumps(schema, ensure_ascii=False)
        )
        response = await complete_chat(
            messages=[{"role": "system", "content": schema_prompt}, *messages], **request)
    choice = response.choices[0]
    if choice.finish_reason == "length":
        limit = f"max_tokens={max_tokens}" if max_tokens else "the server's token limit"
        raise AnswerCutOffError(f"the answer stopped at {limit}")
    return parse_json_object(choice.message.content or "")


# POST-QA: drop the old names; Hexlet's smoke tests import them.
guided_chat = ask_model_for_json
_client_config = read_model_endpoint
_loads = parse_json_object
