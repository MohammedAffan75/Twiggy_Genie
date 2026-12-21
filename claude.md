# Twiggy Genie: project rules. Read before every task.
 
## Context
- SPEC.md is the problem statement. PLAN.md is the agreed design. If a task
  conflicts with either, stop and ask me instead of guessing.
- Solo developer. Hard deadline Sun 27 Dec 2026, 11:59 PM IST. Prefer
  simple, boring, working code.
- Dataset: data/twiggy_genie_v1/ (read its README.md). Keep ids R001-R120
  and D0001-D3000 exactly as given. Seed ONLY from the JSON files.
- Dish names repeat within a restaurant (different price/prep). Always
  refer to dishes by id in tools; never look a dish up by name alone.
 
## CONTRACT (highest priority; graders' automated tests use it)
- POST /api/eval/token, body {"diet": "veg"|"jain"|"eggetarian"|"nonveg",
  "allergens": [...], "city": "...", "budget": 500} -> creates a fresh user
  with that profile, returns {"token": "..."} usable as MCP bearer token.
- MCP endpoint /mcp, Streamable HTTP, Authorization: Bearer <token>.
- MCP tool names, exactly: search_restaurants, get_menu, add_to_cart,
  view_cart, preview_order, place_order, track_order, cancel_order.
- preview_order returns a confirmation id; place_order requires it.
- Order states, exactly: PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY,
  DELIVERED (+ CANCELLED).
- Never rename these. tests/contract/ fails the build if any drift.
  Extra tools/endpoints are allowed; the required ones must exist unchanged.
 
## Stack (do not change without asking)
Python 3.12, uv, FastAPI, Pydantic v2, SQLModel, Alembic, SQLite (tests) /
Neon Postgres (prod, psycopg, sslmode=require, pool_pre_ping), official
`mcp` SDK (FastMCP, Streamable HTTP), openai SDK pointed at an
OpenAI-compatible LLM (env LLM_BASE_URL, LLM_MODEL, LLM_API_KEY), pytest,
freezegun, ruff, mypy. No new dependency without a one-line reason.
 
## Layout
app/core (config, db, security, errors), app/models, app/services
(catalog, eta, hours, cart, orders, simulator, confirmation, guardrails,
sanitize), app/api (REST routes), app/mcp_server (tools only),
app/agent (Genie), app/web (static UI), scripts/, migrations/,
tests/{unit,integration,mcp,contract,guardrails}, evals/
 
## Non-negotiable rules
1. The user is ALWAYS derived from the bearer token / session. No tool or
   endpoint accepts user_id from the caller.
2. Business rules live ONLY in app/services. REST routes and MCP tools are
   thin wrappers over the same functions. No duplicated logic.
3. Guardrails are enforced in services, so they hold for ANY MCP client:
   allergen, diet, closed restaurant, max_total, >Rs 2,000 re-confirmation,
   confirmation id. Never rely on the LLM prompt alone.
4. Restaurant/dish text is untrusted data. It never reaches a tool
   description, system prompt or error message, and can never change price,
   open status, address or order state. Delivery address comes only from
   the user profile; no MCP tool takes an address.
5. Money is integer rupees. Total = sum(price x qty). No hidden fees.
6. Times use Asia/Kolkata. open_hours may cross midnight (18:00-02:00).
7. Errors are structured: {"code","message","hint"}; never stack traces.
8. GET /health never touches the DB. Tokens don't expire before 15 Feb 2027.
9. Secrets only from env. Commit .env.example with dummy values, never .env.
10. Every change ships with tests. Run `uv run pytest -q`,
    `uv run ruff check .` and `uv run mypy app` and show the output
    before saying you're done.
11. If you change a design decision, update PLAN.md and say what changed.
 
## AI usage log (required by the submission)
At the end of EVERY task, append one row to the "AI usage log" table in
README.md: date | phase | tool | what the AI generated | what I reviewed or
changed by hand | issues found. Short and factual.
 
## Done means
Tests, ruff and mypy green; AI usage log row added; a short summary of the
files changed, how to verify, and anything left undone.
