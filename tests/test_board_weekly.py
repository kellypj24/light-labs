import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from light_labs.agents.rush import weekly
from light_labs.core import gate


class Brain:
    def __init__(self, answer=None):
        self.answer, self.seen = answer, None

    def think(self, system, user, **_):
        self.seen = user
        if self.answer is None:
            raise RuntimeError("signed out")
        return self.answer


def task(title, updated, created="2026-01-01T00:00:00.000Z", comments=(), **more):
    return {"title": title, "status": "doing", "createdBy": "devin", "createdAt": created,
            "updatedAt": updated, "comments": list(comments), **more}  # fmt: skip


SAT = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)  # Saturday morning in New York
IN, OUT = "2026-12-02T10:00:00.000Z", "2026-11-20T10:00:00.000Z"
TASKS = [
    task("New thing", IN, created=IN, description="what it is"),
    task("Old thing", OUT, comments=[{"author": "muse", "at": OUT, "text": "PJ should see"}]),
    task("The epic", IN, id="e1", kind="epic", description="a line of work"),
    task(
        "Busy thing",
        IN,
        completedAt=IN,
        parentTaskId="e1",
        description="a busy thing",
        comments=[
            {"author": "muse", "at": IN, "text": "status: secret routine detail"},
            {"author": "muse", "at": IN, "text": "Rush, can PJ look at this?"},
            {"author": "ketan", "at": IN, "text": "approved"},
            {"author": "pj_agent", "at": IN, "text": "PJ will follow up"},
        ],
    ),
]


class WeeklyTest(unittest.TestCase):
    def test_due_is_the_last_friday_three_pm_new_york(self):
        self.assertEqual(weekly.due(SAT).isoformat(), "2026-12-04T15:00:00-05:00")
        before = datetime(2026, 12, 4, 19, 59, tzinfo=UTC)  # Friday 14:59
        self.assertEqual(weekly.due(before).isoformat(), "2026-11-27T15:00:00-05:00")

    def test_facts_hold_the_week_and_only_the_comments_allowed(self):
        brain = Brain("## Worth knowing\n- New thing opened.")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "agent-net" / "week.md"
            self.assertTrue(weekly.write(out, TASKS, brain, SAT))
            text = out.read_text()
            self.assertTrue(weekly.fresh(out, SAT))
            self.assertFalse(weekly.fresh(out, datetime(2026, 12, 11, 21, 0, tzinfo=UTC)))
        self.assertIn("New thing [task, doing, by devin]: what it is", brain.seen)
        self.assertIn("- Busy thing: (part of: The epic) a busy thing", brain.seen)
        self.assertIn("- The epic [doing]: a line of work", brain.seen)
        self.assertIn("<reader>\nPJ is a data engineer", brain.seen)
        self.assertIn("muse on Busy thing: Rush, can PJ look at this?", brain.seen)
        self.assertIn("ketan on Busy thing: approved", brain.seen)
        for absent in ("Old thing", "secret routine detail", "PJ will follow up"):
            self.assertNotIn(absent, brain.seen)
        self.assertIn("# Agent Net: week to Fri Dec 4", text)
        self.assertIn("3 tasks touched, 1 opened, 1 finished, 4 comments (muse 2,", text)

    def test_a_failed_summary_writes_counts_and_is_tried_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "week.md"
            self.assertFalse(weekly.write(out, TASKS, Brain(), SAT))
            self.assertIn("No summary this run (RuntimeError: signed out).", out.read_text())
            self.assertFalse(weekly.fresh(out, SAT))

    def test_the_gate_knows_the_source(self):
        self.assertEqual(gate.carries(weekly.SOURCE), {"board"})


if __name__ == "__main__":
    unittest.main()
