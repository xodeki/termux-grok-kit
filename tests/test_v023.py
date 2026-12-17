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
        for name, cmd in (("tgfill-serve", "form serve --yes"), ("tgfill-clip", "form clip --yes")):
            f = SC / name
            text = f.read_text()
            self.assertTrue(text.startswith("#!/data/data/com.termux/files/usr/bin/bash\n"))
            self.assertIn(f'python -m termux_grok {cmd} "$@"', text)
            self.assertIn('${TERMUX_GROK_DIR:-$HOME/termux-grok-kit}', text)
            self.assertTrue(os.access(f, os.X_OK), name)
        self.assertIn("termux-wake-lock", (SC / "tgfill-serve").read_text())
        self.assertIn("Chrome / Firefox / Brave", (SC / "tgfill-serve").read_text())
        self.assertNotIn("termux-wake-lock", (SC / "tgfill-clip").read_text())
        for old in ("tgfill-chrome", "tgfill-brave"):
            self.assertFalse((SC / old).exists(), old)       # merged into tgfill-serve in v0.2.10
        self.assertEqual(sorted(p.name for p in SC.iterdir()), ["otp", "tgfill-clip", "tgfill-serve"])
        self.assertTrue(os.access(INSTALL, os.X_OK))

    @unittest.skipUnless(BASH, "bash not found")
    def test_syntax(self):
        for f in (SC / "tgfill-serve", SC / "tgfill-clip", INSTALL):
            subprocess.run([BASH, "-n", str(f)], check=True)

    def visible(self, dest):
        """Names Termux:Widget would list: it skips files and folders whose name starts with a dot."""
        return sorted(p.name for p in dest.iterdir() if not p.name.startswith("."))

    @unittest.skipUnless(BASH, "bash not found")
    def test_install_skips_existing_unless_force(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            run = lambda *a: subprocess.run([BASH, str(INSTALL), *a], env=env,
                                            capture_output=True, text=True)
            r = run()
            self.assertEqual(r.returncode, 0, r.stderr)
            dest = Path(home) / ".shortcuts"
            for name in ("tgfill-serve", "tgfill-clip", "otp"):
                self.assertTrue(os.access(dest / name, os.X_OK))
            self.assertIn("Termux:Widget", r.stdout)
            self.assertFalse((dest / ".backup").exists())     # nothing to back up
            (dest / "tgfill-serve").write_text("mine\n")
            r = run()
            self.assertIn("kept:", r.stdout)
            self.assertEqual((dest / "tgfill-serve").read_text(), "mine\n")
            r = run("--force")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("backup:", r.stdout)
            self.assertEqual((dest / "tgfill-serve").read_text(), (SC / "tgfill-serve").read_text())
            baks = list((dest / ".backup").glob("tgfill-serve.bak-*"))
            self.assertEqual(len(baks), 1)
            self.assertEqual(baks[0].read_text(), "mine\n")
            # backups never show up in the widget: nothing matching *.bak-* outside .backup
            self.assertEqual(self.visible(dest), ["otp", "tgfill-clip", "tgfill-serve"])
            self.assertEqual(run("--bogus").returncode, 2)

    @unittest.skipUnless(BASH, "bash not found")
    def test_old_shortcuts_and_old_backups_move_to_hidden_backup_dir(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            dest = Path(home) / ".shortcuts"
            dest.mkdir()
            files = {"tgfill-chrome": "chrome\n", "tgfill-brave": "brave\n",
                     "tgfill-chrome.bak-20261217-100000": "b1\n", "otp.bak-20261216-090000": "b2\n",
                     "my-own.sh": "mine\n", "myshortcut.bak-1": "mine2\n"}
            for n, c in files.items():
                (dest / n).write_text(c)
            r = subprocess.run([BASH, str(INSTALL)], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.visible(dest), ["my-own.sh", "myshortcut.bak-1", "otp",
                                                  "tgfill-clip", "tgfill-serve"])
            self.assertEqual((dest / "my-own.sh").read_text(), "mine\n")
            self.assertEqual((dest / "myshortcut.bak-1").read_text(), "mine2\n")   # not ours: untouched
            bk = dest / ".backup"
            self.assertEqual((bk / "tgfill-chrome.bak-20261217-100000").read_text(), "b1\n")
            self.assertEqual((bk / "otp.bak-20261216-090000").read_text(), "b2\n")
            moved_chrome = [p for p in bk.glob("tgfill-chrome.bak-*") if p.name != "tgfill-chrome.bak-20261217-100000"]
            self.assertEqual(len(moved_chrome), 1)
            self.assertEqual(moved_chrome[0].read_text(), "chrome\n")
            moved_brave = list(bk.glob("tgfill-brave.bak-*"))
            self.assertEqual(len(moved_brave), 1)
            self.assertEqual(moved_brave[0].read_text(), "brave\n")
            self.assertIn("moved old shortcut:", r.stdout)
            self.assertIn("moved old backup:", r.stdout)
            # running again changes nothing
            before = sorted(p.name for p in bk.iterdir())
            r = subprocess.run([BASH, str(INSTALL)], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("moved", r.stdout)
            self.assertEqual(sorted(p.name for p in bk.iterdir()), before)


class OtpShortcut(unittest.TestCase):
    def test_file(self):
        f = SC / "otp"
        text = f.read_text()
        self.assertTrue(text.startswith("#!/data/data/com.termux/files/usr/bin/bash\n"))
        self.assertIn('python -m termux_grok otp "$@"', text)
        self.assertIn('${TERMUX_GROK_DIR:-$HOME/termux-grok-kit}', text)
        self.assertIn("read -r", text)                       # the widget window stays open at the end
        self.assertIn("termux-wake-lock", text)              # waiting up to 300 s
        self.assertTrue(os.access(f, os.X_OK))
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        # nothing of its own is printed except the closing prompt; no address, key or token in the file
        self.assertNotRegex(code, r"[\w.+-]+@[\w-]+\.[\w.]+")   # no e-mail address
        for bad in ("XAI_API_KEY", "PASSWORD", "cat ", ".env", "--show-source"):
            self.assertNotIn(bad, code)
        self.assertEqual([l for l in code.splitlines() if l.strip().startswith(("echo", "printf"))],
                         ["echo", "printf 'Press Enter to close. '"])

    @unittest.skipUnless(BASH, "bash not found")
    def test_syntax(self):
        subprocess.run([BASH, "-n", str(SC / "otp")], check=True)

    @unittest.skipUnless(BASH, "bash not found")
    def test_installed_and_runs_otp_then_waits_for_enter(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, TERMUX_GROK_DIR=home)
            subprocess.run([BASH, str(INSTALL)], env=env, capture_output=True, text=True, check=True)
            dest = Path(home) / ".shortcuts" / "otp"
            self.assertTrue(os.access(dest, os.X_OK))
            self.assertEqual(dest.read_text(), (SC / "otp").read_text())
            bindir = Path(home) / "bin"
            bindir.mkdir()
            stub = bindir / "python"
            stub.write_text('#!/bin/sh\necho "CALL: $*"\nexit 3\n')
            stub.chmod(0o755)
            env["PATH"] = str(bindir) + ":" + env["PATH"]
            r = subprocess.run([BASH, str(dest), "--copy"], env=env, input="\n",
                               capture_output=True, text=True, timeout=20)
            self.assertIn("CALL: -m termux_grok otp --copy", r.stdout)
            self.assertIn("Press Enter to close.", r.stdout)
            self.assertEqual(r.returncode, 3)                # otp's exit status is kept
