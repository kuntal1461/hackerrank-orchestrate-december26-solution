"""M03-T01: Ollama adapter against a fake *local* HTTP server (no real model, $0), plus TD-01..TD-04."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agent.config import CODE_DIR, ModelRole, RoleModelConfig, load_settings
from agent.llm.gateway import ModelGateway
from agent.llm.ollama import ModelReplyError, ModelUnavailableError, OllamaProvider, check_local
from agent.llm.types import Message, ModelRequest, ModelResponse, TokenUsage
from agent.tracing.run import LimitReached, RunContext

EXAMPLE = CODE_DIR / "config" / "settings.example.toml"


class _Fake(BaseHTTPRequestHandler):
    script: list = []  # queued /api/chat behaviours: dict body, int status, or "garbage"
    seen: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, payload):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._send(200, {"models": [{"name": "fake:1b", "digest": "abc123"}, {"name": "eye:1b", "digest": "def"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            caps = ["completion", "vision", "tools"] if body["model"] == "eye:1b" else ["completion"]
            return self._send(200, {"capabilities": caps})
        _Fake.seen.append(body)
        nxt = _Fake.script.pop(0) if _Fake.script else {}
        if nxt == "garbage":
            return self._send(200, b"<html>oops")
        if isinstance(nxt, int):
            return self._send(nxt, {"error": "model 'x' not found" if nxt == 404 else "boom"})
        msg = {"role": "assistant", "content": nxt.get("content", '{"ok": true}')}
        if "tool_calls" in nxt:
            msg["tool_calls"] = nxt["tool_calls"]
        self._send(200, {"message": msg, "done_reason": "stop", "prompt_eval_count": 120, "eval_count": 30,
                         "load_duration": 2_000_000_000, "prompt_eval_duration": 400_000_000,
                         "eval_duration": 1_500_000_000, "total_duration": 4_000_000_000})


@pytest.fixture()
def server():
    httpd = HTTPServer(("127.0.0.1", 0), _Fake)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    _Fake.script, _Fake.seen = [], []
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _cfg(url, model="fake:1b", **kw):
    return RoleModelConfig(provider="ollama", model=model, base_url=url, max_retries=1, timeout_s=5, num_ctx=4096, **kw)


def _req(**kw):
    return ModelRequest(role=ModelRole.AGENT, messages=(Message(role="user", content="hi"),), max_output_tokens=50, **kw)


def test_chat_usage_timing_and_options(server):
    p = OllamaProvider(_cfg(server))
    assert p.digest == "abc123" and p.capabilities == ("completion",)
    r = p.complete(_req(json_schema={"type": "object"}))
    assert r.text == '{"ok": true}' and (r.usage.input_tokens, r.usage.output_tokens) == (120, 30)
    assert not r.usage.estimated and r.meta["load_ms"] == 2000 and r.meta["tokens_per_s"] == 20.0
    body = _Fake.seen[-1]
    assert body["format"] == {"type": "object"} and body["stream"] is False
    assert body["options"] == {"temperature": 0.0, "num_predict": 50, "num_ctx": 4096, "seed": 7}
    assert "think" not in body  # the model has no thinking capability


def test_images_and_tools(server, tmp_path):
    img = tmp_path / "a.jpg"
    img.write_bytes(b"\xff\xd8fakejpeg")
    tool = {"type": "function", "function": {"name": "get_x", "parameters": {"type": "object"}}}
    _Fake.script = [{"content": "", "tool_calls": [{"function": {"name": "get_x", "arguments": {"a": 1}}}]}]
    p = OllamaProvider(_cfg(server, model="eye:1b"))
    r = p.complete(ModelRequest(role=ModelRole.AGENT, messages=(Message(role="user", content="look", images=(str(img),)),),
                                tools=(tool,)))
    assert r.tool_calls == ({"name": "get_x", "arguments": {"a": 1}},)
    assert _Fake.seen[-1]["messages"][0]["images"][0] and _Fake.seen[-1]["tools"] == [tool]
    with pytest.raises(ModelReplyError, match="vision"):  # text-only model refuses images, no silent drop
        OllamaProvider(_cfg(server)).complete(ModelRequest(role=ModelRole.AGENT, messages=(
            Message(role="user", content="x", images=(str(img),)),)))


def test_retries_bounded_and_errors_surface(server):
    _Fake.script = [500, {"content": "fine"}]
    assert OllamaProvider(_cfg(server)).complete(_req()).text == "fine"  # one retry
    _Fake.script = [500, 500, 500]
    with pytest.raises(ModelReplyError):
        OllamaProvider(_cfg(server)).complete(_req())
    _Fake.script = ["garbage", "garbage"]
    with pytest.raises(ModelReplyError, match="malformed"):
        OllamaProvider(_cfg(server)).complete(_req())
    _Fake.script = [404]
    with pytest.raises(ModelUnavailableError):
        OllamaProvider(_cfg(server)).complete(_req())


def test_missing_model_and_unreachable_server(server):
    with pytest.raises(ModelUnavailableError, match="not installed"):
        OllamaProvider(_cfg(server, model="nope:7b"))
    with pytest.raises(ModelUnavailableError, match="unreachable"):
        OllamaProvider(_cfg("http://127.0.0.1:9"))


@pytest.mark.parametrize("url,model", [("http://10.0.0.5:11434", "fake:1b"), ("https://ollama.com", "fake:1b"),
                                       ("http://127.0.0.1:11434", "gpt-oss:120b-cloud"),
                                       ("http://localhost:11434", "qwen3:cloud")])
def test_td04_local_only(url, model):
    with pytest.raises(ValueError):
        check_local(url, model)


def test_gateway_records_real_usage_and_meta(server, tmp_path):
    s = load_settings(EXAMPLE, environ={"ORCH_CACHE_ENABLED": "false"})
    run = RunContext(s, run_id="o1", traces_dir=tmp_path / "t", environ={})
    gw = ModelGateway(run, "agent", OllamaProvider(_cfg(server)))
    case = run.start_case("c1", None)
    gw.complete(case, _req())
    rec = run.ledger.records[-1]
    assert rec.input_tokens == 120 and not rec.tokens_estimated and rec.cost_usd == 0.0 and rec.meta["eval_ms"] == 1500


# ------------------------------------------------------------------ TD-01 / TD-02 / TD-03 (gateway)
class _Paid:
    provider, model, can_reach_network = "anthropic", "paid-x", False

    def __init__(self, out_tokens=10):
        self.out = out_tokens

    def complete(self, request):
        return ModelResponse(text="x", provider=self.provider, model=self.model,
                             usage=TokenUsage(input_tokens=10, output_tokens=self.out))


def _paid_run(tmp_path, **limits):
    env = {"ORCH_CACHE_ENABLED": "false", "ORCH_AGENT_INPUT_USD_PER_MTOK": "1000000", "ORCH_AGENT_OUTPUT_USD_PER_MTOK": "1000000",
           **{f"ORCH_LIMITS_{k.upper()}": str(v) for k, v in limits.items()}}
    s = load_settings(EXAMPLE, environ=env)
    return RunContext(s, run_id="p", traces_dir=tmp_path / "t", environ={})


def test_td02_post_call_overshoot_stops_run(tmp_path):
    # worst-case estimate fits ($1 per token, cap $200, out cap 5) but the provider reports 500 output tokens
    run = _paid_run(tmp_path, max_run_usd=200, max_case_usd=200, max_output_tokens_per_call=5)
    gw = ModelGateway(run, "agent", _Paid(out_tokens=500), cache=None)
    case = run.start_case("c1", None)
    gw.complete(case, ModelRequest(role=ModelRole.AGENT, messages=(Message(role="user", content="hi"),), max_output_tokens=5))
    assert run.ledger.spent() > 200 and run.stop_reason == "max_run_usd"
    with pytest.raises(LimitReached):
        gw.complete(case, ModelRequest(role=ModelRole.AGENT, messages=(Message(role="user", content="again"),),
                                       max_output_tokens=5))


@pytest.mark.parametrize("limits,req_kw,limit", [
    ({"max_input_tokens_per_call": 1}, {}, "max_input_tokens_per_call"),
    ({"max_output_tokens_per_call": 5}, {"max_output_tokens": 50}, "max_output_tokens_per_call"),
    ({"max_run_usd": 1000, "max_case_usd": 1}, {}, "max_case_usd"),
    ({"max_run_usd": 1}, {}, "max_run_usd"),
    ({"max_model_calls_per_case": 0}, {}, "max_model_calls_per_case"),
])
def test_td03_every_limit_branch_traced(tmp_path, limits, req_kw, limit):
    run = _paid_run(tmp_path, **({"max_run_usd": 1000, "max_case_usd": 1000} | limits))
    gw = ModelGateway(run, "agent", _Paid(), cache=None)
    case = run.start_case("c1", None)
    with pytest.raises(LimitReached):
        gw.complete(case, ModelRequest(role=ModelRole.AGENT, messages=(Message(role="user", content="hello " * 20),),
                                       **({"max_output_tokens": 5} | req_kw)))
    case.end("limit")
    summary = run.finish()
    events = [json.loads(x) for p in (tmp_path / "t").rglob("c1.jsonl") for x in p.read_text().splitlines()]
    assert any(e["type"] == "limit" and e["data"].get("limit") == limit for e in events)
    assert limit in json.dumps(summary if summary is not None else
                               json.loads(next((tmp_path / "t").rglob("run_summary.json")).read_text()))


def test_td01_estimate_calibrated_from_real_usage(tmp_path, server):
    s = load_settings(EXAMPLE, environ={"ORCH_CACHE_ENABLED": "false"})
    run = RunContext(s, run_id="cal", traces_dir=tmp_path / "t", environ={})
    gw = ModelGateway(run, "agent", OllamaProvider(_cfg(server)), cache=None)
    case = run.start_case("c1", None)
    raw = gw.estimate_input(_req())
    gw.complete(case, _req())  # reports 120 real input tokens for a tiny prompt
    assert gw.estimate_input(_req()) > raw  # later estimates use the measured ratio
