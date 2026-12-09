#!/usr/bin/env python3
"""Tests for the guard. It only decides: it writes nothing, neither in the real store nor in
the test one. The blocking cases come from a real sample of 417 hand-made additions to a store.

Run:  python3 -m unittest discover -s tests
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import catastro_lib as lib  # noqa: E402
import guard  # noqa: E402

HOME = os.path.expanduser("~")
STORE = Path(HOME) / ".local/share/catastro"     # only as text: nothing is written
S = "~/.local/share/catastro"


def bash(cmd, cwd="/tmp"):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd}


class Base(unittest.TestCase):
    def setUp(self):
        self._store = lib.STORE
        lib.STORE = STORE
        self._env = os.environ.pop("CATASTRO_GUARD", None)

    def tearDown(self):
        lib.STORE = self._store
        if self._env is not None:
            os.environ["CATASTRO_GUARD"] = self._env

    def assert_blocks(self, event):
        self.assertIsNotNone(guard.decide(event), event)

    def assert_allows(self, event):
        self.assertIsNone(guard.decide(event), event)


class TestBlocks(Base):
    def test_write_and_edit(self):
        self.assert_blocks({"tool_name": "Write", "tool_input": {"file_path": f"{STORE}/items/T1-x.md"}})
        self.assert_blocks({"tool_name": "Edit", "tool_input": {"file_path": f"{STORE}/resources/repo_x.md"}})
        self.assert_blocks({"tool_name": "Write", "tool_input": {"file_path": f"{STORE}/journal/T1.md"}})
        self.assert_blocks({"tool_name": "Write", "tool_input": {"file_path": f"{STORE}/index.json"}})

    def test_cat_append_with_path(self):
        self.assert_blocks(bash(f"cat >> {S}/items/T004-x.md <<'EOF'\nhello\nEOF"))

    def test_cat_append_with_variable(self):
        self.assert_blocks(bash(f"I={S}/items; cat >> $I/T009-x.md <<'EOF'\n\n## State\nEOF"))
        self.assert_blocks(bash(f'F={S}/items/T008-x.md; cat >> "$F" <<\'EOF\'\nx\nEOF'))

    def test_target_by_command_substitution(self):
        # the ones that escaped in a real history (156 of 433)
        self.assert_blocks(bash(f"I={S}/items\nF=$(/bin/ls $I/T007-*.md)\ncat >> \"$F\" <<'EOF'\nx\nEOF"))
        self.assert_blocks(bash(f"F={S}/items/$(/bin/ls {S}/items/ | /usr/bin/grep '^T008'); cat >> \"$F\" <<'EOF'\nx\nEOF"))

    def test_unresolved_target_and_command_naming_the_store(self):
        self.assert_blocks(bash(f"for f in {S}/items/T12*.md; do cat >> $f <<'EOF'\nx\nEOF\ndone"))
        self.assert_blocks(bash(f"f=({S}/items/T007*.md); cat >> \"$f[1]\" <<'EOF'\nx\nEOF"))
        self.assert_blocks(bash(f"cat >> $(ls {S}/items/T1-*.md) <<'EOF'\nx\nEOF"))

    def test_create_and_paste_the_body(self):
        self.assert_blocks(bash('out=$(python3 $S/store.py new --kind task --title "x"); F=$(echo "$out" | sed \'s/.*→ //\'); '
                          'cat >> "$F" <<\'EOF\'\nx\nEOF'))

    def test_quotes_inside_substitution(self):
        self.assert_blocks(bash("ID=$(python3 x.py list | python3 -c 'import json,sys; print(json.loads(sys.stdin.read())[\"id\"])')\n"
                          f"cat >> {S}/items/T005*.md <<'EOF'\nx\nEOF"))

    def test_cd_and_append(self):
        self.assert_blocks(bash(f"cd {S}/items && cat >> T006-x.md <<'EOF'\n#\nEOF"))

    def test_cwd_already_inside(self):
        self.assert_blocks(bash("cat >> T006-x.md <<'EOF'\nx\nEOF", cwd=f"{STORE}/items"))

    def test_sed_in_place(self):
        self.assert_blocks(bash(f"sed -i '' 's|a|b|' {S}/items/T1-x.md"))

    def test_python_heredoc_that_writes(self):
        self.assert_blocks(bash(f"python3 - <<'PY'\nf='{HOME}/.local/share/catastro/items/T1.md'\n"
                          "s=open(f).read()\nopen(f,'w').write(s)\nPY"))

    def test_python_with_the_path_as_argument(self):
        self.assert_blocks(bash(f"W={S}/resources/repo_x.md; python3 - \"$W\" <<'EOF'\nimport sys; p=sys.argv[1]\n"
                          "s=open(p).read(); open(p,'w').write(s)\nEOF"))
        self.assert_blocks(bash("/usr/bin/python3 - <<'PY'\np='T008-x.md'\nopen(p,'w').write('x')\nPY", cwd=f"{STORE}/items"))

    def test_python_c(self):
        self.assert_blocks(bash(f"python3 -c \"open('{STORE}/index.json','w').write('x')\""))

    def test_tee_rm_cp(self):
        self.assert_blocks(bash(f'echo x | tee -a "$HOME/.local/share/catastro/journal/T1.md"'))
        self.assert_blocks(bash(f"/bin/rm -f {S}/items/T009-untitled.md && ls"))
        self.assert_blocks(bash(f"cp /tmp/x.md {S}/items/"))

    def test_simple_redirection(self):
        self.assert_blocks(bash(f"echo x > {S}/resources/repo_x.md"))


class TestAllows(Base):
    def test_read(self):
        self.assert_allows({"tool_name": "Read", "tool_input": {"file_path": f"{STORE}/items/T1.md"}})
        self.assert_allows(bash(f"grep -rn x {S}/items 2>/dev/null | head"))
        self.assert_allows(bash(f"ls {S}/items | wc -l"))
        self.assert_allows(bash(f"cat {S}/items/T1.md > /tmp/copy.md"))
        self.assert_allows(bash(f"cp {S}/items/T1.md /tmp/"))

    def test_catastro_note_with_heredoc_that_mentions_cat(self):
        self.assert_allows(bash(f"catastro note T1 - <<'EOF'\nthe 417 cat >> {S}/items/T1.md\nEOF"))

    def test_engine(self):
        self.assert_allows(bash(f'python3 "/x/catastro/scripts/store.py" show T1 2>&1 | head'))
        self.assert_allows(bash("catastro set-state T1 closed && catastro show T1"))

    def test_outside_the_store(self):
        self.assert_allows({"tool_name": "Write", "tool_input": {"file_path": "/Users/you/dev/catastro/resources/x.md"}})
        self.assert_allows({"tool_name": "Write", "tool_input": {"file_path": f"{STORE}/.seq"}})
        self.assert_allows(bash("echo x >> /tmp/catastro-items.md"))

    def test_substitution_not_going_to_the_store(self):
        self.assert_allows(bash("OLD=$(ls /tmp/*.md | head -1); cat >> \"$OLD\" <<'MD'\nx\nMD"))
        self.assert_allows(bash(f"N=$(ls {S}/items | wc -l); echo $N > /tmp/n"))

    def test_unresolved_target_without_store(self):
        self.assert_allows(bash("for f in /tmp/*.md; do cat >> $f <<'EOF'\nx\nEOF\ndone"))

    def test_python_writing_elsewhere_even_if_a_cat_text_names_the_store(self):
        self.assert_allows(bash(f"cat <<'EOF'\n{S}/items\nEOF\npython3 - <<'PY'\nopen('/tmp/x','w').write('y')\nPY"))

    def test_python_that_only_reads(self):
        self.assert_allows(bash(f"python3 - <<'PY'\nprint(open('{STORE}/items/T1.md').read())\nPY"))

    def test_valve(self):
        os.environ["CATASTRO_GUARD"] = "off"
        self.assert_allows(bash(f"cat >> {S}/items/T1.md <<'EOF'\nx\nEOF"))


class TestHooksJson(unittest.TestCase):
    def test_start_hook_calls_index(self):
        import json
        h = json.loads((Path(__file__).resolve().parents[1] / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        cmd = h["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn("catastro.py index --hook", cmd)
        self.assertNotIn("indice", cmd)


class TestHook(Base):
    """The real script, with the JSON on stdin, as Claude Code calls it."""

    def run_hook(self, event):
        env = dict(os.environ, CATASTRO_HOME=str(STORE))
        env.pop("CATASTRO_GUARD", None)
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "guard.py")], input=json.dumps(event),
                              capture_output=True, text=True, env=env)

    def test_deny_in_json(self):
        p = self.run_hook(bash(f"cat >> {S}/items/T1.md <<'EOF'\nx\nEOF"))
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("catastro note", out["permissionDecisionReason"])

    def test_nothing_if_it_passes(self):
        p = self.run_hook(bash("ls /tmp"))
        self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_sh_filter_of_hooks_json(self):
        """The hooks.json command as is: the filter has to wake guard.py also with a
        CATASTRO_HOME whose path does not say «catastro» (the live check of 14-nov failed because of that)."""
        import tempfile
        h = json.loads((SCRIPTS.parent / "hooks" / "hooks.json").read_text())
        command = h["hooks"]["PreToolUse"][0]["hooks"][0]["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(SCRIPTS.parent))
        odd = tempfile.mkdtemp(prefix="store-")
        for store, cmd, should_block in ((odd, f"echo x >> {odd}/items/T1.md", True),
                                         (odd, "ls /tmp", False),
                                         (str(STORE), f"echo x >> {S}/items/T1.md", True)):
            env = dict(os.environ, CATASTRO_HOME=store)
            env.pop("CATASTRO_GUARD", None)
            p = subprocess.run(["sh", "-c", command], input=json.dumps(bash(cmd)), capture_output=True, text=True, env=env)
            self.assertEqual("deny" in p.stdout, should_block, (store, cmd, p.stdout, p.stderr))

    def test_broken_input_does_not_block(self):
        p = subprocess.run([sys.executable, "-I", str(SCRIPTS / "guard.py")], input="not json",
                           capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
