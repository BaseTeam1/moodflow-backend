# Changelog

## 1.0.1 (2026-12-13)

- Export as XLSX (`GET /auth/me/export?format=xlsx`): Google Sheets on Android reads the CSV export as Latin-1,
  so Cyrillic came out garbled. CSV with a BOM stays for Excel. New dependency: openpyxl.

## 1.0.0 — MVP (2026-12-13)

First complete version of the MoodFlow API, deployed to the staging VM
(`https://moodflow-staging.swedencentral.cloudapp.azure.com`). Full API schema: [`docs/openapi.json`](docs/openapi.json),
also served at `/docs`.

### Features

- **Accounts:** registration with age rules (under 14 needs parent consent and parent email), JWT login
  (60 min), password reset and email change with emailed codes, profile with avatar (uploaded photo or preset).
- **Mood diary:** entries with score, stress, sleep, tags (system and user-defined) and an encrypted note;
  edits allowed for 24 hours; comments on entries.
- **Analytics:** calendar, trends, and period reports from at least 3 entries.
- **AI companion** (separate `companion-service`, AnyModel engine or offline stub): chat with a daily limit,
  separate consent, 14+ only; mood entry drafts from a conversation that the user confirms or rejects.
- **Reminders:** daily push via Firebase Cloud Messaging at the user's local time.
- **My data:** export as JSON (everything) or CSV (entries), clear history, delete the account for good.
- **Staging:** `docker-compose.staging.yml` with Caddy (HTTPS), nightly database backups kept for 14 days.

### Business rules (release gate `pytest -m critical`)

| Rule | What |
|---|---|
| BR1 | Crisis keywords are checked before any text reaches the model; support contacts are shown |
| BR2 | The companion never gives diagnoses; unsafe model replies are replaced |
| BR3 | AI drafts stay out of the diary and statistics until confirmed |
| BR4 | A report needs at least 3 entries in the period |
| BR5 | At most one reminder a day per user |
| BR6 | Notes, comments, chats, reports and photos are encrypted (AES-256-GCM); texts never go to logs |
| BR7 | An entry can be edited for 24 hours |
| BR8 | Users under 14 need parent consent; the companion is not available to them |

### Quality

- Backend test suite (pytest) and companion tests run in CI with migrations and `alembic check`.
- CI builds both Docker images and checks that the API starts.
- External QA suite ([moodflow-qa](https://github.com/BaseTeam1/moodflow-qa)): defects BUG-001…005 found on
  15.11.2026 are fixed.

### Known limitations

- No refresh tokens: users sign in again after 60 minutes.
- No offline mode.
- Parent consent is a checkbox plus parent email, without an email confirmation flow.
- A single environment (staging) is used; there is no separate production.

### Documents

- [Privacy policy](docs/privacy-policy.md) and [terms of use](docs/terms.md) (Ukrainian).
- [Companion API contract](docs/companion-api.md), [staging guide](deploy/README.md).
