"""Review contracts: README/code drift, file modes, install.sh end to end, clean uninstall."""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tinytodo as todo  # noqa: E402


class ReadmeBlockTest(unittest.TestCase):
    def test_readme_instruction_block_matches_the_installed_block(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        m = re.search(r"<!-- readme-block:begin -->\n```\n(.*?)\n```\n<!-- readme-block:end -->", readme, re.S)
        self.assertIsNotNone(m, "README instruction block markers missing")
        self.assertEqual(m.group(1), todo.BLOCK)


class LicenseTest(unittest.TestCase):
    def test_license_file_and_tool_header_agree(self):
        license_text = (REPO / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("MIT License\n"))
        holder = re.search(r"^Copyright \(c\) .+$", license_text, re.M).group(0)
        # The installer copies only tinytodo.py, so the notice must travel inside it.
        head = (REPO / "tinytodo.py").read_text(encoding="utf-8").splitlines()[:4]
        self.assertIn("# SPDX-License-Identifier: MIT", head)
        self.assertTrue(any(line.startswith("# " + holder) for line in head), head)


class FileModeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_existing_file_keeps_its_mode(self):
        path = self.root / "AGENTS.md"
        path.write_text("# Agent instructions\n", encoding="utf-8")
        os.chmod(path, 0o644)
        todo.atomic_write(path, "changed\n")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)

    def test_new_file_honours_umask_not_0600(self):
        old = os.umask(0o022)
        try:
            path = self.root / "new.md"
            todo.atomic_write(path, "x\n")
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)

    def test_close_is_not_blocked_by_old_secret_shaped_content(self):
        (self.root / ".todo").mkdir()
        hand = self.root / ".todo" / "20261212-1430-old-item.md"
        hand.write_text("# Old item\n\nleaked " + "sk-" + "z" * 24 + "\n", encoding="utf-8")
        closed = todo.close(self.root, "old-item", "Rotated and removed.")
        self.assertEqual(closed["status"], "done")


class UninstallLeavesNothingTest(unittest.TestCase):
    def test_install_then_uninstall_in_empty_repo_leaves_only_migrated_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = dict(os.environ)
            env.pop("TINYTODO_ROOT", None)
            for args in (["install", "--gemini"], ["uninstall", "--migrated-to", "elsewhere"]):
                run = subprocess.run([sys.executable, str(REPO / "tinytodo.py"), "--root", tmp] + args,
                                     env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["MIGRATED.md"])


@unittest.skipUnless(shutil.which("sh"), "needs a POSIX sh")
class InstallScriptTest(unittest.TestCase):
    def test_install_sh_with_local_source_installs_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, TINYTODO_SRC=str(REPO / "tinytodo.py"))
            env.pop("TINYTODO_ROOT", None)
            for _ in range(2):
                run = subprocess.run(["sh", str(REPO / "install.sh")], cwd=tmp, env=env,
                                     capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
            self.assertNotIn("created:", run.stdout)  # second run changes nothing
            root = Path(tmp)
            self.assertTrue((root / ".tinytodo" / "tinytodo.py").is_file())
            self.assertFalse((root / ".tinytodo" / "tinytodo.py.download").exists())
            self.assertIn(todo.BEGIN, (root / "AGENTS.md").read_text(encoding="utf-8"))
            summary = subprocess.run([sys.executable, str(root / ".tinytodo" / "tinytodo.py"), "summary"],
                                     capture_output=True, text=True, timeout=60)
            self.assertIn("no open items", summary.stdout)

    def test_install_sh_rejects_a_non_tinytodo_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            bogus = Path(tmp) / "bogus.py"
            bogus.write_text("<html>404</html>\n", encoding="utf-8")
            run = subprocess.run(["sh", str(REPO / "install.sh")], cwd=tmp,
                                 env=dict(os.environ, TINYTODO_SRC=str(bogus)),
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 1)
            self.assertFalse((Path(tmp) / "AGENTS.md").exists())


if __name__ == "__main__":
    unittest.main()
