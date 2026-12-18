"""scripts/instrumentation-due lists follow-ups whose observation window has ended."""
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "instrumentation-due"


def run(open_dir: Path, today: str) -> list[str]:
    out = subprocess.run([str(SCRIPT), str(open_dir), "--today", today], capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def test_lists_only_follow_ups_past_their_window(tmp_path: Path) -> None:
    marker = "<!-- instrumentation-followup observe-until={} -->"
    (tmp_path / "issue-7.md").write_text("Revisit counter\n" + marker.format("2027-01-10"))
    (tmp_path / "issue-9.md").write_text("Revisit timer\n" + marker.format("2027-02-01"))
    (tmp_path / "issue-12.md").write_text("A plain issue that mentions instrumentation-followup")
    assert run(tmp_path, "2027-01-10") == ["7 2027-01-10"]
    assert run(tmp_path, "2027-01-09") == []
    assert run(tmp_path, "2027-03-01") == ["7 2027-01-10", "9 2027-02-01"]
