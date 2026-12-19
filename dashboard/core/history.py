"""The Board's private history in Django records, with provenance, and the proof that it can be restored (stage 6).

`import_board` reads an export of the Board's issues (`gh issue list --json number,title,body,labels,state,createdAt,closedAt,comments`)
and stores each incident, retro, report and security finding as a BoardRecord keyed by its source, so running it again changes nothing
and replaying it after the Board moved on updates only what changed. Nothing is ever deleted from the store or the source: the Board
stays the prior store until the Owner retires it, and a run that finds a discrepancy is recorded as paused and blocks `ready_to_retire`.
`reconcile` and every report here carry counts and source numbers only, never record text (ADR 0008).

`backup` writes the records encrypted (GnuPG symmetric AES-256, which authenticates what it decrypts) to a destination the Owner chose
off-host; `verify_restore` proves a backup decrypts and matches the live store, and `restore` rebuilds an empty store from it.
"""

import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from django.db import transaction
from django.utils import timezone

from .models import BoardImport, BoardRecord

KIND_LABELS = ("incident", "security", "retro", "report")  # the Board's labels, in the order that wins when an issue has several
REF = re.compile(r"(?<![\w/])#(\d+)\b")  # a bare #N in a Board issue points at another Board issue
EXTERNAL_REF = re.compile(r"\b([\w.-]+/[\w.-]+)#(\d+)\b")  # owner/repo#N points at an app repo's issue or PR
FIELDS = ("kind", "number", "title", "body", "state", "labels", "comments", "links", "external_links", "opened_at", "closed_at")


class HistoryError(RuntimeError):
    """An import, backup or restore could not be trusted; the message never carries record text."""


@dataclass
class Reconciliation:
    """What one import found, as numbers and source numbers only."""

    source_total: int = 0
    classified: int = 0
    skipped: list[int] = field(default_factory=list)  # issues with no Board label: left behind, listed by number
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    stored: int = 0  # records in the store after this run that came from this source
    duplicates: list[list[int]] = field(default_factory=list)  # groups of numbers whose title and body match: kept, flagged
    unresolved_links: list[tuple[int, int]] = field(default_factory=list)  # (record, the Board number it names that was not exported)
    mismatched: list[int] = field(default_factory=list)  # records whose stored content differs from the source after import
    discrepancies: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        """True when nothing disagrees: the counts, the content and the relationships all reconcile."""
        return not self.discrepancies

    def summary(self) -> str:
        """Returns one line of numbers."""
        return (f"{self.source_total} exported, {self.classified} classified, {len(self.skipped)} skipped, {self.created} created, {self.updated} updated, "
                f"{self.unchanged} unchanged, {len(self.duplicates)} duplicate groups, {len(self.unresolved_links)} unresolved links, "
                f"{len(self.discrepancies)} discrepancies")


def classify(issue: dict[str, Any]) -> str | None:
    """Returns the Board kind an issue's labels name, or None when it has none."""
    names = {(label["name"] if isinstance(label, dict) else str(label)) for label in issue.get("labels", [])}
    return next((kind for kind in KIND_LABELS if kind in names), None)


def _normal(issue: dict[str, Any], kind: str) -> dict[str, Any]:
    """Maps one exported issue to the fields a BoardRecord keeps, so equal sources always give equal content."""
    text = f"{issue.get('title', '')}\n{issue.get('body') or ''}"
    comments = [{"author": (c.get("author") or {}).get("login", "") if isinstance(c.get("author"), dict) else (c.get("author") or ""),
                 "body": c.get("body") or "", "at": c.get("createdAt") or c.get("created_at") or ""} for c in issue.get("comments", [])]
    text += "".join(f"\n{c['body']}" for c in comments)
    own = int(issue["number"])
    return {
        "kind": kind, "number": own, "title": issue.get("title", "")[:300], "body": issue.get("body") or "",
        "state": str(issue.get("state", "")).lower(), "labels": sorted({(label["name"] if isinstance(label, dict) else str(label))
                                                                         for label in issue.get("labels", [])}),
        "comments": comments,
        "links": sorted({int(n) for n in REF.findall(text)} - {own}),
        "external_links": sorted({f"{repo}#{n}" for repo, n in EXTERNAL_REF.findall(text)}),
        "opened_at": _iso(issue.get("createdAt") or issue.get("created_at")), "closed_at": _iso(issue.get("closedAt") or issue.get("closed_at")),
    }


def content_hash(content: dict[str, Any]) -> str:
    """Returns a stable digest of a record's content."""
    return hashlib.sha256(json.dumps({k: content[k] for k in FIELDS}, sort_keys=True, default=str).encode()).hexdigest()


def _when(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def _iso(value: str | None) -> str | None:
    """Returns a timestamp in one spelling, so the hash of a record is the same before it is stored and after it is read back."""
    when = _when(value)
    return when.isoformat() if when else None


def import_board(issues: list[dict[str, Any]], board: str, *, now: datetime | None = None) -> Reconciliation:
    """Stores the export's classified issues, then reconciles the store against it and records the run.

    Safe to run again and to run on a newer export: a record whose content changed is updated, one that did not is left alone, and one the
    export no longer holds stays. A discrepancy pauses the migration (the run is recorded as paused); it never removes anything.
    """
    found = Reconciliation(source_total=len(issues))
    wanted: dict[int, dict[str, Any]] = {}
    for issue in issues:
        kind = classify(issue)
        if kind is None:
            found.skipped.append(int(issue["number"]))
            continue
        number = int(issue["number"])
        if number in wanted:
            found.discrepancies.append(f"issue {number} appears twice in the export")
            continue
        wanted[number] = _normal(issue, kind)
    found.classified = len(wanted)
    with transaction.atomic():
        for number, content in wanted.items():
            digest = content_hash(content)
            record = BoardRecord.objects.filter(board=board, number=number).first()
            fields = {**{k: v for k, v in content.items() if k not in ("opened_at", "closed_at")},
                      "opened_at": _when(content["opened_at"]), "closed_at": _when(content["closed_at"]), "content_hash": digest}
            if record is None:
                BoardRecord.objects.create(board=board, **fields)
                found.created += 1
            elif record.content_hash != digest:
                for name, value in fields.items():
                    setattr(record, name, value)
                record.save()
                found.updated += 1
            else:
                found.unchanged += 1
        _reconcile(found, board, wanted)
        BoardImport.objects.create(board=board, at=now or timezone.now(), source_total=found.source_total, classified=found.classified,
                                   skipped=len(found.skipped), created=found.created, updated=found.updated, unchanged=found.unchanged,
                                   discrepancies=found.discrepancies, status="verified" if found.clean else "paused")
    return found


def _reconcile(found: Reconciliation, board: str, wanted: dict[int, dict[str, Any]]) -> None:
    """Checks the store against the source: counts, content, relationships and duplicates."""
    stored = {r.number: r for r in BoardRecord.objects.filter(board=board, number__in=wanted)}
    found.stored = len(stored)
    if len(stored) != len(wanted):
        found.discrepancies.append(f"{len(wanted)} classified but {len(stored)} stored")
    found.mismatched = sorted(n for n, c in wanted.items() if n in stored and stored[n].content_hash != content_hash(c))
    if found.mismatched:
        found.discrepancies.append(f"{len(found.mismatched)} records differ from the source after import")
    found.unresolved_links = sorted((n, to) for n, c in wanted.items() for to in c["links"] if to not in wanted)
    if found.unresolved_links:
        found.discrepancies.append(f"{len(found.unresolved_links)} links name a Board issue that was not imported")
    by_text: dict[str, list[int]] = {}
    for n, c in wanted.items():
        by_text.setdefault(hashlib.sha256(f"{c['title']}\n{c['body']}".encode()).hexdigest(), []).append(n)
    found.duplicates = sorted(sorted(group) for group in by_text.values() if len(group) > 1)


def migration_status(board: str) -> str:
    """Returns `none` before any import, else the latest run's status: `verified` or `paused`."""
    last = BoardImport.objects.filter(board=board).order_by("-id").first()
    return last.status if last else "none"


def ready_to_retire(board: str) -> bool:
    """True only when the latest import reconciled cleanly and a restored backup matched; retiring itself is the final transfer's job."""
    last = BoardImport.objects.filter(board=board).order_by("-id").first()
    return bool(last and last.status == "verified" and last.restore_verified_at and last.restore_verified_at >= last.at)


def _snapshot() -> list[dict[str, Any]]:
    return [{"board": r.board, **{f: _plain(getattr(r, f)) for f in (*FIELDS, "content_hash")}} for r in BoardRecord.objects.order_by("board", "number")]


def _plain(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _gpg(args: list[str], passphrase_file: Path, data: bytes) -> bytes:
    if not passphrase_file.is_file() or not passphrase_file.read_text().strip():
        raise HistoryError("the passphrase file is missing or empty")
    with tempfile.TemporaryDirectory() as home:  # a throwaway keyring: nothing of the host's is read or written
        os.chmod(home, 0o700)
        done = subprocess.run(["gpg", "--homedir", home, "--batch", "--yes", "--quiet", "--pinentry-mode", "loopback", "--passphrase-file",
                               str(passphrase_file), *args], input=data, capture_output=True, check=False)
    if done.returncode != 0:
        raise HistoryError("gpg refused: wrong passphrase, damaged backup or gpg missing")
    return done.stdout


def backup(destination: Path, passphrase_file: Path, *, now: datetime | None = None) -> Path:
    """Writes the store encrypted into `destination` (owner-only) and returns the file. The destination is the Owner's off-host choice."""
    stamp = (now or timezone.now()).strftime("%Y%m%dT%H%M%SZ")
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps({"version": 1, "records": _snapshot()}, sort_keys=True).encode()
    target = destination / f"board-history-{stamp}.json.gpg"
    encrypted = _gpg(["--symmetric", "--cipher-algo", "AES256", "--output", "-"], passphrase_file, payload)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(encrypted)
    return target


def _open(path: Path, passphrase_file: Path) -> list[dict[str, Any]]:
    try:
        decoded = json.loads(_gpg(["--decrypt"], passphrase_file, path.read_bytes()))
    except (OSError, ValueError) as error:
        raise HistoryError("the backup could not be read") from error
    if decoded.get("version") != 1:
        raise HistoryError("the backup has an unknown version")
    records: list[dict[str, Any]] = decoded["records"]
    return records


def verify_restore(path: Path, passphrase_file: Path, board: str) -> list[str]:
    """Decrypts the backup into memory and compares it with the live store: returns the discrepancies (none means the restore is proven).

    Each backed-up record is rebuilt and its content hash recomputed, so a backup that decrypts but does not hold what the store holds
    is caught. A clean result stamps the latest import so `ready_to_retire` can see it.
    """
    problems: list[str] = []
    backed = {(r["board"], r["number"]): r for r in _open(path, passphrase_file) if r["board"] == board}
    live = {(r.board, r.number): r.content_hash for r in BoardRecord.objects.filter(board=board)}
    if set(backed) != set(live):
        problems.append(f"{len(backed)} records in the backup but {len(live)} in the store")
    for key, record in backed.items():
        if content_hash(record) != record["content_hash"]:
            problems.append(f"record {key[1]} does not match its own hash")
        elif key in live and live[key] != record["content_hash"]:
            problems.append(f"record {key[1]} differs from the store")
    if not problems:
        last = BoardImport.objects.filter(board=board).order_by("-id").first()
        if last is not None:
            last.restore_verified_at = timezone.now()
            last.save(update_fields=["restore_verified_at"])
    return problems


def restore(path: Path, passphrase_file: Path) -> int:
    """Rebuilds the records from a backup into a store that holds none of them; returns how many. It never overwrites."""
    records = _open(path, passphrase_file)
    for record in records:
        if content_hash(record) != record["content_hash"]:
            raise HistoryError("the backup holds a record that does not match its hash")
    with transaction.atomic():
        if BoardRecord.objects.filter(board__in={r["board"] for r in records}).exists():
            raise HistoryError("the store already holds records of this board; restore only into an empty store")
        BoardRecord.objects.bulk_create([BoardRecord(**{**{k: v for k, v in r.items() if k not in ("opened_at", "closed_at")},
                                                         "opened_at": _when(r["opened_at"]), "closed_at": _when(r["closed_at"])}) for r in records])
    return len(records)
