"""The `session` command: how an interactive Claude or Codex session registers, claims work and reports activity.

A session's own operations need its credential (`FACTORY_SESSION_TOKEN`, printed once by `register`). `expire` and `reconcile`
are the Owner's and the scheduler's: no session credential opens them.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core import delegation, handoffs, model_setting, sessions
from core.github import Client, TokenError, mint_token, urllib_transport
from core.models import WorkClaim


class Command(BaseCommand):
    """Registers a session, claims and releases conflicting work, and reconciles claims that expired."""

    help = "Register a session (`register`), report `activity`, `claim`, `renew` or `release` work, `end` it; Owner: `expire`, `reconcile`."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declares one subcommand per action."""
        sub = parser.add_subparsers(dest="action", required=True, title="actions", metavar="action")
        reg = sub.add_parser("register", help="register a session and print its credential", description="Register a session; the credential is printed once.")
        reg.add_argument("session", help="the provider's session id")
        reg.add_argument("--provider", required=True, choices=sorted(sessions.PROVIDERS), help="claude or codex")
        reg.add_argument("--repo", required=True, help="owner/name of the repo")
        reg.add_argument("--directory", default="", help="working directory")
        reg.add_argument("--model", default="", help="model name")
        reg.add_argument("--reasoning", default="", help="reasoning setting")
        reg.add_argument("--task", type=int, default=None, help="id of the Task it works on")
        reg.add_argument("--continues", default="", help="id of the closed session this one continues, to receive its delegated results")
        reg.add_argument("--activity", default="", help="what it is doing")
        act = sub.add_parser("activity", help="note what the session is doing and renew its claims", description="Record activity; this renews the session's claims.")
        act.add_argument("session", help="the session id")
        act.add_argument("note", help="what it is doing")
        end = sub.add_parser("end", help="end the session and release its claims", description="End the session; its claims are released.")
        end.add_argument("session", help="the session id")
        claim = sub.add_parser("claim", help="claim conflicting work", description="Claim implementation or decision work; exits 1 when another holder has it.")
        claim.add_argument("session", help="the session id")
        claim.add_argument("kind", help="implementation, decision, research or review")
        claim.add_argument("subject", help="what the work is on, such as #12 or a decision name")
        claim.add_argument("--wayfinder", action="store_true", help="mirror the claim on GitHub")
        renew = sub.add_parser("renew", help="renew a claim", description="Extend a claim that has not expired.")
        renew.add_argument("session", help="the session id")
        renew.add_argument("claim", type=int, help="id of the claim")
        rel = sub.add_parser("release", help="release a claim", description="Give up a claim.")
        rel.add_argument("session", help="the session id")
        rel.add_argument("claim", type=int, help="id of the claim")
        dele = sub.add_parser("delegate", help="queue supporting research or review work", description="Delegate bounded work as a child of the session's Task; exits 1 when policy denies it.")
        dele.add_argument("session", help="the session id")
        dele.add_argument("role", help="research or review")
        dele.add_argument("ask", help="what to find out or check")
        dele.add_argument("--needs", type=int, action="append", default=[], help="id of a child that must finish first (repeatable)")
        kids = sub.add_parser("children", help="list the work the session delegated", description="List delegated work, its status and whether its result was delivered.")
        kids.add_argument("session", help="the session id")
        got = sub.add_parser("collect", help="receive results that have finished", description="Print results not yet delivered, from this session and any it continues; each is printed once.")
        got.add_argument("session", help="the session id")
        wait = sub.add_parser("wait", help="give up the execution slot while waiting on delegated work", description="Release the slot of the session's Task while a delegated child is open; exits 1 when there is nothing to wait for.")
        wait.add_argument("session", help="the session id")
        res = sub.add_parser("resume", help="take an execution slot back before carrying on", description="Reacquire the slot given up by wait; exits 1 while none is free, so run it again later.")
        res.add_argument("session", help="the session id")
        ck = sub.add_parser("checkpoint", help="save a handoff at a milestone, interruption or handover", description="Save a private structured handoff. Works offline and with the integration disabled (FACTORY_SESSIONS=off).")
        ck.add_argument("session", help="the session id")
        ck.add_argument("kind", choices=sorted(handoffs.KINDS))
        ck.add_argument("summary", help="what is done and what is next")
        ck.add_argument("--provider", required=True, choices=sorted(sessions.PROVIDERS))
        ck.add_argument("--repo", required=True)
        ck.add_argument("--decision", action="append", default=[], help="an unresolved decision (repeatable)")
        ck.add_argument("--artifact", action="append", default=[], help="a file produced or changed (repeatable)")
        ck.add_argument("--pr", type=int, default=None)
        ck.add_argument("--directory", default=".", help="the workspace")
        ck.add_argument("--facts-stdin", action="store_true", help="read the workspace's facts as JSON on stdin, sent from the session's own host")
        ls = sub.add_parser("handoffs", help="list a repo's handoffs, newest first", description="List saved handoffs.")
        ls.add_argument("--repo", required=True)
        ls.add_argument("--handoff", default="", help="only this handoff or session id")
        ls.add_argument("--json", action="store_true", help="print the full records as JSON, which a session on another host reads to know what to measure")
        take = sub.add_parser("takeover", help="resume a handoff after verifying it", description="Verify a handoff against the workspace and GitHub, show what changed and the open decisions; exits 1 while it is pending.")
        take.add_argument("--repo", required=True)
        take.add_argument("--handoff", default="", help="a handoff or session id; default the newest")
        take.add_argument("--as", dest="as_session", required=True, help="the resuming session id")
        take.add_argument("--provider", required=True, choices=sorted(sessions.PROVIDERS))
        take.add_argument("--directory", default=".")
        take.add_argument("--facts-stdin", action="store_true", help="read the workspace's facts as JSON on stdin")
        take.add_argument("--offline", action="store_true", help="skip GitHub")
        settle = sub.add_parser("settle", help="reconcile a pending handoff after reconnecting", description="Verify again; a conflict needs --outcome saying how it was settled.")
        settle.add_argument("--repo", required=True)
        settle.add_argument("--handoff", default="")
        settle.add_argument("--outcome", default="")
        settle.add_argument("--directory", default=".")
        settle.add_argument("--facts-stdin", action="store_true", help="read the workspace's facts as JSON on stdin")
        settle.add_argument("--offline", action="store_true")
        sub.add_parser("expire", help="Owner: lapse overdue claims into reconciliation", description="Move claims past their expiry to reconciling, then retry Wayfinder claims whose GitHub mirror failed. A timer runs it.")
        rec = sub.add_parser("reconcile", help="Owner: record what an expired holder left and free the subject", description="Free a reconciling claim.")
        rec.add_argument("claim", type=int, help="id of the claim")
        rec.add_argument("outcome", help="what the holder left behind")

    def handle(self, *args: Any, **options: Any) -> None:
        """Does the chosen action, authenticating the session where the action is a session's own."""
        action = options["action"]
        if action == "register":
            try:
                session, token = sessions.register(options["session"], provider=options["provider"], repo=options["repo"], directory=options["directory"],
                                                   model=options["model"], reasoning=options["reasoning"], task_id=options["task"], activity=options["activity"],
                                                   continues=options["continues"])
            except sessions.Denied as e:
                raise CommandError(str(e)) from e
            self.stdout.write(f"registered {session.session_id}\nFACTORY_SESSION_TOKEN={token}")
            return
        if action in {"checkpoint", "handoffs", "takeover", "settle"}:
            self._handoff(action, options)
            return
        if handoffs.disabled():
            raise CommandError("session integration is disabled (FACTORY_SESSIONS=off); handoffs still work")
        if action == "expire":
            self.stdout.write(f"{sessions.expire_due()} claim(s) now reconciling")
            if WorkClaim.objects.filter(wayfinder=True, mirrored=False).exists():
                try:
                    self.stdout.write(f"{sessions.mirror_pending(model_setting.make_client())} wayfinder claim(s) mirrored")
                except TokenError as e:
                    self.stderr.write(f"mirror retry skipped: {e}")
            return
        if action == "reconcile":
            self.stdout.write("freed" if sessions.reconcile(options["claim"], options["outcome"]) else "nothing to reconcile")
            return
        try:
            session = sessions.authenticate(options["session"], os.environ.get("FACTORY_SESSION_TOKEN", ""))
        except sessions.Denied as e:
            raise CommandError(str(e)) from e
        if action == "activity":
            sessions.record_activity(session, options["note"])
        elif action == "end":
            sessions.end(session)
        elif action == "claim":
            if blocked := handoffs.pending_for(session.session_id, session.repo):
                raise CommandError(f"reconcile handoff {blocked[0]} first (session settle)")
            row = sessions.claim(session.session_id, session.repo, options["kind"], options["subject"], wayfinder=options["wayfinder"])
            if row is None:
                held = sessions.holder_of(session.repo, options["kind"], options["subject"])
                raise CommandError(f"another holder has this work: {held}" if held else "another holder has this work")
            self.stdout.write(f"claimed {row.pk} until {row.expires_at.isoformat()}")
        elif action == "delegate":
            try:
                child = delegation.delegate(session, role=options["role"], ask=options["ask"], needs=options["needs"])
            except delegation.Refused as e:
                raise CommandError(str(e)) from e
            self.stdout.write(f"delegated {child.pk}")
        elif action == "children":
            for c in delegation.children(session):
                self.stdout.write(f"{c.id} {c.role} {c.status} needs={list(c.needs)} delivered={c.delivered}")
        elif action == "collect":
            for task in delegation.collect(session):
                self.stdout.write(f"result of {task.pk} ({task.status}):\n{task.result}")
        elif action == "wait":
            if session.task_id is None or not delegation.yield_slot(session.task_id):
                raise CommandError("nothing to wait for: the Task is not running or has no open delegated work")
            self.stdout.write("slot released")
        elif action == "resume":
            if session.task_id is None or not delegation.reclaim_slot(session.task_id):
                raise CommandError("no execution slot is free yet; try again shortly")
            self.stdout.write("slot held")
        elif action == "renew":
            if not sessions.renew(options["claim"], session.session_id):
                raise CommandError("claim is not renewable: it expired or is not yours")
        elif action == "release" and not sessions.release(options["claim"], session.session_id):
            raise CommandError("nothing to release")

    def _handoff(self, action: str, options: dict[str, Any]) -> None:
        """The handoff actions, which need no credential and no network: a handoff is a private local file on this host.

        The workspace is read where the session is: from `--directory` here, or from the facts `factory-session` sends on stdin.
        """
        facts = json.loads(sys.stdin.read() or "{}") if options.get("facts_stdin") else None
        try:
            if action == "checkpoint":
                saved = handoffs.save(session=options["session"], provider=options["provider"], repo=options["repo"], kind=options["kind"],
                                      summary=options["summary"], workdir=Path(options["directory"]), decisions=options["decision"],
                                      artifacts=options["artifact"], pr=options["pr"], facts=facts)
                self.stdout.write(f"saved {saved['id']}")
            elif action == "handoffs":
                rows = handoffs.all_handoffs(repo=options["repo"])
                if options["handoff"]:
                    rows = [h for h in rows if options["handoff"] in (h["id"], h["session"])]
                if options["json"]:
                    self.stdout.write(json.dumps(rows))
                for h in [] if options["json"] else rows:
                    self.stdout.write(f"{h['id']} {h['kind']} {h['summary'][:80]} reconcile={h['reconcile']}")
            else:
                client = None if options["offline"] else self._client()
                if action == "takeover":
                    report = handoffs.resume(options["handoff"], repo=options["repo"], as_session=options["as_session"], as_provider=options["provider"],
                                             workdir=Path(options["directory"]), client=client, facts=facts)
                else:
                    report = handoffs.reconcile(options["handoff"], repo=options["repo"], workdir=Path(options["directory"]), client=client,
                                                outcome=options["outcome"], facts=facts)
                self.stdout.write("\n".join(report.lines()))
                if report.pending:
                    raise CommandError("handoff is pending")
        except handoffs.HandoffError as e:
            raise CommandError(str(e)) from e

    def _client(self) -> Client | None:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            try:
                token = mint_token()
            except (OSError, subprocess.SubprocessError):
                # An unavailable host credential leaves the handoff pending for a later retry.
                return None
        return Client(urllib_transport, token) if token else None
