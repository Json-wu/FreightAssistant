from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, description="User message")
    system_prompt: str | None = Field(
        default=None,
        description="Optional system prompt override",
    )


class StructuredAnswer(BaseModel):
    """Structured output schema for Instructor."""

    answer: str = Field(..., description="Main response to the user")
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Model confidence score between 0 and 1",
    )


class ChatResponse(BaseModel):
    answer: str
    confidence: float
    model: str
