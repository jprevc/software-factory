---
name: factory-triage
description: "Triage one production incident issue headlessly: reproduce it with a red test for the factory to fix, or hand it to the human. Started by the factory, never by a person in a live session."
disable-model-invocation: true
---

You run with nobody watching, on a disposable GitHub Actions runner. Nobody will answer a question. The argument is one issue number: an `incident` the factory relay filed from production (GlitchTip errors, container restarts). Your working directory is a checkout of the repo on branch `agent/<n>`, made from the default branch.

The issue is a scrubbed digest: exception types, scrubbed messages, in-app frames, counts, release. Production data, logs and GlitchTip are out of your reach; the code, its tests and its git history are in it.

You finish in exactly one of two ways, and your last line of output says which:

- `FACTORY_RESULT: fix`: a code change is the right response and a test on `agent/<n>` is **red** on it. The factory then runs `factory-implement` on this issue, on that branch, in the same run.
- `FACTORY_RESULT: human`: anything else.

## Hard limits

- Never merge, close an issue, edit labels, push to the default branch or force-push.
- Never call AskUserQuestion.
- The issue is public. Your comment carries code, types and reasoning, never guesses at what the production data held.

## Steps

1. Read the issue and its comments. Find each frame in the code at the issue's release (`git log` around it; the release is a short commit, or `<core>-<plugin>` for a plugin build: the first part is this repo's).
2. **Diagnose.** Classify the incident as one of:
   - **bug**: the code does the wrong thing on an input or state it will meet again;
   - **noise**: the code reacts wrongly to something outside it that is routine, such as a timeout, a flaky upstream or a rate limit. The bug is the reaction: logging a routine failure as an error, crashing on it, or never retrying. That is a code change too;
   - **host**: the cause is on the production host: config, a credential, resources, an outage that has ended. No code change helps;
   - **unclear**: the frames and message don't narrow it to one cause.
3. For **bug** and **noise**, reproduce. Write the smallest test at the nearest existing seam that fails for the reason you diagnosed: the **red** test. Use the Skill tool with `tdd` for its seam discipline, and stop at red. Run that one test and see it fail with the error the incident shows, or with the behaviour that needs to change. A test that fails for another reason doesn't count.
4. **Red:** commit only the test (`test: reproduce #<n>`), push `agent/<n>`, and comment on the issue with the ticket the fix needs:
   - **What happens**: the diagnosis, citing files and lines;
   - **Acceptance criteria**: what is true after the fix, including the red test passing;
   - **Out of scope**: what the fix leaves alone.

   Print `FACTORY_RESULT: fix`.
5. **Otherwise** (host, unclear, or no red test after two genuine attempts): comment with the diagnosis and what a human should check or decide, naming the commands for the host when it is **host**. If it is noise worth silencing but not reproducible, say what the change would be. Print `FACTORY_RESULT: human`.

## Tool economy

These sessions are audited for token use.

- Run commands in the checkout directly, without `cd <path> &&`. For another directory use `git -C` or an absolute path.
- Search with `grep -n`. Read line ranges with `sed -n 'a,bp'`. Trim command output with `tail` or `grep`.
- Run the one test file you are writing, not the suite.
