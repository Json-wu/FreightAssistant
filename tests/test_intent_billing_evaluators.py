"""Unit tests for LangSmith intent+billing evaluators (no LLM)."""

from __future__ import annotations

from types import SimpleNamespace

from evals.intent_billing import (
    eval_billing_options,
    eval_cargo_codes,
    eval_destination,
    eval_postal_code,
    eval_total_weight,
)


def _run(outputs: dict) -> SimpleNamespace:
    return SimpleNamespace(outputs=outputs)


def _example(key_params: dict) -> SimpleNamespace:
    return SimpleNamespace(outputs={"key_params": key_params})


def test_eval_postal_code_match() -> None:
    result = eval_postal_code(
        _run({"intent": {"postal_code": "600089"}}),
        _example({"postal_code": "600089"}),
    )
    assert result.score == 1.0


def test_eval_postal_code_mismatch() -> None:
    result = eval_postal_code(
        _run({"intent": {"postal_code": "700086"}}),
        _example({"postal_code": "600089"}),
    )
    assert result.score == 0.0


def test_eval_total_weight_tolerance() -> None:
    result = eval_total_weight(
        _run({"intent": {"total_weight": 26.1}}),
        _example({"total_weight_kg": 26.0}),
    )
    assert result.score == 1.0


def test_eval_cargo_codes_from_resolved() -> None:
    result = eval_cargo_codes(
        _run(
            {
                "intent": {},
                "resolved_cargo_codes": {
                    "sea_cargo_code": "HDDP-8类",
                    "air_cargo_code": "KDDP-5类",
                },
            }
        ),
        _example({"sea_cargo_code": "HDDP-8类", "air_cargo_code": "KDDP-5类"}),
    )
    assert result.score == 1.0


def test_eval_billing_options_ok() -> None:
    result = eval_billing_options(
        _run(
            {
                "intent": {"total_weight": 110},
                "quote_options": [
                    {
                        "cargo_code": "HDDP-3类",
                        "transport": "sea",
                        "total_fee": 2425,
                        "chargeable_weight_kg": 194,
                    }
                ],
            }
        ),
        _example({"shipping_method_preference": "海派"}),
    )
    assert result.score == 1.0


def test_eval_destination_city_alias() -> None:
    result = eval_destination(
        _run({"intent": {"destination": "印度金奈"}}),
        _example({"destination": "Chennai, India"}),
    )
    assert result.score == 1.0


def test_normalize_keeps_explicit_postal() -> None:
    from schemas.logistics import LogisticsIntent
    from utils.intent_defaults import normalize_logistics_intent

    intent = LogisticsIntent(
        destination="Chennai, India",
        postal_code="600089",
        cargo_name="热转印机",
        total_weight=26,
    )
    normalized = normalize_logistics_intent(intent)
    assert normalized.postal_code == "600089"


def test_eval_billing_options_missing_transport() -> None:
    result = eval_billing_options(
        _run(
            {
                "intent": {"total_weight": 20},
                "quote_options": [
                    {
                        "cargo_code": "HDDP-1类",
                        "transport": "sea",
                        "total_fee": 1000,
                        "chargeable_weight_kg": 20,
                    }
                ],
            }
        ),
        _example({"shipping_method_preference": "空派"}),
    )
    assert result.score == 0.0
