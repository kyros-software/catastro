#!/usr/bin/env python3
"""
catastro - the work registry.

  catastro show <id|resource> [--last N] [--full]        read (short; --full everything; --json, for programs)
  catastro note <id|resource> "text" [--next "..."] [--source X] [--waiting-on P|agent@P|-]
  catastro note <id|resource> - [--next "..."]           the text from standard input (heredoc)
  catastro list [--state active|open,...] [--anchor R]   the index
  catastro new --title "..." --kind task|investigation --anchor R [--priority high|medium|low]
  catastro set-state <id> open|in-progress|blocked|paused|closed
  catastro set <id> [--title "..."] [--priority P] [--anchor R,...] [--links T1,...]
               [--circle C] [--owner P] [--waiting-on P|agent@P|-]
                                                           --title, circle, owner and waiting_on leave
                                                           the before and after in the journal
  catastro plan [--person P] [--circle C] [--stalled-days N] [--json]
                                                           who has the ball: what is your turn, your
                                                           agent's, what waits on others, blocked, stalled
  catastro list --stale [--anchor R]                       active items untouched for 60 days
  catastro list ... --json [--entries N]                   the index as JSON (full header, store stamp
                                                           and, with N, the last N entries)
  catastro index [--dir D]                                 the index injected when a session starts
  catastro history init | log [id]                         the store's own git (one commit per write)
  catastro resource <id> [--full]                          the card and its journal
  catastro resource new <type:name> --label "..." [--type T]  new card (anchoring and noting require one)
  catastro resource curate <id> -                          rewrite the curated card (heredoc); moves covered_until
  catastro resource relate <a> <type> <b> [--note N]       types: uses contains hosts reads documents
                                                           authenticates unlocks routes-via backs-up
  catastro map [--mermaid]                                 the graph, derived from the cards
  catastro rename <type:old> <type:new> [--label L] [--retitle] [--dry-run]
                                                           a resource: card, journal, anchors and
                                                           relations follow; the old id stays in
                                                           `formerly` (a folder with the old name still
                                                           finds it); entries are not rewritten, titles
                                                           only with --retitle (same case)
  catastro rename <old> <new> [--retitle] [--dry-run]      a domain: the `domain` field of its items

Item or entry? An item is what crosses sessions (stays pending, waits on someone). What starts and
ends within one session is an entry: `catastro note <parent item or resource>`. The store is not
written by hand (there is a guard): everything goes through these commands.

Closing: `catastro note <id> "what was left"` and `catastro set-state <id> closed`. Every state
change leaves its entry in the journal, and closing clears the next step.

The ball: `owner` is always a person; `waiting_on` says whom the item waits on now, a person
(`ana`) or their agent (`claude@ana`), and is passed when noting: `note <id> "..." --waiting-on ana`.
`circle` separates teams: `local` is built in and the rest are declared by the installation in
STORE/circles (one name per line); with no field, local. Each entry carries "by <person>"
(CATASTRO_PERSON, or the system user): on whose behalf it was written.

`note` appends a dated entry to the journal (STORE/journal/<id>.md); it never replaces. The date,
the session (CLAUDE_CODE_SESSION_ID) and the source are set by the command; obvious secrets are
hidden on the way in. It moves the item's `updated` and, with --next, its `next` field.
`show` displays just enough: header, next step, the start and end of an inherited body if it is
long, and the latest journal entries. --full, everything.

Environment: CATASTRO_HOME (store), CATASTRO_PERSON, CATASTRO_GUARD=off
(disables the write guard, for a migration).
"""
from __future__ import annotations

import datetime
import os
import re
import sys

# realpath: it is called through a link from ~/.local/bin, and the modules sit next to the real file
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import catastro_lib as lib  # noqa: E402
import store  # noqa: E402

MAX_ENTRY = 4000        # characters per entry: an entry is not a dump
MAX_NEXT = 300       # the next step is what gets injected: one or two lines
SHORT_BODY = 1500       # an inherited body longer than this is shown trimmed in `show`
HEAD, TAIL = 600, 1200  # how much of the start and the end of the inherited body
LAST_ENTRIES = 3               # journal entries that `show` displays by default

RE_ENTRY = re.compile(r"^## (\S+)#(\d+) · ", re.M)

# Obvious secrets. The start stays visible (4 characters at most) so it can be recognised.
_SECRETS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[private key hidden]"),
    (re.compile(r"\b(gh[pousr]_|github_pat_|sk-|sk_live_|xox[baprs]-|AKIA|glpat-)([A-Za-z0-9_\-]{8,})"), r"\1…[hidden]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), "eyJ…[jwt hidden]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|contraseña|token|secret|api[_-]?key)(\s*[:=]\s*)(\S{4,})"), r"\1\2[hidden]"),
]


def hide_secrets(text: str) -> tuple[str, int]:
    n = 0
    for pat, rep in _SECRETS:
        text, k = pat.subn(rep, text)
        n += k
    return text, n


def is_resource(target: str) -> bool:
    return ":" in target


def journal_path(target: str):
    return lib.STORE / "journal" / (target.replace(":", "_").replace("/", "_") + ".md")


def resource_exists(rid: str) -> bool:
    """A resource exists when it has a card."""
    card = lib.WIKI / (rid.replace(":", "_").replace("/", "_") + ".md")
    return card.exists()


def _missing(rid: str) -> str:
    """«resource X does not exist», and where it went if it was renamed."""
    import rename
    to = rename.renamed_to(rid)
    return f"resource {rid} does not exist" + (f" (renamed to {to})" if to else "")


def entries(target: str) -> list[tuple[int, str]]:
    """[(n, entry text with its header)] of the journal, in order."""
    f = journal_path(target)
    if not f.exists():
        return []
    text = f.read_text(encoding="utf-8")
    marks = list(RE_ENTRY.finditer(text))
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.append((int(m.group(2)), text[m.start():end].rstrip() + "\n"))
    return out


RE_HEADER = re.compile(r"^## (\S+#\d+) · (\d{4}-\d{2}-\d{2} \d{2}:\d{2})(?: · session (\S+))? · (.+?)"
                         r"(?: · by (\S+))?$")   # without `by`: older entries


def entry_json(text: str) -> dict:
    """A journal entry as data. The header is written by `note` (see below); if it does not match,
    the whole text goes in `text` and the fields are None (nothing is lost)."""
    header, _, body = text.partition("\n")
    m = RE_HEADER.match(header.rstrip())
    if not m:
        return {"id": None, "date": None, "session": None, "source": None, "by": None, "text": text.strip()}
    return {"id": m[1], "date": m[2], "session": m[3], "source": m[4], "by": m[5], "text": body.strip()}


def stamp() -> dict:
    """Which state of the store an export comes from: the history commit (every write makes
    one), its date, and whether there are uncommitted changes (written with the guard off). Without history, None."""
    if not (lib.STORE / ".git").is_dir():
        return {"store_commit": None, "store_date": None, "store_dirty": None}
    commit, _, date = lib._git("log", "-1", "--format=%h %cI").stdout.strip().partition(" ")
    dirty = bool(lib._git("status", "--porcelain").stdout.strip())
    return {"store_commit": commit or None, "store_date": date or None, "store_dirty": dirty}


def export(rows: list[dict], last: int = 0, filters: dict | None = None) -> dict:
    """The index as data, for other programs: each item with its
    full header, how many entries it has and, with `last`, the last ones. The inherited body is
    left out (it reaches tens of KB; it is in `show --full`). With the stamp and the filters that produced it."""
    items = []
    for m in rows:
        journal = entries(m["id"]) if m.get("id") else []
        d = {k: m.get(k) for k in store.ITEM_ORDER}
        d["anchor"], d["links"] = d.get("anchor") or [], d.get("links") or []
        d["title"] = _title(m.get("_body", ""))
        d["stale"] = is_stale(m)
        d["entries"] = len(journal)
        if last > 0:
            d["last"] = [entry_json(t) for _, t in journal[-last:]]
        items.append(d)
    return {"stamp": {"generated": datetime.datetime.now().isoformat(timespec="seconds"), **stamp()},
            "filter": filters or {}, "items": items}


def note(target: str, text: str, next_step: str | None = None, source: str | None = None,
          now: datetime.datetime | None = None, waiting_on: str | None = None) -> dict:
    """`waiting_on`: passes the ball in the same entry; "" or "-" clears it. The change is
    written into the entry («waiting_on: a -> b»), just as with `set --waiting-on`."""
    text = (text or "").strip()
    if not text:
        raise ValueError("the entry is empty")
    if waiting_on is not None:
        if is_resource(target):
            raise ValueError("--waiting-on belongs to an item, not a resource")
        waiting_on = lib.validate_field("waiting_on", waiting_on)
    if len(text) > MAX_ENTRY:
        raise ValueError(f"the entry has {len(text)} characters (maximum {MAX_ENTRY}): "
                         "split it, or leave the detail in a file and note its path")
    if next_step is not None:
        next_step = " ".join(next_step.split())
        if len(next_step) > MAX_NEXT:
            raise ValueError(f"--next has {len(next_step)} characters (maximum {MAX_NEXT})")
    item = None
    if is_resource(target):
        if next_step is not None:
            raise ValueError("--next belongs to an item, not a resource")
        if not resource_exists(target):
            raise KeyError(_missing(target) + " (no card)")
    else:
        item = store.load(target)
        if item is None:
            raise KeyError(f"item {target} does not exist")

    text, hidden = hide_secrets(text)
    if item is not None and waiting_on is not None and waiting_on != (item.get("waiting_on") or ""):
        text += f"\nwaiting_on: {item.get('waiting_on') or '-'} -> {waiting_on or '-'}"
    now = now or datetime.datetime.now()
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")[:8]
    source = source or ("claude" if session else "terminal")
    n = max((k for k, _ in entries(target)), default=0) + 1
    # «by»: the person on whose behalf it is written (with several people per store, know whose
    # agent wrote). Earlier entries do not carry it and are still read.
    header = (f"## {target}#{n} · {now:%Y-%m-%d %H:%M}" + (f" · session {session}" if session else "")
           + f" · {source} · by {lib.person()}")
    f = journal_path(target)
    f.parent.mkdir(parents=True, exist_ok=True)
    previous = f.read_text(encoding="utf-8") if f.exists() else ""
    sep = "" if not previous else ("\n" if previous.endswith("\n") else "\n\n")
    with open(f, "a", encoding="utf-8") as fh:   # append only: the journal is never rewritten
        fh.write(f"{sep}{header}\n{text}\n")

    if item is not None:
        fields = {"updated": now.date().isoformat()}
        if next_step is not None:
            fields["next"] = next_step
        item.update(fields)
        if waiting_on == "":
            item.pop("waiting_on", None)
        elif waiting_on:
            item["waiting_on"] = waiting_on
        store._write(item)
    return {"id": f"{target}#{n}", "file": str(f), "hidden": hidden}


def _title(body: str) -> str:
    for line in body.splitlines():
        if line.strip():
            return line.lstrip("# ").strip()
    return ""


def _trim(body: str) -> str:
    """Start and end of the inherited body, cutting at a line break."""
    head = body[:HEAD]
    head = head[: head.rfind("\n")] if "\n" in head else head
    tail = body[-TAIL:]
    tail = tail[tail.find("\n") + 1:] if "\n" in tail else tail
    omitted = len(body) - len(head) - len(tail)
    return f"{head.rstrip()}\n\n[… {omitted} characters not shown of {len(body)} · --full to see it all]\n\n{tail.lstrip()}"


def show(target: str, last: int = LAST_ENTRIES, full: bool = False) -> str:
    out = []
    if is_resource(target):
        if not resource_exists(target):
            raise KeyError(_missing(target))
        card = lib.WIKI / (target.replace(":", "_").replace("/", "_") + ".md")
        meta, body = lib.parse_frontmatter(card.read_text(encoding="utf-8"))
        res_entries = entries(target)
        mark = meta.get("covered_until")
        pending = len([n for n, _ in res_entries if not mark or n > int(str(mark).rsplit("#", 1)[-1] or 0)])
        out.append(f"{target} · {meta.get('type')} · curated {meta.get('updated')}"
                   + (f" · {lib.count(pending, 'entry', 'entries')} after the card" if pending else ""))
        for r in meta.get("relations") or []:
            out.append(f"  → {r}")
        out.append(body.strip() if full or len(body) <= SHORT_BODY else _trim(body))
    else:
        m = store.load(target)
        if m is None:
            raise KeyError(f"item {target} does not exist")
        body = m.get("_body", "")
        anc = ",".join(m.get("anchor") or []) or "—"
        out.append(f"{m.get('id')} · {m.get('kind')} · {m.get('state')} · {m.get('priority')} · {anc} · "
                   f"created {m.get('created')} · touched {m.get('updated')}")
        out.append(_title(body))
        out.append(f"next: {m.get('next') or '(undefined)'}")
        if m.get("waiting_on") or m.get("owner") or m.get("circle"):
            out.append(f"waiting on: {m.get('waiting_on') or '—'} · owner: {m.get('owner') or '—'} · "
                       f"circle: {m.get('circle') or lib.DEFAULT_CIRCLE}")
        rest = body.split("\n", 1)[1].strip() if "\n" in body else ""
        if rest:
            out.append("")
            out.append(rest if full or len(rest) <= SHORT_BODY else _trim(rest))
    journal = entries(target)
    if journal:
        shown = journal if full else journal[-last:]
        out.append("")
        out.append(f"--- journal: {lib.count(len(journal), 'entry', 'entries')}" + ("" if full or len(journal) <= last
                   else f", the last {len(shown)} (--last N or --full)") + " ---")
        out.extend(t for _, t in shown)
    return "\n".join(out).rstrip() + "\n"


# --------------------------- resources and graph ---------------------------
# The card IS the node: frontmatter node/type/label/updated, `relations` as a
# list "type>target · note", `covered_until` (watermark: the last entry it already covers).

RELATION_TYPES = ("authenticates", "unlocks", "contains", "reads", "uses", "documents", "routes-via",
                  "backs-up", "hosts")
CARD_ORDER = ["node", "type", "label", "updated", "covered_until", "relations", "formerly"]


def card_path(rid: str):
    return lib.WIKI / (rid.replace(":", "_").replace("/", "_") + ".md")


def _read_card(rid: str) -> tuple[dict, str]:
    f = card_path(rid)
    if not f.exists():
        raise KeyError(f"no card for {rid} (catastro resource new {rid} --label \"...\")")
    return lib.parse_frontmatter(f.read_text(encoding="utf-8"))


def _write_card(rid: str, meta: dict, body: str) -> None:
    meta["updated"] = datetime.date.today().isoformat()
    lib.WIKI.mkdir(parents=True, exist_ok=True)
    lib.atomic_write(card_path(rid), lib.dump_frontmatter(meta, body, CARD_ORDER))


def _card_template(rid: str, label: str, rtype: str) -> str:
    meta = {"node": rid, "type": rtype, "label": label, "updated": datetime.date.today().isoformat()}
    body = "\n".join([f"# {label}", "", "## State", "_(to be completed)_", "",
                         "## Access / how it is used", "_(to be completed)_", "", "## Notes", "_(to be completed)_", ""])
    return lib.dump_frontmatter(meta, body, CARD_ORDER)


def resource_new(rid: str, label: str, rtype: str | None = None) -> str:
    if not re.fullmatch(r"[a-z_]+:[\w.@/-]+", rid):
        raise ValueError(f"invalid resource id: {rid} (type:name, e.g. repo:website)")
    if card_path(rid).exists():
        raise ValueError(f"{rid} already has a card")
    text = _card_template(rid, label, rtype or rid.split(":", 1)[0])
    lib.WIKI.mkdir(parents=True, exist_ok=True)
    lib.atomic_write(card_path(rid), text)
    return str(card_path(rid))


def resource_curate(rid: str, body: str) -> str | None:
    """Rewrite the curated body (the history keeps the previous one) and move the watermark to the
    last journal entry of the resource. Returns that mark."""
    body = (body or "").strip()
    if not body:
        raise ValueError("the curated body is empty")
    meta, _ = _read_card(rid)
    journal = entries(rid)
    if journal:
        meta["covered_until"] = f"{rid}#{journal[-1][0]}"
    _write_card(rid, meta, body + "\n")
    return meta.get("covered_until")


def resource_relate(a: str, rtype: str, b: str, rel_note: str = "") -> bool:
    if rtype not in RELATION_TYPES:
        raise ValueError(f"invalid relation type: {rtype} (valid: {', '.join(RELATION_TYPES)})")
    if not resource_exists(b):
        raise KeyError(_missing(b))
    meta, body = _read_card(a)
    rels = list(meta.get("relations") or [])
    if any(r.split(" · ", 1)[0] == f"{rtype}>{b}" for r in rels):
        return False
    rels.append(f"{rtype}>{b}" + (f" · {' '.join(rel_note.split())}" if rel_note else ""))
    meta["relations"] = rels
    _write_card(a, meta, body)
    return True


def graph() -> dict:
    """The graph, derived from the cards: {nodes: {id: {type, label}}, edges: [{from, to, type, note}]}."""
    nodes, edges = {}, []
    for f in sorted(lib.WIKI.glob("*.md")) if lib.WIKI.is_dir() else []:
        meta, _ = lib.parse_frontmatter(f.read_text(encoding="utf-8"))
        nid = meta.get("node")
        if not nid:
            continue
        nodes[nid] = {"type": meta.get("type", ""), "label": meta.get("label", nid)}
        for r in meta.get("relations") or []:
            edge_text, _, rel_note = r.partition(" · ")
            rtype, _, target_id = edge_text.partition(">")
            edges.append({"from": nid, "to": target_id, "type": rtype, **({"note": rel_note} if rel_note else {})})
    return {"nodes": nodes, "edges": edges}


def mermaid(g: dict) -> str:
    q = lambda n: re.sub(r"\W", "_", n)
    out = ["graph LR"]
    for nid, info in g["nodes"].items():
        out.append(f'  {q(nid)}["{info["label"].replace(chr(34), "")}"]')
    for e in g["edges"]:
        out.append(f"  {q(e['from'])} -->|{e['type']}| {q(e['to'])}")
    return "\n".join(out) + "\n"


STALE_DAYS = 60            # «stale» = active and untouched for 60 days
INDEX_CAP = 1500         # the most the index puts into the context
STATE_ORDER = {"in-progress": 0, "blocked": 1, "open": 2, "paused": 3}
PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def is_stale(m: dict, today: datetime.date | None = None) -> bool:
    if m.get("state") not in ("open", "in-progress", "blocked"):     # paused does not expire
        return False
    try:
        touched = datetime.date.fromisoformat(str(m.get("updated") or m.get("created"))[:10])
    except ValueError:
        return False
    return ((today or datetime.date.today()) - touched).days > STALE_DAYS


def resolve_scope(cwd: str) -> tuple[str, str] | None:
    """The scope of a session: ("anchor", "repo:x") if the git root is a known repo (node, card
    or items), otherwise ("domain", d) if a directory on the path is an items domain. None if neither."""
    import subprocess
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        top = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        top = ""
    items = store.load_all()
    if top:
        rid = "repo:" + os.path.basename(top)
        if not resource_exists(rid):        # a folder that still has the name the repo had
            import rename
            rid = rename.renamed_to(rid) or rid
        if resource_exists(rid) or any(rid in (m.get("anchor") or []) for m in items):
            return ("anchor", rid)
    domains = {m.get("domain") for m in items if m.get("domain")}
    d = os.path.realpath(cwd)
    moved = None
    while d not in ("/", os.path.expanduser("~"), os.path.dirname(os.path.expanduser("~"))):
        if os.path.basename(d) in domains:
            return ("domain", os.path.basename(d))
        if moved is None:
            import rename
            moved = rename.formerly() if top else {}
        if "repo:" + os.path.basename(d) in moved:   # a folder with a repo's old name (a worktree under it)
            return ("anchor", moved["repo:" + os.path.basename(d)])
        d = os.path.dirname(d)
    return None


def index(cwd: str, cap: int = INDEX_CAP) -> str:
    """The block the start-up hook puts into the context: the active items of the scope, with their
    next step, sorted and capped. Empty if the session has no scope."""
    scope = resolve_scope(cwd)
    if scope is None:
        if os.path.realpath(cwd or "") == os.path.realpath(os.path.expanduser("~")):
            return index_global(cap)       # sessions in ~: replaces the digest of index.py
        return ""
    key, value = scope
    live = [m for m in store.load_all() if m.get("state") in lib.OPEN_STATES and (
        value in (m.get("anchor") or []) or (key == "anchor" and m.get("domain") == value.split(":", 1)[1])
        or (key == "domain" and m.get("domain") == value))]
    live.sort(key=lambda m: (STATE_ORDER.get(m.get("state"), 9), PRIORITY_ORDER.get(m.get("priority"), 9),
                              "~" if not m.get("updated") else "".join(chr(255 - ord(c)) for c in str(m["updated"]))))
    filters = f"--anchor {value}" if key == "anchor" else f"--domain {value}"
    header = f"catastro · {value} · {lib.count(len(live), 'active item')} (all: catastro list --state active {filters})"
    footer = ('Read: catastro show <id>. Progress: catastro note <id> "…" (or an entry on the resource if there is '
           "no item). Close: catastro set-state <id> closed. Do not write to the store by hand.")
    stale = [m for m in live if is_stale(m)]
    stale_line = (f"{len(stale)} untouched for {STALE_DAYS} days: catastro list --stale {filters} "
                    "(the owner decides: close, pause or resume; nothing is deleted)") if stale else ""
    import plan as pl
    ball = pl.index_line(live, lib.person())
    if ball:
        header += "\n" + ball
    # the cap counts everything: header (with the ball), footer, «and N more» (~70) and the stale line
    lines, used, omitted = [], len(header) + len(footer) + len(stale_line) + 75, 0
    for m in live:
        t = _title(m.get("_body", ""))
        t = t if len(t) <= 90 else t[:89] + "…"
        next_text = m.get("next")
        l = f"- {m.get('id')} [{m.get('state')}] {t}" + (f" · next: {next_text[:120]}" if next_text else "")
        if used + len(l) + 1 > cap:
            omitted += 1
            continue
        lines.append(l)
        used += len(l) + 1
    out = [header, *lines]
    if omitted:
        out.append(f"(and {omitted} more: catastro list --state active {filters})")
    if stale_line:
        out.append(stale_line)
    out.append(footer)
    return "\n".join(out) + "\n"


def index_global(cap: int = INDEX_CAP) -> str:
    """For sessions in ~ (no project): what is in progress or blocked across the whole store and
    how many active items there are per domain. Replaces the digest of index.py in the memory of ~."""
    import collections
    live = [m for m in store.load_all() if m.get("state") in lib.OPEN_STATES]
    active = sorted([m for m in live if m.get("state") in ("in-progress", "blocked")],
                     key=lambda m: (STATE_ORDER.get(m.get("state"), 9), PRIORITY_ORDER.get(m.get("priority"), 9)))
    by_domain = collections.Counter(m.get("domain") or "(no domain)" for m in live)
    stale = sum(1 for m in live if is_stale(m))
    header = f"catastro · whole ecosystem · {lib.count(len(live), 'active item')} ({sum(1 for m in live if m.get('state') == 'blocked')} blocked)"
    import plan as pl
    ball = pl.index_line(live, lib.person())
    if ball:
        header += "\n" + ball
    domains = "by domain: " + ", ".join(f"{d} {n}" for d, n in by_domain.most_common())
    footer = ("In a repo, the index covers only that project. Read: catastro show <id>; list: catastro list "
           "--state active [--domain D]. Progress: catastro note <id> \"…\". Do not write to the store by hand.")
    stale_line = f"{stale} untouched for {STALE_DAYS} days: catastro list --stale" if stale else ""
    used = len(header) + len(domains) + len(footer) + len(stale_line) + 75
    lines, omitted = [], 0
    for m in active:
        t = _title(m.get("_body", ""))
        t = t if len(t) <= 80 else t[:79] + "…"
        l = f"- {m.get('id')} [{m.get('state')}] {t}"
        if used + len(l) + 1 > cap:
            omitted += 1
            continue
        lines.append(l)
        used += len(l) + 1
    if len(domains) > 400:
        domains = domains[:399] + "…"
    out = [header, domains, *lines]
    if omitted:
        out.append(f"(and {omitted} more in progress or blocked: catastro list --state in-progress,blocked)")
    if stale_line:
        out.append(stale_line)
    out.append(footer)
    return "\n".join(out) + "\n"


def _cli() -> None:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd = args[0]
    if any(a in ("-h", "--help") for a in args):   # a single help for everything: one call, not three
        print(__doc__)
        return
    if cmd in ("resource", "map"):
        try:
            sub = args[1] if len(args) > 1 else ""
            if (cmd, sub) in (("resource", "new"), ("resource", "curate"), ("resource", "relate")):
                lib.commit_outside_changes()
            if cmd == "map":
                g = graph()
                import json
                print(mermaid(g) if lib.has_flag(args, "--mermaid") else json.dumps(g, ensure_ascii=False, indent=1))
                return
            if sub == "new" and len(args) > 2:
                label = lib.opt(args, "--label")
                if not label:
                    raise ValueError("resource new requires --label")
                print(f"created {resource_new(args[2], label, lib.opt(args, '--type'))}")
                lib.history(f"resource new {args[2]}")
            elif sub == "curate" and len(args) > 2:
                text = args[3] if len(args) > 3 and args[3] != "-" else sys.stdin.read()
                mark = resource_curate(args[2], text)
                print(f"curated {args[2]}" + (f" (covers until {mark})" if mark else ""))
                lib.history(f"resource curate {args[2]}")
            elif sub == "relate" and len(args) > 4:
                done = resource_relate(args[2], args[3], args[4], lib.opt(args, "--note") or "")
                print(f"{args[2]} {args[3]} {args[4]}" + ("" if done else " (already there)"))
                lib.history(f"resource relate {args[2]} {args[3]} {args[4]}")
            elif sub and ":" in sub:
                sys.stdout.write(show(sub, full=lib.has_flag(args, "--full")))
            else:
                raise ValueError("usage: catastro resource <id> | new <id> --label L | curate <id> - | relate <a> <type> <b>")
        except (ValueError, KeyError) as e:
            print(f"error: {e.args[0] if e.args else e}", file=sys.stderr)
            sys.exit(1)
        return
    if cmd == "rename":
        # resource (type:name) or domain (bare name), decided by the shape of the argument
        try:
            import rename
            pos = [a for a in args[1:] if not a.startswith("--") and a != lib.opt(args, "--label")]
            if len(pos) != 2:
                raise ValueError("usage: catastro rename <old> <new> [--label L] [--retitle] [--dry-run]")
            old, new = pos
            dry = lib.has_flag(args, "--dry-run")
            if is_resource(old) != is_resource(new):
                raise ValueError("a resource is renamed to a resource (type:name), a domain to a domain")
            if not dry:
                lib.commit_outside_changes()
            if is_resource(old):
                p = rename.resource(old, new, label=lib.opt(args, "--label"), dry_run=dry,
                                    titles=lib.has_flag(args, "--retitle"))
            else:
                if lib.opt(args, "--label"):
                    raise ValueError("--label belongs to a resource, not a domain")
                p = rename.domain(old, new, dry_run=dry, titles=lib.has_flag(args, "--retitle"))
            sys.stdout.write(rename.text(p, dry))
            if not dry:
                lib.history(f"rename {old} -> {new}")
        except (ValueError, KeyError) as e:
            print(f"error: {e.args[0] if e.args else e}", file=sys.stderr)
            sys.exit(1)
        return
    if cmd == "history":
        # init: creates the store's git (once). log [id]: the changes, of everything or of one item/resource.
        sub = args[1] if len(args) > 1 else "log"
        if sub == "init":
            print(lib.history_init())
        else:
            paths = []
            if len(args) > 2:
                obj = args[2]
                paths = [str(journal_path(obj).relative_to(lib.STORE))]
                if not is_resource(obj):
                    m = store.load(obj)
                    if m:
                        paths.append(str(m["_file"].relative_to(lib.STORE)))
            r = lib._git("log", "--format=%h %ad %s", "--date=format:%Y-%m-%d %H:%M", "-n", "30", "--", *paths)
            print(r.stdout.rstrip() or "(no history: catastro history init)")
        return
    if cmd == "plan":
        try:
            import json
            import plan as pl
            n = lib.opt(args, "--stalled-days") or str(pl.STALLED_DAYS)
            if not n.isdigit():
                raise ValueError(f"--stalled-days expects a number of days, not `{n}`")
            p = pl.plan(circle=lib.opt(args, "--circle"), stalled_days=int(n))
            who = lib.opt(args, "--person") or lib.person()
            if lib.has_flag(args, "--json"):
                print(json.dumps(p, ensure_ascii=False, indent=1, default=str))
            else:
                sys.stdout.write(pl.text(p, who))
        except (ValueError, KeyError) as e:
            print(f"error: {e.args[0] if e.args else e}", file=sys.stderr)
            sys.exit(1)
        return
    if cmd == "index":
        # --hook: the SessionStart hook JSON on stdin (its cwd). It never fails the session: without
        # scope or on any error, it prints nothing.
        try:
            cwd = lib.opt(args, "--dir") or os.getcwd()
            if lib.has_flag(args, "--hook"):
                import json
                cwd = json.load(sys.stdin).get("cwd") or cwd
            sys.stdout.write(index(cwd))
        except Exception as e:  # noqa: BLE001 — a start-up hook does not take the session down
            print(f"catastro index: {e}", file=sys.stderr)
        return
    if cmd not in ("note", "show"):
        sys.argv = [sys.argv[0]] + args
        store._cli()
        return
    try:
        if len(args) < 2:
            raise ValueError(f"{cmd} needs an item or a resource")
        target = args[1]
        if cmd == "note":
            text = args[2] if len(args) > 2 and not args[2].startswith("--") else None
            if text in (None, "-"):
                if text is None and sys.stdin.isatty():
                    raise ValueError('missing text: catastro note <id> "text", or - to read it from standard input')
                text = sys.stdin.read()
            lib.commit_outside_changes()
            r = note(target, text, next_step=lib.opt(args, "--next"), source=lib.opt(args, "--source"),
                      waiting_on=lib.opt(args, "--waiting-on"))
            print(f"noted {r['id']}" + (f" ({r['hidden']} secret(s) hidden)" if r["hidden"] else ""))
            lib.history(f"note {r['id']}")
        elif lib.has_flag(args, "--json"):
            # For other programs: just enough of an item, without the body.
            import json
            m = None if is_resource(target) else store.load(target)
            if m is None:
                raise KeyError(f"item {target} does not exist")
            print(json.dumps({"id": m.get("id"), "title": _title(m.get("_body", "")), "state": m.get("state"),
                              "next": m.get("next") or None, "anchor": m.get("anchor") or [],
                              "waiting_on": m.get("waiting_on") or None, "owner": m.get("owner") or None,
                              "circle": m.get("circle") or lib.DEFAULT_CIRCLE}, ensure_ascii=False))
        else:
            n = lib.opt(args, "--last")
            sys.stdout.write(show(target, last=int(n) if n else LAST_ENTRIES, full=lib.has_flag(args, "--full")))
    except (ValueError, KeyError) as e:
        print(f"error: {e.args[0] if e.args else e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    _cli()
