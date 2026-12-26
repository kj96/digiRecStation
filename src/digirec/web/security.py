"""Web security helpers: path-traversal jailing, optional LAN auth, and CSRF verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import time
from urllib.parse import urlparse

from fastapi import HTTPException, Request, status

from digirec.config import AppConfig

SESSION_COOKIE_NAME = "digirec_session"
CSRF_COOKIE_NAME = "digirec_csrf"
_SESSION_TTL_SECS = 7 * 24 * 3600


def resolve_safe_recording_path(
    storage_root: Path | str,
    rel_path: str,
    *,
    allow_root: bool = False,
    must_exist: bool = True,
) -> Path:
    """Resolve rel_path strictly inside storage_root, rejecting traversal and symlink escapes."""
    if "\x00" in rel_path:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid path")

    cleaned = rel_path.lstrip("/")
    if not cleaned:
        if allow_root:
            return Path(os.path.realpath(storage_root))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File path required")

    # Reject explicit traversal segments and hidden dotfiles (.meta.json, etc.)
    parts = Path(cleaned).parts
    if any(part in ("..", ".") or part.startswith(".") for part in parts):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    root_real = Path(os.path.realpath(storage_root))
    candidate_real = Path(os.path.realpath(root_real / cleaned))

    if not candidate_real.is_relative_to(root_real):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Path escapes storage root")

    if candidate_real == root_real and not allow_root:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File path required")

    if must_exist and not candidate_real.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recording not found")

    return candidate_real


def sign_session_token(username: str, secret: str, ttl_hours: int = 168) -> str:
    """Create an HMAC-SHA256 signed session cookie token."""
    ttl_secs = max(1, int(ttl_hours)) * 3600
    payload = json.dumps({"u": username, "exp": int(time.time()) + ttl_secs}, separators=(",", ":")).encode(
        "utf-8"
    )
    b64 = base64.urlsafe_b64encode(payload).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: str | None, secret: str) -> str | None:
    """Validate signed session token and return username if valid."""
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        raw = base64.urlsafe_b64decode(b64.encode("ascii"))
        data = json.loads(raw)
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        user = data.get("u")
        return user if isinstance(user, str) and user else None
    except Exception:
        return None


def _token_matches(provided: str | None, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.strip(), expected)


def extract_bearer_or_api_token(request: Request) -> str | None:
    header_tok = request.headers.get("X-API-Token")
    if header_tok:
        return header_tok
    auth_hdr = request.headers.get("Authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return request.query_params.get("token")


def is_authenticated(request: Request, config: AppConfig) -> bool:
    """Check whether the request satisfies optional LAN auth when enabled."""
    dash = config.dashboard
    if not dash.auth_enabled:
        return True

    # 1. Check API token (when auth_mode allows token)
    if dash.auth_mode in ("token", "both"):
        tok = extract_bearer_or_api_token(request)
        if _token_matches(tok, dash.api_token):
            return True

    # 2. Check signed session cookie (when auth_mode allows password or both)
    if dash.auth_mode in ("password", "both"):
        cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if verify_session_token(cookie, dash.session_secret):
            return True

    # Also permit API token when password mode is selected if explicitly passed as fallback API key
    tok = extract_bearer_or_api_token(request)
    if tok and dash.api_token and _token_matches(tok, dash.api_token):
        return True

    return False


def verify_csrf_if_mutating(request: Request, config: AppConfig) -> None:
    """Enforce CSRF checks on mutating HTTP requests."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return

    # API token header requests are not ambient browser credentials
    if extract_bearer_or_api_token(request) and _token_matches(
        extract_bearer_or_api_token(request), config.dashboard.api_token
    ):
        return

    # Check matching Origin / Referer when browser sends them
    host = request.headers.get("Host", "")
    origin = request.headers.get("Origin")
    if origin:
        parsed = urlparse(origin)
        if host and parsed.netloc and parsed.netloc != host:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-origin request blocked")

    referer = request.headers.get("Referer")
    if not origin and referer:
        parsed_ref = urlparse(referer)
        if host and parsed_ref.netloc and parsed_ref.netloc != host:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-origin referer blocked")

    # If a CSRF cookie was set, require matching X-CSRF-Token header
    csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
    if csrf_cookie:
        csrf_hdr = request.headers.get("X-CSRF-Token")
        if not csrf_hdr or not hmac.compare_digest(csrf_cookie, csrf_hdr):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing or invalid CSRF token")
