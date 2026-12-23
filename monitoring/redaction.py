"""Keep secrets out of logs and personal data out of the quarantine table."""

import re
from typing import Any

_SECRET_PATTERNS = [
    # user:password@host inside any URL
    (re.compile(r"(\w[\w+.-]*://[^:/\s@]*):[^@\s]+@"), r"\1:***@"),
    # Authorization: Bearer abc / X-API-Key: abc / password=abc / token: abc
    (
        re.compile(
            r"(?i)\b(bearer|x-api-key|api[_-]?key|password|passwd|secret|token)\b(['\"]?\s*[=:]\s*|\s+)(['\"]?)[^\s'\",;]+"
        ),
        r"\1\2\3***",
    ),
]


def redact_secrets(text: object) -> str:
    result = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def mask_email(value: str) -> str:
    name, _, domain = value.partition("@")
    return f"{name[:1]}***@{domain}" if domain else "***"


def mask_phone(value: str) -> str:
    return f"***{value[-3:]}" if len(value) > 3 else "***"


def mask_personal_data(record: dict[str, Any]) -> dict[str, Any]:
    """Mask contact details while keeping enough to recognise the row."""
    masked = dict(record)
    if masked.get("email"):
        masked["email"] = mask_email(str(masked["email"]))
    if masked.get("phone"):
        masked["phone"] = mask_phone(str(masked["phone"]))
    if masked.get("last_name"):
        masked["last_name"] = f"{str(masked['last_name']).strip()[:1]}."
    return masked
