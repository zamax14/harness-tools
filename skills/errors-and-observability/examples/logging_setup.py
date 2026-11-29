"""Logging setup for a Python service: structlog + stdlib, JSON in prod, console in dev.

Call `configure_logging()` once at the entry point (FastAPI lifespan / CLI main).
Libraries just use `logging.getLogger(__name__)` or `structlog.get_logger()`.

Run `python logging_setup.py` to self-check (requires `structlog`).
"""

from __future__ import annotations

import logging
import logging.config
import os
import sys
from typing import Any

import structlog

SENSITIVE_KEYS = frozenset(
    {"password", "passwd", "secret", "token", "access_token", "refresh_token",
     "authorization", "api_key", "apikey", "cookie", "set-cookie", "card_number", "ssn"}
)


def redact(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Mask sensitive keys at any nesting depth. Runs on every event, stdlib or structlog."""

    def scrub(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: "[REDACTED]" if str(k).lower() in SENSITIVE_KEYS else scrub(v)
                    for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [scrub(v) for v in value]
        return value

    return scrub(event_dict)


def configure_logging(level: str | None = None, json_logs: bool | None = None) -> None:
    level = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    if json_logs is None:
        json_logs = os.getenv("LOG_FORMAT", "json" if not sys.stderr.isatty() else "console") == "json"

    # Processors shared by structlog-native events and stdlib records (foreign_pre_chain).
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,      # request_id, trace_id bound per request
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.ExtraAdder(),                # logging.info("x", extra={...}) -> fields
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact,
    ]

    renderer: Any = (
        structlog.processors.JSONRenderer()
        if json_logs
        else structlog.dev.ConsoleRenderer()
    )

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *shared,
            structlog.processors.StackInfoRenderer(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,  # hand off to stdlib handler
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    final: list[Any] = [structlog.stdlib.ProcessorFormatter.remove_processors_meta]
    if json_logs:
        final.append(structlog.processors.dict_tracebacks)  # exceptions as structured JSON
    final.append(renderer)

    logging.config.dictConfig({
        "version": 1,
        "disable_existing_loggers": False,   # keep loggers created at import time
        "formatters": {
            "structlog": {
                "()": structlog.stdlib.ProcessorFormatter,
                "processors": final,
                "foreign_pre_chain": shared,
            },
        },
        "handlers": {
            "default": {"class": "logging.StreamHandler", "formatter": "structlog",
                        "stream": "ext://sys.stdout"},
        },
        "root": {"handlers": ["default"], "level": level},
        "loggers": {
            # uvicorn: route through our handler, drop its own formatting
            "uvicorn": {"handlers": [], "propagate": True},
            "uvicorn.error": {"handlers": [], "propagate": True},
            "uvicorn.access": {"handlers": [], "propagate": False},  # own access log in middleware
            "httpx": {"level": "WARNING"},
            "sqlalchemy.engine": {"level": "WARNING"},
        },
    })


if __name__ == "__main__":
    import io
    import json

    buf = io.StringIO()
    configure_logging("INFO", json_logs=True)
    logging.getLogger().handlers[0].setStream(buf)  # type: ignore[attr-defined]

    structlog.contextvars.bind_contextvars(request_id="req-1")
    structlog.get_logger("demo").info("user.login", user_id=7, password="hunter2")
    logging.getLogger("stdlib").warning("plain %s", "record", extra={"token": "abc"})
    try:
        1 / 0
    except ZeroDivisionError:
        structlog.get_logger("demo").exception("calc.failed")
    structlog.contextvars.clear_contextvars()

    lines = [json.loads(line) for line in buf.getvalue().splitlines()]
    a, b, c = lines
    assert a["event"] == "user.login" and a["request_id"] == "req-1", a
    assert a["password"] == "[REDACTED]" and a["level"] == "info", a
    assert b["event"] == "plain record" and b["token"] == "[REDACTED]", b
    assert b["request_id"] == "req-1" and b["logger"] == "stdlib", b
    assert c["exception"][0]["exc_type"] == "ZeroDivisionError", c
    print("ok")
