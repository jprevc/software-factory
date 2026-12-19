# Unattended Codex serves public repos as it does private ones

The plan kept public Codex work interactive "pending clarification of unattended login" (research #275), and so queued every Claude-only public PR for a Codex review the Owner had to start. The Owner has since settled the question: unattended Codex login on public repos is allowed. Codex therefore serves public and private repos alike, in both modes, and a Claude-only public PR gets the same unattended Codex review that `factory-execute` already runs on private ones.

Why:

- **The reason is gone.** The restriction only stood in for an open question about the subscription's terms, and that question is answered.
- **Owner effort.** An interactive queue would put every public review on the Owner's own session time, which the plan's goal of minimizing Owner effort argues against (`orchestration-review.md`, "Interactive review queue").
- **One path.** Public and private PRs go through the same review step, so there is one thing to test and to trust.

What does not change: review still comes from a different vendor than every author, it is recorded against the revision before a PR proceeds, it never times out into approval, and paid API usage is never a substitute. Access rules still have one seam (`capacity.access_denial`) should a new one be needed.

Supersedes the public-Codex clauses of `docs/orchestration-plan.md` (Dispatch; Stage 4 gate; acceptance examples) and the interactive-review-queue fix in `docs/orchestration-review.md`. #393 (the queue) was closed as not planned.
