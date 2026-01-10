from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Sequence

LogLevel = Literal["trace", "debug", "info", "warn", "error"]

DEFAULT_MODEL_MAPPING: dict[str, str] = {
    "claude-3-5-sonnet-20241022": "gpt-5.2-codex",
    "claude-3-5-sonnet-20240620": "gpt-5.2-codex",
    "claude-3-5-haiku-20241022": "gpt-5.1-codex-mini",
    "claude-3-opus-20240229": "gpt-5.2",
    "claude-3-sonnet-20240229": "gpt-5.1-codex",
    "claude-sonnet-4-5-20250929": "gpt-5.2-codex",
    "claude-haiku-4-5-20250929": "gpt-5.1-codex-mini",
    "claude-haiku-4-5-20251001": "gpt-5.1-codex-mini",
}


@dataclass(frozen=True)
class CliConfig:
    port: int
    host: str
    codex_config_path: Path
    backend_url: str
    model_mapping: dict[str, str]
    log_level: LogLevel
    otel_endpoint: str | None


def _parse_model_mapping(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise ValueError(f"Invalid model mapping: {value}. Format: key=value")
    key, mapped = value.split("=", 1)
    if not key or not mapped:
        raise ValueError(f"Invalid model mapping: {value}. Format: key=value")
    return key, mapped


def _load_env_model_mapping() -> dict[str, str]:
    raw = os.getenv("MODEL_MAPPING")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid MODEL_MAPPING environment variable: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("MODEL_MAPPING must be a JSON object")
    return {str(k): str(v) for k, v in data.items()}


def parse_cli_args(args: Sequence[str] | None = None) -> CliConfig:
    default_port = 8082
    default_host = "127.0.0.1"
    default_codex_config = Path.home() / ".codex" / "auth.json"
    default_backend_url = "https://chatgpt.com/backend-api/codex"

    port = int(os.getenv("PORT", default_port))
    host = os.getenv("HOST", default_host)
    codex_config_path = Path(
        os.getenv("CODEX_CONFIG_PATH", str(default_codex_config))
    ).expanduser()
    backend_url = os.getenv("BACKEND_URL", default_backend_url)
    log_level = os.getenv("LOG_LEVEL", "info").lower()
    otel_endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")

    model_mapping = DEFAULT_MODEL_MAPPING.copy()
    model_mapping.update(_load_env_model_mapping())

    parser = argparse.ArgumentParser(
        prog="cc-codex-oauth-proxy",
        description="Claude Code to Codex OAuth proxy",
    )
    parser.add_argument("--port", type=int, help="Server port")
    parser.add_argument("--host", type=str, help="Bind address")
    parser.add_argument("--codex-config", type=str, help="Path to auth.json")
    parser.add_argument("--backend-url", type=str, help="Backend API URL")
    parser.add_argument(
        "--model-mapping",
        action="append",
        help="Model mapping key=value (repeatable)",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        choices=["trace", "debug", "info", "warn", "error"],
        help="Log level",
    )
    parser.add_argument(
        "--otel-endpoint",
        type=str,
        help="OpenTelemetry collector endpoint",
    )

    parsed = parser.parse_args(args=args)

    if parsed.port is not None:
        if parsed.port < 1 or parsed.port > 65535:
            raise ValueError(f"Invalid port: {parsed.port}. Must be between 1-65535.")
        port = parsed.port
    if parsed.host is not None:
        host = parsed.host
    if parsed.codex_config is not None:
        codex_config_path = Path(parsed.codex_config).expanduser()
    if parsed.backend_url is not None:
        backend_url = parsed.backend_url
    if parsed.log_level is not None:
        log_level = parsed.log_level
    if parsed.otel_endpoint is not None:
        otel_endpoint = parsed.otel_endpoint

    if parsed.model_mapping:
        for mapping in parsed.model_mapping:
            key, mapped = _parse_model_mapping(mapping)
            model_mapping[key] = mapped

    if log_level not in {"trace", "debug", "info", "warn", "error"}:
        raise ValueError(
            f"Invalid log level: {log_level}. Must be one of: trace, debug, info, warn, error."
        )

    return CliConfig(
        port=port,
        host=host,
        codex_config_path=codex_config_path,
        backend_url=backend_url,
        model_mapping=model_mapping,
        log_level=log_level,  # type: ignore[arg-type]
        otel_endpoint=otel_endpoint,
    )
