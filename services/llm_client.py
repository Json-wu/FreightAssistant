from __future__ import annotations

from typing import Any, Literal, TypeVar

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from utils.config import Settings, structured_output_method_for_model

T = TypeVar("T", bound=BaseModel)
StructuredOutputMethod = Literal["function_calling", "json_mode"]


class LangChainLLMClient:
    """Shared @langchain/openai client with Pydantic structured output."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._method: StructuredOutputMethod = structured_output_method_for_model(
            settings.openai_model
        )
        self._chat = ChatOpenAI(
            model=settings.openai_model,
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            timeout=settings.openai_timeout,
        )

    @staticmethod
    def _to_lc_messages(messages: list[dict[str, str]]) -> list[BaseMessage]:
        lc_messages: list[BaseMessage] = []
        for item in messages:
            role = item["role"]
            content = item["content"]
            if role == "system":
                lc_messages.append(SystemMessage(content=content))
            elif role == "assistant":
                lc_messages.append(AIMessage(content=content))
            else:
                lc_messages.append(HumanMessage(content=content))
        return lc_messages

    async def ainvoke_structured(
        self,
        *,
        response_model: type[T],
        messages: list[dict[str, str]],
        run_name: str | None = None,
    ) -> T:
        structured = self._chat.with_structured_output(
            response_model,
            method=self._method,
        )
        if run_name:
            structured = structured.with_config({"run_name": run_name})

        result: Any = await structured.ainvoke(self._to_lc_messages(messages))
        if isinstance(result, response_model):
            return result
        return response_model.model_validate(result)

    @property
    def model(self) -> str:
        return self._settings.openai_model

    async def close(self) -> None:
        root_async_client = getattr(self._chat, "root_async_client", None)
        if root_async_client is not None:
            await root_async_client.close()
