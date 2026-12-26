from functools import lru_cache
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings


@lru_cache
def signing_keys(issuer: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json", timeout=5)


def authenticate(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(
        HTTPBearer(auto_error=False)
    ),
) -> None:
    denied = HTTPException(
        401, "Please sign in again.", headers={"WWW-Authenticate": "Bearer"}
    )
    if not credentials:
        raise denied
    token = credentials.credentials
    issuer = settings.supabase_url.rstrip("/") + "/auth/v1"
    try:
        if jwt.get_unverified_header(token).get("alg") != "ES256":
            raise denied
        key = signing_keys(issuer).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["ES256"],
            issuer=issuer,
            audience="authenticated",
            options={"require": ["exp", "sub"]},
        )
        request.state.session_id = str(UUID(claims["sub"]))
    except (jwt.PyJWTError, ValueError, TypeError) as error:
        raise denied from error
