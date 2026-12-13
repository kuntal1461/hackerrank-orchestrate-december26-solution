"""End-to-end demo walkthrough (M03-T05), generated only from artefacts a real agent run left on disk.

    cd code && python3 -m evaluation.demo_report case_37 case_50 case_71 > /tmp/demo_cases.md

Reads the agent work dir (drafts, evals, rows, traces), the creative description cache and the frozen offline
baseline. Makes no model call and invents nothing: a missing artefact is printed as missing. Each step is labelled
LLM (a local Ollama model decided) or PY (deterministic Python computed or enforced).
"""

from __future__ import annotations

import csv
import os
import json
import sys
from collections import defaultdict
from pathlib import Path

from agent.config import CODE_DIR, load_settings
from agent.creative.media import load_descriptions
from agent.data import AsOfView, Repository
from agent.evidence.ledger import EvidenceLedger

AGENT_DIR = CODE_DIR / ".work" / "agent"
BASELINE_CSV = CODE_DIR / ".work" / "benchmarks" / "baseline-2026-12-12" / "output.csv"


def _j(p: Path) -> dict | None:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _clip(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n] + " …"


def trace_events(agent_dir: Path, run: str | None = None) -> tuple[dict[str, list[dict]], dict[str, list[dict]], str]:
    """case_id -> events of one run (latest by default, all phases); media path -> creative llm_calls (any run).
    A call replayed from the response cache is linked to the live call that produced it (same fingerprint)."""
    dirs = sorted(p for p in (agent_dir / "traces").iterdir() if p.is_dir())
    run = run or sorted({d.name.rsplit("-", 1)[0] for d in dirs})[-1]
    by_case: dict[str, list[dict]] = defaultdict(list)
    media: dict[str, list[dict]] = defaultdict(list)
    live: dict[str, dict] = {}
    for d in dirs:
        for f in sorted(d.glob("*.jsonl")):
            evs = [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
            evs = [e for e in evs if "type" in e and "case_id" in e]
            for e in evs:
                if e["type"] == "llm_call" and e["data"]["source"] == "live":
                    live.setdefault(e["data"]["fingerprint"], e)
            start = next((e for e in evs if e["type"] == "case_start"), None)
            if start and start["data"].get("media"):
                media[start["data"]["media"]] += [e for e in evs if e["type"] == "llm_call"]
            elif d.name.startswith(run) and evs:  # usage.jsonl / run files hold no case events
                by_case[evs[0]["case_id"]] += evs
    for v in by_case.values():
        v.sort(key=lambda e: e["ts"])
        for i, e in enumerate(v):
            if e["type"] == "llm_call" and e["data"]["source"] == "cache" and e["data"]["fingerprint"] in live:
                orig = live[e["data"]["fingerprint"]]
                v[i] = {**orig, "replayed_at": e["ts"], "replay_run": e["run_id"]}
    return by_case, media, run


def _call_line(e: dict) -> str:
    d, m = e["data"], e["data"].get("meta") or {}
    src = d["source"] if "replayed_at" not in e else f"cache replay of the live call made {e['ts'][:19]}Z"
    return (f"`{d['purpose']}` · {d['provider']}/{d['model']} (digest {str(m.get('model_digest', ''))[:12] or 'n/a'})"
            f" · prompt `{d['prompt_version']}` · source {src} · {d['input_tokens']} in / {d['output_tokens']}"
            f" out · {round(d['latency_ms'] / 1000, 1)} s · {m.get('tokens_per_s', 'n/a')} tok/s")


def _user_msg(e: dict) -> str:
    msgs = e["data"].get("messages") or []
    return next((m["content"] for m in reversed(msgs) if m["role"] == "user"), "")


def baseline_rows() -> dict[str, dict]:
    if not BASELINE_CSV.exists():
        return {}
    with BASELINE_CSV.open(encoding="utf-8", newline="") as fh:
        return {r["case_id"]: r for r in csv.DictReader(fh)}


def case_section(cid: str, repo: Repository, agent_dir: Path, events: list[dict], media_calls: dict,
                 descs: dict, base: dict | None) -> tuple[str, dict]:
    view = AsOfView.for_case(repo, cid)
    r = view.request
    draft, ev = _j(agent_dir / "drafts" / f"{cid}.json"), _j(agent_dir / "evals" / f"{cid}.json")
    final = _j(agent_dir / "rows" / f"{cid}.json")
    calls = [e for e in events if e["type"] == "llm_call"]
    out = [f"## {cid}", "", "### 1. Request (PY: read-only dataset)", "",
           f"- as_of **{r.as_of}** · budget **${r.budget_usd:,.2f}** · objective `{r.objective}` · success event "
           f"`{r.success_event}` · secondary `{r.secondary_metric} {r.secondary_operator} {r.secondary_limit_pct}%`",
           f"- Question: {r.question}", "", "### 2. Client brief (PY: retrieved by campaign)", ""]
    out.append(f"- `{view.brief.path}`: **{view.brief.title}**. {_clip(view.brief.text, 500)}" if view.brief
               else "- no brief declares this campaign")
    out += ["", "### 3. Evidence at as_of (PY: as_of-filtered view, metrics recomputed from counts)", "", "```text",
            (draft or {}).get("context", "draft missing"), "```", ""]

    out += ["### 4. Model calls (LLM: every call below is a real local Ollama inference)", ""]
    media_paths = list(dict.fromkeys(p for a in sorted(view.ads.values(), key=lambda x: x.ad_id)
                                     if a.campaign_id == r.campaign_id and a.ad_source == "campaign"
                                     for p in a.media_paths))  # several ads may share one file
    all_calls = [e for p in media_paths for e in media_calls.get(p, [])] + calls
    for i, e in enumerate(all_calls, 1):
        out.append(f"{i}. {_call_line(e)}")
        if e["data"]["purpose"] != "describe_media":
            out.append(f"   - asked: {_clip(_user_msg(e).split('ALLOCATION')[0][-300:], 300)}")
        out.append(f"   - replied: `{_clip(e['data'].get('response', ''), 600)}`")
    if not all_calls:
        out.append("- no model call recorded")
    out.append("")

    cset = (draft or {}).get("cset") or {}
    out += ["### 5. Constraint interpretation (LLM proposes, PY grounds and validates; ADR-015)", ""]
    for d in cset.get("directives", []):
        fields = {k: v for k, v in d.items() if k not in ("cite", "type") and v not in (None, [], "")}
        out.append(f"- accepted **{d['type']}** {json.dumps(fields)} ← `{d['cite']['source_id']}`: "
                   f"“{_clip(d['cite']['quote'], 160)}”")
    for u in cset.get("unresolved", []):
        out.append(f"- unresolved ({u['source_id']}): “{_clip(u['text'], 140)}”: {u['why']}")
    for x in cset.get("rejected", []):
        out.append(f"- rejected by code: {_clip(json.dumps(x), 200)}")
    if not cset:
        out.append("- draft missing")
    out += ["", "### 6. Creative inspection (LLM: vision model; facts only, cached per file)", ""]
    for p in media_paths:
        d = descs.get(p)
        if d is None:
            out.append(f"- `{p}`: not inspected")
            continue
        f = d.facts
        out.append(f"- `{p}` ({d.kind}{f', {d.duration_s:.0f} s, frames at {d.frames_s}' if d.kind == 'video' else ''}"
                   f"{', audio ' + d.audio if d.kind == 'video' else ''}): {d.status}. "
                   + (f"{f.summary} Text: {f.visible_text[:4]}. Claims: {f.promotional_claims[:3]}. CTA: "
                      f"{f.call_to_action}." if f else (d.error or "")))
    if not media_paths:
        out.append("- campaign has no media")
    out += ["", "### 7–8. Metrics and allocation (PY: executor under the validated constraints)", "", "```text",
            (draft or {}).get("allocation", "draft missing"), "```", ""]
    out += ["### 9. Independent evaluator (LLM: different model family) + code checks (PY)", ""]
    out.append(f"- evaluator verdict: **{(ev or {}).get('verdict', 'missing')}**; issues: {(ev or {}).get('issues')}")
    out.append(f"- code issues on the draft: {(draft or {}).get('code_issues')}; revised: {(draft or {}).get('revised')}")

    cells = (final or {}).get("cells")
    ledger = EvidenceLedger.from_view(view)
    refs = json.loads(cells["evidence_refs_json"]) if cells else []
    outside = [x["source_id"] for x in refs if x["source_id"] not in ledger]
    out += ["", "### 10. Final structured prediction (contract-validated row)", ""]
    if cells:
        out += ["```json", json.dumps({k: (json.loads(v) if k.endswith("_json") else v) for k, v in cells.items()},
                                      ensure_ascii=False, indent=1), "```"]
    else:
        out.append("- no final row (see trace)")
    if base:
        out += ["", f"**Frozen offline baseline** (no model): allocations `{base['allocations_json']}` · unallocated "
                    f"${base['unallocated_budget_usd']}"]
    stats = {"calls": len(all_calls), "in": sum(e["data"]["input_tokens"] for e in all_calls),
             "out": sum(e["data"]["output_tokens"] for e in all_calls),
             "seconds": round(sum(e["data"]["latency_ms"] for e in all_calls) / 1000, 1),
             "non_ollama": [e["data"]["provider"] for e in all_calls if e["data"]["provider"] != "ollama"],
             "no_digest": sum(1 for e in all_calls if not (e["data"].get("meta") or {}).get("model_digest")
                              and e["data"]["source"] == "live"),
             "refs_outside_asof_view": outside, "final": bool(cells), "verdict": (ev or {}).get("verdict")}
    out += ["", f"**Verification:** {json.dumps(stats)}", ""]
    return "\n".join(out), stats


def main(argv: list[str]) -> int:
    cids = argv or ["case_37", "case_50", "case_71"]
    settings = load_settings()
    repo = Repository(settings.resolve(settings.paths.dataset_dir))
    try:
        by_case, media, run = trace_events(AGENT_DIR, os.environ.get("DEMO_RUN"))
        print(f"<!-- generated by evaluation/demo_report.py from run {run} -->")
        descs = load_descriptions(settings.resolve(settings.cache.dir) / "creative")
        base = baseline_rows()
        for cid in cids:
            text, _ = case_section(cid, repo, AGENT_DIR, by_case.get(cid, []), media, descs, base.get(cid))
            print(text)
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
