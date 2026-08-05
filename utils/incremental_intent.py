from __future__ import annotations

import re

from schemas.logistics import LogisticsIntent
from services.price_engine import is_intent_complete

ABSOLUTE_WEIGHT_PATTERN = re.compile(
    r"(?:改成|改为|重量|实重|总重)?\s*(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)\b",
    re.IGNORECASE,
)
DELTA_WEIGHT_PATTERN = re.compile(
    r"([+\-]\s*\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)?",
    re.IGNORECASE,
)
OTHER_FIELD_PATTERN = re.compile(
    r"(?:品名|货物|目的地|邮编|空派|海派|带电|电池|尺寸|立方|cbm|"
    r"origin|destination|cargo|postal|air|sea|battery|改成|改为|换到)",
    re.IGNORECASE,
)
# 「改成N箱」允许「改成」；其它字段变更仍排除
BOX_OTHER_FIELD_PATTERN = re.compile(
    r"(?:品名|货物|目的地|邮编|空派|海派|带电|电池|尺寸|立方|cbm|"
    r"origin|destination|cargo|postal|air|sea|battery|换到)",
    re.IGNORECASE,
)

CN_NUMERALS: dict[str, int] = {
    "一": 1,
    "壹": 1,
    "两": 2,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

ADD_BOXES_PATTERN = re.compile(
    r"(?:再(?:增加|加)|多加?|增加|加)\s*([一二两三四五六七八九十\d]+)?\s*箱",
)
SET_BOXES_PATTERN = re.compile(
    r"(?:改成|改为|一共|共|变成)\s*([一二两三四五六七八九十\d]+)\s*箱",
)
PLUS_BOXES_PATTERN = re.compile(
    r"\+\s*([一二两三四五六七八九十\d]+)\s*箱",
)


def _parse_count_token(token: str | None) -> int | None:
    if token is None or token == "":
        return 1
    if token.isdigit():
        value = int(token)
        return value if value > 0 else None
    if token in CN_NUMERALS:
        return CN_NUMERALS[token]
    return None


def _parse_weight_delta(text: str) -> float | None:
    delta_match = DELTA_WEIGHT_PATTERN.search(text)
    if delta_match:
        return float(delta_match.group(1).replace(" ", ""))

    absolute_match = ABSOLUTE_WEIGHT_PATTERN.search(text)
    if absolute_match:
        return float(absolute_match.group(1))
    return None


def _is_delta_only_message(text: str) -> bool:
    stripped = text.strip()
    if OTHER_FIELD_PATTERN.search(stripped):
        return False
    if DELTA_WEIGHT_PATTERN.search(stripped):
        return True
    if ABSOLUTE_WEIGHT_PATTERN.fullmatch(stripped) or ABSOLUTE_WEIGHT_PATTERN.search(stripped):
        compact = ABSOLUTE_WEIGHT_PATTERN.sub("", stripped).strip("，。,.!！?？ \t")
        return len(compact) <= 8
    return False


def _is_box_only_message(text: str) -> bool:
    stripped = text.strip()
    if BOX_OTHER_FIELD_PATTERN.search(stripped):
        return False
    return bool(
        ADD_BOXES_PATTERN.search(stripped)
        or SET_BOXES_PATTERN.search(stripped)
        or PLUS_BOXES_PATTERN.search(stripped)
    )


def _current_box_count(intent: LogisticsIntent) -> int:
    if intent.dimensions:
        total = sum(max(dim.count, 1) for dim in intent.dimensions)
        return max(total, 1)
    return 1


def _apply_box_count(intent: LogisticsIntent, new_count: int) -> LogisticsIntent:
    old_count = _current_box_count(intent)
    if new_count <= 0 or new_count == old_count:
        return intent

    ratio = new_count / old_count
    updated = intent.model_copy(deep=True)

    if updated.total_weight is not None:
        updated.total_weight = round(updated.total_weight * ratio, 3)
    if updated.total_cbm is not None:
        updated.total_cbm = round(updated.total_cbm * ratio, 6)

    if updated.dimensions:
        if len(updated.dimensions) == 1:
            dim = updated.dimensions[0].model_copy(deep=True)
            # weight_kg 视为单箱重，不随箱数放大
            dim.count = new_count
            updated.dimensions = [dim]
        else:
            # 多规格时把增量落到第一项 count
            dims = [item.model_copy(deep=True) for item in updated.dimensions]
            other = sum(max(item.count, 1) for item in dims[1:])
            dims[0].count = max(new_count - other, 1)
            updated.dimensions = dims

    return updated


def try_incremental_weight_update(
    user_message: str,
    previous_intent: LogisticsIntent | None,
) -> tuple[LogisticsIntent | None, str | None]:
    """若多轮对话仅调整重量（如「+5kg」），跳过 LLM 直接合并意图。"""
    if previous_intent is None or not is_intent_complete(previous_intent):
        return None, None
    if not _is_delta_only_message(user_message):
        return None, None

    parsed = _parse_weight_delta(user_message)
    if parsed is None:
        return None, None

    base_weight = previous_intent.total_weight or 0.0
    if user_message.strip().startswith(("+", "-")) or DELTA_WEIGHT_PATTERN.search(user_message):
        new_weight = round(base_weight + parsed, 3)
        change_desc = f"{base_weight:g} → {new_weight:g} kg（{parsed:+g} kg）"
    else:
        new_weight = round(parsed, 3)
        change_desc = f"{base_weight:g} → {new_weight:g} kg"

    if new_weight <= 0:
        return None, None

    updated = previous_intent.model_copy(deep=True)
    updated.total_weight = new_weight

    if len(updated.dimensions) == 1 and updated.dimensions[0].weight_kg is not None:
        dim = updated.dimensions[0].model_copy(deep=True)
        # 单箱规格时，绝对改重视为改单箱重；总重已在上面更新
        if dim.count <= 1:
            dim.weight_kg = new_weight
        updated.dimensions = [dim]

    return updated, change_desc


def try_incremental_box_update(
    user_message: str,
    previous_intent: LogisticsIntent | None,
) -> tuple[LogisticsIntent | None, str | None]:
    """若多轮仅调整箱数（如「再增加一箱」），跳过 LLM 直接合并意图。"""
    if previous_intent is None or not is_intent_complete(previous_intent):
        return None, None
    if not _is_box_only_message(user_message):
        return None, None

    text = user_message.strip()
    old_count = _current_box_count(previous_intent)
    new_count: int | None = None

    set_match = SET_BOXES_PATTERN.search(text)
    if set_match:
        new_count = _parse_count_token(set_match.group(1))
    else:
        plus_match = PLUS_BOXES_PATTERN.search(text)
        add_match = ADD_BOXES_PATTERN.search(text)
        match = plus_match or add_match
        if match:
            delta = _parse_count_token(match.group(1))
            if delta is not None:
                new_count = old_count + delta

    if new_count is None or new_count == old_count:
        return None, None

    updated = _apply_box_count(previous_intent, new_count)
    change_desc = (
        f"箱数 {old_count} → {new_count}，"
        f"总重 {(previous_intent.total_weight or 0):g} → {(updated.total_weight or 0):g} kg"
    )
    return updated, change_desc


def try_incremental_intent_update(
    user_message: str,
    previous_intent: LogisticsIntent | None,
) -> tuple[LogisticsIntent | None, str | None]:
    """多轮增量短路：先重量，再箱数。"""
    weight_updated, weight_desc = try_incremental_weight_update(user_message, previous_intent)
    if weight_updated is not None:
        return weight_updated, weight_desc
    return try_incremental_box_update(user_message, previous_intent)
