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

A systemd `.path` unit starts `manage.py collect --pings ~/.local/state/factory-ping/queue` whenever the spool is not empty. It fetches only the Work item or Run each file names, writes it, moves the change stamp, and leaves the 60 s `collect` timer untouched. Below the rate-limit threshold it deletes the files and fetches nothing: the timer covers them. The journal has one line per item: `journalctl --user -u factory-dashboard-collect-item`.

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
