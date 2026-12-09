#!/usr/bin/env python3
"""Tests for `catastro rename`. Same isolation as test_note_show.py: every engine path points to a
tmpdir; it never touches the real store.

Run:  python3 -m unittest discover -s tests
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from test_note_show import SCRIPTS, Base  # noqa: E402

import catastro_lib as lib  # noqa: E402
import store  # noqa: E402
import catastro  # noqa: E402
import rename  # noqa: E402


class Setup(Base):
    def setUp(self):
        super().setUp()
        catastro.resource_new("repo:old", "Old (the app)")
        catastro.resource_new("host:box", "the box")
        catastro.resource_relate("host:box", "hosts", "repo:old", "in docker")
        catastro.resource_relate("host:box", "uses", "host:box")
        catastro.note("repo:old", "first entry")
        catastro.resource_curate("repo:old", "# Old (the app)\n\ncurated")
        self.a = store.create("task", "old: publish it", anchor=["repo:old", "host:box"], domain="old")["id"]
        self.b = store.create("task", "something else", anchor=["host:box"], domain="other")["id"]
        for m in store.load_all():                # an old `updated`, to see that the rename keeps it
            m["updated"] = "2026-01-01"
            store._write(m)


class TestResource(Setup):
    def test_everything_follows(self):
        p = rename.resource("repo:old", "repo:new", label="New (the app)")
        self.assertEqual(p["items"], [self.a])
        self.assertEqual(p["relations"], ["host:box"])
        self.assertEqual(p["titles"], [self.a])
        self.assertFalse(catastro.resource_exists("repo:old"))
        self.assertFalse(catastro.journal_path("repo:old").exists())
        meta, body = catastro._read_card("repo:new")
        self.assertEqual(meta["node"], "repo:new")
        self.assertEqual(meta["formerly"], ["repo:old"])
        self.assertEqual(meta["covered_until"], "repo:new#1")
        self.assertEqual(meta["label"], "New (the app)")
        self.assertTrue(body.startswith("# New (the app)"))
        a = store.load(self.a)
        self.assertEqual(a["anchor"], ["repo:new", "host:box"])
        self.assertEqual(a["updated"], "2026-01-01")
        self.assertEqual(store.load(self.b)["anchor"], ["host:box"])
        box, _ = catastro._read_card("host:box")
        self.assertEqual(box["relations"], ["hosts>repo:new · in docker", "uses>host:box"])

    def test_journal_moves_whole_and_goes_on(self):
        rename.resource("repo:old", "repo:new")
        j = catastro.entries("repo:new")
        self.assertEqual([n for n, _ in j], [1, 2])
        self.assertTrue(j[0][1].startswith("## repo:old#1 · "))       # history is not rewritten
        self.assertIn("renamed: repo:old -> repo:new", j[1][1])
        self.assertEqual(catastro.note("repo:new", "after")["id"], "repo:new#3")

    def test_the_old_id_says_where_it_went(self):
        rename.resource("repo:old", "repo:new")
        self.assertEqual(rename.renamed_to("repo:old"), "repo:new")
        for call in (lambda: catastro.show("repo:old"), lambda: catastro.note("repo:old", "x"),
                     lambda: catastro.resource_relate("host:box", "uses", "repo:old")):
            with self.assertRaises(KeyError) as e:
                call()
            self.assertIn("renamed to repo:new", e.exception.args[0])

    def test_a_folder_with_the_old_name_still_finds_it(self):
        rename.resource("repo:old", "repo:new")
        d = self.tmp / "old"
        d.mkdir()
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        self.assertEqual(catastro.resolve_scope(str(d)), ("anchor", "repo:new"))

    def test_a_worktree_under_a_folder_with_the_old_name(self):
        rename.resource("repo:old", "repo:new")
        rename.domain("old", "new")
        d = self.tmp / "wt" / "old" / "branch"
        d.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        self.assertEqual(catastro.resolve_scope(str(d)), ("anchor", "repo:new"))

    def test_renamed_twice_and_back(self):
        rename.resource("repo:old", "repo:mid")
        rename.resource("repo:mid", "repo:new")
        self.assertEqual(catastro._read_card("repo:new")[0]["formerly"], ["repo:old", "repo:mid"])
        rename.resource("repo:new", "repo:old")
        self.assertEqual(catastro._read_card("repo:old")[0]["formerly"], ["repo:mid", "repo:new"])

    def test_refuses(self):
        with self.assertRaises(ValueError):
            rename.resource("repo:old", "host:box")              # would merge two resources
        with self.assertRaises(ValueError):
            rename.resource("repo:old", "repo:Bad Name")
        with self.assertRaises(KeyError):
            rename.resource("repo:none", "repo:new")
        catastro.journal_path("repo:orphan").write_text("## repo:orphan#1 · x\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            rename.resource("repo:old", "repo:orphan")          # a journal without a card
        self.assertTrue(catastro.resource_exists("repo:old"))

    def test_dry_run_writes_nothing(self):
        before = {f: f.read_text(encoding="utf-8") for f in lib.STORE.rglob("*.md")}
        p = rename.resource("repo:old", "repo:new", dry_run=True)
        self.assertEqual(p["items"], [self.a])
        self.assertEqual(before, {f: f.read_text(encoding="utf-8") for f in lib.STORE.rglob("*.md")})


    def test_retitle_keeps_the_case(self):
        c = store.create("task", "OLD and Old, not older nor bold", anchor=["repo:old"])["id"]
        p = rename.resource("repo:old", "repo:new", titles=True)
        self.assertEqual(sorted(p["retitled"]), sorted([self.a, c]))
        self.assertEqual(catastro._title(store.load(self.a)["_body"]), "new: publish it")
        self.assertEqual(catastro._title(store.load(c)["_body"]), "NEW and New, not older nor bold")
        self.assertIn('title: "old: publish it" -> "new: publish it"', catastro.entries(self.a)[-1][1])
        self.assertEqual(catastro._title(store.load(self.b)["_body"]), "something else")


class TestDomain(Setup):
    def test_rename(self):
        p = rename.domain("old", "new")
        self.assertEqual(p["items"], [self.a])
        self.assertEqual(store.load(self.a)["domain"], "new")
        self.assertEqual(store.load(self.a)["updated"], "2026-01-01")
        self.assertEqual(store.load(self.b)["domain"], "other")

    def test_retitle(self):
        p = rename.domain("old", "new", titles=True)
        self.assertEqual(p["retitled"], [self.a])
        self.assertEqual(catastro._title(store.load(self.a)["_body"]), "new: publish it")

    def test_refuses(self):
        with self.assertRaises(KeyError):
            rename.domain("none", "new")                        # a zero is a question, not a success
        with self.assertRaises(ValueError):
            rename.domain("old", "other")                       # would merge two domains


class TestCLI(Setup):
    def run_cli(self, *args):
        env = dict(os.environ, CATASTRO_HOME=str(lib.STORE))
        env.pop("CLAUDE_CODE_SESSION_ID", None)
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "catastro.py"), *args],
                              capture_output=True, text=True, env=env)

    def test_resource_domain_and_history(self):
        lib.history_init()
        p = self.run_cli("rename", "repo:old", "repo:new", "--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("would rename repo:old -> repo:new: 1 item, 1 relation", p.stdout)
        self.assertTrue(catastro.resource_exists("repo:old"))
        p = self.run_cli("rename", "repo:old", "repo:new", "--label", "New")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("1 title still say «old»", p.stdout)
        self.assertIn("rename repo:old -> repo:new", self.run_cli("history", "log").stdout)
        p = self.run_cli("list", "--anchor", "repo:old")
        self.assertIn("repo:old was renamed to repo:new", p.stderr)
        p = self.run_cli("new", "--title", "x", "--anchor", "repo:old")
        self.assertIn("repo:old (renamed to repo:new)", p.stdout)
        p = self.run_cli("rename", "old", "new")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(store.load(self.a)["domain"], "new")

    def test_usage_errors(self):
        for args in (["rename", "repo:old"], ["rename", "repo:old", "new"], ["rename", "old", "new", "--label", "L"]):
            p = self.run_cli(*args)
            self.assertEqual(p.returncode, 1, args)
            self.assertIn("error:", p.stderr)


if __name__ == "__main__":
    unittest.main()
