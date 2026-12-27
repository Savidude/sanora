import pytest
from pydantic import ValidationError

from sanora_contracts import MessageScore, TutorResponse

MESSAGE = "Avaatko kirjeen?"


def _response(annotations) -> dict:
    return {
        "message": MESSAGE,
        "message_en": "Do you open the letter?",
        "hints": [],
        "current_story_state": 1,
        "total_story_states": 2,
        "story_complete": False,
        "annotations": annotations,
    }


def test_annotations_index_into_the_message() -> None:
    response = TutorResponse.model_validate(
        _response(
            [
                {"start": 0, "end": 7, "english": "do you open", "kind": "gloss"},
                {"start": 8, "end": 15, "english": "the letter", "kind": "help"},
            ]
        )
    )

    words = [MESSAGE[a.start : a.end] for a in response.annotations]
    assert words == ["Avaatko", "kirjeen"]
    assert [a.kind for a in response.annotations] == ["gloss", "help"]


def test_legacy_messages_have_no_annotations() -> None:
    payload = _response(None)
    del payload["annotations"]

    assert TutorResponse.model_validate(payload).annotations is None


def test_a_plain_message_can_have_no_annotations() -> None:
    assert TutorResponse.model_validate(_response([])).annotations == []


@pytest.mark.parametrize(
    "annotations",
    [
        # Overlapping.
        [{"start": 0, "end": 8, "english": "a", "kind": "gloss"}, {"start": 7, "end": 15, "english": "b", "kind": "gloss"}],
        # Out of order.
        [{"start": 9, "end": 15, "english": "b", "kind": "gloss"}, {"start": 0, "end": 8, "english": "a", "kind": "gloss"}],
        # Past the end of the message.
        [{"start": 9, "end": 40, "english": "b", "kind": "gloss"}],
        # Empty range.
        [{"start": 3, "end": 3, "english": "a", "kind": "gloss"}],
        # Negative start.
        [{"start": -1, "end": 3, "english": "a", "kind": "gloss"}],
        # Blank English.
        [{"start": 0, "end": 8, "english": "", "kind": "gloss"}],
        # Unknown kind.
        [{"start": 0, "end": 8, "english": "a", "kind": "both"}],
        # No kind.
        [{"start": 0, "end": 8, "english": "a"}],
    ],
)
def test_rejects_annotations_that_do_not_fit_the_message(annotations) -> None:
    with pytest.raises(ValidationError):
        TutorResponse.model_validate(_response(annotations))


@pytest.mark.parametrize("severity", [None, 0, 5])
def test_the_message_score_is_kept(severity) -> None:
    score = {"severity": severity, "is_related": True}
    response = TutorResponse.model_validate({**_response([]), "message_score": score})
    assert response.model_dump()["message_score"] == score


@pytest.mark.parametrize("severity", [-1, 6])
def test_rejects_severity_outside_the_scale(severity) -> None:
    with pytest.raises(ValidationError):
        MessageScore(severity=severity, is_related=True)
