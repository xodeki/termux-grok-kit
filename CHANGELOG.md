# Changelog

## v0.1.5

Fixes a v0.1.4 phone run on a long registration form in Brave: text landed one field too early (the フリガナ field got the kanji name, the e-mail field the katakana), ASCII was mangled by the Japanese keyboard, element ids changed between dumps, fields further down were never reached, and each field took several seconds.

- **Wait for focus before inserting text.** After a tap the CLI polls `dumpsys input_method` (the keyboard's `StartInput` counter, about 0.2 s per check, up to 1.5 s) until the field has focus, taps once more if it does not, and only then clears and inserts. When the counter cannot be read it waits 0.6 s and the read-back decides.
- **All text is pasted, never typed through the keyboard app.** `termux-clipboard-set` (run in parallel with the tap), Ctrl+A + DEL to clear (DEL × length before Android 13), then `KEYCODE_PASTE` (279). `input text` is no longer used (it went through the Japanese IME: `たろ＠えaｍｐぇ。こｍ`). The user's clipboard is saved at the start and restored at the end; after a password it is emptied first. Termux:API is now required for `screen do`; without it only ASCII falls back to `input text`, with a warning.
- **Stable element ids and a field ledger.** Elements are matched across dumps and scrolls by resource-id or label plus their position on the page (scroll offset estimated from the elements that match), so an id keeps its number. Each element's state is in the prompt (`[done, value checked]`, `[password: left for the user]`, `[FAILED: …]`), with a `SEEN EARLIER` list of off-screen fields. Verified fields are never filled again; an id that scrolled away is scrolled back to; unknown ids are rejected.
- **The whole page is filled.** After a batch the CLI scrolls about 60 % of a screen (hiding the keyboard first), reads the tree again and calls Grok only when there is something new. `done` is refused until the end of the page has been seen (the page stops moving, scrolls only part of the way, or two scrolls show nothing new). Required fields (`*`, `必須`) still empty are listed at the end, next to the password fields left for the user. `--no-auto-scroll` restores the v0.1.4 behaviour. `--max-steps` default is now 30.
- **Dropdowns, radios and checkboxes.** New `select` action (`{"type":"select","id":11,"option":"東京都"}`): the CLI opens the list, scrolls it to the option, picks it and checks the result. Radio buttons and checkboxes are listed as `radio`/`check` with their state and are verified after the tap. Clickable `<label>` nodes in Chromium pages are used as labels.
- **Fewer UI dumps.** A dump costs about 2–2.5 s on a phone. Fields of one screen are now checked together with one dump (plus one when a low field makes the page jump as the keyboard opens), text that landed in the wrong field is repaired from that dump, and the dump is reused as the next step's tree. Hiding the keyboard no longer needs a new dump; a field hidden under the keyboard is tapped at its known position. In the simulator (2.2 s per dump, focus after 0.5 s) a screen of four text fields and a radio button takes about 2 s per action, and the whole test form about 3.4 s per element with 3 Grok calls. These are simulated numbers, not phone measurements.
- Tests: 341 tests. New `tests/brave_sim.py`, a synthetic shell-level simulator of a long Brave registration form that drives the real rish executor (late focus, ignored taps, the keyboard shrinking the page, only on-screen fields in a dump, `input text` mangled like a Japanese IME, a scrolling 都道府県 popup), and `tests/test_v015.py` (values in the right fields, nothing typed through `input text`, passwords skipped and listed, scrolling to the end before `done`, stable ids across scrolls, scrolling back to an old id, clearing before Android 13, the clipboard fallback, simulated timings). The simulator was not compared with a real phone.

## v0.1.4

Fixes the v0.1.3 phone run where text landed in the wrong fields (taps hit the labels, so focus never moved) and coordinates mixed real-screen and downscaled pixels.

- **Targets from the UI tree.** Every step reads the Android UI hierarchy (`uiautomator dump`, through rish) next to the screenshot. Input boxes (EditText, including form fields inside a Brave/Chrome WebView), buttons and checkboxes become a numbered list with labels, current values, hints and resource-ids. Grok answers with element ids (`{"type":"fill","id":3,"text":"..."}`) and the CLI taps the exact centre of that element's bounds. The browser's address bar is not listed (and its URL is not sent). An empty first WebView dump is retried once.
- **One coordinate space for the fallback.** Without a usable tree, x,y are always pixels of the image that was sent (its size is in the prompt), validated against that size and mapped to real pixels. The step history now stays in that same space (v0.1.3 showed real-screen pixels in the history, so Grok copied them, e.g. y=1195 on a 1024-pixel image). Grok is told to tap inside the input box, never on its label.
- **Reliable typing.** Before typing, the old text is deleted (MOVE_END + DEL × its length; Ctrl+A on Android 13+ in coordinate mode). After typing, the field is read back from the tree. If the value is wrong, a field that received the text by mistake is put back, focus on the target is checked, and the fill is retried once; if it still fails, the batch stops and Grok sees the current screen. `--no-verify` skips the read-back.
- **Fields under the keyboard.** Instead of stopping the batch, the CLI hides the keyboard (BACK, only when `dumpsys input_method` reports it as shown) or scrolls the field into view with a slow swipe, reads the tree again and continues.
- **Faster capture.** `screencap` without `-p` (raw pixels, no PNG compression on the phone) is written to `/sdcard/Download/.termux_grok_screen.raw` and read directly, in parallel with `uiautomator dump`, all in one persistent rish shell (v0.1.3 started rish several times per step and had the phone encode a PNG). Raw frames go straight to Pillow/ffmpeg or are PNG-encoded locally. The foreground app is taken from the tree instead of an extra `dumpsys` call. Without `termux-setup-storage`, the old PNG route is used and a note is printed.
- **Passwords.** Password fields (`password="true"` or a パスワード/password label) are skipped and listed at the end (`password fields left for you: ...`). Text Grok supplies for a password field is never typed. With a `password: ...` line in the profile **and** `--allow-passwords`, the CLI types that value itself. The line is always stripped from the profile before sending, so it never reaches the API, the logs or the history; after a non-ASCII password the clipboard is emptied.
- Confirmations also check the element's real text from the tree (a tap on "送信する" asks y/N even if Grok calls it "next"), and the prompt shows that text.
- New flags: `--allow-passwords`, `--no-ui-tree`, `--no-verify`. `--keyboard-limit` is now only used when the app is not resized by the keyboard.
- Tests: 318 tests. New uiautomator-format XML fixtures (synthetic, same structure as real dumps): a Brave WebView registration form, the same form with the keyboard up, an empty first WebView dump and a native login screen. Also a form simulator that reproduces the phone failure.

## v0.1.3

`screen do` is much faster: fewer Grok round trips, smaller uploads, a faster model, shorter waits.

- **Batch actions.** Grok may reply `{"actions":[...]}` with several actions per screenshot (cap: `--max-batch`, default 8). New combined **`fill`** action (tap the field, then type). The next screenshot is taken only to verify, scroll or continue. A single action object is still accepted.
- **Safety kept.** A batch stops before any submit-like action (`ask_confirm`, a risky `tap`, or a `fill` labelled 送信/応募/購入/…): it needs the usual y/N and the rest of the batch is dropped. A swipe/back also ends the batch, and after the first text entry targets below `--keyboard-limit` (55 % of the screen height) wait for a new screenshot because the keyboard covers them. Invalid replies are rejected as a whole; nothing is half-executed. `--dry-run` prints the planned batch.
- **Smaller screenshots.** The PNG is shrunk to a JPEG (long edge 1024 px, quality 70) before upload, and coordinates are mapped back to real screen pixels (`--image-size`, `--jpeg-quality`; `0` = full PNG). Uses Pillow, `ffmpeg` or ImageMagick, whichever exists (`pkg install python-pillow` recommended); otherwise it falls back to the full PNG with a hint.
- **Faster default model for `screen do`:** `grok-4.3` with `reasoning.effort = none` (images supported; the only Grok 4.x model that can disable reasoning). `--model`, `$XAI_DO_MODEL` and `--reasoning-effort` override it; `$XAI_MODEL` is not used for `screen do`. If the API rejects the reasoning setting, the call is retried once without it.
- **Less waiting.** `--delay` default 1.0 → 0.5 s; new `--action-delay` (0.2 s) between actions in a batch.
- **Timings.** Every step prints `capture / prepare / api / exec` seconds; the run ends with totals.
- Tests: 274 (new `tests/test_batch.py`), CI also runs the real JPEG downscale tests with Pillow.

## v0.1.2

Share-from-Brave workflow and multiple profiles for `screen do`.

- **`--return-to <package>`**: brings an app (e.g. `com.brave.browser`) back to the front **without opening a URL**, so the existing page is resumed instead of reloaded (reopening a session/SSL URL with `--open` could give a 404). Recommended for share mode. `--open <package>` does the same. `--return-to` and `--open` cannot be combined.
- **`--url-hint <url>`**: the shared URL is passed to Grok as context only (scheme/host/path; query string and fragment are removed) and is never opened.
- **Multiple profiles**: one file per person in `~/.config/termux-grok/profiles/<name>` (chmod 600 enforced). `--profile <name>` selects one (a file path still works). With several profiles and no `--profile`, you choose (`termux-dialog radio`, else a numbered terminal menu). `screen profiles` lists names only. The legacy `~/.config/termux-grok/profile` / `$TERMUX_GROK_PROFILE` file still works and is named `default`.
- **No profile = clear instructions** on how to create one, instead of letting Grok fail (`--no-profile` runs without personal data). The CLI logs only the profile name.
- **Share helper**: `scripts/termux-url-opener` and `python -m termux_grok install-share` (installs to `~/bin/termux-url-opener`, keeping a timestamped backup of a different existing file). It extracts the URL from the shared text, passes `--url-hint`, returns to `$TERMUX_GROK_BROWSER` (default `com.brave.browser`), lets you pick a profile, and uses a generic "fill the form, don't press submit" goal. The privacy prompt and submit confirmations are unchanged.
- `profile.example` is replaced by `profiles.example/` (`taro`, `hanako`; fake data).

## v0.1.1

`screen do` fixes for running it from Termux against another app (e.g. a Google Form in Brave).

- **Countdown before the first screenshot** (`--wait N`): 5 s by default, 3 s after `--open`, so you can switch to the target app. `--wait 0` disables it.
- **`--open <url|package>`**: opens an `http(s)` URL with `am start -a android.intent.action.VIEW` through rish (fallback `termux-open-url`), optionally in a chosen browser with `--browser <package>` (e.g. `com.brave.browser`); a package name is launched with `monkey` (fallback `am start`).
- **Foreground-app check**: at each capture the CLI reads `dumpsys window | grep mCurrentFocus` through rish. If Termux is in front, a Grok answer of `done` is ignored (warning printed) and the tool looks again; after a few tries it fails instead of reporting success. The foreground package is passed to Grok, and the system prompt tells Grok to answer `wait`, never `done`, when the screen is the Termux terminal.
- **Confirmations over other apps**: when a submit-like tap needs your OK and Termux is not in front, a Termux:API dialog (`termux-dialog confirm`) is shown, with a notification and vibration (`--no-alert` disables those). Falls back to the terminal `y/N`.
- README (EN/JA) has `--open` examples for a Google Form URL in Brave.

## v0.1.0

- `screen do "<goal>"`: screenshot-driven agent loop with Grok vision and Shizuku/`rish`; stops and asks y/N before submit/send/purchase-like taps; `--dry-run`, `--max-steps`, optional local profile.
- `otp`, `triage`, `screen`, `ntp`; GitHub Actions CI.
