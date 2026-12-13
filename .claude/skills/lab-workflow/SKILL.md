---
name: lab-workflow
description: How changes land in light-labs (and PJ's other repos) with `lab git`. Use before committing, pushing, opening or merging a PR, or cleaning up branches.
audience: [auto]
---

1. Branch first: never commit to `main`. Name branches `feature/<topic>` or `fix/<topic>`.
   Re-check `git branch --show-current` after any checkout, stash or rebase.
2. Ship with `lab git ship -F <msg-file> [--body-file <pr-body>]`: it runs `just check`,
   and only if that passes commits everything, pushes and opens (or finds) the PR. Its
   output is the summary; don't re-run `git status`/`git log`/`gh pr view` after it. Never
   use `--no-verify`. The message: conventional prefix (`feat:`, `fix:`, `ci:`, `docs:`,
   `chore:`) and the Co-Authored-By trailer. The PR body: `## Summary` (1-3 bullets),
   `## Test plan`, attribution line. Keep README and `docs/` in step in the same PR.
   Doing it by hand instead: `just check && PREPUSH_ACK=1 git push -u origin HEAD` (this
   repo opted into the ack; gate with `&&`).
3. `main` has a ruleset with no bypass: changes arrive by PR and `CI Success` must pass.
   When PJ asks for the merge: `lab git land <n>`. It waits for CI, merges only on green
   (on red it prints the failing job's log tail), squash-merges on GitHub and deletes the
   branch there. Locally it moves to `main` (detached at `origin/main` when another
   worktree has `main`) and deletes the branch unless another worktree has it open.
   Landing from a worktree, it fast-forwards the main checkout when that is on `main`
   with no tracked changes; otherwise it says "NOT updated" and exits non-zero, as it
   does when a redeploy fails (each target is tried; retry with `lab deploy <target>`).
   In the lab the scheduled jobs run the `lab` release, not a checkout: once main's own
   CI is green on the merge commit (about 3 more minutes; red or cancelled deploys
   nothing and exits non-zero), `land` deploys that commit and restarts the phone page and the Dagster daemon (not during a Dagster
   run: then it prints the command to run later). `lab deploy lab --rollback` goes back
   one release.
   `lab git` tries a GitHub call again when the connection drops (three tries). When the
   answer to a merge or a PR create was lost, `land` and `ship` look at what GitHub has
   and carry on from there, so a rerun is safe either way.
4. Where things stand: `lab git status`, one call, not `git status`/`log`/`branch`/
   `worktree list` or `gh pr view`/`checks`. It fetches, then shows this checkout
   (branch, changes, ahead/behind main and upstream, last commit, its PR), every other
   worktree with its PR and whether `tidy` would remove it, and open PRs with failing
   check names. `lab git status --pr <n>`: one PR's state, mergeability, review, every
   check that isn't passing with its link, and the merge commit. `lab git tidy` lists
   merged or abandoned branches and worktrees, and detached worktrees already on `main`
   (what `land` leaves behind). `tidy --apply` deletes, so run it only
   when PJ asks; `review` rows are never deleted.
   CI outside a PR's checks: `lab git ci`, one call, not `gh run list`/`watch`/`view
   --log-failed`. It shows each workflow's latest run on main (`--branch`, `--pr <n>`,
   `--workflow <name>`, or one run by id), and under a red one its failed jobs and the
   log lines that say why. `--wait` holds until none is queued or running. Exit 1 when
   a run shown did not pass.
5. `lab git` works in any of PJ's repos (`lab git -C ~/<repo> ...`).
6. Labels come from `.github/labels.toml`: `ship` labels its PR; `lab git label` backfills
   open PRs. `lab git labels --apply` (and `--prune`) changes the repo's label set, so
   only when PJ asks. A new top-level area of the code gets an `[areas.<name>]` entry in
   the same PR.
7. Robot ideas go to GitHub issues, not straight into code: `gh issue create --label
   "state: idea" --label "area: <robot>"`, title `<robot>: <capability>`, body with what
   and why. PJ decides when one gets built. A robot without an `area:` label yet
   (`gh label list`): leave that label off; the title names it, and its first PR adds
   `[areas.<robot>]` (rule 6).
8. Before starting work on a robot, check nobody else is on it:
   `gh issue list --label "area: <robot>" --label "state: claimed"` and `gh pr list`
   (look for its `area:` label or `light_labs/agents/<robot>/` in the files). On overlap,
   stop and tell PJ. To claim: `gh issue edit <n> --remove-label "state: idea" --add-label
   "state: claimed"`, then `gh issue develop <n> --name feature/<topic> --base main`
   (creates the branch on GitHub, linked on the issue) and work on that same branch:
   `git fetch -q origin && git worktree add ../light-labs-<topic> feature/<topic>`. The
   PR body says `Closes #<n>`. Dropping the work unmerged: put the label back to
   `state: idea` and comment why, so the claim does not outlive the branch.
9. Another session may hold the main checkout (`git -C ~/light-labs branch --show-current`
   is not `main`, or has changes). Work in a worktree: `lab git start <topic>`, one call, not
   `git fetch`/`worktree add`/`branch`/`status`: it fetches and makes
   `../light-labs-<topic>` on `feature/<topic>` from origin/main (`--type fix` for
   `fix/<topic>`); for a claimed issue, use the branch from rule 8. `lab git land <n>`
   run from the main checkout removes that worktree with the branch when it has no
   uncommitted changes.
10. Never commit `.env`, `var/`, or any `memory.md`; they hold deployment details about
   other people's systems. `scripts/gitleaks.sh` and push protection are the backstop,
   not the plan.
