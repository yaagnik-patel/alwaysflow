"""OpenRouter: one key, most models. Any model id OpenRouter lists works,
e.g. openrouter:google/gemini-3.1-flash-lite or openrouter:qwen/qwen2.5-vl-72b-instruct.

Reasoning is off by default for latency. Some models cannot turn it off
(OpenRouter lists them with `reasoning.mandatory`: gemini-3.5-flash-lite,
gemini-3.8-flash and the Gemini 4 models, among others) and answer HTTP 400
"Reasoning is mandatory". Then the request is sent once more with the lowest
effort they all accept (`low`), its text excluded, and `max_tokens` raised by
REASONING_HEADROOM: reasoning tokens count against `max_tokens`, so without it
a 600-token turn can spend everything thinking and return no command. The
provider remembers it for later turns.
"""

from __future__ import annotations

from typing import AsyncIterator, Callable, Sequence

from ..commands import model_space
from .base import Frame, Message, ProviderError, ToolSpec
from .openai_compatible import OpenAICompatibleProvider

# Curated OpenRouter :free vision models in fallback order when a free endpoint returns HTTP 429.
FREE_VISION_FALLBACKS: tuple[str, ...] = (
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "openrouter/free",
)


def is_free_model(model: str) -> bool:
    m = (model or "").strip().lower()
    return m.endswith(":free") or m == "openrouter/free"


def is_rate_limited(exc: ProviderError) -> bool:
    return getattr(exc, "status", None) == 429 or "http 429" in str(exc).lower() or "(429)" in str(exc).lower()


def is_credit_or_quota_error(exc: ProviderError) -> bool:
    st = getattr(exc, "status", None)
    msg = str(exc).lower()
    return st in (402, 429) or "http 402" in msg or "insufficient credits" in msg or is_rate_limited(exc)


def is_transient_unavailable(exc: ProviderError) -> bool:
    st = getattr(exc, "status", None)
    msg = str(exc).lower()
    return st in (404, 502, 503, 504) or any(
        s in msg for s in ("http 404", "http 502", "http 503", "http 504", "no endpoints found", "overloaded")
    )

# Reasoning tokens a mandatory-reasoning model may spend at effort "low" on
# top of the turn's own max_tokens. Billed only when used.
REASONING_HEADROOM = 2048
MANDATORY_REASONING = {"effort": "low", "exclude": True}


def reasoning_mandatory(exc: ProviderError) -> bool:
    """OpenRouter refused `reasoning: {enabled: false}` for this model."""
    text = str(exc)
    return text.startswith("HTTP 400 from ") and "reasoning is mandatory" in text.lower()


class OpenRouterProvider(OpenAICompatibleProvider):
    vendor = "openrouter"
    # Set after OpenRouter said reasoning cannot be disabled for this model.
    reasoning_required = False
    auto_fallback: bool = True
    fallback_paid_to_free: bool = True
    extra_free_fallbacks: tuple[str, ...] = ()
    on_failover: Callable[[str, str], None] | None = None

    def _switch_model(self, new_model: str) -> str:
        old = self.model
        self.model = new_model
        self.name = f"{self.vendor}:{new_model}"
        self.coordinate_space = model_space(new_model)
        self.reasoning_required = False
        if self.on_failover is not None:
            try:
                self.on_failover(old, new_model)
            except Exception:
                pass
        return new_model

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no OpenRouter API key (set OPENROUTER_API_KEY)")
        h = super().headers()
        h["x-title"] = "AlwaysFlow"
        return h

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        if self.reasoning_required:
            p = super().payload(messages, images, max_tokens + REASONING_HEADROOM)
            p["reasoning"] = dict(MANDATORY_REASONING)
        else:
            p = super().payload(messages, images, max_tokens)
            # Keep latency low: no reasoning tokens unless the model requires them.
            p["reasoning"] = {"enabled": False}
        # Enable OpenRouter/Anthropic/Gemini prompt caching on static system prompt (~90% read discount)
        m_low = self.model.lower()
        if ("anthropic/" in m_low or "google/gemini" in m_low or m_low.startswith("anthropic:") or m_low.startswith("gemini:")):
            msgs = p.get("messages")
            if isinstance(msgs, list) and msgs and msgs[0].get("role") == "system" and isinstance(msgs[0].get("content"), str):
                msgs[0]["content"] = [
                    {"type": "text", "text": msgs[0]["content"], "cache_control": {"type": "ephemeral"}}
                ]
        p["usage"] = {"include": True}
        return p

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        tried: set[str] = set()
        while True:
            yielded = False
            try:
                async for text in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                    yielded = True
                    yield text
                return
            except ProviderError as exc:
                if yielded:
                    raise
                if not self.reasoning_required and reasoning_mandatory(exc):
                    self.reasoning_required = True
                    continue
                if self.auto_fallback:
                    free_now = is_free_model(self.model)
                    should_switch = (
                        (free_now and (is_credit_or_quota_error(exc) or is_transient_unavailable(exc)))
                        or (not free_now and self.fallback_paid_to_free and is_credit_or_quota_error(exc))
                    )
                    if should_switch:
                        tried.add(self.model)
                        candidates = [m for m in FREE_VISION_FALLBACKS if m != "openrouter/free"]
                        for m in self.extra_free_fallbacks:
                            if m not in candidates and m != "openrouter/free":
                                candidates.append(m)
                        candidates.append("openrouter/free")
                        nxt = next((m for m in candidates if m not in tried), None)
                        if nxt is not None:
                            self._switch_model(nxt)
                            continue
                raise


async def list_models(base_url: str = "https://openrouter.ai/api/v1") -> list[dict]:
    """Public model list (no key needed)."""
    from ._http import client

    resp = await client(base_url).get(f"{base_url}/models")
    resp.raise_for_status()
    return resp.json().get("data", [])


def create(model: str, config) -> OpenRouterProvider:
    return OpenRouterProvider(model, config.api_key("openrouter"), config.base_url("openrouter"))
