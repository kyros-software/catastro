#!/usr/bin/env python3
"""
store - CRUD for catastro work items.

An item is a markdown file with frontmatter in STORE/items/, one file per item: it scales
linearly, is greppable and versionable. The `anchor` (resource ids, each with its card)
is the heart of it: it ties the work to real entities of the ecosystem.

CLI (`catastro` forwards new, list, show, set-state and set here):
  store.py new --kind task --title "..." [--anchor host:example,...] [--domain X]
               [--priority medium] [--body "..."]
               [--circle C] [--owner P] [--waiting-on P|agent@P]
  store.py list [--state open[,in-progress]|active] [--anchor host:example] [--domain X]
                [--stale] [--json [--entries N]]
  store.py show <id> [--full]     short by default (like `catastro show`); --full, everything
  store.py set-state <id> <state>   states: open, in-progress, blocked, paused, closed
  store.py set <id> --field value ...   (--title changes the title and the file name)
               [--circle C] [--owner P] [--waiting-on P|agent@P|-]   (- clears it; the change is kept in the journal)
"""
from __future__ import annotations

import datetime
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import catastro_lib as lib  # noqa: E402

ITEM_ORDER = ["id", "kind", "state", "anchor", "domain", "priority",
              "circle", "owner", "waiting_on",          # who has the ball
              "created", "updated", "links", "next"]   # next: the next step (catastro note --next)
TRACKED_FIELDS = ("circle", "owner", "waiting_on")       # every change leaves its entry in the journal


def today() -> str:
    return datetime.date.today().isoformat()


def _item_files():
    if not lib.ITEMS.is_dir():
        return []
    return sorted(lib.ITEMS.glob("T*.md"))


def _seq_file():
    """Persisted monotonic counter (highest number ever issued)."""
    return lib.STORE / ".seq"


def _max_in_files() -> int:
    mx = 0
    for f in _item_files():
        stem = f.stem.split("-", 1)[0]  # 'T001-slug' -> 'T001'
        if stem.startswith("T") and stem[1:].isdigit():
            mx = max(mx, int(stem[1:]))
    return mx


def _seq_high() -> int:
    """Highest number issued: the persisted counter, never below what is on disk (if .seq is lost
    or corrupted, it falls back to the maximum among the files that exist)."""
    persisted = 0
    try:
        persisted = int(_seq_file().read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        persisted = 0
    return max(persisted, _max_in_files())


def next_id() -> str:
    """Next Tnnn id. Monotonic: it does not reuse a number already issued even if the
    highest-numbered item is deleted (a `links: [Tnnn]` would keep pointing to it).
    Pure: it only previews; the number is reserved on creation (see create()).
    Note: not safe against concurrent creations (one operator, no locking)."""
    return f"T{_seq_high() + 1:03d}"


def load_all() -> list[dict]:
    """All items as dicts (meta + '_body' + '_file'). An unreadable file (invalid encoding,
    etc.) is skipped with a warning: it does not take down the whole listing."""
    out = []
    for f in _item_files():
        try:
            meta, body = lib.parse_frontmatter(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"warning: could not read {f.name}: {e}", file=sys.stderr)
            continue
        meta["_body"] = body
        meta["_file"] = f
        out.append(meta)
    return out


def load(item_id: str) -> dict | None:
    for f in _item_files():
        if f.stem.split("-", 1)[0] == item_id:
            meta, body = lib.parse_frontmatter(f.read_text(encoding="utf-8"))
            meta["_body"] = body
            meta["_file"] = f
            return meta
    return None


def _write(meta: dict) -> None:
    """Write the item to disk from its dict (uses _file; strips it from the frontmatter)."""
    f = meta["_file"]
    body = meta.get("_body", "")
    clean = {k: v for k, v in meta.items() if not k.startswith("_")}
    lib.atomic_write(f, lib.dump_frontmatter(clean, body, ITEM_ORDER))


def create(kind: str, title: str, anchor=None, domain="", priority="medium",
           body="", **ball) -> dict:
    """`ball`: circle, owner, waiting_on (optional; validated as in `set`)."""
    if kind not in lib.KINDS:
        raise ValueError(f"invalid kind: {kind} (valid: {', '.join(lib.KINDS)})")
    if priority not in lib.PRIORITIES:
        raise ValueError(f"invalid priority: {priority} (valid: {', '.join(lib.PRIORITIES)})")
    unknown_fields = set(ball) - set(TRACKED_FIELDS)
    if unknown_fields:
        raise TypeError(f"unknown fields: {', '.join(sorted(unknown_fields))}")
    ball = {k: lib.validate_field(k, v) for k, v in ball.items() if v is not None}
    ball = {k: v for k, v in ball.items() if v}
    lib.ensure_dirs()
    anchor = anchor or []
    iid = next_id()
    f = lib.ITEMS / f"{iid}-{lib.slugify(title)}.md"
    meta = {
        "id": iid, "kind": kind, "state": "open",
        "anchor": anchor, "domain": domain, "priority": priority,
        **ball,
        "created": today(), "updated": today(), "links": [],
        "_body": f"# {title}\n\n{body}".rstrip() + "\n", "_file": f,
    }
    _write(meta)
    lib.atomic_write(_seq_file(), str(int(iid[1:])))  # advances the monotonic counter
    return meta


def set_state(item_id: str, state: str) -> dict:
    if state not in lib.STATES:
        raise ValueError(f"invalid state: {state} (valid: {', '.join(lib.STATES)})")
    meta = load(item_id)
    if meta is None:
        raise KeyError(item_id)
    before = meta.get("state")
    meta["state"] = state
    meta["updated"] = today()
    if state == "closed":
        meta.pop("next", None)          # a closed item has no next step
    _write(meta)
    if before != state:                  # the journal is the complete record
        import catastro                 # here: catastro imports store
        catastro.note(item_id, f"state: {before} -> {state}")
    return meta


def set_fields(item_id: str, **fields) -> dict:
    meta = load(item_id)
    if meta is None:
        raise KeyError(item_id)
    changes = []
    for k, v in fields.items():
        if v is None:
            continue
        if k in TRACKED_FIELDS:
            v = lib.validate_field(k, v)
            before = meta.get(k) or ""
            if v == before:
                continue
            changes.append(f"{k}: {before or '-'} -> {v or '-'}")
            if not v:
                meta.pop(k, None)
                continue
        meta[k] = v
    meta["updated"] = today()
    _write(meta)
    if changes:                         # like set-state: the journal is the complete record
        import catastro                 # here: catastro imports store
        catastro.note(item_id, "\n".join(changes))
    return meta


def set_title(item_id: str, title: str) -> dict:
    """Change the title: the first line of the body (`# ...`) and the file slug. The journal
    keeps the before and after, like a state change (the item's focus changed)."""
    title = (title or "").strip()
    if not title or "\n" in title:
        raise ValueError("the title cannot be empty or contain line breaks")
    meta = load(item_id)
    if meta is None:
        raise KeyError(item_id)
    lines = meta.get("_body", "").splitlines()
    i = next((n for n, l in enumerate(lines) if l.strip()), None)
    before = lines[i].lstrip("# ").strip() if i is not None else ""
    if before == title:
        return meta
    if i is not None and lines[i].startswith("#"):
        lines[i] = f"# {title}"
    else:                                   # body without a heading: put one in front
        lines = [f"# {title}", ""] + lines
    meta["_body"] = "\n".join(lines).rstrip() + "\n"
    meta["updated"] = today()
    old_file = meta["_file"]
    meta["_file"] = lib.ITEMS / f"{item_id}-{lib.slugify(title)}.md"
    _write(meta)
    if meta["_file"] != old_file:
        old_file.unlink()
    import catastro                         # here: catastro imports store
    catastro.note(item_id, f"title: \"{before}\" -> \"{title}\"")
    return meta


# ------------------------------- CLI -------------------------------

def _cli() -> None:
    args = sys.argv[1:]
    # In any position, not just the first: `new --help` used to create an empty item.
    if not args or any(a in ("-h", "--help") for a in args):
        print(__doc__)
        return
    cmd = args[0]
    if cmd in ("new", "set-state", "set"):      # before writing: foreign changes go to their own commit
        lib.commit_outside_changes()
    try:
        if cmd == "new":
            title = lib.opt(args, "--title")
            if not title or not title.strip():
                print("error: new requires --title")
                sys.exit(1)
            # the anchor has to be a resource with a card
            import catastro
            import rename
            bad_anchors = [a for a in lib.opt_list(args, "--anchor") if not catastro.resource_exists(a)]
            if bad_anchors:
                moved = rename.formerly()
                shown = [x + (f" (renamed to {moved[x]})" if x in moved else "") for x in bad_anchors]
                print(f"error: anchor without a card: {', '.join(shown)} (catastro resource new <id> --label \"...\")")
                sys.exit(1)
            m = create(
                kind=lib.opt(args, "--kind") or "task",
                title=title,
                anchor=lib.opt_list(args, "--anchor"),
                domain=lib.opt(args, "--domain") or "",
                priority=lib.opt(args, "--priority") or "medium",
                body=lib.opt(args, "--body") or "",
                **{k: lib.opt(args, "--" + k.replace("_", "-")) for k in TRACKED_FIELDS},
            )
            print(f"created {m['id']} → {m['_file']}")
            lib.history(f"new {m['id']}: {title}")
        elif cmd == "list":
            # Comma-separated list; `active` = everything not closed. Filter the state
            # here, not with `grep -v closed` over the output: that also drops the items
            # whose TITLE says "closed" (it happened).
            fs = []
            for s in lib.opt_list(args, "--state"):
                fs.extend(lib.OPEN_STATES if s == "active" else [s])
            bad = [s for s in fs if s not in lib.STATES]
            if bad:
                print(f"error: invalid state: {', '.join(bad)} (valid: {', '.join(lib.STATES)}, active)")
                sys.exit(1)
            fa = lib.opt_list(args, "--anchor")     # several, comma-separated: those of any of them
            if fa:                                # an old id finds nothing: say where it went, not just «0 items»
                import rename
                for x in fa:
                    to = None if (lib.WIKI / (x.replace(":", "_").replace("/", "_") + ".md")).exists() else rename.renamed_to(x)
                    if to:
                        print(f"warning: {x} was renamed to {to}", file=sys.stderr)
            fd = lib.opt(args, "--domain")
            rows = load_all()
            if fs:
                rows = [r for r in rows if r.get("state") in fs]
            if fa:
                rows = [r for r in rows if set(fa) & set(r.get("anchor") or [])]
            if fd:
                rows = [r for r in rows if r.get("domain") == fd]
            if lib.has_flag(args, "--stale"):      # active and untouched for 60 days (catastro.is_stale)
                import catastro
                rows = [r for r in rows if catastro.is_stale(r)]
            if lib.has_flag(args, "--json"):       # for programs: catastro.export
                import catastro
                import json
                n = lib.opt(args, "--entries") or "0"
                if not n.isdigit():
                    print(f"error: --entries expects a number, not `{n}`")
                    sys.exit(1)
                filters = {k: v for k, v in (("state", fs), ("anchor", fa), ("domain", fd),
                                            ("stale", lib.has_flag(args, "--stale"))) if v}
                print(json.dumps(catastro.export(rows, int(n), filters), ensure_ascii=False, indent=1,
                                 default=str))
                return
            for r in rows:
                anc = ",".join(r.get("anchor") or []) or "—"
                title = r.get("_body", "").splitlines()[0].lstrip("# ") if r.get("_body") else ""
                rid, rst, rk = r.get("id") or "?", r.get("state") or "?", r.get("kind") or "?"
                print(f"  {rid:5} [{rst:9}] {rk:13} {anc:24} {title}")
            print(f"\n{lib.count(len(rows), 'item')}")
        elif cmd == "show":
            # Short by default: the memories of several projects point to `store.py show`, and
            # in full it reached 47 KB. --full gives the previous format (frontmatter and body) plus the journal.
            m = load(args[1])
            if m is None:
                print(f"does not exist: {args[1]}")
                return
            import catastro  # here: catastro imports store
            if not lib.has_flag(args, "--full"):
                sys.stdout.write(catastro.show(args[1]))
                return
            for k in ITEM_ORDER:
                if k in m:
                    print(f"{k}: {lib._dump_scalar(m[k])}")
            print("\n" + m.get("_body", ""))
            journal = catastro.entries(args[1])
            if journal:
                print(f"--- journal: {lib.count(len(journal), 'entry', 'entries')} ---")
                sys.stdout.write("".join(t for _, t in journal))
        elif cmd == "set-state":
            m = set_state(args[1], args[2])
            print(f"{m['id']} → {m['state']}")
            lib.history(f"set-state {m['id']} {m['state']}")
        elif cmd == "set":
            kw = {}
            for fld in ("--domain", "--priority", *("--" + k.replace("_", "-") for k in TRACKED_FIELDS)):
                v = lib.opt(args, fld)
                if v is not None:
                    kw[fld.lstrip("-").replace("-", "_")] = v
            for fld in ("--anchor", "--links"):   # lists: the heart of the model
                if lib.has_flag(args, fld):
                    kw[fld.lstrip("-")] = lib.opt_list(args, fld)
            new_title = lib.opt(args, "--title")
            if not kw and new_title is None:
                print("error: nothing to change (use --title/--domain/--priority/--anchor/--links/"
                      "--circle/--owner/--waiting-on)")
                sys.exit(1)
            m = set_title(args[1], new_title) if new_title is not None else None
            if kw:
                m = set_fields(args[1], **kw)
            assert m is not None
            changes = (["title"] if new_title is not None else []) + list(kw)
            print(f"{m['id']} updated: {', '.join(changes)}")
            lib.history(f"set {m['id']}: {', '.join(changes)}")
        else:
            print(f"unknown command: {cmd}")
            sys.exit(1)
    except (ValueError, KeyError, IndexError, TypeError) as e:
        print(f"error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    _cli()
