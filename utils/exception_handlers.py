import asyncio

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from openai import APIConnectionError, APIStatusError, APITimeoutError, RateLimitError

from schemas.logistics import QuoteApiResponse

QUOTE_PATHS = {"/api/v1/quote", "/api/v1/quote/stream"}


def _quote_error_response(message: str, status_code: int) -> JSONResponse:
    body = QuoteApiResponse(
        success=False,
        intent=None,
        quote=None,
        message=message,
    )
    return JSONResponse(status_code=status_code, content=body.model_dump())


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(APITimeoutError)
    async def openai_timeout_handler(
        request: Request,
        exc: APITimeoutError,
    ) -> JSONResponse:
        if request.url.path in QUOTE_PATHS:
            return _quote_error_response(
                "AI 服务响应超时，请稍后重试。",
                status_code=504,
            )
        return JSONResponse(
            status_code=504,
            content={"detail": "AI 服务响应超时，请稍后重试。"},
        )

    @app.exception_handler(asyncio.TimeoutError)
    async def asyncio_timeout_handler(
        request: Request,
        exc: asyncio.TimeoutError,
    ) -> JSONResponse:
        if request.url.path in QUOTE_PATHS:
            return _quote_error_response(
                "AI 服务响应超时，请稍后重试。",
                status_code=504,
            )
        return JSONResponse(
            status_code=504,
            content={"detail": "AI 服务响应超时，请稍后重试。"},
        )

    @app.exception_handler(APIConnectionError)
    async def openai_connection_handler(
        request: Request,
        exc: APIConnectionError,
    ) -> JSONResponse:
        if request.url.path in QUOTE_PATHS:
            return _quote_error_response(
                "无法连接 AI 服务，请检查网络或稍后重试。",
                status_code=503,
            )
        return JSONResponse(
            status_code=503,
            content={"detail": "无法连接 AI 服务，请检查网络或稍后重试。"},
        )

    @app.exception_handler(RateLimitError)
    async def openai_rate_limit_handler(
        request: Request,
        exc: RateLimitError,
    ) -> JSONResponse:
        if request.url.path in QUOTE_PATHS:
            return _quote_error_response(
                "AI 服务请求过于频繁，请稍后再试。",
                status_code=429,
            )
        return JSONResponse(
            status_code=429,
            content={"detail": "AI 服务请求过于频繁，请稍后再试。"},
        )

    @app.exception_handler(APIStatusError)
    async def openai_status_handler(
        request: Request,
        exc: APIStatusError,
    ) -> JSONResponse:
        if request.url.path in QUOTE_PATHS:
            return _quote_error_response(
                "AI 服务暂时不可用，请稍后重试。",
                status_code=502,
            )
        return JSONResponse(
            status_code=502,
            content={"detail": "AI 服务暂时不可用，请稍后重试。"},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        if request.url.path in QUOTE_PATHS:
            return _quote_error_response(
                "请求参数无效，请提供非空的对话文本。",
                status_code=422,
            )
        return JSONResponse(status_code=422, content={"detail": exc.errors()})

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        if request.url.path in QUOTE_PATHS:
            return _quote_error_response(
                "系统处理您的请求时遇到问题，请稍后重试。",
                status_code=500,
            )
        return JSONResponse(
            status_code=500,
            content={"detail": "服务器内部错误，请稍后重试。"},
        )
