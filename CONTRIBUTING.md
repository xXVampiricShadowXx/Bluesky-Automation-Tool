# Contributing to Bluesky Automation Tool

Help people use Bluesky for their own projects. A useful contribution can be a clearer first-run step, an accessible control, a tested example or a fix for an existing workflow.

## Where to start

| You want to… | Where to go |
| --- | --- |
| Get help with an installation or a publishing rule | [Questions and answers](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/discussions/categories/q-a) |
| Share a setup or a template that works for you | [Show and tell](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/discussions/categories/show-and-tell) |
| Propose a feature or a new way to use the app | [Suggest a workflow](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/issues/new?template=feature_request.yml) |
| Report a problem | [Report a bug](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/issues/new?template=bug_report.yml) |
| Report a security issue | [Private reporting](SECURITY.md#reporting-a-vulnerability) |

Describe the goal, the steps and what you expected to happen. Use fictional content or public examples. Remove credentials, account details, drafts and private feed links from messages, logs and screenshots.

## Add a workflow example

Start with a task someone can recognize, such as announcing new episodes or scheduling reminders for a community event. In [the workflow guide](docs/workflows.md), use the exact dashboard labels and show a sample input and outcome. Explain what can be previewed before login, which action starts publishing and how to pause or cancel it.

Anyone can connect public RSS or Atom feeds on any subject. There is no need to submit a feed for approval. To propose a format or example for other users, describe it in a [workflow suggestion](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/issues/new?template=feature_request.yml).

### Optional world news examples

[Suggest a news source](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/issues/new?template=source_suggestion.yml) for the bundled [world news list](starter_sources.json). That list is limited to public-service, non-profit or trust-owned newsrooms with a free English-language world news feed. Include the public feed URL and evidence of ownership. These selection criteria apply only to this optional list.

## Development

Use Python 3.11 or newer and a separate checkout with no live credentials or account data. Create a virtual environment with `python -m venv .venv`. Activate it with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

To try the dashboard, run `python app.py` from that environment and open the printed address. Start with a draft or a preview. Never point a development copy at an active account’s data folder. The app can resume enabled automations and send overdue posts at startup.

- Keep tests offline. Use temporary directories and fake network calls. See [dashboard tests](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/blob/main/tests/test_app.py) and [temporary database setup](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/blob/main/tests/test_starter.py).
- Exercise new and upgraded databases separately. New installations start paused without an account or feed. Preserve existing choices, delivery history, saved drafts, scheduled posts and previously seen items.
- Keep composing, RSS and Atom posting, and custom-feed reposting independent. Let people preview their choices before enabling automation.
- Preserve full titles, source credit and recognized wire bylines in feed posts. Cover changes to `post_text.attribution_line` or `feeds.wire_credit` with tests, including the **News** format.
- For dashboard changes, check keyboard navigation and small screens. Update the [quick start](README.md), [setup guide](docs/setup.md) or [workflow examples](docs/workflows.md) when behavior changes.

Keep pull requests focused. Explain how to reproduce the change and what you tested. CI checks the Python suite on Linux, Windows and macOS, runs ShellCheck and smoke-tests the Docker image.

## Make a clean distribution

From the source root, run `python tools/build_portable.py --output dist` on Windows. The [builder](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/blob/main/tools/build_portable.py) downloads the [Python 3.13.17 embeddable distribution](https://www.python.org/downloads/release/python-31317/), verifies its SHA-256 digest and installs Windows x64 wheels in a temporary directory.

A full build writes a source ZIP, a self-contained Windows ZIP and `SHA256SUMS.txt` for those two files. Use `--python-zip PATH --wheels DIR` to build with prepared dependencies. Use `--source-only` for an offline source archive in a separate directory. This option skips the Windows ZIP and checksum file.

Keep the builder’s explicit file lists current. Extract both packages into fresh folders and verify that the guides, dashboard, health check and draft saving work without a login. Verify checksums against the exact files you publish. Distribute the clean archives only. A running installation can contain private data.
