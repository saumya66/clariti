import unittest

from execution_inputs import build_execution_goal


class ExecutionInputsTests(unittest.TestCase):
    def test_preserves_credentials_and_setup_in_saved_description(self):
        goal = build_execution_goal({
            "title": "Login", "goal": "Authenticate",
            "description": "Use standard_user / secret_sauce from the login page.",
            "expected_result": "Inventory is visible",
        }, [])
        self.assertIn("standard_user / secret_sauce", goal)
        self.assertIn("from the login page", goal)
        self.assertIn("Inventory is visible", goal)

    def test_later_test_receives_supplied_values_without_changing_assertion(self):
        answers = ["Use standard_user with secret_sauce", "Jane Doe, 560001"]
        goal = build_execution_goal({
            "title": "Missing postal code", "expected_result": "Postal code required",
        }, answers)
        for answer in answers:
            self.assertIn(answer, goal)
        self.assertIn("They do not change the primary test", goal)
        self.assertIn("Postal code required", goal)
        self.assertEqual(len(answers), 2)

    def test_fresh_suite_does_not_inherit_another_suites_answers(self):
        build_execution_goal({}, ["a private test value"])
        self.assertNotIn("a private test value", build_execution_goal({}, []))


if __name__ == "__main__":
    unittest.main()
