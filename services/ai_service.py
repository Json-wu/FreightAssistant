from schemas.chat import ChatRequest, ChatResponse, StructuredAnswer
from services.llm_client import LangChainLLMClient
from utils.config import Settings
from utils.tracing import TRACE_ANALYZE_LOGISTICS, traceable_step


class AIService:
    def __init__(
        self,
        settings: Settings,
        *,
        llm_client: LangChainLLMClient,
    ) -> None:
        self._settings = settings
        self._llm = llm_client

    @traceable_step(name="AI 对话", run_type="llm")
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

        result = await self._llm.ainvoke_structured(
            response_model=StructuredAnswer,
            messages=messages,
            run_name=TRACE_ANALYZE_LOGISTICS,
        )

        return ChatResponse(
            answer=result.answer,
            confidence=result.confidence,
            model=self._settings.openai_model,
        )

    async def close(self) -> None:
        return None
