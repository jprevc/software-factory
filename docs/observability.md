# Observability

How the factory treats measurement. Public text carries code facts only: never production records, credentials or personal data. Prefer aggregates, durations, counts and allowlisted fields.

## When to add instrumentation

A job can succeed technically (exit 0, no exception) while its business outcome goes unseen or goes wrong: a scrape that runs cleanly and yields no listings every day. Add instrumentation only when all hold:

- **Unobservable outcome.** The code has no measurement of an outcome the app's user cares about, such as a count of results, a duration or a rate.
- **Useful measurement.** A number would change a decision. When no measurement would (a one-off script, an outcome already visible in existing output), add none.
- **Sustained, not one-off.** A technical success with an unexpected outcome counts once it repeats; one empty run is not a finding.

The repo picks its own library and storage. The factory never mandates one: the PR uses what the repo already has, or the standard library's `logging`.

## How it reaches the owner

Implementation and review assess it (`factory-implement` step 3); a Sweep pitches a gap as kind `monitoring`. Either way it is a normal PR that the owner reviews and merges.

## Temporary instrumentation

Measurement added to investigate a suspected problem is temporary. Its PR body states the **investigation** (what is suspected), the **observation window** (an end date) and the **expected outcome and baseline**. The PR's author opens exactly one follow-up issue, whose body ends with

    <!-- instrumentation-followup observe-until=YYYY-MM-DD -->

When the window ends, `scripts/instrumentation-due <open dir>` lists the follow-up (the Sweep applies the same rule by reading the markers) and the next Sweep pitches one decision: **remove**, **retain** or **revise** the instrumentation, through a normal reviewed PR. Retained instrumentation is no longer temporary: the PR drops the marker. Instrumentation that is permanent from the start needs no follow-up.
