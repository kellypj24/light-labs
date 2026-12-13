"""`lab services status`: every LaunchAgent of PJ's in one call.

For each job: loaded or paused, running or between runs, pid, last exit code, the ports
its process tree listens on with what each answers over HTTP, and the tailnet URL that
`tailscale serve` maps to it. Ollama's line adds the loaded models. It stands in for the
`launchctl print` / `ps` / `lsof` / `curl localhost` chains typed out by hand, and
`--wait <name>` for the sleep loop after a restart.

Reads only: it starts, stops and restarts nothing (`just pause`/`resume`, `lab deploy`).
"""

import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

AGENTS = Path.home() / "Library" / "LaunchAgents"
OURS = re.compile(r"^(com\.pjkelly\..+|ai\.hermes\.gateway)$")
PREFIXES = ("com.pjkelly.light-labs.", "com.pjkelly.")
HTTP_TIMEOUT = 3
WAIT_EVERY = 2


def _run(*cmd):
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout


def short(label):
    return next((label[len(p) :] for p in PREFIXES if label.startswith(p)), label)


def labels(agents=AGENTS):
    return sorted(p.stem for p in agents.glob("*.plist") if OURS.match(p.stem))


def job(label, run=_run):
    """A launchd job from `launchctl print`: loaded, running, pid, runs, last exit code."""
    text = run("launchctl", "print", f"gui/{os.getuid()}/{label}")
    # The job's own keys sit one tab deep; its endpoints repeat `state` further in.
    top = dict(re.findall(r"(?m)^\t([a-z ]+) = (.+)$", text))
    return {
        "label": label,
        "loaded": bool(top),
        "running": top.get("state") == "running",
        "pid": int(top["pid"]) if top.get("pid", "").isdigit() else None,
        "runs": top.get("runs"),
        "last_exit": top.get("last exit code"),
    }


def listening(run=_run):
    """{pid: [port, ...]} for every TCP listener, from `lsof -F`."""
    ports, pid = {}, None
    for line in run("lsof", "-iTCP", "-sTCP:LISTEN", "-P", "-n", "-Fpn").splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid and line.rsplit(":", 1)[-1].isdigit():
            port = int(line.rsplit(":", 1)[-1])
            if port not in ports.setdefault(pid, []):
                ports[pid].append(port)
    return ports


def parents(run=_run):
    pairs = (line.split() for line in run("ps", "-axo", "pid=,ppid=").splitlines())
    return {int(p[0]): int(p[1]) for p in pairs if len(p) == 2}


def ports_of(pid, ports, parent):
    """Ports held by `pid` or a process under it (`uv run` and its Python child)."""
    found = []
    for holder, held in ports.items():
        at, seen = holder, set()
        while at and at != pid and at not in seen:
            seen.add(at)
            at = parent.get(at)
        if at == pid:
            found += held
    return sorted(found)


def tailnet(run=_run):
    """{local port: tailnet URL} from `tailscale serve status`."""
    urls, url = {}, None
    for line in run("tailscale", "serve", "status").splitlines():
        if m := re.match(r"(https?://\S+\.ts\.net\S*)", line):
            url = m.group(1)
        elif (m := re.search(r"proxy https?://(?:127\.0\.0\.1|localhost):(\d+)", line)) and url:
            urls.setdefault(int(m.group(1)), url)
    return urls


def http(url, timeout=HTTP_TIMEOUT):
    """The status code `url` answers with, or None when nothing answers."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except (OSError, ValueError):
        return None


def snapshot(run=_run, probe=http, agents=AGENTS):
    jobs = [job(label, run) for label in labels(agents)]
    if any(j["running"] for j in jobs):
        ports, parent, urls = listening(run), parents(run), tailnet(run)
    for j in jobs:
        j["ports"] = []
        for port in ports_of(j["pid"], ports, parent) if j["running"] and j["pid"] else []:
            url = urls.get(port)
            j["ports"].append({
                "port": port, "code": probe(f"http://127.0.0.1:{port}/"),
                "url": url, "url_code": probe(url) if url else None,
            })  # fmt: skip
    return jobs


def up(j):
    """Running, and every port it holds answers below 500."""
    return j["running"] and all(p["code"] is not None and p["code"] < 500 for p in j["ports"])


def line(j, models=(), width=18):
    name = f"{short(j['label']):{width}}"
    if not j["loaded"]:
        return f"{name} paused (not loaded)"
    parts = [f"{name} running  pid {j['pid']}" if j["running"] else f"{name} not running"]
    if j["last_exit"] is not None:
        parts.append(f"last exit {j['last_exit']}")
    if j["runs"]:
        parts.append(f"runs {j['runs']}")
    for p in j["ports"]:
        parts.append(f":{p['port']} {p['code'] or 'no answer'}")
        if p["url"]:
            parts.append(f"{p['url']} {p['url_code'] or 'no answer'}")
    if short(j["label"]) == "ollama" and j["running"]:
        loaded = ", ".join(f"{m['name']} {m['size_gb']} GB" for m in models) or "none"
        parts.append(f"loaded: {loaded}")
    return "  ".join(parts)


def status(wait=None, timeout=120, out=sys.stdout, sleep=time.sleep, take=snapshot, models=None):
    """Print every job's line. With `wait` (a short name or label), first hold until that
    job is up or `timeout` seconds pass. False when it never came up."""
    if models is None:
        from light_labs.core import heavy

        models = heavy.loaded_models
    deadline = time.monotonic() + timeout
    while True:
        jobs = take()
        wanted = [j for j in jobs if wait in (j["label"], short(j["label"]))]
        if not wait or (wanted and up(wanted[0])) or time.monotonic() >= deadline:
            break
        sleep(WAIT_EVERY)
    width = max((len(short(j["label"])) for j in jobs), default=0)
    for j in sorted(jobs, key=lambda j: short(j["label"])):
        loaded = models() if short(j["label"]) == "ollama" and j["running"] else ()
        out.write(line(j, loaded, width) + "\n")
    if not wait:
        return True
    if not wanted:
        out.write(f"no job named {wait}: {', '.join(short(j['label']) for j in jobs)}\n")
        return False
    if not up(wanted[0]):
        out.write(f"{wait} is not up after {timeout:.0f} s\n")
        return False
    return True
