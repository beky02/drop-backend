"""Sentry + OpenTelemetry bootstrap. Both are no-ops unless their env vars are set."""

from __future__ import annotations

from typing import Any

from app.shared.config import Settings
from app.shared.redaction import REDACTED, scrub

# Auth headers plus the client-IP headers a load balancer adds (the SDK's own list misses some of these).
_REDACTED_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "idempotency-key",
        "signup-token",  # B16c: a credential on /handles/* (security review N2)
        "x-forwarded-for",
        "x-real-ip",
        "forwarded",
        "cf-connecting-ip",
        "true-client-ip",
    }
)
# Server / worker loggers whose INFO lines carry client IPs, WS tickets and job arguments.
_NOISY_LOGGERS = ("uvicorn", "arq")


def _drop_frame_vars(node: Any) -> None:
    """Remove captured local variables from every stack frame (exceptions and threads)."""
    if isinstance(node, dict):
        frames = node.get("frames")
        if isinstance(frames, list):
            for frame in frames:
                if isinstance(frame, dict):
                    frame.pop("vars", None)
        for child in node.values():
            _drop_frame_vars(child)
    elif isinstance(node, list):
        for child in node:
            _drop_frame_vars(child)


def scrub_sentry_event(event: Any, _hint: Any) -> Any:
    """Sentry `before_send`: no phone numbers, tokens, request bodies or frame locals leave the process.

    Rule 11. `init_sentry` also turns local-variable and request-body capture off; this hook is the
    backstop, and runs the same redaction rules as the logs (`app.shared.redaction`).
    """
    if not isinstance(event, dict):
        return event
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            for h in list(headers):
                if h.lower() in _REDACTED_HEADERS:
                    headers[h] = REDACTED
    _drop_frame_vars(event)
    _drop_exception_messages(event)
    return scrub(event)


def _drop_exception_messages(event: dict[str, Any]) -> None:
    """Exception messages can hold row data or inputs (names, DOBs) the phone redaction can't spot: keep
    the type and the stack, drop the text (rule 11)."""
    exception = event.get("exception")
    values = exception.get("values") if isinstance(exception, dict) else None
    if isinstance(values, list):
        for value in values:
            if isinstance(value, dict) and "value" in value:
                value["value"] = REDACTED


def scrub_sentry_breadcrumb(crumb: Any, _hint: Any) -> Any:
    """Sentry `before_breadcrumb`: drop uvicorn/arq log lines, scrub the rest."""
    if not isinstance(crumb, dict):
        return crumb
    category = crumb.get("category")
    if isinstance(category, str) and category.split(".")[0] in _NOISY_LOGGERS:
        return None
    return scrub(crumb)


def scrub_sentry_record(record: Any, _hint: Any) -> Any:
    """`before_send_log` / `before_send_metric`: these channels skip `before_send` (off today)."""
    return scrub(record)


def init_sentry(settings: Settings, component: str) -> None:
    if not settings.sentry_dsn:
        return
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.drop_env,
        server_name=component,
        # send_default_pii is left unset: unset means off (sentry-sdk 2.75 deprecates passing it), and the
        # SDK then keeps its default EventScrubber on as well. Moving to the new `data_collection` option
        # would switch that EventScrubber off, leaving these hooks as the only scrubbers.
        include_local_variables=False,  # frame locals hold msisdns, tokens, payloads
        max_request_body_size="never",
        before_send=scrub_sentry_event,
        before_send_transaction=scrub_sentry_event,
        before_breadcrumb=scrub_sentry_breadcrumb,
        before_send_log=scrub_sentry_record,
        before_send_metric=scrub_sentry_record,
        # No traces_sample_rate: even 0.0 turns Sentry tracing on and lets a client's `sentry-trace: …-1`
        # header force transactions through. Traces go through OpenTelemetry.
    )


_EXCEPTION_KEPT = frozenset({"exception.type", "exception.escaped"})


def scrub_span(span: Any) -> Any:
    """B09d (S2-11): an exception's type, never its text. Instrumentations put `str(exc)` into span events
    (`exception.message`, `exception.stacktrace`) and into an error status's description, and a driver's
    message carries row data ("Key (telebirr_trade_no)=(…)"). The span is copied, never changed in place."""
    from opentelemetry.sdk.trace import Event, ReadableSpan
    from opentelemetry.trace import Status

    events = tuple(
        Event(
            event.name,
            {k: v for k, v in (event.attributes or {}).items() if k in _EXCEPTION_KEPT},
            event.timestamp,
        )
        if event.name == "exception"
        else event
        for event in span.events
    )
    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=span.attributes,
        events=events,
        links=span.links,
        kind=span.kind,
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


def scrubbing_exporter(inner: Any) -> Any:
    """Wraps an exporter so that what it sends is `scrub_span`ped."""
    from opentelemetry.sdk.trace.export import SpanExporter

    class ScrubbingSpanExporter(SpanExporter):
        def export(self, spans: Any) -> Any:
            return inner.export([scrub_span(span) for span in spans])

        def shutdown(self) -> None:
            inner.shutdown()

        def force_flush(self, timeout_millis: int = 30_000) -> bool:
            return bool(inner.force_flush(timeout_millis))

    return ScrubbingSpanExporter()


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
    exporter = OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)
    provider.add_span_processor(BatchSpanProcessor(scrubbing_exporter(exporter)))  # B09d: no error text
    trace.set_tracer_provider(provider)
    AsyncPGInstrumentor().instrument()  # type: ignore[no-untyped-call]  # untyped upstream
    if fastapi_app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(fastapi_app, excluded_urls="healthz")
