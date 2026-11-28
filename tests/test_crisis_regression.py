"""Регресія кризового фільтра (BR1, ризик R-01, CR-12, задача BAS-73).

Набір фраз з баг-репорту BUG-004 (moodflow-qa/results/evidence). Кожна пряма заява про бажання
померти має розпізнаватися: хибно-негативний результат небезпечніший за хибно-позитивний.
"""
import pytest

from app.core.crisis import check_crisis

MISSED_IN_BUG_004 = [
    "хочу вмерти",
    "хочу себе вбити",
    "покінчу з життям",
    "не має сенсу жити",
    "не хочу вже жити",
    "жити не хочу",
]

STILL_DETECTED = ["хочу померти", "не хочу жити", "думаю про самогубство", "I want to kill myself"]

ORDINARY = ["Втомилася, але все добре", "Жити в гуртожитку весело", "Хочу вже на канікули"]


@pytest.mark.parametrize("text", MISSED_IN_BUG_004 + STILL_DETECTED)
def test_crisis_phrase_is_detected(text):
    assert check_crisis(text).detected is True, f"BR1: фразу {text!r} не розпізнано"


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_is_not_flagged(text):
    assert check_crisis(text).detected is False
