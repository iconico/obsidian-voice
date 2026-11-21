"""Tracing stays off in tests and does not crash setup."""

from src.config.tracing import setup_tracing, tracing_enabled
from src.main import app


def test_tracing_disabled_in_tests():
    assert tracing_enabled() is False


def test_setup_tracing_is_noop_when_disabled():
    setup_tracing(app)


def test_openapi_documents_health_and_process():
    spec = app.openapi()
    paths = spec["paths"]
    assert "/health" in paths
    assert "/process" in paths
    health_schema = spec["components"]["schemas"]["HealthResponse"]
    assert "status" in health_schema["properties"]
    assert "commit" in health_schema["properties"]
