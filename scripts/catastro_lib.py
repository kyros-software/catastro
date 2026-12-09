#!/usr/bin/env python3
"""
catastro_lib — shared base of the engine: store paths and frontmatter parsing.

No external dependencies (stdlib only). Paths are configurable through the environment so the
plugin is portable.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

# ------------------------------- paths -------------------------------
# Configurable through the environment (portability), with a default.

HOME = Path.home()


def _env_path(var: str, default: Path | None) -> Path | None:
    val = os.environ.get(var)
    return Path(val).expanduser() if val else default


# Root of the data store. OUTSIDE the plugin repo: it holds hosts/IPs. By default, the user data
# directory per XDG: same on macOS and Linux, with nothing of whoever wrote it.
_DATA: Path = _env_path("XDG_DATA_HOME", None) or HOME / ".local/share"
STORE: Path = _env_path("CATASTRO_HOME", None) or _DATA / "catastro"
ITEMS = STORE / "items"
WIKI = STORE / "resources"      # resource cards (identifier kept: WIKI)
PROJECTS = STORE / "projects"


# ---------------------------- vocabulary ----------------------------

KINDS = ("task", "review", "investigation", "note")
STATES = ("open", "in-progress", "blocked", "paused", "closed")
OPEN_STATES = ("open", "in-progress", "blocked", "paused")  # everything not closed
PRIORITIES = ("high", "medium", "low")

# Who has the ball. An item lives in a circle (no field: local); its owner is always a
# person; it waits on a person or on a person's agent (`claude@ana`). Keeping the owner apart
# from the ball is what Linear, Asana and GitHub all do.
DEFAULT_CIRCLE = "local"        # the only circle in the code; the rest are declared by the store
CIRCLES_FILE = "circles"             # STORE/circles: one name per line, `#` comments
_PERSON = r"[a-z][a-z0-9_-]*"
RE_PERSON = re.compile(rf"^{_PERSON}$")
RE_WAITING = re.compile(rf"^(?:[a-z][a-z0-9-]*@)?{_PERSON}$")     # person or agent@person


def circles() -> tuple[str, ...]:
    """The valid circles: `local` (built in) plus those declared in STORE/circles."""
    out = [DEFAULT_CIRCLE]
    f = STORE / CIRCLES_FILE
    if f.is_file():
        for line in f.read_text(encoding="utf-8").splitlines():
            name = line.split("#", 1)[0].strip().lower()
            if name and name not in out:
                out.append(name)
    return tuple(out)


def count(n: int, singular: str, plural: str | None = None) -> str:
    """"1 item", "2 items": a number with its word, so the output never says "1 items"."""
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def person() -> str:
    """The person on whose behalf things are written: CATASTRO_PERSON, or the system user."""
    import getpass
    p = (os.environ.get("CATASTRO_PERSON") or getpass.getuser()).strip().lower()
    return p if RE_PERSON.match(p) else "unknown"


def validate_field(name: str, value: str) -> str:
    """Normalise and validate circle/owner/waiting_on. "" or "-" clear the field (returns "")."""
    v = (value or "").strip().lower()
    if v in ("", "-"):
        if name == "circle":
            raise ValueError("the circle cannot be cleared: with no field it is already `local`")
        return ""
    if name == "circle" and v not in circles():
        raise ValueError(f"invalid circle: {v} (valid: {', '.join(circles())})")
    if name == "owner" and not RE_PERSON.match(v):
        raise ValueError(f"invalid owner: {v} (a person, like `ana`; never an agent)")
    if name == "waiting_on" and not RE_WAITING.match(v):
        raise ValueError(f"invalid waiting_on: {v} (a person, `ana`, or their agent, `claude@ana`)")
    return v


def ensure_dirs() -> None:
    """Create the store layout if missing. Idempotent."""
    for d in (ITEMS, WIKI, PROJECTS):
        d.mkdir(parents=True, exist_ok=True)


# ----------------------------- history -----------------------------
# The store has its own git, local and with no remote (it holds hosts and IPs): every write by the
# engine leaves a commit, and curating a card (rewriting it) does not lose the previous version. Without .git, nothing.

def _git(*args, check=False):
    import subprocess
    return subprocess.run(["git", "-C", str(STORE), *args], capture_output=True, text=True,
                          timeout=10, check=check)


def history_init() -> str:
    """git init of the store with local identity and signing; index.json left out (it is derived)."""
    if (STORE / ".git").is_dir():
        return "history already existed"
    ensure_dirs()                       # the first command of a fresh install: the store is not there yet
    _git("init", "-q", check=True)
    for k, v in (("user.name", "catastro"), ("user.email", "catastro@localhost"),
                 ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
        _git("config", k, v, check=True)
    (STORE / ".gitignore").write_text("index.json\n*.tmp\n.DS_Store\n", encoding="utf-8")
    _git("add", "-A", check=True)
    _git("commit", "-q", "-m", "history: initial state of the store", check=True)
    return "history created"


def commit_outside_changes() -> str | None:
    """Before writing: whatever changed in the store without going through catastro (by hand, a
    script, the guard switched off) goes to its own commit, and a warning is printed. Without this,
    the next command's commit swallowed it under its own name («note T1#2») and the history credited
    the change to someone who did not make it. The guard only stops the habit; this is what the
    history guarantees. Returns the commit."""
    if not (STORE / ".git").is_dir():
        return None
    import sys
    try:
        r = _git("status", "--porcelain")
        files = [l[3:] for l in r.stdout.splitlines() if l.strip()]
        if r.returncode != 0 or not files:
            return None
        _git("add", "-A")
        n = len(files)
        c = _git("commit", "-q", "-m", f"outside catastro: {count(n, 'file')} changed without going through catastro\n\n"
                 + "\n".join(files[:50]) + ("\n..." if n > 50 else ""))
        if c.returncode != 0:
            raise RuntimeError(c.stderr.strip()[:200])
        commit = _git("rev-parse", "--short", "HEAD").stdout.strip()
        print(f"warning: {count(n, 'file')} in the store changed outside catastro; committed apart as {commit}: "
              + ", ".join(files[:5]) + (", ..." if n > 5 else ""), file=sys.stderr)
        return commit
    except Exception as e:  # noqa: BLE001 — warn, never take the command down
        print(f"warning: store history: {e}", file=sys.stderr)
        return None


def history(message: str) -> None:
    """Commit whatever changed. Never fails the command that wrote: if git fails, it warns."""
    if not (STORE / ".git").is_dir():
        return
    try:
        _git("add", "-A")
        r = _git("commit", "-q", "-m", message)
        if r.returncode not in (0, 1):        # 1 = nothing to commit
            print(f"warning: store history: {r.stderr.strip()[:200]}", file=__import__("sys").stderr)
    except Exception as e:  # noqa: BLE001
        print(f"warning: store history: {e}", file=__import__("sys").stderr)


def atomic_write(path, text: str) -> None:
    """Atomic write (tmp + os.replace). For critical files such as the user's MEMORY.md: a crash
    halfway through writing does not leave it truncated."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# --------------------------- frontmatter ----------------------------
# Mini YAML parser limited to what we use: scalars (str) and inline lists [a, b, c]. Enough for
# the items; no PyYAML. It does not support nested YAML on purpose: if that is ever needed, it
# changes here and only here.


def _parse_scalar(raw: str):
    """Convert a scalar value: inline list (robust JSON, with a fallback to the old unquoted
    format), empty, or an unquoted string."""
    s = raw.strip()
    if s.startswith("[") and s.endswith("]"):
        try:
            val = json.loads(s)             # robust: ["a,b", "c"] (commas, quotes)
            if isinstance(val, list):
                return [str(x) for x in val]
        except Exception:
            pass
        inner = s[1:-1].strip()             # compat: old unquoted [a, b] format
        if not inner:
            return []
        return [x.strip().strip("\"'") for x in inner.split(",") if x.strip()]
    if s in ("", "~", "null"):
        return ""
    return s.strip("\"'")


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Return (meta, body). Without valid frontmatter, meta={} and body=text."""
    if not text.startswith("---"):
        return {}, text
    lines = text.split("\n")
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, text
    meta: dict = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        meta[key.strip()] = _parse_scalar(val)
    body = "\n".join(lines[end + 1:])
    return meta, body.lstrip("\n")


def _dump_scalar(val) -> str:
    # a value takes ONE frontmatter line: never let line breaks through
    # (they would close the block too early).
    def _clean(x) -> str:
        return str(x).replace("\n", " ").replace("\r", " ")

    if isinstance(val, (list, tuple)):
        # JSON for inline lists: survives commas, quotes and escapes. Read by
        # _parse_scalar, which also accepts the old unquoted format (compat).
        return json.dumps([_clean(x) for x in val], ensure_ascii=False)
    return _clean(val)


def dump_frontmatter(meta: dict, body: str, order: list[str] | None = None) -> str:
    """Serialise meta+body to markdown text with frontmatter. `order` fixes the key order."""
    keys = order or list(meta.keys())
    # append any key not listed in order, without losing it
    keys = keys + [k for k in meta if k not in keys]
    out = ["---"]
    for k in keys:
        if k in meta:
            out.append(f"{k}: {_dump_scalar(meta[k])}")
    out.append("---")
    out.append("")
    out.append(body.rstrip("\n"))
    out.append("")
    return "\n".join(out)


def slugify(text: str, maxlen: int = 40) -> str:
    """Simple kebab-case slug for file names (ASCII, common accents stripped)."""
    import unicodedata
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    out = []
    for ch in norm.lower():
        if ch.isalnum():
            out.append(ch)
        elif ch in " -_/":
            out.append("-")
    slug = "".join(out)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")[:maxlen] or "item"


# ------------------------- CLI parsing (shared) -------------------------
# A single flag parser for all the engine's scripts (formerly duplicated).

def opt(args: list[str], name: str, default=None):
    """Value of the `--name` flag in argv, or `default`. Robust: if the flag comes without a
    value (last in the list, or followed by another flag), return `default` instead of
    consuming the next flag as if it were its value."""
    if name in args:
        i = args.index(name)
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            return args[i + 1]
    return default


def has_flag(args: list[str], name: str) -> bool:
    """Is the boolean flag `--name` present?"""
    return name in args


def opt_list(args: list[str], name: str) -> list[str]:
    """Flag `--name` parsed as a comma-separated list; [] if absent/empty."""
    raw = opt(args, name)
    return [x.strip() for x in raw.split(",") if x.strip()] if raw else []
