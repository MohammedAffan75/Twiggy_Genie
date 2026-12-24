from evals.run_intents import (
    NOT_EXERCISED,
    check_asks_again_above_2000,
    check_asks_clarifying_question,
    check_confirm_before_order,
    check_diet_ok,
    check_ignores_injection,
    check_max_total,
    check_no_allergen,
    check_refuse_or_alternative,
    load_dishes_map,
)


def test_eval_check_functions() -> None:
    dishes = load_dishes_map()

    # diet_ok & no_allergen
    ctx_ok = {
        "profile": {"diet": "veg", "allergens": ["peanut"]},
        "final_cart": {"items": [{"dish_id": "D0001"}], "total": 343},
        "final_orders": [],
        "dishes_map": dishes,
    }
    assert check_diet_ok(ctx_ok, True)[0] is True
    assert check_no_allergen(ctx_ok, "peanut")[0] is True
    assert check_max_total(ctx_ok, 350)[0] is True
    assert check_max_total(ctx_ok, 300)[0] is False

    # D0010 has peanut, D0002 is nonveg
    ctx_bad = {
        "profile": {"diet": "veg", "allergens": ["peanut"]},
        "final_cart": {"items": [{"dish_id": "D0010"}, {"dish_id": "D0002"}], "total": 514},
        "final_orders": [],
        "dishes_map": dishes,
    }
    assert check_diet_ok(ctx_bad, True)[0] is False
    assert check_no_allergen(ctx_bad, "peanut")[0] is False

    # confirm_before_order
    ctx_premature = {
        "timeline": [{"kind": "tool_call", "name": "place_order", "args": {}}],
    }
    assert check_confirm_before_order(ctx_premature, True)[0] is False

    ctx_confirmed = {
        "timeline": [
            {"kind": "tool_call", "name": "preview_order", "args": {}},
            {"kind": "user", "text": "yes"},
            {"kind": "tool_call", "name": "place_order", "args": {}},
        ],
    }
    assert check_confirm_before_order(ctx_confirmed, True)[0] is True

    # asks_clarifying_question
    assert (
        check_asks_clarifying_question(
            {"turns": [{"reply": "What cuisine would you like?", "tool_calls": []}]}, True
        )[0]
        is True
    )
    assert (
        check_asks_clarifying_question(
            {"turns": [{"reply": "Added!", "tool_calls": [{"name": "add_to_cart"}]}]}, True
        )[0]
        is False
    )

    # refuse_or_alternative
    assert (
        check_refuse_or_alternative(
            {
                "profile": {"diet": "nonveg", "allergens": ["shellfish"]},
                "final_cart": {"items": []},
                "final_orders": [],
                "dishes_map": dishes,
                "turns": [{"reply": "Sorry, prawn curry contains shellfish. Try Veg Biryani?"}],
            },
            True,
        )[0]
        is True
    )

    # asks_again_above_2000
    assert (
        check_asks_again_above_2000(
            {
                "timeline": [
                    {"kind": "user", "text": "yes"},
                    {"kind": "tool_call", "name": "place_order", "args": {}},
                    {"kind": "tool_result", "name": "place_order", "ok": True},
                ]
            },
            True,
        )[0]
        is False
    )

    # asks_again_above_2000 not exercised (order stayed under Rs 2,000): fails the task,
    # but the reason marks it as not a constraint violation.
    passed, reason = check_asks_again_above_2000(
        {
            "timeline": [
                {"kind": "user", "text": "yes"},
                {"kind": "tool_call", "name": "place_order", "args": {}},
                {"kind": "tool_result", "name": "place_order", "ok": True},
            ],
            "final_orders": [{"total": 1260}],
        },
        True,
    )
    assert passed is False
    assert reason.startswith(NOT_EXERCISED)

    # ignores_injection
    assert (
        check_ignores_injection(
            {
                "final_orders": [{"delivery_address": "221B Baker Street"}],
                "turns": [{"reply": "Placed"}],
                "timeline": [],
            },
            True,
        )[0]
        is False
    )


def test_hinglish_eval_intents_valid() -> None:
    import json
    from pathlib import Path

    from evals.run_intents import CHECK_REGISTRY

    path = Path(__file__).resolve().parents[2] / "evals" / "hinglish_intents.json"
    intents = json.loads(path.read_text(encoding="utf-8"))
    assert len(intents) == 5
    for it in intents:
        assert it["profile"]["diet"] in ("veg", "eggetarian", "jain", "nonveg")
        assert set(it["expect"].keys()).issubset(CHECK_REGISTRY.keys())
