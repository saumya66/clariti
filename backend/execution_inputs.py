"""Build execution instructions without dropping supplied setup or test data."""


def build_execution_goal(test_case: dict, operator_answers: list[str]) -> str:
    goal = f"""PRIMARY TEST:
{test_case.get('title', 'Unknown Test')}

Goal: {test_case.get('goal', 'N/A')}

Description and setup: {test_case.get('description') or 'Not provided'}

Expected result: {test_case.get('expected_result', 'N/A')}"""
    if operator_answers:
        goal += (
            "\n\nOPERATOR ANSWERS FROM THIS SUITE:\n"
            "Reuse these supplied values when relevant to the current test. "
            "They do not change the primary test or its expected result.\n"
            + "\n".join(f"- {answer}" for answer in operator_answers)
        )
    return goal
