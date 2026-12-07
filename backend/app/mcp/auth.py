from contextvars import ContextVar
from uuid import UUID

from fastapi import HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import get_settings
from app.database import async_session_maker
from app.schemas.auth import TokenPayload
from app.services.api_key_service import API_KEY_PREFIX, ApiKeyService
from app.utils.auth import decode_token

# MCP tools never see the HTTP request, so the authenticated token reaches them this way.
current_token: ContextVar[TokenPayload | None] = ContextVar("mcp_current_token", default=None)
# Set instead of current_token when the client authenticated with a scoped API key (scope "mcp").
current_api_key_user: ContextVar[UUID | None] = ContextVar("mcp_api_key_user", default=None)

MCP_SCOPE = "mcp"

_NOT_FOUND = b'{"detail":"Not Found"}'
_NOT_AUTHENTICATED = b'{"detail":"Not authenticated"}'


class MCPAuthMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not get_settings().mcp_enabled:
            await _respond(send, 404, _NOT_FOUND)
            return
        token = _bearer_token(scope)
        if token is None:
            await _respond(send, 401, _NOT_AUTHENTICATED, challenge=True)
            return
        if token.startswith(API_KEY_PREFIX):
            # Checked on every request, so a revoked or expired key stops working at once.
            async with async_session_maker() as session:
                user = await ApiKeyService(session).authenticate(token, MCP_SCOPE)
                await session.commit()
            if user is None:
                await _respond(send, 401, _NOT_AUTHENTICATED, challenge=True)
                return
            reset_key = current_api_key_user.set(user.id)
            try:
                await self.app(scope, receive, send)
            finally:
                current_api_key_user.reset(reset_key)
            return
        try:
            payload = decode_token(token)
        except HTTPException:
            await _respond(send, 401, _NOT_AUTHENTICATED, challenge=True)
            return
        reset = current_token.set(payload)
        try:
            await self.app(scope, receive, send)
        finally:
            current_token.reset(reset)


def _bearer_token(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == b"authorization":
            scheme, _, param = value.decode("latin-1").partition(" ")
            if scheme.lower() == "bearer" and param.strip():
                return param.strip()
            return None
    return None


async def _respond(send: Send, status: int, body: bytes, challenge: bool = False) -> None:
    headers = [(b"content-type", b"application/json")]
    if challenge:
        # RFC 9728: where an OAuth client finds out how to sign in (served by the frontend).
        metadata = f"{get_settings().app_url}/.well-known/oauth-protected-resource/api/v1/mcp"
        headers.append((b"www-authenticate", f'Bearer resource_metadata="{metadata}"'.encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
