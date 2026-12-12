# Setup and troubleshooting

[Quick start](../README.md#start-the-app) · [Workflow examples](workflows.md) · [Upgrades](#upgrade-or-move-an-installation) · [Troubleshooting](#troubleshooting)

Choose one way to run the dashboard for each account. The app needs to be running to check feeds and send scheduled posts. Your browser can be closed.

| Installation | What you need | Start | Stop |
| --- | --- | --- | --- |
| [Windows x64 portable](../README.md#windows-x64-portable-zip) | Extracted Windows ZIP | Double-click `Start.cmd` | Close the launcher window |
| [Windows source](../README.md#from-source-on-windows-macos-or-linux) | Python 3.11+ and PowerShell | `.\start.ps1` | Press Ctrl+C |
| [macOS or Linux source](../README.md#from-source-on-windows-macos-or-linux) | Python 3.11+ with venv and pip | `bash start.sh` | Press Ctrl+C |
| [Docker](#docker) | Source folder and Docker Compose | `docker compose up -d --build` | `docker compose stop` |

## Check a download

Get the ZIP and `SHA256SUMS.txt` from the [same release](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/releases/latest). Compare the hash for the exact filename before extracting. The checksum file covers the project’s two named ZIPs. GitHub also generates separate source archives.

- Windows PowerShell — `Get-FileHash -Algorithm SHA256 .\Bluesky-Automation-Tool-Windows-x64.zip`
- macOS — `shasum -a 256 Bluesky-Automation-Tool-source.zip`
- Linux — `sha256sum Bluesky-Automation-Tool-source.zip`

## Run from an existing Python environment

In the source folder containing `app.py`, activate your Python 3.11+ virtual environment. Run `python -m pip install -r requirements.txt`, then `python app.py`. Use `python app.py --open` to launch the local dashboard in your browser. Running Python directly skips the source launchers’ restart and log handling.

## Start at Windows sign-in

For a **source install**, run `.\start.ps1` once, confirm the dashboard opens, then stop that copy. In the same folder, run `.\install_autostart.ps1`. The task runs in the background at sign-in. The installer prints the command for starting it immediately. Use `.\install_autostart.ps1 -Uninstall` to remove the task.

An existing task under the previous name is reused when it points at this folder. If you move the app, retire the old task from the original folder and stop the old process first. Give separate installations different `-TaskName` values and ports.

## Connect or change an account

On a new local installation, **Overview → Connect account** verifies the full handle and a [Bluesky app password](https://bsky.app/settings/app-passwords) before writing them to the local `.env` file. You can save drafts and preview public feeds without credentials.

For Docker, network access, a managed login or a replacement password, use the following steps.

1. Stop the app. If needed, copy `.env.example` to `.env` next to `app.py`. Keep an existing `.env` when upgrading.
2. Set `BLUESKY_HANDLE` to your full handle, such as `yourname.bsky.social`. Set `BLUESKY_APP_PASSWORD` to an app password. Keep your main password private.
3. Start the app again. For Docker, run `docker compose up -d` to apply the updated configuration.
4. Open **Settings → Check connection** and verify the intended handle. Review **Compose → Queue and drafts**, **RSS & Atom** and **Reposts**.

**Use a separate installation for a different account.** Give each account its own app folder, credentials, data directory and port. For Docker, use a distinct Compose project and host port per account. Scheduled posts stay tied to the account that queued them. Reusing an installation also reuses its feeds, switches and delivery history.

## Configuration

Most options live in the dashboard. **Settings** controls the local dashboard name, default filters, format for new feeds and optional post language such as `en` or `pt-BR`. The language tag applies to new original and feed posts. It does not translate text.

The app reads [`.env` settings](../.env.example) on startup. Values already supplied by the process environment take precedence. In the bundled Compose file, explicit service settings also override the corresponding entries in `.env`.

| Variable | Default for a new local install | Purpose |
| --- | --- | --- |
| `BLUESKY_HANDLE` and `BLUESKY_APP_PASSWORD` | Empty | Account used to publish and repost |
| `BOT_NAME` | Bluesky Automation Tool | Fallback when **Dashboard name** is blank. Your public profile stays the same. |
| `BOT_DATA_DIR` | `instance/` next to `app.py` | Folder for the database, snapshots and logos. Leave this variable unset to use the default. |
| `APP_HOST` | `127.0.0.1` | Address the server listens on |
| `APP_PORT` | `5000` | Port from 1 to 65535 |
| `DASHBOARD_PASSWORD` | Empty | Password for dashboard access, separate from the Bluesky app password. Any username works. |
| `DASHBOARD_SECRET` | Generated each run | Optional private key for signing sessions across restarts |
| `BLUESKY_REPOST_FEED_URI` | Empty | Optional public feed link or generator URI that overrides the dashboard choice |
| `BLUESKY_REPOST_ACCOUNT_DID` | Empty | Optional restriction to the account doing the reposting |
| `ALLOW_OPEN_DASHBOARD` | Unset | Explicit exception to the network password check, used by the bundled loopback-only Compose mapping |

## Docker

From the **source** folder, copy `.env.example` to `.env` if you do not already have one. Supply credentials there when ready. The container listens on a network interface internally, so the local first-run credential form is unavailable.

```sh
docker compose up -d --build
docker compose ps
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). The `bot` service stores data in the `bot-data` volume mounted at `/data`. Leave `BOT_DATA_DIR` unset in `.env` to keep this mapping. To use port 5050 on the host, change the published mapping to `127.0.0.1:5050:5000` and keep the container port at 5000.

Use `docker compose logs --tail 100 bot` to inspect recent output. To remove the container and keep the named volume, run `docker compose down`. Avoid the [volume removal option](https://docs.docker.com/reference/cli/docker/compose/down/) when you want to keep drafts, rules and history.

### Remote access

Prefer a local listener and a trusted tunnel. Before allowing access from other machines, set `DASHBOARD_PASSWORD` and protect the connection with HTTPS or a secure tunnel. For a direct network listener, configure `APP_HOST` in the source installation. In Compose, remove the `ALLOW_OPEN_DASHBOARD` exception before changing the loopback-only port mapping. Keep the dashboard restricted to trusted operators. See [Security](../SECURITY.md).

## Upgrade or move an installation

1. Review the queue. Move time-sensitive posts back to drafts if you want to prevent them from going out after the upgrade. Stop the old copy, including any sign-in task or container.
2. Keep a private backup of `.env` and the **entire data directory**. The default is `instance/`. If you set `BOT_DATA_DIR`, back up that location instead. For Docker, back up the [named volume](https://docs.docker.com/engine/storage/volumes/#back-up-restore-or-migrate-data-volumes) and the separate `.env` file.
3. Replace the application files using the appropriate method below. Start only one copy. Enabled automations resume and overdue posts can send immediately.
4. Verify the handle, feeds, switches, filters, repost limit, logos and queue in the dashboard. Check **Overview → Activity** for problems. If the dashboard looks empty, stop it and check the folder or volume before adding feeds again.

| Method | Keep your existing data |
| --- | --- |
| Installed from source | Update the application files in the same directory and run the source launcher again. Keep your private `.env` and data directory. |
| Moving to a new portable ZIP | Extract to a fresh folder. Copy `.env` and `instance/` into the folder containing `Start.cmd` **before** launching. If using a custom data path, verify it points to the intended folder. |
| Docker Compose | Retain your original [Compose project name](https://docs.docker.com/compose/how-tos/project-name/) and volume. Run `docker compose up -d --build` in the same folder. If the folder name changed, use `docker compose -p PREVIOUS_PROJECT up -d --build` with your actual previous project name. Keep using that project name for subsequent commands. |

**Coming from the news bot?** The GitHub repository name changed. Your local folder can keep its original name. For a Git checkout that tracks the official project directly, you can update the remote with `git remote set-url origin https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool.git`. An existing database preserves your posting choices. Review the [news workflow](workflows.md#keep-a-news-workflow) to combine it with other feeds.

### Backups and recovery

The data folder contains `bot.sqlite3`, `logos/` and `backups/`. The app takes a database snapshot on the first polling cycle and about every 24 hours, keeping the seven newest. Snapshots exclude credentials and logos. Keep a separate private backup of the complete installation data.

For a full restore, stop the app and set the current data aside. Restore the matching `.env` and data directory or Docker volume together. If using a database snapshot, use a fresh data folder, copy the selected snapshot as `bot.sqlite3` and restore `logos/` separately. Keep old SQLite journal files out of the fresh folder. Restoring an older snapshot can restore old schedules, switches and delivery history. Review the backup date and keep the app offline during initial recovery if you need to prevent publishing.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Dashboard will not open | Use the printed address. The portable launcher can choose a free port when the usual one is busy. For a source install, check `APP_PORT` and whether another copy is already running. |
| The connection form is missing | Use a loopback address on the same computer for a new local install. Existing credentials, external account settings, enabled automations and network listeners can hide the form. [Set credentials directly](#connect-or-change-an-account) in those cases. |
| Connection check fails | Verify the full handle, app password and internet access. Check whether a process environment variable overrides `.env`. |
| A form expired | Reload the dashboard and retry. Sessions normally change when the server restarts. |
| A scheduled post is late | Check **Queue and drafts**, the time zone, the connected account and whether the app was running. Check **Recent original posts** for failures. |
| A feed is quiet | Check the feed’s **Monitoring** status, **Feed posting**, the latest sample, the title filters and the last check. [Existing and paused items are skipped](workflows.md#how-matching-works). |
| A repost is missing | Check **Recent checks**, the account restriction, filters, limit and whether the post was already present at startup. |
| A delivery failed | See **Overview → Activity**. Temporary original and RSS or Atom failures retry with increasing delays, up to eight total attempts. A stable record key helps recover a lost response. Reposts get one attempt. |

For the background services, open [`/health`](http://127.0.0.1:5000/health) at your dashboard address. It reports the feed poller, publisher, scheduler and reposter. HTTP 503 indicates a stopped or stalled loop. A healthy response only confirms these loops are running. Use **Check connection** to test the Bluesky login.

Source launchers write daily logs under `logs/`. For the portable edition, check the launcher window. Remove private details before [reporting a bug](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/issues/new?template=bug_report.yml). Send security issues through [private reporting](../SECURITY.md#reporting-a-vulnerability).
