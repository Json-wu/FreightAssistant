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
        dim.weight_kg = new_weight
        updated.dimensions = [dim]

    return updated, change_desc
