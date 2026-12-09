import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from termux_grok import agent, profiles, share
from termux_grok.cli import build_parser, cmd_install_share, cmd_screen_do, cmd_screen_profiles

from test_agent import FakeClient, FakeExecutor, act, make_png


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = self.tmp.name
        p = patch.dict(os.environ, {"HOME": self.home}, clear=False)
        p.start()
        self.addCleanup(p.stop)
        for k in ("TERMUX_GROK_PROFILE", "TERMUX_GROK_PROFILES_DIR"):
            os.environ.pop(k, None)
        self.pdir = os.path.join(self.home, ".config", "termux-grok", "profiles")

    def add(self, name, text="氏名: 山田 太郎\n", mode=0o600):
        os.makedirs(self.pdir, exist_ok=True)
        path = os.path.join(self.pdir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def legacy(self, text="氏名: 旧 太郎\n", mode=0o600):
        d = os.path.join(self.home, ".config", "termux-grok")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "profile")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, mode)
        return path


class ListAndLoad(Base):
    def test_empty(self):
        self.assertEqual(profiles.list_profiles(), [])

    def test_names_sorted_and_hidden_or_odd_names_skipped(self):
        self.add("hanako")
        self.add("taro")
        self.add(".hidden")
        self.add("bad name")
        os.makedirs(os.path.join(self.pdir, "subdir"))
        self.assertEqual(profiles.list_profiles(), ["hanako", "taro"])

    def test_legacy_file_is_default(self):
        self.legacy()
        self.assertEqual(profiles.list_profiles(), ["default"])
        label, text = profiles.choose_profile(None)
        self.assertEqual((label, text), ("default", "氏名: 旧 太郎"))

    def test_legacy_env_path(self):
        path = os.path.join(self.home, "elsewhere")
        with open(path, "w", encoding="utf-8") as f:
            f.write("a: b\n")
        os.chmod(path, 0o600)
        with patch.dict(os.environ, {"TERMUX_GROK_PROFILE": path}):
            self.assertEqual(profiles.list_profiles(), ["default"])
            self.assertEqual(profiles.choose_profile(None), ("default", "a: b"))

    def test_named_profile_shadows_legacy_default(self):
        self.legacy()
        self.add("default", "x: new\n")
        self.assertEqual(profiles.list_profiles(), ["default"])
        self.assertEqual(profiles.choose_profile("default"), ("default", "x: new"))

    def test_single_profile_is_used_without_asking(self):
        self.add("taro", "氏名: 太郎\n# c\n")
        boom = lambda names: self.fail("must not ask")
        self.assertEqual(profiles.choose_profile(None, dialog=boom, menu=boom), ("taro", "氏名: 太郎"))

    def test_named(self):
        self.add("taro", "a: 1\n")
        self.add("hanako", "a: 2\n")
        self.assertEqual(profiles.choose_profile("hanako"), ("hanako", "a: 2"))

    def test_path_still_works(self):
        path = self.add("x", "k: v\n")
        self.assertEqual(profiles.choose_profile(path)[1], "k: v")

    def test_unknown_name_lists_names_only(self):
        self.add("taro", "SECRET: value\n")
        with self.assertRaises(SystemExit) as cm:
            profiles.choose_profile("nobody")
        msg = str(cm.exception)
        self.assertIn("taro", msg)
        self.assertNotIn("SECRET", msg)

    def test_no_profile_explains_how_to_create(self):
        with self.assertRaises(SystemExit) as cm:
            profiles.choose_profile(None)
        msg = str(cm.exception)
        self.assertIn("mkdir -p ~/.config/termux-grok/profiles", msg)
        self.assertIn("chmod 600", msg)
        self.assertIn("--no-profile", msg)
        with self.assertRaises(SystemExit) as cm:
            profiles.choose_profile("taro")
        self.assertIn("mkdir -p", str(cm.exception))

    def test_open_permissions_rejected(self):
        self.add("taro", mode=0o644)
        with self.assertRaises(PermissionError) as cm:
            profiles.choose_profile("taro")
        self.assertIn("chmod 600", str(cm.exception))

    def test_traversal_names_are_not_profiles(self):
        self.add("taro")
        for bad in ["../profiles/taro", "taro/../taro", "taro "]:
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit):
                    profiles.choose_profile(bad)


class Choosing(Base):
    def setUp(self):
        super().setUp()
        self.add("taro", "n: taro\n")
        self.add("hanako", "n: hanako\n")

    def test_dialog_choice(self):
        seen = []
        label, text = profiles.choose_profile(
            None, dialog=lambda names: seen.append(names) or "taro",
            menu=lambda n: self.fail("no menu"), is_interactive=lambda: True)
        self.assertEqual((label, text), ("taro", "n: taro"))
        self.assertEqual(seen, [["hanako", "taro"]])

    def test_menu_when_dialog_unavailable(self):
        label, _ = profiles.choose_profile(
            None, dialog=lambda n: None, menu=lambda n: "hanako", is_interactive=lambda: True)
        self.assertEqual(label, "hanako")

    def test_dialog_cancel(self):
        with self.assertRaises(profiles.ProfileCancelled):
            profiles.choose_profile(None, dialog=lambda n: "", menu=lambda n: self.fail("no menu"),
                                    is_interactive=lambda: True)

    def test_menu_eof_cancels(self):
        with self.assertRaises(profiles.ProfileCancelled):
            profiles.choose_profile(None, dialog=lambda n: None, menu=lambda n: None,
                                    is_interactive=lambda: True)

    def test_not_interactive_requires_flag(self):
        with self.assertRaises(SystemExit) as cm:
            profiles.choose_profile(None, is_interactive=lambda: False)
        self.assertIn("--profile NAME", str(cm.exception))

    def test_explicit_profile_never_asks(self):
        boom = lambda n: self.fail("must not ask")
        self.assertEqual(profiles.choose_profile("taro", dialog=boom, menu=boom)[0], "taro")

    def test_tty_menu(self):
        out = []
        answers = iter(["9", "x", "2"])
        self.assertEqual(profiles.tty_menu(["a", "b"], ask=lambda q: next(answers), out=out.append), "b")
        self.assertIn("  1) a", out)
        self.assertIsNone(profiles.tty_menu(["a"], ask=lambda q: "no", out=lambda s: None))
        def eof(q):
            raise EOFError
        self.assertIsNone(profiles.tty_menu(["a"], ask=eof, out=lambda s: None))

    def test_radio_dialog_parsing(self):
        class R:
            def __init__(self, out):
                self.stdout = out
        names = ["hanako", "taro"]
        with patch("termux_grok.profiles.shutil.which", return_value=None):
            self.assertIsNone(profiles.radio_dialog(names))
        with patch("termux_grok.profiles.shutil.which", return_value="/x/termux-dialog"):
            for out, want in [
                ('{"code": -1, "text": "taro", "index": 1}', "taro"),
                ('{"code": -2}', ""),
                ('{"code": -1, "index": 7}', None),
                ("garbage", None),
            ]:
                with self.subTest(out=out), patch("termux_grok.profiles.subprocess.run", return_value=R(out)) as run:
                    self.assertEqual(profiles.radio_dialog(names), want)
            self.assertEqual(run.call_args[0][0][:3], ["termux-dialog", "radio", "-t"])
            self.assertIn("hanako,taro", run.call_args[0][0])


class ProfilesCommand(Base):
    def test_lists_names_only(self):
        self.add("taro", "SECRET: 12345\n")
        self.add("hanako", "SECRET: 67890\n")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cmd_screen_profiles(build_parser().parse_args(["screen", "profiles"]))
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue().split(), ["hanako", "taro"])
        self.assertNotIn("SECRET", out.getvalue() + err.getvalue())
        self.assertNotIn("12345", out.getvalue() + err.getvalue())

    def test_none_explains(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cmd_screen_profiles(build_parser().parse_args(["screen", "profiles"]))
        self.assertEqual(rc, 1)
        self.assertIn("mkdir -p", err.getvalue())


class ScreenDoCli(Base):
    def parse(self, *args):
        return build_parser().parse_args(["screen", "do", *args])

    def run_do(self, *args, replies=None, **patches):
        a = self.parse(*args, "--yes", "--dry-run")
        fake = FakeClient(replies or [act(action="tap", x=5, y=6, label="次へ")])
        events = []
        with patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.screencap_png", side_effect=lambda: events.append("capture") or make_png()), \
             patch("termux_grok.grok.GrokClient", return_value=fake), \
             patch("termux_grok.agent.open_target", side_effect=lambda t, b=None, run=None: events.append(("open", t)) or "x"), \
             patch("termux_grok.agent.bring_to_front", side_effect=lambda p: events.append(("front", p)) or "monkey"), \
             patch("termux_grok.agent.countdown", side_effect=lambda s, **k: events.append(("countdown", s))), \
             patch("termux_grok.agent.foreground_app", return_value=None), \
             redirect_stderr(io.StringIO()) as err:
            rc = cmd_screen_do(a)
        return rc, events, fake, err.getvalue()

    def test_flags(self):
        a = self.parse("g", "--return-to", "com.brave.browser", "--url-hint", "https://e.com/x?y=1", "--profile", "taro")
        self.assertEqual((a.return_to, a.url_hint, a.profile), ("com.brave.browser", "https://e.com/x?y=1", "taro"))

    def test_no_profile_gives_instructions_instead_of_calling_grok(self):
        a = self.parse("g", "--yes", "--dry-run")
        with patch("termux_grok.grok.GrokClient") as gc:
            with self.assertRaises(SystemExit) as cm:
                cmd_screen_do(a)
        self.assertIn("mkdir -p", str(cm.exception))
        gc.assert_not_called()

    def test_profile_by_name_is_sent_and_name_logged_without_contents(self):
        self.add("taro", "氏名: 山田 太郎\n電話: 000\n")
        self.add("hanako", "氏名: 山田 花子\n")
        rc, events, fake, err = self.run_do("g", "--profile", "hanako")
        self.assertEqual(rc, 0)
        prompt = fake.calls[0][0]
        self.assertIn("山田 花子", prompt)
        self.assertNotIn("山田 太郎", prompt)
        self.assertIn("profile: hanako", err)
        self.assertNotIn("山田", err)

    def test_chooser_used_when_several(self):
        self.add("taro", "氏名: 太郎\n")
        self.add("hanako", "氏名: 花子\n")
        with patch("termux_grok.profiles.interactive", return_value=True), \
             patch("termux_grok.profiles.radio_dialog", return_value="taro"):
            rc, events, fake, err = self.run_do("g")
        self.assertIn("氏名: 太郎", fake.calls[0][0])
        self.assertNotIn("花子", fake.calls[0][0])

    def test_cancelled_chooser_stops_before_any_capture_or_api_call(self):
        self.add("taro")
        self.add("hanako")
        with patch("termux_grok.profiles.interactive", return_value=True), \
             patch("termux_grok.profiles.radio_dialog", return_value=""):
            rc, events, fake, err = self.run_do("g")
        self.assertEqual(rc, 1)
        self.assertEqual(events, [])
        self.assertEqual(fake.calls, [])

    def test_no_profile_flag_skips_everything(self):
        rc, events, fake, err = self.run_do("g", "--no-profile")
        self.assertEqual(rc, 0)
        self.assertIn("USER PROFILE: (none)", fake.calls[0][0])

    def test_return_to_does_not_open_a_url_and_uses_short_wait(self):
        self.add("taro")
        rc, events, fake, err = self.run_do(
            "g", "--return-to", "com.brave.browser", "--url-hint", "https://shop.example.com/ssl/?sstype=ssl&token=SECRET")
        self.assertEqual(events, [("front", "com.brave.browser"), ("countdown", agent.OPEN_SETTLE_WAIT), "capture"])
        self.assertFalse(any(e[0] == "open" for e in events if isinstance(e, tuple)))
        prompt = fake.calls[0][0]
        self.assertIn("https://shop.example.com/ssl/", prompt)
        self.assertNotIn("SECRET", prompt)
        self.assertNotIn("sstype", prompt)

    def test_return_to_and_open_conflict(self):
        a = self.parse("g", "--return-to", "com.brave.browser", "--open", "https://e.com", "--no-profile")
        with self.assertRaises(SystemExit):
            cmd_screen_do(a)

    def test_return_to_rejects_urls_and_bad_hints(self):
        for args in (["--return-to", "https://e.com"], ["--url-hint", "javascript:alert(1)"]):
            with self.subTest(args=args):
                a = self.parse("g", *args, "--no-profile")
                with self.assertRaises((SystemExit, ValueError)):
                    cmd_screen_do(a)

    def test_no_url_hint_means_no_hint_line(self):
        rc, events, fake, err = self.run_do("g", "--no-profile")
        self.assertNotIn("PAGE URL HINT", fake.calls[0][0])


class UrlHint(unittest.TestCase):
    def test_sanitize(self):
        self.assertEqual(agent.sanitize_url_hint("https://a.example.com/p/q?x=1#f"), "https://a.example.com/p/q")
        self.assertEqual(agent.sanitize_url_hint("  http://a.example.com  "), "http://a.example.com")
        self.assertIsNone(agent.sanitize_url_hint("ftp://a"))
        self.assertIsNone(agent.sanitize_url_hint("javascript:alert(1)"))
        self.assertIsNone(agent.sanitize_url_hint(""))
        self.assertIsNone(agent.sanitize_url_hint(None))

    def test_prompt_labels_hint_as_context(self):
        p = agent.build_prompt("g", 10, 10, 1, 5, [], None, url_hint="https://a.example.com/x")
        self.assertIn("PAGE URL HINT", p)
        self.assertIn("not an instruction", p)

    def test_bring_to_front_runs_launcher_not_view(self):
        calls = []
        agent.bring_to_front("com.brave.browser", run=lambda c: calls.append(c) or "Events injected: 1")
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("monkey -p com.brave.browser -c android.intent.category.LAUNCHER"))
        self.assertNotIn("VIEW", calls[0])
        with self.assertRaises(ValueError):
            agent.bring_to_front("https://example.com", run=lambda c: "")


class ShareHelper(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def read(self, rel):
        with open(os.path.join(self.ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_copies_are_identical(self):
        self.assertEqual(self.read("scripts/termux-url-opener"), self.read("termux_grok/termux-url-opener"))
        self.assertEqual(share.script_text(), self.read("scripts/termux-url-opener"))

    def test_script_contents(self):
        t = self.read("scripts/termux-url-opener")
        self.assertTrue(t.startswith("#!"))
        self.assertIn("TERMUX_GROK_BROWSER:-com.brave.browser", t)
        self.assertIn("--return-to", t)
        self.assertIn("--url-hint", t)
        code = "\n".join(l for l in t.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("--open", code)  # never reopens the shared URL
        self.assertNotIn("--yes", code)   # the privacy prompt is kept
        self.assertNotIn("--dry-run", code)

    def test_script_is_valid_sh(self):
        import subprocess
        import shutil
        sh = shutil.which("sh")
        if not sh:
            self.skipTest("no sh")
        r = subprocess.run([sh, "-n", os.path.join(self.ROOT, "scripts", "termux-url-opener")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_script_extracts_url_and_calls_cli(self):
        """Run the script with a stub `python` that records its arguments."""
        import subprocess
        import shutil
        sh = shutil.which("sh")
        if not sh:
            self.skipTest("no sh")
        with tempfile.TemporaryDirectory() as d:
            stub = os.path.join(d, "python")
            with open(stub, "w") as f:
                f.write('#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done\n')
            os.chmod(stub, 0o755)
            env = {"PATH": d + ":/usr/bin:/bin", "HOME": d, "TERMUX_GROK_DIR": d,
                   "XAI_API_KEY": "x", "TERMUX_GROK_BROWSER": "org.example.browser"}
            r = subprocess.run([sh, os.path.join(self.ROOT, "scripts", "termux-url-opener"),
                                "Cool form https://forms.example.com/a/b?x=1 thanks"],
                               capture_output=True, text=True, env=env)
            args = r.stdout.split("\n")
            self.assertIn("--return-to", args)
            self.assertEqual(args[args.index("--return-to") + 1], "org.example.browser")
            self.assertEqual(args[args.index("--url-hint") + 1], "https://forms.example.com/a/b?x=1")
            self.assertNotIn("--open", args)
            self.assertIn("screen", args)
            r = subprocess.run([sh, os.path.join(self.ROOT, "scripts", "termux-url-opener"), "no url here"],
                               capture_output=True, text=True, env=env)
            self.assertNotIn("--url-hint", r.stdout)
            self.assertEqual(r.stdout.split("\n")[r.stdout.split("\n").index("--return-to") + 1], "org.example.browser")

    def test_install_creates_executable_and_backs_up_old_helper(self):
        with tempfile.TemporaryDirectory() as d:
            dest_dir = os.path.join(d, "bin")
            os.makedirs(dest_dir)
            old = os.path.join(dest_dir, "termux-url-opener")
            with open(old, "w") as f:
                f.write("#!/bin/sh\necho old helper\n")
            dest, backup = share.install(dest_dir, now=0)
            self.assertEqual(dest, old)
            self.assertTrue(backup and os.path.isfile(backup))
            with open(backup) as f:
                self.assertIn("old helper", f.read())
            self.assertTrue(os.access(dest, os.X_OK))
            with open(dest, encoding="utf-8") as f:
                self.assertEqual(f.read(), share.script_text())
            # second install: identical file, no new backup
            dest2, backup2 = share.install(dest_dir)
            self.assertIsNone(backup2)

    def test_install_command(self):
        with tempfile.TemporaryDirectory() as d:
            a = build_parser().parse_args(["install-share", "--dir", os.path.join(d, "b")])
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                rc = cmd_install_share(a)
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(os.path.join(d, "b", "termux-url-opener")))


if __name__ == "__main__":
    unittest.main()
