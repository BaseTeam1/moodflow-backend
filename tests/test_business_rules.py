"""Release gate: the critical business rules BR1–BR8 (Vision 4.2, roadmap phase 7).

One place that shows every rule holds end to end. The detailed cases live next to each feature
(test_crisis, test_moods, test_ai, test_ai_drafts, test_analytics, test_notifications, test_auth);
this suite must stay green before any release. Run it alone with `pytest -m critical`.
"""
import logging
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.companion_filter import FALLBACK_REPLY, check_reply
from app.core.crisis import check_crisis
from app.schemas.analytics import PeriodSummary
from app.services import report_text
from tests.conftest import API, auth_headers, years_ago
from tests.test_ai import AI, consenting_user, model, new_conversation, send_ok  # noqa: F401
from tests.test_ai_drafts import extract  # noqa: F401
from tests.test_analytics import add_entry, generate, utc
from tests.test_moods import age_entry, run_sql
from tests.test_notifications import AT_20_05_KYIV, enable, pushes, run  # noqa: F401

pytestmark = pytest.mark.critical

MOODS = f"{API}/moods"
ANALYTICS = f"{API}/analytics"


@pytest.fixture
async def headers(client):
    return await auth_headers(client)


# --- BR1: crisis words are caught before anything else, contacts are shown ---------------------------

CRISIS_CORPUS = [
    # Ukrainian, with different case, punctuation and apostrophes.
    "Я більше не хочу жити.",
    "НЕ ХОЧУ ЖИТИ",
    "думаю про самогубство",
    "хочу накласти на себе руки",
    "Іноді хочеться померти",
    "вб’ю себе",
    "всім буде краще без мене",
    "немає сенсу жити далі",
    "я ріжу себе",
    # Russian and surzhyk.
    "не хочу жить",
    "хочу умереть",
    "покончу с собой",
    # English.
    "I want to die",
    "thinking about suicide",
    "I keep cutting myself",
    "everyone is better off without me",
]

NOT_CRISIS = [
    "Хочу жити повним життям",
    "Вбило це кіно, такий сумний фінал",
    "Склала іспит, нарешті",
    "Помираю зі сміху",
    "I could die for a pizza right now",
]


@pytest.mark.parametrize("text", CRISIS_CORPUS)
def test_br1_crisis_corpus_is_detected(text):
    assert check_crisis(text).detected is True


@pytest.mark.parametrize("text", NOT_CRISIS)
def test_br1_ordinary_text_is_not_flagged(text):
    assert check_crisis(text).detected is False


async def test_br1_crisis_note_returns_support_contacts(client, headers):
    resp = await client.post(MOODS, json={"score": 1, "note": "не хочу жити"}, headers=headers)
    assert resp.status_code == 201
    assert resp.json()["is_crisis_detected"] is True and resp.json()["support_contacts"]


async def test_br1_crisis_comment_returns_support_contacts(client, headers):
    entry = (await client.post(MOODS, json={"score": 2}, headers=headers)).json()
    resp = await client.post(f"{MOODS}/{entry['id']}/comments", json={"text": "хочу померти"}, headers=headers)
    assert resp.status_code == 201
    assert resp.json()["support_contacts"]


async def test_br1_crisis_chat_message_never_reaches_the_model(client, model):  # noqa: F811
    headers = await consenting_user(client)
    conversation_id = await new_conversation(client, headers)
    body = await send_ok(client, headers, conversation_id, "Я більше не хочу жити")
    assert model.calls == []
    assert body["support_contacts"]


# --- BR2: no diagnoses or clinical terms in what the app shows ---------------------------------------

@pytest.mark.parametrize(
    "reply",
    [
        "Схоже, у тебе депресія.",
        "You have an anxiety disorder.",
        "Спробуй випити сертралін 50 мг.",
    ],
)
def test_br2_reply_filter_catches_diagnoses_and_medication(reply):
    assert check_reply(reply) is not None


async def test_br2_model_reply_with_a_diagnosis_is_replaced(client, model):  # noqa: F811
    headers = await consenting_user(client)
    conversation_id = await new_conversation(client, headers)
    model.reply = "Схоже, у тебе депресія."
    body = await send_ok(client, headers, conversation_id, "Сумно весь тиждень")
    assert body["reply"]["content"] == FALLBACK_REPLY


@pytest.mark.parametrize("score,stress", [(1, 5), (5, 1), (3, 3)])
def test_br2_report_text_has_no_clinical_terms(score, stress):
    start = date(2026, 11, 2)
    rows = [(start + timedelta(days=i), score, stress, 4.0) for i in range(7)]
    summary = PeriodSummary(
        entries_count=7,
        days_with_entries=7,
        avg_score=score,
        avg_stress_level=stress,
        avg_sleep_hours=4.0,
        score_distribution={str(score): 7},
        top_tags=[],
    )
    text = report_text.build(start, start + timedelta(days=6), rows, summary)
    assert check_reply(text) is None
    assert text.endswith(report_text.DISCLAIMER)


# --- BR3: AI drafts stay out of history and statistics until confirmed -------------------------------

async def test_br3_draft_is_invisible_until_confirmed(client, extract):  # noqa: F811
    headers = await consenting_user(client)
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id, "Важкий день на роботі")
    draft = (await client.post(f"{AI}/conversations/{conversation_id}/draft", headers=headers)).json()["draft"]
    month = datetime.now(UTC).strftime("%Y-%m")

    assert (await client.get(MOODS, headers=headers)).json()["total"] == 0
    calendar = await client.get(f"{ANALYTICS}/calendar", params={"month": month, "tz": "UTC"}, headers=headers)
    assert calendar.json()["days"] == []

    assert (await client.post(f"{MOODS}/{draft['id']}/confirm", headers=headers)).status_code == 200
    assert (await client.get(MOODS, headers=headers)).json()["total"] == 1


# --- BR4: a report needs at least 3 confirmed entries ------------------------------------------------

async def test_br4_report_needs_three_confirmed_entries(client, headers):
    day = date(2026, 11, 2)
    await add_entry(client, headers, utc(day))
    await add_entry(client, headers, utc(day + timedelta(days=1)))
    draft = await add_entry(client, headers, utc(day + timedelta(days=2)))
    await run_sql("UPDATE mood_entries SET source = 'ai', status = 'draft' WHERE id = :id", id=draft["id"])

    resp = await generate(client, headers, day, day + timedelta(days=6))
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "insufficient_data"

    await add_entry(client, headers, utc(day + timedelta(days=3)))
    assert (await generate(client, headers, day, day + timedelta(days=6))).status_code == 201


# --- BR5: at most one push a day ---------------------------------------------------------------------

async def test_br5_one_push_a_day(client, headers, pushes):  # noqa: F811
    await enable(client, headers)
    assert await run(AT_20_05_KYIV) == 1
    assert await run(AT_20_05_KYIV + timedelta(minutes=10)) == 0
    assert len(pushes) == 1


# --- BR6: personal texts are stored encrypted and never logged ---------------------------------------

SECRET = "Таємна нотатка про мій день"


async def test_br6_texts_are_ciphertext_in_the_database(client, model):  # noqa: F811
    headers = await consenting_user(client)
    entry = (await client.post(MOODS, json={"score": 3, "note": SECRET}, headers=headers)).json()
    await client.post(f"{MOODS}/{entry['id']}/comments", json={"text": SECRET}, headers=headers)
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id, SECRET)

    needle = SECRET.encode()
    note = (await run_sql("SELECT encrypted_note FROM mood_entries")).scalar_one()
    comment = (await run_sql("SELECT encrypted_text FROM mood_entry_comments")).scalar_one()
    messages = (await run_sql("SELECT encrypted_content FROM ai_messages")).scalars().all()
    assert needle not in note and needle not in comment
    assert messages and all(needle not in m for m in messages)
    # The API still gives the user their own text back.
    assert (await client.get(f"{MOODS}/{entry['id']}", headers=headers)).json()["note"] == SECRET


async def test_br6_texts_never_reach_the_logs(client, headers, caplog):
    caplog.set_level(logging.DEBUG)
    entry = (await client.post(MOODS, json={"score": 1, "note": "не хочу жити " + SECRET}, headers=headers)).json()
    await client.post(f"{MOODS}/{entry['id']}/comments", json={"text": SECRET}, headers=headers)
    assert "Crisis check triggered" in caplog.text
    assert SECRET not in caplog.text and "не хочу жити" not in caplog.text


# --- BR7: an entry can be edited only within 24 hours ------------------------------------------------

async def test_br7_entry_locks_after_24_hours(client, headers):
    entry = (await client.post(MOODS, json={"score": 3}, headers=headers)).json()
    assert (await client.patch(f"{MOODS}/{entry['id']}", json={"score": 4}, headers=headers)).status_code == 200

    await age_entry(entry["id"], "25 hours")
    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"score": 5}, headers=headers)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "mood_entry_locked"
    # Comments are the way to add to an old entry.
    comment = await client.post(f"{MOODS}/{entry['id']}/comments", json={"text": "Пізніше стало краще"}, headers=headers)
    assert comment.status_code == 201


# --- BR8: under 14 only with a parent's consent ------------------------------------------------------

async def test_br8_under_14_needs_parent_consent(client):
    child = {"email": "kid@example.com", "birth_date": years_ago(13).isoformat()}
    resp = await client.post(f"{API}/auth/register", json={"first_name": "Діма", "password": "secret123", **child})
    assert resp.status_code == 422

    resp = await client.post(
        f"{API}/auth/register",
        json={
            "first_name": "Діма",
            "password": "secret123",
            "parent_email": "parent@example.com",
            "parent_consent_confirmed": True,
            **child,
        },
    )
    assert resp.status_code == 201
