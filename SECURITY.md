# Security policy

## Reporting a vulnerability

Please **do not** open a public issue for security problems. Use GitHub's
[private vulnerability reporting](https://github.com/xXVampiricShadowXx/bsky-news-feed-bot/security/advisories/new)
instead. You'll get a reply as soon as possible, and fixes are released on `main`.

## How the bot protects your account

- It uses a Bluesky **app password**, never your main password. You can revoke it any time in
  Bluesky under Settings → Privacy and Security → App Passwords.
- The first-run form is limited to a local, loopback dashboard. It verifies the login before
  saving it to the local `.env` file in plain text. It cannot replace an existing app password.
  Use environment variables for managed or remote deployments.
- Keep `.env`, `instance/`, logs and backups private. Drafts, scheduled text, delivery history,
  settings and feed URLs live in the local data directory. Use only public feed links without
  account details or private access tokens. Distribute clean archives from the build script.
- The default dashboard listens on `127.0.0.1`. Network listeners require `DASHBOARD_PASSWORD`
  unless `ALLOW_OPEN_DASHBOARD=1` explicitly allows an open dashboard. The bundled Compose
  setup uses this override with a loopback-only port mapping. Use HTTPS or a secure tunnel
  for remote access. All forms require a CSRF token. `/health` stays public.
- Article previews and logos are fetched only from public internet addresses. Private and
  loopback addresses and redirects to them are blocked (SSRF protection), and downloaded images
  are re-encoded before upload.

If you think your app password has leaked, revoke it in Bluesky right away and create a new one.
