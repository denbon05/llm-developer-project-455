"""Failover between model providers, with stub HTTP answers instead of model servers."""
import asyncio
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from agents import Agent
from openai import APIStatusError, AsyncOpenAI

from inference import providers, router
from inference.anonymizer import MaskedAsyncOpenAI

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
        """Answer the request as the server's status says."""
        if self.status is None:
            raise httpx2.ConnectError("connection refused", request=request)
        return httpx2.Response(self.status, json=ANSWER if self.status == 200 else {})

    def build_provider(self, name: str) -> providers.Provider:
        """Return a provider that sends its requests to this server."""
        http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(self.respond))
        client = AsyncOpenAI(
            base_url="http://stub/v1", api_key="none", max_retries=0, http_client=http_client
        )
        return providers.Provider(name=name, model="stub", client=client)


@pytest.fixture(name="local_server")
def create_local_server() -> StubServer:
    """Return a local model server that answers until a test changes its status."""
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
    """A rate limit, an overload or a dead server passes the request to the next provider."""
    local_server.status = status
    assert get_answering_provider("turn") == "cloud"


def test_gemini_gets_a_signature_on_unsigned_tool_calls() -> None:
    """Tool calls another model wrote get a placeholder signature; Gemini's own keep theirs."""
    local_call: Any = {"type": "function_call", "provider_data": {"model": "gemma"}}
    gemini_call: Any = {"type": "function_call", "provider_data": {"thought_signature": "own"}}
    signed_calls: list[Any] = providers.sign_tool_calls_for_gemini([local_call, gemini_call])
    signatures = [call["provider_data"]["thought_signature"] for call in signed_calls]
    assert signatures == [providers.GEMINI_PLACEHOLDER_SIGNATURE, "own"]


def test_rejected_request_is_not_repeated_elsewhere(local_server: StubServer) -> None:
    """A request the provider refuses as wrong, such as a bad key, fails instead of moving on."""
    local_server.status = 401
    with pytest.raises(APIStatusError):
        get_answering_provider("turn")


def test_turn_stays_on_the_provider_that_answered(
    local_server: StubServer, model_providers: list[providers.Provider]
) -> None:
    """A turn keeps the provider that took it over; the next turn starts from the pool's order."""
    local_server.status = 503
    get_answering_provider("first turn")
    local_server.status = 200
    model_providers[0].cooldown_until = 0.0
    assert get_answering_provider("first turn") == "cloud"
    assert get_answering_provider("second turn") == "local"


# I18N: the message is Russian, like the routing rules; its track is complex.
COMPLEX_MESSAGE = "Сравни мои карты и посоветуй, какой платить"


@pytest.mark.parametrize(("routing_mode", "live_provider_names", "provider_name"), [
    ("rule", ["local", "cloud"], "cloud"),
    ("off", ["local", "cloud"], "local"),
    # The cloud is down: the complex turn starts on the local model.
    ("rule", ["local"], "local"),
])
def test_turn_goes_to_its_track_provider(
    monkeypatch: pytest.MonkeyPatch, routing_mode: str, live_provider_names: list[str], provider_name: str
) -> None:
    """A routed turn goes to its track's provider, or to a live one when that is down; unrouted, to the first in PROVIDERS."""
    monkeypatch.setenv("ROUTING_MODE", routing_mode)
    asyncio.run(providers.route_turn_by_track("turn", COMPLEX_MESSAGE, live_provider_names=live_provider_names))
    assert get_answering_provider("turn") == provider_name


@pytest.mark.parametrize(("live_provider_names", "track"), [
    (["local", "cloud"], router.Track.SIMPLE_READ),
    (["cloud"], router.Track.COMPLEX),
])
def test_rules_route_without_the_local_server(
    monkeypatch: pytest.MonkeyPatch, live_provider_names: list[str], track: router.Track
) -> None:
    """ROUTING_MODE=prompt asks the local model for the track only while its server answers."""
    async def answer_simple_read(messages: list[dict], schema: dict, *, max_tokens: int | None = None) -> dict:
        """Answer as a routing model that takes every message for a lookup."""
        return {"track": "simple_read"}

    monkeypatch.setattr(router, "ask_model_for_json", answer_simple_read)
    monkeypatch.setenv("ROUTING_MODE", "prompt")
    routed_track = asyncio.run(
        providers.route_turn_by_track("turn", COMPLEX_MESSAGE, live_provider_names=live_provider_names)
    )
    assert routed_track == track


@pytest.mark.parametrize(("anonymize_cloud", "masked_provider_names"), [("1", ["cloud"]), ("0", [])])
def test_only_the_cloud_gets_masked_requests(
    monkeypatch: pytest.MonkeyPatch, anonymize_cloud: str, masked_provider_names: list[str]
) -> None:
    """The cloud's client masks personal data unless ANONYMIZE_CLOUD=0; the local one never does."""
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "local,cloud")
    monkeypatch.setenv("ROUTING_MODE", "off")
    monkeypatch.setenv("ANONYMIZE_CLOUD", anonymize_cloud)
    for name in ("LOCAL", "CLOUD"):
        monkeypatch.setenv(f"LLM_{name}_BASE_URL", "http://stub/v1")
        monkeypatch.setenv(f"LLM_{name}_MODEL", "stub")
        # The OpenAI client refuses an empty key, and CI has no .env to fill it.
        monkeypatch.setenv(f"LLM_{name}_API_KEY", "none")
    model_providers = providers.setup_model_providers()
    assert [provider.name for provider in model_providers
            if isinstance(provider.client, MaskedAsyncOpenAI)] == masked_provider_names
