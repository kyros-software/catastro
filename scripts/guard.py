#!/usr/bin/env python3
"""
guard - PreToolUse hook: the catastro store is not written by hand.

Blocks (deny: always, also in bypass mode) an agent writing to items/, resources/, journal/,
projects/ or index.json of the store, with Write/Edit or from the shell. Reading stays free:
`grep -r x <store>/items 2>/dev/null` or `cp <store>/items/T1.md /tmp/` pass.

From the shell it looks at WHERE it writes, not at whether there is a `>` somewhere:
- it splits the command into pieces (`;` `&&` `||` `|` and newlines) and follows `cd` and simple
  assignments (`I=~/.../items; cat >> $I/T1.md`);
- target of each redirection, of `tee`, of `sed -i`/`perl -i`, the last argument of `cp`/`mv`/
  `ln`/`install`, and all of those of `rm`/`rmdir`/`truncate`/`touch`;
- a heredoc feeding an interpreter (python, node, perl, ruby, sh) is CODE: if it names the
  store and opens for writing, it is blocked; the one of `cat` or `catastro note -` is text and
  does not count;
- `python3 -c "..."` is treated like an interpreter heredoc.

Valve: CATASTRO_GUARD=off in the environment of the Claude session (for a migration). The agent
cannot enable it from its command: the hook sees Claude's environment, not the command's.

Input: the hook JSON on stdin. Output: JSON with permissionDecision=deny, or nothing.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import catastro_lib as lib  # noqa: E402

PARTS = ("items", "resources", "journal", "projects", "index.json")
REASON = ("The catastro store is not written by hand. To record progress: "
         "`catastro note <id|resource> \"text\"` (or `-` and a heredoc); to read: `catastro show <id>`; "
         "to create or move: `catastro new|set-state|set` (they go through store.py).")

INTERPRETERS = re.compile(r"^(python[0-9.]*|node|perl|ruby|sh|bash|zsh|osascript)$")
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n(.*?)\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
_OPENS_FOR_WRITE = re.compile(r"open\([^)]*['\"][wax]b?\+?['\"]|write_text|write_bytes|os\.replace|shutil\.(move|copy)"
                           r"|os\.remove|unlink\(|writeFileSync|appendFileSync|File\.write")
_REDIR = re.compile(r"(?<![<>&\d])(\d?)(>>?|&>)\s*(?!&)([^\s;&|<>()]+)")


def _root() -> str:
    return os.path.realpath(str(lib.STORE))


def _in_store(path: str) -> bool:
    if not path or path.startswith("/dev/"):
        return False
    real = os.path.realpath(os.path.expanduser(path))
    root = _root()
    if not real.startswith(root + os.sep):
        return False
    return real[len(root) + 1:].split(os.sep, 1)[0] in PARTS


def _names_store(text: str) -> bool:
    """Does the store appear (in any form) in a text that cannot be analysed (code)?"""
    root = str(lib.STORE).rstrip("/")
    home = os.path.expanduser("~")
    forms = [root, _root()]
    if root.startswith(home + "/"):
        rest = root[len(home) + 1:]
        forms += [f"~/{rest}", f"$HOME/{rest}", f"${{HOME}}/{rest}", rest]
    return any(f in text for f in forms) or bool(re.search(r"catastro/(items|resources|journal)\b", text))


def _resolve(token: str, cwd: str, vars_: dict) -> str:
    t = re.sub(r"\$\{?(\w+)\}?", lambda m: vars_.get(m.group(1), os.environ.get(m.group(1), m.group(0))), token)
    t = os.path.expanduser(t)
    return t if os.path.isabs(t) else os.path.join(cwd or "/", t)


def _pieces(cmd: str) -> list[str]:
    """Split on `;` `&&` `||` `|` and line breaks, but not inside quotes (`sed 's|a|b|'`)."""
    pieces, current, quote, i, depth = [], [], "", 0, 0
    while i < len(cmd):
        c = cmd[i]
        if not quote and c == "$" and cmd[i + 1:i + 2] == "(":
            depth += 1; current.append("$("); i += 2; continue
        if not quote and depth and c == ")":
            depth -= 1; current.append(c); i += 1; continue
        if depth and not quote and c not in "'\"":  # inside $( … ): do not cut
            current.append(c); i += 1; continue
        if quote:
            if c == quote:
                quote = ""
            elif c == "\\" and quote == '"' and i + 1 < len(cmd):
                current.append(c); i += 1; c = cmd[i]
            current.append(c)
        elif c in "'\"":
            quote = c; current.append(c)
        elif c == "\\" and i + 1 < len(cmd):
            current.append(c + cmd[i + 1]); i += 1
        elif not depth and (c in ";|\n" or (c == "&" and cmd[i + 1:i + 2] == "&")):
            pieces.append("".join(current)); current = []
            if cmd[i + 1:i + 2] in ("|", "&") and c in "|&":
                i += 1
        else:
            current.append(c)
        i += 1
    pieces.append("".join(current))
    return [t.strip() for t in pieces if t.strip()]


def _command_touches_store(cmd: str, cwd: str) -> bool:
    # 1) heredocs: an interpreter's is code; the others are text (removed)
    full_cmd = _HEREDOC.sub(lambda m: m.group(0) if re.search(INTERPRETERS.pattern.strip("^$").join([r"\b(", r")\b"]),
                                                                  cmd[:m.start()].rsplit("\n", 1)[-1]) else "<<", cmd)

    def _heredoc(m: re.Match) -> str:
        before = cmd[:m.start()].rsplit("\n", 1)[-1]
        words = re.findall(r"[\w./-]+", before)
        # the code writes, and the store shows up in the code, in its arguments (`python3 - "$W"`,
        # W=…/resources/x.md) or it is the working directory
        if any(INTERPRETERS.match(os.path.basename(w)) for w in words) and _OPENS_FOR_WRITE.search(m.group(4)) \
                and (_names_store(full_cmd) or _in_store(os.path.join(cwd or "/", "x"))):
            raise _Block
        return "<<" + m.group(2) + m.group(3)
    try:
        cmd = _HEREDOC.sub(_heredoc, cmd)
    except _Block:
        return True

    names_store = any(f"/{p}" in t or t.endswith(p) for t in [cmd] for p in PARTS) and _names_store(cmd)
    vars_: dict = {}
    for piece in _pieces(cmd):
        # 2) assignments: I=~/…/items, and F=$(ls $I/T007-*.md) or F=~/…/items/$(ls …)
        a = re.fullmatch(r"(\w+)=(.+)", piece.strip(), re.S)
        if a and (" " not in a.group(2) or a.group(2).lstrip("'\"").startswith("$(") or "$(" in a.group(2).split(" ")[0]):
            value = a.group(2).strip("'\"")
            if value.startswith("(") and value.endswith(")"):     # zsh/bash array: the first one
                value = (value[1:-1].split() or [""])[0].strip("'\"")
            if "$(" in value:
                # the target is not known until it runs: the first store path it names will do,
                # or the output of `store.py new`/`catastro new`, or a variable that already is the store's
                flat = re.sub(r"\$\{?(\w+)\}?", lambda m: vars_.get(m.group(1), m.group(0)), value)
                cand = [_resolve(t.rstrip("/") + "/x", cwd, vars_) for t in re.findall(r"[~/$][^\s'\"()|;]*", flat)]
                found = next((c for c in cand if _in_store(c)), None)
                if found is None and re.search(r"(store\.py[\"']?|catastro)\s+new\b", value):
                    found = os.path.join(_root(), "items", "x")
                vars_[a.group(1)] = found or value
            else:
                vars_[a.group(1)] = _resolve(value, cwd, vars_)
            continue
        # 3) redirections: the target. If it cannot be known (loop variable, `$f[1]`,
        #    `$(ls …)`) and the command names the store, it is blocked: better an explained false positive.
        for m in _REDIR.finditer(piece):
            dest = _resolve(m.group(3).strip("'\""), cwd, vars_)
            if _in_store(dest):
                return True
            if "$" in dest and names_store:
                return True
        try:
            argv = shlex.split(_REDIR.sub(" ", piece))
        except ValueError:
            argv = _REDIR.sub(" ", piece).split()
        while argv and (re.fullmatch(r"\w+=\S*", argv[0]) or argv[0] in ("sudo", "command", "env", "exec", "nohup", "time")):
            argv = argv[1:]
        if not argv:
            continue
        program, args = os.path.basename(argv[0]), argv[1:]
        paths = [a for a in args if not a.startswith("-")]
        if program == "cd":
            cwd = _resolve(paths[0] if paths else "~", cwd, vars_)
            continue
        if INTERPRETERS.match(program) and "-c" in args:
            code = " ".join(args)
            if _names_store(code) and _OPENS_FOR_WRITE.search(code):
                return True
            continue
        dests: list[str] = []
        if program in ("tee", "rm", "rmdir", "truncate", "touch", "unlink", "shred"):
            dests = paths
        elif program in ("sed", "perl") and any(a.startswith("-i") or re.fullmatch(r"-[a-zA-Z]*i[a-zA-Z]*", a) for a in args):
            dests = paths
        elif program in ("cp", "mv", "ln", "install", "rsync") and paths:
            dests = paths[-1:]
        elif program == "dd":
            dests = [a[3:] for a in args if a.startswith("of=")]
        if any(_in_store(_resolve(d, cwd, vars_)) for d in dests):
            return True
    return False


class _Block(Exception):
    pass


def decide(event: dict) -> str | None:
    """The reason for blocking, or None if it passes."""
    if os.environ.get("CATASTRO_GUARD") == "off":
        return None
    tool = event.get("tool_name", "")
    data = event.get("tool_input") or {}
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = data.get("file_path") or data.get("notebook_path") or ""
        return REASON if _in_store(path) else None
    if tool == "Bash":
        return REASON if _command_touches_store(data.get("command", ""), event.get("cwd", "")) else None
    return None


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return                          # with no readable input nothing is blocked
    reason = decide(event)
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                 "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}))


if __name__ == "__main__":
    main()
