"""Output models, writer and structural validator. Synthetic rows only: no production predictions."""

import json
from datetime import date

import pytest
from pydantic import ValidationError

from agent.config import Settings, Paths
from agent.data.models import Request
from agent.output import (Allocation, Comparison, CreativeRecommendation, DecisionMetric, EvidenceRef, MetricValue,
                          PlanRow, RowStore, ScopeRef, SecondaryMetric, assemble_output, serialize_row, write_csv)
from agent.output.models import COLUMNS
from agent.tracing import RunContext, read_trace
from agent.validate import record_case_row, validate_file, validate_row
from agent.validate.contract import HEADER


def request(cid="syn_1", budget=200.0):
    return Request(case_id=cid, campaign_id="camp_x", question="q", as_of=date(2030, 3, 10),
                   decision_deadline=date(2030, 3, 12), budget_usd=budget, objective="cost_per_outcome",
                   success_event="ev", outcome_value_usd=None, incentive_cost_usd=None, secondary_metric="bad_rate",
                   secondary_operator="<=", secondary_limit_pct=10.0, split="scored")


def plan(cid="syn_1", alloc=120.0, unalloc=80.0, rationale='Fund "A", not B, café — 10% cap.\nSecond line.'):
    sec = dict(name="bad_rate", unit="percent", operator="<=", limit=10)
    return PlanRow(
        case_id=cid,
        allocations=[Allocation(ad_variant_id="ad_a", scope=ScopeRef(scope_id="sc_1"), allocation_usd=alloc)],
        unallocated_budget_usd=unalloc,
        decision_metrics=[
            DecisionMetric(ad_variant_id="ad_a", scope=ScopeRef(scope_id="sc_1"), spend_usd=72.456,
                           qualifying_outcomes=8,
                           primary=MetricValue(name="cost_per_outcome", value=9.057, unit="USD", status="confirmed"),
                           secondary=SecondaryMetric(value=4.0, status="confirmed", meets_limit=True, **sec)),
            DecisionMetric(ad_variant_id="ad_b", scope=ScopeRef(scope_id="sc_1"),
                           primary=MetricValue(name="cost_per_outcome", value=None, unit="USD", status="pending"),
                           secondary=SecondaryMetric(value=None, status="pending", meets_limit=None, **sec)),
        ],
        creative_recommendations=[
            CreativeRecommendation(ad_variant_id=None, element="opening", proposed_change="Show the product first.",
                                   source_id="vs_1"),
        ],
        comparisons=[
            Comparison(status="analyzed", comparison_id="ab_1", arms=["arm_01", "arm_02"], varied=["video"],
                       held_fixed=["audience"], finding="Video cheaper but missed the limit."),
            Comparison(status="proposed", comparison_id=None, arms=["now", "new"], varied=["opening"],
                       held_fixed=["copy"], decision_rule="Switch if cheaper and within limit.",
                       estimated_cost_usd=50, available_for_test_usd=80, fits_budget=True),
        ],
        evidence_refs=[EvidenceRef(source_id="dl_1", detail="72.46 spend, 8 outcomes."),
                       EvidenceRef(source_id="vs_1", detail="Drop-off in the first 3s.")],
        rationale=rationale,
    )


# ------------------------------------------------------------------ official samples (evaluation side)
def test_official_samples_pass_and_round_trip():
    from evaluation.sample_contract import check_samples
    r = check_samples()
    assert r["rows"] == 37 and r["issues"] == [] and r["roundtrip_diffs"] == []
    assert r["file_report"].ok and r["file_report"].records == 37


# ------------------------------------------------------------------ writer
def test_single_row_serialization_is_compact_and_omits_unset_fields():
    cells = serialize_row(plan())
    assert list(cells) == list(COLUMNS)
    alloc = json.loads(cells["allocations_json"])
    assert alloc == [{"ad_variant_id": "ad_a", "scope": {"scope_id": "sc_1"}, "allocation_usd": 120}]
    assert cells["allocations_json"] == '[{"ad_variant_id":"ad_a","scope":{"scope_id":"sc_1"},"allocation_usd":120}]'
    dm = json.loads(cells["decision_metrics_json"])
    assert dm[0]["spend_usd"] == 72.46 and dm[0]["primary"]["value"] == 9.06 and dm[0]["secondary"]["value"] == 4
    assert dm[1]["primary"]["value"] is None and "spend_usd" not in dm[1]  # null kept, unset omitted
    cr = json.loads(cells["creative_recommendations_json"])[0]
    assert cr["ad_variant_id"] is None and "reference" not in cr and "reason" not in cr
    assert json.loads(cells["comparisons_json"])[0]["comparison_id"] == "ab_1"
    assert cells["unallocated_budget_usd"] == "80" and "café" in cells["rationale"]
    assert validate_row(cells, request())[1] == []


def test_batch_file_passes_validator_and_round_trips_tricky_text(tmp_path):
    out = tmp_path / "output.csv"
    reqs = {"syn_1": request("syn_1"), "syn_2": request("syn_2")}
    assert write_csv(out, [plan("syn_1"), plan("syn_2", alloc=200, unalloc=0)]) == 2
    raw = out.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw and raw.split(b"\n")[0].decode() == HEADER
    rep = validate_file(out, reqs)
    assert rep.ok and rep.records == 2, rep.issues
    import csv
    rows = list(csv.DictReader(out.open(encoding="utf-8", newline="")))
    assert rows[0]["rationale"] == plan().rationale and rows[1]["unallocated_budget_usd"] == "0"


# ------------------------------------------------------------------ validator: file level
def _good_file(tmp_path):
    out = tmp_path / "good.csv"
    write_csv(out, [plan("syn_1"), plan("syn_2")])
    return out, {"syn_1": request("syn_1"), "syn_2": request("syn_2")}


def _codes(path, reqs):
    return {i.code for i in validate_file(path, reqs).issues}


@pytest.mark.parametrize("mutate,code", [
    (lambda b: b.replace(HEADER.encode(), HEADER.replace("rationale", "reason").encode()), "header"),
    (lambda b: b.replace(b"\n", b"\r\n"), "crlf"),
    (lambda b: b"\xef\xbb\xbf" + b, "bom"),
    (lambda b: b + "syn_3,[],0,[],[],[],[],caf\xe9\n".encode("latin-1"), "encoding"),
])
def test_file_level_format_errors(tmp_path, mutate, code):
    good, reqs = _good_file(tmp_path)
    bad = tmp_path / "bad.csv"
    bad.write_bytes(mutate(good.read_bytes()))
    assert code in _codes(bad, reqs)


def test_id_coverage_errors(tmp_path):
    good, reqs = _good_file(tmp_path)
    assert {"missing_id", "record_count"} <= _codes(good, {**reqs, "syn_3": request("syn_3")})
    dup = tmp_path / "dup.csv"
    write_csv(dup, [plan("syn_1"), plan("syn_1")])
    assert {"duplicate_id", "missing_id"} <= _codes(dup, reqs)
    extra = tmp_path / "extra.csv"
    write_csv(extra, [plan("syn_1"), plan("syn_2"), plan("case_01")])
    assert {"unknown_id", "record_count"} <= _codes(extra, reqs)


# ------------------------------------------------------------------ validator: row level
def _row_codes(**changes):
    cells = {**serialize_row(plan()), **changes}
    return {i.code for i in validate_row(cells, request())[1]}


def _edit(col, fn):
    data = json.loads(serialize_row(plan())[col])
    fn(data)
    return {col: json.dumps(data, separators=(",", ":"), ensure_ascii=False)}


def test_row_shape_errors():
    assert "not_array_of_objects" in _row_codes(allocations_json='{"a":1}')
    assert "not_array_of_objects" in _row_codes(evidence_refs_json="[1]")
    assert "not_compact" in _row_codes(comparisons_json=json.dumps(json.loads(serialize_row(plan())["comparisons_json"])))
    assert "invalid_json" in _row_codes(decision_metrics_json="[{")
    assert "invalid_number" in _row_codes(unallocated_budget_usd="abc")
    assert "missing_column" in {i.code for i in validate_row({"case_id": "x"})[1]}


@pytest.mark.parametrize("col,fn", [
    ("decision_metrics_json", lambda d: d[0]["primary"].update(status="final")),             # bad enum
    ("decision_metrics_json", lambda d: d[1]["secondary"].update(value=3.0)),                # pending with value
    ("decision_metrics_json", lambda d: d[0]["secondary"].update(meets_limit=None)),         # confirmed, null
    ("decision_metrics_json", lambda d: d[0]["secondary"].update(meets_limit=False)),        # contradicts 4 <= 10
    ("decision_metrics_json", lambda d: d[1]["secondary"].update(meets_limit=True)),         # pending, bool
    ("comparisons_json", lambda d: d[0].update(comparison_id=None)),                         # analyzed w/o id
    ("comparisons_json", lambda d: d[1].update(comparison_id="ab_9")),                       # proposed with id
    ("comparisons_json", lambda d: d[0].update(arms="arm_01")),                              # arms not a list
    ("creative_recommendations_json", lambda d: d[0].update(source_id="not_cited")),         # uncited source
    ("allocations_json", lambda d: d[0].update(allocation_usd=-5)),                          # negative allocation
    ("allocations_json", lambda d: d.append(dict(d[0]))),                                    # duplicate pair
])
def test_row_schema_errors(col, fn):
    assert "schema" in _row_codes(**_edit(col, fn))


def test_budget_and_request_echo_errors():
    assert "budget_mismatch" in _row_codes(unallocated_budget_usd="79")
    assert "schema" in _row_codes(unallocated_budget_usd="-1")
    assert "primary_name" in _row_codes(**_edit("decision_metrics_json",
                                                lambda d: d[0]["primary"].update(name="net_value")))
    assert "secondary_echo" in _row_codes(**_edit("decision_metrics_json",
                                                  lambda d: d[0]["secondary"].update(limit=12)))


def test_documented_extra_fields_are_allowed():
    assert _row_codes(**_edit("decision_metrics_json",
                              lambda d: d[0]["secondary"].update(numerator=1, denominator=25))) == set()
    assert _row_codes(**_edit("comparisons_json", lambda d: d[1].update(fits_deadline=True))) == set()


def test_models_reject_bad_values_at_construction():
    with pytest.raises(ValidationError):
        MetricValue(name="x", value=float("nan"), unit="USD", status="confirmed")
    with pytest.raises(ValidationError):
        Allocation(ad_variant_id="", scope=ScopeRef(scope_id="s"), allocation_usd=1)


# ------------------------------------------------------------------ resumable runs and tracing
def test_resumable_store_and_assembly(tmp_path):
    store = RowStore(tmp_path / "rows")
    order = ["syn_2", "syn_1"]
    store.put(plan("syn_1"), run_id="r1")
    assert store.done(order) == {"syn_1"}
    with pytest.raises(ValueError, match="no validated row"):
        assemble_output(store, order, tmp_path / "output.csv")
    assert not (tmp_path / "output.csv").exists()
    store.put(plan("syn_2"))
    assert assemble_output(store, order, tmp_path / "output.csv") == 2
    ids = [line.split(",", 1)[0] for line in (tmp_path / "output.csv").read_text().splitlines()[1:] if
           line.startswith("syn_")]
    assert ids == order
    assert validate_file(tmp_path / "output.csv", {c: request(c) for c in order}).ok
    p = tmp_path / "rows" / "syn_1.json"
    entry = json.loads(p.read_text())
    entry["cells"]["rationale"] = "edited by hand"
    p.write_text(json.dumps(entry))
    assert store.get("syn_1") is None and store.done(order) == {"syn_2"}  # altered row is redone, not trusted


def test_record_case_row_traces_and_stores_only_valid(tmp_path):
    s = Settings.model_validate({"paths": Paths(traces_dir=tmp_path / "traces").model_dump(),
                                 "cache": {"enabled": False}})
    run = RunContext(s, run_id="r1", environ={})
    store = RowStore(tmp_path / "rows")
    bad = run.start_case("syn_1", date(2030, 3, 10))
    issues = record_case_row(bad, plan("syn_1", unalloc=10), store, request("syn_1"))
    assert [i.code for i in issues] == ["budget_mismatch"] and store.get("syn_1") is None
    ok = run.start_case("syn_2", date(2030, 3, 10))
    assert record_case_row(ok, plan("syn_2"), store, request("syn_2")) == []
    assert store.get("syn_2") is not None
    ev_bad = [e for e in read_trace(run.dir / "syn_1.jsonl") if e.type == "validation"][0]
    ev_ok = [e for e in read_trace(run.dir / "syn_2.jsonl") if e.type == "validation"][0]
    assert ev_bad.data["ok"] is False and ev_bad.data["issues"][0]["code"] == "budget_mismatch"
    assert ev_ok.data["ok"] is True and len(ev_ok.data["row_hash"]) == 64


def test_cli_reports_failure_for_incomplete_file(tmp_path, capsys):
    from agent.validate.contract import main
    out = tmp_path / "output.csv"
    write_csv(out, [plan("syn_1")])
    assert main([str(out)]) == 1
    text = capsys.readouterr().out
    assert "FAIL" in text and "missing_id" in text
