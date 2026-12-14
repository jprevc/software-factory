<!-- labels: pitch, bug -->
# notificators: trim spaces around the commas in recipients

## What I found

The Email and Pushover Notificators split `recipients` on `,` and keep whatever whitespace surrounds
each entry ([email](https://github.com/jprevc/listing-watch/blob/353f236bc7f2fff3d0e9d87f6d5eca9f9372186b/plugins/notificators/listing_watch_notificators/notificators.py#L46), [Pushover](https://github.com/jprevc/listing-watch/blob/353f236bc7f2fff3d0e9d87f6d5eca9f9372186b/plugins/notificators/listing_watch_notificators/notificators.py#L152)). The profile form's label says
"Recipients (comma-separated email addresses)", so `a@example.com, b@example.com` is the natural way to
fill it in, and it yields `" b@example.com"` as the second recipient.

## Why it's worth it

A recipient with a leading space is an address Gmail's SMTP server may reject, and a Pushover user key
with a space is an unknown user. Either way only the first person on the list gets notified, silently:
the household member who was added second just never hears about new listings.

## Proposed change

Strip each entry and drop empty ones, in both Notificators, with a test per Notificator for
`"a, b,"`.

## Size and risk

S: two lines and two tests. Risk: none; an address with meaningful surrounding whitespace isn't valid.

---
<sub>Pitch from the weekly Sweep of `353f236`. Approve: add `needs-triage`. Park: add `later`.
Decline: close as not planned; a reason in the closing comment keeps it from coming back.</sub>
