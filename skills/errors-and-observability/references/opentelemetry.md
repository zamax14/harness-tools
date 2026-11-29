# OpenTelemetry: traces, metrics, log correlation

## 1. Mental model

- **Trace**: one request's journey across services; a tree of **spans** (name, start/end,
  attributes, status, events). Context propagates between services in the W3C
  `traceparent` header.
- **Metrics**: aggregated numbers over time (counters, histograms, gauges). Cheap, used for
  dashboards and alerts.
- **Logs**: discrete events; correlated to traces by `trace_id`/`span_id`.
- **Resource**: who emits the data (`service.name`, `service.version`,
  `deployment.environment.name`).
- **Exporter**: send via OTLP to an **OpenTelemetry Collector**, which forwards to your backend
  (Grafana Tempo/Loki/Mimir, Jaeger, Honeycomb, Datadog...). Apps speak OTLP only; vendor
  choice lives in Collector config.

Default stack: OTel SDK + auto-instrumentation + OTLP -> Collector. Add manual spans only
around business operations that auto-instrumentation cannot see.

## 2. Python zero-code (start here)

```bash
uv add opentelemetry-distro opentelemetry-exporter-otlp
uv run opentelemetry-bootstrap -a requirements   # prints instrumentation packages for installed libs
# add the printed packages (e.g. opentelemetry-instrumentation-fastapi, -httpx, -sqlalchemy)
# or: uv run opentelemetry-bootstrap -a install  (installs into the current env directly)
```

```bash
OTEL_SERVICE_NAME=orders-api \
OTEL_RESOURCE_ATTRIBUTES=service.version=1.4.2,deployment.environment.name=prod \
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4317 \
OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=otlp \
OTEL_PYTHON_FASTAPI_EXCLUDED_URLS="healthz,readyz,metrics" \
uv run opentelemetry-instrument uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Notes:

- `opentelemetry-bootstrap -a install` uses pip; with uv prefer `-a requirements` and add the
  packages to `pyproject.toml` so the lockfile owns them.
- Local debugging: `OTEL_TRACES_EXPORTER=console`.
- Exclude health and metrics endpoints; they are the majority of requests and noise.
- uvicorn `--reload` and multiple `--workers` fork processes; auto-instrumentation must run in
  each worker. Prefer one worker per container in production and scale replicas.
- Logs: with `opentelemetry-instrumentation-logging` installed (SDK 1.40+), stdlib log records
  are exported with trace context automatically. Before 1.40 set
  `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true`. If your platform already collects
  stdout JSON, you can skip OTLP logs and only inject trace ids (section 6).

## 3. Python programmatic setup (when you need control)

```python
# app/telemetry.py
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def setup_telemetry(app, service_name: str, version: str) -> None:
    resource = Resource.create({"service.name": service_name, "service.version": version})

    tp = TracerProvider(resource=resource)
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))   # endpoint from OTEL_EXPORTER_OTLP_ENDPOINT
    trace.set_tracer_provider(tp)

    reader = PeriodicExportingMetricReader(OTLPMetricExporter())
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))

    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz")
    HTTPXClientInstrumentor().instrument()
```

Call `setup_telemetry` once at startup, before handling requests. Always use
`BatchSpanProcessor` in production (`SimpleSpanProcessor` exports synchronously on every span
end and adds latency). Flush on shutdown: `trace.get_tracer_provider().shutdown()` in the
lifespan exit.

SQLAlchemy: `SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine)` for async engines.

## 4. Manual spans

```python
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

tracer = trace.get_tracer(__name__)

async def checkout(cart: Cart) -> Order:
    with tracer.start_as_current_span("checkout") as span:
        span.set_attribute("cart.items", len(cart.items))       # low-cardinality, no PII
        order = await create_order(cart)
        span.set_attribute("order.id", order.id)                 # ids OK on spans (not on metrics)
        return order
```

`start_as_current_span` records exceptions raised inside it and sets status ERROR by default
(`record_exception=True`, `set_status_on_exception=True`). For handled failures you still want
visible:

```python
except PaymentDeclined as exc:
    span.record_exception(exc)
    span.set_status(Status(StatusCode.ERROR, "payment declined"))
    raise
```

Decorator form: `@tracer.start_as_current_span("reindex")` works on sync functions (and on
async functions in recent SDKs).

Rules:

- Span names are low-cardinality: `"GET /orders/{order_id}"`, `"checkout"`; never
  `"GET /orders/8f1c"`.
- Do not create a span per loop iteration over thousands of items; one span per batch with a
  count attribute.
- Never put secrets, tokens, emails, or request bodies in attributes.
- 4xx on a server span is **not** an error status (the server worked); 5xx is. Auto
  instrumentation follows this convention.

## 5. Metrics

```python
from opentelemetry import metrics

meter = metrics.get_meter(__name__)

orders_created = meter.create_counter(
    "orders.created", unit="{order}", description="Orders successfully created",
)
checkout_duration = meter.create_histogram(
    "checkout.duration", unit="s", description="Checkout wall time",
)

orders_created.add(1, {"payment.method": "card"})            # bounded set of values
checkout_duration.record(elapsed_s, {"outcome": "success"})
```

- HTTP server RED metrics come from auto-instrumentation (`http.server.request.duration`,
  histogram in seconds, with `http.request.method`, `http.route`,
  `http.response.status_code`). Do not hand-roll them.
- Cardinality budget: every unique attribute combination is a separate time series. Never
  `user_id`, `order_id`, raw path, email, or error message as metric attributes.
- Units: seconds for durations (`s`), bytes (`By`), UCUM annotations in braces for counts
  (`{request}`).
- Prometheus scrape instead of push: `opentelemetry-exporter-prometheus` plus a
  `/metrics` endpoint, or let the Collector scrape/convert.

## 6. Trace-log correlation

Every log line inside a request should carry `trace_id` and `span_id` so you can jump from a
log to its trace. With structlog, add a processor (place it after `merge_contextvars`):

```python
from opentelemetry import trace

def add_trace_ids(_logger, _method, event_dict):
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        event_dict["trace_id"] = format(ctx.trace_id, "032x")
        event_dict["span_id"] = format(ctx.span_id, "016x")
    return event_dict
```

Stdlib only: `opentelemetry-instrumentation-logging` with `OTEL_PYTHON_LOG_CORRELATION=true`
injects `otelTraceID`, `otelSpanID`, `otelServiceName` into every `LogRecord`.

Return the trace id (or request id) in error responses so a user report leads straight to the
trace.

## 7. Semantic conventions (use these names)

| Area | Attributes |
|---|---|
| HTTP | `http.request.method`, `http.route`, `http.response.status_code`, `url.path`, `url.scheme`, `server.address` |
| DB | `db.system.name`, `db.namespace`, `db.operation.name`, `db.collection.name`, `db.query.text` (sanitized) |
| Errors | `error.type` (exception class or status code) |
| Service | `service.name`, `service.version`, `deployment.environment.name` |
| GenAI / LLM calls | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` |

HTTP and DB conventions changed names in 2023-2025 (`http.method` -> `http.request.method`,
`db.system` -> `db.system.name`). Older instrumentations may emit old names; set
`OTEL_SEMCONV_STABILITY_OPT_IN=http` to get the stable HTTP names during migration.

## 8. Sampling

- Default is parent-based always-on: fine for low traffic.
- At volume: `OTEL_TRACES_SAMPLER=parentbased_traceidratio`, `OTEL_TRACES_SAMPLER_ARG=0.1`.
- Keep-all-errors / slow-requests policies need **tail sampling** in the Collector
  (`tail_sampling` processor), not in the app.

## 9. Node and Next.js

Next.js (App Router) already emits spans; register a provider in `instrumentation.ts` at the
project root (or `src/`), not inside `app/`:

```ts
// instrumentation.ts
import { registerOTel } from "@vercel/otel";

export function register() {
  registerOTel({ serviceName: "web" });
}
```

```bash
npm install @vercel/otel @opentelemetry/sdk-logs @opentelemetry/api-logs @opentelemetry/instrumentation
```

Manual NodeSDK (Node runtime only; guard because NodeSDK does not run on the edge runtime):

```ts
// instrumentation.ts
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") await import("./instrumentation.node");
}
```

```ts
// instrumentation.node.ts
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { NodeSDK } from "@opentelemetry/sdk-node";
import { BatchSpanProcessor } from "@opentelemetry/sdk-trace-node";
import { ATTR_SERVICE_NAME } from "@opentelemetry/semantic-conventions";

new NodeSDK({
  resource: resourceFromAttributes({ [ATTR_SERVICE_NAME]: "web" }),
  spanProcessor: new BatchSpanProcessor(new OTLPTraceExporter()),
}).start();
```

Custom span:

```ts
import { trace } from "@opentelemetry/api";

export async function fetchStars() {
  return trace.getTracer("web").startActiveSpan("fetchStars", async (span) => {
    try {
      return await getValue();
    } finally {
      span.end();                 // always end, or the span leaks and never exports
    }
  });
}
```

Plain Node services: `@opentelemetry/sdk-node` + `@opentelemetry/auto-instrumentations-node`,
loaded before the app with `node --import ./otel.mjs server.js`.

Spans created inside `register()` or at module top level do not join request traces; create
spans in code that runs while handling the request.

## 10. Testing instrumentation

```python
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

def test_checkout_creates_span():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    with tracer.start_as_current_span("checkout") as span:
        span.set_attribute("cart.items", 2)
    (s,) = exporter.get_finished_spans()
    assert s.name == "checkout" and s.attributes["cart.items"] == 2
```

`trace.set_tracer_provider` can be called only once per process; in tests pass a provider
explicitly (inject the tracer) instead of resetting the global.

## Checklist

- [ ] `service.name` and `service.version` set; exporter is OTLP to a Collector.
- [ ] Auto-instrumentation for the web framework, HTTP client, and DB driver.
- [ ] Health/metrics routes excluded from tracing.
- [ ] `BatchSpanProcessor` in prod; provider shut down on exit.
- [ ] Logs carry `trace_id`/`span_id`.
- [ ] No high-cardinality metric attributes; no PII/secrets in span attributes.
- [ ] Sampling decided explicitly once traffic grows.

Sources:
- https://opentelemetry.io/docs/concepts/observability-primer/
- https://opentelemetry.io/docs/zero-code/python/
- https://opentelemetry.io/docs/zero-code/python/configuration/
- https://opentelemetry.io/docs/zero-code/python/logs-example/
- https://opentelemetry.io/docs/languages/python/instrumentation/
- https://opentelemetry-python-contrib.readthedocs.io/en/latest/instrumentation/fastapi/fastapi.html
- https://opentelemetry-python-contrib.readthedocs.io/en/latest/instrumentation/logging/logging.html
- https://opentelemetry.io/docs/specs/semconv/http/http-metrics/
- https://opentelemetry.io/docs/specs/semconv/database/database-spans/
- https://opentelemetry.io/docs/specs/semconv/gen-ai/
- https://opentelemetry.io/docs/languages/sdk-configuration/general/
- https://nextjs.org/docs/app/guides/open-telemetry
- https://opentelemetry.io/docs/languages/js/getting-started/nodejs/
