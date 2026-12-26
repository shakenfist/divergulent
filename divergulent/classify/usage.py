"""The token-usage record a model call reports.

A leaf: it imports nothing of divergulent's, which is the point. ``triage.py``
states that no client command imports it -- it reaches a subprocess backend and
an LLM -- but ``risk.py`` needed ``Usage`` as a dataclass field default, a
module-level need that no lazy import can satisfy, and ``risk.py`` is reached
from the client through ``classification_bundle``. So the type lives here and
both import it; ``triage`` re-exports it, since ``triage.Usage`` is how the
curation code and its tests name it.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Usage:
    """Normalised per-call token usage (and cost when a backend reports it).

    Mirrors the Anthropic usage block so cache behaviour is visible: the
    ``cache_read_tokens`` (billed at ~0.1x) versus ``cache_creation_tokens`` split
    is the signal that the cached rubric prefix is landing.  A backend fills what
    it can; a fake or a text-only backend reports zeros.  ``cost_usd`` is the
    backend's own figure (``claude -p`` reports one) or ``None`` when unknown --
    the run report derives an at-rates estimate when it is ``None``.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float | None = None

    def __add__(self, other: 'Usage') -> 'Usage':
        cost = None if self.cost_usd is None and other.cost_usd is None else \
            (self.cost_usd or 0.0) + (other.cost_usd or 0.0)
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_creation_tokens=self.cache_creation_tokens + other.cache_creation_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cost_usd=cost)
