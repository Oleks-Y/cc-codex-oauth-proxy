import asyncio
import base64
import json

from cc_codex_oauth_proxy.auth import token_manager as token_manager_module
from cc_codex_oauth_proxy.auth.codex_config import CodexAuth, CodexTokens
from cc_codex_oauth_proxy.auth.token_manager import TokenManager


class FakeReader:
    def __init__(self, auth: CodexAuth) -> None:
        self.auth = auth
        self.read_calls = 0
        self.write_calls = 0

    async def read_auth(self) -> CodexAuth:
        self.read_calls += 1
        return self.auth

    async def write_auth(self, auth: CodexAuth) -> None:
        self.write_calls += 1
        self.auth = auth


def _make_auth(access_token: str) -> CodexAuth:
    return CodexAuth(
        OPENAI_API_KEY=None,
        tokens=CodexTokens(
            id_token="id",
            access_token=access_token,
            refresh_token="refresh",
            account_id="acct_1",
        ),
        last_refresh="",
    )


def _make_jwt(payload: dict[str, object]) -> str:
    header = {"alg": "none", "typ": "JWT"}

    def _b64(data: dict[str, object]) -> str:
        encoded = json.dumps(data).encode("utf-8")
        return base64.urlsafe_b64encode(encoded).decode("utf-8").rstrip("=")

    return f"{_b64(header)}.{_b64(payload)}.sig"


def test_decode_jwt_extracts_payload() -> None:
    token = _make_jwt({"exp": 123, "iat": 100, "scope": "codex"})
    manager = TokenManager(FakeReader(_make_auth(token)))

    decoded = manager._decode_jwt(token)

    assert decoded.exp == 123
    assert decoded.iat == 100
    assert decoded.payload["scope"] == "codex"


def test_is_token_expired_respects_buffer(monkeypatch) -> None:
    now = 1_000
    monkeypatch.setattr(token_manager_module.time, "time", lambda: now)
    manager = TokenManager(FakeReader(_make_auth("unused")))

    fresh = _make_jwt({"exp": now + 1_000})
    near = _make_jwt({"exp": now + 100})

    assert manager._is_token_expired(fresh) is False
    assert manager._is_token_expired(near) is True


def test_is_token_expired_when_exp_missing(monkeypatch) -> None:
    monkeypatch.setattr(token_manager_module.time, "time", lambda: 1_000)
    manager = TokenManager(FakeReader(_make_auth("unused")))

    token = _make_jwt({"iat": 10})

    assert manager._is_token_expired(token) is True


def test_get_valid_access_token_uses_cache(monkeypatch) -> None:
    now = 1_000
    monkeypatch.setattr(token_manager_module.time, "time", lambda: now)
    token = _make_jwt({"exp": now + 3_600})
    reader = FakeReader(_make_auth(token))
    manager = TokenManager(reader)

    first = asyncio.run(manager.get_valid_access_token())
    second = asyncio.run(manager.get_valid_access_token())

    assert first == token
    assert second == token
    assert reader.read_calls == 1


def test_get_chatgpt_account_id_extracts_claim() -> None:
    token = _make_jwt(
        {
            "exp": 123,
            "https://api.openai.com/auth": {"chatgpt_account_id": "acct_123"},
        }
    )
    manager = TokenManager(FakeReader(_make_auth(token)))

    assert manager.get_chatgpt_account_id(token) == "acct_123"
