"""AlwaysFlow Token Optimizer, API/Pricing Inspector, and Telemetry Summary."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .config import Config, split_spec
from .telemetry import iter_run


@dataclass
class QuotaStatus:
    """Live OpenRouter key credit & free daily request quota."""

    free_used: int = 0
    free_limit: int = 0
    free_remaining: int = 0
    limit_usd: float | None = None
    limit_remaining_usd: float | None = None
    usage_usd: float = 0.0
    usage_daily_usd: float = 0.0
    is_free_tier: bool = False

    def summary_for(self, spec: str) -> tuple[float, str, str]:
        """Return `(percent_remaining, short_label, detail_label)` for UI bars."""
        v, m = split_spec(spec or "")
        is_free = m.lower().endswith(":free") or m.lower() == "openrouter/free"
        if v.lower() in {"ollama", "local", "heuristic", "fake"}:
            return 100.0, "Offline / Local (Unlimited)", "Zero API limits"
        if v.lower() != "openrouter":
            return 100.0, f"{v.title()} API (No quota telemetry)", "Live quota shown for OpenRouter keys"
        if is_free and self.free_limit > 0:
            pct = max(0.0, min(100.0, 100.0 * self.free_remaining / self.free_limit))
            short = f"Free rate: {self.free_remaining}/{self.free_limit} left ({pct:.0f}%)"
            cred = f"${self.limit_remaining_usd:.2f}" if self.limit_remaining_usd is not None else "n/a"
            detail = f"Used today: {self.free_used}/{self.free_limit} free reqs · Key credit: {cred}"
            return pct, short, detail
        if self.limit_usd is not None and self.limit_usd > 0 and self.limit_remaining_usd is not None:
            pct = max(0.0, min(100.0, 100.0 * self.limit_remaining_usd / self.limit_usd))
            short = f"Credit: ${self.limit_remaining_usd:.2f}/${self.limit_usd:.0f} ({pct:.1f}%) · Today ${self.usage_daily_usd:.3f}"
            detail = f"Free daily pool: {self.free_remaining}/{self.free_limit} left"
            return pct, short, detail
        return 100.0, f"Today: ${self.usage_daily_usd:.4f} · Free {self.free_remaining}/{self.free_limit}", "OpenRouter Key Active"


def fetch_openrouter_quota(api_key: str | None, base_url: str = "https://openrouter.ai/api/v1") -> QuotaStatus | None:
    """Query OpenRouter `/key` endpoint for exact remaining free requests and USD limit."""
    if not api_key:
        return None
    url = f"{base_url.rstrip('/')}/key"
    try:
        resp = httpx.get(url, headers={"Authorization": f"Bearer {api_key}"}, timeout=5.0)
        if resp.status_code != 200:
            return None
        data = (resp.json() or {}).get("data") or {}
        free = data.get("free_model_daily_requests") or {}
        return QuotaStatus(
            free_used=int(free.get("used") or 0),
            free_limit=int(free.get("limit") or 0),
            free_remaining=int(free.get("remaining") or 0),
            limit_usd=float(data["limit"]) if data.get("limit") is not None else None,
            limit_remaining_usd=float(data["limit_remaining"]) if data.get("limit_remaining") is not None else None,
            usage_usd=float(data.get("usage") or 0.0),
            usage_daily_usd=float(data.get("usage_daily") or 0.0),
            is_free_tier=bool(data.get("is_free_tier")),
        )
    except Exception:
        return None

PREFS_FILENAME = "alwaysflow_prefs.json"

# Baseline unoptimized per-turn input tokens (1280x720 PNG/JPEG + 150 verbose UIA + full prompt)
BASELINE_INPUT_TOKENS_PER_TURN = 3400

# Pricing in USD per 1M tokens (prompt, completion, cache_read) from public OpenRouter/vendor rates.
# Free / local models are explicitly priced at (0.0, 0.0, 0.0).
KNOWN_PRICING_PER_M: dict[str, tuple[float, float, float]] = {
    "openrouter:google/gemma-4-31b-it:free": (0.0, 0.0, 0.0),
    "openrouter:google/gemma-4-26b-a4b-it:free": (0.0, 0.0, 0.0),
    "openrouter:nvidia/nemotron-3.5-super-vl:free": (0.0, 0.0, 0.0),
    "openrouter:nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free": (0.0, 0.0, 0.0),
    "openrouter:openrouter/free": (0.0, 0.0, 0.0),
    "openrouter:google/gemini-3-flash-preview": (0.50, 3.00, 0.05),
    "openrouter:anthropic/claude-haiku-5.5": (0.10, 0.50, 0.01),
    "openrouter:anthropic/claude-sonnet-4.6": (3.00, 15.00, 0.30),
    "openrouter:google/gemini-3.1-flash-lite": (0.25, 1.50, 0.025),
    "openai:gpt-6-luna": (0.40, 1.60, 0.10),
    "openai:gpt-4o-mini": (0.15, 0.60, 0.075),
    "anthropic:claude-haiku-5.5": (0.10, 0.50, 0.01),
    "anthropic:claude-sonnet-4.6": (3.00, 15.00, 0.30),
    "gemini:gemini-3-flash-preview": (0.50, 3.00, 0.05),
    "fake:demo": (0.0, 0.0, 0.0),
    "local": (0.0, 0.0, 0.0),
}

VENDOR_LABELS: dict[str, str] = {
    "openrouter": "OpenRouter API",
    "openai": "OpenAI API",
    "anthropic": "Anthropic API",
    "gemini": "Google Gemini API",
    "ollama": "Ollama (Local)",
    "chatgpt": "ChatGPT Sign-In",
    "deepseek": "DeepSeek API",
    "vercel": "Vercel AI Gateway",
    "openai-compatible": "OpenAI-Compatible",
    "local": "Local Offline",
    "heuristic": "Local Offline",
    "fake": "Offline Demo",
}

CURATED_MODELS: list[tuple[str, str, str]] = [
    ("Gemma 4 31B (Free)", "openrouter:google/gemma-4-31b-it:free", "FREE ($0)"),
    ("Gemini 3 Flash", "openrouter:google/gemini-3-flash-preview", "Fast / Vision"),
    ("Haiku 5.5", "openrouter:anthropic/claude-haiku-5.5", "Low Cost"),
    ("Sonnet 4.6", "openrouter:anthropic/claude-sonnet-4.6", "High Accuracy"),
    ("Nemotron 3.5 VL (Free)", "openrouter:nvidia/nemotron-3.5-super-vl:free", "FREE ($0)"),
    ("OpenRouter Auto (Free)", "openrouter:openrouter/free", "FREE ($0)"),
    ("Ollama Qwen2.5-VL (Local)", "ollama:qwen2.5vl:7b", "LOCAL FREE"),
    ("Google Gemini Direct", "gemini:gemini-3-flash-preview", "Google Key"),
    ("Anthropic Direct", "anthropic:claude-sonnet-4.6", "Anthropic Key"),
    ("OpenAI Direct", "openai:gpt-4o-mini", "OpenAI Key"),
]


@dataclass
class TokenBudget:
    """Capture & prompt budget for AlwaysFlow Token Optimizer."""

    enabled: bool = True
    max_edge: int = 1024
    jpeg_quality: int = 62
    element_limit: int = 75
    max_tokens: int = 450
    compact_prompt: bool = True
    confirmed_window: int = 5


def get_token_budget(enabled: bool, cfg: Config | None = None) -> TokenBudget:
    if enabled:
        return TokenBudget(
            enabled=True,
            max_edge=1024,
            jpeg_quality=62,
            element_limit=75,
            max_tokens=450,
            compact_prompt=True,
            confirmed_window=5,
        )
    return TokenBudget(
        enabled=False,
        max_edge=max(int(cfg.max_edge), 1280) if cfg else 1280,
        jpeg_quality=max(int(cfg.jpeg_quality), 75) if cfg else 75,
        element_limit=150,
        max_tokens=max(int(cfg.max_tokens), 800) if cfg else 800,
        compact_prompt=False,
        confirmed_window=12,
    )


def prefs_path() -> Path:
    return Path.home() / ".alwaysflow" / PREFS_FILENAME


def load_alwaysflow_prefs() -> dict[str, Any]:
    p = prefs_path()
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_alwaysflow_prefs(updates: dict[str, Any]) -> None:
    p = prefs_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        cur = load_alwaysflow_prefs()
        cur.update(updates)
        p.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    except Exception:
        pass


@dataclass
class ModelAPIInfo:
    spec: str
    vendor: str
    vendor_name: str
    model_id: str
    base_url: str
    tier: str  # "FREE" | "LOCAL FREE" | "PAID" | "PLAN" | "UNKNOWN"
    is_free: bool | None
    prompt_per_m: float | None
    completion_per_m: float | None
    cache_read_per_m: float | None
    key_env: str
    key_ready: bool
    supports_cache: bool


def describe_model_api(
    spec: str,
    cfg: Config,
    live_pricing: dict[str, tuple[float, float, float]] | None = None,
) -> ModelAPIInfo:
    """Inspect any `vendor:model` string for API endpoint, key readiness, and Free/Paid tier."""
    vendor, model_id = split_spec(spec or "openrouter:google/gemini-3-flash-preview")
    v_low = vendor.lower()
    m_low = model_id.lower()
    vendor_name = VENDOR_LABELS.get(v_low, vendor)
    base_url = ""
    try:
        base_url = cfg.base_url(v_low) or ""
    except Exception:
        base_url = ""
    if not base_url and v_low == "ollama":
        base_url = "http://127.0.0.1:11434/v1"

    key_env = cfg.key_envs.get(v_low, "") if hasattr(cfg, "key_envs") else ""
    if v_low in {"local", "heuristic", "fake", "ollama"}:
        key_ready = True
        key_env = "None needed"
    elif v_low == "chatgpt":
        key_ready = True
        key_env = "Codex OAuth"
    else:
        try:
            key_ready = cfg.api_key(v_low) is not None
        except Exception:
            key_ready = False

    # Look up live pricing first, then known table, then heuristics (:free suffix / local)
    prices = None
    norm_spec = f"{v_low}:{model_id}"
    if live_pricing:
        prices = live_pricing.get(norm_spec) or live_pricing.get(model_id)
    if prices is None:
        prices = KNOWN_PRICING_PER_M.get(norm_spec)

    if v_low in {"local", "heuristic", "fake"}:
        tier, is_free = "LOCAL FREE", True
        prices = (0.0, 0.0, 0.0)
    elif v_low == "ollama" or "127.0.0.1" in base_url or "localhost" in base_url:
        tier, is_free = "LOCAL FREE", True
        prices = (0.0, 0.0, 0.0)
    elif v_low == "chatgpt":
        tier, is_free = "PLAN", False
    elif m_low.endswith(":free") or m_low == "openrouter/free":
        tier, is_free = "FREE", True
        prices = (0.0, 0.0, 0.0)
    elif prices is not None:
        if prices[0] == 0.0 and prices[1] == 0.0:
            tier, is_free = "FREE", True
        else:
            tier, is_free = "PAID", False
    else:
        tier, is_free = "PAID (Est.)", False

    supports_cache = v_low in {"anthropic", "gemini"} or (
        v_low == "openrouter" and ("anthropic/" in m_low or "google/gemini" in m_low)
    )
    return ModelAPIInfo(
        spec=spec,
        vendor=v_low,
        vendor_name=vendor_name,
        model_id=model_id,
        base_url=base_url or "default",
        tier=tier,
        is_free=is_free,
        prompt_per_m=prices[0] if prices else None,
        completion_per_m=prices[1] if prices else None,
        cache_read_per_m=prices[2] if prices else None,
        key_env=key_env or "N/A",
        key_ready=key_ready,
        supports_cache=supports_cache,
    )


def estimate_cost_usd(
    spec: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    live_pricing: dict[str, tuple[float, float, float]] | None = None,
) -> float | None:
    if not spec:
        return None
    vendor, model_id = split_spec(spec)
    v_low = vendor.lower()
    m_low = model_id.lower()
    if v_low in {"local", "heuristic", "fake", "ollama"} or m_low.endswith(":free") or m_low == "openrouter/free":
        return 0.0
    norm_spec = f"{v_low}:{model_id}"
    prices = (live_pricing or {}).get(norm_spec) or (live_pricing or {}).get(model_id) or KNOWN_PRICING_PER_M.get(norm_spec)
    if prices is None:
        return None
    in_p, out_p, cache_p = prices
    uncached = max(0, input_tokens - cached_tokens)
    return (uncached * in_p + cached_tokens * cache_p + output_tokens * out_p) / 1_000_000.0


@dataclass
class RunStat:
    session_id: str
    task: str
    provider: str
    tier: str
    turns: int
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    saved_tokens: int
    cost_usd: float | None
    status: str
    mtime: float


def summarize_runs(
    runs_dir: str | Path,
    cfg: Config,
    *,
    limit: int = 50,
    live_pricing: dict[str, tuple[float, float, float]] | None = None,
) -> dict[str, Any]:
    """Read local `runs/*.jsonl` files and aggregate token, cost, and savings stats."""
    rdir = Path(runs_dir)
    if not rdir.exists():
        return {
            "total_runs": 0,
            "total_turns": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "saved_tokens": 0,
            "total_cost_usd": 0.0,
            "runs": [],
        }

    files = sorted(rdir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    run_rows: list[RunStat] = []
    tot_turns = tot_in = tot_out = tot_cached = tot_saved = 0
    tot_cost = 0.0
    task_re = re.compile(r"^Task:\s*(.+?)(?:\n|$)")

    for p in files:
        task_name = ""
        provider_spec = ""
        turns = in_tok = out_tok = cache_tok = 0
        recorded_cost = 0.0
        has_recorded_cost = False
        status = "unknown"
        try:
            for ev in iter_run(p):
                et = ev.get("type")
                if et == "turn":
                    if not task_name:
                        ctx = ev.get("context") or ""
                        m = task_re.match(ctx)
                        if m:
                            task_name = m.group(1).strip()[:80]
                    if not provider_spec and ev.get("provider"):
                        provider_spec = str(ev["provider"])
                elif et == "turn_done":
                    turns += 1
                    it = ev.get("input_tokens")
                    ot = ev.get("output_tokens")
                    ct = ev.get("cached_tokens")
                    c_usd = ev.get("cost_usd")
                    if not provider_spec and ev.get("provider"):
                        provider_spec = str(ev["provider"])
                    if isinstance(it, int):
                        in_tok += it
                    if isinstance(ot, int):
                        out_tok += ot
                    if isinstance(ct, int):
                        cache_tok += ct
                    if isinstance(c_usd, (int, float)):
                        recorded_cost += float(c_usd)
                        has_recorded_cost = True
                elif et == "run_done":
                    status = str(ev.get("status") or "done")
                    if not provider_spec and ev.get("provider"):
                        provider_spec = str(ev["provider"])
        except Exception:
            continue

        if turns == 0 and not task_name:
            continue

        spec = provider_spec or cfg.provider
        info = describe_model_api(spec, cfg, live_pricing=live_pricing)
        cost = recorded_cost if has_recorded_cost else estimate_cost_usd(spec, in_tok, out_tok, cache_tok, live_pricing)
        # Saved tokens = prompt cache hits + frame/prompt reduction below unoptimized 3,400/turn baseline + local decider (~1200/turn saved)
        baseline = turns * BASELINE_INPUT_TOKENS_PER_TURN
        prompt_saved = max(0, baseline - in_tok) if in_tok > 0 else 0
        saved = cache_tok + prompt_saved + turns * 600

        tot_turns += turns
        tot_in += in_tok
        tot_out += out_tok
        tot_cached += cache_tok
        tot_saved += saved
        if cost is not None:
            tot_cost += cost

        run_rows.append(
            RunStat(
                session_id=p.stem,
                task=task_name or "(untitled)",
                provider=spec,
                tier=info.tier,
                turns=turns,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cache_tok,
                saved_tokens=saved,
                cost_usd=cost,
                status=status,
                mtime=p.stat().st_mtime,
            )
        )

    return {
        "total_runs": len(run_rows),
        "total_turns": tot_turns,
        "input_tokens": tot_in,
        "output_tokens": tot_out,
        "cached_tokens": tot_cached,
        "saved_tokens": tot_saved,
        "total_cost_usd": tot_cost,
        "runs": run_rows,
    }
