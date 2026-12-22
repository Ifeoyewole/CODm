"""Offline Metadata & In-Game `?` Odds Table Ingestor.

Parses offline JSON, CSV, or copy-pasted plain-text percentage tables
(e.g., `Main Weapon: 0.08%`) into validated `DrawPreset` configurations
without interacting with live game servers.
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.contracts import DrawPreset, PoolItem
from core.presets import DEFAULT_REGISTRY

_TEXT_LINE_RE = re.compile(
    r"^\s*(?:\d+[\.\)]\s*)?(?P<name>.+?)\s*(?:[:|\-\t]+|\s{2,})\s*(?P<weight>\d+(?:\.\d+)?)\s*%?\s*$"
)


def _infer_tier_and_category(name: str, weight: float, rank_idx: int) -> Tuple[str, str]:
    lower = name.lower()
    if any(k in lower for k in ("mythic", "main weapon", "legendary gun", "grand prize", "evo")):
        return ("main_weapon", "grand_prize")
    if any(k in lower for k in ("operator", "character", "secondary rare", "skin")):
        return ("operator", "high_tier")
    if any(k in lower for k in ("blueprint", "secondary epic", "epic")):
        return ("secondary_epic", "mid_tier")
    if any(k in lower for k in ("emote", "melee", "katana", "karambit", "surfboard")):
        return ("emote_melee", "mid_tier")
    if "calling card" in lower:
        return ("calling_card", "filler")
    if "avatar" in lower or "frame" in lower:
        return ("avatar_frame", "filler")
    if any(k in lower for k in ("tactical", "lethal", "grenade", "smoke", "flash")):
        return ("tactical_lethal", "filler")
    if any(k in lower for k in ("vehicle", "backpack", "bag", "atv", "heli")):
        return ("vehicle_backpack", "filler")
    if any(k in lower for k in ("wingsuit", "charm", "spray", "sticker")):
        return ("wingsuit_charm", "filler")
    if "parachute" in lower:
        return ("parachute", "filler")

    # Weight-based fallback when localized labels do not match English keywords
    if rank_idx == 0 or weight <= 0.5:
        return ("main_weapon", "grand_prize")
    if weight <= 2.0:
        return ("operator", "high_tier")
    if weight <= 5.0:
        return ("secondary_epic", "mid_tier")
    return (f"tier_{rank_idx + 1}", "filler")


def _build_validated_preset(
    raw_items: Sequence[Dict[str, Any]],
    key: str = "custom_ingested_draw",
    name: str = "Custom Ingested Draw",
    game: str = "CODM",
    currency: str = "CP",
    ladder: Optional[Sequence[int]] = None,
    normalize_weights: bool = True,
) -> Dict[str, Any]:
    if not raw_items:
        raise ValueError("No valid reward items found in input.")

    parsed_pairs: List[Tuple[str, float, Optional[str], Optional[str]]] = []
    for entry in raw_items:
        item_name = str(entry.get("name", "")).strip()
        weight_raw = str(entry.get("weight", "")).replace("%", "").strip()
        if not item_name or not weight_raw:
            continue
        weight_val = float(weight_raw)
        if weight_val <= 0:
            raise ValueError(f"Item '{item_name}' must have strictly positive weight (got {weight_val}).")
        parsed_pairs.append(
            (item_name, weight_val, entry.get("tier"), entry.get("category"))
        )

    if not parsed_pairs:
        raise ValueError("Could not parse any positive-weight items.")

    raw_sum = sum(w for _, w, _, _ in parsed_pairs)
    warnings: List[str] = []
    if abs(raw_sum - 100.0) > 0.25:
        warnings.append(
            f"Raw weights sum to {raw_sum:.4f}% (expected ~100.00%). "
            + ("Normalized to 100.00%." if normalize_weights else "Kept raw weights.")
        )

    scale = (100.0 / raw_sum) if (normalize_weights and raw_sum > 0) else 1.0

    # Sort ascending by weight so index 0 is rarest when inferring fallback tiers
    sorted_pairs = sorted(parsed_pairs, key=lambda x: x[1])
    pool_items: List[PoolItem] = []
    for idx, (item_name, w, tier_override, cat_override) in enumerate(sorted_pairs):
        inferred_tier, inferred_cat = _infer_tier_and_category(item_name, w * scale, idx)
        pool_items.append(
            PoolItem(
                name=item_name,
                tier=str(tier_override or inferred_tier),
                weight=round(w * scale, 6),
                category=str(cat_override or inferred_cat),
            )
        )

    if ladder is not None:
        resolved_ladder = tuple(int(c) for c in ladder)
    else:
        default_std = DEFAULT_REGISTRY.get("codm_standard_legendary").get_ladder("10_cp")
        if len(pool_items) <= len(default_std):
            resolved_ladder = tuple(default_std[: len(pool_items)])
        else:
            extra = [default_std[-1]] * (len(pool_items) - len(default_std))
            resolved_ladder = tuple(default_std + extra)

    preset = DrawPreset(
        key=key,
        name=name,
        game=game,
        mechanic="depleting_pool",
        currency=currency,
        items=tuple(pool_items),
        regional_ladders={"custom": resolved_ladder},
        default_region="custom",
        metadata={"raw_weight_sum": round(raw_sum, 4), "ingested": True},
    )

    return {
        "preset": preset,
        "preset_dict": preset.to_dict(),
        "raw_weight_sum": round(raw_sum, 4),
        "normalized_weight_sum": round(sum(i.weight for i in pool_items), 4),
        "warnings": warnings,
    }


def ingest_from_text(
    text: str,
    key: str = "custom_ingested_draw",
    name: str = "Custom Ingested Draw",
    ladder: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Parse plain-text `?` odds lines (e.g. `Main Weapon: 0.08%`) into a validated preset."""
    items: List[Dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _TEXT_LINE_RE.match(stripped)
        if match:
            items.append(
                {"name": match.group("name").strip(), "weight": match.group("weight")}
            )
    return _build_validated_preset(items, key=key, name=name, ladder=ladder)


def ingest_from_csv_text(
    csv_text: str,
    key: str = "custom_ingested_draw",
    name: str = "Custom Ingested Draw",
    ladder: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Parse CSV text with `name,weight` (and optional `tier,category`) columns."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    items: List[Dict[str, Any]] = []
    for row in reader:
        norm = {k.strip().lower(): (v.strip() if v else "") for k, v in row.items() if k}
        item_name = norm.get("name") or norm.get("item") or norm.get("reward")
        weight = norm.get("weight") or norm.get("odds") or norm.get("probability") or norm.get("percent")
        if item_name and weight:
            items.append(
                {
                    "name": item_name,
                    "weight": weight,
                    "tier": norm.get("tier") or None,
                    "category": norm.get("category") or None,
                }
            )
    return _build_validated_preset(items, key=key, name=name, ladder=ladder)


def ingest_from_json_text(
    json_text: str,
    key: Optional[str] = None,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse JSON array of items or preset object into a validated preset."""
    payload = json.loads(json_text)
    if isinstance(payload, list):
        return _build_validated_preset(
            payload,
            key=key or "custom_ingested_draw",
            name=name or "Custom Ingested Draw",
        )
    if isinstance(payload, dict):
        items = payload.get("items") or payload.get("pool") or []
        ladder = payload.get("ladder") or payload.get("spin_costs")
        return _build_validated_preset(
            items,
            key=key or str(payload.get("key", "custom_ingested_draw")),
            name=name or str(payload.get("name", "Custom Ingested Draw")),
            game=str(payload.get("game", "CODM")),
            currency=str(payload.get("currency", "CP")),
            ladder=ladder,
        )
    raise ValueError("Unsupported JSON payload structure for schema ingestion.")


def ingest_file(path: Path | str, key: Optional[str] = None, name: Optional[str] = None) -> Dict[str, Any]:
    """Auto-detect JSON, CSV, or plain-text `?` table file and parse into a DrawPreset."""
    file_path = Path(path)
    raw = file_path.read_text(encoding="utf-8")
    suffix = file_path.suffix.lower()
    inferred_key = key or re.sub(r"[^a-z0-9_]+", "_", file_path.stem.lower()).strip("_") or "custom_draw"
    inferred_name = name or file_path.stem.replace("_", " ").replace("-", " ").title()

    if suffix == ".json":
        return ingest_from_json_text(raw, key=inferred_key, name=inferred_name)
    if suffix == ".csv":
        return ingest_from_csv_text(raw, key=inferred_key, name=inferred_name)
    return ingest_from_text(raw, key=inferred_key, name=inferred_name)
