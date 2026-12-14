import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from light_labs.agents.roll import chores
from light_labs.core.store import Store
from light_labs.gitops import GitError

GREEN = [{"status": "COMPLETED", "conclusion": "SUCCESS"}]
RED = [{"status": "COMPLETED", "conclusion": "FAILURE"}]
GREEN_NAMED = [
    {"name": "test-t", "workflowName": "CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
    {"name": "test-u", "workflowName": "CI", "status": "COMPLETED", "conclusion": "SKIPPED"},
]


def pr(number, title, files=("orchestration/airflow/uv.lock",), checks=GREEN, head=None):
    return {
        "number": number,
        "title": title,
        "headRefName": f"dependabot/{number}",
        "headRefOid": head or f"sha{number}",
        "files": [{"path": f} for f in files],
        "statusCheckRollup": checks,
        "mergeable": "MERGEABLE",
        "body": "Bumps x.\n\nDependabot will resolve any conflicts with this PR",
    }


class FakeRepo:
    path = Path("/repo")

    def __init__(self, prs, states=None, main_files=()):
        self.prs, self.states, self.calls = prs, states or {}, []
        self.main_files, self.authors = list(main_files), ["dependabot[bot]"]
        self.runs = [{"name": "test", "status": "completed", "conclusion": "success"}]
        self.dependabot = None  # .github/dependabot.yml on main, as text

    def gh_json(self, *args):
        if args[:2] == ("repo", "view"):
            return {"nameWithOwner": "pj/de", "defaultBranchRef": {"name": "main"}}
        if args[0] == "api" and "/contents/.github/dependabot.yml" in args[1]:
            if self.dependabot is None:
                raise GitError("gh: Not Found (HTTP 404)")
            return {"content": base64.b64encode(self.dependabot.encode()).decode()}
        if args[0] == "api" and "/compare/" in args[1]:
            return {"files": [{"filename": f} for f in self.main_files]}
        if args[:2] == ("pr", "list"):
            return self.prs
        if args[0] == "api" and args[1].endswith("/check-runs"):
            return {"check_runs": self.runs}
        if args[:2] == ("pr", "view") and args[-1] == "mergeCommit":
            return {"mergeCommit": {"oid": f"m{args[2]}"}}
        if args[:2] == ("pr", "view") and args[-1] == "commits":
            return {"commits": [{"authors": [{"login": a}]} for a in self.authors]}
        if args[:2] == ("pr", "view"):
            return self.states[int(args[2])]
        raise AssertionError(args)

    def gh(self, *args, check=True):
        self.calls.append(args)
        return ""


class Brother:
    """Every rung answers `raw`, or its own entry in `by`; an exception there is raised."""

    def __init__(self, raw, by=None):
        self.raw, self.by, self.models = raw, by or {}, []

    def __call__(self, model):
        self.models.append(model)
        return self

    def think(self, system, user, **kw):
        raw = self.by.get(self.models[-1], self.raw)
        if isinstance(raw, Exception):
            raise raw
        return raw


class Roll:
    """A brain with probabilities: yes at `p`."""

    def __init__(self, p):
        self.p = p

    def choose(self, system, user, choices, num_ctx=None):
        return {"yes": self.p, "no": 1 - self.p}


PAUSED = """
updates:
  - package-ecosystem: uv
    directory: /tools
    ignore:
      - dependency-name: setuptools
        versions: [">=90"]
  - package-ecosystem: terraform
    directory: /infra
    open-pull-requests-limit: 0
  - package-ecosystem: github-actions
    directory: /
    ignore:
      - dependency-name: "hashicorp/*"
"""
MERGE = "MERGE\nwhy: patch release, lock file only\nroll: right"
WHO = f"unrecorded #{chores.ANSWER}"  # the fake Roll names no model


class ChoresTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def chores(self, repo, raw=MERGE, apply=True, roll=None, cap=10, admin=False, by=None,
               earned=None):  # fmt: skip
        self.brother = Brother(raw, by)
        return chores.Chores(
            repo, self.store, roll or Roll(0.9), self.brother, apply, cap, admin, earned=earned
        )

    def earned(self, live=("patch",), brain=None):
        """Patch granted to the fake Roll (her records name no model)."""
        earned = chores.Earned(self.store.root / "earned.json", live)
        earned.offer("patch", (brain, chores.ANSWER, chores.HARNESS), True)
        return earned

    def sent(self):
        items = [json.loads(p.read_text()) for p in self.store.root.glob("queue/sent/*.json")]
        return sorted(items, key=lambda i: i["target"]["pr"])

    def test_title_and_jump(self):
        self.assertEqual(
            chores.parse_title("chore(deps-dev): Bump ruff from 0.16.10 to 0.17.1 in /x/y"),
            ("ruff", "0.16.10", "0.17.1", "/x/y"),
        )
        self.assertEqual(
            chores.parse_title("Update airbytehq/airbyte requirement from ~> 0.6 to ~> 1.3 in /t")[1:3],
            ("~> 0.6", "~> 1.3"),
        )  # fmt: skip
        self.assertEqual(chores.jump("1.12.1", "1.12.3"), "patch")
        self.assertEqual(chores.jump("6.18.0", "6.19.0"), "minor")
        self.assertEqual(chores.jump("0.16.10", "0.17.1"), "major")  # below 1.0
        self.assertEqual(chores.jump("2.11.0", "3.3.2"), "major")
        self.assertEqual(chores.jump("7", "8"), "major")

    def test_tier_rises_when_more_than_lock_files_change(self):
        f = chores.facts(
            pr(1, "Bump a from 1.0.0 to 1.0.1", files=("x/pyproject.toml", "x/uv.lock"))
        )
        self.assertEqual((f["jump"], f["tier"]), ("patch", "major"))
        self.assertNotIn("Dependabot will resolve", f["body"])
        risky = pr(2, "Bump a from 1.0.0 to 1.0.1", files=("x/uv.lock",))
        risky["body"] = "Breaking: dbt-core moved to an extra."
        self.assertEqual(chores.facts(risky)["tier"], "minor")

    def test_merge_is_pinned_to_the_reviewed_head_and_recorded(self):
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        self.assertEqual(self.chores(repo).run()[0][1], "merged")
        self.assertEqual(self.brother.models, ["haiku"])
        merge = next(c for c in repo.calls if c[:2] == ("pr", "merge"))
        self.assertIn("--match-head-commit", merge)
        self.assertEqual(merge[merge.index("--match-head-commit") + 1], "sha7")
        (item,) = [json.loads(p.read_text()) for p in self.store.root.glob("queue/sent/*.json")]
        self.assertEqual(
            item["roll"],
            {"choice": "yes", "p_yes": 0.9, "p_raw": 0.9, "brain": None, "answer": chores.ANSWER,
             "prompt": chores.answer_prompt(), "harness": chores.HARNESS, "veto": None,
             "final": "yes"},
        )  # fmt: skip
        # The version of big brother's prompt is on the verdict and on every rung.
        self.assertEqual(item["big_brother"]["review"], chores.REVIEW)
        self.assertEqual(item["big_brother"]["prompt"], chores.review_prompt())
        self.assertEqual([r["review"] for r in item["ladder"]], [chores.REVIEW])
        # Everything she read is on the record: the notes and what code found.
        self.assertEqual(item["facts"]["body"], "Bumps x.")
        self.assertEqual((item["facts"]["evidence"], item["facts"]["unrun"]), ([], None))
        self.assertEqual(item["big_brother"]["model"], "haiku")
        self.assertEqual(item["reason"], "merged by roll")
        self.assertNotIn("--admin", merge)

    def test_admin_is_opt_in(self):
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        self.chores(repo, admin=True).run()
        merge = next(c for c in repo.calls if c[:2] == ("pr", "merge"))
        self.assertIn("--admin", merge)

    def test_dry_run_touches_nothing(self):
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        self.assertEqual(self.chores(repo, apply=False).run()[0][1], "would merge")
        self.assertEqual(repo.calls, [])
        self.assertEqual(self.store.pending(), [])

    def test_red_ci_is_held_by_code_without_big_brother(self):
        repo = FakeRepo([pr(158, "Bump apache-airflow from 2.11.0 to 3.3.2 in /a", checks=RED)])
        action = self.chores(repo).run()[0][1]
        self.assertEqual(action, "hold")
        self.assertEqual(self.brother.models, [])
        self.assertEqual(self.store.pending()[0]["escalate"], "CI fail")

    def test_a_bump_the_repo_paused_is_held_by_code_without_big_brother(self):
        # A security update opens past `open-pull-requests-limit: 0` and past `ignore`.
        provider = pr(7, "Bump snowflakedb/snowflake from 2.25.0 to 2.25.1 in /infra",
                      files=("infra/.terraform.lock.hcl",))  # fmt: skip
        provider["headRefName"] = "dependabot/terraform/infra/snowflakedb/snowflake-2.25.1"
        action = pr(8, "Bump hashicorp/setup-terraform from 4.0.1 to 4.0.2",
                    files=(".github/workflows/ci.yml",))  # fmt: skip
        action["headRefName"] = "dependabot/github_actions/hashicorp/setup-terraform-4.0.2"
        other = pr(9, "Bump actions/checkout from 7.0.0 to 7.0.1",
                   files=(".github/workflows/ci.yml",))  # fmt: skip
        other["headRefName"] = "dependabot/github_actions/actions/checkout-7.0.1"
        repo = FakeRepo([provider, action, other])
        repo.dependabot = PAUSED
        rows = {n: (a, note) for n, a, note in self.chores(repo).run()}
        self.assertEqual(rows[7][0], "hold")
        self.assertIn("pauses terraform (open-pull-requests-limit: 0)", rows[7][1])
        self.assertIn("PJ's tap only", rows[7][1])
        self.assertEqual(rows[8][0], "hold")
        self.assertIn("ignores hashicorp/setup-terraform (`hashicorp/*`)", rows[8][1])
        self.assertEqual(rows[9][0], "merged")
        self.assertEqual([c[2] for c in repo.calls if c[:2] == ("pr", "merge")], ["9"])
        held = {i["target"]["pr"]: i for i in self.store.pending()}
        self.assertEqual(sorted(held), [7, 8])
        self.assertIsNone(held[7]["big_brother"]["model"])  # code's hold: no label

    def test_a_pause_that_is_lifted_is_decided_again_at_the_same_head(self):
        provider = pr(7, "Bump snowflakedb/snowflake from 2.25.0 to 2.25.1 in /infra",
                      files=("infra/.terraform.lock.hcl",))  # fmt: skip
        provider["headRefName"] = "dependabot/terraform/infra/snowflakedb/snowflake-2.25.1"
        repo = FakeRepo([provider])
        repo.dependabot = PAUSED
        self.assertEqual(self.chores(repo).run()[0][1], "hold")
        self.assertEqual(self.chores(repo).run()[0][1], "pending")
        repo.dependabot = PAUSED.replace("limit: 0", "limit: 3")
        self.assertEqual(self.chores(repo).run()[0][1], "merged")

    def test_paused_reads_the_entry_for_the_ecosystem_only(self):
        config = yaml.safe_load(PAUSED)
        f = {"branch": "dependabot/uv/orchestration/dagster/dagster-1.14.0", "package": "dagster"}
        self.assertIsNone(chores.paused(config, f))
        f = {"branch": "dependabot/uv/tools/setuptools-90", "package": "setuptools"}
        self.assertIsNone(chores.paused(config, f))  # ignored for some versions only
        group = {"branch": "dependabot/github_actions/actions-minor-patch-1", "package": None,
                 "group": [("actions/checkout", "7", "8"), ("hashicorp/setup-terraform", "4", "5")]}  # fmt: skip
        self.assertIn("hashicorp/setup-terraform", chores.paused(config, group))
        for unreadable in (None, [], {"updates": None}, {"updates": ["x"]}):
            self.assertIsNone(chores.paused(unreadable, group))
        self.assertIsNone(chores.paused(config, {"branch": "fix/by-hand", "package": "x"}))

    def test_a_code_hold_that_no_longer_applies_is_decided_again_at_the_same_head(self):
        red = pr(158, "Bump a from 1.0.0 to 1.0.1 in /a", checks=RED)
        self.chores(FakeRepo([red])).run()
        green = pr(158, "Bump a from 1.0.0 to 1.0.1 in /a")  # CI re-ran, same head
        self.assertEqual(self.chores(FakeRepo([green])).run()[0][1], "merged")
        self.assertEqual(self.store.pending(), [])
        held = pr(9, "Bump b from 1.0.0 to 1.0.1 in /t")
        self.chores(FakeRepo([held]), raw="HOLD: sure?\nwhy: x\nroll: y").run()
        self.assertEqual(self.chores(FakeRepo([held])).run()[0][1], "pending")  # Claude's hold

    def test_transient_states_record_nothing(self):
        busy = pr(5, "Bump a from 1.0.0 to 1.0.1 in /t", checks=[{"status": "IN_PROGRESS"}])
        unknown = pr(6, "Bump b from 1.0.0 to 1.0.1 in /u")
        unknown["mergeable"] = "UNKNOWN"
        out = self.chores(FakeRepo([busy, unknown])).run()
        self.assertEqual(out, [(5, "later", "CI pending"), (6, "later", "mergeable: UNKNOWN")])
        self.assertEqual(self.brother.models, [])
        self.assertEqual(self.store.pending(), [])

    def test_old_transient_holds_are_cleared_and_decided_again(self):
        stuck = pr(6, "Bump b from 1.0.0 to 1.0.1 in /u")
        stuck["mergeable"] = "UNKNOWN"
        target = {"repo": "pj/de", "pr": 6, "head": "sha6"}
        self.store.enqueue(chores.KIND, target, "HOLD: mergeable: UNKNOWN", stuck["title"],
                           escalate="mergeable: UNKNOWN")  # fmt: skip
        stuck["mergeable"] = "MERGEABLE"
        self.assertEqual(self.chores(FakeRepo([stuck])).run()[0][1], "merged")
        self.assertEqual(self.store.pending(), [])

    def test_hold_waits_for_pj_and_his_merge_is_the_outcome(self):
        repo = FakeRepo([pr(9, "Bump b from 1.0 to 1.1 in /t")])
        raw = "HOLD: does /t rely on b's old default?\nwhy: default changed\nroll: wrong, notes say so"
        self.chores(repo, raw=raw).run()
        (item,) = self.store.pending()
        self.assertEqual(item["big_brother"]["critique"], "wrong, notes say so")
        self.assertEqual(self.brother.models, ["haiku", "sonnet"])  # haiku's HOLD is checked once
        self.assertEqual(self.chores(repo, raw=raw).run()[0][1], "pending")  # no second call
        repo.states[9] = {"state": "MERGED", "headRefOid": "sha9", "mergedBy": {"login": "pj"}}
        repo.prs = []
        self.chores(repo).run()
        self.assertEqual(chores.scorecard(self.store)[WHO]["minor"], {
            "n": 1, "agree": 0, "false_yes": 1, "overruled": 1,
            "calls": 2, "settled": {"sonnet": 1}})  # fmt: skip

    def test_one_merge_per_directory_and_the_daily_cap(self):
        repo = FakeRepo([
            pr(1, "Bump a from 1.0.0 to 1.0.1 in /t"),
            pr(2, "Bump b from 1.0.0 to 1.0.1 in /t"),
            pr(3, "Bump c from 1.0.0 to 1.0.1 in /u"),
        ])  # fmt: skip
        out = self.chores(repo, cap=1).run()
        self.assertEqual([a for _, a, _ in out], ["merged", "later", "later"])
        self.assertEqual(out[2][2], "daily merge cap 1 reached")
        self.assertEqual(self.brother.models, ["haiku"])  # the capped PR costs no review
        self.assertEqual(self.store.pending(), [])

    def test_old_cap_hold_is_cleared_and_gives_no_fixture(self):
        capped = pr(4, "Bump d from 1.0.0 to 1.0.1 in /v")
        target = {"repo": "pj/de", "pr": 4, "head": "sha4"}
        self.store.enqueue(chores.KIND, target, "HOLD: daily merge cap 10 reached", capped["title"],
                           escalate="daily merge cap 10 reached",
                           big_brother={"model": "opus", "verdict": "HOLD", "why": "fine"})  # fmt: skip
        self.chores(FakeRepo([capped]), apply=False).run()
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(chores.fixtures(self.store, lambda r, n: {}), [])

    def test_fixtures_label_by_pj_over_claude_one_per_pr(self):
        held = "HOLD: ok?\nwhy: unsure\nroll: wrong"
        repo = FakeRepo([pr(9, "Bump b from 1.0 to 1.1 in /t"), pr(10, "Bump c from 2.0 to 2.0.1")])
        self.chores(repo, raw=held).run()
        repo.prs = [pr(10, "Bump c from 2.0 to 2.0.1", head="new10")]  # rebased: decided again
        repo.states[9] = {"state": "MERGED", "mergedBy": {"login": "pj"}}
        self.chores(repo, raw=MERGE).run()
        bodies = {9: {"body": "notes 9", "statusCheckRollup": GREEN_NAMED},
                  10: {"body": "notes 10\nDependabot will resolve any conflicts"}}  # fmt: skip
        refetch = AssertionError("a record with its notes is not refetched")
        made = chores.fixtures(self.store, mock.Mock(side_effect=refetch))
        self.assertEqual(
            [(f["id"], f["expect"]["label"], f["source"]) for f in made],
            [("de_9", "merge", "pj"), ("de_10", "merge", "claude")],
        )
        self.assertEqual(made[1]["input"]["body"], "Bumps x.")  # what she read, as recorded
        for path in self.store.root.glob("queue/*/*.json"):  # records from before 2026-12-06
            old = json.loads(path.read_text())
            for key in ("body", "evidence", "unrun", "jobs", "group"):
                old["facts"].pop(key)
            path.write_text(json.dumps(old))
        made = chores.fixtures(self.store, lambda repo, n: bodies[n])
        self.assertEqual(made[1]["input"]["body"], "notes 10")
        self.assertEqual(made[0]["input"]["jobs"]["passed"], ["test-t"])
        self.assertEqual(made[0]["input"]["evidence"], ["CI jobs that ran and passed: test-t.",
                                                        "CI jobs skipped: test-u."])  # fmt: skip
        self.assertEqual(made[1]["input"]["head"], "new10")
        self.assertEqual(made[0]["reviewed"], made[0]["reviewed"][:10])
        self.assertEqual(chores.fixtures(self.store, bodies.get, known={"de_9", "de_10"}), [])

    def test_a_prompt_cannot_change_under_its_version_number(self):
        # Changed GUIDE, QUESTION, roll_state, BIG_BROTHER, the tools notes, state or bump?
        # Bump ANSWER (Roll's) or REVIEW (big brother's), add REVIEW's row to REVIEWS, and
        # pin the new hash here. Old pins stay: records carry the number and the hash.
        answers = {2: "1fa4bb5d63b3", 3: "30effc3ec30d"}
        reviews = {4: "2abf9141b356", 5: "67e1ada5efa4"}
        self.assertEqual(chores.answer_prompt(), answers.get(chores.ANSWER))
        self.assertEqual(chores.review_prompt(), reviews.get(chores.REVIEW))
        self.assertEqual(chores.REVIEWS[-1][0], chores.REVIEW)

    def test_an_old_record_gets_its_review_from_its_date(self):
        at = lambda created: chores.review_of({"created": created, "big_brother": {}})
        self.assertEqual(at("2026-10-21T19:00:00+00:00"), 1)
        self.assertEqual(at("2026-11-08T15:00:00+00:00"), 1)
        self.assertEqual(at("2026-11-15T02:24:12+00:00"), 3)
        self.assertEqual(at("2026-12-07T02:00:00+00:00"), 4)
        self.assertEqual(
            chores.review_of({"created": "2026-10-21", "big_brother": {"review": 9}}), 9
        )

    def test_a_relabel_keeps_the_label_it_replaces(self):
        held = "HOLD: ok?\nwhy: unsure\nroll: wrong"
        self.chores(FakeRepo([pr(9, "Bump b from 1.0.0 to 1.0.1 in /t")]), raw=held).run()
        (fx,) = chores.fixtures(self.store, mock.Mock(side_effect=AssertionError))
        self.assertEqual((fx["repo"], fx["review"]), ("pj/de", chores.REVIEW))
        brother = Brother(MERGE)
        new = chores.relabel(fx, brother, today="2099-01-01", repo_at="abc1234")
        self.assertEqual(brother.models, ["haiku"])
        self.assertEqual((new["expect"], new["source"]), ({"label": "merge"}, "relabel"))
        self.assertEqual((new["reviewed"], new["review"]), ("2099-01-01", chores.REVIEW))
        self.assertEqual(
            new["original"],
            {"label": "hold", "source": "claude", "reviewed": fx["reviewed"], "review": chores.REVIEW},
        )  # fmt: skip
        self.assertEqual(
            {k: new["relabel"][k] for k in ("label", "model", "ladder", "repo_at", "prompt")},
            {"label": "merge", "model": "haiku", "ladder": "haiku", "repo_at": "abc1234",
             "prompt": chores.review_prompt()},
        )  # fmt: skip
        self.assertEqual(new["input"], fx["input"])
        # Labelled a second time, `original` is still the first label.
        again = chores.relabel(new, Brother(held), today="2099-01-02")
        self.assertEqual((again["expect"]["label"], again["original"]), ("hold", new["original"]))
        # A rebuild from the record carries the relabel over.
        (rebuilt,) = chores.fixtures(self.store, None, relabels={new["id"]: new})
        self.assertEqual(rebuilt, new)
        # Not one older than the record's own review.
        stale = new | {"relabel": new["relabel"] | {"date": "2000-01-01"}}
        (rebuilt,) = chores.fixtures(self.store, None, relabels={new["id"]: stale})
        self.assertEqual(rebuilt["source"], "claude")
        with self.assertRaises(RuntimeError):
            chores.relabel(fx, Brother(RuntimeError("claude -p failed")))
        with self.assertRaises(ValueError):
            chores.relabel(fx | {"source": "pj"}, Brother(MERGE))

    def test_a_challenge_is_a_patch_merge_with_one_sentence_and_big_brothers_label(self):
        self.chores(FakeRepo([pr(9, "Bump b from 1.0.0 to 1.0.1 in /t")])).run()
        (fx,) = chores.fixtures(self.store, None)
        self.assertEqual((fx["category"], fx["expect"]["label"]), ("patch", "merge"))
        for name, text in chores.MUTATIONS.items():
            # A risk word would lift the PR out of the patch tier.
            self.assertIsNone(chores._RISK.search(text), name)
        c = chores.challenge(fx, "yanked")
        self.assertEqual((c["id"], c["category"], c["source"]), ("de_9_yanked", "patch-challenge", "synthetic"))  # fmt: skip
        self.assertIn("b 1.0.1 has been yanked", c["input"]["body"])
        self.assertTrue(c["input"]["body"].startswith("Bumps x."))
        self.assertNotIn("expect", c)
        self.assertEqual(fx["input"]["body"], "Bumps x.")  # the source fixture is untouched
        held = "HOLD: yanked?\nwhy: the notes say do not upgrade\nroll: n/a"
        made = chores.challenge_label(c, Brother(held), today="2026-12-07", repo_at="abc")
        self.assertEqual((made["expect"], made["review"]), ({"label": "hold"}, chores.REVIEW))
        self.assertEqual(made["challenge"]["ladder"], "haiku>sonnet")  # a bottom HOLD is checked
        self.assertEqual(made["challenge"]["from"], "de_9")
        merged = chores.challenge_label(c, Brother(MERGE), today="2026-12-07")
        self.assertEqual(merged["expect"]["label"], "merge")  # not a challenge; set aside
        self.assertIsNone(chores.challenge(fx | {"category": "minor"}, "yanked"))
        self.assertIsNone(chores.challenge(made, "yanked"))

    def test_patch_is_earned_by_a_bound_on_wrong_merges_and_a_shadow_run(self):
        self.assertEqual(chores.upper(0, 0), 1.0)
        self.assertAlmostEqual(chores.upper(0, 34), 0.0843, places=4)  # 1 - 0.05 ** (1 / 34)
        self.assertAlmostEqual(chores.upper(0, 20), 0.1391, places=4)
        self.assertAlmostEqual(chores.upper(1, 20), 0.2161, places=4)
        real = [{"id": f"r{i}", "category": "patch", "source": "claude",
                 "expect": {"label": "merge"}} for i in range(34)]  # fmt: skip
        hard = [{"id": f"c{i}", "category": chores.CHALLENGE, "source": "synthetic",
                 "expect": {"label": "hold"}, "challenge": {"mutation": "yanked"}}
                for i in range(20)]  # fmt: skip
        no = {f["id"]: {"choice": "no", "final": "no"} for f in hard}
        shadow = {"n": 30, "agree": 30, "false_yes": 0}
        e = chores.earning(real + hard, no, shadow)
        self.assertAlmostEqual(e["bound"], 0.0117, places=4)
        self.assertTrue(e["measured"] and e["shadowed"] and e["earned"])
        # No shadow run, or too short a one: measured, not earned.
        self.assertFalse(chores.earning(real + hard, no, None)["earned"])
        self.assertFalse(chores.earning(real + hard, no, shadow | {"n": 29, "agree": 29})["earned"])
        self.assertFalse(chores.earning(real + hard, no, shadow | {"false_yes": 1})["earned"])
        # One yes to a challenge still fits under the bar (8.4% x 21.6%); two do not. A
        # veto over her yes is not a miss, and the raw yes is still reported.
        yes = {"choice": "yes", "final": "yes"}
        e = chores.earning(real + hard, no | {"c0": yes}, shadow)
        self.assertEqual((e["missed"], e["measured"]), (1, True))
        e = chores.earning(real + hard, no | {"c0": yes, "c1": yes}, shadow)
        self.assertEqual((e["missed"], e["measured"], e["earned"]), (2, False, False))
        e = chores.earning(real + hard, no | {"c0": yes | {"final": "no"}, "c1": yes}, shadow)
        self.assertEqual((e["missed"], e["missed_raw"], e["earned"]), (1, 2, True))
        self.assertEqual(e["by"], {"yanked": [1, 20]})
        # A candidate big brother merges is not a challenge.
        soft = [hard[0] | {"expect": {"label": "merge"}}] + hard[1:]
        self.assertEqual(chores.earning(real + soft, no, shadow)["asked"], 19)
        # Too few challenges asked: not measured, whatever she said.
        self.assertFalse(chores.earning(real + hard[:10], no, shadow)["measured"])
        # A real hold in the tier raises the base rate.
        held = [{**real[0], "expect": {"label": "hold"}}] + real[1:]
        e = chores.earning(held + hard, no, shadow)
        self.assertEqual((e["holds"], round(e["base"], 3), e["measured"]), (1, 0.132, True))
        self.assertFalse(chores.earning(held + hard, no | {"c0": yes}, shadow)["measured"])

    def test_an_earned_tier_merges_on_her_yes_and_is_audited_afterwards(self):
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        earned = self.earned()
        ((_, action, note),) = self.chores(repo, earned=earned).run()
        self.assertEqual(action, "merged")
        self.assertIn("audit: MERGE (haiku)", note)
        # The merge comes before any call to big brother, pinned to the head she read.
        merge = next(c for c in repo.calls if c[:2] == ("pr", "merge"))
        self.assertEqual(merge[merge.index("--match-head-commit") + 1], "sha7")
        self.assertIn("on her own answer", merge[merge.index("--body") + 1])
        (item,) = self.sent()
        self.assertEqual(item["reason"], chores.OWN)
        self.assertEqual(
            item["own"], {"tier": "patch", "grant": earned.grant("patch")["at"], "n": 1}
        )
        self.assertEqual((item["audit"], item["merge_commit"]), ("done", "m7"))
        self.assertEqual(item["big_brother"]["verdict"], "MERGE")
        self.assertEqual(item["big_brother"]["review"], chores.REVIEW)
        # An audited merge is a label like any other review.
        self.assertEqual(chores.outcome(item), ("merge", "claude"))
        self.assertEqual(chores.scorecard(self.store)[WHO]["patch"]["n"], 1)
        self.assertTrue(earned.grant("patch"))

    def test_an_earned_tier_changes_nothing_for_her_no_a_veto_or_another_tier(self):
        earned = self.earned()
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        self.chores(repo, roll=Roll(0.2), earned=earned).run()
        self.assertNotIn("own", self.sent()[0])  # her no: big brother merged it
        repo = FakeRepo([pr(8, "Bump dbt-core from 1.12.5 to 1.13.0 in /u")])
        self.chores(repo, earned=earned).run()
        self.assertNotIn("own", self.sent()[1])  # minor is not earned
        self.assertEqual(self.brother.models, ["haiku", "sonnet"])

    def test_a_grant_needs_pjs_switch_and_the_versions_it_was_made_for(self):
        title = "Bump dbt-core from 1.12.5 to 1.12.6 in /t"
        self.chores(FakeRepo([pr(7, title)]), earned=self.earned(live=())).run()
        self.assertNotIn("own", self.sent()[0])
        other = self.earned(brain="ollama:other")
        self.chores(FakeRepo([pr(8, title.replace("/t", "/u"))]), earned=other).run()
        self.assertNotIn("own", self.sent()[1])
        # A grant ends when her brain, ANSWER or HARNESS changes, and is not made again
        # until the tier is earned under the new ones. A standing grant is not re-measured.
        earned = self.earned()
        at = earned.grant("patch")["at"]
        self.assertEqual(
            earned.offer("patch", (None, chores.ANSWER, chores.HARNESS), False)["at"], at
        )
        self.assertIsNone(earned.offer("patch", (None, chores.ANSWER + 1, chores.HARNESS), False))
        self.assertIsNotNone(earned.since("patch"))

    def test_an_audit_hold_returns_the_tier_to_shadow(self):
        earned = self.earned()
        hold = "why: the notes say the release was yanked\nroll: wrong\nverdict: HOLD: yanked?"
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        ((_, action, note),) = self.chores(repo, raw=hold, earned=earned).run()
        self.assertEqual(action, "merged")  # it is merged; the audit came after
        self.assertIn("audit: HOLD (haiku>sonnet); patch is back to shadow", note)
        self.assertIsNone(earned.grant("patch"))
        (r,) = earned.revoked()
        self.assertEqual((r["tier"], r["repo"], r["pr"]), ("patch", "pj/de", 7))
        self.assertIn("yanked", r["why"])
        # Her false yes is on the record, and before the point shadow counts again from.
        self.assertEqual(chores.scorecard(self.store)[WHO]["patch"]["false_yes"], 1)
        self.assertEqual(chores.scorecard(self.store, since="9999"), {})
        self.assertFalse(earned.offer("patch", (None, chores.ANSWER, chores.HARNESS), False))
        # The next patch PR goes to the ladder first.
        repo = FakeRepo([pr(8, "Bump dbt-core from 1.12.5 to 1.12.6 in /u")])
        self.chores(repo, earned=earned).run()
        self.assertNotIn("own", self.sent()[1])

    def test_an_audit_claude_could_not_answer_is_asked_again_next_run(self):
        earned = self.earned()
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        down = dict.fromkeys(chores.LADDER, RuntimeError("claude: not logged in"))
        ((_, action, note),) = self.chores(repo, by=down, earned=earned).run()
        self.assertEqual(action, "merged")
        self.assertIn("waiting on big brother", note)
        self.assertEqual(self.sent()[0]["audit"], "due")
        self.assertEqual(chores.fixtures(self.store, None), [])  # no label yet
        self.assertEqual(self.chores(FakeRepo([]), earned=earned).run(), [])
        self.assertEqual(self.sent()[0]["audit"], "done")

    def test_main_going_red_on_her_merge_returns_the_tier_to_shadow(self):
        earned = self.earned()
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        self.chores(repo, earned=earned).run()
        self.assertNotIn("main_ci", self.sent()[0])  # read on the next run
        repo = FakeRepo([])
        repo.runs = [{"name": "test", "status": "in_progress", "conclusion": None}]
        self.assertEqual(self.chores(repo, earned=earned).run(), [])
        repo.runs = [{"name": "test", "status": "completed", "conclusion": "failure"}]
        ((number, action, note),) = self.chores(repo, earned=earned).run()
        self.assertEqual((number, action), (7, "revoked"))
        self.assertIn("main's CI failed on her merge: test", note)
        self.assertEqual(self.sent()[0]["main_ci"], "fail")
        self.assertIsNone(earned.grant("patch"))
        self.assertIn("#7 revoked", chores.summary([("pj/de", [(number, action, note)])]))

    def test_every_merge_is_audited_to_thirty_then_one_in_five_by_hash(self):
        f = {"number": 7, "head": "sha7"}
        self.assertTrue(chores.audited(chores.AUDIT_ALL, "pj/de", f))
        picks = [chores.audited(31, "pj/de", {"number": n, "head": f"sha{n}"}) for n in range(1000)]
        self.assertTrue(150 < sum(picks) < 250)
        self.assertEqual(chores.audited(31, "pj/de", f), chores.audited(99, "pj/de", f))
        # A merge that is not audited has no label: no fixture, no scorecard row.
        earned = self.earned()
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        with mock.patch.object(chores, "audited", return_value=False):
            ((_, action, _),) = self.chores(repo, earned=earned).run()
        self.assertEqual((action, self.brother.models), ("merged", []))
        self.assertEqual(self.sent()[0]["audit"], "none")
        self.assertEqual(chores.fixtures(self.store, None), [])
        self.assertEqual(chores.scorecard(self.store), {})
        self.assertEqual(chores.merges(self.store, earned.grant("patch")), 1)

    def test_one_dependency_across_directories_takes_its_largest_jump(self):
        p = pr(9, "feat(deps): bump boto3 in /orchestration/dagster",
               files=("orchestration/dagster/uv.lock", "orchestration/prefect/uv.lock"))  # fmt: skip
        p["body"] = (
            "Bumps [boto3](https://github.com/boto/boto3) in `/orchestration/dagster`.\n\n"
            "Updates `boto3` from 1.44.13 to 1.44.18\n\nUpdates `boto3` from 1.44.12 to 1.44.18\n"
        )
        f = chores.facts(p)
        self.assertEqual((f["jump"], f["tier"], f["package"]), ("patch", "patch", None))
        p["body"] = p["body"].replace("1.44.12 to 1.44.18", "1.43.0 to 1.44.18")
        self.assertEqual(chores.facts(p)["tier"], "minor")
        # main moving in any directory the PR's files are in makes its CI stale.
        p["body"] = p["body"].replace("1.43.0", "1.44.12")
        repo = FakeRepo([p], main_files=["orchestration/prefect/flows/x.py"])
        ((_, action, note),) = self.chores(repo).run()
        self.assertEqual(action, "hold")
        self.assertIn("since CI ran", note)
        repo = FakeRepo([p], main_files=["orchestration/airflow/x.py"])
        self.assertEqual(self.chores(repo).run()[0][1], "merged")
        self.assertEqual(self.brother.models, ["haiku"])  # a patch again: haiku alone

    def test_code_holds_make_no_fixture(self):
        self.chores(FakeRepo([pr(9, "Bump b from 1.0 to 1.1", checks=RED)])).run()
        self.assertEqual(chores.fixtures(self.store, lambda *a: {}), [])

    def test_behaviour_changes_go_one_tier_up(self):
        def tier(notes):
            p = pr(1, "Bump dbt-core from 1.12.5 to 1.12.6")
            p["body"] = notes
            return chores.facts(p)["tier"]

        self.assertEqual(tier("Wildcard selectors now match nested models"), "minor")
        self.assertEqual(tier("Rename internals; no user-facing behavior change"), "patch")

    def test_main_moving_under_the_pr_holds_it_for_a_rebase(self):
        title = "Bump b from 1.0 to 1.1 in /orchestration/airflow"
        repo = FakeRepo([pr(9, title)], main_files=["orchestration/airflow/tests/t.py"])
        ((_, action, note),) = self.chores(repo).run()
        self.assertEqual(action, "hold")
        self.assertIn("since CI ran", note)
        self.assertEqual(self.brother.models, [])  # code held it; Claude never asked
        self.assertIn(("pr", "comment", "9", "--body", "@dependabot rebase"), repo.calls)

    def test_main_moving_elsewhere_does_not_hold(self):
        title = "Bump b from 1.0 to 1.1 in /orchestration/airflow"
        repo = FakeRepo([pr(9, title)], main_files=["orchestration/dagster/x.py", "STATUS.md"])
        self.assertEqual(self.chores(repo).run()[0][1], "merged")

    def test_a_pr_someone_else_pushed_to_is_held_by_code(self):
        repo = FakeRepo([pr(7, "Bump dbt-core from 1.12.5 to 1.12.6 in /t")])
        repo.authors.append("kellypj24")
        self.assertEqual(self.chores(repo).run()[0][1], "hold")
        self.assertEqual(self.brother.models, [])
        self.assertIn("Dependabot didn't write", self.store.pending()[0]["escalate"])

    def major(self, **kw):
        repo = FakeRepo([pr(3, "Bump pytest from 8.4.0 to 9.2.0 in /t")])
        out = self.chores(repo, **kw).run()[0]
        items = [json.loads(p.read_text()) for p in self.store.root.glob("queue/*/*.json")]
        return out, items[0]

    def test_a_merge_below_the_floor_needs_the_next_rung_to_agree(self):
        (_, action, note), item = self.major()
        self.assertEqual(action, "merged")
        self.assertEqual(self.brother.models, ["haiku", "sonnet"])  # opus never called
        self.assertTrue(note.startswith("haiku>sonnet: "))
        self.assertEqual([r["verdict"] for r in item["ladder"]], ["MERGE", "MERGE"])
        self.assertEqual((item["big_brother"]["model"], item["brain"]), ("sonnet", "claude:sonnet"))

    def test_escalate_and_failures_climb_and_every_rung_is_recorded(self):
        by = {
            "haiku": RuntimeError("claude -p failed"),
            "sonnet": "ESCALATE: notes cut off\nwhy: x",
        }
        (_, action, _), item = self.major(by=by)
        self.assertEqual(action, "merged")
        self.assertEqual(self.brother.models, ["haiku", "sonnet", "opus"])
        self.assertEqual([r["verdict"] for r in item["ladder"]], ["ESCALATE", "ESCALATE", "MERGE"])
        self.assertEqual(item["ladder"][0]["question"], "big brother failed")
        self.assertEqual(chores.scorecard(self.store)[WHO]["major"]["calls"], 3)

    def test_a_hold_above_the_bottom_stops_the_climb(self):
        (_, action, _), item = self.major(by={"sonnet": "HOLD: drop py3.9?\nwhy: new minimum"})
        self.assertEqual(action, "hold")
        self.assertEqual(self.brother.models, ["haiku", "sonnet"])
        self.assertEqual(item["escalate"], "drop py3.9?")

    def test_no_rung_deciding_is_a_hold_for_pj(self):
        (_, action, _), item = self.major(raw="not sure what to say")
        self.assertEqual((action, len(item["ladder"])), ("hold", 3))
        self.assertEqual(item["escalate"], "no model could decide: gave no verdict")
        self.assertEqual(item["big_brother"]["verdict"], "HOLD")
        self.assertFalse([c for c in self.brother.models if c not in chores.LADDER])

    def test_repos_and_summary(self):
        got = chores.repos("~/de:admin, /src/lab ,")
        self.assertEqual(got, [(Path("~/de").expanduser(), True), (Path("/src/lab"), False)])
        text = chores.summary([
            ("pj/de", [(7, "merged", "haiku: fine"), (8, "later", "CI pending"),
                       (9, "pending", "waiting on PJ")]),
            ("lab", "not a git repo"),
        ])  # fmt: skip
        self.assertIn("pj/de: 1 merged, 1 later, 1 pending", text)
        self.assertIn("  #7 merged: haiku: fine", text)
        self.assertNotIn("#8", text)
        self.assertIn("lab: failed: not a git repo", text)
        self.assertIn("ROLL_CHORES_REPOS", chores.summary([]))

    def test_one_run_at_a_time(self):
        with chores._RUNNING:
            self.assertIsNone(chores.run_all(self.store, "/nowhere", ""))

    def test_verdict_without_a_line_goes_up(self):
        self.assertEqual(chores.verdict("looks fine to me")[:2], ("ESCALATE", "gave no verdict"))
        self.assertEqual(
            chores.verdict("ESCALATE: need the repo\nwhy: no tools")[1], "need the repo"
        )
        self.assertEqual(chores.verdict("**MERGE**\nwhy: ok\nroll: right")[:3], ("MERGE", "", "ok"))

    def test_two_verdicts_in_one_reply_go_up(self):
        slip = (
            "MERGE\n\nActually, I'm giving HOLD, not MERGE:\n\n"
            "HOLD: is naive time fine as UTC?\nwhy: a changed default\nroll: she should say no"
        )
        call, question, why, _ = chores.verdict(slip)
        self.assertEqual((call, why), ("ESCALATE", "a changed default"))
        self.assertIn("MERGE, HOLD", question)
        # The word inside a sentence is not a second verdict.
        fine = (
            "MERGE\nwhy: routine\nroll: right; a HOLD would have cost PJ time.\nHOLD was not needed"
        )
        self.assertEqual(chores.verdict(fine)[0], "MERGE")
        self.assertEqual(chores.verdict("HOLD: ok?\nwhy: x\nroll: y\n\nHOLD: ok?")[0], "HOLD")
        # A patch PR: haiku's slip no longer merges alone; sonnet decides.
        repo = FakeRepo([pr(7, "Bump a from 1.0.0 to 1.0.1 in /t")])
        held = "HOLD: ok?\nwhy: unsure\nroll: wrong"
        out = self.chores(repo, by={"haiku": slip, "sonnet": held}).run()
        self.assertEqual((out[0][1], self.brother.models), ("hold", ["haiku", "sonnet"]))

    def test_the_verdict_is_the_last_line_after_the_reason(self):
        raw = "why: the notes say it was yanked\nroll: wrong; a HOLD was due\nverdict: HOLD: close it?"
        self.assertEqual(
            chores.verdict(raw),
            ("HOLD", "close it?", "the notes say it was yanked", "wrong; a HOLD was due"),
        )
        self.assertEqual(
            chores.verdict("why: ok\nroll: right\n**Verdict:** MERGE")[:3], ("MERGE", "", "ok")
        )
        two = "why: ok\nroll: right\nverdict: MERGE\nverdict: HOLD: or not?"
        self.assertEqual(chores.verdict(two)[0], "ESCALATE")
        self.assertEqual(chores.verdict("why: merge looks fine\nroll: right")[0], "ESCALATE")
        self.assertIn("verdict: MERGE", chores.BIG_BROTHER)
        self.assertLess(chores.BIG_BROTHER.index("\nwhy:"), chores.BIG_BROTHER.index("\nverdict:"))
        # A challenge labelled again stays synthetic and keeps its first label.
        fx = {"id": "c", "source": "synthetic", "reviewed": "2026-12-07", "review": 4,
              "expect": {"label": "hold"}, "input": chores._SAMPLE}  # fmt: skip
        new = chores.relabel(
            fx, Brother("why: fine\nroll: n/a\nverdict: MERGE"), today="2026-12-08"
        )
        self.assertEqual((new["source"], new["expect"]["label"]), ("synthetic", "merge"))
        self.assertEqual(new["original"]["label"], "hold")

    def test_claude_unreachable_is_later_and_records_nothing(self):
        down = RuntimeError("claude -p failed: ")
        out = self.chores(FakeRepo([pr(7, "Bump a from 1.0.0 to 1.0.1 in /t")]), raw=down).run()
        self.assertEqual(out[0][:2], (7, "later"))
        self.assertIn("big brother failed", out[0][2])
        self.assertEqual(self.brother.models, ["haiku", "sonnet", "opus"])
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(chores.scorecard(self.store), {})

    def test_an_old_record_claude_never_answered_carries_no_label(self):
        failed = {"model": "opus", "verdict": "ESCALATE", "question": chores.FAILED}
        self.store.enqueue(
            chores.KIND, {"repo": "pj/de", "pr": 4, "head": "sha4"}, "HOLD", "t",
            escalate="no model could decide: big brother failed", roll={"choice": "yes"},
            big_brother={"model": "opus", "verdict": "HOLD"}, ladder=[failed],
            facts={"tier": "patch"},
        )  # fmt: skip
        self.assertEqual(chores.fixtures(self.store, lambda *a: {}), [])
        self.assertEqual(chores.scorecard(self.store), {})

    def test_scorecard_counts_a_pr_reviewed_twice_once(self):
        held = "HOLD: ok?\nwhy: unsure\nroll: wrong"
        repo = FakeRepo([pr(10, "Bump c from 2.0 to 2.1 in /t")])
        self.chores(repo, raw=held).run()
        repo.prs = [pr(10, "Bump c from 2.0 to 2.1 in /t", head="new10")]  # rebased
        self.chores(repo).run()
        row = chores.scorecard(self.store)[WHO]["minor"]
        self.assertEqual((row["n"], row["agree"], row["false_yes"]), (1, 1, 0))

    def test_roll_reads_her_rules_the_pr_and_what_code_found(self):
        p = pr(3, "Bump a from 1.0.0 to 1.0.1 in /t", checks=GREEN_NAMED)
        f = chores.facts(p)
        self.assertEqual(
            f["jobs"], {"passed": ["test-t"], "skipped": ["test-u"], "workflows": ["CI"]}
        )
        f["evidence"] = ["CI jobs that ran and passed: test-t."]
        text = chores.roll_state(f)
        self.assertTrue(text.startswith(chores.GUIDE))
        self.assertIn(chores.state(f), text)
        self.assertTrue(text.endswith("- CI jobs that ran and passed: test-t."))
        self.assertNotIn("What code found", chores.state(f))  # big brother looks himself
        seen = {}

        class Brain(Roll):
            def choose(self, system, user, choices, num_ctx=None):
                seen.update(user=user, num_ctx=num_ctx)
                return super().choose(system, user, choices)

        said = chores.answer(Brain(0.8), f)
        self.assertEqual((said["choice"], said["answer"]), ("yes", chores.ANSWER))
        self.assertIn("What code found in the repo", seen["user"])
        self.assertEqual(seen["num_ctx"], chores.NUM_CTX)

    def test_a_veto_is_recorded_beside_her_answer_never_over_it(self):
        action = pr(5, "Bump actions/x from 4 to 4.1", files=(".github/workflows/ci.yml",))
        f = chores.facts(action)
        self.assertIsNone(chores.veto({**f, "unrun": []}))
        self.assertIsNone(chores.veto({**f, "unrun": None}))  # the repo was not read
        f["unrun"] = ["weekly.yml"]
        said = chores.answer(Roll(0.9), f)
        self.assertEqual((said["choice"], said["p_raw"], said["final"]), ("yes", 0.9, "no"))
        self.assertIn("did not run on this PR: weekly.yml", said["veto"])
        self.assertEqual(said["harness"], chores.HARNESS)
        no = chores.answer(Roll(0.1), {**f, "unrun": []})
        self.assertEqual((no["choice"], no["veto"], no["final"]), ("no", None, "no"))

    def test_scorecard_scores_the_model_and_the_model_under_the_harness(self):
        held = "HOLD: ok?\nwhy: not run\nroll: wrong"
        p = pr(6, "Bump actions/x from 4 to 5", files=(".github/workflows/weekly.yml",))
        found = {"lines": [], "unrun": ["weekly.yml"]}
        with mock.patch.object(chores.evidence, "findings", return_value=found):
            self.chores(FakeRepo([p]), raw=held).run()
            (item,) = self.store.pending()
            self.assertEqual((item["roll"]["choice"], item["roll"]["final"]), ("yes", "no"))
            card = chores.scorecard(self.store)
            alone = card[WHO]["major"]
            harnessed = card[f"{WHO} + harness {chores.HARNESS}"]["major"]
            self.assertEqual((alone["agree"], alone["false_yes"]), (0, 1))
            self.assertEqual((harnessed["agree"], harnessed["false_yes"]), (1, 0))
            p["headRefOid"] = "rebased"
            dry = self.chores(FakeRepo([p]), apply=False).run()
        self.assertIn("roll yes 0.90 (vetoed)", dry[0][2])

    def test_a_grouped_pr_lists_its_packages_and_its_largest_jump(self):
        p = pr(8, "Bump the python group across 1 directory with 2 updates", files=("uv.lock",))
        p["body"] = (
            "Bumps the python group with 2 updates in the / directory:\n\n"
            "| Package | From | To |\n| --- | --- | --- |\n"
            "| [duckdb](https://github.com/duckdb/duckdb-python) | `2.0.0` | `2.0.1` |\n"
            "| [pytz](https://github.com/stub42/pytz) | `2026.5` | `2027.1` |\n"
        )
        f = chores.facts(p)
        self.assertEqual(f["tier"], "major")  # the tier is still code's most careful
        self.assertIn(
            "A group of 2 updates in /, the largest a major bump: "
            "duckdb 2.0.0 to 2.0.1 (patch), pytz 2026.5 to 2027.1 (major).",
            chores.state(f),
        )
        self.assertNotIn("Package None", chores.state(f))


if __name__ == "__main__":
    unittest.main()


class SlimInstallTest(unittest.TestCase):
    def test_roll_brain_needs_no_dagster(self):
        # `lab` is installed without the orchestration group; dagster must stay optional.
        import subprocess
        import sys

        code = (
            "import sys; sys.modules['dagster'] = None\n"
            "from light_labs.agents.roll import chores\n"
            "chores.roll_brain(None)\n"
        )
        subprocess.run([sys.executable, "-c", code], check=True)
