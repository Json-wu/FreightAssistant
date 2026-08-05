"""Step 3-4 自测：Agent Tools 与 QuoteGraph 编排。"""

from __future__ import annotations

import pytest

from schemas.logistics import CargoValueType, LogisticsIntent, PackageDimension, Priority
from services.agent_tools import AgentTools
from services.policy_service import PolicyService
from utils.quote_selector import build_presentation_quotes


class _StubLogistics:
    async def _extract_intent_with_trace(self, user_message, history=None, previous_intent=None):
        intent = LogisticsIntent(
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
        return intent, []

    async def _resolve_postal_with_trace(self, intent, context_text=None):
        from schemas.thinking import ThinkingStep

        return ThinkingStep(step=6, title="邮编", summary="ok")

    async def _check_remote_area_with_trace(self, intent):
        from schemas.thinking import ThinkingStep
        from services.remote_area_check import RemoteAreaStatus

        return RemoteAreaStatus.NORMAL, ThinkingStep(step=7, title="偏远", summary="非偏远")

    async def _calculate_rates(self, intent, remote_status=None):
        return []

    async def _generate_follow_up(self, intent):
        from schemas.thinking import ThinkingStep

        return "请补充信息", ThinkingStep(step=8, title="追问", summary="缺信息")


def test_agent_tools_policy_search() -> None:
    tools = AgentTools(_StubLogistics(), PolicyService())  # type: ignore[arg-type]
    results = tools.search_policies("电池", category="packaging")
    assert results


def test_agent_tools_compliance() -> None:
    tools = AgentTools(_StubLogistics(), PolicyService())  # type: ignore[arg-type]
    intent = LogisticsIntent(cargo_name="锂电池", cargo_value_type=CargoValueType.WITH_BATTERY)
    items = tools.check_policy_compliance(intent)
    assert any(item.rule_id == "battery_packaging_required" for item in items)


@pytest.mark.asyncio
async def test_quote_graph_incomplete_path() -> None:
    from services.quote_graph import run_quote_graph

    class IncompleteLogistics(_StubLogistics):
        async def _extract_intent_with_trace(
            self,
            user_message,
            history=None,
            previous_intent=None,
            step_callback=None,
        ):
            intent = LogisticsIntent(cargo_name="测试")
            return intent, []

    tools = AgentTools(IncompleteLogistics(), PolicyService())  # type: ignore[arg-type]
    result = await run_quote_graph(tools, user_message="测试")
    assert result.status == "incomplete"


def test_priority_expedited_prefers_express_lane() -> None:
    from schemas.logistics import ShippingRateOption

    express = ShippingRateOption(
        origin="深圳",
        destination="孟买",
        country="印度",
        channel="快递",
        transport="air",
        service_level="加急",
        trade_term="DDU",
        cargo_code="KDDU1",
        cargo_type="普货",
        weight_tier="11-20KG",
        actual_weight_kg=20,
        chargeable_weight_kg=20,
        unit_price=50,
        price_unit="RMB/KG",
        main_fee=1000,
        total_fee=1000,
        currency="RMB",
    )
    ddp = ShippingRateOption(
        origin="深圳",
        destination="孟买",
        country="印度",
        channel="空派",
        transport="air",
        service_level="普通",
        trade_term="DDP",
        cargo_code="KDDP-1类",
        cargo_type="普货",
        weight_tier="11-49KG",
        actual_weight_kg=20,
        chargeable_weight_kg=20,
        unit_price=30,
        price_unit="RMB/KG",
        main_fee=600,
        total_fee=600,
        currency="RMB",
    )
    primary, _ = build_presentation_quotes(
        [express, ddp],
        None,
        priority=Priority.FASTEST,
    )
    assert primary.cargo_code.startswith("KDDU")


@pytest.mark.asyncio
async def test_quote_graph_incremental_skips_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    from services.quote_graph import run_quote_graph

    extract_called = False

    class IncrementalLogistics(_StubLogistics):
        async def _extract_intent_with_trace(
            self,
            user_message,
            history=None,
            previous_intent=None,
            step_callback=None,
        ):
            nonlocal extract_called
            extract_called = True
            return await super()._extract_intent_with_trace(
                user_message,
                history=history,
                previous_intent=previous_intent,
                step_callback=step_callback,
            )

        async def _calculate_rates(self, intent, remote_status=None):
            from schemas.logistics import ShippingRateOption

            return [
                ShippingRateOption(
                    origin="深圳",
                    destination="印度金奈",
                    country="印度",
                    channel="空派",
                    transport="air",
                    service_level="普通",
                    trade_term="DDP",
                    cargo_code="KDDP-5类",
                    cargo_type="普货",
                    weight_tier="21-30KG",
                    actual_weight_kg=intent.total_weight or 31,
                    chargeable_weight_kg=intent.total_weight or 31,
                    unit_price=30,
                    price_unit="RMB/KG",
                    main_fee=930,
                    total_fee=930,
                    currency="RMB",
                )
            ]

    previous = LogisticsIntent(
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

    tools = AgentTools(IncrementalLogistics(), PolicyService())  # type: ignore[arg-type]
    result = await run_quote_graph(
        tools,
        user_message="+5kg",
        previous_intent=previous,
    )
    assert extract_called is False
    assert result.intent is not None
    assert result.intent.total_weight == 31
