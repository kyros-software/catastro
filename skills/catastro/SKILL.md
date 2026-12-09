---
name: catastro
description: Work registry for agents and humans (the `catastro` command). Use it to see what is open, pending or blocked, to read or record progress on a work item, to open, move or close work, and to read, curate or audit a resource (repo, host, service, secret).
---

# catastro

The work registry shared by agents and people. Everything goes through the `catastro`
command (`catastro -h` prints the whole help on one screen). **The store is not written by
hand**: a guard blocks `cat >>`, `sed -i` or Edit on it, and the history (a local git in the
store) keeps every change.

When a session starts you already have the project's index in context (`SessionStart` hook):
its active items with their next step. In `~`, the summary of the whole store.

## Commands

```sh
catastro show T001                        # short: header, next, start and end, last entries
catastro show T001 --full                 # all of it
catastro note T001 "what happened" --next "the next step"
catastro note T001 - <<'EOF'              # several lines, no fighting with quotes
...
EOF
catastro list --state active --anchor repo:x     # or --domain D, --state blocked, --stale
catastro new --title "..." --kind task|investigation --anchor repo:x --priority high|medium|low
catastro set-state T001 open|in-progress|blocked|paused|closed
catastro set T001 --priority high
catastro note T001 "done; needs your review" --waiting-on ana   # passes the ball in the same entry
catastro set T001 --owner ana --waiting-on claude@ana --circle local
catastro plan                              # your turn, your agent's turn, blocked, stalled
catastro resource repo:x                   # the card, its relations and its journal
catastro history log T001                  # what changed and when
```

## Item or entry?

- **Item**: work that spans sessions (it stays pending, it waits on someone). Created with
  `catastro new`, confirming with the user when there are several.
- **Entry**: what starts and ends within a session. `catastro note <parent item or resource>`.
  If the hotnotch Crewpit is there, the session's work lives there and goes to catastro when
  it closes.
- **Closing**: `catastro note <id> "what is left"` and `catastro set-state <id> closed` (the
  state change goes to the journal and the next step is cleared). If the work found something
  durable, **graduate it**: to the resource's card (`resource curate`) or to memory.

## The ball: who each item is waiting on

- `owner`: always a **person**, never an agent. `waiting_on`: who has to move now, a person
  (`ana`) or their agent (`claude@ana`). They are two different things: the owner does not
  change when the ball is passed.
- When you finish your part and leave something for the person, note it with
  `--waiting-on <person>`. If you carry on in the next session, `--waiting-on claude@<person>`.
  Do not write it inside the text ("Ana: ..."): the field is what `catastro plan` and the
  start index read.
- `circle` (no field: `local`) separates teams: what belongs to one circle does not mix with
  another. The circles besides `local` are declared in the store's `circles` file.
- Every entry carries `· by <person>` (CATASTRO_PERSON, or the system user): on whose behalf
  the agent wrote.

## Resources: the card is the node

Each resource has a card (what it is, how it is accessed, curated state). The graph comes out
of them (`catastro map`, JSON or `--mermaid`).

```sh
catastro resource new service:x --label "..."               # an anchor must have a card
catastro resource curate repo:x - <<'EOF'                    # rewrites the curated card
...
EOF
catastro resource relate host:a hosts service:x --note "in docker"
```

- Curating records up to which journal entry the card covers; `catastro resource <id>` says
  how many entries came after (card behind).
- The relations you add are **declared**. Do not declare resources "just in case": the graph models what exists.
- A resource or a domain that changes its name: `catastro rename repo:old repo:new [--label "..."]`
  (or `catastro rename old new` for a domain), with `--dry-run` first. The card, its journal, the
  anchors and the relations follow; the old id stays in the card's `formerly`, so a folder with the
  old name still finds it. Entries are not rewritten; titles only with `--retitle` (the old name becomes
  the new one, same case). Without it the command lists the titles that still carry the old name.

## Auditing a resource

1. Dossier: `catastro resource <id> --full` and `catastro list --anchor <id> --state active`.
2. Look with judgement. **Only real findings**: "no findings" is a valid result.
   - Hygiene: empty or outdated card on something that matters, very old active items.
   - `host`: documented access, dedicated key? `secret`: age, rotation, where it lives?
     `service`: who consumes it, is it exposed? `repo`: git state; the code in depth, with
     the `security-reviewer` agent. `disk`: is the backup current?
3. Each finding, **confirmed with the user**, goes to an anchored item (`--kind task`), with
   detail and remediation. What needs access to the resource to be confirmed goes as "to
   verify (requires access)". Respect the restrictions stated by the resource's items.

## Telling how everything stands

- `catastro index --dir ~`: in progress and blocked across the store, active by domain, stale.
- Start with what holds things up (blocked), in short prose; do not dump long tables.
- Stale = 60 days untouched (`catastro list --stale`): propose them to the user (close,
  pause, resume). Nothing is deleted.
- Do not invent state: read it from the engine.

## First time

`catastro history init` (local git in the store, no remote). The store lives in
`$XDG_DATA_HOME/catastro` (`~/.local/share/catastro` by default), or in `CATASTRO_HOME`.
