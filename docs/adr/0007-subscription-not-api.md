Still holds on the local executor: the executor runs on the host's own subscription login, so `CLAUDE_CODE_OAUTH_TOKEN` is needed only by a hosted route or the restore path ([`docs/restoring-and-pausing.md`](../restoring-and-pausing.md)).

# Runs use the subscription's OAuth token, never an API key

Every factory run uses `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`, so it counts against the Owner's subscription limits instead of billing the API. `ANTHROPIC_API_KEY` is never set, on Actions or locally. A personal account has no org-wide secrets, so `bin/factory-token` keeps the token in the desktop keyring and sets it on each repo.
