from __future__ import annotations

import httpx

FRANKFURTER_BASE = "https://api.frankfurter.app"


class ExchangeRateService:
    """Frankfurter 免费汇率 API（无需 API Key）。"""

    def __init__(self, timeout: float = 10.0) -> None:
        self._timeout = timeout

    async def get_rate(self, from_currency: str, to_currency: str) -> float:
        from_code = from_currency.strip().upper()
        to_code = to_currency.strip().upper()
        if from_code == to_code:
            return 1.0

        url = f"{FRANKFURTER_BASE}/latest"
        params = {"from": from_code, "to": to_code}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()

        rates = payload.get("rates") or {}
        rate = rates.get(to_code)
        if rate is None:
            raise ValueError(f"未找到 {from_code} → {to_code} 汇率")
        return float(rate)

    async def convert(
        self,
        amount: float,
        from_currency: str,
        to_currency: str,
    ) -> dict[str, float | str]:
        rate = await self.get_rate(from_currency, to_currency)
        return {
            "from_currency": from_currency.upper(),
            "to_currency": to_currency.upper(),
            "rate": rate,
            "amount": amount,
            "converted_amount": round(amount * rate, 4),
        }
