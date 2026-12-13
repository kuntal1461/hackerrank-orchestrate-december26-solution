"""M02-T01 metric engine: hand calculations, edge cases, weighted pooling, raw-SQL and sample cross-checks."""

import sqlite3

import pytest

from agent.config import REPO_ROOT
from agent.data import AsOfView, Repository
from agent.data.maturity import classify_definition
from agent.metrics import combine_status, compute_case_metrics, primary_metric, secondary_metric, to_decision_metric
from agent.metrics import engine as E
from tests import synthetic_dataset

REAL = REPO_ROOT / "dataset"


# ------------------------------------------------------------------ formulas (hand calculations)
def test_formulas_match_hand_calculations():
    assert E.cost_per_outcome(72, 8) == 9.0 and E.cost_per_outcome(90, 15) == 6.0
    assert E.net_value(19, 58, 26) == 436  # 19*26 - 58
    assert E.net_value(10, 100, 30, 5) == 150  # 10*(30-5) - 100
    assert E.outcomes_per_100(8, 72) == pytest.approx(11.111, abs=1e-3)
    assert E.net_per_dollar(436, 58) == pytest.approx(7.517, abs=1e-3)
    assert E.rate_pct(3, 25) == 12.0 and E.rate_pct(1, 30) == pytest.approx(3.3333, abs=1e-4)
    assert E.share(20, 37) == pytest.approx(0.5405, abs=1e-4) and E.ctr_pct(29, 549) == pytest.approx(5.282, abs=1e-3)
    assert E.cushion_pp(4.0, "<=", 10) == 6.0 and E.cushion_pp(12.0, "<=", 10) == -2.0
    assert E.cushion_pp(85.0, ">=", 80) == 5.0
    assert E.stress_rate_pct(3, 25, 1) == 16.0
    lo, hi = E.wilson_interval(0, 10)
    assert lo == 0.0 and hi == pytest.approx(0.2775, abs=1e-4)  # textbook Wilson upper bound for 0/10
    assert E.wilson_interval(0, 0) is None


def test_limit_operators():
    assert E.meets_limit(10.0, "<=", 10) is True and E.meets_limit(10.01, "<=", 10) is False
    assert E.meets_limit(80.0, ">=", 80) is True and E.meets_limit(79.9, ">=", 80) is False
    assert E.meets_limit(None, "<=", 10) is None


def test_weighted_pooling_not_mean_of_ratios():
    pairs = [(1, 10), (1, 90)]
    assert E.pooled_rate_pct(pairs) == 2.0  # 2/100, while the mean of ratios would be 5.56
    assert E.pooled_rate_pct([(0, 0), (0, 0)]) is None


def test_zero_denominators_and_measured_zeros():
    cpo = primary_metric("cost_per_outcome", 50.0, 0, "confirmed")
    assert (cpo.value, cpo.status, cpo.inputs["qualifying_outcomes"]) == (None, "unavailable", 0)
    mco = primary_metric("max_confirmed_outcomes", 50.0, 0, "confirmed")
    assert (mco.value, mco.status, mco.unit) == (0.0, "confirmed", "count")
    nv = primary_metric("net_value", 50.0, 0, "confirmed", outcome_value_usd=20)
    assert (nv.value, nv.status) == (-50.0, "confirmed")
    assert primary_metric("net_value", 50.0, 3, "confirmed").status == "unavailable"  # no outcome value given
    sec, ok = secondary_metric("bad_rate", 0, 0, "confirmed", "<=", 10)
    assert (sec.value, sec.status, ok) == (None, "unavailable", None)
    zero, ok = secondary_metric("bad_rate", 0, 25, "confirmed", "<=", 10)
    assert (zero.value, ok) == (0.0, True)
    with pytest.raises(ValueError):
        primary_metric("roas", 1, 1, "confirmed")


def test_pending_inputs_give_null_value_and_null_limit_check():
    p = primary_metric("cost_per_outcome", 90.0, None, "pending")
    assert (p.value, p.status) == (None, "pending")
    sec, ok = secondary_metric("bad_rate", None, 28, "pending", "<=", 10)
    assert (sec.value, sec.status, ok) == (None, "pending", None)
    part, ok = secondary_metric("bad_rate", 1, 20, "partial_window", "<=", 10)
    assert part.value == 5.0 and ok is None  # a partial window never decides the limit


def test_status_combination():
    assert combine_status(["confirmed", "pending"]) == "pending"
    assert combine_status(["pending", "unavailable", "confirmed"]) == "unavailable"
    assert combine_status(["confirmed", "partial_window"]) == "partial_window"
    assert combine_status([]) == "unavailable"


# ------------------------------------------------------------------ case level (synthetic dataset)
@pytest.fixture(scope="module")
def syn(tmp_path_factory):
    repo = Repository(synthetic_dataset.build(REAL, tmp_path_factory.mktemp("syn")))
    yield {(m.ad_id, m.scope_id): m for m in compute_case_metrics(AsOfView.for_case(repo, "c_main"))}
    repo.close()


def test_case_metrics_on_synthetic_case(syn):
    m = syn[("ad_x", "sc_a")]  # dl_1: or_1 10 -> or_1b signed 8 (on as_of), or_1c 7 is after the cutoff
    assert (m.spend_usd, m.qualifying_outcomes, m.primary.value) == (50.0, 8, 6.25)
    assert (m.secondary.value, m.meets_limit) == (5.0, True)
    assert set(m.source_ids) == {"dl_1", "or_1b", "sr_1"} and "or_1" in m.excluded_source_ids
    assert "or_1c" not in m.source_ids + m.excluded_source_ids  # future data never appears
    pend = syn[("ad_y", "sc_a")]  # dl_2 pending outcome and pending secondary
    assert (pend.primary.status, pend.primary.value, pend.qualifying_outcomes) == ("pending", None, None)
    assert (pend.secondary.status, pend.meets_limit) == ("pending", None)
    miss = syn[("ad_x", "sc_b")]  # no outcome report at all
    assert miss.primary.status == "unavailable" and miss.eligible is False
    assert ("ad_x", "sc_other") not in syn  # another case's delivery never appears


# ------------------------------------------------------------------ real dataset cross-checks
@pytest.fixture(scope="module")
def real():
    repo = Repository(REAL)
    yield repo
    repo.close()


def _raw():
    con = sqlite3.connect(f"file:{REAL / 'case_scopes.sqlite'}?mode=ro", uri=True)
    for a, db in (("d", "delivery_report"), ("o", "outcome_reports")):
        con.execute(f"ATTACH 'file:{REAL / (db + '.sqlite')}?mode=ro' AS {a}")
    return con


def test_spend_and_single_snapshot_counts_match_raw_sql(real):
    con = _raw()
    checked = 0
    for cid, req in real.requests.items():
        for m in compute_case_metrics(AsOfView.for_case(real, cid)):
            sql_spend = con.execute(
                "SELECT SUM(spend_usd) FROM d.delivery_report d JOIN case_scopes c USING(scope_id) "
                "WHERE c.case_id=? AND d.ad_id=? AND d.scope_id=? AND d.delivery_date<=?",
                (cid, m.ad_id, m.scope_id, req.as_of.isoformat())).fetchone()[0]
            assert m.spend_usd == pytest.approx(sql_spend)
            for d in m.deliveries:
                rows = con.execute("SELECT count, measurement_definition FROM o.outcome_reports WHERE delivery_id=? "
                                   "AND event=? AND stage='outcome' AND reported_on<=?",
                                   (d.delivery_id, req.success_event, req.as_of.isoformat())).fetchall()
                if len(rows) == 1 and rows[0][0] is not None and \
                        "provisional" not in classify_definition(rows[0][1]):
                    assert d.outcome.count == rows[0][0] and d.outcome.status == "confirmed"
                    checked += 1
    con.close()
    assert checked > 1800


def test_pooled_pair_is_weighted(real):
    """case_107 has two confirmed deliveries for one (ad, scope) (dataset fact): CPO must be Σspend/Σoutcomes."""
    m = next(x for x in compute_case_metrics(AsOfView.for_case(real, "case_107")) if x.pooled)
    assert m.primary.status == "confirmed" and m.qualifying_outcomes == 40 + 128
    assert m.primary.value == pytest.approx((349.44 + 233.04) / 168)  # 3.467; mean of ratios would be 5.28
    assert any("pooled" in w for w in m.warnings)
    pend = next(x for x in compute_case_metrics(AsOfView.for_case(real, "case_58")) if x.pooled)
    assert (pend.primary.status, pend.primary.value) == ("pending", None)  # both deliveries still pending


def test_traceability_and_output_contract_all_cases(real):
    for cid, req in real.requests.items():
        v = AsOfView.for_case(real, cid)
        visible = v.source_ids()
        for m in compute_case_metrics(v):
            assert m.source_ids and set(m.source_ids) <= visible
            assert not set(m.source_ids) & set(m.excluded_source_ids)
            assert set(m.primary.source_ids) <= set(m.source_ids)
            to_decision_metric(m, req.secondary_operator, req.secondary_limit_pct)  # passes the output model


def test_official_samples_recomputed():
    from evaluation.sample_metrics import compare_samples
    r = compare_samples()
    assert r["cases"] == 37 and r["items"] == 270 and r["diffs"] == []
