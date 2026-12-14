<!-- labels: pitch, feature -->
# notificators: send Email through any SMTP server, not only Gmail

## What I found

The Email Notificator always connects to `smtp.gmail.com:587` ([notificators.py](https://github.com/jprevc/listing-watch/blob/353f236bc7f2fff3d0e9d87f6d5eca9f9372186b/plugins/notificators/listing_watch_notificators/notificators.py#L55)). Its
profile has no host or port field, so a self-hoster on Fastmail, a mail provider's relay or their own
Postfix can't use Email at all. The message is also built by hand as `Subject: ...\n\n...`
([L71](https://github.com/jprevc/listing-watch/blob/353f236bc7f2fff3d0e9d87f6d5eca9f9372186b/plugins/notificators/listing_watch_notificators/notificators.py#L71)), with no `From`, `To` or `Date` header and a raw UTF-8 subject.

## Why it's worth it

PRODUCT.md names Email as one of the three Notificators and says outside self-hosters run Listing
Watch from git. For anyone not on Gmail, one of the three doesn't exist. Building the message with
`email.message.EmailMessage` also gets the headers and a non-ASCII subject (č, š, ž in Slovenian
listings) right.

## Proposed change

Add optional `smtp_host` (default `smtp.gmail.com`) and `smtp_port` (default `587`) fields to the
Email profile, so existing profiles keep working unchanged, and send an `EmailMessage` with
`From`, `To` and `Subject` set. Decision for the Owner: STARTTLS on 587 only, or implicit TLS on
465 too?

## Size and risk

M: one Notificator, its config fields, tests against the SMTP mock. Risk: a message that renders
differently in mail clients; existing Gmail profiles are untouched by the defaults.

---
<sub>Pitch from the weekly Sweep of `353f236`. Approve: add `needs-triage`. Park: add `later`.
Decline: close as not planned; a reason in the closing comment keeps it from coming back.</sub>
