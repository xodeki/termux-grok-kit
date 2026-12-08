# Changelog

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
