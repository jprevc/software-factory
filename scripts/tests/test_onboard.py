"""Exercise both accounts and the GitHub handoff without a live installation."""
import hashlib
import importlib.machinery
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader("onboard", "host/factory-onboard")
specification = importlib.util.spec_from_loader(loader.name, loader)
assert specification
onboard = importlib.util.module_from_spec(specification)
sys.modules[loader.name] = onboard
loader.exec_module(onboard)


class Onboarding(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = Path(directory.name)
        self.owner = home / "owner"
        self.executor = home / "executor"
        self.state = home / "state"
        self.journal = home / "transfer.json"
        self.records = self.state / "factory-execute/cutover/acme__new"
        self.records.mkdir(parents=True)
        for account in (self.owner, self.executor):
            account.mkdir()
            (account / "run-targets").write_text("# original\nacme/other\n")
        (self.owner / "host.env").write_text("OTHER=keep\nFACTORY_PING_WAKE_REPOS=acme/other\n")
        (self.executor / "checks.json").write_text('{"acme/other":"keep"}')
        (self.executor / "claude-token").write_text("stub")
        (self.executor / "claude-token").chmod(0o600)
        (home / ".codex").mkdir()
        (home / ".local/bin").mkdir(parents=True)
        (home / ".local/bin/factory-execute").write_bytes(b"fixture")
        (self.state / "factory-isolation").mkdir()
        (self.state / "factory-isolation/results.txt").write_text("PASS fixture\n")
        self.plan = onboard.Plan("acme/new", "uv run pytest", "rev")
        self.routes: str | None = None
        self.actions: list[str] = []
        self.failure = ""
        self.enterContext(patch.object(onboard, "CONFIG", self.owner))
        self.enterContext(patch.object(onboard, "STATE", self.state))
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.object(onboard.os, "access", return_value=True))
        self.enterContext(patch.object(onboard.pwd, "getpwuid")).return_value.pw_name = "factory-exec"
        self.enterContext(patch.object(onboard, "_output", side_effect=self.output))
        self.enterContext(patch.object(onboard, "_executor", side_effect=self.worker))
        self.digest = hashlib.sha256(b"fixture").hexdigest()

    def worker(self, action: str, plan: object) -> None:
        with patch.object(onboard, "CONFIG", self.executor):
            onboard._worker(action, plan, self.digest)

    def output(self, *command: str) -> str:
        if command[0] == "docker":
            return "name=rootless"
        if command[0] == "systemctl" or command[:3] == ("gh", "issue", "list"):
            return ""
        if command[0].endswith("factory-execute") and command[1] == "verify":
            if self.failure == "verify":
                raise ValueError("offline check failed")
            return "checked"
        if command[:2] == ("gh", "api"):
            if "POST" in command:
                self.routes = command[-1].removeprefix("value=")
                self.actions.append("pause hosted")
            elif "DELETE" in command:
                self.routes = None
                self.actions.append("restore hosted")
            return json.dumps(self.routes) if self.routes is not None else ""
        if command[0].endswith("factory-execute"):
            self.assertEqual(self.routes, "steward,implement,triage")
            operation, route = command[1], command[-1]
            self.actions.append(f"{operation} {route}")
            if route == self.failure:
                raise ValueError("interrupted")
            record = self.records / f"{route}.json"
            if operation == "rollback":
                record.unlink()
            else:
                record.touch()
            return "done"
        raise AssertionError(command)

    def test_apply_retry_rollback(self) -> None:
        onboard._transfer(self.plan, self.journal, rollback=False)
        self.assertEqual(self.actions, ["pause hosted", "cutover steward", "cutover implement", "cutover triage"])
        saved = onboard.Plan(**json.loads(self.journal.read_text()))
        onboard._transfer(saved, self.journal, rollback=False)
        self.assertEqual(len(self.actions), 4)
        for account in (self.owner, self.executor):
            self.assertEqual((account / "run-targets").read_text().count("acme/new"), 1)
        self.assertIn("acme/other,acme/new", (self.owner / "host.env").read_text())
        self.assertEqual((self.executor / "local-implement").read_text(), "acme/new\n")
        onboard._transfer(self.plan, self.journal, rollback=True)
        self.assertEqual(self.actions[-4:], ["rollback triage", "rollback implement", "rollback steward", "restore hosted"])
        self.assertFalse(self.journal.exists())
        self.assertFalse(list(self.records.iterdir()))
        for account in (self.owner, self.executor):
            self.assertEqual((account / "run-targets").read_text(), "# original\nacme/other\n")
        self.assertEqual((self.owner / "host.env").read_text(), "OTHER=keep\nFACTORY_PING_WAKE_REPOS=acme/other\n")
        self.assertEqual(json.loads((self.executor / "checks.json").read_text()), {"acme/other": "keep"})

    def test_interruption_never_enables_two_writers(self) -> None:
        self.failure = "implement"
        with self.assertRaisesRegex(ValueError, "interrupted"):
            onboard._transfer(self.plan, self.journal, rollback=False)
        self.assertTrue(self.journal.exists())
        self.assertIsNotNone(self.routes)
        self.failure = "steward"
        with self.assertRaisesRegex(ValueError, "interrupted"):
            onboard._transfer(self.plan, self.journal, rollback=True)
        self.assertIsNotNone(self.routes)
        self.failure = ""
        onboard._transfer(self.plan, self.journal, rollback=True)
        self.assertIsNone(self.routes)

    def test_preserve_unmanaged_routes_and_settings(self) -> None:
        self.routes = "triage,steward"
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            onboard._transfer(self.plan, self.journal, rollback=False)
        self.routes = None
        (self.executor / "run-targets").write_text("Acme/New # keep\n")
        with self.assertRaisesRegex(ValueError, "existing executor"):
            onboard._transfer(self.plan, self.journal, rollback=False)
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.actions, [])

    def test_failed_baseline_before_routing(self) -> None:
        self.failure = "verify"
        with self.assertRaisesRegex(ValueError, "offline check failed"):
            onboard._transfer(self.plan, self.journal, rollback=False)
        self.assertIsNone(self.routes)
        self.assertNotIn("acme/new", (self.owner / "run-targets").read_text())
        onboard._transfer(self.plan, self.journal, rollback=True)
        self.assertFalse(self.journal.exists())

    def test_preview_has_no_effects(self) -> None:
        with (patch.object(sys, "argv", ["factory-onboard", "acme/new"]),
              patch.object(onboard, "_plan", return_value=self.plan), patch.object(onboard, "_transfer") as transfer):
            onboard._owner()
            transfer.assert_not_called()
        self.assertEqual(self.actions, [])
        self.assertFalse(self.journal.exists())

    def test_isolation_failure_blocks_configuration(self) -> None:
        (self.state / "factory-isolation/results.txt").write_text("FAIL fixture\n")
        with self.assertRaisesRegex(ValueError, "isolation"):
            onboard._transfer(self.plan, self.journal, rollback=False)
        self.assertEqual(self.actions, [])
        self.assertFalse(self.journal.exists())

    def test_plan_requests_the_root_tree_by_id(self) -> None:
        responses = [
            json.dumps({"full_name": "acme/new", "archived": False, "permissions": {"admin": True}}),
            "acme",
            json.dumps({"sha": "commit-id", "commit": {"tree": {"sha": "tree-id"}}}),
            json.dumps({"sha": "tree-id", "truncated": False, "tree": [
                {"type": "blob", "path": ".github/workflows/factory.yml", "sha": "caller"}]}),
        ]
        with (patch.object(onboard, "_output", side_effect=responses) as output,
              patch.object(onboard, "_blob", return_value="    uses: acme/software-factory/.github/workflows/factory.yml@main")):
            plan = onboard._plan("acme/new", checks="uv run pytest")
        output.assert_called_with("gh", "api", "repos/acme/new/git/trees/tree-id?recursive=1")
        self.assertEqual(plan.revision, "tree-id")

    def test_resume_repairs_only_matching_commit_and_preserves_checks(self) -> None:
        self.journal.write_text(json.dumps(onboard.asdict(self.plan)))
        with patch.object(onboard, "_head", return_value=onboard.Head("new", "other-tree")), self.assertRaisesRegex(ValueError, "changed"):
            onboard._resume(self.plan, self.journal)
        self.assertEqual(json.loads(self.journal.read_text()), onboard.asdict(self.plan))
        with patch.object(onboard, "_head", return_value=onboard.Head("rev", "tree-id")):
            repaired = onboard._resume(self.plan, self.journal)
            self.assertEqual(onboard._resume(repaired, self.journal), repaired)
        self.assertEqual(repaired.revision, "tree-id")
        self.assertEqual(repaired.checks, self.plan.checks)
        self.assertEqual(json.loads(self.journal.read_text()), onboard.asdict(repaired))

    def test_split_suggestions(self) -> None:
        trigger = "on:\n  pull_request:\njobs:\n"
        refresh = "  - run: uv lock --upgrade-package package\n  - run: uv run pytest\n  - run: uv run mypy ."
        extra = "\n  - run: uv run pytest && echo unexpected\n  - run: docker build ."
        checks, hosted = onboard._split_checks(trigger + refresh + extra, {})
        self.assertEqual(checks, "uv run pytest && uv run mypy .")
        self.assertIn("refresh", hosted)
        for prefix in ("on:\n  push:\n", "on:\n  pull_request_target:\n"):
            self.assertEqual(onboard._split_checks(prefix + refresh, {}), ("", ""))
        web = "on:\n  - pull_request\n  - run: uv sync --python 3.12 --group web --group dev\n  - run: uv run ruff check"
        self.assertEqual(onboard._split_checks(web, {})[0], "uv run ruff check")
        database = trigger + "    image: postgres:17\n  - run: scripts/check"
        self.assertEqual(onboard._split_checks(database, {}), ("", ""))
        self.assertEqual(onboard._split_checks(database, {"scripts/check": "sha"})[0],
                         "uv run ruff check . && uv run ruff format --check . && uv run mypy .")
        tools = trigger + "  - run: uvx ruff@0.17.7 check .\n  - run: uv run --with markdown==3.7 --with pytest==9.2.0 pytest tests"
        self.assertEqual(onboard._split_checks(tools, {}), ("", ""))
        self.assertIn("compileall", onboard._split_checks(tools, {"skills/a.py": "", "tests/b.py": ""})[0])

    def test_partial_transfer_requires_consent_and_can_roll_back(self) -> None:
        plan = onboard.replace(self.plan, hosted="database tests")
        args = ["factory-onboard", plan.repo, "--apply"]
        with patch.object(onboard, "_plan", return_value=plan), patch.object(sys, "argv", args):
            with self.assertRaisesRegex(ValueError, "explicit approval"):
                onboard._owner()
            self.assertEqual(self.actions, [])
            args.append("--split-checks")
            onboard._owner()
            args.pop()
            with self.assertRaisesRegex(ValueError, "explicit approval"):
                onboard._owner()
            args[-1] = "--rollback"
            onboard._owner()
            self.assertIsNone(self.routes)

    def test_check_detection(self) -> None:
        workflow = " - run: uv sync --python 3.12\n - run: uv run pytest\n   run: uv run mypy ."
        self.assertEqual(onboard._detect_checks(workflow), "uv run pytest && uv run mypy .")
        for extra in ("deploy", "uv run pytest && echo unexpected", "uv lock --upgrade", "|", "uv run --with custom pytest"):
            self.assertEqual(onboard._detect_checks(workflow + "\n - run: " + extra), "")


if __name__ == "__main__":
    unittest.main()
