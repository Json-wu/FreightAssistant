from __future__ import annotations

import time
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class ThinkingStepStatus(str, Enum):
    DONE = "done"
    SKIPPED = "skipped"
    ERROR = "error"


class ThinkingStep(BaseModel):
    step: int = Field(description="步骤序号")
    title: str = Field(description="步骤标题")
    status: ThinkingStepStatus = ThinkingStepStatus.DONE
    summary: str = Field(description="步骤摘要")
    detail: dict[str, Any] | list[Any] | str | None = Field(
        default=None,
        description="结构化详情，供 UI 展示",
    )
    duration_ms: float | None = Field(default=None, description="耗时毫秒")


def step_timer() -> float:
    return time.perf_counter()
