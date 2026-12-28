"""Preserve task requirements without conflating entry points with prerequisites."""

from __future__ import annotations

import copy
import math

BOOLEAN_FIELDS = ("canBeShared", "illegal", "onceOnly", "canReacceptAfterAbandoning",
                  "canReacceptAfterFailing", "hasPersonalCooldown", "hideInMobiGlas")
NUMBER_FIELDS = ("personalCooldownTime", "abandonedCooldownTime")
STANDINGS = ("minStanding", "maxStanding")


def mission_access(contract: dict, data: dict) -> dict:
    """Keep the issuer, board and reputation owners independent of the source faction."""
    result = {}
    if contract.get("contractorName"):
        result["issuer"] = {"name": contract["contractorName"], "nameKey": contract.get("contractorNameKey") or ""}
    if contract.get("descriptionLocKey"):
        result["descriptionKey"] = contract["descriptionLocKey"]
    if "parentId" in contract:
        result["parentId"] = contract["parentId"]
    pools = data.get("boardPools")
    board = contract.get("board")
    if board is None and pools:
        # Explicit null distinguishes a checked contract from a snapshot without board data.
        result["board"] = None
    elif board is not None:
        board_id = board.get("id")
        pool = (pools or {}).get(board_id) or {}
        terminals = [t for t in pool.get("terminals") or [] if t.get("label")]
        matched = [t for t in terminals if t.get("guildGuid") and t["guildGuid"] == contract.get("factionGuid")]
        result["board"] = {"id": board_id}
        if pool.get("kind"):
            result["board"]["kind"] = pool["kind"]
        if board.get("reach"):
            result["board"]["reach"] = {"name": board["reach"], "nameKey": board.get("reachKey") or ""}
        # A unique named terminal on the referenced board is not evidence of guild membership.
        candidates = matched or terminals
        if len(candidates) == 1 and (matched or len(pool.get("terminals") or []) == 1):
            terminal = candidates[0]
            result["board"].update(name=terminal["label"], nameKey=terminal.get("labelKey") or "")

    def owner(guid, name):
        faction = (data.get("factions") or {}).get(guid) or {}
        return {"guid": guid, "name": name or faction.get("name") or "", "nameKey": faction.get("nameKey") or ""}

    def ranks(source):
        group = {}
        for key in STANDINGS:
            standing = source.get(key)
            if standing is None:
                continue
            rank = {k: standing[k] for k in ("name", "nameKey", "minReputation", "includeWhenSharing") if k in standing}
            if standing.get("factions"):
                rank["owners"] = [owner(f.get("guid"), f.get("name")) for f in standing["factions"]]
            if "includeWhenSharing" in source:
                rank.setdefault("includeWhenSharing", source["includeWhenSharing"])
            group[key] = rank
        return group

    result.update(ranks(contract))
    if contract.get("additionalStandings"):
        result["additionalStandings"] = [
            {"owner": owner(s.get("factionGuid"), s.get("factionName")), **ranks(s)}
            for s in contract["additionalStandings"]]
    return result


def build_requirements(contract: dict, data: dict, locations: dict) -> dict:
    result = {key: contract[key] for key in (*BOOLEAN_FIELDS, *NUMBER_FIELDS)
              if contract.get(key) is not None}
    result.update(mission_access(contract, data))
    contracts = data.get("contracts") or []
    by_debug = {c.get("debugName"): c for c in contracts}
    for field in ("requiredIntros", "linkedIntros"):
        intros = []
        for intro in contract.get(field) or []:
            original = by_debug.get(intro.get("debugName"), intro)
            intros.append({"title": intro.get("title") or original.get("title") or intro.get("debugName"),
                           "titleKey": original.get("titleLocKey") or original.get("titleKey", ""),
                           "titleTokens": copy.deepcopy(original.get("tokenSubstitutions") or {})})
        if intros:
            result[field] = intros

    def register(value: dict, identity: str, system: str = "") -> str:
        name = value.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RuntimeError("mission location is missing its name")
        locations.setdefault(identity, {"name": name, "system": value.get("system") or system,
                                        "type": value.get("type") or value.get("navIcon") or ""})
        return identity

    prerequisite = contract.get("prerequisites") or {}
    result["regions"] = []
    for locality in prerequisite.get("locality") or []:
        name = locality.get("name")
        region = (data.get("regions") or {}).get(name)
        system = (region or {}).get("system", "")
        # The contract explicitly identifies these codes as Pyro regions.
        if not region and name in {f"Region{code}" for code in contract.get("pyroRegion") or []}:
            region = (data.get("pyroRegions") or {}).get(name.removeprefix("Region"))
            system = "Pyro"
        ids = [register(place, place["guid"], system) for place in (region or {}).get("locations") or []]
        result["regions"].append({"name": name, "system": system, "locations": list(dict.fromkeys(ids))})

    places = []
    for i, place in enumerate(prerequisite.get("location") or []):
        places.append(register(place, place.get("guid") or f"{contract['id']}:location:{i}"))
    for i, place in enumerate((prerequisite.get("locationProperty") or {}).get("resolvedLocations") or []):
        places.append(register(place, place.get("guid") or f"{contract['id']}:property:{i}"))
    for i, place in enumerate(prerequisite.get("tagSearchLocations") or []):
        if place.get("planet") or place.get("system"):
            places.append(register({"name": place.get("planet") or place["system"], "system": place.get("system")},
                                   f"{contract['id']}:tag:{i}"))
    if places:
        result["acceptLocations"] = list(dict.fromkeys(places))
    candidates = []
    unresolved = 0
    for identity in contract.get("locations") or []:
        place = (data.get("locationPools") or {}).get(identity)
        if place:
            candidates.append(register(place, identity))
        else:
            unresolved += 1
    if candidates:
        result["missionLocations"] = list(dict.fromkeys(candidates))
    if unresolved:
        result["unresolvedLocations"] = unresolved
    if prerequisite.get("crimeStat") is not None:
        result["crimeStat"] = copy.deepcopy(prerequisite["crimeStat"])
    completion = prerequisite.get("completedContractTags")
    if completion:
        for source, target in (("tags", "completedContracts"), ("excludedTags", "excludedContracts")):
            tags = set(completion.get(source) or [])
            if not tags:
                continue
            titles = [{"title": c.get("title") or c.get("debugName"), "titleKey": c.get("titleLocKey") or c.get("titleKey", ""),
                       "titleTokens": copy.deepcopy(c.get("tokenSubstitutions") or {})}
                      for c in contracts if any(t.get("tag") in tags for t in c.get("completionTags") or [])]
            result[target] = {"tagCount": len(tags), "candidates": titles}
            if source == "tags":
                result[target]["requiredCount"] = completion.get("requiredCountValue")
    # Preserve additional restrictions as a disclosure, never as guessed eligibility.
    extra = []
    if contract.get("reputationLockout"):
        extra.append("reputationLockout")
    scenarios = contract.get("requiredScenarios")
    if scenarios:
        extra.append("requiredScenarios")
        # Mixed or unknown conditions are not proof that the mission is disabled.
        if isinstance(scenarios, list) and all(isinstance(s, dict) and s.get("enabled") is False for s in scenarios):
            result["scenarioDisabled"] = True
    if prerequisite.get("subLocationVariants"):
        extra.append("subLocationVariants")
    known = {"location", "locality", "locationProperty", "tagSearchLocations", "crimeStat", "completedContractTags", "subLocationVariants"}
    extra.extend(sorted(set(prerequisite) - known))
    if extra:
        result["additionalRestrictions"] = extra
    return result


def validate_ranks(group: dict, *, additional: bool = False) -> None:
    if not isinstance(group, dict) or (additional and not any(k in group for k in STANDINGS)):
        raise RuntimeError("invalid additional mission standing")
    for field in STANDINGS:
        if field not in group:
            continue
        standing = group[field]
        if not isinstance(standing, dict):
            raise RuntimeError("invalid mission standing")
        xp = standing.get("minReputation")
        if not isinstance(standing.get("name"), str) and not (
                additional and standing.get("name") is None and xp is not None):
            raise RuntimeError("invalid mission standing")
        if xp is not None and (type(xp) not in (int, float) or not math.isfinite(xp)):
            raise RuntimeError("invalid mission standing XP")
        if "includeWhenSharing" in standing and type(standing["includeWhenSharing"]) is not bool:
            raise RuntimeError("invalid shared mission standing")


def validate_requirements(value: dict, locations: dict) -> None:
    if not isinstance(value, dict):
        raise RuntimeError("invalid mission requirements")
    if "scenarioDisabled" in value and (value["scenarioDisabled"] is not True
                                        or "requiredScenarios" not in value.get("additionalRestrictions", [])):
        raise RuntimeError("invalid mission scenario status")
    parent = value.get("parentId")
    if parent is not None and (not isinstance(parent, str) or not parent.strip()):
        raise RuntimeError("invalid mission parent ID")
    board = value.get("board")
    if board is not None:
        if not isinstance(board, dict) or not isinstance(board.get("id"), str) or not board["id"].strip():
            raise RuntimeError("invalid mission board ID")
        if "kind" in board and not isinstance(board["kind"], str):
            raise RuntimeError("invalid mission board kind")
        if "hallGuide" in board:
            ref = board["hallGuide"]
            if (board.get("kind") != "career" or value.get("acceptLocations") or not isinstance(ref, str)
                    or (locations.get(ref) or {}).get("type") != "Planet"):
                raise RuntimeError("invalid guild hall guide reference")
        if "reach" in board and (not isinstance(board["reach"], dict) or not isinstance(board["reach"].get("name"), str)):
            raise RuntimeError("invalid mission board reach")
    for field in BOOLEAN_FIELDS:
        if field in value and type(value[field]) is not bool:
            raise RuntimeError(f"invalid mission requirement boolean: {field}")
    for field in NUMBER_FIELDS:
        if field in value and (type(value[field]) not in (int, float) or not math.isfinite(value[field]) or value[field] < 0):
            raise RuntimeError(f"invalid mission requirement time: {field}")
    validate_ranks(value)
    if not isinstance(value.get("additionalStandings", []), list):
        raise RuntimeError("invalid additional mission standings")
    for group in value.get("additionalStandings", []):
        validate_ranks(group, additional=True)
    crime = value.get("crimeStat")
    if crime is not None:
        if not isinstance(crime, dict) or any(type(crime.get(k)) not in (int, float) or not math.isfinite(crime[k]) for k in ("min", "max")) or crime["min"] > crime["max"]:
            raise RuntimeError("invalid mission crime stat range")
    refs = []
    for field in ("acceptLocations", "missionLocations"):
        ids = value.get(field) or []
        if not isinstance(ids, list):
            raise RuntimeError("invalid mission location references")
        refs.extend(ids)
    regions = value.get("regions")
    if not isinstance(regions, list):
        raise RuntimeError("invalid mission regions")
    for region in regions:
        if not isinstance(region, dict) or not isinstance(region.get("name"), str) or not isinstance(region.get("locations"), list):
            raise RuntimeError("invalid mission region")
        refs.extend(region["locations"])
    if any(not isinstance(identity, str) or identity not in locations for identity in refs):
        raise RuntimeError("mission requirement references a missing location")
    for field in ("requiredIntros", "linkedIntros"):
        if field in value and (not isinstance(value[field], list) or any(not isinstance(i, dict) or not isinstance(i.get("title"), str) for i in value[field])):
            raise RuntimeError("invalid mission intro requirements")
    completed = value.get("completedContracts")
    if completed and (not isinstance(completed, dict) or (completed.get("requiredCount") is not None and (type(completed["requiredCount"]) is not int or completed["requiredCount"] < 0))
                      or not isinstance(completed.get("candidates"), list)):
        raise RuntimeError("invalid mission completion requirements")
    excluded = value.get("excludedContracts")
    if excluded and (not isinstance(excluded, dict) or type(excluded.get("tagCount")) is not int or excluded["tagCount"] < 1
                     or not isinstance(excluded.get("candidates"), list)):
        raise RuntimeError("invalid mission excluded completion requirements")
