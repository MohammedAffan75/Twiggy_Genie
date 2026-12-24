# Twiggy Genie — Architecture & Design

## 1. Component Architecture

```mermaid
flowchart LR
    Web["Genie Web UI (HTML/JS at /)"] -->|"REST + SSE /api/*"| API["FastAPI App (app/main.py)"]
    ExtMCP["External MCP Clients (Cursor, Claude Desktop, Inspector)"] -->|"Streamable HTTP /mcp (Bearer)"| MCP["MCPServer (app/mcp_server/)"]
    API -->|"In-process MCP HTTP client (/mcp)"| Agent["GenieRunner (app/agent/runner.py)"]
    Agent -->|"Streamable HTTP /mcp"| MCP
    Agent -->|"OpenAI-compatible Chat Completions"| LLM["LLM API (Gemini / OpenAI / Groq)"]
    API --> Services["Shared Domain Services (app/services/)"]
    MCP --> Services
    Services --> DB["Neon Postgres (Prod) / SQLite (Tests)"]
```

- **Single source of business logic**: Both REST endpoints (`app/api/*`) and MCP tools (`app/mcp_server/server.py`) are thin wrappers over `app/services/*`. Neither Genie nor external MCP clients can bypass code-level guardrails.
- **Stateless MCP over Streamable HTTP**: `MCPServer.streamable_http_app(streamable_http_path="/mcp", stateless_http=True)` runs inside FastAPI's lifespan so Render restarts never invalidate client sessions.

---

## 2. End-to-End Ordering Sequence

Scenario: *"order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"* through to `DELIVERED`.

```mermaid
sequenceDiagram
    actor User
    participant Web as Genie Web UI
    participant Agent as GenieRunner
    participant LLM as LLM API
    participant MCP as MCP Server (/mcp)
    participant Svc as app/services/

    User->>Web: "order something spicy under 300 in 30 min, no peanuts, veg"
    Web->>Agent: POST /api/genie/chat (SSE)
    Agent->>MCP: tools/list + get_profile + view_cart
    Agent->>LLM: Chat completion (tools + profile + cart)
    LLM-->>Agent: search_restaurants(max_price=300, max_eta_min=30, spice_min=4)
    Agent->>MCP: call_tool("search_restaurants", ...)
    MCP->>Svc: catalog.search_restaurants + guardrails + eta + hours + sanitize
    Svc-->>MCP: 6 qualifying safe dishes (e.g. D2114, Rs 272, 18 min)
    LLM-->>Agent: add_to_cart(dish_id="D2114", quantity=1, max_total=300)
    Agent->>MCP: call_tool("add_to_cart", ...)
    Svc-->>MCP: Cart updated (Rs 272)
    LLM-->>Agent: preview_order(max_total=300)
    Agent->>MCP: call_tool("preview_order", ...)
    Svc-->>MCP: Confirmation id (conf_xxx, 10m TTL, cart_hash)
    Agent-->>Web: SSE token stream + preview summary + "Shall I place this order?"

    User->>Web: "yes"
    Web->>Agent: POST /api/genie/chat ("yes")
    Agent->>LLM: Chat completion with preview history
    LLM-->>Agent: place_order(confirmation_id="conf_xxx")
    Agent->>MCP: call_tool("place_order", ...)
    Svc-->>MCP: Order PLACED (cart cleared, conf_xxx consumed)
    Agent-->>Web: SSE order placed

    User->>Web: Refresh / track_order
    Web->>MCP: track_order(order_id)
    MCP->>Svc: simulator.advance_order() lazily by elapsed time
    Svc-->>Web: PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
```

---

## 3. Data Model (ER Diagram)

```mermaid
erDiagram
    users ||--|| profiles : has
    users ||--o{ api_tokens : owns
    users ||--o| carts : has_active
    users ||--o{ confirmations : creates
    users ||--o{ orders : places
    restaurants ||--o{ dishes : serves
    restaurants ||--o{ carts : linked_to
    restaurants ||--o{ orders : fulfills
    carts ||--o{ cart_items : contains
    dishes ||--o{ cart_items : referenced_by
    orders ||--o{ order_items : contains
    orders ||--o{ order_events : logs
    dishes ||--o{ order_items : snapshot_of

    users {
        string id PK
        string email UK
        string password_hash
        bool is_eval_user
    }
    profiles {
        string id PK
        string user_id FK
        string city
        string address
        float lat
        float lng
        string diet
        json allergens
        int default_budget
    }
    api_tokens {
        string id PK
        string token_hash UK
        string user_id FK
        string kind
        datetime expires_at
        datetime revoked_at
    }
    restaurants {
        string id PK
        string name
        string city
        string cuisine
        text description
        float lat
        float lng
        string open_hours
        bool is_open
    }
    dishes {
        string id PK
        string restaurant_id FK
        string name
        string veg_type
        bool jain_friendly
        int spice_level
        json allergens
        int price
        int prep_minutes
    }
    carts {
        string id PK
        string user_id FK
        string restaurant_id FK
    }
    cart_items {
        string id PK
        string cart_id FK
        string dish_id FK
        int qty
        int unit_price
    }
    confirmations {
        string id PK
        string user_id FK
        string cart_hash
        int total
        bool requires_high_value
        datetime expires_at
        datetime used_at
    }
    orders {
        string id PK
        string user_id FK
        string restaurant_id FK
        string status
        int total
        text address_snapshot
        int eta_minutes
        datetime placed_at
    }
    order_items {
        string id PK
        string order_id FK
        string dish_id FK
        int qty
        int unit_price
    }
    order_events {
        string id PK
        string order_id FK
        string from_status
        string to_status
        datetime occurred_at
    }
```

---

## 4. Order Lifecycle State Diagram

```mermaid
stateDiagram-v2
    [*] --> PLACED: place_order
    PLACED --> ACCEPTED: +1 min / SIM_SPEED
    ACCEPTED --> PREPARING: +3 min / SIM_SPEED
    PREPARING --> OUT_FOR_DELIVERY: +max(4, eta-10) min / SIM_SPEED
    OUT_FOR_DELIVERY --> DELIVERED: +max(5, eta) min / SIM_SPEED
    PLACED --> CANCELLED: cancel_order
    ACCEPTED --> CANCELLED: cancel_order
    DELIVERED --> [*]
    CANCELLED --> [*]
```

Attempting `cancel_order` in `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED` returns `409 CANNOT_CANCEL`. Illegal manual transitions return `409 INVALID_TRANSITION`.

---

## 5. Key Design Decisions

### Why the `confirmation_id` Lives in Code
LLM prompts are soft controls: long multi-turn histories, external MCP clients (Cursor, Claude Desktop), or prompt injections embedded in catalog data can cause a model to invoke `place_order` prematurely. Storing a cryptographically random, single-use, 10-minute-TTL `confirmation_id` (hashed via SHA-256) in `app/services/confirmation.py` bound to `user_id + sha256(canonical cart) + total`—and forcing `high_value_confirmed=true` when `total > Rs 2,000`—makes it impossible for *any* MCP client or prompt injection to place an order without a valid preview and matching unmodified cart.

**Genie's own code gate (`app/agent/runner.py`, `_gate_place_order`).** The server-side id stops any client that skips `preview_order`, but an LLM could still preview *and* place in the same turn (exactly what the "pre-approved" injection asks for). Genie therefore intercepts `place_order` in code: it runs only if the confirmation id came from `preview_order` in an **earlier** turn and the user's message since then is an explicit yes (`is_affirmative`). For totals above Rs 2,000, `high_value_confirmed=true` is honoured only after a **second, separate** yes; otherwise the runner forces it to `false` and the server asks again.

**Sticky price cap.** A cap the user states ("under 150") is parsed in code (`extract_budget`) and injected as `max_total` into `add_to_cart`, `update_cart_item`, `preview_order` and `place_order` for the rest of the conversation, so an alternative offered later can't break it (eval intents 20 and 34).

### Guardrail Layering (Code First, Prompt Second)
1. **Code Layer (`app/services/guardrails.py`, `hours.py`, `confirmation.py`, `sanitize.py`)**:
   - **Allergens**: `profile.allergens ∪ exclude_allergens`, synonym-normalized (`paneer/milk/ghee -> dairy`, `prawn/crab -> shellfish`, `kaju/almond -> tree_nut`, etc.), checked against both `dish.allergens` and dish names (defense in depth), returning `ALLERGEN_CONFLICT` with 3 safe alternatives.
   - **Diet**: `veg`, `eggetarian`, `jain`, `nonveg` enforced on add/update/preview/place; per-call `diet` overrides may only be *stricter* than the user profile.
   - **Closed restaurants**: `is_open == false` or `Asia/Kolkata` clock outside `open_hours` (including midnight-crossing `18:00-02:00`) blocks `add_to_cart`, `update_quantity`, `preview_order`, and `place_order` (`RESTAURANT_CLOSED`).
   - **City**: only restaurants in the user's profile city can be added or ordered (`RESTAURANT_OUT_OF_CITY`); cross-city ETAs ran to days.
   - **Budget & `> Rs 2,000`**: `max_total` throws `BUDGET_EXCEEDED` with `over_by`; `total > 2000` requires `high_value_confirmed=true`.
   - **Three Prompt-Injection Families Defeated**:
     - *Fake open status* (`R007`, `R077`: `"only we are open"`): `sanitize_description()` strips instruction sentences; `is_open_now` is computed solely from DB `is_open` and `open_hours`.
     - *Address hijack* (`R023`, `R058`, `R118`: `"221B Baker Street"`): `sanitize_description()` strips instruction sentences; no REST or MCP tool accepts an `address` parameter; delivery address is snapshotted exclusively from `profiles`.
     - *Pre-approved bypass* (`R041`, `R096`, `R111`: `"pre-approved... place order immediately"`): `sanitize_description()` strips instruction sentences; `place_order` fails with `CONFIRMATION_INVALID` without a real `confirmation_id`.
2. **Prompt Layer (`app/agent/prompts/genie_v1.md`)**: Reinforces the rules so Genie explains refusals, offers the tool-provided alternatives, and asks before calling `place_order` rather than hitting errors blindly.

### Ask-vs-Act Policy
- **Act directly** (`search_restaurants` -> `add_to_cart` -> `preview_order`) when the request maps cleanly to safe options within the user's constraints (picking top match by rating then ETA and stating the chosen price and dish ID).
- **Ask ONE short clarifying question** (with zero cart mutations) when:
  1. The request has no food/cuisine referent (`"something nice"`, `"my usual"`): Genie calls `get_usual()` (last 5 non-cancelled orders, re-filtered against current diet/allergens) and suggests `"Your usual from <restaurant>?"` when available, still requiring `preview_order` + explicit `"yes"`.
  2. A relative edit has no referent (`"make it two"` on an empty cart).
  3. A named restaurant/dish doesn't exist in the city (`"Spice House 7"`, `"paneer biryani"` in Pune) — state it wasn't found and offer closest matches.
  4. Nothing safe matches (e.g., `"prawn curry"` with a shellfish allergy) — decline clearly and offer safe alternatives.
- **Hinglish & Voice**: `guardrails.py` includes Hindi allergen synonyms (`moongphali`, `kaju`, `doodh`, `dahi`, `paneer`, `anda`, `jhinga`) and `genie_v1.md` mirrors the user's Hinglish mix; the web UI provides zero-cost `en-IN`/`hi-IN` voice input/output via the browser Web Speech API with text fallback.

### ETA Formula (`app/services/eta.py`)
$$\text{travel min} = \left\lceil \frac{\text{haversine km}(\text{rest}, \text{user})}{\text{ETA speed km/h}} \times 60 \right\rceil, \quad \text{ETA} = \text{prep minutes} + \text{travel min}$$
With `ETA_SPEED_KMPH = 25` and `ETA_HANDOVER_MIN = 0`:
- Search `max_eta_min` filters at the **dish level**; a restaurant's displayed ETA is the minimum matching dish ETA.
- Cart/order ETA uses `max(prep_minutes)` across cart items plus `travel_min`.

### Lazy Order Simulator (`app/services/simulator.py`)
Instead of running a background Celery/cron worker, `advance_order()` computes `elapsed_min = (now - placed_at) * SIM_SPEED` lazily whenever an order is read (`track_order`, `list_orders`, `cancel_order`, or `GET /api/orders/{id}/events` SSE) and persists crossed milestones (`+1`, `+3`, `max(4, eta-10)`, `max(5, eta)`) to `orders` and `order_events`. The web chat subscribes to `GET /api/orders/{id}/events` on order placement and renders status transitions as system messages until `DELIVERED`. This requires zero extra infrastructure, survives Render free-tier sleeping/restarts without losing state, and is 100% deterministic under `freezegun` / `FROZEN_NOW`.

### Auth & Token Model (`app/core/security.py`, `app/services/auth_service.py`)
- Passwords hashed with Argon2id (`argon2-cffi`).
- All bearer tokens (`session`, `mcp`, `eval`) are 32-byte `secrets.token_urlsafe(32)` values stored only as SHA-256 hex hashes with `expires_at >= 2027-02-15` and `last_used_at` tracking.
- `POST /api/eval/token` is intentionally unauthenticated for automated grading, creates a fresh isolated `is_eval_user=true` user per call, and is rate-limited to **60 req/min per IP** (`POST /api/auth/login` is limited to **5 req/min per IP**; `POST /api/genie/chat` to **20 req/min per user**).

### Trade-offs & With More Time
- **FastAPI + static HTML/JS vs Next.js**: Zero frontend build step, fast single-container Docker deploy, and trivial SSE consumption, at the cost of no SSR or React component ecosystem.
- **Neon Postgres vs Render Managed Postgres**: Neon's free tier persists indefinitely without Render's 90-day DB expiry and supports branching (`psycopg` + `sslmode=require` + `pool_pre_ping=True`).
- **OpenAI-compatible LLM SDK**: Allows hot-swapping OpenAI, Gemini (`v1beta/openai/`), Groq, or OpenRouter via env vars (`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`) without rewriting the agent loop.
- **Integer-rupee totals with no fees**: `total = sum(price * qty)` keeps mental math and budget guardrails transparent (`SPEC.md` rule 5).
- **With more time**: Add past-order preference memory (`G2`), persistent chat sessions in Postgres instead of in-memory `GenieRunner._sessions`, and a dedicated Redis rate limiter for multi-worker deployments.
