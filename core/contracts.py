"""Plugin contracts and shared data models for Gacha Logic & Depleting-Pool Probability Lab.

Exposes stable interfaces (`BaseDrawModel`, `BaseHypothesisTest`, `PresetRegistry`)
so downstream developers and AI coding agents can add new games, draw archetypes,
and statistical tests without modifying existing engine internals.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence


@dataclass(frozen=True)
class PoolItem:
    """Single reward entry inside a draw pool."""

    name: str
    tier: str
    weight: float
    category: str = "filler"
    token_value: float = 0.0
    personal_value: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "tier": self.tier,
            "weight": self.weight,
            "category": self.category,
            "token_value": self.token_value,
            "personal_value": self.personal_value,
        }


@dataclass(frozen=True)
class DrawPreset:
    """Validated configuration for a draw archetype and its regional cost ladders."""

    key: str
    name: str
    game: str
    mechanic: str  # "depleting_pool" | "faded_wheel" | "pity_armory"
    currency: str
    items: tuple[PoolItem, ...]
    regional_ladders: Dict[str, tuple[int, ...]]
    default_region: str
    pre_spin_removals: int = 0
    hard_pity: Optional[int] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def get_ladder(self, region_tier: Optional[str] = None) -> List[int]:
        region = region_tier or self.default_region
        if region not in self.regional_ladders:
            available = ", ".join(sorted(self.regional_ladders.keys()))
            raise KeyError(
                f"Region '{region}' not found for preset '{self.key}'. Available: {available}"
            )
        return list(self.regional_ladders[region])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "game": self.game,
            "mechanic": self.mechanic,
            "currency": self.currency,
            "default_region": self.default_region,
            "pre_spin_removals": self.pre_spin_removals,
            "hard_pity": self.hard_pity,
            "items": [item.to_dict() for item in self.items],
            "regional_ladders": {
                region: list(ladder) for region, ladder in self.regional_ladders.items()
            },
            "regional_totals": {
                region: sum(ladder) for region, ladder in self.regional_ladders.items()
            },
            "metadata": dict(self.metadata),
        }


@dataclass
class ExactSolveResult:
    """Deterministic output of an exact analytical draw evaluation."""

    preset_key: str
    region_tier: str
    currency: str
    spin_costs: List[float]
    cumulative_costs: List[float]
    item_names: List[str]
    item_tiers: List[str]
    base_weights: List[float]
    spin_probabilities: List[List[float]]  # shape: [num_items][num_spins]
    cumulative_probabilities: List[List[float]]  # shape: [num_items][num_spins]
    expected_spin_per_item: List[float]
    expected_cost_per_item: List[float]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "preset_key": self.preset_key,
            "region_tier": self.region_tier,
            "currency": self.currency,
            "num_spins": len(self.spin_costs),
            "spin_costs": [round(c, 2) for c in self.spin_costs],
            "cumulative_costs": [round(c, 2) for c in self.cumulative_costs],
            "total_cost": round(self.cumulative_costs[-1], 2) if self.cumulative_costs else 0.0,
            "items": [
                {
                    "name": self.item_names[i],
                    "tier": self.item_tiers[i],
                    "base_weight": self.base_weights[i],
                    "spin_probs": [round(p, 8) for p in self.spin_probabilities[i]],
                    "cumulative_probs": [round(p, 8) for p in self.cumulative_probabilities[i]],
                    "expected_spin": round(self.expected_spin_per_item[i], 4),
                    "expected_cost": round(self.expected_cost_per_item[i], 2),
                }
                for i in range(len(self.item_names))
            ],
        }


@dataclass
class HypothesisTestResult:
    """Standardized output for an observational drift or lift test."""

    test_name: str
    segment_key: str
    segment_value: str
    trials: int
    hits: int
    observed_rate: float
    expected_rate: float
    lift_ratio: float
    z_score: float
    p_value: float
    wilson_ci_low: float
    wilson_ci_high: float
    adjusted_p_value: Optional[float] = None
    significant: bool = False
    verdict: str = "insufficient_data"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "test_name": self.test_name,
            "segment_key": self.segment_key,
            "segment_value": self.segment_value,
            "trials": self.trials,
            "hits": self.hits,
            "observed_rate": round(self.observed_rate, 6),
            "expected_rate": round(self.expected_rate, 6),
            "lift_ratio": round(self.lift_ratio, 4),
            "z_score": round(self.z_score, 4),
            "p_value": round(self.p_value, 6),
            "adjusted_p_value": (
                round(self.adjusted_p_value, 6)
                if self.adjusted_p_value is not None
                else None
            ),
            "wilson_ci_95": [round(self.wilson_ci_low, 6), round(self.wilson_ci_high, 6)],
            "significant": self.significant,
            "verdict": self.verdict,
        }


class BaseDrawModel(ABC):
    """Plugin contract for draw simulation & analytical engines."""

    @abstractmethod
    def solve_exact(
        self,
        preset: DrawPreset,
        region_tier: Optional[str] = None,
        discount: str = "none",
    ) -> ExactSolveResult:
        """Compute deterministic spin-by-spin probabilities and cost expectations."""

    @abstractmethod
    def simulate(
        self,
        preset: DrawPreset,
        trials: int = 100_000,
        region_tier: Optional[str] = None,
        discount: str = "none",
        seed: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Run Monte Carlo trials and return empirical summary metrics."""


class BaseHypothesisTest(ABC):
    """Plugin contract for statistical drift & lift tests on observational logs."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable identifier for this hypothesis test."""

    @abstractmethod
    def evaluate(
        self,
        hits: int,
        trials: int,
        expected_rate: float,
        segment_key: str = "overall",
        segment_value: str = "all",
        alpha: float = 0.05,
    ) -> HypothesisTestResult:
        """Compare observed hits/trials against an exact mathematical baseline."""


class PresetRegistry:
    """Central registry for built-in and dynamically ingested draw presets."""

    def __init__(self) -> None:
        self._presets: Dict[str, DrawPreset] = {}

    def register(self, preset: DrawPreset, overwrite: bool = False) -> None:
        if preset.key in self._presets and not overwrite:
            raise ValueError(f"Preset '{preset.key}' is already registered.")
        self._presets[preset.key] = preset

    def get(self, key: str) -> DrawPreset:
        if key not in self._presets:
            available = ", ".join(sorted(self._presets.keys()))
            raise KeyError(f"Unknown preset '{key}'. Available: {available}")
        return self._presets[key]

    def list_keys(self) -> List[str]:
        return list(self._presets.keys())

    def all(self) -> List[DrawPreset]:
        return list(self._presets.values())

    def register_many(self, presets: Iterable[DrawPreset], overwrite: bool = False) -> None:
        for preset in presets:
            self.register(preset, overwrite=overwrite)

    def to_dict(self) -> Dict[str, Dict[str, Any]]:
        return {key: preset.to_dict() for key, preset in self._presets.items()}
