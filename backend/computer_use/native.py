"""Transport-independent client for the permission-owning Electron native bridge."""
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, SecretStr, field_validator


class NativeBridgeConfig(BaseModel):
    base_url: str
    token: SecretStr

    @field_validator("base_url")
    @classmethod
    def local_bridge_only(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
                or not parsed.port or parsed.username or parsed.password
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ValueError("The native bridge must be an authenticated loopback endpoint.")
        return value.rstrip("/")


class NativeError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class NativeTransport:
    def __init__(self, config: NativeBridgeConfig):
        self.client = httpx.AsyncClient(
            base_url=config.base_url, timeout=20, trust_env=False,
            headers={"Authorization": f"Bearer {config.token.get_secret_value()}"},
        )

    async def call(self, method: str, **params):
        response = await self.client.post("/rpc", json={"method": method, "params": params})
        response.raise_for_status()
        body = response.json()
        if not body.get("ok"):
            failure = body.get("error", {})
            raise NativeError(failure.get("code", "native_error"), failure.get("message", "Native command failed."))
        return body["result"]

    async def close(self):
        await self.client.aclose()


def action_payload(action, window: dict) -> dict:
    """Translate Claude actions once, without coupling the native layer to Claude."""
    payload = {"action": action.action, "window_id": window["id"]}
    for key in ("coordinate", "start_coordinate", "text", "scroll_direction", "scroll_amount", "duration"):
        value = getattr(action, key, None)
        if value is not None:
            payload[key] = value
    if action.action in ("key", "hold_key"):
        raw = action.keys or [action.text or ""]
        payload["keys"] = [part.strip() for key in raw for part in key.split("+") if part.strip()]
    return payload
