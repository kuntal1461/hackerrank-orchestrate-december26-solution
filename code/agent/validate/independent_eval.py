"""Independent, evidence-based evaluator (M03-T06). Replaces the broad LLM review in production.

Every check recomputes from the as_of view (not from the plan's own reasoning) and returns ok / fail / uncertain /
n/a with a reason. Claims code cannot verify (semantic readings of free text by the model, visual findings from the
vision model) are reported as ``uncertain`` - never silently approved.

Verdicts: ``fail`` if any check fails; ``pass_with_uncertainty`` if a check is uncertain; otherwise ``pass``.
"""

from __future__ import annotations

import re

from agent.evidence.ledger import numbers_in
from agent.validate.allocation import check_allocations
from agent.validate.plan_checks import check_comparisons, check_directives, check_unit_capacity

PLACEHOLDER_RE = re.compile(r"\$X\b|\bX%|\bTBD\b|\bTODO\b|\[[A-Za-z _]+\]|\{[A-Za-z_]+\}|<[A-Za-z _]+>|\?\?|\bN/A\b"
                            r"|\bnull\b|\bNone\b|\bXX+\b")
NEGATION_RE = re.compile(r"\b(not fund(ed)?|no budget|reserved for (future|later)|held back|excluded|unfunded|"
                         r"withheld|do not fund)\b", re.I)


def _texts(row) -> list[tuple[str, str]]:
    out = [("rationale", row.rationale)]
    for c in row.comparisons:
        out += [(f"comparison.{k}", v) for k, v in (("finding", c.finding), ("decision_rule", c.decision_rule)) if v]
        out += [("comparison.arms", " ".join(c.arms)), ("comparison.varied", " ".join(c.varied)),
                ("comparison.held_fixed", " ".join(c.held_fixed))]
    for c in row.creative_recommendations:
        out += [("creative.element", c.element), ("creative.proposed_change", c.proposed_change),
                ("creative.reason", c.reason or "")]
    out += [("evidence.detail", e.detail) for e in row.evidence_refs]
    return out


def evaluate_row(view, row, cset, plan, metrics, readouts, est, deadline, caps, ledger, descs, ai: dict,
                 judge_ok: bool | None) -> dict:
    r = view.request
    checks: list[dict] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"check": name, "status": status, "detail": detail})

    # 1 budget arithmetic
    alloc = sum(a.allocation_usd for a in row.allocations)
    ok = abs(alloc + row.unallocated_budget_usd - r.budget_usd) < 0.011 and alloc <= r.budget_usd + 1e-9
    add("budget", "ok" if ok else "fail", f"allocated {alloc:g} + unallocated {row.unallocated_budget_usd:g} vs budget "
                                         f"{r.budget_usd:g}")

    # 2-4 eligibility, scope/ad caps, limits, directives and unit capacity (recomputed from the view)
    issues = check_allocations(view, row, caps) + check_unit_capacity(view, row) + check_directives(view, row, cset)
    add("eligibility_and_limits", "fail" if issues else "ok", "; ".join(str(i) for i in issues[:4]) or
        f"{len(row.allocations)} allocation(s) within eligibility, scope caps, ad limits and request rules")

    # 3 primary and secondary metrics recomputed from counts
    rec = {(m.ad_id, m.scope_id): m for m in metrics}
    bad = []
    for d in row.decision_metrics:
        m = rec.get((d.ad_variant_id, d.scope.scope_id))
        if m is None:
            bad.append(f"{d.ad_variant_id}/{d.scope.scope_id} has no recomputed metric")
            continue
        for got, want in ((d.primary.value, m.primary.value), (d.secondary.value, m.secondary.value)):
            if (got is None) != (want is None) or (got is not None and abs(got - want) > 0.011 * max(1, abs(want))):
                bad.append(f"{d.ad_variant_id}/{d.scope.scope_id}: {got} vs recomputed {want}")
    for a in row.allocations:
        m = rec.get((a.ad_variant_id, a.scope.scope_id))
        if m is None or m.primary.status != "confirmed":
            bad.append(f"{a.ad_variant_id}/{a.scope.scope_id} funded without a confirmed primary result")
    add("metrics", "fail" if bad else "ok", "; ".join(bad[:4]) or f"{len(row.decision_metrics)} metric rows match "
                                                                   "recomputation; funded placements are confirmed")

    # 5-6 evidence references exist and are visible at as_of
    missing = [e.source_id for e in row.evidence_refs if e.source_id not in ledger]
    uncited = [c.source_id for c in row.creative_recommendations if c.source_id and
               c.source_id not in {e.source_id for e in row.evidence_refs}]
    add("evidence_and_cutoff", "fail" if missing or uncited else "ok",
        f"not visible at {r.as_of}: {missing}; uncited: {uncited}" if missing or uncited else
        f"{len(row.evidence_refs)} reference(s), all visible at as_of {r.as_of}")

    # 7 projected outcomes of funded placements (independent arithmetic)
    proj = []
    for a in row.allocations:
        m = rec.get((a.ad_variant_id, a.scope.scope_id))
        if m is not None and m.spend_usd and m.qualifying_outcomes is not None:
            proj.append(f"{a.ad_variant_id}/{a.scope.scope_id}: {a.allocation_usd:g} x {m.qualifying_outcomes}/"
                        f"{m.spend_usd:g} = {a.allocation_usd * m.qualifying_outcomes / m.spend_usd:.1f}")
    neg = [p for p in proj if p.endswith("= 0.0")]
    add("projected_outcomes", "fail" if neg else ("ok" if proj else "n/a"),
        "; ".join(proj[:4]) or "nothing funded")

    # 8 A/B comparison numbers and arms
    cissues = check_comparisons(view, row, readouts)
    grounded = set()
    for c in readouts:
        for a in c.arms:
            grounded |= {a.spend_usd, float(a.qualifying_outcomes or 0), a.primary.value or 0.0,
                         round(a.primary.value or 0.0, 2)}
    ung = []
    for c in row.comparisons:
        if c.status == "analyzed":
            ung += [n for n in numbers_in(c.finding or "") if n >= 10 and
                    not any(abs(n - g) < 0.006 or abs(n - round(g, 2)) < 0.006 for g in grounded)]
    n_an = sum(c.status == "analyzed" for c in row.comparisons)
    add("ab_comparisons", "fail" if cissues or ung else ("ok" if n_an else "n/a"),
        "; ".join(str(i) for i in cissues[:3]) + (f" ungrounded numbers {sorted(set(ung))}" if ung else "")
        or f"{n_an} analyzed comparison(s) match the recomputed arm readouts")

    # 9 test affordability and timing
    props = [c for c in row.comparisons if c.status == "proposed"]
    tdet, tstat = [], "n/a"
    for c in props:
        tstat = "ok"
        if est is not None:
            if c.estimated_cost_usd is None or abs(c.estimated_cost_usd - est.estimated_cost_usd) > 0.01 or \
                    c.fits_budget != (est.estimated_cost_usd <= r.budget_usd - alloc + 1e-9):
                tstat = "fail"
                tdet.append("test cost/affordability differs from recomputation")
            else:
                tdet.append(f"cost {est.estimated_cost_usd:g} vs {r.budget_usd - alloc:g} left: "
                            f"{'fits' if c.fits_budget else 'does not fit'}")
        elif c.estimated_cost_usd is not None:
            tstat = "fail"
            tdet.append("cost given without a priced quote")
        if deadline is not None:
            if est is None or est.result_on is None:
                tstat = "uncertain" if tstat == "ok" else tstat
                tdet.append(f"deadline {deadline} stated, but the result date cannot be computed from the request")
            elif c.fits_deadline != (est.result_on <= deadline and est.sample_feasible is not False):
                tstat = "fail"
                tdet.append("fits_deadline differs from recomputation")
            else:
                tdet.append(f"result {est.result_on} vs deadline {deadline}")
        elif c.fits_deadline is not None:
            tstat = "fail"
            tdet.append("fits_deadline given without a stated deadline")
        if c.estimated_cost_usd is not None and c.fits_budget is False:
            tdet.append("test not affordable now; proposed for later funding, today's allocation unchanged")
    add("test_affordability_and_timing", tstat, "; ".join(tdet) or "no proposed test")

    # 10 recommendation/allocation consistency
    incons = []
    funded = {(a.ad_variant_id, a.scope.scope_id) for a in row.allocations}
    for sent in re.split(r"(?<=[.;])\s+", row.rationale):
        if NEGATION_RE.search(sent):
            for ad, sc in funded:
                if ad in sent and sc in sent:
                    incons.append(f"'{sent[:80]}' contradicts funding {ad}/{sc}")
    for ad, sc in funded:
        if ad not in row.rationale:
            incons.append(f"funded {ad} not explained in the rationale")
    if not funded and re.search(r"\bFund\b", row.rationale):
        incons.append("rationale funds a placement but nothing is allocated")
    add("recommendation_consistency", "fail" if incons else "ok", "; ".join(incons[:3]) or
        "rationale and comparisons match the executed allocation")

    # 11 missing values and placeholders
    ph = [f"{k}: {m.group(0)}" for k, t in _texts(row) for m in [PLACEHOLDER_RE.search(t or "")] if m]
    empty = [k for k, t in _texts(row) if not (t or "").strip() and not k.startswith("creative.reason")]
    add("placeholders_and_missing", "fail" if ph or empty else "ok",
        "; ".join(ph[:3] + empty[:3]) or "no placeholders or empty required text")

    # semantic / visual claims: verified only structurally, so reported as uncertain
    if ai.get("binder") and cset.directives:
        add("semantic_constraint_reading", "uncertain",
            f"{len(cset.directives)} directive(s) read by the model from free text; schema, citation and scope "
            "checks passed, but the reading itself is semantic")
    if cset.unresolved:
        add("unresolved_constraints", "uncertain", f"{len(cset.unresolved)} restriction(s) unresolved; affected "
                                                   "placements stay unfunded")
    for c in row.creative_recommendations:
        ad = c.source_id
        seen = [p for p in view.ads[ad].media_paths if p in descs and descs[p].status == "described"] \
            if ad in view.ads else []
        add("creative_claim", "uncertain",
            f"{ad} {c.element}: grounded in {'vision-model description of ' + ', '.join(seen) if seen else 'ad copy only'}"
            "; visual claims cannot be verified by code")
    if judge_ok is False:
        add("model_judgement", "uncertain", "judgement call failed or was malformed; comparisons/test/creative "
                                            "limited to what code can compute")
    verdict = "fail" if any(c["status"] == "fail" for c in checks) else \
        "pass_with_uncertainty" if any(c["status"] == "uncertain" for c in checks) else "pass"
    reasons = [f"{c['check']}: {c['detail']}" for c in checks if c["status"] in ("fail", "uncertain")] or \
        ["all independent checks passed"]
    return {"verdict": verdict, "reasons": reasons[:8], "checks": checks}
