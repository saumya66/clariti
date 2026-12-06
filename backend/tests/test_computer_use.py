import asyncio
import base64
from io import BytesIO
import json
import threading
import unittest

from PIL import Image
from agents.claude_computer_use_agent import ClaudeCUAction, ClaudeCUResponse, ClaudeUserInputRequest
from computer_use.agent import PlaygroundAgent
from computer_use.native import NativeBridgeConfig, NativeError, action_payload
from computer_use.sessions import SessionManager
from tests.test_local_evidence import FakeEvidence

WINDOW = {"id": "42", "pid": 123, "app_name": "Fixture", "title": "Fixture", "bounds": {"left": 0, "top": 0, "width": 200, "height": 100}}


class FakeNative:
    instances = []

    def __init__(self, config):
        self.calls = []; self.closed = False; self.on_action = None
        self.frame = {"window": WINDOW, "image": base64.b64encode(b"fixture").decode(), "width": 200, "height": 100}
        self.instances.append(self)

    async def call(self, method, **params):
        self.calls.append((method, params))
        if method == "status": return {"accessibility": True, "screen_recording": True, "private_input_available": True}
        if method == "select": return WINDOW.copy()
        if method == "observe": return self.frame.copy()
        if method == "perform" and self.on_action: self.on_action()
        return {"executed": True}

    async def close(self): self.closed = True


class FakeAgent:
    gate = None
    responses = None

    def __init__(self, **kwargs):
        self.messages = []; self.guidance = []; self.answers = []
        self.responses = list(type(self).responses or [
            ClaudeCUResponse(actions=[ClaudeCUAction("click", "left_click", coordinate=[20, 20])]),
            ClaudeCUResponse(is_done=True, text="Observed the requested result."),
        ])

    def configure_view(self, frame): pass
    def start(self, instruction, image):
        self.messages.append(instruction)
        if self.gate: self.gate.wait(3)
        return self.responses.pop(0)
    def step(self, ids, screenshot, errors):
        self.messages.append({"ids": ids, "errors": errors})
        return self.responses.pop(0)
    def inject_guidance(self, text): self.guidance.append(text)
    def continue_task(self, instruction, image):
        self.messages.append(instruction)
        return ClaudeCUResponse(is_done=True, text="Follow-up completed.")
    def answer_with_observation(self, tool_id, value, screenshot):
        self.answers.append((tool_id, value))
        return ClaudeCUResponse(is_done=True, text=f"Used {value}.")


async def until(predicate):
    async with asyncio.timeout(3):
        while not predicate(): await asyncio.sleep(0.005)


class ComputerUseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeNative.instances = []; FakeAgent.gate = None; FakeAgent.responses = None
        self.manager = SessionManager(native_factory=FakeNative, agent_factory=FakeAgent)

    async def asyncTearDown(self):
        if FakeAgent.gate: FakeAgent.gate.set()
        await self.manager.close()

    async def create(self):
        return await self.manager.create(bridge=None, window=WINDOW, instruction="Click the fixture button", cloud_token="test")

    async def test_freeform_loop_executes_scoped_action_then_completes(self):
        session = await self.create(); await session.task
        self.assertEqual(session.status, "completed")
        performed = [p for method, p in session.native.calls if method == "perform"]
        self.assertEqual(performed, [{"session_id": session.id, "action": "left_click", "window_id": "42", "coordinate": [20, 20]}])
        self.assertEqual(session.activity[0]["label"], "Click")
        self.assertNotIn("token", session.public())

    async def test_stop_during_inference_never_executes_late_actions(self):
        FakeAgent.gate = threading.Event()
        session = await self.create()
        await until(lambda: bool(session.agent.messages))
        await session.stop(); FakeAgent.gate.set(); await session.task
        self.assertEqual(session.status, "stopped")
        self.assertFalse(any(method == "perform" for method, _ in session.native.calls))

    async def test_stop_before_task_starts_is_not_overridden(self):
        session = await self.create()
        await session.stop(); await session.task
        self.assertEqual(session.status, "stopped")
        self.assertEqual(session.agent.messages, [])

    async def test_stop_during_recording_start_does_not_submit_inference(self):
        session = await self.create()
        started = asyncio.Event(); finish = asyncio.Event()
        class Evidence:
            async def start(inner, **kwargs):
                started.set(); await finish.wait()
                return {"status": "recording"}
            async def stop(inner, **kwargs): pass
        session.evidence = Evidence()
        await started.wait(); await session.stop(); finish.set(); await session.task
        self.assertEqual(session.status, "stopped")
        self.assertEqual(session.agent.messages, [])

    async def test_pause_prevents_second_action_until_resume(self):
        FakeAgent.responses = [ClaudeCUResponse(actions=[ClaudeCUAction("a", "left_click", coordinate=[1, 1]), ClaudeCUAction("b", "left_click", coordinate=[2, 2])]), ClaudeCUResponse(is_done=True)]
        session = await self.create()
        session.native.on_action = lambda: setattr(session, "status", "paused")
        await until(lambda: session.status == "paused")
        self.assertEqual(sum(m == "perform" for m, _ in session.native.calls), 1)
        session.native.on_action = None
        await self.manager.control(session, "resume")
        await session.task
        self.assertEqual(sum(m == "perform" for m, _ in session.native.calls), 2)

    async def test_operator_answer_is_not_exposed_in_activity_or_chat(self):
        FakeAgent.responses = [ClaudeCUResponse(input_request=ClaudeUserInputRequest("input", "Enter the verification code"))]
        session = await self.create(); await until(lambda: session.status == "needs_input")
        await self.manager.control(session, "answer", "private-test-value")
        await session.task
        self.assertEqual(session.agent.answers, [("input", "private-test-value")])
        self.assertNotIn("private-test-value", json.dumps(session.public()))

    async def test_mixed_input_request_does_not_execute_actions(self):
        FakeAgent.responses = [ClaudeCUResponse(actions=[ClaudeCUAction("a", "left_click", coordinate=[1, 1])], input_request=ClaudeUserInputRequest("b", "Question"))]
        session = await self.create(); await session.task
        self.assertEqual(session.status, "error")
        self.assertFalse(any(method == "perform" for method, _ in session.native.calls))

    async def test_only_one_active_session_can_claim_native_input(self):
        FakeAgent.gate = threading.Event()
        session = await self.create(); await until(lambda: bool(session.agent.messages))
        with self.assertRaises(NativeError): await self.create()
        self.assertTrue(FakeNative.instances[-1].closed)
        self.assertFalse(any(m == "select" for m, _ in FakeNative.instances[-1].calls))
        FakeAgent.gate.set(); await session.task

    async def test_follow_up_reuses_conversation(self):
        session = await self.create(); await session.task
        await self.manager.control(session, "message", "Now inspect the result")
        await session.task
        self.assertEqual(session.status, "completed")
        self.assertIn("Now inspect the result", session.agent.messages)
        self.assertEqual(len([m for m in session.messages if m["role"] == "user"]), 2)

    async def test_session_requires_its_own_control_token(self):
        session = await self.create(); await session.task
        with self.assertRaises(NativeError): self.manager.get(session.id, "wrong")
        self.assertIs(self.manager.get(session.id, session.token), session)

    async def test_recording_is_started_before_input_and_finalized(self):
        session = await self.create(); session.evidence = FakeEvidence()
        session.native.on_action = lambda: self.assertEqual(session.evidence.active, "video")
        await session.task
        self.assertEqual(session.status, "completed")
        self.assertEqual([m for m, _ in session.evidence.calls], ["start", "mark", "stop"])
        self.assertFalse(session.evidence.calls[-1][1]["partial"])

    async def test_unavailable_recording_is_reported_without_faking_task_failure(self):
        session = await self.create(); session.evidence = FakeEvidence(); session.evidence.available = False
        await session.task
        self.assertEqual(session.status, "completed")
        self.assertIn("unavailable", session.recording_error)

    async def test_stop_releases_input_before_waiting_for_video_finalization(self):
        FakeAgent.gate = threading.Event()
        session = await self.create(); await until(lambda: bool(session.agent.messages))
        class Evidence:
            async def stop(inner, **kwargs):
                self.assertTrue(any(m == "cancel" for m, _ in session.native.calls))
        session.evidence = Evidence()
        await session.stop(); FakeAgent.gate.set(); await session.task

    async def test_completion_does_not_allow_follow_up_before_input_release(self):
        session = await self.create()
        released = asyncio.Event(); finish = asyncio.Event()
        original = session.native.call
        async def call(method, **params):
            if method == "cancel":
                released.set(); await finish.wait()
            return await original(method, **params)
        session.native.call = call
        await released.wait()
        self.assertEqual(session.status, "running")
        with self.assertRaises(NativeError): await self.create()
        finish.set(); await session.task
        self.assertEqual(session.status, "completed")

    def test_bridge_rejects_remote_and_credential_bearing_urls(self):
        for value in ["https://127.0.0.1:1000", "http://example.com:1000", "http://127.0.0.1:1000/private", "http://user:pass@127.0.0.1:1000", "http://127.0.0.1:1000?x=1"]:
            with self.assertRaises(ValueError): NativeBridgeConfig(base_url=value, token="test")
        self.assertEqual(NativeBridgeConfig(base_url="http://127.0.0.1:1234/", token="test").base_url, "http://127.0.0.1:1234")

    def test_swipe_and_chord_keep_native_protocol_independent_of_claude(self):
        drag = ClaudeCUAction("d", "left_click_drag", start_coordinate=[1, 2], coordinate=[40, 50], duration=0.3)
        payload = action_payload(drag, WINDOW)
        self.assertEqual(payload["start_coordinate"], [1, 2]); self.assertEqual(payload["duration"], 0.3)
        chord = ClaudeCUAction("k", "key", keys=["CMD+Shift+A"])
        self.assertEqual(action_payload(chord, WINDOW)["keys"], ["CMD", "Shift", "A"])

    def test_freeform_tools_do_not_require_suite_completion(self):
        agent = PlaygroundAgent.__new__(PlaygroundAgent)
        agent.display_width = 200; agent.display_height = 100
        buffer = BytesIO(); Image.new("RGB", (400, 200)).save(buffer, format="PNG")
        agent._configure_screenshot_space(buffer.getvalue())
        names = [tool["name"] for tool in agent.tools]
        self.assertIn("computer", names); self.assertIn("swipe", names)
        self.assertNotIn("complete_test_execution", names)
        self.assertEqual(agent._to_logical_coordinate([200, 100]), [100, 50])
