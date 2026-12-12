# Security policy

## Reporting a vulnerability

Use [GitHub’s private vulnerability reporting](https://github.com/xXVampiricShadowXx/Bluesky-Automation-Tool/security/advisories/new) for security problems in Bluesky Automation Tool. Include the version, installation method, affected feature, expected behavior and steps to reproduce with fictional data. Keep sensitive details out of public issues and discussions.

For general installation questions or a publishing problem, see [troubleshooting](docs/setup.md#troubleshooting). Remove credentials, tokens, account details, private URLs and unpublished text from any logs or screenshots you share.

## Protect your Bluesky account

- Create a dedicated [Bluesky app password](https://bsky.app/settings/app-passwords). Keep your main account password private. If an app password leaks, revoke it in Bluesky, replace it in your configuration and restart the app.
- The local first-run form verifies the login before saving it to `.env` in plain text. It cannot replace a configured password. For managed installations, Docker and remote dashboards, [supply credentials directly](docs/setup.md#connect-or-change-an-account).
- Treat anyone with dashboard access as able to read drafts, schedule posts and control the account’s automations. Review the handle, scheduled queue, enabled feeds and repost settings before leaving the app running.

## Keep local data private

Keep `.env`, the data directory, logs, Docker volumes and backups accessible only to trusted operators. The database stores drafts, scheduled text, feed URLs, rules and delivery history. Backups can contain the same private data. Share the original download or [build clean archives](CONTRIBUTING.md#make-a-clean-distribution).

Use public RSS, Atom and Bluesky feed links. A private subscription URL may include an access token. Feed checks and link previews make outbound requests to the selected sites. The app checks for public network addresses on outbound web requests, including redirects, and re-encodes uploaded logos. Review the source, links and sample output before enabling automatic sharing.

## Control dashboard access

The default listener is `127.0.0.1`. Network listeners require `DASHBOARD_PASSWORD` unless `ALLOW_OPEN_DASHBOARD=1` explicitly bypasses the startup check. The included Compose setup uses this exception with a host port bound to loopback. Other containers on the same network may still reach the service.

Keep remote access restricted. Set a separate dashboard password, remove the open-dashboard exception and use HTTPS or a trusted tunnel. HTTP Basic authentication accepts any username with the configured dashboard password. Dashboard forms use a session token to protect against cross-site requests. The [health endpoint](docs/setup.md#troubleshooting) remains public and reports worker status and uptime.

See the [configuration reference](docs/setup.md#configuration) for the dashboard, account and data settings.
