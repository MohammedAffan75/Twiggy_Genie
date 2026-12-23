# Twiggy Genie

## What it is
Twiggy Genie is a food-delivery commerce backend, remote Streamable HTTP MCP server (`/mcp`), and AI ordering agent ("Genie") built with FastAPI, SQLModel, and the official Python MCP SDK. It serves 120 restaurants and 3,000 dishes across 6 Indian cities with code-enforced dietary, allergen, closed-restaurant, confirmation, and prompt-injection guardrails.

## Live demo
- **URL**: *Pending deployment on Render*
- **Health check**: `<live-url>/health`

## Get a test token
Local:
```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Live:
```bash
curl -X POST https://twiggy-genie-7gia.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```
Returns `{"token": "..."}` usable as `Authorization: Bearer <token>` for `/mcp` and REST endpoints.

## Test logins
Seeded by `python -m scripts.seed` (password from `SEED_DEMO_PASSWORD`, default `twiggy-demo-123` in `.env.example`):
- `veg.peanut@twiggy.local` — `veg`, allergens `["peanut"]`, `Bengaluru`
- `jain.gluten@twiggy.local` — `jain`, allergens `["gluten"]`, `Mumbai`
- `nonveg.shellfish@twiggy.local` — `nonveg`, allergens `["shellfish"]`, `Chennai`

Rate limits: `POST /api/auth/login` is limited to 5 req/min per IP; `POST /api/eval/token` is limited to 60 req/min per IP.

## Local setup
```bash
cp .env.example .env
uv sync --dev
uv run alembic upgrade head
uv run python -m scripts.seed --if-empty
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

## Environment variables (.env.example)
See [.env.example](.env.example) for all configuration keys (`DATABASE_URL`, `SECRET_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_PRICE_IN_PER_M`, `LLM_PRICE_OUT_PER_M`, `TIMEZONE`, `ETA_SPEED_KMPH`, `ETA_HANDOVER_MIN`, `FROZEN_NOW`, `SIM_SPEED`, `HIGH_VALUE_THRESHOLD`, `CONFIRMATION_TTL_MIN`, `TOKEN_EXPIRES_AT`, `ENV`, `GIT_SHA`).

## Connect an MCP client
- **MCP Inspector**:
  - Transport: **Streamable HTTP**
  - URL: `https://twiggy-genie-7gia.onrender.com/mcp` (or `http://localhost:8000/mcp`)
  - Header: `Authorization: Bearer <token>`

- **Cursor** (`~/.cursor/mcp.json`):
  ```json
  {
    "mcpServers": {
      "twiggy-genie": {
        "url": "https://twiggy-genie-7gia.onrender.com/mcp",
        "headers": {
          "Authorization": "Bearer <token>"
        }
      }
    }
  }
  ```

- **Claude Desktop** (`claude_desktop_config.json`):
  ```json
  {
    "mcpServers": {
      "twiggy-genie": {
        "command": "npx",
        "args": [
          "mcp-remote",
          "https://twiggy-genie-7gia.onrender.com/mcp",
          "--header",
          "Authorization: Bearer <token>"
        ]
      }
    }
  }
  ```

## Feature status

| Feature | Status | Notes |
|---|---|---|
| M1 Auth and profile | Done | Signup, login, logout, profile, MCP tokens, `/api/eval/token`, seeding |
| M2 Commerce API | Done | Catalog search, menu safety, ETA, open-hours, cart, order simulator |
| M3 MCP server | Done | Streamable HTTP `/mcp`, `MCPServer` + `TokenVerifier`, 12 typed tools, confirmation flow |
| M4 Genie agent | Done | `app/agent/runner.py` (MCP client + streaming OpenAI loop), `genie_v1.md`, JSONL traces |
| M5 Guardrails in code | Done | Allergen synonyms + name check, stricter-only diet, budget, `> ₹2,000`, `sanitize_description` |
| M6 Evals | Planned | End-to-end runner for `intents.json` |
| G1 Streaming + tool trace | Done | `POST /api/genie/chat` SSE + vanilla JS web UI at `/` |
| G2 Preference memory | Planned | Past-order suggestions |
| G3 Live order tracking | Planned | SSE status updates pushed to UI |
| Bonus | Planned | TBD |

## Evals
*Eval results across `data/twiggy_genie_v1/intents.json` will be recorded here in Phase 8 (M6).*

## Running tests
```bash
uv run pytest -q
uv run ruff check .
uv run mypy app
```

## AI usage log

| Date | Phase | Tool | What the AI generated | What I reviewed or changed by hand | Issues found |
|---|---|---|---|---|---|
| 2026-12-22 | Phase 0 (Skeleton) | Antigravity | `PLAN.md`, `pyproject.toml`, `app/` skeleton, Alembic setup, `tests/`, CI, `Dockerfile`, `render.yaml`, `README.md` | Verified contract schemas, dataset IDs, and health/config behavior | None |
| 2026-12-22 | Phase 1 (M1 + Seed) | Antigravity | SQLModel models, initial Alembic migration, Argon2 auth, bearer tokens, `/api/me/profile`, `/api/eval/token`, `scripts/seed.py`, M1 tests | Verified rate limits, 404 isolation, and dataset validation | None |
| 2026-12-22 | Phase 2 (M2 Commerce) | Antigravity | `hours`, `eta`, `guardrails`, `catalog`, `cart`, `simulator`, `orders` services, REST routes, M2 unit/integration tests | Verified Intent 1 filter results, midnight hours, cart mismatch, and lazy simulator | None |
| 2026-12-22 | Phase 3 (M3 MCP + Confirm) | Antigravity | `confirmation.py`, `app/mcp_server/` (`MCPServer`, `TokenVerifier`, 12 typed tools, annotations), `/mcp` mount, MCP HTTP tests | Checked `mcp 2.4.0` v2 API (`MCPServer` vs `FastMCP`), stateless HTTP + lifespan session manager | None |
| 2026-12-22 | Phase 4 (M5 Guardrails) | Antigravity | `guardrails.py` (allergen synonyms, name check, 3 safe alternatives, stricter-only diet, `BUDGET_EXCEEDED`), `sanitize.py` (`sanitize_description`), `tests/guardrails/test_guardrails.py` | Verified all 3 injection families and 13+ MCP guardrail scenarios | None |
| 2026-12-22 | Phase 5 (M4 + G1 Genie & Web) | Antigravity | `app/agent/prompts/genie_v1.md`, `app/agent/runner.py` (MCP client + streaming loop + JSONL traces), `app/api/genie.py` (SSE + 20/min rate limit), `app/web/` UI, `tests/agent/test_genie_runner.py` | Verified offline scripted-LLM tests (`>2000` two-yes gate, allergen recovery, empty-cart question, rate limit) | None |
| 2026-12-23 | Phase 5 Bugfix (Gemini streaming) | Antigravity | Regression tests and fixes in `app/agent/runner.py` and `app/core/config.py` for Gemini `extra_content` (`thought_signature`), single system message, schema simplification, history rollback, and empty-reply fallback | Verified failing reproduction tests first, then full suite green | Fixed `ExceptionGroup` catch in rollback test |
| 2026-12-23 | Phase 5 Bugfix (Postgres FK delete) | Antigravity | Added FK-enforced reproduction test in `tests/unit/test_m2_catalog_cart_orders.py`; flushed `CartItem` deletes before `Cart` delete in `orders.py` and `cart.py` | Verified test failed with `PRAGMA foreign_keys = ON` before fix, then full suite green | None |

## Known limitations
- Skeleton phase: commerce, auth, MCP tools, and Genie agent endpoints are not yet implemented (`tests/contract/test_contract.py` tests are marked `xfail` until Phases 1 and 4).
