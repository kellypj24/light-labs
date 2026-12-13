"""One heavy job at a time on PJ's laptop, and kill switches before it overheats.

A heavy job (a fight, `lab roll keep`, `just check`) holds LOCK. Only `just check` starts
in PJ's work hours (core/workhours.py) without --force. Before taking it,
`too_busy` refuses a busy machine: high load, memory pressure, a serious thermal state, a
container VM using over VM_BUSY_CPU, a Dagster run. An idle VM (Docker Desktop with nothing
running) doesn't block: load and memory pressure already count what a VM uses. While it runs, `Guard.check` between units of work pauses
while the machine is hot (serious thermal state, CPU throttled, battery over 40°C, warn
memory pressure) and stops the job after MAX_WAIT; a watchdog thread stops it on critical
thermal state or memory pressure, or swap growth. A stop unloads the local models.
Dagster's sensors skip while the lock is held. Each finished job appends a line to
HISTORY, next to the lock; `light_labs.core.monitor` reads both for `/lab`.

`lab heavy run <job> -- <cmd>` wraps a command; Python jobs use `with job(...) as guard`.
Off in CI (`CI` set): GitHub's runners have none of these readings.
"""

import json
import os
import re
import signal
import subprocess
import threading
import time
import urllib.request
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from light_labs import config
from light_labs.core import workhours

# Machine-wide, not per checkout: worktrees each have their own var/.
LOCK = Path(os.environ.get("LAB_HEAVY_LOCK", Path.home() / ".cache" / "light-labs" / "heavy.lock"))
HISTORY_NAME = "history.jsonl"
# launchd jobs that found the lock held and stood down; the heavy job starts each once
# when it ends (`defer`, `catch_up`).
DEFERRED_NAME = "deferred.json"

BATTERY_MAX_C = 40.0
SWAP_GROWTH_MB = 2048
MAX_WAIT = 600
WATCH_EVERY = 15
PAUSE_STEP = 30

# NSProcessInfo.thermalState: the battery stopped reporting Temperature in late 2026
THERMAL = {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}
THERMAL_JS = 'ObjC.import("Foundation"); $.NSProcessInfo.processInfo.thermalState'
# kern.memorystatus_vm_pressure_level
PRESSURE = {1: "normal", 2: "warn", 4: "critical"}
# What in `ps` makes the machine busy, and what to call it where command lines can't go:
# (kind, executable, argv). The executable is a substring of argv[0] (a VM) or a prefix of
# its basename; argv, when given, must appear as consecutive argument basenames. Matching
# the program, not the whole line, keeps a shell whose -c script mentions "dbt build" out.
VM_KIND = "container VM"
BUSY_KINDS = (
    (VM_KIND, "com.apple.Virtualization.VirtualMachine", ()),
    (VM_KIND, "qemu-system", ()),
    ("Dagster run", ("python", "dagster"), ("dagster", "api", "execute_run")),
    ("dbt build", ("python", "dbt"), ("dbt", "build")),
)
# A container VM blocks only above this %CPU (100 = one core); an idle one sits under 5.
VM_BUSY_CPU = 50.0
# Jobs that may start in PJ's work hours (core/workhours.py) without --force.
WORK_HOURS_OK = ("check",)


class Busy(RuntimeError):
    """The machine is not fit to start a heavy job."""


class Closed(Busy):
    """Work hours: waiting would mean waiting for the evening."""


class Overheated(RuntimeError):
    """A running heavy job was stopped by a kill switch."""


def _run(*cmd):
    try:
        return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def reading():
    """The machine now. A key is None where macOS has no reading (or this isn't macOS)."""
    r = {"thermal": None, "battery_c": None, "speed_limit": None, "load_1": None,
         "cores": os.cpu_count(), "pressure": None, "swap_mb": None}  # fmt: skip
    state = _run("osascript", "-l", "JavaScript", "-e", THERMAL_JS).strip()
    if state.isdigit():
        r["thermal"] = THERMAL.get(int(state), "critical")
    if m := re.search(r'"Temperature" = (\d+)', _run("ioreg", "-rn", "AppleSmartBattery")):
        r["battery_c"] = int(m.group(1)) / 100
    if therm := _run("pmset", "-g", "therm"):
        m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", therm)
        r["speed_limit"] = int(m.group(1)) if m else 100
    if m := re.search(r"\{\s*([\d.]+)", _run("sysctl", "-n", "vm.loadavg")):
        r["load_1"] = float(m.group(1))
    level = _run("sysctl", "-n", "kern.memorystatus_vm_pressure_level").strip()
    if level.isdigit():
        r["pressure"] = PRESSURE.get(int(level), "critical")
    if m := re.search(r"used = ([\d.]+)M", _run("sysctl", "-n", "vm.swapusage")):
        r["swap_mb"] = float(m.group(1))
    return r


def cpu(line):
    """%CPU from a `pid %cpu command` line; None when the line has no such field."""
    parts = line.split(None, 2)
    try:
        return float(parts[1])
    except (IndexError, ValueError):
        return None


def _argv(line):
    """The command's arguments from a `pid [%cpu] command` line."""
    parts = line.split()
    if parts[:1] and parts[0].isdigit():
        parts = parts[1:]
    if parts[:1] and cpu(f"0 {parts[0]}") is not None:
        parts = parts[1:]
    return parts


def busy_kind(line):
    """The BUSY_KINDS kind this `ps` line is, or None."""
    argv = _argv(line)
    if not argv:
        return None
    names = [Path(a).name for a in argv]
    for kind, exe, seq in BUSY_KINDS:
        if isinstance(exe, str):
            hit = exe in argv[0]
        else:
            hit = names[0].startswith(exe)
        n = len(seq)
        if hit and (not n or any(tuple(names[i : i + n]) == seq for i in range(len(names)))):
            return kind
    return None


def processes(ps=None):
    """`ps` lines matching BUSY_KINDS, split into (blocking, idle VMs). A VM without a %CPU
    reading counts as blocking."""
    ps = _run("ps", "-Ao", "pid,%cpu,command") if ps is None else ps
    busy, idle = [], []
    for line in ps.splitlines():
        if not (kind := busy_kind(line)):
            continue
        pct = cpu(line)
        quiet = kind == VM_KIND and pct is not None and pct < VM_BUSY_CPU
        (idle if quiet else busy).append(line.strip()[:120])
    return busy, idle


def busy_processes(ps=None):
    """The `ps` lines that block a heavy job: busy container VMs, Dagster runs, dbt builds."""
    return processes(ps)[0]


def too_busy(r, procs):
    """Why a heavy job shouldn't start now, or ""."""
    if r["load_1"] is not None and r["cores"] and r["load_1"] > r["cores"]:
        return f"load {r['load_1']:.1f} > {r['cores']} cores"
    if r["pressure"] not in (None, "normal"):
        return f"memory pressure {r['pressure']}"
    if r.get("thermal") in ("serious", "critical"):
        return f"thermal state {r['thermal']}"
    if procs:
        return f"busy: {procs[0]}"
    return ""


def hot(r):
    """Why the job should pause before its next unit, or ""."""
    if r.get("thermal") == "serious":
        return "thermal state serious"
    if r["speed_limit"] is not None and r["speed_limit"] < 100:
        return f"CPU throttled to {r['speed_limit']}%"
    if r["battery_c"] is not None and r["battery_c"] > BATTERY_MAX_C:
        return f"battery {r['battery_c']:.1f}°C > {BATTERY_MAX_C:.0f}°C"
    if r["pressure"] == "warn":
        return "memory pressure warn"
    return ""


def critical(r, swap_start):
    """Why the job must stop now, or ""."""
    if r.get("thermal") == "critical":
        return "thermal state critical"
    if r["pressure"] == "critical":
        return "memory pressure critical"
    if None not in (r["swap_mb"], swap_start) and r["swap_mb"] - swap_start > SWAP_GROWTH_MB:
        return f"swap grew {r['swap_mb'] - swap_start:.0f} MB"
    return ""


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def holder(lock=None):
    """The lock's record if a live process holds it, else None (a dead holder's lock is
    stale and removed)."""
    lock = lock or LOCK
    try:
        rec = json.loads(lock.read_text())
    except (FileNotFoundError, ValueError):
        return None
    if _alive(rec.get("pid", 0)):
        return rec
    lock.unlink(missing_ok=True)
    return None


def acquire(name, lock=None, **extra):
    """Take the lock for `name`. `extra` goes into the record (var, swap_start, detail)."""
    lock = lock or LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    rec = {"job": name, "pid": os.getpid(), "started_at": datetime.now(UTC).isoformat(), **extra}
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            if held := holder(lock):
                raise Busy(f"{held['job']} (pid {held['pid']}) holds {lock}") from None
            continue
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f)
        return rec
    raise Busy(f"could not take {lock}")


def note(lock=None, **detail):
    """Merge `detail` into the lock record this process holds (e.g. the real total)."""
    lock = lock or LOCK
    rec = holder(lock)
    if rec and rec["pid"] == os.getpid():
        rec["detail"] = {**(rec.get("detail") or {}), **detail}
        tmp = lock.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec))
        tmp.replace(lock)


def release(lock=None):
    lock = lock or LOCK
    rec = holder(lock)
    if rec and rec["pid"] == os.getpid():
        lock.unlink(missing_ok=True)


# --- scheduled jobs that stand down for a heavy job


def _deferred(lock=None):
    path = (lock or LOCK).with_name(DEFERRED_NAME)
    try:
        return path, json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return path, {}


def _write_deferred(path, labels):
    if not labels:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(labels))
    tmp.replace(path)


def defer(label, lock=None):
    """Called by a scheduled job (launchd `label`) at its start. The lock's record when a
    heavy job holds it: the caller stands down, and that job starts it once when it ends
    (`catch_up`), however many of its runs were missed. None when the lock is free: the
    caller runs now, and any note of an earlier stand-down is cleared (the heavy job that
    should have started it died before it could)."""
    path, labels = _deferred(lock)
    held = holder(lock)
    if held:
        labels.setdefault(label, datetime.now(UTC).isoformat())
        _write_deferred(path, labels)
        held = holder(lock)  # it may have ended between the look and the note
    if not held and label in labels:
        labels.pop(label)
        _write_deferred(path, labels)
    return held


def waiting(lock=None):
    """Labels of the jobs standing down for the current heavy job."""
    return sorted(_deferred(lock)[1])


def _kickstart(label):
    subprocess.run(
        ["launchctl", "kickstart", f"gui/{os.getuid()}/{label}"],
        capture_output=True, timeout=30, check=False,
    )  # fmt: skip


def catch_up(lock=None, start=_kickstart):
    """Start each job that stood down for the heavy job that just ended, once; returns
    their labels. Never raises: a job that could not be started runs at its next
    scheduled time anyway."""
    started = []
    try:
        path, labels = _deferred(lock)
        _write_deferred(path, {})
        for label in labels:
            start(label)
            started.append(label)
            print(f"heavy: started {label}, which waited for this job", flush=True)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"heavy: could not start a waiting job: {e}", flush=True)
    return started


def history_path(lock=None):
    return (lock or LOCK).with_name(HISTORY_NAME)


def record_end(rec, outcome, paused_s, lock=None):
    """Append the finished job to HISTORY. Never raises: losing a history line must not
    hide the job's own outcome."""
    end = {
        **rec,
        "ended_at": datetime.now(UTC).isoformat(),
        "outcome": outcome,
        "paused_s": paused_s,
    }
    try:
        with history_path(lock).open("a") as f:
            f.write(json.dumps(end) + "\n")
    except OSError as e:
        print(f"heavy: history not written: {e}", flush=True)


def unload_models():
    """`ollama stop` every loaded model; returns their names."""
    names = [ln.split()[0] for ln in _run("ollama", "ps").splitlines()[1:] if ln.strip()]
    for n in names:
        _run("ollama", "stop", n)
    return names


def loaded_models():
    """Ollama's loaded models: name, size in GB and when it unloads, from `/api/ps`. A
    loaded model is wired memory, so it is often the cause of memory pressure. [] if Ollama
    is down."""
    try:
        with urllib.request.urlopen(f"{config.OLLAMA}/api/ps", timeout=2) as resp:
            models = json.load(resp).get("models") or []
    except (OSError, ValueError):
        return []
    return [
        {
            "name": m.get("name", "?"),
            "size_gb": round((m.get("size") or 0) / 1e9, 1),
            "expires_at": m.get("expires_at"),
        }
        for m in models
    ]


class Guard:
    """The running job's view of the watchdog."""

    def __init__(self, read=reading, sleep=time.sleep, max_wait=MAX_WAIT, step=PAUSE_STEP):
        self.read, self.sleep, self.max_wait, self.step = read, sleep, max_wait, step
        self.stop_reason = ""
        self.paused_s = 0.0
        self.outcome = ""  # set by the job to override "done" in HISTORY

    def check(self):
        """Call between units of work: pauses while hot, raises Overheated to stop."""
        waited = 0.0
        while True:
            if self.stop_reason:
                raise Overheated(self.stop_reason)
            why = hot(self.read())
            if not why:
                return
            if waited >= self.max_wait:
                self.stop_reason = f"{why} for {waited / 60:.0f} min"
                raise Overheated(self.stop_reason)
            print(f"  cooling: {why}; waiting {self.step}s", flush=True)
            self.sleep(self.step)
            waited += self.step
            self.paused_s += self.step


def _watch(guard, done, on_stop, swap_start, every):
    while not done.wait(every):
        if why := critical(guard.read(), swap_start):
            guard.stop_reason = why
            on_stop(why)
            return


@contextmanager
def job(name, force="", on_stop=None, read=reading, lock=None, every=WATCH_EVERY, detail=None):
    """Hold the heavy-job lock for `name` with a watchdog. `force` (a reason) skips the
    preflight, never the lock. `on_stop(reason)` runs from the watchdog thread when a
    critical reading stops the job; the job sees it on its next `guard.check()`. `detail`
    (e.g. the label and sample size) goes into the lock record for the monitor."""
    guard = Guard(read=read)
    if os.environ.get("CI"):
        yield guard
        return
    r = read()
    why, closed = too_busy(r, busy_processes()), False
    if not why and name not in WORK_HOURS_OK and workhours.working():
        why, closed = "work hours (LAB_WORK_HOURS)", True
    if why:
        if not force:
            raise (Closed if closed else Busy)(f"{why}; wait, or pass --force <reason>")
        print(f"heavy: starting {name} anyway ({why}): {force}", flush=True)
    rec = acquire(name, lock, var=str(config.VAR), swap_start=r["swap_mb"], detail=detail or {})
    outcome = "failed"
    done = threading.Event()
    watcher = threading.Thread(
        target=_watch, args=(guard, done, on_stop or (lambda why: None), r["swap_mb"], every),
        daemon=True,
    )  # fmt: skip
    watcher.start()
    try:
        yield guard
        outcome = guard.outcome or "done"
    except Overheated:
        outcome = f"stopped: {guard.stop_reason}"
        unload_models()
        raise
    except KeyboardInterrupt:
        outcome = "interrupted"
        raise
    finally:
        done.set()
        record_end(rec, outcome, guard.paused_s, lock)
        release(lock)
        catch_up(lock)


WAIT_EVERY = 15  # seconds between tries while a job waits its turn


def run(name, cmd, force="", wait=0, sleep=time.sleep, **job_kw):
    """Run `cmd` as heavy job `name`; a critical reading interrupts its process group,
    then terminates it 60 s later. Returns its exit code. With `wait` (seconds), a job
    that finds the lock held or the machine busy tries again every WAIT_EVERY until it
    can start; Busy when the wait runs out. Work hours are never waited out."""
    deadline, told = time.monotonic() + wait, None
    while True:
        try:
            return _run_once(name, cmd, force, **job_kw)
        except Closed:
            raise
        except Busy as e:
            if time.monotonic() >= deadline:
                raise Busy(f"{e} (waited {wait // 60:.0f} min)" if wait else str(e)) from None
            if str(e) != told:
                told = str(e)
                print(f"heavy: {name} is waiting: {told.split(';')[0]}", flush=True)
            sleep(WAIT_EVERY)


def blocked(read=reading, lock=None, ps=None):
    """Why a heavy job could not start now, or "": the lock's holder, else what
    `too_busy` and `hot` say of the machine. What `lab heavy status` ends on."""
    held = holder(lock)
    if held:
        return f"{held['job']} holds the lock (pid {held['pid']})"
    r = read()
    return too_busy(r, busy_processes(ps)) or hot(r)


def wait_free(timeout, read=reading, lock=None, ps=None, every=WAIT_EVERY, sleep=time.sleep,
              out=print):  # fmt: skip
    """Hold until a heavy job could start: lock free and machine fit on two readings
    `every` seconds apart (a job that just ended leaves load and swap behind it). Says
    each new reason once. "" when free, else what still blocks at `timeout` seconds.
    Takes no lock: the job that follows still asks for it."""
    deadline, told, clear = time.monotonic() + timeout, None, 0
    while True:
        why = blocked(read, lock, ps)
        clear = 0 if why else clear + 1
        if clear == 2:
            return ""
        if why and time.monotonic() >= deadline:
            return why
        if why and why != told:
            told = why
            out(f"waiting: {why}")
        sleep(every)


def _run_once(name, cmd, force, **job_kw):
    proc = None

    def stop(why):
        print(f"\nheavy: stopping {name}: {why}", flush=True)
        if proc and proc.poll() is None:
            os.killpg(proc.pid, signal.SIGINT)
            try:
                proc.wait(60)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)

    detail = {"cmd": " ".join(cmd)[:200]}
    with job(name, force=force, on_stop=stop, detail=detail, **job_kw) as guard:
        proc = subprocess.Popen(cmd, start_new_session=True)
        try:
            code = proc.wait()
        except KeyboardInterrupt:
            os.killpg(proc.pid, signal.SIGINT)
            code = proc.wait()
            guard.outcome = "interrupted"
        if code and not guard.outcome:
            guard.outcome = f"exit {code}"
        if guard.stop_reason:
            guard.outcome = f"stopped: {guard.stop_reason}"
            unload_models()
            _cancel_fight(name, guard.stop_reason)
            print(f"heavy: {name} stopped ({guard.stop_reason}); models unloaded", flush=True)
    return code


def _cancel_fight(name, reason):
    """Give the fight this run stopped its reason (the runner wrote "interrupted")."""
    if name != "fight":
        return
    records = sorted((config.VAR / "evals").glob("*.run.json"), key=lambda p: p.stat().st_mtime)
    if not records:
        return
    rec = json.loads(records[-1].read_text())
    if rec.get("status") in ("running", "cancelled"):
        rec.update(status="cancelled", reason=f"kill switch: {reason}")
        rec.setdefault("ended_at", datetime.now(UTC).isoformat())
        records[-1].write_text(json.dumps(rec, indent=2) + "\n")
