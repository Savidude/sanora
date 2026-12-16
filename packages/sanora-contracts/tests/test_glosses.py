from sanora_contracts import strip_glosses


def test_strips_word_glosses_and_help() -> None:
    message = (
        "Hän ojentaa[[hands]] lapun[[the note]] (hands the note) sinulle[[to you]]."
    )

    assert strip_glosses(message) == "Hän ojentaa lapun sinulle."


def test_strips_help_that_comes_after_the_punctuation() -> None:
    message = (
        "naulaatte[[nail]](nail) sen[[it]] tiukasti[[firmly]]. (firmly) Polku[[the path]] "
        "on auki[[open]]. (open) kohti[[toward]] kartan[[the map's]] X-merkkiä[[X mark]]? "
        "(the X mark)"
    )

    assert strip_glosses(message) == (
        "naulaatte sen tiukasti. Polku on auki. kohti kartan X-merkkiä?"
    )


def test_keeps_quotes_and_collapses_whitespace() -> None:
    message = (
        'Hän sanoo[[says]]:  "Huomenta[[good morning]]!"\n Tilaatko[[do you order]]?'
    )

    assert strip_glosses(message) == 'Hän sanoo: "Huomenta!" Tilaatko?'
