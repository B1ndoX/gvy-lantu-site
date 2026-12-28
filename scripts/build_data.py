#!/usr/bin/env python3
"""Build the public blueprint search index from SCMDB data files."""

from __future__ import annotations

import argparse
import copy
import gzip
import hashlib
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from scmdb_versions import is_live_version, select_latest_live_version
from scmdb_item_stats import attach_item_stats
from mission_requirements import build_requirements, validate_requirements


BASE_URL = "https://scmdb.net/data"
ACQUISITION_SCHEMA = 3
MISSION_REWARDS_SCHEMA = 3


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def fetch_json(url: str, attempts: int = 3) -> Any:
    # The same LIVE URL can change without its cache validator changing.
    headers = {"User-Agent": "GVY Lantu Site/1.0", "Cache-Control": "no-cache", "Accept-Encoding": "gzip"}
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                body = response.read()
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    body = gzip.decompress(body)
                if body.lstrip().startswith(b"<"):
                    raise RuntimeError(f"SCMDB returned HTML instead of JSON: {url}")
                return json.loads(body)
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            if attempt == attempts:
                raise
            wait_seconds = attempt * 2
            print(f"SCMDB request failed; retrying in {wait_seconds}s ({attempt}/{attempts})", file=sys.stderr)
            time.sleep(wait_seconds)
    raise RuntimeError("SCMDB request retries were exhausted")


def clean(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text and text.lower() != "none" else fallback


def compact_id(value: str | None) -> str:
    return clean(value, "unknown").replace(" ", "-").replace("_", "-").lower()


def category_for(blueprint: dict[str, Any], item: dict[str, Any] | None) -> dict[str, str]:
    gear = clean(blueprint.get("gear")).lower()
    bp_type = clean(blueprint.get("type")).lower()
    subtype = clean(blueprint.get("subtype")).lower()
    attach_type = clean((item or {}).get("attachType"))
    item_type = clean((item or {}).get("itemType")).lower()

    if attach_type == "WeaponPersonal" or (gear == "fpsgear" and bp_type == "weapons"):
        return {"id": "personal_weapon", "label": "单兵武器"}
    if attach_type == "WeaponGun" or bp_type == "weapons":
        return {"id": "ship_weapon", "label": "舰船武器"}
    if attach_type == "WeaponAttachment" or bp_type == "ammo":
        return {"id": "weapon_attachment", "label": "武器配件"}
    if item_type == "shipcomponent" or gear == "vehiclegear":
        return {"id": "ship_component", "label": "舰船组件"}
    if item_type == "armor" or bp_type == "armour":
        return {"id": "armor", "label": "护甲装备"}
    if attach_type in {"WeaponMining", "TractorBeam", "SalvageHead", "SalvageModifier"}:
        return {"id": "tool_module", "label": "工具模块"}
    return {"id": "other", "label": "其他蓝图"}


def finite(value: Any) -> bool:
    return type(value) in (float, int) and math.isfinite(value)


def validate_modifier(modifier: dict[str, Any]) -> None:
    if (not all(isinstance(modifier.get(k), str) and modifier[k].strip() for k in ("propertyKey", "propertyName"))
            or not all(finite(modifier.get(k)) for k in ("startQuality", "endQuality", "modifierAtStart", "modifierAtEnd"))
            or not 0 <= modifier["startQuality"] <= modifier["endQuality"] <= 1000
            or not isinstance(modifier.get("additive", False), bool)):
        raise RuntimeError("missing or invalid quality modifier")


def normalize_modifier(modifier: dict[str, Any]) -> dict[str, Any]:
    validate_modifier(modifier)
    return {
        "propertyKey": clean(modifier.get("propertyKey")),
        "propertyName": clean(modifier.get("propertyName"), "Unknown property"),
        "startQuality": modifier["startQuality"],
        "endQuality": modifier["endQuality"],
        "modifierAtStart": modifier["modifierAtStart"],
        "modifierAtEnd": modifier["modifierAtEnd"],
        "additive": bool(modifier.get("additive")),
    }


def normalize_slot(slot: dict[str, Any]) -> dict[str, Any]:
    options = []
    for option in slot.get("options") or []:
        label = clean(option.get("resourceName")) or clean(option.get("itemName")) or clean(option.get("name"), "Unknown material")
        options.append(
            {
                "kind": clean(option.get("type"), "material"),
                "name": label,
                "quantity": option.get("quantity"),
                "minQuality": option.get("minQuality"),
            }
        )
    return {
        "name": clean(slot.get("name"), "Material slot"),
        "options": options,
        "modifiers": [normalize_modifier(modifier) for modifier in slot.get("modifiers") or []],
    }


def normalize_tiers(blueprint: dict[str, Any]) -> list[dict[str, Any]]:
    tiers = []
    for index, tier in enumerate(blueprint.get("tiers") or [], start=1):
        slots = [normalize_slot(slot) for slot in tier.get("slots") or []]
        tiers.append(
            {
                "index": index,
                "craftTimeSeconds": tier.get("craftTimeSeconds"),
                "slots": slots,
                "slotCount": len(slots),
                "materialCount": sum(len(slot["options"]) for slot in slots),
            }
        )
    return tiers


def validate_dismantle(efficiency, time_seconds) -> None:
    if not finite(efficiency) or not 0 <= efficiency <= 1 or not finite(time_seconds) or time_seconds < 0:
        raise RuntimeError("missing or invalid dismantle efficiency/time")


def normalize_dismantle_config(crafting: dict[str, Any]) -> dict[str, Any]:
    raw = crafting.get("dismantle") or {}
    validate_dismantle(raw.get("efficiency"), raw.get("dismantleTimeSeconds"))
    for field in ("blacklistedResources", "blacklistedEntityClasses"):
        if not isinstance(raw.get(field), list) or any(not isinstance(row, dict) or not clean(row.get("name")) for row in raw[field]):
            raise RuntimeError(f"missing or invalid dismantle {field}")
    return {
        "efficiency": raw["efficiency"],
        "timeSeconds": raw["dismantleTimeSeconds"],
        "blacklistedResources": {
            clean(resource.get("name")) for resource in raw.get("blacklistedResources") or [] if clean(resource.get("name"))
        },
        "blacklistedItems": {
            clean(item.get("name")) for item in raw.get("blacklistedEntityClasses") or [] if clean(item.get("name"))
        },
    }


def build_dismantle_outputs(tiers: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    efficiency = config.get("efficiency") or 0
    outputs: dict[tuple[str, str], dict[str, Any]] = {}
    first_tier = tiers[0] if tiers else {}
    for slot in first_tier.get("slots") or []:
        if len(slot.get("options") or []) > 1:
            continue  # Alternative inputs cannot all be guaranteed returns.
        for option in slot.get("options") or []:
            name = clean(option.get("name"))
            kind = clean(option.get("kind"))
            if not name or kind not in {"resource", "item"}:
                continue
            if kind == "resource" and name in config["blacklistedResources"]:
                continue
            if kind == "item" and name in config["blacklistedItems"]:
                continue
            quantity = (option.get("quantity") or 0) * efficiency
            if quantity <= 0:
                continue
            output = outputs.setdefault((kind, name), {"name": name, "kind": kind, "quantity": 0})
            output["quantity"] += quantity
    return {
        "efficiency": efficiency,
        "timeSeconds": config.get("timeSeconds", 0),
        "outputs": sorted(outputs.values(), key=lambda output: (output["kind"], output["name"].lower())),
    }


def faction_name(factions: dict[str, Any], guid: str | None) -> str:
    if not guid:
        return ""
    faction = factions.get(guid) or {}
    return clean(faction.get("displayName")) or clean(faction.get("name"))


def mission_systems(contract: dict[str, Any]) -> list[str]:
    systems = contract.get("systems") or contract.get("availableSystems") or []
    if not isinstance(systems, list) or any(not isinstance(name, str) or not name.strip() for name in systems):
        raise RuntimeError("invalid mission star system list")
    return systems


def event_rewards(data: dict[str, Any], products: dict[str, str]) -> dict[str, dict[str, Any]]:
    # Verified reward track: RSI Alpha 4.8.3, Return of XenoThreat. SCMDB
    # does not link arbitrary orphan pools to events; never infer one by title.
    scopes = data.get("eventScopes")
    if not isinstance(scopes, dict):
        return {}
    tracks = [(key, scope) for key, scope in scopes.items()
              if isinstance(scope, dict) and scope.get("eventName") == "RoX"]
    if len(tracks) != 1:
        return {}
    scope_id, track = tracks[0]
    tiers = track.get("tiers")
    if not scope_id or not isinstance(tiers, list) or not tiers:
        return {}
    points = [t.get("minPoints") if isinstance(t, dict) else None for t in tiers]
    if any(type(p) is not int or p <= 0 for p in points) or sorted(set(points)) != points:
        return {}
    if not any(isinstance(tag, dict) and tag.get("tag") == scope_id
               and finite(tag.get("count")) and tag["count"] > 0
               for contract in data.get("contracts") or [] if contract.get("id")
               for tag in (contract["completionTags"] if isinstance(contract.get("completionTags"), list) else [])):
        return {}
    result = {}
    for pool_id, pool in (data.get("blueprintPools") or {}).items():
        if pool.get("source") != "xenothreat2rewards":
            continue
        rewards = pool.get("blueprints") or []
        if len(rewards) != 1:
            continue
        reward = rewards[0]
        if (not reward.get("entityClass") or reward["entityClass"] != products.get(reward.get("blueprintRecord"))
                or not finite(reward.get("weight")) or reward["weight"] <= 0):
            continue
        match = re.fullmatch(r"BP_REWARDS_Xenothreat2_(\d{1,3})_\d+", clean(pool.get("name")))
        if match:
            percent = int(match[1])
            for threshold in points:
                if threshold * 100 == points[-1] * percent:
                    result[pool_id] = {"name": "异种威胁回归", "percent": percent, "points": threshold}
    return result


def build_source_maps(mission_data: dict[str, Any], products: dict[str, str] | None = None
                      ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    blueprint_pools = mission_data.get("blueprintPools") or {}
    events = event_rewards(mission_data, products or {})
    factions = mission_data.get("factions") or {}
    pool_to_contracts: dict[str, list[dict[str, Any]]] = {}

    for contract in mission_data.get("contracts") or []:
        for reward in contract.get("blueprintRewards") or []:
            pool_id = reward.get("blueprintPool")
            if not pool_id:
                continue
            pool_to_contracts.setdefault(pool_id, []).append(
                {
                    "id": clean(contract.get("id")),
                    "title": clean(contract.get("title"), clean(contract.get("debugName"), "Unknown mission")),
                    "titleKey": clean(contract.get("titleLocKey")) or clean(contract.get("titleKey")).lstrip("@"),
                    "titleTokens": copy.deepcopy(contract.get("tokenSubstitutions") or {}),
                    "category": clean(contract.get("category"), "mission"),
                    "missionType": clean(contract.get("missionType")),
                    "faction": faction_name(factions, contract.get("factionGuid")),
                    "factionKey": clean((factions.get(contract.get("factionGuid")) or {}).get("nameKey")).lstrip("@")
                    or clean(contract.get("contractorNameKey")).lstrip("@"),
                    "trigger": clean(reward.get("trigger"), "complete"),
                    "chance": reward.get("chance"),
                    "rewardUEC": contract.get("rewardUEC"),
                    "systems": mission_systems(contract),
                    "debugName": clean(contract.get("debugName")),
                }
            )

    by_record: dict[str, list[dict[str, Any]]] = {}
    pool_meta: dict[str, dict[str, Any]] = {}
    for pool_id, pool in blueprint_pools.items():
        pool_name = clean(pool.get("name"), "Blueprint reward pool")
        pool_meta[pool_id] = {"id": pool_id, "name": pool_name, "source": clean(pool.get("source"))}
        missions = pool_to_contracts.get(pool_id, [])
        for reward in pool.get("blueprints") or []:
            record = reward.get("blueprintRecord")
            if not record:
                continue
            entry = {
                "poolId": pool_id,
                "poolName": pool_name,
                "poolSource": clean(pool.get("source")),
                **({"event": events[pool_id]} if pool_id in events else {}),
                "weight": reward.get("weight"),
                "missions": missions,
                "missionCount": len(missions),
            }
            by_record.setdefault(record, []).append(entry)
    return by_record, pool_meta


def reward_items(reward: dict[str, Any]) -> list[dict[str, Any]]:
    if reward.get("type") == "weighted_choice":
        return [item for group in reward.get("groups") or [] for item in group.get("items") or []]
    return [reward] if reward.get("name") else []


def validate_probability(value: Any) -> None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                              or not math.isfinite(value) or not 0 <= value <= 1):
        raise RuntimeError("invalid mission reward probability")


def validate_item_rewards(items: Any) -> None:
    if not isinstance(items, list):
        raise RuntimeError("invalid mission item reward list")
    for reward in items:
        if not isinstance(reward, dict) or reward.get("type") not in (None, "weighted_choice"):
            raise RuntimeError("unsupported mission item reward structure")
        if reward.get("type") == "weighted_choice":
            groups = reward.get("groups")
            if not isinstance(groups, list) or not groups:
                raise RuntimeError("invalid mission reward choice groups")
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("items"), list) or not group["items"]:
                    raise RuntimeError("invalid mission reward choice items")
                validate_probability(group.get("probability"))
        if not reward_items(reward):
            raise RuntimeError("mission item reward has no items")
        for item in reward_items(reward):
            amount = item.get("amount") if isinstance(item, dict) else None
            if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip() or (amount is not None and (
                isinstance(amount, bool) or not isinstance(amount, (int, float))
                or not math.isfinite(amount) or amount < 0
            )):
                raise RuntimeError("invalid mission item reward name/amount")


def guild_hall_guide(data: dict) -> dict | None:
    """RSI describes a hall network, not a contract-specific pickup restriction."""
    version = data.get("version") or ""
    if not is_live_version(version):
        return None
    guides = load_json(Path(__file__).resolve().parents[1] / "data/guild-hall-guides.json")
    series = re.match(r"^(\d+\.\d+)(?:\D|$)", version)
    guide = guides.get(series[1]) if series else None
    if not guide:
        return None
    region = (data.get("regions") or {}).get(guide["system"]) or {}
    matches = [p for p in region.get("locations") or [] if p.get("guid") == guide["guid"]]
    if (region.get("system") != guide["system"] or len(matches) != 1
            or matches[0].get("name") != guide["planet"] or matches[0].get("navIcon") != "Planet"):
        return None
    # A new board network can appear within a LIVE series. Include non-blueprint contracts.
    pools = data.get("boardPools") or {}
    for contract in data.get("contracts") or []:
        board = contract.get("board") or {}
        if (pools.get(board.get("id")) or {}).get("kind") != "career":
            continue
        for field in ("systems", "availableSystems"):
            if any(system != guide["system"] for system in contract.get(field) or []):
                return None
        prerequisites = contract.get("prerequisites") or {}
        if any(area.get("name") != guide["system"] for area in prerequisites.get("locality") or []):
            return None
        for places in (prerequisites.get("location"), prerequisites.get("tagSearchLocations"),
                       (prerequisites.get("locationProperty") or {}).get("resolvedLocations")):
            for place in places or []:
                if (place.get("system") and place["system"] != guide["system"]
                        or place.get("planet") and place["planet"] != guide["planet"]):
                    return None
    return guide


def build_mission_rewards(mission_data: dict[str, Any]) -> dict[str, Any]:
    missions = {}
    systems = set()
    locations = {}
    guide = guild_hall_guide(mission_data)
    for contract in mission_data.get("contracts") or []:
        rewards = contract.get("blueprintRewards") or []
        if not rewards:
            continue
        mission_id = clean(contract.get("id"))
        if not mission_id or mission_id in missions:
            raise RuntimeError("mission rewards require unique contract IDs")
        items = copy.deepcopy(contract.get("itemRewards") or [])
        validate_item_rewards(items)
        for reward in rewards:
            pool = (mission_data.get("blueprintPools") or {}).get(reward.get("blueprintPool"))
            if not pool or not pool.get("blueprints"):
                raise RuntimeError("mission reward references a missing or empty blueprint pool")
        req = build_requirements(contract, mission_data, locations)
        board = req.get("board") or {}
        prerequisites = contract.get("prerequisites") or {}
        if (guide and board.get("kind") == "career" and board.get("name") and not req.get("parentId")
                and not req.get("acceptLocations") and not req.get("additionalRestrictions")
                and not prerequisites.get("locationProperty") and not prerequisites.get("tagSearchLocations")):
            # Keep the guide separate from acceptLocations and the mission's own systems.
            locations.setdefault(guide["guid"], {"name": guide["planet"], "system": guide["system"], "type": "Planet"})
            board["hallGuide"] = guide["guid"]
        missions[mission_id] = {
            "pools": [{"id": reward["blueprintPool"], "chance": reward.get("chance"),
                       "trigger": clean(reward.get("trigger"), "complete")}
                      for reward in rewards if reward.get("blueprintPool")],
            "items": items,
            "requirements": req,
        }
        systems.update(mission_systems(contract))
    return {"schemaVersion": MISSION_REWARDS_SCHEMA, "version": mission_data.get("version"),
            "missions": missions, "locations": locations,
            "systems": [{"name": name} for name in sorted(systems)]}


def validate_mission_rewards(index: dict[str, Any]) -> None:
    rewards = index.get("missionRewards") or {}
    if rewards.get("schemaVersion") != MISSION_REWARDS_SCHEMA or rewards.get("version") != index.get("version"):
        raise RuntimeError("mission rewards schema/version does not match blueprint index")
    missions = rewards.get("missions")
    if not isinstance(missions, dict):
        raise RuntimeError("mission rewards are missing the contract map")
    locations = rewards.get("locations") or {}
    if not isinstance(locations, dict) or any(not isinstance(place, dict) or not isinstance(place.get("name"), str)
                                               for place in locations.values()):
        raise RuntimeError("invalid mission location registry")
    expected = {}
    for mission_id, detail in missions.items():
        if not mission_id or not isinstance(detail, dict) or not isinstance(detail.get("pools"), list) or not detail["pools"]:
            raise RuntimeError("invalid mission reward contract/pools")
        for pool in detail["pools"]:
            if not isinstance(pool, dict) or not pool.get("id"):
                raise RuntimeError("invalid mission reward pool ID")
            validate_probability(pool.get("chance"))
            expected.setdefault(pool["id"], Counter())[(mission_id, pool.get("trigger"), pool.get("chance"))] += 1
        validate_item_rewards(detail.get("items"))
        validate_requirements(detail.get("requirements"), locations)
    observed = set()
    for record in index.get("records") or []:
        if any(type(record.get(key, False)) is not bool for key in ("isDefault", "recipeIssue")):
            raise RuntimeError("invalid blueprint acquisition flags")
        for source in record.get("sources") or []:
            if source.get("weight") is not None and (not finite(source["weight"]) or source["weight"] < 0):
                raise RuntimeError("invalid blueprint pool weight")
            if "unreleased" in source and (source["unreleased"] is not True or source.get("missions") or source.get("event")):
                raise RuntimeError("conflicting blueprint source evidence")
            if "event" in source:
                event = source["event"]
                if (not isinstance(event, dict) or not isinstance(event.get("name"), str) or not event["name"].strip()
                        or type(event.get("percent")) is not int or not 0 < event["percent"] <= 100
                        or type(event.get("points")) is not int or event["points"] <= 0):
                    raise RuntimeError("invalid blueprint event reward")
            members = Counter()
            for mission in source.get("missions") or []:
                mission_systems(mission)
                if (not isinstance(mission.get("titleKey"), str) or not isinstance(mission.get("titleTokens"), dict)
                        or any(not isinstance(key, str) or not isinstance(value, str) for key, value in mission["titleTokens"].items())):
                    raise RuntimeError("mission title localization metadata is missing or invalid")
                title_zh = mission.get("titleZh") or ""
                if "~mission(" in title_zh.casefold():
                    raise RuntimeError("mission title contains an unresolved localization template")
                detail = missions.get(mission.get("id"))
                if not detail or source.get("poolId") not in {p.get("id") for p in detail.get("pools") or []}:
                    raise RuntimeError("mission reward contract/pool reference is missing")
                members[(mission["id"], mission.get("trigger"), mission.get("chance"))] += 1
            pool_id = source.get("poolId")
            if (not pool_id or source.get("missionCount") != members.total()
                    or members != expected.get(pool_id, Counter())):
                raise RuntimeError("mission reward pool membership mismatch")
            observed.add(pool_id)
    if expected.keys() - observed:
        raise RuntimeError("mission reward pool has no blueprint source")


def dedupe_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # LIVE pools can repeat the same candidate. Count distinct products, not
    # entries, and don't let a zero-weight row hide a positive one.
    unique = {}
    for source in sources:
        key = (source.get("poolId"), source.get("poolName"))
        if key not in unique or unique[key].get("weight") == 0:
            unique[key] = source
    return list(unique.values())


def build_index(mission_data: dict[str, Any], crafting: dict[str, Any], items_data: dict[str, Any]) -> dict[str, Any]:
    version = mission_data.get("version") or crafting.get("version") or items_data.get("version")
    mission_rewards = build_mission_rewards(mission_data)
    mission_rewards["version"] = version
    evidence = load_json(Path(__file__).with_name("blueprint_source_evidence.json"))
    reviewed = evidence["pools"] if version == evidence["version"] else {}
    items = items_data.get("items") or []
    item_by_entity = {item.get("entityClass"): item for item in items if item.get("entityClass")}
    known = {b.get("guid"): b.get("productEntityClass") for b in crafting.get("blueprints") or []}
    if len(known) != len(crafting.get("blueprints") or []) or not all(known):
        raise RuntimeError("missing or duplicate blueprint ID")
    sources_by_record, pool_meta = build_source_maps(mission_data, known)
    contract_ids = {mid for c in mission_data.get("contracts") or []
                    for mid in [c.get("id"), *(c.get("contractDefinitionIds") or [])]}
    expected_members = set()
    for pool_id, pool in (mission_data.get("blueprintPools") or {}).items():
        for row in pool.get("blueprints") or []:
            guid = row.get("blueprintRecord")
            if not guid or guid not in known:
                raise RuntimeError("reward pool references unknown blueprint")
            expected_members.add((pool_id, guid))
            if row.get("entityClass") and known[guid] and row["entityClass"] != known[guid]:
                raise RuntimeError("reward pool product does not match blueprint ID")
            if row.get("weight") is not None and (not finite(row["weight"]) or row["weight"] < 0):
                raise RuntimeError("invalid blueprint pool weight")
    dismantle_config = normalize_dismantle_config(crafting)

    records = []
    category_counts: dict[str, int] = {}
    manufacturer_counts: dict[str, int] = {}
    material_counts: dict[str, int] = {}

    for blueprint in crafting.get("blueprints") or []:
        product_name = clean(blueprint.get("productName"), clean(blueprint.get("suggestedName"), "Unnamed blueprint"))
        item = item_by_entity.get(blueprint.get("productEntityClass"))
        category = category_for(blueprint, item)
        tiers = normalize_tiers(blueprint)
        dismantle = build_dismantle_outputs(tiers, dismantle_config)
        first_tier = tiers[0] if tiers else {"slots": []}
        materials = []
        for slot in first_tier.get("slots") or []:
            for option in slot.get("options") or []:
                materials.append(option)
                material_counts[option["name"]] = material_counts.get(option["name"], 0) + 1

        manufacturer = clean(blueprint.get("manufacturer")) or clean((item or {}).get("manufacturer"), "Unknown")
        category_counts[category["id"]] = category_counts.get(category["id"], 0) + 1
        manufacturer_counts[manufacturer] = manufacturer_counts.get(manufacturer, 0) + 1

        sources = dedupe_sources(sources_by_record.get(blueprint.get("guid"), []))
        # A non-release flag pertains to a specific LIVE definition, never to
        # the product itself. A corrected contract always supersedes it.
        for source in sources:
            proof = reviewed.get(source["poolId"])
            if (proof and not source["missions"] and not source.get("event")
                    and source["poolName"] == proof["poolName"] and source["poolSource"] == proof["poolSource"]
                    and proof["members"].get(blueprint["guid"]) == product_name
                    and proof["unreleased"] and contract_ids.isdisjoint(proof["unreleased"])):
                source["unreleased"] = True
        stats = {
            "itemType": clean((item or {}).get("itemType"), clean(blueprint.get("gear"))),
            "attachType": clean((item or {}).get("attachType")),
            "attachSubType": clean((item or {}).get("attachSubType"), clean(blueprint.get("subtype"))),
            "size": (item or {}).get("size"),
            "grade": (item or {}).get("grade"),
            "mass": (item or {}).get("mass"),
            "combatRange": (item or {}).get("combatRange"),
            "manufacturerCode": clean((item or {}).get("manufacturerCode")),
            "tags": clean((item or {}).get("tags")),
            "componentClass": (item or {}).get("componentClass"),
        }

        search_blob = " ".join(
            [
                product_name,
                manufacturer,
                category["label"],
                clean(blueprint.get("type")),
                clean(blueprint.get("subtype")),
                stats["attachType"],
                " ".join(material["name"] for material in materials),
                " ".join(source.get("poolName", "") for source in sources),
                " ".join(mission.get("title", "") for source in sources for mission in source.get("missions", [])),
            ]
        ).lower()

        records.append(
            {
                "id": blueprint.get("guid"),
                "tag": blueprint.get("tag"),
                "productEntityClass": blueprint.get("productEntityClass"),
                "name": product_name,
                "manufacturer": manufacturer,
                "category": category,
                "type": clean(blueprint.get("type"), "unknown"),
                "subtype": clean(blueprint.get("subtype"), "unknown"),
                "gear": clean(blueprint.get("gear"), "unknown"),
                "stats": stats,
                "tiers": tiers,
                "dismantle": dismantle,
                "materials": materials,
                "sources": sources,
                "sourceCount": sum(source.get("missionCount", 0) for source in sources),
                **({"isDefault": True} if blueprint.get("isDefault") is True else {}),
                **({"recipeIssue": True} if blueprint.get("cigDataError") is True else {}),
                "hasKnownIssue": bool(blueprint.get("cigDataError") or blueprint.get("knownIssue")),
                "search": search_blob,
            }
        )

    records.sort(key=lambda record: (record["category"]["id"], record["name"].lower()))
    index = {
        "generatedFrom": "SCMDB public data",
        "sourcePolicy": {"schemaVersion": 1, "acquisitionVersion": ACQUISITION_SCHEMA,
                         "gameplay": "scmdb", "fallback": "verified-gaps-only"},
        "version": version,
        "missionRewards": mission_rewards,
        "counts": {
            "blueprints": len(records),
            "categories": category_counts,
            "manufacturers": manufacturer_counts,
            "materials": material_counts,
            "rewardPools": len(pool_meta),
        },
        "dismantle": {
            "efficiency": dismantle_config["efficiency"],
            "timeSeconds": dismantle_config["timeSeconds"],
        },
        "records": records,
    }
    if items_data.get("version"):
        attach_item_stats(index, items_data)
    # Mission validation covers contracts within a pool, not a missing product within that pool.
    actual_members = {(s["poolId"], r["id"]) for r in records for s in r["sources"]}
    if expected_members != actual_members:
        raise RuntimeError("blueprint membership differs from the selected LIVE reward pools")
    return index


def build_live_index(selected: dict[str, str], *, fingerprints: dict[str, str] | None = None,
                     cache_dir: Path | None = None) -> dict | None:
    """Read each locked source once. A matching LIVE name alone is never sufficient."""
    version = selected["version"]
    filenames = (selected["file"], f"crafting_blueprints-{version}.json", f"crafting_items-{version}.json")
    inputs = []
    digests = {}
    for filename in filenames:
        if cache_dir and (cache_dir / filename).exists():
            payload = load_json(cache_dir / filename)
        else:
            payload = fetch_json(f"{BASE_URL}/{filename}")
        if not isinstance(payload, dict) or str(payload.get("version") or "").lower() != version.lower():
            raise RuntimeError(f"SCMDB source version does not match the selected LIVE: {filename}")
        inputs.append(payload)
        content = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        digests[filename] = hashlib.sha256(content.encode("utf-8")).hexdigest()
    changed = [name for name in filenames if (fingerprints or {}).get(name) != digests[name]]
    print("SCMDB inputs checked:", ", ".join(filenames), "changed or unverified:", ", ".join(changed) or "none")
    if fingerprints == digests:
        return None
    index = build_index(*inputs)
    index["sourcePolicy"]["fingerprints"] = digests
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description="Build blueprint-site/data/blueprint-index.json")
    parser.add_argument("--cache-dir", type=Path, help="Directory containing cached SCMDB JSON files")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", help="Exact SCMDB LIVE version selected by the refresh pipeline")
    args = parser.parse_args()

    cached = args.cache_dir and args.cache_dir / "versions.json"
    versions = load_json(cached) if cached and cached.exists() else fetch_json(f"{BASE_URL}/versions.json")
    if not versions:
        print("No SCMDB versions found", file=sys.stderr)
        return 1
    if args.version:
        selected = next((entry for entry in versions if entry.get("version") == args.version), None)
        if selected is None:
            print(f"Requested SCMDB version was not found: {args.version}", file=sys.stderr)
            return 1
        try:
            selected = select_latest_live_version([selected])
        except RuntimeError as error:
            print(f"Refusing requested SCMDB version: {error}", file=sys.stderr)
            return 1
    else:
        selected = select_latest_live_version(versions)

    index = build_live_index(selected, cache_dir=args.cache_dir)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        json.dump(index, handle, ensure_ascii=False, separators=(",", ":"))
    print(f"Wrote {args.out} with {len(index['records'])} blueprints from {index['version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
