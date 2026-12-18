# The scheduler claims Tasks with one SQLite UPDATE and never replays a guess

A Task starts when a scheduler wins one conditional `UPDATE ... WHERE status = queued` that also checks the Owner's pause row and that no Task is running. The pause lives in the database, so a restart keeps it.

Why:

- **One statement, one winner.** SQLite serialises writers, so racing schedulers, repeated events and dashboard actions converge on one claim without a lock service.
- **A heartbeat is not progress.** A quiet worker with a live heartbeat is still running; only progress the worker confirmed shows as evidence.
- **Recovery checks before it replays.** A restart first asks whether each worker survived. A lost worker resumes at most once, and only when no remote write was begun and left unconfirmed. Otherwise the Task keeps the slot and waits for the Owner, because repeating a push or a comment is worse than waiting.
