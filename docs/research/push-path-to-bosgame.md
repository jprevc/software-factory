# Which push path can bring GitHub events to bosgame?

Research for [#72](https://github.com/jprevc/software-factory/issues/72), under the map [#71](https://github.com/jprevc/software-factory/issues/71). It gathers the facts for choosing how a **Ping** gets from GitHub to bosgame within a few seconds. It does not choose: the grilling ticket [#75](https://github.com/jprevc/software-factory/issues/75) does that with the Owner.

Given: bosgame is reachable only on the LAN and Tailscale; the dashboard is gunicorn on `0.0.0.0:8600`; factory jobs run on GitHub-hosted `ubuntu-latest`; the factory's GitHub App is installed on the App repos and the Board; under the doorbell principle a Ping only starts a targeted `collect` and is never stored, with the 60 s timer as the safety net.

Sources checked on 2026-12-13. Where a source said nothing, this note says so and does not fill the gap.

## A. GitHub App webhook through Tailscale Funnel

### Can Funnel expose one receiver while :8600 stays tailnet-only?

Yes, if the receiver gets its own Funnel port or path and :8600 is never put behind Funnel:

- Funnel listens only on **443, 8443 and 10000** ([Funnel][funnel]).
- One port can't be Serve (tailnet-only) and Funnel (public) at once. The last command decides, and if it was `funnel`, "the port will be completely public" ([Funnel][funnel], [Serve][serve]).
- `tailscale funnel` takes `--https=<port>`, `--set-path=<path>` ("appends the specified path to the base URL for accessing the underlying service") and `--bg`, which keeps it across reboots and `tailscale down/up` ([Funnel CLI][funnel-cli]). "The generated URL points only to the specific resource you used Funnel to share" ([Funnel][funnel]).
- So `tailscale funnel --bg --https=8443 --set-path=/ping http://127.0.0.1:<receiver>` publishes one path to a local receiver. Gunicorn on `:8600` is a separate listener that Funnel never touches. The sources don't show that other paths on a Funnel port return 404; test that when setting it up.
- Funnel itself doesn't make `:8600` public. That port is reachable on the LAN and the tailnet now, and it stays that way.

### What it needs

- Tailscale ≥ 1.38.3, **MagicDNS**, and **HTTPS certificates** turned on for the tailnet ([Funnel][funnel]).
- A **`funnel` node attribute** in the policy file's `nodeAttrs`. By default it goes to `autogroup:member`, and it can be narrowed to one tag or group. It is a device attribute, not a grant ([Funnel][funnel], [node attributes vs app capabilities][nodeattrs]).
- Funnel is **beta** and **off by default**. Its traffic has "non-configurable bandwidth limits" ([Funnel][funnel]). A Ping is a few KB, so the limit doesn't matter here.
- The public URL is `https://bosgame.<tailnet>.ts.net[:8443]/ping`. Public DNS returns a **Funnel relay's IP, never bosgame's**. A new record can take up to 10 minutes to appear ([Funnel][funnel]).
- TLS ends **on bosgame**: the relay "cannot decrypt data sent over this proxy" ([Funnel][funnel]).
- Turning on HTTPS publishes **the machine names and the tailnet DNS name in the public Certificate Transparency ledger** ([Enabling HTTPS][https]).

### Which events the App webhook delivers

- A GitHub App has **one webhook URL** and **one webhook secret**, set on its registration page. The events you can subscribe to "are determined by the type of permissions you selected for your app" ([Using webhooks with GitHub Apps][app-webhooks]). Every event carries `X-GitHub-Hook-Installation-Target-Type/-ID` ([Events and payloads][events]).
- Read permission needed for each event the ticket names ([Events and payloads][events]):

  | Event | GitHub App permission |
  |---|---|
  | `issues`, `issue_comment`, `sub_issues` | Issues: read |
  | `pull_request`, `pull_request_review`, `pull_request_review_comment` | Pull requests: read |
  | `check_run`, `check_suite` | Checks: read |
  | `workflow_run`, `workflow_job` | Actions: read |
  | `status` | Commit statuses: read |
  | `label` | Metadata: read |

- The factory App's current permissions are not in this repo, and reading them needs the App's JWT. The Owner should check them on the App's settings page. Adding a permission makes each installation ask to accept it again; subscribing to more events within the current permissions doesn't.
- Payloads are capped at **25 MB**; GitHub doesn't deliver a bigger one ([Events and payloads][events]). Irrelevant for these events.
- **Latency:** GitHub publishes **no delivery-latency figure or SLA** for webhooks in the pages checked. The 5 s target has to be measured, for example the `X-GitHub-Delivery` arrival time against the event's `updated_at`. This feeds into the "Proving the 5 s" gap on #71.

### `X-Hub-Signature-256`

- Its value is `sha256=` followed by the hex digest of HMAC-SHA256 over the **raw request body**, keyed with the webhook secret. Test vector: secret `It's a Secret to Everybody`, body `Hello, World!` → `sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17` ([Validating deliveries][validate]).
- Compare it in constant time ("Never use a plain `==` operator"), which in Python means `hmac.compare_digest` ([Validating deliveries][validate]).
- Other headers: `X-GitHub-Event`, `X-GitHub-Delivery` (a GUID per event; a redelivery keeps it, so it can be used to drop replays), `X-GitHub-Hook-ID`, and a `User-Agent` that starts with `GitHub-Hookshot/` ([Events and payloads][events], [Best practices][best]).
- Answer **2xx within 10 s**, or GitHub drops the connection and records a failure. Acknowledge first, work after ([Best practices][best]). For a doorbell, that means queueing the targeted collect, not running it inside the request.
- Use HTTPS and only the events you need ([Best practices][best]).

### Failed deliveries

- "GitHub does **not** automatically redeliver failed webhook deliveries" ([Handling failed deliveries][failed]).
- A delivery from the **past 3 days** can be redelivered by hand, by the App's owner or its managers ([Redelivering][redeliver]). It can also be redelivered by REST: `GET /app/hook/deliveries`, then `POST /app/hook/deliveries/{id}/attempts`, both authenticated with the **App's JWT**, which means its private key ([REST: App webhooks][rest]). GitHub suggests a scheduled script that redelivers anything not `OK` ([Handling failed deliveries][failed]).
- Under the doorbell principle a lost Ping costs at most 60 s, until the timer collects. Redelivery is optional, and automating it would put the App key on bosgame.

## B. Workflows pinging over Tailscale

- `tailscale/github-action` joins the runner as an **ephemeral node** that logs out "immediately after the CI workflow completes" ([Tailscale GitHub Action][ts-action]).
- It authenticates in one of three ways ([ts-action README][ts-action-gh], [Workload identity federation][wif]):
  - **Workload identity federation (recommended):** `oauth-client-id` plus `audience`, and `id-token: write`. The client ID and audience "are **not secrets**". Needs Tailscale ≥ 1.90.1.
  - **OAuth client:** `oauth-client-id` plus `oauth-secret`. The secret must be stored as a secret.
  - **Auth key:** a reusable, ephemeral, tagged key.
  - All three need the writable **`auth_keys`** scope and **at least one tag**, such as `tag:ci`, which must already exist in the policy.
- The federated credential's **subject** can use `*` wildcards ([Workload identity federation][wif]), for example `repo:jprevc/*`. The page has no GitHub subject example; check the exact format against GitHub's OIDC docs.
- **ACL:** a grant `{"src": ["tag:ci"], "dst": ["<bosgame or its tag>"], "ip": ["tcp:<receiver port>"]}` ([Grants][grants]). The page gives the fields, not this whole object, and grants deny by default. bosgame should also be reachable from `tag:ci` only on the receiver port, not on `:8600` or SSH.
- **Time to join:** **not stated**. "Brief delays are expected" because peers propagate "eventually consistent"ly. The `ping` input waits up to 3 minutes for a connection ([ts-action README][ts-action-gh]). The Tailscale binary is cached by default ([Tailscale GitHub Action][ts-action]). Before the join comes the runner's queue time, so B's latency is queue time + job start + join + the request. That has to be measured on `ubuntu-latest`.
- **Secrets, every App repo vs once:**
  - The Router's `workflow_call` declares its secrets, and each App repo's Caller passes them explicitly. "Secrets are not automatically passed to reusable workflows," and `secrets: inherit` is documented for the same organization or enterprise ([Secrets][secrets], [Reusable workflows][reuse]). The App repos sit under a personal account.
  - By ADR 0002 the Caller is a verbatim copy that "never changes". A new **OAuth secret** would therefore change every App repo's Caller and need a secret in every repo.
  - **Federation** avoids both. The client ID and audience can live as plain values in `factory.yml`, and the Caller already grants `id-token: write`.
- **Coverage:** B can only Ping on events that start a workflow. The Caller listens for `issues: labeled`, `issue_comment: created`, `pull_request_review: submitted`, `pull_request: closed`, `workflow_run: completed` and `push` to main (`skills/setup-software-factory/factory.yml`). Events such as an issue opened or closed, a label removed, a PR opened or synced, or `check_run` would need new triggers in every Caller. Every Ping is also a job on a runner.

## C. Outbound relay (smee.io or your own worker)

- smee.io "is intended for use in development, **not for production**" and "is not designed for production use" ([smee.io README][smee-gh]).
- "Channels are **not authenticated** … if someone has your channel ID they can see the payloads being sent." That means private Incident titles from the Board ([smee.io README][smee-gh]).
- smee.io **stores no payloads** and only passes them through to "actively connected clients" ([smee.io README][smee-gh]). Inference: a Ping sent while bosgame's client is disconnected is lost. It promises no uptime or retries.
- It runs on SSE, with bosgame's client connecting out ([smee.io][smee]). Nothing on bosgame listens publicly, and nothing changes on the tailnet.
- **Your own worker** (any edge function that holds an SSE or long-poll stream for bosgame) could check `X-Hub-Signature-256` itself and pass on only `{repo, number, kind}`. The third party would then see the full payload in transit, but bosgame wouldn't receive more than a doorbell. No primary source was checked for a particular host; its reliability is whatever the host offers, plus your code.

## Side by side

| | A. App webhook → Funnel | B. Workflow → tailnet | C. Outbound relay |
|---|---|---|---|
| **Reaches the internet** | Public HTTPS URL `bosgame.<tailnet>.ts.net/ping` behind Tailscale's relay; bosgame's IP stays hidden; machine and tailnet names land in the CT ledger | Nothing new is public; runners join the tailnet as ephemeral `tag:ci` nodes | Full GitHub payloads, including private Incident titles, pass through a third party; on smee.io anyone with the channel ID can read them |
| **Owner sets up by hand** | HTTPS + MagicDNS + `funnel` nodeAttr; `tailscale funnel --bg`; App webhook URL, secret and event subscriptions (maybe accepting new permissions on each installation); secret on bosgame | Tag `tag:ci`, a federated credential (or an OAuth client plus a secret in every repo), a grant to the receiver port; Callers updated in every App repo if more events must Ping | smee channel or own worker; App webhook pointed at it; a client service on bosgame |
| **If it's down** | Pings lost and **not** redelivered automatically (manual or JWT redelivery within 3 days); the 60 s timer covers it | No Ping; the workflow step fails or times out (decide whether it may fail the job); the 60 s timer covers it | Pings lost while disconnected (smee has no storage); the 60 s timer covers it |
| **Coverage** | Every subscribed event on every installation, Board included | Only events that start a factory workflow | Same as A |
| **Latency** | GitHub publishes none; measure | Queue + job start + tailnet join + request; measure, likely the slowest | GitHub's + the relay hop; measure |
| **LAN-only rule** | Needs an ADR amendment: a public listener on bosgame | Keeps it (tailnet only) | Keeps the listener rule, but payloads leave GitHub through a third party, against the spirit of ADR 0010 |

## Facts that matter for the decision

1. **A is the only one that is both complete and first-party.** One webhook covers every installed repo and the Board, with signed payloads and no third party. Its cost is a public HTTPS endpoint on bosgame, which needs the ADR amendment, and the Funnel beta.
2. **Funnel can be confined to one port and path** (8443 or 10000, `--set-path=/ping`) to a separate receiver. `:8600` is never exposed. Turning on HTTPS publishes the machine names in the CT logs.
3. **GitHub never retries a failed delivery by itself**, and publishes no latency. The doorbell principle and the 60 s timer make both acceptable, but the 5 s has to be measured.
4. **B keeps the LAN-only rule but sees only the events that start workflows.** Each Ping also waits for a runner and a tailnet join. Workload identity federation avoids per-repo secrets, but adding triggers still changes every Caller.
5. **smee.io is ruled out by its own README** for this use: development only, unauthenticated channels, private titles visible to anyone with the URL. A self-built relay could forward only a doorbell, but the relay host still sees every payload.

[funnel]: https://tailscale.com/kb/1223/funnel
[funnel-cli]: https://tailscale.com/kb/1311/tailscale-funnel
[serve]: https://tailscale.com/kb/1312/serve
[nodeattrs]: https://tailscale.com/docs/reference/node-attributes-vs-app-capabilities
[https]: https://tailscale.com/kb/1153/enabling-https
[grants]: https://tailscale.com/kb/1324/grants
[ts-action]: https://tailscale.com/kb/1276/tailscale-github-action
[ts-action-gh]: https://github.com/tailscale/github-action
[wif]: https://tailscale.com/kb/1581/workload-identity-federation
[app-webhooks]: https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/using-webhooks-with-github-apps
[events]: https://docs.github.com/en/webhooks/webhook-events-and-payloads
[validate]: https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries
[best]: https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks
[failed]: https://docs.github.com/en/webhooks/using-webhooks/handling-failed-webhook-deliveries
[redeliver]: https://docs.github.com/en/webhooks/testing-and-troubleshooting-webhooks/redelivering-webhooks
[rest]: https://docs.github.com/en/rest/apps/webhooks
[secrets]: https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets
[reuse]: https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows
[smee]: https://smee.io/
[smee-gh]: https://github.com/probot/smee.io
