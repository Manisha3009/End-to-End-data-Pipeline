"""API key check for every endpoint that changes something or returns rejected rows."""

import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader

from config.settings import Settings, get_settings

_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="Value of the API_KEY environment variable")


def require_api_key(
    supplied: Annotated[str | None, Security(_header)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    if settings.api_key is None:
        if settings.app_env != "production":
            return  # convenient on your own machine
        # Forgetting the key in production must lock the door, not open it.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "API_KEY is not configured on the server")
    expected = settings.api_key.get_secret_value()
    # compare_digest takes the same time whether the first or the last character is wrong.
    if supplied is None or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid API key")


ApiKeyRequired = Depends(require_api_key)
