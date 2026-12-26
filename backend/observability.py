"""Structured, privacy-safe operational logging for Dknott.

Logs are single-line JSON so CloudWatch Logs metric filters can count
backend/client errors without a paid third-party error service.  This
module deliberately has no Flask/AWS imports: the derivative Lambda can
use it without importing the API app or its secrets.

Never pass PINs, passwords, tokens, presigned URLs, email addresses or
photo filenames here.  ``sanitize_text`` is a second line of defence,
not permission to log secrets.
"""
import json
import re
from datetime import datetime, timezone

_MAX_TEXT = 1000
_SECRET_PATTERNS = (
    # JWTs and bearer credentials.
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
     "[redacted-token]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"),
     "Bearer [redacted]"),
    # Presigned URL query strings / common secret-bearing parameters.
    (re.compile(
        r"(?i)([?&](?:x-amz-signature|x-amz-credential|x-amz-security-token|"
        r"signature|token|password|pin|passcode|secret)=)[^&\s\"']+"),
     r"\1[redacted]"),
    # Email addresses are personal data and are not needed to debug.
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
     "[redacted-email]"),
)


def sanitize_text(value, limit=_MAX_TEXT):
    """Return bounded text with common credential/PII patterns removed."""
    text = "" if value is None else str(value)
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    text = text.replace("\x00", "")
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


def _clean(value):
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k)[:80]: _clean(v) for k, v in list(value.items())[:30]}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in list(value)[:30]]
    return sanitize_text(value)


def log_event(level, event, **fields):
    """Emit one JSON log line and return it (useful in tests).

    CloudWatch metric filters in template.yaml match ``level=error``
    for backend errors and ``event=client_error`` separately.
    """
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "level": str(level or "info").lower(),
        "event": str(event or "event")[:100],
        "service": "dknott-backend",
    }
    for key, value in fields.items():
        if value is not None:
            record[str(key)[:80]] = _clean(value)
    line = json.dumps(record, separators=(",", ":"), default=str)
    print(line, flush=True)
    return record


def log_exception(event, exc, **fields):
    """Log an exception without a traceback containing local values."""
    return log_event(
        "error", event,
        error_type=type(exc).__name__,
        error=sanitize_text(exc, 500),
        **fields,
    )
