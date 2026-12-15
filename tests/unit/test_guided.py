"""Guided chat when the model server rejects the schema, with LiteLLM's call stubbed."""
import asyncio
from types import SimpleNamespace
from typing import Any

import litellm
import pytest
from litellm.exceptions import BadRequestError

from inference import guided

SCHEMA = {"type": "object", "properties": {"track": {"type": "string"}}, "required": ["track"]}


def test_rejected_schema_moves_into_the_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    # Every request the function sends to LiteLLM, in order.
    requests: list[dict[str, Any]] = []

    async def answer(**request: Any) -> SimpleNamespace:
        """A model server that answers 400 to a schema and fenced JSON to a plain request."""
        requests.append(request)
        if "response_format" in request:
            raise BadRequestError("response_format is not supported", model="stub", llm_provider="openai")
        # Only the fields the function reads: choices[0].message.content.
        message = SimpleNamespace(content='```json\n{"track": "kb"}\n```')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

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
