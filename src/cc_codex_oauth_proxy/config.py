from __future__ import annotations

from .cli import CliConfig, parse_cli_args

AppConfig = CliConfig

_config: AppConfig | None = None


def get_config() -> AppConfig:
    global _config
    if _config is None:
        _config = parse_cli_args()
    return _config


def set_config(config: AppConfig) -> None:
    global _config
    _config = config
