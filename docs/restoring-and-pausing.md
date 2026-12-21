# Pausing and restoring

How to stop the factory and how to bring it back. Names only: no hosts, values or measurements belong here. The commands and their details are in [`host/README.md`](../host/README.md).

## Pause

- **All new work.** `manage.py scheduler pause "reason"` in the dashboard's checkout. The pause lives in the database and survives a restart. It stops new starts and leaves running work alone. `scheduler resume` lifts it.
- **Deploys.** `factory-autodeploy` has its own pause marker ([how it works](how-it-works.md#loop-2-production--incident--pr-and-merge--deploy)).
- **One route on one repo.** `factory-execute rollback OWNER/REPO ROUTE` ends that route's polling and event dispatch, and the route is dropped from the repo's `FACTORY_LOCAL_ROUTES`. With the retired hosted workflows still in the tree, the hosted router takes the route back. Feedback no local round answered stays pending.
- **The rollout.** One switch on the dashboard's Tasks tab. It is off, and stays off: every route is already local ([ADR 0028](adr/0028-the-factory-moves-routes-by-itself.md), superseded in its proving and order rules by the Owner's decision of 2026-12-21).

Pausing never merges, closes or force-pushes anything, and a paused factory loses no history.

## Restore

1. **Records.** `factory-backup restore FILE DEST` unpacks an encrypted off-host backup into an empty directory, verifies it against its manifest, pauses the restored scheduler and marks it `RESTORED-UNRECONCILED`. Dispatch stays off until the Owner has reconciled surviving processes, workspaces and GitHub, then runs `scheduler resume`. Uncertain operations are never replayed. `factory-backup drill` rehearses this on a machine that holds the private key.
2. **Code.** `deploy-factory-host` pinned to an earlier revision puts a known good one back.
3. **Routes.** Re-run `factory-execute cutover OWNER/REPO ROUTE` to drain, reconcile and replay a route, or `factory-onboard OWNER/REPO` for a repo.
4. **Falling back to hosted.** Only while the hosted workflows are still in the tree: drop the route from `FACTORY_LOCAL_ROUTES`, and the hosted router runs it again with the repo's Actions secrets. There is no automatic failover. Once the Owner has approved removing the workflows, restore goes through steps 1 to 3.
