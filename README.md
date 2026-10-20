# moodflow-backend

FastAPI + SQLAlchemy (asyncpg) + PostgreSQL API for MoodFlow.

## Setup

```
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements-dev.txt
copy .env.example .env
docker compose up -d
alembic upgrade head
uvicorn app.main:app --reload
```

Docs: http://localhost:8000/docs

## Lint

```
ruff check .
```
