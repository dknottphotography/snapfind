"""Central configuration for the Moments Lambda backend.

Everything is tunable through environment variables. In Lambda, AWS
credentials come from the execution role; secrets (JWT_SECRET,
ADMIN_PASSWORD) are SAM NoEcho parameters.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
    JWT_SECRET = os.environ.get("JWT_SECRET", SECRET_KEY)

    # Frontend on Vercel; backend is API Gateway + Lambda.
    FRONTEND_URL = os.environ.get(
        "FRONTEND_URL", "https://dknottai.dknottphotography.in").rstrip("/")
    BACKEND_URL = os.environ.get("BACKEND_URL", "").rstrip("/")

    # Multipart route only (local/dev); direct-to-S3 has its own cap.
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_CONTENT_LENGTH_MB", "100")) * 1024 * 1024

    # S3 (gallery_s3.py reads env directly; mirrored for reference).
    AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
    S3_BUCKET = os.environ.get("S3_BUCKET") or os.environ.get(
        "MOMENTS_S3_BUCKET", "")

    GALLERY_TOKEN_TTL_HOURS = int(os.environ.get("GALLERY_TOKEN_TTL_HOURS", "24"))

    # SnapFind Events (guest selfie search). Threshold 90 = Phase 0
    # PASS value (62 photos / 114 faces / 0 wrong-person matches).
    EVENTS_FACE_THRESHOLD = float(os.environ.get("EVENTS_FACE_THRESHOLD", "90"))
    EVENTS_SEARCH_CAP_DEFAULT = int(
        os.environ.get("EVENTS_SEARCH_CAP_DEFAULT", "2000"))
    EVENTS_RETENTION_DAYS_DEFAULT = int(
        os.environ.get("EVENTS_RETENTION_DAYS_DEFAULT", "60"))
    EVENT_TOKEN_TTL_HOURS = int(os.environ.get(
        "EVENT_TOKEN_TTL_HOURS", str(GALLERY_TOKEN_TTL_HOURS)))

    # Owner admin, auto-created if missing (check-by-email). Seeded as
    # separate Moments and Events admin records from these same values.
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@example.com")
    ADMIN_NAME = os.environ.get("ADMIN_NAME", "Admin")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
