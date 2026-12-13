# Training

Strong (lifting) logs land in `var/lab.duckdb` as `raw.strong_sets`, then
`staging.stg_strong_sets`. Cardio comes from Apple Health (Strava writes runs and rides
there) as `raw.health_workouts`, then `staging.stg_health_workouts`. Build plan: `docs/plans/training.md`.

## Weekly Strong drop

On the phone, Sunday after the last session:

1. Strong → export data (CSV).
2. In the share sheet, pick Telegram → Rush.

Rush replies `Got N sets, <first> to <last>. Saved strong-<yyyy-mm-dd>.csv.` No reply
means the Mac was off or asleep for more than a day (Telegram drops undelivered updates
after 24 hours): send it again. A second drop the same day replaces the first; each export
holds the full history.

Rush refuses a file that isn't Strong's layout (`Not a Strong export: ...`). That usually
means Strong changed its export; the header is pinned in `light_labs/training/strong.py`.

Reminder: a Shortcuts personal automation, Sunday 18:00, "Show notification: Strong
export to Rush".

## On the Mac

| Step | Where |
|---|---|
| Rush checks the CSV and saves it | `var/training/strong/inbox/` |
| Dagster sensor `strong_dropped` (every minute, skipped during a fight or heavy job) runs `strong_job` | |
| The importer moves inbox files to the archive and reloads the table from the newest | `var/training/strong/` |

By hand: `lab training ingest-strong [<csv>]`.

What the parser assumes:

- Weights are lb (`UNIT`); the export has no unit column. Bodyweight sets log 0.
- Rest-timer rows are not sets and are dropped.
- A letter in Set Order (W, D, F) replaces the set's number; `set_number` is the set's
  position within its exercise, `set_type` the letter's meaning.
- RPE is empty in PJ's export so far.

## Daily Health workouts

Strava → Settings → Applications, Services, and Devices → Health: on. Telegram's Shortcuts
action can't message a bot, so the Shortcut posts to Rush's remote page over the tailnet
instead (`POST /drop/health`, the same check and inbox as Telegram).

Shortcut "Send Cardio to Lab":

1. **Export Workouts** (Health Exporter & Shortcuts): Last 7 days, all activity types.
2. **Get Contents of URL**: `http://<mac>.<tailnet>.ts.net/drop/health` (the address
   `tailscale serve status` prints). Show More: Method POST; Headers `X-Lab-Drop` = `1`;
   Request Body File → the Workouts output from step 1.
3. **Show Result** (only while testing): Rush's reply, e.g. `Got 4 workouts (running), …`.

Shortcuts → Automation → Time of Day 21:00, Daily, Run Immediately → the shortcut. Tailscale
on the phone needs VPN On Demand so it's connected at 21:00, and the Mac must be awake; a
missed night is covered by the next one, since exports overlap and the table is keyed by
HealthKit uuid.

A JSON file shared to Rush on Telegram by hand still works, and so does
`lab training ingest-health [<json>...]`.

The endpoint takes `POST /drop/strong` too: a share-sheet Shortcut (Receive Files from
Share Sheet → Get Contents of URL, as above) sends Strong's export without opening
Telegram. Strong has no Shortcuts actions, so its export always starts in the app.

`stg_health_workouts` keeps every record and flags what marts skip: `is_fragment` (under
3 min), `is_implausible_pace` (slower than 20 min/km), `is_duplicate` (same type within
10 min of a better record). `is_counted` is the rest.

## Marts

| Model | Grain | Use |
|---|---|---|
| `marts.mart_training_weekly` | ISO week (Monday, local time), empty weeks included | Sessions, sets, tonnage, cardio minutes and miles; `acute_chronic_ratio` on training minutes |
| `marts.mart_training_weekly_breakdown` | Week × movement pattern or cardio type | Where the volume went |
| `marts.mart_lift_progress` | Exercise × week trained | Best e1RM and change, best reps, last session's top set; `is_latest_week` |

A new exercise in Strong needs a row in `analytics/seeds/strong_exercises.csv`;
`dbt build` fails until it has one. Strong logs dumbbells per hand; the seed's
`implements` column (2 for most dumbbell lifts) makes tonnage count both. A pull up or dip
logged at 100 lb or more is read as bodyweight (`training_bodyweight_threshold_lb`).

## Planning context

`lab training context [--week 2026-W47]` (default: next week) writes
`var/training/context/<week>.json`: per day, free windows (gaps of 45 min or more,
05:00–21:00) and the weather with `outdoor_ok`.

One-time setup:

1. `lab google auth training`, then sign in and approve "See your calendars' free/busy"
   and "See the list of your calendars". The Calendar API must be enabled in the
   light-labs Google Cloud project.
2. In `.env`: `TRAINING_GOOGLE_ACCOUNT=<the address it printed>` and
   `TRAINING_CALENDARS=primary,Kelly family calendar`.
3. `lab google check training --account <address>` lists the calendars it can see.
4. `var/training/goals.md` has a `- Location: <lat>, <lon>` line for the forecast.

## Weekly plan

`lab training plan [--week 2026-W47]` (default: next week) refreshes the context, then
writes `var/training/plans/<week>.md`. Code sets the week number, deload, every lift's
load and reps, and the shape of a lift session; Claude (Sonnet) places the sessions in
free windows and writes them up. Failed checks (5 training days, slots inside free
windows, outdoor runs in outdoor hours, loads from the table, lift sessions no larger than
the shape) get one retry, then are listed at the bottom of the plan.

The shape comes from Strong's last 26 weeks (`plan.habit`): the median lifts per workout
and working sets per lift are the ceiling for every lift day. A lift day is one template
(a named Strong workout, `Mix 1A` … `Mix 8B`) from the pool: the half of the templates
longest since done. The pool is not a sequence. The model orders it by rules in `SYSTEM`:
push, pull and lower body across the week; no movement pattern on two lift days in a row;
squat, lunge, hinge and power templates away from the day before intervals or the long
session, two a week at most; then longest since done. `check` fails a lift day that is
not exactly one pool template, or a template used twice. A template returns only after
half the others have been done, so all of them cycle. Changing the routine in Strong
changes the plan; nothing is configured.

A midweek replan plans only the days left. It owes what the week still lacks after the
sessions Strong and Health logged, capped at the days left minus one rest day in three
(5 days left: 4 sessions at most), so missed sessions are not made up. Days before the
replan show what was logged ("done: lifting 42 min", or "no session logged (shoulder
injury, chore)" with the kinds of that day's notes), not what was planned; the plan's
JSON keeps the planned entry with `logged` and `missed_for` beside it, so
planned-versus-done still sees it.

Until the work calendar is in `TRAINING_CALENDARS`, weekdays 08:00–17:00 count as busy;
set `TRAINING_ASSUME_WORK=` (empty) in `.env` once it is.

### Lift days match Strong

PJ logs a lift day from its Strong template, so the plan may not ask him to edit one.

| Rule | Where |
|---|---|
| Each lift has the sets its template last logged, and its reps when the lift is not in the progression table. On a lift+bag or lift+bike day and in a deload too: the bag or bike part is trimmed, never the lifts | `plan.check` |
| Only an open injury note may take sets off a lift, with the reason in the item's `changed` | `plan.check` |
| A day with a `prefer` note: its type is one of the kinds named, alone (`lift+bike` fails "lift or bike"); not outdoor when he asked for indoors; its slot at most the minutes named plus 5, bike warm-up included. Lifts keep their template's sets, so a lift day that cannot fit is written with the failure listed | `plan.check` |
| A deload lowers loads to 90%; sets and reps stay | `plan.progression` |
| Every lift carries what Strong has (`strong`); a difference is shown beside it with its reason ("Strong has 4 × 4 (progression)" when a bodyweight lift adds a rep) | `plan.finish`, the app |

### Bike warm-up

A `- Bike warm-up before lifting: 11-01 to 03-31` line in `goals.md` names the season
(month-day, may wrap the new year; no line, no warm-up). On every lift day inside it,
code puts the warm-up first: 8 min on the IC4, RPE 2–3, 80–90 rpm, 3 min level 3, 3 min
level 5, 2 min level 7. The model writes no general warm-up on those days (ramp-up sets
stay) and leaves the minutes free in the slot. It is not one of the week's rides and
not bike progress: tick it in the app and leave the Watch off, since Health would count
it as a cardio session.

### Bag rounds and the guide

A bag item carries `rounds`, one entry per round with a `focus` and `guide` keys; a ride
item carries `guide` keys. The keys come from `training/guide.py` (21 entries: how to
read rounds and RPE, each punch and defensive move, zone 2, cadence, the IC4's level,
the warm-up, the cool-down), each a few lines for someone new to the terms plus one
written article, fetched and read when it was added. `plan.check` refuses a key that is
not an entry, a bag session without rounds, and a ride that names none.

## Delivery

Rush's hourly tick runs `lab training tick`'s logic:

| When | What Rush does |
|---|---|
| Sunday 18:00–23:00 | Asks for any stale input (Strong over 6 days, Health over 36 h); sends next week's plan once a Strong export lands that day, or at 20:00 regardless |
| Daily from 21:00 | Asks for Health if the nightly Shortcut hasn't landed in 36 h |
| A Strong export he did not ask for is loaded after next week's plan went out | Refreshes that plan once (`strong` in `deliver.json` is the export a plan was built on) |
| A file he asked for arrives | Refreshes the plan once Dagster loads it: next week whole, or this week's remaining days (from today before noon, else tomorrow) |
| `/replan` in chat, `Replan` in Workouts, or `lab training replan` | Same refresh, now, from today at any hour: today keeps only the hours still ahead, and once Strong or Health has a session today the plan starts tomorrow |
| `/plan`, `/plan next`, `/plan 2026-W47` in chat | Texts that week's stored plan (this week by default); never plans |

`lab training send [--week]` texts an existing plan. State: `var/training/deliver.json`.

## Notes

`/note <text>` in Rush's chat (or `lab training note <text>`) logs something the plan
should know and no calendar shows: an appointment, a chore done or coming, being sick or
sore, travel, or what he wants from a day's session. `/replan <text>` logs it and replans. `/note undo` drops the newest.

A local model (`TRAINING_NOTES_MODEL`, default `llama3.1:8b`) turns the text into rows;
code resolves day words to dates and checks every field. Rush texts back what it
understood before any plan. On 30 sample notes the model read 27 right; the usual miss is
a past weekday read as upcoming, which the reply shows. With `prefer` added, 26 of 27
live cases (12 preferences, 15 of the other kinds, three samples each) read right; the
miss was a note that reported a bike warm-up and asked for 30 min sessions, read as bike
only.

| Row | What it does to the plan |
|---|---|
| A start and end on an upcoming day | That time leaves the day's free windows |
| `sick` | The day has no free windows; the week owes one session fewer per sick day. Every load repeats last time's, that week and the next |
| `travel`, upcoming | Its days have no free windows; the sessions owed stay, capped at the days left |
| `chore`, `ache` | Context for the planner: kind, date, minutes, effort. A chore's minutes count in the weekly load (and so in the acute:chronic deload trigger) once its day has come |
| `injury` (one body part) | From its date until a `recovered` note for that region (`/note shoulder is fine`): every load repeats last time's and the planner is told the region, to ease back into what loads it. Nothing is ruled out. On a replan it is the reason beside the days that had no session, including days earlier that week |
| `recovered` | Ends that region's injury |
| `prefer` | What he wants from a session on the days it names (today when none): which kinds (lift, bike, run, bag), indoors, how long at most. The planner is told to train that day and `plan.check` holds the day to it. Other days are untouched; a standing preference goes in goals.md. A workout he reports ("lifted 45 min") is not one |

An injury names one region of `notes.REGIONS` (shoulder, elbow, wrist, neck, back, hip,
knee, ankle, foot). The local model files "sore shoulder" under `ache`; code makes any
ache that names a region an injury.

The note's text and what each row was stay on this machine: the planner's Claude call
gets kind, date and duration, an injury's region from that list, and a preference's
session kinds (`notes.SESSIONS`), indoors flag and minutes, only. In work hours no local model runs, so a note is saved
unread and the first tick after them reads it (and replans, for `/replan <text>`). A note
sent while Ollama is down is saved unread too and read by the first tick that reaches it.
Notes are append-only in `var/training/notes/notes.jsonl`.

Dagster lands the notes and each plan's days (`raw.training_notes`,
`raw.training_plan_days`; `lab training ingest-notes`, `ingest-plans`) once the files
have been still for two minutes. `marts.mart_training_adherence` has one row per planned
week: sessions planned, due, completed (any session logged that date) and missed, the
misses on a noted sick or travel day, unplanned training days, sick and away days, ache
notes and chore minutes. The note's words stay in raw and staging.

## Workouts app

`lab training app` serves the plan as a phone web app named Workouts, apart from Rush's
remote: its own process (`workouts` LaunchAgent, `just workouts-install`), port and look.

| Part | What it does |
|---|---|
| `/` | Today's session in its week; a strip of the week's days, each marked untouched, started or done |
| `/d/<date>`, `/w/<week>` | Any day or week. A week with only its text (an imported note) is shown as text |
| `/guide` | The guide entries (`training/guide.py`). A bag round, a ride and the bike warm-up link to the entries they name |
| Set buttons | One per set, one per bag round with the round's focus beside it, or one `Done` per item without either. A tap checks it off, a second tap undoes it; the count and the day's mark follow |
| Notes box | `Log note`, `Replan` (around the note when there is one) and `Undo last note`: what `/note`, `/replan` and `/note undo` run. The reading or the outcome shows at the top of the page; a replan takes about a minute and the page reloads itself until it ends. `Replan` lands on today's card, whichever day it was pressed on; the other two stay on that day |
| `/stats` | The training marts (`training/stats.py`): this week's sessions logged and ticked, the acute:chronic load against the 1.3 deload line, twelve weeks of adherence with minutes and app use, each lift's latest top set and e1RM change, and ticked items nothing else records. As fresh as Dagster's last run; the page says when |

`lab training export [--out FILE]` writes the same report as Markdown, for a viewer
outside the lab (`~/batcomputer` runs it into its vault). Numbers and exercise names
only, as on the page.

Check-offs append to `var/training/checks.jsonl` (day, a hash of the exercise or text, set
number, done or not), so a replan that keeps an exercise keeps its marks. Strong and
Health stay the record of what was trained; check-offs add to it and never change it.
Dagster lands them (`raw.training_checks`, and the plans' items as
`raw.training_plan_items`; `lab training ingest-checks`, `ingest-plan-items`) twenty
minutes after the last tap.

| Model | What it holds |
|---|---|
| `intermediate.int_training_checked_items` | One row per planned item: sets ticked, how many inside the planned slot, first and last tap. `is_lift` FALSE marks items nothing else records (bag rounds, a ride's parts) |
| `marts.mart_training_adherence` | `checked_sessions` (every set ticked) and `checked_only_sessions` (ticked, nothing in Strong or Health that date), beside `completed_sessions` |
| `marts.mart_workouts_usage` | Per week: days used, share of the plan ticked, share ticked inside the slot, taps and undone taps, unlogged items planned and ticked |

Check-offs do not reach the planner: loads and progression come from Strong.

Access is the remote's (`core/tailnet.py`): it listens on 127.0.0.1:8788, answers only
PJ's tailnet login and this machine's Host, and every form carries a per-process token.
Publish it on its own tailnet port, then set the link plan texts end with:

```
just workouts-install
tailscale serve --bg --http 8080 http://127.0.0.1:8788
# .env
WORKOUTS_URL=http://<mac>.<tailnet>.ts.net:8080
BATCOMPUTER_URL=http://<mac>.<tailnet>.ts.net:8082   # optional: a header link to the Bat Computer
```

On the phone, Share → Add to Home Screen gives it its own icon and title. No offline use:
the tailnet has no HTTPS certificates, so the page needs the Mac awake. Rush's remote
redirects its old `/training` paths here. A week runs Monday to Sunday, so on Sunday
evening the new plan is next week's (`W.. ›`), or `/plan next` in chat.
