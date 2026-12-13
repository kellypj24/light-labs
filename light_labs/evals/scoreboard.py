"""The lab's scoreboard as Markdown (`lab scoreboard`), for a viewer outside the lab.

What local models have earned, what robots do without an edit, how well the local
yes/no answers are calibrated, and what still goes to Claude. Read from the marts in
var/lab.duckdb, read-only; as fresh as Dagster's last run. Numbers, stage and model
names only: nothing from a message, a draft or a session.
"""

from datetime import datetime
from pathlib import Path

from light_labs.evals import results

WEEKS = 6
FIGHTS = 8
SCRIPTABLE = ("git", "github", "checks", "wait", "network", "services")
_SUMS = ", ".join(f"sum(output_tokens) FILTER (WHERE task_type = '{t}') AS {t}" for t in SCRIPTABLE)

QUERIES = {
    "weapons": """
        SELECT stage, local_role, local_brain, local_fixture_pass_rate,
            cloud_fixture_pass_rate, fixture_rate_gap, bar_min_fixture_rate, bar_max_gap,
            is_weapon_earned, local_started_at
        FROM marts.mart_weapon_status ORDER BY is_weapon_earned DESC, fixture_rate_gap
    """,
    "autonomy": """
        SELECT robot, kind, decision_count, window_size, unedited_rate, rejected_count,
            escalated_count, is_ready_to_skip_approval
        FROM marts.mart_autonomy_status ORDER BY robot, kind
    """,
    "calibration": """
        SELECT robot, question, brain, pair_count, brier_raw, brier_cal, map_status
        FROM marts.mart_calibration ORDER BY robot, question, brain
    """,
    "claude": f"""
        SELECT week_start, sum(call_count) AS calls,
            sum(call_count) FILTER (WHERE is_deterministic) AS deterministic_calls,
            sum(output_tokens) AS output_tokens,
            sum(output_tokens) FILTER (WHERE is_deterministic) AS deterministic_tokens,
            sum(output_tokens) FILTER (WHERE task_type = 'scripted') AS scripted_tokens
        FROM marts.mart_claude_task_weekly
        GROUP BY week_start ORDER BY week_start DESC LIMIT {WEEKS}
    """,
    # The is_deterministic task types, for shares of the week's output tokens.
    "scriptable": f"""
        SELECT week_start, {_SUMS}, sum(output_tokens) AS total
        FROM marts.mart_claude_task_weekly
        GROUP BY week_start ORDER BY week_start DESC LIMIT {WEEKS}
    """,
    "fights": f"""
        SELECT stage, started_at, outcome, done_samples, total_samples, duration_minutes
        FROM marts.mart_run_health ORDER BY started_at DESC LIMIT {FIGHTS}
    """,
}


class Unavailable(Exception):
    """The database is busy (a write holds it) or has no marts yet."""


def report(db=None):
    import duckdb

    path = Path(db or results.DB)
    try:
        con = duckdb.connect(str(path), read_only=True)
    except duckdb.Error as e:
        raise Unavailable(f"database busy: {e}") from e
    rep = {"as_of": datetime.fromtimestamp(path.stat().st_mtime)}
    with con:
        for name, sql in QUERIES.items():
            try:
                cur = con.execute(sql)
            except duckdb.Error:
                rep[name] = None  # a mart not built yet: its section says so
                continue
            cols = [d[0] for d in cur.description]
            rep[name] = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    if all(rep[name] is None for name in QUERIES):
        raise Unavailable("no marts yet: run `just analytics`")
    return rep


def _cell(text):
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("<", "&lt;")


def _rate(x):
    return "" if x is None else f"{x:.2f}"


def _share(part, whole):
    return "" if not whole else f"{round(100 * (part or 0) / whole)}%"


def _table(out, title, rows, head, line, empty="Nothing yet."):
    out += ["", f"## {title}", ""]
    if not rows:
        out.append("Not built yet (`just analytics`)." if rows is None else empty)
        return
    out += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(_cell(c) for c in line(r)) + " |" for r in rows]


def markdown(rep):
    weapons = rep.get("weapons") or []
    earned = sum(1 for w in weapons if w["is_weapon_earned"])
    out = ["# Lab scoreboard", ""]
    if rep.get("weapons") is not None:
        out.append(f"{earned} of {len(weapons)} stages run on a local model.")
    if rep.get("fights"):
        last = rep["fights"][0]["started_at"]
        days = (rep["as_of"].date() - last.date()).days
        out.append(f"Last fight {last:%b} {last.day}, {days} days before the database was written.")
    _table(
        out,
        "Weapons",
        rep.get("weapons"),
        ["Stage", "Best local", "Local", "Cloud", "Gap", "Bar", "Earned", "Fought"],
        lambda w: [
            w["stage"],
            f"{w['local_role']} ({str(w['local_brain']).removeprefix('ollama:')})",
            _rate(w["local_fixture_pass_rate"]),
            _rate(w["cloud_fixture_pass_rate"]),
            _rate(w["fixture_rate_gap"]),
            f"{_rate(w['bar_min_fixture_rate'])}, gap ≤ {_rate(w['bar_max_gap'])}",
            "yes" if w["is_weapon_earned"] else "no",
            f"{w['local_started_at']:%b} {w['local_started_at'].day}",
        ],
    )
    _table(
        out,
        "Sent without an edit",
        rep.get("autonomy"),
        ["Robot", "Kind", "Decisions", "Unedited", "Rejected", "Escalated", "Skip approval"],
        lambda a: [
            a["robot"],
            a["kind"],
            f"{a['decision_count']} of {a['window_size']}",
            _share(a["unedited_rate"], 1),
            a["rejected_count"],
            a["escalated_count"],
            "ready" if a["is_ready_to_skip_approval"] else "no",
        ],
    )
    _table(
        out,
        "Calibration",
        rep.get("calibration"),
        ["Robot", "Question", "Model", "Pairs", "Brier raw", "Brier calibrated", "Map"],
        lambda c: [
            c["robot"],
            c["question"],
            str(c["brain"]).removeprefix("ollama:"),
            c["pair_count"],
            _rate(c["brier_raw"]),
            _rate(c["brier_cal"]),
            c["map_status"],
        ],
    )
    _table(
        out,
        "Still going to Claude",
        rep.get("claude"),
        [
            "Week of",
            "Tool calls",
            "A script could do",
            "Output tokens",
            "Of those, scriptable",
            "Already scripted",
        ],
        lambda c: [
            f"{c['week_start']:%b} {c['week_start'].day}",
            f"{c['calls']:,}",
            _share(c["deterministic_calls"], c["calls"]),
            f"{int(c['output_tokens'] or 0):,}",
            _share(c["deterministic_tokens"], c["output_tokens"]),
            _share(c["scripted_tokens"], c["output_tokens"]),
        ],
    )
    _table(
        out,
        "Scriptable calls, share of the week's output tokens",
        rep.get("scriptable"),
        ["Week of", *SCRIPTABLE],
        lambda c: [
            f"{c['week_start']:%b} {c['week_start'].day}",
            *(_share(c[t], c["total"]) or "0%" for t in SCRIPTABLE),
        ],
    )
    _table(
        out,
        "Recent fights",
        rep.get("fights"),
        ["Stage", "Started", "Outcome", "Samples", "Minutes"],
        lambda f: [
            f["stage"],
            f"{f['started_at']:%b} {f['started_at'].day}",
            f["outcome"],
            f"{f['done_samples']}/{f['total_samples']}",
            "" if f["duration_minutes"] is None else round(f["duration_minutes"]),
        ],
    )
    out += ["", f"Database written {rep['as_of']:%b} {rep['as_of'].day}, {rep['as_of']:%H:%M}."]
    return "\n".join(out) + "\n"
