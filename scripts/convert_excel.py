#!/usr/bin/env python3
"""将 shipping_rates.xlsx 转换为 AI 可检索的嵌套 JSON 配置。"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.delivery_rates import DEFAULT_DELIVERY_FEE_RATES
EXCEL_PATH = ROOT / "data" / "shipping_rates.xlsx"
OUTPUT_PATH = ROOT / "data" / "rates_config.json"

COUNTRY = "印度"
COUNTRY_ALIASES = ["印度", "India", "IN", "IND"]

PRICING_SHEETS = {
    "印度海派DDP": "sea_ddp",
    "印度空派DDP": "air_ddp",
    "DDP大包价": "air_ddp_bulk",
    "印度空运快递到门": "air_express_ddu",
    "印度空运DAP&DDU": "air_dap_ddu",
    "印度海运DDU": "sea_ddu",
}


def _cell(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text or None


def _num(value: Any) -> float | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text or text == "无服务":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_effective_date(df: pd.DataFrame) -> str | None:
    for _, row in df.iloc[:8].iterrows():
        for value in row:
            text = _cell(value)
            if text and "执行日期" in text:
                match = re.search(r"(\d{4}-\d{1,2}-\d{1,2})", text)
                if match:
                    return match.group(1)
    return None


def _parse_surcharges(df: pd.DataFrame, start_col: int = 1) -> list[dict[str, str]]:
    surcharges: list[dict[str, str]] = []
    in_section = False
    for _, row in df.iterrows():
        label = _cell(row.iloc[start_col]) if len(row) > start_col else None
        detail = _cell(row.iloc[start_col + 1]) if len(row) > start_col + 1 else None
        if label == "附加费":
            in_section = True
            continue
        if not in_section:
            continue
        if label and detail and re.match(r"^\d+\.", label):
            surcharges.append({"title": label, "detail": detail})
        elif label and label.startswith("注意事项"):
            break
    return surcharges


def _parse_delivery_zones(df: pd.DataFrame) -> list[dict[str, Any]]:
    zones: list[dict[str, Any]] = []
    current_zone: dict[str, Any] | None = None

    for _, row in df.iterrows():
        zone_name = _cell(row.iloc[1])
        postal_pattern = _cell(row.iloc[2])
        city = _cell(row.iloc[3]) or _cell(row.iloc[4])
        fee_raw = _cell(row.iloc[4]) or _cell(row.iloc[5])
        if len(row) > 6:
            fee_raw = fee_raw or _cell(row.iloc[5])
        eta = _cell(row.iloc[5]) or _cell(row.iloc[8])
        if len(row) > 8:
            eta = eta or _cell(row.iloc[8])
        notes = _cell(row.iloc[6]) or _cell(row.iloc[10])

        if zone_name == "派送分区":
            continue
        if zone_name and "派送费" in zone_name:
            break
        if not postal_pattern and not city:
            continue
        if zone_name and re.match(r"^\d+区$", zone_name):
            current_zone = {
                "zone": zone_name,
                "postal_patterns": [],
                "fee_per_kg": None,
                "currency": "RMB",
                "eta": None,
                "is_oda": "ODA" in (zone_name + (city or "")),
                "notes": notes,
            }
            zones.append(current_zone)
        if current_zone is None:
            continue

        fee_match = re.search(r"([\d.]+)\s*/\s*KG", fee_raw or "", re.I)
        entry = {
            "postal_pattern": postal_pattern,
            "city": city,
            "fee_per_kg": float(fee_match.group(1)) if fee_match else None,
            "eta": eta,
        }
        current_zone["postal_patterns"].append(entry)
        if entry["fee_per_kg"] is not None:
            current_zone["fee_per_kg"] = entry["fee_per_kg"]
        if entry["eta"]:
            current_zone["eta"] = entry["eta"]
        if "ODA" in (city or ""):
            current_zone["is_oda"] = True

    return zones


def parse_sea_ddp(df: pd.DataFrame) -> dict[str, Any]:
    cargo_rates: dict[str, dict[str, Any]] = {}
    for _, row in df.iterrows():
        code = _cell(row.iloc[1])
        if not code or not code.startswith("HDDP"):
            continue
        price = _num(row.iloc[5])
        if price is None:
            continue
        cargo_rates[code] = {
            "_flat": {
                "price": price,
                "unit": "RMB/CBM",
                "channel": "印度海派DDP",
            },
            "description": _cell(row.iloc[2]),
            "notes": _cell(row.iloc[6]),
        }
    return {
        "channel": "印度海派DDP",
        "transport": "sea",
        "trade_term": "DDP",
        "price_composition": ["海运费", "派送费"],
        "effective_date": _parse_effective_date(df),
        "warehouse": "印度孟买仓",
        "rates": cargo_rates,
        "delivery_zones": _parse_delivery_zones(df),
        "surcharges": _parse_surcharges(df),
    }


def parse_air_ddp(df: pd.DataFrame) -> dict[str, Any]:
    weight_headers = ["小于11KG", "11-49KG", "50-99KG", "100KG+", "300KG+"]
    cargo_rates: dict[str, dict[str, Any]] = {}

    for _, row in df.iterrows():
        code = _cell(row.iloc[1])
        if not code or not code.startswith("KDDP"):
            continue

        tiers: dict[str, Any] = {}
        under_11 = _cell(row.iloc[5])
        if under_11 and "大包" in under_11:
            tiers["小于11KG"] = {
                "price": None,
                "unit": "RMB/KG",
                "redirect": under_11,
                "channel": "DDP大包价",
            }

        col_map = {6: "11-49KG", 7: "50-99KG", 8: "100KG+", 9: "300KG+"}
        for col_idx, tier_name in col_map.items():
            price = _num(row.iloc[col_idx])
            if price is not None:
                tiers[tier_name] = {
                    "price": price,
                    "unit": "RMB/KG",
                    "channel": "印度空派DDP",
                }

        cargo_rates[code] = {
            **tiers,
            "description": _cell(row.iloc[2]),
            "notes": _cell(row.iloc[10]),
        }

    return {
        "channel": "印度空派DDP",
        "transport": "air",
        "trade_term": "DDP",
        "price_composition": ["空运费", "派送费"],
        "effective_date": _parse_effective_date(df),
        "warehouse": "印度新德里仓",
        "rates": cargo_rates,
        "delivery_zones": _parse_delivery_zones(df),
        "surcharges": _parse_surcharges(df),
    }


def parse_bulk_ddp(df: pd.DataFrame) -> dict[str, Any]:
    cargo_codes = {
        3: "KDDPD1",
        5: "KDDPD2",
        7: "KDDPD3",
    }
    cargo_rates: dict[str, dict[str, Any]] = {
        code: {} for code in cargo_codes.values()
    }

    for _, row in df.iterrows():
        weight_label = _cell(row.iloc[1])
        if not weight_label or "KG" not in weight_label.upper():
            continue
        for col_idx, code in cargo_codes.items():
            price = _num(row.iloc[col_idx])
            if price is None:
                continue
            cargo_rates[code][weight_label] = {
                "price": price,
                "unit": "RMB/票",
                "channel": "DDP大包价",
            }

    notes: list[str] = []
    for _, row in df.iterrows():
        text = _cell(row.iloc[1])
        if text and text.startswith("备注"):
            for col in row.iloc[2:]:
                note = _cell(col)
                if note:
                    notes.append(note)

    return {
        "channel": "DDP大包价",
        "transport": "air",
        "trade_term": "DDP",
        "weight_range": "0.5-10KG",
        "effective_date": _parse_effective_date(df),
        "rates": cargo_rates,
        "notes": notes,
    }


def parse_air_express(df: pd.DataFrame) -> dict[str, Any]:
    tier_labels = [
        "首重0.5KG",
        "续重0.5KG",
        "11-20KG",
        "21-50KG",
        "51-100KG",
        "101-300KG",
        "300KG+",
    ]
    cargo_rates: dict[str, dict[str, Any]] = {}

    for _, row in df.iterrows():
        code_cell = _cell(row.iloc[1])
        if not code_cell or "KDDU" not in code_cell:
            continue
        code = re.sub(r".*?(KDDU\d+).*", r"\1", code_cell.replace("\n", " "))
        tiers: dict[str, Any] = {}
        for idx, label in enumerate(tier_labels, start=2):
            price = _num(row.iloc[idx])
            if price is None:
                continue
            tiers[label] = {
                "price": price,
                "unit": "RMB/KG" if label not in {"首重0.5KG", "续重0.5KG"} else "RMB",
                "channel": "印度空运快递到门",
            }
        cargo_rates[code] = {
            **tiers,
            "description": _cell(row.iloc[9]),
            "trade_term": "DDU",
        }

    return {
        "channel": "印度空运快递到门",
        "transport": "air",
        "trade_term": "DDU",
        "effective_date": _parse_effective_date(df),
        "rates": cargo_rates,
        "surcharges": _parse_surcharges(df),
    }


def parse_air_dap_ddu(df: pd.DataFrame) -> dict[str, Any]:
    tiers = ["100KG+", "300KG+", "500KG+", "1000KG+"]
    cargo_rates: dict[str, dict[str, Any]] = {}

    for _, row in df.iterrows():
        origin = _cell(row.iloc[1])
        if not origin or origin in {"起步机场", "说明"}:
            continue
        tier_prices: dict[str, Any] = {}
        for idx, label in enumerate(tiers, start=2):
            price = _num(row.iloc[idx])
            if price is not None:
                tier_prices[label] = {
                    "price": price,
                    "unit": "RMB/KG",
                    "channel": "印度空运DAP&DDU",
                }
        cargo_rates[f"空运DAP_DDU_{origin}"] = {
            **tier_prices,
            "origin": origin,
            "destination": "印度机场",
            "notes": _cell(row.iloc[9]),
        }

    return {
        "channel": "印度空运DAP&DDU",
        "transport": "air",
        "trade_term": "DAP/DDU",
        "effective_date": _parse_effective_date(df),
        "rates": cargo_rates,
        "surcharges": _parse_surcharges(df),
    }


def parse_sea_ddu(df: pd.DataFrame) -> dict[str, Any]:
    cargo_rates: dict[str, dict[str, Any]] = {}
    for _, row in df.iterrows():
        port = _cell(row.iloc[1])
        if not port or port in {"起步港口", "说明"}:
            continue
        navasheva = _num(row.iloc[2])
        delhi = _num(row.iloc[3])
        operation_fee = _num(row.iloc[4])
        cargo_rates[f"海运DDU_{port}"] = {
            "那瓦西瓦海运费": {
                "price": navasheva,
                "unit": "RMB/CBM",
                "min_cbm": 5,
            },
            "新德里海运费": {
                "price": delhi,
                "unit": "RMB/CBM",
                "min_cbm": 5,
            },
            "_flat": {
                "operation_fee_per_ticket": operation_fee,
                "unit": "RMB/票",
            },
            "origin_port": port,
            "channel": "印度海运DDU",
        }

    return {
        "channel": "印度海运DDU",
        "transport": "sea",
        "trade_term": "DDU",
        "effective_date": _parse_effective_date(df),
        "rates": cargo_rates,
        "surcharges": _parse_surcharges(df),
    }


def parse_channel_codes(df: pd.DataFrame) -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}
    for _, row in df.iterrows():
        code = _cell(row.iloc[1])
        short_name = _cell(row.iloc[2])
        full_name = _cell(row.iloc[3])
        if code and re.match(r"^[A-Z]", code):
            index[code] = {
                "short_name": short_name or "",
                "full_name": full_name or "",
            }
    return index


def parse_oda_prefix_map(excel_path: Path) -> dict[str, dict[str, Any]]:
    """按邮编前两位聚合 ODA 分区，避免写入 69 万行明细。"""
    df = pd.read_excel(
        excel_path,
        sheet_name="ODA邮编",
        header=None,
        usecols=[1, 2, 3],
        dtype={1: str},
    )
    df.columns = ["zipcode", "zone_id", "oda_extra"]
    df = df.dropna(subset=["zipcode"])
    df["zipcode"] = df["zipcode"].astype(str).str.replace(r"\.0$", "", regex=True)
    df["prefix2"] = df["zipcode"].str[:2]

    grouped = (
        df.groupby("prefix2", as_index=False)
        .agg(
            zone_id=("zone_id", "first"),
            oda_extra_max=("oda_extra", "max"),
            sample_zipcode=("zipcode", "first"),
        )
        .sort_values("prefix2")
    )

    return {
        row["prefix2"]: {
            "zone_id": int(row["zone_id"]) if pd.notna(row["zone_id"]) else None,
            "oda_extra": float(row["oda_extra_max"] or 0),
            "sample_zipcode": row["sample_zipcode"],
        }
        for _, row in grouped.iterrows()
    }


def build_meta_rules() -> list[dict[str, Any]]:
    """将 Excel 中的计费规则固化为可执行的 meta_rules。"""
    return [
        {
            "rule_id": "volume_weight_air",
            "description": "空派体积重 = 长(cm) × 宽(cm) × 高(cm) ÷ 6000，不分泡，与实重取大者计费",
            "applies_to": ["印度空派DDP", "DDP大包价", "印度空运快递到门"],
            "logic": {
                "type": "chargeable_weight",
                "formula": "max(actual_kg, length_cm * width_cm * height_cm / 6000)",
            },
        },
        {
            "rule_id": "sea_volumetric_ratio_300",
            "description": "海派 HDDP-1/2 重货按 300KG:1CBM 换算，与实重取大者计费",
            "applies_to": ["印度海派DDP"],
            "logic": {
                "type": "chargeable_cbm",
                "cargo_types": ["HDDP-1类", "HDDP-2类"],
                "kg_per_cbm": 300,
                "formula": "max(actual_cbm, actual_kg / 300)",
            },
        },
        {
            "rule_id": "sea_volumetric_ratio_200",
            "description": "海派 HDDP-5/8 等重货按 200KG:1CBM 换算，与实重取大者计费",
            "applies_to": ["印度海派DDP"],
            "logic": {
                "type": "chargeable_cbm",
                "cargo_types": ["HDDP-5类", "HDDP-8类"],
                "kg_per_cbm": 200,
                "formula": "max(actual_cbm, actual_kg / 200)",
            },
        },
        {
            "rule_id": "sea_min_cbm_0_5",
            "description": "海派多数品类最低消费 0.5CBM，不足 0.5CBM 按 0.5CBM 计费",
            "applies_to": ["印度海派DDP"],
            "logic": {
                "type": "min_chargeable_cbm",
                "min_cbm": 0.5,
                "exclude_cargo_types": ["HDDP-8类"],
            },
        },
        {
            "rule_id": "sea_min_cbm_1",
            "description": "海派 HDDP-8类 最低消费 1CBM，不足 1CBM 按 1CBM 计费",
            "applies_to": ["印度海派DDP"],
            "logic": {
                "type": "min_chargeable_cbm",
                "min_cbm": 1.0,
                "cargo_types": ["HDDP-8类"],
            },
        },
        {
            "rule_id": "customs_min_billable_weight_15kg",
            "description": "空派报关件最低重量要求 15KG 计费重，不足 15KG 按 15KG 计费",
            "applies_to": ["印度空派DDP"],
            "logic": {
                "type": "min_chargeable_weight",
                "min_kg": 15,
                "condition": "customs_declaration == true",
            },
        },
        {
            "rule_id": "sea_ddu_min_cbm_5",
            "description": "海运 DDU 那瓦西瓦/新德里海运费低消 5CBM，不足 5CBM 按 5CBM 计费",
            "applies_to": ["印度海运DDU"],
            "logic": {
                "type": "min_chargeable_cbm",
                "min_cbm": 5,
            },
        },
        {
            "rule_id": "delivery_min_ticket_sea",
            "description": "海派孟买仓派送最低消费 100 RMB/票",
            "applies_to": ["印度海派DDP"],
            "logic": {
                "type": "min_delivery_fee_per_ticket",
                "min_fee": 100,
                "currency": "RMB",
            },
        },
        {
            "rule_id": "delivery_min_ticket_air_zone1",
            "description": "空派新德里 1 区派送最低消费 50 RMB/票",
            "applies_to": ["印度空派DDP"],
            "logic": {
                "type": "min_delivery_fee_per_ticket",
                "min_fee": 50,
                "currency": "RMB",
                "zones": ["1区"],
            },
        },
        {
            "rule_id": "oda_remote_surcharge",
            "description": "ODA 偏远分区（如 18-19****、78-79****）派送费 15 RMB/KG，最低 100 RMB/票",
            "applies_to": ["印度海派DDP", "印度空派DDP"],
            "logic": {
                "type": "oda_delivery_rate",
                "fee_per_kg": 15,
                "min_fee_per_ticket": 100,
                "currency": "RMB",
                "postal_patterns": ["18****至19****", "78****至79****"],
            },
        },
        {
            "rule_id": "fuel_surcharge_included_express",
            "description": "印度空运快递到门报价已含燃油附加费，不再单独加收",
            "applies_to": ["印度空运快递到门"],
            "logic": {
                "type": "fuel_surcharge",
                "included": True,
                "rate": 0,
            },
        },
        {
            "rule_id": "bulk_multi_product_name_fee",
            "description": "DDP 大包价：品名超过 1 个，每个附加 50 RMB",
            "applies_to": ["DDP大包价"],
            "logic": {
                "type": "per_extra_product_name_fee",
                "free_count": 1,
                "fee_per_extra": 50,
                "currency": "RMB",
            },
        },
        {
            "rule_id": "air_ddp_rhinestone_surcharge",
            "description": "KDDP-1类 网钻/烫钻鞋面附加 +2 RMB/KG",
            "applies_to": ["印度空派DDP"],
            "logic": {
                "type": "cargo_surcharge_per_kg",
                "cargo_types": ["KDDP-1类"],
                "trigger_keywords": ["网钻", "烫钻"],
                "fee_per_kg": 2,
                "currency": "RMB",
            },
        },
        {
            "rule_id": "pure_battery_overpower_surcharge",
            "description": "KDDP-纯电池 单个 5KG 以内超功率电池附加 +10 RMB/KG",
            "applies_to": ["印度空派DDP"],
            "logic": {
                "type": "cargo_surcharge_per_kg",
                "cargo_types": ["KDDP-纯电池"],
                "condition": "over_power_within_5kg == true",
                "fee_per_kg": 10,
                "currency": "RMB",
            },
        },
        {
            "rule_id": "express_oversize_weight_35_40kg",
            "description": "快递到门单件 35-40KG 加收超重费 150 RMB/件",
            "applies_to": ["印度空运快递到门"],
            "logic": {
                "type": "oversize_fee_per_piece",
                "min_kg": 35,
                "max_kg": 40,
                "fee_per_piece": 150,
                "currency": "RMB",
            },
        },
        {
            "rule_id": "storage_free_days_7",
            "description": "货物到达印度仓后 7 自然日内免仓租，第 8 天起按 CBM 计仓租",
            "applies_to": ["*"],
            "logic": {
                "type": "storage_fee",
                "free_days": 7,
                "fee_after_free_days": {
                    "印度海派DDP": 10,
                    "印度空派DDP": 10,
                    "印度空运快递到门": 30,
                    "印度空运DAP&DDU": 30,
                    "印度海运DDU": 30,
                },
                "unit": "RMB/CBM/天",
            },
        },
        {
            "rule_id": "tariff_prepay_handling_fee",
            "description": "关税预付手续费 5%，最低 100 RMB/票",
            "applies_to": ["印度空运快递到门"],
            "logic": {
                "type": "percentage_fee",
                "rate": 0.05,
                "min_fee": 100,
                "currency": "RMB",
                "base": "tax_amount",
            },
        },
    ]


def build_nested_rates(channels: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """构建 国家 -> 货品类型 -> 重量区间 的嵌套查找字典。"""
    nested: dict[str, dict[str, Any]] = {COUNTRY: {}}

    for channel_data in channels.values():
        channel_name = channel_data.get("channel", "")
        for cargo_type, payload in channel_data.get("rates", {}).items():
            tier_map: dict[str, Any] = {}
            meta: dict[str, Any] = {
                "channel": channel_name,
                "transport": channel_data.get("transport"),
                "trade_term": channel_data.get("trade_term"),
            }

            for key, value in payload.items():
                if key.startswith("_") or key in {"description", "notes", "origin", "destination", "origin_port"}:
                    if key in {"description", "notes", "origin", "destination", "origin_port"}:
                        meta[key] = value
                    elif key == "_flat":
                        tier_map["_flat"] = value
                    continue
                if isinstance(value, dict) and "price" in value:
                    tier_map[key] = value
                elif isinstance(value, dict):
                    tier_map[key] = value

            nested[COUNTRY][cargo_type] = {
                **tier_map,
                "_meta": meta,
            }

    return nested


def convert_excel(excel_path: Path = EXCEL_PATH) -> dict[str, Any]:
    xl = pd.ExcelFile(excel_path)
    channels: dict[str, Any] = {}

    parsers = {
        "印度海派DDP": parse_sea_ddp,
        "印度空派DDP": parse_air_ddp,
        "DDP大包价": parse_bulk_ddp,
        "印度空运快递到门": parse_air_express,
        "印度空运DAP&DDU": parse_air_dap_ddu,
        "印度海运DDU": parse_sea_ddu,
    }

    for sheet_name, parser in parsers.items():
        if sheet_name in xl.sheet_names:
            df = pd.read_excel(excel_path, sheet_name=sheet_name, header=None)
            channels[sheet_name] = parser(df)

    channel_codes = {}
    if "下单渠道代码" in xl.sheet_names:
        df_codes = pd.read_excel(excel_path, sheet_name="下单渠道代码", header=None)
        channel_codes = parse_channel_codes(df_codes)

    oda_prefix_map = parse_oda_prefix_map(excel_path)
    meta_rules = build_meta_rules()

    from scripts.policy_corpus import build_policy_corpus

    policy_corpus = build_policy_corpus(
        excel_path,
        channels=channels,
        meta_rules=meta_rules,
        oda_prefix_map=oda_prefix_map,
    )

    config = {
        "meta": {
            "source_file": excel_path.name,
            "generated_at": datetime.now(UTC).isoformat(),
            "currency": "RMB",
            "primary_country": COUNTRY,
            "country_aliases": COUNTRY_ALIASES,
            "sheet_count": len(xl.sheet_names),
            "pricing_sheets": list(PRICING_SHEETS.keys()),
            "policy_document_count": len(policy_corpus),
        },
        "meta_rules": meta_rules,
        "policy_corpus": policy_corpus,
        "rates": build_nested_rates(channels),
        "channels": channels,
        "channel_code_index": channel_codes,
        "oda_postal_prefix_index": oda_prefix_map,
        "delivery_fee_rates": [dict(row) for row in DEFAULT_DELIVERY_FEE_RATES],
    }
    return config


def main() -> None:
    if not EXCEL_PATH.exists():
        raise FileNotFoundError(f"Excel 文件不存在: {EXCEL_PATH}")

    config = convert_excel(EXCEL_PATH)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("w", encoding="utf-8") as file:
        json.dump(config, file, ensure_ascii=False, indent=2)

    cargo_count = len(config["rates"].get(COUNTRY, {}))
    print(f"已转换: {EXCEL_PATH}")
    print(f"输出文件: {OUTPUT_PATH}")
    print(f"国家: {COUNTRY}, 货品种类数: {cargo_count}, 规则数: {len(config['meta_rules'])}, 政策文档: {len(config.get('policy_corpus', []))}")


if __name__ == "__main__":
    main()
