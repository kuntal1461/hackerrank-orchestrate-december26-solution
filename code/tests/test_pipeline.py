"""M02-T06: thin offline pipeline end to end on the synthetic dataset: rows, traces, resume, invalidation, isolation."""

import csv
import json
import shutil
import sqlite3

import pytest

from agent.config import CODE_DIR, REPO_ROOT, Paths, load_settings
from agent.output.models import PlanRow
from agent.output.writer import RowStore
from agent.pipeline import BASELINE_LABEL, MODE_OFFLINE, run_fingerprint, run_pipeline
from tests import synthetic_dataset

REAL = REPO_ROOT / "dataset"
EXAMPLE = CODE_DIR / "config" / "settings.example.toml"


def _settings(tmp, dataset, environ=None):
    s = load_settings(EXAMPLE, environ=environ or {})
    return s.model_copy(update={"paths": Paths(dataset_dir=dataset, requests_csv=dataset / "marketing_requests.csv",
                                               output_csv=tmp / "submission" / "output.csv",
                                               traces_dir=tmp / "traces", work_dir=tmp / "work")})


@pytest.fixture()
def env(tmp_path):
    ds = synthetic_dataset.build(REAL, tmp_path / "ds")
    return tmp_path, ds, _settings(tmp_path, ds)


def _rows(path):
    with path.open(encoding="utf-8", newline="") as fh:
        return {r["case_id"]: r for r in csv.DictReader(fh)}


def test_end_to_end_offline_run(env):
    tmp, ds, s = env
    res = run_pipeline(s, run_id="t1")
    assert res.failed == {} and not res.interrupted and res.contract_ok is True
    assert sorted(res.processed) == ["c_empty", "c_main", "c_other"]
    out = tmp / "work" / "offline" / "output.csv"
    assert res.output_csv == str(out) and not (tmp / "submission" / "output.csv").exists()
    rows = _rows(out)
    main = json.loads(rows["c_main"]["allocations_json"])
    # (ad_x, sc_a): CPO 50/8 = 6.25, bad_rate 5% <= 10%, ad cap al_now $30 binds; ad_y is pending -> not funded
    assert [(a["ad_variant_id"], a["scope"]["scope_id"], a["allocation_usd"]) for a in main] == [("ad_x", "sc_a", 30)]
    assert float(rows["c_main"]["unallocated_budget_usd"]) == 70
    assert json.loads(rows["c_other"]["allocations_json"]) == [] and json.loads(rows["c_empty"]["allocations_json"]) == []
    assert "not the AI agent" in rows["c_main"]["rationale"]
    refs = {r["source_id"] if isinstance(r, dict) else r for r in json.loads(rows["c_main"]["evidence_refs_json"])}
    assert {"dl_1", "al_now"} <= {x for r in refs for x in ([r] if isinstance(r, str) else r)}
    assert "dl_future" not in json.dumps(rows["c_main"])  # after-cutoff record never cited
    manifest = json.loads((tmp / "work" / "offline" / "manifest.json").read_text())
    assert manifest["label"] == BASELINE_LABEL and manifest["mode"] == MODE_OFFLINE


def test_traces_complete_and_zero_cost(env):
    tmp, _, s = env
    run_pipeline(s, run_id="t2")
    traces = tmp / "work" / "offline" / "traces"
    files = [p for p in traces.rglob("*.jsonl") if p.name != "usage.jsonl"]
    assert len(files) == 3
    for p in files:
        events = [json.loads(line)["type"] for line in p.read_text().splitlines()]
        assert events[0] == "case_start" and events[-1] == "case_end"
        assert {"context_built", "tool_call", "allocation", "validation"} <= set(events)
    usage = [json.loads(line) for p in traces.rglob("usage.jsonl") for line in p.read_text().splitlines()]
    assert all(u.get("cost_usd", 0) == 0 for u in usage)
    text = "".join(p.read_text() for p in traces.rglob("*.json*"))
    assert "SECRET_LABEL" not in text  # evaluation labels never reach the pipeline


def test_interrupted_run_resumes(env):
    _, _, s = env
    first = run_pipeline(s, max_cases=1, run_id="r1")
    assert first.interrupted and len(first.processed) == 1 and first.output_csv is None
    second = run_pipeline(s, run_id="r2")
    assert second.skipped_resumed == first.processed and len(second.processed) == 2 and second.contract_ok


def test_config_change_invalidates_saved_rows(env):
    tmp, ds, s = env
    run_pipeline(s, run_id="c1")
    changed = s.model_copy(update={"limits": s.limits.model_copy(update={"max_revisions": s.limits.max_revisions + 1})})
    assert run_fingerprint(changed, MODE_OFFLINE)[0] != run_fingerprint(s, MODE_OFFLINE)[0]
    again = run_pipeline(changed, run_id="c2")
    assert again.skipped_resumed == [] and len(again.processed) == 3
    same = run_pipeline(changed, run_id="c3")
    assert len(same.skipped_resumed) == 3 and same.processed == []


def test_dataset_change_invalidates(tmp_path):
    ds = synthetic_dataset.build(REAL, tmp_path / "ds")
    s = _settings(tmp_path, ds)
    before = run_fingerprint(s, MODE_OFFLINE)[0]
    con = sqlite3.connect(ds / "ad_limits.sqlite")
    con.execute("UPDATE ad_limits SET max_spend_usd = 31 WHERE limit_id = 'al_now'")
    con.commit()
    con.close()
    assert run_fingerprint(s, MODE_OFFLINE)[0] != before
    shutil.rmtree(ds)


def test_mode_and_fingerprint_isolate_rows(tmp_path):
    store = RowStore(tmp_path, fingerprint="fp1", mode=MODE_OFFLINE)
    row = PlanRow(case_id="c1", allocations=[], unallocated_budget_usd=10, decision_metrics=[],
                  creative_recommendations=[], comparisons=[], evidence_refs=[], rationale="r")
    store.put(row, run_id="r")
    assert store.get("c1") is not None
    assert RowStore(tmp_path, fingerprint="fp1", mode="agent").get("c1") is None  # baseline rows never reused as AI rows
    assert RowStore(tmp_path, fingerprint="fp2", mode=MODE_OFFLINE).get("c1") is None
    assert run_fingerprint(load_settings(EXAMPLE, environ={}), "agent")[0] != \
        run_fingerprint(load_settings(EXAMPLE, environ={}), MODE_OFFLINE)[0]


def test_output_dir_guard(env):
    tmp, _, s = env
    with pytest.raises(ValueError):
        run_pipeline(s, out_dir=REPO_ROOT)
    with pytest.raises(ValueError):
        run_pipeline(s, out_dir=tmp / "submission")


def test_refuses_non_mock_provider(tmp_path):
    ds = synthetic_dataset.build(REAL, tmp_path / "ds")
    s = _settings(tmp_path, ds, environ={"ORCH_AGENT_PROVIDER": "anthropic"})
    with pytest.raises(ValueError, match="mock provider"):
        run_pipeline(s)


def test_agent_mode_not_available_yet(env):
    _, _, s = env
    with pytest.raises(NotImplementedError):
        run_pipeline(s, mode="agent")
