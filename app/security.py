"""API-key check for server-to-server calls from the portal."""
import hmac

from fastapi import Header, HTTPException

from . import settings


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    if settings.API_KEY and not hmac.compare_digest((x_api_key or "").encode(), settings.API_KEY.encode()):
        raise HTTPException(status_code=401, detail="Missing or invalid API key (header X-API-Key).")
