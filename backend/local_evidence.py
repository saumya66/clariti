"""Local-only recording bridge. Never sends recordings or metadata to cloud APIs."""
import asyncio
import json
import logging
from contextlib import suppress

import httpx
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)


class RecordingBridgeConfig(BaseModel):
    port: int = Field(ge=1024, le=65535)
    token: str = Field(pattern=r"^[a-f0-9]{64}$")


class LocalEvidence:
    def __init__(self, config, *, owner_id, feature_id, window_id):
        self.config = config
        self.owner_id = owner_id or "local"
        self.feature_id = feature_id
        self.window_id = window_id
        self.run_id = None
        self.active = None
        self.heartbeat = None

    async def call(self, path, data):
        if not self.config:
            return None
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
                response = await client.post(
                    f"http://127.0.0.1:{self.config.port}/{path}",
                    headers={"Authorization": f"Bearer {self.config.token}"},
                    json=data,
                )
                response.raise_for_status()
                return response.json()
        except Exception as exc:
            log.warning("Local recording %s unavailable: %s", path, type(exc).__name__)
            return None

    async def _keep_alive(self):
        while self.active:
            await asyncio.sleep(5)
            await self.call("heartbeat", {"id": self.active})

    async def start(self, *, run_id, test_id, title="", window_id=None):
        """Start a recording segment for a suite or a standalone session."""
        await self.stop(partial=True)
        self.run_id = run_id
        if window_id is not None:
            self.window_id = window_id
        result = await self.call("start", {
            "ownerId": self.owner_id, "featureId": self.feature_id,
            "runId": run_id, "testId": test_id, "title": title,
            "windowId": self.window_id,
        })
        if result and result.get("status") == "recording":
            self.active = result["id"]
            self.heartbeat = asyncio.create_task(self._keep_alive())
        return result

    async def mark(self, step_number, timestamp=None):
        if self.active:
            await self.call("mark", {"id": self.active, "stepNumber": step_number, "timestamp": timestamp})

    async def stop(self, *, partial=False):
        recording_id, self.active = self.active, None
        if self.heartbeat:
            self.heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await self.heartbeat
            self.heartbeat = None
        if recording_id:
            await self.call("stop", {"id": recording_id, "partial": partial})

    async def wrap(self, source):
        """Gate actions on capture startup and finalize even on SSE disconnect."""
        try:
            async for message in source:
                if not message.startswith("data: "):
                    yield message
                    continue
                event = json.loads(message[6:])
                kind = event.get("event")
                if kind == "suite_start":
                    self.run_id = event["run_id"]
                elif kind == "test_start":
                    await self.start(run_id=self.run_id, test_id=event["test_id"], title=event.get("title", ""))
                elif kind == "step" and self.active:
                    # Save only timing and step number locally, never model thoughts/input.
                    await self.mark(event.get("step_number"), event.get("timestamp"))
                elif kind == "test_complete" and self.active:
                    if not event.get("opportunistic"):
                        await self.stop()
                elif kind in ("aborted", "error", "suite_complete"):
                    await self.stop(partial=kind != "suite_complete")
                yield message
        finally:
            # Starlette cancels its stream task when the client disconnects. Give
            # cleanup its own task; Electron's heartbeat watchdog is the fallback.
            cleanup = asyncio.create_task(self.stop(partial=True))
            with suppress(asyncio.CancelledError):
                await asyncio.shield(cleanup)
            await source.aclose()
