"""Central configuration for the Moments Lambda backend.

Everything is tunable through environment variables. In Lambda, AWS
credentials come from the execution role; secrets (JWT_SECRET,
ADMIN_PASSWORD) are SAM NoEcho parameters.

Fail closed in production: when running in Lambda (or APP_ENV /
ENVIRONMENT / FLASK_ENV says prod/production) a missing, short
(<32 chars) or known-dev JWT_SECRET raises at startup instead of
silently signing forgeable admin tokens with a hardcoded fallback.
Local dev/tests keep a dev fallback; set ALLOW_DEV_SECRETS=1 to make
that explicit, or provide a real JWT_SECRET.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

_DEV_SECRETS = {"", "dev-secret-change-me", "change-me", "secret",
                "test-jwt-secret"}


def is_production() -> bool:
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return True
    for var in ("APP_ENV", "ENVIRONMENT", "FLASK_ENV"):
        if (os.environ.get(var) or "").strip().lower() in (
                "prod", "production"):
            return True
    return False


def _jwt_secret() -> str:
    secret = (os.environ.get("JWT_SECRET")
              or os.environ.get("SECRET_KEY") or "").strip()
    if is_production():
        if len(secret) < 32 or secret in _DEV_SECRETS:
            raise RuntimeError(
                "JWT_SECRET must be set to a random value of at least "
                "32 characters in production; refusing to start with "
                "a missing/short/dev secret.")
        return secret
    return secret or "dev-secret-change-me"


def _clamped_int(name, default, lo, hi):
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


def _clamped_float(name, default, lo, hi):
    try:
        value = float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


class Config:
    SECRET_KEY = (os.environ.get("SECRET_KEY") or "").strip() or _jwt_secret()
    JWT_SECRET = _jwt_secret()

    # Frontend on Vercel; backend is API Gateway + Lambda.
    FRONTEND_URL = os.environ.get(
        "FRONTEND_URL", "https://dknott.dknottphotography.in").rstrip("/")
    BACKEND_URL = os.environ.get("BACKEND_URL", "").rstrip("/")

    # Multipart route only (local/dev); direct-to-S3 has its own caps.
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_CONTENT_LENGTH_MB", "100")) * 1024 * 1024

    # S3 (gallery_s3.py reads env directly; mirrored for reference).
    AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
    S3_BUCKET = os.environ.get("S3_BUCKET") or os.environ.get(
        "MOMENTS_S3_BUCKET", "")

    # Guest gallery/event tokens: short-lived (was 24 h) and revocable
    # via pin_version on PIN change. Env can tune within 1-12 h.
    GALLERY_TOKEN_TTL_HOURS = _clamped_int("GALLERY_TOKEN_TTL_HOURS", 6, 1, 12)

    # SnapFind Events (guest selfie search). Threshold 90 = Phase 0
    # PASS value (62 photos / 114 faces / 0 wrong-person matches).
    # Clamped so a stray env value cannot weaken face matching.
    EVENTS_FACE_THRESHOLD = _clamped_float("EVENTS_FACE_THRESHOLD", 90, 80, 99.9)
    # Clamped: a stray env value cannot create an unbounded paid-call
    # cap or near-permanent face-data retention.
    EVENTS_SEARCH_CAP_DEFAULT = _clamped_int(
        "EVENTS_SEARCH_CAP_DEFAULT", 2000, 1, 20000)
    EVENTS_RETENTION_DAYS_DEFAULT = _clamped_int(
        "EVENTS_RETENTION_DAYS_DEFAULT", 60, 1, 365)
    EVENT_TOKEN_TTL_HOURS = _clamped_int(
        "EVENT_TOKEN_TTL_HOURS", GALLERY_TOKEN_TTL_HOURS, 1, 12)

    # Owner admin, seeded once if missing (see app.ensure_admin:
    # marker prevents resurrection after deletion; existing/disabled
    # records are never touched). ADMIN_PASSWORD_EVENTS optionally
    # gives Events a distinct initial password.
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@example.com")
    ADMIN_NAME = os.environ.get("ADMIN_NAME", "Admin")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
    ADMIN_PASSWORD_EVENTS = os.environ.get("ADMIN_PASSWORD_EVENTS", "")
    # Separate PIN-display/pepper key (store.py reads the env directly);
    # empty = legacy JWT-derived key, existing ciphertext still works.
    PIN_ENCRYPTION_KEY = os.environ.get("PIN_ENCRYPTION_KEY", "")
