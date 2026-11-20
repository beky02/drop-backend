"""Sentry + OpenTelemetry bootstrap. Both are no-ops unless their env vars are set."""

from __future__ import annotations

from typing import Any

from app.shared.config import Settings


def _scrub_sentry_event(event: Any, _hint: Any) -> Any:
    # Rule 11: no tokens / phone numbers in error reports. Drop request bodies and auth headers.
    request = event.get("request") if isinstance(event, dict) else None
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            for h in list(headers):
                if h.lower() in {"authorization", "cookie", "idempotency-key"}:
                    headers[h] = "[REDACTED]"
    return event


def init_sentry(settings: Settings, component: str) -> None:
    if not settings.sentry_dsn:
        return
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.drop_env,
        server_name=component,
        send_default_pii=False,
        before_send=_scrub_sentry_event,
        traces_sample_rate=0.0,  # traces go through OpenTelemetry
    )


def init_tracing(settings: Settings, component: str, fastapi_app: Any | None = None) -> None:
    if not settings.otel_exporter_otlp_endpoint:
        return
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": f"{settings.otel_service_name}-{component}",
                "deployment.environment": settings.drop_env,
            }
        )
    )
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint))
    )
    trace.set_tracer_provider(provider)
    AsyncPGInstrumentor().instrument()  # type: ignore[no-untyped-call]  # untyped upstream
    if fastapi_app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(fastapi_app, excluded_urls="healthz")
