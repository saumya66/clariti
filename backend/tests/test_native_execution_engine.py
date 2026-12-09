import asyncio
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from computer_use.native import NativeError
from execution_engine import NativeExecutionEngine, previews, get_preview
from tests.test_computer_use import FakeNative, FakeAgent, WINDOW
from tests.test_local_evidence import FakeEvidence
from agents.claude_computer_use_agent import ClaudeCUAction


class Native(FakeNative):
    async def call(self, method, **params):
        if method == "windows":
            return [WINDOW.copy()]
        return await super().call(method, **params)


class Agent(FakeAgent):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.system_prompt = kwargs.get("system_prompt", "")
        self.model = "fixture"

    def _configure_screenshot_space(self, image):
        self.configured_image = image

    def remember_operator_inputs(self, values):
        pass


class NativeEngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeAgent.responses = None
        FakeAgent.gate = None
        self.engine = NativeExecutionEngine(None, "fixture", self.control, native_factory=Native)
        self.controls = []
        await self.engine.resolve(WINDOW["title"])

    async def control(self, command):
        self.controls.append(command)

    async def asyncTearDown(self):
        await self.engine.close()
        previews.clear()

    async def test_preview_cannot_replace_the_agent_observation(self):
        await self.engine.open()
        agent = Agent()
        await self.engine.capture(agent)
        original = self.engine.observation
        self.engine.native.frame = {**original, "window": {**WINDOW, "id": "new-dialog"}}
        self.engine._preview_time = 0
        snapshot = await self.engine.snapshot()
        self.assertEqual(snapshot["frame"]["window"]["id"], "new-dialog")
        await self.engine.perform(ClaudeCUAction("tap", "left_click", coordinate=[3, 4]))
        payload = next(params for method, params in self.engine.native.calls if method == "perform")
        self.assertEqual(payload["window_id"], WINDOW["id"])
        self.assertEqual(payload["window_bounds"], WINDOW["bounds"])
        self.assertEqual((agent.display_width, agent.display_height), (200, 100))

    async def test_stop_refuses_late_actions_and_releases_input(self):
        await self.engine.open()
        await self.engine.capture(Agent())
        await self.engine.cancel()
        with self.assertRaises(NativeError):
            await self.engine.perform(ClaudeCUAction("late", "left_click", coordinate=[1, 1]))
        self.assertFalse(any(method == "perform" for method, _ in self.engine.native.calls))
        self.assertTrue(any(method == "cancel" for method, _ in self.engine.native.calls))

    async def test_preview_token_is_separate_and_checked(self):
        await self.engine.open()
        with self.assertRaises(NativeError):
            get_preview(self.engine.id, "wrong")
        self.assertIs(get_preview(self.engine.id, self.engine.token), self.engine)
        await self.engine.control("pause")
        self.assertEqual(self.controls, ["pause"])

    async def test_disconnect_closes_native_input(self):
        async def source():
            yield 'data: {"event":"suite_start"}\n\n'
            await asyncio.Event().wait()
        stream = self.engine.wrap(source(), FakeEvidence())
        await anext(stream)
        await stream.aclose()
        self.assertTrue(self.engine.closed)
        self.assertTrue(self.engine.native.closed)
        self.assertEqual(self.engine.status, "stopped")

    async def test_capture_preflight_fails_before_starting_the_suite(self):
        original = self.engine.native.call
        async def unavailable(method, **params):
            if method == "observe":
                raise NativeError("capture_unavailable", "Emulator capture unavailable")
            return await original(method, **params)
        self.engine.native.call = unavailable
        started = False
        async def source():
            nonlocal started
            started = True
            yield 'data: {"event":"suite_start"}\n\n'
        events = [json.loads(message[6:]) async for message in self.engine.wrap(source(), FakeEvidence())]
        self.assertFalse(started, "Capture failure must not create a suite of false product failures")
        self.assertEqual(events, [{"event": "error", "message": "Emulator capture unavailable"}])
        self.assertTrue(self.engine.closed)
        self.assertTrue(self.engine.native.closed)
        self.assertTrue(any(method == "cancel" for method, _ in self.engine.native.calls))

    async def test_cancelled_run_must_finish_before_same_context_can_restart(self):
        await self.engine.open()
        await self.engine.cancel()
        other = NativeExecutionEngine(None, "fixture", self.control, native_factory=Native)
        await other.resolve(WINDOW["title"])
        try:
            with self.assertRaises(NativeError):
                await other.open()
            await self.engine.close()
            await other.open()
            self.assertTrue(other.bound)
        finally:
            await other.close()

    async def test_stale_abort_cannot_cancel_the_current_native_run(self):
        import main
        from unittest.mock import AsyncMock
        from types import SimpleNamespace
        await self.engine.open()
        self.engine.execution_id = "current-run"
        with self.assertRaises(main.HTTPException) as rejected:
            await main.abort_execution("fixture", SimpleNamespace(json=AsyncMock(return_value={"execution_id": "earlier-run"})))
        self.assertEqual(rejected.exception.status_code, 409)
        self.assertFalse(self.engine.cancelled)

    async def test_existing_production_harness_uses_native_without_foreground_calls(self):
        import main
        class Builder:
            def get_test_plan(self, context):
                return {"status": "approved", "test_cases": [{"id": "tc1", "title": "Fixture", "goal": "Click", "expected_result": "Observed"}]}
        def factory(*args):
            return NativeExecutionEngine(*args, native_factory=Native)
        with patch.object(main, "get_context_builder", return_value=Builder()), \
             patch.object(main, "cloud_is_configured", return_value=False), \
             patch.object(main, "NativeExecutionEngine", side_effect=factory), \
             patch.object(main, "ClaudeComputerUseAgent", Agent), \
             patch.object(main, "activate_window", side_effect=AssertionError("Foreground activation forbidden")), \
             patch.object(main, "capture_window", side_effect=AssertionError("Desktop capture forbidden")), \
             patch.object(main, "execute_claude_action", side_effect=AssertionError("PyAutoGUI forbidden")), \
             contextlib.redirect_stdout(io.StringIO()):
            request = main.ExecuteTestsRequest(window_title=WINDOW["title"], native_bridge={"base_url": "http://127.0.0.1:12345", "token": "fixture"})
            response = await main.execute_tests_stream("fixture", request)
            messages = [json.loads(chunk[6:]) async for chunk in response.body_iterator if chunk.startswith("data: ")]
            # Closing the real SSE wrapper must clear context state and release
            # ownership even before a test has started.
            interrupted = await main.execute_tests_stream("fixture", request)
            await anext(interrupted.body_iterator)
            main.pause_flags["fixture"] = True
            main.abort_flags["fixture"] = True
            await interrupted.body_iterator.aclose()
            self.assertNotIn("fixture", main.pause_flags)
            self.assertNotIn("fixture", main.abort_flags)
        self.assertEqual(next(m for m in messages if m["event"] == "test_complete")["status"], "passed")
        self.assertEqual(messages[-1]["event"], "suite_complete")
        self.assertIn("native_preview", messages[0])
        engine = next(engine for engine in previews.values() if any(method == "perform" for method, _ in engine.native.calls))
        self.assertTrue(any(method == "perform" for method, _ in engine.native.calls))
        self.assertTrue(engine.closed)

    async def test_production_preflight_failure_clears_pause_and_abort_state(self):
        import main
        class Builder:
            def get_test_plan(self, context):
                return {"status": "approved", "test_cases": [{"id": "tc1", "title": "Fixture"}]}
        class Unavailable(Native):
            async def call(self, method, **params):
                if method == "observe":
                    # Simulate controls requested while preflight was in flight.
                    main.pause_flags["fixture"] = True
                    main.abort_flags["fixture"] = True
                    raise NativeError("capture_unavailable", "No usable emulator image")
                return await super().call(method, **params)
        def factory(*args):
            return NativeExecutionEngine(*args, native_factory=Unavailable)
        with patch.object(main, "get_context_builder", return_value=Builder()), \
             patch.object(main, "cloud_is_configured", return_value=False), \
             patch.object(main, "NativeExecutionEngine", side_effect=factory), \
             patch.object(main, "ClaudeComputerUseAgent") as agent, \
             contextlib.redirect_stdout(io.StringIO()):
            request = main.ExecuteTestsRequest(window_title=WINDOW["title"], native_bridge={"base_url": "http://127.0.0.1:12345", "token": "fixture"})
            response = await main.execute_tests_stream("fixture", request)
            messages = [json.loads(chunk[6:]) async for chunk in response.body_iterator]
        self.assertEqual(messages, [{"event": "error", "message": "No usable emulator image"}])
        agent.assert_not_called()
        self.assertNotIn("fixture", main.pause_flags)
        self.assertNotIn("fixture", main.abort_flags)
        engine = next(iter(previews.values()))
        self.assertTrue(engine.closed)
        self.assertTrue(engine.native.closed)
