from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_data import build_index, normalize_dismantle_config, normalize_modifier


class BuildDataTests(unittest.TestCase):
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
