"""Getting the weekly plan to PJ, and asking for the files it needs.

Rush's hourly tick calls `tick`. It:

1. Refreshes the plan when a file Rush asked for has arrived and Dagster has loaded it:
   the whole of next week before it starts, else the current week's remaining days.
2. On Sunday from 18:00, checks the inputs: Strong is stale when the newest export is
   over 6 days old, Health when no drop has come in 36 hours (the nightly Shortcut failed,
   or the Mac or Tailscale was off). For each stale one Rush texts how to send it. The
   plan for next week goes out once a Strong export lands that day, or at 20:00 with
   what there is, its first line saying what it was built without.
3. Daily from 21:00, asks for Health if it is stale.

`/note <text>` logs a note about the week (`training.notes`) and texts back what Rush
understood; `/replan <text>` does that and then replans. A note sent in work hours, or
while Ollama is down, is read by the first tick that can, which replans if the note asked
for it.

`/plan` texts a stored plan (`show`); each plan text ends with its page in the Workouts
app (`training/app.py`) when `WORKOUTS_URL` is set.

Only requested files trigger a refresh, so the nightly Health drop never re-plans. State
lives in var/training/deliver.json; a lock keeps the tick and a Telegram-triggered
refresh from planning at once.
"""

import fcntl
import json
import os
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from light_labs import config
from light_labs.training import context as week_context
from light_labs.training import notes

STRONG_STALE = timedelta(days=6)
HEALTH_STALE = timedelta(hours=36)
SUNDAY, CHECK_HOUR, PLAN_HOUR, LAST_HOUR, HEALTH_HOUR = 6, 18, 20, 23, 21
TELEGRAM_LIMIT = 4000
ASK = {
    "strong": "No Strong export since {since}. Strong → Export Data → share it to me here.",
    "health": "No Health workouts since {since}. Health Exporter → Export Workouts "
    "(Last 7 Days) → share it to me here.",
}
_STRONG = re.compile(r"^strong-(\d{4}-\d{2}-\d{2})\.csv$")
_HEALTH = re.compile(r"^health-(\d{4}-\d{2}-\d{2}-\d{6})\.json$")


# What a failed plan's text ends with: the hourly tick retries, a /replan does not.
RETRY_TICK = "I'll try again next hour."
RETRY_ASK = "Send /replan to try again."


def home(var=None):
    return Path(var or config.VAR) / "training"


@contextmanager
def _locked(var=None):
    path = home(var) / "deliver.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(home(var) / "deliver.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(path.read_text()) if path.exists() else {}
        state.setdefault("sent", {})
        state.setdefault("requested", {})
        yield state
        path.write_text(json.dumps(state, indent=2) + "\n")


def requested(var=None):
    """Kinds Rush has asked PJ to send and not yet received."""
    path = home(var) / "deliver.json"
    return json.loads(path.read_text()).get("requested", {}) if path.exists() else {}


def latest(var=None):
    """{'strong': newest export date, 'health': newest drop time}, None when there is none."""
    out = {"strong": None, "health": None}
    for kind, pattern, parse in (
        ("strong", _STRONG, date.fromisoformat),
        ("health", _HEALTH, lambda s: datetime.strptime(s, "%Y-%m-%d-%H%M%S")),
    ):
        for folder in (home(var) / kind, home(var) / kind / "inbox"):
            for p in folder.glob("*") if folder.exists() else []:
                m = pattern.match(p.name)
                if m:
                    at = parse(m.group(1))
                    if out[kind] is None or at > out[kind]:
                        out[kind] = at
    return out


def built_on(var=None):
    """When the newest Strong export Dagster has loaded was written (a timestamp), or
    None: what a plan made now is built on."""
    times = [p.stat().st_mtime for p in (home(var) / "strong").glob("*") if _STRONG.match(p.name)]
    return max(times, default=None)


def stale(newest, now):
    out = []
    if newest["strong"] is None or now.date() - newest["strong"] > STRONG_STALE:
        out.append("strong")
    if newest["health"] is None or now - newest["health"] > HEALTH_STALE:
        out.append("health")
    return out


def loaded(kind, var=None):
    """Dagster has taken every drop of `kind` out of its inbox."""
    box = home(var) / kind / "inbox"
    return not box.exists() or not any(box.iterdir())


def split(text, limit=TELEGRAM_LIMIT):
    """Messages under Telegram's limit, cut at blank lines (between days)."""
    out, cur = [], ""
    for block in text.split("\n\n"):
        piece = (cur + "\n\n" + block) if cur else block
        if len(piece) <= limit:
            cur = piece
        else:
            if cur:
                out.append(cur)
            cur = block[:limit]
    return [*out, cur] if cur else out


def _arrived(at, asked):
    """A drop at `at` (a date for Strong, a time for Health) answers a request made at
    `asked`. A Strong export is dated by day, so any export from that day on counts."""
    if at is None:
        return False
    return at >= (asked.date() if isinstance(at, date) and not isinstance(at, datetime) else asked)


def _since(newest, kind):
    at = newest[kind]
    return "ever" if at is None else f"{at:%a %b %-d}"


def link(key=None):
    """A week's page in the Workouts app (tailnet only), or the app itself without a key;
    '' when `WORKOUTS_URL` is unset."""
    base = os.environ.get("WORKOUTS_URL", "").rstrip("/")
    return (f"{base}/w/{key}" if key else f"{base}/") if base else ""


def weeks(var=None):
    """{week key: path} for every plan, and every imported note of a week without one."""
    out = {}
    for folder in ("history", "plans"):  # a lab plan replaces the imported note
        for p in (home(var) / folder).glob("*-W*.md"):
            out[p.stem] = p
    return out


def plan_file(spec="", now=None, var=None):
    """(week key, path or None) for '' (this week), 'next' or 'YYYY-Www'. ValueError on
    anything else."""
    now = now or datetime.now()
    spec = spec.strip().lower()
    if spec == "next":
        start = week_context.week_start(today=now.date())
    elif spec:
        start = week_context.week_start(spec)
    else:
        start = week_context.week_start(today=now.date()) - timedelta(days=7)
    key = week_key(start)
    return key, weeks(var).get(key)


def show(spec, send, now=None, var=None):
    """`/plan [next|YYYY-Www]`: text a stored plan. Reads the file; never plans."""
    try:
        key, path = plan_file(spec, now, var)
    except ValueError:
        return send(None, "Which week? /plan, /plan next or /plan 2026-W47.")
    if path is None:
        return send(None, f"No plan for {key} yet.")
    return _send_plan(path, send, f"Plan for {key}:")


def _send_plan(path, send, lead):
    # Imported notes open with an HTML comment naming their source.
    text = "\n".join(ln for ln in path.read_text().splitlines() if not ln.startswith("<!--"))
    if url := link(path.stem):
        text = f"{text.strip()}\n\n{url}"
    for i, part in enumerate(split(text)):
        send(None, f"{lead}\n\n{part}" if i == 0 else part)


def week_key(start):
    year, num, _ = start.isocalendar()
    return f"{year}-W{num:02d}"


def _plan(
    state, start, send, planner, lead, from_date=None, built_without=(), retry=RETRY_TICK, var=None
):
    key = week_key(start)
    strong = built_on(var)
    try:
        path, fails = planner(key, from_date=from_date)
    except Exception as e:  # noqa: BLE001 - any failure is texted, and retried next tick
        send(None, f"Couldn't plan {key}: {e}. {retry}")
        state["error"] = {"week": key, "at": datetime.now().isoformat(timespec="minutes")}
        return False
    if built_without:
        missing = " and ".join(k.title() for k in built_without)
        lead += f" Built without a fresh {missing} export; send it and I'll update the plan."
    _send_plan(path, send, lead)
    state["sent"][key] = {
        "at": datetime.now().isoformat(timespec="minutes"),
        "from": from_date.isoformat() if from_date else None,
        "without": list(built_without),
        "failed_checks": len(fails),
        "strong": strong,
    }
    state.pop("error", None)
    return True


def refresh(state, now, send, planner, retry=RETRY_TICK, asked=False, var=None):
    """Replan after a requested file: next week whole before it starts, else this week's
    remaining days (from today before noon, else tomorrow; from today at any hour when
    PJ `asked`, and the planner leaves today alone once its session is logged). True when a plan was sent,
    False when planning failed (texted, with `retry`), None when no day is left."""
    nxt = week_context.week_start(today=now.date())
    if week_key(nxt) in state["sent"]:
        return _plan(state, nxt, send, planner, "Updated plan:", retry=retry, var=var)
    this = nxt - timedelta(days=7)
    start_from = now.date() if asked or now.hour < 12 else now.date() + timedelta(days=1)
    if start_from > this + timedelta(days=6):
        return None
    from_date = start_from if start_from > this else None
    lead = "Updated plan for the rest of the week:"
    return _plan(state, this, send, planner, lead, from_date, retry=retry, var=var)


def note(text, send, now=None, var=None, parser=None, planner=None, then_replan=False):
    """`/note <text>`, `/replan <text>`: log it, text back the reading, maybe replan."""
    now = now or datetime.now()
    try:
        record = notes.add(text, now, var, parser, replan=then_replan)
    except Exception as e:  # noqa: BLE001 - Ollama down, or a reply that isn't JSON
        return send(None, f"Couldn't read that note: {e}. Nothing was saved.")
    if record["rows"] is None:
        after = " and replan then" if then_replan else ""
        if record["down"]:
            return send(None, f"Saved. Ollama isn't answering; I'll read it once it is{after}.")
        return send(None, f"Saved. No local model runs in work hours; I'll read it after{after}.")
    send(None, notes.echo(record["rows"]))
    if then_replan and record["rows"]:
        replan(send, now, planner, var)


def unnote(send, now=None, var=None):
    """`/note undo`: void the newest note."""
    dropped = notes.undo(now, var)
    send(None, f"Dropped: {dropped['text']}" if dropped else "No notes to drop.")


def tick(send, now=None, planner=None, var=None, parser=None):
    """One pass; returns what it did, for the journal."""
    if planner is None:
        from light_labs.training import plan

        planner = plan.run
    now = now or datetime.now()
    done = []
    try:
        late = notes.read_unread(now, var, parser)
    except Exception as e:  # noqa: BLE001 - retried next tick; the notes stay unread
        late, _ = [], done.append(f"notes unread: {e}")
    for record in late:
        send(None, notes.echo(record["rows"]))
        done.append("read a note")
    with _locked(var) as state:
        asked_late = any(r["replan"] and r["rows"] for r in late)
        if asked_late and refresh(state, now, send, planner, var=var):
            done.append("replanned after a note")
        newest = latest(var)
        arrived = [
            kind
            for kind, asked in state["requested"].items()
            if _arrived(newest[kind], datetime.fromisoformat(asked)) and loaded(kind, var)
        ]
        if arrived:
            state.pop("error", None)
            if refresh(state, now, send, planner, var=var):
                done.append(f"refreshed after {', '.join(arrived)}")
            if "error" not in state:  # a failed refresh keeps the request, so the next tick retries
                for kind in arrived:
                    del state["requested"][kind]

        missing = stale(newest, now)
        nxt = week_context.week_start(today=now.date())
        # An export nobody asked for, loaded after next week's plan went out: the plan
        # was built without the lifts in it.
        was = state["sent"].get(week_key(nxt), {}).get("strong")
        lead = "Updated plan, with the new Strong export:"
        newer = was and (built_on(var) or 0) > was
        if newer and _plan(state, nxt, send, planner, lead, var=var):
            done.append("refreshed after a newer strong export")
        if (
            now.weekday() == SUNDAY
            and CHECK_HOUR <= now.hour <= LAST_HOUR
            and week_key(nxt) not in state["sent"]
        ):
            for kind in missing:
                if kind not in state["requested"]:
                    send(None, ASK[kind].format(since=_since(newest, kind)))
                    state["requested"][kind] = now.isoformat(timespec="minutes")
                    done.append(f"asked for {kind}")
            fresh_strong = newest["strong"] == now.date() and loaded("strong", var)
            due = fresh_strong or now.hour >= PLAN_HOUR
            if due and _plan(
                state, nxt, send, planner, "Next week's plan:", built_without=missing, var=var
            ):
                done.append(f"sent {week_key(nxt)}")

        if (
            now.hour >= HEALTH_HOUR
            and "health" in missing
            and "health" not in state["requested"]
            and state.get("health_asked") != now.date().isoformat()
        ):
            send(None, ASK["health"].format(since=_since(newest, "health")))
            state["requested"]["health"] = now.isoformat(timespec="minutes")
            state["health_asked"] = now.date().isoformat()
            done.append("asked for health")
    return done


def replan(send, now=None, planner=None, var=None):
    """`/replan` on Telegram, `lab training replan`: refresh whatever week is current, now."""
    if planner is None:
        from light_labs.training import plan

        planner = plan.run
    now = now or datetime.now()
    with _locked(var) as state:
        if refresh(state, now, send, planner, retry=RETRY_ASK, asked=True, var=var) is None:
            send(None, "Nothing left to plan this week.")


def send_week(week, send, var=None):
    """`lab training send`: text an existing plan."""
    start = week_context.week_start(week)
    path = home(var) / "plans" / f"{week_key(start)}.md"
    if not path.exists():
        raise FileNotFoundError(f"no plan at {path}; run `lab training plan` first")
    _send_plan(path, send, f"Plan for {week_key(start)}:")
    return path
