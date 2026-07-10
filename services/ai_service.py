import instructor
from openai import AsyncOpenAI

from schemas.chat import ChatRequest, ChatResponse, StructuredAnswer
from utils.config import Settings, instructor_mode_for_model


class AIService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._openai_client = AsyncOpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            timeout=settings.openai_timeout,
        )
        self._client = instructor.from_openai(
            self._openai_client,
            mode=instructor_mode_for_model(settings.openai_model),
        )

    async def chat(self, request: ChatRequest) -> ChatResponse:
        messages: list[dict[str, str]] = []

        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        else:
            messages.append(
                {
                    "role": "system",
                    "content": "You are FreightAssistant, a helpful AI assistant. Respond concisely.",
                }
            )

        messages.append({"role": "user", "content": request.message})

        result: StructuredAnswer = await self._client.chat.completions.create(
            model=self._settings.openai_model,
            messages=messages,
            response_model=StructuredAnswer,
        )

        return ChatResponse(
            answer=result.answer,
            confidence=result.confidence,
            model=self._settings.openai_model,
        )

    async def close(self) -> None:
        await self._openai_client.close()
