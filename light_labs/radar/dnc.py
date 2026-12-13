"""Do-not-contact: people Radar never suggests.

`lab radar dnc add|remove|list` owns `do-not-contact.yaml`; `resolve` marks everyone on it
`is_ignored`, the same flag as `ignore` in overrides.yaml, so they leave the picks, the
stats and bootstrap. An entry holds the person's phones and emails as of `add` (the name
is a label), so renaming the contact card doesn't lift it. A card with neither is held
by its person id, which tells two cards with one name apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb
import yaml

from light_labs.radar import normalize

HEADER = "# Written by `lab radar dnc`. People here are never suggested (docs/radar.md).\n"


class DncError(Exception):
    """Nobody, or more than one person, matches."""


@dataclass
class Entry:
    name: str
    added: str
    person_id: str = ""
    identities: list[str] = field(default_factory=list)  # "<kind>:<value_norm>"


def load(path: Path) -> list[Entry]:
    raw = yaml.safe_load(path.read_text()) or {} if path.exists() else {}
    return [
        Entry(
            name=str(e.get("name") or ""),
            added=str(e.get("added") or ""),
            person_id=str(e.get("person_id") or ""),
            identities=[str(i) for i in e.get("identities") or []],
        )
        for e in raw.get("people") or []
    ]


def save(path: Path, entries: list[Entry]) -> None:
    body = yaml.safe_dump(
        {"people": [vars(e) for e in sorted(entries, key=lambda e: e.name.lower())]},
        sort_keys=False,
        allow_unicode=True,
    )
    path.write_text(HEADER + body)
    path.chmod(0o600)


def nodes(path: Path) -> tuple[set[str], set[str]]:
    """For `resolve`: the identity nodes and the person ids to ignore."""
    entries = load(path)
    idents = {f"id:{i}" for e in entries for i in e.identities}
    return idents, {e.person_id for e in entries if e.person_id}


def _one(matches: list[tuple[str, str]], query: str, where: str) -> tuple[str, str]:
    """The single match for `query` among (key, name) pairs; an exact name beats a substring."""
    folded = normalize.name(query)
    exact = [m for m in matches if normalize.name(m[1]) == folded]
    if len(exact) == 1:
        return exact[0]
    if not matches:
        raise DncError(f"no one {where} matches {query!r}")
    if len(matches) > 1:
        shown = "; ".join(f"{name} ({key})" for key, name in matches[:10])
        raise DncError(f"several match {query!r}: {shown}. Use the full name or the p_ id.")
    return matches[0]


def add(con: duckdb.DuckDBPyConnection, path: Path, query: str, today: date) -> Entry | None:
    """Put one person on the list. None when they are already on it."""
    matches = con.execute(
        "SELECT person_id, display_name FROM people "
        "WHERE person_id = ? OR display_name ILIKE ? ORDER BY 2, 1",
        [query, f"%{query}%"],
    ).fetchall()
    by_id = [m for m in matches if m[0] == query]
    pid, name = by_id[0] if by_id else _one(matches, query, "in Radar")
    identities = [
        f"{kind}:{value}"
        for kind, value in con.execute(
            "SELECT kind, value_norm FROM identities WHERE person_id = ? ORDER BY 1, 2", [pid]
        ).fetchall()
    ]
    entries = load(path)
    for e in entries:
        if (set(e.identities) & set(identities)) or e.person_id == pid:
            if set(identities) <= set(e.identities):
                return None
            e.identities = sorted(set(e.identities) | set(identities))
            save(path, entries)
            return e
    entry = Entry(name=name, added=today.isoformat(), person_id=pid, identities=identities)
    save(path, [*entries, entry])
    return entry


def remove(path: Path, query: str) -> Entry:
    entries = load(path)
    q = query.lower()
    matches = [(str(i), e.name) for i, e in enumerate(entries) if q in e.name.lower()]
    index, _ = _one(matches, query, "on the list")
    entry = entries.pop(int(index))
    save(path, entries)
    return entry
