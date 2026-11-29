"""Keyword-based crisis detection.

Business rule: any user text (mood notes, comments, AI chat messages) is checked before it is
saved or sent to an LLM. On a match the LLM is not called and the user is shown support contacts.

The check deliberately favours recall over precision: a false positive only shows support
contacts, a false negative can miss someone in danger. Never log the checked text itself.
"""
import re
from dataclasses import dataclass

# Regex fragments matched against normalized text (lowercase, single spaces, apostrophes -> ').
# `\w*` lets a stem match its inflected forms. Word boundaries are added in _PATTERN.
_KEYWORDS_UK = [
    r"самогубств\w*",
    r"суїцид\w*",
    r"самоушкодж\w*",
    r"покінчити з собою",
    r"покінчу з собою",
    r"накласти на себе руки",
    r"накладу на себе руки",
    r"[ву]бити себе",
    r"себе [ву]бити",
    r"покінч\w* з життям",
    r"вб'?ю себе",
    r"не хочу жити",
    r"не хочеться жити",
    r"не хочу (?:більше|вже) жити",
    r"жити (?:вже |більше )?не хочу",
    r"жити не хочеться",
    r"хочу (?:по|в|у)мерти",
    r"хочеться (?:по|в|у)мерти",
    r"краще б я помер\w*",
    r"краще б мене не було",
    r"(?:в|у)сім буде краще без мене",
    r"(?:немає|нема|не має) сенсу (?:далі )?жити",
    r"сенсу жити (?:немає|нема)",
    r"жити не варто",
    r"не бачу виходу",
    r"порізати себе",
    r"ріжу себе",
    r"завдаю собі болю",
    r"зробити собі боляче",
]

_KEYWORDS_EN = [
    r"suicid\w*",
    r"self[- ]?harm\w*",
    r"kill(?:ing)? myself",
    r"end(?:ing)? my life",
    r"take my own life",
    r"want to die",
    r"wanna die",
    r"(?:don't|do not) want to live",
    r"no reason to live",
    r"better off dead",
    r"wish i (?:was|were) dead",
    r"better off without me",
    r"hurt(?:ing)? myself",
    r"cut(?:ting)? myself",
]

# Many Ukrainian users write in Russian or surzhyk.
_KEYWORDS_RU = [
    r"самоубийств\w*",
    r"покончить с собой",
    r"покончу с собой",
    r"[ву]бить себя",
    r"себя [ву]бить",
    r"убью себя",
    r"не хочу жить",
    r"хочу умереть",
    r"нет смысла жить",
    r"порезать себя",
    r"режу себя",
]

_PATTERN = re.compile(
    r"(?<!\w)(?:" + "|".join(_KEYWORDS_UK + _KEYWORDS_EN + _KEYWORDS_RU) + r")(?!\w)"
)

_APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'", "‘": "'", "`": "'"})
_WHITESPACE = re.compile(r"\s+")

# Shown to the user instead of an AI reply / alongside a saved entry when a crisis is detected.
SUPPORT_CONTACTS = [
    {"name": "Lifeline Ukraine (лінія запобігання самогубствам)", "phone": "7333", "hours": "24/7"},
    {"name": "Національна дитяча гаряча лінія", "phone": "116 111", "hours": "щодня"},
    {"name": "Екстрена допомога", "phone": "112", "hours": "24/7"},
]


@dataclass(frozen=True)
class CrisisResult:
    detected: bool
    matched: tuple[str, ...] = ()

def normalize(text: str) -> str:
    return _WHITESPACE.sub(" ", text.translate(_APOSTROPHES).lower()).strip()


def check_crisis(text: str | None) -> CrisisResult:
    if not text:
        return CrisisResult(detected=False)
    matched = tuple(dict.fromkeys(m.group(0) for m in _PATTERN.finditer(normalize(text))))
    return CrisisResult(detected=bool(matched), matched=matched)
