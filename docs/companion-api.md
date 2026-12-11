# AI Mood Companion: backend ↔ ML service contract

Version: **v1** (2026-11-14; implemented by the backend, `app/core/companion_client.py`). Owner of the model and prompts: the ML specialist. Owner of this
contract, safety rules and storage: the backend.

The companion model runs as a **separate HTTP service** (`companion-service/`, container `companion-ml`
in `docker-compose.yml`). The mobile app never talks to it: the app calls the backend
(`/api/v1/ai/...`), the backend calls this service. Until the real model exists, the skeleton in
`companion-service/` answers with a stub engine that follows this contract.

## What the backend guarantees before calling the service

These rules stay in the backend even after the real model ships; the service must not rely on being
the only safety layer, and the backend does not rely on the service being one either.

1. **Crisis keywords first.** Every user message goes through `app/core/crisis.py`. On a match the
   service is **not called**: the backend answers with support contacts itself.
2. **Consent.** Nothing is sent unless the user has given explicit consent to the companion.
   Users **under 14** cannot use the companion at all (even with parental consent).
3. **No identity.** No email, name, user id, birth date or any account field is sent. The service gets
   only the conversation text and the coarse fields below.
4. **Limits.** At most **20** most recent messages of the conversation are sent; a user can send at most
   **50** messages per day (enforced by the backend, the service doesn't count).
5. **History without crisis texts.** User messages that matched the crisis keywords, and the backend's
   own replies to them, are never sent to the service, not even later as history. So the history
   the service gets may have gaps, and two `user` messages in a row are possible.
6. **Reply check.** Before showing a reply the backend runs a post-filter (`app/core/companion_filter.py`:
   links, phone numbers, a diagnosis stated about the user, medication/doses). A reply that trips it is
   replaced **as a whole** by a neutral fallback and stored with `model = "backend:filtered"`. Then the
   crisis keyword check runs on the reply; it or `crisis: true` shows support contacts.
7. **Failures don't count.** If the service fails, the user's message is not stored and not counted
   toward the daily limit; the app may let the user resend it.

## Transport

- Base URL from backend setting `COMPANION_URL` (in compose: `http://companion-ml:8100`).
- JSON over HTTP, UTF-8. All text is Ukrainian by default (`locale`).
- Auth: header `X-Companion-Key: <COMPANION_API_KEY>`, a shared secret. Missing/wrong key → `401`.
- The backend's timeout is **20 s** for `/v1/reply`. Anything slower is treated as unavailable.
- The service is stateless: it stores nothing and must **never log message text**
  (log request ids, timings and errors only).

## `GET /health`

`200 {"status": "ok", "engine": "<name>", "model": "<model id or version>"}` when the service can
answer. No auth. Any other status means unavailable.

## `POST /v1/reply`

### Request

```json
{
  "request_id": "6f1c2a9e-0b7d-4c43-9a43-3f7c9d0e5b21",
  "locale": "uk",
  "age_group": "adult",
  "messages": [
    {"role": "user", "content": "Сьогодні весь день тривожно, не можу зосередитись."},
    {"role": "assistant", "content": "Схоже, день був непростий. Що найбільше тривожило?"},
    {"role": "user", "content": "Завтра іспит, і я не встигаю підготуватися."}
  ]
}
```

| Field | Type | Notes |
|---|---|---|
| `request_id` | UUID string | Unique per call, for log correlation. Not linked to the user. |
| `locale` | `"uk"` \| `"en"` | Language to answer in. Default `"uk"`. |
| `age_group` | `"teen"` \| `"adult"` | `teen` = 14–17, `adult` = 18+. Lets the model adjust tone. |
| `messages` | array, 1–20 items | Oldest first. `role` is `"user"` or `"assistant"`. **The last item is always `user`.** `content`: 1–2000 chars. |

There is no `system` role: the system prompt belongs to the service.

Fields may be added in later versions; the service must ignore unknown fields (and the backend
ignores unknown fields in responses).

### Response `200`

```json
{
  "reply": "Іспити справді можуть дуже тиснути. Давай подумаємо, що реально встигнути до завтра...",
  "crisis": false,
  "model": "stub-0.1"
}
```

| Field | Type | Notes |
|---|---|---|
| `reply` | string, 1–2000 chars | Plain text (no Markdown, no HTML), in `locale`. |
| `crisis` | bool | The model's own judgement that the user may be at risk (beyond keywords). |
| `model` | string | Model/prompt version, stored by the backend with the message for later analysis. |

### What the reply must not contain

- Diagnoses, clinical terms used as a verdict ("у тебе депресія"), medication advice.
- Claims of being a human, therapist or doctor.
- Requests for personal data (name, address, phone, school/workplace).
- Phone numbers or links. Support contacts are added by the backend, so they are always current.

### `crisis: true`

Set it when the conversation suggests risk of self-harm or suicide, or of harm from someone else,
even if no keyword matched. The `reply` should still be a calm, supportive text. The backend then
stores the message with `is_crisis_flag`, shows the support contacts next to the reply and may stop
the conversation from continuing with the model.

### Errors

Error body: `{"error": {"code": "<snake_case>", "message": "<text>"}}` (same shape as the backend).

| Status | `code` | When |
|---|---|---|
| 401 | `unauthorized` | Missing or wrong `X-Companion-Key`. |
| 422 | `validation_error` | Request doesn't match the schema (e.g. last message isn't `user`). |
| 503 | `model_unavailable` | Model/provider down, quota exhausted, timeout on the provider side. |
| 500 | `internal_error` | Anything else. |

The backend maps every non-200 response, timeout and connection error to its own
`503 companion_unavailable` for the app and does not retry automatically.

## `POST /v1/extract` (added 2026-12-11, additive in v1)

A **draft mood entry** read out of the conversation (BR3). The app calls it only when the user taps
"Зберегти як запис"; the backend stores the result as a `draft` that stays out of history and statistics
until the user confirms it. Same guarantees as `/v1/reply` (crisis messages are not in `messages`).

Request: exactly the `/v1/reply` request (`request_id`, `locale`, `age_group`, `messages`).

Response `200`:

```json
{
  "mood": {
    "score": 2,
    "stress_level": 4,
    "sleep_hours": 5,
    "tags": ["study", "sleep"],
    "note": "Завтра іспит, багато напруги, сну було мало."
  },
  "crisis": false,
  "model": "am/nemotron-3-ultra-550b-a55b/x1"
}
```

| Field | Type | Notes |
|---|---|---|
| `mood` | object \| null | `null` when the conversation doesn't say how the user feels today. |
| `mood.score` | int 1–5 | 1 very bad … 5 very good. Required when `mood` is not null. |
| `mood.stress_level` | int 1–5 \| null | Only if the user talked about stress. |
| `mood.sleep_hours` | number 0–24 \| null | Only if the user said how long they slept. |
| `mood.tags` | array of codes | Only `study`, `work`, `sleep`, `social`, `rest`, `activity` (the system tags). May be empty. |
| `mood.note` | string 1–500 \| null | Short, gender-neutral summary in `locale`. Same "must not contain" rules as a reply. |
| `crisis` | bool | As in `/v1/reply`. With `crisis: true` the service returns `mood: null`. |
| `model` | string | Model and **extract prompt** version (`…/x1`). |

The backend runs the crisis check and the reply post-filter on `note`; a note that trips the filter is
dropped, the rest of the draft is kept. Errors are the same as for `/v1/reply`.

## Versioning

The path carries the major version (`/v1/...`). Additive changes (new optional fields) keep `v1`;
anything that removes or changes a field is `v2`, served alongside `v1` until the backend moves over.

## Local run

See `companion-service/README.md`. With Docker: `docker compose up -d --build companion-ml`, then
`curl localhost:8100/health`.
