"""What code can read about a Dependabot PR that its text doesn't say: how the repo uses
the package and what CI ran for it.

Roll answers from the PR alone; the Claude rungs that settle minor and major bumps grep
the repo first (chores.WITH_TOOLS). `gather` does the mechanical part of that for her and
returns plain lines for her prompt (chores.roll_state). It reads the checkout through git
at a fixed commit, never the working tree, and returns [] when it can't: a missing line is
"unknown" to her, not "none".
"""

import re
import subprocess
import tomllib
from pathlib import Path

SHOWN = 4  # paths listed per line
JOBS_SHOWN = 8
# Distribution name -> import name, where lower-casing and `-` to `_` doesn't give it.
IMPORTS = {
    "pyyaml": "yaml",
    "pillow": "PIL",
    "python-dateutil": "dateutil",
    "scikit-learn": "sklearn",
    "beautifulsoup4": "bs4",
    "dbt-core": "dbt",
    "protobuf": "google.protobuf",
    "python-dotenv": "dotenv",
}
_UPDATE = re.compile(
    r"^\| \[(?P<pkg>[^\]]+)\]\([^)]*\) \| `(?P<old>[^`]+)` \| `(?P<new>[^`]+)` \|", re.MULTILINE
)
_UPDATES = re.compile(r"^Updates `(?P<pkg>[^`]+)` from (?P<old>\S+) to (?P<new>\S+)", re.MULTILINE)
_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def group(body):
    """[(package, old, new)] from a grouped PR's body (its title names no package)."""
    found = _UPDATE.findall(body or "") or _UPDATES.findall(body or "")
    return list(dict.fromkeys(found))


def module(pkg):
    """The name a Python distribution is imported by, as far as code can guess."""
    name = pkg.split("[")[0].lower()
    if name in IMPORTS:
        return IMPORTS[name]
    if name.startswith("apache-airflow-providers-"):
        return "airflow.providers." + name.removeprefix("apache-airflow-providers-").replace(
            "-", "."
        )
    return name.replace("-", "_")


class Tree:
    """A repo read at one commit through git."""

    def __init__(self, root, ref, run=subprocess.run):
        self.root, self.ref, self._run = Path(root), ref, run

    def _git(self, *args):
        done = self._run(
            ["git", "-C", str(self.root), *args], capture_output=True, text=True, timeout=30
        )
        return done.returncode, done.stdout

    def show(self, path):
        code, out = self._git("show", f"{self.ref}:{path}")
        return out if code == 0 else None

    def grep(self, pattern, *paths, fixed=False):
        """Tracked files under `paths` with a line matching `pattern`, lock files left out."""
        code, out = self._git(
            "grep", "-l", "-I", "-F" if fixed else "-E", "-e", pattern, self.ref, "--", *paths,
            ":(exclude,glob)**/*.lock", ":(exclude,glob)**/*.lock.hcl",
            ":(exclude,glob)**/package-lock.json",
        )  # fmt: skip
        if code != 0:
            return []
        return sorted(line.split(":", 1)[1] for line in out.splitlines() if ":" in line)


def tree(root, head=None, run=subprocess.run):
    """The checkout at the PR's head when it has that commit, else at origin's default
    branch, else at HEAD. None when `root` is not a git checkout."""
    root = Path(root)
    if not root.is_dir():
        return None
    for ref in (head, "origin/HEAD", "origin/main", "origin/master", "HEAD"):
        if not ref:
            continue
        try:
            done = run(
                ["git", "-C", str(root), "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"],
                capture_output=True, text=True, timeout=30,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode == 0:
            return Tree(root, ref, run)
    return None


def _listed(paths):
    more = f" and {len(paths) - SHOWN} more" if len(paths) > SHOWN else ""
    return ", ".join(paths[:SHOWN]) + more


def _declared(project, pkg):
    """Where pyproject.toml names `pkg`: ["dependencies", "dependency-groups.dev", ...]."""
    want = pkg.split("[")[0].lower().replace("_", "-")

    def has(reqs):
        for r in reqs or []:
            m = _NAME.match(r) if isinstance(r, str) else None
            if m and m[1].lower().replace("_", "-") == want:
                return True
        return False

    p = project.get("project") or {}
    out = ["dependencies"] if has(p.get("dependencies")) else []
    for table, groups in (
        ("optional-dependencies", p.get("optional-dependencies") or {}),
        ("dependency-groups", project.get("dependency-groups") or {}),
    ):
        out += [f"{table}.{g}" for g, reqs in groups.items() if has(reqs)]
    if has((project.get("build-system") or {}).get("requires")):
        out.append("build-system.requires")
    return out


def python(t, directory, pkg):
    """Lines about one Python package in the project at `directory`."""
    d = directory.strip("/")
    under = d or "."
    lines = []
    raw = t.show(f"{d}/pyproject.toml" if d else "pyproject.toml")
    if raw is not None:
        try:
            project = tomllib.loads(raw)
        except tomllib.TOMLDecodeError:
            project = None
        if project is not None:
            where = _declared(project, pkg)
            lines.append(
                f"{pkg} is declared in pyproject.toml under {', '.join(where)}."
                if where
                else f"{pkg} is not declared in pyproject.toml: it is in the lock file only, "
                "pulled in by another package."
            )
    mod = re.escape(module(pkg))
    hits = t.grep(rf"^[[:space:]]*(import|from)[[:space:]]+{mod}(\.|[[:space:]]|,|$)", under)
    code = [h for h in hits if h.endswith(".py")]
    tests = [h for h in code if re.search(r"(^|/)(tests?|conftest)[/_.]|(^|/)test_", h)]
    if code:
        lines.append(
            f"{len(code)} Python file(s) import `{module(pkg)}` ({len(tests)} of them tests): "
            f"{_listed(code)}."
        )
    else:
        named = t.grep(pkg.split("[")[0], under, ".github", fixed=True)
        named = [n for n in named if not n.endswith("pyproject.toml")]
        lines.append(
            f"No Python file imports `{module(pkg)}`."
            + (f" Named in: {_listed(named)}." if named else "")
        )
    return lines


def floor(t, directory):
    """The project's Python: its supported floor and the pinned interpreter."""
    d = directory.strip("/")
    at = f"{d}/" if d else ""
    parts = []
    raw = t.show(f"{at}pyproject.toml")
    m = re.search(r'^requires-python\s*=\s*"([^"]+)"', raw or "", re.MULTILINE)
    if m:
        parts.append(f"requires-python {m[1]}")
    pin = t.show(f"{at}.python-version") or t.show(".python-version")
    if pin and pin.strip():
        parts.append(f"runs on Python {pin.strip().splitlines()[0]}")
    return [f"This project: {', '.join(parts)}."] if parts else []


def action(t, pkg, ran):
    """(lines, unrun) about a GitHub Action: the workflows that use it and whether each
    ran on this PR; `unrun` names the ones that did not. A workflow that only runs on a
    schedule, a tag or a comment passes no judgment on the new version."""
    files = [f for f in t.grep(f"{pkg}@", ".github", fixed=True) if "/workflows/" in f]
    if not files:
        return [f"No workflow uses `{pkg}`."], []
    did, did_not = [], []
    for path in files:
        m = re.search(r"^name:\s*['\"]?(.+?)['\"]?\s*$", t.show(path) or "", re.MULTILINE)
        name = m[1] if m else Path(path).name
        (did if name in ran else did_not).append(Path(path).name)
    lines = []
    if did:
        lines.append(f"Workflows that use `{pkg}` and ran on this PR: {_listed(did)}.")
    if did_not:
        lines.append(
            f"Workflows that use `{pkg}` and did NOT run on this PR, so CI never ran the new "
            f"version there: {_listed(did_not)}."
        )
    return lines, did_not


def terraform(t, directory, pkg):
    d = directory.strip("/") or "."
    used = [f for f in t.grep(pkg, d, fixed=True) if f.endswith(".tf")]
    return [f"Terraform provider `{pkg}`, named in {len(used)} .tf file(s) under {d}."]


def ci(f):
    """Which jobs ran and passed, and which were skipped: a skipped test job tested nothing.
    Jobs named for the PR's directory come first, then other test jobs, so the ones that
    say something about this bump survive the cut."""
    jobs = f.get("jobs") or {}
    leaf = (f.get("directory") or "/").strip("/").split("/")[-1].lower()

    def rank(name):
        low = name.lower()
        return (not (leaf and leaf in low), "test" not in low, low)

    lines = []
    for label, key in (("CI jobs that ran and passed", "passed"), ("CI jobs skipped", "skipped")):
        names = sorted(jobs.get(key) or [], key=rank)
        if names:
            more = f" and {len(names) - JOBS_SHOWN} more" if len(names) > JOBS_SHOWN else ""
            lines.append(f"{label}: {', '.join(names[:JOBS_SHOWN])}{more}.")
    return lines


def kind(files):
    """action / terraform / python, from the files a PR changes."""
    if any(x.startswith(".github/") for x in files or []):
        return "action"
    if any(x.endswith(".terraform.lock.hcl") for x in files or []):
        return "terraform"
    return "python"


def findings(root, f, body=None, run=subprocess.run):
    """{lines, unrun} for the PR whose facts are `f`, read from the checkout at `root`.
    `lines` are for Roll's prompt; `unrun` names the workflows that use a bumped Action
    and did not run on the PR, for code to act on (chores.veto). With no checkout to
    read, `lines` has only what the PR says about CI and `unrun` is None: unknown."""
    lines, unrun = ci(f), None
    try:
        t = tree(root, f.get("head"), run) if root else None
        if t is None:
            return {"lines": lines, "unrun": unrun}
        grouped = f.get("group") or group(body or f.get("body"))
        packages = [f["package"]] if f.get("package") else [g[0] for g in grouped]
        what = kind(f.get("files"))
        if what == "action":
            ran, unrun = set((f.get("jobs") or {}).get("workflows") or []), []
            for pkg in packages:
                more, missed = action(t, pkg, ran)
                lines += more
                unrun += [m for m in missed if m not in unrun]
        elif what == "terraform":
            for pkg in packages:
                lines += terraform(t, f.get("directory") or "/", pkg)
        else:
            lines += floor(t, f.get("directory") or "/")
            for pkg in packages:
                lines += python(t, f.get("directory") or "/", pkg)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {"lines": lines, "unrun": unrun}


def gather(root, f, body=None, run=subprocess.run):
    """The evidence lines alone (`findings`)."""
    return findings(root, f, body, run)["lines"]
