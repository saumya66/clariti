"""Exercise the real action handler without loading the desktop server."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call


class ClaudeDragTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text())
        handler = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "execute_claude_action")
        self.mouse = Mock()
        namespace = {"pyautogui": self.mouse, "time": Mock()}
        exec(compile(ast.Module(body=[handler], type_ignores=[]), "main.py", "exec"), namespace)
        self.execute = namespace["execute_claude_action"]
        self.window = SimpleNamespace(bounds=SimpleNamespace(left=100, top=-500, width=350, height=800))

    def action(self, start, end):
        return SimpleNamespace(action="left_click_drag", start_coordinate=start,
                               coordinate=end, end_coordinate=None)

    def test_horizontal_drag_executes_press_move_release(self):
        result = self.execute(self.action([300, 200], [50, 200]), self.window)
        self.assertEqual(self.mouse.mock_calls, [
            call.moveTo(400, -300, duration=0.2), call.mouseDown(button="left"),
            call.moveTo(150, -300, duration=0.4), call.mouseUp(button="left"),
        ])
        self.assertEqual(result, {"coordinates": [150, -300], "from": [400, -300], "to": [150, -300], "duration_seconds": 0.4})

    def test_vertical_drag_uses_same_execution_path(self):
        self.execute(self.action([100, 600], [100, 100]), self.window)
        self.mouse.moveTo.assert_any_call(200, -400, duration=0.4)

    def test_invalid_coordinates_raise_before_mouse_input(self):
        for start, end in [(None, [1, 2]), ([1, 2], None), ([1], [1, 2]),
                           ([1, 2], [350, 2]), ([1, 2], [-1, 2]), ([1, 2], ["x", 2])]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                self.execute(self.action(start, end), self.window)
        self.assertEqual(self.mouse.mock_calls, [])

    def test_failed_movement_releases_mouse_and_propagates_error(self):
        self.mouse.moveTo.side_effect = [None, RuntimeError("movement failed")]
        with self.assertRaisesRegex(RuntimeError, "movement failed"):
            self.execute(self.action([300, 200], [50, 200]), self.window)
        self.mouse.mouseUp.assert_called_once_with(button="left")

    def test_fast_flick_uses_requested_duration(self):
        action = self.action([300, 200], [50, 200])
        action.duration = 0.2
        result = self.execute(action, self.window)
        self.mouse.moveTo.assert_any_call(150, -300, duration=0.2)
        self.assertEqual(result["duration_seconds"], 0.2)

    def test_invalid_duration_and_zero_distance_do_not_send_input(self):
        for duration in [0, -1, 2, True, "fast", float("nan")]:
            action = self.action([300, 200], [50, 200])
            action.duration = duration
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                self.execute(action, self.window)
        with self.assertRaises(ValueError):
            self.execute(self.action([100, 100], [100, 100]), self.window)
        self.assertEqual(self.mouse.mock_calls, [])


if __name__ == "__main__":
    unittest.main()
