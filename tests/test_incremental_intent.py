"""Phase 3：+5kg 增量短路路径。"""

from __future__ import annotations

from schemas.logistics import CargoValueType, LogisticsIntent, PackageDimension
from utils.incremental_intent import try_incremental_weight_update


def _complete_intent() -> LogisticsIntent:
    return LogisticsIntent(
        origin="深圳",
        destination="印度金奈",
        postal_code="600089",
        cargo_name="热转印机",
        total_weight=26,
        cargo_value_type=CargoValueType.PLUG_IN_NO_BATTERY,
        dimensions=[
            PackageDimension(length_cm=56, width_cm=47, height_cm=48, count=1, weight_kg=26),
        ],
    )


def test_incremental_plus_five_kg() -> None:
    previous = _complete_intent()
    updated, desc = try_incremental_weight_update("+5kg", previous)
    assert updated is not None
    assert updated.total_weight == 31
    assert desc is not None
    assert "31" in desc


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
