import json
from datetime import date

import pytest

from agent.config import REPO_ROOT, Cache, Limits, ModelRole, Paths, Settings
from agent.llm import Message, MockProvider, ModelRequest, ModelResponse, TokenUsage
from agent.llm.gateway import ModelGateway, ResponseCache
from agent.tracing import (LimitReached, Price, PricingTable, Redactor, RunContext, TraceEvent, estimate_cost,
                           read_trace)

FAKE_KEY = "sk-ant-api03-" + "Zz9" * 12  # fake, built at runtime
AS_OF = date(2030, 3, 10)


def make_settings(tmp, agent=None, **limits):
    return Settings.model_validate({
        "paths": Paths(traces_dir=tmp / "traces").model_dump(),
        "cache": Cache(dir=tmp / "cache").model_dump(),
        "limits": Limits(**limits).model_dump(),
        "models": {"agent": agent or {}},
    })


def req(text="hello", case_id="c1", as_of=AS_OF, pv="p-v1", **kw):
    return ModelRequest(role=ModelRole.AGENT, messages=(Message(role="user", content=text),), case_id=case_id,
                        as_of=as_of, prompt_version=pv, purpose="test", **kw)


class FakePaid:
    """Stands in for a paid adapter: reports fixed real usage, never touches the network."""
    can_reach_network = False

    def __init__(self, provider="anthropic", model="paid-model"):
        self.provider, self.model, self.calls = provider, model, []

    def complete(self, request):
        self.calls.append(request)
        return ModelResponse(text="ok", provider=self.provider, model=self.model,
                             usage=TokenUsage(input_tokens=1000, output_tokens=200))


def run_ctx(tmp, settings=None, run_id="run1", **kw):
    return RunContext(settings or make_settings(tmp), run_id=run_id, environ=kw.pop("environ", {}), **kw)


# ------------------------------------------------------------------ trace schema
def test_trace_schema_steps_and_files(tmp_path):
    run = run_ctx(tmp_path)
    case = run.start_case("c1", AS_OF, request_hash="abc")
    case.event("context_built", hidden={"outcome_reports": 2})
    ModelGateway(run, "agent", MockProvider()).complete(case, req())
    case.run_tool("lookup", {"x": 1}, lambda x: {"value": x, "source_ids": ["dl_1"]})
    case.event("allocation", rows=[])
    case.end("ok")
    summary = run.finish()
    events = read_trace(run.dir / "c1.jsonl")
    assert [e.step for e in events] == list(range(len(events)))
    assert [e.type for e in events] == ["case_start", "context_built", "llm_call", "tool_call", "allocation",
                                        "case_end"]
    assert events[0].data["as_of"] == "2030-03-10" and events[3].data["source_ids"] == ["dl_1"]
    for line in (run.dir / "c1.jsonl").read_text().splitlines():
        TraceEvent.model_validate(json.loads(line))
    assert summary["status"] == "completed" and summary["cases"]["c1"]["status"] == "ok"
    assert {p.name for p in run.dir.iterdir()} == {"run.json", "c1.jsonl", "usage.jsonl", "run_summary.json"}
    with pytest.raises(ValueError):
        run.start_case("c1", AS_OF)  # a case is traced once per run


def test_trace_dir_guard_keeps_dev_transcripts_separate(tmp_path):
    for bad in (REPO_ROOT / "agent-trace", REPO_ROOT / "dataset" / "x", REPO_ROOT / "log.txt",
                tmp_path / "agent-trace" / "claude-code"):
        with pytest.raises(ValueError):
            RunContext(make_settings(tmp_path), run_id="r", traces_dir=bad, environ={})
    assert not (REPO_ROOT / "agent-trace").exists()
    with pytest.raises(ValueError):
        run_ctx(tmp_path, run_id="../escape")


# ------------------------------------------------------------------ cost
def test_cost_matches_hand_calculation():
    p = Price(provider="x", model="y", input=3.0, output=15.0, cache_read=0.3, cache_write=3.75, source="t",
              verified_on="2026-12-12")
    u = TokenUsage(input_tokens=1000, output_tokens=500, cache_read_tokens=2000, cache_write_tokens=100)
    assert estimate_cost(u, p) == pytest.approx((1000 * 3 + 500 * 15 + 2000 * 0.3 + 100 * 3.75) / 1e6)  # 0.011475
    assert estimate_cost(u, None) is None
    table = PricingTable.load()
    assert table.lookup("mock", "anything").input == 0.0 and table.lookup("anthropic", "m") is None


def test_unverified_price_refused_before_any_call(tmp_path):
    run = run_ctx(tmp_path, make_settings(tmp_path, max_run_usd=10, max_case_usd=10))
    paid = FakePaid()
    case = run.start_case("c1", AS_OF)
    with pytest.raises(LimitReached) as e:
        ModelGateway(run, "agent", paid).complete(case, req())
    assert e.value.limit == "unverified_price" and paid.calls == []
    assert run.finish()["stop_reason"] == "unverified_price"


def test_paid_cost_accounted_and_usd_caps(tmp_path):
    priced = {"input_usd_per_mtok": 3.0, "output_usd_per_mtok": 15.0}
    run = run_ctx(tmp_path, make_settings(tmp_path, agent=priced, max_run_usd=1.0, max_case_usd=1.0,
                                          max_output_tokens_per_call=1000))
    case = run.start_case("c1", AS_OF)
    ModelGateway(run, "agent", FakePaid()).complete(case, req())
    assert run.ledger.records[0].cost_usd == pytest.approx((1000 * 3 + 200 * 15) / 1e6)  # 0.006
    # case cap: worst case (1000 out tokens * $15/M = 0.015) does not fit
    run2 = run_ctx(tmp_path, make_settings(tmp_path, agent=priced, max_run_usd=1.0, max_case_usd=0.01,
                                           max_output_tokens_per_call=1000), run_id="run2")
    c = run2.start_case("c1", AS_OF)
    with pytest.raises(LimitReached, match="max_case_usd"):
        ModelGateway(run2, "agent", FakePaid()).complete(c, req("x"))
    # run cap: refused, run stopped, reason recorded
    run3 = run_ctx(tmp_path, make_settings(tmp_path, agent=priced, max_run_usd=0.01, max_case_usd=1.0,
                                           max_output_tokens_per_call=1000), run_id="run3")
    c = run3.start_case("c1", AS_OF)
    with pytest.raises(LimitReached) as e:
        ModelGateway(run3, "agent", FakePaid()).complete(c, req("y"))
    assert e.value.scope == "run" and run3.finish()["stop_reason"] == "max_run_usd"


def test_zero_budget_still_allows_free_mock(tmp_path):
    run = run_ctx(tmp_path)  # defaults: max_run_usd = 0
    case = run.start_case("c1", AS_OF)
    assert ModelGateway(run, "agent", MockProvider()).complete(case, req()).text.startswith("MOCK[")
    assert run.ledger.spent() == 0.0 and run.ledger.records[0].tokens_estimated


# ------------------------------------------------------------------ redaction
def test_fake_key_never_reaches_disk(tmp_path):
    env = {"AGENT_API_KEY": FAKE_KEY, "OTHER_TOKEN": "tok-" + "q" * 20}
    s = make_settings(tmp_path, agent={"api_key_env": "AGENT_API_KEY"})
    run = run_ctx(tmp_path, s, environ=env)
    case = run.start_case("c1", AS_OF, note=f"key {FAKE_KEY}")
    gw = ModelGateway(run, "agent", MockProvider(responder=lambda r: f"echo {FAKE_KEY} {env['OTHER_TOKEN']}"))
    gw.complete(case, req(f"use {FAKE_KEY} and Authorization: Bearer abcdefghijklmnopqrstu"))
    case.run_tool("t", {"api_key": "plainvalue123", "q": f"{FAKE_KEY} mail me at someone@example.com"},
                  lambda **kw: {"echo": kw})
    case.end()
    run.finish()
    blobs = [p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()]
    assert blobs and not any(FAKE_KEY in b or env["OTHER_TOKEN"] in b or "plainvalue123" in b
                             or "someone@example.com" in b or "abcdefghijklmnopqrstu" in b for b in blobs)
    assert any("[REDACTED]" in b for b in blobs)


def test_redactor_leaves_ordinary_text_alone():
    r = Redactor(environ={})
    s = "input_tokens: 12345678, spend_usd=55.0, scope_110, ad-limit_01, case_36"
    assert r(s) == s


# ------------------------------------------------------------------ dedupe and cache
def test_identical_request_served_once(tmp_path):
    run = run_ctx(tmp_path)
    mock = MockProvider()
    gw = ModelGateway(run, "agent", mock)
    case = run.start_case("c1", AS_OF)
    a, b = gw.complete(case, req()), gw.complete(case, req())
    assert len(mock.calls) == 1 and a.text == b.text and b.cached
    assert [r.source for r in run.ledger.records] == ["live", "dedupe"] and run.ledger.records[1].cost_usd == 0


def test_disk_cache_reuse_and_invalidation(tmp_path):
    run1 = run_ctx(tmp_path)
    c = run1.start_case("c1", AS_OF)
    ModelGateway(run1, "agent", MockProvider()).complete(c, req())
    ModelGateway(run1, "agent", MockProvider()).complete(c, req("media", case_id=None, as_of=None))

    run2 = run_ctx(tmp_path, run_id="run2")
    mock = MockProvider()
    gw = ModelGateway(run2, "agent", mock)
    c1 = run2.start_case("c1", AS_OF)
    gw.complete(c1, req())
    assert mock.calls == [] and run2.ledger.records[-1].source == "cache"
    gw.complete(c1, req(pv="p-v2"))  # prompt version changed
    ModelGateway(run2, "agent", MockProvider(model="other-model")).complete(c1, req())  # model changed
    c2 = run2.start_case("c2", AS_OF)
    gw.complete(c2, req(case_id="c2"))  # same text, other case: never reuses c1's answer
    c3 = run2.start_case("c3", date(2030, 3, 9))
    gw.complete(c3, req(case_id="c3", as_of=date(2030, 3, 9)))
    gw.complete(c2, req("media", case_id=None, as_of=None))  # declared case-independent: reusable
    assert [r.source for r in run2.ledger.records] == ["cache", "live", "live", "live", "live", "cache"]


def test_tampered_or_corrupt_cache_entry_is_a_miss(tmp_path):
    run1 = run_ctx(tmp_path)
    c = run1.start_case("c1", AS_OF)
    gw = ModelGateway(run1, "agent", MockProvider())
    gw.complete(c, req("a"))
    gw.complete(c, req("b"))
    files = sorted((tmp_path / "cache" / "responses").rglob("*.json"))
    assert len(files) == 2
    entry = json.loads(files[0].read_text())
    entry["case_id"] = "other_case"
    files[0].write_text(json.dumps(entry))
    files[1].write_text("{not json")
    run2 = run_ctx(tmp_path, run_id="run2")
    mock = MockProvider()
    c = run2.start_case("c1", AS_OF)
    gw2 = ModelGateway(run2, "agent", mock)
    gw2.complete(c, req("a"))
    gw2.complete(c, req("b"))
    assert len(mock.calls) == 2


def test_contamination_guard(tmp_path):
    run = run_ctx(tmp_path)
    gw = ModelGateway(run, "agent", MockProvider())
    case = run.start_case("c1", AS_OF)
    for bad in (req(case_id="c2"), req(as_of=date(2030, 3, 11))):
        with pytest.raises(ValueError, match="contamination"):
            gw.complete(case, bad)
    with pytest.raises(ValueError, match="role"):
        ModelGateway(run, "evaluator", MockProvider()).complete(case, req())


# ------------------------------------------------------------------ limits and graceful termination
def test_model_call_cap_with_skip_case(tmp_path):
    run = run_ctx(tmp_path, make_settings(tmp_path, max_model_calls_per_case=2, on_limit="skip_case"))
    gw = ModelGateway(run, "agent", MockProvider())
    c1 = run.start_case("c1", AS_OF)
    gw.complete(c1, req("1"))
    gw.complete(c1, req("1"))  # dedupe: not a new live call
    gw.complete(c1, req("2"))
    with pytest.raises(LimitReached, match="max_model_calls_per_case"):
        gw.complete(c1, req("3"))
    with pytest.raises(LimitReached):  # the case stays closed
        gw.complete(c1, req("4"))
    c1.end()
    c2 = run.start_case("c2", AS_OF)
    gw.complete(c2, req("1", case_id="c2"))  # next case still runs
    c2.end()
    s = run.finish()
    assert s["status"] == "completed" and s["cases"]["c1"]["status"] == "limited"
    assert s["cases"]["c1"]["limit"] == "max_model_calls_per_case" and s["cases"]["c2"]["status"] == "ok"
    assert any(e.type == "limit" for e in read_trace(run.dir / "c1.jsonl"))


def test_stop_gracefully_refuses_later_calls(tmp_path):
    run = run_ctx(tmp_path, make_settings(tmp_path, max_model_calls_per_case=1))
    gw = ModelGateway(run, "agent", MockProvider())
    c1 = run.start_case("c1", AS_OF)
    gw.complete(c1, req("1"))
    with pytest.raises(LimitReached):
        gw.complete(c1, req("2"))
    c2 = run.start_case("c2", AS_OF)
    with pytest.raises(LimitReached, match="run_stopped"):
        gw.complete(c2, req("1", case_id="c2"))
    s = run.finish()
    assert s["status"] == "stopped" and s["stop_reason"] == "max_model_calls_per_case"


def test_token_caps(tmp_path):
    run = run_ctx(tmp_path, make_settings(tmp_path, max_input_tokens_per_call=10, on_limit="skip_case"))
    mock = MockProvider()
    gw = ModelGateway(run, "agent", mock)
    with pytest.raises(LimitReached, match="max_input_tokens_per_call"):
        gw.complete(run.start_case("c1", AS_OF), req("x" * 400, case_id="c1"))
    with pytest.raises(LimitReached, match="max_output_tokens_per_call"):
        gw.complete(run.start_case("c2", AS_OF), req("short", case_id="c2", max_output_tokens=5000))
    c3 = run.start_case("c3", AS_OF)
    gw.complete(c3, req("short", case_id="c3"))
    assert mock.calls[0].max_output_tokens == 4000 and len(mock.calls) == 1  # cap applied when unset


def test_tool_and_revision_caps(tmp_path):
    run = run_ctx(tmp_path, make_settings(tmp_path, max_tool_calls_per_case=2, max_revisions=1,
                                          on_limit="skip_case"))
    c = run.start_case("c1", AS_OF)
    with pytest.raises(KeyError):
        c.run_tool("bad", {}, lambda: {}["missing"])  # errors are traced and re-raised
    c.run_tool("ok", {}, lambda: {"source_ids": ["x"]})
    with pytest.raises(LimitReached, match="max_tool_calls_per_case"):
        c.run_tool("ok", {}, lambda: {})
    tools = [e for e in read_trace(run.dir / "c1.jsonl") if e.type == "tool_call"]
    assert "KeyError" in tools[0].data["error"] and tools[1].data["source_ids"] == ["x"]
    c2 = run.start_case("c2", AS_OF)
    assert c2.record_revision("constraint violated") == 1
    with pytest.raises(LimitReached, match="max_revisions"):
        c2.record_revision("again")


def test_usage_totals_equal_records(tmp_path):
    run = run_ctx(tmp_path)
    gw = ModelGateway(run, "agent", MockProvider())
    for cid in ("c1", "c2"):
        c = run.start_case(cid, AS_OF)
        gw.complete(c, req("a", case_id=cid))
        gw.complete(c, req("a", case_id=cid))
        gw.complete(c, req("b", case_id=cid))
        c.end()
    s = run.finish()["usage"]
    live = [r for r in run.ledger.records if r.source == "live"]
    assert s["calls_total"] == 6 and s["calls_live"] == 4 and s["calls_replayed"] == 2
    assert s["input_tokens"] == sum(r.input_tokens for r in live) and s["tokens_estimated"] is True
    lines = (run.dir / "usage.jsonl").read_text().splitlines()
    assert len(lines) == len(run.ledger.records)
