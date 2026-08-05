from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
import json

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from schemas.chat import ChatRequest, ChatResponse
from schemas.chat_session import (
    ChatMessageMutationResponse,
    ChatSessionClearResponse,
    ChatSessionResponse,
    MessageFeedbackRequest,
)
from schemas.logistics import (
    LogisticsIntent,
    LogisticsIntentRequest,
    LogisticsQuoteResponse,
    QuoteApiResponse,
    QuoteRequest,
)
from schemas.rates_admin import (
    RatesConfigUpdateRequest,
    RatesOperationResponse,
    RatesTablesResponse,
    RatesTablesUpdateRequest,
)
from services.ai_service import AIService
from services.chat_session_service import ChatSessionService
from services.llm_client import LangChainLLMClient
from services.logistics_service import LogisticsService
from services.rates_admin_service import RatesAdminService
from utils.config import Settings, get_settings
from utils.exception_handlers import register_exception_handlers
from utils.langsmith_setup import configure_langsmith

DATA_DIR = Path(__file__).resolve().parent / "data"
RATES_CONFIG_PATH = DATA_DIR / "rates_config.json"
EXCEL_PATH = DATA_DIR / "shipping_rates.xlsx"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_langsmith(settings)
    llm_client = LangChainLLMClient(settings)
    ai_service = AIService(settings, llm_client=llm_client)
    logistics_service = LogisticsService(settings, llm_client=llm_client)
    rates_admin_service = RatesAdminService(
        config_path=RATES_CONFIG_PATH,
        excel_path=EXCEL_PATH,
    )
    chat_session_service = ChatSessionService()
    app.state.llm_client = llm_client
    app.state.ai_service = ai_service
    app.state.logistics_service = logistics_service
    app.state.rates_admin_service = rates_admin_service
    app.state.chat_session_service = chat_session_service

    yield

    await llm_client.close()


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
        lifespan=lifespan,
    )

    register_exception_handlers(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["system"])
    async def health_check() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/chat", response_model=ChatResponse, tags=["ai"])
    async def chat(
        request: ChatRequest,
        settings: Settings = Depends(get_settings),
    ) -> ChatResponse:
        ai_service: AIService = app.state.ai_service
        try:
            return await ai_service.chat(request)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"AI service error: {exc}",
            ) from exc

    @app.post(
        "/api/v1/quote",
        response_model=QuoteApiResponse,
        tags=["logistics"],
    )
    async def quote(request: QuoteRequest) -> QuoteApiResponse:
        logistics_service: LogisticsService = app.state.logistics_service
        chat_session_service: ChatSessionService = app.state.chat_session_service
        result: LogisticsQuoteResponse = await logistics_service.process_quote_request(
            request.text,
            history=request.history,
            previous_intent=request.previous_intent,
        )
        user_message_id: str | None = None
        assistant_message_id: str | None = None
        if request.client_id:
            _, user_message_id, assistant_message_id = chat_session_service.append_exchange(
                request.client_id,
                user_message=request.text,
                assistant_message=result.message,
                intent=result.intent,
                quote=result.quote,
                quote_options=result.quote_options,
                quote_intro=result.quote_intro,
                quote_footer=result.quote_footer,
                quote_option_messages=result.quote_option_messages,
                thinking_steps=result.thinking_steps,
            )
        return QuoteApiResponse(
            success=result.status == "complete",
            intent=result.intent,
            quote=result.quote,
            quote_options=result.quote_options,
            message=result.message,
            quote_intro=result.quote_intro,
            quote_footer=result.quote_footer,
            quote_option_messages=result.quote_option_messages,
            thinking_steps=result.thinking_steps,
            policy_items=result.policy_items,
            quote_preview=result.quote_preview,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
        )

    @app.post("/api/v1/quote/stream", tags=["logistics"])
    async def quote_stream(request: QuoteRequest) -> StreamingResponse:
        logistics_service: LogisticsService = app.state.logistics_service
        chat_session_service: ChatSessionService = app.state.chat_session_service

        async def event_generator():
            try:
                async for event in logistics_service.stream_quote_request(
                    request.text,
                    history=request.history,
                    previous_intent=request.previous_intent,
                ):
                    if event.event == "complete" and event.data and request.client_id:
                        result = event.data
                        _, user_message_id, assistant_message_id = chat_session_service.append_exchange(
                            request.client_id,
                            user_message=request.text,
                            assistant_message=result.message,
                            intent=result.intent,
                            quote=result.quote,
                            quote_options=result.quote_options,
                            quote_intro=result.quote_intro,
                            quote_footer=result.quote_footer,
                            quote_option_messages=result.quote_option_messages,
                            thinking_steps=result.thinking_steps,
                        )
                        result.user_message_id = user_message_id
                        result.assistant_message_id = assistant_message_id
                        event = event.model_copy(update={"data": result})
                    yield f"data: {event.model_dump_json()}\n\n"
            except Exception as exc:
                error_event = {
                    "event": "error",
                    "message": str(exc) or "询价处理失败",
                }
                yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/v1/policies/search", tags=["policies"])
    async def search_policies(q: str, category: str | None = None, limit: int = 5) -> dict:
        logistics_service: LogisticsService = app.state.logistics_service
        results = logistics_service._policy.search(q, category=category, limit=limit)
        return {"query": q, "results": [item.model_dump() for item in results]}

    @app.get(
        "/api/v1/chat/session/{client_id}",
        response_model=ChatSessionResponse,
        tags=["chat"],
    )
    async def get_chat_session(client_id: str) -> ChatSessionResponse:
        chat_session_service: ChatSessionService = app.state.chat_session_service
        return chat_session_service.load_session(client_id)

    @app.delete(
        "/api/v1/chat/session/{client_id}",
        response_model=ChatSessionClearResponse,
        tags=["chat"],
    )
    async def clear_chat_session(client_id: str) -> ChatSessionClearResponse:
        chat_session_service: ChatSessionService = app.state.chat_session_service
        chat_session_service.clear_session(client_id)
        return ChatSessionClearResponse()

    @app.delete(
        "/api/v1/chat/session/{client_id}/messages/{message_id}",
        response_model=ChatMessageMutationResponse,
        tags=["chat"],
    )
    async def delete_chat_message(client_id: str, message_id: str) -> ChatMessageMutationResponse:
        chat_session_service: ChatSessionService = app.state.chat_session_service
        return chat_session_service.delete_message(client_id, message_id)

    @app.patch(
        "/api/v1/chat/session/{client_id}/messages/{message_id}/feedback",
        response_model=ChatMessageMutationResponse,
        tags=["chat"],
    )
    async def set_chat_message_feedback(
        client_id: str,
        message_id: str,
        body: MessageFeedbackRequest,
    ) -> ChatMessageMutationResponse:
        chat_session_service: ChatSessionService = app.state.chat_session_service
        return chat_session_service.set_message_feedback(client_id, message_id, body.feedback)

    @app.post(
        "/api/v1/logistics/intent",
        response_model=LogisticsIntent,
        tags=["logistics"],
    )
    async def parse_logistics_intent(
        request: LogisticsIntentRequest,
    ) -> LogisticsIntent:
        logistics_service: LogisticsService = app.state.logistics_service
        try:
            return await logistics_service.parse_logistics_intent(
                request.message,
                history=request.history,
                previous_intent=request.previous_intent,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Logistics intent parsing error: {exc}",
            ) from exc

    @app.post(
        "/api/v1/logistics/quote",
        response_model=LogisticsQuoteResponse,
        tags=["logistics"],
    )
    async def quote_logistics(
        request: LogisticsIntentRequest,
    ) -> LogisticsQuoteResponse:
        logistics_service: LogisticsService = app.state.logistics_service
        try:
            return await logistics_service.process_quote_request(
                request.message,
                history=request.history,
                previous_intent=request.previous_intent,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Logistics quote error: {exc}",
            ) from exc

    @app.get("/api/v1/rates/config", tags=["rates-admin"])
    async def get_rates_config() -> dict:
        service: RatesAdminService = app.state.rates_admin_service
        return service.load_config()

    @app.put("/api/v1/rates/config", response_model=RatesOperationResponse, tags=["rates-admin"])
    async def save_rates_config(body: RatesConfigUpdateRequest) -> RatesOperationResponse:
        service: RatesAdminService = app.state.rates_admin_service
        logistics: LogisticsService = app.state.logistics_service
        try:
            result = service.save_config(body.config)
            logistics.reload_calculator()
            return result
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/rates/tables", response_model=RatesTablesResponse, tags=["rates-admin"])
    async def get_rates_tables() -> RatesTablesResponse:
        service: RatesAdminService = app.state.rates_admin_service
        return service.get_tables()

    @app.put("/api/v1/rates/tables", response_model=RatesOperationResponse, tags=["rates-admin"])
    async def save_rates_tables(body: RatesTablesUpdateRequest) -> RatesOperationResponse:
        service: RatesAdminService = app.state.rates_admin_service
        logistics: LogisticsService = app.state.logistics_service
        try:
            result = service.save_tables(body)
            logistics.reload_calculator()
            return result
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/rates/export/excel", tags=["rates-admin"])
    async def export_rates_excel() -> FileResponse:
        service: RatesAdminService = app.state.rates_admin_service
        try:
            path = service.export_excel_path()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(
            path,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename="shipping_rates.xlsx",
        )

    @app.post("/api/v1/rates/import/excel", response_model=RatesOperationResponse, tags=["rates-admin"])
    async def import_rates_excel(file: UploadFile) -> RatesOperationResponse:
        service: RatesAdminService = app.state.rates_admin_service
        logistics: LogisticsService = app.state.logistics_service
        try:
            result = await service.import_excel(file)
            logistics.reload_calculator()
            return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/v1/rates/convert/excel", response_model=RatesOperationResponse, tags=["rates-admin"])
    async def convert_rates_excel() -> RatesOperationResponse:
        service: RatesAdminService = app.state.rates_admin_service
        logistics: LogisticsService = app.state.logistics_service
        try:
            result = service.convert_existing_excel()
            logistics.reload_calculator()
            return result
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    static_dir = Path(__file__).resolve().parent / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(static_dir / "index.html")

        @app.get("/favicon.ico", include_in_schema=False)
        async def favicon() -> FileResponse:
            return FileResponse(static_dir / "favico.ico", media_type="image/x-icon")

    return app


app = create_app()


if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
    )
