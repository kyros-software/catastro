# catastro

**A work registry for agents and people.** What is open, in progress or blocked, on which resource
(a repo, a host, a service, a secret), who has the ball, and an append-only journal of what was
done. A [Claude Code](https://code.claude.com) plugin: a command, a skill and two hooks.

Everything is plain markdown in a folder of your own, with its own git history: you can read it,
grep it and diff it without catastro.

## Install

In Claude Code:

```
/plugin marketplace add kyros-software/plugins
/plugin install catastro@kyros-software
```

Inside Claude Code sessions the `catastro` command is on the `PATH` (the plugin's `bin/`). To use it
from a terminal too, link the script, for example:

```sh
ln -s ~/.claude/plugins/cache/kyros-software/catastro/<version>/scripts/catastro.py ~/.local/bin/catastro
```

The first time, give the store its history:

```sh
catastro history init
```

It needs Python 3.9 or later and git. Nothing else: the standard library only.

## A first item

```sh
catastro resource new repo:website --label "The company website"
catastro new --title "Fix the contact form" --kind task --anchor repo:website
catastro note T001 "Reproduced: the form posts to the old endpoint" --next "Point it to /api/contact"
catastro note T001 "Done; needs review" --waiting-on ana
catastro show T001
```

```
T001 · task · open · medium · repo:website · created 2026-12-09 · touched 2026-12-09
Fix the contact form
next: Point it to /api/contact
waiting on: ana · owner: — · circle: local

--- journal: 2 entries ---
## T001#1 · 2026-12-09 09:50 · session a1b2c3d4 · claude · by ana
Reproduced: the form posts to the old endpoint

## T001#2 · 2026-12-09 09:50 · session a1b2c3d4 · claude · by ana
Done; needs review
waiting_on: - -> ana
```

`catastro plan` says whose turn it is: what waits on you, on your agent, on others, what is blocked
and what has stalled. `catastro -h` lists every command.

## The model

- **Item**: work that crosses sessions. A header (title, kind, state, priority, anchor, next step,
  owner, who it waits on, circle) and a body. One file per item in `items/`.
- **Entry**: a dated, numbered line of the journal (`T001#2`), which can be cited. `catastro note`
  only appends; it never rewrites. What starts and ends within one session is an entry on its parent
  item, not an item of its own.
- **Resource**: a card for a repo, host, service or secret: what it is, how it is reached, how it
  relates to the others. Items are anchored to resources, and the graph (`catastro map`) comes from
  the cards. `catastro rename` gives a resource a new id, and its card, journal, anchors and
  relations follow it; the old id stays in the card as `formerly`.
- **The ball**: the `owner` is always a person; `waiting_on` says whom the item waits on now, a
  person (`ana`) or their agent (`claude@ana`). `circle` separates teams: `local` is built in, and an
  installation declares the rest in the store's `circles` file.

## The hooks

- `SessionStart` puts the live items of the session's project (by its git root) into the context,
  with their next step, capped at 1,500 characters.
- `PreToolUse` is the guard: it blocks writing the store by hand (`cat >>`, `sed -i`, `tee`, Edit,
  Write). Reading stays free. `CATASTRO_GUARD=off` in the session's environment turns it off, for a
  migration.

## What it guarantees, and what it does not

- **The guard is a seat belt, not a lock.** It reads the text of a command before it runs and stops
  the habit of editing the store by hand. It cannot see what a program does: a script that gets the
  store as an argument, a `make` or a `node -e` get through. Each new rule to close a path adds false
  positives, so it does not chase them.
- **What is guaranteed is in the history.** Every command that writes leaves its commit in the
  store's git. A change made without catastro is not mixed into one: before writing, catastro commits
  it apart, as `outside catastro: N files`, and warns. Until then, `catastro plan` says so in its
  header (`with uncommitted changes`).
- **A real barrier can only come from the operating system**, for example Claude Code's
  [sandbox](https://code.claude.com/docs/en/sandboxing) denying writes to the store's path. That would
  deny them to `catastro` itself too, so it would have to be excluded. Not tested here.

## Where the data lives

Outside the plugin, because it describes your hosts and services: `$XDG_DATA_HOME/catastro`
(`~/.local/share/catastro` by default), or `CATASTRO_HOME` if set. Inside: `items/`, `journal/`,
`resources/`, `projects/` and the optional `circles`. `CATASTRO_PERSON` sets whom the entries are
written by (the system user otherwise).

## Tests

```sh
python3 -I -m unittest discover -s tests
```

## License

MIT. Made by [Kyros Software](https://github.com/kyros-software).
