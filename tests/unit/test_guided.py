"""Guided chat when the model server rejects the schema or cuts the answer, with LiteLLM's call stubbed."""
import asyncio
from types import SimpleNamespace
from typing import Any

import litellm
import pytest
from litellm.exceptions import BadRequestError

from inference import guided

SCHEMA = {"type": "object", "properties": {"track": {"type": "string"}}, "required": ["track"]}


def test_rejected_schema_moves_into_the_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the server rejects the schema, the request is repeated with the schema in a system message."""
    # Every request the function sends to LiteLLM, in order.
    requests: list[dict[str, Any]] = []

    async def answer(**request: Any) -> SimpleNamespace:
        """A model server that answers 400 to a schema and fenced JSON to a plain request."""
        requests.append(request)
        if "response_format" in request:
            raise BadRequestError("response_format is not supported", model="stub", llm_provider="openai")
        # Only the fields the function reads: the first choice's message and finish_reason.
        message = SimpleNamespace(content='```json\n{"track": "kb"}\n```')
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])

    # The function reaches LiteLLM through acompletion, so no server is needed.
    monkeypatch.setattr(litellm, "acompletion", answer)
    messages = [{"role": "user", "content": "какие условия по кредиту?"}]

    # The second answer is parsed without its ```json fence.
    assert asyncio.run(guided.ask_model_for_json(messages, SCHEMA)) == {"track": "kb"}
    # The second request puts the schema into a system message before the
    # client's messages, which stay as they were.
    schema_prompt = requests[1]["messages"][0]
    assert schema_prompt["role"] == "system" and '"track"' in schema_prompt["content"]
    assert requests[1]["messages"][1:] == messages


def test_answer_cut_at_the_token_limit_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """An answer the server stopped at max_tokens raises AnswerCutOffError, not a JSON error."""
    async def answer(**request: Any) -> SimpleNamespace:
        """A model server that runs out of tokens before the JSON starts."""
        message = SimpleNamespace(content="")
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="length")])

    monkeypatch.setattr(litellm, "acompletion", answer)
    with pytest.raises(guided.AnswerCutOffError):
        asyncio.run(guided.ask_model_for_json([{"role": "user", "content": "hi"}], SCHEMA, max_tokens=32))
