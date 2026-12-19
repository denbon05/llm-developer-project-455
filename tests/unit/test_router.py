"""The model's track, and what decides when the model gives none."""
import asyncio

import pytest

from inference import router
from inference.guided import AnswerCutOffError


@pytest.mark.parametrize(("model_answer", "track"), [
    # A dead server or a made-up track: the rules decide.
    (ConnectionError("server down"), router.Track.ACTION),
    ({"track": "weather"}, router.Track.ACTION),
    # The model started reasoning, which it does on hard requests.
    (AnswerCutOffError("max_tokens"), router.Track.COMPLEX),
])
def test_track_when_the_model_gives_none(
    monkeypatch: pytest.MonkeyPatch, model_answer: Exception | dict, track: router.Track
) -> None:
    """A failed call or an unknown track gives the rules' track; a cut-off answer gives complex."""
    async def answer_for_model(messages: list[dict], schema: dict, *, max_tokens: int | None = None) -> dict:
        """Answer as the test's model: raise its error or return its answer."""
        if isinstance(model_answer, Exception):
            raise model_answer
        return model_answer

    monkeypatch.setattr(router, "ask_model_for_json", answer_for_model)
    # I18N: the message is Russian, like the routing rules.
    assert asyncio.run(router.choose_track_with_model("заблокируй карту 4417")) == track
