"""The masked cloud client in an agent run, with a stub HTTP server instead of the cloud."""
import asyncio
import json
from collections.abc import Iterator

import httpx2
import pytest
from agents import Agent, function_tool
from openai import AsyncOpenAI

from actions.contracts import normalize_phone
from inference import providers
from inference.anonymizer import MaskedAsyncOpenAI, Pseudonymizer

# I18N: a Russian message, like the name endings the masker knows.
CLIENT_MESSAGE = "Это Анна, смени мою почту на anna.new@example.ru"
MASKED_MESSAGE = "Это [NAME_1], смени мою почту на [EMAIL_1]"


class EchoServer:
    """A model server that calls a tool with the client's text, then answers with the tool's result."""

    def __init__(self) -> None:
        self.received_texts: list[str] = []

    def respond(self, request: httpx2.Request) -> httpx2.Response:
        """Answer the last message: a tool call for the client's, the text itself for a tool's."""
        last_message = json.loads(request.content)["messages"][-1]
        self.received_texts.append(last_message["content"])
        if last_message["role"] == "user":
            arguments = json.dumps({"text": last_message["content"]})
            answer = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "update_contacts", "arguments": arguments}}]}
        else:
            answer = {"role": "assistant", "content": last_message["content"]}
        return httpx2.Response(200, json={
            "id": "1", "object": "chat.completion", "created": 0, "model": "stub",
            "choices": [{"index": 0, "finish_reason": "stop", "message": answer}],
        })


@pytest.fixture(name="echo_server")
def create_echo_server() -> EchoServer:
    """Return a server that has received nothing yet."""
    return EchoServer()


@pytest.fixture(name="masked_client")
def create_masked_client(echo_server: EchoServer) -> MaskedAsyncOpenAI:
    """Return a masked client of the echo server; its client names are Анна's."""
    client = AsyncOpenAI(
        base_url="http://stub/v1", api_key="none", max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(echo_server.respond)),
    )
    return MaskedAsyncOpenAI(client, load_client_names=lambda: ["Анна"])


@pytest.fixture(name="masked_cloud_providers", autouse=True)
def set_up_masked_cloud_providers(masked_client: MaskedAsyncOpenAI) -> Iterator[list[providers.Provider]]:
    """Make the masked client the pool's only provider."""
    providers.PROVIDERS[:] = [providers.Provider(name="cloud", model="stub", client=masked_client)]
    yield providers.PROVIDERS
    providers.PROVIDERS.clear()


def test_tool_gets_values_the_cloud_never_saw(echo_server: EchoServer) -> None:
    """The cloud sees placeholders in the client's message and the tool's result; the tool and the client see values."""
    texts_given_to_tool = []

    @function_tool
    def update_contacts(text: str) -> str:
        texts_given_to_tool.append(text)
        return text

    result, _ = asyncio.run(providers.run(Agent(name="stub", tools=[update_contacts]), CLIENT_MESSAGE))
    assert echo_server.received_texts == [MASKED_MESSAGE, MASKED_MESSAGE]
    assert texts_given_to_tool == [CLIENT_MESSAGE]
    assert result.final_output == CLIENT_MESSAGE


@pytest.mark.parametrize(
    "phone", ["+7 916 123-45-67", "8 (916) 123 45 67", "79161234567", "916.123.45.67", "9161234567"]
)
def test_contacts_tool_takes_every_masked_phone(phone: str) -> None:
    """A model can't repair a number it doesn't see, so the tool accepts each form that gets masked."""
    assert Pseudonymizer([]).mask_text(phone) == "[PHONE_1]"
    assert normalize_phone(phone) == "+7 916 123-45-67"


def test_nothing_gets_past_the_masking(masked_client: MaskedAsyncOpenAI) -> None:
    """A copy with other options stays masked; another API of the client isn't reachable."""
    # The Agents SDK takes this copy when its own retries are on.
    assert isinstance(masked_client.with_options(max_retries=0), MaskedAsyncOpenAI)
    with pytest.raises(AttributeError):
        _ = masked_client.responses  # type: ignore[attr-defined]
