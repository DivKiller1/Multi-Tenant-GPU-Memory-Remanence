"""
main.py — Entry point kept for `uvicorn gateway.main:app` (Dockerfile.gateway).

The old /evaluate endpoint took identity and privilege from the request body and shared one
session between all callers, so it was removed. The service now lives in gateway/service.py.
"""
from gateway.service import app  # noqa: F401
