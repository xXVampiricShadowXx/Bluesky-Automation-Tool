# Choose a workflow

[Start the app](../README.md#start-the-app) · [Setup and troubleshooting](setup.md) · [Ask a question](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/discussions/categories/q-a)

You can use **Compose** on its own, connect several RSS or Atom feeds, or watch one public Bluesky custom feed. Each has its own controls. Try the preview steps on a fresh installation before connecting an account. Reading public feeds requires internet access.

| Goal | Try without signing in | Action that publishes |
| --- | --- | --- |
| [Remind people about an event](#schedule-an-event-reminder) | **Save draft** | **Post now** or **Schedule** |
| [Announce podcast episodes](#announce-podcast-episodes) or [share releases](#share-blog-posts-and-software-releases) | **Check and add feed** and review the sample | Both the feed and **Feed posting** must be active |
| [Curate a community feed](#curate-a-community-feed) | **Preview matches** | **Start custom-feed reposting** |

## Schedule an event reminder

1. Open **Compose** and write the post. For example, try “The sketch club meets Friday at 6 pm in the library. Bring a pencil and a friend! #SketchClub”.
2. Choose **Save draft**. It should appear under **Queue and drafts**. You can come back later using **Edit draft**.
3. [Connect your account](setup.md#connect-or-change-an-account) when you are ready to publish. Check the handle in the dashboard.
4. Edit the draft, choose a future date and time under **Schedule for**, then select **Schedule**. Check the time zone shown next to the picker. The app stores the time in UTC. With JavaScript disabled, enter UTC directly.
5. To reschedule, select **Move to drafts** before sending starts, edit the draft and schedule it again.

The queue checks about every five seconds. **Post now** uses the same queue. Each queued post is tied to the account that scheduled it. Once sending starts, it is too late to cancel in the dashboard.

**Keep the app running for time-sensitive posts.** If your computer sleeps through the scheduled time, the app can send the reminder after you wake it. Pause controls for RSS and reposts have no effect on this queue.

## Announce podcast episodes

Suppose your show is called *Field Notes* and you want to announce each new episode, leaving trailers out.

1. Open **RSS & Atom**. Paste the public podcast feed URL. If you only have the show website, try that URL and select the podcast feed if the site offers several.
2. Enter `Field Notes` under **Source name** and choose **Check and add feed**. The feed starts paused. Check that the sample shows the right show.
3. Choose **Podcast** under **Starting format** for a short announcement. To include a description and hashtag, paste this into **Post template**.

   ```text
   🎧 {title}

   {summary}

   {source} · {link} #Podcast
   ```

   With a short description and an episode page at `https://example.org/episodes/12`, a post could look like this.

   > 🎧 Recording the dawn chorus
   >
   > A morning in the marsh with two microphones.
   >
   > Field Notes · **example.org** #Podcast

4. Choose **All topics**, enter `trailer, teaser` under **Exclude any** and select **Allow different links with similar titles**. That keeps episodes with recurring titles eligible.
5. Check **Post preview** as you edit. With JavaScript disabled, enter the template directly and choose **Preview changes**. Select **Save settings**, then **Enable feed** when you want monitoring to begin.
6. Return to **RSS & Atom**. Review every enabled feed before choosing **Start auto-posting**. If feed posting is already active, **Enable feed** was the last step.

Each entry needs a title and a usable link. If an episode has no page or permalink, the app can link to its audio or video enclosure. Check the preview before sharing a direct media link. Use public feeds only. Private subscriber URLs can contain personal access tokens.

### What goes into the post

| Field | What readers see |
| --- | --- |
| `{title}` | The full item title |
| `{source}` | The source name, plus any recognized wire service credit from the byline |
| `{link}` | A clickable domain that opens the original URL |
| `{summary}` | An optional excerpt trimmed to the remaining space, omitted if unavailable |

Include the first three fields exactly once each. Use `{summary}` at most once. If the required text exceeds 300 characters or 3,000 UTF-8 bytes, the item fails without publishing. Shorten the fixed wording for future posts. The app preserves the full title and credit.

**Link preview** controls the card. Choose **Page image, then source logo**, **Source logo only** or **Clickable link only**. The final image depends on the page and the available logo. Under **Source profiles**, add, change or remove a PNG, JPG or WebP logo up to 10 MB. Describe the image for readers using screen readers. Changes to a shared profile affect every feed using it.

## Share blog posts and software releases

Use **Blog** for essays or **Product update** for a release feed. To announce stable releases from a feed that also carries previews, try these settings on that feed.

| Setting | Example |
| --- | --- |
| **Topic** | **All topics** |
| **Include any** | `release, update` |
| **Exclude any** | `beta, preview` |
| **Link preview** | **Clickable link only** |

“April update” passes. “April update preview” is excluded. “Version 2.0” misses both required words. If your project uses only version numbers, leave **Include any** empty.

To use a different style for the next feed, change **Settings → Format for new feeds** and choose **Save defaults**. Existing templates stay as they are. To change an existing feed, use its **Settings** button under **Connected feeds**. Saved changes apply to new items.

## Curate a community feed

For a local art group, you might want to repost only tagged artwork from a public Bluesky feed.

1. Open the custom feed in Bluesky and copy the link from its share menu. Paste it into **Reposts**. A feed link looks like `https://bsky.app/profile/creator.example/feed/art`. A generator URI such as `at://<creator-DID>/app.bsky.feed.generator/<key>` also works. Use your actual feed link.
2. Choose **All topics**. Try `#SketchClub, #UrbanSketching` in **Include any**, `giveaway` in **Exclude any** and `2` in **Maximum reposts per check**.
3. Select **Preview matches**. Review up to five sample posts and the reason for each filtered result. The preview neither reposts nor saves the rules.
4. Choose **Save custom feed**, then **Start custom-feed reposting**. Check **Recent checks** for outcomes. Use **Pause custom-feed reposting** before editing the rules or changing feeds.

Starting or restarting skips posts already in the feed. The app checks every 15 minutes. With a limit of 1–100 it checks the latest page of up to 100 posts, takes matching posts in feed order up to the limit, then reposts the selection in reverse order. On a newest-first feed, that sends the oldest selected match first. Extra matches are skipped. The default limit is five. A limit of `0` reads all pages without a cap, intended for small curated feeds.

Each post URI gets one attempt. Failed or unavailable posts with a recorded URI are skipped on later checks. A preview shows topic and keyword matches. It does not predict the final selection after history, post dates and the limit are applied.

**Account restriction** applies to the account doing the reposting. Leave it blank to lock reposting to the connected account on activation, or supply that account’s DID, its stable Bluesky identifier. The feed creator can be someone else.

## How matching works

- **All topics** accepts any subject. **Geopolitics only** applies an English-language filter to RSS and Atom titles. For reposts it checks a linked title first, then the first meaningful line of text if no title is available. Vague titles can be missed.
- **Include any** and **Exclude any** use comma-separated words or phrases. Matching ignores case and accepts parts of words. For example, `art` also matches `cartoon`. Exclusions win. Leave both blank to skip keyword filtering.
- RSS and Atom keywords check the item title. Repost keywords check both the post text and the linked title, including hashtags in the post.
- **Skip similar titles** compares RSS and Atom titles across feeds over 18 hours. The app always remembers normalized links, including common tracking-tag variants. Removing a feed leaves those links in the history of seen URLs.
- **Use default** follows the relevant settings in **Settings**. An explicit choice on a feed takes precedence. Original posts bypass these filters.

**New items only.** Enabling an RSS or Atom feed or restarting the app skips entries present at the first successful check. Checks run about every 90 seconds. Pausing feed posting skips pending items and items discovered while paused. Pausing a single feed affects only that feed. Resuming does not publish a backlog.

## Keep a news workflow

[Upgrading an existing installation](setup.md#upgrade-or-move-an-installation) preserves its saved choices. To set up a new account for news coverage, choose the pieces you want.

- In **Settings**, choose **News** for new feeds. It shows the full headline, source and recognized wire credits, then a link to the article. Set **Post language** to `en` for English posts, or leave it blank for multilingual publishing.
- Under **RSS & Atom → Browse the world news starter list**, pick a newsroom to fill the form. Review and add each feed individually. You can also paste your own public feed URL.
- Turn on **Skip similar titles** for overlapping coverage and **Use the geopolitics filter** if you want that topic restriction. For one news feed among other subjects, choose **Geopolitics only** on that feed instead.
- Under **Reposts → News feed example**, select **Use this feed** for AP World News. Preview the feed and check the reposting account and limit before saving and starting.

To add a podcast alongside a news setup, leave your defaults alone. On the podcast feed choose **Podcast**, **All topics** and **Allow different links with similar titles**. Review the sample and save before enabling.
