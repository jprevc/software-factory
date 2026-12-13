# One public path into bosgame

Everything on bosgame is LAN and Tailscale only: the dashboard on :8600 has no login and shows private Incident titles, and no other service on the host is reachable from the internet. The single exception is the Ping receiver, `host/factory-ping`, a standard-library service on `127.0.0.1` that Tailscale Funnel exposes as `https://bosgame.<tailnet>.ts.net:8443/github` and nothing else. It accepts only GitHub App webhook deliveries whose `X-Hub-Signature-256` verifies (constant-time compare), drops repeated `X-GitHub-Delivery` ids, keeps only the event name, repo and issue, PR or workflow run number, and answers `204`, or `403` to anything unsigned. It never logs or stores a payload, so the private Board's content that reaches it stays on the host, as ADR 0003 and ADR 0010 require; TLS ends on bosgame, so Tailscale's relays don't see it either.

We chose this to bring a GitHub event to the Owner's Now tab within 5 s. Faster polling can't fit the App token's shared budget, and the other push paths were worse: workflows Pinging over the tailnet keep bosgame private but miss events that start no workflow and are slower than 5 s, and an outbound relay (smee.io or a Cloudflare Worker) hands every payload, private Incident titles included, to a third party. The receiver is not a Django view so that Funnel never points at the unauthenticated gunicorn and an anonymous request can't take one of its threads.

## Consequences

- The tailnet policy grants the `funnel` attribute to the Owner's user (it can't target one host), and HTTPS certificates put the machine and tailnet names in the public Certificate Transparency log.
- Funnel is beta, and GitHub never redelivers a failed delivery on its own. A lost Ping costs at most the 60 s `collect` timer, which stays as the safety net.
- Any new public endpoint on bosgame needs a new ADR.
