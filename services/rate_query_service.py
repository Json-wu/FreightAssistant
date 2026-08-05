from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from schemas.logistics import CargoValueType, ShippingMethodPreference
from services.price_engine import RATES_CONFIG_FILE, ShippingCalculator

DEFAULT_ORIGIN = "深圳"
DEFAULT_DESTINATION = "印度"


def list_cargo_codes(country: str = "印度") -> list[dict[str, Any]]:
    with RATES_CONFIG_FILE.open(encoding="utf-8") as file:
        config = json.load(file)

    country_rates = config.get("rates", {}).get(country, {})
    items: list[dict[str, Any]] = []
    for cargo_code, payload in sorted(country_rates.items()):
        if not isinstance(payload, dict):
            continue
        meta = payload.get("_meta") or {}
        flat = payload.get("_flat") or {}
        items.append(
            {
                "cargo_code": cargo_code,
                "transport": meta.get("transport"),
                "channel": meta.get("channel") or flat.get("channel"),
                "trade_term": meta.get("trade_term"),
                "description": meta.get("description"),
            }
        )
    return items


def query_rate(
    cargo_code: str,
    weight_kg: float,
    *,
    transport: str = "air",
    origin: str = DEFAULT_ORIGIN,
    destination: str = DEFAULT_DESTINATION,
    postal_code: str | None = None,
) -> dict[str, Any]:
    """按货类代码与重量查询价目表（确定性计费，不经 LLM）。"""
    calculator = ShippingCalculator()
    sea_code = cargo_code if transport == "sea" else None
    air_code = cargo_code if transport != "sea" else None
    preference = (
        ShippingMethodPreference.SEA
        if transport == "sea"
        else ShippingMethodPreference.AIR
    )

    options = calculator.get_best_rate(
        origin=origin,
        destination=destination,
        weight=weight_kg,
        cargo_value_type=CargoValueType.GENERAL,
        postal_code=postal_code,
        shipping_method_preference=preference,
        sea_cargo_code=sea_code,
        air_cargo_code=air_code,
    )

    matched = next((item for item in options if item.cargo_code == cargo_code), None)
    if matched is None and options:
        matched = options[0]

    if matched is None:
        return {
            "found": False,
            "cargo_code": cargo_code,
            "weight_kg": weight_kg,
            "transport": transport,
            "message": f"未找到货类 {cargo_code} 在 {weight_kg} kg 下的可用报价",
        }

    return {
        "found": True,
        "cargo_code": matched.cargo_code,
        "transport": matched.transport,
        "channel": matched.channel,
        "weight_tier": matched.weight_tier,
        "chargeable_weight_kg": matched.chargeable_weight_kg,
        "chargeable_cbm": matched.chargeable_cbm,
        "unit_price": matched.unit_price,
        "price_unit": matched.price_unit,
        "main_fee": matched.main_fee,
        "delivery_fee": matched.delivery_fee,
        "total_fee": matched.total_fee,
        "currency": matched.currency,
    }
