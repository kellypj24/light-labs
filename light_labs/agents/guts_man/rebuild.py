"""Guts Man's rebuild loop: he writes models the lab already has, and code grades them.

A task is a committed model in analytics/ with its SQL hidden: he gets its description,
its columns and the columns of the models it reads, and writes the SQL. dbt builds his
candidate beside the committed model on a snapshot of the lab's database; the two must
return the same columns and rows. Code is the judge, so a pass needs no Claude call.

When his candidate fails, the task climbs LADDER (Claude, cheapest first). Each rung gets
the task, the attempt before it and why that failed. Every rung's SQL, flags and error is
recorded in var/guts_man/rebuilds.jsonl: which tasks his model writes alone, and how far
up the others go, per category. This phase gathers that data; nothing he writes here is
used (docs/guts-man.md).
"""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from light_labs import config
from light_labs.agents import guts_man
from light_labs.agents.guts_man.builder import extract_sql, model_prompt

HOME = config.VAR / "guts_man"
RECORD = HOME / "rebuilds.jsonl"
SOURCE = "guts-man/rebuild"  # gate source for the Claude rungs
# Claude models a failed task climbs, cheapest first.
LADDER = ("haiku", "sonnet", "opus")
# A night's work: tasks he attempts, and how many of them may go to Claude.
TASKS = 10
ESCALATIONS = 5
LAYERS = ("intermediate", "marts")

# The version of what he reads: his persona and skills, builder.model_prompt and RETRY.
# Bump it with any change to that text; every record carries the number and a hash.
PROMPT = 1
# The version of what code does between his output and dbt: extract_sql and the `refs`
# check. Bump when either changes.
HARNESS = 1

# A task nobody on the ladder could write from its .yml text gets a fuller one: Claude
# reads the committed SQL and says in words how the model is built. The spec joins the
# task text, so the task is new and is attempted again.
SPECS = HOME / "specs.jsonl"
SPEC_SOURCE = "guts-man/spec"  # gate source: the committed SQL goes to Claude
SPEC_MODEL = "sonnet"
SPECS_A_NIGHT = 3
# The version of SPEC_SYSTEM and SPEC_ASK. A bump writes every spec again.
SPEC = 1
SPEC_HEADING = "How it is built:"
SPEC_SYSTEM = """You write the specification an analytics engineer needs to rebuild a dbt \
model without seeing its SQL. They are given the model's description, its column names \
and the upstream models' columns; you add what is missing.

Say, in plain prose and bullet lists: the grain; which upstream models it reads, how they \
join and on what; every filter; the rule for each column, with its null handling, casts, \
tie-breaks and literal values; the order of steps where it matters. A regular expression \
or a literal the result depends on may be quoted on its own.

Never write SQL, Jinja or code: no statements, no clauses, no code blocks. The engineer \
is graded on writing the SQL themselves."""
SPEC_ASK = """

The committed model, which the engineer will not see:

{sql}

Write the specification."""

RETRY = """

An earlier attempt at this model failed.

The attempt:
{sql}

Why it failed: {why}

Write the model again so that it passes. Return only the SQL."""

_REF = re.compile(r"ref\(\s*['\"]([A-Za-z0-9_]+)['\"]\s*\)")
_QUOTED = re.compile(r"'[^']*'")
_SAMPLE = {
    "target": "example_runs",
    "task": "One row per run.\n\nColumns:\n- run_id: the run",
    "upstream": [{"name": "stg_example", "description": "One row per sample.",
                  "columns": [{"name": "run_id", "type": "VARCHAR", "description": ""}]}],
}  # fmt: skip


def prompt_hash():
    """A hash of everything he reads, rendered for a fixed task: tests pin PROMPT to it."""
    user = model_prompt(_SAMPLE["target"], _SAMPLE["task"], _SAMPLE["upstream"])
    text = "\n".join((guts_man.system_prompt(user), user, RETRY))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def category(sql):
    """The hardest thing the reference SQL does, in the dbt-model stage's categories."""
    s = re.sub(r"\{#.*?#\}|--[^\n]*", "", sql, flags=re.DOTALL).lower()
    for name, pattern in (
        ("json", r"from_json|json_extract|->>|unnest\("),
        ("window", r"\bover\s*\("),
        ("join", r"\bjoin\b"),
        ("aggregate", r"\bgroup by\b"),
    ):
        if re.search(pattern, s):
            return name
    return "select"


def spec_hash():
    return _hash(SPEC_SYSTEM + SPEC_ASK + SPEC_HEADING)


def specs(path=None):
    """{(model, reference hash): the latest spec record} written under the current SPEC."""
    out = {}
    for r in records(path or SPECS):
        if r["version"] == SPEC:
            out[(r["target"], r["reference_hash"])] = r
    return out


def leaks(spec, reference):
    """Why a spec may not be shown: it carries the answer's SQL, not a description of it."""
    if "```" in spec or "{{" in spec or "{%" in spec:
        return "a code block or Jinja"
    if re.search(r"\bselect\b[^.\n]{0,200}\bfrom\b", spec, re.IGNORECASE):
        return "a SELECT ... FROM statement"
    flat = " ".join(spec.lower().split())
    for line in reference.splitlines():
        line = " ".join(line.lower().split())
        if len(line) >= 30 and not line.startswith(("--", "{#")) and line in flat:
            return f"a line of the committed SQL: {line[:60]}"
    return ""


def write_spec(task, brain, upstream, model=SPEC_MODEL):
    """A spec record for one task. A draft that leaks is asked for once more with the
    reason; a second leak is recorded with no spec, so the task is not asked about again
    until SPEC or its SQL changes."""
    user = model_prompt(task["target"], task["base"], upstream) + SPEC_ASK.format(
        sql=task["reference"].strip()
    )
    rejected, text, cost = [], None, 0.0
    for _ in range(2):
        ask = user + (
            f"\n\nYour last draft held {rejected[-1]}. No SQL at all." if rejected else ""
        )
        draft = brain.think(SPEC_SYSTEM, ask).strip()
        cost += (getattr(brain, "last", None) or {}).get("cost_usd") or 0.0
        why = leaks(draft, task["reference"])
        if not why:
            text = draft
            break
        rejected.append(why)
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"), "target": task["target"],
        "reference_hash": task["reference_hash"], "version": SPEC, "version_hash": spec_hash(),
        "brain": f"claude:{model}", "spec": text, "hash": _hash(text) if text else None,
        "rejected": rejected, "cost_usd": cost,
    }  # fmt: skip


def needs_spec(all_tasks, done, held):
    """Tasks to write a spec for: the latest record under the current SQL had no spec and
    sonnet's SQL failed the judge (opus settling it still counts: the text was too thin
    for the rung meant to settle things), and no spec has been asked for yet."""
    latest = {}
    for r in done:
        latest[(r["target"], r["reference_hash"])] = r
    out = []
    for t in all_tasks:
        key = (t["target"], t["reference_hash"])
        r = latest.get(key)
        if key in held or not r or r.get("spec"):
            continue
        if any(
            x["brain"] == "claude:sonnet" and "flags" in x and not x["passed"] for x in r["rungs"]
        ):
            out.append(t)
    return out


def tasks(db, project=None, held=None):
    """(tasks, {model: why it is not one}). A task is a model that reads other models only
    (no source()), has a description in its .yml, and is built with rows in `db` (two
    empty results are equal whatever the SQL). The task text is code's: the .yml
    description, then every column the built model has, with the .yml's note on it where
    there is one, then the model's spec from `held` (`specs()`) when it has one."""
    import duckdb
    import yaml

    project = Path(project or config.REPO / "analytics")
    docs = {}
    for path in project.glob("models/**/*.yml"):
        for model in (yaml.safe_load(path.read_text()) or {}).get("models") or []:
            docs[model["name"]] = model
    out, skipped = [], {}
    with duckdb.connect(str(db), read_only=True) as con:
        for layer in LAYERS:
            for path in sorted((project / "models" / layer).glob("*.sql")):
                sql, doc = path.read_text(), docs.get(path.stem) or {}
                upstream = sorted(set(_REF.findall(sql)))
                described = " ".join((doc.get("description") or "").split())
                if "source(" in sql or not upstream:
                    continue  # staging over raw tables: not this loop's task
                if not described:
                    skipped[path.stem] = "no description in its .yml"
                    continue
                columns = [r[0] for r in con.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = ? AND table_name = ? ORDER BY ordinal_position",
                    [layer, path.stem],
                ).fetchall()]  # fmt: skip
                if not columns:
                    skipped[path.stem] = "not built in the lab's database"
                    continue
                if not con.execute(f'SELECT count(*) FROM "{layer}"."{path.stem}"').fetchone()[0]:
                    skipped[path.stem] = "no rows in the lab's database"
                    continue
                notes = {
                    c["name"].lower(): c.get("description") or "" for c in doc.get("columns") or []
                }
                listed = "\n".join(
                    f"- {c}" + (f": {' '.join(notes[c.lower()].split())}" if notes.get(c.lower()) else "")
                    for c in columns
                )  # fmt: skip
                base = f"{described}\n\nColumns, with exactly these names:\n{listed}"
                spec = (held or {}).get((path.stem, _hash(sql))) or {}
                text = f"{base}\n\n{SPEC_HEADING}\n{spec['spec']}" if spec.get("spec") else base
                out.append({
                    "repo": "light-labs", "target": path.stem, "layer": layer,
                    "category": category(sql), "upstream": upstream, "task": text, "base": base,
                    "task_hash": _hash(text), "spec": spec.get("hash"),
                    "reference": sql, "reference_hash": _hash(sql),
                })  # fmt: skip
    return out, skipped


def records(path=None):
    path = Path(path or RECORD)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def done_key(r):
    """What a record measured: a task is not attempted again until one of these changes."""
    return (r["local"], r["prompt"], r["harness"], r["target"], r["task_hash"], r["reference_hash"])


def todo(all_tasks, done, local, limit=None, only=()):
    """The next tasks for `local`: ones with no record under the current brain, PROMPT,
    HARNESS, task text and reference SQL, by name; then the ones whose latest such record
    is `capped` (he failed and the night's escalations were spent), so they climb the
    ladder on a later night. `only` names tasks to run regardless."""
    if only:
        return [t for t in all_tasks if t["target"] in only]
    capped = {done_key(r): r.get("capped") for r in done}

    def key(t):
        return (local, PROMPT, HARNESS, t["target"], t["task_hash"], t["reference_hash"])

    fresh = [t for t in all_tasks if key(t) not in capped]
    again = [t for t in all_tasks if capped.get(key(t))]
    return (fresh + again)[:limit]


def clone(src, dest):
    """Copy a database file. APFS clones it (no bytes copied until one side changes);
    elsewhere it is an ordinary copy."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["cp", "-c", str(src), str(dest)], capture_output=True, check=False)
    if done.returncode:
        shutil.copy(src, dest)
    return dest


def snapshot(db=None, home=None):
    """A copy of the lab's database for one run. Named lab.duckdb: DuckDB names the
    catalog after the file and the project's relations refer to it by that name."""
    import duckdb

    dest = clone(db or config.VAR / "lab.duckdb", Path(home or HOME) / "snapshot" / "lab.duckdb")
    with duckdb.connect(str(dest), read_only=True) as con:  # a torn copy fails here
        con.execute("SELECT count(*) FROM information_schema.tables").fetchone()
    return dest


# The stage's profile on the lab's real database: DuckDB takes 80% of RAM unless told,
# beside a loaded 14b model. Past the limit it spills to `lab.duckdb.tmp` in the sandbox.
MEMORY = "4GB"
# Each build is stored as a table, whatever the SQL's own config says (the last config
# call wins): a view would be computed again, without the limit, on every comparison.
TABLE = "\n{{ config(materialized='table') }}\n"


class Sandbox:
    """One task's throwaway project and database copy. The committed SQL is built as
    `ref__<target>` (and once more, to prove it returns the same rows each time); every
    rung's candidate is then built beside it as `rebuild__<target>`, so all of them read
    the same upstream rows."""

    def __init__(self, task, db, work):
        self.task, self.db, self.work = task, db, work

    def __enter__(self):
        from light_labs.evals import dbt_model as stage

        self._tmp = tempfile.TemporaryDirectory(dir=self.work)
        target = self.task["target"]
        self.project = stage.copy_project(Path(self._tmp.name) / "project")
        (self.project / "profiles.yml").write_text(
            stage.PROFILE
            + f"        memory_limit: '{MEMORY}'\n        preserve_insertion_order: false\n"
        )
        self.models = self.project / "models" / "rebuild"
        self.models.mkdir()
        (self.models / f"ref__{target}.sql").write_text(self.task["reference"] + TABLE)
        self.sandbox = clone(self.db, Path(self._tmp.name) / "lab.duckdb")
        status = self._run(f"ref__{target}")
        built = status.get(f"ref__{target}", ("missing", "dbt could not parse the project"))
        if built[0] != "success":
            self._tmp.cleanup()
            why = next((ln.strip() for ln in built[1].splitlines() if "Error:" in ln), built[1])
            raise RuntimeError(f"the committed {target} did not build in {MEMORY}: {why}")
        # Built a second time: SQL that breaks ties in no fixed order returns different
        # rows on each build, and no candidate could be graded against it.
        again = self.models / f"ref2__{target}.sql"
        again.write_text(self.task["reference"] + TABLE)
        self._run(f"ref2__{target}")
        again.unlink()
        _, same, note = stage.compare(self.sandbox, f"ref2__{target}", f"ref__{target}")
        if not same:
            self._tmp.cleanup()
            raise RuntimeError(f"the committed {target} does not match itself built twice: {note}")
        self.rows = _count(self.sandbox, f"ref__{target}")
        return self

    def __exit__(self, *exc):
        self._tmp.cleanup()

    def _run(self, name):
        from light_labs.evals import dbt_model as stage

        res = stage.dbt(self.project, self.sandbox, "run", "--select", name)
        self.exception = res.exception
        return {
            n.node.name: (str(n.status), n.message or "")
            for n in getattr(res.result, "results", None) or []
        }

    def build(self, sql):
        """(flags, note) for a candidate. `refs` fails one that reads anything but the
        task's upstream models, the model it is rebuilding included."""
        from light_labs.evals import dbt_model as stage

        target = self.task["target"]
        flags = {"sql": bool(sql), "refs": False, "builds": False, "columns": False, "rows": False}
        if not sql:
            return flags, "no SQL in the output"
        extra = sorted(set(_REF.findall(sql)) - set(self.task["upstream"]))
        if extra or re.search(r"\b(raw|staging|intermediate|marts)\.[a-z_]+", sql):
            return flags, f"reads models outside the task's upstream: {extra or 'by schema name'}"
        flags["refs"] = True
        candidate = self.models / f"rebuild__{target}.sql"
        candidate.write_text(sql + TABLE)
        try:
            status = self._run(f"rebuild__{target}")
            if not status:
                return flags, f"dbt could not parse the project: {self.exception}"[:500]
            mine = status.get(f"rebuild__{target}", ("missing", ""))
            if mine[0] != "success":
                return flags, f"dbt build failed: {mine[1]}"[:500]
            flags["builds"] = True
            flags["columns"], flags["rows"], note = stage.compare(
                self.sandbox, f"rebuild__{target}", f"ref__{target}"
            )
            return flags, note
        finally:
            candidate.unlink()  # a candidate that broke parsing must not break the next rung


def _count(db, relation):
    import duckdb

    with duckdb.connect(str(db), read_only=True) as con:
        return con.execute(f'SELECT count(*) FROM "{relation}"').fetchone()[0]


def scrub(note):
    """An error as a Claude rung may read it: quoted literals removed. A DuckDB error can
    quote a value from a row ("Could not convert string '...'"), and the snapshot holds
    the lab's real data; identifiers are double-quoted and stay."""
    return _QUOTED.sub("'…'", note or "")


def attempt(brain, spec, task, upstream, box, prior=None):
    """One rung: the model writes the SQL, code builds and compares it."""
    user = model_prompt(task["target"], task["task"], upstream)
    if prior:
        user += RETRY.format(sql=prior["sql"] or "(no SQL)", why=scrub(prior["note"]))
    raw = brain.think(guts_man.system_prompt(user), user)
    # His model leaves memory before DuckDB builds: 9 GB of it beside a 4 GB build put
    # the 16 GB laptop under memory pressure. It loads again for the next task.
    if hasattr(brain, "unload"):
        brain.unload()
    sql = extract_sql(raw)
    flags, note = box.build(sql)
    last = getattr(brain, "last", None) or {}
    return {
        "brain": spec, "sql": sql, "raw": raw[:6000], "flags": flags, "note": note,
        "passed": all(flags.values()),
        "latency_s": last.get("latency_s"), "cost_usd": last.get("cost_usd"),
        "input_tokens": last.get("input_tokens"), "output_tokens": last.get("output_tokens"),
    }  # fmt: skip


class Oracle:
    """No model: answers each task with its committed SQL. A run with it proves every
    task builds and matches itself on the snapshot (the mock contestant's job in a
    fight). Nothing is recorded."""

    spec, task, last = "oracle", None, {}

    def think(self, system, user, **kw):
        return self.task["reference"]


def rebuild(task, local, spec, claude, db, work, ladder=LADDER, escalate=True):
    """The record for one task: his attempt, then the ladder while it fails. `claude(model)`
    is a brain; `escalate` False stops after him (the night's escalations are spent). A
    rung that could not be reached is recorded with its error and the climb goes on."""
    from light_labs.evals import dbt_model as stage

    upstream = stage.upstream_context(db, task["upstream"])
    capped = False
    with Sandbox(task, db, work) as box:
        rows = box.rows
        rungs = [attempt(local, spec, task, upstream, box)]
        if not rungs[0]["passed"]:
            capped = not escalate
            for model in () if capped else ladder:
                # The rung reads the last attempt that produced SQL, not a failed call.
                prior = next(r for r in reversed(rungs) if "error" not in r)
                try:
                    rung = attempt(claude(model), f"claude:{model}", task, upstream, box, prior)
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
                    rung = {"brain": f"claude:{model}", "error": str(e)[:300], "passed": False}
                rungs.append(rung)
                if rung["passed"]:
                    break
    settled = next((r["brain"] for r in rungs if r["passed"]), None)
    return {
        "id": uuid.uuid4().hex[:8],
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        **{k: task[k] for k in ("repo", "target", "layer", "category", "upstream", "task",
                                "task_hash", "reference_hash")},
        "spec": task.get("spec"),
        "local": spec, "prompt": PROMPT, "prompt_hash": prompt_hash(), "harness": HARNESS,
        "commit": config.git_state()[0], "reference_rows": rows,
        "rungs": rungs, "settled": settled, "passed": bool(settled), "capped": capped,
    }  # fmt: skip


def run(local, spec, claude, db, limit=TASKS, escalations=ESCALATIONS, only=(), record=None,
        check=lambda: None, ladder=LADDER, project=None, spec_brain=None,
        spec_limit=SPECS_A_NIGHT):  # fmt: skip
    """A night's work: up to `limit` tasks, at most `escalations` of them to Claude.
    Appends one record per task; returns (records, {task: why it was skipped}). `check`
    is the heavy-job guard's, called before each task. With `spec_brain` (a callable
    giving Claude), it then writes up to `spec_limit` specs for tasks the ladder could not
    settle by sonnet (`needs_spec`); those are attempted on the next run."""
    record = Path(record or RECORD)
    record.parent.mkdir(parents=True, exist_ok=True)
    work = record.parent / "tmp"
    work.mkdir(exist_ok=True)
    out, spent = [], 0
    spec_path = record.parent / SPECS.name
    every, skipped = tasks(db, project, specs(spec_path))
    for task in todo(every, records(record), spec, None, only):
        if len(out) >= limit:
            break
        check()
        oracle = isinstance(local, Oracle)
        if oracle:
            local.task = task
        try:
            rec = rebuild(task, local, spec, claude, db, work, ladder,
                          spent < escalations and not oracle)  # fmt: skip
        except RuntimeError as e:  # the committed model did not build, or not the same twice
            skipped[task["target"]] = str(e)[:200]
            continue
        spent += len(rec["rungs"]) > 1
        if not oracle:
            with record.open("a") as f:
                f.write(json.dumps(rec) + "\n")
        out.append(rec)
    if spec_brain and not isinstance(local, Oracle):
        from light_labs.evals import dbt_model as stage

        for task in needs_spec(every, records(record), specs(spec_path))[:spec_limit]:
            check()
            try:
                written = write_spec(
                    task, spec_brain(), stage.upstream_context(db, task["upstream"])
                )
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                break  # Claude could not be reached: the next run asks again
            with spec_path.open("a") as f:
                f.write(json.dumps(written) + "\n")
    return out, skipped


def scorecard(recs):
    """{(local brain, PROMPT): {category: row}} from the latest record per task: how many
    he wrote alone, how many each Claude rung settled, how many nobody did (`unsolved`:
    the task text may be too thin, see docs/guts-man.md) and how many stopped at the
    night's cap before any Claude call (`capped`). `spec` counts the tasks whose text
    carried a Claude-written spec."""
    latest = {}
    for r in recs:
        latest[(r["local"], r["prompt"], r["target"])] = r
    out = {}
    for (local, prompt, _), r in sorted(latest.items()):
        row = out.setdefault((local, prompt), {}).setdefault(
            r["category"],
            {"n": 0, "alone": 0, "settled": {}, "unsolved": 0, "capped": 0, "spec": 0},
        )
        row["n"] += 1
        row["spec"] += bool(r.get("spec"))
        if r["settled"] == r["local"]:
            row["alone"] += 1
        elif r["settled"]:
            row["settled"][r["settled"]] = row["settled"].get(r["settled"], 0) + 1
        elif r["capped"]:
            row["capped"] += 1
        else:
            row["unsolved"] += 1
    return out
