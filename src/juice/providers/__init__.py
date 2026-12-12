"""Model providers. `make_provider` turns a model string into a provider.

Model strings:
  claude                -> Claude, default model
  claude:sonnet         -> Claude Sonnet (aliases: opus, sonnet, haiku, fable, or a full id)
  local:qwen3:32b       -> a local model served by Ollama / LM Studio
"""

from __future__ import annotations

from juice.providers.base import Provider


def make_provider(spec: str, effort: str = "high") -> Provider:
    kind, _, model = spec.partition(":")
    if kind == "claude":
        from juice.providers.anthropic_provider import AnthropicProvider

        return AnthropicProvider(model or None, effort=effort)
    if kind == "local":
        if not model:
            raise ValueError("Give a local model name, for example local:qwen3:32b")
        from juice.providers.openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(model)
    raise ValueError(f"Unknown provider '{kind}'. Use claude[:model] or local:<model>.")
