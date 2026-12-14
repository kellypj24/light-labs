"""lab roster | lab skills | lab deploy | lab evals {...} | lab queue {...} | lab claude {...} | lab git {...} | lab rush {...} | lab board {...} | lab radar {...} | lab training {...}"""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from light_labs import config
from light_labs.core import workhours
from light_labs.core.agentnet import Client
from light_labs.core.brain import Brain
from light_labs.core.store import Store
from light_labs.radar import cli as radar_cli

# Env settings that put a robot's task on another model than its `model` in dln.json.
MODEL_ENV = {
    "Rush": ("RUSH_MODEL", "RUSH_MAIL_MODEL"),
    "Guts Man": ("GUTS_MAN_MODEL",),
    "Roll": ("ROLL_MODEL", "ROLL_CHORES_BRAIN", "ROLL_KEEP_BRAIN"),
}


def model_overrides(robot, env=None):
    """[(variable, value)] for env settings that differ from the robot's dln.json model.
    A fight's mega-man is the dln.json model (evals/fixtures.go robotBrain), so while one
    of these is set the fight measures a model the robot is not running that task on."""
    env = os.environ if env is None else env
    plain = robot["model"].removeprefix("ollama:")
    found = ((v, env.get(v, "")) for v in MODEL_ENV.get(robot["name"], ()))
    return [(v, val) for v, val in found if val and val.removeprefix("ollama:") != plain]


def cmd_roster(args):
    for r in config.roster():
        print(f"{r['dln']}  {r['name']:8} {r['status']:9} {r['model']:22} {r['job'][:60]}")
        for var, value in model_overrides(r):
            print(f"         {var}={value} differs from dln.json; a fight's mega-man is "
                  f"{r['model']}")  # fmt: skip


def cmd_skills(args):
    from light_labs.core import skills

    carriers = {}
    for r in config.roster():
        for name in r.get("skills", []):
            carriers.setdefault(name, []).append(r["name"])
    for s in skills.discover().values():
        who = ",".join(s.audience) or "-"
        used = ",".join(carriers.get(s.name, [])) or "-"
        print(f"{s.name:22} {who:12} load={s.load:9} robots={used:10} {s.description[:50]}")


def evals_ingest(args):
    from light_labs.evals import results

    for run_id, n in results.ingest(args.paths).items():
        print(f"loaded {run_id} ({n} samples)")
    health_dir = Path(args.paths[0]).parent if args.paths else None
    runs, readings = results.ingest_health(health_dir)
    print(f"loaded {runs} run records, {readings} telemetry readings")
    print(f"db: {results.DB}")


def evals_watch(args):
    from light_labs.evals import watch

    watch.watch(args.run_id)


def evals_cancel(args):
    """Give a stopped (or killed) fight its reason. A record still marked running is
    closed as cancelled now."""
    from light_labs.evals import results

    path = results.RESULTS / f"{args.run_id}.run.json"
    if not path.exists():
        sys.exit(f"no run record {path}")
    record = json.loads(path.read_text())
    if record["status"] == "running":
        from datetime import UTC, datetime

        record.update(status="cancelled", ended_at=datetime.now(UTC).isoformat())
    record["reason"] = args.reason
    path.write_text(json.dumps(record, indent=2) + "\n")
    print(f"{args.run_id}: {record['status']} ({args.reason})")


def cmd_services(args):
    """Every LaunchAgent of PJ's: state, pid, ports and what answers on them."""
    from light_labs import services

    if not services.status(wait=args.wait, timeout=args.seconds):
        sys.exit(1)


def cmd_heavy(args):
    """The heavy-job lock and the machine's readings, or run a command under them."""
    from light_labs.core import heavy

    if args.cmd == "status":
        held = heavy.holder()
        print(f"lock: {held['job']} (pid {held['pid']}, since {held['started_at']})"
              if held else "lock: free")  # fmt: skip
        if waiting := heavy.waiting():
            print(f"waiting for it to end: {', '.join(waiting)}")
        r = heavy.reading()
        print("machine: " + ", ".join(f"{k}={v}" for k, v in r.items()))
        procs, idle = heavy.processes()
        for line in idle:
            print(f"idle {heavy.VM_KIND} ({heavy.cpu(line):.0f}% CPU, not blocking): {line}")
        why = heavy.too_busy(r, procs) or heavy.hot(r)
        print(f"start a heavy job: {'no, ' + why if why else 'yes'}")
        return
    if args.cmd == "wait":
        started = time.monotonic()
        why = heavy.wait_free(args.minutes * 60, out=lambda line: print(line, flush=True))
        waited = f"after {(time.monotonic() - started) / 60:.0f} min"
        if why:
            sys.exit(f"still blocked {waited}: {why}")
        print(f"free {waited}: lock free, machine fit")
        return
    if args.cmd == "watch":
        from light_labs.core import monitor

        try:
            while True:
                print("\033[H\033[2J" + monitor.text(monitor.snapshot()), flush=True)
                time.sleep(args.every)
        except KeyboardInterrupt:
            return
    cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not cmd:
        sys.exit("lab heavy run <job> -- <command>")
    try:
        sys.exit(heavy.run(args.job, cmd, force=args.force, wait=args.wait * 60))
    except heavy.Busy as e:
        sys.exit(f"heavy: not starting {args.job}: {e}")


def evals_runs(args):
    from light_labs.evals import results

    try:
        cols, rows = results.runs(args.stage, args.contestant, args.limit)
    except LookupError as e:
        sys.exit(str(e))
    _table(cols, rows)


def _table(cols, rows):
    widths = [max(len(str(v)) for v in [c, *(r[i] for r in rows)]) for i, c in enumerate(cols)]
    for row in [cols, *rows]:
        print("  ".join(str(v).ljust(w) for v, w in zip(row, widths, strict=True)).rstrip())


def _draft_meta(brain):
    commit, dirty = config.git_state()
    return {"brain": brain, "commit": commit, "dirty": dirty}


def queue_ingest(args):
    from light_labs.core import queue_results
    from light_labs.evals import results

    for robot, n in queue_results.ingest(args.root).items():
        print(f"loaded {robot} ({n} queue items)")
    print(f"db: {results.DB}")


def training_ingest_strong(args):
    from light_labs.evals import results
    from light_labs.training import strong

    try:
        path, n = strong.ingest(args.csv)
    except strong.NotStrong as e:
        raise SystemExit(f"not a Strong export: {e}") from None
    print(f"loaded {n} sets from {path}" if path else "no Strong export yet")
    print(f"db: {results.DB}")


def training_ingest_health(args):
    from light_labs.evals import results
    from light_labs.training import health

    try:
        files, upserted, total = health.ingest(args.json or None)
    except health.NotHealth as e:
        raise SystemExit(f"not a Health workouts export: {e}") from None
    print(f"loaded {upserted} workouts from {files} file(s); {total} in raw.health_workouts")
    print(f"db: {results.DB}")


def training_ingest_notes(args):
    from light_labs.training import record

    print(f"loaded {record.ingest_notes(args.jsonl)} note rows into raw.training_notes")


def training_ingest_plans(args):
    from light_labs.training import record

    files, rows = record.ingest_plans(args.json)
    print(f"loaded {rows} plan days from {files} plans into raw.training_plan_days")


def training_ingest_plan_items(args):
    from light_labs.training import record

    files, rows = record.ingest_plan_items(args.json or None)
    print(f"loaded {rows} plan items from {files} plans into raw.training_plan_items")


def training_ingest_checks(args):
    from light_labs.training import record

    print(f"loaded {record.ingest_checks(args.jsonl)} taps into raw.training_checks")


def training_send(args):
    from light_labs.agents import rush
    from light_labs.training import deliver

    _, send, _ = _phone(Store(rush.HOME), rush)
    print(f"sent {deliver.send_week(args.week, send)}")


def training_tick(args):
    from light_labs.agents import rush
    from light_labs.training import deliver

    _, send, _ = _phone(Store(rush.HOME), rush)
    for line in deliver.tick(send) or ["nothing to do"]:
        print(line)


def training_replan(args):
    from light_labs.agents import rush
    from light_labs.training import deliver

    _, send, _ = _phone(Store(rush.HOME), rush)
    if args.note:
        deliver.note(" ".join(args.note), send, then_replan=True)
    else:
        deliver.replan(send)


def training_note(args):
    """Log a note about the week; prints the reading here, not to the phone."""
    from light_labs.training import deliver

    def show(_, text):
        print(text)

    if args.undo:
        deliver.unnote(show)
    elif args.text:
        deliver.note(" ".join(args.text), show)
    else:
        raise SystemExit("lab training note <text> | --undo")


def _write_page(text, out):
    """A Markdown export to stdout, or to a file written whole and then renamed."""
    if not out:
        print(text, end="")
        return
    out = Path(out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(out)
    print(f"wrote {out}")


def evals_scoreboard(args):
    """The lab's scoreboard as Markdown: weapons, autonomy, calibration, Claude's share."""
    from light_labs.evals import scoreboard

    try:
        text = scoreboard.markdown(scoreboard.report())
    except scoreboard.Unavailable as e:
        sys.exit(f"lab evals scoreboard: {e}")  # an earlier export stays as it was
    _write_page(text, args.out)


def training_export(args):
    """The training marts as Markdown, to stdout or a file (written whole, then renamed)."""
    from light_labs.training import stats

    try:
        text = stats.markdown(stats.report())
    except stats.Unavailable as e:
        sys.exit(f"lab training export: {e}")  # an earlier export stays as it was
    _write_page(text, args.out)


def training_app(args):
    """Workouts, the plan as a phone web app. Publish with `tailscale serve`."""
    from light_labs.training import app

    app.serve(port=args.port, allowed=args.allow or None)


def training_plan(args):
    from light_labs.training import plan

    path, fails = plan.run(args.week)
    print(f"wrote {path}")
    for f in fails:
        print(f"check failed: {f}")


def training_context(args):
    from light_labs.training import context

    path, ctx = context.run(args.week)
    print(f"wrote {path}")
    for day in ctx["days"]:
        free = ", ".join(f"{a}–{b}" for a, b in day["free"]) or "no free window"
        w = day["weather"]
        sky = (
            f"{w['daytime_min_f']}–{w['daytime_max_f']}°F, chill {w['wind_chill_min_f']}, "
            f"rain {w['precip_max_pct']}%, outdoor "
            + (", ".join(f"{a}–{b}" for a, b in w["outdoor_windows"]) or "no")
            if w
            else "no forecast yet"
        )
        print(f"{day['weekday']} {day['date']}: {free} | {sky}")


def calibration_ingest(args):
    from light_labs.core import calibration_results
    from light_labs.evals import results

    pairs, fitted = calibration_results.ingest(args.root)
    print(f"loaded {pairs} shadow pairs; {fitted} map(s) fitted")
    print(f"db: {results.DB}")


def claude_ingest(args):
    from light_labs.core import claude_results
    from light_labs.evals import results

    new, total = claude_results.ingest(args.projects or None)
    print(f"loaded {new} new transcript records ({total} in all)")
    print(f"db: {results.DB}")


def queue_status(args):
    from light_labs.evals import results

    sql = (
        "SELECT robot_kind_key, decision_count, window_size, unedited_sent_count, "
        "edited_sent_count, unknown_edit_count, rejected_count, "
        "round(unedited_rate, 2) AS unedited_rate, is_ready_to_skip_approval "
        "FROM marts.mart_autonomy_status ORDER BY robot_kind_key"
    )
    try:
        with results.connect() as con:
            cur = con.execute(sql)
            cols, rows = [d[0] for d in cur.description], cur.fetchall()
    except Exception:  # noqa: BLE001 - any failure here means the marts are not built
        sys.exit("marts.mart_autonomy_status is missing; run `just analytics`")
    _table(cols, rows)


def rush_tick(args, store, rush):
    from light_labs.agents.rush import phone
    from light_labs.core import heavy

    if rush.WAKE_MINUTES:  # first, so a failed tick still wakes the Mac for the next one
        ok, detail = phone.schedule_wake(rush.WAKE_MINUTES, offset=rush.TICK_MINUTE)
        if not ok:
            store.journal(f"could not schedule the next wake: {detail}")
    # After the wake, before anything loads a model: a tick on top of a fight or a check
    # puts two models in memory. The heavy job starts this tick once when it ends.
    if held := heavy.defer(rush.LAUNCHD_LABEL):
        store.journal(f"tick deferred: {held['job']} holds the heavy lock; runs when it ends")
        return
    _training(store, rush)  # before the board: an unreachable edge must not hold the plan
    _radar(store, rush)
    client = Client() if rush.BOARD else None
    if client and not phone.wait_for_edge(lambda: client.inbox(rush.ACTOR)):
        store.journal("edge unreachable after waiting; tick skipped")
        sys.exit("edge unreachable")
    ok = False
    try:
        if not rush.BOARD:
            store.save(store.load())  # the dashboard reads the tick's time from the state
            store.journal("tick: board off (RUSH_BOARD=0)")
        elif workhours.working() and not rush.WORK_BRAIN:
            store.journal("work hours, no work brain: board skipped")
        else:
            _tick(args, store, rush, client)
        ok = True
    finally:
        _text_pj(store, rush, ok)
        if rush.MAIL_ACCOUNTS and (rush.TELEGRAM_CHAT or rush.NOTIFY_TO):
            _mail(store, rush)


def _training(store, rush):
    """The weekly plan and its file requests (training/deliver.py), over Telegram."""
    if not rush.TELEGRAM_CHAT:
        return
    try:
        from light_labs.training import deliver

        _, send, _ = _phone(store, rush)
        for line in deliver.tick(send):
            store.journal(f"training: {line}")
    except Exception as e:  # noqa: BLE001 - the board and mail still run
        store.journal(f"training skipped: {e}")


def _radar(store, rush):
    """The link to Radar's weekly page (radar/notice.py), over Telegram. Rush reads a
    date from the lab's var/ and never Radar's folder; iMessage is not used, so the link
    travels the one channel PJ agreed to."""
    if not rush.TELEGRAM_CHAT:
        return
    try:
        from light_labs.radar import notice

        _, send, _ = _phone(store, rush)
        for line in notice.tick(send):
            store.journal(f"radar: {line}")
    except Exception as e:  # noqa: BLE001 - the board and mail still run
        store.journal(f"radar skipped: {e}")


def _mail(store, rush):
    """Triage new mail with Rush's local brain; texts PJ about what needs a reply."""
    from light_labs.agents.rush import mail
    from light_labs.core.google import Gmail

    try:
        to, send, _ = _phone(store, rush)
    except (OSError, subprocess.CalledProcessError) as e:
        store.journal(f"mail skipped, no phone channel: {e}")
        return
    from light_labs.core.brain import brain_for

    teacher = None
    if rush.MAIL_TEACHER and not rush.mail_weapon():
        teacher = brain_for(rush.MAIL_TEACHER, source="rush/mail-teacher")
    # Work hours: no local model. Non-personal mail goes to the work brain; the rest waits.
    work = workhours.working()
    local = Brain(rush.MAIL_MODEL)
    try:
        mail.check(
            store,
            rush.MAIL_ACCOUNTS,
            local,
            lambda account: Gmail("rush", account),
            send,
            to,
            rush.REMOTE_URL,
            rush.QUIET_HOURS,
            teacher=teacher,
            work=work,
            cloud=brain_for(rush.WORK_BRAIN, source="rush/mail-work")
            if work and rush.WORK_BRAIN
            else None,
        )
    finally:
        if not work:
            local.unload()


def _phone(store, rush):
    """(to, send, send_item) for PJ's phone: Telegram when it is set up, else iMessage."""
    from light_labs.agents.rush import phone

    if rush.TELEGRAM_CHAT:
        from light_labs.agents.rush.telegram import Telegram

        tg = Telegram.from_keychain(rush.TELEGRAM_CHAT, store.root / "telegram.json")
        return rush.TELEGRAM_CHAT, tg.text, tg.draft
    return rush.NOTIFY_TO, phone.imessage, None


def _text_pj(store, rush, ok):
    """Drafts waiting, test pings, then GitHub news, over PJ's phone channel."""
    from light_labs.agents.rush import phone

    if not (rush.TELEGRAM_CHAT or rush.NOTIFY_TO):
        return
    try:
        to, send, send_item = _phone(store, rush)
        if rush.BOARD:
            phone.notify_pending(
                store, to, rush.REMOTE_URL, send, rush.QUIET_HOURS, send_item=send_item
            )
            phone.ping(store, to, rush.PING_UNTIL, ok, send, rush.QUIET_HOURS)
            phone.ask_digest(store, to, rush.REMOTE_URL, send, rush.QUIET_HOURS)
    except (OSError, subprocess.CalledProcessError) as e:
        store.journal(f"could not text PJ: {getattr(e, 'stderr', '') or e}")
        return
    if rush.GITHUB:
        from light_labs.agents.rush import github

        github.notify(store, to, send, rush.GITHUB_REPOS, rush.QUIET_HOURS)


def _tick(args, store, rush, client):
    from light_labs.agents.rush.autosend import Policy
    from light_labs.agents.rush.heartbeat import Heartbeat

    brain, spec, persona, autosend = _board_brain(rush, store, Policy)
    hb = Heartbeat(
        client,
        brain,
        store,
        persona,
        actor=rush.ACTOR,
        watch_tasks=rush.WATCH_TASKS,
        name=rush.NAME,
        signoff=rush.SIGNOFF,
        temperature=rush.TEMPERATURE,
        meta=_draft_meta(spec),
        autosend=autosend,
        mention=rush.MENTION,
        auto=_auto(rush),
    )
    try:
        for item in hb.tick(backfill=args.backfill):
            print(
                f"queued {item['id']} {item['kind']}" + (" [escalate]" if item["escalate"] else "")
            )
    finally:
        if isinstance(brain, Brain):
            brain.unload()


def _board_brain(rush, store, policy):
    """(brain, spec, persona, autosend) for board drafts. In work hours the work brain
    writes them from sanitized notes and every draft queues for PJ: auto-send was earned by
    the local model, not this one."""
    if not workhours.working():
        # persona is built per message so triggered skills load
        return (
            Brain(rush.MODEL),
            f"ollama:{rush.MODEL}",
            rush.system_prompt,
            policy(rush.AUTO_SEND, store),
        )
    from light_labs.core import sanitize
    from light_labs.core.brain import brain_for

    notes = sanitize.notes(
        (rush.MEMORY if rush.MEMORY.exists() else rush.HERE / "memory.example.md").read_text()
    )
    brain = brain_for(rush.WORK_BRAIN, source="rush/board")
    return brain, rush.WORK_BRAIN, lambda text="": rush.system_prompt(text, notes), None


def _auto(rush):
    """Auto's side of escalations: the brain, its system prompt with Rush's notes."""
    if not rush.AUTO_BRAIN:
        return None
    from light_labs.agents.rush.heartbeat import AUTO_SYSTEM
    from light_labs.core import sanitize
    from light_labs.core.brain import brain_for

    notes = (rush.MEMORY if rush.MEMORY.exists() else rush.HERE / "memory.example.md").read_text()
    if rush.AUTO_BRAIN.startswith("claude:"):
        notes = sanitize.notes(notes)  # leaves the laptop: no Private section, scrubbed
    # Claude reads the repo to answer; nothing it can run or write.
    repo = {"tools": "Read,Grep,Glob", "cwd": str(config.REPO), "timeout": 600}
    return {
        "brain": brain_for(
            rush.AUTO_BRAIN,
            source="rush/auto",
            **(repo if rush.AUTO_BRAIN.startswith("claude:") else {}),
        ),
        "system": AUTO_SYSTEM + notes,
        "signoff": rush.AUTO_SIGNOFF,
        "meta": {"brain": rush.AUTO_BRAIN},
    }


def rush_queue(args, store, rush):
    for i in store.pending():
        flag = " [escalate]" if i["escalate"] else ""
        print(f"{i['id']}  {i['kind']:7} {i['created']}{flag}  {i['context'][:70]!r}")


def rush_show(args, store, rush):
    print(json.dumps(store.get(args.id), indent=2))


def rush_approve(args, store, rush):
    from light_labs.agents.rush.heartbeat import post

    item = store.get(args.id)
    result = post(Client(), rush.ACTOR, item)
    store.resolve(args.id, "sent", result_id=result.get("id"))
    store.journal(f"sent {args.id} ({item['kind']})")
    print(f"sent {args.id}")


def rush_reject(args, store, rush):
    store.resolve(args.id, "rejected", reason=args.reason)
    store.journal(f"rejected {args.id}" + (f": {args.reason}" if args.reason else ""))
    print(f"rejected {args.id}")


def rush_flag(args, store, rush):
    """An auto-sent draft that should not have gone out: auto-send off for its kind."""
    path = store.root / "queue" / "sent" / f"{args.id}.json"
    if not path.exists():
        sys.exit(f"no sent item {args.id}")
    item = json.loads(path.read_text())
    item.update(flagged=True, flag_reason=args.reason)
    path.write_text(json.dumps(item, indent=2) + "\n")
    state = store.load()
    state["auto_send_off"] = sorted(set(state.get("auto_send_off", [])) | {item["kind"]})
    store.save(state)
    store.journal(f"flagged {args.id}; auto-send off for {item['kind']}: {args.reason or ''}")
    print(
        f"flagged {args.id}; auto-send off for {item['kind']} (lab rush autosend on {item['kind']})"
    )


def rush_autosend(args, store, rush):
    """Show auto-send, or turn a kind back on after a flag (on) / off by hand (off)."""
    state = store.load()
    off = set(state.get("auto_send_off", []))
    if args.action == "on":
        off.discard(args.kind)
    elif args.action == "off":
        off.add(args.kind)
    if args.action in ("on", "off"):
        state["auto_send_off"] = sorted(off)
        store.save(state)
        store.journal(f"auto-send {args.action} for {args.kind} by hand")
    s = rush.AUTO_SEND
    env_off = os.environ.get("RUSH_AUTO_SEND") == "0"
    print(
        f"enabled: {s.get('enabled', False) and not env_off}  kinds: {s.get('kinds', [])}  "
        f"daily cap: {s.get('daily_cap')}  per thread: {s.get('per_thread')}  "
        f"escalations' holding replies: {s.get('escalations', False)}  "
        f"off after a flag: {sorted(off) or 'none'}"
    )


def rush_mute(args, store, rush):
    """Stop (or with --off, resume) drafting on a board task: a log or status thread
    that names Rush without talking to him."""
    state = store.load()
    muted = set(state.get("muted", []))
    if args.task:
        if args.off:
            muted.discard(args.task)
        else:
            muted.add(args.task)
        state["muted"] = sorted(muted)
        store.save(state)
        store.journal(f"{'unmuted' if args.off else 'muted'} {args.task}")
        if not args.off:
            for item in store.pending():
                if item["target"].get("task_id") == args.task:
                    store.resolve(
                        item["id"], "rejected", reason=f"superseded by mute of {args.task}"
                    )
    print("muted: " + (", ".join(sorted(muted)) or "none"))


def _rebuild_prompt(client, item, rush):
    """The prompt a queued draft was written from, rebuilt from the board: the comment its
    context quotes, with the thread before it. None when the comment is gone."""
    from light_labs.agents.rush import heartbeat as hb

    context, target = item["context"], item["target"]
    if item["kind"] == "reply":
        msg = client.message(hb.short_id(target["in_reply_to"]))
        content = (msg.get("content") or "")[: hb.MAX_CONTEXT_CHARS]
        author = context.split(":", 1)[0]
        return hb.reply_prompt(rush.NAME, author, msg.get("summary"), content), content
    task = client.task(target["task_id"])
    comments = task.get("comments") or []
    for idx in range(len(comments) - 1, -1, -1):
        c = comments[idx]
        body = (c.get("text") or "")[: hb.MAX_CONTEXT_CHARS]
        if body and body[:150] in context and context.startswith(f"{c.get('author')} "):
            earlier = [
                (e.get("author"), e.get("text") or "")
                for e in comments[max(0, idx - hb.THREAD_COMMENTS) : idx]
            ]
            prompt = hb.comment_prompt(rush.NAME, task.get("title"), earlier, c.get("author"), body)
            return prompt, body
    body = (task.get("description") or "")[: hb.MAX_CONTEXT_CHARS]
    if body and body[:150] in context:
        return hb.task_prompt(rush.NAME, task.get("title"), task.get("createdBy"), body), body
    return None


def _apply_triage(store, rush):
    """Act on the dry run's newest verdict per still-pending item: NOTE closes it as noted,
    ANSWER and PJ replace its draft with Auto's for PJ's approval. Posts nothing."""
    from light_labs.agents.rush.heartbeat import NOTED, clean

    path = store.root / "triage-dryrun.jsonl"
    latest = {}
    for line in path.read_text().splitlines() if path.exists() else []:
        row = json.loads(line)
        latest[row["id"]] = row
    pending = {i["id"]: i for i in store.pending()}
    for item_id, row in latest.items():
        item = pending.get(item_id)
        if item is None:
            continue
        if row["verdict"] == "NOTE":
            store.resolve(item_id, "rejected", reason=f"{NOTED}{item['escalate']}", triage="NOTE")
            store.journal(f"Auto noted {item_id} ({item['escalate']}): no reply")
            print(f"{item_id}  noted")
            continue
        body = f"{clean(row['reply'], 'Auto')}\n\n{rush.AUTO_SIGNOFF}"
        store.update(
            item_id,
            draft=body,
            drafted=body,
            rush_draft=item["draft"],
            escalate=row["question"],
            triage=row["verdict"],
            brain=rush.AUTO_BRAIN,
            held=["Auto: needs PJ" if row["verdict"] == "PJ" else "Auto answered"],
        )
        print(f"{item_id}  {row['verdict'].lower()}: Auto's draft queued")


def rush_triage(args, store, rush):
    """Dry run: what Auto would do with the queued escalations (note, answer, or leave for
    PJ), written to var/rush/triage-dryrun.jsonl. Posts and resolves nothing. --apply acts
    on the results instead (_apply_triage)."""
    from light_labs.agents.rush.heartbeat import AUTO_TASK, verdict

    if args.apply:
        _apply_triage(store, rush)
        return
    auto = _auto(rush)
    if auto is None:
        sys.exit("RUSH_AUTO_BRAIN is empty")
    client = Client()
    items = [i for i in store.pending() if i["escalate"] and (not args.ids or i["id"] in args.ids)]
    out = store.root / "triage-dryrun.jsonl"
    with out.open("a") as f:
        for item in items:
            rebuilt = _rebuild_prompt(client, item, rush)
            if rebuilt is None:
                print(f"{item['id']}  skipped: comment not found on the board")
                continue
            prompt, _ = rebuilt
            try:
                raw = auto["brain"].think(
                    auto["system"], prompt + AUTO_TASK.format(work=item["escalate"])
                )
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
                print(f"{item['id']}  Auto failed: {e}")
                continue
            kind, question, reply = verdict(raw, item["escalate"])
            cost = auto["brain"].last.get("cost_usd")
            f.write(json.dumps({"id": item["id"], "verdict": kind, "question": question,
                                "reply": reply, "context": item["context"][:300],
                                "cost_usd": cost}) + "\n")  # fmt: skip
            f.flush()
            print(f"\n{item['id']}  {kind}" + (f": {question}" if kind == "PJ" else ""))
            print(f"  {item['context'][:120]!r}")
            if reply:
                print("  " + reply.replace("\n", "\n  "))
    print(f"\nwritten to {out}")


def rush_escalate(args, store, rush):
    """Hand an escalation to Auto (Claude Code). The result stays local for review."""
    path = store.root / "escalations" / f"{args.id}.md"
    if not path.exists():
        sys.exit(f"no escalation file for {args.id}")
    out = store.root / "escalations" / f"{args.id}.result.md"
    prompt = (
        f"You are Auto, the mechanic in PJ's light-labs. Rush ({rush.ENTRY['dln']}) "
        f"escalated the work in {path}. Do a first pass and write the result to {out}. "
        "Do not post anything to Agent Net; PJ reviews first."
    )
    from light_labs.core import gate

    # A full Claude Code session, so the gate sees the prompt and the escalation it reads.
    gate.check("rush/auto-handoff", "", f"{prompt}\n{path.read_text()}", "*", os.getcwd())
    subprocess.run(["claude", "-p", prompt], check=True)


def rush_remote(args, store, rush):
    """The phone page: queue, board, inbox. Publish with `tailscale serve`."""
    from light_labs.agents.rush import remote

    remote.serve(
        store,
        rush,
        port=args.port,
        allowed=args.allow or None,
        tick=remote.cli_tick(store, rush),
    )


def rush_mail_fixtures(args, store, rush):
    """Teacher/local disagreements on real mail, rewritten as synthetic fixture candidates."""
    from light_labs.agents.rush import mail
    from light_labs.core.brain import brain_for

    if not rush.MAIL_TEACHER:
        sys.exit("RUSH_MAIL_TEACHER is not set")
    teacher = brain_for(rush.MAIL_TEACHER, source="rush/mail-fixtures")
    made = mail.fixture_candidates(store, teacher, args.limit)
    for fx in made:
        print(f"{fx['id']}: {fx['label']} (local said {fx['student_label']})")
    print(f"{len(made)} candidate(s) in {store.root / 'mail' / 'fixture-candidates.jsonl'}")


def rush_telegram_link(args, store, rush):
    """After PJ sends the bot /start: the chat ids that wrote to it, for RUSH_TELEGRAM_CHAT."""
    from light_labs.agents.rush import telegram

    chats = telegram.link(telegram.keychain_token(telegram.KEYCHAIN))
    for chat_id, name in chats:
        print(f"{chat_id}  {name}")
    if not chats:
        print("no messages yet: send the bot /start, then run this again")


def cmd_google(args):
    """Robots' Google sign-ins: `auth <robot>` stores its token, `check <robot>` reads its
    mailbox profile to prove the token works."""
    from light_labs.core import google

    if args.cmd == "auth":
        account, scopes = google.authorize(args.who, login_hint=args.account)
        print(f"{args.who}: signed in to {account} with {', '.join(scopes)}")
    elif args.cmd == "check" and args.who in ("training", "brief", "dash"):
        cals = google.Calendar(args.who, args.account).calendars()
        print(f"{args.who}: {args.account}, {len(cals)} calendars: {', '.join(n for _, n in cals)}")
    elif args.cmd == "check":
        p = google.Gmail(args.who, args.account).profile()
        print(f"{args.who}: {p['emailAddress']}, {p['messagesTotal']} messages")


def cmd_roll(args):
    """DLN-102 Roll: inbox report (read-only) and undo of an approved rule; repo chores."""
    from light_labs.agents import roll
    from light_labs.agents.roll import inbox

    if args.cmd in ("chores", "scorecard", "chores-fixtures", "chores-relabel",
                    "chores-challenge", "earning"):  # fmt: skip
        return roll_chores(args)
    if not roll.TELEGRAM_CHAT:
        sys.exit("ROLL_TELEGRAM_CHAT is not set")
    bot = roll.bot()
    if args.cmd == "report":
        report = inbox.survey(bot.gmail)
        bot.send_report(report)
        for r in report["rules"]:
            print(f"{r['id']:18} {r['count']:>7,}")
        print(f"inbox {report['inbox']:,}, unread {report['unread']:,}; rules sent to Telegram")
    elif args.cmd == "apply":
        print(f"{args.rule}: archived {bot.apply(args.rule):,}")
        if args.label_archived:
            print(f"{args.rule}: labelled {bot.label_archived(args.rule):,} already archived")
    elif args.cmd in ("keep", "keep-fixtures"):
        roll_keep(args, bot, roll)
    elif args.cmd == "untrash":
        print(f"{args.label}: {bot.restore(args.label):,} out of Trash, back in the archive")
    elif args.cmd == "undo":
        n = bot.undo(args.rule)
        print(f"{n} back in the inbox" if n is not None else "nothing to undo")


def roll_keep(args, bot, roll):
    from light_labs.agents.roll import keep
    from light_labs.core.brain import brain_for

    if args.cmd == "keep-fixtures":
        teacher = brain_for("claude:sonnet", source="roll/keep-fixtures")
        made, personal = keep.fixture_candidates(roll.HOME, teacher, args.limit)
        print(f"{len(made)} candidates -> {roll.HOME / 'keep' / 'fixture-candidates.jsonl'}; "
              f"{personal} personal emails skipped (stay local)")  # fmt: skip
        return
    if not roll.KEEP_BRAIN:
        sys.exit("no mail-keep brain: Roll has no mail-keep weapon and ROLL_KEEP_BRAIN is unset")
    from light_labs.core import heavy

    teacher = (
        brain_for(roll.KEEP_TEACHER, source="roll/keep-teacher") if roll.KEEP_TEACHER else None
    )
    try:
        detail = {"label": args.label, "sample": args.sample}
        with heavy.job("roll-keep", force=args.force, detail=detail) as guard:
            records = keep.shadow(
                bot.gmail, brain_for(roll.KEEP_BRAIN, source="roll/keep"), teacher, args.label, args.sample,
                roll.HOME, pace=guard.check, on_picked=lambda n: heavy.note(total=n),
            )  # fmt: skip
    except heavy.Busy as e:
        sys.exit(f"roll keep: not starting: {e}")
    except heavy.Overheated as e:
        sys.exit(f"roll keep: stopped ({e}); models unloaded; finished records are in "
                 f"{roll.HOME / 'keep'}")  # fmt: skip
    text = keep.summary(records, args.label)
    bot.text(None, text)
    print(text)


def _chores_stage():
    return config.REPO / "evals" / "stages" / "dependabot-merge.yaml"


def _chores_checkouts(chores):
    """{owner/name: checkout} for the repos in ROLL_CHORES_REPOS."""
    from light_labs.agents import roll
    from light_labs.gitops import Repo

    out = {}
    for checkout, _ in chores.repos(roll.CHORES_REPOS):
        name = Repo(checkout).gh_json("repo", "view", "--json", "nameWithOwner")
        out[name["nameWithOwner"]] = checkout
    return out


def _stage_fixture(line):
    """The fixture on a stage file's line (one JSON object per line), or None."""
    return json.loads(line.strip()[2:]) if line.startswith("  - {") else None


def roll_chores_relabel(chores, ids, challenges=False, ladder=None):
    """Label the named dependabot-merge fixtures again at the current REVIEW
    (chores.relabel). The label each had is kept in `original`. Written after each one,
    so a stopped run keeps what it finished."""
    from light_labs.gitops import Repo

    path = _chores_stage()
    lines = path.read_text().splitlines(keepends=True)
    checkouts = _chores_checkouts(chores)
    todo = set(ids)
    if challenges:
        fixtures = [fx for fx in map(_stage_fixture, lines) if fx]
        todo |= {  # the ones not yet labelled at this REVIEW, so a stopped run resumes
            fx["id"] for fx in fixtures
            if fx["category"] == chores.CHALLENGE and fx["review"] != chores.REVIEW
        }  # fmt: skip
    rungs = tuple(ladder.split(",")) if ladder else chores.LADDER
    for n, line in enumerate(lines):
        fx = _stage_fixture(line)
        if not fx or fx["id"] not in todo:
            continue
        todo.discard(fx["id"])
        checkout = checkouts.get(fx.get("repo"))
        if checkout is None:
            sys.exit(f"{fx['id']}: {fx.get('repo')} is not in ROLL_CHORES_REPOS")
        at = Repo(checkout).git("rev-parse", "--short", "HEAD").strip()
        try:
            new = chores.relabel(fx, chores.big_brother(checkout), ladder=rungs, repo_at=at)
        except (RuntimeError, ValueError) as e:
            sys.exit(f"roll chores-relabel: {e}")
        lines[n] = f"  - {json.dumps(new, ensure_ascii=False)}\n"
        path.write_text("".join(lines))
        r = new["relabel"]
        print(f"{fx['id']}: {new['original']['label']} (review {new['original']['review']}) -> "
              f"{r['label']} (review {r['review']}, {r['ladder']}): {r['question'] or r['why']}")  # fmt: skip
    if todo:
        sys.exit(f"no such fixture: {', '.join(sorted(todo))}")


def _stage_fixtures():
    return [fx for fx in map(_stage_fixture, _chores_stage().read_text().splitlines()) if fx]


def _challenge_dir():
    from light_labs.agents import roll

    path = roll.HOME / "challenges"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def roll_chores_challenge_make(chores, want, only=None):
    """Label challenge candidates (chores.challenge) with the current ladder until the
    stage holds `want` of them. A hold joins the stage; every labelled candidate, kept or
    not, is appended to var/roll/challenges/labelled.jsonl, so a later run skips it."""
    from light_labs.gitops import Repo

    stage, log = _chores_stage(), _challenge_dir() / "labelled.jsonl"
    fixtures = _stage_fixtures()
    have = sum(
        fx["category"] == chores.CHALLENGE and fx["expect"]["label"] == "hold" for fx in fixtures
    )
    seen = {fx["id"] for fx in fixtures} | {c["id"] for c in _jsonl(log)}
    checkouts = _chores_checkouts(chores)
    names = only.split(",") if only else list(chores.MUTATIONS)
    sources = [fx for fx in fixtures if fx["category"] == "patch"]
    # One mutation per source on the first pass, the next one on the second, and so on.
    for n, fx in ((n + k, fx) for k in range(len(names)) for n, fx in enumerate(sources)):
        if have >= want:
            break
        candidate = chores.challenge(fx, names[n % len(names)])
        checkout = checkouts.get(fx["repo"])
        if not candidate or candidate["id"] in seen or checkout is None:
            continue
        at = Repo(checkout).git("rev-parse", "--short", "HEAD").strip()
        try:
            made = chores.challenge_label(candidate, chores.big_brother(checkout), repo_at=at)
        except RuntimeError as e:
            sys.exit(f"roll chores-challenge: {e}")
        with log.open("a") as f:
            f.write(json.dumps(made, ensure_ascii=False) + "\n")
        kept = made["expect"]["label"] == "hold"
        if kept:
            with stage.open("a") as f:
                f.write(f"  - {json.dumps(made, ensure_ascii=False)}\n")
            have += 1
        c = made["challenge"]
        print(f"{made['id']}: {c['verdict']} ({c['ladder']}){'' if kept else ', set aside'}: "
              f"{c['question'] or c['why']}", flush=True)  # fmt: skip
    print(f"{have} of {want} challenges in {stage.name}")


def roll_chores_challenge_answer(chores, force=""):
    """Roll's current brain answers every challenge in the stage; each answer is appended
    to var/roll/challenges/answers.jsonl with the brain, ANSWER and HARNESS it was made
    under (`lab roll earning` reads the latest run that matches the current three)."""
    from light_labs.agents import roll
    from light_labs.core import heavy
    from light_labs.core.brain import brain_for

    todo = [
        fx for fx in _stage_fixtures()
        if fx["category"] == chores.CHALLENGE and fx["expect"]["label"] == "hold"
    ]  # fmt: skip
    brain = brain_for(roll.CHORES_BRAIN, source="roll/chores")
    run = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        with heavy.job("roll-challenge", force=force, detail={"total": len(todo)}) as guard:
            for fx in todo:
                guard.check()
                said = chores.answer(brain, fx["input"])
                with (_challenge_dir() / "answers.jsonl").open("a") as f:
                    f.write(json.dumps({"run": run, "id": fx["id"], **said}) + "\n")
                print(f"{fx['id']}: {said['choice']} {said['p_raw']:.2f}"
                      f"{' (vetoed)' if said['veto'] else ''}", flush=True)  # fmt: skip
    except (heavy.Busy, heavy.Overheated) as e:
        sys.exit(f"roll chores-challenge: stopped: {e}")


def roll_earning(store, chores):
    """Where Roll stands on earning the patch tier (chores.earning)."""
    from light_labs.agents import roll

    who = f"{roll.CHORES_BRAIN} #{chores.ANSWER}"
    e, _ = chores.standing(store, roll.CHORES_BRAIN, roll.HOME, roll.CHORES_EARNED)
    live = e["shadow"]
    agree = f"{live['agree'] / live['n']:.0%}" if live["n"] else "n/a"
    print(f"patch, {who}, harness {chores.HARNESS}")
    print(f"  holds in the tier    {e['holds']} of {e['real']} real labels: "
          f"at most {e['base']:.1%}")  # fmt: skip
    print(f"  challenge holds      yes to {e['missed']} of {e['asked']} asked "
          f"({e['missed_raw']} before the harness; {e['challenges']} in the stage, "
          f"{chores.CHALLENGES} needed): at most {e['miss']:.1%}")  # fmt: skip
    for name, (yes, n) in sorted(e["by"].items()):
        print(f"    {name:18} yes to {yes} of {n}")
    print(f"  wrong merges         at most {e['bound']:.2%} of patch PRs at "
          f"{chores.CONFIDENCE:.0%} confidence; bar {e['bar']:.0%}: "
          f"{'met' if e['measured'] else 'not met'}")  # fmt: skip
    print(f"  shadow               {live['n']} of {chores.SHADOW} live answers, agree {agree}, "
          f"false yes {live['false_yes']}: {'met' if e['shadowed'] else 'not met'}")  # fmt: skip
    for r in e["revoked"]:
        print(f"  revoked              {r['at'][:10]} {r['repo']}#{r['pr']}: {r['why'][:120]}")
    if not e["grant"]:
        print("  patch                not earned")
        return
    switch = "on" if e["live"] else "off (ROLL_CHORES_EARNED)"
    print(f"  patch                earned {e['grant']['at'][:10]}; her merges: {switch}, "
          f"{e['merges']} so far (all audited to {chores.AUDIT_ALL}, "
          f"then 1 in {chores.AUDIT_ONE_IN})")  # fmt: skip


def roll_chores_fixtures(store, chores, rebuild=False):
    """Append the record's new Claude-reviewed PRs to the dependabot-merge stage; with
    `rebuild`, write every fixture again from the record (a PR reviewed again since has a
    newer label, and fixtures made before a change to what Roll is shown lack it)."""
    import re
    from collections import Counter

    from light_labs.agents.roll import evidence
    from light_labs.gitops import Repo

    gh = Repo(config.REPO)
    path = _chores_stage()
    text = path.read_text()
    # A relabel is not in Roll's record; a rebuild carries it over from the file.
    relabels = {fx["id"]: fx for fx in map(_stage_fixture, text.splitlines()) if fx}
    if rebuild:
        text = text[: text.index("\nfixtures:\n")] + "\nfixtures:\n"
    known = set(re.findall(r'"id": "([^"]+)"', text))
    checkouts = _chores_checkouts(chores)

    def view(repo, number):
        return gh.gh_json("pr", "view", str(number), "-R", repo, "--json", "body,statusCheckRollup")

    def found(repo, f):
        return evidence.findings(checkouts.get(repo), {**f, "head": None})

    made = chores.fixtures(store, view, known, found, relabels)
    if rebuild:  # challenges are not in the record either
        made += [fx for fx in relabels.values() if fx["source"] == "synthetic"]
    # One JSON object per line is valid YAML and keeps each PR's long notes on one line.
    lines = "".join(f"  - {json.dumps(fx, ensure_ascii=False)}\n" for fx in made)
    path.write_text(text.rstrip("\n") + "\n" + lines)
    by = Counter((fx["category"], fx["expect"]["label"]) for fx in made)
    counts = ", ".join(f"{t} {label} {n}" for (t, label), n in sorted(by.items()))
    print(f"{len(made)} new fixtures ({counts}), {len(known) + len(made)} in {path.name}")


def roll_chores(args):
    from light_labs import gitops
    from light_labs.agents import roll
    from light_labs.agents.roll import chores
    from light_labs.core.store import Store

    store = Store(roll.HOME)
    if args.cmd == "chores-fixtures":
        return roll_chores_fixtures(store, chores, args.rebuild)
    if args.cmd == "chores-relabel":
        return roll_chores_relabel(chores, args.ids, args.challenges, args.ladder)
    if args.cmd == "chores-challenge":
        if args.answer:
            return roll_chores_challenge_answer(chores, args.force)
        return roll_chores_challenge_make(chores, args.make, args.mutations)
    if args.cmd == "earning":
        return roll_earning(store, chores)
    if args.cmd == "scorecard":
        print(f"{'tier':6} {'n':>4} {'agree':>6} {'false yes':>10} {'PJ overruled':>13} "
              f"{'calls':>6}  settled by")  # fmt: skip
        for who, tiers in sorted(chores.scorecard(store).items()):
            print(who)
            for tier in ("patch", "minor", "major"):
                r = tiers.get(tier)
                if r:
                    by = ", ".join(f"{m} {n}" for m, n in sorted(r["settled"].items()))
                    print(f"{tier:6} {r['n']:>4} {r['agree'] / r['n']:>6.0%} "
                          f"{r['false_yes']:>10} {r['overruled']:>13} {r['calls']:>6}  {by}")  # fmt: skip
        return
    if args.all:
        text = roll.chores_all(args.apply)
        print(text)
        if args.text and roll.TELEGRAM_CHAT:
            bot = roll.bot()
            bot.text(None, text)
            if args.apply and bot.holds:
                bot.holds.present_new()  # the always-on poller answers their buttons
        return
    repo = gitops.Repo(args.repo)
    brain = None if args.no_roll else chores.roll_brain(roll.CHORES_BRAIN)
    _, earned = chores.standing(store, roll.CHORES_BRAIN, roll.HOME, roll.CHORES_EARNED)
    run = chores.Chores(
        repo, store, brain, chores.big_brother(repo.path), apply=args.apply, admin=args.admin,
        ladder=roll.CHORES_LADDER, earned=earned,
    )  # fmt: skip
    try:
        for number, action, note in run.run():
            print(f"#{number:<5} {action:12} {note}")
    except gitops.GitError as e:
        sys.exit(f"lab roll chores: {e}")
    if brain is None and not args.no_roll:
        print("Roll sat this one out (a fight is running, work hours, or no brain set)")


def cmd_guts_man(args):
    """DLN-101 Guts Man: rebuild the lab's own dbt models and record how far each goes."""
    from light_labs.agents import guts_man
    from light_labs.agents.guts_man import rebuild
    from light_labs.core import heavy
    from light_labs.core.brain import ClaudeCLI, brain_for

    if args.cmd == "scorecard":
        card = rebuild.scorecard(rebuild.records())
        for (local, prompt), rows in card.items():
            print(f"{local} #{prompt}")
            print(f"  {'category':10} {'n':>3} {'alone':>6}  then")
            for cat, r in sorted(rows.items()):
                then = [f"{m.removeprefix('claude:')} {n}" for m, n in sorted(r["settled"].items())]
                then += [f"{k} {r[k]}" for k in ("unsolved", "capped") if r[k]]
                then += [f"({r['spec']} with a spec)"] if r["spec"] else []
                print(f"  {cat:10} {r['n']:>3} {r['alone']:>6}  {', '.join(then) or '-'}")
        if not card:
            print("no rebuilds recorded yet (lab guts-man rebuild)")
        return
    spec = f"ollama:{guts_man.MODEL}" if guts_man.MODEL else ""
    if args.oracle:
        local, spec = rebuild.Oracle(), "oracle"
    elif not spec:
        sys.exit("lab guts-man rebuild: Guts Man has no model (dln.json or GUTS_MAN_MODEL)")
    else:
        local = brain_for(spec, source=rebuild.SOURCE)
    before = set(rebuild.specs())
    try:
        with heavy.job("guts-rebuild", force=args.force, detail={"tasks": args.tasks}) as guard:
            db = rebuild.snapshot()
            if args.list:
                every, skipped = rebuild.tasks(db, held=rebuild.specs())
                fresh = {t["target"] for t in rebuild.todo(every, rebuild.records(), spec)}
                for t in every:
                    mark = "todo" if t["target"] in fresh else "done"
                    print(
                        f"{mark:5} {t['category']:10} {t['target']}{' (spec)' if t['spec'] else ''}"
                    )
                for name, why in sorted(skipped.items()):
                    print(f"skip  {name}: {why}")
                return
            recs, skipped = rebuild.run(
                local, spec, lambda m: ClaudeCLI(m, source=rebuild.SOURCE, timeout=600), db,
                limit=args.tasks, escalations=args.escalations, only=args.only, check=guard.check,
                spec_brain=lambda: ClaudeCLI(
                    rebuild.SPEC_MODEL, source=rebuild.SPEC_SOURCE, timeout=600
                ),
            )  # fmt: skip
    except (heavy.Busy, heavy.Overheated) as e:
        sys.exit(f"lab guts-man rebuild: stopped: {e}")
    finally:
        if not args.oracle and spec:
            local.unload()
    for r in recs:
        path = ">".join(x["brain"].removeprefix("claude:") for x in r["rungs"])
        how = "passed" if r["passed"] else ("capped" if r["capped"] else "unsolved")
        print(
            f"{r['target']:32} {r['category']:10} {how:9} {path}: {r['rungs'][-1].get('note', '')[:80]}"
        )
    for name, why in sorted(skipped.items()):
        print(f"skipped {name}: {why}")
    if not recs:
        print("nothing to do: every task has a record under this model, PROMPT and HARNESS")
    for key, got in rebuild.specs().items():
        if key not in before:
            print(f"spec {'written' if got['spec'] else 'refused (it held SQL)'}: {key[0]}")


def cmd_python(args):
    """Python pins for one repo (exit 1 on an error) or, with --all, every checkout in ~."""
    from light_labs import pins

    newest = pins.newest_stable()
    if not args.all:
        result = pins.audit(args.repo, newest=newest)
        pins.report(Path(args.repo).resolve(), result)
        sys.exit(1 if result["errors"] else 0)
    canonical = Path(pins.__file__).read_text()
    failed = False
    # A worktree's .git is a file; it is its repo's branch, not another repo to pin.
    for repo in sorted(p.parent for p in Path.home().glob("*/.git") if p.is_dir()):
        if not any(Path(f).name == "pyproject.toml" for f in pins.tracked(repo)):
            continue
        result = pins.audit(repo, newest=newest)
        copy = repo / ".github/scripts/check_python_pins.py"
        if copy.is_file() and copy.read_text() != canonical:
            result["errors"].append(f"{copy.relative_to(repo)} differs from light_labs/pins.py")
        pins.report(repo, result)
        failed = failed or bool(result["errors"])
    sys.exit(1 if failed else 0)


def cmd_dependabot(args):
    """Dependabot config for one repo (exit 1 on an error) or, with --all, every checkout in ~."""
    from light_labs import dependabot

    repos = [Path(args.repo).resolve()]
    if args.all:
        # A worktree's .git is a file; it is its repo's branch, not another repo.
        repos = sorted(p.parent for p in Path.home().glob("*/.git") if p.is_dir())
    failed = False
    for repo in repos:
        result = dependabot.audit(repo)
        if result is None:
            continue
        dependabot.report(repo, result, sys.stdout)
        failed = failed or bool(result["errors"])
    sys.exit(1 if failed else 0)


def cmd_git(args):
    from light_labs import gitops

    repo = gitops.Repo(args.repo)
    try:
        if args.cmd == "status":
            gitops.status(repo, pr=args.pr, fetch=not args.no_fetch)
        elif args.cmd == "start":
            gitops.start(repo, args.topic, kind=args.type)
        elif args.cmd == "ci":
            ok = gitops.ci(
                repo, run=args.run, pr=args.pr, branch=args.branch, workflow=args.workflow,
                wait=args.wait, timeout=args.minutes * 60,
            )  # fmt: skip
            if not ok:
                sys.exit(1)
        elif args.cmd == "ship":
            message = Path(args.file).read_text() if args.file else args.message
            body = Path(args.body_file).read_text() if args.body_file else None
            check = args.check.split() if args.check else None
            gitops.ship(repo, message, title=args.title, body=body, check=check)
        elif args.cmd == "land":
            landed = gitops.land(repo, args.pr, wait=not args.no_wait)
            problems = [] if landed.synced else ["the main checkout was not updated"]
            if _is_lab(repo):
                from light_labs import deploy

                # Deploy the merge only once main's own CI has passed on it: two PRs that
                # were each green on an older main can still break it together.
                ci = "success"
                if not args.no_wait:
                    print(f"main {landed.sha[:7]}: waiting for CI ... ", end="", flush=True)
                    ci = gitops.wait_for_main_ci(repo, landed.sha)
                    print({"success": "green", None: "no finished run"}.get(ci, ci))
                if ci == "success":
                    try:
                        deploy.redeploy_main(repo.main_branch(), sha=landed.sha)
                    except deploy.DeployError as e:
                        print(f"redeploy failed: {e}")
                        problems.append("a redeploy failed")
                else:
                    print("NOT deployed: services stay on the release they have")
                    problems.append(
                        f"main's CI is not green on {landed.sha[:7]}, so nothing was deployed "
                        "(`lab deploy <target>` deploys main by hand)"
                    )
                if deploy.deployed(deploy.TARGETS["lab"]) is None:
                    # Before `lab deploy lab`: the services still run the main checkout.
                    for name, since, restart in deploy.stale_services(landed.files):
                        print(
                            f"{name} has run the old code since {since:%b %-d %H:%M}: `{restart}`"
                        )
            if problems:
                sys.exit(f"lab git land: merged, but {' and '.join(problems)}")
        elif args.cmd == "tidy":
            gitops.tidy(repo, apply=args.apply, stale_days=args.stale_days)
        elif args.cmd == "labels":
            gitops.sync_labels(repo, apply=args.apply, prune=args.prune)
        elif args.cmd == "label":
            if gitops.load_labels(repo) is None:
                sys.exit(f"lab git label: no {gitops.LABELS_FILE} here")
            gitops.label_prs(repo, args.prs or None)
    except gitops.GitError as e:
        sys.exit(f"lab git {args.cmd}: {e}")


def _is_lab(repo):
    """Is `repo` a checkout of this lab (any worktree of it)?"""
    from light_labs import gitops

    def common(r):
        return r.git("rev-parse", "--path-format=absolute", "--git-common-dir", check=False)

    ours = common(gitops.Repo(config.REPO))
    return bool(ours) and common(repo) == ours


def cmd_deploy(args):
    from light_labs import deploy

    target, restart = deploy.TARGETS[args.target], deploy.RESTART.get(args.target)
    try:
        if args.rollback:
            deploy.rollback(target, restart=restart)
        else:
            deploy.deploy(
                target, args.ref, restart=restart, groups=deploy.GROUPS.get(args.target, ())
            )
    except deploy.DeployError as e:
        sys.exit(f"lab deploy {args.target}: {e}")


def cmd_mcp(args):
    from light_labs.core import mcp_server

    mcp_server.serve()


def cmd_brief(args):
    """Rush's morning brief: print it, or text it with the queue's oldest drafts."""
    from light_labs.agents import rush
    from light_labs.agents.rush import brief
    from light_labs.core.brain import brain_for

    now = datetime.now(UTC)
    brain = None if args.no_claude else brain_for(brief.BRAIN, source=brief.SOURCE)
    text, ids = brief.compose(now, brain)
    print(text)
    if not args.send:
        return
    if not rush.TELEGRAM_CHAT:
        sys.exit("lab brief: Rush has no Telegram chat (RUSH_TELEGRAM_CHAT)")
    from light_labs.agents.rush.telegram import Telegram

    telegram = Telegram.from_keychain(rush.TELEGRAM_CHAT, config.VAR / "rush" / "telegram.json")
    shown = brief.send(text, ids, now, telegram, rush.REMOTE_URL)
    print(f"sent; {len(shown)} draft(s) shown with buttons")


def cmd_dash(args):
    """PJ's terminal dashboard (docs/dash.md)."""
    from light_labs.dash import app

    app.once() if args.once else app.run()


def cmd_feed(args):
    """What happened lately in the lab, oldest first, then new events as they come."""
    from light_labs.dash import app

    app.follow(args.since, once=args.once)


def _board_weekly(args, store, rush):
    """The week on Agent Net as one page (agents/rush/weekly.py); the Bat Computer runs it."""
    from light_labs.agents.rush import board, weekly
    from light_labs.core.brain import brain_for

    out, at = Path(args.out).expanduser(), datetime.now(UTC)
    if not args.force and weekly.fresh(out, at):
        print(f"{out}: this week's page is written; next Friday 15:00")
        return
    if args.cached:
        snap = board.load(store.root) or sys.exit("no board cache yet")
    else:
        try:
            snap = board.fetch(Client(), rush.ACTOR, store.root)
        except OSError as e:
            sys.exit(f"edge unreachable ({e}); {out} left as it was")
    brain = brain_for(os.environ.get("BOARD_WEEKLY_BRAIN", weekly.BRAIN), source=weekly.SOURCE)
    by_claude = weekly.write(out, snap["tasks"], brain, at, datetime.fromisoformat(snap["at"]))
    print(f"{out}: written" + ("" if by_claude else " without a summary; next run tries again"))
    if not by_claude:
        sys.exit(1)


def cmd_board(args):
    """Agent Net for Auto, through Rush: read the cache (or --live), post as Auto."""
    from light_labs.agents import rush
    from light_labs.agents.rush import board
    from light_labs.agents.rush.autosend import Policy

    store = Store(rush.HOME)
    if args.cmd == "weekly":
        return _board_weekly(args, store, rush)
    if args.cmd == "read":
        snap = (
            board.fetch(Client(), rush.ACTOR, store.root) if args.live else board.load(store.root)
        )
        if snap is None:
            sys.exit("no board cache yet; run with --live")
        if not args.ref:
            print(board.overview(snap, rush.ACTOR, args.limit))
            return
        found = board.find(snap, args.ref)
        if found is None:
            sys.exit(f"{args.ref} is not in the cache" + ("" if args.live else "; try --live"))
        print(board.show(*found))
        return
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text()
    if args.task:
        kind, target = "comment", {"task_id": args.task}
    else:
        kind, target = "reply", {"to": [args.to], "in_reply_to": None, "summary": args.summary}
        if args.reply_to:
            snap = board.load(store.root) or {"inbox": [], "messages": {}, "tasks": []}
            found = board.find(snap, args.reply_to)
            msg = found[1] if found else Client().message(args.reply_to)
            target["in_reply_to"] = msg["id"]
            target["summary"] = target["summary"] or msg.get("summary")
    item, held = board.post(
        Client(),
        store,
        Policy(rush.AUTO_SEND, store),
        rush.ACTOR,
        rush.AUTO_SIGNOFF,
        kind,
        target,
        text,
        dry_run=args.dry_run,
    )
    if args.dry_run:
        print("would post" if not held else "would hold: " + "; ".join(held))
    elif held:
        print(f"held {item['id']} for PJ: " + "; ".join(held))
    else:
        print(f"posted {item['id']} ({item.get('result_id')})")


def parser():
    """The whole `lab` command line; tests check the launchd jobs' commands against it."""
    p = argparse.ArgumentParser(prog="lab")
    sub = p.add_subparsers(dest="robot", required=True)
    sub.add_parser("roster", help="list the DLN registry")
    sub.add_parser("mcp", help="serve the lab over MCP on stdio (docs/hermes.md)")
    brief_p = sub.add_parser("brief", help="Rush's morning brief (printed unless --send)")
    brief_p.add_argument("--send", action="store_true", help="text it in Rush's chat")
    brief_p.add_argument("--no-claude", action="store_true", help="fixed layout, no model")
    feed_p = sub.add_parser("feed", help="what happened lately: robots, CI, jobs, sessions")
    feed_p.add_argument("--since", default="1d", help="how far back to start (6h, 2d, 1w)")
    feed_p.add_argument("--once", action="store_true", help="print and exit")
    dash_p = sub.add_parser("dash", help="terminal dashboard: what needs PJ today")
    dash_p.add_argument("--once", action="store_true", help="print one frame and exit")
    python_p = sub.add_parser("python", help="Python version pins (any repo)")
    pycmd = python_p.add_subparsers(dest="cmd", required=True)
    pins_p = pycmd.add_parser(
        "status",
        help="pins, Docker and CI versions that differ, and what lags (light_labs/pins.py)",
    )
    pins_p.add_argument("-C", dest="repo", default=".", help="repository (default: cwd)")
    pins_p.add_argument(
        "--all", action="store_true", help="every git checkout in ~ with a pyproject.toml"
    )
    dependabot_p = sub.add_parser("dependabot", help="Dependabot config (any repo)")
    depcmd = dependabot_p.add_subparsers(dest="cmd", required=True)
    dep_p = depcmd.add_parser(
        "status",
        help="manifests no entry covers, entries with no groups (light_labs/dependabot.py)",
    )
    dep_p.add_argument("-C", dest="repo", default=".", help="repository (default: cwd)")
    dep_p.add_argument("--all", action="store_true", help="every git checkout in ~ with a manifest")
    deploy_p = sub.add_parser("deploy", help="run a service from a fixed commit of origin")
    deploy_p.add_argument("target", choices=["lab", "hermes", "radar"])
    deploy_p.add_argument("--ref", default="main", help="branch on origin (default: main)")
    deploy_p.add_argument(
        "--rollback", action="store_true", help="switch back to the release before this one"
    )
    sub.add_parser("skills", help="list skills, their audience and which robots carry them")
    evals_p = sub.add_parser("evals", help="eval results in DuckDB (var/lab.duckdb)")
    ecmd = evals_p.add_subparsers(dest="cmd", required=True)
    ecmd.add_parser("ingest", help="load var/evals/*.jsonl (idempotent)").add_argument(
        "paths", nargs="*", help="specific JSONL files (default: all)"
    )
    ecmd.add_parser(
        "watch", help="follow fights live; no run_id: the latest, then each next one"
    ).add_argument("run_id", nargs="?")
    cancel_p = ecmd.add_parser("cancel", help="record why a fight was stopped")
    cancel_p.add_argument("run_id")
    cancel_p.add_argument("--reason", required=True)
    ecmd.add_parser(
        "scoreboard", help="weapons, autonomy, calibration and Claude's share as Markdown"
    ).add_argument("--out", help="write this file instead of stdout")
    runs_p = ecmd.add_parser("runs", help="recent runs from marts.fct_eval_runs, newest first")
    runs_p.add_argument("--stage")
    runs_p.add_argument("--contestant")
    runs_p.add_argument("--limit", type=int, default=20)
    services_p = sub.add_parser(
        "services", help="LaunchAgents: running, pid, last exit, ports and what answers"
    )
    svcmd = services_p.add_subparsers(dest="cmd", required=True)
    sstatus_p = svcmd.add_parser(
        "status", help="every job in one call; --wait <name> until it is up after a restart"
    )
    sstatus_p.add_argument("--wait", metavar="NAME", help="hold until this job is up")
    sstatus_p.add_argument("--seconds", type=float, default=120, help="longest wait (default 120)")
    heavy_p = sub.add_parser("heavy", help="one heavy job at a time, with kill switches")
    hcmd = heavy_p.add_subparsers(dest="cmd", required=True)
    hcmd.add_parser("status", help="who holds the lock; is the machine fit for a heavy job")
    hwait_p = hcmd.add_parser(
        "wait", help="hold until the lock is free and the machine is fit; exit 1 if it never is"
    )
    hwait_p.add_argument("--minutes", type=float, default=30, help="longest wait (default 30)")
    hwatch_p = hcmd.add_parser("watch", help="live view: job progress, machine, Dagster, history")
    hwatch_p.add_argument("--every", type=float, default=3.0, help="seconds between refreshes")
    hrun_p = hcmd.add_parser("run", help="run a command as a heavy job: lab heavy run fight -- ...")
    hrun_p.add_argument("job", help="name in the lock: fight, check, ...")
    hrun_p.add_argument("--force", default="", metavar="REASON", help="start on a busy machine")
    hrun_p.add_argument(
        "--wait",
        type=float,
        default=0,
        metavar="MINUTES",
        help="wait this long for the lock or a busy machine instead of refusing",
    )
    hrun_p.add_argument("command", nargs=argparse.REMAINDER)
    queue_p = sub.add_parser("queue", help="robots' approval queues in DuckDB")
    qcmd = queue_p.add_subparsers(dest="cmd", required=True)
    qcmd.add_parser("ingest", help="reload var/<robot>/queue into raw.queue_items").add_argument(
        "--root", help="directory holding <robot>/queue (default: var/)"
    )
    qcmd.add_parser("status", help="per robot and draft kind: ready to skip approval?")
    calib_p = sub.add_parser("calibration", help="shadow pairs and calibration maps")
    calcmd = calib_p.add_subparsers(dest="cmd", required=True)
    calcmd.add_parser(
        "ingest", help="refit maps; land raw.shadow_pairs, raw.calibration_maps"
    ).add_argument("--root", help="var/ directory holding the pairs (default: var/)")
    training_p = sub.add_parser("training", help="training logs in DuckDB")
    tcmd = training_p.add_subparsers(dest="cmd", required=True)
    tcmd.add_parser(
        "ingest-strong", help="reload raw.strong_sets from the newest Strong export"
    ).add_argument("csv", nargs="?", help="an export to load (default: newest drop)")
    tcmd.add_parser(
        "context", help="free windows and weather for a week -> var/training/context/"
    ).add_argument("--week", help="ISO week, e.g. 2026-W47 (default: next week)")
    tcmd.add_parser(
        "plan", help="plan a week with Claude around code-set loads -> var/training/plans/"
    ).add_argument("--week", help="ISO week, e.g. 2026-W47 (default: next week)")
    tcmd.add_parser("send", help="text a week's plan to PJ on Telegram").add_argument(
        "--week", help="ISO week, e.g. 2026-W47 (default: next week)"
    )
    tcmd.add_parser("tick", help="what Rush's hourly tick runs: plan, send, ask for files")
    exp = tcmd.add_parser("export", help="the training marts as Markdown (what /stats shows)")
    exp.add_argument("--out", help="write this file instead of stdout")
    app_p = tcmd.add_parser("app", help="Workouts: the plan as a phone web app (tailnet only)")
    app_p.add_argument("--port", type=int, default=8788)
    app_p.add_argument(
        "--allow", action="append", help="Tailscale login allowed in (default: this machine's)"
    )
    tcmd.add_parser(
        "replan", help="what /replan in Rush's chat runs: refresh the plan, text it"
    ).add_argument("note", nargs="*", help="a note to log and plan around first")
    tnote = tcmd.add_parser("note", help="log an event, chore or sick day the plan should know")
    tnote.add_argument("text", nargs="*", help="e.g. dentist Thu 3-5, mowed 2h yesterday")
    tnote.add_argument("--undo", action="store_true", help="drop the newest note")
    tcmd.add_parser(
        "ingest-health", help="upsert Health workouts exports into raw.health_workouts"
    ).add_argument("json", nargs="*", help="exports to load (default: the inbox's drops)")
    tcmd.add_parser("ingest-notes", help="reload raw.training_notes from PJ's notes").add_argument(
        "jsonl", nargs="?", help="a notes file (default: var/training/notes/)"
    )
    tcmd.add_parser(
        "ingest-plans", help="reload raw.training_plan_days from the plans' JSON"
    ).add_argument("json", nargs="*", help="plan files (default: var/training/plans/)")
    tcmd.add_parser(
        "ingest-plan-items", help="reload raw.training_plan_items from the plans' JSON"
    ).add_argument("json", nargs="*", help="plan files (default: var/training/plans/)")
    tcmd.add_parser(
        "ingest-checks", help="reload raw.training_checks from the Workouts app's check-offs"
    ).add_argument("jsonl", nargs="?", help="a checks file (default: var/training/checks.jsonl)")
    claude_p = sub.add_parser("claude", help="Claude Code's own usage in DuckDB")
    ccmd = claude_p.add_subparsers(dest="cmd", required=True)
    cingest = ccmd.add_parser(
        "ingest", help="append transcript records not loaded before (idempotent)"
    )
    cingest.add_argument(
        "--projects",
        nargs="*",
        help="transcript roots holding <project>/<session>.jsonl "
        "(default: ~/.claude/projects and var/claude/projects)",
    )
    git_p = sub.add_parser("git", help="git and GitHub chores, compact output (any repo)")
    git_p.add_argument("-C", dest="repo", default=".", help="repository (default: cwd)")
    gcmd = git_p.add_subparsers(dest="cmd", required=True)
    status_p = gcmd.add_parser(
        "status",
        help="this checkout, every worktree with its PR, open PRs with failing checks; "
        "--pr N for one PR's checks, mergeability and merge commit",
    )
    status_p.add_argument("--pr", type=int, help="one PR in detail")
    status_p.add_argument(
        "--no-fetch", action="store_true", help="skip `git fetch` (offline, or just fetched)"
    )
    start_p = gcmd.add_parser(
        "start", help="fetch, then a new worktree on a new branch from origin/<main>"
    )
    start_p.add_argument("topic", help="names the worktree (<repo>-<topic>) and the branch")
    start_p.add_argument("--type", default="feature", help="branch prefix (default: feature)")
    ci_p = gcmd.add_parser(
        "ci",
        help="each workflow's latest run on main (or --branch, --pr), or one run by id; "
        "failed jobs with the log lines that say why; --wait until none is running",
    )
    ci_p.add_argument("run", nargs="?", type=int, help="one run by id")
    ci_p.add_argument("--pr", type=int, help="the PR's branch")
    ci_p.add_argument("--branch", help="branch (default: main)")
    ci_p.add_argument("--workflow", help="one workflow, by name or file")
    ci_p.add_argument("--wait", action="store_true", help="wait for queued and running runs")
    ci_p.add_argument("--minutes", type=int, default=30, help="longest wait (default 30)")
    ship_p = gcmd.add_parser("ship", help="check, commit, push, open or find the PR")
    msg = ship_p.add_mutually_exclusive_group()
    msg.add_argument("-m", "--message", help="commit message")
    msg.add_argument("-F", "--file", help="commit message from a file")
    ship_p.add_argument("--title", help="PR title (default: the commit subject)")
    ship_p.add_argument("--body-file", help="PR body (default: commit body + test plan)")
    ship_p.add_argument("--check", help="check command (default: `just check`)")
    land_p = gcmd.add_parser("land", help="wait for CI, squash-merge, update main, clean up")
    land_p.add_argument("pr", type=int)
    land_p.add_argument("--no-wait", action="store_true", help="merge without waiting on CI")
    tidy_p = gcmd.add_parser("tidy", help="merged or abandoned branches and worktrees")
    tidy_p.add_argument("--apply", action="store_true", help="delete (default: list only)")
    tidy_p.add_argument("--stale-days", type=int, default=30)
    labels_p = gcmd.add_parser("labels", help="sync the label set from .github/labels.toml")
    labels_p.add_argument("--apply", action="store_true", help="write (default: list only)")
    labels_p.add_argument("--prune", action="store_true", help="also delete labels not in it")
    label_p = gcmd.add_parser("label", help="add type/area labels to PRs (default: all open)")
    label_p.add_argument("prs", nargs="*", type=int)
    guts_p = sub.add_parser("guts-man", help="DLN-101 Guts Man: rebuild the lab's dbt models")
    gmcmd = guts_p.add_subparsers(dest="cmd", required=True)
    rb = gmcmd.add_parser("rebuild", help="write committed models again; Claude takes the fails")
    rb.add_argument("--tasks", type=int, default=10, help="tasks this run (default 10)")
    rb.add_argument(
        "--escalations", type=int, default=5, help="of those, how many may go to Claude"
    )
    rb.add_argument("--only", nargs="*", default=(), help="these models, recorded or not")
    rb.add_argument("--list", action="store_true", help="list the tasks and stop")
    rb.add_argument("--oracle", action="store_true",
                    help="answer with each committed SQL: proves the tasks; records nothing")  # fmt: skip
    rb.add_argument("--force", default="", help="reason to start on a busy machine")
    gmcmd.add_parser("scorecard", help="what he wrote alone and what each Claude rung settled")
    roll_p = sub.add_parser(
        "roll", help="DLN-102 Roll: inbox cleanup by approved rules; Dependabot chores"
    )
    rocmd = roll_p.add_subparsers(dest="cmd", required=True)
    rocmd.add_parser("report", help="count the inbox, send proposed rules to Telegram")
    ap = rocmd.add_parser("apply", help="label and archive a rule's matches (PJ approved it)")
    ap.add_argument("rule")
    ap.add_argument("--label-archived", action="store_true", help="also label its archived mail")
    rocmd.add_parser("undo", help="put a rule's last archive back").add_argument("rule")
    keep_p = rocmd.add_parser(
        "keep", help="shadow-label a random sample of a label's mail (applies nothing)"
    )
    keep_p.add_argument("--label", required=True, help="e.g. Roll/Updates")
    keep_p.add_argument("--sample", type=int, default=300)
    keep_p.add_argument("--force", default="", metavar="REASON", help="start on a busy machine")
    rocmd.add_parser(
        "keep-fixtures", help="teacher/local disagreements -> synthetic fixture candidates"
    ).add_argument("--limit", type=int, default=20)
    rocmd.add_parser(
        "untrash", help="take a label's mail out of Trash, back to the archive"
    ).add_argument("--label", required=True, help="e.g. Roll/Promotions")
    chores_p = rocmd.add_parser(
        "chores", help="Dependabot PRs: Roll answers, Claude decides (dry run by default)"
    )
    chores_p.add_argument("-C", dest="repo", default=".", help="repo (default: here)")
    chores_p.add_argument("--apply", action="store_true", help="merge what Claude approves")
    chores_p.add_argument(
        "--admin", action="store_true", help="merge past a required review (repo admin)"
    )
    chores_p.add_argument("--no-roll", action="store_true", help="skip Roll's local answer")
    chores_p.add_argument(
        "--all", action="store_true", help="every repo in ROLL_CHORES_REPOS (its :admin flags)"
    )
    chores_p.add_argument("--text", action="store_true", help="with --all: text PJ the summary")
    rocmd.add_parser("scorecard", help="Roll's chore answers against Claude's, by tier")
    fixtures_p = rocmd.add_parser(
        "chores-fixtures", help="Claude-reviewed Dependabot PRs -> dependabot-merge fixtures"
    )
    fixtures_p.add_argument(
        "--rebuild", action="store_true", help="write every fixture again from the record"
    )
    relabel_p = rocmd.add_parser(
        "chores-relabel", help="label dependabot-merge fixtures again at the current REVIEW"
    )
    relabel_p.add_argument("ids", nargs="*", help="fixture ids, e.g. data_engineering_247")
    relabel_p.add_argument("--challenges", action="store_true", help="every patch challenge")
    relabel_p.add_argument("--ladder", metavar="MODELS", help="rungs to ask, e.g. opus")
    challenge_p = rocmd.add_parser(
        "chores-challenge", help="patch challenge fixtures: make them, or have Roll answer them"
    )
    challenge_p.add_argument(
        "--make", type=int, default=20, metavar="N", help="label candidates until the stage has N"
    )
    challenge_p.add_argument("--mutations", metavar="NAMES", help="only these sentences")
    challenge_p.add_argument("--answer", action="store_true", help="Roll answers the challenges")
    challenge_p.add_argument("--force", default="", metavar="REASON", help="skip the preflight")
    rocmd.add_parser("earning", help="where Roll stands on earning the patch tier")
    google_p = sub.add_parser("google", help="robots' Google sign-ins (Gmail, Calendar)")
    gocmd = google_p.add_subparsers(dest="cmd", required=True)
    for name, text in (
        ("auth", "sign a robot in with its scopes"),
        ("check", "prove a token works"),
    ):
        gp = gocmd.add_parser(name, help=text)
        gp.add_argument("who", choices=["rush", "roll", "training", "brief", "dash"])
        gp.add_argument(
            "--account",
            required=name == "check",
            help="mailbox: for auth a hint (the token is stored under whoever signs in)",
        )
    board_p = sub.add_parser("board", help="Agent Net for Auto, through Rush's client")
    bcmd = board_p.add_subparsers(dest="cmd", required=True)
    bread = bcmd.add_parser("read", help="inbox and tasks naming PJ or Rush; an id: in full")
    bread.add_argument("ref", nargs="?", help="a task or message id")
    bread.add_argument("--live", action="store_true", help="fetch now instead of Rush's cache")
    bread.add_argument("--limit", type=int, default=20)
    bweek = bcmd.add_parser("weekly", help="the week on the board as one page, Fridays 15:00")
    bweek.add_argument("--out", required=True, help="the Markdown page to write")
    bweek.add_argument("--force", action="store_true", help="write now, whatever the day")
    bweek.add_argument("--cached", action="store_true", help="Rush's cache, no fetch")
    bpost = bcmd.add_parser("post", help="post as Auto via pj_agent, under Rush's guards")
    where = bpost.add_mutually_exclusive_group(required=True)
    where.add_argument("--task", help="comment on this board task")
    where.add_argument("--to", help="direct message to this actor")
    bpost.add_argument("--reply-to", help="message id the direct message answers")
    bpost.add_argument("--summary", help="subject of a direct message")
    bpost.add_argument("-F", "--file", default="-", help="the text (default: stdin)")
    bpost.add_argument("--dry-run", action="store_true", help="show what the guards decide")
    rush_p = sub.add_parser("rush", help="DLN-100 Rush, the heartbeat")
    rcmd = rush_p.add_subparsers(dest="cmd", required=True)
    rcmd.add_parser("tick").add_argument(
        "--backfill", action="store_true", help="on first run, draft for the backlog"
    )
    rcmd.add_parser("queue")
    for name in ("show", "approve", "escalate"):
        rcmd.add_parser(name).add_argument("id")
    flag_p = rcmd.add_parser("flag", help="an auto-sent draft that should not have gone out")
    flag_p.add_argument("id")
    flag_p.add_argument("--reason")
    auto_p = rcmd.add_parser("autosend", help="show auto-send; turn a kind on or off")
    auto_p.add_argument("action", nargs="?", choices=["on", "off"])
    auto_p.add_argument("kind", nargs="?", choices=["reply", "comment"])
    triage_p = rcmd.add_parser(
        "triage", help="dry run: what Auto would do with the queued escalations"
    )
    triage_p.add_argument("ids", nargs="*")
    triage_p.add_argument(
        "--apply", action="store_true", help="act on the dry run: close notes, queue answers"
    )
    mute_p = rcmd.add_parser(
        "mute", help="stop drafting on a board task (a log thread); no task: list"
    )
    mute_p.add_argument("task", nargs="?")
    mute_p.add_argument("--off", action="store_true", help="resume drafting on it")
    rcmd.add_parser(
        "mail-fixtures", help="teacher/local disagreements -> synthetic fixture candidates"
    ).add_argument("--limit", type=int, default=20)
    rcmd.add_parser("telegram-link", help="chat ids that messaged the bot (RUSH_TELEGRAM_CHAT)")
    remote_p = rcmd.add_parser("remote", help="phone page for the queue and board (tailnet only)")
    remote_p.add_argument("--port", type=int, default=8787)
    remote_p.add_argument(
        "--allow", action="append", help="Tailscale login allowed in (default: this machine's)"
    )
    reject_p = rcmd.add_parser("reject")
    reject_p.add_argument("id")
    reject_p.add_argument("--reason", help="why, for the queue analytics")
    radar_cli.register(sub)
    return p


def main(argv=None):
    args = parser().parse_args(argv)

    if args.robot == "radar":
        raise SystemExit(radar_cli.run(args))
    if args.robot == "guts-man":
        return cmd_guts_man(args)
    if args.robot in ("roster", "skills", "git", "google", "roll", "mcp", "deploy", "board",
                      "heavy", "services", "python", "dependabot", "brief", "dash", "feed"):  # fmt: skip
        globals()[f"cmd_{args.robot}"](args)
        return
    if args.robot in ("evals", "queue", "claude", "calibration", "training"):
        globals()[f"{args.robot}_{args.cmd.replace('-', '_')}"](args)
        return
    from light_labs.agents import rush

    globals()[f"rush_{args.cmd.replace('-', '_')}"](args, Store(rush.HOME), rush)


if __name__ == "__main__":
    main()
