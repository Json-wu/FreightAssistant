"""Step 8 自测：计费引擎回归（基于 mock_cases 关键参数）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from schemas.logistics import (
    CargoValueType,
    LogisticsIntent,
    PackageDimension,
    ShippingMethodPreference,
)
from services.price_engine import ShippingCalculator
from utils.cargo_classifier import classify_cargo

ROOT = Path(__file__).resolve().parent.parent
MOCK_CASES = ROOT / "tests" / "mock_cases.json"


@pytest.fixture(scope="module")
def calculator() -> ShippingCalculator:
    return ShippingCalculator()


@pytest.fixture(scope="module")
def cases() -> list[dict]:
    with MOCK_CASES.open(encoding="utf-8") as file:
        return json.load(file)["cases"]


def _intent_from_case(case: dict) -> LogisticsIntent:
    params = case["key_params"]
    dims = [
        PackageDimension(**dim)
        for dim in params.get("dimensions", [])
    ]
    cargo_type_raw = params.get("cargo_value_type", "普货")
    cargo_map = {item.value: item for item in CargoValueType}
    intent = LogisticsIntent(
        origin=params.get("origin"),
        destination=params.get("destination"),
        postal_code=params.get("postal_code"),
        cargo_name=params.get("cargo_name"),
        dimensions=dims,
        total_weight=params.get("total_weight_kg"),
        total_cbm=params.get("total_cbm"),
        cargo_value_type=cargo_map.get(cargo_type_raw),
        shipping_method_preference=ShippingMethodPreference(
            params.get("shipping_method_preference", "不限")
        )
        if params.get("shipping_method_preference") in {"海派", "空派", "不限"}
        else ShippingMethodPreference.ANY,
    )
    classified = classify_cargo(intent.cargo_name or "", intent.cargo_value_type)
    intent.sea_cargo_code = classified.sea_cargo_code
    intent.air_cargo_code = classified.air_cargo_code
    return intent


@pytest.mark.asyncio
async def test_mock_case_001_returns_options(calculator: ShippingCalculator, cases: list[dict]) -> None:
    intent = _intent_from_case(cases[0])
    options = await calculator.get_best_rate_from_intent(intent)
    assert options, "case 001 应有可用报价"
    assert any(opt.transport == "air" for opt in options)
    assert all(opt.total_fee > 0 for opt in options)


@pytest.mark.asyncio
async def test_mock_case_003_sea_quote(calculator: ShippingCalculator, cases: list[dict]) -> None:
    intent = _intent_from_case(cases[2])
    options = await calculator.get_best_rate_from_intent(intent)
    sea = [opt for opt in options if opt.transport == "sea"]
    assert sea, "case 003 应有海派方案"
    assert sea[0].total_fee > 0


@pytest.mark.asyncio
async def test_chargeable_weight_exceeds_actual(calculator: ShippingCalculator, cases: list[dict]) -> None:
    intent = _intent_from_case(cases[2])
    options = await calculator.get_best_rate_from_intent(intent)
    sea = next(opt for opt in options if opt.transport == "sea")
    assert sea.chargeable_weight_kg >= intent.total_weight  # type: ignore[operator]
