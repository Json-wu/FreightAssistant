import re

from schemas.logistics import ChatTurn, CargoValueType, LogisticsIntent, Priority, ShippingMethodPreference
from utils.cargo_classifier import classify_cargo

# 仅这些缺失项才需要追问用户
USER_REQUIRED_MISSING = frozenset({
    "出发地",
    "目的地",
    "品名",
    "总实重",
    "每箱尺寸或总方数",
    "总方数",
    "尺寸",
    "货值类型",
})


def compute_missing_fields(intent: LogisticsIntent) -> list[str]:
    """根据字段值计算仍缺失的必填项。"""
    missing: list[str] = []
    if not intent.origin:
        missing.append("出发地")
    if not intent.destination:
        missing.append("目的地")
    if not intent.cargo_name:
        missing.append("品名")
    if not intent.total_weight:
        missing.append("总实重")
    if not intent.dimensions and intent.total_cbm is None:
        missing.append("每箱尺寸或总方数")
    if not intent.cargo_value_type:
        missing.append("货值类型")
    return missing


def refresh_missing_info(intent: LogisticsIntent) -> LogisticsIntent:
    """根据当前字段值重新计算 missing_info。"""
    intent.missing_info = compute_missing_fields(intent)
    return intent

# 可由系统推断，禁止写入 missing_info
AUTO_FILLED_FIELDS = frozenset({
    "邮编",
    "出发地邮编",
    "目的地邮编",
    "运输方式偏好",
    "优先级",
    "运输方式",
    "加急",
})

INDIA_CITY_POSTAL_CODES: list[tuple[str, str]] = [
    (r"孟买|mumbai|bombay", "400001"),
    (r"金奈|chennai|madras", "600001"),
    (r"加尔各答|kolkata|calcutta", "700001"),
    (r"新德里|delhi", "110001"),
    (r"班加罗尔|bangalore|bengaluru", "560001"),
    (r"海得拉巴|hyderabad", "500001"),
    (r"普纳|pune", "411001"),
    (r"艾哈迈达巴德|ahmedabad", "380001"),
    (r"苏拉特|surat", "395001"),
    (r"斋浦尔|jaipur", "302001"),
]

# 印度邦/地区 → 代表邮编（用于偏远查询与 ODA 分区；NE 邦多为 79 段）
INDIA_STATE_POSTAL_CODES: list[tuple[str, str]] = [
    (r"那加兰|nagaland", "797001"),
    (r"曼尼普尔|manipur", "795001"),
    (r"米佐|mizoram", "796001"),
    (r"特里普拉|tripura", "799001"),
    (r"梅加拉亚|meghalaya", "793001"),
    (r"阿萨姆|assam", "781001"),
    (r"锡金|sikkim", "737101"),
    (r"阿鲁纳恰尔|arunachal", "791001"),
]

INDIA_DESTINATION_PATTERN = re.compile(
    r"印度|india|"
    r"孟买|mumbai|金奈|chennai|加尔各答|kolkata|新德里|delhi|"
    r"班加罗尔|bangalore|海得拉巴|hyderabad|"
    r"那加兰|nagaland|曼尼普尔|manipur|米佐|mizoram|"
    r"特里普拉|tripura|梅加拉亚|meghalaya|阿萨姆|assam|锡金|sikkim",
    re.IGNORECASE,
)

POSTAL_CODE_PATTERN = re.compile(r"\b(\d{6})\b")
DELIVERY_REQUEST_PATTERN = re.compile(r"派送|到门|送货上门|门到门|需要派|含派送|要派送", re.IGNORECASE)
NO_DELIVERY_PATTERN = re.compile(r"不含派送|不要派送|无需派送|自提|派送费另算|仅到(?:港|机场|码头)", re.IGNORECASE)


def is_india_destination(destination: str | None) -> bool:
    if not destination:
        return False
    return bool(INDIA_DESTINATION_PATTERN.search(destination))


def resolve_postal_code(destination: str | None, postal_code: str | None = None) -> str | None:
    """从目的地文本或已知城市/邦映射推断邮编。"""
    if postal_code:
        digits = re.sub(r"\D", "", postal_code)
        if len(digits) >= 6:
            return digits[:6]
        return postal_code.strip()

    if not destination:
        return None

    match = POSTAL_CODE_PATTERN.search(destination)
    if match:
        return match.group(1)

    dest_lower = destination.lower()
    for pattern, code in INDIA_CITY_POSTAL_CODES:
        if re.search(pattern, dest_lower, re.IGNORECASE):
            return code
    for pattern, code in INDIA_STATE_POSTAL_CODES:
        if re.search(pattern, dest_lower, re.IGNORECASE):
            return code

    return None


def resolve_needs_delivery(text: str, current: bool | None = None) -> bool:
    if NO_DELIVERY_PATTERN.search(text):
        return False
    if DELIVERY_REQUEST_PATTERN.search(text):
        return True
    return bool(current)


def build_combined_user_text(history: list[ChatTurn], current_message: str) -> str:
    """合并多轮用户消息，供尺寸正则等规则补全使用。"""
    parts = [turn.content for turn in history if turn.role == "user"]
    parts.append(current_message)
    return "\n".join(part.strip() for part in parts if part.strip())


def merge_intents(previous: LogisticsIntent, current: LogisticsIntent) -> LogisticsIntent:
    """将上一轮已提取的字段补回当前意图（当前轮非空字段优先）。"""
    merged = current.model_dump()
    prev = previous.model_dump()

    for field in (
        "origin",
        "destination",
        "postal_code",
        "cargo_name",
        "total_weight",
        "total_cbm",
        "cargo_value_type",
        "shipping_method_preference",
        "priority",
        "needs_delivery",
    ):
        if merged.get(field) is None and prev.get(field) is not None:
            merged[field] = prev[field]

    if not merged.get("dimensions") and prev.get("dimensions"):
        merged["dimensions"] = prev["dimensions"]

    if merged.get("needs_delivery") is not True and prev.get("needs_delivery") is True:
        merged["needs_delivery"] = True

    return LogisticsIntent(**merged)


def normalize_logistics_intent(intent: LogisticsIntent) -> LogisticsIntent:
    """应用默认策略并清理不应追问的 missing_info。"""
    if intent.shipping_method_preference is None:
        intent.shipping_method_preference = ShippingMethodPreference.ANY

    if intent.priority is None:
        intent.priority = Priority.NORMAL

    if intent.destination:
        mapped_postal = resolve_postal_code(intent.destination)
        if mapped_postal:
            intent.postal_code = mapped_postal
    elif not intent.postal_code:
        intent.postal_code = resolve_postal_code(intent.destination)

    if not intent.origin and intent.destination:
        dest_text = intent.destination.lower()
        if re.search(r"印度|india|chennai|mumbai|kolkata|delhi|bangalore|金奈|孟买|加尔各答", dest_text):
            intent.origin = "中国"

    if not intent.cargo_value_type and intent.cargo_name:
        intent.cargo_value_type = CargoValueType.GENERAL

    if intent.cargo_name in {"普货", "带电", "插电", "插电不含电池", "特种", "液体", "粉末"}:
        intent.cargo_name = None

    intent = refresh_missing_info(intent)

    intent.missing_info = [
        item
        for item in intent.missing_info
        if item in USER_REQUIRED_MISSING
        and item not in AUTO_FILLED_FIELDS
    ]

    category = classify_cargo(intent.cargo_name, intent.cargo_value_type)
    intent.sea_cargo_code = category.sea_cargo_code
    intent.air_cargo_code = category.air_cargo_code
    intent.cargo_category_reason = category.match_reason

    return intent
