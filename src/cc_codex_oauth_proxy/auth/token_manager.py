from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass

import httpx

from ..observability.logger import get_logger
from .codex_config import CodexAuth, CodexConfigReader

logger = get_logger("token-manager")


@dataclass
class DecodedJWT:
    exp: int | None = None
    iat: int | None = None
    payload: dict[str, object] | None = None


class TokenManager:
    CACHE_TTL_SECONDS = 60

    def __init__(self, config_reader: CodexConfigReader) -> None:
        self._config_reader = config_reader
        self._cached_auth: CodexAuth | None = None
        self._cache_timestamp: float = 0.0

    async def get_valid_access_token(self) -> str:
        if self._cached_auth and (time.time() - self._cache_timestamp) < self.CACHE_TTL_SECONDS:
            access_token = self._cached_auth.tokens.access_token
            if not self._is_token_expired(access_token):
                logger.debug("Using cached access token")
                return access_token

        auth = await self._config_reader.read_auth()
        self._cached_auth = auth
        self._cache_timestamp = time.time()

        access_token = auth.tokens.access_token
        if self._is_token_expired(access_token):
            logger.info("Access token expired, refreshing")
            return await self._refresh_access_token(auth)

        payload = self._decode_jwt(access_token)
        expires_in = payload.exp - int(time.time()) if payload.exp else 0
        logger.debug(
            "Retrieved valid access token",
            expires_in=expires_in,
            token=_redact_token(access_token),
        )
        return access_token

    def invalidate_cache(self) -> None:
        self._cached_auth = None
        self._cache_timestamp = 0.0
        logger.debug("Invalidated token cache")

    def get_chatgpt_account_id(self, token: str) -> str | None:
        try:
            payload = self._decode_jwt(token).payload or {}
            auth_claim = payload.get("https://api.openai.com/auth", {})
            if isinstance(auth_claim, dict):
                account_id = auth_claim.get("chatgpt_account_id")
                if account_id:
                    return str(account_id)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to extract chatgpt_account_id", error=str(exc))
            return None

    def _is_token_expired(self, token: str) -> bool:
        try:
            payload = self._decode_jwt(token)
            if not payload.exp:
                logger.warning("JWT token has no expiration claim")
                return True

            buffer_seconds = 5 * 60
            expiry_time = payload.exp
            now = int(time.time())
            return now >= (expiry_time - buffer_seconds)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to decode JWT", error=str(exc))
            return True

    def _decode_jwt(self, token: str) -> DecodedJWT:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Invalid JWT format")
        payload_b64 = parts[1]
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("utf-8"))
        payload_dict = json.loads(decoded.decode("utf-8"))
        return DecodedJWT(
            exp=payload_dict.get("exp"),
            iat=payload_dict.get("iat"),
            payload=payload_dict,
        )

    async def _refresh_access_token(self, auth: CodexAuth) -> str:
        refresh_token = auth.tokens.refresh_token

        logger.info(
            "Attempting to refresh access token",
            refresh_token=_redact_token(refresh_token),
            account_id=auth.tokens.account_id,
        )

        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    "https://auth.openai.com/oauth/token",
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": refresh_token,
                        "client_id": "app_EMoamEEZ73f0CkXaXp7hrann",
                    },
                )

            if response.status_code >= 400:
                raise RuntimeError(
                    f"Token refresh failed: {response.status_code} {response.text}"
                )

            data = response.json()
            auth.tokens.access_token = data.get("access_token", auth.tokens.access_token)
            auth.tokens.id_token = data.get("id_token", auth.tokens.id_token)
            if data.get("refresh_token"):
                auth.tokens.refresh_token = data["refresh_token"]
            auth.last_refresh = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            await self._config_reader.write_auth(auth)

            self._cached_auth = auth
            self._cache_timestamp = time.time()

            logger.info(
                "Successfully refreshed access token",
                new_token=_redact_token(auth.tokens.access_token),
                last_refresh=auth.last_refresh,
            )

            return auth.tokens.access_token
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to refresh access token", error=str(exc))
            raise RuntimeError(
                f"Token refresh failed: {exc}. Please re-authenticate with 'codex login'."
            ) from exc


def _redact_token(token: str) -> str:
    if len(token) <= 8:
        return "****"
    return f"...{token[-8:]}"
