"""M03-T05: live progress log + status snapshot."""

import io
import json

from agent.progress import Progress


def test_progress_lines_and_status_snapshot(tmp_path):
    buf = io.StringIO()
    p = Progress(tmp_path, stream=buf)
    p.phase("decide", "mistral:latest", 3)
    p.skip("case_1", "draft or row already done")
    p.start("case_2")
    snap = json.loads((tmp_path / "status.json").read_text())
    assert snap["current"] == "case_2" and snap["model"] == "mistral:latest" and snap["phase"] == "decide"
    p.done("case_2", "ok")
    p.start("case_3")
    p.done("case_3", "error ValueError")
    p.end()
    snap = json.loads((tmp_path / "status.json").read_text())
    assert (snap["ok"], snap["failed"], snap["skipped"], snap["pending"], snap["current"]) == (1, 1, 1, 0, None)
    log = (tmp_path / "progress.log").read_text()
    assert "[decide] 2/3 case_2 · mistral:latest · running" in log and "case_3 · error ValueError" in log
    assert buf.getvalue().count("\n") == log.count("\n") == 7
