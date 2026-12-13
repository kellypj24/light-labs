"""The weekly training plan: Python decides the numbers, Claude writes the week around them.

`lab training plan [--week 2026-W47]` (default: next week) reads goals.md, the week's
context (free windows and weather, `training.context`), the lift and load marts, and the
last plan, then writes var/training/plans/<yyyy>-W<ww>.md.

Code owns what must be right: the week number and deload (goals.md: week 1 starts
2026-11-09, every 4th is a deload; also a deload when acute:chronic load is above 1.3),
every lift's load and reps (progression from Strong's top sets: keep the rep scheme
PJ trains; matching last time's top set adds load, falling short repeats it), and the
shape of a lift session (`habit`: the median lifts per workout and working sets per lift
Strong logged, plus the pool of templates a lift day may use: the half of his named
workouts longest since done, so the set is cycled without a fixed order). The model picks and places sessions and writes them up, returning JSON that
`check` validates: exactly 5 training days, each session inside a free window, each
outdoor run inside the day's outdoor hours, lift loads from the table, no lift session
larger than the habit, each lift day one pool template and none used twice. A failed check gets one retry with the failures; then the plan
is written with them listed.

PJ's notes (`training.notes`) come in before the model is asked: a noted event's time and
a sick or travel day leave the free windows, a sick day lowers the sessions owed and
holds every load at last time's (this week and the next), and chores and aches reach the
model as kind, date and duration. An injury (until a note says it has recovered) holds
every load too and reaches the model as its region; nothing is ruled out. A preference
for a day (which kinds of session, indoors, how long at most) reaches the model as those
fields and `check` holds that day to them.

A midweek replan (`from_date`) plans only the days from that date. It owes what the week
still lacks after what Strong and Health logged before it, capped so the days left keep
one rest day in three (`replan_cap`): missed sessions are not made up. The days before
it keep the earlier plan's entry with what was logged that day beside it (`logged`), and
the page shows what was logged, not what was planned, with the noted reason beside a day
that had no session.

A plan that covers today (a replan PJ asks for starts today) keeps only today's hours
still ahead (`from_now`); once a session is logged today it starts tomorrow instead.

A lift day matches Strong: each lift has the sets and reps its template last logged, on
a lift+bag or lift+bike day and in a deload too (a deload lowers the load and trims the
bag or bike part). Only an open injury may take sets off, with the reason on the lift.
Code stamps what Strong has on each lift (`finish`) so the app can show a difference, and
in the cold season named in goals.md puts the bike warm-up first on every lift day. Bag
rounds and bike items name entries of `training.guide`, which the app links to.
"""

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from light_labs import config
from light_labs.training import context as week_context
from light_labs.training import guide
from light_labs.training import notes as week_notes

SOURCE = "training/plan"
MODEL = os.environ.get("TRAINING_PLAN_BRAIN", "claude:sonnet")
TRAINING_DAYS = 5
DELOAD_EVERY = 4
DELOAD_RATIO = 1.3
DELOAD_LOAD = 0.9
# Load steps: barbell plates in 5 lb; PowerBlock dumbbells in 2.5 lb per hand (Strong
# logs dumbbells per hand).
STEP_LB, DUMBBELL_STEP_LB = 5, 2.5
# PJ's rotation (16 named workouts, about 3 lifts a week) takes over 12 weeks to come
# round, so a lift stays in the table for as long as read_marts and read_sessions look back.
RECENT = timedelta(weeks=26)
# The pool is the older half of the templates, and never fewer than this many (a week
# holds about 3 lifts).
POOL_MIN = 4
# Until the work calendar is shared into TRAINING_CALENDARS, weekdays in this window are
# treated as busy. TRAINING_ASSUME_WORK= (empty) turns it off.
ASSUME_WORK = os.environ.get("TRAINING_ASSUME_WORK", "08:00-17:00")
_WEEK1 = re.compile(r"Week 1 starts \w+ (\d{4}-\d{2}-\d{2})")
# goals.md: "- Bike warm-up before lifting: 11-01 to 03-31". No line, no warm-up.
_WARMUP_SEASON = re.compile(r"Bike warm-up before lifting: (\d\d)-(\d\d) to (\d\d)-(\d\d)")
WARMUP_MIN = 8
PREFER_SLACK_MIN = 5  # "around 30" may run to 35
WARMUP = {
    "text": f"Bike warm-up {WARMUP_MIN} min, RPE 2–3, 80–90 rpm: "
    "3 min level 3, 3 min level 5, 2 min level 7",
    "guide": ["bike-warm-up", "rpe", "cadence", "resistance"],
    "warmup": True,
}
MAX_ROUNDS = 12


def home(var=None):
    return Path(var or config.VAR) / "training"


# --- numbers code owns -----------------------------------------------------------------


def week_number(start, goals):
    m = _WEEK1.search(goals)
    if not m:
        raise LookupError("goals.md has no 'Week 1 starts <day> YYYY-MM-DD' line")
    return (start - date.fromisoformat(m.group(1))).days // 7 + 1


def deload(number, acute_chronic):
    """(is it a deload, why)."""
    if number % DELOAD_EVERY == 0:
        return True, f"week {number} is a scheduled deload (every {DELOAD_EVERY}th)"
    if acute_chronic is not None and acute_chronic > DELOAD_RATIO:
        return True, f"acute:chronic load is {acute_chronic:.2f}, above {DELOAD_RATIO}"
    return False, ""


def warmup_season(day, goals):
    """Whether `day` is inside the bike warm-up season goals.md names (it may wrap the
    new year)."""
    m = _WARMUP_SEASON.search(goals)
    if not m:
        return False
    a, b = (int(m[1]), int(m[2])), (int(m[3]), int(m[4]))
    at = (day.month, day.day)
    return a <= at <= b if a <= b else at >= a or at <= b


def _round(x, step):
    return round(step * round(x / step), 1)


def progression(lifts, start, is_deload, hold=False):
    """One row per exercise trained in the last 12 weeks: its last top set and next
    target. `lifts` are mart_lift_progress rows (dicts), any number of weeks each.

    The rep target is the scheme PJ trains: the more reps of the last two weeks' top sets.
    The last top set reaching it adds one step of load; falling short repeats the load.
    Bodyweight lifts add a rep instead. A deload takes 90% of the load. `hold` (PJ was
    sick this week or last, or is injured) repeats the last load and reps whatever the
    last set did."""
    by_exercise = {}
    for r in lifts:
        by_exercise.setdefault(r["exercise"], []).append(r)
    out = []
    for name, rows in by_exercise.items():
        rows.sort(key=lambda r: r["week_start"])
        latest, prev = rows[-1], (rows[-2] if len(rows) > 1 else None)
        last = latest["last_session_date"]
        if isinstance(last, datetime):
            last = last.date()
        if start - last > RECENT:
            continue
        weight, reps = latest["top_set_weight"] or 0, int(latest["top_set_reps"] or 0)
        if latest["is_bodyweight_lift"]:
            target_reps, load = reps + (0 if hold else 1), None
            rule = f"bodyweight: {reps} → {target_reps} reps" + (", held" if hold else "")
        else:
            target_reps = max(reps, int(prev["top_set_reps"] or 0) if prev else 0)
            step = DUMBBELL_STEP_LB if "(Dumbbell)" in name else STEP_LB
            hit = reps >= target_reps
            load = weight + step if hit and not hold else weight
            rule = (
                f"{weight:g}×{reps}, scheme {target_reps}: {'hit' if hit else 'short'} → {load:g}"
                + (", held" if hold else "")
            )
            if is_deload:
                load = _round(load * DELOAD_LOAD, step)
                rule += f", deload {load:g}"
        out.append(
            {
                "exercise": name,
                "pattern": latest["movement_pattern"],
                "last": f"{weight:g}×{reps} on {last}",
                "reps": target_reps,
                "load_lb": load,
                "per_hand": "(Dumbbell)" in name,
                "rule": rule,
            }
        )
    return sorted(out, key=lambda x: (x["pattern"], x["exercise"]))


def habit(sessions):
    """The lift session PJ trains, from `read_sessions` rows (one per workout and
    exercise): {"lifts": median exercises per workout, "sets": median working sets per
    exercise, "pool": the half of the named workouts longest since done, oldest first,
    each with the lifts, their sets and reps ("scheme") and movement patterns it had
    last time, "recent": the last two
    workouts done}. None without history.

    A lift day takes one template from the pool, so a template comes back only after
    half the others have been done, and the model is free to order them for the week."""
    from statistics import median

    workouts = {}
    for r in sessions:
        w = workouts.setdefault(
            r["workout_id"], {"name": r["workout_name"], "date": r["workout_date"], "lifts": {}}
        )
        w["lifts"][r["exercise"]] = r["working_sets"]
        if r.get("reps") is not None:
            w.setdefault("reps", {})[r["exercise"]] = int(r["reps"])
        w.setdefault("patterns", set()).add(r.get("movement_pattern") or "other")
    if not workouts:
        return None
    latest = {}
    for w in sorted(workouts.values(), key=lambda w: w["date"]):
        if w["name"]:
            latest[w["name"]] = w
    oldest = sorted(latest.values(), key=lambda w: w["date"])

    def template(w):
        return {
            "workout": w["name"],
            "last_done": str(w["date"]),
            "lifts": sorted(w["lifts"]),
            "scheme": {
                e: {"sets": n, "reps": w.get("reps", {}).get(e)}
                for e, n in sorted(w["lifts"].items())
            },
            "patterns": sorted(w["patterns"]),
        }

    return {
        "lifts": round(median(len(w["lifts"]) for w in workouts.values())),
        "sets": round(median(n for w in workouts.values() for n in w["lifts"].values())),
        "pool": [template(w) for w in oldest[: max(POOL_MIN, -(-len(oldest) // 2))]],
        "recent": [template(w) for w in oldest[:-3:-1]],
    }


def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def subtract(windows, busy):
    """Free windows [["05:00","21:00"]] minus one busy [start, end]."""
    b0, b1 = (_minutes(x) for x in busy)
    out = []
    for a, b in windows:
        a0, a1 = _minutes(a), _minutes(b)
        for s, e in ((a0, min(a1, b0)), (max(a0, b1), a1)):
            if e - s >= 45:
                out.append([_hhmm(s), _hhmm(e)])
    return out


def from_now(ctx, now):
    """Today's free windows from `now` on, rounded up to the quarter hour: a session is
    never placed in hours already gone."""
    gone = ["00:00", _hhmm(-(-(now.hour * 60 + now.minute) // 15) * 15)]
    today = now.date().isoformat()
    days = [
        {**d, "free": subtract(d["free"], gone)} if d["date"] == today else d for d in ctx["days"]
    ]
    return {**ctx, "days": days}


def with_assumed_work(ctx, assume=ASSUME_WORK):
    """Weekdays lose the assumed work hours until the work calendar is shared."""
    if not assume:
        return ctx
    busy = assume.split("-")
    days = []
    for d in ctx["days"]:
        weekday = date.fromisoformat(d["date"]).weekday() < 5
        days.append({**d, "free": subtract(d["free"], busy) if weekday else d["free"]})
    return {**ctx, "days": days, "assumed_work": assume}


# --- inputs ----------------------------------------------------------------------------


LOCK_WAIT, LOCK_STEP = 180, 5  # seconds; a Dagster job holds the write lock for minutes


def _connect(db=None, wait=LOCK_WAIT, sleep=None):
    """var/lab.duckdb read-only. DuckDB refuses a reader while another process has the
    file open for writing (a Dagster job), so wait for the writer instead of failing."""
    import time

    import duckdb

    sleep = sleep or time.sleep
    path, waited = str(db or config.VAR / "lab.duckdb"), 0
    while True:
        try:
            return duckdb.connect(path, read_only=True)
        except duckdb.IOException as e:
            if "lock" not in str(e).lower() or waited >= wait:
                raise
            sleep(LOCK_STEP)
            waited += LOCK_STEP


def read_marts(db=None):
    """(lift rows of the last 26 weeks, last 6 weeks of load) from var/lab.duckdb,
    read-only."""

    def rows(con, sql):
        cur = con.execute(sql)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    with _connect(db) as con:
        lifts = rows(
            con,
            "SELECT * FROM marts.mart_lift_progress "
            "WHERE week_start >= current_date - INTERVAL 26 WEEK",
        )
        weeks = rows(
            con,
            "SELECT iso_week, training_days, lifting_sessions, working_sets, tonnage_lb, "
            "cardio_sessions, cardio_minutes, cardio_miles, training_minutes, chore_minutes, "
            "acute_chronic_ratio FROM marts.mart_training_weekly "
            "ORDER BY week_start DESC LIMIT 6",
        )
    return lifts, weeks


def read_sessions(db=None):
    """One row per Strong workout and exercise of the last 26 weeks, with its working
    (non-warmup) sets and the reps most of them had; `habit` reads them."""
    with _connect(db) as con:
        cur = con.execute(
            "SELECT workout_id, workout_date, workout_name, exercise, movement_pattern, "
            "count(*) FILTER (WHERE NOT is_warmup) AS working_sets, "
            "mode(reps) FILTER (WHERE NOT is_warmup) AS reps "
            "FROM intermediate.int_training_sets "
            "WHERE workout_date >= current_date - INTERVAL 26 WEEK "
            "GROUP BY ALL HAVING working_sets > 0"
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def logged(start, before, db=None):
    """{date: [{"kind", "minutes"}]} for the sessions Strong and Health logged in the
    week starting `start`, before `before`. A day with none has no key."""
    with _connect(db) as con:
        rows = con.execute(
            "SELECT session_date, kind, duration_minutes "
            "FROM intermediate.int_training_sessions "
            "WHERE session_date >= ? AND session_date < ? ORDER BY started_at_local",
            [start, before],
        ).fetchall()
    out = {}
    for day, kind, minutes in rows:
        out.setdefault(str(day)[:10], []).append(
            {"kind": kind, "minutes": round(minutes) if minutes else None}
        )
    return out


def replan_cap(days_left):
    """The most sessions a replan puts on the days left: one rest day in every three."""
    return days_left - days_left // 3


def last_plan(start, var=None):
    """The most recent plan or imported note before this week, as text."""
    candidates = []
    for folder in ("plans", "history"):
        for p in (home(var) / folder).glob("*-W*.md"):
            year, _, num = p.stem.partition("-W")
            if year.isdigit() and num.isdigit():
                monday = date.fromisocalendar(int(year), int(num), 1)
                if monday < start:
                    candidates.append((monday, folder == "plans", p))
    return max(candidates)[2].read_text() if candidates else ""


# --- the model's part ------------------------------------------------------------------

SYSTEM = """You plan one week of training for PJ. Code has already decided the week number,
whether it is a deload, and every lift's load; you choose and place the sessions and write
them up, following goals.md.

Return only JSON, no prose around it:
{
  "glance": "one sentence: the week at a glance",
  "days": [
    {"date": "YYYY-MM-DD", "rest": false, "slot": ["HH:MM", "HH:MM"],
     "type": "lift | run | bike | bag | lift+bag | lift+bike | active recovery",
     "outdoor": false, "title": "Strength A (upper)",
     "items": [{"exercise": "Bench Press (Barbell)", "sets": 4, "reps": 5, "load_lb": 165,
                "changed": null},
               {"text": "Bag 4x3 min / 1 min rest, technical",
                "rounds": [{"focus": "Jab-cross at 60% power", "guide": ["jab-cross"]}]},
               {"text": "Ride 30 min easy, RPE 3-4, level 5-8, 80-90 rpm",
                "guide": ["zone-2", "cadence", "resistance"]}],
     "why": "one line: purpose, or what changed from last week"}
  ],
  "summary": {"total_minutes": 0, "split": "...", "progressed": "...", "cue": "..."}
}

Rules:
- Every date listed under free windows, in order, and no others. Exactly the number of
  training days the first line asks for ("rest": false); the rest are rest days.
- Each training day's slot lies inside one of that day's free windows.
- "outdoor": true only for a run, and its slot inside that day's outdoor windows.
- A lift in the progression table uses its load_lb and reps exactly.
  Lifts not in the table: name them as Strong does, load_lb null, cue RPE or RIR.
- When a lift session shape is given, it overrides goals.md. Each lift day is one
  template from its pool: exactly that template's lifts, titled with its name, and no
  template twice in a week. PJ logs the day from that template in Strong, so every lift
  has the template's "scheme" sets exactly, and its reps when the lift is not in the
  progression table. That holds on a lift+bag or lift+bike day and in a deload: make
  room by trimming the bag or bike part, never the lifts. Only when the notes list an
  injury not recovered from may a lift that loads that region take fewer sets, with the
  reason in its "changed"; otherwise "changed" is null. The pool is
  not a sequence; choose and order templates for training effect and low injury risk:
  - Across the week's lift days cover a push, a pull and a lower-body pattern (squat,
    lunge, hinge, power) when the pool allows.
  - No movement pattern on two lift days in a row, counting the "recent" workouts
    before the week's first lift day; shoulders and vertical_push count as one pattern.
  - A squat, lunge, hinge or power template not on the day before intervals or the
    long session, and at most two such templates in a week.
  - With those met, prefer the template longest since done.
  Say in "why" what the choice was for.
- Heavy bag: one item with "text" (rounds x minutes / rest, and the session's tone) and
  "rounds", one entry per round: "focus" (what to work on that round, a short line) and
  "guide" (one or more keys from the guide entries listed, the ones that round
  practices). Do not write the rounds out in "text".
- Bike: each ride item carries "guide" keys for the terms it uses.
- "guide" keys come only from the guide entries listed.
- When the first line says code adds a bike warm-up: write no general warm-up on a lift
  day (ramp-up sets for the first lift may be a text item) and leave its minutes free at
  the start of the slot. It is not one of the week's rides and not bike progress.
- Rest days: "rest": true, "slot": null, "items": []. A day with no free windows is one.
- Notes from PJ, when listed: a chore or ache is fatigue (keep the hard sessions away
  from it). An injury not recovered from: PJ can train, loads are already held; ease
  back into what loads that region (those lifts later in the week, reps in reserve,
  the easier option when two fit) and say so in "why".
- A note that PJ wants to train a day, with what the session should be: make that day a
  training day when the count allows. Its "type" is one of the kinds listed, alone: no
  "lift+bike" or "lift+bag" unless one kind is all he listed. "indoors": "outdoor" false,
  so no run outside. "at most N min": the whole slot, the code's bike warm-up included.
  A lift day still has its template's sets: choose the template that fits and leave the
  bag or bike part off before anything else.
- A replan does not make up sessions missed earlier in the week: no doubled sessions,
  no added volume.
- No safety disclaimer; the page adds its own.
"""


def prompt(
    start,
    number,
    is_deload,
    why,
    ctx,
    table,
    weeks,
    goals,
    previous,
    train=TRAINING_DAYS,
    from_date=None,
    noted=(),
    shape=None,
    done=0,
    warmup=False,
):
    replan = (
        f" Replanning from {from_date}: PJ has trained {done} days this week"
        f" already, so plan exactly {train} training days across the dates listed below."
        if from_date
        else f" Plan exactly {train} training days."
    )
    return "\n\n".join(
        [
            f"Week {number} ({start} to {start + timedelta(days=6)}). "
            + (f"DELOAD: {why}." if is_deload else "Not a deload.")
            + replan
            + (
                f" Code adds a {WARMUP_MIN} min bike warm-up as the first item of every lift day."
                if warmup
                else ""
            ),
            "goals.md:\n" + goals,
            "Free windows and weather per day:\n" + json.dumps(ctx["days"], indent=1),
            *(
                [
                    "Notes from PJ (busy times and sick days are already out of the free windows):\n"
                    + "\n".join(noted)
                ]
                if noted
                else []
            ),
            "Progression table (lb; dumbbell loads are per hand, as Strong logs them):\n"
            + json.dumps(table, indent=1),
            *(
                [
                    f"Lift session shape (what PJ logs in Strong): {shape['lifts']} lifts a "
                    f"session, {shape['sets']} working sets each. Template pool, longest "
                    "since done first:\n"
                    + json.dumps(shape["pool"], indent=1)
                    + "\nRecent workouts, newest first:\n"
                    + json.dumps(shape["recent"], indent=1)
                ]
                if shape
                else []
            ),
            "Guide entries (keys). Bag: "
            + ", ".join(guide.keys("Bag"))
            + ". Bike: "
            + ", ".join(guide.keys("Bike") + ["rpe"])
            + ".",
            "Recent weeks (from Strong and Health):\n" + json.dumps(weeks, default=str, indent=1),
            "Last plan:\n" + (previous or "(none)"),
        ]
    )


def parse(text):
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError("no JSON object in the reply")
    return json.loads(m.group(0))


def _inside(slot, windows):
    s0, s1 = (_minutes(x) for x in slot)
    return any(_minutes(a) <= s0 and s1 <= _minutes(b) for a, b in windows)


def _template(lifts, shape):
    """The pool template whose lifts are exactly these items' exercises, or None."""
    names = frozenset(i["exercise"] for i in lifts)
    return next((t for t in (shape or {}).get("pool", []) if frozenset(t["lifts"]) == names), None)


def _guide_fails(d):
    """What is wrong with a day's bag rounds and guide keys."""
    fails, kind, items = [], d.get("type") or "", d.get("items", [])
    named = []
    for item in items:
        named += item.get("guide") or []
        rounds = item.get("rounds")
        if rounds is None:
            continue
        ok = isinstance(rounds, list) and 0 < len(rounds) <= MAX_ROUNDS
        if not ok or not all(isinstance(r, dict) and r.get("focus") for r in rounds):
            fails.append(
                f'{d["date"]}: "rounds" must be 1 to {MAX_ROUNDS} rounds, each with a focus'
            )
            continue
        for n, r in enumerate(rounds, 1):
            if not r.get("guide"):
                fails.append(f"{d['date']}: bag round {n} names no guide entry")
            named += r.get("guide") or []
    unknown = sorted({k for k in named if not guide.known(k)})
    if unknown:
        fails.append(f"{d['date']}: not guide entries: {', '.join(unknown)}")
    if "bag" in kind and not any(i.get("rounds") for i in items):
        fails.append(f'{d["date"]}: a bag session needs one item with "rounds"')
    if "bike" in kind and not any(i.get("guide") for i in items if "exercise" not in i):
        fails.append(f"{d['date']}: the ride names no guide entry")
    return fails


def _prefer_fails(d, pref):
    """What a training day does against PJ's preference for it (`notes.prefs`)."""
    fails, kind, slot = [], d.get("type") or "", d.get("slot") or []
    if pref["sessions"] and kind not in pref["sessions"]:
        fails.append(
            f'{d["date"]}: type "{kind}"; PJ asked for one of '
            f"{', '.join(pref['sessions'])}, not combined"
        )
    if pref["indoor"] and d.get("outdoor"):
        fails.append(f"{d['date']}: outdoor session; PJ asked for indoors")
    if pref["minutes"] and len(slot) == 2:
        long = _minutes(slot[1]) - _minutes(slot[0])
        if long > pref["minutes"] + PREFER_SLACK_MIN:
            fails.append(
                f"{d['date']}: slot is {long} min; PJ asked for at most {pref['minutes']} "
                "(the bike warm-up counts)"
            )
    return fails


def check(plan, ctx, table, train=TRAINING_DAYS, shape=None, injured=False, prefs=None):
    """Failures, as sentences the model can act on. Empty means the plan passes."""
    fails = []
    days = {d["date"]: d for d in ctx["days"]}
    got = plan.get("days", [])
    if sorted(d.get("date") for d in got) != sorted(days):
        fails.append(f"days must be exactly {', '.join(sorted(days))}")
    training = [d for d in got if not d.get("rest")]
    if len(training) != train:
        fails.append(f"{len(training)} training days; must be exactly {train}")
    loads = {r["exercise"]: r for r in table}
    pool = {frozenset(t["lifts"]): t["workout"] for t in (shape or {}).get("pool", [])}
    used = []
    for d in training:
        day = days.get(d.get("date"))
        if day is None:
            continue
        slot = d.get("slot") or []
        if len(slot) != 2 or not _inside(slot, day["free"]):
            fails.append(f"{d['date']}: slot {slot} is not inside a free window {day['free']}")
        if d.get("outdoor"):
            ok = (day.get("weather") or {}).get("outdoor_windows")
            if ok is None:
                pass  # no forecast yet for that day; nothing to check against
            elif len(slot) != 2 or not _inside(slot, ok):
                fails.append(f"{d['date']}: outdoor run at {slot}, outdoor hours are {ok}")
        lifts = [i for i in d.get("items", []) if i.get("exercise")]
        if shape and len(lifts) > shape["lifts"]:
            fails.append(
                f"{d['date']}: {len(lifts)} lifts; PJ's sessions have {shape['lifts']} at most"
            )
        fails += _guide_fails(d)
        if d["date"] in (prefs or {}):
            fails += _prefer_fails(d, prefs[d["date"]])
        scheme = (_template(lifts, shape) or {}).get("scheme", {})
        for item in lifts:
            want = scheme.get(item["exercise"])
            if not want:
                continue
            fewer = injured and item.get("changed") and 0 < (item.get("sets") or 0) < want["sets"]
            if item.get("sets") != want["sets"] and not fewer:
                fails.append(
                    f"{d['date']}: {item['exercise']} for {item.get('sets')} sets; Strong's "
                    f"template has {want['sets']}"
                    + (' (fewer needs the injury as "changed")' if injured else "")
                )
            if want["reps"] and item["exercise"] not in loads and item.get("reps") != want["reps"]:
                fails.append(
                    f"{d['date']}: {item['exercise']} for {item.get('reps')} reps; Strong's "
                    f"template has {want['reps']}"
                )
        if pool and lifts:
            name = pool.get(frozenset(i["exercise"] for i in lifts))
            if name is None:
                fails.append(
                    f"{d['date']}: its lifts are not one template from the pool "
                    f"({', '.join(sorted(pool.values()))})"
                )
            elif name in used:
                fails.append(f"{d['date']}: {name} is already on another day this week")
            used.append(name)
        for item in d.get("items", []):
            if shape and item.get("exercise") and (item.get("sets") or 0) > shape["sets"]:
                fails.append(
                    f"{d['date']}: {item['exercise']} for {item['sets']} sets; "
                    f"PJ does {shape['sets']} at most"
                )
            row = loads.get(item.get("exercise"))
            if row and row["load_lb"] is not None and item.get("load_lb") != row["load_lb"]:
                fails.append(
                    f"{d['date']}: {item['exercise']} at {item.get('load_lb')} lb; "
                    f"the table says {row['load_lb']}"
                )
            if row and item.get("reps") != row["reps"]:
                fails.append(
                    f"{d['date']}: {item['exercise']} for {item.get('reps')} reps; "
                    f"the table says {row['reps']}"
                )
    return fails


def finish(plan, shape, goals):
    """What code adds to a checked plan: on each lift, what Strong's template has
    (`strong`), with a reason when the reps moved and the model gave none; and the bike
    warm-up first on every lift day in the season goals.md names."""
    for d in plan.get("days", []):
        lifts = [i for i in d.get("items", []) if i.get("exercise")]
        if d.get("rest") or not lifts:
            continue
        scheme = (_template(lifts, shape) or {}).get("scheme", {})
        for item in lifts:
            has = scheme.get(item["exercise"])
            if not has:
                continue
            item["strong"] = has
            more = has["reps"] and (item.get("reps") or 0) > has["reps"]
            if more and not item.get("changed"):
                item["changed"] = "progression"
        day = date.fromisoformat(d["date"])
        if warmup_season(day, goals) and not any(i.get("warmup") for i in d["items"]):
            d["items"].insert(0, dict(WARMUP))
    return plan


# --- output ----------------------------------------------------------------------------


def differs(item):
    """'Strong has 4 × 5 (reason)' when a lift's sets or reps are not its template's."""
    has = item.get("strong")
    if not has or (item.get("sets"), item.get("reps")) == (
        has["sets"],
        has["reps"] or item.get("reps"),
    ):
        return ""
    why = f" ({item['changed']})" if item.get("changed") else ""
    return f"Strong has {has['sets']} × {has['reps'] or '?'}{why}"


def _item(i):
    if "text" in i:
        rounds = "; ".join(
            f"R{n} {r.get('focus', '')}" for n, r in enumerate(i.get("rounds") or [], 1)
        )
        return i["text"].rstrip(". ") + f": {rounds}" if rounds else i["text"]
    load = f" @ {i['load_lb']} lb" if i.get("load_lb") else ""
    note = f" — {differs(i)}" if differs(i) else ""
    return f"{i['exercise']} {i.get('sets', '?')}x{i.get('reps', '?')}{load}{note}"


def render(plan, start, number, is_deload, why, fails, from_date=None):
    year, wk, _ = start.isocalendar()
    head = f"# Week {number} ({year}-W{wk:02d}, {start:%b %-d}–{start + timedelta(days=6):%b %-d})"
    lines = [head, "", plan.get("glance", ""), ""]
    if from_date:
        lines += [f"_Updated: replanned from {from_date:%a %b %-d}._", ""]
    lines.append(f"**Deload:** {why}." if is_deload else "Not a deload week.")
    lines.append("")
    for d in sorted(plan.get("days", []), key=lambda d: d.get("date", "")):
        day = date.fromisoformat(d["date"])
        if "logged" in d:  # a day before a replan: what was done, not what was planned
            did = ", ".join(
                s["kind"] + (f" {s['minutes']} min" if s.get("minutes") else "")
                for s in d["logged"]
            )
            missed = f" ({', '.join(d['missed_for'])})" if d.get("missed_for") else ""
            lines.append(
                f"**{day:%a %b %-d}**: {'done: ' + did if did else 'no session logged' + missed}."
            )
        elif d.get("rest"):
            lines.append(f"**{day:%a %b %-d}**: rest. {d.get('why', '')}".rstrip())
        else:
            slot = "–".join(d.get("slot") or [])
            title = d.get("title") or d.get("type", "")
            where = " (outdoor)" if d.get("outdoor") and "outdoor" not in title.lower() else ""
            lines.append(f"**{day:%a %b %-d}, {slot}**: {title}{where}")
            lines += [f"- {_item(i)}" for i in d.get("items", [])]
            if d.get("why"):
                lines.append(f"- _{d['why']}_")
        lines.append("")
    s = plan.get("summary", {})
    lines += [
        f"**Week:** {s.get('total_minutes', '?')} min; {s.get('split', '')}",
        f"**Progressed:** {s.get('progressed', '')}",
        f"**Cue:** {s.get('cue', '')}",
        "",
        "Scale back if anything hurts. General fitness guidance, not medical advice.",
    ]
    if fails:
        lines += ["", "## Checks that failed", *[f"- {f}" for f in fails]]
    return "\n".join(lines) + "\n"


def run(week=None, brain=None, var=None, db=None, ctx=None, from_date=None, now=None):
    """Plan one week (or its days from `from_date`) and write it. Returns (path, failures).

    When today is among the days to plan: a session Strong or Health logged today stands,
    so the plan starts tomorrow; otherwise today keeps only the hours after `now`."""
    start = week_context.week_start(week)
    now = now or datetime.now()
    today, end = now.date(), start + timedelta(days=6)
    if max(start, from_date or start) <= today <= end and logged(
        today, today + timedelta(days=1), db
    ):
        from_date = today + timedelta(days=1)
        if from_date > end:
            raise RuntimeError("today's session is logged and no day is left this week")
    goals = (home(var) / "goals.md").read_text()
    number = week_number(start, goals)
    lifts, weeks = read_marts(db)
    ratio = next((w["acute_chronic_ratio"] for w in weeks if w["acute_chronic_ratio"]), None)
    is_deload, why = deload(number, ratio)
    noted_rows = week_notes.rows_for(start, var)
    table = progression(lifts, start, is_deload, hold=week_notes.held(noted_rows))
    shape = habit(read_sessions(db))
    injured = bool(week_notes.injuries(noted_rows))
    prefs = week_notes.prefs(noted_rows)
    warmup = any(warmup_season(start + timedelta(days=i), goals) for i in range(7))
    if ctx is None:
        _, ctx = week_context.run(week)
    ctx = from_now(with_assumed_work(ctx, ASSUME_WORK), now)
    year, wk, _ = start.isocalendar()
    out = home(var) / "plans" / f"{year}-W{wk:02d}.md"
    train, earlier, done = TRAINING_DAYS, [], 0
    if from_date and from_date > start:
        ctx = {**ctx, "days": [d for d in ctx["days"] if d["date"] >= from_date.isoformat()]}
        did = logged(start, from_date, db)
        done = len(did)
        train = max(0, min(replan_cap(len(ctx["days"])), TRAINING_DAYS - done))
        old = {}
        if out.with_suffix(".json").exists():
            old = {
                d.get("date"): d for d in json.loads(out.with_suffix(".json").read_text())["days"]
            }
        for i in range((from_date - start).days):
            day = (start + timedelta(days=i)).isoformat()
            planned = old.get(day) or {"date": day, "rest": True, "slot": None, "items": []}
            missed = [] if day in did else week_notes.reasons(noted_rows, day, start.isoformat())
            earlier.append({**planned, "logged": did.get(day, []), "missed_for": missed})
    else:
        from_date = None
    ctx, train, noted = week_notes.apply(ctx, noted_rows, train, subtract)
    previous = out.read_text() if from_date and out.exists() else last_plan(start, var)
    user = prompt(
        start, number, is_deload, why, ctx, table, weeks, goals, previous, train, from_date, noted,
        shape, done, warmup,
    )  # fmt: skip
    if brain is None:
        from light_labs.core.brain import brain_for

        brain = brain_for(MODEL, source=SOURCE, timeout=600)
    plan, fails = None, []
    for attempt in range(2):
        ask = (
            user
            if attempt == 0
            else user + "\n\nYour last plan failed these checks; fix them:\n- " + "\n- ".join(fails)
        )
        try:
            plan = parse(brain.think(SYSTEM, ask))
        except (ValueError, json.JSONDecodeError) as e:
            fails = [f"reply was not the JSON asked for: {e}"]
            continue
        fails = check(plan, ctx, table, train, shape, injured, prefs)
        if not fails:
            break
    if plan is None:
        raise RuntimeError(f"no usable plan: {fails[0]}")
    plan = finish(plan, shape, goals)
    plan = {**plan, "days": earlier + plan.get("days", [])}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(plan, start, number, is_deload, why, fails, from_date))
    (out.with_suffix(".json")).write_text(json.dumps(plan, indent=2) + "\n")
    return out, fails
