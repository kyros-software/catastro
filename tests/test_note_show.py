#!/usr/bin/env python3
"""Tests for `catastro note` and `catastro show`. Same isolation as
test_engine.py: every engine path points to a tmpdir; it never touches the real store.

Run:  python3 -m unittest discover -s tests
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import catastro_lib as lib  # noqa: E402
import store  # noqa: E402
import catastro  # noqa: E402

T0 = datetime.datetime(2026, 11, 14, 18, 2)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="catastro-test-"))
        lib.STORE = self.tmp / "store"
        lib.ITEMS = lib.STORE / "items"
        lib.WIKI = lib.STORE / "resources"
        lib.PROJECTS = lib.STORE / "projects"
        lib.ensure_dirs()
        self._ses = os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        self._per = os.environ.get("CATASTRO_PERSON")
        os.environ["CATASTRO_PERSON"] = "tester"     # «by <person>» does not depend on the system user

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        if self._ses is not None:
            os.environ["CLAUDE_CODE_SESSION_ID"] = self._ses
        if self._per is None:
            os.environ.pop("CATASTRO_PERSON", None)
        else:
            os.environ["CATASTRO_PERSON"] = self._per

    def item(self, body=""):
        return store.create("task", "a test item", anchor=["repo:demo"], body=body)["id"]

    def demo_card(self):
        """repo:demo exists: it has a card."""
        lib.WIKI.mkdir(parents=True, exist_ok=True)
        (lib.WIKI / "repo_demo.md").write_text("---\nnode: repo:demo\n---\ncard\n", encoding="utf-8")


class TestNote(Base):
    def test_first_entry_and_numbering(self):
        i = self.item()
        r1 = catastro.note(i, "first", now=T0)
        r2 = catastro.note(i, "second", now=T0)
        self.assertEqual(r1["id"], f"{i}#1")
        self.assertEqual(r2["id"], f"{i}#2")
        text = catastro.journal_path(i).read_text(encoding="utf-8")
        self.assertIn(f"## {i}#1 · 2026-11-14 18:02 · terminal · by tester\nfirst\n", text)
        self.assertIn(f"## {i}#2 · ", text)

    def test_only_appends_never_rewrites(self):
        i = self.item()
        catastro.note(i, "one", now=T0)
        before = catastro.journal_path(i).read_text(encoding="utf-8")
        catastro.note(i, "two", now=T0)
        after = catastro.journal_path(i).read_text(encoding="utf-8")
        self.assertTrue(after.startswith(before))

    def test_numbering_continues_even_if_the_text_cites_another_entry(self):
        i = self.item()
        catastro.note(i, "one", now=T0)
        catastro.note(i, f"back to {i}#1", now=T0)
        self.assertEqual(catastro.note(i, "three", now=T0)["id"], f"{i}#3")

    def test_moves_updated_and_next(self):
        i = self.item()
        catastro.note(i, "done", next_step="measure   the\nconsumption", now=T0)
        m = store.load(i)
        self.assertEqual(m["updated"], "2026-11-14")
        self.assertEqual(m["next"], "measure the consumption")

    def test_session_and_source(self):
        i = self.item()
        os.environ["CLAUDE_CODE_SESSION_ID"] = "b2b4366e-95d6-4579"
        try:
            catastro.note(i, "with session", now=T0)
        finally:
            del os.environ["CLAUDE_CODE_SESSION_ID"]
        self.assertIn("· session b2b4366e · claude · by tester\n", catastro.journal_path(i).read_text(encoding="utf-8"))

    def test_hides_secrets(self):
        i = self.item()
        r = catastro.note(i, "token=abcd1234efgh y ghp_ABCDEFGHIJKLMNOPQRSTUV y "
                              "-----BEGIN OPENSSH PRIVATE KEY-----\nxxx\n-----END OPENSSH PRIVATE KEY-----", now=T0)
        text = catastro.journal_path(i).read_text(encoding="utf-8")
        self.assertEqual(r["hidden"], 3)
        for secret in ("abcd1234efgh", "ABCDEFGHIJKLMNOP", "xxx"):
            self.assertNotIn(secret, text)
        self.assertIn("token=[hidden]", text)
        self.assertIn("ghp_…[hidden]", text)

    def test_does_not_hide_what_is_not_a_secret(self):
        i = self.item()
        r = catastro.note(i, "commit 646b115, T004#2, 333/333 tests", now=T0)
        self.assertEqual(r["hidden"], 0)

    def test_limits(self):
        i = self.item()
        with self.assertRaises(ValueError):
            catastro.note(i, "x" * (catastro.MAX_ENTRY + 1))
        with self.assertRaises(ValueError):
            catastro.note(i, "   ")
        with self.assertRaises(ValueError):
            catastro.note(i, "ok", next_step="y" * (catastro.MAX_NEXT + 1))
        self.assertFalse(catastro.journal_path(i).exists())

    def test_item_that_does_not_exist(self):
        with self.assertRaises(KeyError):
            catastro.note("T999", "nothing")

    def test_resource(self):
        self.demo_card()
        r = catastro.note("repo:demo", "seen live", now=T0)
        self.assertEqual(r["id"], "repo:demo#1")
        self.assertTrue((lib.STORE / "journal" / "repo_demo.md").exists())
        with self.assertRaises(ValueError):
            catastro.note("repo:demo", "x", next_step="n/a")

    def test_made_up_resource_fails(self):
        with self.assertRaises(KeyError):
            catastro.note("repo:madeup", "x")
        lib.WIKI.mkdir(parents=True, exist_ok=True)
        (lib.WIKI / "repo_withcard.md").write_text("---\nnode: repo:withcard\n---\ncard\n", encoding="utf-8")
        self.assertEqual(catastro.note("repo:withcard", "x", now=T0)["id"], "repo:withcard#1")


class TestState(Base):
    def test_state_change_leaves_entry_and_closing_clears_next(self):
        i = self.item()
        catastro.note(i, "work", next_step="try", now=T0)
        store.set_state(i, "closed")
        m = store.load(i)
        self.assertNotIn("next", m)
        text = catastro.journal_path(i).read_text(encoding="utf-8")
        self.assertIn(f"## {i}#2 · ", text)
        self.assertIn("state: open -> closed", text)

    def test_same_state_leaves_no_entry(self):
        i = self.item()
        store.set_state(i, "open")
        self.assertFalse(catastro.journal_path(i).exists())


class TestTitle(Base):
    def test_changes_heading_file_and_leaves_entry(self):
        m = store.create("task", "old focus", body="body that is kept")
        i = m["id"]
        old_file = m["_file"]
        store.set_title(i, "new focus: people and agents")
        n = store.load(i)
        self.assertEqual(n["_body"].splitlines()[0], "# new focus: people and agents")
        self.assertIn("body that is kept", n["_body"])
        self.assertFalse(old_file.exists())                  # a single file per item
        self.assertEqual(len([f for f in lib.ITEMS.glob(f"{i}-*.md")]), 1)
        self.assertIn("new-focus", n["_file"].name)
        text = catastro.journal_path(i).read_text(encoding="utf-8")
        self.assertIn('title: "old focus" -> "new focus: people and agents"', text)

    def test_same_title_leaves_no_entry_and_empty_fails(self):
        i = store.create("task", "same")["id"]
        store.set_title(i, "same")
        self.assertFalse(catastro.journal_path(i).exists())
        for bad in ("", "  ", "two\nlines"):
            with self.assertRaises(ValueError):
                store.set_title(i, bad)
        with self.assertRaises(KeyError):
            store.set_title("T999", "x")

    def test_cli_set_title_and_priority_together(self):
        i = store.create("task", "before")["id"]
        old = sys.argv
        sys.argv = ["store.py", "set", i, "--title", "after", "--priority", "high"]
        try:
            store._cli()
        finally:
            sys.argv = old
        n = store.load(i)
        self.assertEqual(n["priority"], "high")
        self.assertTrue(n["_body"].startswith("# after"))


class TestIndex(Base):
    def repo(self, name):
        import subprocess as sp
        d = self.tmp / name
        (d / "sub").mkdir(parents=True)
        sp.run(["git", "init", "-q", str(d)], check=True)
        return d

    def test_resolves_by_git_root_and_by_domain(self):
        self.demo_card()
        d = self.repo("demo")
        self.assertEqual(catastro.resolve_scope(str(d / "sub")), ("anchor", "repo:demo"))
        store.create("task", "something for acme", domain="acme")
        k = self.tmp / "acme" / "products"
        k.mkdir(parents=True)
        self.assertEqual(catastro.resolve_scope(str(k)), ("domain", "acme"))
        self.assertIsNone(catastro.resolve_scope(str(self.repo("unknown"))))

    def test_index_sorts_caps_and_flags_stale(self):
        d = self.repo("demo")
        for n in range(40):
            store.create("task", f"task number {n} with a title long enough to fill the space", anchor=["repo:demo"])
        current = store.create("task", "the one in progress", anchor=["repo:demo"])["id"]
        store.set_state(current, "in-progress")
        catastro.note(current, "x", next_step="measure the consumption")
        stale_item = store.create("task", "an old one", anchor=["repo:demo"])
        stale_item["updated"] = "2026-01-01"; store._write(stale_item)
        closed_item = store.create("task", "already closed", anchor=["repo:demo"])["id"]
        store.set_state(closed_item, "closed")
        txt = catastro.index(str(d))
        self.assertLessEqual(len(txt), catastro.INDEX_CAP)
        lines = txt.splitlines()
        self.assertIn("repo:demo · 42 active items", lines[0])
        self.assertIn(f"{current} [in-progress] the one in progress · next: measure the consumption", lines[1])
        self.assertNotIn("already closed", txt)
        self.assertIn("more: catastro list --state active --anchor repo:demo", txt)
        self.assertIn("1 untouched for 60 days", txt)
        self.assertIn("catastro note", lines[-1])

    def test_no_scope_nothing(self):
        self.assertEqual(catastro.index(str(self.tmp)), "")

    def test_home_gives_the_global_index(self):
        a = store.create("task", "under way", domain="one")["id"]
        store.set_state(a, "in-progress")
        store.create("task", "plainly open", domain="two")
        txt = catastro.index(os.path.expanduser("~"))
        self.assertIn("whole ecosystem · 2 active items", txt)
        self.assertIn(f"{a} [in-progress] under way", txt)
        self.assertNotIn("plainly open", txt)          # only in progress and blocked, by name
        self.assertIn("by domain: one 1, two 1", txt)
        self.assertLessEqual(len(txt), catastro.INDEX_CAP)


class TestResource(Base):
    def test_new_curate_and_watermark(self):
        catastro.resource_new("host:box", "The box")
        with self.assertRaises(ValueError):
            catastro.resource_new("host:box", "again")
        with self.assertRaises(ValueError):
            catastro.resource_new("no-type", "x")
        catastro.note("host:box", "seen live", now=T0)
        catastro.note("host:box", "something else", now=T0)
        self.assertIn("2 entries after the card", catastro.show("host:box"))
        self.assertEqual(catastro.resource_curate("host:box", "# The box\n\nCurated."), "host:box#2")
        v = catastro.show("host:box")
        self.assertNotIn("after the card", v)
        self.assertIn("Curated.", v)
        catastro.note("host:box", "new", now=T0)
        self.assertIn("1 entry after the card", catastro.show("host:box"))

    def test_relate_and_map(self):
        catastro.resource_new("host:box", "The box")
        catastro.resource_new("service:web", "The web")
        self.assertTrue(catastro.resource_relate("host:box", "hosts", "service:web", "in docker"))
        self.assertFalse(catastro.resource_relate("host:box", "hosts", "service:web"))
        with self.assertRaises(ValueError):
            catastro.resource_relate("host:box", "madeup", "service:web")
        with self.assertRaises(KeyError):
            catastro.resource_relate("host:box", "hosts", "service:doesnotexist")
        g = catastro.graph()
        self.assertEqual(set(g["nodes"]), {"host:box", "service:web"})
        self.assertEqual(g["edges"], [{"from": "host:box", "to": "service:web", "type": "hosts", "note": "in docker"}])
        self.assertIn("host_box -->|hosts| service_web", catastro.mermaid(g))
        self.assertIn("→ hosts>service:web · in docker", catastro.show("host:box"))

class TestShow(Base):
    def test_short_item_whole(self):
        i = self.item(body="little")
        catastro.note(i, "a note", next_step="follow up", now=T0)
        v = catastro.show(i)
        self.assertIn("a test item", v)
        self.assertIn("next: follow up", v)
        self.assertIn("little", v)
        self.assertIn("--- journal: 1 entry ---", v)

    def test_long_inherited_body_is_trimmed(self):
        body = "\n".join(f"line {n:05d} " + "x" * 60 for n in range(400))   # ~28 KB
        i = self.item(body=body)
        v = catastro.show(i)
        self.assertLess(len(v), 3000)
        self.assertIn("line 00000", v)                    # the start
        self.assertIn("line 00399", v)                    # the end, where the latest goes
        self.assertNotIn("line 00200", v)
        self.assertIn("--full to see it all", v)
        self.assertIn("line 00200", catastro.show(i, full=True))

    def test_last_entries(self):
        i = self.item()
        for n in range(1, 6):
            catastro.note(i, f"entry {n}", now=T0)
        v = catastro.show(i)
        self.assertIn("5 entries, the last 3", v)
        self.assertNotIn("entry 2\n", v)
        self.assertIn("entry 5\n", v)
        self.assertIn("entry 1\n", catastro.show(i, full=True))
        self.assertIn("entry 1\n", catastro.show(i, last=5))

    def test_resource(self):
        self.demo_card()
        catastro.note("repo:demo", "something", now=T0)
        v = catastro.show("repo:demo")
        self.assertIn("card", v)
        self.assertIn("repo:demo#1", v)
        with self.assertRaises(KeyError):
            catastro.show("repo:nocard")


class TestCLI(Base):
    """The real command, in a separate process, with the store in the tmpdir."""

    def run_cli(self, *args, stdin=None):
        env = dict(os.environ, CATASTRO_HOME=str(lib.STORE))
        env.pop("CLAUDE_CODE_SESSION_ID", None)
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "catastro.py"), *args],
                              input=stdin, capture_output=True, text=True, env=env)

    def test_text_from_stdin_several_lines(self):
        i = self.item()
        p = self.run_cli("note", i, "-", "--next", "measure", stdin='linea "one"\n$HOME `dos`\n')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"noted {i}#1", p.stdout)
        self.assertIn('linea "one"\n$HOME `dos`', catastro.journal_path(i).read_text(encoding="utf-8"))
        self.assertEqual(store.load(i)["next"], "measure")

    def test_single_help_with_the_states(self):
        for args in (["-h"], ["set-state", "-h"], ["note", "--help"]):
            p = self.run_cli(*args)
            self.assertIn("open|in-progress|blocked|paused|closed", p.stdout, args)

    def test_index_hook_with_cwd_on_stdin_never_fails(self):
        p = self.run_cli("index", "--hook", stdin=json.dumps({"cwd": str(self.tmp)}))
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        p = self.run_cli("index", "--hook", stdin="not json")
        self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_list_stale(self):
        v = store.create("task", "old", anchor=["repo:demo"])
        v["updated"] = "2026-01-01"; store._write(v)
        self.item()
        p = self.run_cli("list", "--stale")
        self.assertIn("\n1 item\n", p.stdout)
        self.assertIn(v["id"], p.stdout)

    def test_history_commit_per_write(self):
        p = self.run_cli("history", "init")
        self.assertIn("history created", p.stdout, p.stderr)
        i = self.item()
        self.run_cli("note", i, "a note")
        self.run_cli("set-state", i, "closed")
        log = self.run_cli("history", "log", i).stdout
        self.assertIn(f"set-state {i} closed", log)
        self.assertIn(f"note {i}#1", log)
        whole_log = self.run_cli("history", "log").stdout
        self.assertIn("history: initial state", whole_log)
        self.assertIn("history already existed", self.run_cli("history", "init").stdout)

    def test_no_history_nothing_happens(self):
        i = self.item()
        p = self.run_cli("note", i, "no git")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse((lib.STORE / ".git").exists())

    def test_new_rejects_anchor_without_card(self):
        p = self.run_cli("new", "--title", "x", "--anchor", "repo:madeup")
        self.assertEqual(p.returncode, 1)
        self.assertIn("anchor without a card: repo:madeup", p.stdout)
        self.demo_card()
        p = self.run_cli("new", "--title", "x", "--anchor", "repo:demo")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_show_json(self):
        i = self.item()
        catastro.note(i, "x", next_step="measure")
        p = self.run_cli("show", i, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual((d["id"], d["title"], d["state"], d["next"], d["anchor"]),
                         (i, "a test item", "open", "measure", ["repo:demo"]))
        p = self.run_cli("show", "T999", "--json")
        self.assertEqual(p.returncode, 1)
        self.assertIn("item T999 does not exist", p.stderr)

    def test_error_exits_with_1(self):
        p = self.run_cli("note", "T999", "x")
        self.assertEqual(p.returncode, 1)
        self.assertIn("item T999 does not exist", p.stderr)

    def test_show_short_by_default_and_full_whole(self):
        body = "\n".join(f"line {n:05d} " + "x" * 60 for n in range(400))
        i = self.item(body=body)
        catastro.note(i, "an entry", now=T0)
        short = subprocess.run([sys.executable, "-I", str(SCRIPTS / "store.py"), "show", i], capture_output=True, text=True,
                               env=dict(os.environ, CATASTRO_HOME=str(lib.STORE)))
        whole = subprocess.run([sys.executable, "-I", str(SCRIPTS / "store.py"), "show", i, "--full"], capture_output=True,
                                text=True, env=dict(os.environ, CATASTRO_HOME=str(lib.STORE)))
        self.assertEqual((short.returncode, whole.returncode), (0, 0), short.stderr + whole.stderr)
        self.assertLess(len(short.stdout), 3000)
        self.assertIn("--full to see it all", short.stdout)
        self.assertIn("line 00200", whole.stdout)
        self.assertIn("state: open", whole.stdout)          # the previous format
        self.assertIn("an entry", whole.stdout)             # and the journal

    def test_list_json(self):
        """The state layer of a page comes from here. Full header, entries and stamp."""
        i = self.item()
        catastro.note(i, "first", now=T0)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "abcdef0123"
        try:
            catastro.note(i, "second\nwith two lines", next_step="measure", now=T0)
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        closed_item = store.create("task", "another", anchor=["repo:demo"])["id"]
        store.set_state(closed_item, "closed")
        p = self.run_cli("list", "--state", "active", "--anchor", "repo:demo", "--json", "--entries", "1")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual([x["id"] for x in d["items"]], [i])              # the filter is applied
        self.assertEqual(d["filter"]["anchor"], ["repo:demo"])
        x = d["items"][0]
        self.assertEqual((x["title"], x["state"], x["priority"], x["next"], x["anchor"], x["links"], x["entries"]),
                         ("a test item", "open", "medium", "measure", ["repo:demo"], [], 2))
        self.assertFalse(x["stale"])
        self.assertEqual(x["last"], [{"id": f"{i}#2", "date": "2026-11-14 18:02", "session": "abcdef01",
                                         "source": "claude", "by": "tester",
                                         "text": "second\nwith two lines"}])
        self.assertEqual(d["stamp"]["store_commit"], None)                # without history, it says so
        missing_last = json.loads(self.run_cli("list", "--json").stdout)["items"]
        self.assertNotIn("last", missing_last[0])                               # without --entries, there is none
        self.assertEqual(len(missing_last), 2)

    def test_list_json_stamp_with_history(self):
        self.run_cli("history", "init")
        i = self.item()                              # written without going through the command: no commit
        self.assertIs(json.loads(self.run_cli("list", "--json").stdout)["stamp"]["store_dirty"], True)
        self.run_cli("note", i, "a note")               # note commits everything: clean
        s = json.loads(self.run_cli("list", "--json").stdout)["stamp"]
        commit = subprocess.run(["git", "-C", str(lib.STORE), "log", "-1", "--format=%h"],
                                capture_output=True, text=True).stdout.strip()
        self.assertEqual((s["store_commit"], s["store_dirty"]), (commit, False))
        self.assertTrue(s["store_date"])

    def test_list_several_anchors_with_comma(self):
        """Before, `--anchor a,b` looked for an anchor called «a,b» and came out empty without warning."""
        catastro.resource_new("repo:other", "other")
        a = self.item()
        b = store.create("task", "of the other", anchor=["repo:other"])["id"]
        store.create("task", "of nobody", anchor=[])
        p = self.run_cli("list", "--anchor", "repo:demo,repo:other", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(sorted(x["id"] for x in json.loads(p.stdout)["items"]), sorted([a, b]))

    def test_outside_changes_go_to_their_own_commit(self):
        """A change that did not go through catastro is not mixed into the commit of the next command."""
        self.run_cli("history", "init")
        i = self.item()                              # written without going through the command
        p = self.run_cli("note", i, "a note")
        self.assertIn("changed outside catastro; committed apart", p.stderr)
        def commit(ref):
            return subprocess.run(["git", "-C", str(lib.STORE), "show", "--format=%s", "--name-status", ref],
                                  capture_output=True, text=True).stdout
        note_commit, outside_commit = commit("HEAD"), commit("HEAD~1")
        self.assertTrue(note_commit.startswith(f"note {i}#1"), note_commit)
        self.assertNotIn(f"A\titems/{i}", note_commit)      # the new item is not part of the note
        self.assertTrue(outside_commit.startswith("outside catastro: 2 files changed"), outside_commit)   # the item and .seq
        self.assertIn(f"A\titems/{i}", outside_commit)
        p = self.run_cli("note", i, "two")            # clean: no separate commit and no warning
        self.assertNotIn("outside catastro", p.stderr)

    def test_list_json_entries_not_a_number(self):
        p = self.run_cli("list", "--json", "--entries", "three")
        self.assertEqual(p.returncode, 1)
        self.assertIn("--entries expects a number", p.stdout)

    def test_entry_json_odd_header_loses_no_text(self):
        self.assertEqual(catastro.entry_json("texto suelto\nsin cabecera")["text"], "texto suelto\nsin cabecera")
        e = catastro.entry_json("## repo:x#3 · 2026-11-14 18:02 · terminal\nhello\n")
        self.assertEqual((e["id"], e["session"], e["source"], e["text"]), ("repo:x#3", None, "terminal", "hello"))
        self.assertIsNone(e["by"])                       # older entries are still read
        n = catastro.entry_json("## T1#2 · 2026-12-08 21:05 · session abc12345 · claude · by ana\nnew\n")
        self.assertEqual((n["session"], n["source"], n["by"]), ("abc12345", "claude", "ana"))

    def test_the_rest_goes_to_store(self):
        self.item()
        p = self.run_cli("list", "--state", "active")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("\n1 item\n", p.stdout)


class TestEnglishCommands(Base):
    """resource new|curate|relate, map, show --last/--full, plan --person."""

    run_cli = TestCLI.run_cli

    def test_resource_and_map(self):
        self.assertEqual(self.run_cli("resource", "new", "host:box", "--label", "The box", "--type", "machine").returncode, 0)
        self.assertEqual(self.run_cli("resource", "new", "service:web", "--label", "The web").returncode, 0)
        self.assertIn("type: machine", (catastro.card_path("host:box")).read_text(encoding="utf-8"))
        self.assertEqual(self.run_cli("note", "host:box", "seen").returncode, 0)
        p = self.run_cli("resource", "curate", "host:box", "-", stdin="# The box\n\nCurated.\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        p = self.run_cli("resource", "relate", "host:box", "hosts", "service:web", "--note", "in docker")
        self.assertEqual(p.returncode, 0, p.stderr)
        meta, _ = lib.parse_frontmatter(catastro.card_path("host:box").read_text(encoding="utf-8"))
        self.assertEqual(meta["relations"], ["hosts>service:web · in docker"])
        self.assertEqual(meta["covered_until"], "host:box#1")
        self.assertIn("Curated.", self.run_cli("resource", "host:box", "--full").stdout)
        self.assertIn("graph LR", self.run_cli("map", "--mermaid").stdout)
        g = json.loads(self.run_cli("map").stdout)
        self.assertEqual(g["edges"][0]["type"], "hosts")

    def test_show_last_and_full(self):
        i = self.item()
        for n in range(1, 6):
            catastro.note(i, f"entry {n}", now=T0)
        p = self.run_cli("show", i, "--last", "1")
        self.assertIn("entry 5\n", p.stdout)
        self.assertNotIn("entry 4\n", p.stdout)
        self.assertIn("entry 1\n", self.run_cli("show", i, "--full").stdout)

    def test_note_with_next_source_and_waiting_on(self):
        i = self.item()
        p = self.run_cli("note", i, "done", "--next", "measure", "--source", "terminal", "--waiting-on", "ana")
        self.assertEqual(p.returncode, 0, p.stderr)
        m = store.load(i)
        self.assertEqual((m["next"], m["waiting_on"]), ("measure", "ana"))

    def test_plan_person_and_stalled_days(self):
        store.create("task", "for tester", waiting_on="ana")
        p = self.run_cli("plan", "--person", "ana", "--stalled-days", "3", "--json")
        self.assertEqual(json.loads(p.stdout)["filter"]["stalled_days"], 3)
        self.assertIn("ana", self.run_cli("plan", "--person", "ana").stdout)

    def test_set_with_the_english_fields(self):
        i = self.item()
        p = self.run_cli("set", i, "--owner", "ana", "--waiting-on", "claude@ana")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual((store.load(i)["owner"], store.load(i)["waiting_on"]), ("ana", "claude@ana"))

    def test_the_spanish_commands_no_longer_exist(self):
        for old_name in ("anota", "ver", "indice", "historial", "recurso", "mapa"):
            self.assertNotEqual(self.run_cli(old_name, "T1").returncode, 0, old_name)


class TestBall(Base):
    """Owner, wait and circle; «by» in each entry; catastro plan."""

    run_cli = TestCLI.run_cli          # the helper, without inheriting (and repeating) the TestCLI tests

    def setUp(self):
        super().setUp()
        (lib.STORE / "circles").write_text("# circles of this installation\nacme\ndiagram\n", encoding="utf-8")

    def journal_text(self, i):
        return catastro.journal_path(i).read_text(encoding="utf-8")

    def test_set_leaves_before_and_after_and_clearing_removes_the_field(self):
        i = self.item()
        store.set_fields(i, waiting_on="claude@ana", owner="ana")
        m = store.load(i)
        self.assertEqual((m["waiting_on"], m["owner"]), ("claude@ana", "ana"))
        self.assertIn("waiting_on: - -> claude@ana", self.journal_text(i))
        self.assertIn("owner: - -> ana", self.journal_text(i))
        store.set_fields(i, waiting_on="-")
        self.assertNotIn("waiting_on", store.load(i))
        self.assertIn("waiting_on: claude@ana -> -", self.journal_text(i))

    def test_same_value_leaves_no_entry(self):
        i = self.item()
        store.set_fields(i, waiting_on="ana")
        n = len(catastro.entries(i))
        store.set_fields(i, waiting_on="ana")
        self.assertEqual(len(catastro.entries(i)), n)

    def test_invalid_values(self):
        i = self.item()
        for field, bad in (("waiting_on", "Ana's Claude"), ("waiting_on", "@ana"), ("owner", "claude@ana"),
                            ("circle", "other"), ("circle", "-")):
            with self.assertRaises(ValueError, msg=f"{field}={bad}"):
                store.set_fields(i, **{field: bad})
        self.assertEqual(catastro.entries(i), [])     # nothing half-done

    def test_note_passes_the_ball_in_the_same_entry(self):
        i = self.item()
        catastro.note(i, "step 1 done; your turn to review", waiting_on="ana", now=T0)
        self.assertEqual(store.load(i)["waiting_on"], "ana")
        journal_entries = catastro.entries(i)
        self.assertEqual(len(journal_entries), 1)
        self.assertIn("your turn to review\nwaiting_on: - -> ana", journal_entries[0][1])
        self.assertIn("· terminal · by tester", journal_entries[0][1])
        with self.assertRaises(ValueError):
            catastro.note("repo:demo", "x", waiting_on="ana")

    def test_new_with_ball_and_show(self):
        p = self.run_cli("new", "--title", "with ball", "--circle", "acme", "--owner", "ana",
                        "--waiting-on", "claude@ana")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        i = store.load_all()[0]["id"]
        v = self.run_cli("show", i)
        self.assertIn("waiting on: claude@ana · owner: ana · circle: acme", v.stdout)
        j = json.loads(self.run_cli("show", i, "--json").stdout)
        self.assertEqual((j["waiting_on"], j["owner"], j["circle"]), ("claude@ana", "ana", "acme"))
        self.assertEqual(json.loads(self.run_cli("show", self.item(), "--json").stdout)["circle"], "local")

    def test_plan_groups_by_waiting_and_circle(self):
        a = store.create("task", "for tester", waiting_on="tester")["id"]
        b = store.create("task", "for their agent", waiting_on="claude@tester", priority="high")["id"]
        c = store.create("task", "for another", waiting_on="ana", circle="diagram")["id"]
        d = store.create("task", "no wait")["id"]
        store.set_state(d, "blocked")
        e = store.create("task", "closed with wait", waiting_on="tester")["id"]
        store.set_state(e, "closed")
        import plan as pl
        p = pl.plan()
        cs = {c_["circle"]: c_ for c_ in p["circles"]}
        self.assertEqual(sorted(cs), ["diagram", "local"])          # acme, empty, does not show
        loc = cs["local"]
        self.assertEqual([f["id"] for f in loc["waiting"]["tester"]], [a])     # the closed one does not count
        self.assertEqual([f["id"] for f in loc["waiting"]["claude@tester"]], [b])
        self.assertEqual([f["id"] for f in loc["blocked"]], [d])
        self.assertEqual(loc["no_waiting_on"], 1)
        self.assertEqual([f["id"] for f in cs["diagram"]["waiting"]["ana"]], [c])
        self.assertIn("store_commit", p["stamp"])
        t = pl.text(p, "tester")
        self.assertIn(f"your turn (tester): 1\n    {a} ", t)
        self.assertIn(f"claude@tester's turn: 1\n    {b} ", t)
        self.assertIn("waiting on ana: 1", t)
        self.assertEqual([c_["circle"] for c_ in pl.plan(circle="acme")["circles"]], ["acme"])

    def test_plan_since_and_stalled(self):
        import datetime as dt
        import plan as pl
        i = self.item()
        catastro.note(i, "to you", waiting_on="tester", now=T0)
        store.set_state(i, "in-progress")
        f = pl.plan()["circles"][0]["waiting"]["tester"][0]
        self.assertEqual(f["since"], "2026-11-14 18:02")
        today = dt.date.fromisoformat(str(store.load(i)["updated"]))
        self.assertEqual(pl.plan(today=today + dt.timedelta(days=6))["circles"][0]["stalled"], [])
        self.assertEqual(len(pl.plan(today=today + dt.timedelta(days=7))["circles"][0]["stalled"]), 1)

    def test_plan_cli_and_index(self):
        i = store.create("task", "for tester", anchor=["repo:demo"], waiting_on="tester")["id"]
        p = self.run_cli("plan", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["circles"][0]["waiting"]["tester"][0]["id"], i)
        self.assertEqual(self.run_cli("plan", "--circle", "other").returncode, 1)
        self.assertIn(f"your turn (tester): {i}", catastro.index_global())
        os.environ["CATASTRO_PERSON"] = "other"                 # another person: nothing is their turn
        self.assertNotIn("your turn", catastro.index_global())


if __name__ == "__main__":
    unittest.main()
