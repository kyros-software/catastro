# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/); semantic versioning.

## [0.1.2] — 2026-12-09

### Added
- `catastro rename <old> <new>`: a resource (`type:name`) or a domain (a bare name) changes its
  name. For a resource, the card and its journal move, the anchors of every item and the relations
  of every other card follow, and the card keeps the old id in `formerly`: `show`, `note`, `new`,
  `relate` and `list --anchor` on the old id say where it went, and a session in a folder that still
  has the old name finds the resource. The journal is not rewritten and items keep their `updated`.
  `--dry-run` shows what would change; `--label` renames the card's label too; `--retitle` changes
  the old name in the titles of the items it touched, keeping its case, each with its journal entry.

## [0.1.1] — 2026-12-09

### Fixed
- `catastro history init` failed on a fresh install, when the store folder did not exist yet. It
  creates it now.

## [0.1.0] — 2026-12-09

### Added
- First public release, under Kyros Software: the `catastro` command (items, journal, resources,
  the ball, `plan`, `map`, the store's own git history), the skill, the `SessionStart` index and the
  `PreToolUse` guard.
- `bin/catastro`, so the command is on the `PATH` of Claude Code sessions.
