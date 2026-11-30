"""Regression coverage for the empty user messages seen in the SauceDemo pilot."""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

# Load this module without importing agents/__init__ and unrelated UI agents.
SPEC = importlib.util.spec_from_file_location(
    "claude_step_agent", Path(__file__).resolve().parents[1] / "agents/claude_computer_use_agent.py"
)
agent_module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = agent_module
SPEC.loader.exec_module(agent_module)


class StepMessageTests(unittest.TestCase):
    def setUp(self):
        self.agent = agent_module.ClaudeComputerUseAgent.__new__(agent_module.ClaudeComputerUseAgent)
        self.agent.messages = []
        self.agent._pending_guidance = None
        self.agent.screenshot_width = 500
        self.agent.screenshot_height = 500
        self.agent._call = Mock(return_value="continued")
        self.resize = patch.object(agent_module, "resize_screenshot", return_value="screen")
        self.resize.start()
        self.addCleanup(self.resize.stop)

    def test_no_actions_sends_observation_instead_of_empty_message(self):
        self.assertEqual(self.agent.step([], b"image"), "continued")
        message = self.agent.messages[-1]
        self.assertEqual(message["role"], "user")
        self.assertEqual([b["type"] for b in message["content"]], ["text", "image"])
        self.assertIn("No computer actions were executed", message["content"][0]["text"])
        self.assertEqual(message["content"][1]["source"]["data"], "screen")

    def test_no_actions_keeps_screenshot_and_operator_guidance(self):
        self.agent.inject_guidance("Use the supplied test account")
        self.agent.step([], b"image")
        content = self.agent.messages[-1]["content"]
        self.assertEqual([b["type"] for b in content], ["text", "image", "text"])
        self.assertIn("[OPERATOR-MSG]", content[-1]["text"])
        self.assertIsNone(self.agent._pending_guidance)

    def test_action_results_keep_ids_and_error_semantics(self):
        self.agent.step(["ok", "blocked"], b"image", {"blocked": "Value is missing"})
        ok, blocked = self.agent.messages[-1]["content"]
        self.assertEqual(ok["tool_use_id"], "ok")
        self.assertEqual(ok["content"][0]["type"], "image")
        self.assertEqual(blocked["tool_use_id"], "blocked")
        self.assertTrue(blocked["is_error"])
        self.assertEqual(blocked["content"], [{"type": "text", "text": "Value is missing"}])

    def test_swipe_tool_parses_screenshot_coordinates_and_speed(self):
        agent = self.agent
        agent.display_width, agent.display_height = 350, 800
        agent.screenshot_width, agent.screenshot_height = 700, 1600
        agent._api_call_count = 0
        agent.model = "test-model"
        agent.system_prompt = "test"
        agent.tools = [agent_module.SWIPE_TOOL]
        agent.client = Mock()
        agent.client.beta.messages.create.return_value = SimpleNamespace(
            stop_reason="tool_use", content=[SimpleNamespace(
                type="tool_use", name="swipe", id="swipe1",
                input={"start_coordinate": [600, 400], "coordinate": [100, 400], "duration_seconds": 0.2},
            )],
        )
        with patch.object(agent_module, "_debug_messages_enabled", return_value=False), patch.object(agent_module, "record_anthropic_response"):
            response = agent_module.ClaudeComputerUseAgent._call(agent)
        action = response.actions[0]
        self.assertEqual(action.action, "left_click_drag")
        self.assertEqual(action.start_coordinate, [300, 200])
        self.assertEqual(action.coordinate, [50, 200])
        self.assertEqual(action.duration, 0.2)


if __name__ == "__main__":
    unittest.main()
