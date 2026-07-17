from __future__ import annotations

import os

from utils.config import Settings


def configure_langsmith(settings: Settings) -> bool:
    """Configure LangSmith / LangChain tracing environment variables."""
    if not settings.langsmith_enabled:
        return False

    api_key = settings.langsmith_api_key
    assert api_key is not None

    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGCHAIN_TRACING_V2"] = "true"
    os.environ["LANGSMITH_API_KEY"] = api_key
    os.environ["LANGCHAIN_API_KEY"] = api_key
    os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    os.environ["LANGCHAIN_PROJECT"] = settings.langsmith_project

    if settings.langsmith_endpoint:
        os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint

    return True
