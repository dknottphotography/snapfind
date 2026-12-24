"""API Lambda entry point (API Gateway HTTP API -> Flask app).

The derivative/expiry function lives in derivative_handler.py and
must never import this module (it has no JWT_SECRET by design).
derivative_handler is re-exported here only for local tooling that
historically imported it from lambda_handler.
"""
import serverless_wsgi

from app import app, ensure_admin
from derivative_handler import derivative_handler  # noqa: F401

ensure_admin()


def handler(event, context):
    return serverless_wsgi.handle_request(app, event, context)
