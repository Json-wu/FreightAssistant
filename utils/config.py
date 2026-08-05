from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

StructuredOutputMethod = Literal["function_calling", "json_mode"]


def structured_output_method_for_model(model: str) -> StructuredOutputMethod:
    """DeepSeek thinking models reject forced tool_choice; use JSON mode instead."""
    model_lower = model.lower()
    if "deepseek-v4" in model_lower or "deepseek-reasoner" in model_lower:
        return "json_mode"
    return "function_calling"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    app_name: str = "FreightAssistant"
    app_version: str = "0.1.0"
    debug: bool = False

    openai_api_key: str
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    openai_timeout: float = 30.0

    langsmith_api_key: str | None = None
    langsmith_project: str = "freight-assistant"
    langsmith_tracing: bool = False
    langsmith_endpoint: str | None = None

    host: str = "0.0.0.0"
    port: int = 8000
    app_port: int = 8000
    mcp_port: int = 8001
    mcp_host: str = "0.0.0.0"
    mcp_transport: str = "stdio"
    mcp_auth_token: str | None = None
    use_quote_graph: bool = True
    use_langgraph: bool = True
    use_vector_policy_search: bool = False
    embedding_model: str = "text-embedding-3-small"
    policy_embeddings_path: str = "data/policy_embeddings.json"
    qdrant_url: str | None = None
    qdrant_collection: str = "policy_corpus"

    @property
    def langsmith_enabled(self) -> bool:
        return bool(self.langsmith_api_key and self.langsmith_tracing)


@lru_cache
def get_settings() -> Settings:
    return Settings()
