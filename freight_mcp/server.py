"""FreightAssistant MCP Server — 实时查表与政策检索。

Transports:
  stdio              Local Cursor / Claude Desktop (default)
  streamable-http    Online HTTP endpoint at /mcp (production)
  sse                Legacy SSE transport
"""

from __future__ import annotations

import argparse
import os
from typing import Literal

from mcp.server import MCPServer
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from services.policy_service import PolicyService
from services.rate_query_service import list_cargo_codes as list_cargo_codes_impl
from services.rate_query_service import query_rate as query_rate_impl

Transport = Literal["stdio", "sse", "streamable-http"]

mcp = MCPServer(
    "FreightAssistant",
    instructions="印度专线价目表查价与政策检索；价格由确定性引擎计算，不经 LLM 猜价。",
)
_policy_service = PolicyService()


@mcp.tool()
def query_rate(
    cargo_code: str,
    weight_kg: float,
    transport: str = "air",
) -> dict:
    """按货类代码与重量查询价目表（确定性计费）。"""
    return query_rate_impl(cargo_code, weight_kg, transport=transport)


@mcp.tool()
def search_policies(query: str, limit: int = 5) -> list[dict]:
    """检索运输/合规政策文档。"""
    results = _policy_service.search(query, limit=limit)
    return [item.model_dump() for item in results]


@mcp.tool()
def list_cargo_codes(country: str = "印度") -> list[dict]:
    """列出指定国家的全部货类代码及描述。"""
    return list_cargo_codes_impl(country=country)


@mcp.custom_route("/health", methods=["GET"])
async def health(_request: Request) -> Response:
    return JSONResponse({"status": "ok", "service": "freight-mcp"})


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value is not None and value != "" else default


def _auth_token() -> str | None:
    token = os.getenv("MCP_AUTH_TOKEN", "").strip()
    return token or None


def _wrap_with_bearer_auth(app: object) -> object:
    """Require Authorization: Bearer <MCP_AUTH_TOKEN> except /health."""
    token = _auth_token()
    if not token:
        return app

    from starlette.applications import Starlette
    from starlette.middleware.base import BaseHTTPMiddleware

    class BearerAuthMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
            if request.url.path in {"/health", "/health/"}:
                return await call_next(request)
            auth = request.headers.get("Authorization", "")
            if auth != f"Bearer {token}":
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            return await call_next(request)

    assert isinstance(app, Starlette)
    app.add_middleware(BearerAuthMiddleware)
    return app


def run_http(transport: Literal["sse", "streamable-http"]) -> None:
    host = _env("MCP_HOST", "0.0.0.0")
    port = int(_env("MCP_PORT", "8001"))

    if transport == "sse":
        mcp.run(transport="sse", host=host, port=port)
        return

    # Prefer uvicorn with middleware so Bearer auth keeps Starlette lifespan intact.
    import uvicorn

    app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        host=host,
        stateless_http=True,
    )
    app = _wrap_with_bearer_auth(app)
    uvicorn.run(app, host=host, port=port, log_level="info")


def main() -> None:
    parser = argparse.ArgumentParser(description="FreightAssistant MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default=_env("MCP_TRANSPORT", "stdio"),
        help="stdio=本地；streamable-http=线上 /mcp",
    )
    args = parser.parse_args()
    transport: Transport = args.transport  # type: ignore[assignment]

    if transport == "stdio":
        mcp.run(transport="stdio")
        return

    run_http(transport)


if __name__ == "__main__":
    main()
