"""Command line entry point:  python -m termux_grok <command>"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime

from . import __version__



def _warmup_rish(holder: dict) -> None:
    """Start a persistent rish shell while we wait for mail (avoids ~1–2s startup)."""
    from . import shizuku
    if not shizuku.available():
        return
    try:
        holder["shell"] = shizuku.Rish()
    except Exception:
        pass  # _try_type_digits will retry or warn


def _close_rish(shell) -> None:
    if shell is None:
        return
    try:
        shell.close()
    except Exception:
        pass


def _try_type_digits(code: str, shell=None) -> float | None:
    """Type the code via rish. Return elapsed seconds on success, else None.

    Missing or failing rish is a warning, not an error: the code has already
    been printed, and vibrate/copy should still run. A pre-started `shell`
    skips rish startup; if it is missing we try to open one now.
    """
    from . import shizuku
    own = False
    if shell is None:
        if not shizuku.available():
            print("rish not found; skipped typing (use --no-type to silence)", file=sys.stderr)
            return None
        try:
            shell = shizuku.Rish()
            own = True
        except Exception as e:
            print(f"rish failed; skipped typing (use --no-type to silence): {e}", file=sys.stderr)
            return None
    t0 = time.time()
    try:
        shell.type_digits(code)
    except Exception as e:
        print(f"rish failed; skipped typing (use --no-type to silence): {e}", file=sys.stderr)
        return None
    finally:
        if own:
            _close_rish(shell)
    return time.time() - t0


def cmd_otp(a) -> int:
    import threading
    import time
    from . import mail, otp
    accounts = mail.load_accounts(a.accounts_file)
    if a.only:
        accounts = [x for x in accounts if a.only.lower() in x.user.lower()]
    started_at = time.time()
    if a.copy:
        # Harmless Termux:API probe only — never reads or writes the clipboard.
        threading.Thread(target=otp.warmup_termux_api, daemon=True).start()
    rish_holder: dict = {}
    rish_thread = None
    if a.type:
        # Open rish while IMAP wait runs so typing does not pay startup (~1–2s).
        rish_thread = threading.Thread(target=_warmup_rish, args=(rish_holder,), daemon=True)
        rish_thread.start()
    if not a.quiet:
        print(f"started {otp.format_local_time(started_at)}", file=sys.stderr)
        print(
            f"Waiting up to {a.timeout:.0f}s for a one-time code on {len(accounts)} "
            f"account(s) [{getattr(a, 'mode', 'hybrid')}, {getattr(a, 'mailbox', 'INBOX')}"
            f", {getattr(a, 'poll_method', 'noop')}]...",
            file=sys.stderr,
        )
    # quiet hides timing/status, but connection problems are always reported.
    health = otp.WatchHealth(accounts)
    res = otp.wait_for_code(
        accounts,
        timeout=a.timeout,
        mode=getattr(a, "mode", "hybrid"),
        mailbox=getattr(a, "mailbox", "INBOX"),
        poll_method=getattr(a, "poll_method", "noop"),
        health=health,
    )
    if not res:
        if rish_thread is not None:
            rish_thread.join(timeout=2)
        _close_rish(rish_holder.get("shell"))
        if health.all_auth_failed:
            print(
                "stopped: IMAP login was rejected for every account (see above) / "
                "停止: すべてのアカウントで IMAP ログインが拒否されました（上を参照）",
                file=sys.stderr,
            )
            return 2
        print("timeout: no code received", file=sys.stderr)
        return 1
    # Print the code first so a slow clipboard never delays seeing it.
    print(res["code"], flush=True)
    printed_at = time.time()
    printed_s = printed_at - res.get("received_at", printed_at)
    type_s = None
    copy_box: dict = {}
    copy_thread = None
    if a.copy:
        def _copy():
            t0 = time.time()
            try:
                otp.copy_to_clipboard(res["code"])
            finally:
                copy_box["s"] = time.time() - t0
        copy_thread = threading.Thread(target=_copy, daemon=True)
        copy_thread.start()
    if rish_thread is not None:
        rish_thread.join(timeout=8)
    if a.type:
        type_s = _try_type_digits(res["code"], shell=rish_holder.get("shell"))
    _close_rish(rish_holder.get("shell"))
    if a.vibrate:
        otp.vibrate()
    finished_at = time.time()  # does not wait for Termux:API clipboard
    if not a.quiet:
        for line in otp.format_timing_report(
            started_at=started_at,
            received_at=res.get("received_at", finished_at),
            finished_at=finished_at,
            printed_s=printed_s,
            type_s=type_s,
            mail_date=res.get("date") or "",
            internaldate=res.get("internaldate"),
            detected_via=res.get("detected_via"),
            noticed_at=res.get("noticed_at"),
        ):
            print(line, file=sys.stderr)
        if getattr(a, "show_source", False):
            sender = mail.format_sender(
                res.get("from_header") or "",
                own_addresses=[res.get("account") or ""],
            )
            subject = res.get("subject") or ""
            print(f"(from {sender}: {subject})", file=sys.stderr)
    if copy_thread is not None:
        copy_thread.join(timeout=20)
        if not a.quiet and "s" in copy_box:
            print(f"copied in {copy_box['s']:.2f}s", file=sys.stderr)
    return 0


def cmd_triage(a) -> int:
    from . import mail, triage
    from .grok import GrokClient
    accounts = mail.load_accounts(a.accounts_file)
    msgs = mail.recent_messages(accounts[0], limit=a.limit)
    if not msgs:
        print("no messages")
        return 0
    if a.dry_run:
        print("--- instructions ---\n" + triage.INSTRUCTIONS.replace("{lang}", a.lang))
        print("--- prompt that WOULD be sent to api.x.ai ---\n" + triage.build_prompt(msgs))
        return 0
    client = GrokClient()
    rows = triage.triage(msgs, client, lang=a.lang)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            i = int(r.get("id", 0)) - 1
            subj = msgs[i][1] if 0 <= i < len(msgs) else "?"
            flag = "!" if r.get("urgent") else " "
            print(f"{flag} [{r.get('category','?'):<14}] {subj[:50]}\n    {r.get('summary','')}")
    return 0


DEFAULT_SCREENSHOT_DIRS = (
    "/sdcard/Pictures/Screenshots",
    "/sdcard/DCIM/Screenshots",
    # Termux after termux-setup-storage:
    os.path.expanduser("~/storage/pictures/Screenshots"),
    os.path.expanduser("~/storage/dcim/Screenshots"),
)
SCREENSHOT_STALE_AFTER = 10 * 60  # seconds; warn but still ask y/N


def find_latest_screenshot(dirs=None) -> str | None:
    """Return the newest .png (any case) under the given directories, or None."""
    latest_path = None
    latest_mtime = -1.0
    for d in (dirs or DEFAULT_SCREENSHOT_DIRS):
        if not os.path.isdir(d):
            continue
        try:
            for name in os.listdir(d):
                if not name.lower().endswith(".png"):
                    continue
                full = os.path.join(d, name)
                if not os.path.isfile(full):
                    continue
                st = os.stat(full)
                if st.st_mtime > latest_mtime:
                    latest_mtime = st.st_mtime
                    latest_path = full
        except OSError:
            continue
    return latest_path


def format_screenshot_age(mtime: float, now: float | None = None) -> str:
    """Human age plus local clock, e.g. 'taken 3 min ago, 06:35:12'."""
    now = time.time() if now is None else now
    age = max(0.0, now - mtime)
    taken = datetime.fromtimestamp(mtime).strftime("%H:%M:%S")
    if age < 60:
        rel = f"{int(age)} sec ago"
    elif age < 3600:
        rel = f"{int(age // 60)} min ago"
    elif age < 86400:
        rel = f"{int(age // 3600)} hr ago"
    else:
        rel = f"{int(age // 86400)} day ago" if int(age // 86400) == 1 else f"{int(age // 86400)} days ago"
        taken = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
    return f"taken {rel}, {taken}"


def cmd_screen(a) -> int:
    from .grok import GrokClient
    from .shizuku import finalize_png, screencap_png
    if a.image:
        with open(a.image, "rb") as f:
            png = finalize_png(f.read())
    elif getattr(a, "capture", False):
        png = screencap_png()
    else:
        latest = find_latest_screenshot()
        if latest:
            mtime = os.path.getmtime(latest)
            age = time.time() - mtime
            print(
                f"using latest screenshot: {os.path.basename(latest)} "
                f"({format_screenshot_age(mtime)})",
                file=sys.stderr,
            )
            if age >= SCREENSHOT_STALE_AFTER:
                print(
                    "warning: this screenshot is older than 10 minutes; "
                    "it may not be the screen you meant to send.",
                    file=sys.stderr,
                )
            with open(latest, "rb") as f:
                png = finalize_png(f.read())
        else:
            print("no saved screenshot found; capturing live screen via Shizuku...", file=sys.stderr)
            png = screencap_png()
    if a.save:
        with open(a.save, "wb") as f:
            f.write(png)
        print(f"saved {a.save} ({len(png)} bytes)", file=sys.stderr)
    if not a.yes:
        ans = input("This sends a screenshot to api.x.ai. Screens can show private data. Continue? [y/N] ")
        if ans.strip().lower() != "y":
            return 1
    try:
        client = GrokClient()
        print(client.ask(a.prompt, images=[png], max_output_tokens=800,
                         instructions="You are an Android accessibility helper. Be concise."))
    except Exception as e:
        if "invalid_image" in str(e):
            raise RuntimeError(
                str(e) + "\nThe API rejected the image. Capture with "
                "--save shot.png and inspect the file, or pass a known-good PNG with --image."
            ) from e
        raise
    return 0


def cmd_screen_do(a) -> int:
    """`screen do`, then a short vibration + toast when it ends (done, stopped, interrupted or failed
    with an error). `--no-vibrate` turns that off; without Termux:API nothing happens."""
    from . import agent
    a._summary = None
    status = "error"
    try:
        rc = _screen_do(a)
        status = "done" if rc == 0 else "stopped"
        return rc
    except KeyboardInterrupt:
        status = "interrupted"
        raise
    finally:
        if getattr(a, "_run_started", False) and not getattr(a, "no_vibrate", False):
            agent.notify_finished(a._summary or f"termux-grok: {status}")


def _save_ui_hooks(directory: str, observe, dump_ui):
    """--save-ui DIR: keep every UI dump the run reads (XML, on this phone only; it contains the page
    text and what was typed) so a wrong label or target can be examined afterwards."""
    d = os.path.abspath(os.path.expanduser(directory))
    os.makedirs(d, mode=0o700, exist_ok=True)
    count = [0]

    def keep(xml):
        if xml:
            count[0] += 1
            p = os.path.join(d, f"ui_{count[0]:04d}.xml")
            try:
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(xml)
            except OSError:
                pass
        return xml

    print(f"saving every UI dump to {d} (local only; it contains page text and what was typed)", file=sys.stderr)
    new_observe = None
    if observe is not None:
        def new_observe(use_tree=True):
            frame, xml = observe(use_tree)
            keep(xml)
            return frame, xml
    new_dump = None
    if dump_ui is not None:
        def new_dump():
            return keep(dump_ui())
    return new_observe, new_dump


def _screen_do(a) -> int:
    from . import agent, profiles, shizuku
    from .grok import GrokClient
    if a.max_steps < 1:
        raise SystemExit("--max-steps must be at least 1")
    if a.max_batch < 1:
        raise SystemExit("--max-batch must be at least 1")
    if not 0.1 <= a.keyboard_limit <= 1.0:
        raise SystemExit("--keyboard-limit must be between 0.1 and 1.0")
    if a.image_size < 0 or not 1 <= a.jpeg_quality <= 100:
        raise SystemExit("--image-size must be 0 or more and --jpeg-quality 1-100")
    if a.wait is not None and a.wait < 0:
        raise SystemExit("--wait must be 0 or more")
    if a.open:
        agent.open_commands(a.open, a.browser)  # validate early
    elif a.browser:
        raise SystemExit("--browser needs --open URL")
    if a.return_to:
        if a.open:
            raise SystemExit("use either --open (loads a page) or --return-to (resumes an app), not both")
        agent.classify_open_target(a.return_to)
        if agent.classify_open_target(a.return_to) != "package":
            raise SystemExit("--return-to expects an Android package name, e.g. com.brave.browser")
    url_hint = agent.sanitize_url_hint(a.url_hint)
    if a.url_hint and not url_hint:
        raise SystemExit("--url-hint expects an http(s) URL")
    profile = None
    if not a.no_profile:
        try:
            label, profile = profiles.choose_profile(a.profile)
        except profiles.ProfileCancelled:
            print("profile selection cancelled", file=sys.stderr)
            return 1
        print(f"profile: {label}", file=sys.stderr)
    profile, secrets = profiles.split_secrets(profile)   # a password line is never sent to the API
    if a.allow_passwords and not secrets.get("password"):
        raise SystemExit("--allow-passwords needs a 'password: ...' line in the chosen profile")
    if secrets and not a.allow_passwords:
        print("profile has a password line; it is not sent and not used (add --allow-passwords to fill "
              "password fields with it)", file=sys.stderr)
    if not a.yes:
        extra = " and your local profile text" if profile else ""
        ans = input(
            f"Each step sends a screenshot{extra} to api.x.ai. Screens can show private data. Continue? [y/N] "
        )
        if ans.strip().lower() != "y":
            return 1
    a._run_started = True      # from here on the end of the run is announced (vibration)
    if not shizuku.available():
        raise RuntimeError("`rish` not found. screen do needs Shizuku + rish (see README).")
    from . import grok, imaging
    model = a.model or os.environ.get("XAI_DO_MODEL") or grok.DO_DEFAULT_MODEL
    if a.reasoning_effort == "omit":
        effort = None
    else:
        effort = a.reasoning_effort or grok.default_reasoning_effort(model)
    client = GrokClient(model=model)
    ask_kwargs = {"reasoning_effort": effort} if effort else {}
    prepare = imaging.Downscaler(a.image_size, a.jpeg_quality,
                                 log=lambda s: print(s, file=sys.stderr)) if a.image_size > 0 else None
    print(
        f"goal: {a.goal}\n(max {a.max_steps} steps"
        f"{', DRY RUN' if a.dry_run else ''}"
        f"{', profile loaded' if profile else ''}; Ctrl-C to stop)\n"
        f"model: {model}, reasoning: {effort or 'default'}; "
        + (f"screenshots: JPEG q{a.jpeg_quality}, long edge {a.image_size}px"
           if prepare else "screenshots: full PNG")
        + f"; batch up to {a.max_batch} actions"
        + ("; targets: screenshot coordinates only" if a.no_ui_tree else "; targets: UI tree (exact element bounds)")
        + ("; passwords: filled from the profile" if a.allow_passwords else "; passwords: left for you"),
        file=sys.stderr,
    )
    if a.open:
        used = agent.open_target(a.open, a.browser)
        print(f"opened {a.open} ({used})", file=sys.stderr)
    elif a.return_to:
        used = agent.bring_to_front(a.return_to)
        print(f"brought {a.return_to} to the front without opening a URL ({used})", file=sys.stderr)
    if a.wait is not None:
        wait = a.wait
    else:
        wait = agent.OPEN_SETTLE_WAIT if (a.open or a.return_to) else agent.DEFAULT_WAIT
    agent.countdown(wait)
    if a.dry_run:
        # read-only: one-shot rish calls, no persistent input shell
        device, observe, capture, dump_ui = None, None, shizuku.screencap_png, agent.oneshot_dump_ui
    else:
        device = agent.RishExecutor()   # one persistent rish shell: capture, UI tree and input
        observe = getattr(device, "observe", None)
        dump_ui = getattr(device, "dump_ui", None)
        capture = None if observe else shizuku.screencap_png
    if a.save_ui:
        observe, dump_ui = _save_ui_hooks(a.save_ui, observe, dump_ui)
    executor = device
    if device is not None and hasattr(device, "save_clipboard"):
        device.save_clipboard()   # all text goes in by paste; your clipboard is put back at the end
    try:
        res = agent.run_agent(
            a.goal, client=client, observe=observe, capture=capture, dump_ui=dump_ui, executor=executor,
            use_tree=not a.no_ui_tree, verify=not a.no_verify, auto_scroll=not a.no_auto_scroll,
            secrets=secrets, allow_passwords=a.allow_passwords,
            profile=profile, max_steps=a.max_steps, dry_run=a.dry_run, delay=a.delay,
            action_delay=a.action_delay, max_batch=a.max_batch, keyboard_limit=a.keyboard_limit,
            prepare=prepare, ask_kwargs=ask_kwargs,
            foreground=((lambda: agent.foreground_app(run=lambda c: device.shell.run(c)))
                        if hasattr(device, "shell") else agent.foreground_app),
            url_hint=url_hint,
            confirm=(lambda q: agent.smart_confirm(q, notify=not a.no_alert)),
        )
    finally:
        if device is not None:
            if hasattr(device, "restore_clipboard"):
                device.restore_clipboard()
            device.close()
    t = res.timings
    if t:
        print(f"timing total {t.get('total', 0):.1f}s: capture {t.get('capture', 0):.1f}s, "
              f"prepare {t.get('prepare', 0):.1f}s, api {t.get('api', 0):.1f}s, exec {t.get('exec', 0):.1f}s; "
              f"{t.get('actions', 0)} action(s) in {res.steps} step(s)", file=sys.stderr)
    if prepare is not None and prepare.method_name != "png":
        print(f"screenshots downscaled with {prepare.method_name}", file=sys.stderr)
    if res.skipped:
        print("password fields left for you: " + ", ".join(res.skipped), file=sys.stderr)
    if res.problems:
        print("left empty or not confirmed: " + "; ".join(res.problems), file=sys.stderr)
    print(f"result: {res.status} after {res.steps} step(s)", file=sys.stderr)
    bits = [f"termux-grok: {res.status} after {res.steps} step(s)"]
    if res.skipped:
        bits.append(f"{len(res.skipped)} password field(s) for you")
    if res.problems:
        bits.append(f"{len(res.problems)} field(s) not filled")
    a._summary = "; ".join(bits)
    return 0 if res.ok else 1


def cmd_screen_profiles(a) -> int:
    from . import profiles
    names = profiles.list_profiles()
    if not names:
        print(profiles.how_to_create(), file=sys.stderr)
        return 1
    for n in names:
        print(n)
    return 0


def cmd_install_share(a) -> int:
    from . import share
    dest, backup = share.install(a.dir)
    if backup:
        print(f"kept your previous helper as {backup}", file=sys.stderr)
    print(f"installed {dest}")
    print("In Brave: Share -> Termux. Set TERMUX_GROK_BROWSER if you do not use com.brave.browser.",
          file=sys.stderr)
    return 0


def cmd_ntp(a) -> int:
    from .ntp import get_offset
    off, srv = get_offset()
    print(f"clock offset vs {srv}: {off:+.3f} s (positive = device clock is behind)")
    return 0


# ---------------------------------------------------------------------------- form (v0.2.0)
BOOKMARK_NAME = "tgfill"


def _form_profile(a):
    from . import profiles
    if getattr(a, "no_profile", False):
        return None, None
    try:
        return profiles.choose_profile(a.profile)
    except profiles.ProfileCancelled:
        raise SystemExit("cancelled (no profile chosen)")


def _form_confirm(a, label) -> bool:
    from .form import privacy_notice
    print(privacy_notice(label), file=sys.stderr)
    if a.yes:
        return True
    try:
        return input("Continue? [y/N] ").strip().lower() == "y"
    except EOFError:
        return False


def _form_done(a, summary: str) -> None:
    if getattr(a, "no_vibrate", False):
        return
    from .agent import notify_finished
    notify_finished(summary)


def cmd_form_bookmarklet(a) -> int:
    from . import form
    cfg = form.load_config(create=True, rotate=a.rotate, port=a.port)
    if a.full:
        bm = form.build_bookmarklet(cfg["token"], cfg["port"])
    else:
        bm = form.build_loader(cfg["token"], cfg["port"])
    out = os.path.expanduser(a.out or form.BOOKMARKLET_PATH)
    form._write_private(out, bm + "\n")
    copied = False if a.no_copy else form.clipboard_set(bm)
    if a.print:
        print(bm)
    err = lambda s: print(s, file=sys.stderr)
    kind = "full inline" if a.full else "loader"
    err(f"bookmarklet ({kind}): {len(bm)} characters, saved to {out} (chmod 600; it contains your token, keep it private)")
    if len(bm) > form.BOOKMARK_LIMIT:
        err(f"WARNING: {len(bm)} characters is over {form.BOOKMARK_LIMIT}. Brave on Android cuts a bookmark URL at "
            "5,000 characters, so this will not work there. Use the default loader (without --full).")
    err("copied to the clipboard" if copied else
        "not copied (no termux-clipboard-set): open the file and copy it, or use --print")
    if a.rotate:
        err("NEW token: the old bookmarklet no longer works; replace the bookmark's URL.")
    if not a.full:
        err("The loader fetches the full code from `termux-grok form serve` each time you tap it, so `form serve` "
            "must be running, and a `git pull` needs no new bookmark (only a new token or port does). If the page "
            "cannot reach 127.0.0.1, its panel says why and offers 'Bridge tab' and 'Paste code' "
            "(after `termux-grok form copy-code`). On sites with a strict CSP use Bridge tab.")
    err(f"""
Register it in Brave (or Chrome), or replace the URL of the old bookmark:
  1. Open any page, tap the star / "Add bookmark" (Brave: ⋮ menu -> ☆).
  2. Edit that bookmark: Name = {BOOKMARK_NAME}   URL = delete everything, long-press, Paste.
  3. Save.
Use it on a form:
  1. In Termux: termux-grok form serve   (keep it running)
  2. In Brave, on the form page: tap the address bar, type {BOOKMARK_NAME}, tap the bookmark suggestion
     (the one with the star). Opening it from the bookmarks list does NOT work.
  3. The first time, allow "local network / localhost access" if the browser asks.""")
    return 0


def cmd_form_copy_code(a) -> int:
    from . import form
    cfg = form.load_config()
    if not cfg.get("token"):
        raise SystemExit("no token yet: run `termux-grok form bookmarklet` first and register the bookmark")
    text = form.signed_code(cfg["token"])
    if a.print:
        print(text)
    if a.no_copy:
        copied = False
    else:
        copied = form.clipboard_set(text)
    err = lambda s: print(s, file=sys.stderr)
    err(f"signed form code: {len(text)} characters (no token inside; signed with it)")
    if copied:
        err("Copied. In Brave, on the form: tap the bookmarklet, then 'Paste code' in its panel "
            "(allow pasting if asked). It runs in copy / paste mode: 'Copy form data' -> `termux-grok form map` "
            "-> 'Paste & fill'.")
    elif not a.print:
        raise SystemExit("not copied (no termux-clipboard-set: pkg install termux-api); use --print")
    return 0


def cmd_form_clip(a) -> int:
    from . import form
    cfg = form.load_config()
    if not cfg.get("token"):
        raise SystemExit("no token yet: run `termux-grok form bookmarklet` first and register the bookmark")
    if not os.environ.get("XAI_API_KEY"):
        from . import envfile
        raise SystemExit("XAI_API_KEY is not set: " + envfile.hint())
    label, text = _form_profile(a)
    if not _form_confirm(a, label):
        print("cancelled", file=sys.stderr)
        return 1
    mapper = form.make_mapper(text, model=a.model)

    def keypress(timeout: float) -> bool:
        import select
        try:
            r, _, _ = select.select([sys.stdin], [], [], timeout)
        except (OSError, ValueError):
            time.sleep(timeout)
            return False
        if r:
            return sys.stdin.readline() != ""
        return False

    print("termux-grok form clip: clipboard mode (no localhost needed; fallback when the page cannot reach Termux). "
          "Enter = copy the code again, Ctrl+C = stop.", file=sys.stderr, flush=True)
    try:
        form.clip_loop(cfg["token"], mapper, keypress=keypress if sys.stdin.isatty() else None,
                       notify=None if a.no_vibrate else _notify_quiet, interval=a.interval)
    except KeyboardInterrupt:
        pass
    return 0


def _notify_quiet(msg: str) -> None:
    from .agent import notify_finished
    notify_finished(msg)


def cmd_form_serve(a) -> int:
    from . import form
    cfg = form.load_config(port=a.port)
    if not cfg.get("token"):
        raise SystemExit("no token yet: run `termux-grok form bookmarklet` first and register the bookmark")
    if not os.environ.get("XAI_API_KEY"):
        from . import envfile
        raise SystemExit("XAI_API_KEY is not set: " + envfile.hint())
    label, text = _form_profile(a)
    if not _form_confirm(a, label):
        print("cancelled", file=sys.stderr)
        return 1
    mapper = form.make_mapper(text, model=a.model)

    def report(r: dict) -> None:
        needs = r.get("needs") if isinstance(r.get("needs"), list) else []
        msg = (f"filled {int(r.get('filled') or 0)}, skipped {int(r.get('skipped') or 0)}, "
               f"needs you {len(needs)}")
        print(f"  page: {msg}", file=sys.stderr, flush=True)
        for n in needs[:30]:
            print(f"    needs you: {str(n)[:80]}", file=sys.stderr)
        _form_done(a, "termux-grok form: " + msg)

    port = cfg["port"]
    try:
        srv = form.FormServer(port, cfg["token"], mapper, on_report=report)
    except OSError as e:
        raise SystemExit(f"cannot listen on 127.0.0.1:{port} ({e}); is another `form serve` running? "
                         "Use --port (and run `form bookmarklet --port N` again)")
    print(f"termux-grok form serve: listening on 127.0.0.1:{srv.port} (this phone only), profile "
          f"{label or '(none)'}. Tap the bookmarklet on a form. Ctrl+C to stop.", file=sys.stderr, flush=True)
    if a.idle:
        print(f"It stops by itself after {a.idle:g} minutes without a request (--idle 0: never).",
              file=sys.stderr, flush=True)
    why = form.serve_until_idle(srv, a.idle)
    if why == "idle":
        print("form serve: stopped (idle). Start it again when you need it.", file=sys.stderr)
    return 0


def cmd_form_map(a) -> int:
    from . import form
    if a.input in (None, "clipboard"):
        raw = form.clipboard_get()
        if raw is None:
            raise SystemExit("no termux-clipboard-get (pkg install termux-api); use --in FILE or --in -")
    elif a.input == "-":
        raw = sys.stdin.read()
    else:
        with open(os.path.expanduser(a.input), encoding="utf-8") as f:
            raw = f.read()
    try:
        schema = form.sanitize_schema(json.loads(raw))
    except ValueError:
        raise SystemExit("the clipboard / input is not form data from the bookmarklet "
                         "(tap 'Copy form data' in the page first)")
    label, text = _form_profile(a)
    if not _form_confirm(a, label):
        print("cancelled", file=sys.stderr)
        return 1
    print(f"form: {len(schema['fields'])} field(s); asking Grok…", file=sys.stderr, flush=True)
    v = form.make_mapper(text, model=a.model)(schema)
    print(form.summarize(v), file=sys.stderr)
    out = json.dumps({"tg": 1, "mapping": v.mapping()}, ensure_ascii=False)
    if a.print:
        print(out)
    if form.clipboard_set(out):
        print("The result is on the clipboard: go back to the browser and tap 'Paste & fill'.", file=sys.stderr)
    elif not a.print:
        print(out)
    _form_done(a, f"termux-grok form map: {len(v.fills)} to fill")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="termux_grok", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    o = sub.add_parser("otp", help="wait for an e-mailed one-time code (local only)")
    o.add_argument("--accounts-file", help="accounts file (default: $TERMUX_GROK_ACCOUNTS or ~/.config/termux-grok/accounts); always merged with env")
    o.add_argument("--only", help="substring filter on account address")
    o.add_argument("--timeout", type=float, default=300)
    o.add_argument(
        "--copy",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="copy to clipboard (termux-api); off by default",
    )
    o.add_argument(
        "--type",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="type digits into the focused field via Shizuku/rish (default: on)",
    )
    o.add_argument(
        "--vibrate",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="vibrate when the code arrives (default: on)",
    )
    o.add_argument("--quiet", action="store_true",
                   help="print only the code on stdout (no timing or status on stderr)")
    o.add_argument(
        "--show-source",
        action="store_true",
        help="print sender display name/domain and subject (never your mailbox address)",
    )
    o.add_argument(
        "--mode",
        choices=("hybrid", "idle", "poll"),
        default="hybrid",
        help="IMAP watch mode: hybrid (IDLE + 0.5s STATUS poll, default), idle, or poll",
    )
    o.add_argument(
        "--mailbox",
        default="INBOX",
        help="IMAP mailbox to watch (default INBOX; Gmail category tabs still land in INBOX)",
    )
    o.add_argument(
        "--poll-method",
        choices=("noop", "examine", "status"),
        default="noop",
        help="poll connection method (default noop: NOOP+STATUS on selected INBOX)",
    )
    o.set_defaults(fn=cmd_otp)

    t = sub.add_parser("triage", help="classify/summarise recent mail with the Grok API")
    t.add_argument("--accounts-file")
    t.add_argument("--limit", type=int, default=10)
    t.add_argument("--lang", default="Japanese")
    t.add_argument("--json", action="store_true")
    t.add_argument("--dry-run", action="store_true", help="show what would be sent; no API call")
    t.set_defaults(fn=cmd_triage)

    s = sub.add_parser("screen", help="describe the latest screenshot (or live screen) with Grok vision")
    s.add_argument("--image", help="use a specific PNG file")
    s.add_argument("--capture", action="store_true", help="capture live screen via Shizuku instead of latest screenshot")
    s.add_argument("--save", metavar="PATH", help="write the captured (or loaded) PNG to PATH")
    s.add_argument("--prompt", default="Describe what is on this Android screen and list the tappable controls.")
    s.add_argument("--yes", action="store_true", help="skip the privacy confirmation")
    s.set_defaults(fn=cmd_screen)
    ss = s.add_subparsers(dest="screen_cmd", required=False)
    d = ss.add_parser(
        "do",
        help="agent loop: screenshot + UI tree -> Grok -> a batch of actions via rish, repeat",
        description="Screenshot-driven agent (one step at a time, not real-time video). "
                    "Stops and asks y/N before anything that submits, sends or buys.",
    )
    d.add_argument("goal", help='what to do, e.g. "抽選応募フォームを入力して。送信は押さないで"')
    d.add_argument("--max-steps", type=int, default=30,
                   help="step limit (default 30; screens the CLI only scrolls past without asking Grok "
                        "count too)")
    d.add_argument("--dry-run", action="store_true", help="plan the next action and print it; execute nothing")
    d.add_argument("--yes", action="store_true",
                   help="skip the privacy notice only; submit/purchase confirmations are never skipped")
    d.add_argument("--delay", type=float, default=0.5,
                   help="seconds to let the UI settle after a batch, before the next screenshot (default 0.5)")
    d.add_argument("--action-delay", type=float, default=0.2,
                   help="pause between actions inside one batch and between tap and type in a fill (default 0.2)")
    d.add_argument("--max-batch", type=int, default=8,
                   help="most actions executed per screenshot (default 8; 1 = one action per step)")
    d.add_argument("--keyboard-limit", type=float, default=0.55, metavar="FRACTION",
                   help="where the keyboard is assumed to start (fraction of the screen height) when the app "
                        "is not resized by it; targets below are scrolled to or the keyboard is hidden (default 0.55)")
    d.add_argument("--no-ui-tree", action="store_true",
                   help="do not read the UI tree (uiautomator); Grok answers with screenshot coordinates only")
    d.add_argument("--no-auto-scroll", action="store_true",
                   help="do not scroll through the whole page; Grok sees only the current screen and may end "
                        "the run with 'done' at any time (v0.1.4 behaviour)")
    d.add_argument("--no-verify", action="store_true",
                   help="do not read each field back after typing (faster, less safe)")
    d.add_argument("--save-ui", metavar="DIR",
                   help="save every UI dump (XML) of the run into DIR on this phone, for diagnosing a wrong "
                        "label or field; the files contain page text and what was typed, so keep them private")
    d.add_argument("--no-vibrate", action="store_true",
                   help="do not vibrate (termux-vibrate -d 300) and show a toast when the run ends "
                        "(needs Termux:API; skipped silently without it)")
    d.add_argument("--allow-passwords", action="store_true",
                   help="fill password fields with the 'password:' line of the profile (never sent to the API). "
                        "Without it password fields are skipped and left for you")
    d.add_argument("--model", metavar="NAME",
                   help="Grok model for screen do (default grok-4.3, or $XAI_DO_MODEL; $XAI_MODEL is not used here)")
    d.add_argument("--reasoning-effort", choices=["none", "low", "medium", "high", "xhigh", "omit"],
                   help="reasoning effort (default: none on grok-4.3, low on grok-4.5/4.6/4.7, otherwise not sent; "
                        "'omit' sends nothing)")
    d.add_argument("--image-size", type=int, default=1024, metavar="PX",
                   help="long edge of the uploaded screenshot in pixels; coordinates are mapped back "
                        "(default 1024; 0 uploads the full PNG)")
    d.add_argument("--jpeg-quality", type=int, default=70, metavar="Q", help="JPEG quality 1-100 (default 70)")
    d.add_argument("--profile", metavar="NAME",
                   help="profile name from ~/.config/termux-grok/profiles/ (chmod 600); a file path also works. "
                        "Without it: the only profile, or a chooser when there are several")
    d.add_argument("--no-profile", action="store_true", help="do not read or send any profile")
    d.add_argument("--return-to", metavar="PACKAGE",
                   help="bring this app (e.g. com.brave.browser) back to the front WITHOUT opening a URL "
                        "(use for share mode; resumes the existing page)")
    d.add_argument("--url-hint", metavar="URL",
                   help="the page URL as context for Grok only (query string removed); it is not opened")
    d.add_argument("--wait", type=float, default=None,
                   help="countdown in seconds before the first screenshot so you can switch apps "
                        "(default 5; 3 after --open; 0 disables)")
    d.add_argument("--open", metavar="URL|PACKAGE",
                   help="open an http(s) URL (e.g. a Google Form) or launch an app by package name first")
    d.add_argument("--browser", metavar="PACKAGE",
                   help="with --open URL: open it in this browser, e.g. com.brave.browser")
    d.add_argument("--no-alert", action="store_true",
                   help="do not notify/vibrate when a confirmation is needed")
    d.set_defaults(fn=cmd_screen_do)
    pr = ss.add_parser("profiles", help="list profile names (never their contents)")
    pr.set_defaults(fn=cmd_screen_profiles)

    fm = sub.add_parser("form", help="fill a web form in Brave/Chrome with a bookmarklet + local server (v0.2.0)",
                        description="Bookmarklet reads the form, Grok maps it to your profile (JSON only), "
                                    "tested code in the page fills it. Never submits.")
    fs = fm.add_subparsers(dest="form_cmd", required=True)
    fb = fs.add_parser("bookmarklet", help="make the bookmarklet (with your secret token) and copy it")
    fb.add_argument("--port", type=int, help=f"port of `form serve` (default {8765}; saved)")
    fb.add_argument("--rotate", action="store_true", help="new token; the old bookmarklet stops working")
    fb.add_argument("--out", metavar="FILE", help="where to save it (default ~/.config/termux-grok/bookmarklet.txt)")
    fb.add_argument("--full", action="store_true",
                    help="the old full inline bookmarklet (~29,000 characters, works without `form serve` but "
                         "Brave on Android cuts bookmark URLs at 5,000); default: a short loader")
    fb.add_argument("--print", action="store_true", help="also print it on stdout")
    fb.add_argument("--no-copy", action="store_true", help="do not copy it to the clipboard")
    fb.set_defaults(fn=cmd_form_bookmarklet)
    fc = fs.add_parser("copy-code", help="copy the full fill code (signed) for the bookmarklet's 'Paste code' "
                                         "(when the page cannot reach 127.0.0.1)")
    fc.add_argument("--print", action="store_true", help="also print it on stdout")
    fc.add_argument("--no-copy", action="store_true", help="do not copy it to the clipboard")
    fc.set_defaults(fn=cmd_form_copy_code)
    fv = fs.add_parser("serve", help="local server for the bookmarklet (127.0.0.1 only)")
    fm2 = fs.add_parser("map", help="copy/paste mode: map form data from the clipboard, put the result back")
    fl = fs.add_parser("clip", help="clipboard mode, fallback when the page cannot reach Termux (e.g. some Brave builds): "
                                    "keeps the signed code on the clipboard and maps form data that appears there")
    fl.add_argument("--interval", type=float, default=1.0, help="seconds between clipboard checks (default 1)")
    fl.set_defaults(fn=cmd_form_clip)
    for x in (fv, fm2, fl):
        x.add_argument("--profile", metavar="NAME", help="profile name (default: the only one, or a chooser)")
        x.add_argument("--no-profile", action="store_true", help="send no profile (nothing will be filled)")
        x.add_argument("--yes", action="store_true", help="skip the privacy notice")
        x.add_argument("--model", metavar="NAME", help="Grok model (default grok-4.3, or $XAI_FORM_MODEL)")
        x.add_argument("--no-vibrate", action="store_true", help="no vibration / toast when done")
    fv.add_argument("--port", type=int, help="port (default: the one saved by `form bookmarklet`)")
    fv.add_argument("--idle", type=float, default=30, metavar="MIN",
                    help="stop after MIN minutes without a request from the bookmarklet (default 30; 0 = never)")
    fv.set_defaults(fn=cmd_form_serve)
    fm2.add_argument("--in", dest="input", metavar="FILE|-|clipboard",
                     help="form data from a file, stdin (-) or the clipboard (default)")
    fm2.add_argument("--print", action="store_true", help="also print the result on stdout")
    fm2.set_defaults(fn=cmd_form_map)

    i = sub.add_parser("install-share", help="install the Android Share-to-Termux helper (~/bin/termux-url-opener)")
    i.add_argument("--dir", default="~/bin", help="install directory (default ~/bin)")
    i.set_defaults(fn=cmd_install_share)

    n = sub.add_parser("ntp", help="show device clock offset against NTP")
    n.set_defaults(fn=cmd_ntp)
    return p


def main(argv=None) -> int:
    from . import envfile
    envfile.load()          # a fresh Termux session needs no `set -a && . ./.env`
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # concise errors for CLI users
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
