<!-- labels: pitch, docs -->
# notificators: Email docstring describes where the password is stored today

## What I found

The Email Notificator's docstring says an app password is advised "to avoid storing your password in
system variables" ([L25-L31](https://github.com/jprevc/listing-watch/blob/353f236bc7f2fff3d0e9d87f6d5eca9f9372186b/plugins/notificators/listing_watch_notificators/notificators.py#L25-L31)). Since profiles moved into the web UI, the password lives
in the profile, a `secret` config field in the database, not in system variables.

## Why it's worth it

A Plugin author reads the bundled Notificators as the example to copy. The docstring gives the wrong
reason for the app password, which matters for a different one: Gmail refuses an account password over
SMTP when 2-step verification is on.

## Proposed change

Rewrite the paragraph: the password is stored in the profile; use a Gmail app password, because Gmail
requires one for SMTP. Keep the link.

## Size and risk

S: one docstring. Risk: none.

---
<sub>Pitch from the weekly Sweep of `353f236`. Approve: add `needs-triage`. Park: add `later`.
Decline: close as not planned; a reason in the closing comment keeps it from coming back.</sub>
