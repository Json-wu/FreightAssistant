from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from schemas.logistics import LogisticsIntent, QuoteOptionMessage, ShippingRateOption
from schemas.thinking import ThinkingStep


class StoredChatMessage(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1)
    created_at: str | None = None
    feedback: Literal["like", "dislike"] | None = None
    quote: ShippingRateOption | None = None
    quote_options: list[ShippingRateOption] = Field(default_factory=list)
    quote_intro: str | None = None
    quote_footer: str | None = None
    quote_option_messages: list[QuoteOptionMessage] = Field(default_factory=list)
    thinking_steps: list[ThinkingStep] = Field(default_factory=list)

    @field_validator("id", mode="before")
    @classmethod
    def ensure_id(cls, value: str | None) -> str:
        if value:
            return value
        return str(uuid4())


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


class MessageFeedbackRequest(BaseModel):
    feedback: Literal["like", "dislike"] | None = None


class ChatMessageMutationResponse(BaseModel):
    success: bool = True
    message_id: str
    last_intent: LogisticsIntent | None = None
    feedback: Literal["like", "dislike"] | None = None
