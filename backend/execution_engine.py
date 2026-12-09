"""Native execution transport for the existing suite harness.

This module owns observations and input, never prompts or test verdicts.
"""
import asyncio
import base64
import json
from contextlib import suppress
import secrets
import time
from uuid import uuid4

from computer_use.native import NativeError, NativeTransport, action_payload
from windows import WindowInfo, WindowBounds


previews = {}


def get_preview(identifier, token):
    engine = previews.get(identifier)
    if engine is None or not secrets.compare_digest(engine.token, token):
        raise NativeError("not_found", "Execution preview not found.")
    return engine


class NativeExecutionEngine:
    def __init__(self, bridge, context_id, on_control, *, native_factory=NativeTransport):
        self.native = native_factory(bridge)
        self.context_id = context_id
        self.on_control = on_control
        self.id = str(uuid4())
        self.execution_id = self.id
        self.token = secrets.token_urlsafe(32)
        self.window = None
        self.observation = None
        self.frame = None
        self.status = "ready"
        self.phase = "Preparing execution"
        self.closed = False
        self.cancelled = False
        self.bound = False
        self._preview_time = 0
        self._capture_lock = asyncio.Lock()
        self.evidence = None
        self.test_id = None

    async def resolve(self, title):
        try:
            status = await self.native.call("status")
            if not all(status.get(key) for key in ("accessibility", "screen_recording", "private_input_available")):
                raise NativeError("permissions", "Allow Accessibility and Screen Recording for Clariti before running tests.")
            matches = [w for w in await self.native.call("windows") if w["title"] == title]
            if len(matches) != 1:
                raise NativeError("window_ambiguous", "Select a uniquely named app window and refresh before running tests.")
            self.window = matches[0]
            return WindowInfo(id=self.window["id"], title=title, app_name=self.window["app_name"],
                              bounds=WindowBounds(**self.window["bounds"]))
        except BaseException:
            await self.native.close()
            raise

    async def open(self):
        if any(engine is not self and engine.context_id == self.context_id and not engine.closed
               for engine in previews.values()):
            raise NativeError("busy", "The previous execution is still finishing. Retry when it has stopped.")
        self.window = await self.native.call("select", session_id=self.id,
                                             pid=self.window["pid"], window_id=self.window["id"])
        self.bound = True
        self.status = "running"
        for identifier, engine in list(previews.items()):
            if engine.closed and len(previews) >= 20:
                del previews[identifier]
        previews[self.id] = self
        # Fail the run once, before creating cloud results or claiming that
        # every product assertion failed because no initial image was available.
        self.frame = await self.native.call("observe", session_id=self.id)
        self._preview_time = time.monotonic()

    async def capture(self, agent):
        if self.cancelled:
            raise NativeError("cancelled", "Execution stopped.")
        async with self._capture_lock:
            frame = await self.native.call("observe", session_id=self.id)
        self.observation = frame
        self.frame = frame
        self.window = frame["window"]
        if self.evidence and self.evidence.window_id != self.window["id"]:
            await self.evidence.start(run_id=self.evidence.run_id, test_id=self.test_id,
                                      title=self.phase, window_id=self.window["id"])
        if self.cancelled:
            raise NativeError("cancelled", "Execution stopped.")
        self._preview_time = time.monotonic()
        image = base64.b64decode(frame["image"])
        bounds = self.window["bounds"]
        agent.display_width, agent.display_height = bounds["width"], bounds["height"]
        agent._configure_screenshot_space(image)
        return image

    async def perform(self, action):
        if self.cancelled or self.closed:
            raise NativeError("cancelled", "Execution stopped; no input was sent.")
        if not self.observation:
            raise NativeError("observation_missing", "Observe the app before sending input.")
        target = self.observation["window"]
        payload = action_payload(action, target)
        payload["window_bounds"] = target["bounds"]
        result = await self.native.call("perform", session_id=self.id, **payload)
        return {**result, "coordinates": action.coordinate,
                "from": action.start_coordinate, "to": action.coordinate,
                "duration_seconds": action.duration, "dispatch_status": "sent"}

    async def snapshot(self):
        # Preview observations must never replace the frame used to plan actions.
        if not self.closed and not self.cancelled and time.monotonic() - self._preview_time > .5:
            async with self._capture_lock:
                try:
                    self.frame = await self.native.call("observe", session_id=self.id)
                    self._preview_time = time.monotonic()
                except Exception:
                    pass
        return {"id": self.id, "status": self.status, "phase": self.phase,
                "window": self.frame["window"] if self.frame else self.window, "frame": self.frame}

    async def control(self, command):
        if (self.closed or self.cancelled or self.status not in ("running", "paused", "needs_input")
                or command not in ("pause", "resume", "stop")):
            raise NativeError("invalid_control", "This execution control is unavailable.")
        await self.on_control(command)

    async def cancel(self):
        self.cancelled = True
        self.status = "stopped"
        self.phase = "Stopped"
        if self.bound:
            await self.native.call("cancel", session_id=self.id)
            self.bound = False

    async def close(self):
        try:
            if self.bound:
                await self.native.call("cancel", session_id=self.id)
        finally:
            self.bound = False
            self.closed = True
            await self.native.close()

    async def wrap(self, source, evidence):
        self.evidence = evidence
        try:
            await self.open()
            async for message in source:
                if message.startswith("data: "):
                    event = json.loads(message[6:])
                    kind = event.get("event")
                    if kind == "suite_start":
                        event["native_preview"] = {"id": self.id, "token": self.token}
                        message = f"data: {json.dumps(event)}\n\n"
                    elif kind == "test_start":
                        self.phase = event.get("title", "Running test")
                        self.test_id = event.get("test_id")
                    elif kind == "paused":
                        self.status = "paused"
                    elif kind == "input_required":
                        self.status = "needs_input"
                    elif kind == "step":
                        self.status = "running"
                        self.phase = event.get("action", "Running test")
                    elif kind in ("suite_complete", "complete"):
                        self.status = "stopped" if self.cancelled else "completed"
                        self.phase = "Stopped" if self.cancelled else "Execution finished"
                    elif kind in ("error", "aborted"):
                        self.status = "error" if kind == "error" else "stopped"
                        self.phase = event.get("message", "Execution stopped")
                if self.window:
                    evidence.window_id = self.window["id"]
                yield message
        except Exception as exc:
            self.status = "error"
            self.phase = str(exc)
            yield f"data: {json.dumps({'event': 'error', 'message': str(exc)})}\n\n"
        finally:
            if self.status not in ("completed", "error", "stopped"):
                self.status = "stopped"
                self.phase = "Execution disconnected"
            async def cleanup():
                try:
                    await source.aclose()
                finally:
                    await self.close()
            task = asyncio.create_task(cleanup())
            with suppress(asyncio.CancelledError):
                await asyncio.shield(task)
            await task
