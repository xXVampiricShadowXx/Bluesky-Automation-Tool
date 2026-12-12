# Bluesky Automation Tool

Run a local dashboard for one Bluesky account. Write your own posts, share new RSS or Atom items, or repost from a public Bluesky custom feed. Each works independently. New installs have no preset account or feed and start with automatic posting off.

**[Download for Windows x64](https://github.com/xXVampiricShadowXx/bsky-news-feed-bot/releases/latest/download/Bluesky-Automation-Tool-Windows-x64.zip)** · [Source ZIP](https://github.com/xXVampiricShadowXx/bsky-news-feed-bot/releases/latest/download/Bluesky-Automation-Tool-source.zip) · [Release notes and checksums](https://github.com/xXVampiricShadowXx/bsky-news-feed-bot/releases/latest)

| I want to… | Start here |
| --- | --- |
| Announce an event next Friday | **Compose** → write a post → choose a time → **Schedule** |
| Share new podcast episodes | **RSS & Atom** → paste the podcast feed → select **Podcast** |
| Announce software releases | Choose **Product update** and exclude `beta, preview` |
| Curate art or community posts | **Reposts** → paste a public feed link → **Preview matches** |
| Run a world news account | **Settings** → choose **News**, geopolitics and similar-title filtering. The world news starter list and AP World News example are still available. |

**Already running the news bot?** See [Upgrading](#upgrading) before starting a second copy.

## Start the app

### Windows x64 portable ZIP

1. Extract **Bluesky-Automation-Tool-Windows-x64.zip** into a folder you can write to. Python and dependencies are included.
2. Double-click **Start.cmd**. It opens the dashboard in your default browser. If the usual port is busy, use the free local address shown in the window.
3. Keep that window open. Closing the browser tab is fine. To stop the app, close the launcher window.

### From source on Windows, macOS or Linux

Use Python 3.11 or newer. Run the command for your system from the project folder.

| System | Command |
| --- | --- |
| Windows PowerShell | `.\start.ps1` |
| macOS or Linux | `bash start.sh` |

The launcher creates a virtual environment, installs dependencies and creates `.env` if needed. Open the address it prints, normally [http://127.0.0.1:5000](http://127.0.0.1:5000). These launchers write daily logs and restart after unexpected exits. You can also run `python app.py` from an environment with `requirements.txt` installed.

On Windows, after the first source launch, `.\install_autostart.ps1` registers a background task for sign-in. Use `.\install_autostart.ps1 -Uninstall` to remove it.

### Connect when ready

You can save drafts, check feeds and preview matching reposts without signing in. Public feed checks need internet access.

1. Create a [Bluesky app password](https://bsky.app/settings/app-passwords). Keep your main password private.
2. On **Overview**, enter your full handle and app password. Choose **Connect account**. The local setup form verifies the account before saving it to `.env`. Connecting sends no posts.
3. Choose a workflow below. Use **Settings** to check the connection, rename this dashboard or set a language tag such as `en` or `pt-BR`. A blank tag suits multilingual accounts. The dashboard name leaves your public profile unchanged.

For a managed account, Docker or a network dashboard, set `BLUESKY_HANDLE` and `BLUESKY_APP_PASSWORD` in `.env` or the process environment and restart. Use the same method to replace an existing app password. Each account should have its own directory, credentials, data folder and port.

## Write or schedule a post

In **Compose**, write up to 300 characters and 3,000 UTF-8 bytes. Web links and hashtags are clickable. Preview the text, then choose **Save draft**, **Post now** or **Schedule**.

- Drafts stay on this device. **Move to drafts** cancels a queued post so you can edit it. Sending posts can no longer be cancelled.
- The date picker uses the displayed browser time zone. With JavaScript disabled, enter UTC. The app stores the time in UTC.
- The queue checks about every five seconds. **Post now** joins that queue. If the computer is asleep or the app is closed, overdue posts send on restart. Pausing feeds leaves scheduled posts alone.
- Each scheduled post is tied to the verified account that queued it. Changing logins cannot redirect it to a different account.

## Share RSS and Atom updates

1. In **RSS & Atom**, paste a public feed or website URL. Choose **Check and add feed**. If a page advertises multiple RSS or Atom feeds, choose the one you want. Use the detected name, enter a name, or choose a shared source profile. A logo is optional.
2. Review the latest sample and customize its text, link card and filters. **Save settings** applies your choices to new items.
3. **Enable feed** starts monitoring. **Start auto-posting** enables publishing for all monitored feeds. When publishing is already on, enabling a new feed is the last step.
4. Use **Source profiles** to rename a source or add, change or remove a PNG, JPG or WebP logo. The profile is shared by every feed using it.

Each item needs a title and a link. For podcast episodes without a page or permalink, the app can link to an audio or video enclosure. Use a public feed whose links you want to share.

The app checks feeds about every 90 seconds. Enabling a feed or restarting skips the entries present on its first successful check. Items discovered while publishing is paused are skipped. A normalized link is remembered across feeds and after removal, including common tracking-tag variants.

### Post formats

Start from **Simple**, **Podcast**, **Product update**, **Blog** or **News**, then edit the template. For example, a weekly series could use

```text
🎧 Studio sessions · {title}

{summary}

{source} · {link} #Podcast
```

Use `{title}`, `{source}` and `{link}` exactly once each. The source includes recognized wire credit from the byline. The displayed domain links to the original URL. Optional `{summary}` uses the remaining space. If the title, credit and other required text cannot fit, the app reports a failure and leaves the item unpublished.

Choose a page preview with a source-logo fallback, a logo card, or a clickable link alone. The editor shows a sample. Live cards depend on page metadata and available images.

### Filters

- **All topics** accepts sports, entertainment, personal blogs and other subjects. **Geopolitics only** checks the title of an RSS item or linked article. For a repost without a linked title it checks the first meaningful line. This English-language filter can miss vague headlines.
- **Include any** and **Exclude any** take comma-separated words or phrases. They match parts of an item title, or the repost text and linked title, ignoring case. Exclusions win. Leave both blank to skip keyword filtering.
- **Skip similar titles** compares titles across RSS and Atom feeds over the last 18 hours. Leave it off for series with recurring titles. Exact link deduplication stays on.
- Change defaults in **Settings**, or override them per feed. For example, use **All topics** and allow similar titles on one podcast while retaining the news filters everywhere else. Changing the default format only affects feeds added later.

## Repost a public Bluesky feed

Paste the feed's share link or `at://` generator URI in **Reposts**. Choose filters and **Preview matches** to check up to five public posts. This reads the feed without making a repost or changing your saved rules. Then **Save custom feed** and **Start custom-feed reposting**. Pause before changing rules.

- Each start or restart marks current entries as already seen. New matches are checked every 15 minutes and delivered oldest first within the selection.
- New installs check the latest page of up to 100 items and select up to five matches per check. Excess matches are skipped. Set a limit of 1–100, or 0 for uncapped pagination on small curated feeds.
- An empty account restriction locks reposting to the signed-in account on activation. To restrict it explicitly, enter the **reposting account's** DID. The creator of the selected feed can be someone else.
- A post URI is claimed before delivery. Failed or deleted posts are logged once and skipped thereafter. **Recent checks** shows results.
- Optional `BLUESKY_REPOST_FEED_URI` and `BLUESKY_REPOST_ACCOUNT_DID` environment settings take precedence over the corresponding fields.

## Upgrading

Stop the old process and back up `.env` and the complete `instance/` folder, or your configured data directory. Update the application files and run the source launcher in the same folder. To move to the portable edition, copy those two private items into the extracted app folder before the first launch. Keep one running copy per account.

On the first start with an existing database, the app keeps your feeds, logos, posting switches, history and saved topic setting. Existing news feeds keep the full headline, source and wire credit format, link previews and similar-title matching. The previous AP World News feed, account restriction, English tag and uncapped repost behavior remain available. Existing environment overrides continue to apply. Enabled automations resume when you launch the upgraded app.

For a fresh setup, extract a clean copy. **Share the original ZIP only.** Your configured folder contains credentials and private data.

## Data and troubleshooting

- Keep `.env` private. SQLite stores feeds, drafts, queued posts, rules and history under `instance/`. Logos are under `instance/logos/`. The app makes a database snapshot at startup and about daily, retaining the seven newest. Back up the entire folder separately to include logos.
- `BOT_DATA_DIR` changes the data directory. `BOT_NAME` sets the fallback dashboard name. `APP_PORT` defaults to `5000`. See [the configuration example](.env.example).
- Check **Overview → Activity** for delivery problems. Temporary failures on original posts and feed items retry with increasing delays up to eight total attempts. A stable record key helps recover a lost response without reposting.
- If a connection fails, check your full handle, app password and internet connection. If a feed stays quiet, check both its monitoring switch and feed posting, then inspect the sample and keyword filters.
- [Health](http://127.0.0.1:5000/health) reports the feed poller, publisher, scheduler and reposter. This endpoint is public and returns HTTP 503 if a loop dies or stalls.

## Docker and remote access

Copy `.env.example` to `.env`, fill in your account details and run `docker compose up -d --build` from the source folder. The included Compose file maps the dashboard to this computer only on port 5000 and stores data in the `bot-data` volume. Use `docker compose down` to stop the service and keep the volume.

The normal host is `127.0.0.1`. For remote use, set `APP_HOST` and `DASHBOARD_PASSWORD`, then use HTTPS or a trusted tunnel. Any username works with the dashboard password. The Compose file uses `ALLOW_OPEN_DASHBOARD=1` for its loopback-only port mapping. Remove that override and set a password before making the port accessible from other machines. See [Security](SECURITY.md) and [Contributing](CONTRIBUTING.md) for more detail.
