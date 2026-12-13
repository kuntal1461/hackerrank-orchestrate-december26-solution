"""M02-T04: evidence ledger and prompt context."""

import pytest

from agent.config import REPO_ROOT
from agent.context import render_context
from agent.data import AsOfView, Repository
from agent.evidence.ledger import EvidenceLedger, UnknownEvidence, numbers_in
from agent.experiments.ab import analyze_comparisons
from agent.llm.types import estimate_tokens
from agent.metrics import compute_case_metrics
from agent.optimize.constraints import resolve_caps
from tests import synthetic_dataset

REAL = REPO_ROOT / "dataset"


@pytest.fixture(scope="module")
def syn(tmp_path_factory):
    repo = Repository(synthetic_dataset.build(REAL, tmp_path_factory.mktemp("syn")))
    yield repo
    repo.close()


def test_ledger_rejects_unknown_foreign_and_post_cutoff(syn):
    ledger = EvidenceLedger.from_view(AsOfView.for_case(syn, "c_main"))
    assert ledger.cite("dl_1", "Alpha delivery").source_id == "dl_1"
    for bad in ("nope", "sc_other", "dl_other", "dl_future", "or_1c", "al_late", "SECRET_LABEL"):
        with pytest.raises(UnknownEvidence):
            ledger.cite(bad, "x")
    assert "al_sched" in ledger  # reported by as_of, effective later: known (citable) but not binding


def test_quote_and_number_grounding(syn):
    ledger = EvidenceLedger.from_view(AsOfView.for_case(syn, "c_main"))
    assert ledger.quote_ok("al_now", "signed   CLEARANCE")  # case and whitespace insensitive
    assert not ledger.quote_ok("al_now", "Signed clearance of $90")  # fabricated text
    assert not ledger.quote_ok("al_now", "")
    assert not ledger.quote_ok("dl_other", "anything")
    quote = "The agreed media floor is $22 for each arm and the setup is $6 once; allow two days."
    assert ledger.numbers_grounded(quote, [22, 6, 2, 1]) == []
    assert ledger.numbers_grounded(quote, [25, 22]) == [25.0]  # invented number
    assert {1500.0, 2.5} <= numbers_in("$1,500 and 2.5%")


def test_context_is_deterministic_and_complete(syn):
    view = AsOfView.for_case(syn, "c_main")
    m = compute_case_metrics(view)
    text = render_context(view, m, resolve_caps(view), analyze_comparisons(view, m))
    assert text == render_context(view, m, resolve_caps(view), analyze_comparisons(view, m))
    assert "[0] q" in text and "al_now" in text and "ad_x@sc_a" in text
    for leaked in ("dl_future", "or_1c", "al_late", "SECRET_LABEL", "sc_other"):
        assert leaked not in text


def test_ledger_and_context_build_for_every_case():
    repo = Repository(REAL)
    try:
        sizes = []
        for cid in repo.requests:
            view = AsOfView.for_case(repo, cid)
            ledger = EvidenceLedger.from_view(view)
            assert view.source_ids() <= set(ledger.ids())
            m = compute_case_metrics(view)
            sizes.append(estimate_tokens(render_context(view, m, resolve_caps(view), analyze_comparisons(view, m))))
        assert len(sizes) == 537 and sorted(sizes)[int(0.95 * len(sizes))] < 4000
    finally:
        repo.close()
