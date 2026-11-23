"""B09d (S2-11): exported spans carry an exception's type, never its text (driver errors hold row data)."""

from __future__ import annotations

from typing import Any

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status, StatusCode

from app.shared import observability
from app.shared.config import Settings

MARKER = "TRADE-51c0de"
XFAIL = pytest.mark.xfail(strict=True, reason="B09d: fixed by the next commits")


def _driver_error() -> Exception:
    try:
        try:
            raise ValueError(f"Key (telebirr_trade_no)=({MARKER}) already exists.")
        except ValueError as cause:
            raise RuntimeError(f"duplicate key value\nDETAIL:  Key (telebirr_trade_no)=({MARKER})") from cause
    except RuntimeError as exc:
        return exc


@XFAIL
def test_exported_spans_carry_no_exception_text(monkeypatch: pytest.MonkeyPatch) -> None:
    memory = InMemorySpanExporter()
    providers: list[Any] = []
    monkeypatch.setattr(
        "opentelemetry.exporter.otlp.proto.grpc.trace_exporter.OTLPSpanExporter", lambda **_: memory
    )
    monkeypatch.setattr(trace, "set_tracer_provider", providers.append)
    monkeypatch.setattr(
        "opentelemetry.instrumentation.asyncpg.AsyncPGInstrumentor.instrument", lambda *_, **__: None
    )
    settings = Settings(otel_exporter_otlp_endpoint="http://collector:4317")
    observability.init_tracing(settings, "worker")
    (provider,) = providers
    tracer = provider.get_tracer("test")
    with tracer.start_as_current_span("db", record_exception=False) as span:
        error = _driver_error()
        span.record_exception(error)
        span.set_status(Status(StatusCode.ERROR, f"{type(error).__name__}: {error}"))
    provider.force_flush()
    (exported,) = memory.get_finished_spans()
    seen = repr(exported.to_json())
    assert MARKER not in seen
    assert exported.status.status_code is StatusCode.ERROR
    (exception,) = [e for e in exported.events if e.name == "exception"]
    assert exception.attributes is not None
    assert exception.attributes["exception.type"] == "RuntimeError"
    provider.shutdown()
