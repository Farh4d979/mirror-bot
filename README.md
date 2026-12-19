# Telegram Mirror Bot

A Telegram bot that mirrors links and files. Send it a URL, or reply to a file with `/gf`, `/px` or `/tg`, and it downloads the content, optionally extracts Android partitions or packs the result into a 7z archive, and uploads it to Gofile, Pixeldrain, or back to the same chat.

It runs on a Windows PC, in Docker, on a small VPS, or as a Telegram-only Cloudflare Worker controller that hands the heavy work to GitHub Actions. Only one process should poll Telegram at a time.

```
link or replied file
        |
        v
  resolver: direct URL, share page, Google Drive, SourceForge, ...
        |
        v
  downloader: aria2c, yt-dlp, gallery-dl, megadl, gdown
        |
        v
  optional: -dump partitions, /compress-* 7z
        |
        v
  Gofile / Pixeldrain / Telegram
```

## What it does

- Direct HTTP and HTTPS links, magnet links and `.torrent` files.
- Web pages that hide a file behind a download button: plain links, `data-*` URLs, meta refresh, embedded video or audio, JSON-LD, and common JavaScript redirects.
- Google Drive files through gdown, SourceForge file pages, Dropbox share links, Pixeldrain links, Gofile share links, MediaFire-style pages, and GitHub releases.
- Video sites through yt-dlp and image galleries through gallery-dl.
- Public MEGA files and folders through megatools.
- Telegram attachments (documents, photos, video, audio, voice notes, animations, stickers) when you reply with `/gf`, `/px` or `/tg`. Unsolicited media is ignored. The Bot API caps downloads at 20 MB; with Kurigram and MTProto credentials the bot can download up to 2 GB.
- Telegram as an upload destination with `/tg`. MTProto handles up to 2 GB; without it, files up to 50 MB go through the Bot API `sendDocument`. Inline `/tg` is rejected because the target chat is unknown.
- Android partition dumps with `-dump`, and maximum-compression archives with `/compress-*`.
- Progress cards, cancel buttons, per-user job limits, size limits and timeouts.
- Inline mode for direct links: `@YourBot /gf <link>` in any chat.
- Access control: private chats are limited to `ALLOWED_USER_IDS`; groups are trusted while one of those users is a member (or sends the command), or while the bot itself is a group admin. Channels are ignored.

Gofile share links resolve through Gofile's API with a temporary guest token, and folders are supported. Guest uploads need no account; `GOFILE_TOKEN` uses yours instead. Pixeldrain uploads use `PIXELDRAIN_API_KEY`, and the same key authenticates Pixeldrain downloads so a Pro or Prepaid account uses its own transfer quota. The bot does not bypass either service's server-side limits.

## Ways to run it

| Setup | Who polls Telegram | Where jobs run |
|---|---|---|
| Windows PC, local mode | PC | PC |
| PC controller with Actions workers | PC | one-shot `job.yml` runs |
| Cloudflare Worker controller | Worker webhook | one-shot `job.yml` runs |
| Docker or VPS | container | container |
| GitHub Actions fallback | `bot.yml` run | `bot.yml` run |

These can be mixed, but Telegram allows only one poller per bot token. The PC runner cancels an active `bot.yml` fallback before it starts polling, and the Cloudflare webhook setup stops the PC task. `job.yml` workers are different: they do not poll, so they are left alone and keep running across PC restarts.

### PC controller with Actions workers

This is the setup in [deploy/windows-pc.md](deploy/windows-pc.md). The PC receives commands and starts one `job.yml` run per job. The runner downloads the file, extracts partitions if asked, uploads to Gofile, Pixeldrain or the chat, edits the progress message through the Bot API, and posts the final link. The PC only tracks the run id so `/status` and `/cancel` work. It stays around 60-100 MB of RAM.

The tradeoffs are a 1-3 minute wait for a runner to start, about 14 GB of runner disk, a 6-hour workflow cap, datacenter-IP blocks, public Actions logs in a public repository, and the risk that GitHub may restrict Actions usage.

Short version:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1
powershell -ExecutionPolicy Bypass -File scripts\configure-env.ps1
gh auth login
powershell -ExecutionPolicy Bypass -File scripts\configure-remote.ps1
scripts\run-local.cmd
```

`configure-remote.ps1` generates a Fernet key, writes it to `.env` with `REMOTE_JOBS=1`, and uploads the same value as the `REMOTE_JOB_KEY` repository secret. Job payloads are encrypted with that key before they reach GitHub, so source links and upload credentials are not stored in the dispatch request in plaintext.

The PC cancels any active `bot.yml` fallback before polling. On exit (Ctrl+C or `/handoff`) it starts one fallback run. If the PC loses power without a handoff, the bot stays offline until the PC returns; Telegram keeps updates for 24 hours.

If you have an always-on Linux box, the Docker image is a good alternative. [deploy/oracle-cloud.md](deploy/oracle-cloud.md) covers Oracle Cloud's Always Free VM, though Oracle now requires card verification and may stop idle instances.

## Cloudflare Worker controller

The Worker is a third mode: Telegram calls a Worker webhook, and the Worker dispatches the same one-shot `job.yml` runs. No PC, Docker, VPS or open port is needed. The free Cloudflare plan handles the command traffic; downloads, extraction and uploads still run on GitHub Actions.

### How it works

- Telegram sends `POST /telegram` with the `X-Telegram-Bot-Api-Secret-Token` header. Requests without the matching secret get a 403.
- A Durable Object stores active jobs, deduplicates Telegram update IDs, and caches the group trust check (allowed member present, or the bot is a group admin).
- The Worker parses the same commands as the PC bot, encrypts the same Fernet payload, and calls the GitHub `workflow_dispatch` API with `return_run_details: true`.
- The Actions worker edits the progress card and posts the final link. It still needs the `TELEGRAM_BOT_TOKEN` and `REMOTE_JOB_KEY` repository secrets.
- A one-minute cron checks active runs. It posts the cancellation card after a cancel, and a failure card only if the progress card still exists, so a normal worker failure is not reported twice.

### Setup

You need a Cloudflare account, Node.js 20 or newer (22 is fine), Wrangler, and a GitHub token that can dispatch and cancel Actions runs in the repository. The free Cloudflare plan is enough for a personal bot. If the 10 ms CPU limit per invocation becomes a problem, Workers Paid is $5/month; network time does not count.

1. Deploy the Worker and upload its secrets.

   ```powershell
   cd cloudflare
   npm ci
   npx wrangler login
   cd ..
   powershell -ExecutionPolicy Bypass -File scripts\configure-cloudflare.ps1
   ```

   The script reads `.env`, creates the gitignored `cloudflare\.dev.vars`, deploys the Worker, uploads the secrets with `wrangler secret bulk`, saves `CLOUDFLARE_WORKER_URL` in `.env`, and checks `/health`. The repository is already set to `Farh4d979/mirror-bot`; for a fork, change `ACTIONS_REPO` in `cloudflare\wrangler.toml` first.

   The GitHub token comes from `$env:GITHUB_TOKEN`, `GITHUB_TOKEN` in `.env`, or `gh auth token`. A fine-grained token needs Actions read and write on the repository. The script never prints a secret value.

2. Check the Worker before touching Telegram.

   ```powershell
   Invoke-RestMethod https://YOUR-WORKER.workers.dev/health | ConvertTo-Json
   ```

   Wait for `"ok": true` and `"ready": true`. `missing` lists secret names that were not uploaded, never their values. `/health` is public but only exposes readiness and the active job count.

3. Point Telegram at the Worker. This stops and disables the `MirrorBot` scheduled task, then calls `setWebhook` with `drop_pending_updates=true` so old commands are not replayed.

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\cloudflare-webhook.ps1 -Mode on
   ```

   `-Mode on` refuses to continue unless `/health` is ready. Send `/id`, then test a small link such as `/gf https://proof.ovh.net/files/1Mb.dat`, and press cancel on another job.

4. Check or change the webhook later.

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\cloudflare-webhook.ps1 -Mode status
   ```

5. Go back to the PC poller.

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\cloudflare-webhook.ps1 -Mode off -StartPcBot
   ```

   This deletes the webhook, re-enables the scheduled task and starts it. You can also delete the webhook in BotFather or with `deleteWebhook`, then run `Start-ScheduledTask -TaskName MirrorBot`.

### Worker secrets and settings

| Worker secret | Where it comes from |
|---|---|
| `TELEGRAM_BOT_TOKEN` | `.env`; must be the same bot as the Actions secret |
| `TELEGRAM_WEBHOOK_SECRET` | Generated by `configure-cloudflare.ps1`; also used by `setWebhook` |
| `GITHUB_TOKEN` | `gh auth token`, `$env:GITHUB_TOKEN`, or `GITHUB_TOKEN` in `.env` |
| `REMOTE_JOB_KEY` | `.env`; must match the GitHub Actions secret exactly |
| `ALLOWED_USER_IDS` | `.env`; owner IDs for DMs and trusted groups |
| `GOFILE_TOKEN` | Optional, from `.env` |
| `PIXELDRAIN_API_KEY` | Optional; required for `/px` and `/compress-px` |
| `TELEGRAM_API_ID` | Optional, from `.env`; enables 2 GB Telegram transfers |
| `TELEGRAM_API_HASH` | Optional, from `.env`; must be paired with `TELEGRAM_API_ID` |

Non-secret settings live in `cloudflare\wrangler.toml`: `ACTIONS_REPO`, `ACTIONS_REF`, `REMOTE_WORKFLOW`, `MAX_FILE_SIZE`, `JOB_TIMEOUT`, `MULTI_FILE_MODE` and `YTDLP_FORMAT`. They travel inside the encrypted payload, so the Actions worker uses the Worker's values rather than its own repository variables.

The Worker does not read `.env` at runtime. `.env` is input for the deploy script; `cloudflare\.dev.vars` is for `wrangler dev` and is gitignored.

### Cloudflare limitations

- Only one update consumer. The webhook and PC long polling cannot both run. `-Mode on` stops and disables `MirrorBot`, so a later logon does not start a second poller. Do not start `scripts\run-local.cmd` while the webhook is active.
- The webhook secret is required. Telegram sends it on every update; the Worker returns 403 without it. The Worker URL itself is public, like any webhook endpoint.
- Free plan limits: 100,000 requests per day and 10 ms CPU per invocation. That is normally plenty because the Worker only parses commands and makes API calls. Cron runs once a minute. Going over the CPU limit requires Workers Paid.
- Commands are acknowledged after processing. If GitHub or Telegram is slow, Telegram retries the update. The Durable Object deduplicates update IDs and job reservations, so a retry does not dispatch the job twice.
- Replied files still have Telegram's limits. The Bot API download limit applies to the Actions worker too; send a direct link for larger files. With MTProto credentials, the worker can download up to 2 GB.
- Runner limits do not change: 1-3 minute startup, about 14 GB disk, a 6-hour cap, public logs in a public repository, and datacenter-IP blocks. The GitHub Terms of Service risk is the same as in split mode.
- No local queue survives a Cloudflare outage. Active jobs live in the Durable Object; finished jobs are removed when the cron monitor sees them. The Actions worker still posts its own final card if the Worker is briefly unavailable.

### Worker development and tests

```powershell
cd cloudflare
npm test
npm run typecheck
npx wrangler dev
```

`npm test` includes cross-language fixtures: the Worker decrypts a token generated by Python's `cryptography.fernet.Fernet`, and the Python suite covers the Actions-side payload. The Worker uses WebCrypto, so no Node-only crypto package is needed at runtime. CI runs both suites from `.github/workflows/tests.yml`.

For local webhook testing, `wrangler dev` loads `cloudflare\.dev.vars`. Send updates with curl and the `X-Telegram-Bot-Api-Secret-Token` header. Do not point the real Telegram webhook at a dev tunnel while the production webhook is active.

## GitHub Actions setup

The job workflow has no schedule. It runs once per job dispatched by the PC or Worker. The fallback `bot.yml` workflow also has no schedule and no self-queue; it only runs when the PC hands over or when you start it from Actions > Telegram Mirror Bot > Run workflow. A run stops after its time limit instead of keeping Actions busy forever.

1. Create the repository and push this folder.

   ```bash
   git init
   git add .
   git commit -m "Initial mirror bot"
   git branch -M main
   git remote add origin https://github.com/YOUR_NAME/mirror-bot.git
   git push -u origin main
   ```

   Use a public repository if you can. Standard GitHub-hosted runners are free for public repositories; private ones get 2,000 minutes per month, which is not enough for long fallback runs.

2. Create the Telegram bot. Talk to [@BotFather](https://t.me/BotFather), send `/newbot`, and copy the token.

   For inline mode, send `/setinline`, pick the bot, and enter a placeholder such as `Mirror a link...`. Then send `/setinlinefeedback`, pick the bot, and choose 100%. With feedback enabled the job starts as soon as the inline result is picked. Without it, Telegram never tells the bot which message was posted, so the card shows a "Start mirroring" button instead. These settings only exist in BotFather; the Bot API cannot enable them.

3. Get your Telegram user ID. Message [@userinfobot](https://t.me/userinfobot), or leave `ALLOWED_USER_IDS` empty for the first run, start the bot, and send `/id`.

4. Add repository secrets under Settings > Secrets and variables > Actions > Secrets.

   | Secret | Required | Purpose |
   |---|---|---|
   | `TELEGRAM_BOT_TOKEN` | yes | BotFather token |
   | `ALLOWED_USER_IDS` | recommended | Comma-separated IDs allowed to DM the bot, such as `123456789,987654321`. Groups are enabled while one of these IDs is a member. Used by the fallback poller. |
   | `REMOTE_JOB_KEY` | yes for split mode | Fernet key shared with the PC. `configure-remote.ps1` generates it and uploads it. Never paste it into chat or a commit. |
   | `GOFILE_TOKEN` | optional | Uses your Gofile account for uploads and share-link downloads instead of guest tokens. The split worker gets it from the encrypted payload, so only the fallback poller needs this secret. |
   | `PIXELDRAIN_API_KEY` | optional | Required for `/px` and `/compress-px` uploads. Also authenticates Pixeldrain downloads; a Pro or Prepaid key uses the account's own transfer quota. The split worker gets it from the payload. |
   | `TELEGRAM_API_ID` | optional | Kurigram/MTProto API ID from [my.telegram.org](https://my.telegram.org). With `TELEGRAM_API_HASH`, replied Telegram files download and `/tg` uploads up to 2 GB. The split worker gets both from the payload; the fallback poller reads this secret. |
   | `TELEGRAM_API_HASH` | optional | MTProto API hash paired with `TELEGRAM_API_ID`. |

   Optional repository variables (Settings > Secrets and variables > Actions > Variables): `MAX_FILE_SIZE` (`0`, unlimited), `MAX_CONCURRENT_JOBS` (`1`), `JOB_TIMEOUT` (`7200`), `MULTI_FILE_MODE` (`largest`), `YTDLP_FORMAT` (`bv*+ba/b`), and `GOFILE_WT_SALT` (only if Gofile rotates its website-token salt). They apply to the fallback poller; the split worker gets the PC's current values in the payload.

5. Start a fallback run only when needed. Open Actions > Telegram Mirror Bot > Run workflow. Leave `run_seconds` blank for 4h45m, or set something small such as `60` for a test. The PC runner normally does this for you.

   Split-mode jobs appear as Mirror Job Worker runs. Do not cancel them unless you want to stop that job; the PC's `/cancel` does it for you.

### GitHub Actions limitations

- Runner startup takes 1-3 minutes. Each `job.yml` job waits for a fresh Ubuntu runner, so small files are slower than on the PC.
- One job is capped at 6 hours. A fallback run polls for 4h45m (`BOT_RUN_SECONDS=17100`) and exits. A split worker also has a 350-minute workflow timeout. Neither queues a successor.
- Only one poller at a time. Telegram allows one `getUpdates` consumer per bot token. The PC runner cancels active `bot.yml` runs and waits before polling; if both run, one gets `409 Conflict`. `job.yml` workers do not poll and are left alone.
- No automatic failover. If the PC crashes, sleeps or loses power without a handoff, nothing starts the fallback. Telegram keeps updates for 24 hours, so they arrive when the PC returns. Already-dispatched split workers keep running.
- Private repositories run out of minutes. 2,000 minutes per month is about 33 hours. Use a public repository for Actions work.
- Disk is limited. The standard runner has about 14 GB of SSD; the practical file ceiling is roughly 12 GB. Set `MAX_FILE_SIZE` for a hard cap.
- State commits. The fallback workflow pushes a tiny state commit (`chore: update bot state [skip ci]`) when the Telegram offset changes. If `main` is protected, allow GitHub Actions to push or change the workflow to use a cache instead. The PC passes its current offset into the fallback run so handled updates are not replayed.
- Actions logs are public in a public repository. The job payload is encrypted, but host errors and filenames can still appear in the worker log. Do not put secrets in filenames or URLs.
- Inline mode needs BotFather settings. `/setinline` enables it; `/setinlinefeedback` at 100% starts jobs automatically. Inline jobs are authorized by the user who runs the query, and the target chat is unknown to the bot. Inline cards cannot be deleted, so they are edited in place.
- No inbound webhook in this mode. The bot uses long polling, so commands are only handled while the PC or a fallback run is active.
- Datacenter IPs get blocked. YouTube and other video sites often ask for a sign-in from GitHub's IPs, and BitTorrent traffic may be throttled. A file that works at home can fail on the runner.
- End-of-run grace period. A fallback run stops accepting new jobs before its time limit and waits up to 20 minutes for active jobs.
- Terms of service. GitHub Actions is meant for the repository's own software work. Mirroring arbitrary files is a risk to your account. Keep the bot owner-only and use it occasionally, not as a public service.

## Local setup

You need Python 3.10 or newer (3.12 recommended), [aria2](https://aria2.github.io/) and ffmpeg. Without aria2, direct HTTP downloads still work through Python, but torrents and magnets do not. MEGA links need megatools (`megadl`, or the newer Windows `megatools.exe`). `-dump` needs [payload-dumper-go](https://github.com/ssut/payload-dumper-go/releases) and [7-Zip](https://www.7-zip.org/) for `.7z`/`.rar` ROMs; `/compress-gf`, `/compress-px` and `/compress-tg` also need 7-Zip. gallery-dl, gdown, yt-dlp and Kurigram come from `requirements.txt`. Kurigram/MTProto is optional: add `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` to `.env` to raise Telegram downloads and `/tg` uploads to 2 GB.

On Windows, the setup script installs aria2, ffmpeg, 7-Zip, megatools and payload-dumper-go, creates `.venv`, and installs the Python dependencies:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1
# fill in .env with the hidden prompt, or edit it in an editor
powershell -ExecutionPolicy Bypass -File scripts\configure-env.ps1
gh auth login
scripts\run-local.cmd
```

See [deploy/windows-pc.md](deploy/windows-pc.md) for handoff behavior, auto-start and troubleshooting.

Manual setup:

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# edit .env and set TELEGRAM_BOT_TOKEN
python -m bot
```

Install the system tools on Linux or macOS:

```bash
# Debian/Ubuntu
sudo apt update && sudo apt install -y aria2 ffmpeg megatools
# macOS
brew install aria2 ffmpeg megatools
```

`LOCAL_MODE=1` enables the PC handoff logic. The normal local runner sets it automatically, uses `.state/local-telegram.json` to keep the tracked Actions state clean, and requires `gh auth login`. Set `LOCAL_MODE=0`, or run `scripts\run-local.cmd nohandoff`, for a plain local bot without GitHub coordination.

`REMOTE_JOBS=1` enables split mode: the PC polls Telegram and dispatches every mirror job to `job.yml`. It needs `REMOTE_JOB_KEY` (the same Fernet key as the GitHub secret) and `gh auth login`. Run `scripts\configure-remote.ps1` once to generate the key, update `.env` and upload the secret. Split mode works together with `LOCAL_MODE=1`; the fallback still exists, but jobs run on Actions while the PC is online.

## Docker

The included `docker-compose.yml` is a convenient way to run an always-on Linux host. It keeps `/data` in a volume, restarts the container after a reboot, and builds natively on x86_64 and ARM64. Do not run it at the same time as the Windows PC runner or a GitHub Actions fallback; each is an independent Telegram poller.

```bash
cp .env.example .env
# edit .env and set TELEGRAM_BOT_TOKEN and ALLOWED_USER_IDS

docker compose up -d --build
docker compose logs -f
```

Stop it with `docker compose down` (`down -v` also deletes the downloads and state volume).

Without Compose:

```bash
docker build -t mirror-bot .
docker run -d --name mirror-bot \
  --env-file .env \
  -v mirror-data:/data \
  --restart unless-stopped \
  mirror-bot
```

The image includes aria2, ffmpeg, megatools, payload-dumper-go, 7-Zip and the Python dependencies. Downloads and state live in `/data`. Debian's `7zip` package reads `.7z` archives but not RAR; install the non-free `7zip-rar` plugin in the image if you need RAR there.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | none | BotFather token (required) |
| `ALLOWED_USER_IDS` | empty | Comma-separated Telegram user IDs allowed to use the bot in private chats. Groups are trusted while at least one of these IDs is a member or sends a command, or while the bot is a group admin. Empty means anyone can DM the bot and use any group. |
| `GOFILE_TOKEN` | empty | Optional Gofile account token. Empty means guest uploads. |
| `PIXELDRAIN_API_KEY` | empty | Pixeldrain API key. Required for `/px` and `/compress-px`; also authenticates Pixeldrain downloads. |
| `TELEGRAM_API_ID` | empty | Optional Kurigram/MTProto API ID. With `TELEGRAM_API_HASH`, replied files download and `/tg` uploads up to 2 GB instead of the Bot API's 20 MB/50 MB limits. |
| `TELEGRAM_API_HASH` | empty | Optional MTProto API hash paired with `TELEGRAM_API_ID`. |
| `MAX_FILE_SIZE` | `0` | Maximum downloaded file size; `0` means no bot-side limit. |
| `MAX_CONCURRENT_JOBS` | `2` | Parallel local or fallback jobs (`1` in the Actions workflow). Split-mode jobs each get their own runner. |
| `JOB_TIMEOUT` | `7200` | Per-job timeout in seconds. |
| `BOT_RUN_SECONDS` | `0` | Stop after N seconds; `0` runs until stopped. Actions fallback runs use `17100`. |
| `LOCAL_MODE` | `0` | `1` enables PC-primary mode: cancel active Actions runs on startup and coordinate handoff. |
| `AUTO_HANDOFF` | `LOCAL_MODE` | Start one Actions fallback when the PC runner exits. `0` disables it. |
| `ACTIONS_REPO` | detected | Optional `owner/name` for handoff and remote jobs; normally read from the current `gh` login. |
| `ACTIONS_REF` | current branch | Optional branch for the fallback and job workflows. |
| `REMOTE_JOBS` | `0` | `1` enables split mode: the PC only polls Telegram and dispatches each job to `job.yml`. Requires `REMOTE_JOB_KEY`. |
| `REMOTE_JOB_KEY` | empty | Fernet key shared with the `REMOTE_JOB_KEY` GitHub secret. Encrypts job payloads; keep it out of git and chat. |
| `REMOTE_WORKFLOW` | `job.yml` | Worker workflow name used for dispatch. |
| `REMOTE_STATE_FILE` | `.state/remote-jobs.json` | PC-side tracking file for dispatched Actions runs. |
| `MULTI_FILE_MODE` | `largest` | For torrents and multi-file downloads: upload the largest file, or `zip` everything. |
| `YTDLP_FORMAT` | `bv*+ba/b` | yt-dlp format selector. |
| `COOKIES_FILE` | empty | Optional Netscape cookies file for restricted video sites and galleries. |
| `DOWNLOAD_DIR` | `downloads` | Temporary download directory. |
| `STATE_FILE` | `.state/telegram.json` | Telegram offset state. The PC runner uses `.state/local-telegram.json`. |
| `ARIA2C_PATH` | `aria2c` | Path to the aria2c binary. |
| `PAYLOAD_DUMPER_PATH` | `payload-dumper-go` | Path to payload-dumper-go, used by `-dump`. |
| `SEVEN_ZIP_PATH` | `7z` | Path to 7-Zip, used by `-dump` for `.7z`/`.rar` archives and by `/compress-*`. |
| `ALLOW_PRIVATE_URLS` | `0` | Dangerous. Allows localhost and private IP links. Keep it off in production. |
| `LOG_LEVEL` | `INFO` | Python log level. |

## Commands

| Command | Description |
|---|---|
| `/start`, `/help` | Usage. |
| `/gf <link>` | Upload a link to Gofile, or reply to a file with `/gf`. |
| `/gf <link> -dump boot,vendor` | Extract only those Android partitions from `payload.bin` or `super.img` (ZIP, TAR, 7z or RAR), then upload each one. |
| `/compress-gf <link>` | Pack the download into a maximum-compression 7z, report its SHA-256, and upload it to Gofile. |
| `/compress-px <link>` | Same, but upload the 7z to Pixeldrain (requires `PIXELDRAIN_API_KEY`). |
| `/compress-tg <link>` | Same, but send the 7z to the chat. |
| `/mirror <link>` | Same as `/gf`. |
| `/px <link>` | Upload a link to Pixeldrain, or reply to a file with `/px` (requires `PIXELDRAIN_API_KEY`). |
| `/tg <link>` | Send a link's file to the current chat, or reply to a file with `/tg` (2 GB with MTProto, 50 MB Bot API fallback). |
| `/status` | Active jobs. |
| `/cancel` | Cancel your active jobs. |
| `/id` | Show your Telegram user and chat ID. |
| `/handoff` | PC runner only: stop the local bot and start the Actions fallback. |

You can also send a link or magnet link directly. To mirror a file, GIF or `.torrent` already in the chat, reply to it with `/gf`, `/mirror`, `/px`, `/tg`, `/compress-gf`, `/compress-px` or `/compress-tg`. Attachments without one of those commands are ignored. Cloud bots can download replied attachments up to 20 MB; `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` raise that to 2 GB.

In groups, use commands such as `/gf@YourBot <link>`. Plain links are ignored there so the bot does not answer every message. Private chats are owner-only. A group is enabled while at least one `ALLOWED_USER_IDS` member is in it or sends the command, or while the bot is an admin there.

### Inline mode

Type `@YourBot /gf <link>` in any chat, including a private chat with someone else, and pick the result. If inline feedback is enabled in BotFather, the job starts automatically. Otherwise the card has a "Start mirroring" button; tap it once. The bot posts the card in that chat and keeps editing it with progress and the final link, so everyone there sees the result without opening a separate chat with the bot. `/px <link>`, `/compress-gf <link>`, `/compress-px <link>` and `-dump boot,vendor` work the same way. `/tg` and `/compress-tg` are rejected inline because the destination chat is unknown; send them as normal messages.

Inline mode is authorized by the Telegram account that types the query, not the target chat, because Telegram does not reveal the target chat to the bot. When `ALLOWED_USER_IDS` is set, only those users can use it. Bots cannot delete inline cards, so the completion card is edited in place instead of the delete-then-send used in normal chats. Reply-to-file is not available inline; send a direct link instead.

Telegram caps inline queries at 256 characters. Long signed links leave little room for a partition list, so a `-dump` query that hits the cap is rejected instead of silently dropping partitions. Send it as a normal message in the private chat, or reply to the link, to use the full 4096-character message limit.

### Android partition dumps (`-dump`)

`/gf <link> -dump boot,vendor` behaves like a normal mirror job, but instead of uploading the downloaded archive it looks inside for Android partition images and uploads only the requested ones. The syntax also accepts spaces and `.img` suffixes: `-dump boot vendor`, `-dump boot.img,vendor.img`.

| Source inside the download | How it is handled |
|---|---|
| OTA `.zip` with `payload.bin` (full OTA, or a partial payload that needs no source images) | `payload-dumper-go` extracts only the selected partitions. |
| Raw `payload.bin` | Same as above. |
| Fastboot ROM `.zip`, `.tar`, `.tar.gz`, `.tgz`, `.7z` or `.rar` with `super.img` | The LP metadata is parsed and only the requested extents are copied. Sparse `super.img` works too. |
| ROM with `super.img` split into `super.img.0`, `super.img.1`, ... (ZIP/TAR or plain files) | Parts are merged on the fly (sparse or raw) without writing the full `super.img` to disk. |
| Raw or already extracted `boot.img`, `vendor.img`, ... | Used directly. |
| ZIP/TAR/7z/RAR with raw partition images | Only matching `.img` members are extracted; 7z/RAR members stream straight to disk. |

If a logical partition exists in both slots, `-dump vendor` picks `vendor_a` (slot A); ask for `vendor_a,vendor_b` to get both. Result filenames are the actual partition names, so `vendor` may produce `vendor_a.img`. Requested partitions that do not exist are listed in the final message; if none exist, the job fails with the available names. Incremental (delta) OTAs need the previous firmware and are not supported. Password-protected 7z/RAR archives, `.lz4` members and Samsung `.tar.md5` firmware are not supported; extract those first.

`-dump` works with `/gf`, `/px` and `/tg`, and with a file you reply to.

Extraction needs free disk space for the requested images, not the whole `super.img`, but the downloaded ROM is kept until the job finishes. payload-dumper-go and 7-Zip are installed by the GitHub Actions workflow, the Docker image (7-Zip only) and `scripts\setup-windows.ps1`. For a manual local run, install [7-Zip](https://www.7-zip.org/) so `7z`/`7zz` is on `PATH` (or set `SEVEN_ZIP_PATH`), download payload-dumper-go from [ssut/payload-dumper-go](https://github.com/ssut/payload-dumper-go/releases) and put it on `PATH` (or set `PAYLOAD_DUMPER_PATH`), and install `xz` if your payloads need it.

### Maximum compression (`/compress-gf`, `/compress-px`, `/compress-tg`)

`/compress-gf <link>`, `/compress-px <link>` and `/compress-tg <link>` download the file, pack it with 7-Zip at maximum compression (`-mx=9`, LZMA2, solid), print the archive's SHA-256, and upload the `.7z` to Gofile, Pixeldrain or the current chat. The final card lists the archive name, size, SHA-256 and download link. Reply to an attachment with one of them to compress a Telegram file.

Add `-dump` to compress the extracted partitions instead of the original download. The requested images are packed into one archive named after the source and partitions, for example `ota-boot-vendor.7z`; the images are not uploaded separately.

Compression needs [7-Zip](https://www.7-zip.org/) just like `-dump`. It runs in the shared job pipeline, so the PC fallback, GitHub Actions workers and Docker image behave the same. The archive is created in the job's temporary directory and removed with it. Password protection is not supported.

### Telegram transfers (`/tg`)

`/tg <link>`, or a reply to a file with `/tg`, sends the result back to the same chat instead of uploading it to a file host. Add `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` from [my.telegram.org](https://my.telegram.org) to use Kurigram/MTProto, which handles downloads and uploads up to 2 GB. No user session is created: the bot authenticates with its existing bot token. Without the pair, the bot falls back to the Bot API, so replied files are limited to 20 MB and uploads to 50 MB. `/tg` and `/compress-tg` are rejected inline because the destination chat is unknown.

The same pair raises the size limit for replied files used with `/gf`, `/px` and their `/compress-*` variants.

Linux GitHub Actions workers install `tgcrypto` automatically to speed up MTProto encryption. The Windows venv stays on Kurigram's pure-Python fallback because TgCrypto has no Python 3.12 wheel for Windows.

## Supported links

| Link | Result |
|---|---|
| Direct file URL (`.zip`, `.iso`, `.apk`, `.pdf`, `.mp3`, `.mp4`, ...) | Downloaded with aria2c. |
| Telegram file replied to with `/gf`, `/px` or `/tg` | Mirrored; 20 MB through the Bot API, up to 2 GB with MTProto. |
| Page with a Download button | Heuristic resolver follows the best candidate. |
| GitHub release | GitHub API picks the first asset. |
| Google Drive single file | gdown handles the confirmation page, quota errors and resume. |
| Dropbox share link | Rewritten with `dl=1`. |
| Pixeldrain file (`pixeldrain.com/u/...`) | Direct API URL, authenticated when `PIXELDRAIN_API_KEY` is set. |
| Gofile share link (`gofile.io/d/...`) | Gofile API with a guest token; folders supported. |
| SourceForge file (`sourceforge.net/projects/.../files/...`) | Mirror redirect (`?viasf=1`); `latest/download` follows the newest file. |
| MediaFire or similar page | Works when the download link is in the HTML. |
| YouTube, Vimeo, TikTok, X, Reddit, ... | yt-dlp. |
| Image galleries: Pixiv, Danbooru, Gelbooru, Imgur albums, DeviantArt, Flickr, ArtStation, Tumblr | gallery-dl. |
| Public MEGA file or folder | megatools (`megadl`). |
| Magnet link or `.torrent` file | aria2c. |
| Google Drive folder | Not supported; share a single file. |
| Password-protected Gofile folder | Not supported. |
| Login, CAPTCHA or DRM-protected page | Not supported. |

The resolver is best-effort. Sites that build download links in JavaScript after a login or CAPTCHA cannot be mirrored without site-specific code.

Pixeldrain's free plan allows uploads up to 10 GB per file and roughly 6 GB of downloads per IP per day. Free download limits are per IP, so a free API key does not raise them. A Pixeldrain Pro or Prepaid account has an account-bound transfer quota and also allows direct or hotlinked downloads; `PIXELDRAIN_API_KEY` lets the bot use that quota. The bot does not bypass Pixeldrain's limits or CAPTCHA.

## Troubleshooting

**"That page does not expose a direct file"**: the page needs a login, CAPTCHA or JavaScript the resolver cannot execute. Try the original file URL.

**A replied file is rejected as too large**: the Bot API only lets bots download attachments up to 20 MB. Send a direct link instead; the bot can mirror it up to the disk and Gofile limits, or `MAX_FILE_SIZE` if set. With MTProto credentials, replied files up to 2 GB work.

**Gofile says the token is rejected**: remove `GOFILE_TOKEN` to use guest uploads, or create a fresh token from your Gofile profile.

**Gofile refuses a large upload (`error-limits`)**: Gofile enforces limits per account on its server: guest 1 GB per file, verified free 5 GB, Pro 10 GB. The bot sends the file and reports Gofile's answer instead of pre-rejecting it. Changing IP, clearing browser data or using a VPN does not change account limits. Add `GOFILE_TOKEN` for your plan's limit, upgrade, or use `/px` (Pixeldrain free allows 10 GB per file).

**Gofile is rate-limiting downloads (HTTP 429)**: the bot serializes Gofile downloads, retries 429/5xx with backoff, and uses fewer aria2 connections for Gofile. If it still fails, set `MAX_CONCURRENT_JOBS=1`, add `GOFILE_TOKEN` (signed-in accounts get better limits), or wait a few minutes.

**Pixeldrain says `hotlink_detected`, `download_limit_exceeded` or `ip_download_limited_captcha_required`**: the free download quota is per IP and a free API key cannot raise it. A Pro or Prepaid account has an account-bound quota and allows hotlinked downloads; add its key as `PIXELDRAIN_API_KEY`. The bot does not bypass the limit or solve CAPTCHAs.

**Pixeldrain rejects the API key (`authentication_failed`)**: create a new key at `https://pixeldrain.com/user/api_keys` and update `PIXELDRAIN_API_KEY`. Keys are only sent to `pixeldrain.com` hosts.

**`/px` or `/compress-px` says `PIXELDRAIN_API_KEY` is not set**: `/gf` and `/mirror` still work with Gofile. Pixeldrain needs an account key for uploads, but the account is free and allows 10 GB per file. Create one at `https://pixeldrain.com/user/api_keys` and add it to `.env` (and to the repository secret if you use the fallback poller). The bot itself has no upload size cap.

**A Gofile share link fails**: share links use a temporary guest token, so no account is needed. Password-protected folders are not supported. If Gofile changes its website-token salt, set `GOFILE_WT_SALT` to the current value from `https://gofile.io/js/wt.obf.js`; the default is `12af056dacea0b`.

**Torrents do not start**: install aria2c (`aria2c --version`) and make sure the PC tools, workflow or Docker image include it. A magnet with no seeders stops after 5 minutes (`--bt-stop-timeout=300`).

**Video download fails**: update yt-dlp (`pip install -U yt-dlp`). Age- or region-locked sites may need `COOKIES_FILE`. GitHub Actions IPs are often blocked by YouTube; set `REMOTE_JOBS=0` temporarily to use the PC's home connection.

**Gallery download fails**: update gallery-dl (`pip install -U gallery-dl`). Login-only galleries may need `COOKIES_FILE`. Direct image URLs still go through aria2c and do not need gallery-dl.

**MEGA download fails**: install megatools (`apt install megatools`, or run `scripts\setup-windows.ps1` on Windows). Newer Windows builds provide `megatools.exe` instead of `megadl.exe`; the bot handles both. The link must be a public or exported file or folder link, and MEGA transfer quotas still apply.

**Torrents do not connect**: many datacenter networks block BitTorrent. Set `REMOTE_JOBS=0` to use the PC's connection, or try a direct link.

**The Actions run stops after 4h45m**: that is expected. On-demand runs do not queue a successor. Start another run only if you still need the fallback; otherwise let the PC take over.

**The bot is offline**: first check whether the PC runner is running (`scripts\run-local.cmd`). If the PC is off, nothing starts the fallback automatically. Start the workflow from the Actions tab, or turn the PC on. Telegram keeps updates for 24 hours.

**`409 Conflict`**: another process is polling the same bot token. Run `gh run list --workflow bot.yml` and cancel any active run before starting the PC bot, or stop the PC bot before starting an Actions run. The PC runner normally does this automatically.

**`certificate is not yet valid` or the Worker health check fails**: the Windows clock is behind real time. New `workers.dev` certificates are rejected until the clock catches up, even when the Worker is healthy. Open Settings > Time & language > Date & time > Sync now, or run `Start-Service w32time; w32tm /resync` in an elevated prompt, then retry.

**The handoff did not start**: check `gh auth status` and that `ACTIONS_REPO` points at the right repository. The PC logs the `gh` error. You can also start the workflow from the Actions tab.

**The state push fails**: the default branch is probably protected. Allow GitHub Actions to push, or replace the state step with `actions/cache` restore and save.

**Disk full**: set `MAX_FILE_SIZE` to something that fits the runner (about 12 GB practical) or the PC for local jobs. Each job deletes its temporary files when it finishes.

## Security and legal notes

- Set `ALLOWED_USER_IDS`. In private chats the bot only answers those IDs. In groups it answers while one of those IDs is a member or sends the command, or while the bot is a group admin; every member of an enabled group can then use it. Only add the bot to groups you trust, and think twice before making it an admin there. Group members use your runner, bandwidth and upload accounts.
- The bot blocks localhost and private-network URLs to reduce SSRF risk, but do not expose it to untrusted users.
- Never commit `.env` or tokens. GitHub Actions secrets are the right place.
- Only mirror content you have the right to copy. Respect the terms of service of the source site, Gofile and Pixeldrain. yt-dlp, gallery-dl and megatools only access content the link already exposes; the bot does not bypass logins, paywalls, DRM or CAPTCHAs.
- Gofile guest uploads create a new public folder per upload. Use `GOFILE_TOKEN` if you want uploads tied to your account.
- The Pixeldrain API key is used for `/px` and `/compress-px` uploads and authenticated Pixeldrain downloads. It is sent only to `pixeldrain.com` hosts. The bot does not bypass Pixeldrain's limits, hotlink protection or CAPTCHA; those need a paid Pixeldrain plan or the site's normal download flow.

## Tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -q
```

The Python suite covers URL and filename handling, the HTML download-button resolver, Gofile and Pixeldrain resolution and uploads with mocked HTTP responses, command parsing, downloader header and file-collection logic, encrypted remote payloads, run tracking and cancellation, Actions worker payload validation and Telegram card delivery, and the MTProto/Telegram upload fallbacks.

The Cloudflare Worker has its own suite:

```bash
cd cloudflare
npm ci
npm test
npm run typecheck
```

It covers Fernet compatibility with Python, command parsing, group and owner authorization, encrypted dispatch payloads, the job store, cancellation, and the cron monitor's final cards.

## Project layout

```
bot.py                     Telegram handlers and polling lifecycle
mirror/
  config.py                Environment settings
  handoff.py               PC <-> GitHub Actions dispatch, cancel and takeover
  remote.py                Encrypted job payloads and PC-side run tracking
  worker.py                One-shot Actions entry point for a single job
  render.py                Shared Telegram progress and result cards
  telegram_api.py          Small synchronous Bot API client for the worker
  telegram_mtproto.py      Optional Kurigram/MTProto transfers
  resolver.py              Page -> direct link
  downloader.py            Download engines: aria2c, yt-dlp, gallery-dl, MEGA, gdown
  jobs.py                  Queue, progress state, download -> upload pipeline
  state.py                 Telegram update offset persistence
  uploaders/
    gofile.py              Gofile upload fleet API
    pixeldrain.py          Pixeldrain raw PUT uploader
    telegram.py            Telegram destination (MTProto with Bot API fallback)
.github/workflows/
  job.yml                  One-shot worker dispatched by the controller
  bot.yml                  On-demand GitHub Actions fallback poller
  tests.yml                Python and Cloudflare tests
cloudflare/
  wrangler.toml            Worker routes, Durable Object, cron and settings
  src/
    index.ts               Webhook and cron entry points
    handlers.ts            Commands, authorization, dispatch and cancel
    fernet.ts              Fernet-compatible WebCrypto payload encryption
    github.ts              Workflow dispatch, cancel and run status
    store.ts               Durable Object job store and client
    refresh.ts             Cron monitor for cancelled/failed runs
    render.ts              Telegram cards
    utils.ts               URL, filename and dump helpers
  test/                    Vitest suite
deploy/
  windows-pc.md            Recommended Windows PC + workers guide
  oracle-cloud.md          Optional Oracle Cloud Always Free guide
scripts/
  setup-windows.ps1        Installs Windows tools and Python dependencies
  configure-env.ps1        Writes the bot token and owner IDs to .env
  configure-remote.ps1     Generates REMOTE_JOB_KEY and uploads the secret
  configure-cloudflare.ps1 Deploys the Worker and uploads its secrets
  cloudflare-webhook.ps1   Switches Telegram between the Worker and the PC
  run-local.cmd            Starts the PC runner and enables handoff
  install-startup-task.ps1  Starts the PC runner at logon
docker-compose.yml         Alternative Docker deployment
Dockerfile                 aria2 + ffmpeg + bot (x86_64 and ARM64)
```

## License

Copyright (C) 2026 Farh4d979.

This project is licensed under the **GNU Affero General Public License v3.0**. See [LICENSE](LICENSE) for the full text.

You may fork, modify and self-host it. If you distribute a modified version, the AGPL requires you to keep this license, preserve the copyright notices, and make the corresponding source available. If you run a modified version as a network service that other people use, those users must be able to get its source code. You can fork it, but you cannot take it, strip the license, and republish it as a closed or hidden project.

Two practical notes:

- GitHub does not allow a fork of a public repository to be made private, so public forks stay public.
- No open-source license can forbid private, personal use of an unmodified copy. The AGPL's source-sharing obligations apply when you distribute the software or let others use it over a network.
