# Changelog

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
