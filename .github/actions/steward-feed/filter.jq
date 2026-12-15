# Keeps the items written by the repo owner, the factory's app and the Claude app (the steward's own
# replies). Everyone else's text is dropped (ADR 0005). Input: an array of REST comments or reviews.
# Arguments: --arg owner <login> [--arg actors <comma-separated logins; empty means the owner>].
([($ARGS.named.actors // "") | split(",")[] | gsub("^\\s+|\\s+$"; "") | ascii_downcase | select(. != "")]) as $listed
| (if ($listed | length) > 0 then $listed else [$owner | ascii_downcase] end) as $humans
| ($humans + [($owner + "-factory[bot]" | ascii_downcase), "claude[bot]"]) as $ok
| [ .[]
  | select((.user.login | ascii_downcase) as $l | $ok | index($l))
  | { id, author: .user.login, body, created_at, updated_at, submitted_at,
      state, path, line, in_reply_to_id, html_url }
  | with_entries(select(.value != null)) ]
