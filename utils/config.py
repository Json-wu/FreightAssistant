from functools import lru_cache

from instructor import Mode
from pydantic_settings import BaseSettings, SettingsConfigDict


def instructor_mode_for_model(model: str) -> Mode:
    """DeepSeek V4 thinking models reject forced tool_choice; use markdown JSON instead."""
    model_lower = model.lower()
    if "deepseek-v4" in model_lower or "deepseek-reasoner" in model_lower:
        return Mode.MD_JSON
    return Mode.TOOLS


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

    host: str = "0.0.0.0"
    port: int = 8000


@lru_cache
def get_settings() -> Settings:
    return Settings()
