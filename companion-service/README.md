# companion-service

The MoodFlow AI companion model as a separate HTTP service. The contract with the backend is in
[`../docs/companion-api.md`](../docs/companion-api.md); read it first.

Right now it runs a **stub engine** (fixed reply, `crisis: false`) so the backend can be wired up
before the real model exists.

## Where the model goes

`companion/engine.py`: write a class with `name`, `model` and `async def reply(request) -> ReplyResponse`,
register it in `build_engine`, and select it with `COMPANION_ENGINE`. Raise `EngineUnavailable` when the
provider is down or out of quota (→ 503). The system prompt, the provider choice and its keys belong here.

Rules that hold for any engine (details in the contract): no diagnoses, no phone numbers or links in
the reply, never log message text, set `crisis: true` when you see risk.

## Settings (env)

| Var | Default | |
|---|---|---|
| `COMPANION_API_KEY` | required | Shared secret; the backend sends it as `X-Companion-Key`. |
| `COMPANION_ENGINE` | `stub` | Which engine `build_engine` creates. |

## Run

```
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements-dev.txt
set COMPANION_API_KEY=dev-key
uvicorn companion.main:create_app --factory --reload --port 8100
pytest
```

From `moodflow-backend/` with Docker: `docker compose up -d --build companion-ml`
(set `COMPANION_API_KEY` in `moodflow-backend/.env`). Swagger: http://localhost:8100/docs
