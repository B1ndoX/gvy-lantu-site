from __future__ import annotations

import gzip
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_data import (build_index, build_live_index, fetch_json, normalize_dismantle_config,
                        normalize_modifier, validate_mission_rewards)


class BuildDataTests(unittest.TestCase):
    def test_nonrelease_evidence_expires_and_does_not_hide_new_tasks_or_variants(self):
        version = "5.0.0-live.99"
        proof = {"version": version, "pools": {"p": {"poolName": "Reward", "poolSource": "test",
                 "members": {"id": "Gun"}, "unreleased": ["contract"]}}}
        def source(ver=version, name="Gun", tasks=None):
            data = {"version": ver, "contracts": tasks or [], "blueprintPools": {
                "p": {"name": "Reward", "source": "test", "blueprints": [{"blueprintRecord": "id", "weight": 1}]}}}
            crafting = {"dismantle": {"efficiency": 0.5, "dismantleTimeSeconds": 0,
                                      "blacklistedResources": [], "blacklistedEntityClasses": []},
                        "blueprints": [{"guid": "id", "productName": name}]}
            with patch("build_data.load_json", return_value=proof):
                return build_index(data, crafting, {})["records"][0]["sources"][0]
        self.assertTrue(source()["unreleased"])
        self.assertNotIn("unreleased", source("5.0.0-live.100"))
        self.assertNotIn("unreleased", source(name="Gun Camo"))
        self.assertNotIn("unreleased", source(tasks=[{"id": "other", "contractDefinitionIds": ["contract"]}]))
        for mid in ("contract", "new"):
            active = source(tasks=[{"id": mid, "blueprintRewards": [{"blueprintPool": "p", "chance": 1}]}])
            self.assertNotIn("unreleased", active)
            self.assertEqual(active["missionCount"], 1)

    def test_pool_repeated_member_is_one_source_and_zero_cannot_mask_positive(self):
        crafting = {"dismantle": {"efficiency": 0.5, "dismantleTimeSeconds": 0,
                                  "blacklistedResources": [], "blacklistedEntityClasses": []},
                    "blueprints": [{"guid": "id", "productEntityClass": "standard"}]}
        data = {"blueprintPools": {"pool": {"blueprints": [
            {"blueprintRecord": "id", "weight": w} for w in [0, 1, 1]]}}}
        record = build_index(data, crafting, {})["records"][0]
        self.assertEqual([s["weight"] for s in record["sources"]], [1])
        with patch("build_data.dedupe_sources", return_value=[]), self.assertRaisesRegex(RuntimeError, "membership"):
            build_index(data, crafting, {})

    def test_pool_identity_is_not_inferred_from_display_name(self):
        product = {"guid": "id", "productEntityClass": "standard"}
        with self.assertRaisesRegex(RuntimeError, "duplicate blueprint"):
            build_index({}, {"blueprints": [product, product]}, {})
        pools = {"p": {"blueprints": [{"blueprintRecord": "id", "entityClass": "camo"}]}}
        with self.assertRaisesRegex(RuntimeError, "product does not match"):
            build_index({"blueprintPools": pools}, {"blueprints": [product]}, {})

    def test_only_explicit_flags_survive_as_unlock_and_recipe_evidence(self):
        crafting = {"dismantle": {"efficiency": 0.5, "dismantleTimeSeconds": 0,
                                  "blacklistedResources": [], "blacklistedEntityClasses": []},
                    "blueprints": [{"guid": "a", "isDefault": True}, {"guid": "b", "cigDataError": True},
                                   {"guid": "c", "isDefault": "false", "cigDataError": "false"}]}
        records = build_index({}, crafting, {})["records"]
        self.assertEqual([r["id"] for r in records if r.get("isDefault")], ["a"])
        self.assertEqual([r["id"] for r in records if r.get("recipeIssue")], ["b"])

    def test_poll_reads_gzip_body_even_if_etag_would_be_unchanged(self):
        url = "https://example.test/data.json"
        response = BytesIO(gzip.compress(b'{"changed":true}'))
        response.headers = {"Content-Encoding": "gzip", "ETag": '"old"'}
        with patch("urllib.request.urlopen", return_value=response) as request:
            self.assertEqual(fetch_json(url, attempts=1), {"changed": True})
            headers = request.call_args.args[0]
            self.assertIsNone(headers.get_header("If-none-match"))
            self.assertEqual(headers.get_header("Cache-control"), "no-cache")
        for code in (304, 503):
            error = HTTPError(url, code, "No usable body", {}, BytesIO())
            with patch("urllib.request.urlopen", side_effect=error), self.assertRaises(HTTPError):
                fetch_json(url, attempts=1)
        html = BytesIO(b"<html>blocked</html>")
        html.headers = {}
        with patch("urllib.request.urlopen", return_value=html), self.assertRaisesRegex(RuntimeError, "HTML"):
            fetch_json(url, attempts=1)

    def test_new_board_mission_and_blueprint_use_the_same_live_recipe_and_pool_ids(self):
        version = "5.1.0-live.42"
        selection = {"version": version, "file": "new-missions.json"}
        names = [selection["file"], f"crafting_blueprints-{version}.json", f"crafting_items-{version}.json"]
        missions = {
            "boardPools": {"desk": {"kind": "career", "terminals": [{"label": "New Desk"}]}},
            "contracts": [
                {"id": "first", "title": "Same", "hideInMobiGlas": False, "parentId": None,
                 "blueprintRewards": [{"blueprintPool": "first-pool", "chance": 1}]},
                {"id": "added", "title": "Same", "board": {"id": "desk"}, "hideInMobiGlas": True,
                 "parentId": None, "blueprintRewards": [{"blueprintPool": "added-pool", "chance": 1}]}],
            "blueprintPools": {name + "-pool": {"blueprints": [{"blueprintRecord": name}]}
                               for name in ("first", "added")},
        }
        crafting = {"dismantle": {"efficiency": 0.5, "dismantleTimeSeconds": 0,
                                   "blacklistedResources": [], "blacklistedEntityClasses": []},
                    "blueprints": [{"guid": name, "productName": "Same", "tiers": [
                        {"craftTimeSeconds": seconds, "slots": [{"options": [
                            {"type": "resource", "resourceName": "Ore", "quantity": amount, "minQuality": quality}]}]}
                    ]} for name, seconds, amount, quality in [("first", 10, 1, 0), ("added", 42, 0.25, 500)]]}
        inputs = dict(zip(names, [missions, crafting, {"items": []}]))
        def fetch(url):
            return {"version": version, **inputs[url.rsplit("/", 1)[1]]}

        with patch("build_data.fetch_json", side_effect=fetch) as request:
            initial = build_live_index(selection)
            fingerprints = initial["sourcePolicy"]["fingerprints"]
            request.reset_mock()
            self.assertIsNone(build_live_index(selection, fingerprints=fingerprints))
            self.assertEqual(request.call_count, 3)
            for changed in names:
                request.reset_mock()
                inputs[changed]["sameVersionEdit"] = 1
                index = build_live_index(selection, fingerprints=fingerprints)
                del inputs[changed]["sameVersionEdit"]
                validate_mission_rewards(index)
                self.assertNotEqual(index["sourcePolicy"]["fingerprints"][changed], fingerprints[changed])
                self.assertEqual(request.call_count, 3)
                rows = {r["id"]: r for r in index["records"]}
                added = rows["added"]
                self.assertEqual([m["id"] for m in added["sources"][0]["missions"]], ["added"])
                self.assertEqual(added["sources"][0]["missions"][0]["systems"], [])
                details = index["missionRewards"]["missions"]
                self.assertIsNone(details["first"]["requirements"]["board"])
                self.assertEqual(details["added"]["requirements"]["board"]["name"], "New Desk")
                self.assertTrue(details["added"]["requirements"]["hideInMobiGlas"])
                self.assertEqual(added["tiers"][0]["craftTimeSeconds"], 42)
                self.assertEqual(added["tiers"][0]["slots"][0]["options"],
                                 [{"kind": "resource", "name": "Ore", "quantity": 0.25, "minQuality": 500}])
            missions["contracts"][1]["availableSystems"] = ["Pyro", "Stanton"]
            corrected = build_live_index(selection, fingerprints=fingerprints)
            self.assertEqual(corrected["missionRewards"]["systems"], [{"name": "Pyro"}, {"name": "Stanton"}])
            pools = missions["blueprintPools"]
            pools["first-pool"], pools["added-pool"] = pools["added-pool"], pools["first-pool"]
            for enabled in (False, True):
                missions["contracts"][1]["requiredScenarios"] = [{"enabled": enabled}]
                corrected = build_live_index(selection, fingerprints=corrected["sourcePolicy"]["fingerprints"])
                validate_mission_rewards(corrected)
                first = next(r for r in corrected["records"] if r["id"] == "first")
                self.assertEqual(first["sources"][0]["missions"][0]["id"], "added")
                req = corrected["missionRewards"]["missions"]["added"]["requirements"]
                self.assertEqual(req.get("scenarioDisabled", False), not enabled)
            inputs[names[2]]["version"] = "5.0.0-live.1"
            with self.assertRaisesRegex(RuntimeError, "selected LIVE"):
                build_live_index(selection, fingerprints=fingerprints)
            inputs[names[2]]["version"] = version
            crafting["blueprints"].pop()
            with self.assertRaisesRegex(RuntimeError, "unknown blueprint"):
                build_live_index(selection)

    def test_reject_missing_gameplay_fields_instead_of_manufacturing_defaults(self):
        config = {"efficiency": 0.5, "dismantleTimeSeconds": 0,
                  "blacklistedResources": [], "blacklistedEntityClasses": []}
        for key in config:
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                normalize_dismantle_config({"dismantle": {k: v for k, v in config.items() if k != key}})
        mod = {"propertyKey": "x", "propertyName": "Speed", "modifierAtStart": 0, "modifierAtEnd": 1,
               "startQuality": 0, "endQuality": 1000}
        self.assertEqual(normalize_modifier(mod)["modifierAtStart"], 0)
        for key in mod:
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                normalize_modifier({k: v for k, v in mod.items() if k != key})
        for invalid in ({"additive": "false"}, {"endQuality": -1}, {"modifierAtEnd": float("nan")}):
            with self.assertRaises(RuntimeError):
                normalize_modifier({**mod, **invalid})

    def test_item_class_and_specs_require_entity_identity_not_same_name(self) -> None:
        crafting = {"version": "4.10.2-live.12913470", "blueprints": [{"guid": "bp", "productName": "Same", "productEntityClass": "wanted", "tiers": []}]}
        items = {"version": crafting["version"], "items": [{"entityClass": "other", "name": "Same", "grade": 1, "componentClass": "Military"}]}
        crafting["dismantle"] = {"efficiency": 0.5, "dismantleTimeSeconds": 0,
                                 "blacklistedResources": [], "blacklistedEntityClasses": []}
        index = build_index({"version": crafting["version"], "contracts": []}, crafting, items)
        self.assertIsNone(index["records"][0]["stats"]["grade"])
        self.assertIsNone(index["records"][0]["stats"]["componentClass"])

    def test_preserves_quality_modifiers_and_derives_dismantle_outputs(self) -> None:
        crafting = {
            "version": "4.9.0-live.12344265",
            "dismantle": {
                "efficiency": 0.5,
                "dismantleTimeSeconds": 15,
                "blacklistedResources": [{"name": "Quantainium"}],
                "blacklistedEntityClasses": [{"name": "Janalite"}],
            },
            "blueprints": [
                {
                    "guid": "test-blueprint",
                    "productName": "Test Rifle",
                    "gear": "fpsgear",
                    "type": "weapons",
                    "subtype": "rifle",
                    "tiers": [
                        {
                            "craftTimeSeconds": 60,
                            "slots": [
                                {
                                    "name": "Frame",
                                    "options": [
                                        {"type": "resource", "resourceName": "Iron", "quantity": 6, "minQuality": 500},
                                        {"type": "resource", "resourceName": "Quantainium", "quantity": 2, "minQuality": 0},
                                        {"type": "item", "itemName": "Hadanite", "quantity": 1, "minQuality": 0},
                                        {"type": "item", "itemName": "Janalite", "quantity": 2, "minQuality": 0},
                                    ],
                                    "modifiers": [
                                        {
                                            "propertyKey": "weapon_damage",
                                            "propertyName": "Impact Force",
                                            "startQuality": 0,
                                            "endQuality": 1000,
                                            "modifierAtStart": 0.9,
                                            "modifierAtEnd": 1.1,
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        slots = crafting["blueprints"][0]["tiers"][0]["slots"]
        options = slots[0]["options"]
        slots[0]["options"] = options[:1]
        slots.extend({"name": option["type"], "options": [option]} for option in options[1:])
        slots.append({"name": "Alternatives", "options": options})
        index = build_index({"blueprintPools": {}, "factions": {}, "contracts": []}, crafting, {"items": []})
        record = index["records"][0]

        self.assertEqual(record["tiers"][0]["slots"][0]["modifiers"][0]["propertyKey"], "weapon_damage")
        self.assertEqual(record["dismantle"]["efficiency"], 0.5)
        self.assertEqual(record["dismantle"]["timeSeconds"], 15)
        self.assertEqual(
            record["dismantle"]["outputs"],
            [
                {"name": "Hadanite", "kind": "item", "quantity": 0.5},
                {"name": "Iron", "kind": "resource", "quantity": 3.0},
            ],
        )


if __name__ == "__main__":
    unittest.main()
