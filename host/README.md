# Host services on bosgame

Everything here is LAN and Tailscale only, except the Ping receiver ([ADR 0013](../docs/adr/0013-one-public-path-into-bosgame.md)).

## factory-ping: the Ping receiver

`factory-ping` takes signed GitHub App webhook deliveries on `127.0.0.1:8610` and serves only `POST /github`. For each Work item or Run it drops an empty file `<owner>__<repo>__<issue|run>__<n>` in `~/.local/state/factory-ping/queue/`. It keeps nothing else and logs no body.

The Owner does these steps; an agent can't:

1. Make a secret and keep it outside the repo:
   ```
   mkdir -p ~/.config/factory-ping && umask 077
   openssl rand -hex 32 > ~/.config/factory-ping/secret
   chmod 600 ~/.config/factory-ping/secret
   ```
2. Install and start the unit:
   ```
   ln -sf ~/Documents/git/software-factory/host/systemd/factory-ping.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now factory-ping.service
   ```
3. Map the public path with Tailscale Funnel. It leaves 443 and :8600 untouched. Check the syntax with `tailscale funnel --help` for your version:
   ```
   tailscale funnel --bg --https=8443 --set-path=/github http://127.0.0.1:8610/github
   tailscale funnel status
   ```
   The URL is `https://bosgame.<tailnet>.ts.net:8443/github`.
4. On the factory's GitHub App (Settings, Developer settings, GitHub Apps): set the webhook URL to that URL, the webhook secret to the contents of the secret file, and subscribe to the events `issues`, `issue_comment`, `pull_request`, `pull_request_review` and `workflow_run`. Mark the webhook active.

## factory-dashboard-collect-item: the targeted collection

A systemd `.path` unit starts `manage.py collect --pings ~/.local/state/factory-ping/queue` whenever the spool is not empty. It fetches only the Work item or Run each file names, writes it, moves the change stamp, and leaves the 60 s `collect` timer untouched. Below the rate-limit threshold it deletes the files and fetches nothing: the timer covers them. The journal has one line per item: `journalctl --user -u factory-dashboard-collect-item`. After each run the service waits 3 s, so a burst of Pings is drained in a few runs and never reaches systemd's start limit (5 starts in 10 s), which would fail the `.path` unit until `systemctl --user reset-failed`.

Install it on bosgame (the service has the same working directory and environment as `factory-dashboard-collect.service`):

```
ln -sf ~/Documents/git/software-factory/host/systemd/factory-dashboard-collect-item.{path,service} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now factory-dashboard-collect-item.path
```

### Costs (ADR 0013)

- The tailnet policy grants the `funnel` attribute to the Owner's user; it can't target one host.
- HTTPS certificates put the machine and tailnet names in the public Certificate Transparency log.
- Funnel is in beta, and GitHub never redelivers a failed delivery on its own. A lost Ping costs at most the 60 s `collect` timer, which stays as the safety net.
- Any new public endpoint on bosgame needs a new ADR.

## factory-dashboard-usage: the dashboard's own Usage reading

A timer runs `manage.py usage` every 10 minutes, shorter than the 15-minute freshness of a capacity reading, so one missed refresh leaves the reading fresh until the next. It refreshes Claude and Codex independently: a Codex failure never skips Claude. Codex's reading comes from `host/codex-reading` (the logged-in `codex app-server`'s rate limits: no model turn, so no capacity spent). Each attempt and each window's sanitized sample (fraction left, reset time, source, method, a fixed failure reason) is kept 8 days in `CapacityAttempt` and `CapacitySample`; nothing raw. The Now tab shows both providers, eligibility by repo and mode, and a GAP warning after the Config tab's number of missed refreshes in a row; `FACTORY_PRIVATE_REPOS` (comma list) names the repos that are not public, and every other repo is treated as public. The scheduler starts no Task while Claude's windows lack a fresh reading. Change the freshness on the Config tab together with the timer's interval. It runs `.github/actions/usage-gate/usage-reading` (one tool-less Haiku call) and saves a `UsageReading` row, which the Status band's Usage block shows (ADR 0019). It prints nothing and saves nothing when the call fails, and prunes rows older than 8 days. Journal: `journalctl --user -u factory-dashboard-usage`.

Owner steps on bosgame:

```bash
claude setup-token            # prints a subscription token
install -m 600 /dev/null ~/.config/factory-dashboard/claude-token   # after mkdir -p ~/.config/factory-dashboard
$EDITOR ~/.config/factory-dashboard/claude-token                    # paste the token, nothing else
cp ~/Documents/git/software-factory/host/systemd/factory-dashboard-usage.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now factory-dashboard-usage.timer
```

The service reads the file as `CLAUDE_CODE_OAUTH_TOKEN`. Never set `ANTHROPIC_API_KEY` (ADR 0007). Test it once with `systemctl --user start factory-dashboard-usage`.

## factory-dashboard-token: the Dashboard app's token

`factory-dashboard-token` mints an installation token for the Dashboard app, which the Config tab's Runs form uses to read and write the `FACTORY_MODEL` repository variable on every installed repo. It asks only for `{"actions_variables":"write","metadata":"read"}` and caches the token in its own file (`~/.local/state/factory-relay/dashboard-app-token.json`) until 10 min before it expires. The Factory app's token (`factory-github-token`) and its permissions are unchanged.

Two files in `~/.config/factory-relay/` (mode 600), made by the Owner:

- `dashboard-app.json`: `{"app_id": <id>, "owner": "<account the app is installed on>"}`
- `dashboard-app-key.pem`: the app's private key

With either missing the script fails (it has no fallback token), and the Runs form is disabled with a one-line reason.

### Dashboard app token fails

The Runs form's reason, and the script's stderr, name the call that failed and its HTTP status:

- looking up the installation, 404: the app isn't installed on `owner`. Install it on that account, or fix `owner` in `dashboard-app.json`.
- looking up the installation, 401: the app id or the key is wrong. Check `dashboard-app.json` and `dashboard-app-key.pem`.
- minting the token, 422: the app lacks the Variables (write) permission, or it was added and the installation hasn't accepted it yet. Add it in the app's settings, then accept it on the installation.

## factory-autodeploy: only the Owner's merged PRs deploy

Before it deploys, `factory-autodeploy` lists the first-parent commits between the last deployed sha and the new head, for the app's repo and each `deploy_also` repo. Each must be the merge commit of a PR whose `merged_by` is `owner` from `~/.config/factory-relay/app.json` (squash and rebase merges count). Otherwise it deploys nothing, marks the target failed so it isn't retried, writes an `unreviewed` line to `deploys.jsonl` and sends one urgent ntfy naming the repo and short shas. A PR lookup error waits for the next run; with no `owner` it deploys nothing. `--dry-run` prints the verdict per repo and writes nothing.

The deploy command gets `FACTORY_DEPLOY_SHAS="<owner/repo>=<sha> ..."` and should deploy exactly those. `deploy-factory-dashboard` does; `deploy-pursegraph` and `deploy-listing-watch` still fast-forward to the branch head until the Owner updates them. `scripts/test-autodeploy` covers it with stubbed GitHub and ntfy.

## factory-backup: encrypted off-host backups

`factory-backup run` (nightly, `factory-backup.timer`) takes SQLite's online backup of the dashboard database, copies the config directories (`factory-relay`, `factory-dashboard`, `factory-ping`, `factory-backup` under `~/.config`), adds a manifest of row counts and sha256s, encrypts it to a gpg **public** key and copies it off-host with `rclone`. The private key never lives on bosgame, so a restore needs the Owner's key, `gpg` and this script, nothing from the lost host.

`factory-backup verify` (weekly, `factory-backup-verify.timer`) fetches the newest off-host backup, restores it into a throwaway directory and checks it against its manifest. It fails when there is no backup, the newest is older than 36 h, or the backup can't be decrypted, is corrupt (a hash or row count differs, or SQLite's integrity check fails) or is incomplete (no manifest, a missing file or table). Both services name `factory-failed@` in `OnFailure=`, so a failure files an incident and sends the alert. Output carries counts and error kinds, never the remote, a key or a record.

`factory-backup restore FILE DEST` unpacks into an empty directory, verifies, then **pauses the restored scheduler** and writes `RESTORED-UNRECONCILED` in `DEST`. Dispatch stays off until the Owner has reconciled surviving processes, workspaces, GitHub and consequential actions and runs `manage.py scheduler resume`. Uncertain operations are never replayed.

Setup, by the Owner. The settings file, the key and the remote stay private: this repo records none of them.

1. `mkdir -p ~/.config/factory-backup && umask 077`, then write `~/.config/factory-backup/env` (mode 600) with `FACTORY_BACKUP_RECIPIENT=<gpg key id>` and `FACTORY_BACKUP_REMOTE=<rclone destination>`. Import the recipient's public key on bosgame, and configure the rclone remote there.
2. Keep the private key and its passphrase off bosgame, with the recovery notes, in the Owner's private notes.
3. `ln -sf` `host/factory-backup` into `~/.local/bin/`, and `host/systemd/factory-backup{,-verify}.{service,timer}` into `~/.config/systemd/user/`, then `systemctl --user enable --now factory-backup.timer factory-backup-verify.timer`.
4. Run `factory-backup run` then `factory-backup verify` once by hand, and once on another machine with only the key: `rclone copyto <remote>/<file> .` then `factory-backup restore <file> <empty dir>`.

Settings and their defaults are listed at the top of `host/factory-backup`.
