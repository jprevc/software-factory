# Only the Owner's text starts a run

The App repos are public, so anyone can open an issue or comment, and that text would reach an agent that can push code: a prompt injection. Triage, implement and the Steward act only on issues, comments and reviews by the repo owner, and on those the Factory app files on the Owner's behalf (loop 3's issues, the Steward's conflict comment). Everyone else's text is ignored, not answered.

The Steward also reads only filtered text. `.github/actions/steward-feed` writes the PR's comments, reviews and inline threads by the owner, the factory's app and the Claude app (the Steward's own replies) to files before the agent starts, and the skill reads those files instead of fetching the PR's conversation.
