# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/); semantic versioning.

## [Unreleased]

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
