import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from light_labs.agents.roll import watch

WATCH = ({"id": "ADV-1", "topic": "https://vendor.example/t/1", "repo": "pj/de", "lift": 9},)
DAY0 = datetime(2026, 12, 14, tzinfo=UTC)


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.version, self.lift, self.fetched = 8, "OPEN", 0

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, topic):
        self.fetched += 1
        if self.version is None:
            raise OSError("down")
        return {"version": self.version, "updated": f"2026-12-{self.version + 3}",
                "title": f"ADV-1 (edit {self.version})", "text": "Investigation continues. " * 40}  # fmt: skip

    def check(self, day):
        return watch.check(self.home, DAY0 + timedelta(days=day), self.fetch,
                           lambda repo, number: self.lift, WATCH)  # fmt: skip

    def test_the_first_read_is_the_baseline_and_says_nothing(self):
        self.assertEqual(self.check(0), [])
        self.assertEqual(json.loads((self.home / "watch.json").read_text())["ADV-1"]["version"], 8)

    def test_read_once_a_week(self):
        self.check(0)
        self.version = 9
        self.assertEqual(self.check(6), [])
        self.assertEqual(self.fetched, 1)
        self.assertTrue(self.check(7))

    def test_a_change_is_texted_once_with_the_excerpt_and_the_lift_pr(self):
        self.check(0)
        self.version = 9
        lines = self.check(7)
        self.assertEqual(lines[0], "ADV-1 changed on 2026-12-12: ADV-1 (edit 9)")
        self.assertLessEqual(len(lines[1]), watch.EXCERPT + 5)
        self.assertIn("https://vendor.example/t/1", lines[2])
        self.assertIn("merge pj/de#9", lines[3])
        self.assertEqual(self.check(14), [])

    def test_unchanged_for_four_weeks_is_a_reminder(self):
        self.check(0)
        self.assertEqual([self.check(d) for d in (7, 14, 21)], [[], [], []])
        self.assertIn("no change since 2026-12-11", self.check(28)[0])
        self.assertEqual(self.check(35), [])

    def test_a_failed_fetch_is_tried_on_the_next_run(self):
        self.check(0)
        self.version = None
        self.assertEqual(self.check(7), [])
        self.version = 9
        self.assertTrue(self.check(8))

    def test_the_watch_ends_when_the_lift_pr_lands(self):
        self.check(0)
        self.lift, self.version = "MERGED", 9
        self.assertEqual(self.check(7), [])
        self.lift = "OPEN"
        self.assertEqual(self.check(14), [])  # over stays over
        self.assertEqual(self.fetched, 1)

    def test_a_closed_lift_pr_is_said_once(self):
        self.check(0)
        self.lift = "CLOSED"
        self.assertIn("closed unmerged", self.check(7)[0])
        self.assertEqual(self.check(14), [])

    def test_gh_not_answering_keeps_the_watch_going(self):
        self.check(0)
        self.lift, self.version = None, 9
        self.assertTrue(self.check(7))


if __name__ == "__main__":
    unittest.main()
