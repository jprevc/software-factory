# Host services on bosgame

Everything here is LAN and Tailscale only, except the Ping receiver ([ADR 0013](../docs/adr/0013-one-public-path-into-bosgame.md)).

## factory-ping: the Ping receiver

`factory-ping` takes signed GitHub App webhook deliveries on `127.0.0.1:8610` and serves only `POST /github`. For each Work item or Run it drops an empty file `<owner>__<repo>__<issue|run>__<n>` in `~/.local/state/factory-ping/queue/`. For opted-in repositories it also signals the executor as described below. It logs no body.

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
4. On the factory's GitHub App (Settings, Developer settings, GitHub Apps): set the webhook URL to that URL, the webhook secret to the contents of the secret file, and subscribe to the events `issues`, `issue_comment`, `pull_request`, `pull_request_review`, `pull_request_review_comment`, `workflow_run` and `push`. Mark the webhook active.

## factory-scheduler: starts queued Tasks

`factory-scheduler.service` runs `manage.py scheduler run` from the deployed checkout, with `FACTORY_WORKER_COMMAND`, `FACTORY_EXECUTE_COMMAND` and `FACTORY_EXECUTE_OUTCOMES` set in the unit (a line in `host.env` overrides them). The first two run `factory-execute` as `factory-exec` through `sudo -n -u factory-exec /usr/local/libexec/factory-exec-run`; that is the bridge `host/factory-bootstrap` installs (below). `host/units.manifest` lists it, so `deploy-factory-host` installs, enables and restarts it like the other units; `deploy-factory-dashboard` stops it while the database migrates and starts it again after, also on a rollback. The unit has `KillMode=process`: a restart ends only the scheduler, never a running worker, and the new scheduler finds that worker by its ref and honours the claim it made, so no Task starts twice.

Journal: `journalctl --user -u factory-scheduler -f`. Pause it with `cd ~/Documents/git/software-factory/dashboard && uv run --no-sync python manage.py scheduler pause "reason"`; `scheduler resume` lifts it. A pause lives in the database and survives a restart: it stops new starts, not running work.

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

A timer runs `manage.py usage` every 10 minutes, shorter than the 15-minute freshness of a capacity reading, so one missed refresh leaves the reading fresh until the next. It refreshes Claude and Codex independently: a Codex failure never skips Claude. Codex's reading comes from `host/codex-reading` (the logged-in `codex app-server`'s rate limits: no model turn, so no capacity spent). Each attempt and each window's sanitized sample (fraction left, reset time, source, method, a fixed failure reason) is kept 8 days in `CapacityAttempt` and `CapacitySample`; nothing raw. The Now tab shows both providers, eligibility by repo and mode, and a GAP warning after the Config tab's number of missed refreshes in a row. The scheduler starts no Task while Claude's windows lack a fresh reading. Change the freshness on the Config tab together with the timer's interval. It runs `.github/actions/usage-gate/usage-reading` (one tool-less Haiku call) and saves a `UsageReading` row, which the Status band's Usage block shows (ADR 0019). It prints nothing and saves nothing when the call fails, and prunes rows older than 8 days. Journal: `journalctl --user -u factory-dashboard-usage`.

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

## factory-dashboard-claims: lapsing work claims

`deploy-factory-host` installs `factory-dashboard-claims.{service,timer}` like every unit, but a new unit is not enabled: run `systemctl --user enable --now factory-dashboard-claims.timer` once. Every 5 minutes it runs `manage.py session expire` (an overdue active claim becomes `reconciling`, and a Wayfinder claim whose GitHub mirror failed is retried) and then `manage.py inbox`, so a reconciling claim shows on Now → Needs you with what its holder left and is notified once. The Owner's **Reconcile** action there records one line and frees the subject. Journal: `journalctl --user -u factory-dashboard-claims`.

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

The deploy command gets `FACTORY_DEPLOY_SHAS="<owner/repo>=<sha> ..."` and should deploy exactly those. `deploy-factory-dashboard`, `deploy-pursegraph` and `deploy-listing-watch` all do: each fast-forwards its checkout to the sha named for its repo, and to the branch head only when run by hand without the variable. `scripts/test-autodeploy` covers it with stubbed GitHub and ntfy.

## factory-outside-check: only the signed Ping answers, and the boundaries hold

Two halves (Stage 8, criterion 3). `factory-outside-check probe` runs **hosted** (`outside-check.yml`, daily) with the Ping's address in the repo secret `FACTORY_PING_URL`: an unsigned request and a wrongly signed one must be refused with `403`, every other path must not answer, the dashboard, SSH and database ports must not accept a connection, and `GET /` on the relay's own ports (443, 10000, which Tailscale Funnel's shared relay accepts for every host) must not answer (ADR 0013). `factory-outside-check host` runs on bosgame (`factory-outside-check.timer`, daily, after the probe): agent token roles never hold `workflows` and nothing beyond ADR 0014's list, every recently merged pull request was merged by the Owner (the host's token can't read branch protection, and a personal account can't restrict pushes to named users), hosted CI runs on push, `factory-autodeploy` is not paused, and the latest hosted probe run passed. A check that cannot run counts as FAIL.

Output is `PASS name` or `FAIL name`: never an address, port, token or response. Any FAIL calls `manage.py outside_check <names>`, which switches the rollout off (so neither the rollout nor the retirement, #444 and #440, goes on), keeps `rollout.outside_failing()` for them to read, and opens one urgent inbox entry. A later pass clears the entry; the Owner turns the rollout back on.

The deploy installs and enables `factory-outside-check.timer` (`host/units.manifest`). The repo secret `FACTORY_PING_URL` holds the Ping's full URL, from bosgame's own config.

## factory-backup: encrypted off-host backups

`factory-backup run` (nightly, `factory-backup.timer`) takes SQLite's online backup of the dashboard database, copies the config directories (`factory-relay`, `factory-dashboard`, `factory-ping`, `factory-backup` under `~/.config`), adds a manifest of row counts and sha256s, encrypts it to a gpg **public** key and copies it off-host with `rclone`. The private key never lives on bosgame, so a restore needs the Owner's key, `gpg` and this script, nothing from the lost host.

`factory-backup verify` (weekly, `factory-backup-verify.timer`) checks the newest off-host backup with bosgame's public key only: it exists, is at most 36 h old, isn't empty and is encrypted to the recipient. It can't decrypt, since the private key never lives here. Both services name `factory-failed@` in `OnFailure=`, so a failure files an incident and sends the alert. Output carries counts and error kinds, never the remote, a key or a record.

`factory-backup drill` is the full check, run by the Owner on a machine that holds the private key: it fetches the newest backup, restores it into a throwaway directory and checks it against its manifest. It fails when the backup can't be decrypted, is corrupt (a hash or row count differs, or SQLite's integrity check fails) or is incomplete (no manifest, a missing file or table). Run it monthly, from a set calendar reminder.

`factory-backup restore FILE DEST` unpacks into an empty directory, verifies, then **pauses the restored scheduler and discovery** and writes `RESTORED-UNRECONCILED` in `DEST`. Dispatch stays off until the Owner has reconciled surviving processes, workspaces, GitHub and consequential actions and runs `manage.py scheduler resume`. Uncertain operations are never replayed.

Setup, by the Owner. The settings file, the key and the remote stay private: this repo records none of them.

1. `mkdir -p ~/.config/factory-backup && umask 077`, then write `~/.config/factory-backup/env` (mode 600) with `FACTORY_BACKUP_RECIPIENT=<gpg key id>` and `FACTORY_BACKUP_REMOTE=<rclone destination>`. Import the recipient's public key on bosgame, and configure the rclone remote there.
2. Keep the private key and its passphrase off bosgame, with the recovery notes, in the Owner's private notes.
3. `ln -sf` `host/factory-backup` into `~/.local/bin/`, and `host/systemd/factory-backup{,-verify}.{service,timer}` into `~/.config/systemd/user/`, then `systemctl --user enable --now factory-backup.timer factory-backup-verify.timer`.
4. Run `systemctl --user start factory-backup.service factory-backup-verify.service` once and read `journalctl --user -u 'factory-backup*'`.
5. On the machine with the private key, set up the rclone remote with a read-only key and write the same `~/.config/factory-backup/env`, then:
   ```
   export GPG_TTY=$(tty)    # gpg runs in batch mode; without this it can't ask for the passphrase and fails
   factory-backup drill
   ```
   For a real restore: `rclone copyto <remote>/<file> .` then `factory-backup restore <file> <empty dir>`, with the same `GPG_TTY`.

Settings and their defaults are listed at the top of `host/factory-backup`.

## factory-isolation-trial: proving the rootless executor (Stage 1)

`host/factory-isolation-trial` builds the common tool image (`host/isolation/`) and runs harmless containers under the dedicated `factory-exec` account. It starts no model session and mounts no token. It writes one `PASS name` or `FAIL name` line per check to `~/.local/state/factory-isolation/results.txt`, with no hostnames, paths, IDs or timings. Any FAIL blocks the pilot and means reassessing VM isolation. `scripts/check` runs only `factory-isolation-trial selftest` (fixtures, no runtime); the live run is an Owner step here.

What the image and network look like:

- `host/isolation/pins.env` pins the base image by digest and the Claude Code, Codex and `gh` versions. Skills and rules are built in from this repo and the image is tagged with its commit.
- Containers sit on an `--internal` Docker network. The only way out is the proxy container (`CONNECT` to the hostnames in `host/isolation/egress-allowlist`, port 443). Telemetry is switched off by env var. Package registries are allowed only while an image builds.
- `api.github.com` is in the `[github]` group of the one allow-list, so the one proxy (`factory-exec-proxy`) relays it for every role, as before #497. Reaching it grants nothing by itself: what a role may read or write is decided by the token it holds. The check, the steward, the sweep and the audits hold none and their Claude settings deny `gh`. The executor reuses a running proxy only when its label matches today's allow-list; an older one is removed and started again. The second proxy and network #497 added (`factory-exec-proxy-api`, `factory-exec-agents-api`) are removed on the next run.
- A role that opted in holds `GH_TOKEN` (the local implementer and the local issue triage; the reviewer has its own, see #499): a separate installation token for the one target repo with `issues: read` and `pull_requests: read` (and the `metadata: read` GitHub always adds), up to an hour. It is minted per attempt by `factory-mint` under the `implementation-read` role, never the publishing token and never the App key. `factory-run` refuses any other grant: another repo, a longer life, a write, any permission outside the request, or a `metadata` above read. The run then stops (`refused: the read-only GitHub token was not accepted`) with no container started and no fallback to a wider token. The token travels by environment name, never argv, and the executor scrubs it from the agent's output, log and the texts it publishes. When it expires, `gh` answers 401 and the skill tells the agent to carry on without GitHub reads. Publishing stays on the host. The Claude settings of that role stop denying `gh` (`gh auth` and `git push` stay denied); a role without the token keeps `gh` denied. Triage mints its grant under `<execution>-read` like the implementer. If the grant is refused, triage runs on without it and the skill tells the agent to say what it could not verify and to defer uncertain splits. The executor also searches for an issue with the same title (open or closed) just before it files each split piece, and links one it finds instead of filing a duplicate (#500).
- **Opting a role in.** A later role (the steward, say) gets the same read access by calling `read_grant` for its attempt, putting the result in its container's env as the implementer does, passing `gh_read=True` to `Box.implement` and naming the role in its skill. Its publishing rights do not change: they stay with the host and its own grant. The grant is the one `implementation-read` role of `factory-run`, one repo, issues and pull requests read, an hour; nothing wider can be asked for.
- Reaching `api.github.com` also reaches every public repo, so the container can read public GitHub, and any code running in it can use its token for issues and PRs of that one repo. Retrieved text is untrusted: the skill reads it as data, and the trusted assignment is still the issue file the executor writes.
- A repository extends the image with a manifest from `host/isolation/extension-formats` (`apt.list`, `package-lock.json`, `uv.lock` with its `pyproject.toml` and `.python-version`). The extension image is built `FROM` the common image with network, tagged by manifest hash, and rebuilt when the manifest changes. `factory-execute` reads the manifests at the default branch, never the agent's.
- With `uv.lock`, the build runs `uv sync --frozen` on the repo's default branch: it installs the locked Python, the dependencies and the project itself, editable at `/workspace`, where a run mounts its checkout. This runs the project's own build step (its `build-system`) with network, at build time only. At run time the environment is read-only and uv is offline and never syncs, so `uv run pytest` works and `uv sync` doesn't. Leave `uv sync` out of the repo's `checks.json` command.
- **Offline toolchain (`toolchain.json`).** A repo whose check needs more than one root `uv.lock` adds a root `toolchain.json`: `uv_projects` (directories, one level, each with its own `uv.lock` and `pyproject.toml`), `python` (versions like `3.12`) and `actionlint_image` (`rhysd/actionlint@sha256:<digest>`, the binary copied out of it). The build runs with network: it installs the interpreters, syncs each project from the default branch's tree into a seed uv cache at `/opt/extension/uv-cache`, and copies actionlint. Then `UV_OFFLINE=1` and `UV_PYTHON_DOWNLOADS=never` are set. The nested lockfiles are part of the image tag's hash, so a change to one rebuilds it. Nothing outside the format is accepted (no scripts, no tags, no other registry), and other repos' images do not change. The root is read-only at run time, so the check copies the seed to `/tmp` first. This repo's entry in `checks.json` (as `factory-exec`):
  ```json
  {"jprevc/software-factory": "cp -r \"$FACTORY_UV_CACHE_SEED\" /tmp/uv-cache && scripts/check && actionlint"}
  ```
  Its `apt.list` adds `jq` and `python3-yaml` (`scripts/check` uses the system's PyYAML when it has one, and fetches it with uv otherwise). Owner steps: add the entry above, run the trial or the executor once so the extension image builds, then run `scripts/check && actionlint` in the offline box on a fresh default-branch clone. Rollback: restore the previous `checks.json` line, then `docker image rm` the `factory-ext:` image if you want the space; deleting `toolchain.json` and `apt.list` returns the repo to the common image.
- Bounds per container: 1 CPU, 1536m, no swap, 256 pids, a 1 GiB workspace, `--rm`, and a 10-minute wall clock the trial enforces itself. Override with `FACTORY_ISOLATION_*` (see the script's header); two containers at once must still fit the account's cap (step 3).

### Owner setup (once)

Run each step as the Owner unless it says `factory-exec`. `sudo machinectl shell factory-exec@` opens that account's session (plain `sudo -u` lacks the user session rootless Docker needs); open it on its own, wait for the prompt, then type: lines pasted with it are lost. That account has no password and no sudo.

1. Packages and account: `sudo apt update && sudo apt install uidmap systemd-container` (rootless Docker comes with `docker-ce-rootless-extras`). `sudo apt-mark manual slirp4netns libslirp0`, or a later `apt autoremove` takes rootless networking away. `sudo useradd --create-home --shell /bin/bash factory-exec`; don't add it to the `docker` group. `grep factory-exec /etc/subuid /etc/subgid` shows its own range (`sudo usermod --add-subuids 200000-265535 --add-subgids 200000-265535 factory-exec` if not). `sudo -u factory-exec ls /home/<owner>` must say Permission denied (`chmod 750` your home if not).
2. `sudo loginctl enable-linger factory-exec`.
3. Cap the whole account, so nothing it runs (Docker, image builds, containers) can starve the host. On a 15 GB, 4-core host shared with other services, `/etc/systemd/system/user-<uid>.slice.d/50-factory-exec-cap.conf`:
   ```
   [Slice]
   MemoryHigh=3500M
   MemoryMax=4G
   MemorySwapMax=0
   CPUQuota=200%
   TasksMax=1024
   ```
   then `sudo systemctl daemon-reload`. Without it the trial's two memory-hog containers pushed the host into swap until SSH stopped answering. Two containers at the trial's bounds (1 CPU, 1536m, 256 pids each) must fit inside the cap: the `account-capped` check reads it.
4. As `factory-exec`: `dockerd-rootless-setuptool.sh install`. If it stops on AppArmor or unprivileged user namespaces (Ubuntu 24.04), run the `sudo tee /etc/apparmor.d/…rootlesskit` block it prints as the Owner and install again. Then `printf '{ "dns": ["1.1.1.1", "9.9.9.9"] }\n' > ~/.config/docker/daemon.json`, `systemctl --user restart docker`, and `echo 'export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock' >> ~/.bashrc`. `docker info --format '{{.SecurityOptions}}'` shows `name=rootless`, and `cat /sys/fs/cgroup/user.slice/user-<uid>.slice/user@<uid>.service/cgroup.controllers` lists `cpu memory pids`.
5. The nftables backstop, with the account's uid and in a unit of its own. Don't enable `nftables.service`: its default config starts with `flush ruleset`, which also wipes Docker's rules.
   ```
   sed "s/10001/$(id -u factory-exec)/g" host/isolation/nftables.conf | sudo tee /etc/factory-exec.nft >/dev/null
   sudo nft -c -f /etc/factory-exec.nft
   ```
   and `/etc/systemd/system/factory-exec-nft.service`:
   ```
   [Unit]
   Description=Firewall backstop for the factory-exec account: no loopback, LAN or tailnet
   Before=user@<uid>.service network-pre.target
   Wants=network-pre.target

   [Service]
   Type=oneshot
   RemainAfterExit=yes
   ExecStartPre=-/usr/sbin/nft delete table inet factory_exec
   ExecStart=/usr/sbin/nft -f /etc/factory-exec.nft
   ExecStop=/usr/sbin/nft delete table inet factory_exec

   [Install]
   WantedBy=multi-user.target
   ```
   then `sudo systemctl daemon-reload && sudo systemctl enable --now factory-exec-nft.service`. `grep nameserver /etc/resolv.conf` must say `127.0.0.53`, the one address the backstop lets the account ask; another resolver needs its own line in the file. As `factory-exec`, `docker run --rm alpine nslookup github.com` resolves, and a `wget` from a container to the host's LAN address on :8600 times out.
6. As `factory-exec`, clone this repo. Run `host/factory-isolation-trial capture`, log in to Codex from a container on the agent network with `HTTPS_PROXY` set, stop the capture and compare the hostnames it prints with the `provider-codex` group in `host/isolation/egress-allowlist`. Fix the list if the login uses other hosts.
7. Run `host/factory-isolation-trial run` as `factory-exec`. The first run builds the image for some minutes before printing more. It prints `PILOT UNBLOCKED` only if every line is PASS.
8. Post only the check names with PASS/FAIL on the Stage 1 issue. Any FAIL: the pilot stays blocked and you open a VM-reassessment issue.

Rollback: `docker system prune -af` as `factory-exec`, `sudo systemctl disable --now factory-exec-nft.service`, remove the slice drop-in, and disable lingering. Nothing else on the host changes.

## factory-run: one scoped implementation (Stage 2)

`host/factory-run` holds the guards the executor calls around one implementation. Minting stays outside the agent (the app key never enters the container); the agent holds only the token.

- **Token.** `token_request` asks for one repository, one execution id and one role, for at most an hour (default 30 min). The `implementation` role is `contents`, `issues`, `pull_requests` write and `actions`, `checks` read: never workflows or administration, and nothing that merges. A repository not in `~/.config/factory-relay/run-targets` (one `owner/name` per line) is refused, and so is a minted token that is wider, longer or covers more repos than asked.
- **Push.** `publish` pushes only `agent/<n>`, never forced, never the default branch, and refuses a branch that changes `.github/workflows/`.
- **Record.** `new_record` keeps the original assignment beside the provider and model that actually ran, plus rules, tools, effort, attempts, validation and times. Token counts and the estimated quota impact are separate fields; infrastructure faults don't spend an agent attempt.
- **Checkpoint.** `write_checkpoint` saves objectives, constraints, decisions, completed and remaining work, files, commits, checks and problems as numbered owner-only JSON, independent of vendor sessions. `retain_workspace` records the terminal state and time (a workspace expires 7 days later); `sweep` deletes only those, never an active, unmarked or held one.

Records and checkpoints are private state on the host and never go to a public tracker. `scripts/check` runs `factory-run selftest` (fixtures and a local bare repo, no network). The disposable-repository trial with a live minted token is an Owner step.

## factory-mint: tokens for the executor (Stage 2)

`host/factory-mint` keeps the GitHub App key out of the executor's account. The server runs as the Owner, one connection at a time through `factory-mint.socket` (`/run/factory-mint/mint.sock`, group `factory-exec`, mode 0660), and mints only what its own copy of the rules allows, whatever the request says. That means the kernel-reported peer uid must be `factory-exec`'s, the repository must be in the Owner's `run-targets`, the role must come from `factory-run`'s ROLES (never workflows or administration), and the token lives at most an hour and covers one repository. Each request appends one owner-only line to `~/.local/state/factory-mint/audit.jsonl`: time, peer uid, execution, repository, role and outcome, never a token. `factory-execute` runs `host/factory-mint` with no arguments as its default minter. `scripts/check` runs `factory-mint selftest` (no network, no key).

### Owner setup (once)

1. The sandbox: create a private `jprevc/factory-sandbox` with a README, and add it to the factory App's installation (GitHub → Settings → Applications → the App → Configure → Repository access).
2. The targets, in both accounts (the server's copy decides; the executor's only lets it refuse early):
   ```
   printf 'jprevc/factory-sandbox\njprevc/lead-finder\n' > ~/.config/factory-relay/run-targets && chmod 600 ~/.config/factory-relay/run-targets
   ```
   and the same as `factory-exec`, after `mkdir -p ~/.config/factory-relay`.
3. `mkdir -p ~/.local/state/factory-mint && chmod 700 ~/.local/state/factory-mint`.
4. Install the units with your name and checkout:
   ```
   sed "s|OWNER|$USER|g" host/systemd/system/factory-mint@.service | sudo tee /etc/systemd/system/factory-mint@.service >/dev/null
   sudo cp host/systemd/system/factory-mint.socket /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now factory-mint.socket
   ls -l /run/factory-mint/mint.sock    # srw-rw---- root factory-exec
   ```
   If your checkout isn't `~/Documents/git/software-factory`, fix `ExecStart` and `ReadWritePaths` in the installed unit.
5. The live mint, as `factory-exec` from its clone. It prints the grant's scope and checks the token against the sandbox and against a repository outside the targets, without ever printing the token:
   ```
   G=$(host/factory-run request jprevc/factory-sandbox sandbox-1 | host/factory-mint) && echo "$G" | python3 -c 'import json,sys; g=json.load(sys.stdin); print(g["expires_at"], [r["full_name"] for r in g["repositories"]], sorted(g["permissions"]))'
   T=$(echo "$G" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
   curl -s -o /dev/null -w 'sandbox %{http_code}\n' -H "Authorization: Bearer $T" https://api.github.com/repos/jprevc/factory-sandbox
   curl -s -o /dev/null -w 'pursegraph %{http_code}\n' -H "Authorization: Bearer $T" https://api.github.com/repos/jprevc/pursegraph/collaborators
   unset G T
   ```
   Expect one repository, the `implementation` permissions plus `metadata`, `sandbox 200`, and `pursegraph 403` or `404`. Then ask the server directly for a repository outside the targets, which skips the executor's own early refusal:
   ```
   printf '{"repository":"jprevc/pursegraph","repositories":["pursegraph"],"execution":"x","role":"implementation","permissions":{"contents":"read"},"expires_at":"%s"}' "$(date -u -d '+30 min' +%FT%TZ)" | host/factory-mint
   ```
   It must print `factory-mint: repository is not an authorized target` and exit 1. Both requests are in your audit file.

Rollback: `sudo systemctl disable --now factory-mint.socket`, and remove the two units. The key never left your account.

## Stage 2 pilot: one claimed implementation end to end

`host/factory-execute run REPO ISSUE` (as `factory-exec`) runs one Owner issue from claim to a reviewed PR. `scripts/check` runs `factory-execute selftest` (CLI, GitHub and docker stubbed, a local bare repo as the remote). The live pilot is the Owner's step (#299).

No container ever holds a GitHub token. Every GitHub read and write is the executor's, with a token from `factory-mint`:

1. Refuses a repo outside run-targets, or one with no check command, then refuses while a hosted `triage (<n>)` or `implement (<n>)` job is queued or running (an unreadable run list counts as running). Then it takes the local claim and labels the issue `agent-working` and `local-executor`. The second label stays: the hosted router skips the issue from then on, so its comments start no hosted triage or implement, and one system owns it.
2. Clones the repo into a private, host-owned copy and writes `issue.md` for the agent with only your comments and the factory's.
3. Runs Claude in the common image on the agent network, behind the egress proxy, with `CLAUDE_CODE_OAUTH_TOKEN` as its only secret. The skill's "Local executor" mode commits and writes the PR title and body, or the issue comment, to files. The commits come out as a git bundle made in a container. Neither the repo's code nor the agent's git ever runs on the host.
4. Runs the repo's offline check (`checks.json`) on the agent's last commit, in a fresh container with no network. If it fails, the run ends stuck: no PR, the branch pushed for you, and the issue told without the output (that stays in `check.log`).
5. Pushes `agent/<n>` once, opens the PR once with the agent's title and body (`Closes #n` is added unless the body says `Part of #n`), posts the comment once and moves the labels as the hosted run does. A branch that changes `.github/workflows/` is not published.
6. Runs Codex (`codex exec`) on a read-only mount of a clean checkout of the pushed commit, and posts its findings on the PR. Codex's own sandbox can't start inside the hardened container, so it is off; the read-only mount, read-only root and allow-listed network are the sandbox. Before it runs, the executor writes `review.md` (repository, PR, the exact head and base in the checkout, the linked issue as the implementer saw it, so only the owner's and the factory's words, and the PR's own title and body fenced as untrusted) and mounts it read-only at `/context`. The reviewer's container also holds a read-only GitHub token of its own (the `implementation-read` role, execution id `<id>-review-read`, never the publishing token), so Codex may investigate linked issues, related PRs and earlier decisions with `gh api --method GET`; Codex's default of hiding variables named like a token is switched off for that. It gets no author transcript and no Board content. The PR's head is checked against the reviewed commit before the review and again before the comment; a moved head records the review `absent`. When the context couldn't be built in full (no linked issue, the issue or PR unreadable, the token refused), the limit is written into `review.md` and the PR comment says `Not verified:` with it; the review never claims a check it couldn't make. A reviewer that says it couldn't read the change counts as no review. **Live checks still pending (Owner step on the host):** that the Codex image's `gh` reads with the token in its environment inside `codex exec`, and that a write attempt returns 403. The command reports the PR URL and review result. Stewardship runs separately. When `FACTORY_LOCAL_ROUTES` includes `steward`, use the local steward or its poll for follow-up work. Otherwise the hosted router handles it. If the review can't run, it's recorded `absent` and the run stops with "Owner action required: review this PR interactively"; record those Owner minutes privately.

Everything private stays under `~/.local/state/factory-execute/<repo>/issue-<n>/`: the record, checkpoints, `implement.log` (the last 200 lines of the CLI's output), `check.log` and `review.json`.

When the run ends needs-info, answer the questions on the issue, then rerun the same command: once you have commented after the factory's question, it starts a fresh attempt (at most three in all). Without your answer, a rerun changes nothing.

After a restart, rerun the same command. To prove it live, run once with `FACTORY_EXECUTE_STOP_AFTER=push`: the executor exits right after the push lands, before it records it, as if the host died there. Then rerun without it. The implementation and the check aren't run again, `factory-recover` checks the remote and reuses a push that landed, and the PR and the comments are looked for before they're made.

Containers run as uid 10001 with every capability dropped, a read-only root, `no-new-privileges` and these bounds: `FACTORY_EXECUTE_CPUS`, `_MEMORY`, `_PIDS`, `_WALL` (2, 3g, 512, 3600 s). They run one at a time, so the account's 4G cap holds. The workspace is a bind mount, so its size is bounded by the disk, not by a tmpfs as in the trial.

### Triage: `host/factory-execute triage REPO ISSUE`

Runs `factory-triage-issue` on bosgame the way `run` runs implementation: the same minter, claim lease, pristine clone, `RealBox` and egress proxy, and no GitHub token in the container. Run it as `factory-exec`. Private state is `~/.local/state/factory-execute/<repo>/triage-<n>/`.

1. Refuses a repo outside run-targets, an issue neither you nor the factory's app opened (its body would reach the agent), a claimed issue, and any issue with a hosted `triage (<n>)` or `implement (<n>)` job active.
2. Writes `$FACTORY_TRIAGE` for the agent: `issue.md` (the issue and only your comments and the factory's; every other comment is one line with no text) and `history/` (your issues, and PRs by you or the factory's app). It is rebuilt on every attempt, so a rerun never carries anything over. The agent ends with `FACTORY_RESULT: ready|large|needs-info|grill|close` and writes `comment.md` (and `blocked-by`, and with a clear split `split/<name>.md`) next to them.
3. Posts `comment.md` once, with a hidden marker, and sets the labels the hosted triage sets: claiming adds `agent-working` and clears the earlier verdict's labels; the end removes `agent-working` and `needs-triage` and adds `ready-for-agent` (`ready`), `ready-for-human` (`large`, `close`, or no result), `needs-info` or `needs-grilling` (`grill`, created if missing). A verdict with no comment counts as no result.
4. With `ready` or `large` it pushes the red test on `agent/<n>` once (the agent's commits come out as a bundle, as in `run`) and links `blocked-by` issues, the open ones only, as GitHub's "blocked by" before the label. With `large` and `split/<name>.md` files (a `# Title`, an optional `blocked-by: <name>`, then a brief) it files each piece once as a sub-issue of the triaged issue, authored by the factory's app, links the blocked-by edges, then labels the pieces `ready-for-agent`; a rerun finds them by a hidden marker in each body. The parent stays open as the tracker. Other results publish nothing.
5. `ready` in a repo listed in `~/.config/factory-relay/local-implement` (`FACTORY_EXECUTE_LOCAL_IMPLEMENT`, one `owner/name` per line) also adds `local-executor`, so the hosted router leaves the issue alone. With implementation cut over, the signed wake or timer picks it up. During manual trials use `factory-execute run`. Elsewhere the hosted router picks up `ready-for-agent`.

Rerun the same command after a crash: it finds the posted comment, the pushed branch, the links and the labels and does nothing twice, without running the agent again. A finished triage does nothing on a rerun until you comment after its verdict: then it starts a fresh attempt, with its own comment. A reply to a `needs-info` or `grill` verdict also reaches the hosted router, since only `ready` in a local repo carries `local-executor`; run the command rather than wait for it.

### The Board's incidents, run locally (#515)

`factory-execute poll incidents` runs the Board's `route`, `triage` and `implement` jobs (`.github/workflows/board.yml`) on the host. It has an opt-in of its own, so no `FACTORY_LOCAL_ROUTES` entry, `board` or `sweep` cutover record, or rollout state can start or stop it: `~/.config/factory-relay/board-incidents` (`FACTORY_EXECUTE_BOARD_INCIDENTS`) lists the private Boards, one `owner/name` per line, and each must also be authorized in `board-targets` (below), apart from `run-targets`, which lists only the Board's apps' repos. A missing or empty file runs nothing. `factory-execute-poll@incidents.timer` (in `units.manifest`) ticks every 10 minutes.

**The private Board's accounts (`board-targets`).** The Board is deliberately not in `run-targets`: that file is the app inventory, which rollout, learning and the Sweeps read, so listing the Board there would feed private Board work into them. The Owner authorizes it instead in `~/.config/factory-relay/board-targets` (`FACTORY_BOARD_TARGETS`, one `owner/name` per line), in **both** the Owner's account (the mint reads it) and `factory-exec`'s (the executor reads it). It enables the `board` role (`factory-run` `ROLES`): `issues` write, `contents` and `actions` read, which is what an incident and a security finding do on the Board (comments and labels, `apps.json`, the run list) and nothing that pushes or merges. Only a listed Board can ask for that role, and a listed Board is refused the `implementation` role even if it also appears in `run-targets`, so no app job can hold a Board token. The app repos of an incident, and the swept repo, still take the `implementation` role from `run-targets` as before. The mint enforces this on the Owner's side, whatever the executor asks. `factory-execute optins` prints what the executor's own account opts in (Board names and the outcome file's path, nothing else); the dashboard asks it with `FACTORY_EXECUTE_COMMAND` instead of reading its own home, and finds the outcome file the executor reports (`/var/lib/factory-outcomes/outcomes.jsonl` when it can write there), so `manage.py roles` and the Now list show what the executor really reads, whichever account the dashboard runs as.

**Cutover without replay.** Run `factory-execute baseline incidents` (as `factory-exec`) after the opt-in and `board-targets` are in place and **before the timer starts**: it marks every open incident's current trigger as answered and runs nothing, so the first poll does not repeat what the hosted jobs already did. An incident a hosted run still holds is marked too. A trigger that arrives afterwards has a new id and runs once. Rollback is the reverse of `docs/private-roles-cutover.md`: stop the timer and remove the Board from `board-incidents`; keep `board-targets` (it grants nothing without an opt-in) or remove it to withdraw the `board` role from the mint at once. Run `baseline incidents` again before any later cutover, since the hosted jobs handled whatever came in between.

- **Triggers**, as the hosted router had them: an `incident` label that is the latest event (not while `ready-for-human`), or the Owner's latest comment that is more than a `factory:` note. Incidents from anyone but the Owner or the factory's app, with `wontfix`, or already `agent-working`, are skipped. Only the latest trigger counts; a stranger's comment is never one.
- **A comment** points at the open fix PR when one exists on `agent/incident-<n>` in any of the app's repos (and runs nothing); else on a `needs-info` incident it removes the label and runs implement; else it removes `ready-for-human` and runs triage. A label runs triage. A triage that finds a `fix` with its red test pushed goes straight on to implement, as the hosted jobs do.
- **Checkout and handoff**: every repo of the app (`app:<name>`, and `apps.json` on the Board when it lists more) is cloned on `agent/incident-<n>` (continuing the red test an earlier run pushed), the first in the workspace and the others under `.factory/<name>`, with `repos.md`, `issue.md` (the Owner's and the factory's comments only) and the filtered `history/` of #511 and #502. The agent runs in the sandbox with `FACTORY_BOARD` and `FACTORY_LOCAL=1`, no GitHub token and no push. Each repo's commits come out as a bundle, fetched into a clean clone, and only that clone is pushed (never a workflow change) and opened as a PR with the board link. The agent's `comment.md` goes on the Board issue with the PR links.
- **Duplicate delivery**: a marker per incident (`incident-tried/` in the state directory) holds the last trigger that was started, written before the run. The same trigger on the next tick, or from a second poller, never runs twice; a refused or crashed run isn't retried by itself. A new Owner comment or a re-added label is a new trigger. A hosted job on the incident (or a hosted Board `route` job) makes the run wait, with nothing marked.
- **Recovery**: a run whose process died leaves `agent-working` and a `running` marker with a dead pid. The next tick releases the claim and the lease, removes the label and tells the Owner to comment to run it again. A claim without such a marker is a hosted job's and is left alone.
- **Fix PRs**: they sit on `agent/incident-<n>` in the app repo. The pointer comment says to comment on the PR, but the local steward takes `agent/<n>` branches only (`run.BRANCH_RE`), so on a repo whose `steward` route is local an incident PR is not stewarded until the steward learns that branch (a follow-up of the migration).
- **Rollback**: delete the Board's line (or the file), or `systemctl --user disable --now factory-execute-poll@incidents.timer`. The hosted jobs need no change: they never stopped.
- **Hosted workflow**: `board.yml`'s `route` job skips an incident the host owns once the Board's `FACTORY_LOCAL_ROUTES` lists `incident` (the Owner's gate patch, `docs/agents/retired-workflows.md`). Cut over in the order of `docs/private-roles-cutover.md`; before the gate is applied the executor's own guards are the `agent-working` label and the wait on a hosted job.

Audit and retro keep running through the `board` cutover (`local_audits`), unchanged.

### Onboard a hosted repository

Use `host/factory-onboard` for one Owner-controlled repository with the standard factory caller and no existing local setup. It transfers stewardship, implementation and triage together. For a partially transferred repository use the per-route steps below.

Preview from a checkout with the Owner's authenticated `gh`. This reads GitHub and leaves both accounts and the repository unchanged.

```sh
host/factory-onboard OWNER/REPO
```

Check the proposed command against the project's CI. Detection recognizes a limited set of single-line `uv run` steps in a locked Python project with one main, ci or check workflow. It skips standard Python installation and sync steps. It cannot infer custom dependencies, services, matrix settings or every YAML construct. Supply the complete offline command with `--checks 'uv run pytest && uv run ruff check .'` when needed. Use only a command you have reviewed. Keep secrets out of it.

Some PR workflows get a split proposal. The preview lists the offline command and work left to GitHub. Dependency refresh workflows use the frozen lock locally. Web group projects get Ruff only, PostgreSQL projects using `scripts/check` get Ruff and mypy, and skills with on-demand Ruff and pytest get Python syntax checks only. These suggestions use workflow text and cannot verify triggers, permissions, job conditions or branch protection. Inspect the PR workflow and confirm the suggested tools are in the default environment.

Use `host/factory-onboard OWNER/REPO --apply --split-checks` to accept a split proposal, including on retries. The offline baseline must pass before transfer. The same offline command gates implementation and steward pushes. No setup script, service or network access is added to the check container. GitHub CI stays unchanged. The Owner must confirm full CI passed on the current PR revision before merging. Missing or skipped required jobs need investigation. This command does not enforce merge protection.


**Before the first transfer** install the minter, receiver, failure reporter and executor on the host. Complete the isolation trial and provider logins. Enable the three wake paths and poll timers as described below. The deploy keeps the executor's and the Owner's installed `factory-execute` in sync. Ensure the App installation covers the repository and review pending issues and PRs. Applying can start eligible work immediately.

Run as the Owner on the host with the standard account paths. The command uses sudo to launch a temporary service as `factory-exec` in its existing user session. It sends the helper and the plan through that boundary. The Owner keeps the GitHub administration session and the App key.

```sh
host/factory-onboard OWNER/REPO --apply
```

1. Check the caller and current routing, shared systemd units, executor version, recorded isolation results, rootless Docker and local configuration.
2. Add the target to both accounts and save its check command. Under the executor lock, mint a scoped token, clone the default branch and compare its tree with the plan computed at apply time. Build the usual image and run the checks offline. No model is invoked during this check. On failure inspect `~/.local/state/factory-execute/onboard-OWNER__REPO.log` as the executor. A failed initial baseline withdraws the new Owner mint permission.
3. Enable signed notifications for this repository and restart the receiver. Set and verify `FACTORY_LOCAL_ROUTES` before local cutover. Drain, reconcile and replay each route using the existing executor. Verify each cutover record.
4. Test an eligible GitHub event and verify one dispatch in the executor journal. Record latency privately. The command does not create test issues or verify a live webhook delivery.

The Owner's private plan lives under `~/.local/state/factory-onboard/`. Repeating a completed apply verifies configuration without replaying work. If interrupted, inspect the reported step and retry with the saved plan. Retrying `--apply` repairs an older plan that recorded a commit ID if that exact commit is still the default branch head. A changed tree or check command during an incomplete transfer calls for rollback and a fresh plan. Incomplete cutovers can leave hosted routes paused. There is no automatic failover.

```sh
host/factory-onboard OWNER/REPO --rollback
```

Rollback is limited to transfers with a saved plan. It stops local routes in reverse order before restoring hosted routing. It removes this repository's added configuration and keeps the shared services running. Review any reported pending feedback and open `local-executor` issues. Those labels still exclude hosted execution. Reconcile prior effects before removing labels or retriggering work. Rollback preserves published changes and execution history.

### Cutting a route over: `host/factory-execute cutover OWNER/REPO ROUTE` (#394)

A route moves from the hosted router to this executor one repo at a time. A route is `implement` (the hosted `implement`, `implement-after-triage` and `unblocked` jobs), `triage` or `steward`. The repo variable `FACTORY_LOCAL_ROUTES` lists the routes that are local, comma-separated with no spaces (`triage,steward`): `.github/workflows/factory.yml` skips the jobs of a listed route in that repo. An issue labelled `local-executor` stays local whatever the variable says. There is no hosted fallback: while a route is listed, nothing but this executor does that work.

`cutover` drains, reconciles and replays, and prints one line for each:

- **drain:** waits (up to an hour) for the repo's hosted jobs of the route to finish. A job that never ends refuses the cutover and replays nothing.
- **reconcile:** lists what those jobs left mid-way and changes nothing: `agent-working` labels (with a half-posted triage verdict, or a PR already open), and `agent/<n>` branches with no PR. Decide each by hand.
- **replay:** runs each item waiting for the route once: issues labelled `needs-triage` (triage), unblocked `ready-for-agent` issues (implement), and open agent PRs with unanswered Owner feedback, current-head CI failure or a merge conflict (steward). Feedback a factory comment already answered is marked seen first, so the first round starts from what is open. An item that ran is never replayed: a second `cutover` replays nothing. One the executor refused (a claim, a hosted job) is reported and stays for the next run.

Private state is `~/.local/state/factory-execute/cutover/<repo>/<route>.json`.

**Steps, per route**

1. In the repo's Settings, Variables, set `FACTORY_LOCAL_ROUTES` (add the route to what is there). The repo is already in `run-targets` and `checks.json` (the prerequisites above).
2. As `factory-exec`: `host/factory-execute cutover OWNER/REPO ROUTE`. Read the reconcile lines and settle them.
3. Install the failure reporter and signed wake path below. Test the route with one real, eligible change. Verify one dispatch and the expected label or PR change. Repeat the delivery and check that no second round starts.
4. Keep the 10-minute poll timer enabled for reconciliation after missed deliveries or reboots. Check that `host/factory-execute poll ROUTE` finds no duplicate work.
5. **Rollback:** `host/factory-execute rollback OWNER/REPO ROUTE` stops both event and timer dispatch for the repo (disable the path and timer if no repo is left), then unset `FACTORY_LOCAL_ROUTES` or drop the route from it. The hosted router takes the route back at once. Owner feedback no local round consumed stays unconsumed, so the hosted steward answers it on its next event; `rollback` lists those PRs.

**By itself.** The dashboard's rollout (ADR 0028) does the steps above for every repo and route once the Owner turns it on in the Tasks tab, and rolls a route back on a failed, stuck or duplicated run. It uses `factory-execute release REPO N` to clear a stale `agent-working` label (only a plain one: nothing posted, no PR, not claimed locally). Each run's outcome is one line in `/var/lib/factory-outcomes/outcomes.jsonl` (`~/.local/state/factory-execute/outcomes.jsonl` before the bootstrap) (ids, route, ledger key, outcome, wake seconds; no text from GitHub), which the dashboard reads.

### Wake the executor on signed events

The Owner's receiver coalesces deliveries into one empty file per repo and route. Issue activity wakes triage and implementation. An Owner reply after the current local question can resume a `needs-info` attempt. PRs, reviews, inline comments, completed workflows and default branch pushes wake stewardship. A closed PR also wakes implementation to check blockers. The executor discards hints for routes without a local cutover record. **Implementation needs its own cutover** even when triage adds `local-executor`.

As the Owner, check the App subscriptions above, then run `host/factory-bootstrap` once (see [Host units](#host-units-and-the-bootstrap)). It creates the volatile queues; the root-owned parent keeps the account boundary fixed across reboots.

Set `FACTORY_PING_WAKE_REPOS=OWNER/REPO` in the Owner's `~/.config/factory-relay/host.env` (comma-separated for multiple repos, empty by default). Run `systemctl --user restart factory-ping.service`. A queue write failure returns 503 and leaves the dashboard spool intact.

The wake path and poll timer of every route are installed and enabled by the deploy. As `factory-exec`, check them and follow the journal:

```sh
route=triage
systemctl --user is-active factory-execute-wake@$route.path factory-execute-poll@$route.timer
journalctl --user -fu factory-execute-wake@$route.service
```

The service waits two seconds to batch bursts. Manual runs, events and timers share one execution slot. The service removes hints before reading GitHub so arrivals during a run trigger another pass. A busy executor can delay dispatch. Compare the GitHub event timestamp with the journal dispatch timestamp for end-to-end pickup. The logged wake-to-dispatch interval starts at the first queued hint and includes queueing and GitHub checks. Keep measurements private. If a wake is missed, check the App delivery, receiver journal, path status and cutover record.

**Escalation.** A local route reaches the Owner the way a hosted one does: a steward round that escalates posts one comment naming the Owner and labels the PR `ready-for-human`, which is what puts it in the dashboard's inbox; a stuck round or a failed triage leaves `ready-for-human` too. When systemd marks a poll service failed, the executor reports its route to the Owner. Install the failure reporter below before enabling timers.

### Host units and the bootstrap

`host/units.manifest` is the one list of systemd user units the deploy keeps installed, one line each: `<account> <unit> <enabled|installed>`, where the account is `owner` or `exec` (`factory-exec`). `deploy-factory-host` runs after a green merge that an owner-merged PR produced (the same `factory-autodeploy` gate as every other deploy; a commit the Owner didn't merge changes nothing). From that commit it installs the listed units whose content differs, runs `daemon-reload`, runs `systemctl --user enable --now` on the `enabled` ones and restarts a changed timer or path. A unit deleted from the manifest is disabled, stopped and removed on the next deploy. Units that were never listed are left alone. It covers the wake path and poll timer of `triage`, `steward` and `implement`, and the failure reporter. A route with no cutover record keeps polling harmlessly: the executor discards its work.

To add a host service, add its file to `host/systemd/` and a line to the manifest. There is no install step.

`host/factory-bootstrap` is the one step that needs root, and the last manual host step. Run it as the Owner from the checkout, again whenever it reports a change is needed (`--dry-run` shows it). It prints each file it changed and says so when there is nothing to do:

- `/etc/tmpfiles.d/factory-wake.conf`, and the queues under `/run/factory-wake`;
- `/usr/local/libexec/factory-install-units`, a root-owned copy of the helper (`factory-exec` cannot read the Owner's home);
- `/etc/sudoers.d/factory-deploy`: one line that lets the Owner run that helper as `factory-exec` without a password, validated with `visudo` first;
- the poll-failure socket and receiver in `/etc/systemd/system`, enabled;
- the bridge the dashboard's scheduler uses to run `factory-execute` as `factory-exec`:
  - `/usr/local/libexec/factory-exec-run` (root-owned) and its lines in `/etc/sudoers.d/factory-deploy`: exactly `worker`, `optins`, `cutover *`, `rollback *`, `poll *`, `wake *` and `release *`. The script checks every argument against a fixed pattern (repo, route, issue number) and runs `factory-execute` with a clean environment. Only `FACTORY_TASK_ID`, `_REPO` and `_NUMBER` pass from the Owner, through `env_keep`, and the script checks them too;
  - `/var/lib/factory-outcomes` (mode 2750, `factory-exec:<your group>`): `factory-execute` writes `outcomes.jsonl` there when it can, so the dashboard reads the outcome lines and nothing else of that account's home. Lines written earlier to `~/.local/state/factory-execute/outcomes.jsonl` are not moved;
  - `factory-scheduler-report.socket` (`/run/factory-scheduler-report/report.sock`, group `factory-exec`, mode 0660) and its receiver `factory-scheduler-report --receive`, which runs as the Owner. The worker sends one JSON report (`heartbeat`, `progress`, `complete` or `fail`, a task id and bounded text) and gets `+` only when `manage.py scheduler` applied it. The receiver checks the peer uid, so `factory-exec` never reaches the Owner's home or database, and a report nobody applied raises in the worker: a run that didn't finish is never an empty success.

Until it has run, a deploy installs the Owner's units, warns that `factory-exec`'s were not installed, and succeeds.

### Poll failure notifications

The executor sends one of `triage`, `implement` or `steward` over a dedicated Unix socket. The Owner service checks the peer uid, builds the unit name and points the Owner to the executor journal. The executor keeps its logs private. Only the Owner needs the Board configuration, GitHub credentials and ntfy helper. The regular incident fingerprint and daily limit apply. Repeated failures of a route share an incident fingerprint and ntfy reminds after six hours by default.

**Owner account on the host.** `host/factory-bootstrap` installs the system socket and its per-connection receiver (with your user and home) and enables it. Run it again after the Owner or the home directory changes. Check that the existing `factory-host` entry in `~/.config/factory-relay/apps.json` points to the right repository, and that these are present:

```bash
test -x ~/.local/bin/factory-failed && test -x ~/.local/bin/factory-github-token &&
  test -x ~/.local/bin/notify-ntfy.sh && test -r ~/.config/factory-relay/apps.json &&
  systemctl is-active factory-poll-failure.socket && echo "Owner helpers present"
```

**Executor account.** The deploy installs the reporter template and the poll units; nothing is run by hand except the check. The deploy also keeps `~/.local/bin/factory-execute` and `factory-failed` at the vetted commit (`exec-bin` lines in `host/units.manifest`): the commit's `host/` and what the executor loads by path go to `~/.local/share/factory-host/<sha>`, `current` and the two command links move by rename, so a run in progress finishes on its own copy and the three newest trees stay. `factory-exec` keeps no checkout for this; `host/factory-bootstrap` once more after this change installs the helper that does it (the deploy says so while the old one is in place).

```bash
test -w /run/factory-poll-failure/report.sock && echo "Socket accessible"
systemctl --user show factory-execute-poll@triage.service -p OnFailure
```

Expect `OnFailure=factory-poll-failed@triage.service`. The checks above send no alert. `scripts/check` exercises both ends with a temporary socket and stubbed delivery. Starting the reporter directly sends a **real** incident and notification. For a failed poll, inspect `journalctl --user -u factory-execute-poll@triage.service -u factory-poll-failed@triage.service` as the executor and `sudo journalctl -u 'factory-poll-failure@*.service'` as the Owner, substituting the affected route. If the receiver cannot acknowledge delivery, the reporter fails visibly. There is no background retry queue. A later failure retries any unsuccessful delivery.

### Read-only GitHub access for implementers (#495, #498)

Rollout, once, as `factory-exec` after pulling this change (the warm-host transition from #497):

1. The next run replaces `factory-exec-proxy` (its label is out of date) and removes `factory-exec-proxy-api` and `factory-exec-agents-api`. To do it now: `docker rm -f factory-exec-proxy factory-exec-proxy-api` and `docker network rm factory-exec-agents factory-exec-agents-api`.
2. `host/factory-execute read-check OWNER/NAME` for a target in run-targets. It mints the read token, then from a container on the one network reads issues, PRs and search (expect `200`) and tries three writes on item 0, which never exists, so nothing changes (expect `403` each: a token that could write would see `404`). Then it starts Claude with the production invocation, settings and tools, and has it run the same three reads through `gh`, printing `agent-issues ok`, `agent-pulls ok` and `agent-search ok`. It ends `read-check ok` and prints status codes, counts and the expiry only. This is the check that the tool policy lets `gh` through: the shell probe alone bypasses it.
3. Rerun `host/factory-isolation-trial run` (it checks `api.github.com` through the one proxy and that other hosts stay denied) and rebuild the image, since the skill changed.

Not yet run live, at the time of writing: steps 2 and 3, which stay with #495. The fixtures in `scripts/check` cover the grant and its refusals, the token's separation from the publishing one, which roles may run `gh`, the skill's `--method GET` examples and the proxy label.

### Owner prerequisites (#361)

1. The Stage 1 trial printed `PILOT UNBLOCKED` on the current image. Rerun `host/factory-isolation-trial run` after pulling a change to `host/isolation/` or to the skills: the executor uses the last image the trial built.
2. The repo is listed in `~/.config/factory-relay/run-targets`, both yours (the minter reads it) and `factory-exec`'s.
3. `factory-mint` is installed and its live mint passed (see above). `factory-execute` uses `host/factory-mint` by default; `FACTORY_EXECUTE_MINTER` overrides it.
4. As `factory-exec`, `~/.config/factory-relay/checks.json` maps each target to its offline check, run with `sh -c` in the repo's root:
   ```json
   {"jprevc/factory-sandbox": "test -s README.md",
    "jprevc/lead-finder": "uv run pytest && uv run ruff check . && uv run mypy . && uv run pylint lead_finder tests"}
   ```
5. As `factory-exec`, `~/.config/factory-relay/claude-token` holds a token from `claude setup-token` (run it anywhere you're logged in to Claude), mode 600.
6. As `factory-exec`, `host/factory-execute codex-login` logs Codex in for the reviewer through the egress proxy. Its login lives in `~/.codex` (`FACTORY_EXECUTE_CODEX_HOME`), owned by the container's user.

### Starting the pilot

1. Stage 1 is `jprevc/factory-sandbox`; `jprevc/lead-finder` comes once it passes. Pick a small issue. Do not give it `ready-for-agent`, and don't comment on it while the local claim is held.
2. As `factory-exec`: `host/factory-execute run jprevc/factory-sandbox <n>`.
3. Read the PR and the review; merge or close it yourself. Nothing here merges.

### Rollback

Roll back on any of: a second push or PR for one issue, a hosted run and the local claim active together, a token wider than the `implementation` role, or any Stage 1 check turning FAIL. Then stop the command, remove the claim file in `~/.local/state/factory-execute/claims/`, `docker rm -f factory-exec-proxy && docker system prune -af` as `factory-exec`, and carry on with the hosted workflow, which was never disabled.

### Where measurements stay

Records, checkpoints, review records and Owner minutes stay under `~/.local/state/factory-execute/` (mode 0600/0700), and are never put on a tracker. On the tracker, post only gate names with PASS/FAIL.

## factory-retention: expiring temporary artifacts (Stage 7)

`factory-retention sweep` (nightly, `factory-retention.timer`) deletes detailed logs after 30 days, workspaces 7 days after their run turned terminal and temporary diagnostic files after 14 days. Change a period with `FACTORY_RETENTION_LOG_DAYS`, `_WORKSPACE_DAYS` or `_DIAGNOSTIC_DAYS`; the directories are `FACTORY_RETENTION_LOGS`, `_WORKSPACES` and `_DIAGNOSTICS` (default `~/.local/state/factory/{logs,workspaces,diagnostics}`). Full transcripts are off (`FACTORY_RETENTION_TRANSCRIPTS=on` to keep them).

- **Holds.** `factory-retention hold NAME` keeps one workspace, log or diagnostic for an active investigation until `release NAME`. Active and unmarked workspaces are never deleted.
- **Kept indefinitely.** Sanitized structured history, handoffs, audit, learning, evaluation and aggregates live outside those three directories and never expire; a target named for one of them is refused.
- **After a restore.** Holds and workspace markers come back with the backup. While a `RESTORED-UNRECONCILED` marker sits beside the state or a target directory, a sweep deletes nothing and says so in `factory-retention status`.
- **Failures.** A failed deletion makes the sweep exit non-zero, so `OnFailure=` files the incident. Output and `last-sweep.json` carry counts and error kinds, never names or content.
- **Backups.** `factory-backup` refuses a settings file other users can read, and writes the encrypted backup owner-only before upload.

`scripts/check` runs `factory-retention selftest`. Enable with `systemctl --user enable --now factory-retention.timer` after linking `host/factory-retention` into `~/.local/bin/`. Rollback: disable the timer; nothing else depends on it.

## factory-publish: workflow changes, published only after exact Owner approval (Stage 2)

Agent tokens cannot write `.github/workflows/` (`factory-run` refuses the push). An agent prepares and validates the workflow change locally on `agent/<n>`; `host/factory-publish` is the separate trusted step that publishes it.

- **Review.** `factory-publish show WORKDIR REPO agent/<n>` prints the whole diff against the default branch's merge base and its SHA-256 digest.
- **Approval.** `factory-publish approve …` (the Owner, with the key in `~/.config/factory-relay/publish-key`, never in the agent's container) signs an approval bound to the repository, the target branch, the base and head commits and the diff digest, with a one-hour expiry. Any change of content or commit invalidates it.
- **One click on the dashboard.** For the factory repo the Owner approves on the dashboard instead: `/retirement/approve` (linked from the Now entry) runs this script's own `describe` on the prepared checkout (`FACTORY_PUBLISH_WORKDIR`, default `~/.local/state/factory-relay/publish/software-factory`; missing means no button) and shows the repository, target, base, head, workflow files, digest and full patch. **Approve and publish** posts the digest and head it showed; the dashboard re-runs `describe`, refuses with nothing signed or pushed if either differs, and otherwise calls this script's `approve` (approver: the Owner's Tailscale login) and `publish` (target: the factory repo only). The CLI `approve` stays available. Boundary, decided by the Owner on 2026-12-21 (#441): the dashboard process may use the key (`FACTORY_PUBLISH_KEY`, default as here) and the push token (`FACTORY_PUBLISH_TOKEN`, else the file `FACTORY_PUBLISH_TOKEN_FILE` names, default `~/.config/factory-relay/publish-token`; unreadable or empty means refused with nothing signed), so the host needs no new variables, only on that explicit Owner POST, behind the Owner gate and the canonical-host Origin check, after the page showed the exact diff and digest; neither ever reaches a page, log or error message.
- **Publication.** `factory-publish publish WORKDIR REPO agent/<n> APPROVAL.json` verifies the signature, target list, expiry and single use, then pushes exactly the approved head, unforced, to `https://github.com/<repo>.git` (never the checkout's own `origin`, and with its hooks off), with `FACTORY_PUBLISH_TOKEN` (a credential only this step holds). Only `agent/<n>` is a target: the PR still needs independent review, CI and the Owner's merge. No approval, a bad one or a replay leaves the remote unchanged.
- **Audit.** Each attempt (denied, spent, published or failed) appends one owner-only line to `~/.local/state/factory-relay/publish-audit.jsonl`: identifiers and digests, never the diff or a token.

`scripts/check` runs `factory-publish selftest` against a local bare repo. The first live publication to a disposable repository is an Owner step.


## factory-recover

`host/factory-recover` decides what an interrupted implementation does next, from what survived: it checks each recorded write against the remote (reuse what landed, redo what never left, escalate anything ambiguous), renews an expired token in a fresh attempt, switches provider only for Automatic work, and keeps one finite whole-task budget (agent attempts, switches, resets). Infrastructure faults pause the run without charging an attempt; an ambiguous write or a spent budget stops it for the Owner, with the reason in the record's `stop`. `host/factory-recover selftest` runs the fixtures against a local bare repo; `scripts/check` runs it.

## factory-drill: the weekly recovery drill (Stage 8)

`factory-drill run` (weekly, `factory-drill.timer`, enabled by `host/units.manifest`, so a deploy installs it and nothing is left for the Owner) practises the runbook on disposable copies and prints PASS or FAIL per check:

1. **replay**: the executor is offline while events arrive, then back. Each waiting item runs once, a repeated event runs nothing, and the route stays cut over.
2. **restore**: the private records (the database with the migrated Board history, and the config directories) are backed up with `factory-backup`'s own code, encrypted to a throwaway key, restored into an empty directory, checked against the manifest and left marked `RESTORED-UNRECONCILED` and paused. The live database is only read; the copy lives in an owner-only temporary directory that is removed.
3. **pause**: on that copy, `manage.py drill` queues a Task and shows nothing starts while paused; the resume changes the copy only, and the live database is compared before and after.
4. **ambiguous**: an effect the remote cannot confirm (unknown, conflict or no answer) reaches the Owner as "Owner action required" and is neither reused nor redone (ADR 0021).
5. **rollback**: every hosted route job in `factory.yml` is held back by `FACTORY_LOCAL_ROUTES` and nothing hands a route back by itself; `factory-execute rollback` ends a route's polling; `deploy-factory-host` pinned to an older sha puts that revision back (a throwaway origin, stubbed `systemctl` and `sudo`).

A FAIL exits 1, so `factory-drill.service` (`OnFailure=factory-failed@%n.service`) files an incident and alerts, which is how it reaches the Owner's inbox. The result (check names and PASS/FAIL only) goes to `~/.local/state/factory-relay/drill.json`, which the dashboard reads into Status as **Recovery drill**. The drill runs against this host's records and a repository fixture, never a real repository. `host/factory-drill selftest` runs the same checks against fixtures, including a broken one; `scripts/check` runs it.

## factory-review: one independent advisory review (Stage 2)

`host/factory-review` prepares and records the single review an implementation gets before the Owner sees its PR.

- **Reviewer.** `choose_reviewer` takes every vendor that directly edited the artifact across all attempts (feedback alone is not authorship) and picks one outside them. Only when both wrote it may either review, and the record is marked shared. With no eligible reviewer the review waits. Supporting review always uses Automatic, so no Fixed preference is an input.
- **Clean workspace.** `clean_workspace` fetches exactly the recorded revision into an empty directory: no untracked files, session state or other branches.
- **Record.** `new_review` keeps the reviewer profile and the implementation effort for evaluation. A review that has not run is `absent`; a run with zero findings is `clean`. Each finding has a severity, rationale, disposition, response and correction.
- **Handoff.** `finish` refuses until every finding has a disposition, every accepted correction is on the branch, and the full check passed on the final revision. There is no repeat pass and nothing merges: only the Owner merges.
- **Owner view.** `render` shows authors, reviewer, counts, and per finding severity, rationale, response and correction, with rejections marked. Effort and tokens stay in the private record.

`scripts/check` runs `factory-review selftest` (fixtures and a local repo, no network).

## factory-steward: one local stewardship round (Stage 4)

`host/factory-steward` decides what a steward round does with a PR's feedback, CI and conflicts, and keeps it to one writer.

- **What counts.** `classify` keeps Owner comments as feedback. Third-party text, the factory's own replies, duplicate events, checks on a commit that is no longer the head and a repeated conflict are dropped with a reason. On a draft only Owner feedback acts: CI and conflicts wait. Owner notes starting `factory:` are kept apart as retrospective notes and never answered.
- **Replies and validation.** `reply_targets` gives one reply per thread. `validate` refuses a fix unless the check passed on the head being handed back. `check_action` refuses approve, merge, close and request changes: only the Owner merges.
- **Budget and escalation.** One task budget is shared by every round. After two unattended rounds in a row (no Owner feedback between them) the PR is escalated and waits for the Owner. Owner feedback resets the count; a spent budget stops everything.
- **One writer.** `claim` takes a per-PR lease shared with hosted stewardship; the second writer is refused until it is released or expires.

### `factory-execute steward OWNER/REPO PR`

Runs one local stewardship round on an open `agent/<n>` PR, as the `factory-exec` account, in the same container as `run`.

- **Input.** Only what `classify` lets through: the Owner's comments, reviews and inline comments, failing runs on the current head and a conflict. On a draft, only the Owner's feedback. The agent gets them as `round.json` (CI logs trimmed to 150 lines each); stale checks, duplicates, `factory:` notes and third-party text never reach it.
- **Output.** The agent commits in its workspace and writes `replies/<thread>.md` (one per thread) and an optional `comment.md`. Its commits come out as a bundle.
- **Checked, then written once.** The repo's offline check runs on a fresh clone of the new head, and `validate` refuses the push unless it passed on that exact commit. The executor then pushes `agent/<n>` (never forced, never a workflow), posts each reply on its thread and the optional comment. Each write carries a marker and a rerun after a crash finds the round on disk (`steward.json` in the PR's state directory) and does only what is missing: no second agent run, push, reply or charge.
- **Never.** Approve, merge, close or request changes (`ALLOWED_ACTIONS`). A stuck round or a failed check pushes nothing, comments with what happened and labels the PR `ready-for-human`.
- **Budget and escalation.** `FACTORY_EXECUTE_STEWARD_BUDGET` (USD, default 10) is shared by every round of the PR, charged from the CLI's reported cost. After two unattended rounds in a row the executor posts the escalation note mentioning the Owner, once, and stops until the Owner comments.
- **One writer.** It refuses while a hosted `steward (<pr>, ...)` job is queued or running for the PR (an unreadable run list counts as active), and holds a per-PR claim for the round.

The live trial on lead-finder is an Owner step on #307. `scripts/check` runs `factory-steward selftest` and `factory-execute selftest` (fixtures, no network). Moving live PRs from hosted stewardship is an Owner step that follows the Stage 4 acceptance and rollback conditions.

## factory-learn: private retrospective evidence and rejection suppression (Stage 5)

`host/factory-learn` keeps a private JSON ledger (mode 0600, on the host) of what the Owner's reviews, corrections, closed PRs and `factory:` notes teach.

- **Once per event.** `ingest` processes each event id once, and a PR closure once per PR however often GitHub redelivers it. Third-party text is dropped. A merged PR rejects nothing.
- **Scopes.** Ordinary comments are task feedback. A `factory:` note is explicit and its words ("always", "every", "all projects") make it shared, else repo. The same feedback on two PRs is inferred as a repo preference, across repos as a shared one. An inference is only `proposed`: `rules` changes only when the Owner calls `approve`.
- **Rejections.** A PR closed unmerged records whether the Owner rejected the objective, only the solution, or gave no reason (`unknown`, kept as such). `gate` (exit 3) suppresses substantially identical work: the objective when that was rejected, the solution when only that was, both when unknown. Evidence the rejection did not have lets the work through.
- **What leaves.** `proposal` gives the title and body of an ordinary issue or PR. It quotes only an explicit `factory:` note, never inferred feedback or other discussion. `report_refs` gives the weekly report counts only (ADR 0008).

`FACTORY_OWNER=<login> factory-learn ingest LEDGER < events.json` folds events in; `factory-learn gate LEDGER < candidate.json` checks a candidate. `scripts/check` runs `factory-learn selftest` (fixtures, no network). Starting it on live work is an Owner step that follows the Stage 5 acceptance and rollback conditions.

**Live feed.** The Dashboard's `collect` (no new unit) reads the Owner's comments, reviews, closed PRs and `factory:` notes from the repos in `run-targets` and runs them through `ingest`, with `FACTORY_OWNER` (default: the Board's owner) as the Owner. The ledger is `~/.config/factory-learn/ledger.json` (`FACTORY_LEARN_LEDGER`). A closed PR's title stands for the rejected objective and solution. `initiative.route` calls `gate` before it queues anything: a repeat becomes a dismissed Investigation whose reason names the PR. A rejection keeps no evidence, so a candidate never counts as new evidence. The Metrics tab shows when the ledger last ingested and how many events.

## factory-improve: audit evidence links and limits on agent changes (Stage 5)

`host/factory-improve links < records.json` groups recurring clarifications, rejections, retries, review findings, manual recoveries and low-yield investigations by topic. Each supporting record (`id`) counts once, however many lists it appears in, and the output holds ids and counts only, for the private Board.

`host/factory-improve guard < paths` exits 3 and names every path an agent's PR may not change: `config/`, `systemd/`, deployment, token and approval scripts, the isolation allow-list, `bin/`, `.github/`, `scripts/check` and the guard itself. Rules, skills, tests and other tooling still change through an ordinary PR that the Owner reviews and merges. `factory-audit` runs it before committing.

`scripts/check` runs `factory-improve selftest` (no network): the links, the guard, a paused `bin/factory-dispatch` making no GitHub call (so open PRs stay as they are), hostile comments and closes adding nothing to the `factory-learn` ledger, and duplicate suppression. The guard is advisory inside the audit run; the Owner's merge is the enforcement, so protect these paths with CODEOWNERS before relying on it. Switching schedules on live work is an Owner step.
