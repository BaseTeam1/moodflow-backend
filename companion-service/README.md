# companion-service

The MoodFlow AI companion model as a separate HTTP service. The contract with the backend is in
[`../docs/companion-api.md`](../docs/companion-api.md); read it first.

Supported engines (`COMPANION_ENGINE`):

- **`stub`** (default): fixed supportive reply, `crisis: false`, and a neutral draft (`score: 3`) from
  `/v1/extract`. For wiring and tests without a model key.
- **`anymodel`**: OpenAI-compatible LLM integration via [AnyModel](https://anymodel.org), defaulting to
  `am/nemotron-3-ultra-550b-a55b` (`model` reported as `am/nemotron-3-ultra-550b-a55b/p1` with prompt version).

## Where the model goes

- `companion/engine.py`: `StubEngine`, `AnyModelEngine`, and `build_engine`. Raise `EngineUnavailable` when the
  provider is down, timed out, or out of quota (→ 503).
- `companion/prompts.py`: `PROMPT_VERSION`, structured JSON output schema (`reply`, `crisis`), and `uk`/`en`
  system prompts for `teen` and `adult`. `EXTRACT_PROMPT_VERSION` and the `/v1/extract` prompt and schema
  (mood draft for BR3).

Rules that hold for any engine (details in the contract): no diagnoses, no phone numbers or links in
the reply, never log message text, set `crisis: true` when you see risk. For AnyModel privacy, enable
**Ghost Mode** (zero-retention) on your API key in AnyModel settings; requests also send `store: false`.

## Settings (env)

| Var | Default | |
|---|---|---|
| `COMPANION_API_KEY` | required | Shared secret (16+ chars); the backend sends it as `X-Companion-Key`. |
| `COMPANION_ENGINE` | `stub` | Engine created by `build_engine`: `stub` or `anymodel`. |
| `ANYMODEL_API_KEY` | required for `anymodel` | AnyModel bearer token (`sk-...`). |
| `ANYMODEL_BASE_URL` | `https://anymodel.org/v1` | OpenAI-compatible API base URL. |
| `ANYMODEL_MODEL` | `am/nemotron-3-ultra-550b-a55b` | Upstream model ID. |
| `ANYMODEL_TIMEOUT_SECONDS` | `18.0` | Upstream request timeout (< backend's 20 s timeout). |
| `ANYMODEL_REASONING_EFFORT` | `none` | Reasoning effort (`none`, `low`, `medium`, `high`). `none` keeps p95 under 20 s. |

## Run

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export COMPANION_API_KEY=dev-key-0123456789
export COMPANION_ENGINE=anymodel
export ANYMODEL_API_KEY=your-anymodel-key
uvicorn companion.main:create_app --factory --reload --port 8100
pytest
```

From `moodflow-backend/` with Docker: `docker compose up -d --build companion-ml`
(set `COMPANION_API_KEY`, `COMPANION_ENGINE=anymodel`, and `ANYMODEL_API_KEY` in `moodflow-backend/.env`).
Swagger: http://localhost:8100/docs
