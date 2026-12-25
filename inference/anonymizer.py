"""Masks personal data in requests to the cloud and restores it in the answers.

A request to the cloud carries placeholders instead of the client's data, and
the answer gets the values back before a tool runs or the client reads it:

    client      «Смени мою почту на anna.new@example.ru»
    cloud sees  «Смени мою почту на [EMAIL_1]»
    cloud calls prepare_contacts_update(email="[EMAIL_1]")
    tool gets   email="anna.new@example.ru"

This is pseudonymization: the placeholder stands for a value that only this
process can look up, and only while the request runs. A full card number is cut
to its last four digits instead and stays so: the action tools need nothing else.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import httpx2
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletion

from core.logging import get_logger, shorten_for_log
from services import store

logger = get_logger(__name__)

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# I18N: a Russian account number is 20 digits; EU accounts are IBANs.
# Before CARD_NUMBER: the first 16 digits of an account would read as a card.
ACCOUNT_NUMBER = re.compile(r"\b\d(?: ?\d){19}\b")
# Four groups of four, with the same separator or none.
CARD_NUMBER = re.compile(r"\b\d{4}([ -]?)\d{4}\1\d{4}\1\d{4}\b")
# A number copied from a document may have non-breaking spaces and long dashes.
PHONE_SEPARATOR = r"[ \u00a0()\-\u2010-\u2014]"
# I18N: the last seven digits as Russians split them: 123-45-67, 123.45.67 or
# 12-34-567. Amounts are split by thousands, and a dot next to another separator
# is an amount with a date: «900 000 01.10.26», «900 000 2026-10-01».
PHONE_LAST_DIGITS = (
    rf"(?:\d\d\d(?:{PHONE_SEPARATOR}*\d\d{PHONE_SEPARATOR}*\d\d|\.\d\d\.?\d\d)"
    rf"|\d\d{PHONE_SEPARATOR}+\d\d{PHONE_SEPARATOR}+\d\d\d)(?!\d|-\d\d-?\d\d)"
)
# I18N: Russian numbers have ten digits after the country code; EU numbers have
# other lengths. An area code in brackets has three to five of them, so any split
# is a phone there: «8 (495) 123-45-67», «8 (38822) 2-34-56».
PHONE_WITH_COUNTRY_CODE = re.compile(
    rf"(?<!\d)(?:\+?7|8)(?:[ \u00a0-]?\((?:{PHONE_SEPARATOR}*\d){{10}}(?!\d)"
    rf"|(?:{PHONE_SEPARATOR}*|\.)\d\d\d(?:{PHONE_SEPARATOR}*|\.){PHONE_LAST_DIGITS})"
)
# I18N: Russian mobile numbers start with 9. After the pattern above: in «900000
# 8916 123 45 67» the amount and the first digits of the phone would read as one.
MOBILE_PHONE = re.compile(rf"(?<!\d)9\d\d(?:{PHONE_SEPARATOR}*|\.){PHONE_LAST_DIGITS}")
# I18N: a Russian patronymic (-ович, -евна, -ична) after a first name, with a
# surname on either side: «Петров Иван Сергеевич», «Мария Ивановна Смирнова».
FULL_NAME = re.compile(
    r"(?:[А-ЯЁ][а-яё]+ )?[А-ЯЁ][а-яё]+ [А-ЯЁ][а-яё]*(?:ич|вн)[а-яё]{0,3}\b(?: [А-ЯЁ][а-яё]+)?"
)
# I18N: a name and an initial, as in the mock transactions: «перевод Ивану К.».
NAME_WITH_INITIAL = re.compile(r"[А-ЯЁ][а-яё]+ [А-ЯЁ]\.")
# I18N: Russian names change their ending by case: Анна, Анне, Анну, Анной.
NAME_ENDINGS = "аяйь"


def build_client_name_pattern(client_names: list[str]) -> re.Pattern[str] | None:
    """Return a pattern for the names in any case form, or None without names.

    Each name loses its final vowel, then up to three letters may follow:
    Анна matches Анне and Анной, and аннулировать stays.
    """
    if not client_names:
        # An empty alternation would match everywhere.
        return None
    # A short name keeps its ending: the stem of Ия would match every «и».
    stems = [name[:-1] if len(name) > 3 and name[-1] in NAME_ENDINGS else name for name in client_names]
    # I18N: Cyrillic endings.
    return re.compile(
        r"\b(?:" + "|".join(re.escape(stem) for stem in stems) + r")[а-яё]{0,3}\b", re.IGNORECASE
    )


class Pseudonymizer:
    """Swaps one request's personal data for placeholders and puts it back."""

    def __init__(self, client_names: list[str]) -> None:
        self.value_by_placeholder: dict[str, str] = {}
        self.client_name_pattern = build_client_name_pattern(client_names)

    def mask_text(self, text: str) -> str:
        """Return the text with placeholders for personal data and a full card number cut to •NNNN."""
        text = EMAIL.sub(self.build_placeholder_replacer("EMAIL"), text)
        text = ACCOUNT_NUMBER.sub(self.build_placeholder_replacer("ACCOUNT"), text)
        # PCI DSS requirement 3.4.1: a card number on display shows at most its
        # first and last digits. We keep the last four, which the tools take.
        text = CARD_NUMBER.sub(lambda match: "•" + match.group()[-4:], text)
        for phone_pattern in (PHONE_WITH_COUNTRY_CODE, MOBILE_PHONE):
            text = phone_pattern.sub(self.build_placeholder_replacer("PHONE"), text)
        # POST-QA: names outside the client dictionary (a bare «Ивану», «Аннушка»)
        # leak; add a NER model (Presidio with spaCy ru_core_news_sm).
        name_patterns = [FULL_NAME, NAME_WITH_INITIAL, self.client_name_pattern]
        for name_pattern in name_patterns:
            if name_pattern:
                text = name_pattern.sub(self.build_placeholder_replacer("NAME"), text)
        return text

    def build_placeholder_replacer(self, kind: str) -> Callable[[re.Match[str]], str]:
        """Return a re.sub replacer that gives each value of the kind its placeholder."""

        def replace_with_placeholder(match: re.Match[str]) -> str:
            value = match.group()
            for placeholder, known_value in self.value_by_placeholder.items():
                if known_value == value:
                    return placeholder
            count = sum(placeholder.startswith(f"[{kind}_") for placeholder in self.value_by_placeholder)
            placeholder = f"[{kind}_{count + 1}]"
            self.value_by_placeholder[placeholder] = value
            return placeholder

        return replace_with_placeholder

    def mask_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Return copies of chat messages with their text and tool-call arguments masked."""
        masked_messages = []
        for message in messages:
            masked_message = dict(message)
            content = message.get("content")
            if isinstance(content, str):
                masked_message["content"] = self.mask_text(content)
            elif isinstance(content, list):
                masked_message["content"] = [
                    {**part, "text": self.mask_text(part["text"])} if "text" in part else part
                    for part in content
                ]
            if message.get("tool_calls"):
                masked_message["tool_calls"] = [
                    {**call, "function": {**call["function"],
                                          "arguments": self.mask_text(call["function"]["arguments"])}}
                    for call in message["tool_calls"]
                ]
            masked_messages.append(masked_message)
        return masked_messages

    def restore(self, text: str) -> str:
        """Return the text with the request's placeholders replaced by their values."""
        # The brackets keep [NAME_1] from matching inside [NAME_11]. The values
        # have no quotes or backslashes, so tool-call JSON stays valid.
        for placeholder, value in self.value_by_placeholder.items():
            text = text.replace(placeholder, value)
        return text


def mask_text(text: str) -> str:
    """Return the text with personal data masked, client names read from the database."""
    return Pseudonymizer(store.clients_all_names()).mask_text(text)


class MaskedAsyncOpenAI:
    """An AsyncOpenAI client whose chat completions send placeholders and answer with values."""

    def __init__(
        self,
        client: AsyncOpenAI,
        *,
        load_client_names: Callable[[], list[str]] = store.clients_all_names,
    ) -> None:
        self.wrapped_client = client
        self.load_client_names = load_client_names
        # The Agents SDK sends every request through client.chat.completions.create.
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create_masked_completion))

    # Only what the Agents SDK reads is passed on. Any other attribute fails: a
    # request past chat.completions, such as client.responses, would leave unmasked.
    @property
    def base_url(self) -> httpx2.URL:
        """The wrapped client's address: the SDK and the degrade checks read it."""
        return self.wrapped_client.base_url

    def with_options(self, **options: Any) -> MaskedAsyncOpenAI:
        """Return a masked client with other options; the SDK uses it to turn off retries."""
        return MaskedAsyncOpenAI(
            self.wrapped_client.with_options(**options), load_client_names=self.load_client_names
        )

    async def create_masked_completion(self, **request: Any) -> ChatCompletion:
        """Send the request with placeholders; return the answer with the values back."""
        # Names are read for every request, so a new client is masked at once.
        pseudonymizer = Pseudonymizer(self.load_client_names())
        request["messages"] = pseudonymizer.mask_messages(request["messages"])
        logger.info("cloud_request_masked", placeholders=list(pseudonymizer.value_by_placeholder))
        if os.environ.get("ANONYMIZE_LOG") == "1":
            for masked_message in request["messages"]:
                logger.info("cloud_message_masked", message=shorten_for_log(masked_message))
        # The app never streams (FailoverModel), so the answer is a whole completion.
        completion = cast(
            "ChatCompletion", await self.wrapped_client.chat.completions.create(**request)
        )
        for choice in completion.choices:
            if choice.message.content:
                choice.message.content = pseudonymizer.restore(choice.message.content)
            for tool_call in choice.message.tool_calls or []:
                if tool_call.type == "function":
                    tool_call.function.arguments = pseudonymizer.restore(tool_call.function.arguments)
        return completion
