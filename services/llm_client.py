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

    def _messages_for_structured(
        self,
        messages: list[dict[str, str]],
        response_model: type[T],
    ) -> list[dict[str, str]]:
        """json_mode / response_format=json_object 要求 prompt 中出现 'json'。"""
        if self._method != "json_mode":
            return messages

        schema_hint = (
            f"Return a single valid JSON object matching the schema of "
            f"{response_model.__name__}. Do not wrap the JSON in markdown."
        )
        enriched = [dict(item) for item in messages]
        for item in enriched:
            if item.get("role") == "system":
                content = item.get("content") or ""
                if "json" not in content.lower():
                    item["content"] = f"{content.rstrip()}\n\n{schema_hint}"
                return enriched

        enriched.insert(0, {"role": "system", "content": schema_hint})
        return enriched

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

        prepared = self._messages_for_structured(messages, response_model)
        result: Any = await structured.ainvoke(self._to_lc_messages(prepared))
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
