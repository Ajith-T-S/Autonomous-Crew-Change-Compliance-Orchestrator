"""OpenTelemetry tracer setup for the CCO.

Why OTel directly, not the langfuse-python SDK?
    On Windows, langfuse 3.x bundles auto-generated modules whose full
    file paths exceed MAX_PATH (260 chars) when installed deep in this
    project tree. The bare OTel SDK has a shallower package structure
    and works regardless of project depth.

    Langfuse 3.x is OTel-native on the ingest side -- it accepts OTLP/HTTP
    on /api/public/otel/v1/traces. We just point a standard
    OTLPSpanExporter at that endpoint with basic auth, and the resulting
    traces look identical to ones created with the Langfuse SDK.

Behaviour by env config:
    LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY set ->
        spans exported to LANGFUSE_HOST (default https://us.cloud.langfuse.com)
    Otherwise: spans created but no processor wired -> graceful no-op.

Usage:
    from app.telemetry import get_tracer
    tracer = get_tracer()
    with tracer.start_as_current_span(
        "orchestrator.run",
        attributes={"cco.run_id": run_id},
    ) as span:
        ...
        span.set_attribute("cco.spend_usd", spend)
"""

from __future__ import annotations

import base64
import logging

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.settings import get_settings

_INITIALIZED = False
_TRACER: trace.Tracer | None = None

# OpenTelemetry's own logger is noisy at INFO; pin it WARN.
logging.getLogger("opentelemetry").setLevel(logging.WARNING)


def _build_provider() -> TracerProvider:
    """Construct the TracerProvider + (optional) Langfuse exporter."""
    settings = get_settings()
    provider = TracerProvider(
        resource=Resource.create({
            "service.name": "cco-orchestrator",
            "service.version": "0.1.0",
        })
    )

    pk = settings.langfuse_public_key
    sk = settings.langfuse_secret_key
    if pk and sk:
        host = (settings.langfuse_host or "https://us.cloud.langfuse.com").rstrip("/")
        endpoint = f"{host}/api/public/otel/v1/traces"
        creds = base64.b64encode(f"{pk}:{sk}".encode()).decode()
        exporter = OTLPSpanExporter(
            endpoint=endpoint,
            headers={"Authorization": f"Basic {creds}"},
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))
    # else: no processors -> spans created in-process but never shipped.
    # This is the demo's "graceful no-op" mode.

    return provider


def init_telemetry(provider: TracerProvider | None = None) -> trace.Tracer:
    """Idempotent telemetry init. Tests pass a custom provider.

    Caller-supplied providers (used by the verifier with InMemorySpanExporter)
    override env-based config. Safe to call multiple times -- the second
    call is a no-op unless the caller explicitly passes a new provider.
    """
    global _INITIALIZED, _TRACER
    if _INITIALIZED and provider is None:
        return _TRACER  # type: ignore[return-value]

    if provider is None:
        provider = _build_provider()
    trace.set_tracer_provider(provider)
    _TRACER = trace.get_tracer("cco")
    _INITIALIZED = True
    return _TRACER


def get_tracer() -> trace.Tracer:
    """Lazy accessor. The first call wires the env-configured provider."""
    if not _INITIALIZED:
        return init_telemetry()
    return _TRACER  # type: ignore[return-value]


def reset_for_tests() -> None:
    """Drop the cached tracer AND the global OTel provider so the next
    get_tracer() (or init_telemetry(provider=...)) installs a fresh one
    without OTel emitting 'Overriding of current TracerProvider' warnings.

    Production code should never call this -- it's for the verifier which
    needs to swap the provider in and out.
    """
    global _INITIALIZED, _TRACER
    _INITIALIZED = False
    _TRACER = None
    # Force OTel to forget the global provider so set_tracer_provider in
    # the next init doesn't emit a warning.
    trace._TRACER_PROVIDER_SET_ONCE._done = False  # type: ignore[attr-defined]
    trace._TRACER_PROVIDER = None  # type: ignore[attr-defined]
