# What leaves bosgame

The Relay sends a scrubbed digest of an error: exception types, masked messages, in-app frames, counts and the release. Variables, breadcrumbs and request data never leave the host. A container log excerpt is sent only for apps with `"log_excerpt": true`, which is listing-watch only; pursegraph's logs can hold financial details and never leave. No agent gets a shell on bosgame itself; agents run only in the isolated executor containers that passed the isolation trial.
