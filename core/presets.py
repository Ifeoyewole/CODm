"""Verified draw pools, regional CP/Diamond ladders, and discount modifiers.

Implements all 6 draw archetypes from the technical specification:
1. CODM Standard Legendary (10 / 20 / 30 CP regional tiers)
2. CODM Reactive Legendary (10 / 20 / 30 CP regional tiers)
3. CODM Mythic Weapon Drop (10 / 20 / 30 CP regional tiers + Mythic Upgrade Card table)
4. CODM Mythic Character Drop (10 / 20 / 30 CP regional tiers)
5. CODM Series Armory Pool (pity-capped multi-legendary pool)
6. Free Fire Faded Wheel (10-slot pool with 2 pre-spin filler bans, 8 active tiles)
"""

from __future__ import annotations

from typing import Dict, List, Sequence

from core.contracts import DrawPreset, PoolItem, PresetRegistry

# Section 4.3: Default CODM 10-Item Weight Baseline (sums to exactly 100.00%)
DEFAULT_CODM_10_ITEM_POOL: tuple[PoolItem, ...] = (
    PoolItem("Main Weapon", "main_weapon", 0.08, category="grand_prize", personal_value=4500),
    PoolItem("Operator Skin", "operator", 1.25, category="high_tier", personal_value=1800),
    PoolItem("Secondary Epic Blueprint", "secondary_epic", 4.00, category="mid_tier", personal_value=600),
    PoolItem("Emote / Melee", "emote_melee", 4.67, category="mid_tier", personal_value=350),
    PoolItem("Calling Card", "calling_card", 5.50, category="filler", personal_value=80),
    PoolItem("Avatar / Frame", "avatar_frame", 6.50, category="filler", personal_value=60),
    PoolItem("Tactical / Lethal", "tactical_lethal", 10.00, category="filler", personal_value=100),
    PoolItem("Vehicle / Backpack", "vehicle_backpack", 11.00, category="filler", personal_value=120),
    PoolItem("Wingsuit / Charm", "wingsuit_charm", 28.00, category="filler", personal_value=40),
    PoolItem("Parachute", "parachute", 29.00, category="filler", personal_value=30),
)

# Mythic Character 10-item depleting pool (base odds closely mirror mythic drops)
DEFAULT_MYTHIC_CHARACTER_POOL: tuple[PoolItem, ...] = (
    PoolItem("Mythic Operator", "main_weapon", 0.08, category="grand_prize", personal_value=6500),
    PoolItem("Legendary Secondary / Melee", "operator", 1.25, category="high_tier", personal_value=2000),
    PoolItem("Epic Primary Blueprint", "secondary_epic", 4.00, category="mid_tier", personal_value=650),
    PoolItem("Mythic Emote", "emote_melee", 4.67, category="mid_tier", personal_value=400),
    PoolItem("Calling Card", "calling_card", 5.50, category="filler", personal_value=80),
    PoolItem("Avatar / Frame", "avatar_frame", 6.50, category="filler", personal_value=60),
    PoolItem("Tactical / Lethal", "tactical_lethal", 10.00, category="filler", personal_value=100),
    PoolItem("Vehicle / Jet Pack", "vehicle_backpack", 11.00, category="filler", personal_value=120),
    PoolItem("Wingsuit / Charm", "wingsuit_charm", 28.00, category="filler", personal_value=40),
    PoolItem("Parachute / Spray", "parachute", 29.00, category="filler", personal_value=30),
)

# Section 4.2: Free Fire Faded Wheel (10-slot depleting pool with 2 pre-spin filler bans)
DEFAULT_FREE_FIRE_FADED_WHEEL_POOL: tuple[PoolItem, ...] = (
    PoolItem("Grand Prize Bundle / Evo Gun", "main_weapon", 0.50, category="grand_prize", personal_value=1200),
    PoolItem("Secondary Rare Skin", "operator", 2.00, category="high_tier", personal_value=450),
    PoolItem("Epic Weapon Loot Crate", "secondary_epic", 6.50, category="mid_tier", personal_value=150),
    PoolItem("Backpack / Surfboard", "emote_melee", 8.00, category="mid_tier", personal_value=120),
    PoolItem("Cube Fragment x5", "token_high", 11.00, category="filler", token_value=5.0, personal_value=60),
    PoolItem("Weapon Voucher x2", "voucher", 12.00, category="filler", token_value=4.0, personal_value=50),
    PoolItem("Token Stack x3", "token_mid", 14.00, category="filler", token_value=3.0, personal_value=35),
    PoolItem("Pet Food / Loadout", "loadout", 14.00, category="filler", token_value=2.0, personal_value=25),
    PoolItem("Token Stack x2 (Ban Candidate)", "token_small_2", 15.00, category="filler", token_value=2.0, personal_value=15),
    PoolItem("Token Stack x1 (Ban Candidate)", "token_small_1", 17.00, category="filler", token_value=1.0, personal_value=10),
)

# CODM Series Armory Pool (pity-capped multi-legendary pool, e.g., 75-pull hard pity)
DEFAULT_SERIES_ARMORY_POOL: tuple[PoolItem, ...] = (
    PoolItem("Selected Target Legendary", "main_weapon", 0.50, category="grand_prize", personal_value=4500),
    PoolItem("Off-Banner Series Legendary", "operator", 0.50, category="high_tier", personal_value=2500),
    PoolItem("Series Epic Blueprint", "secondary_epic", 8.00, category="mid_tier", personal_value=450),
    PoolItem("Series Epic Character / Emote", "emote_melee", 11.00, category="mid_tier", personal_value=300),
    PoolItem("Rare Camo / Charm", "tactical_lethal", 35.00, category="filler", token_value=10.0, personal_value=50),
    PoolItem("Uncommon / Duplicate Points", "parachute", 45.00, category="filler", token_value=5.0, personal_value=20),
)

# Mythic Upgrade Card Crate table (10-pull crate EV simulator)
MYTHIC_UPGRADE_CARD_CRATE: Dict[str, object] = {
    "crate_name": "CODM Mythic Upgrade Card Crate",
    "cost_per_10_crates_by_region": {
        "10_cp": 520,
        "20_cp": 920,
        "30_cp": 1440,
    },
    # Standard published card-drop table per single crate
    "card_outcomes": [
        {"cards": 10, "prob": 0.45},
        {"cards": 20, "prob": 0.28},
        {"cards": 30, "prob": 0.14},
        {"cards": 50, "prob": 0.08},
        {"cards": 100, "prob": 0.04},
        {"cards": 200, "prob": 0.01},
    ],
    # Cumulative cards required for Mythic Weapon upgrade levels 1 -> 5
    "level_card_targets": {
        "level_1": 100,
        "level_2": 295,
        "level_3": 685,
        "level_4": 1275,
        "level_5_max": 1975,
    },
    # Milestone bonus cards awarded at cumulative crate-open thresholds
    "milestone_bonuses": {
        10: 50,
        20: 75,
        30: 100,
        50: 150,
        75: 200,
        100: 250,
    },
}

# Supported discount & voucher modifiers (Section 5)
DISCOUNT_MODIFIERS: Dict[str, str] = {
    "none": "None (Standard Ladder)",
    "1cp_spin1": "1 CP Spin-1 Voucher",
    "half_first_3": "50% Off First 3 Spins",
    "rebate_15pct": "+15% CP Rebate (Effective Cost Reduction)",
}

# Target tier groupings for stop-loss & drift analysis
TARGET_TIERS: Dict[str, tuple[str, ...]] = {
    "main_weapon": ("main_weapon",),
    "operator_plus": ("main_weapon", "operator"),
    "epic_plus": ("main_weapon", "operator", "secondary_epic"),
    "mid_tier_plus": ("main_weapon", "operator", "secondary_epic", "emote_melee"),
}


def apply_discount_ladder(costs: Sequence[int | float], discount: str = "none") -> List[float]:
    """Return effective per-spin currency costs after applying a discount modifier."""
    adjusted = [float(c) for c in costs]
    if discount == "none" or not adjusted:
        return adjusted
    if discount == "1cp_spin1":
        adjusted[0] = min(adjusted[0], 1.0)
        return adjusted
    if discount == "half_first_3":
        for idx in range(min(3, len(adjusted))):
            adjusted[idx] = round(adjusted[idx] * 0.5, 2)
        return adjusted
    if discount == "rebate_15pct":
        # +15% bonus CP rebate lowers net out-of-pocket CP cost by factor 1 / 1.15
        factor = 1.0 / 1.15
        return [round(c * factor, 2) for c in adjusted]
    raise ValueError(
        f"Unknown discount modifier '{discount}'. Expected one of: {', '.join(DISCOUNT_MODIFIERS)}"
    )


def build_default_registry() -> PresetRegistry:
    """Construct the default PresetRegistry populated with all 6 verified archetypes."""
    registry = PresetRegistry()
    registry.register_many(
        [
            DrawPreset(
                key="codm_standard_legendary",
                name="CODM Standard Legendary Draw",
                game="CODM",
                mechanic="depleting_pool",
                currency="CP",
                items=DEFAULT_CODM_10_ITEM_POOL,
                regional_ladders={
                    "10_cp": (10, 30, 50, 120, 200, 320, 520, 800, 1100, 1400),
                    "20_cp": (20, 55, 90, 210, 350, 560, 910, 1400, 1920, 2450),
                    "30_cp": (30, 80, 120, 300, 500, 800, 1300, 2000, 2800, 3900),
                },
                default_region="10_cp",
                metadata={"verified_totals": {"10_cp": 4550, "20_cp": 7965, "30_cp": 11830}},
            ),
            DrawPreset(
                key="codm_reactive_legendary",
                name="CODM Reactive Legendary Draw",
                game="CODM",
                mechanic="depleting_pool",
                currency="CP",
                items=DEFAULT_CODM_10_ITEM_POOL,
                regional_ladders={
                    "10_cp": (10, 30, 50, 120, 200, 320, 520, 790, 1110, 1800),
                    "20_cp": (20, 55, 90, 210, 350, 560, 910, 1380, 1940, 3150),
                    "30_cp": (30, 80, 120, 300, 500, 800, 1300, 2000, 2800, 4700),
                },
                default_region="10_cp",
                metadata={"verified_totals": {"10_cp": 4950, "20_cp": 8665, "30_cp": 12630}},
            ),
            DrawPreset(
                key="codm_mythic_weapon",
                name="CODM Mythic Weapon Drop",
                game="CODM",
                mechanic="depleting_pool",
                currency="CP",
                items=DEFAULT_CODM_10_ITEM_POOL,
                regional_ladders={
                    "10_cp": (10, 30, 50, 120, 200, 320, 520, 960, 1300, 2300),
                    "20_cp": (20, 55, 90, 210, 350, 560, 910, 1680, 2280, 4030),
                    "30_cp": (30, 80, 120, 300, 500, 800, 1300, 2400, 3400, 5800),
                },
                default_region="10_cp",
                metadata={
                    "verified_totals": {"10_cp": 5810, "20_cp": 10185, "30_cp": 14730},
                    "has_upgrade_cards": True,
                },
            ),
            DrawPreset(
                key="codm_mythic_character",
                name="CODM Mythic Character Drop",
                game="CODM",
                mechanic="depleting_pool",
                currency="CP",
                items=DEFAULT_MYTHIC_CHARACTER_POOL,
                regional_ladders={
                    "10_cp": (10, 30, 50, 100, 180, 280, 440, 720, 1100, 1750),
                    "20_cp": (20, 50, 90, 160, 280, 440, 680, 1100, 1700, 2700),
                    "30_cp": (30, 80, 140, 250, 440, 700, 1080, 1750, 2700, 4300),
                },
                default_region="20_cp",
                metadata={
                    "note": (
                        "20 CP step ladder (20..2700) sums to 7,220 CP (spec rounds to ~7,200 CP); "
                        "totals are computed dynamically from exact steps."
                    )
                },
            ),
            DrawPreset(
                key="codm_series_armory",
                name="CODM Series Armory Pool",
                game="CODM",
                mechanic="pity_armory",
                currency="CP",
                items=DEFAULT_SERIES_ARMORY_POOL,
                regional_ladders={
                    "10_cp": (40,),
                    "20_cp": (80,),
                    "30_cp": (120,),
                },
                default_region="10_cp",
                hard_pity=75,
                metadata={
                    "single_pull_cost": {"10_cp": 40, "20_cp": 80, "30_cp": 120},
                    "ten_pull_cost": {"10_cp": 400, "20_cp": 800, "30_cp": 1200},
                    "milestone_free_tickets": {10: 1, 25: 2, 50: 3, 75: 5},
                    "duplicate_token_conversion_cp_equiv": 15,
                    "target_rate_up_share": 0.50,
                },
            ),
            DrawPreset(
                key="free_fire_faded_wheel",
                name="Free Fire Faded Wheel",
                game="Free Fire",
                mechanic="faded_wheel",
                currency="Diamonds",
                items=DEFAULT_FREE_FIRE_FADED_WHEEL_POOL,
                regional_ladders={
                    "global_diamonds": (9, 19, 39, 69, 99, 199, 399, 599),
                },
                default_region="global_diamonds",
                pre_spin_removals=2,
                metadata={
                    "default_banned_indices": [8, 9],
                    "verified_totals": {"global_diamonds": 1432},
                },
            ),
        ]
    )
    return registry


DEFAULT_REGISTRY = build_default_registry()
