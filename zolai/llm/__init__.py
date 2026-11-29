"""LLM integration layer for Zolai verification and translation.

This package has two layers:

- **Adapter layer** (``adapter.py``): low-level HTTP adapter for OpenAI-wire
  chat completions (brain/openai/openrouter/custom dispatch).
- **Provider layer** (``providers/`` + ``fallback.py``): provider abstractions
  and fallback chain used by higher-level surfaces.
"""

from __future__ import annotations

from .fallback import FallbackChain, get_fallback_chain
from .providers.base import LLMProvider, ProviderInfo, ProviderRegistry, get_provider_registry

__all__ = [
    "FallbackChain",
    "LLMProvider",
    "ProviderInfo",
    "ProviderRegistry",
    "get_fallback_chain",
    "get_provider_registry",
]
