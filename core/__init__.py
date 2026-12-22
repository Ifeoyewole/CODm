"""Core statistical modeling, Monte Carlo simulation, optimization, and drift verification package."""

from core.contracts import (
    BaseDrawModel,
    BaseHypothesisTest,
    DrawPreset,
    ExactSolveResult,
    HypothesisTestResult,
    PoolItem,
    PresetRegistry,
)
from core.presets import DEFAULT_REGISTRY, DISCOUNT_MODIFIERS, TARGET_TIERS

__all__ = [
    "BaseDrawModel",
    "BaseHypothesisTest",
    "DrawPreset",
    "ExactSolveResult",
    "HypothesisTestResult",
    "PoolItem",
    "PresetRegistry",
    "DEFAULT_REGISTRY",
    "DISCOUNT_MODIFIERS",
    "TARGET_TIERS",
]
