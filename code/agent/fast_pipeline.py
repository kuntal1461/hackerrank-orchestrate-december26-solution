"""Fast production phase (M03-T06): genuine local-model decisions only where the request needs interpretation.

Per case:
  1. code: as_of view, metrics, caps, completed-comparison readouts, evidence ledger
  2. LLM (agent model) - micro-binder, only when the request has binding text or a limit the deterministic reader
     cannot resolve (classify sentences -> bind each binding sentence -> read each unresolved limit)
  3. code: validate the directives, execute the allocation (projected-outcome aware), price any quoted test
  4. LLM (agent model) - one short judgement call, only when the request needs one: completed comparisons that need
     review, a follow-up test design, a creative change, the decision deadline
  5. code: compose the row from the verified decisions and computed facts (no free-text plan rewrite, so the
     narrative cannot contradict the allocation), then the independent evaluator checks it

A failed model step is traced and visible; it is never replaced by mock output.
"""

from __future__ import annotations

import json
import re
from datetime import date

from agent.config import CODE_DIR, ModelRole
from agent.constraints.directives import ConstraintSet
from agent.constraints.micro_binder import bind_micro
from agent.constraints.validate import unresolved_limit_pairs
from agent.data import AsOfView
from agent.evidence.ledger import EvidenceLedger
from agent.experiments.ab import analyze_comparisons
from agent.experiments.test_plan import TestQuote, estimate_test
from agent.llm.gateway import ModelGateway
from agent.llm.types import Message, ModelRequest
from agent.metrics import compute_case_metrics
from agent.optimize.constraints import detect_question_rules, resolve_caps
from agent.optimize.executor import _yield, execute, resolved_caps
from agent.output.models import Comparison, CreativeRecommendation, EvidenceRef, PlanRow
from agent.pipeline import compose_row
from agent.tracing import LimitReached
from agent.validate.independent_eval import PLACEHOLDER_RE, evaluate_row

P_JUDGE = "judge_case.v1"
# Semantic vocabulary for "does this request need a judgement" (kinds of language, not case lookups).
CREATIVE_RE = re.compile(r"\b(creative|video|clip|image|photo|headline|copy|visual|cta|call to action|opening|"
                         r"thumbnail|caption|scene|frame|voiceover|audio|banner|design|wording|tagline|framing)\b", re.I)
TEST_RE = re.compile(r"\b(test|experiment|a/b|split|arms?|pilot)\b", re.I)
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]


def _money(x: float) -> str:
    return f"${x:,.2f}".replace(".00", "")


def needs_binding(view: AsOfView, caps) -> bool:
    return any(q.kind == "binding" for q in detect_question_rules(view.request.question)) or \
        bool(unresolved_limit_pairs(caps))


def judge_needs(view: AsOfView, readouts) -> dict:
    q = view.request.question
    kinds = [x.kind for x in detect_question_rules(q)]
    return {"review": [c.comparison_id for c in readouts if c.analyzable],
            "test": bool(TEST_RE.search(q)) or "test_design" in kinds,
            "creative": bool(CREATIVE_RE.search(q))}


def needs_judge(flags: dict) -> bool:
    return bool(flags["review"] or flags["test"] or flags["creative"])


def campaign_ads(view: AsOfView) -> list[str]:
    r = view.request
    return sorted(a for a, ad in view.ads.items() if ad.campaign_id == r.campaign_id and ad.ad_source == "campaign")


# ------------------------------------------------------------------ judgement call
def _ad_lines(view: AsOfView, descs: dict, ads: list[str], media: bool) -> str:
    out = []
    for a in ads:
        ad = view.ads[a]
        facts = []
        for p in ad.media_paths[:2] if media else ():
            d = descs.get(p)
            if d is None or d.status != "described":
                facts.append("not inspected")
            else:
                f = d.facts
                facts.append(f"{d.kind}: {_short(f.summary, 130)}; on-screen: {_short('; '.join(f.visible_text[:2]), 70) or '-'}")
        out.append(f"- {a}: copy \"{_short(ad.ad_copy or '-', 110)}\"" + (f"; media: {' || '.join(facts)}" if facts else ""))
    return "\n".join(out) or "none"


def _readout_lines(readouts, ids: list[str]) -> str:
    out = []
    for c in readouts:
        if c.comparison_id not in ids:
            continue
        out.append(f"- {c.comparison_id}:")
        for a in c.arms:
            out.append(f"  {a.arm_id} ads {','.join(a.ad_ids)}: spend {_money(a.spend_usd)}, confirmed outcomes "
                       f"{a.qualifying_outcomes}, {a.primary.name} {_fmt(a.primary.value)}; changed: "
                       f"{_short(a.changed_element, 140)}; held fixed: {_short(a.held_fixed, 100)}")
    return "\n".join(out)


def _fmt(v) -> str:
    return "n/a" if v is None else (f"{v:,.2f}" if isinstance(v, float) else str(v))


def judge(case, gw: ModelGateway, view: AsOfView, plan, readouts, est, descs, flags: dict) -> dict | None:
    r = view.request
    ads = campaign_ads(view)
    props: dict = {}
    tasks = []
    s = {"type": "array", "items": {"type": "string"}, "maxItems": 6}
    if flags["review"]:
        tasks.append("analyzed")
        props["analyzed"] = {"type": "array", "minItems": len(flags["review"]), "maxItems": len(flags["review"]),
                             "items": {"type": "object", "required": ["comparison_id", "varied", "held_fixed",
                                                                      "isolated"],
                                       "properties": {"comparison_id": {"enum": flags["review"]},
                                                      "varied": {"type": "array", "items": {"type": "string"},
                                                                 "minItems": 1, "maxItems": 2},
                                                      "held_fixed": s, "isolated": {"type": "boolean"}}}}
    if flags["test"] and ads:
        tasks.append("test")
        props["test"] = {"type": "object", "required": ["base_ad", "element", "variant", "held_fixed"],
                         "properties": {"base_ad": {"enum": ads}, "element": {"type": "string"},
                                        "variant": {"type": "string"}, "held_fixed": s}}
        tasks.append("deadline")
        props["deadline"] = {"type": "string"}
    if flags["creative"] and ads:
        tasks.append("creative")
        props["creative"] = {"type": "object", "required": ["ad_id", "element", "proposed_change", "observed"],
                             "properties": {"ad_id": {"enum": ads}, "element": {"type": "string"},
                                            "proposed_change": {"type": "string"}, "observed": {"type": "string"}}}
    if not tasks:
        return None
    funded = "; ".join(f"{f.ad_id}@{f.scope_id} {_money(f.amount_usd)}" for f in plan.funded) or "nothing funded"
    user = (f"TODAY: {r.as_of}\nREQUEST: {r.question}\nOBJECTIVE: {r.objective}; secondary limit "
            f"{r.secondary_operator} {r.secondary_limit_pct}%\nPLAN (computed by code, final): {funded}; unallocated "
            f"{_money(plan.unallocated_usd)}\nCAMPAIGN ADS:\n{_ad_lines(view, descs, ads, flags['creative'] or flags['test'])}")
    if flags["review"]:
        user += f"\nCOMPLETED COMPARISONS (computed by code):\n{_readout_lines(readouts, flags['review'])}"
    if est is not None:
        user += (f"\nTEST QUOTE (computed by code): cost {_money(est.estimated_cost_usd)}, available "
                 f"{_money(est.available_for_test_usd)}")
    user += f"\nTASKS: {', '.join(tasks)}"
    schema = {"type": "object", "required": list(props), "properties": props}
    req = ModelRequest(role=ModelRole.AGENT, messages=(
        Message(role="system", content=(CODE_DIR / "prompts" / f"{P_JUDGE}.md").read_text(encoding="utf-8")),
        Message(role="user", content=user)), json_schema=schema, max_output_tokens=60 + 70 * len(tasks),
        purpose="judge_case", prompt_version=P_JUDGE, case_id=r.case_id, as_of=r.as_of)
    try:
        out = json.loads(gw.complete(case, req).text)
        return out if isinstance(out, dict) else None
    except (ValueError, LimitReached) as exc:  # traced by the gateway; the case keeps what code can compute
        case.event("validation", stage="judge_case", ok=False, error=f"{type(exc).__name__}: {exc}"[:300])
        return None


def validated_deadline(text: str | None, question: str, as_of) -> date | None:
    """Accept the model's deadline only if it is a real date on/after as_of that the request itself states."""
    if not text:
        return None
    try:
        d = date.fromisoformat(text.strip()[:10])
    except ValueError:
        return None
    q = question.lower()
    asof = as_of if isinstance(as_of, date) else date.fromisoformat(str(as_of)[:10])
    stated = d.isoformat() in q or (_MONTHS[d.month - 1] in q or _MONTHS[d.month - 1][:3] + " " in q) and \
        re.search(rf"\b{d.day}(st|nd|rd|th)?\b", q) is not None
    return d if stated and d >= asof else None


# ------------------------------------------------------------------ composition (code, from verified decisions)
def _short(x: str, n: int = 90) -> str:
    x = " ".join(str(x).split())
    return x if len(x) <= n else x[: n - 1].rsplit(" ", 1)[0] + "…"


def compose_fast(view: AsOfView, metrics, caps, plan, cset: ConstraintSet, readouts, est, quote_deadline,
                 out: dict | None, descs: dict, ledger: EvidenceLedger) -> tuple[PlanRow, list[str]]:
    r = view.request
    notes: list[str] = []
    out = _without_placeholders(out or {}, notes)
    base = compose_row(view, metrics, caps, plan)
    by_pair = {(m.ad_id, m.scope_id): m for m in metrics}
    refs = {e.source_id: e for e in base.evidence_refs}
    comps: list[Comparison] = []

    # completed comparisons: arms and numbers from code; what varied / isolation from the model's judgement
    judged = {a.get("comparison_id"): a for a in out.get("analyzed") or [] if isinstance(a, dict)}
    for c in readouts:
        if not c.analyzable:
            continue
        j = judged.get(c.comparison_id)
        varied = [_short(v, 80) for v in (j or {}).get("varied") or [] if str(v).strip()] or \
            [_short(c.arms[0].changed_element, 80)]
        held = [_short(v, 60) for v in (j or {}).get("held_fixed") or [] if str(v).strip()] or \
            [_short(c.arms[0].held_fixed, 80)]
        isolated = (j or {}).get("isolated") if c.multi_element is None else not c.multi_element
        lower_better = c.arms[0].primary.name.startswith("cost")
        ranked = sorted(c.arms, key=lambda a: (a.primary.value if lower_better else -a.primary.value))
        best = ranked[0]
        parts = [f"{a.arm_id} ({'/'.join(a.ad_ids)}): {a.primary.name} {_fmt(a.primary.value)} from "
                 f"{a.qualifying_outcomes} confirmed outcomes on {_money(a.spend_usd)}"
                 + ("" if a.meets_limit is None else f", secondary limit {'met' if a.meets_limit else 'missed'}")
                 for a in c.arms]
        credit = ("the arms differ in one element, so the difference can be credited to it" if isolated is True else
                  "more than one element changed, so the difference is not credited to a single element"
                  if isolated is False else "whether one element was isolated could not be confirmed")
        finding = f"{'; '.join(parts)}. {best.arm_id} performed better on the primary metric; {credit}."
        comps.append(Comparison(status="analyzed", comparison_id=c.comparison_id, arms=[a.arm_id for a in c.arms],
                                varied=varied, held_fixed=held, finding=finding))
        refs.setdefault(c.comparison_id, EvidenceRef(source_id=c.comparison_id,
                                                     detail=f"Completed comparison readout: {best.arm_id} better."))
    if judged and not comps:
        notes.append("model judged comparisons that are not analyzable; ignored")

    # proposed follow-up test: design from the model, decision rule and feasibility from code
    t = out.get("test") if isinstance(out.get("test"), dict) else None
    ads = campaign_ads(view)
    if t and t.get("base_ad") in ads and str(t.get("element", "")).strip() and str(t.get("variant", "")).strip():
        ad = t["base_ad"]
        element, variant = _short(t["element"], 60), _short(t["variant"], 90)
        held = [_short(v, 60) for v in t.get("held_fixed") or [] if str(v).strip()] or \
            ["audience", "placement", "offer", "CTA", "spend per arm"]
        hist = [m for m in metrics if m.ad_id == ad and m.primary.value is not None]
        pm = hist[0].primary if hist else None
        rule = (f"Switch to the {element} variant only if, after both arms settle, its {pm.name.replace('_', ' ')} "
                f"beats the current {ad} ({_fmt(pm.value)} {pm.unit})" if pm else
                f"Switch to the {element} variant only if, after both arms settle, it beats the current {ad} on "
                f"{r.objective.replace('_', ' ')}")
        rule += f" and its secondary rate stays {r.secondary_operator} {r.secondary_limit_pct:g}%."
        extra = {}
        if est is not None:
            extra = {"estimated_cost_usd": est.estimated_cost_usd, "available_for_test_usd": est.available_for_test_usd,
                     "fits_budget": est.fits_budget}
            if quote_deadline is not None:
                extra["fits_deadline"] = est.fits_deadline
        comps.append(Comparison(status="proposed", comparison_id=None,
                                arms=[f"{ad} current {element}", f"{ad} with {variant}"], varied=[element],
                                held_fixed=held, decision_rule=rule, **extra))
        refs.setdefault(ad, EvidenceRef(source_id=ad, detail=f"Base ad of the proposed test ({element})."))
    elif t:
        notes.append("dropped incomplete test design")

    # creative recommendation: the model's change, grounded in an inspected or quoted detail
    cr = out.get("creative") if isinstance(out.get("creative"), dict) else None
    creative: list[CreativeRecommendation] = []
    if cr and cr.get("ad_id") in ads and str(cr.get("element", "")).strip() and \
            str(cr.get("proposed_change", "")).strip():
        ad = cr["ad_id"]
        if _copies_existing(cr["proposed_change"], view.ads[ad], descs, cr.get("observed")):
            notes.append("dropped creative recommendation that restates existing copy instead of changing it")
            cr = None
    if cr and cr.get("ad_id") in ads and str(cr.get("element", "")).strip() and \
            str(cr.get("proposed_change", "")).strip():
        ad = cr["ad_id"]
        inspected = [descs[p] for p in view.ads[ad].media_paths if p in descs and descs[p].status == "described"]
        basis = (f"inspected {inspected[0].kind} {inspected[0].path.rsplit('/', 1)[-1]}" if inspected
                 else "ad copy only (media not inspected)")
        creative.append(CreativeRecommendation(
            ad_variant_id=ad, element=_short(cr["element"], 60), proposed_change=_short(cr["proposed_change"], 160),
            reason=_short(f"Observed ({basis}): {cr.get('observed') or 'see ad copy'}", 220), source_id=ad))
        refs.setdefault(ad, EvidenceRef(source_id=ad, detail=f"Campaign ad inspected ({basis})."))
    elif cr:
        notes.append("dropped incomplete creative recommendation")

    rationale = _rationale(view, plan, cset, by_pair, est, comps, creative, r.objective)
    row = base.model_copy(update={"comparisons": comps, "creative_recommendations": creative,
                                  "evidence_refs": list(refs.values()), "rationale": rationale})
    return PlanRow.model_validate(row.model_dump()), notes


def _has_placeholder(x) -> bool:
    if isinstance(x, str):
        return bool(PLACEHOLDER_RE.search(x))
    if isinstance(x, list):
        return any(_has_placeholder(v) for v in x)
    if isinstance(x, dict):
        return any(_has_placeholder(v) for v in x.values())
    return False


def _without_placeholders(out: dict, notes: list[str]) -> dict:
    """Model text with an unfilled placeholder ([URL], $X, TBD...) is not a decision: drop that item, keep the rest."""
    clean = {}
    for k, v in out.items():
        if k == "analyzed" and isinstance(v, list):
            kept = [a for a in v if not _has_placeholder(a)]
            if len(kept) < len(v):
                notes.append("dropped a comparison judgement containing a placeholder")
            clean[k] = kept
        elif k in ("test", "creative") and _has_placeholder(v):
            notes.append(f"dropped the model's {k} because it contains a placeholder")
        else:
            clean[k] = v
    return clean


def _words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (t or "").lower()) if len(w) > 2}


def _copies_existing(change: str, ad, descs: dict, observed: str | None) -> bool:
    """A proposed change that mostly repeats the ad's current copy or on-screen text is not a change."""
    cw = _words(change)
    if not cw:
        return True
    existing = " ".join([ad.ad_copy or "", ad.cta or "", observed or ""] + [
        " ".join(descs[p].facts.visible_text) for p in ad.media_paths if p in descs and descs[p].status == "described"])
    return len(cw & _words(existing)) / len(cw) > 0.7


def _rationale(view, plan, cset: ConstraintSet, by_pair, est, comps, creative, objective: str) -> str:
    s = []
    if plan.abstained_case:
        s.append(f"Nothing is funded: {plan.abstained_case} ({'; '.join(_short(u, 80) for u in plan.unresolved_rules)}).")
    elif plan.funded:
        items = []
        for f in plan.funded:
            m = by_pair.get((f.ad_id, f.scope_id))
            proj = int(f.amount_usd * _yield(m, objective)) if m is not None else None
            items.append(f"{f.ad_id} in {f.scope_id} {_money(f.amount_usd)} (limited by {f.binding_cap.replace('_', ' ')}"
                         + (f"; about {proj} projected qualifying outcomes at its confirmed rate" if proj and
                            objective != "net_value" else "") + ")")
        s.append(f"Fund {'; '.join(items)}, total {_money(plan.allocated_usd)}.")
    else:
        s.append("No placement is funded.")
    if plan.unallocated_usd >= 1 and not plan.abstained_case:
        reasons = sorted({_short(v.split(':')[0], 70) for v in plan.excluded.values()})[:3]
        s.append(f"{_money(plan.unallocated_usd)} stays unallocated"
                 + (f" because other placements were excluded ({'; '.join(reasons)})." if reasons else "."))
    applied = [d for d in cset.directives if d.type not in ("test_quote", "limit_status")]
    if applied:
        names = sorted({(getattr(d, "rule", None) or d.type).replace("_", " ") for d in applied})
        s.append("Request rules applied (read by the agent model, validated by code): " + "; ".join(names) + ".")
    if cset.unresolved:
        s.append(f"{len(cset.unresolved)} restriction(s) could not be resolved, so the affected placements stay unfunded.")
    for c in comps:
        if c.status == "analyzed":
            s.append(f"Completed comparison {c.comparison_id}: {_short(c.finding.split('. ')[-1], 140)}")
        else:
            txt = f"Proposed test: {c.arms[0]} vs {c.arms[1]}"
            if c.estimated_cost_usd is not None:
                txt += (f", cost {_money(c.estimated_cost_usd)} against {_money(c.available_for_test_usd)} left "
                        f"({'fits' if c.fits_budget else 'does not fit'} the budget")
                if c.fits_deadline is not None:
                    txt += f"; {'meets' if c.fits_deadline else 'misses'} the decision deadline"
                txt += ")"
            s.append(txt + "; it does not change today's allocation.")
    if creative:
        s.append(f"Creative: {creative[0].element} on {creative[0].ad_variant_id}: {_short(creative[0].proposed_change, 100)}.")
    return " ".join(s)


# ------------------------------------------------------------------ one case
def decide_fast(case, gw: ModelGateway | None, view: AsOfView, descs: dict, get_gw=None) -> dict:
    r = view.request
    ledger = EvidenceLedger.from_view(view)
    metrics, caps = compute_case_metrics(view), resolve_caps(view)
    readouts = analyze_comparisons(view, metrics)
    ai = {"binder": False, "judge": False}
    if needs_binding(view, caps):
        gw = gw or get_gw()
        cset = bind_micro(case, gw, view, ledger, caps)
        ai["binder"] = True
    else:
        cset = ConstraintSet(source="none")
        case.event("validation", stage="bind_constraints", skipped=True, reason="no binding text or unread limit")
    limits = {x.limit_id: x for x in view.ad_limits}
    plan = execute(metrics, caps, limits, set(view.ads), r.objective, r.budget_usd, cset)
    case.event("allocation", executor="executor-v2", plan=plan.model_dump(), allocated_usd=plan.allocated_usd,
               unallocated_usd=plan.unallocated_usd)
    flags = judge_needs(view, readouts)
    quotes = cset.of("test_quote")
    est0 = None
    if quotes:
        q = quotes[0]
        est0 = estimate_test(TestQuote(**q.model_dump(exclude={"type", "cite", "label"})), r.budget_usd,
                             plan.allocated_usd)
    out = None
    if needs_judge(flags):
        gw = gw or get_gw()
        out = judge(case, gw, view, plan, readouts, est0, descs, flags)
        ai["judge"] = True
    deadline = validated_deadline((out or {}).get("deadline"), r.question, r.as_of)
    est = est0
    if quotes and deadline is not None:
        q = quotes[0]
        est = estimate_test(TestQuote(**q.model_dump(exclude={"type", "cite", "label", "result_deadline"}),
                                      result_deadline=deadline), r.budget_usd, plan.allocated_usd)
    row, notes = compose_fast(view, metrics, caps, plan, cset, readouts, est, deadline, out, descs, ledger)
    ev = evaluate_row(view, row, cset, plan, metrics, readouts, est, deadline,
                      resolved_caps(caps, limits, cset), ledger, descs, ai,
                      judge_ok=(out is not None) if ai["judge"] else None)
    case.event("validation", stage="independent_evaluation", **ev, notes=notes)
    return {"row": json.loads(row.model_dump_json()), "cset": json.loads(cset.model_dump_json()), "eval": ev,
            "ai": ai, "flags": flags, "deadline": deadline.isoformat() if deadline else None, "notes": notes}
