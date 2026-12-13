import unittest

from light_labs import cli, config
from light_labs.agents import roll


class RosterTest(unittest.TestCase):
    def test_an_env_model_that_differs_from_dln_json_is_reported(self):
        robot = {"name": "Rush", "model": "ollama:llama3.1:8b"}
        self.assertEqual(cli.model_overrides(robot, {}), [])
        # The same model with or without the ollama: prefix is no override.
        self.assertEqual(cli.model_overrides(robot, {"RUSH_MAIL_MODEL": "llama3.1:8b"}), [])
        self.assertEqual(
            cli.model_overrides(robot, {"RUSH_MAIL_MODEL": "qwen2.5:14b", "ROLL_MODEL": "x"}),
            [("RUSH_MAIL_MODEL", "qwen2.5:14b")],
        )

    def test_every_robot_with_a_model_setting_is_in_dln_json(self):
        names = {r["name"] for r in config.roster()}
        self.assertLessEqual(set(cli.MODEL_ENV), names)

    def test_rolls_chores_brain_is_a_model_dln_json_or_the_env_names(self):
        # No literal fallback: with the env unset it is Roll's model in dln.json.
        import os

        want = os.environ.get("ROLL_CHORES_BRAIN", config.robot("Roll")["model"])
        self.assertEqual(roll.CHORES_BRAIN, want)


if __name__ == "__main__":
    unittest.main()
