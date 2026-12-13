import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from light_labs.agents.guts_man import rebuild

HAS_DBT = importlib.util.find_spec("dbt") is not None

REFERENCE = """
SELECT run_id, contestant, COUNT(*) AS samples
FROM {{ ref('stg_eval_samples') }}
GROUP BY run_id, contestant
"""
TASK = {
    "repo": "light-labs", "target": "run_sample_counts", "layer": "marts",
    "category": "aggregate", "upstream": ["stg_eval_samples"],
    "task": "One row per run and contestant.\n\nColumns, with exactly these names:\n"
            "- run_id\n- contestant\n- samples",
    "task_hash": "t1", "reference": REFERENCE, "reference_hash": "r1",
}  # fmt: skip
WRONG = "SELECT run_id, contestant, 1 AS samples FROM {{ ref('stg_eval_samples') }}"


class Fake:
    """A brain that answers from a list, one per call."""

    def __init__(self, *answers):
        self.answers, self.asked, self.last = list(answers), [], {"latency_s": 0.1}

    def think(self, system, user, **kw):
        self.asked.append(user)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class PureTest(unittest.TestCase):
    def test_the_spec_prompt_cannot_change_under_its_version_number(self):
        self.assertEqual({1: "5c5e65e6c274"}[rebuild.SPEC], rebuild.spec_hash())

    def test_a_spec_may_not_carry_the_answer(self):
        ref = "SELECT run_id, contestant, COUNT(*) AS samples\nFROM {{ ref('stg_eval_samples') }}"
        self.assertEqual(
            rebuild.leaks("One row per run and contestant; count its samples.", ref), ""
        )
        self.assertIn("code block", rebuild.leaks("```sql\nx\n```", ref))
        self.assertIn("SELECT", rebuild.leaks("Use select run_id from the samples model", ref))
        self.assertIn(
            "a line of", rebuild.leaks("Write: SELECT run_id, contestant, COUNT(*) AS samples", ref)
        )

    def test_a_spec_is_asked_for_twice_then_recorded_as_refused(self):
        task = TASK | {"base": TASK["task"]}
        up = [{"name": "stg_eval_samples", "description": "", "columns": []}]
        good = rebuild.write_spec(task, Fake("```sql\nx\n```", "Count the samples per run."), up)
        self.assertEqual((good["spec"], len(good["rejected"])), ("Count the samples per run.", 1))
        self.assertEqual((good["version"], good["brain"]), (rebuild.SPEC, "claude:sonnet"))
        bad = rebuild.write_spec(task, Fake("{{ x }}", "{{ y }}"), up)
        self.assertEqual((bad["spec"], bad["hash"], len(bad["rejected"])), (None, None, 2))

    def test_a_spec_is_owed_when_sonnets_sql_failed_and_none_was_asked_for(self):
        def rec(target, *rungs, spec=None):
            return {"target": target, "reference_hash": "r1", "spec": spec, "rungs": [
                {"brain": b, "passed": ok, **({"flags": {}} if ok is not None else {"error": "x"})}
                for b, ok in rungs]}  # fmt: skip

        every = [{"target": t, "reference_hash": "r1"} for t in "abcde"]
        done = [
            rec("a", ("ollama:a", False), ("claude:haiku", False), ("claude:sonnet", False), ("claude:opus", True)),
            rec("b", ("ollama:a", False), ("claude:haiku", False), ("claude:sonnet", True)),
            rec("c", ("ollama:a", False)),  # capped
            rec("d", ("ollama:a", False), ("claude:sonnet", None)),  # sonnet unreachable
            rec("e", ("ollama:a", False), ("claude:sonnet", False), spec="s1"),
        ]  # fmt: skip
        self.assertEqual([t["target"] for t in rebuild.needs_spec(every, done, {})], ["a"])
        self.assertEqual(rebuild.needs_spec(every, done, {("a", "r1"): {}}), [])

    def test_the_prompt_cannot_change_under_its_version_number(self):
        hashes = {1: "f0a5570c96eb"}
        self.assertEqual(
            rebuild.prompt_hash(), hashes.get(rebuild.PROMPT),
            "Guts Man's persona, skills, model_prompt or RETRY changed: bump rebuild.PROMPT "
            "and add its hash here",
        )  # fmt: skip

    def test_category_is_the_hardest_thing_the_sql_does(self):
        self.assertEqual(rebuild.category("SELECT a FROM x WHERE b"), "select")
        self.assertEqual(rebuild.category("SELECT a FROM x GROUP BY a"), "aggregate")
        self.assertEqual(rebuild.category("SELECT a FROM x JOIN y USING (a) GROUP BY a"), "join")
        self.assertEqual(
            rebuild.category("SELECT ROW_NUMBER() OVER (ORDER BY a) FROM x JOIN y"), "window"
        )
        self.assertEqual(rebuild.category("SELECT UNNEST(FROM_JSON(c, '[]')) FROM x"), "json")
        self.assertEqual(rebuild.category("SELECT a FROM x -- no join here"), "select")

    def test_a_task_is_done_until_the_brain_prompt_text_or_reference_changes(self):
        rec = {"local": "ollama:a", "prompt": rebuild.PROMPT, "harness": rebuild.HARNESS,
               "target": TASK["target"], "task_hash": "t1", "reference_hash": "r1"}  # fmt: skip
        self.assertEqual(rebuild.todo([TASK], [rec], "ollama:a"), [])
        self.assertEqual(rebuild.todo([TASK], [rec], "ollama:b"), [TASK])
        self.assertEqual(rebuild.todo([TASK], [rec | {"prompt": 0}], "ollama:a"), [TASK])
        self.assertEqual(
            rebuild.todo([TASK | {"reference_hash": "r2"}], [rec], "ollama:a")[0]["reference_hash"],
            "r2",
        )
        self.assertEqual(rebuild.todo([TASK], [rec], "ollama:a", only=[TASK["target"]]), [TASK])

    def test_a_capped_task_comes_back_after_the_fresh_ones_until_it_has_climbed(self):
        rec = {"local": "ollama:a", "prompt": rebuild.PROMPT, "harness": rebuild.HARNESS,
               "target": "b", "task_hash": "t1", "reference_hash": "r1", "capped": True}  # fmt: skip
        b, c = ({"target": t, "task_hash": "t1", "reference_hash": "r1"} for t in "bc")
        self.assertEqual(rebuild.todo([b, c], [rec], "ollama:a"), [c, b])
        self.assertEqual(rebuild.todo([b, c], [rec, rec | {"capped": False}], "ollama:a"), [c])

    def test_an_error_goes_up_without_quoted_values(self):
        note = 'Conversion Error: Could not convert string \'pj kelly\' to INT32 in "marts"."x"'
        self.assertEqual(
            rebuild.scrub(note),
            'Conversion Error: Could not convert string \'…\' to INT32 in "marts"."x"',
        )

    def test_scorecard_counts_the_latest_record_per_task(self):
        base = {"local": "ollama:a", "prompt": 1, "category": "join", "capped": False}
        recs = [
            base | {"target": "x", "settled": None},
            base | {"target": "x", "settled": "ollama:a"},  # run again: the later one counts
            base | {"target": "y", "settled": "claude:sonnet"},
            base | {"target": "z", "settled": None},
            base | {"target": "w", "settled": None, "capped": True},
        ]
        self.assertEqual(
            rebuild.scorecard(recs),
            {("ollama:a", 1): {"join": {"n": 4, "alone": 1, "settled": {"claude:sonnet": 1},
                                        "unsolved": 1, "capped": 1, "spec": 0}}},
        )  # fmt: skip


@unittest.skipUnless(HAS_DBT, "needs the analytics group")
class RebuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from light_labs.evals import dbt_model

        cls.db = dbt_model.prepare()  # the synthetic eval database

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def rebuild(self, local, claude=None, **kw):
        self.claude = claude or Fake()
        return rebuild.rebuild(
            TASK, local, "ollama:a", lambda m: self.claude, self.db, self.work, **kw
        )

    def test_a_pass_needs_no_claude_call(self):
        rec = self.rebuild(Fake(f"```sql\n{REFERENCE}\n```"))
        self.assertTrue(rec["passed"])
        self.assertEqual(
            (rec["settled"], len(rec["rungs"]), self.claude.asked), ("ollama:a", 1, [])
        )
        self.assertEqual(
            rec["rungs"][0]["flags"],
            dict.fromkeys(("sql", "refs", "builds", "columns", "rows"), True),
        )
        self.assertGreater(rec["reference_rows"], 0)
        self.assertEqual((rec["prompt"], rec["prompt_hash"], rec["harness"]),
                         (rebuild.PROMPT, rebuild.prompt_hash(), rebuild.HARNESS))  # fmt: skip

    def test_his_model_is_unloaded_before_each_build(self):
        class Loaded(Fake):
            unloads = 0

            def unload(self):
                self.unloads += 1

        local = Loaded(WRONG)
        self.rebuild(local, escalate=False)
        self.assertEqual(local.unloads, 1)

    def test_a_fail_climbs_with_the_attempt_and_why_it_failed(self):
        claude = Fake("SELECT nope FROM {{ ref('stg_eval_samples') }}", REFERENCE)
        rec = self.rebuild(Fake(WRONG), claude)
        self.assertEqual(
            [r["brain"] for r in rec["rungs"]], ["ollama:a", "claude:haiku", "claude:sonnet"]
        )
        self.assertEqual([r["passed"] for r in rec["rungs"]], [False, False, True])
        self.assertEqual(rec["settled"], "claude:sonnet")
        self.assertEqual(rec["rungs"][0]["flags"]["rows"], False)
        self.assertIn("rows differ", rec["rungs"][0]["note"])
        self.assertIn(WRONG, claude.asked[0])  # haiku reads his attempt
        self.assertIn("rows differ", claude.asked[0])
        self.assertIn("SELECT nope", claude.asked[1])  # sonnet reads haiku's
        self.assertFalse(rec["rungs"][1]["flags"]["builds"])

    def test_a_candidate_may_not_read_the_model_it_rebuilds(self):
        cheat = "SELECT * FROM {{ ref('run_sample_counts') }}"
        rec = self.rebuild(Fake(cheat), escalate=False)
        self.assertEqual(rec["rungs"][0]["flags"]["refs"], False)
        self.assertIn("outside the task's upstream", rec["rungs"][0]["note"])
        self.assertEqual((rec["passed"], rec["capped"], len(rec["rungs"])), (False, True, 1))
        by_schema = self.rebuild(Fake("SELECT * FROM marts.run_sample_counts"), escalate=False)
        self.assertFalse(by_schema["rungs"][0]["flags"]["refs"])

    def test_a_rung_claude_could_not_answer_is_recorded_and_the_climb_goes_on(self):
        claude = Fake(RuntimeError("claude -p failed: not logged in"), REFERENCE)
        rec = self.rebuild(Fake(WRONG), claude)
        self.assertEqual(rec["rungs"][1]["error"], "claude -p failed: not logged in")
        self.assertEqual(rec["settled"], "claude:sonnet")
        self.assertIn(WRONG, claude.asked[1])  # sonnet reads the last attempt with SQL

    def test_a_model_that_differs_built_twice_is_not_a_task(self):
        unstable = TASK | {
            "reference": "SELECT run_id, RANDOM() AS samples FROM {{ ref('stg_eval_samples') }}"
        }
        local = Fake(REFERENCE)
        with self.assertRaisesRegex(RuntimeError, "does not match itself built twice"):
            rebuild.rebuild(unstable, local, "ollama:a", lambda m: Fake(), self.db, self.work)
        self.assertEqual(local.asked, [])  # no model is asked

    def test_nobody_passing_is_unsolved(self):
        rec = self.rebuild(Fake(WRONG), Fake(WRONG, WRONG, WRONG))
        self.assertEqual((rec["passed"], rec["settled"], rec["capped"], len(rec["rungs"])),
                         (False, None, False, 4))  # fmt: skip

    def test_the_oracle_passes_and_records_nothing(self):
        oracle = rebuild.Oracle()
        oracle.task = TASK
        rec = rebuild.rebuild(TASK, oracle, "oracle", None, self.db, self.work)
        self.assertTrue(rec["passed"])

    def test_a_run_appends_records_and_spends_at_most_its_escalations(self):
        project = self.work / "analytics"
        models = project / "models" / "intermediate"
        models.mkdir(parents=True)
        (project / "models" / "marts").mkdir()
        # Two models the eval database has built with rows, with their real SQL.
        from light_labs.evals import dbt_model

        for name in ("int_eval_fixtures_scored", "int_eval_checks_unnested"):
            src = dbt_model.PROJECT / "models" / "intermediate"
            (models / f"{name}.sql").write_text((src / f"{name}.sql").read_text())
            (models / f"{name}.yml").write_text((src / f"{name}.yml").read_text())
        every, _ = rebuild.tasks(self.db, project)
        self.assertEqual(
            [t["target"] for t in every], ["int_eval_checks_unnested", "int_eval_fixtures_scored"]
        )
        self.assertIn("Columns, with exactly these names:\n- ", every[0]["task"])
        record = self.work / "out" / "rebuilds.jsonl"
        local, claude = Fake(WRONG, WRONG), Fake(WRONG, WRONG, WRONG)
        recs, _ = rebuild.run(local, "ollama:a", lambda m: claude, self.db, escalations=1,
                              record=record, project=project)  # fmt: skip
        self.assertEqual([(r["capped"], len(r["rungs"])) for r in recs], [(False, 4), (True, 1)])
        self.assertEqual(len([json.loads(x) for x in record.read_text().splitlines()]), 2)
        # The capped one comes back and climbs; the unsolved one is done.
        recs, _ = rebuild.run(Fake(WRONG), "ollama:a", lambda m: Fake(every[1]["reference"]),
                              self.db, record=record, project=project)  # fmt: skip
        self.assertEqual(
            [(r["target"], r["capped"], r["settled"]) for r in recs],
            [("int_eval_fixtures_scored", False, "claude:haiku")],
        )
        # Both are on record under this brain and PROMPT: nothing left to do.
        self.assertEqual(
            rebuild.run(Fake(), "ollama:a", None, self.db, record=record, project=project)[0], []
        )
        # The one nobody settled gets a spec; the capped one does not. It is a new task.
        writer = Fake("Unnest each sample's checks, one row per check.")
        rebuild.run(Fake(), "ollama:a", None, self.db, record=record, project=project,
                    spec_brain=lambda: writer)  # fmt: skip
        held = rebuild.specs(record.parent / "specs.jsonl")
        self.assertEqual([k[0] for k in held], ["int_eval_checks_unnested"])
        self.assertIn(every[0]["reference"].strip(), writer.asked[0])
        again, _ = rebuild.tasks(self.db, project, held)
        self.assertTrue(
            again[0]["task"].endswith(
                "How it is built:\nUnnest each sample's checks, one row per check."
            )
        )
        self.assertEqual((again[0]["base"], again[1]["spec"]), (every[0]["task"], None))
        fresh = rebuild.todo(again, rebuild.records(record), "ollama:a")
        self.assertEqual([t["target"] for t in fresh], ["int_eval_checks_unnested"])
        recs, _ = rebuild.run(Fake(every[0]["reference"]), "ollama:a", None, self.db, record=record,
                              project=project, spec_brain=lambda: writer)  # fmt: skip
        self.assertEqual(
            (recs[0]["spec"], recs[0]["passed"]),
            (held[("int_eval_checks_unnested", every[0]["reference_hash"])]["hash"], True),
        )
        self.assertEqual(len(writer.asked), 1)  # no second spec for it


if __name__ == "__main__":
    unittest.main()
