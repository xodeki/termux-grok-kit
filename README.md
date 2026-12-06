# termux-grok-kit

Small, dependency-free Python tools for **Termux on Android**, built around the **Grok API (api.x.ai)**.

- `otp` – wait for a one-time code that arrives in *your own* mailbox (IMAP), then print / copy / type it. Runs 100% locally.
- `triage` – classify and summarise your recent e-mails with **Grok** (Responses API). One-time codes and other long numbers are masked on-device before anything is sent.
- `screen` – describe an Android screen with **Grok vision**. By default it uses the newest saved screenshot; `--capture` takes a live shot through Shizuku/`rish`, or pass any PNG with `--image`.
- `ntp` – show how far your device clock is from NTP time.

Pure standard library (Python ≥ 3.9). No scraping, no purchase automation, no bypassing of any site's protections.

> English first, 日本語は [下](#日本語) にあります。

## Architecture

```mermaid
flowchart LR
    subgraph Android phone
      T[Termux<br/>termux_grok CLI]
      S[Shizuku + rish<br/>screencap / input keyevent]
      A[Termux:API<br/>clipboard, vibrate]
    end
    M[(Your mailbox<br/>IMAP, read-only)]
    G[[Grok API<br/>api.x.ai /v1/responses]]

    M -- BODY.PEEK --> T
    T -- otp: code stays local --> A
    T -- otp --type --> S
    T -- triage: masked text only --> G
    S -- screen: PNG --> T
    T -- screen: image + prompt --> G
    G -- JSON / text --> T
```

## How the Grok API is used

`termux_grok/grok.py` is a ~100 line stdlib client for `POST https://api.x.ai/v1/responses`
(`Authorization: Bearer $XAI_API_KEY`, model from `XAI_MODEL`, default `grok-4.7`).

| Command | What is sent to Grok | What comes back |
|---|---|---|
| `triage` | sender, subject and first 600 chars of up to N recent mails, URLs replaced by `<url>`, every run of 4+ digits replaced by `####` | JSON array `{id, category, urgent, summary}` rendered in the terminal |
| `screen` | a screenshot + your prompt (asks for confirmation first unless `--yes`) | plain-text description of the UI |

`triage --dry-run` prints the exact prompt that would be sent and makes no API call. The OTP command never contacts any API.

## Setup on Termux

```sh
pkg update && pkg install python git termux-api
git clone https://github.com/xodeki/termux-grok-kit && cd termux-grok-kit

cp .env.example .env && chmod 600 .env     # fill in XAI_API_KEY, GMAIL_ADDRESS, GMAIL_APP_PASSWORD
set -a && . ./.env && set +a
```

* **xAI API key:** <https://console.x.ai>
* **Gmail app password:** turn on 2-step verification, then <https://myaccount.google.com/apppasswords>. IMAP must be enabled. For Yahoo! JAPAN etc. set `IMAP_HOST`.
* **Optional – Shizuku / rish** (only for `--type` and `screen` capture): install [Shizuku](https://shizuku.rikka.app/), start it, export `rish` into Termux following its docs, so `rish` is on `PATH`.
* **Optional – Termux:API** app + `pkg install termux-api` for `--copy` / `--vibrate`.

### Usage

```sh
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

`typed in …` is shown only when typing actually succeeded. `printed` is the time from detecting the code to writing it to stdout (the code is always printed first). `--copy` runs `termux-clipboard-set` in a **background thread**; `total` does not wait for it, and `copied in …` is printed when the copy finishes. Termux:API clipboard writes often take **1–3 seconds** (sometimes more on a cold start) — that floor is the plugin, not this script.

Startup never reads or writes the clipboard (a write would trigger Android's copy toast; on Android 13+ a read can show a “pasted from” toast). `--copy` may pre-start Termux:API with a harmless `termux-battery-status` call only.

Detection defaults to **`--mode hybrid`**: one IMAP connection stays in **IDLE**, and a second, already-**selected INBOX** connection polls every 0.5 s; whichever sees a new UID first wins. The detect line shows `via poll` or `via idle`. Gmail IDLE pushes are sometimes delayed by ~15 s. A bare `STATUS UIDNEXT` on the second connection can also lag (~5 s) because Gmail may serve a cached STATUS. The default **`--poll-method noop`** matches the earlier Termux helper (`otp_idle.py`): on a persistent selected INBOX it issues `NOOP` (which flushes new `EXISTS`) and then `STATUS UIDNEXT` every 0.5 s. Other methods for comparison: `examine` (re-EXAMINE the mailbox for a fresh UIDNEXT) and `status` (STATUS only). `--mode idle` uses only IDLE. `--mode poll` uses only the 0.5 s poll loop. The default mailbox is `INBOX` (Gmail category tabs still deliver OTP mail there). `--mailbox "[Gmail]/All Mail"` is optional. Only new UIDs are fetched (`INTERNALDATE` + `BODY.PEEK` of headers + the first 16 KiB of text).

### Tests

```sh
python -m unittest discover -s tests -v
```

The tests cover code extraction, OTP flag defaults and the missing-`rish` typing fallback, OTP timing-report formatting, selecting the latest saved screenshot and formatting its age, screenshot PNG/base64 transfer (including CRLF-corrupted rish output), digit masking (asserting the code never appears in the outgoing prompt), request shape against a local mock server, and NTP parsing.
They do **not** call the live xAI API, a real mailbox or `rish`; those paths were not exercised by the test-suite, so please report issues.

### Troubleshooting `screen`

A binary PNG piped through `rish` stdout can be corrupted (LF→CRLF) or **truncated** (a multi-MB base64 dump often loses the `IEND` chunk). When Termux can use `/sdcard/Download`, this tool has `rish` write the PNG there and reads the file directly — no PTY, no size cap. If that folder is not readable, it writes to `/data/local/tmp/` (Termux usually cannot open that path) and pulls the file as **chunked** base64 (one modest chunk per `rish` call). A truncated or invalid base64 payload falls back to the `/sdcard` route. Temp files are always deleted. Run `termux-setup-storage` once so the preferred path works; a permission error will remind you.

If you still see `invalid_image`, `incomplete PNG`, or a permission error:

```sh
python -m termux_grok screen --save shot.png --prompt "What is on this screen?"
# inspect shot.png on the device, then retry with the saved file:
python -m termux_grok screen --image shot.png --yes --prompt "What is on this screen?"
```

## Security / privacy notes

* Secrets only come from environment variables or a `0600` accounts file; `.env` is git-ignored.
* Mail is opened read-only and never marked as read.
* Only use this with mailboxes you own. Do not use it to circumvent a service's authentication or purchase limits.
* A screenshot can contain private information – review before sending. By default `screen` may pick an **old** gallery screenshot (it still asks `y/N` unless `--yes`). It prints the file name and age first, and warns more strongly if the file is older than 10 minutes. Confirm you meant that file, or use `--capture` / `--image`.

## License

MIT

---

## 日本語

Termux（Android）で動く、**Grok API (api.x.ai)** を使った小さな開発者向けツール集です。標準ライブラリのみで動作します。

- `otp` – **自分の**メールボックスに届くワンタイムコードをIMAPで待ち受け、表示・コピー・入力します（処理はすべて端末内）。
- `triage` – 直近のメールを **Grok** で分類・要約します。ワンタイムコードなど4桁以上の数字は、送信前に端末上で `####` に置き換えます。
- `screen` – Androidの画面を **Grok のビジョン**で説明します。既定では保存済みの最新スクリーンショットを使い、`--capture` で Shizuku/`rish` によるライブ撮影、`--image` で任意のPNGを指定できます。
- `ntp` – 端末時計とNTP時刻のずれを表示します。

購入の自動化や、サイト側の保護の回避は行いません。

### セットアップ

```sh
pkg update && pkg install python git termux-api
git clone https://github.com/xodeki/termux-grok-kit && cd termux-grok-kit
cp .env.example .env && chmod 600 .env    # XAI_API_KEY / GMAIL_ADDRESS / GMAIL_APP_PASSWORD を記入
set -a && . ./.env && set +a
```

- xAI APIキー: <https://console.x.ai>
- Gmailアプリパスワード: 2段階認証を有効にして <https://myaccount.google.com/apppasswords> で発行（IMAP有効化が必要）。Yahoo!メール等は `IMAP_HOST` を設定。
- 任意: Shizuku と `rish`（`--type` とスクリーンショット取得に必要）、Termux:API（`--copy` / `--vibrate`）。

### 使い方

```sh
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

`typed in …` は入力に実際に成功したときだけ出ます。`printed` はコードを検知してから標準出力に出すまでの時間です（コードは必ず先に表示します）。`--copy` の `termux-clipboard-set` は**バックグラウンド**で走り、`total` はそれを待ちません。`copied in …` はコピーが終わったときに出ます。Termux:API のクリップボード書き込みはたいてい **1〜3秒** かかります（初回はさらに長いこともあります）。これはプラグイン側の時間です。

起動時にクリップボードの読み書きはしません（書き込みは Android のコピー通知、Android 13 以降の読み取りは「…から貼り付けられました」通知の原因になります）。`--copy` 時に Termux:API を起こす場合は、副作用のない `termux-battery-status` だけです。

検知の既定は **`--mode hybrid`** です。一方のIMAP接続は **IDLE** を維持し、もう一方は **INBOX を SELECT したまま** 0.5 秒ごとにポーリングします。先に新しいUIDを見た方が勝ち、内訳に `via poll` または `via idle` が出ます。Gmail の IDLE 通知は約15秒遅れることがあります。2本目の接続で `STATUS UIDNEXT` だけを叩くと、キャッシュされた値が返って約5秒遅れることもあります。既定の **`--poll-method noop`** は以前の Termux ヘルパー（`otp_idle.py`）と同じで、SELECT 済み INBOX に対して `NOOP`（新しい `EXISTS` を流す）のあと `STATUS UIDNEXT` を 0.5 秒ごとに送ります。比較用に `examine`（mailbox を再 EXAMINE して新しい UIDNEXT を取る）と `status`（STATUS のみ）もあります。`--mode idle` は IDLE のみ、`--mode poll` は 0.5 秒ポーリングのみです。監視フォルダの既定は `INBOX` です（Gmail のタブ分類でも OTP は INBOX に届きます）。必要なら `--mailbox "[Gmail]/All Mail"` も使えます。新しいUIDだけを取得します（`INTERNALDATE` + ヘッダー + 本文先頭16KiBの `BODY.PEEK`）。

### Grok API の使い方

`termux_grok/grok.py` が `POST https://api.x.ai/v1/responses` を呼びます（`XAI_API_KEY`、モデルは `XAI_MODEL`、既定 `grok-4.7`）。`triage` はマスク済みのテキストのみ、`screen` は確認のうえスクリーンショットを送信します。`otp` は一切APIに接続しません。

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
