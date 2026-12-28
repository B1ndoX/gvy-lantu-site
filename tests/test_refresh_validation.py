from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from refresh_blueprint_data import localization_for_refresh, validate_flowcld_calibration, validate_index, validate_mission_coverage
from official_localization import ADAPTER_VERSION, LocalizationPending
from build_data import MISSION_REWARDS_SCHEMA
import refresh_blueprint_data as rb


class RefreshValidationTests(unittest.TestCase):
    def test_refresh_uses_content_fingerprints_only_for_unchanged_live_and_localization(self):
        index = self.valid_index()
        fingerprints = {"tasks.json": "a" * 64}
        index["sourcePolicy"] = {"schemaVersion": 1, "acquisitionVersion": rb.ACQUISITION_SCHEMA, "fingerprints": fingerprints}
        same = {"version": index["version"], "file": "tasks.json"}
        new = {"version": "5.1.0-live.42", "file": "next.json"}
        with (patch.object(rb, "load_json", return_value=index),
              patch.object(rb, "fetch_json") as manifest,
              patch.object(rb, "localization_for_refresh") as names,
              patch.object(rb, "build_live_index") as build,
              patch.object(rb, "report_products"),
              patch.object(rb, "backup_current_data") as backup,
              patch.object(rb, "replace_if_exists") as replace):
            for selected, changed, force, expected in [
                (same, False, False, fingerprints), (new, False, False, None),
                (same, True, False, None), (same, False, True, None),
            ]:
                manifest.return_value = [selected]
                names.return_value = (None, changed)
                build.side_effect = TimeoutError
                with self.assertRaises(TimeoutError):
                    rb.refresh(force)
                build.assert_called_with(selected, fingerprints=expected)
            manifest.return_value = [same]
            build.side_effect = None
            build.return_value = None
            self.assertFalse(rb.refresh(False))
            build.assert_called_with(same, fingerprints=fingerprints)
            del index["sourcePolicy"]["acquisitionVersion"]
            self.assertFalse(rb.refresh(False))
            build.assert_called_with(same, fingerprints=None)
            backup.assert_not_called()
            replace.assert_not_called()

    def test_translation_interruption_keeps_complete_cache_and_index(self):
        from translate_index_google import save_json
        for compact in (False, True):
            path = self.write_index({"old": True})
            with self.assertRaises(TypeError):
                save_json(path, {"half": 1, "invalid": object()}, compact=compact)
            self.assertEqual(json.loads(path.read_text()), {"old": True})
            save_json(path, {"complete": True}, compact=compact)
            self.assertEqual(json.loads(path.read_text()), {"complete": True})

    def test_optional_translation_timeout_does_not_swallow_required_failures(self):
        with patch.object(rb.subprocess, "run", side_effect=subprocess.TimeoutExpired(["translator"], 90)) as run:
            self.assertFalse(rb.run(["translator"], allow_failure=True))
            self.assertEqual(run.call_args.kwargs["timeout"], 90)
            with self.assertRaises(subprocess.TimeoutExpired):
                rb.run(["translator", "--cache-only"])

    def test_backup_cap_includes_manual_and_local_slots_and_checks_git_bytes(self):
        self.assertLessEqual(1 + rb.LOCAL_BACKUPS + rb.CLOUD_BACKUPS, 10)
        with tempfile.TemporaryDirectory() as temp, patch.object(rb, "BACKUP_DIR", Path(temp)):
            archive = Path(temp) / "before"
            archive.mkdir()
            (archive / "blueprint-index.json").write_bytes(b"saved")
            for count in (rb.CLOUD_BACKUPS - 1, rb.CLOUD_BACKUPS):
                listing = json.dumps({"total_count": count, "artifacts": [{"expired": False}] * count})
                with patch.object(rb.subprocess, "check_output", side_effect=[b"saved", listing]):
                    self.assertEqual(rb.allow_backup_upload(), count < rb.CLOUD_BACKUPS)
            with patch.object(rb.subprocess, "check_output", return_value=b"other"), self.assertRaisesRegex(RuntimeError, "Git"):
                rb.allow_backup_upload()

    def test_effect_time_recovery_and_verified_source_cannot_disappear(self):
        old = self.valid_index()
        old["records"][0]["tiers"][0].update(craftTimeSeconds=10)
        with self.assertRaisesRegex(RuntimeError, "timed recipes"):
            validate_index(self.write_index(self.valid_index()), old["version"], old)
        old = self.valid_index()
        old["records"][0]["dismantle"]["outputs"].append({"kind": "item", "name": "Core", "quantity": 1})
        with self.assertRaisesRegex(RuntimeError, "recoverable"):
            validate_index(self.write_index(self.valid_index()), old["version"], old)
        current = self.valid_index()
        current["localization"].pop("pendingOfficial")
        with self.assertRaisesRegex(RuntimeError, "NAS metadata"):
            validate_index(self.write_index(current), old["version"])
        old = self.valid_index()
        mod = {"propertyKey": "x", "propertyName": "Speed", "modifierAtStart": 0, "modifierAtEnd": 1,
               "startQuality": 0, "endQuality": 1000}
        old["records"][0]["tiers"][0]["slots"][0]["modifiers"] = [mod]
        current = self.valid_index()
        current["records"][0]["tiers"][0]["slots"][0]["modifiers"] = [{**mod, "modifierAtStart": 1}]
        with self.assertRaisesRegex(RuntimeError, "varying modifiers"):
            validate_index(self.write_index(current), old["version"], old)

    def test_transition_retries_localization_and_never_downgrades_verified_data(self):
        live = "5.0.0-live.1"
        pending = {"version": live, "localization": {"pendingOfficial": True}}
        with patch("refresh_blueprint_data.refresh_snapshot", side_effect=LocalizationPending("late")):
            self.assertEqual(localization_for_refresh({"version": "4.10.3-live.1"}, live), (None, False))
            self.assertEqual(localization_for_refresh(pending, live), (None, False))
            with self.assertRaises(LocalizationPending):
                localization_for_refresh({"version": live}, live)
        ready = {"metadata": {"sourceSha256": "a" * 64, "adapterVersion": ADAPTER_VERSION}}
        with patch("refresh_blueprint_data.refresh_snapshot", return_value=(ready, False)):
            self.assertEqual(localization_for_refresh(pending, live), (ready, True))
            verified = {"version": live, "localization": {"nasOfficial": ready["metadata"]}}
            self.assertEqual(localization_for_refresh(verified, live), (ready, False))
            for change in ({"adapterVersion": ADAPTER_VERSION - 1}, {"sourceSha256": "b" * 64}):
                stale = {"version": live, "localization": {"nasOfficial": {**ready["metadata"], **change}}}
                self.assertEqual(localization_for_refresh(stale, live), (ready, True))
        with patch("refresh_blueprint_data.refresh_snapshot", side_effect=RuntimeError("bad hash")):
            with self.assertRaisesRegex(RuntimeError, "bad hash"):
                localization_for_refresh(pending, live)

    def test_same_live_network_outage_requires_the_exact_verified_localization(self):
        live = "5.0.0-live.42"
        meta = {"adapterVersion": ADAPTER_VERSION, "sourceSha256": "a" * 64,
                "sourcePolicy": rb.SOURCE_POLICY, "sourceVersionLabel": "5.0"}
        current = {"version": live, "localization": {"nasOfficial": meta}}
        snapshot = {"metadata": dict(meta)}
        with (patch.object(rb, "refresh_snapshot", side_effect=TimeoutError),
              patch.object(rb, "load_snapshot", return_value=snapshot),
              patch.object(rb, "validate_snapshot") as validate):
            self.assertEqual(localization_for_refresh(current, live), (snapshot, False))
            validate.assert_called_once_with(snapshot, live)
            for field in meta:
                snapshot["metadata"] = {**meta, field: "wrong"}
                with self.assertRaisesRegex(RuntimeError, "does not match published"):
                    localization_for_refresh(current, live)
            snapshot["metadata"] = dict(meta)
            validate.side_effect = RuntimeError("invalid entries")
            with self.assertRaisesRegex(RuntimeError, "invalid entries"):
                localization_for_refresh(current, live)
            self.assertEqual(localization_for_refresh(current, "5.1.0-live.1"), (None, False))
        with patch.object(rb, "refresh_snapshot", side_effect=RuntimeError("bad hash")):
            with self.assertRaisesRegex(RuntimeError, "bad hash"):
                localization_for_refresh(current, live)

    def test_location_guard_counts_places_and_contract_reach_separately(self):
        place = {"name": "Station", "system": "Pyro", "type": "Station"}
        old = {"missionRewards": {"locations": {"a:property:0": place, "b:property:0": place}}}
        new = {"missionRewards": {"locations": {"c:property:0": place}}}
        validate_mission_coverage(new, old)
        old["missionRewards"]["missions"] = {"a": {"requirements": {"acceptLocations": ["a:property:0"]}}}
        with self.assertRaisesRegex(RuntimeError, "acceptLocations"):
            validate_mission_coverage(new, old)

    def write_index(self, payload: dict) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "blueprint-index.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def valid_index(self) -> dict:
        records = [
            {
                "id": f"example-{index}",
                "name": f"Example {index}",
                "sourceCount": 0,
                "dismantle": {"efficiency": 0.5, "timeSeconds": 15, "outputs": []},
                "sources": [],
                "tiers": [{"slots": [{"options": [{"kind": "resource", "name": "Iron", "quantity": 1, "minQuality": 0}]}]}],
            }
            for index in range(1000)
        ]
        return {
            "version": "4.9.0-live.12344265",
            "releaseChannel": "LIVE",
            "dataUpdatedAt": "2026-08-12T01:44:08Z",
            "records": records,
            "counts": {"blueprints": len(records), "categories": {"other": len(records)}},
            "localization": {"starCitizenLocalizationCount": 7000, "pendingOfficial": True},
            "dismantle": {"efficiency": 0.5, "timeSeconds": 15},
            "qualityEffects": {"version": "4.9.0-live.12344265", "recordsWithModifiers": 0, "matchedItems": 0, "recordsWithBaseStats": 0},
            "missionRewards": {"schemaVersion": MISSION_REWARDS_SCHEMA, "version": "4.9.0-live.12344265", "missions": {}, "systems": [], "locations": {}},
            "itemStats": {"schemaVersion": 1, "version": "4.9.0-live.12344265", "matchedItems": 0, "recordsWithBaseStats": 0},
        }

    def test_missing_recipe_fields_are_not_real_zero(self):
        from build_data import normalize_slot
        raw = {"type": "resource", "name": "Iron", "quantity": 1, "minQuality": 0}
        for key in ("quantity", "minQuality", "type", "name", "all"):
            payload = self.valid_index()
            slot = normalize_slot({"options": [] if key == "all" else [{k:v for k,v in raw.items() if k != key}]})
            payload["records"][0]["tiers"][0]["slots"] = [slot]
            with self.assertRaises(RuntimeError):
                validate_index(self.write_index(payload), payload["version"])

    def test_timestamp_and_http_validators_are_not_gameplay_changes(self):
        from refresh_blueprint_data import same_blueprint_content
        old = self.valid_index()
        new = self.valid_index()
        old["sourcePolicy"] = {"schemaVersion": 1}
        new["sourcePolicy"] = {"schemaVersion": 1, "etags": {"merged.json": '"new"'}}
        new["sourcePolicy"]["fingerprints"] = {"merged.json": "b" * 64}
        new["dataUpdatedAt"] = "2026-12-14T00:00:00Z"
        self.assertTrue(same_blueprint_content(new, old))
        new["records"][0]["tiers"][0]["slots"][0]["options"][0]["quantity"] = 2
        self.assertFalse(same_blueprint_content(new, old))

    def test_check_only_never_reserves_backup(self):
        from unittest.mock import patch
        import refresh_mineral_locations as mineral
        with patch.object(mineral, "build_candidate", side_effect=lambda current, *_: current), patch.object(mineral, "reserve_local_backup") as reserve:
            self.assertFalse(mineral.refresh(check_only=True))
            reserve.assert_not_called()

    def test_accepts_live_index_with_timestamp(self) -> None:
        validate_index(self.write_index(self.valid_index()), "4.9.0-live.12344265")

    def test_quality_range_and_material_quantities_are_finite_and_bounded(self) -> None:
        for minimum, quantity in ((-1, 1), (1001, 1), (True, 1), (1.5, 1), (float("inf"), 1), (0, -1), (0, float("nan"))):
            index = self.valid_index()
            index["records"][0]["tiers"] = [{"slots": [{"options": [{"minQuality": minimum, "quantity": quantity}]}]}]
            with self.assertRaisesRegex(RuntimeError, "invalid (material quality range|crafting material quantity)"):
                validate_index(self.write_index(index), index["version"])

    def test_rejects_missing_missions_even_with_complete_recipe_count(self) -> None:
        previous = self.valid_index()
        previous["records"][0]["sources"] = [{"poolId": "pool", "missions": [{"id": "one"}]}]
        candidate = self.valid_index()
        with self.assertRaisesRegex(RuntimeError, "mission reward .* coverage dropped"):
            validate_index(self.write_index(candidate), candidate["version"], previous=previous)

    def test_coverage_supports_legacy_ids_and_rejects_item_reward_loss(self) -> None:
        previous = self.valid_index()
        previous["records"][0]["sources"] = [{"poolId": "pool", "missions": [{"title": "Legacy", "systems": ["Nyx"]}]}]
        validate_mission_coverage(previous, previous)
        candidate = json.loads(json.dumps(previous))
        previous["missionRewards"]["missions"] = {"one": {"items": [{"name": "Rifle", "amount": 1}]}}
        with self.assertRaisesRegex(RuntimeError, "itemRewards coverage dropped"):
            validate_mission_coverage(candidate, previous)

    def test_rejects_loss_of_previously_published_conditions_and_locations(self) -> None:
        previous = self.valid_index()
        previous["missionRewards"]["missions"] = {"one": {"requirements": {"canBeShared": True}, "items": []}}
        with self.assertRaisesRegex(RuntimeError, "conditions coverage dropped"):
            validate_mission_coverage(self.valid_index(), previous)
        previous["missionRewards"]["missions"] = {}
        previous["missionRewards"]["locations"] = {"place": {"name": "Nyx"}}
        with self.assertRaisesRegex(RuntimeError, "locations coverage dropped"):
            validate_mission_coverage(self.valid_index(), previous)

    def test_rejects_lost_board_types_and_visibility_including_explicit_false(self) -> None:
        def snapshot(req):
            return {"missionRewards": {"missions": {"one": {"requirements": req}}}}

        previous = snapshot({"board": {"id": "b", "kind": "career"}, "hideInMobiGlas": False})
        with self.assertRaisesRegex(RuntimeError, "board types"):
            validate_mission_coverage(snapshot({"board": {"id": "b"}, "hideInMobiGlas": False}), previous)
        with self.assertRaisesRegex(RuntimeError, "mobiGlas visibility"):
            validate_mission_coverage(snapshot({"board": {"id": "b", "kind": "career"}}), previous)
        validate_mission_coverage(snapshot({"board": {"id": "b", "kind": "notice"}, "hideInMobiGlas": True}), previous)
        previous = snapshot({"board": None, "parentId": None, "hideInMobiGlas": False})
        with self.assertRaisesRegex(RuntimeError, "parent checks"):
            validate_mission_coverage(snapshot({"board": None, "hideInMobiGlas": False}), previous)
        with self.assertRaisesRegex(RuntimeError, "board checks"):
            validate_mission_coverage(snapshot({"parentId": None, "hideInMobiGlas": False}), previous)

    def test_rejects_missing_update_timestamp(self) -> None:
        payload = self.valid_index()
        payload.pop("dataUpdatedAt")
        with self.assertRaisesRegex(RuntimeError, "dataUpdatedAt"):
            validate_index(self.write_index(payload), "4.9.0-live.12344265")

    def test_rejects_non_live_index(self) -> None:
        payload = self.valid_index()
        payload["version"] = "4.10.0-ptu.12409360"
        with self.assertRaisesRegex(RuntimeError, "not a stable LIVE"):
            validate_index(self.write_index(payload), "4.10.0-ptu.12409360")

    def test_rejects_duplicate_record_ids(self) -> None:
        payload = self.valid_index()
        payload["records"][1]["id"] = payload["records"][0]["id"]
        with self.assertRaisesRegex(RuntimeError, "duplicate record ids"):
            validate_index(self.write_index(payload), payload["version"])

    def test_rejects_low_official_localization_coverage(self) -> None:
        payload = self.valid_index()
        payload["localization"]["starCitizenLocalizationCount"] = 12
        with self.assertRaisesRegex(RuntimeError, "coverage is unexpectedly low"):
            validate_index(self.write_index(payload), payload["version"])

    def test_accepts_consistent_quality_metadata(self) -> None:
        payload = self.valid_index()
        payload["records"][0]["tiers"][0]["slots"][0]["modifiers"] = [
            {"propertyKey": "weapon_damage", "propertyName": "Damage", "startQuality": 0,
             "endQuality": 1000, "modifierAtStart": 0.9, "modifierAtEnd": 1.1}]
        payload["records"][0]["qualityStats"] = [{"id": "damage", "label": "伤害", "value": 10, "properties": ["weapon_damage"]}]
        payload["qualityEffects"] = {
            "version": payload["version"].upper(),
            "recordsWithModifiers": 1,
            "matchedItems": 1,
            "recordsWithBaseStats": 1,
        }
        validate_index(self.write_index(payload), payload["version"])

    def test_rejects_cross_version_quality_metadata(self) -> None:
        payload = self.valid_index()
        payload["qualityEffects"] = {
            "version": "4.9.1-LIVE.12399999",
            "recordsWithModifiers": 0,
            "matchedItems": 0,
            "recordsWithBaseStats": 0,
        }
        with self.assertRaisesRegex(RuntimeError, "do not match blueprint version"):
            validate_index(self.write_index(payload), payload["version"])

    def test_rejects_quality_metadata_that_disagrees_with_records(self) -> None:
        payload = self.valid_index()
        payload["qualityEffects"] = {
            "version": payload["version"],
            "recordsWithModifiers": 1,
            "matchedItems": 1,
            "recordsWithBaseStats": 1,
        }
        with self.assertRaisesRegex(RuntimeError, "does not match blueprint records"):
            validate_index(self.write_index(payload), payload["version"])

    def test_rejects_incomplete_flowcld_calibration(self) -> None:
        path = self.write_index({"itemCount": 40, "localizedCount": 20, "items": []})
        with self.assertRaisesRegex(RuntimeError, "coverage is too low"):
            validate_flowcld_calibration(path)

    def test_accepts_complete_flowcld_calibration(self) -> None:
        path = self.write_index({"itemCount": 1594, "localizedCount": 1557, "items": []})
        validate_flowcld_calibration(path)


if __name__ == "__main__":
    unittest.main()
