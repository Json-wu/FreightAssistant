from __future__ import annotations

from schemas.logistics import PostalCodeInference
from services.llm_client import LangChainLLMClient
from utils.tracing import TRACE_ANALYZE_LOGISTICS, traceable_step

POSTAL_LOOKUP_SYSTEM_PROMPT = """\
你是印度物流邮编（PIN Code）查询助手。根据用户描述的目的地，推断用于派送分区与偏远判定的 6 位印度 PIN 码。

规则：
1. 仅输出印度目的地 PIN 码（6 位数字，如 400001、797001、700086）。
2. 用户提到城市时，使用该城市常见主要 PIN（如孟买 400001、金奈 600001、加尔各答 700001）。
3. 仅提到邦/地区而无城市时，使用该邦首府或物流枢纽的代表 PIN（如那加兰邦→797001 Kohima）。
4. 用户原文已含 6 位数字邮编时，直接采用该邮编。
5. 目的地 clearly 非印度，postal_code 返回 null。
6. 完全无法可靠推断时 postal_code 返回 null，confidence 填 low；不要编造明显错误的邮编。
7. reason 用中文简要说明依据（20 字以内为宜）。
"""


class PostalLookupService:
    """使用 LangChain OpenAI 兼容接口推断印度邮编。"""

    def __init__(self, llm_client: LangChainLLMClient) -> None:
        self._llm = llm_client

    @traceable_step(name=TRACE_ANALYZE_LOGISTICS, run_type="llm")
    async def infer_india_postal_code(
        self,
        destination: str | None,
        *,
        origin: str | None = None,
        context_text: str | None = None,
    ) -> PostalCodeInference:
        if not destination:
            return PostalCodeInference(
                postal_code=None,
                confidence="low",
                reason="缺少目的地",
            )

        user_lines = [
            f"目的地: {destination}",
        ]
        if origin:
            user_lines.append(f"出发地: {origin}")
        if context_text:
            user_lines.append(f"用户完整描述:\n{context_text}")

        return await self._llm.ainvoke_structured(
            response_model=PostalCodeInference,
            messages=[
                {"role": "system", "content": POSTAL_LOOKUP_SYSTEM_PROMPT},
                {"role": "user", "content": "\n".join(user_lines)},
            ],
            run_name="印度邮编推断",
        )
