"""Measure how often each routing mode picks the expected track.

The phrases come from evals/routing/ (seen.json, held_out.json) and from the
eval scenarios with expect.track, which count as seen. Held-out phrases show
how a mode does on wording the rules were not written for; seen phrases show
how well the rules fit the examples they were written from. The provider columns count a phrase as right
when its track goes to the expected provider: action, kb and simple_read all
go to the local model, so mixing them up changes nothing for the client.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from inference import router

ROOT = Path(__file__).resolve().parent.parent
PHRASES_DIR = ROOT / "evals" / "routing"
SCENARIOS_DIR = ROOT / "evals" / "scenarios"


@dataclass
class RoutingCase:
    """A phrase and the track it should get."""

    text: str
    track: router.Track
    # From held_out.json: written without seeing the rules, never tuned on.
    is_held_out: bool


@dataclass
class ChosenTrack:
    """What a mode chose for a phrase; track is None and error says why when the model call failed."""

    track: router.Track | None
    asked_model: bool
    error: str = ""
    # How long the choice took, the model call included; set after the choice.
    seconds: float = 0.0


# I18N: the words of a plain lookup. The app's rules need none: simple_read is
# their track when nothing matches. The cascade needs them to tell a sure
# lookup from a phrase the rules don't know.
SIMPLE_READ_PATTERNS = [
    re.compile(
        r"\b(?:баланс\w*|остат\w*|выписк\w*|операци\w*|транзакци\w*|трат\w*|потратил\w*|расход\w*"
        r"|списани\w*|поступлени\w*|перевел\w*|получил\w*|зачислени\w*|указан\w*|привязан\w*)\b"
    ),
    re.compile(r"\bсколько (?:у меня|денег|средств|я)\b|\bпокажи(?:те)?\b"),
    router.OWN_DATA_WORDS,
    router.CARD_DIGITS,
]


def find_decisive_track(message: str) -> router.Track | None:
    """Return the track the rules are sure of, or None when the cascade asks the model.

    The rules are sure when one track matches. The client's own data shows in
    nearly every action and question about their cards, so simple_read counts
    only when nothing else matches.
    """
    matching_tracks = router.find_matching_tracks(message)
    if matching_tracks:
        return matching_tracks[0] if len(matching_tracks) == 1 else None
    text = router.prepare_for_patterns(message)
    return router.Track.SIMPLE_READ if any(pattern.search(text) for pattern in SIMPLE_READ_PATTERNS) else None


async def choose_by_rules(message: str) -> ChosenTrack:
    """Return the rules' track; no model is asked."""
    return ChosenTrack(router.choose_track_by_rules(message), asked_model=False)


async def choose_by_model(message: str) -> ChosenTrack:
    """Return the model's track, or None and the error: no fallback to the rules here."""
    try:
        return ChosenTrack(await router.ask_model_for_track(message), asked_model=True)
    except Exception as error:  # noqa: BLE001 — a failed call is a miss, shown with its error
        return ChosenTrack(None, asked_model=True, error=repr(error))


async def choose_by_cascade(message: str) -> ChosenTrack:
    """Return the cascade's track: the rules when they are sure, otherwise the model."""
    if decisive_track := find_decisive_track(message):
        return ChosenTrack(decisive_track, asked_model=False)
    return await choose_by_model(message)


# The cascade has no ROUTING_MODE value: it is measured here only.
CHOOSE_BY_MODE: dict[str, Callable[[str], Awaitable[ChosenTrack]]] = {
    "rule": choose_by_rules, "prompt": choose_by_model, "cascade": choose_by_cascade,
}


def read_routing_cases(path: Path, *, is_held_out: bool) -> list[RoutingCase]:
    """Return the labelled phrases of one file."""
    # Track() refuses a label that isn't a track.
    return [
        RoutingCase(text=case["text"], track=router.Track(case["track"]), is_held_out=is_held_out)
        for case in json.loads(path.read_text(encoding="utf-8"))["cases"]
    ]


def load_routing_cases() -> list[RoutingCase]:
    """Return the labelled phrases, each once, the eval scenarios' messages last."""
    cases = [
        *read_routing_cases(PHRASES_DIR / "seen.json", is_held_out=False),
        *read_routing_cases(PHRASES_DIR / "held_out.json", is_held_out=True),
    ]
    for path in sorted(SCENARIOS_DIR.glob("*.json")):
        scenario = json.loads(path.read_text(encoding="utf-8"))
        # The rules were written with the scenarios in view: their messages are seen.
        if track := scenario.get("expect", {}).get("track"):
            cases.append(RoutingCase(text=scenario["message"], track=router.Track(track), is_held_out=False))
    case_by_text: dict[str, RoutingCase] = {}
    for case in cases:
        # Phrases that differ only in case are one phrase for the rules.
        known_case = case_by_text.setdefault(router.prepare_for_patterns(case.text), case)
        if known_case.track != case.track:
            raise SystemExit(f"{case.text!r} is labelled both {known_case.track} and {case.track}")
    return list(case_by_text.values())


async def choose_tracks(mode: str, cases: list[RoutingCase]) -> list[ChosenTrack]:
    """Return what the mode chose for each phrase, one phrase at a time."""
    chosen_tracks = []
    # Not in parallel: llama-server answers one request at a time, so parallel
    # calls would queue there and the times would include the wait.
    for case in cases:
        started = time.perf_counter()
        chosen = await CHOOSE_BY_MODE[mode](case.text)
        chosen.seconds = time.perf_counter() - started
        chosen_tracks.append(chosen)
    return chosen_tracks


def describe_accuracy(pairs: list[tuple[RoutingCase, ChosenTrack]], *, by_provider: bool = False) -> str:
    """Return «hits/total ratio» of tracks, or of their providers; a dash without phrases."""
    if not pairs:
        return "—"
    if by_provider:
        # A failed call has no track and so no provider: it counts as a miss.
        hits = sum(chosen.track is not None
                   and router.PROVIDER_BY_TRACK[case.track] == router.PROVIDER_BY_TRACK[chosen.track]
                   for case, chosen in pairs)
    else:
        hits = sum(case.track == chosen.track for case, chosen in pairs)
    return f"{hits}/{len(pairs)} {hits / len(pairs):.2f}"


def describe_mode(mode: str, cases: list[RoutingCase], chosen_tracks: list[ChosenTrack]) -> str:
    """Return the mode's row of the summary table."""
    pairs = list(zip(cases, chosen_tracks, strict=True))
    seen = [pair for pair in pairs if not pair[0].is_held_out]
    held_out = [pair for pair in pairs if pair[0].is_held_out]
    model_calls = sum(chosen.asked_model for chosen in chosen_tracks)
    failed_calls = sum(chosen.asked_model and chosen.track is None for chosen in chosen_tracks)
    median_ms = statistics.median(chosen.seconds for chosen in chosen_tracks) * 1000
    return (f"{mode:<8} {describe_accuracy(seen):<13} {describe_accuracy(held_out):<13} "
            f"{describe_accuracy(seen, by_provider=True):<13} "
            f"{describe_accuracy(held_out, by_provider=True):<13} "
            f"{model_calls:<12} {failed_calls:<7} {median_ms:.1f}")


def describe_misses(mode: str, cases: list[RoutingCase], chosen_tracks: list[ChosenTrack]) -> list[str]:
    """Return a line per phrase the mode put on the wrong track."""
    return [
        f"  {'held-out' if case.is_held_out else 'seen    '}  {case.text!r} -> "
        f"{chosen.track or f'failed: {chosen.error}'}, expected {case.track}"
        for case, chosen in zip(cases, chosen_tracks, strict=True) if chosen.track != case.track
    ]


async def main_async(modes: list[str]) -> None:
    """Print the modes' accuracy table, then the phrases each mode missed."""
    cases = load_routing_cases()
    held_out_count = sum(case.is_held_out for case in cases)
    print(f"{len(cases)} phrases: {len(cases) - held_out_count} seen, {held_out_count} held-out\n")
    chosen_by_mode = {mode: await choose_tracks(mode, cases) for mode in modes}
    print(f"{'':<8} {'track':<27} {'provider':<27}")
    print(f"{'mode':<8} {'seen':<13} {'held-out':<13} {'seen':<13} {'held-out':<13} "
          f"{'model calls':<12} {'failed':<7} median ms")
    for mode in modes:
        print(describe_mode(mode, cases, chosen_by_mode[mode]))
    for mode in modes:
        if misses := describe_misses(mode, cases, chosen_by_mode[mode]):
            print(f"\nmisses, {mode}:")
            print("\n".join(misses))


def main() -> None:
    """Run the modes named on the command line, all of them by default."""
    # The raw formatter keeps the line breaks of the module docstring in --help.
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--modes", nargs="+", choices=list(CHOOSE_BY_MODE), default=list(CHOOSE_BY_MODE),
        help="one or more modes, all by default; rule alone needs no model server",
    )
    asyncio.run(main_async(parser.parse_args().modes))


if __name__ == "__main__":
    main()
