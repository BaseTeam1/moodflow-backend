# moodflow-backend

FastAPI + SQLAlchemy (asyncpg) + PostgreSQL API for MoodFlow.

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

## Full stack in Docker

```
docker compose up -d --build
```

Starts `postgres-db`, `fastapi-backend` (applies migrations on start, serves on :8000) and `pgweb`.
Stop the backend container before running `uvicorn` locally, both use port 8000.

## Lint and tests

```
ruff check .
pytest
```

CI (`.github/workflows/ci.yml`) runs lint, migrations, `alembic check` and `pytest` on every push/PR to `main`.
