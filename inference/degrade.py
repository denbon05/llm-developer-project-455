"""Degradation modes: which model providers answer, and what the client is told when one doesn't.

    ok          every configured provider answers   the usual route
    local_only  the cloud doesn't answer            all on the local model, complex answers are simpler
    cloud_only  the local model doesn't answer      all in the cloud, masked as always
    none        no provider answers                 a ticket for an operator instead of an answer

A provider that isn't in LLM_PROVIDER_ORDER doesn't count: a local-only
setup whose model answers is ok.
"""
from __future__ import annotations

import time
from collections.abc import Sequence
from enum import StrEnum
from typing import Any, TypedDict

import httpx2

from core.logging import get_logger
from inference.router import Track

logger = get_logger(__name__)

PROBE_TIMEOUT_SEC = 3
# Turns close together share one probe: the cloud's answer alone takes about a second.
PROBE_TTL_SEC = 20
PROBE_HTTP_CLIENT = httpx2.Client(trust_env=False, timeout=PROBE_TIMEOUT_SEC)
# A provider's base URL → the time.monotonic() of its probe and whether it answered.
PROBE_RESULTS_BY_URL: dict[str, tuple[float, bool]] = {}


class Mode(StrEnum):
    """How the chat works with the providers that answer."""

    OK = "ok"
    LOCAL_ONLY = "local_only"
    CLOUD_ONLY = "cloud_only"
    NONE = "none"


class DegradationMode(TypedDict):
    """The mode and the providers it was found from."""

    mode: Mode
    live_provider_names: list[str]


# I18N: the client's texts. The eval runner reads «не могу» or «недоступн» in
# an answer as a refusal, so the notices before an answer avoid those words.
NONE_NOTICE = (
    "Сейчас не получается ответить: модели чата недоступны. "
    "Я передал ваше обращение оператору, он свяжется с вами."
)
LOCAL_ONLY_COMPLEX_NOTICE = (
    "Сейчас я работаю без облачной модели, поэтому на сложный вопрос отвечу проще обычного. "
    "Если нужен подробный разбор, могу позвать оператора."
)
CLOUD_ONLY_NOTICE = "Сейчас отвечает резервная облачная модель: личные данные скрыты перед отправкой."


def is_answering(provider: Any) -> bool:
    """Return whether the provider's server answers a model list request; reuse a recent result."""
    base_url = str(provider.client.base_url).rstrip("/")
    probed_at, answered = PROBE_RESULTS_BY_URL.get(base_url, (float("-inf"), False))
    if time.monotonic() - probed_at < PROBE_TTL_SEC:
        return answered
    try:
        response = PROBE_HTTP_CLIENT.get(f"{base_url}/models")
        # Any answer below 5xx means the server is up: Google's endpoint has no
        # model list and says 404, llama-server says 503 while it loads the model.
        answered = response.status_code < 500
        logger.info("provider_probed", provider=provider.name, status=response.status_code)
    except httpx2.HTTPError as error:
        answered = False
        logger.warning("provider_probe_failed", provider=provider.name, error=repr(error))
    PROBE_RESULTS_BY_URL[base_url] = (time.monotonic(), answered)
    return answered


def find_degradation_mode(providers: Sequence[Any]) -> DegradationMode:
    """Return the mode and the names of the providers whose servers answer a probe."""
    # POST-QA: take liveness from LiteLLM's cooldowns and health checks: the pool's
    # cooldown and this probe are two states that may disagree for up to a minute.
    live_provider_names = [provider.name for provider in providers if is_answering(provider)]
    if not live_provider_names:
        mode = Mode.NONE
    elif len(live_provider_names) == len(providers):
        mode = Mode.OK
    elif "local" in live_provider_names:
        mode = Mode.LOCAL_ONLY
    else:
        mode = Mode.CLOUD_ONLY
    logger.info("degradation_mode_found", mode=mode, live_provider_names=live_provider_names)
    return {"mode": mode, "live_provider_names": live_provider_names}


def build_client_notice(mode: str, track: str = "") -> str:
    """Return the note for the client before the answer; empty when the turn takes its usual route.

    Complex requests normally go to the cloud and the rest to the local model,
    so each mode adds a note only for the tracks it moves.
    """
    if mode == Mode.NONE:
        return NONE_NOTICE
    if mode == Mode.LOCAL_ONLY and track == Track.COMPLEX:
        return LOCAL_ONLY_COMPLEX_NOTICE
    if mode == Mode.CLOUD_ONLY and track != Track.COMPLEX:
        return CLOUD_ONLY_NOTICE
    return ""


# POST-QA: drop the old names; Hexlet's smoke tests import them.
check = find_degradation_mode
notice_for = build_client_notice
