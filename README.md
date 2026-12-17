# termux-grok-kit

[![CI](https://github.com/xodeki/termux-grok-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/xodeki/termux-grok-kit/actions/workflows/ci.yml)

<p align="center"><img src="docs/demo.gif" alt="Demo: tap tgfill in the browser and a registration form is filled in about a second" width="300"></p>

<p align="center"><sub>One tap fills a real registration form; passwords, consent and submit are left to you. The shop name and address bar are blurred. <a href="docs/demo.mp4">MP4</a></sub></p>

Small, dependency-free Python tools for **Termux on Android**, built around the **Grok API (api.x.ai)**.

- **`form`** (new in v0.2.0) – fill the web form you are looking at in Chrome, Firefox or Brave on Android with one tap: a bookmarklet reads the form, Grok maps your profile to its fields (JSON only, checked on the phone), tested code fills the page. Never submits. [Details below.](#headline-v020-form--fill-a-web-form-in-chrome--firefox--brave-with-one-tap)
- `screen do "<goal>"` – the fallback for apps and pages a bookmarklet cannot reach: a screenshot-driven phone agent powered by **Grok vision**: it looks at the screen, asks Grok for the next action as strict JSON, runs it with `input` through Shizuku/`rish`, and repeats. It stops and asks y/N before anything that submits, sends or buys. [Details below.](#fallback-screen-do)
- `otp` – wait for a one-time code that arrives in *your own* mailbox (IMAP), then print / copy / type it. Runs 100% locally.
- `triage` – classify and summarise your recent e-mails with **Grok** (Responses API). One-time codes and other long numbers are masked on-device before anything is sent.
- `screen` – describe an Android screen with **Grok vision** (no actions). By default it uses the newest saved screenshot; `--capture` takes a live shot through Shizuku/`rish`, or pass any PNG with `--image`.
- `ntp` – show how far your device clock is from NTP time.

Pure standard library (Python ≥ 3.9). No scraping, no bypassing of any site's protections, and nothing is ever submitted or bought without your explicit y/N.

> English first, 日本語は [下](#日本語) にあります。

## Headline (v0.2.0): `form` – fill a web form in Chrome / Firefox / Brave with one tap

A **bookmarklet** reads the form on the page you are looking at, `termux-grok` on the same phone asks **Grok** which profile value goes into which field, and the bookmarklet fills the page. Grok only answers a JSON mapping `{field → value | option | tick}`; it never writes code. The code that runs in the page is fixed, lives in [`termux_grok/js/form_core.js`](termux_grok/js/form_core.js) and is tested in CI.

**What it does**

1. *Read.* Every visible input, select, textarea, checkbox and radio (also in same-origin iframes) gets a stable ref (`data-tg-ref`). For each one: tag/type, name, id, autocomplete, placeholder, required, maxlength, the options of a select, the current value (never a password) and its **label** – `<label for>`, a wrapping `<label>`, `aria-labelledby`, `aria-label`, the text in the field's own box (so a label that comes *after* its input in the page source still belongs to it), the nearest text above it on screen, then the text before it.
2. *Map.* The schema goes to `termux-grok form serve` on `127.0.0.1` (secret token). It calls `POST https://api.x.ai/v1/chat/completions` with a strict JSON schema, then **checks the answer**: the ref must exist, a select value must be one of its options (exact value or exact text, never a default), the value must fit `maxlength` (a phone or postal code may lose its hyphens to fit; nothing is cut), every typed value must come from your profile (so text a page writes into its labels cannot be filled in), no password fields, no consent / terms boxes, no read-only fields, nothing twice. A confirm field (`メールアドレス（確認用）`) gets the value of the field it confirms. The profile's `住所:` line is split into 都道府県 / 市区町村 / それ以降の住所 as before.
3. *Fill.* In page order, with the browser's own value setter and `input` / `change` / `blur` events (React / Vue forms see it). After the postal code it waits 0.5 s so the shop's own address lookup can run, and fields that already hold the right value are left alone. Filled fields get a green outline, fields for you an orange one, and a small panel says **Filled / Skipped / Needs you** (passwords, consent boxes, required fields the profile has nothing for). The phone vibrates when it is done (`--no-vibrate`). **It never presses submit and never ticks consent / terms boxes.**

**30-second setup** (phone, Termux; `XAI_API_KEY` in `~/termux-grok-kit/.env`, a profile in `~/.config/termux-grok/profiles/`, Termux:API app + `pkg install termux-api`)

```sh
pip install --upgrade git+https://github.com/xodeki/termux-grok-kit
termux-grok form bookmarklet      # makes a short loader (~4,000 characters) with your token and copies it
```

Add it as a bookmark: open any page → ⋮ → ☆ (add bookmark) → ⋮ → Bookmarks → long-press the new bookmark → **Edit** → Name `tgfill`, URL: delete everything and **paste** → save. (Brave keeps at most 5,000 characters of a bookmark URL; the loader stays under that even when every `'` is stored as `%27`. `form bookmarklet --full` makes the old 29,000-character inline one for desktop. `git pull` needs no new bookmark unless the release notes say so; a new token or port does.)

**Chrome on Android (recommended)**

```sh
termux-grok form serve            # choose the profile, confirm, keep it running
```

On the form: tap the **address bar**, type **`tgfill`**, tap the suggestion with the ☆. **The first time**, Chrome asks to let the site access devices on your **local network** – allow it. **If Android says the site cannot ask for permission** (「このサイトは権限を要求できません。他のアプリのバブルやオーバーレイをすべて閉じてから…」), an app is drawing over the screen: close overlay / bubble apps (password-manager bubbles such as Dashlane, chat bubbles, screen filters / blue-light apps, Termux:Float), tap `tgfill` again and **Allow**. Check the page, then press the shop's button yourself. In a phone test with Chrome, 9 fields were filled in about one second after the permission was allowed.

`form serve` prints one line per request – method, path, the requesting site (host only) and the status, e.g. `GET /tgfill.js from shop.example.com -> 200` – and never a token or a value. If you tap `tgfill` and **no line appears**, the browser stopped the request before it reached Termux (permission, filter list, CSP).

**Brave on Android: `form serve` works too.** Tested on one Android phone, Dec 2026, no settings changed: `form serve` and the `tgfill` bookmarklet filled the form in Brave, like in Chrome. Start it the same way:

```sh
termux-grok form serve            # choose the profile, confirm, keep it running
```

On the form: tap `tgfill` from the address bar, as in Chrome (see above).

**Fallback: clipboard mode (`form clip`).** If the page cannot reach Termux (for example an older Brave build or a site that blocks `127.0.0.1`), use `form clip`, which needs no localhost at all: `termux-grok form clip` (choose the profile, confirm; copies the signed code; keep it running).

1. In the browser, on the form: tap `tgfill`. The loader cannot reach Termux, so it reads the clipboard, **checks the signature** of the code `form clip` put there and runs it. The code copies the form data (labels, options, current values; never passwords) and says *form data copied*.
2. Switch to Termux. `form clip` sees the form data, asks Grok, checks the answer, puts the code **plus the mapping, signed** on the clipboard and vibrates.
3. Switch back to Brave and tap `tgfill` again: the form is filled.

The first time, Brave may ask to let the site **see text and images copied to the clipboard** – allow it (the same overlay rule applies). If it does not allow reading, the panel shows **Paste code**: tap it and paste into the box. In `form clip`, Enter copies the code again (for example after you copied something else); Ctrl+C stops it. A mapping is used only on the page it was made for (the page gets a random form id when the data is copied); on another page or after a reload, the first tap starts over.

**Never runs unverified clipboard text.** Whatever is on the clipboard runs only if it starts with `/*tgcode:<HMAC-SHA256>*/` and the HMAC – keyed with the token in your bookmark, computed over the whole code *and* the mapping in it – verifies with WebCrypto (`crypto.subtle.verify`). Any other text, a changed byte or a code signed with another token is refused (*bad signature, not run*). This needs an `https://` page (WebCrypto); on plain `http://` it is refused.

*Other fallbacks.* If the loader can load the code but the later `/v1/map` request is blocked, the panel switches to **copy / paste mode** (**Copy form data** → `termux-grok form map` → **Paste & fill**). **Bridge tab** (in the failure panel) opens `http://127.0.0.1:PORT/bridge` as its own tab, which talks to `form serve` from its own origin and passes messages to the form tab – untested on a phone. A site whose CSP forbids `eval` cannot run the code at all: the panel says so; use `screen do` there.

**Safety**

* The server listens on **127.0.0.1 only**, checks the `Host` header, needs the **secret token** (`~/.config/termux-grok/form.json`, mode 600) in every request, accepts at most 1 MB, one form at a time, and stops after 30 idle minutes (`--idle`). `form bookmarklet --rotate` makes a new token (the old bookmark stops working).
* **Your profile goes to xAI**, together with the form's labels, options and current values. **Not sent:** password lines of the profile, password fields, the page URL. The log shows counts and labels, never values.
* **No password filling** in `form` mode, not even opt-in: the value would have to pass through page-visible JavaScript, and the browser's own password manager does this better. `screen do --allow-passwords` is unchanged.
* Nothing is submitted, nothing is bought; consent / terms boxes are always left for you.

**What works where (researched; phone results marked)**

* **When the loader fails** it shows a panel listing each step that failed and why: `fetch: HTTP 401 (token mismatch: remake the bookmark)`, `fetch: TypeError: Failed to fetch (blocked before termux-grok, or serve not running)`, `CSP blocked connect-src`, `script tag: load error`, `eval: EvalError`, `inline script: blocked`, `clipboard: no signed code (in Termux: termux-grok form clip)`, `clipboard: bad signature, not run (N chars)`, `bridge: popup blocked` – with the next step: the overlay tip, the Chrome permission, clipboard mode as a fallback, or `screen do`.
* **Chrome on Android – works (phone-tested; in v0.2.4 also on a strict-CSP page).** Local Network Access (Chrome 142+; the permission covers `fetch`, subresources and subframes) asks once per site: *"… wants to access devices on your local network"*. Android blocks that dialog while an app draws over the screen, which looked like "nothing happens" in the v0.2.1 test. `127.0.0.1` counts as potentially trustworthy, so `http://127.0.0.1` from an `https://` page is not mixed content; the prompt appears only on `https://` pages. `form serve` also answers the Private Network Access preflight (`Access-Control-Allow-Private-Network: true`).
* **Brave on Android – `form serve` works (tested on one Android phone, Dec 2026, no settings changed).** If the page cannot reach Termux (for example an older Brave build or a site that blocks `127.0.0.1`), use `form clip` as a fallback. *Older info:* earlier phone tests found that a public page could not reach `127.0.0.1` in Brave, even with Shields off for the site. Research that was not checked point by point on a phone: Brave's filter list had rules that block a public site's requests to localhost, and a localhost permission setting existed; later Brave versions move that permission to Chromium's Local Network Access.
* **Firefox on Android – works (phone-tested, v0.2.4).** The form fill worked on a phone in Firefox for Android, including a registration page with a strict Content-Security-Policy (no `unsafe-eval`, `127.0.0.1` not allowed). Chrome for Android was also confirmed on a phone on the same strict-CSP page (v0.2.4). This does not mean every page works in either browser.
* **Overlay apps:** Android refuses permission dialogs (local network, clipboard) while another app draws on top. Close the bubble / overlay, tap again, Allow.
* **Starting a bookmarklet on Android:** only from the address bar suggestion (type its name). Opening it from the bookmarks list loads it without the page; pasting `javascript:` into the address bar drops the `javascript:` part.
* **The loader** tries, in order: (1) `fetch` of `http://127.0.0.1:PORT/tgfill.js` with the token in a header, run with `new Function` (or, if the page forbids eval, as an inline `<script>`); (1b) if the fetch fails: signed code from the clipboard; (2) `<script src="http://127.0.0.1:PORT/tgfill.js?t=TOKEN">`; (3) the failure panel with **Paste code**, **Bridge tab**, **Close**. `/tgfill.js` is served only with a valid token.
* A page whose **Content-Security-Policy** (`connect-src`) does not allow `http://127.0.0.1` blocks the request → clipboard mode works there too (it needs no request). A CSP without `unsafe-eval` no longer blocks the code (v0.2.4: it is run as an inline `<script>`, which only needs `'unsafe-inline'`).
* **Strict-CSP sites (v0.2.4):** a page whose CSP has no `unsafe-eval` and does not allow `127.0.0.1` in `connect-src` / `script-src` blocks the fetch, the clipboard-free script tag and `new Function`; the panel then says *This site's CSP blocks localhost: tap **Bridge tab***. Tap it: a second tab (served by `form serve`, not restricted by the page's CSP) fetches the code and passes it to the page with `postMessage`; the page runs it as an inline script and every later request (the form → Grok → mapping) goes through that tab. Come back to the form tab after the bridge tab says *Code sent*. Still only the JSON mapping comes back, and nothing is submitted. Confirmed on a phone in Chrome and Firefox for Android (v0.2.4) on one such page. If the page forbids inline scripts too, the panel says so (`form bookmarklet --full` or `screen do`).
* **ARIA-based forms and Trusted Types pages (v0.2.5).** Hosted form builders draw choices as `div`s (`role=radio` / `role=checkbox` / `role=listbox`, questions in `role=heading`, `aria-labelledby`) and often send `require-trusted-types-for 'script'` plus a nonce-based `script-src`. On such a page v0.2.4 read the text boxes only and the loader died silently (`new Function`, an inline script and `script.src` all throw a `TypeError` there). Now: the loader makes a Trusted Types policy (`termux-grok`) and runs the code as an inline script that carries the page's own nonce; each step that fails is named in the panel, and an exception in the loader's own steps is shown there too (nothing dies silently). `form_core.js` reads every `role=radio` / `role=checkbox` as one field (label = the option, group = the question from `aria-labelledby`, required from `aria-required` or the `*`), and every `role=listbox` as a select with its `role=option` items. Filling clicks the one radio / option whose value or text is **exactly** the chosen one, checks that the page took the click (`aria-checked` / `aria-selected`) and otherwise reports it; consent / terms checkboxes are never ticked, no default is ever picked, a required question without an answer in the profile is listed under *Needs you*. The dropdown (`role=listbox`) path is written from the common markup and tested on a synthetic form only. Checked in headless Chrome against a copy of a public hosted form's real markup served with its real CSP headers.
* **Paste code** now uses a text box in the panel when the browser will not let the page read the clipboard (`prompt()` cut a long paste at about 5,000 characters, and the signed code is about 24,000, so it showed *bad signature*). A failed check shows how many characters were pasted.
* **Clipboard privacy:** clipboard mode puts the form data (labels and current values, no passwords) and then the mapping (your profile values for that form) on the clipboard; other apps that can read the clipboard can see them until you copy something else.

**Known limits:** fields in cross-origin iframes or closed shadow DOM are not seen; custom widgets that are not real inputs (a styled dropdown made of `<div>`s) are not filled; the token is visible to the page's own scripts while the bookmarklet runs, so a hostile page could reuse it while `form serve` runs (it would only get your profile values that fit its form – what filling its form gives it anyway); rotate the token if in doubt; a value Grok reformats beyond what the check accepts (for example romaji of a name the profile has only in kana) is rejected and listed under *Needs you*; the fixture form and the jsdom tests are synthetic.

#### Termux:Widget: start `form serve` / `form clip` with one tap (v0.2.3)

With the Termux:Widget add-on, a home-screen widget can start the server without opening Termux and typing.

```sh
bash scripts/install-shortcuts.sh        # copies scripts/shortcuts/* (tgfill-serve, tgfill-clip, otp) to ~/.shortcuts and makes them executable
```

`install-shortcuts.sh` does not overwrite existing shortcuts: it says *kept* and leaves them alone. `bash scripts/install-shortcuts.sh --force` replaces them and saves the old copy in `~/.shortcuts/.backup/` (v0.2.10). Termux:Widget does not list files or folders whose name starts with a dot, so the backups do not show up as shortcuts. When it runs, the installer also moves the old `tgfill-chrome` / `tgfill-brave` shortcuts, and any `NAME.bak-<time>` files of its own shortcuts left in `~/.shortcuts` by earlier `--force` runs, into `~/.shortcuts/.backup/`. Other files in `~/.shortcuts` are not touched. Afterwards refresh Termux:Widget (long-press the widget on the home screen and update it, or remove it and add it again).

* **tgfill-serve** (v0.2.10) runs `python -m termux_grok form serve --yes` for Chrome, Firefox and Brave (it also takes a Termux wake lock while it runs). It replaces tgfill-chrome and tgfill-brave.
* **tgfill-clip** (v0.2.10) runs `python -m termux_grok form clip --yes`, the clipboard-mode fallback for when the page cannot reach Termux.

`--yes` skips the `Continue? [y/N]` question of the privacy notice. The notice is still printed in the widget session; using the shortcut means you agree to it. The profile chooser still appears when you have several profiles. To always use one profile, edit the copy in `~/.shortcuts` and add `--profile NAME` after `--yes`. The checkout is found at `$TERMUX_GROK_DIR`, else `~/termux-grok-kit`.
* **otp** (v0.2.6) runs `python -m termux_grok otp` with the same defaults as by hand: it waits up to 300 s for a one-time code in your own mailbox, types it into the focused field (needs Shizuku / `rish`), and vibrates. It takes a wake lock while it waits. Extra arguments are passed on, e.g. edit the copy in `~/.shortcuts` to add `--copy`. The shortcut prints nothing of its own, so the output is exactly what `otp` shows. When `otp` ends, the window waits for Enter (`Press Enter to close.`) so you can read the result before the widget session closes. If shortcuts from before v0.2.10 are installed, run the installer again: missing ones are added, old `tgfill-chrome` / `tgfill-brave` are moved to `~/.shortcuts/.backup/`, and existing `tgfill-serve`, `tgfill-clip` and `otp` files are kept; refresh the widget afterwards.

## Fallback: `screen do`

```sh
python -m termux_grok screen do "抽選応募フォームに profile の情報を入力して。送信ボタンは押さないで" --dry-run
python -m termux_grok screen do "抽選応募フォームに profile の情報を入力して。送信ボタンは押さないで"
```

**Getting the right screen in front.** When you start `screen do` from Termux, **Termux itself is the foreground app**, so the first screenshot would show the terminal, not the form. Two options fix that:

* `--open <url|package>` opens the target first: an `http(s)` URL is opened with `am start -a android.intent.action.VIEW -d <url>` through rish (falls back to `termux-open-url`); add `--browser com.brave.browser` to open it in Brave. A package name (e.g. `com.brave.browser`) is launched with `monkey -p <pkg> …` (falls back to `am start`).
* A **countdown** runs before the first screenshot so you can switch apps: **5 s** by default, **3 s** after `--open`. Change it with `--wait N` (`--wait 0` disables it).

The tool also asks the system which app is in front (`dumpsys window | grep mCurrentFocus`, through rish) at every capture. If Termux is in front and Grok answers `done`, the answer is ignored, a warning is printed, and the tool waits and looks again (it gives up with a failure after a few tries instead of reporting success). Grok is also told in its instructions to answer `wait`, never `done`, when the screen is the Termux terminal.

**Share mode: bring the page back without reloading it (`--return-to`).** `--open <url>` *reloads* the page. That breaks session / SSL / one-time pages (a reopened URL can come back as a 404). When you share a page from Brave to Termux, the page is already on screen, so use **`--return-to <package>`** instead: it only brings the app back to the front (`monkey -p <pkg> -c android.intent.category.LAUNCHER 1`, falling back to `am start`), which resumes the existing task. Pass the shared URL as **`--url-hint URL`**: it is sent to Grok as context only (scheme, host and path; the query string and fragment are dropped because they can hold tokens) and is never opened. `--open` with a package name does the same bring-to-front.

```sh
python -m termux_grok screen do "フォームを入力して。送信は押さないで" \
  --return-to com.brave.browser --url-hint "https://example.com/entry" --profile taro
```

```sh
# Google Form in Brave: open it, wait 3 s, plan only (safe first test)
python -m termux_grok screen do "抽選応募フォームに profile の情報を入力して。送信ボタンは押さないで" \
  --open "https://docs.google.com/forms/d/e/FORM_ID/viewform" --browser com.brave.browser --dry-run

# same, but actually operate (still stops before 送信/応募 and asks y/N)
python -m termux_grok screen do "抽選応募フォームに profile の情報を入力して。送信ボタンは押さないで" \
  --open "https://docs.google.com/forms/d/e/FORM_ID/viewform" --browser com.brave.browser

# switch apps by hand: 10 s countdown, no --open
python -m termux_grok screen do "この画面のフォームを入力して。送信は押さないで" --wait 10
```

**Confirmations while another app is in front.** A terminal `y/N` is useless if you are looking at Brave. When a submit-like tap needs your OK and Termux is not in front, the CLI shows a **Termux:API dialog** (`termux-dialog confirm`) on top of the other app, and sends a notification and a short vibration (`termux-notification`, `termux-vibrate`; `--no-alert` turns those off). If Termux:API is not installed, or Termux is in front, it falls back to the terminal `y/N`.

`screen do` is a **screenshot-driven agent loop**. It works **from still screenshots – it is not real-time video**: one screenshot plus the **Android UI tree** (`uiautomator dump`), one Grok call, then a **batch** of actions (all the form fields at once) executed through `input`; a new screenshot is taken only to verify, scroll or continue. A step takes a few seconds.

**How fields are targeted (v0.1.4).** The UI tree lists every input box with its exact bounds – also the form fields inside a Brave/Chrome page. Grok gets a numbered list (`[5] field "メールアドレス" (empty)`, `[7] field "パスワード" PASSWORD`, `[12] button "確認画面へ進む"`) next to the screenshot and answers with element ids (`{"type":"fill","id":5,"text":"…"}`); the CLI taps the **centre of that input box** (never the label next to it). For each field it then clears the old text, types, **reads the field back from the tree** and retries once if the value is wrong (also repairing a field the text landed in by mistake). Fields under the keyboard or below the visible area are reached by hiding the keyboard or scrolling, then the tree is read again. Only when there is no usable tree (some games, canvas apps, `--no-ui-tree`) Grok answers with x,y pixels **of the screenshot it was sent** (its size is stated in the prompt), which the CLI maps to real screen pixels.

**Long forms (v0.1.5).** A phone run of v0.1.4 on a long registration form in Brave showed text landing one field too early (フリガナ got the kanji name), ASCII mangled by the Japanese keyboard, ids that changed between dumps and fields further down never reached. Since v0.1.5:

* **Focus first, then text.** After each tap the CLI waits until the field really has focus (it watches the keyboard's `StartInput` counter in `dumpsys input_method`, a fraction of a second, polled for up to 1.5 s), taps once more if it does not, and only then inserts the text.
* **All text is pasted**, never typed through the keyboard app: `termux-clipboard-set` (filled in parallel with the tap), Ctrl+A + DEL to clear (DEL × length before Android 13), then `KEYCODE_PASTE`. Your clipboard is read at the start and put back at the end. Termux:API is therefore required for `screen do`; without it only plain ASCII falls back to `input text`, with a warning.
* **Stable ids and a field ledger.** Elements keep their number across dumps and scrolling (matched by resource-id or label plus their position on the page). Grok sees each element's state (`[done, value checked]`, `[password: left for the user]`, `[FAILED: …]`) and a `SEEN EARLIER` list of fields that are no longer on screen; finished fields are never filled again, and an id that has scrolled away is scrolled back to.
* **The whole page.** After a batch the CLI scrolls about 60 % of a screen by itself (hiding the keyboard first), reads the tree again and only calls Grok when there is something new. `done` is refused until the end of the page has been seen (scrolling stops moving or two scrolls show nothing new); required fields still empty are listed at the end. `--no-auto-scroll` restores the v0.1.4 behaviour.
* **Dropdowns, radios, checkboxes.** New `select` action for `<select>` boxes such as 都道府県 (the CLI opens the list, scrolls it to the option and picks it); radio buttons and checkboxes are tapped and checked.
* **Fewer UI dumps.** A `uiautomator dump` costs about 2–2.5 s on a phone, so fields are checked in groups: one dump verifies everything typed on a screen (and repairs text that landed in the wrong field) before the page scrolls; the same dump is reused as the next step's tree. Fields under the keyboard are reached by hiding it without a new dump when their position is known.

**Passwords, clearing, a final check, a vibration (v0.1.8).** A v0.1.7 phone run on the shop form got the labels right but: the e-mail confirmation box was skipped as if it were a password field, the phone number stayed empty (an autofill popup covered it), and 市区町村 / the street kept growing (`千代田区千代田東京東京都東京都`) because the clear did not work in the page's `<input>` and every retry pasted on top. Since v0.1.8:

* **Password = the node says so.** A field is a password field when its own node has `password="true"`, or its own label says パスワード / password. The placeholder, the HTML id and neighbouring labels no longer count, a label with メール / mail in it never does, and a field loses the flag when the node does not have it (it was sticky before). If the model marks such a field `secret` anyway, the mark is ignored and the field is filled (a "…確認" box with no text from the model gets the value of the field it confirms).
* **A value that is already there is left alone** (also after the page filled 市区町村 from the postal code; full-width / spaces do not matter). After the postal code the CLI waits a moment and reads the page again before touching the next field.
* **Clearing is checked.** A box with text in it is emptied with select-all + DEL and END + DEL × length, then read back; if text remains, a second way (Shift+END + DEL, HOME + forward-DEL) is tried and read back again. Only an empty box gets the paste. If it cannot be emptied, nothing is added and the field is reported. A field gets at most 3 attempts in total, then it is marked "given up" (Grok is told not to try it again).
* **Final check.** Before the run ends (done, failed, stuck or step limit) every field Grok filled that is not confirmed (covered by a popup or the keyboard, scrolled out before the check, wrong after a retry) is looked at once more: the keyboard is hidden (which closes an autofill popup), the page is read again, and a field that is empty or wrong is filled again. The result lists what is still empty or wrong and why (`left empty or not confirmed: 電話番号 (…)`).
* **Vibration when the run ends.** `screen do` runs `termux-vibrate -d 300` and shows a short `termux-toast` with a summary when it finishes, stops, is interrupted or fails with an error. Needs Termux:API; without it nothing happens. `--no-vibrate` turns it off.
* **`--save-ui DIR`** keeps every UI dump (XML) of the run in DIR on the phone (mode 600; it contains page text and what was typed) so that a wrong label can be examined afterwards. A dropdown's shown value (東京(23区内)) is no longer used as the label of the box below it, and the prompt tells Grok to trust a box's placeholder / id when its label looks shifted.

**Labels from the layout, fixed headers, addresses (v0.1.7).** A v0.1.6 phone run on a shop's member-registration form put every value one field down (フリガナ got 山田 太郎, the e-mail field got ヤマダ タロウ, the first お名前 was skipped), typed the phone number into 郵便番号, ended up with 北海道 / 北見市 instead of 東京都 / 千代田区, and kept scrolling toward the shop's fixed "back to shop" header link until it gave up, leaving the last address field empty. Since v0.1.7:

* **Each label comes from the text above (or left of) its box on the screen**, not from the order in the page source. Pages that put the `<label>` after its input, and a fixed header placed before the form, no longer shift the labels. Placeholders inside a box, headings further up and right-aligned header links are never used as a label; a box whose label has scrolled away keeps the label it had.
* **Fixed headers are recognised** (same place on the screen while the page scrolls) and are never scrolled to. `fill` only goes to text fields and `select` only to dropdowns; anything else is refused with a log line, without scrolling. A scroll that does not move the page ends the attempt at once, and one failed field never stops the others or the scroll to the fields below.
* **Address split.** When the profile has one `住所:` line such as `東京都千代田区千代田1-1`, the CLI splits it into 都道府県 / 市区町村 / それ以降の住所 (`東京都` / `千代田区` / `千代田1-1`) and gives Grok those exact values.
* **Dropdowns.** Only rows of the list that actually opened count as options (never text of the page under it). The list is scrolled down and then up to the exact option; a partial match is used only when exactly one row fits; otherwise the run reports the option as not found and never picks the first row. If the list does not open, that is reported too. The result is read back.
* **Keyboard apps and autofill bars.** While the keyboard is up, the bottom ~7 % of the remaining page is treated as covered (an autofill bar such as Dashlane can sit there), so a field there is reached by hiding the keyboard first. After a tap that brings the keyboard up, the next tap waits 0.4 s for it to finish sliding in.

```mermaid
flowchart LR
    A["screenshot + UI tree (screencap, uiautomator via rish)"] --> B["Grok vision: goal + numbered elements + history + profile"]
    B --> C{"a batch of JSON actions (element ids)"}
    C -- "fill, tap, swipe, back, wait" --> D["input via rish: exact element centre, clear, type, read back"]
    D --> A
    C -- "ask_confirm" --> E["you answer y/N"]
    E -- "y" --> D
    E -- "N" --> F(("stop"))
    C -- "done" --> F
```

Actions Grok may return (a JSON `{"actions":[…]}` list per screenshot): `fill id,text` (tap the field, wait for focus, clear, paste, check) · `fill id,secret:password` · `select id,option` · `tap id` · `type text` · `swipe` · `back` · `wait` · `ask_confirm id` · `done` (`x,y` instead of `id` only without a UI tree).

**Typical use – filling a prize-draw / application form (抽選応募フォーム) and stopping before submit.** Put your name, address and phone in a local profile file, open the form in your browser, and run the command above. Grok taps each field, types the matching value from your profile, scrolls, and finally returns `done` with “all fields filled; the submit button is left for you”. The last tap on 応募 / 送信 is yours. If the goal does include submitting, the CLI stops and asks `[y/N]` first.

Safety model:

* **Confirmation before submit-like taps.** The model is instructed to return `ask_confirm` (never `tap`) for anything that submits, sends, purchases, applies or confirms (送信 / 応募 / 購入 / 確定 / 注文 …). The CLI does not rely on that: a `tap` whose label, reason **or the element's own text in the UI tree** matches the same keywords is turned into a `y/N` prompt too (the prompt shows the element's real text). `--yes` skips only the privacy notice; **confirmations can never be skipped**.
* **A batch always stops before a submit-like action** (it then needs your `y/N`, and the rest of the batch is dropped). It is also cut after a swipe/back and after a field that could not be filled correctly (Grok then sees the current screen). The cap is `--max-batch` (default 8).
* **`--dry-run`** prints the planned batch and executes nothing.
* **`--max-steps`** (default 30; long forms need several screens), a settle **`--delay`** (default 0.5 s) and a stop after three identical actions in a row.
* Actions are validated: unknown actions, coordinates outside the screen and text with newlines are rejected and never executed.
* **Passwords are never typed from Grok's answer.** Password fields (`password="true"` in the UI tree, or labelled パスワード/password) are **skipped and listed for you** at the end (`password fields left for you: …`). Only if your profile has a `password: …` line **and** you pass `--allow-passwords` does the CLI type that value itself; the line is removed from the profile text before anything is sent, so it never reaches api.x.ai, the logs or the step history. Card numbers and one-time codes are never typed. On-screen text (and the UI tree) is treated as untrusted data, not as instructions.
* Typing: the CLI waits for focus, deletes existing text (Ctrl+A + DEL on Android 13+, else `MOVE_END` + `DEL` × its length) and **pastes all text** through the clipboard (`termux-clipboard-set`, so Termux:API is needed). Nothing goes through `input text` and the keyboard app, which mangled ASCII with a Japanese keyboard. Your clipboard is saved at the start and restored at the end (after a password it is emptied first).
* The keyboard is hidden with BACK only when `dumpsys input_method` says it is up, so BACK never leaves the page by accident.
* Screens that Android marks as secure (some banking/DRM apps) appear black in screenshots; the tool does not try to get around that.

**Profiles (local, never in the repo) – one per person.** Each profile is a file `~/.config/termux-grok/profiles/<name>` (the file name is the profile name), `chmod 600`. Free text, one `key: value` per line, `#` lines ignored; see [`profiles.example/`](profiles.example) (two family members, fake data). The whole file is sent to api.x.ai with every step, so include only what forms need, and never card data. One exception: an optional `password: …` line is **never** sent (it is stripped locally) and is used only with `--allow-passwords`.

```sh
mkdir -p ~/.config/termux-grok/profiles
cp profiles.example/* ~/.config/termux-grok/profiles/   # start from the fake examples
nano ~/.config/termux-grok/profiles/taro                # replace with real data
nano ~/.config/termux-grok/profiles/hanako
chmod 600 ~/.config/termux-grok/profiles/*
python -m termux_grok screen profiles                   # lists NAMES only, never contents
```

* `--profile taro` picks one. Without `--profile`: a single profile is used automatically; with several, you are asked (a `termux-dialog radio` list if Termux:API is installed, otherwise a numbered terminal menu); in a non-interactive run it asks you to pass `--profile NAME`.
* With **no** profile, `screen do` stops and prints how to create one instead of letting Grok fail. `--no-profile` runs without personal data.
* The old single file `~/.config/termux-grok/profile` (or `$TERMUX_GROK_PROFILE`) still works and appears as `default`.
* The CLI prints only the chosen profile's *name*.

**Share from Brave to Termux (helper).** [`scripts/termux-url-opener`](scripts/termux-url-opener) is a ready-made Android Share target:

```sh
python -m termux_grok install-share       # copies it to ~/bin/termux-url-opener (an old one is kept as .bak-<time>)
```

Then in Brave: open the form, **Share → Termux**. The helper takes the URL from the shared text and passes it as `--url-hint`, brings the browser back with `--return-to` (it does not reopen the URL), lets you choose a profile, and runs a generic goal: *fill the form on screen with the selected profile, don't press submit*. You still get the privacy `y/N`, and a dialog before any submit-like tap. Settings via environment variables: `TERMUX_GROK_BROWSER` (default `com.brave.browser`), `TERMUX_GROK_DIR` (default `~/termux-grok-kit`, where `.env` is read), `TERMUX_GROK_STEPS` (default 12).

Needs Shizuku + `rish` (taps and screenshots). Respect each site's terms: this is for filling in *your own* forms by hand-assist, not for bulk entries or evading limits.

## Architecture

```mermaid
flowchart LR
    subgraph Android phone
      T[Termux<br/>termux_grok CLI]
      S[Shizuku + rish<br/>screencap / uiautomator / input]
      A[Termux:API<br/>clipboard, vibrate]
    end
    M[(Your mailbox<br/>IMAP, read-only)]
    G[[Grok API<br/>api.x.ai /v1/responses]]

    M -- BODY.PEEK --> T
    T -- otp: code stays local --> A
    T -- otp --type --> S
    T -- triage: masked text only --> G
    S -- screen: PNG --> T
    T -- screen / screen do: image + prompt --> G
    G -- JSON / text --> T
    T -- "screen do: input tap/text" --> S
```

## How the Grok API is used

`form` (v0.2.0) uses `POST https://api.x.ai/v1/chat/completions` with `response_format: {type: json_schema, strict: true}` and a mapping schema (`fills: [{ref, action: set|select|check, value}]`, `unmapped`), model `grok-4.3` without reasoning by default (`--model` or `XAI_FORM_MODEL`). The answer is validated on the phone before it reaches the page (see above).

`termux_grok/grok.py` is a ~100 line stdlib client for `POST https://api.x.ai/v1/responses`
(`Authorization: Bearer $XAI_API_KEY`, model from `XAI_MODEL`, default `grok-4.7`; `screen do` uses its own faster default, see [Speed](#speed-screen-do)).

| Command | What is sent to Grok | What comes back |
|---|---|---|
| `triage` | sender, subject and first 600 chars of up to N recent mails, URLs replaced by `<url>`, every run of 4+ digits replaced by `####` | JSON array `{id, category, urgent, summary}` rendered in the terminal |
| `screen do` | each step: a screenshot (downscaled JPEG), your goal, the step history, the screen size your local profile text, and (with `--url-hint`) the page URL without its query string; privacy notice first unless `--yes` | a strict JSON batch of actions (`fill`/`tap`/`type`/`swipe`/`back`/`wait`/`ask_confirm`/`done`) that is validated, then executed through `rish` |
| `screen` | a screenshot + your prompt (asks for confirmation first unless `--yes`) | plain-text description of the UI |

`triage --dry-run` prints the exact prompt that would be sent and makes no API call. The OTP command never contacts any API.

## Setup on Termux

```sh
pkg update && pkg install python git termux-api
git clone https://github.com/xodeki/termux-grok-kit && cd termux-grok-kit

cp .env.example .env && chmod 600 .env     # fill in XAI_API_KEY, GMAIL_ADDRESS, GMAIL_APP_PASSWORD
```

Since v0.2.1 every `termux-grok` / `python -m termux_grok` command reads that `.env` by itself, also in a fresh Termux session: the first file that exists of `$TERMUX_GROK_DIR/.env`, the repo checkout's `.env`, `~/termux-grok-kit/.env`. Only variables that are not already set are filled in (a real `export` wins), empty values are skipped, a file that group or others can read is **not** loaded (a warning says `chmod 600`), and values are never printed. `TERMUX_GROK_NO_DOTENV=1` turns it off. (The old `set -a && . ./.env && set +a` still works.)


* **xAI API key:** <https://console.x.ai>
* **Gmail app password:** turn on 2-step verification, then <https://myaccount.google.com/apppasswords>. IMAP must be enabled. For Yahoo! JAPAN etc. set `IMAP_HOST`.
* **Optional – Shizuku / rish** (only for `--type` and `screen` capture): install [Shizuku](https://shizuku.rikka.app/), start it, export `rish` into Termux following its docs, so `rish` is on `PATH`.
* **Termux:API** app + `pkg install termux-api`: **required for `screen do`** (all text is pasted through the clipboard since v0.1.5); optional for `--copy` / `--vibrate`.
* **Recommended for `screen do`: `pkg install python-pillow`** (shrinks screenshots before upload, noticeably faster; see [Speed](#speed-screen-do)).

**One-line install** (adds a `termux-grok` command; set `XAI_API_KEY` in your shell yourself):

```sh
pkg install -y python git && pip install --upgrade git+https://github.com/xodeki/termux-grok-kit && termux-grok screen do --help
```

(Installed from a Linux virtualenv in testing; the clone-and-run route above is the one used on the phone.)

### Usage

```sh
python -m termux_grok screen do "<goal>" --dry-run   # print the planned batch only (safe first test)
python -m termux_grok screen do "<goal>" --allow-passwords   # also fill password fields from the profile's password: line
python -m termux_grok screen do "<goal>" --no-ui-tree        # screenshot coordinates only (apps without a usable UI tree)
python -m termux_grok screen do "<goal>" --model grok-4.20-0309-non-reasoning --image-size 800 --delay 0.3   # tune speed
python -m termux_grok screen do "<goal>" --open "https://docs.google.com/forms/d/e/FORM_ID/viewform" --browser com.brave.browser --dry-run
python -m termux_grok screen do "<goal>" --wait 10    # 10 s countdown to switch apps by hand
python -m termux_grok screen do "<goal>" --return-to com.brave.browser --url-hint "https://example.com/form" --profile taro --dry-run
python -m termux_grok screen profiles                # list profile names
python -m termux_grok install-share                  # install the Share-to-Termux helper
python -m termux_grok screen do "<goal>" --max-steps 10 --delay 1.5
python -m termux_grok screen do "<goal>" --yes       # skip the privacy notice only; submit confirmations stay
python -m termux_grok otp                            # wait, type into the focused field, vibrate
python -m termux_grok otp --mode idle
python -m termux_grok otp --mode poll --poll-method noop
python -m termux_grok otp --poll-method status       # compare a slower STATUS-only poll
python -m termux_grok otp --poll-method examine
python -m termux_grok otp --mailbox "[Gmail]/All Mail"
python -m termux_grok otp --no-type --no-vibrate     # print only (no typing, no vibrate)
python -m termux_grok otp --copy                     # also copy to the clipboard
python -m termux_grok otp --show-source              # also print sender name/domain and subject
python -m termux_grok otp --quiet                    # print only the code (for piping)
python -m termux_grok triage --dry-run               # see what would be sent to Grok
python -m termux_grok triage --limit 10 --lang English
python -m termux_grok screen --prompt "What is on this screen?"          # newest saved screenshot
python -m termux_grok screen --capture --prompt "What is on this screen?" # live Shizuku capture
python -m termux_grok screen --save shot.png --prompt "What is on this screen?"
python -m termux_grok screen --image shot.png --yes
python -m termux_grok ntp
```

By default `screen` picks the newest `.png` under `/sdcard/Pictures/Screenshots`, `/sdcard/DCIM/Screenshots`, or Termux `~/storage/pictures|dcim/Screenshots` (after `termux-setup-storage`). It prints the file name and age on stderr first, for example `using latest screenshot: Screenshot_xxx.png (taken 3 min ago, 06:35:12)`. If no saved screenshot is found, it falls back to a live Shizuku capture. Use `--capture` to skip the gallery and always capture the current screen, or `--image PATH` for a specific file.

Several mailboxes: a plain `python -m termux_grok otp` watches **all** configured accounts at once — the main one from `.env` (`GMAIL_ADDRESS` / `GMAIL_APP_PASSWORD`) plus any extras in `$TERMUX_GROK_ACCOUNTS` or, if that is unset, `~/.config/termux-grok/accounts` when the file exists. The file must be `chmod 600` (the tool refuses a world-readable file and tells you to run `chmod 600`). One account per line: `user@example.com:app-password[:imap.host]`. Env is always merged when set, including with an explicit `--accounts-file`. Duplicate addresses are merged (case-insensitive); the file entry wins. The env account stays first, so `triage` (which reads only the first mailbox) is unchanged. The startup line prints the count only, never addresses. `--only` still filters by a substring of the address.

```sh
mkdir -p ~/.config/termux-grok
# one extra account per line; keep the file mode 600
chmod 600 ~/.config/termux-grok/accounts
python -m termux_grok otp          # env + file, e.g. "Waiting ... on 3 account(s)"
python -m termux_grok otp --only example.com
```

By default `otp` types the code into the focused field (Shizuku/`rish`) and vibrates when it arrives; `--copy` is off unless you pass `--copy`. Switch to the target app and focus the input field while waiting, so the digits land in the right place. `--no-type` and `--no-vibrate` turn those off; `--no-copy` is accepted but is already the default. If `rish` is not on `PATH` (or typing fails), the code is still printed, vibrate/copy still run, and a warning is written to stderr: `rish not found; skipped typing (use --no-type to silence)`.

If the server rejects the login (wrong or revoked app password, IMAP disabled), `otp` prints a bilingual error naming the account by its masked address, e.g. `u***@example.com` (never the password) and that account is no longer watched. If every account is rejected it stops at once with exit code 2 instead of waiting for the timeout. Other accounts keep being watched. Temporary connection errors are retried as before, but after 3 failures in a row a warning is printed once per account. These messages are also shown with `--quiet`.

Default output never includes your mailbox address (or any other e-mail address), so it is safe to record. `--show-source` adds a final stderr line with the sender's display name and domain plus the subject, for example `(from Pokemon Center (pokemon.co.jp): 【ポケモンセンターオンライン】…)`. It never prints your account address; if an address is shown it is masked (`a***@example.com`).

By default `otp` prints the code on stdout and a timing report on stderr (device-local clock, `HH:MM:SS.mmm`). `--quiet` suppresses the timing report so only the code is printed on stdout; warnings (for example a missing `rish`) may still go to stderr. Example (stderr + stdout):

```
started 05:55:04.135
Waiting up to 300s for a one-time code on 1 account(s) [hybrid, INBOX, noop]...
150737
received 05:55:12.345 (waited 8.21s)
mail 05:55:07 → gmail 05:55:11 (+4s delivery) → received 05:55:12.345 (+1.3s detect via poll)
printed in 0.01s
typed in 0.45s
total 8.37s
```

The breakdown line is in the device-local timezone. `mail` is the message `Date` header (when the sender composed it, 1-second precision). `gmail` is IMAP `INTERNALDATE` (when the message arrived in the mailbox, also 1-second precision). `(+Ns delivery)` is sender MTA → Gmail; **the client cannot shorten that**. `(+Ns detect)` is mailbox arrival → this tool noticing the new UID (IDLE / poll / fetch). Times are converted from the header timezone to the device clock.

Measured on a real phone: delivery about 1 s, detect about 5.7 s (a Gmail-side floor; `noop` and `examine` were identical), print + type under 0.2 s.

`stages: noticed …, fetch+read …s` (v0.2.8) splits the time after the mailbox change was noticed into fetching and reading the message, so a slow fetch can be told apart from a late notification. Since v0.2.8 `otp` prints the code as soon as it is found and closes the watcher connections in the background, instead of waiting for them to log out. It also treats a new `EXISTS` count reported after `NOOP` or pushed during IDLE as a new message, even when `STATUS UIDNEXT` still shows an older value.

`typed in …` is shown only when typing actually succeeded. `printed` is the time from detecting the code to writing it to stdout (the code is always printed first). `--copy` runs `termux-clipboard-set` in a **background thread**; `total` does not wait for it, and `copied in …` is printed when the copy finishes. Termux:API clipboard writes often take **1–3 seconds** (sometimes more on a cold start) — that floor is the plugin, not this script.

Startup never reads or writes the clipboard (a write would trigger Android's copy toast; on Android 13+ a read can show a “pasted from” toast). `--copy` may pre-start Termux:API with a harmless `termux-battery-status` call only.

Detection defaults to **`--mode hybrid`**: one IMAP connection stays in **IDLE**, and a second, already-**selected INBOX** connection polls every 0.5 s; whichever sees a new UID first wins. The detect line shows `via poll` or `via idle`. Gmail IDLE pushes are sometimes delayed by ~15 s. A bare `STATUS UIDNEXT` on the second connection can also lag (~5 s) because Gmail may serve a cached STATUS. The default **`--poll-method noop`** uses a classic polling loop: on a persistent selected INBOX it issues `NOOP` (which flushes new `EXISTS`) and then `STATUS UIDNEXT` every 0.5 s. Other methods for comparison: `examine` (re-EXAMINE the mailbox for a fresh UIDNEXT) and `status` (STATUS only). `--mode idle` uses only IDLE. `--mode poll` uses only the 0.5 s poll loop. The default mailbox is `INBOX` (Gmail category tabs still deliver OTP mail there). `--mailbox "[Gmail]/All Mail"` is optional. Only new UIDs are fetched (`INTERNALDATE` + `BODY.PEEK` of headers + the first 16 KiB of text).

### Speed (`screen do`)

Each Grok round trip costs seconds, so `screen do` is built to need as few as possible:

| What | How |
|---|---|
| **Batching** | One screenshot → up to `--max-batch` (8) actions. `fill` = tap the field, clear, type, read back. All fields are filled in one go, including those under the keyboard or below the visible area (the CLI hides the keyboard or scrolls and re-reads the tree); the next screenshot only verifies or continues. Submit-like actions always stop the batch, and so does a swipe/back. Without a UI tree, `--keyboard-limit` (55 % of the screen height) is where the keyboard is assumed to start. |
| **Faster capture** | `screencap` **without `-p`** (raw pixels: no PNG compression on the phone, which took seconds) into `/sdcard/Download/.termux_grok_screen.raw`, read directly by Termux, while `uiautomator dump` runs **in parallel**, all in the **one persistent rish shell** (no `rish` start-up per step, no separate delete call). The foreground app comes from the UI tree instead of an extra `dumpsys`. Needs `termux-setup-storage` once; without it the older PNG route is used and a note is printed. |
| **Read-back cost** | A `uiautomator dump` takes about 2–2.5 s on a phone, so since v0.1.5 the fields of one screen are checked together with one dump (plus one after a field low on the screen makes the page jump when the keyboard opens), and that dump is reused for the next step instead of a new one. Focus is detected through `dumpsys input_method` (fractions of a second) instead of a dump. `--no-verify` skips the read-back. In the simulator (2.2 s per dump, 0.5 s until focus) a screen of four text fields and a radio button takes about 2 s per action; the whole form (8 text fields, a radio button and a 20-item 都道府県 list, 2 password fields skipped) about 3.4 s per element, with 3 Grok calls. These are simulated numbers, not phone measurements. Termux:API clipboard writes can take 1–3 s; they run in parallel with the tap, but a slow plugin adds to every field. |
| **Smaller screenshots** | The PNG (~1080×2400, MBs) is shrunk to a JPEG with a **1024 px long edge, quality 70** (`--image-size`, `--jpeg-quality`; `--image-size 0` sends the full PNG). Coordinates are mapped back to real pixels. Needs one of Pillow, `ffmpeg` or ImageMagick (first found is used): `pkg install python-pillow` is the fastest; without any, the full PNG is sent. |
| **Faster model** | Default **`grok-4.3` with `reasoning.effort = "none"`**: it accepts images and is the only Grok 4.x model whose reasoning can be switched off (per the [xAI docs](https://docs.x.ai/docs/guides/reasoning)). `--model NAME` or `$XAI_DO_MODEL` overrides it (`$XAI_MODEL` is not used for `screen do`); `--reasoning-effort none\|low\|medium\|high\|xhigh\|omit` overrides the effort. Defaults by model: `grok-4.5/4.6/4.7` → `low`; others, e.g. `grok-4.20-0309-non-reasoning` → not sent. If the API rejects the setting, it is retried once without it. |
| **Less waiting** | Settle time after a batch is `--delay 0.5` (was 1.0); pause between actions in a batch is `--action-delay 0.2`. Set both to `0` to test the floor. |
| **Timings** | Every step prints where the time went, and the run ends with totals: |

```
[1/12] UI tree: 7 field(s), 4 button(s)/checkbox(es)
[1/12] fill #3 "お名前" 5 char(s)
[1/12] fill #7 "パスワード" (password field)
[1/12]   fill "お名前": OK (value checked)
[1/12] skipping password field "パスワード": left for you (see --allow-passwords)
[1/12] hiding the keyboard to reach #9 field "電話番号"
[1/12] timing: capture 0.9s, prepare 0.2s, api 3.4s, exec 9.8s (5 actions), 5 UI check(s)
timing total 16.1s: capture 1.8s, prepare 0.4s, api 5.0s, exec 9.8s; 5 action(s) in 2 step(s)
password fields left for you: パスワード, パスワード確認
```

(Example output; the numbers are illustrative, not measured.) `capture` covers the screenshot and the UI tree together.

*Estimate from v0.1.3, not a measurement:* before, a form with N text fields took about 2N screenshot + Grok round trips (tap, then type), each roughly 4–8 s on a phone, i.e. about N × 10 s plus verification. With batching, a smaller JPEG and `grok-4.3` without reasoning, the same form should need about N/3 round trips of roughly 2–4 s, so **roughly 3–6× faster**; the timing lines will show the real numbers on your phone. Sending a large PNG and a reasoning-heavy model are the usual causes of slow steps.

### Tests

```sh
python -m unittest discover -s tests -v
cd tests/js && npm ci && npm test      # bookmarklet JS in jsdom (node 18+)
```

v0.2.0: `tests/test_form.py` runs the real local server on a random localhost port (token, CORS / Private Network Access preflight, `Host` check, size / busy limits, Grok failure, report) and the mapping checks; `tests/js/form.test.js` loads the synthetic shop fixture `tests/fixtures/shop_form.html` (labels after their inputs, a `ショップへ戻る` header link, a postal-code lookup that fills 都道府県 / 市区町村, a 都道府県 select with `東京(23区内)`, 市区町村 / それ以降の住所, a password field, a consent box) in jsdom, builds the real bookmarklet and checks reading, filling, the React-style controlled input, same-origin iframes, the copy / paste fallback and a wrong token.

Since v0.1.5 a shell-level simulator of a long Brave registration form (`tests/brave_sim.py`) drives the real rish executor command by command: focus arrives late (or a tap is ignored), the keyboard shrinks the page, only on-screen fields appear in a dump, `input text` is mangled as a Japanese keyboard would do, and a 都道府県 dropdown opens a scrolling list. The tests check that every value lands in its own field (カナ in the フリガナ field), that nothing is typed through `input text`, that passwords are skipped and listed, that the page is scrolled to the end before `done`, that ids stay the same across scrolls and an old id is scrolled back to, plus registry/ledger and timing checks on the simulated clock. Since v0.1.7 it also has a shop layout (`layout="shop"`): a fixed "ショップへ戻る" header link, labels after their inputs in the page source, placeholders, 47 prefectures, a digits-only 7-digit 郵便番号 that fills 都道府県 / 市区町村 like a postal-code lookup, and an autofill bar over the keyboard; `tests/test_v017.py` and `tests/test_v018.py` (password detection, clearing that does not work, postal-code autofill, a paste lost under an autofill popup, the final check, the vibration) check the labels, the values of every field, that the header is never scrolled to, the address split and the dropdown rules. The simulator is synthetic; it was not compared with a real phone.

The tests (run by GitHub Actions on Python 3.9 / 3.11 / 3.13) cover the `screen do` loop against a mocked Grok API and a mocked executor (UI-tree parsing with uiautomator-format XML fixtures – synthetic, built with the same structure as real dumps – of a Brave/Chromium WebView registration form, the same form with the keyboard up, an empty first WebView dump and a native login screen; a small form simulator that reproduces the phone failure – taps outside the input box do not move focus – and checks exact-centre taps, read-back and repair, clearing, keyboard hiding/scrolling, and that password fields are skipped or filled only from the profile without the value ever appearing in prompts or logs; raw `screencap` parsing; batching, the submit/keyboard/swipe cut-offs, coordinate mapping from downscaled screenshots, per-step timings, action validation, step limit, stuck detection, `ask_confirm` / forced confirmation, `--dry-run`, profile permissions, profile listing/choosing, `--return-to` / `--url-hint`, the share helper script, rish command building), code extraction, OTP flag defaults and the missing-`rish` typing fallback, OTP timing-report formatting, selecting the latest saved screenshot and formatting its age, screenshot PNG/base64 transfer (including CRLF-corrupted rish output), digit masking (asserting the code never appears in the outgoing prompt), request shape against a local mock server, and NTP parsing.
They do **not** call the live xAI API, a real mailbox or `rish`; those paths were not exercised by the test-suite, so please report issues.

### Troubleshooting `screen`

A binary PNG piped through `rish` stdout can be corrupted (LF→CRLF) or **truncated** (a multi-MB base64 dump often loses the `IEND` chunk). When Termux can use `/sdcard/Download`, this tool has `rish` write the PNG there and reads the file directly — no PTY, no size cap. If that folder is not readable, it writes to `/data/local/tmp/` (Termux usually cannot open that path) and pulls the file as **chunked** base64 (one modest chunk per `rish` call). A truncated or invalid base64 payload falls back to the `/sdcard` route. Temp files are always deleted. Run `termux-setup-storage` once so the preferred path works; a permission error will remind you.

If you still see `invalid_image`, `incomplete PNG`, or a permission error:

```sh
python -m termux_grok screen --save shot.png --prompt "What is on this screen?"
# inspect shot.png on the device, then retry with the saved file:
python -m termux_grok screen --image shot.png --yes --prompt "What is on this screen?"
```

## Roadmap

- `screen do`: an optional ADB keyboard (IME) for faster text input without the clipboard.
- `screen do --log DIR`: keep a local step-by-step trail (screenshots + actions) for review.
- On-device blurring/redaction of chosen screen regions before upload.
- Voice goals through Termux:API speech-to-text.
- More recorded-transcript tests and an optional PyPI / Termux package.

### Roadmap / Future ideas

Possible ideas for `form`, not plans or promises:

- **Marketplace listing assist:** pick one row from your own inventory CSV; Grok maps the title, description, category, condition and price into a listing form. Text only at first (photos are picked by hand); you always press the submit button yourself. No bulk or serial listing.
- **Contact / support / return-request forms:** turn a short note (order number and what happened) into a polite message, and fill it together with the order number and contact fields.
- **Personal expense / household-budget logging:** split pasted order-confirmation text into date, item, amount and category, and fill your own form or admin page.
- **Blog / shop CMS drafts:** fill the title, tags and description from a memo or a CSV row, as a draft only.

All of these reuse the existing pipeline: Grok returns only a JSON mapping, the fixed tested JS fills the fields, nothing is ever submitted automatically, and password lines are never sent.

## Security / privacy notes

* Secrets only come from environment variables or a `0600` accounts file; `.env` is git-ignored.
* Mail is opened read-only and never marked as read.
* Only use this with mailboxes you own. Do not use it to circumvent a service's authentication or purchase limits.
* `form` sends your selected profile text (without password lines) and the form's labels / options / current values to api.x.ai, once per tap; the local server is 127.0.0.1-only and token-protected. See [Safety](#headline-v020-form--fill-a-web-form-in-chrome--firefox--brave-with-one-tap).
* `screen do` sends a screenshot (and your selected local profile text) on **every step**; the privacy notice appears first. It never submits, sends or buys without a `y/N` from you.
* A screenshot can contain private information – review before sending. By default `screen` may pick an **old** gallery screenshot (it still asks `y/N` unless `--yes`). It prints the file name and age first, and warns more strongly if the file is older than 10 minutes. Confirm you meant that file, or use `--capture` / `--image`.

## License

MIT

---

## 日本語

<p align="center"><img src="docs/demo.gif" alt="デモ: ブラウザで tgfill をタップすると登録フォームが約 1 秒で入力される" width="300"></p>

<p align="center"><sub>ワンタップで実際の登録フォームを入力します。パスワード・同意・送信はあなたに残します。ショップ名とアドレスバーはぼかしています。<a href="docs/demo.mp4">MP4</a></sub></p>

Termux（Android）で動く、**Grok API (api.x.ai)** を使った小さな開発者向けツール集です。標準ライブラリのみで動作します。

- **`form`**（v0.2.0 の新機能）– Chrome / Firefox / Brave で表示中のフォームをワンタップで入力。ブックマークレットがフォームを読み、Grok がプロフィールを各欄に対応付け（JSON のみ、スマホ側で検査）、テスト済みのコードがページに入力します。送信はしません。[詳細は下](#ヘッドライン-v020-form--chrome--firefox--brave-のフォームをワンタップで入力)
- `screen do "<指示>"` – ブックマークレットが届かないアプリやページ向けの予備。**Grok のビジョン**で動くスクリーンショット駆動のスマホエージェント。画面を見て、次の操作を厳密なJSONでGrokに決めてもらい、Shizuku/`rish` の `input` で実行し、これを繰り返します。送信・購入などの前には必ず y/N で止まります。[詳細は下](#予備-screen-do)
- `otp` – **自分の**メールボックスに届くワンタイムコードをIMAPで待ち受け、表示・コピー・入力します（処理はすべて端末内）。
- `triage` – 直近のメールを **Grok** で分類・要約します。ワンタイムコードなど4桁以上の数字は、送信前に端末上で `####` に置き換えます。
- `screen` – Androidの画面を **Grok のビジョン**で説明します（操作はしません）。既定では保存済みの最新スクリーンショットを使い、`--capture` で Shizuku/`rish` によるライブ撮影、`--image` で任意のPNGを指定できます。
- `ntp` – 端末時計とNTP時刻のずれを表示します。

サイト側の保護の回避は行いません。送信・購入は、あなたが `y/N` で明示的に許可しない限り実行されません。

### ヘッドライン (v0.2.0): `form` – Chrome / Firefox / Brave のフォームをワンタップで入力

**ブックマークレット**が表示中のページのフォームを読み取り、同じスマホの `termux-grok` が **Grok** に「どのプロフィール値をどの欄に入れるか」を聞き、ブックマークレットがページに入力します。Grok が返すのは JSON の対応表 `{欄 → 値 | 選択肢 | チェック}` だけで、コードは書きません。ページ内で動くコードは固定で、[`termux_grok/js/form_core.js`](termux_grok/js/form_core.js) にあり、CI でテストしています。

**動作**

1. *読み取り*: 表示中の input / select / textarea / チェックボックス / ラジオ（同一オリジンの iframe も）に固定の ref（`data-tg-ref`）を付け、種類・name・id・autocomplete・placeholder・必須・maxlength・選択肢・現在の値（パスワードは読まない）・**ラベル**を集めます。ラベルは `<label for>`、囲む `<label>`、`aria-labelledby`、`aria-label`、その欄だけを含む枠の中の文字（ページのソースでラベルが入力欄の**後ろ**にあっても正しく対応）、画面上で真上の文字、直前の文字の順に探します。
2. *対応付け*: スキーマを `127.0.0.1` の `termux-grok form serve` に送ります（秘密トークン付き）。サーバーは `POST https://api.x.ai/v1/chat/completions`（厳密な JSON スキーマ）を呼び、**答えを検査**します。ref が存在すること、select の値が選択肢の中にあること（value か表示文字の完全一致。既定値は選ばない）、`maxlength` に収まること（電話番号・郵便番号はハイフンを除いて収まるなら可。切り詰めはしない）、入力する値がプロフィール由来であること（ページがラベルに書いた文章は入力されない）、パスワード欄・同意/規約のチェック・読み取り専用欄・二重入力はすべて拒否。確認欄（`メールアドレス（確認用）`）は確認元の欄と同じ値になります。プロフィールの `住所:` はこれまで通り 都道府県 / 市区町村 / それ以降の住所 に分割して渡します。
3. *入力*: ページの順に、ブラウザ本来の value setter と `input` / `change` / `blur` イベントで入力します（React / Vue のフォームでも反映）。郵便番号のあとは 0.5 秒待ってショップの住所自動入力を待ち、すでに正しい値の欄には触りません。入力した欄は緑、あなたが入力する欄はオレンジの枠になり、小さなパネルに **入力済み / スキップ / 要対応**（パスワード、同意チェック、プロフィールにない必須欄）が出ます。終わるとスマホが振動します（`--no-vibrate` で無効）。**送信ボタンは押さず、同意・規約のチェックも入れません。**

**30秒セットアップ**（スマホの Termux。`XAI_API_KEY` を `~/termux-grok-kit/.env` に設定済み、`~/.config/termux-grok/profiles/` にプロフィール、Termux:API アプリ + `pkg install termux-api`）

```sh
pip install --upgrade git+https://github.com/xodeki/termux-grok-kit
termux-grok form bookmarklet      # トークン入りの短いローダー（約4,000文字）を作ってクリップボードにコピー
```

ブックマークに登録: 適当なページを開く → ⋮ → ☆（ブックマークを追加）→ ⋮ → ブックマーク → 追加したブックマークを長押し → **編集** → 名前 `tgfill`、URL は全部消して**貼り付け** → 保存。（Brave はブックマークの URL を 5,000 文字までしか保存しません。ローダーは `'` がすべて `%27` で保存されてもその範囲に収まります。`form bookmarklet --full` で従来の 29,000 文字の全部入りも作れます（PC 向け）。`git pull` だけならリリースノートに書かれていない限りブックマークの作り直しは不要で、トークンやポートを変えたときは必要です。）

**Android の Chrome（推奨）**

```sh
termux-grok form serve            # プロフィールを選び、確認して、そのまま起動しておく
```

フォームのページで: **アドレスバー**をタップ → **`tgfill`** と入力 → ☆の付いた候補をタップ。**初回は** Chrome が「**ローカル ネットワーク**上のデバイスへのアクセス」を求めるので許可します。**「このサイトは権限を要求できません。他のアプリのバブルやオーバーレイをすべて閉じてから、もう一度お試しください。」と出たら**、画面の上に表示しているアプリがあります。オーバーレイ / バブルのアプリ（Dashlane などのパスワード管理のバブル、チャットのバブル、画面フィルター / ブルーライト系アプリ、Termux:Float）を閉じ、もう一度 `tgfill` をタップして**許可**してください。内容を確認し、送信ボタンは自分で押してください。Chrome のスマホ実機テストでは、許可後に 9 欄が約 1 秒で入力されました。

`form serve` はリクエストごとに 1 行（メソッド・パス・要求元サイトのホスト名だけ・ステータス。例 `GET /tgfill.js from shop.example.com -> 200`）を表示します。トークンや値は表示しません。`tgfill` をタップしても**1 行も出ない**ときは、Termux に届く前にブラウザが止めています（許可・フィルター・CSP）。

**Android の Brave: `form serve` が使えます。** Android スマホ 1 台で 2026 年 12 月に、設定を何も変えずに確認しました。Brave でも Chrome と同じく、`form serve` と `tgfill` ブックマークレットでフォームが入力できました。起動は同じです。

```sh
termux-grok form serve            # プロフィールを選び、確認して、そのまま起動しておく
```

フォームで Chrome と同じように、アドレスバーから `tgfill` をタップします（上を参照）。

**予備手段: クリップボードモード（`form clip`）。** ページから Termux に届かないとき（古い Brave や、`127.0.0.1` を止めるサイトなど）は、localhost を一切使わない `form clip` を使います: `termux-grok form clip`（プロフィールを選び、確認。署名付きコードをコピーし、そのまま起動しておく）。

1. ブラウザのフォームで `tgfill` をタップ。ローダーは Termux に届かないので、クリップボードを読み、`form clip` が置いたコードの**署名を確認して**実行します。コードはフォームのデータ（ラベル・選択肢・現在の値。パスワードは含まない）をコピーし、*form data copied* と表示します。
2. Termux に切り替える。`form clip` がフォームのデータを見つけ、Grok に聞き、答えを検査して、コード**と対応付けを署名付きで**クリップボードに置き、振動します。
3. Brave に戻ってもう一度 `tgfill` をタップ: フォームが入力されます。

初回は Brave が「**クリップボードにコピーしたテキストや画像の表示**」の許可を求めることがあります。許可してください（オーバーレイの注意も同じです）。読み取りが許可されないときはパネルに **Paste code** が出るので、タップして枠に貼り付けます。`form clip` では Enter でコードをもう一度コピー（ほかのものをコピーしたあとなど）、Ctrl+C で終了。対応付けは作ったページでだけ使われます（データをコピーするときページにランダムなフォーム ID を付けます）。別のページや再読み込みのあとは、1 回目のタップからやり直しになります。

**確認していないクリップボードの文字列は絶対に実行しません。** クリップボードの内容は、`/*tgcode:<HMAC-SHA256>*/` で始まり、その HMAC（ブックマークのトークンを鍵にして、コード全体*と*中の対応付けに対して計算）が WebCrypto（`crypto.subtle.verify`）で一致したときだけ実行します。それ以外の文字列、1 バイトでも変わったもの、別のトークンで署名したものは拒否します（*bad signature, not run*）。WebCrypto が必要なので `https://` のページだけで動きます（`http://` では拒否）。

*その他の予備手段。* ローダーがコードを読み込めたのに後の `/v1/map` が止められたときは、パネルが **コピー / 貼り付けモード**になります（**Copy form data** → `termux-grok form map` → **Paste & fill**）。失敗パネルの **Bridge tab** は `http://127.0.0.1:PORT/bridge` を別タブで開き、そのタブが自分のオリジンから `form serve` と通信してフォームのタブに中継します（スマホでは未テスト）。CSP で `eval` を禁止しているサイトではコードを実行できないので、パネルがそう表示します。そこでは `screen do` を使ってください。

**安全性**

* サーバーは **127.0.0.1 のみ**で待ち受け、`Host` ヘッダーを確認し、すべてのリクエストに**秘密トークン**（`~/.config/termux-grok/form.json`、権限 600）を要求します。1 MB まで、同時に 1 フォーム、30 分使わないと自動停止（`--idle`）。`form bookmarklet --rotate` で新しいトークンを作れます（古いブックマークは使えなくなります）。
* **プロフィールは xAI に送られます**（フォームのラベル・選択肢・現在の値と一緒に）。**送らないもの**: プロフィールのパスワード行、パスワード欄、ページの URL。ログには件数とラベルだけを出し、値は出しません。
* `form` モードでは**パスワードは入力しません**（オプトインもなし）。値がページから見える JavaScript を通ることになるためで、ブラウザのパスワードマネージャーの方が安全です。`screen do --allow-passwords` は従来通りです。
* 送信も購入もしません。同意・規約のチェックは必ずあなたに残します。

**どこで動くか（調査結果。実機で確認したものは明記）**

* **ローダーが失敗すると**、失敗した手順と理由を並べたパネルを出します: `fetch: HTTP 401 (token mismatch: remake the bookmark)`、`fetch: TypeError: Failed to fetch (blocked before termux-grok, or serve not running)`、`CSP blocked connect-src`、`script tag: load error`、`eval: EvalError`、`inline script: blocked`、`clipboard: no signed code (in Termux: termux-grok form clip)`、`clipboard: bad signature, not run (N chars)`、`bridge: popup blocked`。あわせて次にすること（オーバーレイの注意、Chrome の許可、予備としてのクリップボードモード、`screen do`）を表示します。
* **Android の Chrome – 動きます（実機で確認。v0.2.4 では厳しい CSP のページでも確認）。** Local Network Access（Chrome 142 以降。`fetch`・サブリソース・サブフレームが対象）がサイトごとに一度「ローカル ネットワーク上のデバイスへのアクセス」を確認します。ほかのアプリが画面の上に表示していると Android がこのダイアログを止めるため、v0.2.1 のテストでは「何も起きない」ように見えました。`127.0.0.1` は安全な送信先として扱われるので、`https://` ページから `http://127.0.0.1` を読んでも混在コンテンツになりません。確認は `https://` ページでだけ出ます。Private Network Access の事前確認（`Access-Control-Allow-Private-Network: true`）にも応答します。
* **Android の Brave – `form serve` が動きます（Android スマホ 1 台で 2026 年 12 月に、設定を何も変えずに確認）。** ページから Termux に届かないとき（古い Brave や、`127.0.0.1` を止めるサイトなど）は、予備として `form clip` を使ってください。*以前の情報:* 以前の実機テストでは、Brave で公開ページから `127.0.0.1` に届かず、そのサイトの Shields をオフにしても同じでした。スマホで1つずつは確認していない調査として、Brave のフィルターリストに公開サイトから localhost へのリクエストを止めるルールがあること、localhost の許可設定があること、新しい Brave ではその許可が Chromium の Local Network Access に移ることが挙がっていました。
* **Android の Firefox – 動きます（実機で確認、v0.2.4）。** Firefox for Android で、厳しい Content-Security-Policy（`unsafe-eval` なし、`127.0.0.1` 不許可）の会員登録ページを含め、フォーム入力が動くことを実機で確認しました。同じ厳しい CSP のページで、Android の Chrome でも実機で動くことを確認しました（v0.2.4）。どちらのブラウザでも、すべてのページで動くという意味ではありません。
* **オーバーレイのアプリ:** ほかのアプリが上に表示している間、Android は許可のダイアログ（ローカル ネットワーク、クリップボード）を拒否します。バブル / オーバーレイを閉じ、もう一度タップして許可してください。
* **Android でのブックマークレットの起動**: アドレスバーで名前を入力して出る候補からのみ。ブックマーク一覧から開くとページと切り離されて動かず、`javascript:` をアドレスバーに貼ると `javascript:` の部分が消えます。
* **ローダー**は次の順に試します。①トークンをヘッダーに付けて `http://127.0.0.1:PORT/tgfill.js` を `fetch` し `new Function` で実行（ページが eval を禁止していればインライン `<script>` で実行） → ①b fetch が失敗したらクリップボードの署名付きコード → ②`<script src="http://127.0.0.1:PORT/tgfill.js?t=TOKEN">` → ③失敗パネル（**Paste code**、**Bridge tab**、**Close**）。`/tgfill.js` は正しいトークンがあるときだけ配信します。
* **Content-Security-Policy**（`connect-src`）で `http://127.0.0.1` を許可していないページではリクエストが止まります → そこでもクリップボードモードは使えます（通信しないため）。`unsafe-eval` のない CSP でも、v0.2.4 からはコードをインライン `<script>`（`'unsafe-inline'` だけで動く）として実行します。
* **厳しい CSP のサイト（v0.2.4）:** `unsafe-eval` がなく、`connect-src` / `script-src` に `127.0.0.1` を許可していないページでは、fetch・`<script src>`・`new Function` が止まります。パネルに「*This site's CSP blocks localhost: tap Bridge tab*」と出るので、**Bridge tab** をタップします。`form serve` が配信する 2 つ目のタブ（ページの CSP の対象外）がコードを取得して `postMessage` でページに渡し、ページはそれをインラインスクリプトとして実行します。以降の通信（フォーム → Grok → 対応表）もすべてそのタブ経由です。ブリッジのタブに *Code sent* と出たら、フォームのタブに戻ってください。返ってくるのは JSON の対応表だけで、送信はしません。こうしたページの 1 つで、Android の Chrome と Firefox の実機で動くことを確認しています（v0.2.4）。インラインスクリプトも禁止のページでは、その旨をパネルに出します（`form bookmarklet --full` か `screen do`）。
* **ARIA ベースのフォームと Trusted Types のページ（v0.2.5）。** フォーム作成サービスは、選択肢を `div`（`role=radio` / `role=checkbox` / `role=listbox`、質問は `role=heading`、`aria-labelledby`）で描き、`require-trusted-types-for 'script'` と nonce 付きの `script-src` を送ることがよくあります。v0.2.4 ではそうしたページでテキスト欄しか読めず、ローダーは何も表示せずに止まっていました（`new Function`・インラインスクリプト・`script.src` がどれも `TypeError` になるため）。今回から、ローダーは Trusted Types のポリシー（`termux-grok`）を作り、ページ自身の nonce を付けたインラインスクリプトとしてコードを実行します。失敗した手順はパネルに名前を出し、ローダー自身の処理で例外が出てもパネルに表示します（黙って止まりません）。`form_core.js` は `role=radio` / `role=checkbox` を 1 つずつ欄として読み（ラベル＝選択肢、グループ＝`aria-labelledby` の質問文、必須は `aria-required` か `*`）、`role=listbox` は `role=option` を選択肢に持つ select として読みます。入力は、選ばれた値またはテキストに**完全一致**する 1 つの radio / 選択肢だけをクリックし、ページがクリックを受け付けたか（`aria-checked` / `aria-selected`）を確認して、受け付けなければそう報告します。同意・規約のチェックは絶対に入れず、既定の選択もせず、プロフィールに答えのない必須の質問は *Needs you* に出します。ドロップダウン（`role=listbox`）は一般的なマークアップから作ったもので、合成フォームでのテストのみです。公開されているフォーム作成サービスのフォームの実際のマークアップのコピーを、実際の CSP ヘッダー付きで配信し、ヘッドレス Chrome で確認しています。
* **Paste code** は、ブラウザがページにクリップボードの読み取りを許可しないとき、パネル内のテキストボックスに貼り付ける方式になりました（`prompt()` は長い貼り付けを約 5,000 文字で切ってしまい、署名付きコードは約 24,000 文字あるため *bad signature* になっていました）。確認に失敗したときは貼り付けた文字数を表示します。
* **クリップボードのプライバシー:** クリップボードモードでは、フォームのデータ（ラベルと現在の値、パスワードなし）と、その後に対応付け（そのフォーム用のプロフィールの値）がクリップボードに入ります。ほかのものをコピーするまで、クリップボードを読めるアプリからは見えます。

**既知の制限**: 別オリジンの iframe や closed shadow DOM の中の欄は見えません。本物の入力欄でない独自部品（`<div>` で作ったプルダウンなど）には入力できません。ブックマークレットの実行中はトークンがページのスクリプトから見えるため、悪意あるページが `form serve` の起動中にそれを再利用できる可能性があります（得られるのはそのページのフォームに合うプロフィール値で、フォームを入力すれば渡る情報と同じです）。気になる場合は `--rotate` してください。Grok が検査で認められない形に変えた値（プロフィールにかなしかない名前のローマ字など）は拒否され「要対応」に出ます。テスト用フォームと jsdom のテストは合成データです。

#### Termux:Widget: `form serve` / `form clip` をワンタップで起動（v0.2.3）

Termux:Widget アドオンを入れると、Termux を開いて入力しなくても、ホーム画面のウィジェットからサーバーを起動できます。

```sh
bash scripts/install-shortcuts.sh        # scripts/shortcuts/*（tgfill-serve、tgfill-clip、otp）を ~/.shortcuts にコピーして実行可能にする
```

`install-shortcuts.sh` は既存のショートカットを上書きしません（*kept* と表示してそのまま残します）。`bash scripts/install-shortcuts.sh --force` で置き換え、古いものは `~/.shortcuts/.backup/` に保存します（v0.2.10）。Termux:Widget は名前がドットで始まるファイルやフォルダーを表示しないので、バックアップがショートカットとして並ぶことはありません。実行すると、古い `tgfill-chrome` / `tgfill-brave` と、以前の `--force` で `~/.shortcuts` に残ったこのインストーラーの `名前.bak-<日時>` ファイルも `~/.shortcuts/.backup/` に移します。`~/.shortcuts` にあるほかのファイルには触りません。入れたあとは Termux:Widget を更新してください（ホーム画面のウィジェットを長押しして更新するか、置き直す）。

* **tgfill-serve**（v0.2.10）: Chrome / Firefox / Brave 用に `python -m termux_grok form serve --yes` を実行します（動いている間は Termux の wake lock も取ります）。tgfill-chrome と tgfill-brave をまとめたものです。
* **tgfill-clip**（v0.2.10）: ページから Termux に届かないときの予備、クリップボードモードの `python -m termux_grok form clip --yes` を実行します。

`--yes` はプライバシー通知の `Continue? [y/N]` の質問だけを省きます。通知そのものはウィジェットの画面に表示され、ショートカットを使うことで同意したことになります。プロフィールが複数あれば選択画面はそのまま出ます。いつも同じプロフィールを使うなら、`~/.shortcuts` のコピーを編集して `--yes` の後ろに `--profile 名前` を足してください。リポジトリは `$TERMUX_GROK_DIR`、なければ `~/termux-grok-kit` から探します。
* **otp**（v0.2.6）: `python -m termux_grok otp` を、手で実行するときと同じ既定で動かします。自分のメールボックスに届くワンタイムコードを最大 300 秒待ち、フォーカス中の欄に入力し（Shizuku / `rish` が必要）、振動します。待っている間は wake lock を取ります。追加の引数はそのまま渡るので、たとえば `~/.shortcuts` のコピーを編集して `--copy` を足せます。ショートカット自身は何も出力しないので、表示は `otp` が出すものだけです。`otp` が終わると `Press Enter to close.` と出て Enter を待つので、ウィジェットの画面が閉じる前に結果を読めます。v0.2.10 より前のショートカットが入っている場合は、インストーラーをもう一度実行してください。ないものは追加され、古い `tgfill-chrome` / `tgfill-brave` は `~/.shortcuts/.backup/` に移り、既存の `tgfill-serve`、`tgfill-clip`、`otp` はそのまま残ります。そのあとウィジェットを更新してください。

### 予備: `screen do`

```sh
python -m termux_grok screen do "抽選応募フォームに profile の情報を入力して。送信ボタンは押さないで" --dry-run
python -m termux_grok screen do "抽選応募フォームに profile の情報を入力して。送信ボタンは押さないで"
```

**正しい画面を前面にする。** Termux から `screen do` を起動すると、**前面にあるのは Termux 自身**なので、最初のスクリーンショットはフォームではなくターミナルになります。次の2つで解決します。

- `--open <URL|パッケージ名>` で先に対象を開きます。`http(s)` の URL は rish 経由の `am start -a android.intent.action.VIEW -d <url>` で開き（使えなければ `termux-open-url`）、`--browser com.brave.browser` を付けると Brave で開きます。パッケージ名（例 `com.brave.browser`）は `monkey -p <pkg> …` で起動します（失敗時は `am start`）。
- 最初のスクリーンショットの前に**カウントダウン**があり、その間にアプリを切り替えられます。既定は **5秒**、`--open` のあとは **3秒**。`--wait N` で変更できます（`--wait 0` で無効）。

さらに、撮影のたびに rish 経由で `dumpsys window | grep mCurrentFocus` を実行し、前面のアプリを確認します。Termux が前面なのに Grok が `done` と答えた場合、その答えは無視して警告を出し、少し待って撮り直します（数回続くと、成功ではなく失敗として終了します）。Grok への指示にも「画面が Termux のターミナルなら `done` ではなく `wait` を返す」と書いてあります。

**共有モード: ページを再読み込みせずに戻す（`--return-to`）。** `--open <URL>` はページを**開き直します**。セッション/SSL/ワンタイムのページだと壊れます（開き直した URL が 404 になることがあります）。Brave から Termux に共有したときは、ページはすでに表示されているので、代わりに **`--return-to <パッケージ名>`** を使います。アプリを前面に戻すだけ（`monkey -p <pkg> -c android.intent.category.LAUNCHER 1`、だめなら `am start`）で、既存のタスクが再開されます。共有された URL は **`--url-hint URL`** で渡します。Grok への文脈としてだけ送られ（スキーム・ホスト・パスのみ。トークンが入りうるクエリとフラグメントは削除）、開かれません。`--open` にパッケージ名を渡しても同じく前面に戻します。

```sh
python -m termux_grok screen do "フォームを入力して。送信は押さないで" \
  --return-to com.brave.browser --url-hint "https://example.com/entry" --profile taro
```

```sh
# Brave で Google フォームを開く: 開く → 3秒待つ → 計画だけ表示（安全な初回テスト）
python -m termux_grok screen do "抽選応募フォームに profile の情報を入力して。送信ボタンは押さないで" \
  --open "https://docs.google.com/forms/d/e/FORM_ID/viewform" --browser com.brave.browser --dry-run

# 同じことを実際に操作（送信/応募の手前では y/N で止まる）
python -m termux_grok screen do "抽選応募フォームに profile の情報を入力して。送信ボタンは押さないで" \
  --open "https://docs.google.com/forms/d/e/FORM_ID/viewform" --browser com.brave.browser

# 手動でアプリを切り替える: 10秒カウントダウン（--open なし）
python -m termux_grok screen do "この画面のフォームを入力して。送信は押さないで" --wait 10
```

**他のアプリが前面のときの確認。** Brave を見ているときにターミナルの `y/N` は使えません。送信系のタップに確認が必要で Termux が前面でないときは、**Termux:API のダイアログ**（`termux-dialog confirm`）を他のアプリの上に表示し、通知と短い振動も送ります（`termux-notification`、`termux-vibrate`。`--no-alert` で無効）。Termux:API がない場合や Termux が前面の場合は、ターミナルの `y/N` になります。

`screen do` は**スクリーンショット駆動のエージェントループ**です。**静止画のスクリーンショットを見て動くもので、リアルタイム動画ではありません**。スクリーンショット1枚と **Android のUIツリー**（`uiautomator dump`）→ Grok 1回 → フォーム欄などを**まとめて**操作（バッチ）して `input` で実行し、確認・スクロール・続行のときだけ新しいスクリーンショットを撮ります。1ステップは数秒です。

**欄の狙い方（v0.1.4）。** UIツリーには、Brave/Chrome のページ内のフォーム欄も含め、すべての入力欄の正確な位置が載っています。Grok には番号付きの一覧（`[5] field "メールアドレス" (empty)`、`[7] field "パスワード" PASSWORD`、`[12] button "確認画面へ進む"`）をスクリーンショットと一緒に渡し、要素の番号で答えてもらいます（`{"type":"fill","id":5,"text":"…"}`）。CLI はその**入力欄の中央**をタップします（横のラベルではなく）。各欄で、元の文字を消してから入力し、**UIツリーで値を読み直して**、違っていれば1回だけやり直します（間違って別の欄に入った文字も元に戻します）。キーボードの下や画面外の欄は、キーボードを閉じるかスクロールしてから、ツリーを読み直して入力します。使えるツリーがないとき（一部のゲーム・canvas アプリ、`--no-ui-tree`）だけ、**送ったスクリーンショット上の** x,y ピクセル（サイズはプロンプトに明記）で答えてもらい、CLI が実画面のピクセルに変換します。

**長いフォーム（v0.1.5）。** v0.1.4 を Brave の長い会員登録フォームで試したところ、文字が1つ前の欄に入る（フリガナ欄に漢字の氏名）、ASCII が日本語キーボードで変換されてしまう、ダンプのたびに番号が変わる、下の方の欄まで届かない、という問題がありました。v0.1.5 では:

- **フォーカスを確認してから入力。** タップ後、欄に本当にフォーカスが移るまで待ちます（`dumpsys input_method` の `StartInput` カウンタを最大1.5秒ポーリング。1回0.2秒程度）。移らなければもう1回タップし、それから文字を入れます。
- **文字はすべて貼り付け**、キーボードアプリ経由の入力はしません: `termux-clipboard-set`（タップと並行）→ Ctrl+A + DEL で消去（Android 12 以前は DEL × 文字数）→ `KEYCODE_PASTE`。開始時のクリップボードは最後に元に戻します。そのため `screen do` には Termux:API が必須です（ない場合は ASCII だけ `input text` で入れ、警告を出します）。
- **番号は固定、入力済みの記録つき。** 要素の番号はダンプやスクロールをまたいでも変わりません（resource-id かラベルと、ページ上の位置で対応づけ）。Grok には各要素の状態（`[done, value checked]`、`[password: left for the user]`、`[FAILED: …]`）と、画面外に出た欄の `SEEN EARLIER` 一覧を渡します。確認済みの欄は二度と入力せず、画面外に出た番号を指定されたらそこまでスクロールで戻ります。
- **ページ全体。** バッチの後、CLI が自分で画面の約60%ずつスクロールし（先にキーボードを閉じます）、ツリーを読み直して、新しい欄があるときだけ Grok を呼びます。ページの最後まで見るまで `done` は受け付けません（スクロールしても動かない、または2回続けて新しい欄がない）。未入力の必須欄は最後に一覧表示します。`--no-auto-scroll` で v0.1.4 の動きに戻せます。
- **プルダウン・ラジオ・チェックボックス。** 都道府県のような `<select>` 用の `select` 操作を追加（CLI がリストを開き、選択肢までスクロールして選びます）。ラジオボタンとチェックボックスはタップして状態を確認します。
- **UIダンプを減らす。** `uiautomator dump` は実機で1回2〜2.5秒かかるので、1画面分の欄をまとめて1回のダンプで確認し（別の欄に入った文字もここで直します）、そのダンプを次のステップでも使います。キーボードの下の欄は、位置がわかっていればダンプし直さずにキーボードを閉じてタップします。

**パスワード判定・消去・最後の再確認・バイブ（v0.1.8）。** v0.1.7 を実機で試したところ、ラベルは正しくなったものの、メールアドレス確認欄がパスワード欄としてスキップされる、電話番号が空のまま（自動入力ポップアップに隠れた）、消去がページの `<input>` で効かず、リトライのたびに上から貼り付けて 市区町村・番地が `千代田区千代田東京東京都東京都` のように増える、という問題が残りました。v0.1.8 では:

- **パスワード欄の判定はノード自身で。** 欄の `password="true"` か、その欄自身のラベルが パスワード / password のときだけパスワード欄とみなします。プレースホルダー、HTML の id、隣のラベルは使いません。メール / mail を含むラベル（メールアドレス確認）は、ノードに password 属性がない限りパスワード欄になりません。一度パスワードと判定されたら外れない仕様も止めました。モデルが誤って `secret` を付けても無視して入力します（「…確認」欄でモデルが文字を返さなかったときは、確認元の欄に入れた値を使います）。
- **すでに入っている値は触りません**（郵便番号からページが市区町村を自動入力した場合も。全角・空白の違いは無視）。郵便番号の入力後は少し待ち、ページを読み直してから次の欄に進みます。
- **消去は確認つき。** 文字が入っている欄は、全選択+DEL と END+DEL×文字数で消してから読み直し、残っていれば別の方法（Shift+END+DEL、HOME+前方削除）で消してもう一度確認します。空になった欄にだけ貼り付けます。消せないときは何も追加せず、その欄を報告します。1つの欄に入力するのは合計3回までで、それ以降は「諦め」として Grok に再試行しないよう伝えます。
- **最後の再確認。** 終了前（完了・失敗・停止・ステップ上限）に、Grok が入力したのに確認できていない欄（ポップアップやキーボードに隠れた、確認前にスクロールで外れた、リトライ後も違う）をもう一度見ます。キーボードを閉じ（自動入力ポップアップも閉じます）、ページを読み直し、空または違う欄はもう一度入力します。最後に、空のまま・違う値の欄とその理由を一覧にします（`left empty or not confirmed: 電話番号 (…)`）。
- **終了時のバイブ。** `screen do` は完了・停止・中断・エラーのどれで終わっても `termux-vibrate -d 300` で短く振動し、要約を `termux-toast` で表示します。Termux:API が必要で、ない場合は何もしません。`--no-vibrate` で止められます。
- **`--save-ui DIR`**: 実行中に読んだ UI ダンプ（XML）をスマホ内の DIR に保存します（権限 600。ページの文字と入力内容が含まれます）。ラベルがずれたときの原因調査用です。プルダウンの表示値（東京(23区内)）は下の欄のラベルに使わなくなり、ラベルがずれて見えるときは欄のプレースホルダー / id を優先するよう Grok に伝えます。

**ラベルは画面の配置から・固定ヘッダー・住所（v0.1.7）。** v0.1.6 をあるショップの会員登録フォームで試したところ、値がすべて1つ下の欄にずれる（フリガナ欄に「山田 太郎」、メール欄に「ヤマダ タロウ」、最初のお名前は空）、郵便番号に電話番号が入る、都道府県・市区町村が 東京都・千代田区 ではなく 北海道・北見市 になる、固定ヘッダーの「ショップへ戻る」に向かってスクロールし続けて失敗し、最後の住所欄が空のまま、という問題がありました。v0.1.7 では:

- **ラベルは画面上でその入力欄のすぐ上（または左）にある文字から取ります。** ページのソース順は使いません。`<label>` が入力欄の後ろに書かれたページや、フォームの前にある固定ヘッダーでもずれません。欄の中のプレースホルダー、離れた見出し、右寄せのヘッダーリンクはラベルにしません。ラベルが画面外に出た欄は、前のラベルを保ちます。
- **固定ヘッダーを見分けます**（ページをスクロールしても画面上の位置が変わらない要素）。そこへはスクロールしません。`fill` はテキスト欄だけ、`select` はプルダウンだけに使い、それ以外はスクロールせずにログを出して断ります。スクロールしてもページが動かなければすぐやめます。1つの欄の失敗で他の欄や下の欄へのスクロールが止まることはありません。
- **住所の分割。** プロフィールに `住所: 東京都千代田区千代田1-1` のような1行があれば、CLI が 都道府県 / 市区町村 / それ以降の住所（`東京都` / `千代田区` / `千代田1-1`）に分けて、その値を Grok に渡します。
- **プルダウン。** 実際に開いたリストの行だけを選択肢とみなします（下のページの文字は使いません）。リストを下へ、次に上へスクロールして完全一致の選択肢を探します。部分一致は当てはまる行が1つだけのときに限ります。見つからなければ「見つからない」と報告し、先頭の項目を選ぶことはありません。リストが開かなかった場合も報告します。選んだ結果は読み直して確認します。
- **キーボードアプリと自動入力バー。** キーボードが出ている間は、残りの表示領域の下約7%を隠れているものとして扱い（Dashlane などの自動入力バーが出る場所）、そこにある欄は先にキーボードを閉じてからタップします。キーボードが出るタップの後は、次のタップまで0.4秒待ってキーボードが出きるのを待ちます。

流れ: スクリーンショット → Grok ビジョン（指示・履歴・画面サイズ・プロフィール）→ JSONの操作リスト（要素番号）→ `rish` の `input` でまとめて実行（要素の中央をタップ・消去・入力・読み直し）→ 繰り返し。`ask_confirm` が出たら `y/N` で止まり、`done` で終了します。

返される操作（スクリーンショット1枚につき JSON の `{"actions":[…]}`）: `fill id,text`（欄をタップ・フォーカス待ち・消去・貼り付け・確認）· `fill id,secret:password` · `select id,option` · `tap id` · `type text` · `swipe` · `back` · `wait` · `ask_confirm id` · `done`（UIツリーがないときだけ `id` の代わりに `x,y`）

**代表的な使い方: 抽選応募フォームの自動入力（送信の手前で止まる）。** 氏名・住所・電話番号をローカルのプロフィールファイルに書き、ブラウザでフォームを開いて上のコマンドを実行します。Grok が各欄をタップし、プロフィールの値を入力し、スクロールして、最後に「全項目を入力しました。送信ボタンはあなたが押してください」と `done` を返します。応募/送信の最後の一押しはあなたです。指示に送信まで含めた場合も、CLI がまず `[y/N]` で止まります。

安全設計:

- **送信系のタップの前に確認。** モデルには、送信・購入・応募・確定（送信 / 応募 / 購入 / 確定 / 注文 など）を `tap` ではなく `ask_confirm` で返すよう指示しています。CLI はそれを信用せず、同じキーワードに一致するラベル/理由の `tap` も `y/N` に切り替えます。`--yes` はプライバシー確認を省くだけで、**操作の確認は決して省けません**。
- **バッチは送信系の操作の手前で必ず止まります**（そこで `y/N` を確認し、残りは破棄）。スワイプ/戻るの後と、正しく入力できなかった欄の後でも区切ります（Grok が今の画面を見直します）。上限は `--max-batch`（既定8）。
- **`--dry-run`** は予定のバッチを表示するだけで何も実行しません。
- **`--max-steps`**（既定30。長いフォームは何画面にもなるため）、バッチ後の待ち **`--delay`**（既定0.5秒）、同じ操作が3回続いたら停止。
- 操作は検証します。未知の操作、画面外の座標、改行を含むテキストは拒否され、実行されません。
- **パスワードを Grok の答えから入力することはありません。** パスワード欄（UIツリーの `password="true"`、またはパスワード/password というラベル）は**飛ばして、最後に一覧で知らせます**（`password fields left for you: …`）。プロフィールに `password: …` の行があり、**かつ** `--allow-passwords` を付けたときだけ、CLI がその値を自分で入力します。この行は送信前にプロフィールから取り除くので、api.x.ai にもログにも履歴にも出ません。カード番号・ワンタイムコードは入力しません。画面上の文字（UIツリーも）は「信頼できないデータ」として扱い、指示としては従いません。
- 送信系の判定には、Grok のラベルに加えて **UIツリー上のボタンの実際の文字**も使います（確認ダイアログにはその文字を表示）。
- キーボードを閉じる BACK は、`dumpsys input_method` でキーボードが出ていると分かったときだけ送ります（誤ってページを戻らないように）。
- 入力: フォーカスを待ってから既存の文字を消し（Android 13 以降は Ctrl+A + DEL、それ以前は `MOVE_END` + 文字数ぶんの `DEL`）、**すべての文字をクリップボード経由で貼り付けます**（`termux-clipboard-set` が必要なので Termux:API を入れてください）。`input text`（キーボードアプリ経由。日本語キーボードだと ASCII が変換されていました）は使いません。クリップボードは開始時に保存し、最後に元に戻します（パスワードの後はいったん空にします）。
- Android が保護している画面（一部の銀行/DRMアプリ）はスクリーンショットが黒くなります。それを回避する処理はしません。

**プロフィール（ローカルのみ・リポジトリには入りません）— 1人1ファイル。** `~/.config/termux-grok/profiles/<名前>` に置きます（ファイル名がプロフィール名）。必ず `chmod 600` にしてください。1行1項目の `キー: 値` の自由形式で、`#` で始まる行は無視されます。家族2人分のダミー [`profiles.example/`](profiles.example) があります。ファイル全体が毎ステップ api.x.ai に送られるので、フォームに必要な項目だけにし、カード情報は絶対に書かないでください。例外として、任意の `password: …` 行は**送信されず**（ローカルで取り除きます）、`--allow-passwords` のときだけ使われます。

```sh
mkdir -p ~/.config/termux-grok/profiles
cp profiles.example/* ~/.config/termux-grok/profiles/   # ダミーをコピー
nano ~/.config/termux-grok/profiles/taro                # 本物の情報に書き換える
nano ~/.config/termux-grok/profiles/hanako
chmod 600 ~/.config/termux-grok/profiles/*
python -m termux_grok screen profiles                   # 名前だけ表示（中身は出ません）
```

- `--profile taro` で選びます。`--profile` なしの場合: 1つだけなら自動で使い、複数あるときは選択を求めます（Termux:API があれば `termux-dialog radio` のリスト、なければ番号付きメニュー）。対話できない実行では `--profile 名前` を付けるよう案内します。
- プロフィールが**1つもない**ときは、Grok に失敗させず、作り方を表示して止まります。個人データなしで動かすなら `--no-profile`。
- 従来の単一ファイル `~/.config/termux-grok/profile`（または `$TERMUX_GROK_PROFILE`）もそのまま使え、`default` という名前で表示されます。
- CLI が表示するのは選んだプロフィールの**名前**だけです。

**Brave から Termux へ共有（ヘルパー）。** [`scripts/termux-url-opener`](scripts/termux-url-opener) は、そのまま使える Android の共有先スクリプトです。

```sh
python -m termux_grok install-share       # ~/bin/termux-url-opener にコピー（既存のものは .bak-<日時> に退避）
```

あとは Brave でフォームを開き、**共有 → Termux**。共有テキストから URL を取り出して `--url-hint` に渡し、`--return-to` でブラウザを前面に戻し（URL は開き直しません）、プロフィールを選ばせ、「画面のフォームを選んだプロフィールで入力して、送信は押さない」という汎用の指示で実行します。プライバシー確認の `y/N` と、送信系のタップ前のダイアログはそのままです。設定は環境変数で: `TERMUX_GROK_BROWSER`（既定 `com.brave.browser`）、`TERMUX_GROK_DIR`（既定 `~/termux-grok-kit`、`.env` を読む場所）、`TERMUX_GROK_STEPS`（既定12）。

Shizuku と `rish` が必要です（タップとスクリーンショット）。各サイトの規約を守り、自分のフォームの入力補助として使ってください。大量応募や制限の回避には使わないでください。

### セットアップ

```sh
pkg update && pkg install python git termux-api
git clone https://github.com/xodeki/termux-grok-kit && cd termux-grok-kit
cp .env.example .env && chmod 600 .env    # XAI_API_KEY / GMAIL_ADDRESS / GMAIL_APP_PASSWORD を記入
```

v0.2.1 から、すべての `termux-grok` / `python -m termux_grok` コマンドが `.env` を自分で読み込みます（新しい Termux セッションでも可）。使うのは次のうち最初に見つかった1つ: `$TERMUX_GROK_DIR/.env`、リポジトリの `.env`、`~/termux-grok-kit/.env`。すでに設定済みの変数は上書きせず、空の値は無視し、グループや他人が読める権限のファイルは**読み込まず**（`chmod 600` を促す警告を表示）、値は表示しません。`TERMUX_GROK_NO_DOTENV=1` で無効にできます。（従来の `set -a && . ./.env && set +a` も使えます。）


- xAI APIキー: <https://console.x.ai>
- Gmailアプリパスワード: 2段階認証を有効にして <https://myaccount.google.com/apppasswords> で発行（IMAP有効化が必要）。Yahoo!メール等は `IMAP_HOST` を設定。
- Shizuku と `rish`（`--type`・スクリーンショット取得・`screen do` に必要）。Termux:API は **`screen do` に必須**（v0.1.5 から文字はすべてクリップボード経由で貼り付けます）、`--copy` / `--vibrate` では任意。
- **`screen do` には `pkg install python-pillow` を推奨**（アップロード前にスクリーンショットを縮小して明らかに速くなります。[速度](#速度-screen-do)参照）。

**ワンライナーでインストール**（`termux-grok` コマンドが入ります。`XAI_API_KEY` は自分でシェルに設定してください）:

```sh
pkg install -y python git && pip install --upgrade git+https://github.com/xodeki/termux-grok-kit && termux-grok screen do --help
```

（テストは Linux の仮想環境で行いました。スマホでは上の clone して実行する方法を使っています。）

### 使い方

```sh
python -m termux_grok screen do "<指示>" --dry-run   # 予定のバッチを表示するだけ（安全な初回テスト）
python -m termux_grok screen do "<指示>" --allow-passwords   # パスワード欄もプロフィールの password: 行で入力
python -m termux_grok screen do "<指示>" --no-ui-tree        # スクリーンショットの座標だけで操作（UIツリーが使えないアプリ）
python -m termux_grok screen do "<指示>" --model grok-4.20-0309-non-reasoning --image-size 800 --delay 0.3   # 速度の調整
python -m termux_grok screen do "<指示>" --open "https://docs.google.com/forms/d/e/FORM_ID/viewform" --browser com.brave.browser --dry-run
python -m termux_grok screen do "<指示>" --wait 10    # 手動でアプリを切り替えるための10秒カウントダウン
python -m termux_grok screen do "<指示>" --return-to com.brave.browser --url-hint "https://example.com/form" --profile taro --dry-run
python -m termux_grok screen profiles                # プロフィール名の一覧
python -m termux_grok install-share                  # 共有ヘルパーをインストール
python -m termux_grok screen do "<指示>" --max-steps 10 --delay 1.5
python -m termux_grok screen do "<指示>" --yes       # プライバシー確認のみ省略。送信の確認は残る
python -m termux_grok otp                            # 待ち受け、フォーカス中の欄に入力、振動
python -m termux_grok otp --mode idle
python -m termux_grok otp --mode poll --poll-method noop
python -m termux_grok otp --poll-method status       # 比較用: STATUS のみ（遅くなることがある）
python -m termux_grok otp --poll-method examine
python -m termux_grok otp --mailbox "[Gmail]/All Mail"
python -m termux_grok otp --no-type --no-vibrate     # 表示のみ（入力も振動もしない）
python -m termux_grok otp --copy                     # クリップボードにもコピー
python -m termux_grok otp --show-source              # 送信者の表示名/ドメインと件名も出す
python -m termux_grok otp --quiet                    # コードだけ標準出力へ（パイプ用）
python -m termux_grok triage --dry-run      # Grokに送る内容を確認（API呼び出しなし）
python -m termux_grok triage --limit 10
python -m termux_grok screen --prompt "この画面の操作できる部分を教えて"          # 保存済みの最新ショット
python -m termux_grok screen --capture --prompt "この画面の操作できる部分を教えて" # ライブ撮影（Shizuku）
python -m termux_grok screen --save shot.png --prompt "この画面の操作できる部分を教えて"
python -m termux_grok screen --image shot.png --yes
python -m termux_grok ntp
```

`screen` の既定は、`/sdcard/Pictures/Screenshots`、`/sdcard/DCIM/Screenshots`、または Termux の `~/storage/pictures|dcim/Screenshots`（`termux-setup-storage` 後）にある最新の `.png` です。確認の前に、標準エラーへファイル名と経過時間を出します（例: `using latest screenshot: Screenshot_xxx.png (taken 3 min ago, 06:35:12)`）。保存ショットがなければライブ撮影にフォールバックします。今の画面を必ず撮りたいときは `--capture`、特定のファイルは `--image PATH` です。

複数アカウント: フラグなしの `python -m termux_grok otp` で、`.env` のメインアカウント（`GMAIL_ADDRESS` / `GMAIL_APP_PASSWORD`）と、`$TERMUX_GROK_ACCOUNTS` または（未設定なら）`~/.config/termux-grok/accounts` にある追加アカウントを**すべて同時に**見張ります。ファイルは必ず `chmod 600` にしてください（他者に読めると拒否し、そのコマンドを案内します）。1行1アカウントで `アドレス:アプリパスワード[:imap.host]`。`--accounts-file` を付けたときも env はマージします。同じアドレスは小文字で重複排除し、ファイル側が優先されます。env のアカウントは先頭のままなので、最初のメールボックスだけを見る `triage` の動きは変わりません。起動時の表示は件数だけです（アドレスは出しません）。`--only` でアドレスの一部を指定すると絞り込めます。

```sh
mkdir -p ~/.config/termux-grok
chmod 600 ~/.config/termux-grok/accounts
python -m termux_grok otp          # env + ファイル、例: "Waiting ... on 3 account(s)"
python -m termux_grok otp --only example.com
```

`otp` の既定は、届いたコードをフォーカス中の欄に入力（Shizuku/`rish`）し、振動もします。`--copy` は付けたときだけコピーします。待っているあいだに入力したいアプリへ切り替えて欄をフォーカスしておいてください。`--no-type` / `--no-vibrate` で無効化できます（`--no-copy` もありますが、コピーはもともとオフです）。`rish` が `PATH` にない（または入力に失敗した）ときは、コード表示と振動・コピーはそのまま行い、標準エラーに `rish not found; skipped typing (use --no-type to silence)` のような警告を出します。

サーバーがログインを拒否したとき（アプリパスワードの誤り・失効、IMAP 無効）は、対象のアドレスをマスクした形（例: `u***@example.com`）で示す日英のエラーを表示し（パスワードは表示しません）、そのアカウントの監視をやめます。すべてのアカウントが拒否された場合は、タイムアウトまで待たずに終了コード 2 で止まります。ほかのアカウントの監視は続きます。一時的な接続エラーはこれまでどおり再試行しますが、3回続けて失敗すると、アカウントごとに1回だけ警告を出します。これらの表示は `--quiet` でも出ます。

既定の出力にはメールアドレスを出さないので、画面収録してもアドレスは写りません。`--show-source` を付けると、最後に送信者の表示名とドメイン、件名を標準エラーへ出します（例: `(from Pokemon Center (pokemon.co.jp): 【ポケモンセンターオンライン】…)`）。自分のアカウントアドレスは出しません。アドレスを出す場合は `a***@example.com` のようにマスクします。

`otp` は標準ではコードを標準出力に出し、待ち時間と処理時間を標準エラーに出します（端末のローカル時刻、`HH:MM:SS.mmm`）。`--quiet` を付けるとタイミング表示は出さず、コードだけが標準出力に出ます。`rish` がないときなどの警告は標準エラーに出ることがあります。例:

```
started 05:55:04.135
Waiting up to 300s for a one-time code on 1 account(s) [hybrid, INBOX, noop]...
150737
received 05:55:12.345 (waited 8.21s)
mail 05:55:07 → gmail 05:55:11 (+4s delivery) → received 05:55:12.345 (+1.3s detect via poll)
printed in 0.01s
typed in 0.45s
total 8.37s
```

内訳は端末のローカル時区です。`mail` はメールの `Date` ヘッダー（送信側が書いた時刻、秒精度）、`gmail` は IMAP の `INTERNALDATE`（メールボックスに届いた時刻、同じく秒精度）です。`(+Ns delivery)` は送信側MTAからGmailまでの配送遅延で、**クライアント側では短くできません**。`(+Ns detect)` はメールボックス到着から、このツールが新しいUIDに気づくまでの時間です。ヘッダーの時区は端末時計に変換します。

実機での目安: 配送は約1秒、検知は約5.7秒（Gmail側の下限で、`noop` と `examine` は同じ）、表示と入力は0.2秒未満です。

`stages: noticed …, fetch+read …s`（v0.2.8）は、メールボックスの変化に気づいてから、メッセージの取得と読み取りにかかった時間を分けて表示します。取得が遅いのか、通知が遅いのかを見分けられます。v0.2.8 から、`otp` はコードが見つかった時点ですぐに表示し、監視用の接続はバックグラウンドで閉じます（ログアウトを待ちません）。また、`NOOP` のあとや IDLE 中に新しい `EXISTS` 件数が知らされた場合は、`STATUS UIDNEXT` が古い値のままでも新着として確認します。

`typed in …` は入力に実際に成功したときだけ出ます。`printed` はコードを検知してから標準出力に出すまでの時間です（コードは必ず先に表示します）。`--copy` の `termux-clipboard-set` は**バックグラウンド**で走り、`total` はそれを待ちません。`copied in …` はコピーが終わったときに出ます。Termux:API のクリップボード書き込みはたいてい **1〜3秒** かかります（初回はさらに長いこともあります）。これはプラグイン側の時間です。

起動時にクリップボードの読み書きはしません（書き込みは Android のコピー通知、Android 13 以降の読み取りは「…から貼り付けられました」通知の原因になります）。`--copy` 時に Termux:API を起こす場合は、副作用のない `termux-battery-status` だけです。

検知の既定は **`--mode hybrid`** です。一方のIMAP接続は **IDLE** を維持し、もう一方は **INBOX を SELECT したまま** 0.5 秒ごとにポーリングします。先に新しいUIDを見た方が勝ち、内訳に `via poll` または `via idle` が出ます。Gmail の IDLE 通知は約15秒遅れることがあります。2本目の接続で `STATUS UIDNEXT` だけを叩くと、キャッシュされた値が返って約5秒遅れることもあります。既定の **`--poll-method noop`** は定番のポーリング方式で、SELECT 済み INBOX に対して `NOOP`（新しい `EXISTS` を流す）のあと `STATUS UIDNEXT` を 0.5 秒ごとに送ります。比較用に `examine`（mailbox を再 EXAMINE して新しい UIDNEXT を取る）と `status`（STATUS のみ）もあります。`--mode idle` は IDLE のみ、`--mode poll` は 0.5 秒ポーリングのみです。監視フォルダの既定は `INBOX` です（Gmail のタブ分類でも OTP は INBOX に届きます）。必要なら `--mailbox "[Gmail]/All Mail"` も使えます。新しいUIDだけを取得します（`INTERNALDATE` + ヘッダー + 本文先頭16KiBの `BODY.PEEK`）。

### ロードマップ

- `screen do`: クリップボードを使わない高速入力のため、ADB キーボード（IME）に任意で対応する。
- `screen do --log DIR`: ステップごとの記録（スクリーンショットと操作）をローカルに保存して見直せるようにする。
- アップロード前に、指定領域を端末内でぼかす/隠す。
- Termux:API の音声認識で指示を声で入力する。
- 実記録に基づくテストの追加、PyPI / Termux パッケージ化（任意）。

#### 今後の予定

`form` の活用アイデアです。予定や約束ではなく、今後考えられる使い方の例です。

- **出品フォームの入力補助:** 自分の在庫 CSV から 1 行を選び、Grok がタイトル・説明文・カテゴリ・状態・価格を出品フォームに対応付けます。最初はテキストのみ（写真は自分で選ぶ）。送信ボタンは必ず自分で押します。まとめての連続出品はしません。
- **問い合わせ・サポート・返品依頼のフォーム:** 短いメモ（注文番号と状況）から丁寧な文面を作り、注文番号や連絡先の欄と一緒に入力します。
- **個人の支出・家計簿の記録:** 貼り付けた注文確認のテキストを日付・品目・金額・カテゴリに分け、自分のフォームや管理ページに入力します。
- **ブログやショップの CMS の下書き:** メモや CSV の 1 行から、タイトル・タグ・説明文を下書きとして入力します。

どれも今の仕組みをそのまま使います。Grok は JSON の対応表だけを返し、テスト済みの固定 JS が欄に入力し、自動で送信することはなく、パスワードの行は送信しません。

### Grok API の使い方

`termux_grok/grok.py` が `POST https://api.x.ai/v1/responses` を呼びます（`XAI_API_KEY`、モデルは `XAI_MODEL`、既定 `grok-4.7`。`screen do` は専用の高速な既定モデルを使います。[速度](#速度-screen-do)参照）。`triage` はマスク済みのテキストのみ、`screen` は確認のうえスクリーンショットを送信します。`screen do` は毎ステップ、スクリーンショット・指示・履歴・画面サイズ・選んだローカルプロフィールのテキスト（と `--url-hint` があればクエリを除いたページURL）を送り、検証済みのJSON操作のバッチを受け取って `rish` で実行します。`otp` は一切APIに接続しません。

`form`（v0.2.0）は `POST https://api.x.ai/v1/chat/completions` を `response_format: {type: json_schema, strict: true}` で呼び、対応表（`fills: [{ref, action: set|select|check, value}]`、`unmapped`）だけを受け取ります。既定モデルは推論なしの `grok-4.3`（`--model` または `XAI_FORM_MODEL`）。答えはページに渡す前にスマホ側で検査します。

### 速度: `screen do`

Grok への往復は1回で数秒かかるので、`screen do` は往復を減らすように作ってあります。

| 項目 | 内容 |
|---|---|
| **バッチ実行** | スクリーンショット1枚で最大 `--max-batch`（8）個の操作。`fill` は「欄をタップ・消去・入力・読み直し」。キーボードの下や画面外の欄も含めて一度に入力します（CLI がキーボードを閉じるかスクロールして、ツリーを読み直します）。次のスクリーンショットは確認・続行のためだけに撮ります。送信系の操作とスワイプ/戻るでは必ずバッチが止まります。UIツリーがないときは、`--keyboard-limit`（画面の高さの55%）をキーボードの上端とみなします。 |
| **撮影を速く** | `screencap` を **`-p` なし**（生ピクセル。スマホ側のPNG圧縮が数秒かかっていました）で `/sdcard/Download/.termux_grok_screen.raw` に書き、Termux が直接読みます。同時に `uiautomator dump` を**並行して**実行し、すべて**1本の常駐 rish シェル**で行います（ステップごとの rish 起動や削除用の呼び出しなし）。前面アプリも追加の `dumpsys` ではなく UIツリーから取ります。最初に1回 `termux-setup-storage` が必要で、ないときは従来のPNG経路を使い、その旨を表示します。 |
| **読み直しのコスト** | `uiautomator dump` は実機で1回2〜2.5秒かかるため、v0.1.5 では1画面分の欄を1回のダンプでまとめて確認し（キーボードが開いて画面がずれる下の方の欄では、その直後にも1回）、そのダンプを次のステップでも使います。フォーカスはダンプではなく `dumpsys input_method`（1回0.2秒程度）で確認します。`--no-verify` で読み直しを省けます。シミュレータ（ダンプ2.2秒、フォーカスまで0.5秒）では、テキスト欄4つとラジオボタンの画面で1操作あたり約2秒、フォーム全体（テキスト欄8つ、ラジオボタン、20件の都道府県リスト。パスワード欄2つは飛ばす）で1要素あたり約3.4秒、Grok 呼び出しは3回でした。シミュレーション上の数字で、実機の測定ではありません。Termux:API のクリップボード書き込みは1〜3秒かかることがあり、タップと並行して実行しますが、遅い場合は各欄の時間に上乗せされます。 |
| **スクリーンショットを小さく** | PNG（約1080×2400、数MB）を、**長辺1024px・品質70のJPEG**に縮小します（`--image-size`、`--jpeg-quality`。`--image-size 0` でPNGのまま）。座標は実際の画面ピクセルに戻します。Pillow・`ffmpeg`・ImageMagick のどれかが必要で（最初に見つかったものを使用）、`pkg install python-pillow` が最速です。どれもなければPNGをそのまま送ります。 |
| **速いモデル** | 既定は **`grok-4.3` + `reasoning.effort = "none"`**。画像入力に対応し、推論をオフにできる唯一の Grok 4.x モデルです（[xAIドキュメント](https://docs.x.ai/docs/guides/reasoning)）。`--model 名前` または `$XAI_DO_MODEL` で変更できます（`screen do` は `$XAI_MODEL` を使いません）。`--reasoning-effort none\|low\|medium\|high\|xhigh\|omit` で強度も変更可。モデル別の既定: `grok-4.5/4.6/4.7` は `low`、`grok-4.20-0309-non-reasoning` などは送信しません。APIが設定を拒否した場合は、設定なしで1回だけ再試行します。 |
| **待ち時間を短く** | バッチ後の待ちは `--delay 0.5`（以前は1.0）、バッチ内の操作間は `--action-delay 0.2`。下限を試すなら両方 `0`。 |
| **所要時間の表示** | ステップごとに内訳を表示し、最後に合計を出します: |

```
[1/12] UI tree: 7 field(s), 4 button(s)/checkbox(es)
[1/12] fill #3 "お名前" 5 char(s)
[1/12] fill #7 "パスワード" (password field)
[1/12]   fill "お名前": OK (value checked)
[1/12] skipping password field "パスワード": left for you (see --allow-passwords)
[1/12] hiding the keyboard to reach #9 field "電話番号"
[1/12] timing: capture 0.9s, prepare 0.2s, api 3.4s, exec 9.8s (5 actions), 5 UI check(s)
timing total 16.1s: capture 1.8s, prepare 0.4s, api 5.0s, exec 9.8s; 5 action(s) in 2 step(s)
password fields left for you: パスワード, パスワード確認
```

（出力例です。数字は説明用で、実測ではありません。）`capture` はスクリーンショットとUIツリーをまとめた時間です。

*v0.1.3 時点の見積もりです（実測ではありません）:* これまで、テキスト欄 N 個のフォームは、スクリーンショット + Grok の往復が約 2N 回（タップ、入力）で、1回あたり実機で4〜8秒程度、つまり約 N × 10秒 + 確認でした。バッチ実行・小さいJPEG・推論なしの `grok-4.3` なら、同じフォームは往復が約 N/3 回、1回あたり2〜4秒程度になるはずで、**おおよそ3〜6倍速い**見込みです。実際の数字は、スマホ上のタイミング表示で確認できます。遅いステップの主因は、大きなPNGと推論の重いモデルです。

### `screen` が `invalid_image` になるとき

`rish` の標準出力にPNGを流すと、PTYが LF を CRLF に変えたり、数MBの base64 を途中で切って `IEND` が欠けたりします。Termux から `/sdcard/Download` が使えるときは、そこにPNGを書いてファイルとして読みます（PTYを通さない）。使えないときは `/data/local/tmp/` に書き、**分割した base64** で取り込みます。base64 が欠けていれば `/sdcard` にフォールバックします。一時ファイルは必ず削除します。先に `termux-setup-storage` を一度実行してください（権限エラーのときもその案内が出ます）。

まだ `invalid_image` や incomplete PNG、権限エラーになる場合:

```sh
python -m termux_grok screen --save shot.png --prompt "この画面の操作できる部分を教えて"
# shot.png を確認してから
python -m termux_grok screen --image shot.png --yes --prompt "この画面の操作できる部分を教えて"
```

### 注意

テストはモックサーバーで行っており、実際のxAI API・メールボックス・`rish` を使った動作は自動テストの対象外です。自分のメールボックスにのみ使用してください。スクリーンショットには個人情報が写ることがあります。既定ではギャラリーの**古い**画像が選ばれることがあり、10分以上前なら強い警告を出します（`--yes` でなければ `y/N` 確認は残ります）。意図したファイルか確認するか、`--capture` / `--image` を使ってください。
