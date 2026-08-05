from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from schemas.logistics import (
    ChatTurn,
    LogisticsIntent,
    ShippingRateOption,
)
from schemas.policy import PolicyComplianceItem, PolicySearchResult
from schemas.thinking import ThinkingStep
from services.exchange_rate_service import ExchangeRateService
from services.policy_service import PolicyService
from services.rate_query_service import list_cargo_codes, query_rate
from services.price_engine import is_intent_complete
from services.remote_area_check import RemoteAreaStatus
from utils.tracing import TRACE_PROCESS_LOGIC, traceable_step


class LogisticsToolBackend(Protocol):
    async def _extract_intent_with_trace(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
        previous_intent: LogisticsIntent | None = None,
        *,
        step_callback: Callable[[ThinkingStep, list[ThinkingStep]], Awaitable[None]] | None = None,
    ) -> tuple[LogisticsIntent, list[ThinkingStep]]: ...

    async def _resolve_postal_with_trace(
        self,
        intent: LogisticsIntent,
        context_text: str | None = None,
    ) -> ThinkingStep: ...

    async def _check_remote_area_with_trace(
        self,
        intent: LogisticsIntent,
    ) -> tuple[RemoteAreaStatus | None, ThinkingStep]: ...

    async def _calculate_rates(
        self,
        intent: LogisticsIntent,
        remote_status: RemoteAreaStatus | None = None,
    ) -> list[ShippingRateOption]: ...

    async def _generate_follow_up(self, intent: LogisticsIntent) -> tuple[str, ThinkingStep]: ...


class AgentTools:
    """确定性 Agent 工具层：包装 LogisticsService / PolicyService，供 QuoteGraph 调用。"""

    def __init__(
        self,
        logistics: LogisticsToolBackend,
        policy: PolicyService,
        exchange_rate: ExchangeRateService | None = None,
    ) -> None:
        self._logistics = logistics
        self._policy = policy
        self._exchange_rate = exchange_rate or ExchangeRateService()

    async def extract_logistics_intent(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
        previous_intent: LogisticsIntent | None = None,
        *,
        step_callback: Callable[[ThinkingStep, list[ThinkingStep]], Awaitable[None]] | None = None,
    ) -> tuple[LogisticsIntent, list[ThinkingStep]]:
        return await self._logistics._extract_intent_with_trace(
            user_message,
            history=history,
            previous_intent=previous_intent,
            step_callback=step_callback,
        )

    def search_policies(
        self,
        query: str,
        *,
        category: str | None = None,
        limit: int = 5,
    ) -> list[PolicySearchResult]:
        return self._policy.search(query, category=category, limit=limit)

    async def search_policies_async(
        self,
        query: str,
        *,
        category: str | None = None,
        limit: int = 5,
    ) -> list[PolicySearchResult]:
        return await self._policy.search_async(query, category=category, limit=limit)

    def query_rate(
        self,
        cargo_code: str,
        weight_kg: float,
        *,
        transport: str = "air",
    ) -> dict[str, object]:
        return query_rate(cargo_code, weight_kg, transport=transport)

    def list_cargo_codes(self, country: str = "印度") -> list[dict[str, object]]:
        return list_cargo_codes(country=country)

    async def get_exchange_rate(self, from_currency: str, to_currency: str) -> float:
        return await self._exchange_rate.get_rate(from_currency, to_currency)

    async def convert_currency(
        self,
        amount: float,
        from_currency: str,
        to_currency: str,
    ) -> dict[str, float | str]:
        return await self._exchange_rate.convert(amount, from_currency, to_currency)

    def check_policy_compliance(self, intent: LogisticsIntent) -> list[PolicyComplianceItem]:
        return self._policy.check_compliance(intent)

    async def resolve_postal_with_trace(
        self,
        intent: LogisticsIntent,
        context_text: str | None = None,
    ) -> ThinkingStep:
        return await self._logistics._resolve_postal_with_trace(intent, context_text)

    async def check_remote_area_with_trace(
        self,
        intent: LogisticsIntent,
    ) -> tuple[RemoteAreaStatus | None, ThinkingStep]:
        return await self._logistics._check_remote_area_with_trace(intent)

    async def calculate_shipping_rates(
        self,
        intent: LogisticsIntent,
        remote_status: RemoteAreaStatus | None = None,
    ) -> list[ShippingRateOption]:
        return await self._logistics._calculate_rates(intent, remote_status=remote_status)

    async def generate_follow_up(self, intent: LogisticsIntent) -> tuple[str, ThinkingStep]:
        return await self._logistics._generate_follow_up(intent)

    @staticmethod
    def is_complete(intent: LogisticsIntent) -> bool:
        return is_intent_complete(intent)


class QuoteGraphRunner:
    """询价编排入口。"""

    def __init__(self, tools: AgentTools) -> None:
        self._tools = tools

    async def stream(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
        previous_intent: LogisticsIntent | None = None,
    ):
        from services.quote_graph import stream_quote_graph

        async for event in stream_quote_graph(
            self._tools,
            user_message=user_message,
            history=history,
            previous_intent=previous_intent,
        ):
            yield event

    @traceable_step(name=TRACE_PROCESS_LOGIC, run_type="chain")
    async def run(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
        previous_intent: LogisticsIntent | None = None,
    ) -> Any:
        from services.quote_graph import run_quote_graph

        return await run_quote_graph(
            self._tools,
            user_message=user_message,
            history=history,
            previous_intent=previous_intent,
        )
