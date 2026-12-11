import logging
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.database import DbSession
from app.models.user import User
from app.schemas.auth import AuthSession, TokenPayload
from app.services.api_key_service import API_KEY_PREFIX, ApiKeyService
from app.services.user_service import FORWARD_AUTH, UserService
from app.utils.acting import set_acted_by
from app.utils.errors import CodedHTTPException
from app.utils.forward_auth import (
    FORWARD_AUTH_SECRET_HEADER,
    forward_auth_secret_matches,
    proxy_header,
    single_header,
)

settings = get_settings()
logger = logging.getLogger(__name__)

# Family members can switch to each other in the app: the browser sends this cookie with the
# member's id, and every route then sees that member as the current user. Only a signed-in
# session can switch (never an API key), only within one family, and never for account,
# API key or family membership changes. A child (life stage) cannot switch to anyone; an adult may
# switch to a child.
ACT_AS_COOKIE = "wardrowbe_act_as"

bearer_scheme = HTTPBearer(auto_error=False)
BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}


def decode_token(token: str) -> TokenPayload:
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=["HS256"],
            options={"verify_exp": True},
        )
        return TokenPayload(**payload)
    except jwt.PyJWTError:
        raise CodedHTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "AUTH_TOKEN_INVALID",
            "Invalid or expired token",
            headers=BEARER_CHALLENGE,
        ) from None
    except Exception:
        raise CodedHTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "AUTH_TOKEN_INVALID",
            "Invalid or expired token",
            headers=BEARER_CHALLENGE,
        ) from None


def _required_api_key_scope(request: Request) -> str | None:
    path = request.url.path
    if request.method == "GET":
        if path == "/api/v1/items" or path.startswith("/api/v1/items/"):
            return "items:read"
        if path.startswith("/api/v1/images/"):
            return "images:read"
        return None
    if not path.startswith("/api/v1/items/"):
        return None
    parts = path.removeprefix("/api/v1/items/").split("/")
    try:
        UUID(parts[0])
    except ValueError:
        return None
    if request.method == "PATCH" and len(parts) == 1:
        return "items:write"
    # Logging a wear or a wash, e.g. from a home-automation button.
    if request.method == "POST" and len(parts) == 2 and parts[1] in ("wear", "wash"):
        return "items:wear"
    return None


# A scoped API key (wrb_...) only authenticates the routes its scopes cover; anywhere else it
# is treated as no credential. ApiKeyService refuses revoked and expired keys and inactive users.
async def _api_key_user(request: Request, token: str, db: DbSession) -> User | None:
    required_scope = _required_api_key_scope(request)
    if required_scope is None:
        return None
    authenticated = await ApiKeyService(db).authenticate_with_key(token, required_scope)
    if authenticated is None:
        return None
    user, api_key = authenticated
    request.state.api_key_scopes = frozenset(api_key.scopes)
    return user


def can_include_signed_image_urls(request: Request) -> bool:
    api_key_scopes = getattr(request.state, "api_key_scopes", None)
    return api_key_scopes is None or "images:read" in api_key_scopes


def require_api_key_scope(required_scope: str):
    async def dependency(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
        db: DbSession,
    ) -> User:
        if not credentials or not credentials.credentials.startswith(API_KEY_PREFIX):
            raise CodedHTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "API_KEY_REQUIRED",
                "Scoped API key required",
                headers=BEARER_CHALLENGE,
            )
        user = await ApiKeyService(db).authenticate(credentials.credentials, required_scope)
        if not user:
            raise CodedHTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "API_KEY_INVALID",
                "Invalid API key or missing scope",
                params={"scope": required_scope},
                headers=BEARER_CHALLENGE,
            )
        return user

    return dependency


async def get_current_user_optional(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: DbSession,
) -> User | None:
    if not credentials:
        return None
    if credentials.credentials.startswith(API_KEY_PREFIX):
        return await _api_key_user(request, credentials.credentials, db)
    request.state.api_key_scopes = None

    try:
        token_data = decode_token(credentials.credentials)
        user_service = UserService(db)
        user = await user_service.get_by_token(token_data)
    except HTTPException:
        return None
    # A deactivated account or a switched proxy user is treated as anonymous, as
    # get_current_user refuses both.
    if user is None or not user.is_active:
        return None
    if await _proxy_user_switched(request, user, user_service):
        return None
    return user


# The browser reaches /api/v1 straight through nginx or the ingress, past the frontend middleware
# that ends a session when the proxy user changes, so a request the proxy vouched for is checked here.
async def _proxy_user_switched(request: Request, user: User, user_service: UserService) -> bool:
    presented_secret = single_header(request.headers, FORWARD_AUTH_SECRET_HEADER)
    if not forward_auth_secret_matches(presented_secret, settings.forward_auth_secret):
        return False
    remote_user = proxy_header(request.headers, "Remote-User")
    return bool(remote_user) and not await user_service.holds_identity(
        user.id, FORWARD_AUTH, remote_user
    )


async def get_current_user(
    request: Request,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: DbSession,
) -> User:
    user_service = UserService(db)
    user = None

    if credentials and credentials.credentials.startswith(API_KEY_PREFIX):
        user = await _api_key_user(request, credentials.credentials, db)
    elif credentials:
        request.state.api_key_scopes = None
        token_data = decode_token(credentials.credentials)
        user = await user_service.get_by_token(token_data)

    if not user:
        raise CodedHTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "NOT_AUTHENTICATED",
            "Not authenticated",
            headers=BEARER_CHALLENGE,
        )

    if await _proxy_user_switched(request, user, user_service):
        raise CodedHTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "PROXY_USER_CHANGED",
            "The signed-in user changed at the proxy. Sign in again.",
            headers=BEARER_CHALLENGE,
        )

    if not user.is_active:
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN, "ACCOUNT_INACTIVE", "User account is inactive"
        )

    if getattr(request.state, "api_key_scopes", None) is None:
        user = await _acting_as(request, response, user, db)
    set_acted_by(db, getattr(request.state, "acting_user_id", None))
    return user


def _drop_act_as(response: Response, user: User) -> User:
    # A switch that no longer holds (member left, account gone, bad value) falls back to the
    # signed-in user and clears the cookie, so the app keeps working instead of refusing everything.
    response.delete_cookie(ACT_AS_COOKIE, path="/", samesite="strict")
    return user


def _blocked_while_acting(request: Request) -> bool:
    path = request.url.path
    # Try-on photos are of the person's body: only they see them, even while someone acts as them.
    if path.startswith(("/api/v1/auth/api-keys", "/api/v1/try-on", "/api/v1/users/me/try-on")):
        return True
    return request.method != "GET" and path.startswith(("/api/v1/auth", "/api/v1/families"))


async def _acting_as(request: Request, response: Response, user: User, db: DbSession) -> User:
    raw = request.cookies.get(ACT_AS_COOKIE)
    if not raw:
        return user
    try:
        member_id = UUID(raw)
    except ValueError:
        return _drop_act_as(response, user)
    if member_id == user.id:
        return user
    if user.life_stage == "child":
        # Refused, and the cookie cleared with the refusal so the next request is the child's own.
        cleared = Response()
        cleared.delete_cookie(ACT_AS_COOKIE, path="/", samesite="strict")
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "ACT_AS_CHILD",
            "A child's account cannot switch to someone else",
            headers={"set-cookie": cleared.headers["set-cookie"]},
        )
    # Loaded like the signed-in user, so code that reads preferences works when acting as someone.
    member = await db.scalar(
        select(User)
        .where(User.id == member_id)
        .options(selectinload(User.preferences))
        .execution_options(populate_existing=True)
    )
    if (
        member is None
        or not member.is_active
        or user.family_id is None
        or member.family_id != user.family_id
    ):
        return _drop_act_as(response, user)
    if _blocked_while_acting(request):
        raise CodedHTTPException(
            status.HTTP_403_FORBIDDEN,
            "ACT_AS_BLOCKED",
            "Switch back to yourself to change this",
        )
    request.state.acting_user_id = user.id
    if request.method != "GET":
        logger.info(
            "User %s acting as %s: %s %s", user.id, member.id, request.method, request.url.path
        )
    return member


def real_user_id(request: Request, user: User) -> UUID:
    """The person actually signed in: the family member who switched to `user`, or `user`."""
    return getattr(request.state, "acting_user_id", None) or user.id


async def get_current_session(
    user: Annotated[User, Depends(get_current_user)],
) -> AuthSession:
    return AuthSession(
        user_id=user.id,
        external_id=user.external_id,
        email=user.email,
        display_name=user.display_name,
        family_id=user.family_id,
        role=user.role,
    )


CurrentUser = Annotated[User, Depends(get_current_user)]
CurrentUserOptional = Annotated[User | None, Depends(get_current_user_optional)]
CurrentSession = Annotated[AuthSession, Depends(get_current_session)]
WriteUser = CurrentUser
