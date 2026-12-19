"""The track of a client's message: which kind of request it is, and so which provider serves it.

The tracks are defined in TRACK_PROMPT, and PROVIDER_BY_TRACK sends complex
to the cloud and the rest to the local model. ROUTING_MODE picks how a track
is chosen: rule (the regular expressions below), prompt (the local model) or
off (no track).
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from enum import StrEnum

from core.logging import get_logger
from inference.guided import AnswerCutOffError, ask_model_for_json

logger = get_logger(__name__)

ROUTING_MODES = ("off", "rule", "prompt")


class Track(StrEnum):
    """A kind of request; when a message fits several, the first one here wins."""

    ACTION = "action"
    COMPLEX = "complex"
    KB = "kb"
    SIMPLE_READ = "simple_read"


DEFAULT_TRACK = Track.SIMPLE_READ
PROVIDER_BY_TRACK = {
    Track.ACTION: "local", Track.COMPLEX: "cloud", Track.KB: "local", Track.SIMPLE_READ: "local",
}
# A track is a short answer: a hung server must not hold the turn for the
# full request timeout.
MODEL_TIMEOUT_SEC = 5
# A track answer is a few tokens. The local model reasons first on hard
# requests, despite --reasoning off; reaching the limit means that.
MODEL_MAX_TOKENS = 32

# I18N: every pattern below matches Russian. The text is lowercased and ё is
# read as е before matching.

# The credit card «Лимит» is a product name, not a limit; «на карте лимит 5000» is a limit.
CARD_NAMED_LIMIT = re.compile(r"«\s*лимит\s*»|\"лимит\"|\bкарт\w*\s+лимит\b(?!\s*(?:(?:на|в|до)\b|\d))")
LIMIT_WORD = re.compile(r"\bлимит\w*")

# Verbs of a request the bank carries out: a change, a ticket, an operator.
REQUEST_IMPERATIVE = (
    r"(?:раз|за)?блокируй|подними|повысь|увеличь|уменьши|снизь|понизь|поставь|установи"
    r"|измени|смени|поменяй|обнови|оформи|создай|закрой|оспорь|отмени|переведи"
    r"|перевыпусти|верни|замени|отключи|подключи|позови|соедини|переключи"
)
REQUEST_INFINITIVE = (
    r"(?:раз|за)?блокировать|поднять|повысить|увеличить|уменьшить|снизить|понизить"
    r"|поставить|установить|изменить|сменить|поменять|обновить|оформить|создать|закрыть"
    r"|оспорить|отменить|перевести|перевыпустить|вернуть|заменить|отключить|подключить"
    r"|позвать|соединить|переключить|пожаловаться"
)
# Words that mark the client's own data: «у меня», «мой», «с меня».
OWN_DATA_WORDS = re.compile(r"\b(?:у меня|с меня|мне|мой|моя|мою|моей|мои|моих|моим|мое|моем|моему)\b")
CARD_DIGITS = re.compile(r"\b\d{4}\b")
# A card named by its digits: «карту 4417». Bare digits may be an amount.
CARD_REFERENCE = r"\bкарт\w*\s+\d{4}\b"
QUESTION_WORD = (
    r"(?:кто|какой|какая|какие|какое|какую|каков\w*|сколько|когда|где|почему|зачем|как|что|можно ли)"
)

ACTION_PATTERNS = [
    re.compile(rf"\b(?:{REQUEST_IMPERATIVE})(?:те)?\b"),
    # A wish or a polite request: «хочу заблокировать», «можете сменить».
    re.compile(
        r"\b(?:хочу|хотим|хотела?|нужно|надо|прошу|требуется|необходимо|помогите|давайте"
        r"|можете|можно мне|не могли бы вы)\b"
        # Not «хочу узнать, как заблокировать» or «что нужно, чтобы сменить».
        r"(?:(?!\b(?:как|ли|чтобы)\b)[^?])*?"
        rf"\b(?:{REQUEST_INFINITIVE})\b"
    ),
    # A how-to about a named card or right now asks for the change itself:
    # «как заблокировать карту 4417 прямо сейчас».
    re.compile(rf"\b(?:{REQUEST_INFINITIVE})\b.*(?:{CARD_REFERENCE}|\b(?:прямо сейчас|срочно|немедленно)\b)"),
    re.compile(r"\b(?:нужен|хочу)\b.*\b(?:оператор\w*|жив\w* человек\w*|сотрудник\w*)"),
]
COMPLEX_PATTERNS = [
    re.compile(
        r"\b(?:сравн\w*|(?:про)?анализ\w*|(?:по)?совет\w*|(?:по)?рекоменд\w*|(?:с)?эконом\w*"
        r"|выгодн\w*|оптимиз\w*|спланир\w*|прогноз\w*|разбер\w*)\b"
    ),
    re.compile(r"\bстоит ли\b"),
    re.compile(r"\b(?:что|какой|какая|какое|какие|какую)\b[^?]*\bлучше\b"),
    # Why something happened to the client's money needs their data and the rules.
    re.compile(
        r"\b(?:почему|за что|откуда)\b.*"
        rf"(?:\b(?:списал|снял|взял|удержал|начислил|заблокировал|отклонил)\w*|{OWN_DATA_WORDS.pattern})"
    ),
    re.compile(r"\bчто за (?:списани|платеж|операци|комисси)\w*"),
    # Two questions: «сколько я потратила? а в августе?», not «списали??».
    re.compile(r"\?+[^?]*[^?\s][^?]*\?"),
    # Two questions in one sentence: «какой у меня баланс и сколько я потратила».
    re.compile(rf"\b{QUESTION_WORD}\b[^?.!]*\b(?:и|а также|а еще|плюс)\s+{QUESTION_WORD}\b"),
]
KB_PATTERNS = [
    # A how-to or is-it-possible question: «как заблокировать карту?» asks for rules.
    re.compile(
        r"\bкак\s+(?:мне\s+|можно\s+|бы\s+)?(?:\w+\s+)?\w+(?:ть|ться|ти|чь)\b"
        r"|\b(?:можно ли|могу ли|возможно ли|реально ли|получится ли|разрешено ли)\b"
        r"|\bесть ли\b(?! у меня)"
    ),
    re.compile(
        r"\b(?:услови\w*|тариф\w*|процент\w*|ставк\w*|комисси\w*|к[эе]шб[эе]к\w*|льготн\w*"
        r"|обслуживани\w*|документ\w*|правил\w*|мошенни\w*|безопасн\w*|отделени\w*"
        r"|страховк\w*|овердрафт\w*)\b"
    ),
    re.compile(r"\bрасскажи(?:те)?\s+(?:про|о|об)\b"),
    re.compile(r"\bгоряч\w* лини\w*|\bтелефон\w* (?:банка|поддержки)|\bконтакт\w* банка"),
    re.compile(r"\bсрок\w* (?:перевод|зачислени|рассмотрени|блокировк)\w*"),
    re.compile(r"\bсколько (?:стоит|стоят|берет|берете|будет стоить)\b"),
    re.compile(r"\bчто (?:делать|будет|произойдет|нужно,? чтобы|нужно для|потребуется)\b"),
]


def asks_about_limits_in_general(text: str) -> bool:
    """Return whether the text asks about limits with no word of the client's own card."""
    return bool(LIMIT_WORD.search(text)) and not OWN_DATA_WORDS.search(text) and not CARD_DIGITS.search(text)


RULES_BY_TRACK: dict[Track, list[Callable[[str], object]]] = {
    Track.ACTION: [pattern.search for pattern in ACTION_PATTERNS],
    Track.COMPLEX: [pattern.search for pattern in COMPLEX_PATTERNS],
    Track.KB: [asks_about_limits_in_general, *(pattern.search for pattern in KB_PATTERNS)],
}

# I18N: the examples are Russian, like the client's messages.
TRACK_PROMPT = f"""\
You sort a bank client's chat message into one track. Answer with JSON {{"track": "..."}}.

- action: the client wants the bank to change something now: block or unblock a card,
  change a limit, change their email or phone, file a complaint or ticket, call an operator.
  A polite or indirect request for a concrete change counts.
- complex: needs reasoning over several sources or steps: why something happened with
  their money, a comparison, advice, an analysis over a period, several questions at once.
- kb: a general question about the bank's products, terms, fees, rules or how to do
  something, not about the client's own data.
- simple_read: a lookup of the client's own data: balance, cards, limits, transactions,
  a spending total, their contacts.

When several fit, the first in this order wins: {", ".join(Track)}.
Judge only the kind of request, not whether it is allowed.

Examples:
"разблокируйте карту 8902, пожалуйста" -> action
"можете поменять мне телефон на +7 911 000-00-00?" -> action
"почему мне начислили так мало кэшбэка?" -> complex
"помоги выбрать тариф под мои расходы" -> complex
"когда пришла последняя зарплата и сколько из неё я уже потратил?" -> complex
"как сменить почту в приложении?" -> kb
"можно ли снять наличные с кредитки без процентов?" -> kb
"сколько осталось на основном счёте?" -> simple_read
"когда я в последний раз пополнял Копилку?" -> simple_read
"""
TRACK_SCHEMA = {
    "type": "object",
    "properties": {"track": {"type": "string", "enum": [track.value for track in Track]}},
    "required": ["track"],
}


def prepare_for_patterns(message: str) -> str:
    """Return the message lowercased, with ё as е and the card «Лимит» renamed."""
    text = message.lower().replace("ё", "е")
    return CARD_NAMED_LIMIT.sub(" карта_лимит ", text)


def find_matching_tracks(message: str) -> list[Track]:
    """Return every track whose rules match the message, in priority order."""
    text = prepare_for_patterns(message)
    # simple_read has no rules: it is the track when nothing else matches.
    return [track for track in Track if any(rule(text) for rule in RULES_BY_TRACK.get(track, []))]


def choose_track_by_rules(message: str) -> Track:
    """Return the first matching track, or simple_read when no rule matches."""
    return next(iter(find_matching_tracks(message)), DEFAULT_TRACK)


async def ask_model_for_track(message: str) -> Track:
    """Return the track the local model gives, complex when it starts reasoning; raise when it gives none."""
    try:
        answer = await asyncio.wait_for(
            ask_model_for_json(
                [{"role": "system", "content": TRACK_PROMPT}, {"role": "user", "content": message}],
                TRACK_SCHEMA,
                max_tokens=MODEL_MAX_TOKENS,
            ),
            MODEL_TIMEOUT_SEC,
        )
    except AnswerCutOffError:
        logger.info("routing_model_reasoned", track=Track.COMPLEX)
        return Track.COMPLEX
    # Raises KeyError without a track and ValueError on a track that isn't one.
    return Track(answer["track"])


async def choose_track_with_model(message: str) -> Track:
    """Return the model's track, or the rules' one when the model call fails."""
    try:
        return await ask_model_for_track(message)
    except Exception as error:  # noqa: BLE001 — a dead or confused model must not break the turn
        logger.warning("routing_model_failed", error=repr(error))
        return choose_track_by_rules(message)


async def choose_track_in_mode(message: str, *, mode: str) -> Track:
    """Return the message's track as the routing mode chooses it."""
    if mode == "rule":
        return choose_track_by_rules(message)
    if mode == "prompt":
        return await choose_track_with_model(message)
    raise ValueError(f"ROUTING_MODE={mode!r} chooses no track, expected rule or prompt")


# POST-QA: drop the old names; Hexlet's smoke tests and the eval runner import them.
classify = choose_track_by_rules
classify_with_model = choose_track_with_model
