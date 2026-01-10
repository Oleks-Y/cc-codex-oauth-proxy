from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..observability.logger import get_logger

logger = get_logger("codex-config")


@dataclass
class CodexTokens:
    id_token: str
    access_token: str
    refresh_token: str
    account_id: str


@dataclass
class CodexAuth:
    OPENAI_API_KEY: str | None
    tokens: CodexTokens
    last_refresh: str


class CodexConfigReader:
    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path

    async def read_auth(self) -> CodexAuth:
        try:
            content = await asyncio.to_thread(self.config_path.read_text, encoding="utf-8")
            data = json.loads(content)

            if not isinstance(data, dict) or "tokens" not in data:
                raise ValueError("Invalid auth.json structure: missing tokens")

            tokens = data.get("tokens", {})
            if not tokens.get("access_token") or not tokens.get("refresh_token"):
                raise ValueError("Invalid auth.json structure: missing required tokens")

            auth = CodexAuth(
                OPENAI_API_KEY=data.get("OPENAI_API_KEY"),
                tokens=CodexTokens(
                    id_token=str(tokens.get("id_token", "")),
                    access_token=str(tokens.get("access_token")),
                    refresh_token=str(tokens.get("refresh_token")),
                    account_id=str(tokens.get("account_id", "")),
                ),
                last_refresh=str(data.get("last_refresh", "")),
            )

            logger.debug("Read Codex auth config", path=str(self.config_path))
            return auth
        except FileNotFoundError as exc:
            raise FileNotFoundError(
                f"Codex auth file not found at {self.config_path}. "
                "Please run 'codex login' to authenticate first."
            ) from exc
        except PermissionError as exc:
            raise PermissionError(
                f"Cannot read Codex auth file at {self.config_path}. Permission denied."
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Failed to read Codex auth: {exc}") from exc

    async def write_auth(self, auth: CodexAuth) -> None:
        data: dict[str, Any] = {
            "OPENAI_API_KEY": auth.OPENAI_API_KEY,
            "tokens": {
                "id_token": auth.tokens.id_token,
                "access_token": auth.tokens.access_token,
                "refresh_token": auth.tokens.refresh_token,
                "account_id": auth.tokens.account_id,
            },
            "last_refresh": auth.last_refresh,
        }
        payload = json.dumps(data, indent=2)

        def _write() -> None:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)

        try:
            await asyncio.to_thread(_write)
            logger.debug("Updated Codex auth config", path=str(self.config_path))
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Failed to write Codex auth: {exc}") from exc

    async def exists(self) -> bool:
        def _exists() -> bool:
            return self.config_path.exists()

        return await asyncio.to_thread(_exists)
