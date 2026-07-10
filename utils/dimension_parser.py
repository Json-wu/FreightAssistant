"""从用户原文中规则补全尺寸、重量、品名等结构化信息。"""

from __future__ import annotations

import re

from schemas.logistics import CargoValueType, LogisticsIntent, PackageDimension

DIMENSION_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)\s*(?:cm|CM|厘米)?",
)
WEIGHT_TOTAL_PATTERN = re.compile(
    r"总(?:实)?重(?:量)?[:：]?\s*(\d+(?:\.\d+)?)\s*(?:kg|KG|公斤)?",
    re.IGNORECASE,
)
WEIGHT_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:kg|KG|公斤)",
    re.IGNORECASE,
)
CBM_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:cbm|CBM|方数?|立方米)",
    re.IGNORECASE,
)
POSTAL_CODE_PATTERN = re.compile(r"\b(\d{6})\b")
BOX_COUNT_PATTERN = re.compile(
    r"(\d+)\s*(?:箱|box|BOX|件)",
    re.IGNORECASE,
)

CARGO_NAME_PATTERNS = [
    re.compile(r"货物(?:是|为)[:：]?\s*([^，,。\n；;]+)"),
    re.compile(r"品名[:：]\s*([^，,。\n；;]+)"),
    re.compile(r"发(?:货)?(?:的是|品)[:：]?\s*([^，,。\n；;]+)"),
]

CARGO_VALUE_HINTS: list[tuple[re.Pattern[str], CargoValueType]] = [
    (re.compile(r"插电.{0,6}(?:没有|无|不含).{0,4}电池", re.I), CargoValueType.PLUG_IN_NO_BATTERY),
    (re.compile(r"插电不含电池|插电无电池", re.I), CargoValueType.PLUG_IN_NO_BATTERY),
    (re.compile(r"带电|有电池|纯电池|移动电源", re.I), CargoValueType.WITH_BATTERY),
    (re.compile(r"液体|化妆品", re.I), CargoValueType.LIQUID),
    (re.compile(r"粉末", re.I), CargoValueType.POWDER),
    (re.compile(r"特种", re.I), CargoValueType.SPECIAL),
    (re.compile(r"普货", re.I), CargoValueType.GENERAL),
]

ORIGIN_PATTERNS = [
    re.compile(r"从\s*([^到至发\s，,。\n]{2,20}?)\s*(?:发|出)"),
    re.compile(r"([\u4e00-\u9fffA-Za-z]{2,12}?)\s*到\s*印度"),
    re.compile(r"^([\u4e00-\u9fffA-Za-z]{2,12}?)\s*到"),
]
DESTINATION_PATTERNS = [
    re.compile(
        r"(?:到|至|发)\s*(?:印度)?(金奈|孟买|加尔各答|新德里|班加罗尔|海得拉巴|普纳|苏拉特|斋浦尔|"
        r"Chennai|Mumbai|Kolkata|Bangalore|Hyderabad|Pune|Delhi)",
        re.IGNORECASE,
    ),
    re.compile(r"到货地址[:：].*?(Kolkata[^，,。\n]*)", re.IGNORECASE),
    re.compile(r"到货地址[:：].*?(Chennai[^，,。\n]*)", re.IGNORECASE),
    re.compile(r"(Chennai|Mumbai|Kolkata|Bangalore|Hyderabad|Pune|Delhi)[^，,。\n]*", re.IGNORECASE),
    re.compile(r"(金奈|孟买|加尔各答|新德里|班加罗尔|海得拉巴|普纳|苏拉特|斋浦尔)[^，,。\n]*"),
    re.compile(r"到\s*(印度[\u4e00-\u9fff]{2,10})"),
    re.compile(r"发\s*(印度[\u4e00-\u9fffA-Za-z]+)"),
    re.compile(r"邮编[:：]?\s*(Chennai|Mumbai|Kolkata|Delhi|金奈|孟买|加尔各答|新德里)", re.IGNORECASE),
]

CITY_CANONICAL_NAMES: dict[str, str] = {
    "chennai": "金奈",
    "madras": "金奈",
    "mumbai": "孟买",
    "bombay": "孟买",
    "kolkata": "加尔各答",
    "calcutta": "加尔各答",
    "delhi": "新德里",
    "bangalore": "班加罗尔",
    "bengaluru": "班加罗尔",
    "hyderabad": "海得拉巴",
    "pune": "普纳",
}

INVALID_CARGO_NAMES = frozenset({
    "普货", "带电", "插电", "插电不含电池", "特种", "液体", "粉末",
})

CARGO_NAME_INLINE_PATTERN = re.compile(
    r"[,，]\s*([\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9/+\- ]{0,20}?)\s*(?=\d+\s*(?:kg|KG|公斤)|\d+\s*[xX×*]|$)",
    re.IGNORECASE,
)


def extract_dimensions_from_text(text: str) -> list[PackageDimension]:
    dimensions: list[PackageDimension] = []
    box_count_match = BOX_COUNT_PATTERN.search(text)
    default_count = int(box_count_match.group(1)) if box_count_match else 1

    for match in DIMENSION_PATTERN.finditer(text):
        length, width, height = map(float, match.groups())
        per_box_weight = _extract_per_box_weight(text)
        dimensions.append(
            PackageDimension(
                length_cm=length,
                width_cm=width,
                height_cm=height,
                count=default_count if len(dimensions) == 0 else 1,
                weight_kg=per_box_weight,
            )
        )
    return dimensions


def _extract_per_box_weight(text: str) -> float | None:
    per_box = re.search(
        r"单箱(?:数据)?[:：]?\s*[^0-9]*(\d+(?:\.\d+)?)\s*(?:kg|KG|公斤)?",
        text,
        re.I,
    )
    if per_box:
        return float(per_box.group(1))
    return None


def _extract_total_weight(text: str) -> float | None:
    total_match = WEIGHT_TOTAL_PATTERN.search(text)
    if total_match:
        return float(total_match.group(1))

    weights = [float(match.group(1)) for match in WEIGHT_PATTERN.finditer(text)]
    if not weights:
        return None
    return max(weights)


def _extract_cargo_name(text: str) -> str | None:
    for pattern in CARGO_NAME_PATTERNS:
        match = pattern.search(text)
        if match:
            name = match.group(1).strip()
            name = re.sub(r"\s*(?:插电|带电|普货|没有电池).*$", "", name).strip(" ，,")
            if name:
                return name

    inline = CARGO_NAME_INLINE_PATTERN.search(text)
    if inline:
        name = inline.group(1).strip(" ，,")
        if name and name not in {"普货", "带电", "插电"}:
            return name
    return None


def _extract_cargo_value_type(text: str) -> CargoValueType | None:
    for pattern, value_type in CARGO_VALUE_HINTS:
        if pattern.search(text):
            return value_type
    return None


KNOWN_ORIGIN_CITIES = (
    "深圳", "上海", "广州", "义乌", "东莞", "宁波", "青岛", "北京", "杭州", "厦门", "佛山", "苏州",
)


def _extract_origin(text: str) -> str | None:
    for city in KNOWN_ORIGIN_CITIES:
        if re.search(rf"{re.escape(city)}\s*到", text):
            return city

    for pattern in ORIGIN_PATTERNS:
        match = pattern.search(text)
        if match:
            origin = match.group(1).strip(" ，,")
            if origin and len(origin) >= 2:
                return origin
    return None


def normalize_destination_name(destination: str) -> str:
    cleaned = destination.strip(" ，,")
    cleaned = re.sub(r"^印度", "", cleaned).strip() or destination.strip()
    lowered = cleaned.lower()
    for key, canonical in CITY_CANONICAL_NAMES.items():
        if key in lowered or lowered == key:
            return canonical
    return cleaned


def _extract_destination(text: str) -> str | None:
    for pattern in DESTINATION_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        dest = match.group(1).strip(" ，,")
        dest = re.sub(r"^邮编[:：]\s*", "", dest).strip()
        if dest and len(dest) >= 2:
            return normalize_destination_name(dest)
    return None


def apply_route_overrides_from_text(
    intent: LogisticsIntent,
    user_message: str,
    *,
    context_text: str | None = None,
) -> LogisticsIntent:
    """用原文路线规则覆盖 LLM 可能误判的 origin/destination（当前消息优先）。"""
    dest = _extract_destination(user_message)
    if not dest and context_text:
        dest = _extract_destination(context_text)
    if dest:
        intent.destination = dest

    origin = _extract_origin(user_message)
    if not origin and context_text:
        origin = _extract_origin(context_text)
    if origin:
        intent.origin = origin

    if intent.cargo_name in INVALID_CARGO_NAMES:
        intent.cargo_name = _extract_cargo_name(user_message) or _extract_cargo_name(context_text or "")

    return intent


def _has_valid_dimensions(intent: LogisticsIntent) -> bool:
    return bool(intent.dimensions) and all(
        dim.length_cm > 0 and dim.width_cm > 0 and dim.height_cm > 0
        for dim in intent.dimensions
    )


def enrich_intent_from_text(intent: LogisticsIntent, user_message: str) -> LogisticsIntent:
    """AI 提取后，从原文规则补全重量、尺寸、品名等字段。"""
    payload = intent.model_dump()
    text = user_message.strip()
    if not text:
        return intent

    if not _has_valid_dimensions(intent):
        extracted = extract_dimensions_from_text(text)
        if extracted:
            payload["dimensions"] = [item.model_dump() for item in extracted]

    if payload.get("total_weight") is None:
        weight = _extract_total_weight(text)
        if weight is not None:
            payload["total_weight"] = weight

    if payload.get("total_cbm") is None:
        cbm_match = CBM_PATTERN.search(text)
        if cbm_match:
            payload["total_cbm"] = float(cbm_match.group(1))

    if not payload.get("cargo_name"):
        cargo_name = _extract_cargo_name(text)
        if cargo_name:
            payload["cargo_name"] = cargo_name

    if payload.get("cargo_value_type") is None:
        cargo_value_type = _extract_cargo_value_type(text)
        if cargo_value_type is not None:
            payload["cargo_value_type"] = cargo_value_type

    if not payload.get("postal_code"):
        postal_match = POSTAL_CODE_PATTERN.search(text)
        if postal_match:
            payload["postal_code"] = postal_match.group(1)

    if not payload.get("origin"):
        origin = _extract_origin(text)
        if origin:
            payload["origin"] = origin

    if not payload.get("destination"):
        destination = _extract_destination(text)
        if destination:
            payload["destination"] = destination
    else:
        override_dest = _extract_destination(text)
        if override_dest:
            payload["destination"] = override_dest

    return LogisticsIntent.model_validate(payload)
