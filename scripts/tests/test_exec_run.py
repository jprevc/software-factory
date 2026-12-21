"""The launcher boundary: factory-exec-run checks the Task values the scheduler passes and hands only valid ones to factory-execute."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

RUN = Path("host/factory-exec-run").resolve()
KINDS = ("sweep", "probe", "implementation", "security-sweep", "task")


class ExecRun(unittest.TestCase):
    def run_worker(self, **task: str) -> tuple[int, str]:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as home:
            exe = Path(home) / ".local/bin/factory-execute"
            exe.parent.mkdir(parents=True)
            exe.write_text('#!/bin/sh\necho "args=$* kind=${FACTORY_TASK_KIND-unset} number=${FACTORY_TASK_NUMBER-unset}"\n')
            exe.chmod(0o755)
            env = {"PATH": os.environ["PATH"], "FACTORY_TEST_HOME": home, **{f"FACTORY_TASK_{k.upper()}": v for k, v in task.items()}}
            # The script finds its home with getent; an exported function stands in for it, so the stub executor is the one that runs.
            wrapper = f'getent() {{ echo "x:x:0:0::{home}:/bin/sh"; }}; export -f getent; exec "$0" worker'
            p = subprocess.run(["bash", "-c", wrapper, str(RUN)], env=env, capture_output=True, text=True)
            return p.returncode, p.stdout + p.stderr

    def test_every_kind_reaches_the_executor(self) -> None:
        for kind in KINDS:
            code, out = self.run_worker(id="5", repo="acme/app", number="0", kind=kind)
            self.assertEqual(code, 0, out)
            self.assertIn(f"args=worker kind={kind} number=0", out)

    def test_a_run_without_a_kind_is_unchanged(self) -> None:
        code, out = self.run_worker(id="5", repo="acme/app", number="0")
        self.assertEqual(code, 0, out)
        self.assertIn("kind=unset", out)

    def test_a_bad_kind_or_value_is_refused_before_the_executor_runs(self) -> None:
        for task in ({"kind": "bogus"}, {"kind": "sweep; id"}, {"kind": "Sweep"}, {"number": "x"}, {"repo": "no-slash"}, {"id": ""}):
            code, out = self.run_worker(**{"id": "5", "repo": "acme/app", "number": "0", "kind": "sweep", **task})
            self.assertEqual(code, 2, (task, out))
            self.assertIn("refused", out)
            self.assertNotIn("args=", out)


if __name__ == "__main__":
    unittest.main()
