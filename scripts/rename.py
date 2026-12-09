#!/usr/bin/env python3
"""
rename - give a resource or a domain a new name, everywhere the store points to it.

A resource (`type:name`): the card and its journal move to the new id; the anchors of every item
and the relations of every other card follow; the card keeps the old id in `formerly`, so a
session opened in a folder that still has the old name finds it, and `show` of the old id says
where it went. The journal is not rewritten: its old entries keep their header (they are history)
and the numbering goes on. The rename leaves its own entry in the resource's journal.

A domain (a bare name): the `domain` field of every item that has it.

Free text (bodies, entries, next steps) is not touched: it says what was true when it was
written. Titles neither, unless `--retitle`: then the old name becomes the new one in the titles
of the items the rename touched (same case: hotnotch, Hotnotch, HOTNOTCH), each with its
«title:» entry, as `catastro set --title` does. Without it, the command lists those titles.

Items keep their `updated`: a rename does not touch the work, and moving it would wake up every
stale item at once.
"""
from __future__ import annotations

import re

import catastro
import catastro_lib as lib
import store

RE_RESOURCE = re.compile(r"[a-z_]+:[\w.@/-]+")
RE_DOMAIN = re.compile(r"[\w.-]+")


def _cards() -> list:
    return sorted(lib.WIKI.glob("*.md")) if lib.WIKI.is_dir() else []


def formerly() -> dict[str, str]:
    """{old id: current id}, from the `formerly` of every card."""
    out = {}
    for f in _cards():
        meta, _ = lib.parse_frontmatter(f.read_text(encoding="utf-8"))
        for old in meta.get("formerly") or []:
            if meta.get("node"):
                out[old] = meta["node"]
    return out


def renamed_to(rid: str) -> str | None:
    """The current id of a resource that used to be called `rid`, or None."""
    return formerly().get(rid)


def _old_name(target: str) -> str:
    return target.split(":", 1)[-1].lower()


def _titles_with(name: str, items: list[dict]) -> list[str]:
    return [m["id"] for m in items if _name_re(name).search(catastro._title(m.get("_body", "")))]


def _name_re(name: str):
    return re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])", re.I)


def _same_case(found: str, new: str) -> str:
    if found.isupper():
        return new.upper()
    if found[:1].isupper():
        return new[:1].upper() + new[1:]
    return new


def retitle(ids: list[str], old: str, new: str) -> list[str]:
    """The old name becomes the new one in these items' titles, keeping its case. Returns the ids."""
    pat = _name_re(old)
    done = []
    for iid in ids:
        title = catastro._title(store.load(iid).get("_body", ""))
        changed = pat.sub(lambda m: _same_case(m.group(0), new), title)
        if changed != title:
            store.set_title(iid, changed)
            done.append(iid)
    return done


def resource(old: str, new: str, label: str | None = None, dry_run: bool = False,
             titles: bool = False) -> dict:
    if old == new:
        raise ValueError("the old and the new id are the same")
    if not RE_RESOURCE.fullmatch(new):
        raise ValueError(f"invalid resource id: {new} (type:name, e.g. repo:website)")
    if not catastro.resource_exists(old):
        hint = renamed_to(old)
        raise KeyError(f"resource {old} does not exist" + (f" (it was renamed to {hint})" if hint else ""))
    if catastro.resource_exists(new):
        raise ValueError(f"{new} already has a card: renaming onto it would merge two resources")
    if catastro.journal_path(new).exists():
        raise ValueError(f"{new} has no card but has a journal ({catastro.journal_path(new)}): look at it first")

    items = [m for m in store.load_all() if old in (m.get("anchor") or [])]
    cards = []                                   # other cards with a relation to `old`
    for f in _cards():
        meta, body = lib.parse_frontmatter(f.read_text(encoding="utf-8"))
        if meta.get("node") == old:
            continue
        rels = meta.get("relations") or []
        if any(r.split(" · ", 1)[0].partition(">")[2] == old for r in rels):
            cards.append((f, meta, body))
    plan = {"from": old, "to": new, "items": [m["id"] for m in items],
            "relations": [m.get("node") or cf.stem for cf, m, _ in cards],
            "titles": _titles_with(_old_name(old), items)}
    if dry_run:
        return plan

    # the card: new id, the old one in `formerly`, the watermark under the new id
    meta, body = catastro._read_card(old)
    old_label = meta.get("label") or ""
    meta["node"] = new
    if meta.get("type") == old.split(":", 1)[0]:          # the type came from the id: it follows it
        meta["type"] = new.split(":", 1)[0]
    meta["formerly"] = [x for x in (meta.get("formerly") or []) if x != new] + [old]
    mark = str(meta.get("covered_until") or "")
    if mark.startswith(old + "#"):
        meta["covered_until"] = new + mark[len(old):]
    if label:
        meta["label"] = label
        lines = body.splitlines()
        if lines and lines[0].strip() == f"# {old_label}":
            lines[0] = f"# {label}"
            body = "\n".join(lines) + "\n"
    lib.atomic_write(catastro.card_path(new), lib.dump_frontmatter(meta, body, catastro.CARD_ORDER))
    catastro.card_path(old).unlink()

    # the journal moves whole (it is not rewritten)
    jold, jnew = catastro.journal_path(old), catastro.journal_path(new)
    if jold.exists():
        jnew.parent.mkdir(parents=True, exist_ok=True)
        jold.rename(jnew)

    for m in items:                               # without touching `updated` (see the docstring)
        m["anchor"] = [new if a == old else a for a in m["anchor"]]
        m["anchor"] = list(dict.fromkeys(m["anchor"]))
        store._write(m)

    for f, cmeta, cbody in cards:                 # nor the `updated` of the other cards: not curated
        rels = []
        for r in cmeta.get("relations") or []:
            edge, sep, rnote = r.partition(" · ")
            rtype, _, target = edge.partition(">")
            rels.append(f"{rtype}>{new if target == old else target}{sep}{rnote}")
        cmeta["relations"] = rels
        lib.atomic_write(f, lib.dump_frontmatter(cmeta, cbody, catastro.CARD_ORDER))

    catastro.note(new, f"renamed: {old} -> {new}" + (f"\nlabel: {old_label} -> {label}" if label else "")
                  + f"\n{lib.count(len(items), 'item anchor')}, {lib.count(len(cards), 'relation')} from other cards")
    if titles:
        plan["retitled"] = retitle(plan["titles"], _old_name(old), _old_name(new))
    return plan


def domain(old: str, new: str, dry_run: bool = False, titles: bool = False) -> dict:
    if old == new:
        raise ValueError("the old and the new domain are the same")
    if not RE_DOMAIN.fullmatch(new):
        raise ValueError(f"invalid domain: {new} (letters, digits, `.`, `_` and `-`)")
    every = store.load_all()
    items = [m for m in every if m.get("domain") == old]
    if not items:
        raise KeyError(f"no item has the domain {old}")
    if any(m.get("domain") == new for m in every):
        raise ValueError(f"the domain {new} is already in use: renaming onto it would merge two domains")
    plan = {"from": old, "to": new, "items": [m["id"] for m in items],
            "titles": _titles_with(old.lower(), items)}
    if dry_run:
        return plan
    for m in items:
        m["domain"] = new
        store._write(m)
    if titles:
        plan["retitled"] = retitle(plan["titles"], old.lower(), new.lower())
    return plan


def text(plan: dict, dry_run: bool) -> str:
    verb = "would rename" if dry_run else "renamed"
    out = [f"{verb} {plan['from']} -> {plan['to']}: {lib.count(len(plan['items']), 'item')}"
           + (f", {lib.count(len(plan['relations']), 'relation')} from other cards ({', '.join(plan['relations'])})"
              if plan.get("relations") else "")]
    if plan.get("retitled") is not None:
        out.append(f"{lib.count(len(plan['retitled']), 'title')} retitled")
    elif plan["titles"]:
        shown = ", ".join(plan["titles"][:12]) + (", ..." if len(plan["titles"]) > 12 else "")
        out.append(f"{lib.count(len(plan['titles']), 'title')} still say «{_old_name(plan['from'])}» "
                   f"(not changed: --retitle, or catastro set <id> --title): {shown}")
    return "\n".join(out) + "\n"
