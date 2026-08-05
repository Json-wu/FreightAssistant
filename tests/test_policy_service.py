"""Step 2 自测：PolicyService 检索与合规。"""

from __future__ import annotations

from schemas.logistics import CargoValueType, LogisticsIntent
from services.policy_service import PolicyService


def test_search_battery_packaging() -> None:
    service = PolicyService()
    assert service.document_count >= 50
    results = service.search("电池 包装", category="packaging", limit=3)
    assert results, "应能检索到电池包装政策"
    assert any("电池" in r.content or "包装" in r.content for r in results)


def test_search_bis() -> None:
    service = PolicyService()
    results = service.search("BIS 认证", category="certification", limit=3)
    assert results


def test_search_hddp_cargo_note() -> None:
    service = PolicyService()
    results = service.search("HDDP-8", limit=3)
    assert results


def test_compliance_battery() -> None:
    service = PolicyService()
    intent = LogisticsIntent(
        cargo_name="18650锂电池",
        cargo_value_type=CargoValueType.WITH_BATTERY,
        destination="印度孟买",
    )
    items = service.check_compliance(intent)
    rule_ids = {item.rule_id for item in items}
    assert "battery_packaging_required" in rule_ids


def test_compliance_missing_postal() -> None:
    service = PolicyService()
    intent = LogisticsIntent(
        cargo_name="热转印机",
        destination="印度金奈",
        total_weight=100,
    )
    items = service.check_compliance(intent)
    assert any(item.rule_id == "missing_postal_code_india" for item in items)
