# moodflow-backend

FastAPI + SQLAlchemy (asyncpg) + PostgreSQL API for MoodFlow.

Current version: 1.0.0 (MVP), see [`CHANGELOG.md`](CHANGELOG.md). Documents: [privacy policy](docs/privacy-policy.md),
[terms of use](docs/terms.md), [API schema](docs/openapi.json), [companion API](docs/companion-api.md).

## Setup (local dev)

```
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements-dev.txt
copy .env.example .env
python -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"   # put into ENCRYPTION_KEY in .env
docker compose up -d postgres-db pgweb
alembic upgrade head
uvicorn app.main:app --reload
```

Docs: http://localhost:8000/docs · pgweb: http://localhost:8081

## API schema

`docs/openapi.json` is generated from the code. After changing endpoints or schemas, regenerate it, otherwise CI fails:

```
python scripts/export_openapi.py
```

## Full stack in Docker

```
docker compose up -d --build
```

Starts `postgres-db`, `fastapi-backend` (applies migrations on start, serves on :8000), `companion-ml`
(AI companion model service on 127.0.0.1:8100, needs `COMPANION_API_KEY` in `.env`, see
[`companion-service/README.md`](companion-service/README.md)) and `pgweb`.
Stop the backend container before running `uvicorn` locally, both use port 8000.

## Daily reminders (push)

The reminder loop runs inside the API process and is off by default. To try it locally without Firebase,
set `PUSH_BACKEND=console` and `REMINDER_SCHEDULER_ENABLED=true` in `.env`: due reminders are then only
written to the log. Real pushes need `PUSH_BACKEND=fcm`, `FCM_PROJECT_ID` and `FCM_CREDENTIALS_FILE` (a
Firebase service account JSON, never committed). At most one notification a day per user (BR5).

## Staging

`docker-compose.staging.yml` (Caddy with HTTPS, nothing else exposed) and the Azure VM guide:
[`deploy/README.md`](deploy/README.md).

## Lint and tests

```
ruff check .
pytest
```

Tests need a separate PostgreSQL database whose name ends with `_test` (the suite empties the `users` table before every test and refuses to run against any other database):

```
docker compose exec postgres-db createdb -U <POSTGRES_USER> moodflow_test
set DATABASE_URL=postgresql+asyncpg://<user>:<password>@localhost:5432/moodflow_test
alembic upgrade head
pytest
```

CI (`.github/workflows/ci.yml`) runs lint, the API schema check, migrations, `alembic check`, the business rules
release gate (`pytest -m critical`) and `pytest` on every push/PR to `main`, then builds both Docker images.
