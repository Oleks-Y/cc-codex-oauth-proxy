import asyncio
import json

from cc_codex_oauth_proxy.auth.codex_config import CodexAuth, CodexConfigReader, CodexTokens


def test_read_auth_parses_tokens(tmp_path) -> None:
    path = tmp_path / "auth.json"
    payload = {
        "OPENAI_API_KEY": "sk-test",
        "tokens": {
            "id_token": "id",
            "access_token": "access",
            "refresh_token": "refresh",
            "account_id": "acct_1",
        },
        "last_refresh": "2024-01-01T00:00:00Z",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    reader = CodexConfigReader(path)

    auth = asyncio.run(reader.read_auth())

    assert auth.OPENAI_API_KEY == "sk-test"
    assert auth.tokens.access_token == "access"
    assert auth.tokens.refresh_token == "refresh"
    assert auth.tokens.account_id == "acct_1"
    assert auth.last_refresh == "2024-01-01T00:00:00Z"


def test_write_auth_persists_tokens(tmp_path) -> None:
    path = tmp_path / "auth.json"
    reader = CodexConfigReader(path)
    auth = CodexAuth(
        OPENAI_API_KEY=None,
        tokens=CodexTokens(
            id_token="id",
            access_token="access",
            refresh_token="refresh",
            account_id="acct_1",
        ),
        last_refresh="2024-01-01T00:00:00Z",
    )

    asyncio.run(reader.write_auth(auth))
    stored = json.loads(path.read_text(encoding="utf-8"))

    assert stored["tokens"]["access_token"] == "access"
    assert stored["tokens"]["refresh_token"] == "refresh"
    assert stored["last_refresh"] == "2024-01-01T00:00:00Z"
