# Bluesky Automation Tool

Plan your posts, share new episodes or releases, and repost work from your community. Use one feature or combine all three in a dashboard that runs on your computer or server.

**[Download for Windows x64](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/releases/latest/download/Bluesky-Automation-Tool-Windows-x64.zip)** · [Download source](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/releases/latest/download/Bluesky-Automation-Tool-source.zip) · [Release notes and checksums](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/releases/latest)

**Try it before signing in.** Save a draft, preview an RSS or Atom item, or see which posts match your rules. A fresh install has no account, no selected feeds and no automatic publishing. Each copy manages one Bluesky account.

| What would you like to do? | Where to start |
| --- | --- |
| Remind people about a workshop next Friday | [Schedule a post](docs/workflows.md#schedule-an-event-reminder) in **Compose** |
| Announce new podcast episodes | [Connect a podcast](docs/workflows.md#announce-podcast-episodes) in **RSS & Atom** |
| Share blog posts or software updates | [Customize a template and skip previews](docs/workflows.md#share-blog-posts-and-software-releases) |
| Highlight work by artists in your community | [Preview a public custom feed](docs/workflows.md#curate-a-community-feed) in **Reposts** |
| Run a news account or mix news with other topics | [Use the news format, credits and filters](docs/workflows.md#keep-a-news-workflow) |

**Already running the news bot?** Read [Upgrading](#upgrading) before you launch a second copy.

## Start the app

### Windows x64 portable ZIP

1. Extract the entire **Bluesky-Automation-Tool-Windows-x64.zip** to a writable folder. Python and dependencies are included.
2. Double-click **Start.cmd**. It opens your browser. If the usual port is busy, use the address printed in the launcher window.
3. Keep the launcher window open while you want the app to run. You can close the browser tab. Close the launcher to stop the app.

### From source on Windows, macOS or Linux

Extract the [source ZIP](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/releases/latest/download/Bluesky-Automation-Tool-source.zip) or clone this repository. Install Python 3.11 or newer, then open a terminal in the folder containing `app.py`.

| System | Command |
| --- | --- |
| Windows PowerShell | `.\start.ps1` |
| macOS or Linux | `bash start.sh` |

The launcher creates a virtual environment, installs dependencies and creates `.env` if needed. Open the printed address, normally [http://127.0.0.1:5000](http://127.0.0.1:5000). The source launchers write logs and restart after unexpected exits. See the [setup guide](docs/setup.md) for manual setup, Windows sign-in, Docker and configuration.

### Connect when ready

1. Create a [Bluesky app password](https://bsky.app/settings/app-passwords). Keep your main password private.
2. On **Overview**, enter your full handle and app password. Choose **Connect account**. The first-run form verifies your account and saves the credentials locally in `.env`. Connecting sends no posts.
3. In **Settings**, check your connection, name this dashboard or choose a language tag for new posts. Leave the tag blank for multilingual accounts. Your public Bluesky name and avatar stay the same.

For Docker, remote access or an existing login, [configure the account](docs/setup.md#connect-or-change-an-account) in `.env` or the process environment.

## Write or schedule a post

In **Compose**, write a text post of up to 300 characters and 3,000 UTF-8 bytes. Links and hashtags are clickable. Review the preview, then choose **Save draft**, **Post now** or **Schedule**.

The scheduler uses the time zone shown next to the date picker. **Move to drafts** cancels a scheduled post before sending starts. **Pausing feeds leaves scheduled posts active.** If the app is closed or the computer is asleep, overdue posts can go out when it runs again.

## Share RSS and Atom updates

1. In **RSS & Atom**, paste a public feed or website URL and choose **Check and add feed**. Select a feed if the site offers several. Keep the detected source name, supply your own or reuse a source profile.
2. Review the sample. Choose a format, link preview and optional filters. Select **Save settings**.
3. Choose **Enable feed** to monitor this source. **Start auto-posting** publishes new matches from **all** enabled feeds. If posting is already on, enabling the feed is the final step.

The app checks about every 90 seconds. It skips existing entries on activation and restart, and items found while posting is paused. It remembers links across feeds, even after a feed is removed.

### Post formats

Start with **Simple**, **Podcast**, **Product update**, **Blog** or **News**. You can edit the template for each feed.

```text
🎧 {title}

{summary}

{source} · {link} #Podcast
```

Use `{title}`, `{source}` and `{link}` exactly once each. Optional `{summary}` fits the space left. The source includes recognized wire credits, and the displayed domain links to the original item. [See an example with the finished post](docs/workflows.md#announce-podcast-episodes).

### Filters

**All topics** works for any subject. Use **Include any** and **Exclude any** for words or phrases. Exclusions win. **Geopolitics only** and **Skip similar titles** are optional. Override defaults for individual feeds so a podcast and a news feed can use different rules. [See how matching works](docs/workflows.md#how-matching-works).

## Repost a public Bluesky feed

In **Reposts**, paste a public custom feed’s share link, choose filters and select **Preview matches**. The preview leaves your rules unchanged. Choose **Save custom feed**, then **Start custom-feed reposting**.

Each installation follows one public custom feed. Reposting runs independently every 15 minutes. It skips existing posts on start and restart. New installs select up to five matches per check and skip excess matches. [Learn about limits and account restrictions](docs/workflows.md#curate-a-community-feed).

## Upgrading

Stop the old copy first. Back up `.env` and the entire `instance/` folder or your configured data directory. Keep both when replacing the app files. For Docker, preserve the Compose project name and volume. **Enabled automations resume on startup.** See [upgrade and backup instructions](docs/setup.md#upgrade-or-move-an-installation).

An existing news installation keeps its feeds, logos, switches, history and topic settings. It retains the news format, source and wire credits, link previews and similar-title matching. AP World News, the reposting account restriction, English tag and uncapped reposting remain available.

## Data and troubleshooting

Keep your configured folder private. Share only the original download. Check **Overview → Activity** for delivery errors and **Reposts → Recent checks** for skipped matches. See [troubleshooting](docs/setup.md#troubleshooting) for login, scheduling, quiet feeds, backups and health checks.

## Docker and remote access

Copy `.env.example` to `.env`, configure the account when ready and run `docker compose up -d --build` from the source folder. The included configuration publishes port 5000 on this computer only. Read the [Docker instructions](docs/setup.md#docker) and [security guidance](SECURITY.md) before making the dashboard accessible remotely.

## Help and contributions

[Ask a question](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/discussions/categories/q-a) · [Share your setup](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/discussions/categories/show-and-tell) · [Suggest a workflow](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/issues/new?template=feature_request.yml) · [Report a bug](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/issues/new?template=bug_report.yml)

Contributions are welcome. See [Contributing](CONTRIBUTING.md), [private vulnerability reporting](SECURITY.md#reporting-a-vulnerability) and the [MIT license](LICENSE).
