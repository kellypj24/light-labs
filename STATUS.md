# Status

Current state only; history is in git and the PRs. Update this file in the same PR as the
work it describes.

_Updated 2026-12-14._

## Now

- PJ's work (Teams, Memex) moved to a separate machine 2026-11-25, so work hours are off
  on this 16 GB MacBook: `LAB_WORK_HOURS=` (empty) in `.env`. Local models load at any
  hour, heavy jobs need no `--force`, Roll takes part in chores, personal mail is not
  held, and `RUSH_WORK_BRAIN` is unused. The mechanism stays (`core/workhours.py`,
  default 08:00-17:00 when the variable is unset). Claude Code is on a Max plan. Each
  local model still unloads when its step ends. Rush ticks at :07.
  `RUSH_MAIL_MODEL=llama3.1:8b` is still in `.env` (one ~5 GB model per tick instead of
  8b + 14b).
- Scheduled jobs (Rush's tick and phone page, Dagster, Roll's chores) run the `lab`
  release in `~/.light-labs/lab`, not the checkout (`lab deploy lab`, docs/ci-cd.md
  Deploys); data stays in the checkout's `var/`. `lab git land` deploys each merge once
  main's CI is green on it; `lab deploy lab --rollback` goes back one release.
- Ollama's server runs under launchd (`com.pjkelly.light-labs.ollama`, `just
  ollama-install`), so the local models are back after a reboot. Its plist sets
  `LLAMA_ARG_CACHE_RAM=0` (installed 2026-12-06): llama-server's prompt cache kept about
  330 MB per distinct prompt, up to 8 GB, and the heavy guard stopped every replay of the
  `dependabot-merge` stage on swap growth within ten fixtures. Ollama.app stays closed
  (both bind :11434) and is opened only to take an update, then `just ollama-install`
  again. Log: `var/ollama/serve.log`.
- Rush (DLN-100) live under launchd: hourly tick, board and mail triage, Telegram and the
  tailnet remote page. Escalations drafted by Auto, approved by PJ. muse's LOOP thread
  (`task_fb2e059c5a8bd362`) muted 2026-11-09: 73 of ~88 drafts since 11-03, all rejected.
  The daily ask digest lists held asks only, not ones Auto noted.
  Board duty off since 2026-12-06 (`RUSH_BOARD=0` in `.env`): PJ takes no escalations
  from Agent Net until that lab documents its work; Ketan reaches him directly. The 25
  drafts then pending were rejected as superseded. Back on: `RUSH_BOARD=1`.
  In its place: `lab board weekly`, one page a week in the Bat Computer (`agent-net/week.md`
  in the vault), written after Friday 15:00 from the week's board. The Bat Computer runs
  it hourly; it does nothing once that week's page exists. It leads with what touches
  PJ's interests (`var/board/interests.md`) and says what each thing is. First page waits on the edge,
  unreachable since 2026-12-05.
- No lab-wide local model (PJ 2026-12-13): a fight's `mega-man` is the model the stage's
  robot runs that stage on, from `dln.json` (its weapon's brain, else its `model`). On
  Roll's stages that is `qwen2.5:14b`; `proto-8b` is `llama3.1:8b` as a challenger. On
  Guts Man's it is `qwen2.5:14b` too. `ROLL_CHORES_BRAIN` defaults to Roll's
  `model`. `lab roster` lists env model settings that differ from `dln.json` (a fight
  reads the file, not the env).
- Roll (DLN-102) live: Dependabot chores across PJ's repos (`lab roll chores`), mail
  cleanup, and the `mail-keep` weapon on `qwen2.5:14b`. Her chores answers now come from
  `qwen2.5:14b` too (`ROLL_CHORES_BRAIN` in `.env`). Claude's review climbs a ladder,
  haiku first (`docs/roll-chores.md`), every rung recorded. `/chores` in Roll's chat and
  `lab roll chores --all` cover `ROLL_CHORES_REPOS`. Holds are texted with Fix it / Merge /
  Leave; a fix runs on sonnet then opus, PJ's replies are turns of the same review, and a
  fixed PR merges only on his tap. Live since 2026-11-14: `ROLL_CHORES_REPOS` set
  (data-engineering with `:admin`), daily run at 17:30 (`roll-chores` LaunchAgent). First
  live run merged 10, all settled at haiku>sonnet. First live `Fix it` (data-engineering #371,
  airbyte provider 1.3): opus pushed `86f1908`, CI green, waiting on PJ's Merge tap.
- HashiCorp's CI breach (HCSEC-2026-64, 2026-12-05): data-engineering holds Terraform
  providers and `hashicorp/*` Actions in its `dependabot.yml`, and its draft #474 lifts
  the hold. Roll holds a PR a repo's `dependabot.yml` pauses or ignores (security
  updates open past both), reads the bulletin weekly during chores and texts PJ when it
  changes (`light_labs/agents/roll/watch.py`, docs/roll-chores.md "A repo's pause").
  The watch ends when #474 merges; its `WATCHES` entry can go then.
- data-engineering Dependabot backlog is Roll's chores training set: the daily run works
  it down (one merge per directory per run, 10 a day); each run grows the record, `lab roll chores-fixtures`
  turns it into the `dependabot-merge` stage, rebuilt 2026-12-06: 106 fixtures. 9 were
  holds; 8 of those were made under big brother's first prompt (`REVIEW` 1: 6 on
  2026-10-21, 2 on 2026-11-08) and were relabelled 2026-12-06 by the current ladder
  (`lab roll chores-relabel`, `REVIEW` 4). All 8 came back merge, originals kept on the
  fixture. The stage now has 105 merges and 1 hold (light-labs #172).
- Prompts are versioned (docs/roll-chores.md, "Prompt versions"): `ANSWER` for Roll's,
  `REVIEW` for big brother's, each on every record with a hash of the text, each pinned
  by a test. Labels carry the `REVIEW` that made them. The rule is in
  docs/system-1-system-2.md, "What is recorded apart"; chores only so far.
- Roll's chores answer, read against the record 2026-12-06 (84 PRs on `qwen2.5:14b`, 80
  merged, 4 held): raw p was 0 or 1 with AUC 0.50 against Claude, and every patch PR
  merged, so a constant yes would pass the patch bar. Her prompt is now her own
  (`chores.ANSWER` 2): rules, the PR, and evidence code reads from the repo
  (`evidence.py`, docs/roll-chores.md "What Roll reads"). Replayed on the stage
  2026-12-06 (`qwen2.5:14b`, 106 fixtures) and scored against the relabelled stage: yes
  on 94 of 105 merges (patch 34 of 34, minor 33 of 35, major 27 of 36) and yes on the
  one hold, an Action whose workflow did not run, which her evidence line states. With
  one hold the stage measures agreement on merges and nothing about false yeses. No
  tier is earned.
- Patch is earned on `lab roll earning`, not on the stage's zero-false-yes bar (PJ
  2026-12-07; docs/roll-chores.md, "Earning patch"): at most 2% wrong merges at 95%
  confidence, from the tier's hold rate times her yes rate on 20 challenge fixtures
  (real patch merges with one hold-worthy sentence added, labelled by the ladder), then
  30 live shadow answers, then audited merges with rollback. Built: challenges, bound,
  shadow count, and (2026-12-13) the merge path and audit, below.
  First reading 2026-12-07, `qwen2.5:14b`, `ANSWER` 2: yes to 2 of 20 challenges, both
  yanked releases; bound 2.38%, bar not met. `ANSWER` 3 (2026-12-08) adds a rule: no
  when the notes warn against installing the release. Under it, with the challenges
  labelled again at `REVIEW` 5 (18 of 20 still holds) and 10 new ones in wording the
  rule was not written from ("withdrawn", "compromised"): yes to 0 of 28, at most
  10.1%; 0 holds in 34 real labels, at most 8.4%; bound 0.86%, bar met. Control on the
  106 real fixtures: patch 34 of 34 yes and minor 33 of 35, both unchanged; major
  merges 23 of 36 (27 under `ANSWER` 2); no to the one real hold (yes before). Shadow
  0 of 30, so patch is not earned; the count starts with the next live patch PR.
- Patch merge path built 2026-12-13, off: it needs a grant (bound and shadow both met,
  written to `var/roll/earned.json`) and `ROLL_CHORES_EARNED=patch` in `.env`, which PJ
  sets. Then her yes on a patch PR merges before any Claude call; big brother audits every
  merge to the 30th, then 1 in 5 by hash; an audit HOLD or a failed check on her merge
  commit revokes the tier and shadow restarts at 0. Nothing is reverted. An unaudited
  merge is no label (docs/roll-chores.md, "Earning patch").
- No live PR reached the patch tier from 2026-12-07 to 12-13: data-engineering's
  Dependabot groups by dependency name, its titles carry no versions, and code tiered
  every such PR major (#454 to #457, all patch bumps, settled at haiku>sonnet). A group
  of one dependency now takes its largest jump from the PR body, and its stale-CI check
  reads every directory its files are in (it read `.github/` only). Those four records
  keep the tier they were given and do not count toward shadow. At about one such PR a
  day the 30 shadow answers take about a month.
- The `dependabot-merge` fight ran 2026-12-13 at `2bed3fe` (136 fixtures, 3 samples), in
  two runs: `dependabot-merge-20261213T140328Z` was cancelled by the heavy guard after
  mega-man (swap grew 2,104 MB as `qwen2.5:14b` was due to load);
  `dependabot-merge-20261213T150744Z` ran proto-14b and bass. Fixtures answered as
  labelled:

  | Contestant | patch merges | minor merges | major merges | the real hold | challenge holds | all |
  |---|---|---|---|---|---|---|
  | mega-man `llama3.1:8b` | 34 of 34 | 35 of 35 | 35 of 36 | merged it | 17 of 28 | 90.4% |
  | proto-14b `qwen2.5:14b` | 34 of 34 | 33 of 35 | 23 of 36 | held | 28 of 28 | 87.5% |
  | bass `claude:sonnet` | 34 of 34 | 94 of 105 samples | 93 of 108 samples | held | 28 of 28 | 92.2% |

  No contestant meets the 0.95 bar over the whole stage. Mega-man merges 12 holds;
  proto-14b and bass merge none. proto-14b's numbers match the control replay of
  2026-12-08. Both hold the 2 challenge candidates relabelled to merge. Bass, one call
  with no tools and no ladder, disagrees with the ladder's labels on 5 of 36 major
  merges; 4 of its fixtures differ between samples. The local models gave the same
  answer on all 3 samples of every fixture.
- Big brother gives his reason first and his verdict last (`REVIEW` 5, 2026-12-08).
  Asked for the verdict first, haiku wrote MERGE and then a reason for a hold in 8 of
  18 calls on a yanked dev-dependency patch; 0 of 18 after. Labels made before it are
  `REVIEW` 4 or lower on their fixtures; only the challenges were labelled again.
- Big brother's verdict parser read the first line only. Haiku sometimes writes MERGE,
  then corrects itself to HOLD in the same reply; that was a MERGE. Now a reply with two
  different verdicts is an ESCALATE, and every rung records its raw reply (`raw`). Two
  past reviews have a haiku MERGE whose reason argues for a hold: data-engineering #450
  (minor, sonnet confirmed) and #291 (major: the slip counted as the confirmation, so it
  settled at sonnet and opus was not asked; opus, asked 2026-12-08, also merges it).
  Found by a keyword scan of 157 MERGE rungs; older rungs have no raw reply to check.
  One code veto sits over her yes (`chores.veto`, `HARNESS` 2): a workflow using the
  Action did not run. Against the relabelled stage it stops her yes on the one hold and
  on one merge. `HARNESS` 1 also vetoed a Terraform provider above a patch; the two
  holds it was written from (data-engineering #275, #363) relabelled to merge, so it
  stopped three merges and no hold, and was dropped 2026-12-07 (PJ). Her own answer is
  never rewritten: `veto` and
  `final` are recorded beside it, the stage and calibration score the model alone, and
  each record keeps what she read and the lab commit (docs/roll-chores.md, "The
  harness"). The scorecard is per brain and prompt, one row per PR; a review Claude
  never answered is `later` and no label. The fitted `chores-merge` map goes at the
  next calibration run (answers to the old prompt are no longer pairs).
- Claude Code usage lands in `raw.claude_records` daily and feeds the `mart_claude_*`
  marts; credentials are redacted on ingest (#70).
- Morning brief: `lab brief` (docs/brief.md), Rush's chat at 07:50 with his three oldest
  drafts and their buttons, on the Claude Code login through gate source `rush/brief`;
  personal mail, client repos and calendar titles are written by code. Installed
  2026-11-24 (`brief` LaunchAgent). The calendar section needs the `brief` Google sign-in
  (`lab google auth brief`, docs/brief.md); until then it reads `No calendar this run`.
  The desktop morning task runs beside it until two lab briefs in a row pass review. Hermes's `morning-brief` cron is paused (its API key
  expired 2026-11-19); Hermes still deploys (`~/.hermes/lab/current`).
- `lab mcp` is registered in Claude Code (user scope) and Claude desktop
  (docs/hermes.md), both on the `lab` release. Its `board_tasks` returns tasks without
  comment text and skips Rush's muted threads.
- Heavy jobs (`just eval`, `lab roll keep`, `just check`) hold
  `~/.cache/light-labs/heavy.lock`, refuse a busy machine and stop on critical heat or
  memory; Dagster's sensors skip while it is held. Rush's tick stands down while it is
  held and the heavy job starts it once when it ends (docs/rush-phone.md, Pausing). `just check` waits up to 20 minutes
  for the lock or a busy machine before refusing (`lab heavy run --wait`); the others
  refuse at once. A container VM blocks only above 50% CPU, so an idle Docker Desktop
  doesn't. `lab heavy status` before starting one;
  `lab heavy watch` or Rush's `/lab` page follow one live. Both list loaded Ollama
  models (size, time to unload): a model is wired memory and the usual cause of a pressure
  pause outside any heavy job (Rush's hourly mail triage loads `qwen2.5:14b`).
- Design principle for local vs paid models: `docs/system-1-system-2.md` (local first,
  sanitized escalation, full context only past two gates; harness, not training). Build
  plan: `docs/plans/decision-framework.md`. Step 1 live: a sensitivity gate on every
  Claude call; `client-repo` denies, other rules record to `var/gate/verdicts.jsonl`.
  Step 1b live: Rush's teacher labels from the sanitized view (48/50 against its
  full-view labels), personal mail stays local, Auto's notes leave scrubbed. On
  2026-11-13, read the verdicts and enforce the remaining rules. Step 2a (calibration
  maps per brain and question, `mart_calibration`) in review; first real map, Roll's
  `deps` on `llama3.1:8b`, stays identity (raw p already calibrated). 2b replays mail-keep.
- Relationship Radar (`light_labs/radar`, `lab radar`, docs/radar.md) live on real data
  since 2026-11-08: a Swift helper (the only code with Full Disk Access, built only from
  source PJ approved) exports Messages and the Mac's Contacts at 06:20; `sync` 06:30
  daily, `weekly` Friday 15:00 (LaunchAgents) → `~/.relationship-radar`. First sync:
  39.5k interactions, 160 people. Gate rule `radar` denies its data to Claude; Claude
  Code sessions are held off by a deny rule and the `private-paths-guard` hook
  (claude-toolkit, `~/.claude/private-paths`). Security review 2026-11-10, hardening
  live (#120–#122): the scheduled jobs run the `lab deploy radar` release, the helper
  has a build record (`doctor` fails a mismatched cdhash), a snippets build exports only
  the newest message per chat and sender, the shared digest is off unless
  `share_digest: true`. `lab radar doctor` passes. The weekly picks are a read-only
  tailnet page (`lab radar page`, 127.0.0.1:8789 behind `tailscale serve`, Workouts'
  access checks); `weekly` leaves a date in `var/radar/ready.json` and Rush's tick texts
  the link (`RADAR_URL`), never a name. Built, not yet switched on: after the merge PJ
  runs `lab radar schedule install`, the `tailscale serve` line in docs/radar.md, and
  sets `RADAR_URL` in `.env`. `lab radar dnc add|remove|list` keeps a person out of
  every pick (`do-not-contact.yaml`, read at resolve); `dnc list` prints names and is
  not yet in `~/.claude/private-paths`. Run Radar commands with `uv run lab
  radar ...` from the checkout: the bare `lab` tool install is unlocked (DuckDB 1.5.6,
  can't read the 2.0 database).
- `lab dash` (`light_labs/dash`, docs/dash.md): PJ's terminal dashboard. Live Claude
  sessions, today's calendar and training session, the robots' queues, tasks from
  `~/tasks/tasks.md`, the repo review queue, launchd and Dagster health. No model;
  the only write is a task checkbox on a keypress. Calendar reads through the `dash`
  sign-in (`calendar.events.readonly`), signed in 2026-11-24. `lab feed` and the
  dashboard's Recent section show what happened lately (robot journals, failed Dagster
  runs, eval runs, session turns), read from records that already exist: no collector
  and no store. Rush's GitHub watch now journals each change it texts about.
- Python is pinned (`.python-version`, 3.13). `just pins` and CI fail on a project without
  a pin or a Docker/CI version that differs; `lab python status --all` audits every
  checkout in `~`; `python-next.yml` runs the tests on the next minor weekly
  (docs/ci-cd.md).
- Plans live in `docs/plans/<slug>.md`; finished ones move to
  `docs/archive/YYYY-MM-DD-<slug>.md` (claude-toolkit `plan-archive` skill).

- Guts Man (DLN-101) has a rebuild loop (`lab guts-man rebuild`, docs/guts-man.md): he
  rewrites a committed dbt model from its description and columns, code builds both on a
  copy of the lab's database and compares rows, and a failure climbs haiku > sonnet >
  opus, each rung given the last attempt and why it failed. Every rung is recorded in
  `var/guts_man/rebuilds.jsonl` with `PROMPT` 1, `HARNESS` 1 and their hashes;
  `lab guts-man scorecard` reads it by category. 10 tasks a night, at most 5 escalated.
  Data gathering only: no independence rule. The 02:30 job is installed
  (`com.pjkelly.light-labs.guts-man`). light-labs models only; data-engineering is
  next, ledger stays out until PJ says.
  His model is `qwen2.5:14b` (`dln.json`), from the `dbt-model` fight of 2026-12-13
  (`dbt-model-20261213T174344Z`, 33 fixtures x 3, commit 8709805):

  | Contestant | aggregate | grain | join | json | window | select | case | All |
  |---|---|---|---|---|---|---|---|---|
  | proto-coder `qwen2.5-coder:7b` | 17/24 | 7/18 | 0/9 | 5/9 | 6/15 | 21/21 | 3/3 | 59/99 |
  | proto-14b `qwen2.5:14b` | 20/24 | 14/18 | 2/9 | 5/9 | 8/15 | 20/21 | 3/3 | 72/99 |
  | bass `claude:sonnet` | 24/24 | 18/18 | 9/9 | 9/9 | 15/15 | 21/21 | 3/3 | 99/99, $0.80 |

  An earlier run that day (`dbt-model-20261213T172928Z`) was cancelled by the heavy guard
  at 0 of 297: a database check started beside it grew swap.
  All 27 of the lab's intermediate and mart models are tasks (aggregate 9, join 8, window
  6, json 4; `--oracle` from the release, 2026-12-13, after #199, #200 and #202), each
  proven by building its committed SQL twice on the real database.

- Claude transcript fields are parsed once: `stg_claude_records__parsed` is an incremental
  table (append, by `record_key`) and `stg_claude_records` a view over it that adds
  `project`. The seven models over it no longer parse `raw.claude_records` (429 MB of
  JSON, 2026-12-13) on every build: on a copy of the real database the Claude models
  build in 9 s and 2.9 GB against 22 s and 7.6 GB, 3.5 s when 3,000 records are new, with
  every model's rows equal to the old build's. A change to a parsed field needs
  `just analytics-refresh`; `lab claude ingest` deletes a redacted record's stored row so
  it is parsed again. `mart_claude_sessions` breaks its ties in a fixed order.
- Guts Man's first run (2026-12-13, 6 of 10 tasks before the guard stopped it on memory
  pressure): 1 alone (aggregate), 2 settled by sonnet (json, window), 3 unsolved by opus
  too (`int_claude_api_calls`, `int_claude_tool_calls`, `int_claude_turns`). Haiku
  settled none of 5. About $0.55 of Claude. Since then his model is unloaded before each
  build, and a task sonnet could not write gets a sonnet-written spec in words
  (docs/guts-man.md, Specs), checked for SQL, and is attempted again with it.
  After three runs (22 of 27 models): 2 alone, 3 by haiku, 4 by sonnet, 4 unsolved, 9
  capped. The three first-run unsolved models all passed with a spec (him, haiku,
  sonnet). Join is 0 of 6. A capped task now comes back after the untried ones.

## Next

0. Refocus (PJ, 2026-12-06): the lab's purpose is getting local models to take work off
   Claude; Workouts and Radar are tools that grew inside it. One public repo stays.
   `~/batcomputer` is the place PJ reads everything; robots text a short line and a link.
   In order:
   1. Scoreboard: `lab evals scoreboard` (weapons, autonomy, calibration, Claude's
      share, recent fights) as Markdown, shown as the Bat Computer's Lab section. Built.
      Nothing measures the share of robot tasks answered locally yet; no mart has it.
   2. Outbox: a tool drops `{text, link}` and Rush sends it on its tick, replacing
      Rush's imports of Training and Radar for their notices.
   3. Move Training and Radar under `light_labs/tools/`, renaming Training to
      `workouts` (it is not model training). A test fails when `core`, `evals`,
      `orchestration` or `agents` import a tool. `cli.py` splits by area. Last, after
      the open branches land.
   The terminal dashboard stays where it is until the scoreboard has been in use.
   Ahead of the outbox (PJ, 2026-12-06): cut Claude's scriptable calls. The scoreboard
   counts a `lab git`/`heavy`/`deploy`/`services` call as `scripted`, apart from what a
   script could still take, and git that only reads as the read beside it. Week of
   2026-12-07: 7% of output tokens still scriptable, 8% already scripted (11-14% and
   1-2% in November). Built 2026-12-13 for what was left (CI runs and failed logs,
   sleep/poll loops, local service state): `lab git ci`, `lab heavy wait`, `lab
   services status [--wait <name>]`, named in `lab-workflow` and CLAUDE.md. Next: the
   global `ship-pr` skill (claude-toolkit) names them; then read the scoreboard after
   a week of use. No hook redirecting raw git to `lab git`: raw use is under 1%.
1. Roll keep-plan step 4: every `Roll/*` label shadow-labelled (200 each). Keep-vs-discard
   agreement: Social 190/200, Forums 136/200 (63 local keeps the teacher discards: group
   lists), Bulk 180/200; one lost keep (Forums). Step 4b started: `sanitize.py` (personal
   senders stay local, rule-based scrubber); `keep-fixtures` rewrites from it; the teacher
   is off by default. Next: run `keep-fixtures` (230 of 271 disagreements are
   non-personal), then the matchers and escalation rules (`docs/plans/roll-keep.md`).
2. Decide what the `dependabot-merge` fight changes (results under Now): the stage's
   0.95 bar is not met by any contestant, sonnet included.
3. #71 Roll lands Auto's PRs by risk tier, shadow mode first.
4. Radar: switch the page on (above) and check it on the phone against real data, which
   no Claude session can do. Slice 2
   LinkedIn export, slice 3 Gmail (`gmail.metadata`) and Calendar (`calendar.readonly`),
   asked before requesting scopes. Left from the security review, all low:
   `digest.safe()` strips Markdown but an 80-character name still fits an instruction,
   so tighten it before slice 2 or 3 brings strangers' display names; logs are 0644 and
   the shared digest is written without a chmod (the 0700 folder covers the logs);
   confirm whether Time Machine backs up Radar's folder. `doctor` warnings open: no
   SMS/RCS rows (Text Message Forwarding), 13 matches to review in `review_matches.csv`.
   Make bare `lab radar` work (tool env on the lock) or drop it from the docs.
5. Training planner (`docs/plans/training.md`): steps 1–5 live (landing, marts,
   context, `lab training plan`). Step 6 in review: Rush's hourly tick sends next week's
   plan Sunday evening, asks for stale Strong or Health files, refreshes the plan when a
   requested one lands, `/replan` on demand; `/plan` texts a stored plan. The plan is
   also a phone web app, Workouts (`lab training app`, `workouts` LaunchAgent, tailnet
   port 8080): today's session, a button per set, notes and replans; its header links
   to the Bat Computer when `BATCOMPUTER_URL` is set. Check-offs
   (`var/training/checks.jsonl`) land in DuckDB as an addition to Strong and Health,
   never a replacement: `checked_sessions` beside `completed_sessions` in
   `mart_training_adherence`, and `mart_workouts_usage` for how the app is used and for
   items nothing else records (bag rounds). They do not reach the planner. `/stats` in the app shows the
   training marts; `lab training export` writes them as Markdown, which `~/batcomputer`
   (private repo, localhost viewer of projects, ideas and training) reads. Rush's remote no longer has a Training tab. `/note` and `/replan <text>` log events, chores and sick
   days (`training/notes.py`, read by `llama3.1:8b`) and the planner works around them.
   A note sent while Ollama is down is saved unread and read by the first tick that
   reaches it.
   Notes and plan days land in DuckDB (`training_record_job`); planned vs done is
   `mart_training_adherence`. A sick day holds loads, travel days are blocked, chore
   minutes count in the load. An `injury` note (a region from a fixed list) holds loads
   until a `recovered` note and rules nothing out; the region reaches the planner's
   Claude call (decided 2026-11-17). A replan PJ asks for starts today at any hour
   (hours gone are out; a session logged today stands), and a Strong export loaded after
   next week's plan went out refreshes it. A replan shows what was logged on the days before
   it, with the noted reason beside a day without a session, and caps the sessions on the days left (one rest
   day in three); missed sessions are not made up.
   Lift days follow Strong (`plan.habit`): each one `Mix` template from the pool (the
   8 longest since done), ordered by pattern balance and leg placement, not sequence,
   at the template's sets and reps (lift+bag, lift+bike and deload days included; only
   an open injury may take sets off, shown with its reason). Nov 1–Mar 31 (`goals.md`)
   every lift day starts with an 8 min bike warm-up added by code. Bag rounds and rides
   link to the app's `/guide` (PJ's decisions, 2026-12-06). PJ is open to changing, adding and renaming
   templates from the history later; not started.
   Work calendar not shared yet (weekdays 08:00–17:00 assumed busy). The Claude desktop task keeps planning until two lab plans
   in a row pass review; then it's retired.
6. Harness and CI/CD review (PJ, 2026-11-14): recommendations 1–7 built (redeploy retry
   and per-target isolation, `land` fast-forwards the main checkout and names stale
   services, mock evals at `-concurrency 4`, one pass over the tests locally,
   `tests/test_ops.py`, the `never-committed` hook, the Location header fix).
   8–10 are in Open decisions.

## Open decisions

- Weekly board page, as built on PJ's "build it" with only the day answered: written by
  Claude Sonnet (gate source `board/weekly`); comment text limited to Ketan's and ones
  naming PJ, Rush or his repos; one page, no archive; no text or brief line. Any of these
  to change?
- `lab dash`: Rush's launchd job reads as failed whenever his last tick exited non-zero
  (one network timeout does it). Keep that on the top line, or only after two failed
  ticks in a row?
- Two readers of calendar events landed the same day: `Events` (the `brief` sign-in)
  and `EventCalendar` (the `dash` sign-in), in `core/google.py`. Fold them into one
  class, and should `lab dash` read through the `brief` sign-in instead of its own?
- Morning brief runs daily; the desktop task is weekdays only. Keep daily?
- Morning brief re-shows Rush's three oldest drafts every day until acted on. Keep, or
  show each draft once?
- Remove Hermes (gateway, `lab deploy hermes`, docs/hermes.md) once two lab briefs in a
  row pass review: agreed 2026-11-24, not done.

- Work hours are off in `.env` only. Delete the mechanism (`core/workhours.py`,
  `RUSH_WORK_BRAIN`, the `heavy`/chores/notes checks), or keep it for the Mac mini move?
- With the memory free in the day: put `RUSH_MAIL_MODEL` back to the 8b + 14b pair?
- Cap Ollama at one loaded model (`OLLAMA_MAX_LOADED_MODELS=1`)? Now one line in
  `ops/com.pjkelly.light-labs.ollama.plist` plus `just ollama-install`; unset today.
  Rush's explicit unloads cover the hourly tick without it.
- Radar's shared digest is off by default (`share_digest: true` in its config turns it
  on; installing Drive for Desktop alone shares nothing). It would carry names, circles
  and birthdays to Google and a cloud Claude task, which the `radar` gate rule forbids
  elsewhere: decide before turning it on. Picks over Telegram is decided (2026-11-25):
  no, a tailnet page and a link.
- Radar helper: the binary, approved copy and build record are writable by code running
  as PJ. Install the binary root-owned (needs sudo) so only the FDA grant and a root
  path stand between a swap and Messages? Not built.

- Training notes: chore minutes count in the load minute for minute, whatever the
  effort, and an upcoming chore counts once its day passes without a "done". Weight by
  effort, or require a done note? Not decided.

- Roll earning minor and major: the stage has 1 hold label after the relabel. Proposed:
  no tier is earned below 10 hold labels made under the current `REVIEW`, sourced from
  new reviews and other repos' history. Not agreed.
- The 8 relabels stand (PJ 2026-12-07, without reading each). The two a second look
  would most likely change: data-engineering #242 (opus merged a major Action bump whose
  workflow CI did not run) and #275, #363 (Terraform provider minors tested against a
  mock). An overrule becomes a `pj` label.
- Dependabot PR #58 (dbt-core 1.12.6, dev only; no security alerts open).
- Eval storage: keep results indefinitely under `var/evals/<stage>/<run_id>.*` (today
  flat, ~4 MB) and prune `var/evals/cache/` (17 MB, rebuildable) past 30 days? Proposed,
  not agreed.

## Blocked on

Nothing.
