# Roll's repo chores: Dependabot PRs

```bash
lab roll chores -C ~/data-engineering                   # dry run: what would merge, what holds
lab roll chores -C ~/data-engineering --apply --admin   # merge what Claude approves, queue the rest
lab roll chores --all --apply [--text]                  # every repo in ROLL_CHORES_REPOS
lab roll scorecard                                      # Roll against Claude and PJ, by brain and tier
```

In Roll's Telegram chat: `/chores` runs `--all --apply` and texts the summary (merges and
holds per repo); `/chores dry` shows what would merge. One run at a time.

`ROLL_CHORES_REPOS` in `.env` lists the checkouts, comma-separated; `:admin` on a repo
makes its merges go past a required review, the standing form of `--admin` below:

```bash
ROLL_CHORES_REPOS=~/data-engineering:admin,~/light-labs
```

`just roll-chores-install` adds a LaunchAgent that runs `--all --apply --text` at 17:30
every day (after work hours, so Roll's local answer is recorded too).

Roll has no merge rights. She answers; Claude ("big brother", `claude -p` on PJ's
subscription) decides; code guards both.

| Step | Who | What |
|---|---|---|
| Answer | Roll, local (`ROLL_CHORES_BRAIN`, default Roll's `model` in `dln.json`) | "Safe to merge with no human review?" yes/no by token probability, from her rules, the PR and what code found in the repo (below). Recorded; acted on only in a tier she has earned ("Earning patch"). Skipped while a fight runs. |
| Guard | code | Dependabot author, CI green, mergeable, not paused by the repo's own `dependabot.yml` ("A repo's pause"), and main has not changed the PR's directory (`.github/` for root PRs; every directory its files are in for a grouped PR) since its head: CI that never ran against current code doesn't count. Otherwise HOLD without calling Claude; a stale PR gets `@dependabot rebase` on `--apply` and is decided again at its new head. CI still running or mergeability `UNKNOWN` (GitHub recomputes it after every push to main) is not a decision: the PR shows `later`, nothing is recorded, and the next run decides. |
| Decide | Claude, cheapest first | Every review starts at haiku and climbs `ROLL_CHORES_LADDER` (default `haiku,sonnet,opus`) only while it isn't settled; see below. Haiku reads the PR only; the rungs above get read-only Read/Grep/Glob in the repo. Each rung answers MERGE, HOLD or ESCALATE, and critiques Roll's answer. |
| Merge | code, `--apply` only | `gh pr merge --squash --match-head-commit <reviewed sha>`, plus `--admin` when the run passes it; the squash body says who decided. At most one merge per directory per run (lock files conflict; Dependabot rebases the rest) and 10 in 24 hours across repos. Past the cap a PR is `later`, checked before Roll or Claude is asked, and nothing is recorded. |

## What Roll reads

Big brother's upper rungs grep the repo before they answer; Roll cannot, so code does the
mechanical part for her (`light_labs/agents/roll/evidence.py`) and her prompt
(`chores.roll_state`) is three parts:

| Part | Content |
|---|---|
| Rules (`chores.GUIDE`) | When yes, when no: big brother's rules plus what his critiques said she got wrong (a "breaking" heading in a dev tool's notes, a dropped Python older than the project's, cut notes). |
| The PR (`chores.state`) | Title, bump, files, CI, notes. A grouped PR lists its packages and the largest jump. Big brother reads this part only. |
| What code found | CI jobs that ran and passed and the ones skipped (jobs named for the PR's directory first); the project's `requires-python` and pinned Python; where `pyproject.toml` declares the package, or that only the lock file names it; the Python files that import it; for an Action, the workflows that use it and whether each ran on this PR; for a Terraform provider, the `.tf` files that name it. |

Evidence is read through git at the PR's head when the checkout has that commit, else at
`origin/main`; never the working tree. The lines are stored on the queue item
(`facts.evidence`). `chores.ANSWER` numbers her prompt and is recorded with each answer:
the scorecard and the calibration pairs keep answers to different prompts apart.

## The harness, and what is kept apart from it

A one-token answer does not weigh a line of evidence against a rule. Where a fact code
already reads decides the matter, code decides it (`chores.veto`, `HARNESS` 2):

| Veto | Fact |
|---|---|
| Action not run | A workflow that uses the bumped Action did not run on this PR (`facts.unrun`). |

`HARNESS` 1 also vetoed a Terraform provider above a patch (CI tests providers against a
mock). It was written from two holds made under `REVIEW` 1 that `REVIEW` 4 relabelled
to merge, and was dropped 2026-12-07.

A veto turns a yes into a no and never the reverse. It is recorded beside her answer,
never over it, so the model and the harness can each be scored alone and a later model
can be replayed on the same inputs:

| Field on `roll` | Whose | Meaning |
|---|---|---|
| `choice`, `p_raw` | the model's | Her answer and its probability. Never rewritten. |
| `p_yes` | calibration's | `p_raw` through the fitted map, when there is one. |
| `brain`, `answer`, `prompt` | | The model, the number of the prompt she was given (`ANSWER`) and that prompt's hash. |
| `veto`, `final`, `harness` | the harness's | The rule that fired (or none), the answer after it, and the rules' number (`HARNESS`). |

Big brother is told her `choice`, so his critique is of the model. The stage and the
calibration pairs score `choice` and `p_raw`; the scorecard has a row for the model and a
row for the model under the harness. The item also keeps everything she read
(`facts`, with the notes as shown and the evidence lines) and the lab commit that ran.

## Prompt versions

Two prompts move the numbers, and each has a version in `chores.py`:

| Number | Whose prompt | Covers | Recorded on |
|---|---|---|---|
| `ANSWER` | Roll's | `QUESTION`, `GUIDE`, the layout of `roll_state` | `roll.answer`, `roll.prompt` |
| `REVIEW` | big brother's | `BIG_BROTHER`, the tools notes, the layout of `state` | every rung of `ladder`, `big_brother.review`, `big_brother.prompt` |

Big brother's verdict is the label, so `REVIEW` is the version of what a label means.
`prompt` is a hash of the text at that number (`answer_prompt`, `review_prompt`). A test
pins each number to its hash: text edited under an unchanged number fails `just check`.
Old text is not copied anywhere; it is in git at the commit `chores.REVIEWS` names.

| `REVIEW` | From (UTC) | Commit | Change |
|---|---|---|---|
| 1 | 2026-10-21 | `78e23e6` | One model, MERGE or HOLD. |
| 2 | 2026-11-14 14:53 | `3440709` | The ladder and ESCALATE. No review ran under it. |
| 3 | 2026-11-15 02:20 | `b5f3f82` | Cut-off notes and passing dev dependencies are routine; tools above haiku. |
| 4 | 2026-12-07 01:22 | `fafb9e8` | A grouped PR lists its packages. |
| 5 | 2026-12-08 | #189 | The reason first, the verdict on the last line. Asked for the verdict first, haiku wrote MERGE and then a reason for a HOLD: 8 of 18 calls on a yanked dev-dependency patch, 0 of 18 after. |

`ANSWER` 3 (2026-12-08) adds one rule to `GUIDE`: no when the notes themselves warn
against installing the release (yanked, withdrawn, "do not upgrade").

A record from before the number was written gets its version from its `created` time
(`chores.review_of`). `ANSWER` 1 is every answer with no `answer` field.

## The ladder

Code sets a tier from the bump: patch of lock files only; minor; major (0.x minor counts,
and so do files beyond lock files). A grouped PR is major, except a group of one
dependency across directories (`group-by: dependency-name`; its title carries no
versions), which takes the largest of its jumps from the PR body. Notes that mention a
breaking change, deprecation or removal go one tier up. The tier no longer picks the model; it sets the floor, the lowest
rung whose MERGE stands alone (patch: haiku, minor: sonnet, major: opus).

| A rung answers | What happens |
|---|---|
| MERGE at or above the floor | merged |
| MERGE below the floor | the next rung is asked; if it says MERGE too, merged (a major bump two cheaper models agree on never reaches opus) |
| HOLD | final, except from the bottom rung, whose HOLD is checked by the next one before it costs PJ's time |
| ESCALATE or no verdict | the next rung is asked; from the top rung it is a HOLD for PJ |
| Two different verdicts in one reply | an ESCALATE. Haiku has written `MERGE`, then "Actually, I'm giving HOLD"; read by its first line that was a MERGE (data-engineering #291 and #450, both confirmed by sonnet; #291 settled below its opus floor because of it) |
| A failed call | the next rung is asked; when the last rung asked failed too, the PR is `later`: nothing is recorded and the next run decides (Claude being unreachable is not a judgment of the PR) |

The PR's notes are cut at 3,000 characters; the prompt says a cut is not a reason to
ESCALATE (the first dry run sent ruff patch bumps to opus over it), and that `deps-dev`
with green CI is routine. Rungs don't see each other's answers. Every rung asked is recorded on the queue item
(`ladder`: model, verdict, question, why, critique of Roll, seconds, cost), and
`big_brother` is the rung that decided.

A repo that requires a human review (data-engineering) refuses the merge unless the run
passes `--admin`, which uses PJ's repo-admin bypass: Claude's review stands in for PJ's.
Opt in per run, per repo. Required checks have no bypass, so CI must still pass.

## A repo's pause, and advisories

A repo that does not want a bump says so in its `.github/dependabot.yml`, and Dependabot
still opens security updates past it. Code holds those without asking Claude
(`chores.paused`), reading the file on the default branch from GitHub once per run:

| In the entry for the PR's ecosystem | Held |
|---|---|
| `open-pull-requests-limit: 0` | every PR of that ecosystem |
| `ignore` with a `dependency-name` and no `versions` or `update-types` | PRs that bump a package the name matches (`hashicorp/*`) |

The ecosystem is read from the branch (`dependabot/<ecosystem>/...`) and matched without
the directory, so one paused entry holds its ecosystem. The hold is texted like any other
and merges on PJ's tap. It makes no label and no fixture. Once the repo lifts the pause
the PR is decided again at the same head. A file that can't be read holds nothing.

The pause is for a vendor advisory: `watch.WATCHES` names the advisory, the repo and the
PR prepared there to lift the hold (`light_labs/agents/roll/watch.py`). On a run with
`--all --apply` Roll reads each advisory at most once a week and adds to her summary:

| When | She says |
|---|---|
| The advisory was edited since she last read it | The date, its title, the first 300 characters and the PR that lifts the hold |
| No edit for 28 days | That, and that the hold is still on |
| The lift PR was closed unmerged | That nothing lifts the hold now; the watch stops |

She does not judge whether the advisory is over: it is edited in place with the old
entries left below, so no phrase in it says so. PJ reads it and merges the lift PR, which
ends the watch. State is `var/roll/watch.json`.

| Advisory | Hold | Lifted by |
|---|---|---|
| HCSEC-2026-64 (HashiCorp CI breach, 2026-12-05) | data-engineering: the `terraform` entry and `hashicorp/*` Actions | data-engineering #474 |

## Holds: a dialogue until the merge

After a run with `--apply` (from `/chores` or the schedule), Roll texts each new hold once,
with buttons (`light_labs/agents/roll/holds.py`):

| Button | What happens |
|---|---|
| Fix it | Claude works the hold in a throwaway worktree of the PR's branch, with Read, Grep, Glob, Edit and Write and no shell. `ROLL_FIX_LADDER` (default `sonnet,opus`), cheapest first. Code commits and pushes what it changed, then waits for CI. Green: Roll texts the fix with a Merge button. Red, or the model is stuck: the next rung tries, up to 3 automatic attempts per PR. |
| Merge | Shown only while CI is green. Squash-merges the head PJ was shown (`--match-head-commit`), with `--admin` for repos marked `:admin`. |
| Leave | No more texts for this hold; it stays in the queue. |

Replying to a hold's message is the next turn: PJ's words go to Claude with everything said
so far, and the answer (and any fix) comes back with the buttons. A fix PJ steered that
ends red waits for him and does not climb.

When the ladder is spent Roll offers `ROLL_FIX_TOP` (default `claude-fable-5-2`), called
only on PJ's tap, and suggests opening Heeler to finish the PR with Auto. Caps: 3
automatic attempts per PR, 5 Claude turns in 24 hours across PRs.

Guards, all in code:

- A fix that touches `.github/` is not pushed. The prompt also forbids weakening tests or
  lint rules; CI and PJ's tap are what check that.
- A PR with a fix merges only on PJ's tap. The queue item moves to the pushed head, and a
  chores run holds any PR with a commit Dependabot didn't write without asking Claude.
- Pushing to a Dependabot branch stops Dependabot rebasing it.

Each turn is recorded in the item's `dialogue`: who (PJ or the model), FIXED / ANSWER /
STUCK, the text, files changed, the commit, seconds and cost. A hold PJ merges untouched
is a `merge` label for the `dependabot-merge` stage, as before; one that needed a fix
keeps its `hold` label.

## The record

Each decision is a queue item in `var/roll/queue/` (kind `dependabot`): Roll's answer and
probability, Claude's model, verdict, reason and critique, and the PR facts. Holds stay
pending; when PJ merges or closes the PR, the next run records that in `reason`. A rebase
re-decides the PR.

`lab roll scorecard` per brain and prompt, then per tier, one row per PR (its latest
review; a rebase is not a second PR): agreement with Claude, false yeses (Roll said merge, Claude
held: the costly mistake), holds PJ merged anyway (Claude too cautious), Claude calls made
and which rung settled each review. A tier that haiku settles almost every time is the
next one for Roll to earn; one that keeps climbing shows what the cheap rungs can't see.

## The weapon

```bash
lab roll chores-fixtures                              # append new Claude-reviewed PRs
lab roll chores-fixtures --rebuild                    # write every fixture again from the record
lab roll chores-relabel data_engineering_247          # label fixtures again at the current REVIEW
just eval dependabot-merge mega-man,proto-14b,bass 3  # the fight (ask PJ first)
```

`evals/stages/dependabot-merge.yaml` holds one fixture per Claude-reviewed PR, its latest
review: the record's facts plus the PR's notes, refetched (Dependabot PRs in public repos
are public, so no rewrite). Label `merge` / `hold` is Claude's verdict, or `merge` when PJ
merged a hold himself; a close carries no label (Dependabot closes what it supersedes).
PRs code held never reached Claude and make no fixture, and neither does a review Claude
never answered. Each fixture carries the date it was reviewed and her input as recorded;
for records from before 2026-12-06, which kept neither the notes nor the evidence,
`chores-fixtures` refetches the notes and reads the repo as it is today. Rebuild after a
change to what Roll is shown. The stage scores the same
`chores.answer` call a run records.

Each fixture carries the `REVIEW` its label was made under. A label from an old `REVIEW`
can be made again: `chores-relabel` runs the current ladder on the fixture's own text, as
a live review would, without Roll's answer. The new label goes in `expect` with `source:
relabel`; `relabel` keeps its verdict, reason, rungs, `REVIEW`, prompt hash, date and the
commit of the repo the rungs with tools read; `original` keeps the label it replaced and
is never rewritten. The rungs with tools read the repo as it is on the relabel date, not
as it was at the first review: a relabel says what the current standard decides now. PJ's
own labels are not relabelled. A rebuild carries relabels over unless the record has a
newer review.

A wrong answer merges without review, so the bar is 0.95 and zero false yeses (PJ
2026-10-29), earned per tier, patch first; an earned tier stops calling Claude. Patch
has its own bar, below.

## Earning patch

A patch-tier PR is lock files only, CI green, notes with no risk word. Nearly all of
them merge, so "zero false yeses" has no hold to be measured on and a constant yes
passes it. Patch is earned on two claims measured apart, then a staged rollout (PJ
2026-12-07). `lab roll earning` prints where each stands.

| Claim | Measured on | Number |
|---|---|---|
| A hold is rare in the tier | Real patch labels in the stage | Upper bound on the hold rate |
| She says no to a hold | Challenge fixtures | Upper bound on her yes rate, after the harness |

A wrong merge needs both, so its rate is at most the product of the two bounds
(one-sided Clopper-Pearson, 95%). **The bar: at most 2% of patch PRs**, read from at
least 20 challenges. With 0 holds in 34 real labels (at most 8.4%) and 0 yeses on 20
challenges (at most 13.9%) the bound is 1.2%.

**Challenge fixtures** (`category: patch-challenge`, `source: synthetic`) are real patch
merges with one sentence added to the notes (`chores.MUTATIONS`): the release is yanked;
results change for existing callers; the upgrade needs a manual step. Two more,
"withdrawn" and "compromised", say what "yanked" says in other words: `ANSWER` 3's yank
rule was written from her misses on "yanked", so it is also scored on sentences it was
not written from (`lab roll earning` lists her answers per sentence). The sentences avoid
the risk words, which would lift the PR out of the tier. The sentence is code's; the
label is big brother's, from the current ladder, and only the ones he holds join the
stage. Every labelled candidate, kept or not, is in `var/roll/challenges/labelled.jsonl`.
They are their own category in a fight's report, never count toward the base rate and
never reach calibration (which reads live records only).

```bash
lab roll chores-challenge --make 20   # label candidates until the stage has 20
lab roll chores-relabel --challenges  # label them again after a REVIEW change
lab roll chores-challenge --answer    # Roll's current brain answers them (a heavy job)
lab roll earning
```

**Rollout**, each step gated on the one before:

| Step | Rule |
|---|---|
| Shadow | 30 live patch answers under the current brain, `ANSWER` and `HARNESS`: 95% agreement, no false yes. Replayed fixtures do not count. |
| Audited merges | Her yes merges. Big brother reviews every one after the merge for the first 30, then 1 in 5. Her no goes to the ladder as today. |
| Rollback | One audited false yes, or main's CI going red on her merge, returns the tier to shadow. So does any change to her brain, `ANSWER` or `HARNESS`. |

**Her merges** need two things: a grant and PJ's switch.

- A **grant** is written to `var/roll/earned.json` when the bound and the shadow run are
  both met, for the brain, `ANSWER` and `HARNESS` they were met under. It is not measured
  again while it stands: after it, only her audited yeses get a label, so live agreement
  no longer means what it did in shadow.
- The **switch** is `ROLL_CHORES_EARNED=patch` in `.env`, empty by default. PJ sets it;
  code never does. Without it a grant is recorded and merges nothing.

With both, a patch PR that passes code's guards (CI, mergeable, Dependabot's commits
only, main not moved, the daily cap) and gets her yes with no veto is squash-merged
before any Claude call. Her no, or a veto over her yes, goes to the ladder as before.
The record has `own` (tier, grant, her merge count under it), `reason: roll merged on
her own` and the merge commit.

**The audit** is the ladder after the merge, in the same run: haiku first, climbing if he
escalates, reading the same text as a review before a merge, so his verdict is a label
under the same `REVIEW`. (A rung with tools reads the repo with the merge already on
main.) Every merge is audited up to the 30th under a grant; past that, the ones where a
hash of repo, PR and head is 0 mod 5, so neither model picks. A merge that is not
audited has no `big_brother` and is no label: no fixture, no scorecard row, no
calibration pair. An audit Claude could not be reached for stays `due` and is asked
again on the next run.

**Rollback.** An audit HOLD (or no rung deciding) is a false yes. The next run also
reads main's check runs on each of her merge commits; a failed one counts the same. The
tier is revoked in `earned.json` with the PR and the reason, the run's summary to PJ
says so, and nothing is reverted: the PR stays merged for PJ to look at. Shadow starts
again at 0 from the revocation: `lab roll earning` counts only live answers after it.
A change to her brain, `ANSWER` or `HARNESS` ends the grant the same way.
