"""In-memory freeform task lifecycle and native execution orchestration."""
import asyncio
import base64
import secrets
import time
from dataclasses import dataclass, field
from uuid import uuid4

from .agent import PlaygroundAgent
from .native import NativeError, NativeTransport, action_payload
from local_evidence import LocalEvidence

ACTIVE = {"running", "paused", "needs_input"}


def action_label(action) -> str:
    if action.action in ("type", "set_text_field"):
        return f"{'Replace field' if action.action == 'set_text_field' else 'Type'} ({len(action.text or '')} characters)"
    return {"left_click": "Click", "right_click": "Right click", "middle_click": "Middle click",
            "double_click": "Double click", "triple_click": "Triple click", "mouse_move": "Move pointer",
            "left_click_drag": "Swipe / drag", "key": "Press keys", "hold_key": "Hold keys",
            "scroll": f"Scroll {action.scroll_direction or 'down'}", "screenshot": "Observe", "wait": "Wait"}.get(action.action, action.action)


@dataclass
class Session:
    native: NativeTransport
    window: dict
    agent: PlaygroundAgent
    max_turns: int = 60
    id: str = field(default_factory=lambda: str(uuid4()))
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    status: str = "ready"
    phase: str = "Ready"
    frame: dict | None = None
    messages: list = field(default_factory=list)
    activity: list = field(default_factory=list)
    question: str | None = None
    turns: int = 0
    stopped: bool = False
    guidance: list = field(default_factory=list)
    answer: str | None = None
    task: asyncio.Task | None = None
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    tick: asyncio.Task | None = None
    evidence: LocalEvidence | None = None
    recording_window_id: str | None = None
    recording_segment: int = 0
    recording_error: str | None = None
    operator_values: list[str] = field(default_factory=list)

    def public(self) -> dict:
        return {"id": self.id, "status": self.status, "phase": self.phase, "window": self.window,
                "frame": self.frame, "messages": self.messages, "activity": self.activity,
                "question": self.question, "turns": self.turns, "max_turns": self.max_turns,
                "recording_error": self.recording_error}

    def redact(self, text: str) -> str:
        for value in self.operator_values:
            if value: text = text.replace(value, "[operator-provided value]")
        return text

    def log(self, label: str, *, success=True, error=None):
        self.activity.append({"id": str(uuid4()), "label": label, "success": success,
                              "error": self.redact(error) if error else None, "timestamp": time.time()})
        self.activity = self.activity[-500:]

    async def observe(self) -> dict:
        frame = await self.native.call("observe", session_id=self.id)
        self.frame = frame
        self.window = frame["window"]
        return frame

    async def ensure_recording(self, frame: dict):
        if not self.evidence or self.recording_window_id == frame["window"]["id"]:
            return
        self.recording_segment += 1
        self.recording_window_id = frame["window"]["id"]
        result = await self.evidence.start(run_id=self.id, test_id=f"segment-{self.recording_segment}",
            title=f"Computer Use · {frame['window']['app_name']}", window_id=self.recording_window_id)
        if not result or result.get("status") != "recording":
            self.recording_error = "Local video recording is unavailable. The task and live preview can continue."
        else:
            self.recording_error = None

    async def _preview(self):
        while not self.stopped and self.status in ACTIVE:
            try:
                await self.observe()
            except Exception:
                # A failed preview doesn't prove input failed. The next model
                # observation reports capture errors through the task lifecycle.
                pass
            await asyncio.sleep(0.35)

    async def _checkpoint(self):
        while self.status == "paused" and not self.stopped:
            self.wake.clear()
            await self.wake.wait()
        if self.stopped:
            raise asyncio.CancelledError

    async def run(self, instruction: str):
        if self.stopped:
            return
        self.status = "running"; self.turns = 0
        completed = False
        self.messages.append({"role": "user", "text": instruction})
        self.tick = asyncio.create_task(self._preview())
        try:
            self.phase = "Observing the selected app"
            frame = await self.observe()
            await self.ensure_recording(frame)
            await self._checkpoint()
            self.agent.configure_view(frame)
            screenshot = base64.b64decode(frame["image"])
            self.phase = "Claude is planning"
            response = await asyncio.to_thread(self.agent.continue_task if self.agent.messages else self.agent.start, instruction, screenshot)
            while True:
                await self._checkpoint()
                self.turns += 1
                if response.text:
                    self.messages.append({"role": "assistant", "text": self.redact(response.text)})
                if response.input_request:
                    if response.actions:
                        raise RuntimeError("Claude mixed an input request with actions. No actions were executed.")
                    self.question = self.redact(response.input_request.message); self.status = "needs_input"
                    self.phase = "Waiting for your input"
                    while self.answer is None and not self.stopped:
                        self.wake.clear(); await self.wake.wait()
                    await self._checkpoint()
                    value = self.answer; self.answer = None; self.question = None; self.status = "running"
                    frame = await self.observe(); self.agent.configure_view(frame)
                    await self.ensure_recording(frame)
                    await self._checkpoint()
                    response = await asyncio.to_thread(self.agent.answer_with_observation, response.input_request.tool_use_id, value, base64.b64decode(frame["image"]))
                    continue
                if response.is_done:
                    completed = True; self.phase = "Finishing the task"
                    if not response.text:
                        self.messages.append({"role": "assistant", "text": "Task finished. Review the final app state."})
                    break
                if self.turns >= self.max_turns:
                    raise RuntimeError(f"Stopped at the {self.max_turns}-turn POC limit. Review the app before continuing.")
                if not response.actions:
                    raise RuntimeError("Claude returned no supported action or completion.")
                errors = {}
                expected_window = frame["window"]
                for action in response.actions:
                    await self._checkpoint()
                    label = action_label(action); self.phase = label
                    try:
                        if action.action != "screenshot":
                            await self.native.call("perform", session_id=self.id, **action_payload(action, expected_window))
                        self.log(label)
                        if self.evidence:
                            await self.evidence.mark(len(self.activity))
                    except Exception as exc:
                        if self.stopped:
                            raise asyncio.CancelledError
                        errors[action.tool_use_id] = str(exc); self.log(label, success=False, error=str(exc))
                    if self.stopped:
                        raise asyncio.CancelledError
                await self._checkpoint()
                frame = await self.observe(); self.agent.configure_view(frame)
                await self.ensure_recording(frame)
                await self._checkpoint()
                if self.guidance:
                    self.agent.inject_guidance("\n".join(self.guidance)); self.guidance.clear()
                self.phase = "Claude is reviewing the result"
                response = await asyncio.to_thread(self.agent.step, [a.tool_use_id for a in response.actions], base64.b64decode(frame["image"]), errors)
        except asyncio.CancelledError:
            self.status = "stopped"; self.phase = "Stopped"
        except Exception as exc:
            if self.stopped:
                self.status = "stopped"; self.phase = "Stopped"
            else:
                self.status = "error"; self.phase = self.redact(str(exc)); self.log("Task stopped", success=False, error=str(exc))
        finally:
            if self.tick:
                self.tick.cancel()
            try:
                await self.native.call("cancel", session_id=self.id)
            except Exception:
                pass
            if self.evidence:
                await self.evidence.stop(partial=not completed or self.stopped)
                self.recording_window_id = None
            if completed and not self.stopped:
                self.status = "completed"; self.phase = "Task finished"

    async def stop(self):
        self.stopped = True; self.status = "stopped"; self.phase = "Stopped"; self.question = None
        self.wake.set()
        if self.tick: self.tick.cancel()
        try:
            await self.native.call("cancel", session_id=self.id)
        except Exception:
            pass
        if self.evidence: await self.evidence.stop(partial=True)


class SessionManager:
    def __init__(self, *, native_factory=NativeTransport, agent_factory=PlaygroundAgent):
        self.sessions: dict[str, Session] = {}
        self.active: Session | None = None
        self.lock = asyncio.Lock()
        self.native_factory = native_factory; self.agent_factory = agent_factory

    async def create(self, *, bridge, window, instruction, cloud_token=None, max_turns=60, recording_bridge=None, owner_id="local") -> Session:
        native = self.native_factory(bridge)
        try:
            status = await native.call("status")
            if not status.get("accessibility") or not status.get("screen_recording"):
                raise NativeError("permissions", "Allow Accessibility and Screen Recording for Clariti before running a task.")
            if not status.get("private_input_available"):
                raise NativeError("unsupported", "The native background input route is unavailable on this Mac.")
            agent = self.agent_factory(display_width=window["bounds"]["width"], display_height=window["bounds"]["height"], cloud_token=cloud_token)
            session = Session(native=native, window=window, agent=agent, max_turns=max_turns)
            if recording_bridge:
                session.evidence = LocalEvidence(recording_bridge, owner_id=owner_id, feature_id="computer-use-poc", window_id=window["id"])
            async with self.lock:
                if self.active and self.active.status in ACTIVE:
                    raise NativeError("busy", "Stop the current Computer Use task before starting another.")
                if len(self.sessions) >= 20:
                    finished = next((s for s in self.sessions.values() if s.status not in ACTIVE and (not s.task or s.task.done())), None)
                    if not finished:
                        raise NativeError("busy", "Earlier requests are still finishing. Wait before starting another session.")
                    await finished.native.close(); del self.sessions[finished.id]
                session.window = await native.call("select", session_id=session.id, window_id=window["id"], pid=window["pid"])
                self.sessions[session.id] = session; self.active = session
                session.status = "running"
                session.task = asyncio.create_task(session.run(instruction))
            return session
        except Exception:
            await native.close(); raise

    def get(self, id: str, token: str) -> Session:
        session = self.sessions.get(id)
        if session is None or not secrets.compare_digest(session.token, token):
            raise NativeError("not_found", "Session not found.")
        return session

    async def control(self, session: Session, command: str, text: str = ""):
        if command == "stop":
            await session.stop()
        elif command == "pause" and session.status == "running":
            session.status = "paused"; session.phase = "Paused after the current action"
        elif command == "resume" and session.status == "paused":
            session.status = "running"; session.phase = "Resuming"; session.wake.set()
        elif command == "answer" and session.status == "needs_input" and text.strip():
            session.operator_values.append(text)
            session.answer = text; session.wake.set()
        elif command == "message" and text.strip():
            if session.status == "completed":
                async with self.lock:
                    if self.active and self.active is not session and self.active.status in ACTIVE:
                        raise NativeError("busy", "Another Computer Use task is running.")
                    await session.native.call("select", session_id=session.id, window_id=session.window["id"], pid=session.window["pid"])
                    self.active = session; session.status = "running"
                    session.task = asyncio.create_task(session.run(text))
            elif session.status in ACTIVE:
                session.messages.append({"role": "user", "text": text}); session.guidance.append(text)
            else:
                raise NativeError("finished", "Start a new session after a stopped or failed task.")
        else:
            raise NativeError("invalid_control", "This control is not available in the current state.")

    async def close(self):
        for session in self.sessions.values():
            await session.stop()
            if session.task: session.task.cancel()
        await asyncio.gather(*(s.task for s in self.sessions.values() if s.task), return_exceptions=True)
        for session in self.sessions.values():
            await session.native.close()
