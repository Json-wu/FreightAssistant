from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from schemas.logistics import CargoValueType

RATES_CONFIG_FILE = Path(__file__).resolve().parent.parent / "data" / "rates_config.json"

# 过于宽泛的描述词，不参与自动匹配
BROAD_KEYWORDS = frozenset({
    "大部分机器",
    "普货",
    "等",
    "各种",
    "各类",
    "普通化工",
    "其他",
})

# 品名/别名 → 海派/空派货类（优先于关键词评分）
PRODUCT_CATEGORY_RULES: list[tuple[str, str, str, str]] = [
    # pattern, sea_code, air_code, reason
    (r"热转印", "HDDP-8类", "KDDP-5类", "热转印机属激光/打印类设备，对标热敏打印机"),
    (r"热敏打印", "HDDP-8类", "KDDP-5类", "热敏打印机在海派HDDP-8、空派KDDP-5"),
    (r"激光(机|设备|切割|雕刻)?", "HDDP-8类", "KDDP-5类", "激光类机器归 HDDP-8 / KDDP-5"),
    (r"条码|条形码扫描", "HDDP-8类", "KDDP-6类", "扫描器海派HDDP-8、空派KDDP-6"),
    (r"摄像头|监控|安防", "HDDP-8类", "KDDP-5类", "摄像头/安防产品"),
    (r"蓝牙音箱|蓝牙耳机|蓝牙键盘|蓝牙鼠标", "HDDP-8类", "KDDP-5类", "蓝牙音频/外设"),
    (r"路由器|交换机", "HDDP-8类", "KDDP-5类", "网络设备"),
    (r"体重秤", "HDDP-8类", "KDDP-5类", "体重秤"),
    (r"额温枪|血氧仪", "HDDP-8类", "KDDP-5类", "医疗电子产品"),
    (r"羽毛球拍", "HDDP-3类", "KDDP-3类", "体育健身器材"),
    (r"羽毛球", "HDDP-3类", "KDDP-3类", "体育健身器材"),
]

EXPRESS_BY_VALUE_TYPE: dict[CargoValueType, str] = {
    CargoValueType.GENERAL: "KDDU1",
    CargoValueType.PLUG_IN_NO_BATTERY: "KDDU1",
    CargoValueType.POWDER: "KDDU1",
    CargoValueType.WITH_BATTERY: "KDDU3",
    CargoValueType.SPECIAL: "KDDU4",
    CargoValueType.LIQUID: "KDDU4",
}

BULK_BY_VALUE_TYPE: dict[CargoValueType, str] = {
    CargoValueType.GENERAL: "KDDPD1",
    CargoValueType.PLUG_IN_NO_BATTERY: "KDDPD2",
    CargoValueType.WITH_BATTERY: "KDDPD2",
    CargoValueType.SPECIAL: "KDDPD3",
    CargoValueType.LIQUID: "KDDPD3",
    CargoValueType.POWDER: "KDDPD1",
}


@dataclass(frozen=True)
class CargoCategoryResult:
    sea_cargo_code: str | None
    air_cargo_code: str | None
    express_cargo_code: str | None
    bulk_cargo_code: str | None
    match_reason: str
    matched_keywords: list[str]


@lru_cache
def _load_rate_descriptions() -> dict[str, dict[str, str]]:
    with RATES_CONFIG_FILE.open(encoding="utf-8") as file:
        config = json.load(file)

    india_rates = config.get("rates", {}).get("印度", {})
    result: dict[str, dict[str, str]] = {"sea": {}, "air": {}}

    for code, data in india_rates.items():
        if not isinstance(data, dict):
            continue
        meta = data.get("_meta", {})
        transport = meta.get("transport")
        description = meta.get("description") or ""
        if transport == "sea" and code.startswith("HDDP"):
            result["sea"][code] = description
        elif transport == "air" and code.startswith("KDDP"):
            result["air"][code] = description

    return result


def _split_keywords(description: str) -> list[str]:
    if not description:
        return []
    parts = re.split(r"[,，、\n;；/]+", description)
    keywords: list[str] = []
    for part in parts:
        text = part.strip()
        if not text or text in BROAD_KEYWORDS:
            continue
        text = re.sub(r"[（(].*?[)）]", "", text).strip()
        if len(text) >= 2:
            keywords.append(text)
    return keywords


@lru_cache
def _keyword_index() -> dict[str, list[tuple[str, str]]]:
    """transport -> [(keyword, cargo_code)]"""
    descriptions = _load_rate_descriptions()
    index: dict[str, list[tuple[str, str]]] = {"sea": [], "air": []}
    for transport, codes in descriptions.items():
        for code, description in codes.items():
            for keyword in _split_keywords(description):
                index[transport].append((keyword.lower(), code))
    return index


def _match_by_rules(cargo_name: str) -> CargoCategoryResult | None:
    normalized = cargo_name.strip()
    for pattern, sea_code, air_code, reason in PRODUCT_CATEGORY_RULES:
        if re.search(pattern, normalized, re.IGNORECASE):
            return CargoCategoryResult(
                sea_cargo_code=sea_code,
                air_cargo_code=air_code,
                express_cargo_code=None,
                bulk_cargo_code=None,
                match_reason=f"品名规则: {reason}",
                matched_keywords=[pattern],
            )
    return None


def _score_by_keywords(cargo_name: str, transport: str) -> tuple[str | None, list[str], str]:
    name_lower = cargo_name.lower()
    scores: dict[str, float] = {}
    matched: dict[str, list[str]] = {}

    for keyword, code in _keyword_index().get(transport, []):
        if keyword in name_lower or name_lower in keyword:
            scores[code] = scores.get(code, 0) + len(keyword)
            matched.setdefault(code, []).append(keyword)

    if not scores:
        return None, [], ""

    best_code = max(scores, key=lambda code: (scores[code], code))
    reason = f"价目表关键词匹配({transport}): {', '.join(matched[best_code][:3])}"
    return best_code, matched[best_code], reason


def classify_cargo(
    cargo_name: str | None,
    cargo_value_type: CargoValueType | None,
) -> CargoCategoryResult:
    """根据品名匹配海派/空派货类代码。"""
    value_type = cargo_value_type or CargoValueType.GENERAL
    express_code = EXPRESS_BY_VALUE_TYPE.get(value_type, "KDDU1")
    bulk_code = BULK_BY_VALUE_TYPE.get(value_type, "KDDPD1")

    if not cargo_name or not cargo_name.strip():
        return CargoCategoryResult(
            sea_cargo_code=None,
            air_cargo_code=None,
            express_cargo_code=express_code,
            bulk_cargo_code=bulk_code,
            match_reason="无品名，将按货值属性回退匹配",
            matched_keywords=[],
        )

    rule_result = _match_by_rules(cargo_name)
    if rule_result:
        return CargoCategoryResult(
            sea_cargo_code=rule_result.sea_cargo_code,
            air_cargo_code=rule_result.air_cargo_code,
            express_cargo_code=express_code,
            bulk_cargo_code=bulk_code,
            match_reason=rule_result.match_reason,
            matched_keywords=rule_result.matched_keywords,
        )

    sea_code, sea_kw, sea_reason = _score_by_keywords(cargo_name, "sea")
    air_code, air_kw, air_reason = _score_by_keywords(cargo_name, "air")

    if sea_code or air_code:
        return CargoCategoryResult(
            sea_cargo_code=sea_code,
            air_cargo_code=air_code,
            express_cargo_code=express_code,
            bulk_cargo_code=bulk_code,
            match_reason="; ".join(filter(None, [sea_reason, air_reason])),
            matched_keywords=list(dict.fromkeys(sea_kw + air_kw)),
        )

    return CargoCategoryResult(
        sea_cargo_code=None,
        air_cargo_code=None,
        express_cargo_code=express_code,
        bulk_cargo_code=bulk_code,
        match_reason="品名未命中价目表描述，将按货值属性回退匹配",
        matched_keywords=[],
    )


def clear_rate_description_cache() -> None:
    _load_rate_descriptions.cache_clear()
    _keyword_index.cache_clear()
