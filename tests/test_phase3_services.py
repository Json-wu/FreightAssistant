"""Phase 3：MCP 工具层、汇率、向量混合检索。"""

from __future__ import annotations

import pytest

from services.policy_service import PolicyService
from services.rate_query_service import list_cargo_codes, query_rate


def test_list_cargo_codes_contains_hddp() -> None:
    codes = list_cargo_codes("印度")
    assert codes
    assert any(item["cargo_code"] == "HDDP-8类" for item in codes)


def test_query_rate_by_cargo_code() -> None:
    result = query_rate("KDDP-5类", 20, transport="air")
    assert result["found"] is True
    assert result["total_fee"] > 0


@pytest.mark.asyncio
async def test_exchange_rate_service(monkeypatch: pytest.MonkeyPatch) -> None:
    from services.exchange_rate_service import ExchangeRateService

    class _FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"rates": {"USD": 0.14}}

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, url: str, params: dict | None = None):
            return _FakeResponse()

    monkeypatch.setattr(
        "services.exchange_rate_service.httpx.AsyncClient",
        lambda **kwargs: _FakeClient(),
    )

    service = ExchangeRateService()
    rate = await service.get_rate("CNY", "USD")
    assert rate == 0.14


def test_policy_hybrid_merge_without_vector_index() -> None:
    service = PolicyService()
    keyword = service.search("电池 包装", limit=3)
    merged = PolicyService._merge_hybrid_results(keyword, [], limit=3)
    assert merged
    assert merged[0].score >= 0
