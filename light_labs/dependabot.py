"""Dependabot config audit: every manifest is covered, and every entry groups its PRs.

GitHub has no account-wide default for `.github/dependabot.yml`; each repo carries its
own. `lab dependabot status --all` reads every checkout in `~` so a repo without the
config, or with ungrouped entries, shows up.

Errors (exit 1):
  - manifests but no `.github/dependabot.yml`
  - a `uv.lock`, a `package.json` or `.github/workflows/` that no entry of its ecosystem
    covers
  - an entry with no `groups`: it opens one PR per dependency per directory

Grouping shapes (docs/ci-cd.md, Dependabot): one directory takes a minor-and-patch group;
several directories of one ecosystem share an entry with `group-by: dependency-name`.
"""

from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

import yaml

from light_labs.pins import tracked

CONFIG = ".github/dependabot.yml"
# Manifest file name -> the package-ecosystem that updates it.
MANIFESTS = {"uv.lock": "uv", "package.json": "npm"}


def manifests(names):
    """{(ecosystem, directory)} for the tracked files; the repo root is ''."""
    found = set()
    for name in names:
        path = PurePosixPath(name)
        if path.name in MANIFESTS:
            found.add((MANIFESTS[path.name], str(path.parent).removeprefix(".")))
        elif path.parent == PurePosixPath(".github/workflows") and path.suffix in (".yml", ".yaml"):
            found.add(("github-actions", ""))
    return found


def directories(entry):
    """An entry's directories without the slashes around them; they may be globs."""
    listed = entry.get("directories") or [entry.get("directory", "/")]
    return [d.strip("/") for d in listed]


def audit(root):
    """{"entries": n, "errors": [...]}, or None when the repo has nothing to update."""
    root = Path(root)
    found = manifests(tracked(root))
    if not found:
        return None
    config = root / CONFIG
    if not config.is_file():
        return {"entries": 0, "errors": [f"no {CONFIG} ({len(found)} manifest(s))"]}
    entries = (yaml.safe_load(config.read_text()) or {}).get("updates") or []
    errors = []
    for ecosystem, directory in sorted(found):
        covered = any(
            entry.get("package-ecosystem") == ecosystem
            and any(fnmatch(directory, pattern) for pattern in directories(entry))
            for entry in entries
        )
        if not covered:
            errors.append(f"/{directory}: no `{ecosystem}` entry")
    for entry in entries:
        if not entry.get("groups") and not entry.get("multi-ecosystem-group"):
            where = ", ".join(f"/{d}" for d in directories(entry))
            errors.append(f"{where}: `{entry.get('package-ecosystem')}` entry has no groups")
    return {"entries": len(entries), "errors": errors}


def report(root, result, out):
    out.write(
        f"{Path(root).name}: {result['entries']} entr{'y' if result['entries'] == 1 else 'ies'}\n"
    )
    for line in result["errors"]:
        out.write(f"  error: {line}\n")
