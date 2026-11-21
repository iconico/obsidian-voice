"""OpenTelemetry setup. Cloud Trace on Cloud Run; no-op in tests and default local."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = logging.getLogger(__name__)


def tracing_enabled() -> bool:
    """When we should export or console-print spans."""
    if os.environ.get("OTEL_SDK_DISABLED", "").lower() in {"1", "true", "yes"}:
        return False
    if os.environ.get("K_SERVICE"):
        return True
    return os.environ.get("OTEL_CONSOLE", "").lower() in {"1", "true", "yes"}


def setup_tracing(app: FastAPI) -> None:
    """Instrument FastAPI. Skips /health. Safe if OpenTelemetry extras are missing."""
    if not tracing_enabled():
        return
    try:
        from opentelemetry import trace  # pyright: ignore[reportMissingImports]
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # pyright: ignore[reportMissingImports]
        from opentelemetry.sdk.resources import Resource  # pyright: ignore[reportMissingImports]
        from opentelemetry.sdk.trace import TracerProvider  # pyright: ignore[reportMissingImports]
        from opentelemetry.sdk.trace.export import BatchSpanProcessor  # pyright: ignore[reportMissingImports]
    except ImportError:
        logger.warning("OpenTelemetry not installed; tracing disabled")
        return

    service_name = os.environ.get("K_SERVICE", "obsidian-ingest-pipeline")
    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name}),
    )

    if os.environ.get("K_SERVICE"):
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter  # pyright: ignore[reportMissingImports]  # noqa: I001

            provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter()))
        except Exception:
            logger.exception("Cloud Trace exporter failed; tracing disabled")
            return
    else:
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter  # pyright: ignore[reportMissingImports]

        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))

    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health")
    logger.info("OpenTelemetry tracing enabled (service=%s)", service_name)
