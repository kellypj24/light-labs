import io
import json
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from light_labs import gitops

NOW = datetime(2026, 10, 13, tzinfo=UTC)


def sh(cwd, *cmd):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class FakeGh(gitops.Repo):
    """A real git repo; `gh` answers come from `responses` keyed by the first two args."""

    def __init__(self, path, responses=None):
        super().__init__(path)
        self.responses = responses or {}
        self.calls = []

    def gh(self, *args, check=True):
        self.calls.append(args)
        answer = self.responses.get(args[:2], "")
        return answer(args) if callable(answer) else answer


class RepoCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.remote = root / "remote.git"
        sh(root, "git", "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.path = root / "work"
        sh(root, "git", "clone", "-q", str(self.remote), str(self.path))
        for key, value in (("user.email", "t@example.com"), ("user.name", "t")):
            sh(self.path, "git", "config", key, value)
        self.commit("init")
        sh(self.path, "git", "push", "-q", "-u", "origin", "main")
        sh(self.path, "git", "remote", "set-head", "origin", "main")
        self.repo = FakeGh(self.path)

    def commit(self, name):
        (self.path / name).write_text(name)
        sh(self.path, "git", "add", name)
        sh(self.path, "git", "commit", "-q", "-m", name)
        return sh(self.path, "git", "rev-parse", "HEAD")

    def branch(self, name, push=False, merge=False):
        """A branch with one commit; `merge` squash-merges it into main like GitHub does."""
        sh(self.path, "git", "checkout", "-q", "-b", name, "main")
        sha = self.commit(name.replace("/", "_"))
        if push:
            sh(self.path, "git", "push", "-q", "origin", name)
        sh(self.path, "git", "checkout", "-q", "main")
        if merge:
            sh(self.path, "git", "merge", "-q", "--squash", name)
            sh(self.path, "git", "commit", "-q", "-m", f"squash {name}")
            sh(self.path, "git", "push", "-q", "origin", "main")
        return sha


class TidyTest(RepoCase):
    def plan(self, prs):
        return {
            (a.kind, a.target): (a.delete, a.reason)
            for a in gitops.plan_tidy(self.repo, prs, now=NOW)
        }

    def test_merged_branches_go_unmerged_work_stays(self):
        merged = self.branch("feature/done", push=True, merge=True)
        self.branch("feature/wip")
        sh(self.path, "git", "branch", "already-in", "main")
        prs = [
            {"number": 1, "headRefName": "feature/done", "headRefOid": merged, "state": "MERGED"}
        ]
        got = self.plan(prs)
        self.assertEqual(got[("local", "feature/done")], (True, "PR #1 merged"))
        self.assertEqual(got[("remote", "feature/done")], (True, "PR #1 merged"))
        self.assertFalse(got[("local", "feature/wip")][0])
        self.assertIn("1 commit(s) not on main", got[("local", "feature/wip")][1])
        self.assertEqual(got[("local", "already-in")], (True, "no PR, already in main"))
        self.assertNotIn(("local", "main"), got)

    def test_branch_that_moved_after_its_merge_is_kept(self):
        merged = self.branch("feature/more", merge=True)
        sh(self.path, "git", "checkout", "-q", "feature/more")
        self.commit("after-merge")
        sh(self.path, "git", "checkout", "-q", "main")
        prs = [
            {"number": 2, "headRefName": "feature/more", "headRefOid": merged, "state": "MERGED"}
        ]
        delete, reason = self.plan(prs)[("local", "feature/more")]
        self.assertFalse(delete)
        self.assertIn("moved after", reason)

    def test_closed_unmerged_waits_for_stale_days_open_is_untouched(self):
        self.branch("old", push=True)
        self.branch("recent")
        self.branch("open")
        prs = [
            {"number": 3, "headRefName": "old", "state": "CLOSED",
             "closedAt": (NOW - timedelta(days=40)).isoformat()},
            {"number": 4, "headRefName": "recent", "state": "CLOSED",
             "closedAt": (NOW - timedelta(days=2)).isoformat()},
            {"number": 5, "headRefName": "open", "state": "OPEN"},
        ]  # fmt: skip
        got = self.plan(prs)
        self.assertEqual(got[("local", "old")][0], True)
        self.assertEqual(got[("remote", "old")][0], True)
        self.assertFalse(got[("local", "recent")][0])
        self.assertFalse(any(target == "open" for _, target in got))

    def test_worktree_with_uncommitted_changes_is_kept(self):
        merged = self.branch("feature/wt", merge=True)
        wt = self.path.parent / "wt"
        sh(self.path, "git", "worktree", "add", "-q", str(wt), "feature/wt")
        (wt / "scratch").write_text("unsaved")
        prs = [{"number": 6, "headRefName": "feature/wt", "headRefOid": merged, "state": "MERGED"}]
        got = self.plan(prs)
        worktree = next(v for (kind, _), v in got.items() if kind == "worktree")
        self.assertEqual(worktree, (False, "feature/wt: uncommitted changes"))
        self.assertNotIn(("local", "feature/wt"), got)

    def test_locked_worktree_is_kept(self):
        merged = self.branch("feature/lk", merge=True)
        wt = self.path.parent / "lk"
        sh(self.path, "git", "worktree", "add", "-q", str(wt), "feature/lk")
        sh(self.path, "git", "worktree", "lock", "--reason", "agent pid 1", str(wt))
        prs = [{"number": 7, "headRefName": "feature/lk", "headRefOid": merged, "state": "MERGED"}]
        got = self.plan(prs)
        worktree = next(v for (kind, _), v in got.items() if kind == "worktree")
        self.assertFalse(worktree[0])
        self.assertIn("locked (agent pid 1)", worktree[1])
        self.assertNotIn(("local", "feature/lk"), got)

    def test_detached_worktree_goes_when_its_head_is_on_main(self):
        self.commit("landed")
        done, wip, dirty = (self.path.parent / n for n in ("done", "wip", "dirty"))
        for wt in (done, wip, dirty):
            sh(self.path, "git", "worktree", "add", "-q", "--detach", str(wt), "main")
        sh(wip, "git", "commit", "-q", "--allow-empty", "-m", "unlanded")
        (dirty / "scratch").write_text("unsaved")
        got = {Path(t).name: v for (kind, t), v in self.plan([]).items() if kind == "worktree"}
        self.assertTrue(got["done"][0])
        self.assertIn("already in main", got["done"][1])
        self.assertEqual(got["wip"][0], False)
        self.assertIn("1 commit(s) not on main", got["wip"][1])
        self.assertEqual(got["dirty"][0], False)
        self.assertIn("uncommitted changes", got["dirty"][1])

    def test_one_failed_deletion_does_not_stop_the_rest(self):
        merged = self.branch("feature/a", merge=True)
        actions = [
            gitops.Action("local", "no-such-branch", "x", True),
            gitops.Action("local", "feature/a", "PR merged", True),
        ]
        out = io.StringIO()
        failed = gitops.apply_tidy(self.repo, actions, out=out)
        self.assertEqual([a.target for a in failed], ["no-such-branch"])
        self.assertIn("deleted local feature/a", out.getvalue())
        self.assertTrue(merged)

    def test_apply_deletes_only_the_delete_rows(self):
        merged = self.branch("feature/done", push=True, merge=True)
        self.branch("feature/wip")
        prs = [
            {"number": 1, "headRefName": "feature/done", "headRefOid": merged, "state": "MERGED"}
        ]
        gitops.apply_tidy(self.repo, gitops.plan_tidy(self.repo, prs, now=NOW), out=io.StringIO())
        local = sh(self.path, "git", "branch", "--format=%(refname:short)").split()
        self.assertEqual(sorted(local), ["feature/wip", "main"])
        self.assertNotIn("feature/done", sh(self.path, "git", "ls-remote", "--heads", "origin"))


class RetryTest(unittest.TestCase):
    """Repo.sh tries a GitHub call again when the connection dropped, and only then."""

    RESET = 'Post "https://api.github.com/graphql": read tcp 1.2.3.4:5->6.7.8.9:443: read: connection reset by peer'

    def repo(self, *results):
        left, self.ran, self.naps = list(results), [], []

        def run(cmd, **kw):
            self.ran.append(cmd)
            code, text = left.pop(0)
            return mock.Mock(
                returncode=code, stdout="" if code else text, stderr=text if code else ""
            )

        return gitops.Repo(".", run=run, sleep=self.naps.append)

    def test_a_dropped_connection_is_tried_again(self):
        repo = self.repo(
            (1, self.RESET), (128, "fatal: Could not read from remote repository."), (0, "ok")
        )
        self.assertEqual(repo.gh("pr", "checks", "9"), "ok")
        self.assertEqual((len(self.ran), self.naps), (3, [3, 6]))
        repo = self.repo(
            (128, "ssh: connect to host github.com port 22: Connection timed out"), (0, "")
        )
        repo.git("push", "-q", "-u", "origin", "HEAD")
        self.assertEqual(len(self.ran), 2)

    def test_it_gives_up_after_the_last_try(self):
        repo = self.repo(*[(1, self.RESET)] * gitops.RETRIES)
        with self.assertRaisesRegex(gitops.GitError, "connection reset by peer"):
            repo.gh("pr", "merge", "9", "--squash")
        self.assertEqual(len(self.ran), gitops.RETRIES)

    def test_other_failures_and_local_git_fail_at_once(self):
        repo = self.repo((1, "GraphQL: Pull request is not mergeable"))
        with self.assertRaises(gitops.GitError):
            repo.gh("pr", "merge", "9")
        repo = self.repo((1, "error: connection reset by a hook"))  # not a call to GitHub
        with self.assertRaises(gitops.GitError):
            repo.git("commit", "-m", "x")
        repo = self.repo((1, self.RESET))
        self.assertEqual(repo.git("-C", "x", "status", check=False), "")
        self.assertEqual((len(self.ran), self.naps), (1, []))

    def test_an_unchecked_call_is_retried_too(self):
        repo = self.repo((1, self.RESET), (0, "[]"))
        self.assertEqual(repo.gh("pr", "list", check=False), "[]")
        self.assertEqual(len(self.ran), 2)


class ShipTest(RepoCase):
    def test_refuses_on_main_and_without_a_message(self):
        with self.assertRaisesRegex(gitops.GitError, "branch first"):
            gitops.ship(self.repo, "msg", check=["true"], out=io.StringIO())
        sh(self.path, "git", "checkout", "-q", "-b", "feature/x")
        (self.path / "new").write_text("x")
        with self.assertRaisesRegex(gitops.GitError, "no commit message"):
            gitops.ship(self.repo, check=["true"], out=io.StringIO())

    def test_failed_check_commits_nothing(self):
        sh(self.path, "git", "checkout", "-q", "-b", "feature/x")
        (self.path / "new").write_text("x")
        out = io.StringIO()
        with self.assertRaisesRegex(gitops.GitError, "nothing committed"):
            gitops.ship(self.repo, "feat: x", check=["sh", "-c", "echo boom; exit 1"], out=out)
        self.assertIn("boom", out.getvalue())
        self.assertEqual(sh(self.path, "git", "log", "-1", "--format=%s"), "init")

    def test_check_commit_push_and_pr(self):
        sh(self.path, "git", "checkout", "-q", "-b", "feature/x")
        (self.path / "new").write_text("x")
        self.repo.responses[("pr", "list")] = "[]"
        self.repo.responses[("pr", "create")] = "https://github.com/o/r/pull/7"
        url = gitops.ship(self.repo, "feat: x\n\nWhy.", check=["true"], out=io.StringIO())
        self.assertEqual(url, "https://github.com/o/r/pull/7")
        self.assertIn("feature/x", sh(self.path, "git", "ls-remote", "--heads", "origin"))
        create = next(c for c in self.repo.calls if c[:2] == ("pr", "create"))
        self.assertEqual(create[create.index("--title") + 1], "feat: x")
        self.assertIn("Why.", create[create.index("--body") + 1])

    def test_a_create_whose_answer_was_lost_finds_the_pr(self):
        sh(self.path, "git", "checkout", "-q", "-b", "feature/x")
        (self.path / "new").write_text("x")
        listed = ["[]", '[{"number": 7, "url": "https://github.com/o/r/pull/7"}]']
        self.repo.responses[("pr", "list")] = lambda args: (
            listed.pop(0) if len(listed) > 1 else listed[0]
        )

        def create(args):
            raise gitops.GitError("gh pr create: connection reset by peer")

        self.repo.responses[("pr", "create")] = create
        url = gitops.ship(self.repo, "feat: x", check=["true"], out=io.StringIO())
        self.assertEqual(url, "https://github.com/o/r/pull/7")
        listed[:] = ["[]"]  # the create never reached GitHub: the error stands
        sh(self.path, "git", "commit", "-q", "--allow-empty", "-m", "more")
        with self.assertRaisesRegex(gitops.GitError, "connection reset"):
            gitops.ship(self.repo, "feat: y", check=["true"], out=io.StringIO())


class LandTest(RepoCase):
    def test_red_ci_is_not_merged_and_says_why(self):
        self.repo.responses[("pr", "view")] = '{"state": "OPEN", "headRefName": "f", "files": []}'
        self.repo.responses[("pr", "checks")] = (
            '[{"name": "Tests", "bucket": "fail", '
            '"link": "https://github.com/o/r/actions/runs/42/job/1"},'
            '{"name": "Hooks", "bucket": "pass", "link": ""}]'
        )
        self.repo.responses[("run", "view")] = "Tests\tstep\tAssertionError: 1 != 2"
        out = io.StringIO()
        with self.assertRaisesRegex(gitops.GitError, "not merged"):
            gitops.land(self.repo, 9, out=out, sleep=lambda s: None)
        self.assertIn("failed: Tests", out.getvalue())
        self.assertIn("AssertionError: 1 != 2", out.getvalue())
        self.assertFalse(any(c[:2] == ("pr", "merge") for c in self.repo.calls))

    def answers(self, key, *replies):
        """`gh <key...>` answers each reply in turn, then repeats the last."""
        left = list(replies)

        def answer(args):
            reply = left.pop(0) if len(left) > 1 else left[0]
            if isinstance(reply, Exception):
                raise reply
            return reply

        self.repo.responses[key] = answer

    def test_a_repo_without_workflows_is_not_waited_on(self):
        self.answers(("pr", "checks"), gitops.GitError("gh pr checks: no checks reported"))
        naps = []
        self.assertEqual(gitops.wait_for_checks(self.repo, 9, sleep=naps.append), [])
        self.assertEqual(naps, [])

    def test_checks_not_reported_yet_are_waited_for(self):
        (self.path / ".github" / "workflows").mkdir(parents=True)
        (self.path / ".github" / "workflows" / "ci.yml").write_text("on: push\n")
        self.answers(
            ("pr", "checks"),
            gitops.GitError("gh pr checks: no checks reported on the 'feature/x' branch"),
            '[{"name": "Tests", "bucket": "pending", "link": ""}]',
            '[{"name": "Tests", "bucket": "pass", "link": ""}]',
        )
        naps = []
        checks = gitops.wait_for_checks(self.repo, 9, sleep=naps.append)
        self.assertEqual((checks[0]["bucket"], len(naps)), ("pass", 2))
        self.answers(("pr", "checks"), gitops.GitError("gh pr checks: HTTP 502"))
        with self.assertRaisesRegex(gitops.GitError, "502"):
            gitops.wait_for_checks(self.repo, 9, sleep=naps.append)

    def test_main_ci_is_waited_for_on_the_merge_commit(self):
        self.answers(
            ("run", "list"),
            "[]",
            '[{"status": "in_progress", "conclusion": ""}]',
            '[{"status": "completed", "conclusion": "success"}]',
        )
        naps = []
        self.assertEqual(gitops.wait_for_main_ci(self.repo, "abc123", sleep=naps.append), "success")
        self.assertEqual(len(naps), 2)
        asked = next(c for c in self.repo.calls if c[:2] == ("run", "list"))
        self.assertEqual(asked[asked.index("--commit") + 1], "abc123")
        self.assertIn("push", asked)
        self.answers(("run", "list"), '[{"status": "completed", "conclusion": "cancelled"}]')
        self.assertEqual(gitops.wait_for_main_ci(self.repo, "abc123"), "cancelled")

    def test_main_ci_that_never_appears_or_never_ends_is_none(self):
        self.answers(("run", "list"), "[]")
        self.assertIsNone(gitops.wait_for_main_ci(self.repo, "abc", appear=0, sleep=lambda s: None))
        self.answers(("run", "list"), '[{"status": "queued", "conclusion": ""}]')
        self.assertIsNone(
            gitops.wait_for_main_ci(self.repo, "abc", timeout=0, sleep=lambda s: None)
        )

    def land_from(self, path, lost=None):
        """Land feature/x from `path` with GitHub faked: merge squashes it into origin's main,
        the API call deletes origin's branch. `lost`: the merge call fails on a dropped
        connection, "after" the merge went through or "before" it reached GitHub."""
        repo = FakeGh(path)
        repo.responses = self.repo.responses
        merged = []

        def view(args):
            if args[-1] == "state":
                return json.dumps({"state": "MERGED" if merged else "OPEN"})
            if args[-1] == "mergeCommit":
                return "{}"
            return '{"state": "OPEN", "headRefName": "feature/x", "files": []}'

        self.repo.responses[("pr", "view")] = view

        def merge(args):
            if lost != "before":
                clone = self.path.parent / "github"
                sh(self.path.parent, "git", "clone", "-q", str(self.remote), str(clone))
                sh(clone, "git", "merge", "-q", "--squash", "origin/feature/x")
                sh(clone, "git", "-c", "user.name=gh", "-c", "user.email=g@h", "commit", "-qm", "x")
                sh(clone, "git", "push", "-q", "origin", "main")
                merged.append(1)
            if lost:
                raise gitops.GitError("gh pr merge: read: connection reset by peer")

        self.repo.responses[("pr", "merge")] = merge
        self.repo.responses[("api", "-X")] = lambda args: sh(
            self.path, "git", "push", "-q", "origin", "--delete", "feature/x"
        )
        out = io.StringIO()
        self.landed = gitops.land(repo, 9, wait=False, out=out)
        return repo, out.getvalue()

    def assert_gone(self):
        self.assertEqual(sh(self.path, "git", "branch", "--list", "feature/x"), "")
        self.assertNotIn("feature/x", sh(self.path, "git", "ls-remote", "--heads", "origin"))

    def test_lands_while_another_worktree_has_main(self):
        self.branch("feature/x", push=True)
        wt = self.path.parent / "wt"
        sh(self.path, "git", "worktree", "add", "-q", str(wt), "feature/x")
        repo, out = self.land_from(wt)
        self.assertEqual(repo.branch(), "")  # detached: main is the other worktree's
        self.assertEqual(sh(wt, "git", "log", "-1", "--format=%s"), "x")
        self.assertIn("detached (main is checked out in", out)
        self.assert_gone()
        # ...and that checkout, where things run from, is brought up to the merge.
        self.assertIn(": fast-forwarded to", out)
        self.assertTrue(self.landed.synced)
        self.assertEqual(sh(self.path, "git", "log", "-1", "--format=%s"), "x")

    def test_a_main_checkout_with_changes_or_on_a_branch_is_left_and_reported(self):
        self.branch("feature/x", push=True)
        wt = self.path.parent / "wt"
        sh(self.path, "git", "worktree", "add", "-q", str(wt), "feature/x")
        tracked = next(p for p in self.path.iterdir() if p.is_file())
        tracked.write_text("edited")
        _, out = self.land_from(wt)
        self.assertIn("has uncommitted changes: NOT updated", out)
        self.assertFalse(self.landed.synced)
        self.assertEqual(tracked.read_text(), "edited")

    def test_a_main_checkout_on_another_branch_is_reported(self):
        self.branch("feature/x", push=True)
        wt = self.path.parent / "wt"
        sh(self.path, "git", "worktree", "add", "-q", str(wt), "feature/x")
        sh(self.path, "git", "checkout", "-q", "-b", "feature/other")
        _, out = self.land_from(wt)
        self.assertIn("is on feature/other: NOT updated", out)
        self.assertFalse(self.landed.synced)

    def test_lands_onto_main_when_it_is_free(self):
        self.branch("feature/x", push=True)
        sh(self.path, "git", "checkout", "-q", "feature/x")
        repo, out = self.land_from(self.path)
        self.assertEqual(repo.branch(), "main")
        self.assertEqual(sh(self.path, "git", "log", "-1", "--format=%s"), "x")
        self.assertIn("on main; deleted feature/x", out)
        self.assert_gone()
        # The merge commit: GitHub's when it says, else what origin/main has reached.
        self.assertEqual(self.landed.sha, sh(self.path, "git", "rev-parse", "origin/main"))

    def test_a_merge_whose_answer_was_lost_still_finishes_the_landing(self):
        self.branch("feature/x", push=True)
        sh(self.path, "git", "checkout", "-q", "feature/x")
        repo, out = self.land_from(self.path, lost="after")
        self.assertIn("merged #9", out)
        self.assertEqual(repo.branch(), "main")
        self.assertEqual(sh(self.path, "git", "log", "-1", "--format=%s"), "x")
        self.assert_gone()

    def test_a_merge_that_never_reached_github_fails(self):
        self.branch("feature/x", push=True)
        sh(self.path, "git", "checkout", "-q", "feature/x")
        with self.assertRaisesRegex(gitops.GitError, "connection reset"):
            self.land_from(self.path, lost="before")
        self.assertIn("feature/x", sh(self.path, "git", "ls-remote", "--heads", "origin"))

    def test_a_clean_worktree_of_the_landed_branch_goes_with_it(self):
        self.branch("feature/x", push=True)
        wt = self.path.parent / "wt"
        sh(self.path, "git", "worktree", "add", "-q", str(wt), "feature/x")
        _, out = self.land_from(self.path)  # landed from main's checkout
        self.assertIn("deleted feature/x and its worktree", out)
        self.assertFalse(wt.exists())
        self.assertEqual(sh(self.path, "git", "branch", "--list", "feature/x"), "")

    def test_a_worktree_with_uncommitted_changes_is_kept(self):
        self.branch("feature/x", push=True)
        wt = self.path.parent / "wt"
        sh(self.path, "git", "worktree", "add", "-q", str(wt), "feature/x")
        (wt / "unsaved").write_text("x")
        _, out = self.land_from(self.path)
        self.assertIn("kept feature/x (checked out in", out)
        self.assertEqual(sh(wt, "git", "branch", "--show-current"), "feature/x")


class StartTest(RepoCase):
    def test_a_worktree_on_a_new_branch_from_the_fetched_main(self):
        other = self.path.parent / "other"
        sh(self.path.parent, "git", "clone", "-q", str(self.remote), str(other))
        for key, value in (("user.email", "t@example.com"), ("user.name", "t")):
            sh(other, "git", "config", key, value)
        (other / "later").write_text("x")
        sh(other, "git", "add", "later")
        sh(other, "git", "commit", "-q", "-m", "later")
        sh(other, "git", "push", "-q", "origin", "main")
        out = io.StringIO()
        path = gitops.start(self.repo, "thing", out=out)
        self.assertEqual(path, self.path.resolve().with_name("work-thing"))
        self.assertEqual(sh(path, "git", "branch", "--show-current"), "feature/thing")
        self.assertTrue((path / "later").exists())  # origin/main as fetched, not local main
        self.assertIn("branch: feature/thing from origin/main (", out.getvalue())
        again = gitops.start(gitops.Repo(path), "fix-1", kind="fix", out=io.StringIO())
        self.assertEqual(
            again, self.path.resolve().with_name("work-fix-1")
        )  # beside the main checkout

    def test_refuses_a_taken_name_and_a_name_git_could_misread(self):
        gitops.start(self.repo, "thing", out=io.StringIO())
        with self.assertRaisesRegex(gitops.GitError, "exists"):
            gitops.start(self.repo, "thing", out=io.StringIO())
        for bad in ("-b", "a b", "../x", "A"):
            with self.assertRaisesRegex(gitops.GitError, "lowercase"):
                gitops.start(self.repo, bad, out=io.StringIO())


class StatusTest(RepoCase):
    def test_checkout_worktrees_and_open_prs_in_one_look(self):
        self.branch("feature/done", push=True, merge=True)
        wt = self.path.parent / "wt"
        sh(self.path, "git", "worktree", "add", "-q", str(wt), "feature/done")
        (self.path / "new.txt").write_text("x")
        self.repo.responses[("pr", "list")] = json.dumps([
            {"number": 5, "title": "done", "headRefName": "feature/done", "state": "MERGED",
             "statusCheckRollup": [], "isDraft": False},
            {"number": 6, "title": "wip", "headRefName": "feature/wip", "state": "OPEN",
             "statusCheckRollup": [{"name": "Tests", "status": "COMPLETED", "conclusion": "FAILURE"}],
             "isDraft": False},
        ])  # fmt: skip
        out = io.StringIO()
        gitops.status(self.repo, out=out)
        text = out.getvalue()
        self.assertIn("on main: 1 changed, 0 ahead / 0 behind origin/main", text)
        self.assertIn("?? new.txt", text)
        self.assertIn("[feature/done] 0 changed", text)
        self.assertIn("#5 merged: done · `lab git tidy` removes it", text)
        self.assertIn("#6 open, checks fail: wip [feature/wip]", text)
        self.assertIn("failing: Tests", text)

    def test_one_pr_in_detail(self):
        self.repo.responses[("pr", "view")] = json.dumps({
            "number": 7, "title": "x", "state": "OPEN", "headRefName": "feature/x",
            "baseRefName": "main", "mergeable": "MERGEABLE", "mergeStateStatus": "BLOCKED",
            "reviewDecision": None, "isDraft": False, "url": "https://github.com/o/r/pull/7",
            "mergeCommit": None,
            "statusCheckRollup": [
                {"name": "Hooks", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"name": "Tests", "status": "COMPLETED", "conclusion": "FAILURE",
                 "detailsUrl": "https://github.com/o/r/actions/runs/1/job/2"},
                {"name": "Eval", "status": "IN_PROGRESS", "conclusion": None},
            ],
        })  # fmt: skip
        out = io.StringIO()
        gitops.status(self.repo, pr=7, fetch=False, out=out)
        text = out.getvalue()
        self.assertIn("#7 open, checks fail: x", text)
        self.assertIn("mergeable: mergeable (blocked), review: none", text)
        self.assertIn("checks: 1 fail, 1 pass, 1 pending", text)
        self.assertIn("fail    Tests  https://github.com/o/r/actions/runs/1/job/2", text)
        self.assertIn("pending Eval", text)


LABELS = """
[types.feat]
color = "1D76DB"
description = "Adds a capability"
[types.fix]
color = "d73a4a"
[areas.evals]
color = "fbca04"
paths = ["evals/", "light_labs/evals/"]
[areas.git]
color = "bfdadc"
paths = ["light_labs/gitops.py"]
[states.idea]
color = "c2e0c6"
[keep]
labels = ["dependencies"]
"""


class LabelsTest(RepoCase):
    def setUp(self):
        super().setUp()
        (self.path / ".github").mkdir()
        (self.path / ".github/labels.toml").write_text(LABELS)

    def test_labels_for_a_pr(self):
        labels, keep = gitops.load_labels(self.repo)
        self.assertEqual(keep, {"dependencies"})
        got = gitops.labels_for(
            "feat(evals): add a stage", ["evals/stages/x.yaml", "light_labs/gitops.py"], labels
        )
        self.assertEqual(got, ["type: feat", "area: evals", "area: git"])
        self.assertEqual(gitops.labels_for("Rename things", ["README.md"], labels), [])
        self.assertIn("state: idea", labels)
        self.assertNotIn("state: idea", gitops.labels_for("idea: x", ["evals/a"], labels))

    def test_sync_plans_create_update_and_prune_but_keeps_tool_labels(self):
        self.repo.responses[("label", "list")] = (
            '[{"name": "type: feat", "color": "1d76db", "description": "Adds a capability"},'
            '{"name": "type: fix", "color": "000000", "description": ""},'
            '{"name": "bug", "color": "d73a4a", "description": ""},'
            '{"name": "dependencies", "color": "0366d6", "description": ""}]'
        )
        changes = gitops.sync_labels(self.repo, prune=True, out=io.StringIO())
        plan = {(verb, name) for verb, name, _ in changes}
        self.assertEqual(
            plan,
            {("update", "type: fix"), ("create", "area: evals"), ("create", "area: git"),
             ("create", "state: idea"), ("delete", "bug")},
        )  # fmt: skip
        self.assertFalse(
            any(c[:2] in (("label", "create"), ("label", "delete")) for c in self.repo.calls)
        )

    def test_label_prs_adds_only_whats_missing(self):
        self.repo.responses[("pr", "view")] = (
            '{"title": "fix: x", "files": [{"path": "evals/a.go"}],'
            ' "labels": [{"name": "type: fix"}, {"name": "dependencies"}]}'
        )
        self.repo.responses[("label", "list")] = '[{"name": "area: evals"}, {"name": "type: fix"}]'
        added = gitops.label_prs(self.repo, [7], out=io.StringIO())
        self.assertEqual(added, {7: ["area: evals"]})
        edit = next(c for c in self.repo.calls if c[:2] == ("pr", "edit"))
        self.assertEqual(edit, ("pr", "edit", "7", "--add-label", "area: evals"))

    def test_labels_not_synced_yet_are_skipped_with_a_note(self):
        self.repo.responses[("pr", "view")] = '{"title": "feat: x", "files": [], "labels": []}'
        self.repo.responses[("label", "list")] = "[]"
        out = io.StringIO()
        self.assertEqual(gitops.label_prs(self.repo, [7], out=out), {7: []})
        self.assertIn("lab git labels --apply", out.getvalue())
        self.assertFalse(any(c[:2] == ("pr", "edit") for c in self.repo.calls))

    def test_no_labels_file_means_no_labelling(self):
        (self.path / ".github/labels.toml").unlink()
        self.assertEqual(gitops.label_prs(self.repo, [7], out=io.StringIO()), {})
        self.assertEqual(self.repo.calls, [])


class ChecksStateTest(unittest.TestCase):
    def test_rollup(self):
        ok = {"status": "COMPLETED", "conclusion": "SUCCESS"}
        self.assertEqual(gitops.checks_state([]), "none")
        log = "\n".join(
            f"job\tUNKNOWN STEP\t2026-11-09T09:16:18.1Z {line}"
            for line in ["setup", "\x1b[31mError: Invalid resource type", "##[error]exit 1",
                         *["cleanup"] * 50]
        )  # fmt: skip
        got = gitops.failed_lines(log)
        self.assertEqual(got[:3], ["setup", "Error: Invalid resource type", "##[error]exit 1"])
        self.assertEqual(len(got), 5)
        self.assertEqual(len(gitops.failed_lines("a\tb\tno marker")), 1)
        noisy = "\n".join(
            f"job\tstep\t2026-11-09T09:16:18.1Z {line}"
            for line in ["ok", "ERROR: test_x (tests.T.test_x)", "-" * 70,
                         "Traceback (most recent call last):", "TypeError: no", "",
                         *["GET / 200"] * 60, "##[error]exit 1"]
        )  # fmt: skip
        got = gitops.failed_lines(noisy)
        self.assertEqual(got[0], "ERROR: test_x (tests.T.test_x)")
        self.assertIn("TypeError: no", got[:5])
        self.assertEqual((got[got.index("...") + 1], got[-1]), ("GET / 200", "##[error]exit 1"))
        self.assertEqual(len(got), gitops.TRACE_LINES + 1 + 41)  # the failure, ..., the window
        run = {"name": "title", "workflowName": "PR title", "status": "COMPLETED"}
        old = {**run, "conclusion": "CANCELLED", "startedAt": "2026-11-08T18:45:24Z"}
        new = {**run, "conclusion": "SUCCESS", "startedAt": "2026-11-08T18:46:25Z"}
        self.assertEqual(gitops.checks_state([old, new]), "pass")  # superseded, not failed
        self.assertEqual(gitops.failing_checks([new, old]), [])
        self.assertEqual(gitops.checks_state([{**new, "conclusion": "FAILURE"}, old]), "fail")
        self.assertEqual(gitops.checks_state([ok]), "pass")
        self.assertEqual(gitops.checks_state([ok, {"status": "IN_PROGRESS"}]), "pending")
        bad = {"status": "COMPLETED", "conclusion": "FAILURE"}
        self.assertEqual(gitops.checks_state([ok, bad, {"status": "QUEUED"}]), "fail")


if __name__ == "__main__":
    unittest.main()


class CiTest(RepoCase):
    RUNS = (
        {"databaseId": 7, "workflowName": "CI", "status": "completed", "conclusion": "failure",
         "headSha": "abc1234def", "headBranch": "main", "event": "push",
         "createdAt": "2026-10-12T23:00:00Z"},
        {"databaseId": 6, "workflowName": "Python next", "status": "completed",
         "conclusion": "success", "headSha": "abc1234def", "headBranch": "main",
         "event": "schedule", "createdAt": "2026-10-12T12:00:00Z"},
        {"databaseId": 5, "workflowName": "CI", "status": "completed", "conclusion": "success",
         "headSha": "0001234def", "headBranch": "main", "event": "push",
         "createdAt": "2026-10-11T23:00:00Z"},
    )  # fmt: skip

    def view(self, args):
        if "--log-failed" in args:
            return "Tests\tstep\tAssertionError: 1 != 2\nTests\tstep\t##[error]exit 1"
        if "jobs" in args:
            return '{"jobs": [{"name": "Tests", "conclusion": "failure"}, {"name": "Hooks", "conclusion": "success"}]}'
        return json.dumps(self.RUNS[0])

    def test_latest_run_of_each_workflow_and_why_one_failed(self):
        self.repo.responses[("run", "list")] = json.dumps(list(self.RUNS))
        self.repo.responses[("run", "view")] = self.view
        out = io.StringIO()
        self.assertFalse(gitops.ci(self.repo, out=out, now=NOW))
        text = out.getvalue()
        self.assertIn("failure     CI  main@abc1234  push  1h ago  run 7", text)
        self.assertIn("success     Python next  main@abc1234  schedule  12h ago  run 6", text)
        self.assertNotIn("run 5", text)  # an older CI run
        self.assertIn("--- CI (run 7): Tests", text)
        self.assertIn("AssertionError: 1 != 2", text)
        asked = next(c for c in self.repo.calls if c[:2] == ("run", "list"))
        self.assertEqual(asked[asked.index("--branch") + 1], "main")

    def test_all_green_passes_and_reads_no_log(self):
        self.repo.responses[("run", "list")] = json.dumps(list(self.RUNS[1:]))
        out = io.StringIO()
        self.assertTrue(gitops.ci(self.repo, workflow="CI", out=out, now=NOW))
        self.assertFalse(any(c[:2] == ("run", "view") for c in self.repo.calls))
        asked = next(c for c in self.repo.calls if c[:2] == ("run", "list"))
        self.assertEqual(asked[asked.index("--workflow") + 1], "CI")

    def test_wait_holds_until_no_run_is_going_and_a_pr_names_the_branch(self):
        going = [dict(self.RUNS[1], status="in_progress", conclusion="")]
        replies = [json.dumps(going), json.dumps(going), json.dumps(list(self.RUNS[1:2]))]
        self.repo.responses[("run", "list")] = lambda a: (
            replies.pop(0) if len(replies) > 1 else replies[0]
        )
        self.repo.responses[("pr", "view")] = '{"headRefName": "feature/x"}'
        naps, out = [], io.StringIO()
        self.assertTrue(gitops.ci(self.repo, pr=9, wait=True, out=out, sleep=naps.append, now=NOW))
        self.assertEqual(len(naps), 2)
        asked = next(c for c in self.repo.calls if c[:2] == ("run", "list"))
        self.assertEqual(asked[asked.index("--branch") + 1], "feature/x")
        out = io.StringIO()
        self.repo.responses[("run", "list")] = json.dumps(going)
        self.assertFalse(
            gitops.ci(self.repo, wait=True, timeout=0, out=out, sleep=naps.append, now=NOW)
        )
        self.assertIn("still running after 0 min", out.getvalue())
        self.assertIn("in_progress Python next", out.getvalue())

    def test_one_run_by_id_and_a_branch_with_no_runs(self):
        self.repo.responses[("run", "view")] = self.view
        out = io.StringIO()
        self.assertFalse(gitops.ci(self.repo, run=7, out=out, now=NOW))
        self.assertIn("run 7", out.getvalue())
        self.assertFalse(any(c[:2] == ("run", "list") for c in self.repo.calls))
        self.repo.responses[("run", "list")] = "[]"
        out = io.StringIO()
        self.assertTrue(gitops.ci(self.repo, branch="feature/none", out=out))
        self.assertEqual(out.getvalue(), "no runs on feature/none\n")
