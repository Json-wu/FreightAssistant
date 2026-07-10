"""派送费价目：默认规则、配置读取与分区匹配。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

TRANSPORT_SEA = "sea"
TRANSPORT_AIR = "air"
LEGACY_TRANSPORTS = frozenset({"", "all", "通用", "common"})

_SEA_STANDARD_ROWS: list[dict[str, Any]] = [
    {
        "zone": "默认区",
        "transport": TRANSPORT_SEA,
        "postal_prefixes": "",
        "fee_per_kg": 5.0,
        "min_fee": 100.0,
        "rule_type": "standard",
        "notes": "未匹配分区时的默认派送价",
    },
    {
        "zone": "1区",
        "transport": TRANSPORT_SEA,
        "postal_prefixes": "11,40",
        "fee_per_kg": 2.0,
        "min_fee": 100.0,
        "rule_type": "standard",
        "notes": "新德里及周边",
    },
    {
        "zone": "2-3区",
        "transport": TRANSPORT_SEA,
        "postal_prefixes": "12,20",
        "fee_per_kg": 3.0,
        "min_fee": 100.0,
        "rule_type": "standard",
        "notes": "",
    },
    {
        "zone": "2-3区",
        "transport": TRANSPORT_SEA,
        "postal_prefixes": "36,37,38,39,41,42,43,44,56",
        "fee_per_kg": 4.0,
        "min_fee": 100.0,
        "rule_type": "standard",
        "notes": "",
    },
    {
        "zone": "ODA偏远区",
        "transport": TRANSPORT_SEA,
        "postal_prefixes": "18,19,78,79",
        "fee_per_kg": 15.0,
        "min_fee": 100.0,
        "rule_type": "oda",
        "notes": "固定 ODA 邮编前缀",
    },
    {
        "zone": "DB偏远A",
        "transport": TRANSPORT_SEA,
        "postal_prefixes": "",
        "fee_per_kg": 0.0,
        "min_fee": 100.0,
        "rule_type": "remote_a",
        "surcharge_per_kg": 6.0,
        "min_surcharge": 100.0,
        "notes": "K5 API 查询 REMOTE_A：基础价 + 增量/kg，增量最低 min_surcharge",
    },
    {
        "zone": "DB偏远B",
        "transport": TRANSPORT_SEA,
        "postal_prefixes": "",
        "fee_per_kg": 15.0,
        "min_fee": 100.0,
        "rule_type": "remote_b",
        "notes": "K5 API 查询 REMOTE_B",
    },
]

_AIR_STANDARD_ROWS: list[dict[str, Any]] = [
    {
        "zone": "默认区",
        "transport": TRANSPORT_AIR,
        "postal_prefixes": "",
        "fee_per_kg": 5.0,
        "min_fee": 100.0,
        "rule_type": "standard",
        "notes": "未匹配分区时的默认派送价",
    },
    {
        "zone": "1区",
        "transport": TRANSPORT_AIR,
        "postal_prefixes": "11,40",
        "fee_per_kg": 2.0,
        "min_fee": 50.0,
        "rule_type": "standard",
        "notes": "新德里及周边",
    },
    {
        "zone": "2-3区",
        "transport": TRANSPORT_AIR,
        "postal_prefixes": "12,20",
        "fee_per_kg": 3.0,
        "min_fee": 50.0,
        "rule_type": "standard",
        "notes": "",
    },
    {
        "zone": "2-3区",
        "transport": TRANSPORT_AIR,
        "postal_prefixes": "36,37,38,39,41,42,43,44,56",
        "fee_per_kg": 4.0,
        "min_fee": 50.0,
        "rule_type": "standard",
        "notes": "",
    },
    {
        "zone": "ODA偏远区",
        "transport": TRANSPORT_AIR,
        "postal_prefixes": "18,19,78,79",
        "fee_per_kg": 15.0,
        "min_fee": 100.0,
        "rule_type": "oda",
        "notes": "固定 ODA 邮编前缀",
    },
    {
        "zone": "DB偏远A",
        "transport": TRANSPORT_AIR,
        "postal_prefixes": "",
        "fee_per_kg": 0.0,
        "min_fee": 50.0,
        "rule_type": "remote_a",
        "surcharge_per_kg": 6.0,
        "min_surcharge": 100.0,
        "notes": "K5 API 查询 REMOTE_A：基础价 + 增量/kg，增量最低 min_surcharge",
    },
    {
        "zone": "DB偏远B",
        "transport": TRANSPORT_AIR,
        "postal_prefixes": "",
        "fee_per_kg": 15.0,
        "min_fee": 100.0,
        "rule_type": "remote_b",
        "notes": "K5 API 查询 REMOTE_B",
    },
]

DEFAULT_DELIVERY_FEE_RATES: list[dict[str, Any]] = [
    *_SEA_STANDARD_ROWS,
    *_AIR_STANDARD_ROWS,
]


def normalize_transport(value: str | None) -> str:
    text = str(value or "").strip().lower()
    if text in {"sea", "海派", "海运", "海"}:
        return TRANSPORT_SEA
    if text in {"air", "空派", "空运", "空"}:
        return TRANSPORT_AIR
    return text


def _row_min_fee(row: dict[str, Any], transport: str) -> float | None:
    if row.get("min_fee") is not None:
        return float(row["min_fee"])
    if transport == TRANSPORT_SEA and row.get("min_fee_sea") is not None:
        return float(row["min_fee_sea"])
    if transport == TRANSPORT_AIR and row.get("min_fee_air") is not None:
        return float(row["min_fee_air"])
    if row.get("min_fee_sea") is not None:
        return float(row["min_fee_sea"])
    if row.get("min_fee_air") is not None:
        return float(row["min_fee_air"])
    return None


def normalize_delivery_rates(rates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """将旧版「通用」价目展开为海派/空派两套。"""
    normalized: list[dict[str, Any]] = []
    for row in rates:
        transport = normalize_transport(str(row.get("transport") or ""))
        if transport in LEGACY_TRANSPORTS:
            for target in (TRANSPORT_SEA, TRANSPORT_AIR):
                copy = dict(row)
                copy["transport"] = target
                min_fee = _row_min_fee(row, target)
                copy.pop("min_fee_sea", None)
                copy.pop("min_fee_air", None)
                if min_fee is not None:
                    copy["min_fee"] = min_fee
                normalized.append(copy)
            continue

        copy = dict(row)
        copy["transport"] = transport
        min_fee = _row_min_fee(row, transport)
        copy.pop("min_fee_sea", None)
        copy.pop("min_fee_air", None)
        if min_fee is not None:
            copy["min_fee"] = min_fee
        normalized.append(copy)
    return normalized


def get_delivery_rates(config: dict[str, Any]) -> list[dict[str, Any]]:
    stored = config.get("delivery_fee_rates")
    if isinstance(stored, list) and stored:
        return normalize_delivery_rates(stored)
    return [dict(row) for row in DEFAULT_DELIVERY_FEE_RATES]


def filter_rates_by_transport(rates: list[dict[str, Any]], transport: str) -> list[dict[str, Any]]:
    target = normalize_transport(transport)
    exact = [row for row in rates if normalize_transport(str(row.get("transport"))) == target]
    if exact:
        return exact
    return [row for row in rates if normalize_transport(str(row.get("transport"))) in LEGACY_TRANSPORTS]


def parse_postal_prefixes(text: str) -> frozenset[str]:
    normalized = str(text or "").replace("，", ",")
    return frozenset(part.strip() for part in normalized.split(",") if part.strip())


@dataclass(frozen=True)
class RemoteDeliveryParams:
    remote_a_surcharge_per_kg: float = 6.0
    remote_a_min_surcharge: float = 100.0
    remote_b_unit_price: float = 15.0
    remote_b_min_fee: float = 100.0
    oda_prefixes: frozenset[str] = frozenset({"18", "19", "78", "79"})
    oda_unit_price: float = 15.0
    oda_min_fee: float = 100.0


def extract_remote_params(rates: list[dict[str, Any]], transport: str) -> RemoteDeliveryParams:
    scoped = filter_rates_by_transport(rates, transport)
    remote_a_surcharge = 6.0
    remote_a_min = 100.0
    remote_b_unit = 15.0
    remote_b_min = 100.0
    oda_prefixes: frozenset[str] = frozenset({"18", "19", "78", "79"})
    oda_unit = 15.0
    oda_min = 100.0

    for row in scoped:
        rule_type = str(row.get("rule_type") or "standard")
        if rule_type == "remote_a":
            remote_a_surcharge = float(row.get("surcharge_per_kg") or remote_a_surcharge)
            remote_a_min = float(row.get("min_surcharge") or remote_a_min)
        elif rule_type == "remote_b":
            remote_b_unit = float(row.get("fee_per_kg") or remote_b_unit)
            remote_b_min = float(_row_min_fee(row, transport) or remote_b_min)
        elif rule_type == "oda":
            parsed = parse_postal_prefixes(str(row.get("postal_prefixes", "")))
            if parsed:
                oda_prefixes = parsed
            oda_unit = float(row.get("fee_per_kg") or oda_unit)
            oda_min = float(_row_min_fee(row, transport) or oda_min)

    return RemoteDeliveryParams(
        remote_a_surcharge_per_kg=remote_a_surcharge,
        remote_a_min_surcharge=remote_a_min,
        remote_b_unit_price=remote_b_unit,
        remote_b_min_fee=remote_b_min,
        oda_prefixes=oda_prefixes,
        oda_unit_price=oda_unit,
        oda_min_fee=oda_min,
    )


def resolve_zone_delivery_base(
    rates: list[dict[str, Any]],
    transport: str,
    postal_code: str | None,
    *,
    default_unit: float = 5.0,
    default_min_fee: float = 100.0,
) -> tuple[float, float, str]:
    """按运输方式 + 邮编前缀匹配标准派送分区（不含 API 偏远判定）。"""
    scoped = filter_rates_by_transport(rates, transport)
    prefix = (postal_code or "")[:2]
    default_row: dict[str, Any] | None = None
    matched_row: dict[str, Any] | None = None

    for row in scoped:
        rule_type = str(row.get("rule_type") or "standard")
        if rule_type not in {"standard", "default"}:
            continue

        prefixes = parse_postal_prefixes(str(row.get("postal_prefixes", "")))
        if not prefixes:
            if str(row.get("zone")) == "默认区":
                default_row = row
            continue

        if prefix in prefixes:
            matched_row = row
            break

    active = matched_row or default_row
    if not active:
        fallback_min = 50.0 if normalize_transport(transport) == TRANSPORT_AIR else default_min_fee
        return default_unit, fallback_min, "默认区"

    fee_per_kg = float(active.get("fee_per_kg") or default_unit)
    min_ticket = float(_row_min_fee(active, normalize_transport(transport)) or default_min_fee)
    zone = str(active.get("zone") or "默认区")
    return fee_per_kg, min_ticket, zone
