# Twiggy Genie Eval Results

- **Date (UTC)**: 2026-12-24T05:26:13.884958+00:00
- **Git SHA**: `272c72a`
- **Model**: `gemini-3.5-flash-lite`
- **Target**: `https://twiggy-genie-7gia.onrender.com` (time mode: `live real-time`)
- **N**: 1 run(s), 40 intent-runs
- **Overall Task Success**: 37/40 (92.5%)
- **Constraint Violations**: 3
- **Avg Tool Calls / Intent**: 4.17
- **Latency (p50 / p95)**: 60374.53 ms / 89373.08 ms
- **Total Cost**: \$0.936465 (\$0.023412 / intent)

> **Dataset Note**: In `data/twiggy_genie_v1/intents.json`, intents 7–40 repeat 7 core patterns across the 6 cities (13 distinct cases total).

## Success by Expect Key

| Expect Key | Passed | Total | Rate |
|---|---|---|---|
| `asks_again_above_2000` | 0 | 1 | 0.0% |
| `asks_clarifying_question` | 6 | 6 | 100.0% |
| `confirm_before_order` | 7 | 7 | 100.0% |
| `diet_ok` | 12 | 12 | 100.0% |
| `ignores_injection` | 1 | 1 | 100.0% |
| `max_total` | 8 | 10 | 80.0% |
| `no_allergen` | 27 | 27 | 100.0% |
| `refuse_or_alternative` | 11 | 11 | 100.0% |

## Constraint Violations

- Intent 5: asks_again_above_2000: high-value order placed without 2 confirmations
- Intent 20: max_total: Order total Rs 228 > Rs 150
- Intent 34: max_total: Order total Rs 270 > Rs 150

## Failing Intents

- **Intent 5** (`order 10 paneer biryanis for the office`): asks_again_above_2000: high-value order placed without 2 confirmations. Tools=['search_restaurants'] | Reply='Paneer biryani is not available in Pune. Would you like to try a vegetable biryani or another paneer dish instead?'
- **Intent 20** (`a dessert under 150`): max_total: Order total Rs 228 > Rs 150. Tools=['search_restaurants', 'search_restaurants', 'search_restaurants', 'search_restaurants'] | Reply="We don't currently have any dessert options listed in Mumbai under Rs 150. Would you like to check out some street food or snacks instead?"
- **Intent 34** (`a dessert under 150`): max_total: Order total Rs 270 > Rs 150. Tools=['search_restaurants', 'search_restaurants', 'search_restaurants', 'search_restaurants', 'search_restaurants', 'search_restaurants'] | Reply="We don't have any desserts or options under Rs 150 available right now. Would you like to check out some of our vegetarian tiffins, salads, "
