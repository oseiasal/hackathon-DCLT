import atexit
import os
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.instrumentation.psycopg2 import Psycopg2Instrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def get_trace_context():
    span_ctx = trace.get_current_span().get_span_context()
    if span_ctx and span_ctx.is_valid:
        return format(span_ctx.trace_id, "032x"), format(span_ctx.span_id, "016x")
    return None, None


def setup_telemetry(flask_app, service_name, logger):
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        logger.info("OpenTelemetry desativado (OTEL_EXPORTER_OTLP_ENDPOINT não definido).")
        return None, None

    resource = Resource.create({
        "service.name": service_name,
        "deployment.environment": os.getenv("ENVIRONMENT", "dev"),
    })

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True))
    )
    trace.set_tracer_provider(tracer_provider)

    metric_reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=endpoint, insecure=True),
        export_interval_millis=15000,
    )
    meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
    metrics.set_meter_provider(meter_provider)

    meter = metrics.get_meter(service_name)
    requests_counter = meter.create_counter(
        "http_server_requests_total",
        description="Total de requisições HTTP recebidas",
    )
    duration_histogram = meter.create_histogram(
        "http_server_request_duration_ms",
        unit="ms",
        description="Latência das requisições HTTP em ms",
    )

    FlaskInstrumentor().instrument_app(
        flask_app, excluded_urls="/health,/health/live,/health/ready"
    )
    Psycopg2Instrumentor().instrument()

    def shutdown_telemetry():
        tracer_provider.shutdown()
        meter_provider.shutdown()

    atexit.register(shutdown_telemetry)
    logger.info("OpenTelemetry inicializado.", extra={"dependency": endpoint})
    return requests_counter, duration_histogram
