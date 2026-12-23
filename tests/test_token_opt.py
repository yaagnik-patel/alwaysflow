"""Tests for AlwaysFlow Token Optimizer, Free/Paid API classifier, and Dashboard stats."""

from __future__ import annotations

import json

from alwaysflow.brain.prompt import build_context, system_prompt
from alwaysflow.config import Config
from alwaysflow.providers.base import Message, ProviderError
from alwaysflow.providers.openrouter import OpenRouterProvider
from alwaysflow.token_opt import QuotaStatus, describe_model_api, estimate_cost_usd, get_token_budget, summarize_runs
from alwaysflow.types import DisplayGeometry, Frame


def test_token_budget_eco_vs_full():
    cfg = Config(max_edge=1280, max_tokens=800, jpeg_quality=80)
    eco = get_token_budget(True, cfg)
    full = get_token_budget(False, cfg)
    assert eco.max_edge < full.max_edge
    assert eco.element_limit < full.element_limit
    assert eco.max_tokens < full.max_tokens
    assert eco.compact_prompt is True and full.compact_prompt is False


def test_describe_model_api_free_vs_paid():
    cfg = Config()
    free_m = describe_model_api("openrouter:google/gemma-4-31b-it:free", cfg)
    assert free_m.is_free is True
    assert free_m.tier == "FREE"
    assert free_m.vendor_name == "OpenRouter API"

    paid_m = describe_model_api("openrouter:google/gemini-3-flash-preview", cfg)
    assert paid_m.is_free is False
    assert paid_m.tier == "PAID"
    assert paid_m.supports_cache is True
    assert paid_m.prompt_per_m == 0.50

    local_m = describe_model_api("ollama:qwen2.5vl:7b", cfg)
    assert local_m.is_free is True
    assert local_m.tier == "LOCAL FREE"
    assert local_m.key_ready is True


def test_openrouter_prompt_caching_enabled_for_anthropic_and_gemini():
    p_gem = OpenRouterProvider("google/gemini-3-flash-preview", "k", "https://openrouter.ai/api/v1")
    pl = p_gem.payload([Message("system", "SYS"), Message("user", "HI")], (), 400)
    assert isinstance(pl["messages"][0]["content"], list)
    assert pl["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}

    p_other = OpenRouterProvider("google/gemma-4-31b-it:free", "k", "https://openrouter.ai/api/v1")
    pl2 = p_other.payload([Message("system", "SYS"), Message("user", "HI")], (), 400)
    assert pl2["messages"][0]["content"] == "SYS"


def test_compact_prompt_reduces_token_footprint():
    full_p = system_prompt("pixels", platform="windows", win_open=True, draw=False, compact=False)
    eco_p = system_prompt("pixels", platform="windows", win_open=True, draw=False, compact=True)
    assert len(eco_p) < len(full_p) * 0.75

    disp = DisplayGeometry(1, 0, 0, 1280, 720, 1.0)
    fr = Frame(seq=1, t=1.0, display=disp, width=1024, height=576, jpeg=b"")
    hist = [f"cmd {i}" for i in range(12)]
    ctx_full = build_context(task="test", frame=fr, turn=1, max_turns=10, held="none", confirmed=hist, feedback=[], compact=False)
    ctx_eco = build_context(task="test", frame=fr, turn=1, max_turns=10, held="none", confirmed=hist, feedback=[], compact=True)
    assert "cmd 0" in ctx_full
    assert "cmd 0" not in ctx_eco
    assert "cmd 11" in ctx_eco


def test_summarize_runs_and_cost(tmp_path):
    run_file = tmp_path / "20261223-160000-abc123.jsonl"
    events = [
        {"t": 0.1, "type": "turn", "turn": 1, "context": "Task: Check Neev site\n...", "provider": "openrouter:google/gemini-3-flash-preview"},
        {"t": 1.2, "type": "turn_done", "turn": 1, "input_tokens": 1800, "output_tokens": 40, "cached_tokens": 900, "cost_usd": 0.0006, "provider": "openrouter:google/gemini-3-flash-preview"},
        {"t": 2.0, "type": "run_done", "status": "done", "turns": 1, "provider": "openrouter:google/gemini-3-flash-preview"},
    ]
    run_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    summary = summarize_runs(tmp_path, Config())
    assert summary["total_runs"] == 1
    assert summary["total_turns"] == 1
    assert summary["input_tokens"] == 1800
    assert summary["cached_tokens"] == 900
    assert summary["saved_tokens"] > 900
    assert abs(summary["total_cost_usd"] - 0.0006) < 1e-6

    assert estimate_cost_usd("openrouter:google/gemma-4-31b-it:free", 10000, 500) == 0.0
    paid_c = estimate_cost_usd("openrouter:google/gemini-3-flash-preview", 1_000_000, 0, cached_tokens=500_000)
    assert abs(paid_c - 0.275) < 1e-6


def test_quota_status_summary():
    q = QuotaStatus(free_used=10, free_limit=50, free_remaining=40, limit_usd=100.0, limit_remaining_usd=99.5, usage_daily_usd=0.05)
    pct_f, lbl_f, _ = q.summary_for("openrouter:google/gemma-4-31b-it:free")
    assert pct_f == 80.0 and "40/50" in lbl_f

    pct_p, lbl_p, _ = q.summary_for("openrouter:google/gemini-3-flash-preview")
    assert abs(pct_p - 99.5) < 0.1 and "$99.50" in lbl_p


def test_openrouter_429_auto_failover(monkeypatch):
    import asyncio
    from alwaysflow.providers.openai_compatible import OpenAICompatibleProvider

    calls = []
    switched = []

    async def fake_super_stream(self, messages, *, images=(), tools=(), max_tokens=800):
        calls.append(self.model)
        if len(calls) == 1:
            raise ProviderError("HTTP 429 from openrouter.ai: Provider returned error (429)", status=429)
        yield 'done "ok"'

    monkeypatch.setattr(OpenAICompatibleProvider, "stream", fake_super_stream)
    p = OpenRouterProvider("google/gemma-4-31b-it:free", "k", "https://openrouter.ai/api/v1")
    p.on_failover = lambda o, n: switched.append((o, n))

    async def collect():
        return [c async for c in p.stream([Message("user", "hi")])]

    out = asyncio.run(collect())
    assert out == ['done "ok"']
    assert len(calls) == 2
    assert switched == [("google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free")]
    assert p.model == "google/gemma-4-26b-a4b-it:free"


def test_openrouter_paid_402_and_free_503_failover(monkeypatch):
    import asyncio
    from alwaysflow.providers.openai_compatible import OpenAICompatibleProvider

    calls = []

    async def fake_super_stream(self, messages, *, images=(), tools=(), max_tokens=800):
        calls.append(self.model)
        if len(calls) == 1:
            raise ProviderError("HTTP 402 from openrouter.ai: Insufficient credits", status=402)
        if len(calls) == 2:
            raise ProviderError("HTTP 503 from openrouter.ai: Overloaded", status=503)
        yield 'done "switched-to-free"'

    monkeypatch.setattr(OpenAICompatibleProvider, "stream", fake_super_stream)
    p = OpenRouterProvider("anthropic/claude-haiku-5.5", "k", "https://openrouter.ai/api/v1")

    async def collect():
        return [c async for c in p.stream([Message("user", "hi")])]

    out = asyncio.run(collect())
    assert out == ['done "switched-to-free"']
    assert calls[0] == "anthropic/claude-haiku-5.5"
    assert calls[1] == "google/gemma-4-31b-it:free"
    assert p.model == "google/gemma-4-26b-a4b-it:free"
