from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException

from schemas.chat_session import (
    ChatMessageMutationResponse,
    ChatSessionResponse,
    ClientChatSession,
    StoredChatMessage,
)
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
        fallback_time = session.updated_at or datetime.now(UTC).isoformat()
        session.messages = self._normalize_messages(session.messages, fallback_time)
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

    def _normalize_messages(
        self,
        messages: list[StoredChatMessage],
        fallback_time: str,
    ) -> list[StoredChatMessage]:
        """为旧会话消息补全 id / created_at。"""
        normalized: list[StoredChatMessage] = []
        for message in messages:
            payload = message.model_dump()
            if not payload.get("created_at"):
                payload["created_at"] = fallback_time
            normalized.append(StoredChatMessage.model_validate(payload))
        return normalized

    @staticmethod
    def _sync_session_state(session: ClientChatSession) -> None:
        if not session.messages:
            session.last_intent = None
            session.last_thinking_steps = []
            return
        for message in reversed(session.messages):
            if message.role == "assistant" and message.thinking_steps:
                session.last_thinking_steps = message.thinking_steps
                break
        if session.messages[-1].role != "assistant":
            session.last_intent = None

    def delete_message(self, client_id: str, message_id: str) -> ChatMessageMutationResponse:
        client_id = validate_client_id(client_id)
        message_id = message_id.strip()
        current = self.load_session(client_id)
        session = ClientChatSession(
            client_id=client_id,
            messages=list(current.messages),
            last_intent=current.last_intent,
            last_thinking_steps=list(current.last_thinking_steps),
            updated_at=current.updated_at,
        )
        index = next((idx for idx, msg in enumerate(session.messages) if msg.id == message_id), None)
        if index is None:
            raise HTTPException(status_code=404, detail="消息不存在")
        session.messages.pop(index)
        self._sync_session_state(session)
        saved = self.save_session(session)
        return ChatMessageMutationResponse(
            message_id=message_id,
            last_intent=saved.last_intent,
        )

    def set_message_feedback(
        self,
        client_id: str,
        message_id: str,
        feedback: Literal["like", "dislike"] | None,
    ) -> ChatMessageMutationResponse:
        client_id = validate_client_id(client_id)
        message_id = message_id.strip()
        current = self.load_session(client_id)
        session = ClientChatSession(
            client_id=client_id,
            messages=list(current.messages),
            last_intent=current.last_intent,
            last_thinking_steps=list(current.last_thinking_steps),
            updated_at=current.updated_at,
        )
        target = next((msg for msg in session.messages if msg.id == message_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="消息不存在")
        if target.role != "assistant":
            raise HTTPException(status_code=400, detail="仅 AI 回复支持评价")
        target.feedback = feedback
        saved = self.save_session(session)
        return ChatMessageMutationResponse(
            message_id=message_id,
            last_intent=saved.last_intent,
            feedback=feedback,
        )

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
    ) -> tuple[ChatSessionResponse, str, str]:
        client_id = validate_client_id(client_id)
        current = self.load_session(client_id)
        session = ClientChatSession(
            client_id=client_id,
            messages=list(current.messages),
            last_intent=current.last_intent,
            last_thinking_steps=list(current.last_thinking_steps),
            updated_at=current.updated_at,
        )
        now = datetime.now(UTC).isoformat()
        user_msg = StoredChatMessage(
            id=str(uuid4()),
            role="user",
            content=user_message.strip(),
            created_at=now,
        )
        assistant_msg = StoredChatMessage(
            id=str(uuid4()),
            role="assistant",
            content=assistant_message,
            created_at=now,
            quote=quote,
            quote_options=quote_options,
            quote_intro=quote_intro,
            quote_footer=quote_footer,
            quote_option_messages=quote_option_messages or [],
            thinking_steps=thinking_steps,
        )
        session.messages.append(user_msg)
        session.messages.append(assistant_msg)
        session.last_intent = intent
        session.last_thinking_steps = thinking_steps
        saved = self.save_session(session)
        return saved, user_msg.id, assistant_msg.id
