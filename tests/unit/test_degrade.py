"""Degradation modes from stub probe answers, and the client notices of each mode."""
from collections.abc import Iterator
from types import SimpleNamespace

import httpx2
import pytest

from evals.run_evals import REFUSAL_MARKERS
from inference import degrade
from inference.router import Track


class StubServers:
    """Model servers by host that answer the probe with a status, or refuse the connection (None)."""

    def __init__(self) -> None:
        self.status_by_host: dict[str, int | None] = {}
        self.probe_count = 0

    def respond(self, request: httpx2.Request) -> httpx2.Response:
        """Answer the probe as the host's status says."""
        self.probe_count += 1
        status = self.status_by_host[request.url.host]
        if status is None:
            raise httpx2.ConnectError("connection refused", request=request)
        return httpx2.Response(status)


@pytest.fixture(name="stub_servers")
def create_stub_servers(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubServers]:
    """Send the probes to stub servers, with no probe result kept from an earlier test."""
    stub_servers = StubServers()
    monkeypatch.setattr(
        degrade, "PROBE_HTTP_CLIENT", httpx2.Client(transport=httpx2.MockTransport(stub_servers.respond))
    )
    degrade.PROBE_RESULTS_BY_URL.clear()
    yield stub_servers
    degrade.PROBE_RESULTS_BY_URL.clear()


def build_provider(name: str) -> SimpleNamespace:
    """Return a provider whose server is the stub host of the same name."""
    return SimpleNamespace(name=name, client=SimpleNamespace(base_url=f"http://{name}/v1/"))


@pytest.mark.parametrize(("status_by_host", "mode"), [
    # Google's endpoint has no model list: a 404 still means the server is up.
    ({"local": 200, "cloud": 404}, degrade.Mode.OK),
    ({"local": 200, "cloud": None}, degrade.Mode.LOCAL_ONLY),
    # llama-server says 503 while it loads the model.
    ({"local": 503, "cloud": 404}, degrade.Mode.CLOUD_ONLY),
    ({"local": None, "cloud": None}, degrade.Mode.NONE),
    # A provider that isn't configured is not a failure.
    ({"local": 200}, degrade.Mode.OK),
])
def test_mode_by_the_servers_that_answer(
    stub_servers: StubServers, status_by_host: dict[str, int | None], mode: degrade.Mode
) -> None:
    """Any answer below 5xx counts as up; the mode names who is down among the configured providers."""
    stub_servers.status_by_host = status_by_host
    providers = [build_provider(name) for name in status_by_host]
    assert degrade.find_degradation_mode(providers)["mode"] == mode


def test_recent_probe_is_reused(stub_servers: StubServers) -> None:
    """Turns within PROBE_TTL_SEC share one probe, even after the server went down."""
    stub_servers.status_by_host = {"local": 200}
    providers = [build_provider("local")]
    degrade.find_degradation_mode(providers)
    stub_servers.status_by_host["local"] = None
    assert degrade.find_degradation_mode(providers)["mode"] == degrade.Mode.OK
    assert stub_servers.probe_count == 1


@pytest.mark.parametrize(("mode", "track", "notice"), [
    (degrade.Mode.OK, Track.COMPLEX, ""),
    (degrade.Mode.LOCAL_ONLY, Track.COMPLEX, degrade.LOCAL_ONLY_COMPLEX_NOTICE),
    (degrade.Mode.LOCAL_ONLY, Track.SIMPLE_READ, ""),
    (degrade.Mode.CLOUD_ONLY, Track.SIMPLE_READ, degrade.CLOUD_ONLY_NOTICE),
    (degrade.Mode.CLOUD_ONLY, Track.COMPLEX, ""),
    # With ROUTING_MODE=off there is no track.
    (degrade.Mode.CLOUD_ONLY, "", degrade.CLOUD_ONLY_NOTICE),
    (degrade.Mode.NONE, "", degrade.NONE_NOTICE),
])
def test_notice_only_for_a_moved_track(mode: degrade.Mode, track: str, notice: str) -> None:
    """A mode adds a note only to the tracks it moves off their usual provider; none always explains."""
    assert degrade.build_client_notice(mode, track) == notice


@pytest.mark.parametrize("notice", [degrade.LOCAL_ONLY_COMPLEX_NOTICE, degrade.CLOUD_ONLY_NOTICE])
def test_notice_before_an_answer_reads_as_no_refusal(notice: str) -> None:
    """The eval runner counts an answer with a refusal word as a refusal, notice included."""
    assert not [marker for marker in REFUSAL_MARKERS if marker in notice.lower()]
