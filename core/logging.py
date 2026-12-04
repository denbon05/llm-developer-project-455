"""Structured console logging: one line per step of a turn."""
from functools import cache

import structlog

from core import config

# The longest text a debug line shows: knowledge base articles are long.
DEBUG_TEXT_MAX_CHARS = 2000


@cache
def configure_logging() -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="%H:%M:%S", utc=False),
            structlog.dev.ConsoleRenderer(pad_event_to=0, pad_level=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(config.LOG_LEVEL),
    )


def get_logger(name: str) -> structlog.typing.FilteringBoundLogger:
    """Return a logger whose lines carry `name`."""
    configure_logging()
    return structlog.get_logger(logger_name=name)


def shorten_for_log(value: object) -> str:
    """Return the value as text, cut to DEBUG_TEXT_MAX_CHARS and marked if it was cut."""
    text = str(value)
    if len(text) <= DEBUG_TEXT_MAX_CHARS:
        return text
    return f"{text[:DEBUG_TEXT_MAX_CHARS]}… [{len(text)} chars]"
