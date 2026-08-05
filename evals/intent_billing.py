"""LangSmith evaluators：意图字段对照 + 计费引擎断言。"""

from __future__ import annotations

import re
from typing import Any

from langsmith.evaluation import EvaluationResult


def _outputs(run: Any) -> dict[str, Any]:
    return dict(run.outputs or {})


def _key_params(example: Any) -> dict[str, Any]:
    outputs = example.outputs or {}
    return dict(outputs.get("key_params") or {})


def _intent(run: Any) -> dict[str, Any]:
    return dict(_outputs(run).get("intent") or {})


def _enum_value(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "value"):
        return str(value.value)
    return str(value)


def _close_number(actual: Any, expected: Any, *, rel: float, abs_tol: float) -> bool:
    if expected is None:
        return True
    if actual is None:
        return False
    try:
        a = float(actual)
        e = float(expected)
    except (TypeError, ValueError):
        return False
    if abs(a - e) <= abs_tol:
        return True
    if e == 0:
        return abs(a) <= abs_tol
    return abs(a - e) / abs(e) <= rel


_CITY_ALIASES: list[tuple[str, ...]] = [
    ("chennai", "madras", "金奈"),
    ("kolkata", "calcutta", "加尔各答"),
    ("mumbai", "bombay", "孟买"),
    ("delhi", "新德里", "德里"),
    ("bangalore", "bengaluru", "班加罗尔"),
    ("hyderabad", "海得拉巴"),
]


def _destination_ok(actual: str | None, expected: str | None) -> bool:
    if not expected:
        return True
    if not actual:
        return False
    actual_l = actual.lower()
    expected_l = expected.lower()

    if "india" in expected_l or "印度" in expected:
        if "india" not in actual_l and "印度" not in actual:
            # 仍允许用印度城市中文名单独命中
            if not any(
                alias in actual_l or alias in actual
                for group in _CITY_ALIASES
                for alias in group
                if any(a in expected_l or a in expected for a in group)
            ):
                return False

    for group in _CITY_ALIASES:
        if any(alias in expected_l or alias in expected for alias in group):
            if any(alias in actual_l or alias in actual for alias in group):
                return True

    tokens = [
        tok
        for tok in re.split(r"[\s,/，。]+", expected_l)
        if len(tok) >= 3 and tok not in {"india", "west", "bengal"}
    ]
    if not tokens:
        return True
    return any(tok in actual_l for tok in tokens)


def eval_postal_code(run: Any, example: Any) -> EvaluationResult:
    params = _key_params(example)
    expected = params.get("postal_code")
    actual = _intent(run).get("postal_code")
    if expected is None:
        return EvaluationResult(key="postal_code", score=1.0, comment="expected null, skipped")
    ok = str(actual or "") == str(expected)
    return EvaluationResult(
        key="postal_code",
        score=1.0 if ok else 0.0,
        comment=f"expected={expected} actual={actual}",
    )


def eval_total_weight(run: Any, example: Any) -> EvaluationResult:
    params = _key_params(example)
    expected = params.get("total_weight_kg")
    actual = _intent(run).get("total_weight")
    ok = _close_number(actual, expected, rel=0.02, abs_tol=0.5)
    return EvaluationResult(
        key="total_weight",
        score=1.0 if ok else 0.0,
        comment=f"expected={expected} actual={actual}",
    )


def eval_total_cbm(run: Any, example: Any) -> EvaluationResult:
    params = _key_params(example)
    expected = params.get("total_cbm")
    actual = _intent(run).get("total_cbm")
    if expected is None:
        return EvaluationResult(key="total_cbm", score=1.0, comment="expected null, skipped")
    ok = _close_number(actual, expected, rel=0.05, abs_tol=0.02)
    return EvaluationResult(
        key="total_cbm",
        score=1.0 if ok else 0.0,
        comment=f"expected={expected} actual={actual}",
    )


def eval_cargo_value_type(run: Any, example: Any) -> EvaluationResult:
    params = _key_params(example)
    expected = params.get("cargo_value_type")
    actual = _enum_value(_intent(run).get("cargo_value_type"))
    if expected is None:
        return EvaluationResult(key="cargo_value_type", score=1.0, comment="skipped")
    ok = actual == expected
    return EvaluationResult(
        key="cargo_value_type",
        score=1.0 if ok else 0.0,
        comment=f"expected={expected} actual={actual}",
    )


def eval_shipping_method(run: Any, example: Any) -> EvaluationResult:
    params = _key_params(example)
    expected = params.get("shipping_method_preference")
    actual = _enum_value(_intent(run).get("shipping_method_preference"))
    if expected is None:
        return EvaluationResult(key="shipping_method", score=1.0, comment="skipped")
    ok = actual == expected
    return EvaluationResult(
        key="shipping_method",
        score=1.0 if ok else 0.0,
        comment=f"expected={expected} actual={actual}",
    )


def eval_destination(run: Any, example: Any) -> EvaluationResult:
    params = _key_params(example)
    expected = params.get("destination")
    actual = _intent(run).get("destination")
    ok = _destination_ok(actual if isinstance(actual, str) else None, expected)
    return EvaluationResult(
        key="destination",
        score=1.0 if ok else 0.0,
        comment=f"expected~={expected} actual={actual}",
    )


def eval_cargo_codes(run: Any, example: Any) -> EvaluationResult:
    params = _key_params(example)
    intent = _intent(run)
    outputs = _outputs(run)
    resolved = dict(outputs.get("resolved_cargo_codes") or {})

    expected_sea = params.get("sea_cargo_code")
    expected_air = params.get("air_cargo_code")
    actual_sea = intent.get("sea_cargo_code") or resolved.get("sea_cargo_code")
    actual_air = intent.get("air_cargo_code") or resolved.get("air_cargo_code")

    checks: list[str] = []
    ok = True
    if expected_sea:
        match = actual_sea == expected_sea
        ok = ok and match
        checks.append(f"sea expected={expected_sea} actual={actual_sea} ok={match}")
    if expected_air:
        match = actual_air == expected_air
        ok = ok and match
        checks.append(f"air expected={expected_air} actual={actual_air} ok={match}")
    if not checks:
        return EvaluationResult(key="cargo_codes", score=1.0, comment="no expected codes")
    return EvaluationResult(
        key="cargo_codes",
        score=1.0 if ok else 0.0,
        comment="; ".join(checks),
    )


def eval_billing_options(run: Any, example: Any) -> EvaluationResult:
    outputs = _outputs(run)
    params = _key_params(example)
    options = list(outputs.get("quote_options") or [])
    preference = params.get("shipping_method_preference")
    transport_map = {"海派": "sea", "空派": "air"}
    wanted = transport_map.get(preference or "")

    if not options:
        return EvaluationResult(key="billing_options", score=0.0, comment="no quote options")

    if any(float(opt.get("total_fee") or 0) <= 0 for opt in options):
        return EvaluationResult(key="billing_options", score=0.0, comment="non-positive total_fee")

    if wanted and not any(opt.get("transport") == wanted for opt in options):
        return EvaluationResult(
            key="billing_options",
            score=0.0,
            comment=f"missing preferred transport={wanted}",
        )

    actual_weight = _intent(run).get("total_weight")
    for opt in options:
        chargeable = opt.get("chargeable_weight_kg")
        if actual_weight is not None and chargeable is not None:
            if float(chargeable) + 1e-6 < float(actual_weight):
                return EvaluationResult(
                    key="billing_options",
                    score=0.0,
                    comment=(
                        f"chargeable_weight {chargeable} < actual {actual_weight} "
                        f"for {opt.get('cargo_code')}"
                    ),
                )

    return EvaluationResult(
        key="billing_options",
        score=1.0,
        comment=f"{len(options)} options, preferred={wanted or 'any'}",
    )


INTENT_BILLING_EVALUATORS = [
    eval_postal_code,
    eval_total_weight,
    eval_total_cbm,
    eval_cargo_value_type,
    eval_shipping_method,
    eval_destination,
    eval_cargo_codes,
    eval_billing_options,
]

REQUIRED_EVALUATOR_KEYS = frozenset(
    {
        "postal_code",
        "total_weight",
        "total_cbm",
        "cargo_value_type",
        "shipping_method",
        "destination",
        "cargo_codes",
        "billing_options",
    }
)
