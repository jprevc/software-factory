# Dispatch reserves capacity and the slot in one decision under the write lock

A Task starts only when its profile, the provider's capacity and a local execution slot are judged together. The scheduler writes a `CapacityReservation` first, which takes SQLite's write lock, then judges again with every other reservation and running Task visible, and only then claims the Task with the conditional `UPDATE` of [ADR 0021](0021-scheduler-claims-in-sqlite-and-never-replays-a-guess.md). If the second judgement disagrees, the transaction rolls back.

Why:

- **No double booking.** Two Tasks can each fit alone and not together. Counting outstanding reservations, and judging again after taking the lock, stops both spending the same window.
- **A reading is never spare capacity.** A stale, failed or missing window blocks the Task and a window needs the attempt plus the interactive reserve left after reservations. An exact fit passes. This replaces the legacy Sweep threshold and its fail-open behaviour ([ADR 0018](0018-sweeps-pitch-from-this-repos-actions.md)) on routes the scheduler serves.
- **The slot count is a setting, not a SQL clause.** ADR 0021's "no Task is running" is now the same judgement counted against `execution_slots` (one by default), so raising it needs no new locking.

Reservations are released when the Task completes, is cancelled or its worker will not start. A reservation does not shrink as the Task spends capacity: the next fresh reading reflects the spend, and until then the reservation is the conservative stand-in.
