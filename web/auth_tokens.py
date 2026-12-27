"""
Stateless HMAC-SHA256 Bearer Token Authentication & RBAC Dependencies.

Uses only the Python standard library (`hmac`, `hashlib`, `base64`, `json`,
`secrets`, `time`) and re-validates every token against the live `users` table
so deactivated accounts or role changes take effect immediately.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Optional
from fastapi import Depends, Header, HTTPException, status
import auth

DEFAULT_TOKEN_TTL_SECONDS = 12 * 60 * 60  # 12 hours
_SECRET_KEY = os.environ.get('WMS_SECRET_KEY') or secrets.token_urlsafe(32)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _b64url_decode(encoded: str) -> bytes:
    padding = '=' * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def _sign(payload_b64: str) -> str:
    digest = hmac.new(
        _SECRET_KEY.encode('utf-8'),
        payload_b64.encode('ascii'),
        hashlib.sha256,
    ).digest()
    return _b64url_encode(digest)


def create_access_token(user: dict, ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS) -> str:
    """Create a signed bearer token containing `sub`, `uid`, `role`, and `exp`."""
    now = int(time.time())
    payload = {
        'sub': user['username'],
        'uid': int(user['user_id']),
        'role': str(user['role']).upper(),
        'iat': now,
        'exp': now + int(ttl_seconds),
    }
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(',', ':')).encode('utf-8'))
    sig_b64 = _sign(payload_b64)
    return f"{payload_b64}.{sig_b64}"


def verify_access_token(token: str) -> Optional[dict]:
    """Verify token signature/expiry and return the fresh sanitized active user dict."""
    if not token or '.' not in token:
        return None
    parts = token.split('.', 1)
    if len(parts) != 2:
        return None
    payload_b64, provided_sig = parts
    expected_sig = _sign(payload_b64)
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return None

    exp = payload.get('exp')
    if not isinstance(exp, int) or exp < int(time.time()):
        return None

    username = payload.get('sub')
    if not username:
        return None

    # Re-fetch active user from SQLite so role changes or deactivations apply immediately
    active_users = auth.list_users(include_inactive=False)
    for u in active_users:
        if u['username'].lower() == str(username).lower():
            return u
    return None


def get_authenticated_user(authorization: Optional[str] = Header(default=None)) -> dict:
    """FastAPI dependency extracting and validating a `Bearer <token>` header."""
    if not authorization or not authorization.lower().startswith('bearer '):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Authentication required.',
            headers={'WWW-Authenticate': 'Bearer'},
        )
    token = authorization.split(' ', 1)[1].strip()
    user = verify_access_token(token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Invalid, expired, or inactive user token.',
            headers={'WWW-Authenticate': 'Bearer'},
        )
    return user


def require_permissions(*perms: str, mode: str = 'any'):
    """Return a FastAPI dependency enforcing RBAC permissions (`ADMIN` always passes)."""
    def _checker(user: dict = Depends(get_authenticated_user)) -> dict:
        if mode == 'all':
            allowed = all(auth.has_permission(p, user) for p in perms)
        else:
            allowed = any(auth.has_permission(p, user) for p in perms)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied for role '{user['role']}'.",
            )
        return user

    return _checker
