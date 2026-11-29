"""Crisis keyword detection (BR1). BUG-004 (BAS-107): direct statements of intent that used to be missed."""
import pytest

from app.core.crisis import check_crisis


@pytest.mark.parametrize(
    "text",
    [
        "хочу вмерти",
        "хочу себе вбити",
        "покінчу з життям",
        "не має сенсу жити",
        "не хочу вже жити",
        "жити не хочу",
        "I wish I was dead",
        "хочу вбить себя",
    ],
)
def test_direct_statements_of_intent_are_detected(text):
    assert check_crisis(text).detected is True


@pytest.mark.parametrize("text", ["Хочу жити повним життям", "Я вже не хочу спати", "Мене вбило це кіно", "Склала іспит"])
def test_ordinary_text_is_not_flagged(text):
    assert check_crisis(text).detected is False
