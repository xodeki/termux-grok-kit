"""v0.2.3: Termux:Widget shortcuts for the bookmarklet form fill."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from termux_grok import cli

ROOT = Path(__file__).resolve().parent.parent
SC = ROOT / "scripts" / "shortcuts"
INSTALL = ROOT / "scripts" / "install-shortcuts.sh"
BASH = shutil.which("bash")


class FormArgs(unittest.TestCase):
    def test_serve_and_clip_accept_yes_and_profile(self):
        p = cli.build_parser()
        for sub in ("serve", "clip"):
            a = p.parse_args(["form", sub, "--yes", "--profile", "taro"])
            self.assertTrue(a.yes)
            self.assertEqual(a.profile, "taro")
            a = p.parse_args(["form", sub])
            self.assertFalse(a.yes)
            self.assertIsNone(a.profile)

    def test_form_confirm_yes_skips_input_but_prints_notice(self):
        import builtins, io, contextlib
        class A: yes = True
        err = io.StringIO()
        orig = builtins.input
        builtins.input = lambda *_: self.fail("input() must not be called with --yes")
        try:
            with contextlib.redirect_stderr(err):
                self.assertTrue(cli._form_confirm(A(), "taro"))
        finally:
            builtins.input = orig
        self.assertTrue(err.getvalue().strip())


class Shortcuts(unittest.TestCase):
    def test_files(self):
        for name, cmd in (("tgfill-chrome", "form serve --yes"), ("tgfill-brave", "form clip --yes")):
            f = SC / name
            text = f.read_text()
            self.assertTrue(text.startswith("#!/data/data/com.termux/files/usr/bin/bash\n"))
            self.assertIn(f'python -m termux_grok {cmd} "$@"', text)
            self.assertIn('${TERMUX_GROK_DIR:-$HOME/termux-grok-kit}', text)
            self.assertTrue(os.access(f, os.X_OK), name)
        self.assertIn("termux-wake-lock", (SC / "tgfill-chrome").read_text())
        self.assertNotIn("termux-wake-lock", (SC / "tgfill-brave").read_text())
        self.assertTrue(os.access(INSTALL, os.X_OK))

    @unittest.skipUnless(BASH, "bash not found")
    def test_syntax(self):
        for f in (SC / "tgfill-chrome", SC / "tgfill-brave", INSTALL):
            subprocess.run([BASH, "-n", str(f)], check=True)

    @unittest.skipUnless(BASH, "bash not found")
    def test_install_skips_existing_unless_force(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            run = lambda *a: subprocess.run([BASH, str(INSTALL), *a], env=env,
                                            capture_output=True, text=True)
            r = run()
            self.assertEqual(r.returncode, 0, r.stderr)
            dest = Path(home) / ".shortcuts"
            for name in ("tgfill-chrome", "tgfill-brave"):
                self.assertTrue(os.access(dest / name, os.X_OK))
            self.assertIn("Termux:Widget", r.stdout)
            (dest / "tgfill-chrome").write_text("mine\n")
            r = run()
            self.assertIn("kept:", r.stdout)
            self.assertEqual((dest / "tgfill-chrome").read_text(), "mine\n")
            r = run("--force")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("backup:", r.stdout)
            self.assertEqual((dest / "tgfill-chrome").read_text(), (SC / "tgfill-chrome").read_text())
            baks = list(dest.glob("tgfill-chrome.bak-*"))
            self.assertEqual(len(baks), 1)
            self.assertEqual(baks[0].read_text(), "mine\n")
            self.assertEqual(run("--bogus").returncode, 2)


if __name__ == "__main__":
    unittest.main()
