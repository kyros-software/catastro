#!/usr/bin/env python3
"""
Test suite for the catastro engine (stdlib unittest, no deps).

It is the safety NET for refactoring: it captures the current behaviour and, in particular,
the regressions of the 9 review fixes (marked [Rn]/[Cn]).

It isolates state: it monkeypatches the catastro_lib paths to a tmpdir per test, so it NEVER
touches the real store.

Run:  python3 -m unittest discover -s tests   (or:  python3 -m pytest tests/)
"""
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = str(Path(__file__).resolve().parents[1] / "scripts")
sys.path.insert(0, SCRIPTS)

import catastro_lib as lib  # noqa: E402
import store  # noqa: E402



class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="catastro-test-"))
        # redirect ALL the engine paths to the tmpdir
        lib.STORE = self.tmp / "store"
        lib.ITEMS = lib.STORE / "items"
        lib.WIKI = lib.STORE / "resources"
        lib.PROJECTS = lib.STORE / "projects"
        lib.ensure_dirs()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestFrontmatter(Base):
    def test_basic_roundtrip(self):
        meta = {"id": "T001", "anchor": ["host:foo", "secret:k"], "domain": "d"}
        text = lib.dump_frontmatter(meta, "body")
        m2, body = lib.parse_frontmatter(text)
        self.assertEqual(m2["id"], "T001")
        self.assertEqual(m2["anchor"], ["host:foo", "secret:k"])
        self.assertEqual(body.strip(), "body")

    def test_empty_list(self):
        text = lib.dump_frontmatter({"links": []}, "b")
        m, _ = lib.parse_frontmatter(text)
        self.assertEqual(m["links"], [])

    def test_value_with_colon(self):
        # anchors contain ':' — partition on the first one, do not split further
        m, _ = lib.parse_frontmatter("---\nanchor: [host:foo]\n---\nb")
        self.assertEqual(m["anchor"], ["host:foo"])

    def test_body_with_triple_dash(self):
        text = lib.dump_frontmatter({"id": "T1"}, "before\n---\nafter")
        m, body = lib.parse_frontmatter(text)
        self.assertEqual(m["id"], "T1")
        self.assertIn("after", body)

    def test_escaped_newline_R1(self):
        # [R1] a \n in a value must NOT break the frontmatter
        text = lib.dump_frontmatter({"domain": "a\n---\nevil: x"}, "b")
        m, _ = lib.parse_frontmatter(text)
        self.assertIn("domain", m)
        self.assertNotIn("evil", m)  # no new key was injected

    def test_keys_outside_order_preserved(self):
        text = lib.dump_frontmatter({"id": "T1", "extra": "v"}, "b", ["id"])
        m, _ = lib.parse_frontmatter(text)
        self.assertEqual(m["extra"], "v")

    def test_list_with_comma_R2(self):
        # [Phase 3/R2] an element with a comma survives the round-trip (JSON)
        meta = {"links": ["http://a.com/x?p=1,2", "mem:foo"]}
        m, _ = lib.parse_frontmatter(lib.dump_frontmatter(meta, "b"))
        self.assertEqual(m["links"], ["http://a.com/x?p=1,2", "mem:foo"])

    def test_list_old_format_compat(self):
        # backward compatibility: items/cards already written in the unquoted format
        m, _ = lib.parse_frontmatter("---\nanchor: [host:foo, repo:bar]\n---\nb")
        self.assertEqual(m["anchor"], ["host:foo", "repo:bar"])

    def test_frontmatter_without_closing_does_not_crash(self):
        m, body = lib.parse_frontmatter("---\nkey: v\nblock never closed")
        self.assertIsInstance(m, dict)  # degrades cleanly, no exception


class TestSlugify(Base):
    def test_basic(self):
        self.assertEqual(lib.slugify("Hello World"), "hello-world")

    def test_empty_gives_item(self):
        self.assertEqual(lib.slugify("!!!"), "item")
        self.assertEqual(lib.slugify(""), "item")


class TestStore(Base):
    def test_next_id_incremental(self):
        self.assertEqual(store.next_id(), "T001")
        store.create("task", "one")
        self.assertEqual(store.next_id(), "T002")

    def test_next_id_monotonic_after_deletion(self):
        # deleting the highest-numbered item must NOT reuse its id: a link to it
        # would keep pointing at the wrong file.
        store.create("task", "one")          # T001
        m2 = store.create("task", "two")     # T002
        m2["_file"].unlink()                 # delete the highest-numbered one
        self.assertEqual(store.next_id(), "T003")   # T002 is not reused
        self.assertEqual(store.create("task", "three")["id"], "T003")

    def test_next_id_lost_seq_does_not_go_down(self):
        # if .seq is lost, next_id never issues below what is on disk.
        store.create("task", "one")          # T001
        store.create("task", "two")          # T002
        store._seq_file().unlink()           # lose the counter
        self.assertEqual(store.next_id(), "T003")

    def test_create_and_load(self):
        m = store.create("review", "Review X", anchor=["host:foo"], domain="d")
        got = store.load(m["id"])
        self.assertEqual(got["kind"], "review")
        self.assertEqual(got["anchor"], ["host:foo"])
        self.assertEqual(got["state"], "open")

    def test_set_state(self):
        m = store.create("task", "x")
        store.set_state(m["id"], "blocked")
        self.assertEqual(store.load(m["id"])["state"], "blocked")

    def test_set_state_invalid(self):
        m = store.create("task", "x")
        with self.assertRaises(ValueError):
            store.set_state(m["id"], "nonexistent")

    def test_set_fields_anchor_C3(self):
        # [C3] anchor can really be changed
        m = store.create("task", "x")
        store.set_fields(m["id"], anchor=["service:s"])
        self.assertEqual(store.load(m["id"])["anchor"], ["service:s"])

    def test_create_invalid_kind(self):
        with self.assertRaises(ValueError):
            store.create("doesnotexist", "x")

    def test_load_nonexistent(self):
        self.assertIsNone(store.load("T999"))

    def test_load_all_skips_corrupt(self):
        # [Phase 3] an unreadable file must not bring load_all down
        store.create("task", "good")
        (lib.ITEMS / "T005-corrupt.md").write_bytes(b"\xff\xfe\x00 no utf-8")
        items = store.load_all()  # must not raise
        self.assertTrue(any(i.get("id") for i in items))


class TestStoreCli(Base):
    def _cli(self, *argv):
        import contextlib
        import io
        out = io.StringIO()
        old = sys.argv
        sys.argv = ["store.py", *argv]
        try:
            with contextlib.redirect_stdout(out):
                try:
                    store._cli()
                except SystemExit as e:
                    return out.getvalue(), e.code
        finally:
            sys.argv = old
        return out.getvalue(), 0

    def test_help_after_the_command_creates_no_item(self):
        # `new --help` used to create an item «(untitled)»: --help was only looked at in argv[0].
        out, _ = self._cli("new", "--help")
        self.assertEqual(store.load_all(), [])
        self.assertIn("store.py new", out)

    def test_new_without_title_fails_and_creates_nothing(self):
        out, code = self._cli("new", "--kind", "task")
        self.assertEqual(code, 1)
        self.assertIn("--title", out)
        self.assertEqual(store.load_all(), [])

    def test_new_with_title_creates(self):
        _, code = self._cli("new", "--title", "one")
        self.assertEqual(code, 0)
        self.assertEqual(len(store.load_all()), 1)

    def test_list_active_ignores_the_title(self):
        # `grep -v closed` over the output dropped T009: its title says «closed session».
        alive = store.create("task", "told by a closed session")
        done_item = store.create("task", "another")
        store.set_state(done_item["id"], "closed")
        out, code = self._cli("list", "--state", "active")
        self.assertEqual(code, 0)
        self.assertIn(alive["id"], out)
        self.assertNotIn(done_item["id"], out)

    def test_list_several_states(self):
        a = store.create("task", "a")
        b = store.create("task", "b")
        store.set_state(b["id"], "paused")
        c = store.create("task", "c")
        store.set_state(c["id"], "closed")
        out, _ = self._cli("list", "--state", "open,paused")
        self.assertIn(a["id"], out)
        self.assertIn(b["id"], out)
        self.assertNotIn(c["id"], out)

    def test_list_invalid_state_fails(self):
        out, code = self._cli("list", "--state", "opens")
        self.assertEqual(code, 1)
        self.assertIn("invalid", out)





class TestCliHelpers(Base):
    def test_opt(self):
        self.assertEqual(lib.opt(["--k", "v"], "--k"), "v")
        self.assertEqual(lib.opt(["x"], "--k", "def"), "def")

    def test_opt_flag_without_value_does_not_crash(self):
        # [Phase 2/robustness] flag --k last, without value -> default, no IndexError
        self.assertIsNone(lib.opt(["--k"], "--k"))
        self.assertEqual(lib.opt(["--k"], "--k", "d"), "d")

    def test_has_flag(self):
        self.assertTrue(lib.has_flag(["--dry-run"], "--dry-run"))
        self.assertFalse(lib.has_flag([], "--dry-run"))

    def test_opt_list(self):
        self.assertEqual(lib.opt_list(["--a", "x,y, z"], "--a"), ["x", "y", "z"])
        self.assertEqual(lib.opt_list([], "--a"), [])
        self.assertEqual(lib.opt_list(["--a", ""], "--a"), [])


class TestCircles(Base):
    """Circles are store configuration (STORE/circles); the code only brings `local`."""

    def test_no_file_only_local(self):
        self.assertEqual(lib.circles(), ("local",))
        self.assertEqual(lib.validate_field("circle", "local"), "local")
        with self.assertRaises(ValueError):
            lib.validate_field("circle", "acme")

    def test_the_file_declares_circles(self):
        (lib.STORE / "circles").write_text("# of this installation\nacme\n\nDiagram  # with comment\n",
                                           encoding="utf-8")
        self.assertEqual(lib.circles(), ("local", "acme", "diagram"))
        self.assertEqual(lib.validate_field("circle", "acme"), "acme")
        self.assertEqual(store.create("task", "x", circle="acme")["circle"], "acme")

    def test_unknown_circle_lists_the_valid_ones(self):
        (lib.STORE / "circles").write_text("acme\n", encoding="utf-8")
        with self.assertRaises(ValueError) as cm:
            lib.validate_field("circle", "other")
        self.assertIn("other", str(cm.exception))
        self.assertIn("local, acme", str(cm.exception))

    def test_the_circle_cannot_be_cleared(self):
        with self.assertRaises(ValueError):
            lib.validate_field("circle", "-")


class TestCount(unittest.TestCase):
    """The output never says "1 items" or "2 entry"."""

    def test_singular_and_plural(self):
        self.assertEqual(lib.count(1, "item"), "1 item")
        self.assertEqual(lib.count(0, "item"), "0 items")
        self.assertEqual(lib.count(2, "entry", "entries"), "2 entries")
        self.assertEqual(lib.count(1, "entry", "entries"), "1 entry")
        self.assertEqual(lib.count(1, "active item"), "1 active item")


class TestHistoryInit(Base):
    def test_on_a_store_that_does_not_exist_yet(self):
        """`catastro history init` is the first command of a fresh install: the store is not there."""
        import shutil
        shutil.rmtree(lib.STORE)
        self.assertEqual(lib.history_init(), "history created")
        self.assertTrue((lib.STORE / ".git").is_dir())
        self.assertTrue(lib.ITEMS.is_dir())
        self.assertEqual(lib.history_init(), "history already existed")


class TestPaths(unittest.TestCase):
    """The default paths do not depend on whoever wrote the code. Each case is
    computed in a separate process, because catastro_lib fixes them on import."""

    def paths(self, **env):
        import os
        import subprocess
        e = {k: v for k, v in os.environ.items() if k not in ("CATASTRO_HOME", "XDG_DATA_HOME")}
        e.update(env, HOME="/home/you")
        r = subprocess.run([sys.executable, "-I", "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); import catastro_lib as l; "
                            "print(l.STORE)", SCRIPTS],
                           env=e, capture_output=True, text=True, check=True)
        return r.stdout.split("\n")[:1]

    def test_default_xdg(self):
        self.assertEqual(self.paths(), ["/home/you/.local/share/catastro"])

    def test_xdg_data_home(self):
        self.assertEqual(self.paths(XDG_DATA_HOME="/data")[0], "/data/catastro")

    def test_catastro_home_wins(self):
        self.assertEqual(self.paths(XDG_DATA_HOME="/data", CATASTRO_HOME="/other/store")[0], "/other/store")


if __name__ == "__main__":
    unittest.main(verbosity=2)
