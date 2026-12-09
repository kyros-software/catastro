#!/usr/bin/env python3
"""
plan - who has the ball, per circle.

The data comes entirely from the items (nothing by hand) and is neutral: active items grouped by
whom they wait on, the blocked ones, the stalled ones, and how many active items wait on nobody.
The text view reads them from one person's seat: what is your turn, what is your agent's, what
waits on others.

  catastro plan [--person P] [--circle C] [--stalled-days N] [--json]

The owner is kept apart from the ball, and Basecamp's "dot that does not move" is a derived
signal, not an alarm.
"""
from __future__ import annotations

import datetime

import catastro
import catastro_lib as lib
import store

STALLED_DAYS = 7          # in progress and untouched for N days: the dot that does not move


def _since(item_id: str, created) -> str | None:
    """Date of the last entry that moved the wait; if it never moved, the creation date."""
    for _, t in reversed(catastro.entries(item_id)):
        if any(l.startswith("waiting_on: ") for l in t.splitlines()[1:]):
            return catastro.entry_json(t)["date"]
    return str(created) if created else None


def _row(m: dict) -> dict:
    return {"id": m.get("id"), "title": catastro._title(m.get("_body", "")), "state": m.get("state"),
            "priority": m.get("priority"), "owner": m.get("owner") or None,
            "waiting_on": m.get("waiting_on") or None,
            "since": _since(m["id"], m.get("created")) if m.get("waiting_on") else None,
            "updated": str(m.get("updated") or "") or None, "next": m.get("next") or None}


def _stalled(m: dict, today: datetime.date, days: int) -> bool:
    try:
        touched = datetime.date.fromisoformat(str(m.get("updated")))
    except ValueError:
        return False
    return m.get("state") == "in-progress" and (today - touched).days >= days


def plan(circle: str | None = None, stalled_days: int = STALLED_DAYS, today: datetime.date | None = None) -> dict:
    today = today or datetime.date.today()
    if circle is not None:
        circle = lib.validate_field("circle", circle)
    live = [m for m in store.load_all() if m.get("state") in lib.OPEN_STATES]
    order = lambda m: (catastro.PRIORITY_ORDER.get(m.get("priority"), 9), m.get("id") or "")  # noqa: E731
    circles = []
    for c in lib.circles():
        if circle and c != circle:
            continue
        own = sorted([m for m in live if (m.get("circle") or lib.DEFAULT_CIRCLE) == c], key=order)
        if not own and not circle:
            continue
        waiting: dict[str, list] = {}
        for m in own:
            if m.get("waiting_on"):
                waiting.setdefault(m["waiting_on"], []).append(_row(m))
        circles.append({
            "circle": c,
            "active": len(own),
            "waiting": dict(sorted(waiting.items())),
            "blocked": [_row(m) for m in own if m.get("state") == "blocked"],
            "stalled": [_row(m) for m in own if _stalled(m, today, stalled_days)],
            "no_waiting_on": sum(1 for m in own if not m.get("waiting_on")),
        })
    return {"stamp": {"generated": datetime.datetime.now().isoformat(timespec="seconds"), **catastro.stamp()},
            "filter": {k: v for k, v in (("circle", circle), ("stalled_days", stalled_days)) if v},
            "circles": circles}


def _line(f: dict) -> str:
    t = f["title"] if len(f["title"]) <= 80 else f["title"][:79] + "…"
    extra = [f"since {f['since']}"] if f.get("since") else []
    if f.get("next"):
        extra.append(f"next: {f['next'][:100]}")
    return f"    {f['id']} [{f['state']}] {t}" + (" · " + " · ".join(extra) if extra else "")


def text(p: dict, person: str) -> str:
    """The plan read from `person`: theirs first, then their agent's and everyone else's."""
    s = p["stamp"]
    out = [f"plan · for {person} · store {s.get('store_commit') or '?'}"
           + (" (with uncommitted changes)" if s.get("store_dirty") else "") + f" · {s['generated'][:16]}"]
    for c in p["circles"]:
        out.append("")
        out.append(f"{c['circle']} · {c['active']} active")
        waiting = c["waiting"]
        mine = waiting.get(person, [])
        agents = {k: v for k, v in waiting.items() if k.endswith("@" + person)}
        others = {k: v for k, v in waiting.items() if k != person and k not in agents}
        out.append(f"  your turn ({person}): {len(mine)}")
        out.extend(_line(f) for f in mine)
        for k, v in agents.items():
            out.append(f"  {k}'s turn: {len(v)}")
            out.extend(_line(f) for f in v)
        for k, v in others.items():
            out.append(f"  waiting on {k}: {len(v)}")
            out.extend(_line(f) for f in v)
        if c["blocked"]:
            out.append(f"  blocked: {len(c['blocked'])}")
            out.extend(_line(f) for f in c["blocked"])
        if c["stalled"]:
            out.append(f"  stalled (in progress, {p['filter'].get('stalled_days')} days or more untouched): {len(c['stalled'])}")
            out.extend(_line(f) for f in c["stalled"])
        if c["no_waiting_on"]:
            n = c["no_waiting_on"]
            out.append(f"  no waiting_on: {lib.count(n, 'active item')} {'does' if n == 1 else 'do'} not say whom they wait on "
                       "(catastro set <id> --waiting-on P, or note … --waiting-on P)")
    if not p["circles"]:
        out.append("(no active items)")
    return "\n".join(out) + "\n"


def index_line(live: list[dict], person: str) -> str:
    """One line for the start-up index: what waits on the person and on their agents."""
    mine = [m["id"] for m in live if m.get("waiting_on") == person]
    agent = [m["id"] for m in live if (m.get("waiting_on") or "").endswith("@" + person)]
    if not mine and not agent:
        return ""
    parts = []
    if mine:
        parts.append(f"your turn ({person}): {', '.join(mine[:8])}" + (" …" if len(mine) > 8 else ""))
    if agent:
        parts.append(f"your agent: {', '.join(agent[:8])}" + (" …" if len(agent) > 8 else ""))
    return " · ".join(parts) + " (catastro plan)"
