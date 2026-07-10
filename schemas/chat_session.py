from typing import Literal

from pydantic import BaseModel, Field

from schemas.logistics import LogisticsIntent, QuoteOptionMessage, ShippingRateOption
from schemas.thinking import ThinkingStep


class StoredChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1)
    quote: ShippingRateOption | None = None
    quote_options: list[ShippingRateOption] = Field(default_factory=list)
    quote_intro: str | None = None
    quote_footer: str | None = None
    quote_option_messages: list[QuoteOptionMessage] = Field(default_factory=list)
    thinking_steps: list[ThinkingStep] = Field(default_factory=list)


class ClientChatSession(BaseModel):
    client_id: str
    messages: list[StoredChatMessage] = Field(default_factory=list)
    last_intent: LogisticsIntent | None = None
    last_thinking_steps: list[ThinkingStep] = Field(default_factory=list)
    updated_at: str | None = None


class ChatSessionResponse(BaseModel):
    client_id: str
    messages: list[StoredChatMessage] = Field(default_factory=list)
    last_intent: LogisticsIntent | None = None
    last_thinking_steps: list[ThinkingStep] = Field(default_factory=list)
    updated_at: str | None = None


class ChatSessionClearResponse(BaseModel):
    success: bool = True
    message: str = "聊天记录已清空"
