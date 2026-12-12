# Contributing

Bug reports, new workflows, accessible dashboard improvements and tests are welcome.
Keep setup optional for people who only want to draft posts or preview a feed.

## Suggesting a source for the optional world news list

The starter pack (`starter_sources.json`) only includes **public-service, non-profit, or
trust-owned newsrooms** that publish a free English-language world-news RSS/Atom feed. Open a
"Suggest a source" issue with the feed URL and a link showing who owns the outlet.
This selection rule applies only to the bundled list. People can connect any public
RSS or Atom feed from their dashboard.

## Development

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

- Tests must not touch the network or your real database. See `tests/test_starter.py` for the
  temporary-database pattern and inject fakes for network calls.
- Every RSS and Atom post must credit the source and any recognized wire service such as AP,
  Reuters or AFP that the feed's byline mentions. Changes to `post_text.attribution_line` or
  `feeds.wire_credit` need tests.
- Exercise fresh databases and upgrades separately. Preserve existing settings, baselines,
  delivery history and the original news format. New installations start paused.
- Keep pull requests focused. CI runs the tests on Linux, Windows and macOS, and builds and
  smoke-tests the Docker image.

## Make a clean distribution

From the project root, run `python tools/build_portable.py --output dist` on Windows.
The builder downloads the [Python 3.13.17 embeddable distribution](https://www.python.org/downloads/release/python-31317/),
verifies its SHA-256 digest and installs Windows x64 wheels into a temporary directory.
It writes a source ZIP and a self-contained Windows ZIP. Use `--source-only` for an
offline source archive, or `--python-zip PATH --wheels DIR` to use prepared dependencies.

Keep the file lists in `tools/build_portable.py` current. Extract releases into a fresh
folder and verify that the health check, dashboard and draft saving work without a login.
Never distribute your running app folder or credentials.
