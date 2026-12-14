"""Vendor advisories Roll watches while a repo holds that vendor's updates.

A hold lives in the repo it protects (`.github/dependabot.yml`; chores.paused keeps Roll
from merging past it) and is lifted by one prepared PR there. Whether the vendor has said
it is safe is PJ's call, and no parser makes it: an advisory is edited in place, with the
old entries left below the new. So Roll reads the advisory once a week during chores and
texts PJ when it changed, with the start of its newest entry and the PR that lifts the
hold. Unchanged for four weeks, she says that instead. Once the lift PR is merged the
watch is over.

State is var/roll/watch.json. An advisory that can't be fetched is tried on the next run.
"""

import html
import json
import re
import subprocess
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

WATCHES = (
    {
        # HashiCorp's CI breach of 2026-12-05. data-engineering holds Terraform providers
        # and hashicorp/* Actions; its draft PR #474 lifts the hold.
        "id": "HCSEC-2026-64",
        "topic": "https://discuss.hashicorp.com/t/78844",
        "repo": "kellypj24/data-engineering",
        "lift": 474,
    },
)
EVERY = timedelta(days=7)
REMIND = timedelta(days=28)
EXCERPT = 300
_TAG = re.compile(r"<[^>]+>")


def fetch(topic):
    """{version, updated, title, text} of a Discourse topic's first post: the advisory.
    `version` counts its edits."""
    request = urllib.request.Request(f"{topic}.json", headers={"User-Agent": "light-labs"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read())
    post = data["post_stream"]["posts"][0]
    text = " ".join(html.unescape(_TAG.sub(" ", post["cooked"])).split())
    return {
        "version": post["version"],
        "updated": post["updated_at"][:10],
        "title": data["title"],
        "text": text,
    }


def lift_state(repo, number):
    """OPEN, MERGED or CLOSED for the PR that lifts a hold; None when gh can't say."""
    try:
        done = subprocess.run(
            ["gh", "pr", "view", str(number), "-R", repo, "--json", "state", "--jq", ".state"],
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def check(home, now=None, fetch=fetch, lift_state=lift_state, watches=WATCHES):
    """Lines for Roll's chat, one block per advisory with news; [] most weeks."""
    now = now or datetime.now(UTC)
    path = Path(home) / "watch.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    lines = []
    for w in watches:
        s = state.setdefault(w["id"], {})
        if s.get("over"):
            continue
        if s.get("checked") and now - datetime.fromisoformat(s["checked"]) < EVERY:
            continue
        lift = f"{w['repo']}#{w['lift']}"
        landed = lift_state(w["repo"], w["lift"])
        if landed in ("MERGED", "CLOSED"):
            s["over"] = landed
            if landed == "CLOSED":
                lines.append(
                    f"{w['id']}: {lift} was closed unmerged, so nothing lifts the hold now. "
                    f"I've stopped watching {w['topic']}"
                )
            continue
        try:
            seen = fetch(w["topic"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue  # not read: the next run tries again
        stamp = now.isoformat(timespec="seconds")
        s["checked"] = stamp
        if "version" not in s:
            s.update(version=seen["version"], updated=seen["updated"], told=stamp)
        elif seen["version"] != s["version"]:
            s.update(version=seen["version"], updated=seen["updated"], told=stamp)
            lines += [
                f"{w['id']} changed on {seen['updated']}: {seen['title']}",
                f"  {seen['text'][:EXCERPT]}...",
                f"  {w['topic']}",
                f"  The hold is still on. When the vendor says upgrades are safe, merge {lift}.",
            ]
        elif now - datetime.fromisoformat(s["told"]) >= REMIND:
            s["told"] = stamp
            lines.append(
                f"{w['id']}: no change since {s['updated']}; the hold is still on "
                f"({lift} lifts it). {w['topic']}"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1) + "\n")
    return lines
