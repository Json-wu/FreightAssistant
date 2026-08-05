from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from schemas.logistics import QuoteApiResponse
from schemas.thinking import ThinkingStep


class QuoteStreamEvent(BaseModel):
    """SSE 流式询价事件。"""

    event: Literal["progress", "step", "complete", "error"]
    message: str | None = Field(default=None, description="progress / error 文案")
    step: ThinkingStep | None = None
    thinking_steps: list[ThinkingStep] = Field(default_factory=list)
    data: QuoteApiResponse | None = Field(default=None, description="complete 时的完整响应")
