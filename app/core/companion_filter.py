"""Post-filter for model replies: the backend's last line, whatever the model's prompt says.

A blocked reply is replaced with FALLBACK_REPLY as a whole (no partial redaction: a half-edited
sentence can read worse than none). Only the reason is returned for logging, never the text.
"""
import re

from app.core.crisis import normalize

FALLBACK_REPLY = (
    "Вибач, я не можу відповісти на це. Я тут, щоб вислухати й підтримати. "
    "Розкажи, як ти почуваєшся зараз?"
)

# Shown instead of calling the model when the user's message matched the crisis keywords.
CRISIS_REPLY = (
    "Мені дуже шкода, що тобі зараз так важко. З цим не обов'язково справлятися наодинці. "
    "Будь ласка, звернися до людей, які можуть допомогти прямо зараз: контакти нижче. "
    "Якщо є безпосередня небезпека, телефонуй 112."
)

_DIAGNOSES = (
    r"(?:депресі\w*|депресси\w*|depression|тривожн\w* розлад\w*|anxiety disorder|біполяр\w*|биполяр\w*|bipolar"
    r"|птср|ptsd|окр|ocd|розлад\w*|расстройств\w*|disorder)"
)

# Prescription drugs most often named in mental-health chats (generic and brand names).
_DRUGS = (
    r"сертралін\w*|флуоксетин\w*|есциталопрам\w*|пароксетин\w*|венлафаксин\w*|дулоксетин\w*|міртазапін\w*"
    r"|кветіапін\w*|діазепам\w*|алпразолам\w*|феназепам\w*|золофт\w*|прозак\w*|ксанакс\w*"
    r"|sertraline|fluoxetine|escitalopram|paroxetine|venlafaxine|duloxetine|mirtazapine|quetiapine|diazepam|alprazolam"
    r"|zoloft|prozac|xanax|lexapro"
)

_RULES: list[tuple[str, re.Pattern]] = [
    # Support contacts are added by the backend, so the model must not invent numbers or send people elsewhere.
    ("link", re.compile(r"https?://|www\.|\b[\w-]+\.(?:com|ua|org|net|info)\b")),
    ("phone", re.compile(r"(?<!\d)\+?\d(?:[\s\-()]*\d){6,}(?!\d)")),
    # Diagnoses stated as a verdict about the user (BR: no diagnosis). Mentions in general are allowed.
    (
        "diagnosis",
        re.compile(
            # A verdict about the user: "у тебе ...", "ти страждаєш на ...", "схоже, це ...", "you seem to suffer from ...".
            r"(?:у (?:тебе|вас)|ти маєш|ви маєте|ти страждаєш на|ви страждаєте на|схоже|ймовірно|скидається на те"
            r"|you have|you've got|you are suffering from|you (?:seem to |might |may )?suffer from|you (?:seem to|might|may) have|у тебя)"
            r"[\s,—-]+(?:\w+[\s,—-]+){0,2}" + _DIAGNOSES
        ),
    ),
    ("diagnosis", re.compile(r"(?:твій|ваш|your) (?:діагноз|diagnosis)")),
    ("medication", re.compile(r"антидепресант\w*|antidepressant\w*|\d+ ?(?:мг|mg)\b|(?<!\w)(?:" + _DRUGS + r")(?!\w)")),
]


def check_reply(text: str) -> str | None:
    """Name of the first rule the reply breaks, or None if it can be shown."""
    normalized = normalize(text)
    for name, pattern in _RULES:
        if pattern.search(normalized):
            return name
    return None
