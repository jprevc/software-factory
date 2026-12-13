# Which push path can bring GitHub events to bosgame?

Research for [#72](https://github.com/jprevc/software-factory/issues/72), under the map [#71](https://github.com/jprevc/software-factory/issues/71) (Now as a Kanban, updated within 5 s). It compares three ways to get a **Ping** from GitHub to bosgame. Under the doorbell principle a Ping only starts a targeted `collect` for one Work item and is never stored. The 60 s timer stays as the safety net, so a lost Ping costs latency, not data.

Checked 2026-12-13. Sources are linked inline. Statements marked *(inference)* are my own reading and not a quote from a source.

## Starting point (this repo and bosgame)

- The dashboard is gunicorn on `0.0.0.0:8600` (`host/systemd/factory-dashboard.service`). "LAN and Tailscale only" is a product rule (`PRODUCT.md`, `README.md`, the comment in `dashboard/factory_dashboard/settings.py`), not an ADR. It holds because the dashboard shows private Incident titles and has no login. `CANONICAL_HOST = "bosgame:8600"`: any other Host is redirected there, except `/healthz`.
- ADR 0010 (*What leaves bosgame*) covers data that bosgame sends out. ADR 0003 puts Incidents on the private Board because they carry personal and financial details.
- The Factory app (`jprevc-factory[bot]`) is installed on all the Owner's repos, the Board included (README, loop 2). The host already mints tokens with `issues:write, contents/pull_requests/actions/checks:read` (`host/factory-github-token`), so the app holds at least those permissions. I could not read the app's current webhook settings: that needs the app's JWT, and it was not used in this session. The Owner can check under *Developer settings → GitHub Apps → Edit → General/Advanced*.
- bosgame is on the personal tailnet `tail5f8724.ts.net`, with MagicDNS on and no tags. `tailscale serve`/`funnel` are not configured. The tailnet's ACL lives in the admin console (`~/git/server-docs/services/tailscale.md`). The tailnet also holds another person's device (`pixel-7-1`, a different user).
- App repos have a pass-through Caller that forwards a fixed list of events: `issues: labeled`, `issue_comment: created`, `pull_request_review: submitted`, `pull_request: closed`, `workflow_run: completed` for the named CI workflows, and `push`. The Caller passes `CLAUDE_CODE_OAUTH_TOKEN`, `FACTORY_APP_ID` and `FACTORY_APP_KEY` by name. ADR 0002 says the Callers "never need to change".

## A. GitHub App webhook through Tailscale Funnel

### Can Funnel expose one path while :8600 stays tailnet-only?

Yes. Funnel publishes a Serve listener on 443, 8443 or 10000. It does not touch other ports.

- "Funnel can only listen on ports `443`, `8443`, and `10000`." ([Funnel](https://tailscale.com/kb/1223/funnel), [CLI](https://tailscale.com/kb/1311/tailscale-funnel))
- Exposure is set per port. "A port can't be shared via Serve and Funnel at once": the most recent command wins, `serve` keeps the port private and `funnel` makes it public ([Funnel](https://tailscale.com/kb/1223/funnel)). Within that port, `--set-path=<path>` mounts a handler on one path ([CLI](https://tailscale.com/kb/1311/tailscale-funnel)). So `tailscale funnel --bg --https=443 --set-path=/github http://127.0.0.1:<port>` publishes only that path on :443. *(inference)* Other paths on :443 have no handler. gunicorn's :8600 is a separate socket that Funnel never relays, so it stays LAN and tailnet only.
- Proxies can only target `http://127.0.0.1` ([CLI](https://tailscale.com/kb/1311/tailscale-funnel)). The receiver can therefore bind to loopback only.
- `--bg` keeps the config across reboots and `tailscale down/up` ([CLI](https://tailscale.com/kb/1311/tailscale-funnel)).
- TLS ends on bosgame. "The Funnel relay server cannot decrypt data sent over this proxy." ([Funnel](https://tailscale.com/kb/1223/funnel))
- Funnel is in **beta**, available on all plans, and has "non-configurable bandwidth limits". A webhook doorbell does not come near them ([Funnel](https://tailscale.com/kb/1223/funnel)).

### What it needs

- **MagicDNS** (already on) and **HTTPS certificates**, turned on in the admin console's DNS page. Turning on HTTPS publishes the machine name and tailnet name (`bosgame.tail5f8724.ts.net`) to the public Certificate Transparency log ([HTTPS](https://tailscale.com/kb/1153/enabling-https)).
- A **`funnel` node attribute** in the tailnet policy. The docs' example targets `autogroup:member` ([Funnel](https://tailscale.com/kb/1223/funnel)). A `nodeAttrs` target can be a tag, user, group or `*` ([policy syntax](https://tailscale.com/kb/1337/policy-syntax)), not a host. To let only bosgame use Funnel, bosgame needs a tag. Tagging a node changes how ACL rules match it, so a user target (`jost.prevc@gmail.com`) is the simpler choice.
- Tailscale ≥ 1.38.3. bosgame auto-updates.
- **GitHub side**, done once on the Factory app: turn on the webhook, set the URL to `https://bosgame.tail5f8724.ts.net/github`, set a high-entropy secret ([best practices](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks)), and tick the events. "The specific webhook events that you can select … are determined by the type of permissions you selected" ([apps and webhooks](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/using-webhooks-with-github-apps)).

### Which events the app can get, across every installed repo

One app webhook receives events from every repo the app is installed on. The app is on all repos, so a new App repo needs nothing more. Per [webhook events and payloads](https://docs.github.com/en/webhooks/webhook-events-and-payloads):

| Event | App permission needed (read) | Notes |
|---|---|---|
| `issues` | Issues | all actions |
| `issue_comment` | Issues | issue and PR conversation comments |
| `pull_request` | Pull requests | opened, synchronize, closed, labeled, … |
| `pull_request_review` | Pull requests | submitted, edited, dismissed |
| `check_suite` / `check_run` | Checks | `requested`/`rerequested` need Checks **write**. Only the app asked to act gets `requested_action`. |
| `workflow_run` | Actions | requested, in_progress, completed |
| `workflow_job` | Actions | queued, waiting, in_progress, completed |

The app already has all of these at read level. A doorbell needs `issues`, `issue_comment`, `pull_request`, `pull_request_review` and `workflow_run`. `workflow_job` is chatty and only matters if a Card shows a Run in progress at job level. "You should only subscribe to the webhook events that you need" ([best practices](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks)). Payloads are capped at 25 MB.

### Delivery latency

GitHub publishes no SLA.

- GitHub's status page gives an **average baseline of about 5 s**. On 2026-03-18 "average delivery latency increased from a baseline of approximately 5 seconds to a peak of approximately 160 seconds" ([incident](https://www.githubstatus.com/incidents/x1g78jx4sgfk)). Other incidents show averages of minutes. One had a p99 of 62 min, another a peak of 8.8 min with "no webhook deliveries … lost".
- "Webhook deliveries can take a few minutes to be delivered", and "GitHub may deliver webhooks in a different order than the order in which the events took place" ([troubleshooting](https://docs.github.com/en/webhooks/testing-and-troubleshooting-webhooks/troubleshooting-webhooks)).
- A third-party measurement (not GitHub's) from Mergify: "Most events stay in single-digit seconds". Their stamp-to-ingest p50 is 28 s and p95 37 s, which includes their own processing ([Mergify](https://mergify.com/blog/what-github-webhook-latency-actually-looks-like)).
- **For the 5 s target:** GitHub's own *average* is already about 5 s before bosgame does anything. "≤ 5 s" can only hold as a typical case, not a guarantee. The map's open item "Proving the 5 s" should measure from the payload's timestamp to the Card moving, and state the target as a percentile.

### `X-Hub-Signature-256`

It is an HMAC-SHA256 hex digest of the raw payload body, keyed with the webhook secret and prefixed with `sha256=`. Compare it with a constant-time function (`hmac.compare_digest`), never with `==`, and treat the payload as UTF-8 ([validating deliveries](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)). The signature has no timestamp, so a captured delivery could be replayed. `X-GitHub-Delivery` is unique per delivery and can be used to drop repeats ([best practices](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks)). For a doorbell, a replay only causes one extra targeted collect. The receiver must answer 2xx **within 10 s**, otherwise the delivery counts as failed, so it should queue the collect and return at once.

### Failed deliveries

Confirmed: "GitHub does not automatically redeliver failed deliveries" ([handling failures](https://docs.github.com/en/webhooks/using-webhooks/handling-failed-webhook-deliveries)). There are two ways to redeliver.

- **By hand:** app settings → **Advanced** → Recent deliveries. This covers the past **3 days** only ([redelivering](https://docs.github.com/en/webhooks/testing-and-troubleshooting-webhooks/redelivering-webhooks)).
- **Via REST:** with the app JWT, `GET /app/hook/deliveries` then `POST /app/hook/deliveries/{id}/attempts`. GitHub suggests a scheduled script that redelivers failures ([REST](https://docs.github.com/en/rest/apps/webhooks)).

Under the doorbell principle neither is needed. The 60 s `collect` picks up whatever a lost Ping missed.

## B. Workflows pinging over Tailscale

### The action

`tailscale/github-action@v4` with `oauth-client-id`, `oauth-secret` and `tags` ([README](https://github.com/tailscale/github-action)):

- Nodes are ephemeral and pre-approved. They are removed after the run.
- "At least one tag is required" for OAuth and workload identity.
- The OAuth client needs the writable `auth_keys` scope. "All auth keys created from an OAuth client must use tags." ([OAuth clients](https://tailscale.com/kb/1215/oauth-clients))
- An alternative is **workload identity federation**: `oauth-client-id` plus `audience`, with `permissions: id-token: write`, on Tailscale ≥ 1.90.1. The client ID and audience "are not secrets" ([WIF](https://tailscale.com/kb/1581/workload-identity-federation)). The trust credential matches the GitHub OIDC subject, and `*` is allowed, for example `repo:jprevc/*`.

### Time to join on `ubuntu-latest`

No official figure exists.

- Tailscale says download, install and start take "generally … the low seconds", and binary caching is on by default in v4 ([blog](https://tailscale.com/blog/github-action-v4)).
- Peers "will not accept connections" until the node shows up in their netmap ([README](https://github.com/tailscale/github-action)). The PR that added `ping` measured "around ~3 seconds" of propagation, with spikes "up to ~33 seconds" ([PR #195](https://github.com/tailscale/github-action/pull/195)).
- On top of that come the time for the event to start a workflow run and the time to get a hosted runner. Neither is documented. *(inference)* That puts this path above 5 s in most cases, even before the Tailscale step runs.

### ACL so the node can reach only bosgame's receiver

Grants are deny-by-default, and `"ip": ["tcp:<port>"]` limits a grant to one port ([grants](https://tailscale.com/kb/1324/grants)). A sketch:

```jsonc
"tagOwners": { "tag:factory-ci": ["jost.prevc@gmail.com"] },
"hosts":     { "bosgame": "100.112.98.56" },
"grants": [ { "src": ["tag:factory-ci"], "dst": ["bosgame"], "ip": ["tcp:8601"] } ]
```

**Gotcha:** a tailnet whose policy was never edited has the allow-all rule `{"action":"accept","src":["*"],"dst":["*:*"]}` ([ACL samples](https://tailscale.com/kb/1192/acl-samples)). While that rule stays, a CI node can reach the desktop, the printer route and the dashboard. The allow-all rule must be replaced by explicit rules for the people and devices in the tailnet before B is safe. I did not read the live policy.

### Secrets: every App repo or once in `factory.yml`

- The Router can't read the Caller's secrets unless the Caller passes them. "Secrets are only passed to directly called workflow." `secrets: inherit` is documented for callers "in the same organization or enterprise" ([reuse workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)). Secrets exist at repository, environment and organization level. A personal account has no account-level secrets ([secrets](https://docs.github.com/en/actions/security-for-github-actions/security-guides/using-secrets-in-github-actions)). The README already notes this, and that is why `bin/factory-token` exists.
- **With an OAuth client:** `TS_OAUTH_CLIENT_ID` and `TS_OAUTH_SECRET` go into every App repo and the Board, via `factory-token --all` or similar. **Every Caller must also change** to pass them by name, and that breaks ADR 0002's "never needs to change".
- **With WIF:** the client ID and audience are not secrets and can be written into the Router. The Caller already grants `id-token: write`. Then no Caller and no repo secret changes.

### Which events B can see

Only events that start a workflow. In App repos that means the Caller's fixed list. Agent PR `opened`/`synchronize`, `issues: opened/closed` and the start of CI are not forwarded, and adding them changes every Caller. Events caused by `GITHUB_TOKEN` start no workflow at all ([triggering](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)). Factory jobs could ping at their own start and end, which covers the factory's own Runs well. Each Ping costs a runner. That is free in public repos, but the private Board uses the account's included minutes ([billing](https://docs.github.com/en/actions/concepts/billing-and-usage)).

## C. Outbound relay (smee.io or a worker with SSE)

- **smee.io** says "Smee.io is intended for use in development, not for production". Its channels "are not authenticated, so if someone has your channel ID they can see the payloads". Payloads are not stored, and there is no SLA ([smee.io README](https://github.com/probot/smee.io)). The app's webhook covers the private Board, so every Incident title and body would cross an unauthenticated public channel. That rules smee.io out under ADR 0003.
- **Own Cloudflare Worker:** GitHub posts to a `*.workers.dev` URL. The Worker checks the signature and pushes to bosgame, which keeps an SSE connection open to it.
  - Limits: the Free plan allows 100,000 requests a day and 10 ms of CPU per request. HTTP Workers have "no hard limit on duration". On runtime updates open connections get up to 20 minutes' grace, but "crashes or resource pressure can interrupt them sooner", so the client must reconnect ([Workers limits](https://developers.cloudflare.com/workers/platform/limits/)).
  - *(inference)* Getting a webhook request to a different isolate that holds the SSE stream needs a Durable Object. Its Free-plan availability was not checked.
  - A Ping that arrives while bosgame is reconnecting is lost, and GitHub doesn't retry because the Worker answered 2xx.
  - TLS ends at Cloudflare, so Cloudflare runs code over the full plaintext payload. Even a Worker that forwards only `{repo, number}` doesn't change what reaches Cloudflare.

## Comparison

| | A. Webhook via Funnel | B. Workflows over Tailscale | C. Outbound relay |
|---|---|---|---|
| **What reaches the internet** | One public HTTPS path, `bosgame.tail5f8724.ts.net:443/github`, served through Tailscale relays that can't decrypt. Anyone can POST to it; unsigned requests get 403. The host name enters the CT log. Payloads go only from GitHub to bosgame. | Nothing on bosgame is public. Ephemeral `tag:factory-ci` nodes join the tailnet and may reach one port. | Nothing on bosgame is public, but every payload, Board Incidents included, passes through a third party in plaintext (smee: readable by anyone with the URL). |
| **What the Owner sets up by hand** | Turn on HTTPS certs, add the `funnel` nodeAttr, run `tailscale funnel --bg …` (sudo on bosgame), turn on the app webhook with a secret and pick events, put the secret on bosgame. | Create a tag and an OAuth client or WIF credential, replace the allow-all ACL, add a grant. With OAuth: a secret in every repo plus a change to every Caller. | A Cloudflare account, deploy the Worker (and a Durable Object), the app webhook pointing at it, a client service on bosgame. |
| **If it's down** | GitHub logs a failed delivery and doesn't retry. The 60 s collect catches up. If Tailscale's Funnel relays are down, so is A. | The ping step fails. It should be `continue-on-error`, so a factory job never fails because of it. The 60 s collect catches up. | Pings are lost silently while the Worker or the SSE connection is down. The 60 s collect catches up. |
| **Latency** | GitHub's ~5 s average baseline plus well under a second over Funnel *(inference)*. | Workflow start, runner, Tailscale join (~3 s, spikes 33 s): >5 s. | Like A, plus the relay hop. |
| **Coverage** | Every subscribed event in every installed repo, Board included. | Only events the Caller forwards, plus the factory's own jobs. | Like A. |

## Recommendation

Use **A**.

- It is the only path that sees every event in every repo, the Board included, without changing the Callers.
- It is the only one that can come near 5 s.
- No third party sees plaintext.

Prerequisites and gotchas:

1. **Write an ADR that amends "LAN and Tailscale only".** Today that rule is in `PRODUCT.md` and `README.md`, not in an ADR. The new ADR should say that exactly one path is public and that it accepts only signed deliveries.
2. **Make the receiver small and separate.** It binds `127.0.0.1` on its own port, checks the signature before reading anything else, answers 2xx at once and queues one targeted collect. Do not funnel to :8600. The dashboard has no auth, and its canonical-host middleware would redirect the `*.ts.net` Host anyway.
3. **Subscribe to as few events as possible**, and debounce or merge Pings per Work item. Each targeted collect spends the shared API budget.
4. **The 5 s target is at GitHub's own average baseline.** State it as a percentile and measure it from the payload timestamp.
5. Optional: use B with WIF as a second doorbell later, for the factory's own Runs. It needs no secrets, but only after the tailnet's allow-all ACL is gone.
