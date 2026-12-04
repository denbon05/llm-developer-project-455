"""Failover between model providers, with stub HTTP answers instead of model servers."""
import asyncio
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from agents import Agent
from openai import APIStatusError, AsyncOpenAI

from inference import providers

ANSWER = {
    "id": "1", "object": "chat.completion", "created": 0, "model": "stub",
    "choices": [{"index": 0, "finish_reason": "stop",
                 "message": {"role": "assistant", "content": "ok"}}],
}


class StubServer:
    """A model server that answers with its current status, or is down (None)."""

    def __init__(self, status: int | None = 200) -> None:
        self.status = status

    def respond(self, request: httpx2.Request) -> httpx2.Response:
        if self.status is None:
            raise httpx2.ConnectError("connection refused", request=request)
        return httpx2.Response(self.status, json=ANSWER if self.status == 200 else {})

    def build_provider(self, name: str) -> providers.Provider:
        http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(self.respond))
        client = AsyncOpenAI(
            base_url="http://stub/v1", api_key="none", max_retries=0, http_client=http_client
        )
        return providers.Provider(name=name, model="stub", client=client)


@pytest.fixture(name="local_server")
def create_local_server() -> StubServer:
    return StubServer()


@pytest.fixture(name="model_providers", autouse=True)
def set_up_model_providers(local_server: StubServer) -> Iterator[list[providers.Provider]]:
    """Set up a local and a cloud provider; the cloud always answers."""
    providers.PROVIDERS[:] = [
        local_server.build_provider("local"), StubServer().build_provider("cloud")
    ]
    providers.TRACE_PROVIDERS.clear()
    yield providers.PROVIDERS
    providers.PROVIDERS.clear()


def get_answering_provider(trace_id: str) -> str:
    """Run an agent and return the name of the provider that answered."""
    _, provider = asyncio.run(providers.run(Agent(name="stub"), "hi", trace_id=trace_id))
    return provider.name


@pytest.mark.parametrize("status", [429, 503, None])
def test_failed_provider_hands_over(local_server: StubServer, status: int | None) -> None:
    local_server.status = status
    assert get_answering_provider("turn") == "cloud"


def test_gemini_gets_a_signature_on_unsigned_tool_calls() -> None:
    local_call: Any = {"type": "function_call", "provider_data": {"model": "gemma"}}
    gemini_call: Any = {"type": "function_call", "provider_data": {"thought_signature": "own"}}
    signed_calls: list[Any] = providers.sign_tool_calls_for_gemini([local_call, gemini_call])
    signatures = [call["provider_data"]["thought_signature"] for call in signed_calls]
    assert signatures == [providers.GEMINI_PLACEHOLDER_SIGNATURE, "own"]


def test_rejected_request_is_not_repeated_elsewhere(local_server: StubServer) -> None:
    local_server.status = 401
    with pytest.raises(APIStatusError):
        get_answering_provider("turn")


def test_turn_stays_on_the_provider_that_answered(
    local_server: StubServer, model_providers: list[providers.Provider]
) -> None:
    local_server.status = 503
    get_answering_provider("first turn")
    local_server.status = 200
    model_providers[0].cooldown_until = 0.0
    assert get_answering_provider("first turn") == "cloud"
    assert get_answering_provider("second turn") == "local"
