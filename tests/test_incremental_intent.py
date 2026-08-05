"""Phase 3：+5kg / 再增加一箱 增量短路路径。"""

from __future__ import annotations

from schemas.logistics import CargoValueType, LogisticsIntent, PackageDimension
from utils.incremental_intent import (
    try_incremental_box_update,
    try_incremental_intent_update,
    try_incremental_weight_update,
)


def _complete_intent() -> LogisticsIntent:
    return LogisticsIntent(
        origin="上海",
        destination="印度孟买",
        postal_code="400001",
        cargo_name="羽毛球拍",
        total_weight=35,
        cargo_value_type=CargoValueType.GENERAL,
        dimensions=[
            PackageDimension(length_cm=56, width_cm=47, height_cm=48, count=1, weight_kg=35),
        ],
    )


def test_incremental_plus_five_kg() -> None:
    previous = _complete_intent()
    updated, desc = try_incremental_weight_update("+5kg", previous)
    assert updated is not None
    assert updated.total_weight == 40
    assert desc is not None
    assert "40" in desc


def test_incremental_absolute_weight() -> None:
    previous = _complete_intent()
    updated, _ = try_incremental_weight_update("31kg", previous)
    assert updated is not None
    assert updated.total_weight == 31


def test_incremental_rejects_other_field_changes() -> None:
    previous = _complete_intent()
    updated, _ = try_incremental_weight_update("改成孟买 +5kg", previous)
    assert updated is None


def test_incremental_requires_previous_intent() -> None:
    updated, _ = try_incremental_weight_update("+5kg", None)
    assert updated is None


def test_incremental_add_one_box() -> None:
    previous = _complete_intent()
    updated, desc = try_incremental_box_update("再增加一箱呢？", previous)
    assert updated is not None
    assert updated.dimensions[0].count == 2
    assert updated.dimensions[0].weight_kg == 35
    assert updated.total_weight == 70
    assert desc is not None
    assert "2" in desc


def test_incremental_add_two_boxes() -> None:
    previous = _complete_intent()
    updated, _ = try_incremental_box_update("再加两箱", previous)
    assert updated is not None
    assert updated.dimensions[0].count == 3
    assert updated.total_weight == 105


def test_incremental_set_two_boxes() -> None:
    previous = _complete_intent()
    updated, _ = try_incremental_box_update("改成2箱", previous)
    assert updated is not None
    assert updated.dimensions[0].count == 2
    assert updated.total_weight == 70


def test_incremental_intent_prefers_box_over_unrelated() -> None:
    previous = _complete_intent()
    updated, desc = try_incremental_intent_update("再增加一箱", previous)
    assert updated is not None
    assert updated.total_weight == 70
    assert desc is not None
