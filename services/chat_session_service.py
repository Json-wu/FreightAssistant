from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException

from schemas.chat_session import ChatSessionResponse, ClientChatSession, StoredChatMessage
from schemas.logistics import LogisticsIntent, QuoteOptionMessage, ShippingRateOption
from schemas.thinking import ThinkingStep

CLIENT_ID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

ROOT = Path(__file__).resolve().parent.parent
SESSIONS_DIR = ROOT / "data" / "chat_sessions"


def validate_client_id(client_id: str) -> str:
    normalized = client_id.strip()
    if not CLIENT_ID_PATTERN.fullmatch(normalized):
        raise HTTPException(status_code=400, detail="无效的 client_id")
    return normalized


def _session_path(client_id: str) -> Path:
    return SESSIONS_DIR / f"{client_id}.json"


class ChatSessionService:
    def __init__(self, sessions_dir: Path | None = None) -> None:
        self._sessions_dir = sessions_dir or SESSIONS_DIR
        self._sessions_dir.mkdir(parents=True, exist_ok=True)

    def load_session(self, client_id: str) -> ChatSessionResponse:
        client_id = validate_client_id(client_id)
        path = _session_path(client_id)
        if not path.exists():
            return ChatSessionResponse(client_id=client_id)

        with path.open(encoding="utf-8") as file:
            payload = json.load(file)
        session = ClientChatSession.model_validate(payload)
        return ChatSessionResponse(
            client_id=session.client_id,
            messages=session.messages,
            last_intent=session.last_intent,
            last_thinking_steps=session.last_thinking_steps,
            updated_at=session.updated_at,
        )

    def save_session(self, session: ClientChatSession) -> ChatSessionResponse:
        client_id = validate_client_id(session.client_id)
        session.client_id = client_id
        session.updated_at = datetime.now(UTC).isoformat()

        path = _session_path(client_id)
        with path.open("w", encoding="utf-8") as file:
            json.dump(session.model_dump(mode="json"), file, ensure_ascii=False, indent=2)

        return ChatSessionResponse(
            client_id=session.client_id,
            messages=session.messages,
            last_intent=session.last_intent,
            last_thinking_steps=session.last_thinking_steps,
            updated_at=session.updated_at,
        )

    def clear_session(self, client_id: str) -> None:
        client_id = validate_client_id(client_id)
        path = _session_path(client_id)
        if path.exists():
            path.unlink()

    def append_exchange(
        self,
        client_id: str,
        *,
        user_message: str,
        assistant_message: str,
        intent: LogisticsIntent | None,
        quote: ShippingRateOption | None,
        quote_options: list[ShippingRateOption],
        thinking_steps: list[ThinkingStep],
        quote_intro: str | None = None,
        quote_footer: str | None = None,
        quote_option_messages: list[QuoteOptionMessage] | None = None,
    ) -> ChatSessionResponse:
        client_id = validate_client_id(client_id)
        current = self.load_session(client_id)
        session = ClientChatSession(
            client_id=client_id,
            messages=list(current.messages),
            last_intent=current.last_intent,
            last_thinking_steps=list(current.last_thinking_steps),
            updated_at=current.updated_at,
        )

        session.messages.append(
            StoredChatMessage(role="user", content=user_message.strip()),
        )
        session.messages.append(
            StoredChatMessage(
                role="assistant",
                content=assistant_message,
                quote=quote,
                quote_options=quote_options,
                quote_intro=quote_intro,
                quote_footer=quote_footer,
                quote_option_messages=quote_option_messages or [],
                thinking_steps=thinking_steps,
            ),
        )
        session.last_intent = intent
        session.last_thinking_steps = thinking_steps
        return self.save_session(session)
