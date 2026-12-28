#!/usr/bin/env python3
"""Continuously refresh GVY blueprints from the latest stable SCMDB LIVE release."""

from __future__ import annotations

import argparse
import filecmp
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scmdb_versions import is_live_version, select_latest_live_version, version_sort_key
from build_data import ACQUISITION_SCHEMA, BASE_URL, build_live_index, fetch_json, finite, reward_items, validate_dismantle, validate_mission_rewards, validate_modifier
from scmdb_item_stats import validate_item_stats
from official_localization import (ADAPTER_VERSION, SNAPSHOT, SOURCE_POLICY, LocalizationPending, load_snapshot,
                                   refresh_snapshot, series, validate_name_continuity, validate_snapshot)


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
BACKUP_DIR = ROOT / ".data-backups"
OFFICIAL_LOCALIZATION_ASSETS = DATA_DIR / "official-localization"
OFFICIAL_LOCALIZATION_SOURCE = "data/official-localization/localization/starcitizen"
BACKUP_RETENTION_DAYS = 14
# One manual snapshot and two local slots (blueprints + mining) are reserved
# even when the maintenance machine is offline. A CI run uploads one archive.
LOCAL_BACKUPS = 2
CLOUD_BACKUPS = 10 - 1 - LOCAL_BACKUPS
MIN_BLUEPRINT_RECORDS = 1000
MIN_OFFICIAL_LOCALIZATION_COUNT = 7000
MIN_FLOWCLD_RECORDS = 1000
MIN_FLOWCLD_LOCALIZED_RECORDS = 1000
PUBLIC_RECORD_FIELDS_TO_REMOVE = {
    "search",
    "materials",
    "productEntityClass",
    "hasKnownIssue",
    "tag",
}


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json_compact(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True), encoding="utf-8")


def run(args: list[str], *, allow_failure: bool = False) -> bool:
    print("+", " ".join(args))
    try:
        result = subprocess.run(args, cwd=ROOT, timeout=90 if allow_failure else None)
    except subprocess.TimeoutExpired:
        if not allow_failure:
            raise
        print("warning: optional translation timed out", file=sys.stderr)
        return False
    if result.returncode == 0:
        return True
    if allow_failure:
        print(f"warning: command failed with exit {result.returncode}: {' '.join(args)}", file=sys.stderr)
        return False
    raise subprocess.CalledProcessError(result.returncode, args)


def copy_if_exists(source: Path, target: Path) -> None:
    if source.exists():
        shutil.copy2(source, target)


def replace_if_exists(source: Path, target: Path) -> None:
    """Publish a staged file atomically on the destination filesystem."""
    if not source.exists():
        return
    temporary_target = target.with_name(f".{target.name}.refresh-tmp")
    temporary_target.unlink(missing_ok=True)
    try:
        shutil.copy2(source, temporary_target)
        temporary_target.replace(target)
    finally:
        temporary_target.unlink(missing_ok=True)


def clean_version_slug(version: str) -> str:
    safe = "".join(char if char.isalnum() or char in "._-" else "-" for char in version)
    return safe.strip("-") or "unknown"


def reserve_local_backup() -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return  # Ephemeral staging; check the persistent artifact budget before upload.
    trees = subprocess.check_output(["git", "worktree", "list", "--porcelain", "-z"], cwd=ROOT)
    paths = [Path(os.fsdecode(field[9:])) for field in trees.split(b"\0") if field.startswith(b"worktree ")]
    if not paths or ROOT not in paths:
        raise RuntimeError("cannot verify local backup scope")
    manual = paths[0] / ".git/visual-backups"
    if sum(1 for entry in manual.glob("*") if entry.is_dir()) > 1:
        raise RuntimeError("manual backup slot exceeded; review before replacing data")
    if sum(1 for tree in paths for p in (tree / ".data-backups").glob("*") if p.is_dir()) >= LOCAL_BACKUPS:
        raise RuntimeError("local backup slots full; review backups before replacing data")


def allow_backup_upload() -> bool:
    # HEAD is the immutable pre-refresh tree. Only rely on it after comparing
    # every staged recovery file, including the nested localization snapshot.
    for path in BACKUP_DIR.glob("*/*"):
        if path.name == "backup-meta.json":
            continue
        original = SNAPSHOT if path.name == SNAPSHOT.name else DATA_DIR / path.name
        blob = subprocess.check_output(["git", "show", f"HEAD:{original.relative_to(ROOT)}"], cwd=ROOT)
        if blob != path.read_bytes():
            raise RuntimeError(f"backup differs from Git recovery point: {path.name}")
    try:
        result = subprocess.check_output([
            "gh", "api", "repos/{owner}/{repo}/actions/artifacts?name=gvy-lantu-data-backup&per_page=100",
        ], cwd=ROOT, timeout=30)
        listing = json.loads(result)
        artifacts = listing["artifacts"]
        if listing["total_count"] == len(artifacts) and sum(not a["expired"] for a in artifacts) < CLOUD_BACKUPS:
            return True
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        print("::warning::Unable to verify artifact quota", file=sys.stderr)
    print("::notice::Skipping additional archive; verified all backup bytes against the starting Git commit", file=sys.stderr)
    return False


def backup_current_data(current_version: str, now: datetime) -> Path:
    reserve_local_backup()
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup_name = f"{now.strftime('%Y%m%dT%H%M%SZ')}-{clean_version_slug(current_version)}"
    target = BACKUP_DIR / backup_name
    target.mkdir(parents=True, exist_ok=False)
    for relative in (
        "blueprint-index.json",
        "mineral-locations.json",
        "google-translate-cache.json",
        "flowcld-blueprint-calibration.json",
        "local-polish-names.json",
    ):
        copy_if_exists(DATA_DIR / relative, target / relative)
    copy_if_exists(SNAPSHOT, target / SNAPSHOT.name)
    (target / "backup-meta.json").write_text(
        json.dumps(
            {
                "createdAt": now.isoformat(),
                "version": current_version,
                "retentionDays": BACKUP_RETENTION_DAYS,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"backup saved: {target}")
    return target


def annotate_localization_metadata(index_path: Path) -> None:
    index = load_json(index_path, {})
    localization = index.setdefault("localization", {})
    localization["priority"] = ["NAS 官方汉化精确 key 快照", "旧汉化及 FlowCLD 校准回退", "Google Translate 兜底"]
    localization["officialLocalizationSource"] = OFFICIAL_LOCALIZATION_SOURCE
    write_json_compact(index_path, index)


def annotate_refresh_metadata(index_path: Path, version: str, updated_at: datetime) -> None:
    index = load_json(index_path, {})
    index["releaseChannel"] = "LIVE"
    index["dataUpdatedAt"] = updated_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    index["version"] = version
    write_json_compact(index_path, index)


def validate_flowcld_calibration(path: Path, cached_path: Path | None = None) -> None:
    payload = load_json(path, {})
    item_count = int(payload.get("itemCount") or len(payload.get("items") or []))
    localized_count = int(payload.get("localizedCount") or 0)
    if item_count < MIN_FLOWCLD_RECORDS or localized_count < MIN_FLOWCLD_LOCALIZED_RECORDS:
        raise RuntimeError(
            f"FlowCLD calibration coverage is too low: {item_count} records, {localized_count} localized"
        )
    if cached_path and cached_path.exists():
        cached = load_json(cached_path, {})
        cached_items = int(cached.get("itemCount") or len(cached.get("items") or []))
        cached_localized = int(cached.get("localizedCount") or 0)
        if cached_items and item_count < int(cached_items * 0.8):
            raise RuntimeError(f"FlowCLD record coverage dropped unexpectedly: {cached_items} -> {item_count}")
        if cached_localized and localized_count < int(cached_localized * 0.8):
            raise RuntimeError(
                f"FlowCLD localization coverage dropped unexpectedly: {cached_localized} -> {localized_count}"
            )


def compact_public_index(index_path: Path) -> int:
    """Remove pipeline-only fields after localization has finished."""
    index = load_json(index_path, {})
    removed = 0
    for record in index.get("records") or []:
        for field in PUBLIC_RECORD_FIELDS_TO_REMOVE:
            if field in record:
                record.pop(field)
                removed += 1
    if removed:
        write_json_compact(index_path, index)
    return removed


def mission_coverage(index: dict[str, Any]) -> dict[str, int]:
    missions = set()
    pools = set()
    records_with_missions = 0
    for record in index.get("records") or []:
        has_missions = False
        for source in record.get("sources") or []:
            for mission in source.get("missions") or []:
                identity = mission.get("id") or json.dumps(
                    [mission.get(key) for key in ("debugName", "title", "faction", "rewardUEC", "systems")],
                    sort_keys=True,
                )
                missions.add(identity)
                pools.add(source.get("poolId"))
                has_missions = True
        records_with_missions += has_missions
    rewards = (index.get("missionRewards") or {}).get("missions") or {}
    # Synthetic IDs count repeated contract rows, not distinct locations.
    places = set()
    for identity, place in ((index.get("missionRewards") or {}).get("locations") or {}).items():
        parts = identity.rsplit(":", 2)
        if len(parts) == 3 and parts[1] in {"location", "property", "tag"} and parts[2].isdigit():
            places.add((parts[1], place.get("system"), place.get("name"), place.get("type")))
        else:
            places.add(identity)
    return {"contracts": len(missions), "pools": len(pools), "blueprints": records_with_missions,
            "conditions": sum(any(key in (detail.get("requirements") or {}) for key in ("canBeShared", "minStanding", "crimeStat")) for detail in rewards.values()),
            "locations": len(places),
            "mobiGlas visibility": sum("hideInMobiGlas" in (detail.get("requirements") or {}) for detail in rewards.values()),
            "parent checks": sum("parentId" in (detail.get("requirements") or {}) for detail in rewards.values()),
            "board checks": sum("board" in (detail.get("requirements") or {}) for detail in rewards.values()),
            "board types": sum(bool(((detail.get("requirements") or {}).get("board") or {}).get("kind")) for detail in rewards.values()),
            **{field: sum(bool((detail.get("requirements") or {}).get(field)) for detail in rewards.values())
               for field in ("acceptLocations", "missionLocations", "regions", "board", "additionalStandings")},
            "itemRewards": sum(len(reward_items(reward)) for detail in rewards.values()
                               for reward in detail.get("items") or [])}


def validate_mission_coverage(index: dict[str, Any], previous: dict[str, Any]) -> None:
    current_counts = mission_coverage(index)
    for label, old_count in mission_coverage(previous).items():
        if old_count and current_counts[label] < old_count * 0.8:
            raise RuntimeError(f"mission reward {label} coverage dropped unexpectedly: {old_count} -> {current_counts[label]}")


def gameplay_coverage(records: list[dict]) -> dict[str, int]:
    tiers = [tier for record in records for tier in record["tiers"]]
    modifiers = [m for tier in tiers for slot in tier["slots"] for m in slot.get("modifiers", [])]
    return {
        "timed recipes": sum((tier.get("craftTimeSeconds") or 0) > 0 for tier in tiers),
        "recoverable recipes": sum(bool(r["dismantle"]["outputs"]) for r in records),
        "modifiers": len(modifiers),
        "varying modifiers": sum(m["modifierAtStart"] != m["modifierAtEnd"] for m in modifiers),
    }


def validate_index(path: Path, expected_version: str, previous: dict[str, Any] | None = None) -> None:
    index = load_json(path, {})
    records = index.get("records") or []
    counts = index.get("counts") or {}
    localization = index.get("localization") or {}
    if not is_live_version(expected_version):
        raise RuntimeError(f"refresh target is not a stable LIVE version: {expected_version}")
    if index.get("version") != expected_version:
        raise RuntimeError(f"generated version {index.get('version')} does not match latest LIVE {expected_version}")
    if not is_live_version(str(index.get("version") or "")):
        raise RuntimeError(f"generated index is not from a stable LIVE version: {index.get('version')}")
    if index.get("releaseChannel") != "LIVE":
        raise RuntimeError(f"generated index has invalid release channel: {index.get('releaseChannel')}")
    updated_at = str(index.get("dataUpdatedAt") or "")
    try:
        parsed_updated_at = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    except ValueError as error:
        raise RuntimeError("generated index has no valid dataUpdatedAt timestamp") from error
    if parsed_updated_at.tzinfo is None:
        raise RuntimeError("generated index dataUpdatedAt must include a timezone")
    if len(records) < MIN_BLUEPRINT_RECORDS:
        raise RuntimeError(f"generated blueprint index has too few records: {len(records)}")
    if counts.get("blueprints") != len(records):
        raise RuntimeError("blueprint count does not match records length")
    record_ids = [str(record.get("id") or "") for record in records]
    if any(not record_id for record_id in record_ids):
        raise RuntimeError("generated blueprint index contains a record without an id")
    if len(set(record_ids)) != len(record_ids):
        raise RuntimeError("generated blueprint index contains duplicate record ids")
    if sum((counts.get("categories") or {}).values()) != len(records):
        raise RuntimeError("blueprint category counts do not match records length")
    if any(not str(record.get("name") or "").strip() for record in records):
        raise RuntimeError("generated blueprint index contains an unnamed record")
    if any(
        (record.get("sourceCount") or 0)
        != sum((source.get("missionCount") or 0) for source in record.get("sources") or [])
        for record in records
    ):
        raise RuntimeError("blueprint source counts do not match source missions")
    dismantle = index.get("dismantle") or {}
    validate_dismantle(dismantle.get("efficiency"), dismantle.get("timeSeconds"))
    slot_count = option_count = 0
    for record in records:
        recovery = record.get("dismantle") or {}
        if (not isinstance(recovery.get("outputs"), list)
                or any(recovery.get(key) != dismantle[key] for key in ("timeSeconds", "efficiency"))):
            raise RuntimeError("inconsistent dismantle configuration")
        for output in recovery["outputs"]:
            if (not output.get("name") or output.get("kind") not in {"item", "resource"}
                    or not finite(output.get("quantity")) or output["quantity"] <= 0):
                raise RuntimeError("invalid dismantle output")
        if not record.get("tiers"):
            raise RuntimeError("missing recipe tiers")
        for tier in record["tiers"]:
            duration = tier.get("craftTimeSeconds")
            if duration is not None and (not finite(duration) or duration < 0):
                raise RuntimeError("invalid craft time")
            slots = tier.get("slots")
            if not isinstance(slots, list) or not slots:
                raise RuntimeError("missing crafting slots")
            slot_count += len(slots)
            for slot in slots:
                for modifier in slot.get("modifiers", []):
                    validate_modifier(modifier)
                options = slot.get("options")
                if not isinstance(options, list) or not options:
                    raise RuntimeError("missing crafting options")
                option_count += len(options)
                for option in options:
                    minimum = option.get("minQuality")
                    quantity = option.get("quantity")
                    if (isinstance(minimum, bool) or not isinstance(minimum, (int, float)) or not math.isfinite(minimum)
                            or int(minimum) != minimum or not 0 <= minimum <= 1000):
                        raise RuntimeError("invalid material quality range")
                    if (isinstance(quantity, bool) or not isinstance(quantity, (int, float)) or not math.isfinite(quantity) or quantity < 0):
                        raise RuntimeError("invalid crafting material quantity")
                    if option.get("kind") not in ("resource", "item") or not option.get("name") or option["name"] == "Unknown material":
                        raise RuntimeError("unknown crafting material identity")
            total = sum(len(s["options"]) for s in slots)
            if tier.get("slotCount", len(slots)) != len(slots) or tier.get("materialCount", total) != total:
                raise RuntimeError("recipe coverage metadata mismatch")
    if previous:
        coverage = gameplay_coverage(records)
        for key, before in gameplay_coverage(previous["records"]).items():
            if coverage[key] < before * 0.8:
                raise RuntimeError(f"{key} coverage dropped unexpectedly: {before} -> {coverage[key]}")
        old_slots = [s for r in previous["records"] for t in r.get("tiers") or [] for s in t.get("slots") or []]
        if slot_count < len(old_slots) * 0.8 or option_count < sum(len(s.get("options") or []) for s in old_slots) * 0.8:
            raise RuntimeError("recipe coverage dropped unexpectedly")
    validate_mission_rewards(index)
    validate_item_stats(index)
    if previous is not None:
        validate_mission_coverage(index, previous)
        validate_name_continuity(index, previous)
        old_stats = previous.get("itemStats") or {}
        for key in ("matchedItems", "recordsWithBaseStats"):
            if index["itemStats"][key] < int(old_stats.get(key, 0) * 0.8):
                raise RuntimeError(f"SCMDB item stat {key} coverage dropped unexpectedly")
    if int(localization.get("starCitizenLocalizationCount") or 0) < MIN_OFFICIAL_LOCALIZATION_COUNT:
        raise RuntimeError("official Star Citizen localization coverage is unexpectedly low")
    official = localization.get("nasOfficial") or {}
    if localization.get("pendingOfficial") is True:
        if official or (previous and previous.get("version") == expected_version
                        and previous.get("localization", {}).get("nasOfficial")):
            raise RuntimeError("invalid pending localization downgrade")
    elif (not re.fullmatch("[a-f0-9]{64}", str(official.get("sourceSha256", "")))
          or official.get("sourcePolicy") != SOURCE_POLICY or type(official.get("adapterVersion")) is not int
          or series(official.get("sourceVersionLabel", "")) != series(expected_version)):
        raise RuntimeError("missing or inconsistent verified NAS metadata")
    quality_effects = index.get("qualityEffects")
    if not quality_effects or any(type(quality_effects.get(k)) is not int
                                  for k in ("recordsWithModifiers", "matchedItems", "recordsWithBaseStats")):
        raise RuntimeError("missing quality coverage metadata")
    if quality_effects:
        quality_version = str(quality_effects.get("version") or "")
        if quality_version.lower() != expected_version.lower():
            raise RuntimeError(
                f"quality base stats {quality_version} do not match blueprint version {expected_version}"
            )
        modifier_count = int(quality_effects.get("recordsWithModifiers") or 0)
        matched_count = int(quality_effects.get("matchedItems") or 0)
        base_count = int(quality_effects.get("recordsWithBaseStats") or 0)
        if not (0 <= base_count <= matched_count <= modifier_count <= len(records)):
            raise RuntimeError("quality coverage metadata is inconsistent")
        actual_modifier_count = sum(
            any(
                slot.get("modifiers")
                for slot in ((record.get("tiers") or [{}])[0].get("slots") or [])
            )
            for record in records
        )
        actual_base_count = sum(bool(record.get("qualityStats")) for record in records)
        if actual_modifier_count != modifier_count or actual_base_count != base_count:
            raise RuntimeError("quality coverage metadata does not match blueprint records")
        if previous and previous.get("itemStats"):
            old_base_count = (previous.get("qualityEffects") or {}).get("recordsWithBaseStats", 0)
            if base_count < int(old_base_count * 0.8):
                raise RuntimeError("quality base-stat coverage dropped unexpectedly")
        if any(
            isinstance(metric.get("value"), bool)
            or not isinstance(metric.get("value"), (int, float))
            or not math.isfinite(float(metric.get("value")))
            for record in records
            for metric in record.get("qualityStats") or []
        ):
            raise RuntimeError("quality base stats contain a non-numeric value")


def same_blueprint_content(candidate: dict, current: dict) -> bool:
    def business_data(index):
        content = index.copy()
        content.pop("dataUpdatedAt", None)
        if "sourcePolicy" in content:
            content["sourcePolicy"] = {k: v for k, v in content["sourcePolicy"].items() if k not in ("etags", "fingerprints")}
        return content

    return bool(current.get("dataUpdatedAt")) and business_data(candidate) == business_data(current)


def localization_for_refresh(current: dict, latest_version: str) -> tuple[dict | None, bool]:
    localization = current.get("localization") or {}
    applied = localization.get("nasOfficial") or {}
    try:
        snapshot, changed = refresh_snapshot(latest_version)
    except (LocalizationPending, OSError) as error:
        if current.get("version") == latest_version and not localization.get("pendingOfficial"):
            # A delivery outage must not block same-build mission corrections. Never
            # substitute a different language pack or accept invalid source data.
            if not isinstance(error, OSError) or applied.get("adapterVersion") != ADAPTER_VERSION:
                raise
            snapshot = load_snapshot()
            validate_snapshot(snapshot, latest_version)
            if any(applied.get(key) != snapshot["metadata"].get(key)
                   for key in ("sourceSha256", "adapterVersion", "sourcePolicy", "sourceVersionLabel")):
                raise RuntimeError("cached NAS snapshot does not match published localization") from error
            print(f"::warning::NAS check failed ({type(error).__name__}); retaining verified same-LIVE localization")
            return snapshot, False
        print(f"::warning::Official localization pending for {latest_version}: {type(error).__name__}: {error}")
        return None, False
    return snapshot, changed or bool(localization.get("pendingOfficial")) or any(
        applied.get(key) != snapshot["metadata"].get(key)
        for key in ("sourceSha256", "adapterVersion"))


def report_products(index: dict, previous: dict) -> None:
    prior = {r["id"]: r for r in previous.get("records", [])}
    counts = Counter()
    for record in index.get("records", []):
        zh = record.get("zh") or {}
        status = zh.get("nameMatch") or zh.get("nameSource") or "unresolved"
        counts[status] += 1
        old = prior.get(record["id"], {})
        if status not in ("exact", "identity", "nas-official-key") and (
                old.get("name") != record.get("name") or old.get("zh") != zh):
            print("Product fallback: " + json.dumps(
                [record["id"], record.get("name"), zh.get("name"), status], ensure_ascii=False))
    print("Product localization: " + json.dumps(counts, sort_keys=True))


def refresh(force: bool) -> bool:
    current = load_json(DATA_DIR / "blueprint-index.json", {})
    current_version = str(current.get("version") or "")
    selected = select_latest_live_version(fetch_json(f"{BASE_URL}/versions.json"))
    latest_version = selected["version"]
    print(f"current SCMDB version: {current_version or 'none'}")
    print(f"latest LIVE version:   {latest_version}")
    if is_live_version(current_version) and version_sort_key(current_version) > version_sort_key(latest_version):
        raise RuntimeError(
            f"refusing LIVE rollback from {current_version} to stale manifest version {latest_version}"
        )
    official_snapshot, snapshot_changed = localization_for_refresh(current, latest_version)
    force = force or snapshot_changed
    force = force or (current.get("sourcePolicy") or {}).get("schemaVersion") != 1
    force = force or (current.get("sourcePolicy") or {}).get("acquisitionVersion") != ACQUISITION_SCHEMA
    try:
        validate_mission_rewards(current)
        validate_item_stats(current)
    except RuntimeError:
        print("Mission/item-stat schema is missing or outdated; rebuilding the selected LIVE snapshot.")
        force = True
    fingerprints = (current.get("sourcePolicy") or {}).get("fingerprints") if current_version == latest_version and not force else None
    built = build_live_index(selected, fingerprints=fingerprints)
    if built is None:
        report_products(current, current)
        if not any(PUBLIC_RECORD_FIELDS_TO_REMOVE.intersection(r) for r in current["records"]):
            print("All three SCMDB sources unchanged; keeping existing data cache.")
            return False
        with tempfile.TemporaryDirectory(prefix="gvy-compact-") as directory:
            target = DATA_DIR / "blueprint-index.json"
            staged = Path(directory) / target.name
            shutil.copy2(target, staged)
            removed = compact_public_index(staged)
            if removed:
                validate_index(staged, latest_version, current)
                backup_current_data(current_version, datetime.now(timezone.utc))
                replace_if_exists(staged, target)
        print(f"SCMDB version unchanged; removed {removed} pipeline-only fields from the public index.")
        return removed > 0

    with tempfile.TemporaryDirectory(prefix="gvy-lantu-refresh-") as tmp_name:
        tmp = Path(tmp_name)
        index_path = tmp / "blueprint-index.json"
        google_cache = tmp / "google-translate-cache.json"
        flowcld = tmp / "flowcld-blueprint-calibration.json"
        local_names = tmp / "local-polish-names.json"
        official_assets = tmp / "official-localization"
        shutil.copytree(OFFICIAL_LOCALIZATION_ASSETS, official_assets)
        staged_snapshot = official_assets / "localization/starcitizen" / SNAPSHOT.name
        if official_snapshot is not None:
            write_json_compact(staged_snapshot, official_snapshot)

        copy_if_exists(DATA_DIR / "google-translate-cache.json", google_cache)
        copy_if_exists(DATA_DIR / "flowcld-blueprint-calibration.json", flowcld)
        copy_if_exists(DATA_DIR / "local-polish-names.json", local_names)

        validate_flowcld_calibration(flowcld)
        write_json_compact(index_path, built)
        del built
        translate_args = [
            sys.executable,
            "scripts/translate_index_google.py",
            "--index",
            str(index_path),
            "--cache",
            str(google_cache),
        ]
        if not run(translate_args, allow_failure=True):
            print("warning: Google Translate unavailable; applying the existing fallback cache", file=sys.stderr)
            run([*translate_args, "--cache-only"])

        # The cached calibration is a language fallback only. SCMDB already
        # supplies gameplay fields; fetching a second copy cannot improve them.

        run(
            [
                sys.executable,
                "scripts/apply_local_polish.py",
                "--index",
                str(index_path),
                "--bot-assets",
                str(official_assets),
                "--local-names",
                str(local_names),
                "--flowcld-calibration",
                str(flowcld),
                "--previous", str(DATA_DIR / "blueprint-index.json"),
                *(["--pending"] if official_snapshot is None else []),
            ]
        )
        annotate_localization_metadata(index_path)
        compact_public_index(index_path)
        completed_at = datetime.now(timezone.utc)
        annotate_refresh_metadata(index_path, latest_version, completed_at)
        validate_index(index_path, latest_version, previous=current)
        candidate = load_json(index_path, {})
        report_products(candidate, current)

        outputs = [(google_cache, DATA_DIR / google_cache.name),
                   (flowcld, DATA_DIR / flowcld.name), (local_names, DATA_DIR / local_names.name)]
        if official_snapshot is not None:
            outputs.append((staged_snapshot, SNAPSHOT))
        if same_blueprint_content(candidate, current):
            print("Verified unchanged blueprint content; retaining timestamp.")
        else:
            outputs.append((index_path, DATA_DIR / index_path.name))
        changed = [(src, dst) for src, dst in outputs if src.exists() and
                   (not dst.exists() or not filecmp.cmp(src, dst, shallow=False))]
        if not changed:
            return False
        backup_current_data(current_version or "none", datetime.now(timezone.utc))
        for src, dst in changed:
            replace_if_exists(src, dst)

    print(f"updated blueprint data to {latest_version}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh GVY blueprint data from the latest stable SCMDB LIVE release.")
    parser.add_argument("--force", action="store_true", help="Rebuild the current LIVE release even when unchanged.")
    parser.add_argument("--check-backup-capacity", action="store_true")
    args = parser.parse_args()
    if args.check_backup_capacity:
        print(f"upload={str(allow_backup_upload()).lower()}")
        return 0
    refresh(args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
