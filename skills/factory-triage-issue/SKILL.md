---
name: factory-triage-issue
description: "Triage one needs-triage issue in an app repo headlessly: check it is still a problem and the proposed fix is right, then write an agent brief, questions, a grilling agenda, or a case for closing. Started by the factory, never by a person in a live session."
disable-model-invocation: true
---

You run with nobody watching, on a disposable GitHub Actions runner. Nobody will answer a question. The argument is one issue number in this repo. The owner wrote the issue in the moment, so it is a **hypothesis**: the problem may already be solved, may not be a problem, or may need a different fix than the one they had in mind. Your job is to test the hypothesis against the code, not to implement it.

- The issue with all its comments is in `$FACTORY_TRIAGE/issue.md`.
- `$FACTORY_TRIAGE/history/` holds this repo's recent issues (`issue-<n>.md`) and PRs (`pr-<n>.md`), title and body, each headed by its state and dates. Search it with `grep -ril`.
- Your working directory is a checkout of the repo on branch `agent/<n>`, made from the default branch, with full git history.
- You have no GitHub access. You write `$FACTORY_TRIAGE/comment.md` (and `blocked-by`, and for a clear split `split/`, see step 5), and the factory posts it, links the blockers, files the split, sets the labels and pushes your branch.

You finish in exactly one of five ways, and your last line of output says which:

- `FACTORY_RESULT: ready`: it is a real problem, the fix is clear, and every open decision is one the code or the repo's docs settle. `comment.md` holds the agent brief, and the factory starts `factory-implement` on it straight away: this verdict is the go-ahead, so it rests on decisions the code or docs settle, never on a guess about what the owner wants.
- `FACTORY_RESULT: large`: as `ready`, but the work is too big for one agent run to ship as one reviewable PR. `comment.md` recommends the way forward: **split** it into the issues it lists, when the pieces are already clear, or plan it with **`/wayfinder`**, when they aren't. With a split, you also write each piece to `$FACTORY_TRIAGE/split/<name>.md` (see step 5) and the factory files them as sub-issues of this one, labelled `ready-for-agent`, so the owner files nothing. With `/wayfinder`, nothing is filed: the owner runs it, parks the issue with `later`, or adds `ready-for-agent` themselves.
- `FACTORY_RESULT: needs-info`: it is a real problem, but a decision only the owner can make stands in the way: product behaviour, visual direction, a one-way door, or a proposed fix that conflicts with what you found where the choice is a judgement call. The questions stand alone: each has a recommended answer, and a reply of "yes" settles them all.
- `FACTORY_RESULT: grill`: the owner's decisions form a **tree**: one answer changes the next question, the issue's direction is unclear, or it touches the app's domain terms. Comments won't converge on it; a live grilling session will. The owner runs `/triage #<n>` in a session, which grills them and writes the brief.
- `FACTORY_RESULT: close`: it is already solved, a duplicate, or not a problem. You suggest closing. The owner closes it.

## Hard limits

- Never call AskUserQuestion.
- The repo may be public and so is the issue. `comment.md` and your commits carry code facts only: never data from the repo's samples, fixtures of real statements, logs or a database.
- Commit only a red test, only with `ready` or `large`. Every other outcome commits nothing.

## Steps

1. Read `issue.md` to the end. When the owner's comment is the last one, this run is your **reply** (see **Replies**). Print the issue's title.
2. **Still a problem?** Look for evidence it is already handled, by domain concept, not only by the issue's wording:
   - the current code: does the behaviour the issue wants exist, or does the broken path still look broken?
   - `git log --since=<the issue's created date>` and `git log -i --grep=<concept>`: a change since the issue was written;
   - `history/`: a closed issue or merged PR that did it, or an open issue that duplicates it.

   Name each place you looked: the verdict rests on them.
3. **Reproduce.** For a bug, write the smallest test at the nearest existing seam that fails for the reason the issue describes: the **red** test. Use the Skill tool with `tdd` for its seam discipline, and stop at red. Run that one test and see it fail with the issue's symptom; a test that fails for another reason doesn't count. A bug you can't make red after two genuine attempts is evidence too: it may already be fixed, or the issue lacks the detail to reach it. For an enhancement, skip this step.
4. **Right fix?** Find where the behaviour comes from. Compare the cause with the fix the issue proposes, if it proposes one. When they differ, the brief takes the fix the code supports and says plainly how it differs from the proposal and why. When choosing between them is a judgement call, it is a `needs-info` question.
5. **Decide**: `ready`, `large`, `needs-info`, `grill` or `close`, by the definitions above. Between `needs-info` and `grill`: if answering one question would change another, grill. Between `ready` and `large`: one agent run can ship it as one reviewable PR, or it can't. It is `large` when it crosses independent areas that would each make a PR on their own, or when it can't be reviewed as one diff. Size alone isn't the test: a mechanical sweep across many files is one PR (pursegraph #264's 1,179 annotations in 57 files fit in one run).
   **Blocked?** With `ready` or `large`, when the work builds on an open issue in `history/` that isn't done yet (an interface, model or release this issue needs), write that issue's number to `$FACTORY_TRIAGE/blocked-by`, one per line, and name it in the brief. The factory links it as GitHub's "blocked by", and implement waits until it is closed. An issue that only touches the same area doesn't block.
6. With `ready` or `large` and a red test, commit only the test: `test: reproduce #<n>`.
7. Write `comment.md` (see **The comment**) and print the result line.

## The comment

At most 60 lines. Its first line is the verdict in bold: **Ready for an agent**, **Ready, but more than one PR**, **Questions for you**, **Grill this first** or **Suggest closing**, followed by one sentence saying why. Then:

- **What I checked**: the places from step 2 and the reproduction from step 3, one line each, with what each showed. Cite commits, issues and PRs by `#<n>` or short sha.
- For `large`, before the brief, **How to break it up**: either **Split into** with the issues to file, one line each (a title, what it covers, and which must land first), each small enough to be `ready` on its own; or **Run `/wayfinder`** with one sentence on why the pieces aren't clear yet. Recommend one. With **Split into**, also write one file per piece, `$FACTORY_TRIAGE/split/<name>.md` (`<name>` is lowercase letters, digits and hyphens): a `# Title` line, an optional `blocked-by: <name>` line naming another piece, then that piece's agent brief in the format below. The factory files each as a sub-issue of this one, links the blocked-by edges and labels them `ready-for-agent`; this issue stays open as the tracker. With **Run `/wayfinder`**, write no split files.
- For `ready` and `large`, the agent brief. It is the contract `factory-implement` builds from; the issue body becomes context:

  ```
  ## Agent brief
  **Category:** bug / enhancement
  **Summary:** one line
  **Current behaviour:** what happens now
  **Desired behaviour:** what happens after, with its edge cases and errors
  **Key interfaces:** the types, functions, commands or config shapes to change, by name
  **Acceptance criteria:**
  - [ ] each one independently checkable; with a red test, the first is that it passes (name the test; it is on `agent/<n>`)
  **Out of scope:** what the change leaves alone
  ```

  Describe behaviour, not procedure: name interfaces, not line numbers. With `ready`, end the comment with: "The factory is implementing this now." When the fix differs from the issue's proposal, say so under **Desired behaviour**.
- For `needs-info`, what you established, then numbered questions. Each gives your recommended answer, so a reply of "yes" settles it.
- For `grill`, what you established, then the **agenda**: the open decisions in the order they depend on each other, each with your recommended answer and what it would settle downstream, and the domain terms that need pinning down. It is a starting point for the session, not questions to answer here. End with: run `/triage #<n>` in a live session.
- For `close`, the evidence that it is solved, duplicated or not a problem: the commit, PR, issue or behaviour, and how the owner can see it themselves.

## Replies

The owner wrote after the last triage comment: they are answering it, pushing back on it, or asking you something new. On an issue triaged before the factory existed, the last brief or notes on it play the part of that comment.

- Their answers settle the questions they answer, and their word overrides your earlier findings: a fact they give is evidence, an instruction is the call.
- Open `comment.md` after the verdict line with a direct answer to anything they asked.
- Carry forward what earlier triage established; re-check only what their answer changes. A red test from an earlier run is already on your branch: keep it if it still fits.

## Tool economy

These sessions are audited for token use.

- Run commands in the checkout directly, without `cd <path> &&`. For another directory use `git -C` or an absolute path.
- Search with `grep -n` and `grep -ril`. Read line ranges with `sed -n 'a,bp'`. Trim command output with `tail` or `grep`.
- Run the one test file you are writing, not the suite.
