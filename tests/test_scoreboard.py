import tempfile
import unittest
from pathlib import Path

import duckdb

from light_labs.evals import scoreboard

MARTS = """
CREATE SCHEMA marts;
CREATE TABLE marts.mart_weapon_status AS SELECT * FROM (VALUES
    ('reply-draft', 'mega-man', 'ollama:llama3.1:8b', 0.951, 0.976, 0.024, 0.9, 0.05, TRUE,
        TIMESTAMP '2026-10-12 20:19:00'),
    ('dbt|model', 'proto', 'ollama:qwen2.5-coder:7b', 0.485, 0.970, 0.485, 0.9, 0.05, FALSE,
        TIMESTAMP '2026-10-12 19:17:00')
) t(stage, local_role, local_brain, local_fixture_pass_rate, cloud_fixture_pass_rate,
    fixture_rate_gap, bar_min_fixture_rate, bar_max_gap, is_weapon_earned, local_started_at);
CREATE TABLE marts.mart_autonomy_status AS SELECT * FROM (VALUES
    ('rush', 'comment', 30, 30, 0.7333, 0, 22, FALSE)
) t(robot, kind, decision_count, window_size, unedited_rate, rejected_count,
    escalated_count, is_ready_to_skip_approval);
CREATE TABLE marts.mart_claude_task_weekly AS SELECT * FROM (VALUES
    (DATE '2026-11-23', 'git', TRUE, 100, 2000.0), (DATE '2026-11-23', 'edit', FALSE, 300, 6000.0),
    (DATE '2026-11-23', 'scripted', FALSE, 100, 2000.0)
) t(week_start, task_type, is_deterministic, call_count, output_tokens);
CREATE TABLE marts.mart_run_health AS SELECT * FROM (VALUES
    ('mail-keep', TIMESTAMP '2026-10-26 14:03:00', 'completed', 588, 588, 12.4)
) t(stage, started_at, outcome, done_samples, total_samples, duration_minutes);
"""


class ScoreboardTest(unittest.TestCase):
    def build(self, sql):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "lab.duckdb"
        with duckdb.connect(str(db)) as con:
            con.execute(sql)
        return db

    def test_the_page_carries_the_marts_numbers(self):
        text = scoreboard.markdown(scoreboard.report(self.build(MARTS)))
        self.assertIn("1 of 2 stages run on a local model.", text)
        self.assertIn(
            "| reply-draft | mega-man (llama3.1:8b) | 0.95 | 0.98 | 0.02 "
            "| 0.90, gap ≤ 0.05 | yes | Oct 12 |",
            text,
        )
        self.assertIn("| dbt\\|model | proto (qwen2.5-coder:7b) | 0.48 |", text)
        self.assertIn("| rush | comment | 30 of 30 | 73% | 0 | 22 | no |", text)
        self.assertIn("| Nov 23 | 500 | 20% | 10,000 | 20% | 20% |", text)
        self.assertIn("| Nov 23 | 20% | 0% | 0% | 0% | 0% | 0% |", text)
        self.assertIn("| mail-keep | Oct 26 | completed | 588/588 | 12 |", text)
        self.assertIn("Last fight Oct 26, ", text)

    def test_a_mart_not_built_yet_gets_a_line_and_none_at_all_is_an_error(self):
        text = scoreboard.markdown(scoreboard.report(self.build(MARTS)))
        self.assertIn("## Calibration\n\nNot built yet (`just analytics`).", text)
        with self.assertRaises(scoreboard.Unavailable):
            scoreboard.report(self.build("CREATE SCHEMA marts;"))


if __name__ == "__main__":
    unittest.main()
