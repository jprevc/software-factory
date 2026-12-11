# Runs use the subscription's OAuth token, never an API key

Every factory run uses `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`, so it counts against the Owner's subscription limits instead of billing the API. `ANTHROPIC_API_KEY` is never set, on Actions or locally. A personal account has no org-wide secrets, so `bin/factory-token` keeps the token in the desktop keyring and sets it on each repo.
