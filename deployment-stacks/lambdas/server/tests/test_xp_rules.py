"""Tests for how much XP a message earns."""

import pytest

from v1.service.xp.rules import (
    effective_severity,
    is_unrelated,
    message_xp,
    normalize_message,
    word_count,
)

FIVE_WORDS = "Minä avaan vanhan oven hitaasti"
MISTAKE = {"error_details": {"user_mistake": "Avaan ovi"}}


@pytest.mark.parametrize(
    ("severity", "xp"),
    # Severity 2 and 4 give 7.5 and 2.5, which round up.
    [(0, 10), (1, 9), (2, 8), (3, 5), (4, 3), (5, 0)],
)
def test_xp_falls_as_mistakes_get_more_serious(severity, xp):
    assert message_xp(FIVE_WORDS, severity) == xp


@pytest.mark.parametrize(
    ("message", "count"),
    [
        ("Joo joo, JOO!", 1),
        ("Avaan oven. Sitten avaan ikkunan!", 4),  # several sentences
        ("Menen linja-autoon", 2),
        ("... 123 ?!", 0),
        ("", 0),
        (" ".join("abcdefghijklmnop"), 12),
    ],
)
def test_only_different_words_count_up_to_the_limit(message, count):
    assert word_count(message) == count


def test_messages_match_whatever_their_case_punctuation_and_spacing():
    # The second "Ä" is an A followed by a combining diaeresis.
    assert normalize_message("Ällös avaa ovea!") == normalize_message(
        " A\u0308llös  avaa, ovea"
    )
    assert normalize_message("Avaan oven.") != normalize_message("Avaan ovi.")
    assert normalize_message("Koira näkee") != normalize_message("Näkee koira")


@pytest.mark.parametrize(
    ("score", "review", "severity"),
    [
        ({"severity": 3, "is_related": True}, MISTAKE, 3),
        ({"severity": 0, "is_related": True}, {"error_details": None}, 0),
        ({"severity": None, "is_related": True}, MISTAKE, 1),
        (None, MISTAKE, 1),
        (None, {"error_details": None}, 0),
        (None, None, 0),
    ],
)
def test_an_unscored_message_is_judged_from_its_review(score, review, severity):
    assert effective_severity(score, review) == severity


@pytest.mark.parametrize(
    ("score", "unrelated"),
    [
        ({"is_related": False}, True),
        ({"is_related": True}, False),
        ({"is_related": None}, False),
        (None, False),
    ],
)
def test_only_a_clear_judgement_makes_a_message_unrelated(score, unrelated):
    assert is_unrelated(score) is unrelated
