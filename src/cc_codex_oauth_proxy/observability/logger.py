from __future__ import annotations

import logging
import os
from typing import Any, MutableMapping

import structlog

LOG_LEVELS: dict[str, int] = {
    "trace": 5,
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warn": logging.WARNING,
    "error": logging.ERROR,
}


def _add_trace_level() -> None:
    if hasattr(logging, "TRACE"):
        return
    logging.TRACE = 5  # type: ignore[attr-defined]
    logging.addLevelName(logging.TRACE, "TRACE")  # type: ignore[attr-defined]

    def trace(self: logging.Logger, message: str, *args: Any, **kwargs: Any) -> None:
        if self.isEnabledFor(logging.TRACE):  # type: ignore[attr-defined]
            self._log(logging.TRACE, message, args, **kwargs)  # type: ignore[attr-defined]

    logging.Logger.trace = trace  # type: ignore[assignment]


def _redact_token(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    if len(value) <= 8:
        return "****"
    return f"...{value[-8:]}"


def _redact_sensitive(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key in (
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "authorization",
    ):
        if key in event_dict:
            event_dict[key] = _redact_token(event_dict[key])
    return event_dict


def initialize_logging(level: str | None = None) -> None:
    _add_trace_level()

    if level:
        os.environ["LOG_LEVEL"] = level

    log_level = os.getenv("LOG_LEVEL", "info").lower()
    numeric_level = LOG_LEVELS.get(log_level, logging.INFO)

    logging.basicConfig(level=numeric_level, format="%(message)s")

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            _redact_sensitive,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    logger = get_logger("logging")
    logger.info(
        "Logging initialized",
        log_level=log_level,
    )


def get_logger(component: str | None = None) -> structlog.stdlib.BoundLogger:
    logger = structlog.get_logger("cc-codex-oauth-proxy")
    if component:
        return logger.bind(component=component)
    return logger
