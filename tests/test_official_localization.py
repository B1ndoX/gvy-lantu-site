from __future__ import annotations

import copy
import gzip
import hashlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import official_localization as loc


class OfficialLocalizationTests(unittest.TestCase):
    def test_mission_places_use_exact_keys_preserve_codes_and_reject_ambiguity(self):
        labels = {
            "nyx_socialstation_001": ("People's Service Station Alpha", "人民服务空间站 阿尔法"),
            "asteroidcluster_3base_pyro_encounter_regiona_001": ("RAB-ALPHA", "远星站-阿尔法"),
            "ab_mine_pyro_regionb_med_004": ("RMB-TEST", "远矿站-测试"),
            "collector_station_01_name": ("Wikelo Emporium Dasi Station", "维科洛百货 达西空间站"),
            "asteroidcluster_001": ("", "小行星群"),
            "maps_amenities_clinic,p": ("", "诊所"),
        }
        entries = {k: {"domain": loc.domain(k), "english": v[0], "chinese": v[1]} for k,v in labels.items()}
        self.assertEqual({v["domain"] for v in entries.values()}, {"mission-location"})
        entries.update({"nyx": {"domain": "location", "english": "", "chinese": "尼克斯"},
                        "nyxsystem": {"domain": "mission-label", "english": "", "chinese": "尼克斯星系"},
                        "text_level_info_subtitle_levski": {"domain": "other", "english": "", "chinese": "列夫斯基"}})
        names = loc.OfficialNames({"entries": entries})
        for raw, expected in [("Nyx System", "尼克斯星系"), ("Cluster BGR-560", "小行星群 BGR-560"),
                              ("RAB-ALPHA", "远星站-阿尔法 (RAB-ALPHA)"), ("PYAM-FARSTAT-1-2 Clinic", "PYAM-FARSTAT-1-2 诊所"),
                              ("People's Service Station Alpha", "人民服务空间站 阿尔法")]:
            self.assertEqual(names.mission_place({"name": raw})[0], expected)
        self.assertEqual(names.mission_place({"name": "Levski", "type": "LandingZone", "system": "Nyx"})[0], "列夫斯基")
        self.assertIsNone(names.mission_place({"name": "Levski", "type": "LandingZone", "system": "Pyro"}))
        self.assertIsNone(names.mission_place({"name": "RAB-ALPH"}))
        self.assertIsNone(names.resolve("RAB-ALPHA", "location"))
        entries["other"] = {"domain": "mission-location", "english": "RAB-ALPHA", "chinese": "其他站"}
        self.assertIsNone(loc.OfficialNames({"entries": entries}).mission_place({"name": "RAB-ALPHA"}))

    def test_mission_location_aliases_must_agree_on_name_system_and_type(self):
        rows = {str(n): {"name": "Site", "system": system, "type": kind}
                for n,(system,kind) in enumerate([("Nyx","Star"), ("Nyx","Star"), ("Pyro","Star"), ("Nyx","Station")])}
        rows["0"]["nameZh"] = "地点"
        loc.OfficialNames({"entries": {}}).apply_index({"records": [], "missionRewards": {"locations": rows}})
        self.assertEqual(rows["1"]["nameZh"], "地点")
        self.assertNotIn("nameZh", rows["2"])
        self.assertNotIn("nameZh", rows["3"])

    def test_untranslated_new_source_does_not_erase_verified_nested_labels(self):
        names = loc.OfficialNames({"entries": {}})
        mission = {"title": "Test", "titleZh": "测试"}
        item = {"name": "Core", "nameZh": "核心"}
        index = {"records": [{"name": "Test", "sources": [{"missions": [mission]}]}],
                 "missionRewards": {"missions": {"one": {"items": [item]}}}}
        with (patch.object(names, "resolve", return_value=("Core", "core")),
              patch.object(names, "resolve_mission_title", return_value=("Test", "test"))):
            names.apply_index(index)
            names.apply_minerals({"materials": {"Core": item}})
        self.assertEqual(mission["titleZh"], "测试")
        self.assertEqual(item, {"name": "Core", "nameZh": "核心"})

    def test_size_constrains_history_exact_and_suffix_keys_without_forcing_a_match(self):
        record = {"category": {"id": "ship_component"}, "name": "Core", "stats": {"size": 2},
                  "zh": {"name": "核心", "previousNameKey": "item_name_x_s01_core"}}
        for english in ("Core", ""):
            entry = {"domain": "item", "english": english, "chinese": "核心" if english else "核心Core"}
            names = loc.OfficialNames({"entries": {"item_name_x_s01_core": entry, "item_name_x_s02_core": entry}})
            self.assertEqual(names.product(record), ("核心", "item_name_x_s02_core"))
            self.assertIsNone(names.product({**record, "stats": {"size": 0}}))

    def test_same_input_reuses_verified_snapshot_and_rejects_rollback_or_corrupt_gzip(self):
        raw, manifest = self.source()
        commit = "a" * 40
        ref = json.dumps({"object": {"sha": commit}}).encode()
        current = {"metadata": {"inputCommit": commit, "series": "4.10", "adapterVersion": loc.ADAPTER_VERSION}}
        with patch.object(loc, "fetch_bytes", side_effect=[ref]), patch.object(loc, "validate_snapshot") as verify:
            self.assertIsNone(loc.read_github_source("4.10.2-live.1", current)[0])
            verify.assert_called_once()
        current["metadata"]["inputCommit"] = "b" * 40
        for status in ("behind", "diverged", "ahead"):
            replies = [ref, json.dumps(manifest), json.dumps({"status": status}), b"invalid"]
            with patch.object(loc, "fetch_bytes", side_effect=replies), self.assertRaisesRegex(
                    RuntimeError, "compressed" if status == "ahead" else "history"):
                loc.read_github_source("4.10.2-live.1", current)

    def test_pending_nested_fallback_preserves_identity_not_values_or_order(self):
        intro = {"title": "Find", "titleKey": "find", "titleTokens": {"target": "ship"}}
        rank = {"name": "Junior", "nameKey": "rank1"}
        reward = {"name": "Core", "entityClass": "entity"}
        old = {"missions": {"m": {"requirements": {"linkedIntros": [{**intro, "titleZh": "寻找"}],
                "minStanding": {**rank, "nameZh": "初级", "minReputation": 500}},
                "items": [{**reward, "amount": 3, "nameZh": "核心"}]}}}
        new = {"missions": {"m": {"requirements": {"linkedIntros": [{**intro, "titleTokens": {}}, intro],
                "minStanding": {**rank, "minReputation": 0}},
                "items": [{"type": "weighted_choice", "groups": [{"items": [{**reward, "amount": 7},
                                                                             {**reward, "entityClass": "other"}]}]}]}}}
        loc.inherit_reward_labels(new, old)
        req = new["missions"]["m"]["requirements"]
        self.assertNotIn("titleZh", req["linkedIntros"][0])
        self.assertEqual(req["linkedIntros"][1]["titleZh"], "寻找")
        self.assertEqual(req["minStanding"], {**rank, "minReputation": 0, "nameZh": "初级"})
        items = new["missions"]["m"]["items"][0]["groups"][0]["items"]
        self.assertEqual(items[0], {**reward, "amount": 7, "nameZh": "核心"})
        self.assertNotIn("nameZh", items[1])

    def test_product_domains_and_exact_entity_disambiguation(self):
        for key in ("item_scraper_grin_large_name", "item_cargo_shipmining_pod_golem_btgl_name"):
            self.assertEqual(loc.domain(key), "item")
            self.assertNotEqual(loc.domain(key + "_desc"), "item")
        names = loc.OfficialNames({"entries": {
            "item_name_a": {"domain": "item", "english": "Pistol", "chinese": "甲手枪"},
            "item_name_b": {"domain": "item", "english": "Pistol", "chinese": "乙手枪"},
        }})
        self.assertIsNone(names.product({"name": "Pistol", "tag": "BP_CRAFT_unknown"}))
        record = {"id": "1", "name": "Pistol", "tag": "BP_CRAFT_a"}
        previous = {"records": [dict(record, zh={"name": "乙手枪"})]}
        for _ in range(2):
            index = {"records": [record.copy()]}
            loc.apply_fallback_names(index, previous)
            names.apply_index(index)
            zh = index["records"][0]["zh"]
            self.assertEqual((zh["name"], zh["nameAliases"]), ("甲手枪", ["乙手枪"]))
            previous = index

    def test_conflicting_weapon_caption_requires_model_size_and_trusted_prior(self):
        names = loc.OfficialNames({"entries": {"item_nameklwe_laserrepeater_s2": {
            "domain": "item", "english": "CF-227 Bulldog Repeater", "chinese": "CF-227 獾 激光速射炮"}}})
        record = {"name": "CF-227 Badger Repeater", "tag": "BP_CRAFT_KLWE_LaserRepeater_S2",
                  "stats": {"size": 2, "attachType": "WeaponGun"},
                  "zh": {"name": "CF-227 獾 激光速射炮", "nameSource": "previous-blueprint-id"}}
        self.assertIsNotNone(names.product(record))
        for change in ({"zh": {}}, {"stats": {"size": 3, "attachType": "WeaponGun"}},
                       {"name": "CF-227 Badger Special Repeater"}, {"name": "CF-337 Panther Repeater"}):
            self.assertIsNone(names.product({**record, **change}))

    def test_unnamed_requires_consistent_type_size_and_hull(self):
        names = loc.OfficialNames({"entries": {
            "vehicle_nameaegs_javelin_short": {"domain": "vehicle", "english": "", "chinese": "标枪"},
            "vehicle_nameaegs_javelin": {"domain": "vehicle", "english": "Aegis Javelin", "chinese": "圣盾 标枪"},
        }})
        record = {"name": "Unnamed blueprint", "type": "cooler", "subtype": "size4",
                  "tag": "BP_CRAFT_COOL_AEGS_S04_Javelin_SCItem"}
        self.assertEqual(names.equipment_description(record), "冷却器（S4 标枪）")
        for change in ({"type": "radar"}, {"subtype": "size1"}, {"stats": {"size": 0}},
                       {"name": "Named"}, {"tag": "BP_CRAFT_COOL_AEGS_S04_Other"}):
            self.assertFalse(names.equipment_description({**record, **change}))

    def test_reward_uses_vehicle_identity_and_keeps_armor_paint(self):
        names = loc.OfficialNames({"entries": {
            "vehicle_name_test": {"domain": "vehicle", "english": "Test", "chinese": "飞船"},
            "item_name_test": {"domain": "item", "english": "Test", "chinese": "物品"},
            "item_name_core": {"domain": "item", "english": "Monolith Core Shadowflux", "chinese": "巨石 胸甲 影流"},
        }})
        rewards = [{"name": "Test", "itemType": "vehicle"}, {"name": "Monolith Armor Core Shadowflux"}]
        names.apply_index({"missionRewards": {"missions": {"m": {"items": rewards}}}})
        self.assertEqual([r["nameZh"] for r in rewards], ["飞船", "巨石 胸甲 影流"])
        self.assertIsNone(names.resolve("Monolith Armor Core Green", "item"))

    def test_explicit_variant_over_tag_and_conflicting_labels_abstain(self):
        names = loc.OfficialNames({"entries": {
            "item_name_base": {"english": "Frame Green", "chinese": "绿色框架", "domain": "item"},
            "item_name_plain": {"english": "Frame", "chinese": "框架", "domain": "item"},
            "item_nametest": {"english": "", "chinese": "冰川Test", "domain": "item"},
            "item_name_test": {"english": "", "chinese": "冻土Test", "domain": "item"},
        }})
        self.assertEqual(names.product({"tag": "BP_CRAFT_base", "name": "Frame"})[0], "框架")
        self.assertIsNone(names.product({"tag": "BP_CRAFT_Test", "name": "Test"}))
        self.assertIsNone(names.product({"tag": "BP_CRAFT_base", "name": "Frame Red"}))

    def test_direct_mission_and_native_flags_do_not_need_english_templates(self):
        names = loc.OfficialNames({"entries": {
            "task_title,p": {"domain": "other", "english": "", "chinese": "前往~mission(Location|Address)获取~mission(Objects)"},
            "cargo": {"domain": "other", "english": "", "chinese": "燃料罐"},
        }})
        mission = {"title": "Get fuel at [LOCATION]", "titleKey": "task_title", "titleTokens": {"Objects": "@cargo"}}
        self.assertEqual(names.resolve_mission_title(mission)[0], "前往[地点]获取燃料罐")
        self.assertIsNone(names.resolve_mission_title({**mission, "title": "Get fuel"}))
        self.assertIsNone(names.resolve_mission_title({**mission, "titleTokens": {}}))

    def test_native_source_only_and_chinese_continuity(self):
        raw = ("Frontend_PU_Version,P=5.0\n" + "\n".join(
            f"item_name_{i}=物品" if i < 7000 else f"other_{i}=文本" for i in range(70000))).encode()
        with (patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}),
              patch.object(loc, "read_github_source", return_value=(raw, {})),
              patch.object(loc, "load_snapshot", return_value={}),
              patch.object(loc, "fetch_bytes", side_effect=AssertionError("unexpected external request"))):
            snapshot, changed = loc.refresh_snapshot("5.0.0-live.1")
        self.assertTrue(changed)
        self.assertEqual(loc.OfficialNames(snapshot).product({"name": "Item", "tag": "BP_CRAFT_1"})[0], "物品")
        self.assertEqual(loc.clean_label("RN-7s\\n[流速氢1.65量子0.91 | 血量9000]", "RN-7s", group="item"), "RN-7s")
        old = {"records": [{"id": "abc", "name": "Item", "zh": {"name": "物品"}}]}
        with self.assertRaisesRegex(RuntimeError, "lost Chinese"):
            loc.validate_name_continuity({"records": [{"id": "abc", "name": "Item"}]}, old)

    def test_p_flag_is_optional_but_unknown_flags_are_not_aliases(self):
        raw = b"Frontend_PU_Version,P=5.0\nitem_name_a,P=A\nitem_name_b=B\nkey,X=unknown"
        data = loc.parse_ini(raw)
        self.assertEqual(loc.keyed_value(data, "frontend_pu_version"), "5.0")
        self.assertEqual(loc.keyed_value(data, "item_name_a"), "A")
        self.assertEqual(loc.keyed_value(data, "item_name_b,p"), "B")
        self.assertFalse(loc.keyed_value(data, "key"))
        with self.assertRaisesRegex(RuntimeError, "conflicting"):
            loc.parse_ini(raw + b"\nitem_name_b,P=other")

    def test_pending_translation_cannot_copy_gameplay_or_renamed_products(self):
        old = {"records": [{"id": "a", "name": "A", "zh": {"name": "甲", "nameSource": "nas-official-key"},
                            "stats": {"size": 1}}, {"id": "b", "name": "B", "zh": {"name": "乙"}}]}
        new = {"records": [{"id": "a", "name": "A", "stats": {"size": 2}},
                           {"id": "b", "name": "C"}, {"id": "c", "name": "A"}]}
        loc.apply_fallback_names(new, old)
        self.assertEqual([r["zh"]["name"] for r in new["records"]], ["甲", "C", "A"])
        self.assertEqual(new["records"][0]["stats"], {"size": 2})
        self.assertNotIn("nasOfficial", new.get("localization", {}))

    def source(self):
        raw = b"Frontend_PU_Version=4.10: Test\nitem_name_test=Test\n"
        return raw, {"schemaVersion": 1, "sourcePath": loc.NAS_PATH,
                     "sha256": hashlib.sha256(raw).hexdigest(), "byteLength": len(raw),
                     "versionLabel": "4.10: Test", "versionPrecision": "major-minor-only"}

    def test_github_reads_two_files_from_one_immutable_commit(self):
        raw, manifest = self.source()
        commit = "a" * 40
        with patch.object(loc, "fetch_bytes", side_effect=[json.dumps({"object": {"sha": commit}}).encode(),
                          json.dumps(manifest).encode(), gzip.compress(raw)]) as fetch:
            result, meta = loc.read_github_source("4.10.1-live.12660092")
        self.assertEqual(result, raw)
        self.assertEqual(meta["inputCommit"], commit)
        self.assertTrue(all(f"/{commit}/" in call.args[0] for call in fetch.call_args_list[1:]))

    def test_github_rejects_bad_hash_length_schema_and_version(self):
        raw, manifest = self.source()
        for field, value in (("sha256", "0" * 64), ("byteLength", len(raw) + 1),
                             ("schemaVersion", 2), ("versionLabel", "4.11: Test"),
                             ("sourcePath", "/other/file")):
            with self.subTest(field=field):
                invalid = {**manifest, field: value}
                with patch.object(loc, "fetch_bytes", side_effect=[json.dumps({"object": {"sha": "a" * 40}}).encode(),
                                  json.dumps(invalid).encode(), gzip.compress(raw)]):
                    with self.assertRaises(RuntimeError):
                        loc.read_github_source("4.10.1-live.12660092")

    def test_github_accepts_official_alpha_label_without_rewriting_source(self):
        raw, manifest = self.source()
        raw = raw.replace(b"4.10: Test", "Alpha 4.10：奥里森之围".encode())
        manifest.update(sha256=hashlib.sha256(raw).hexdigest(), byteLength=len(raw),
                        versionLabel="Alpha 4.10：奥里森之围")
        with patch.object(loc, "fetch_bytes", side_effect=[json.dumps({"object": {"sha": "a" * 40}}).encode(),
                          json.dumps(manifest).encode(), gzip.compress(raw)]):
            result, _ = loc.read_github_source("4.10.1-live.12660092")
        self.assertEqual(result, raw)
        self.assertEqual(loc.series(manifest["versionLabel"]), "4.10")
        for invalid in ("Alpha", "Alpha 4", "Unknown 4.10", "Alpha 4.x"):
            with self.assertRaises(RuntimeError):
                loc.series(invalid)

    def test_manifest_label_must_equal_ini_label(self):
        raw, manifest = self.source()
        manifest["versionLabel"] = "4.10: Other"
        with patch.object(loc, "fetch_bytes", side_effect=[json.dumps({"object": {"sha": "a" * 40}}).encode(),
                          json.dumps(manifest).encode(), gzip.compress(raw)]):
            with self.assertRaisesRegex(RuntimeError, "differs"):
                loc.read_github_source("4.10.1-live.12660092")

    def test_ini_keeps_flags_and_embedded_equals_and_rejects_conflicts(self):
        self.assertEqual(loc.parse_ini(b"\xef\xbb\xbfKey,P=a=b\n"), {"key,p": "a=b"})
        with self.assertRaisesRegex(RuntimeError, "conflicting"):
            loc.parse_ini(b"KEY=A\nkey=B")

    def test_clean_label_only_strips_exact_english_suffix(self):
        self.assertEqual(loc.clean_label("波射石Borase", "Borase"), "波射石")
        self.assertEqual(loc.clean_label("赫 L1 绿色林地站\\nHUR-L1 Green Glade Station", "HUR-L1 Green Glade Station"), "赫 L1 绿色林地站")
        self.assertEqual(loc.clean_label("FR-66", "FR-66"), "FR-66")
        self.assertEqual(loc.clean_label("=错误", "Test"), "")
        self.assertEqual(loc.clean_label("目标<EM4>[蓝图]</EM4>", "Target"), "目标[蓝图]")

    def test_bilingual_labels_choose_chinese_in_either_order(self):
        for text in ("Borase\\n波射石", "波射石\\nBorase", "Borase\n波射石"):
            with self.subTest(text=text):
                self.assertEqual(loc.clean_label(text, "Borase"), "波射石")
        self.assertEqual(loc.clean_label("Agricium\\n艾格瑞金属", "Agricium"), "艾格瑞金属")
        self.assertEqual(loc.clean_label("Fixed Mav Thruster\\n联合式机动推进器", "Fixed Mav Thruster"), "联合式机动推进器")
        self.assertEqual(loc.clean_label("Pyro [派罗]", "Pyro"), "派罗")
        self.assertEqual(loc.clean_label("Delamar\\n德拉玛(Delamar)", "Delamar"), "德拉玛")
        self.assertEqual(loc.clean_label("<EM4>Borase</EM4>\\n<EM4>波射石</EM4>", "Borase"), "波射石")

    def test_bilingual_labels_keep_models_and_skip_untranslated_duplicates(self):
        self.assertEqual(loc.clean_label("Constellation Mk IV Nightbreak Livery\\n星座 Mk IV 夜影涂装", "Constellation Mk IV Nightbreak Livery"), "星座 Mk IV 夜影涂装")
        self.assertEqual(loc.clean_label("柳叶刀MH1 采矿激光器", "Lancet MH1 Mining Laser"), "柳叶刀MH1 采矿激光器")
        self.assertEqual(loc.clean_label("蓝三角股份有限公司", "Blue Triangle Inc."), "蓝三角股份有限公司")
        self.assertEqual(loc.clean_label("FR-66 [FR-66]", "FR-66"), "FR-66")
        self.assertEqual(loc.clean_label("Monolith Armor Core\\nMonolith Armor Core", "Monolith Armor Core"), "")
        self.assertEqual(loc.clean_label("DCSR2\\nDCSR2", "DCSR2"), "")
        self.assertEqual(loc.clean_label("<-=MISSING=->\\n<-=MISSING=->", "Missing"), "")

    def test_ambiguous_labels_are_not_guessed_and_stable_keys_win(self):
        names = loc.OfficialNames({"entries": {
            "manufacturer_namea": {"english": "A", "chinese": "甲", "domain": "manufacturer"},
            "manufacturer_nameb": {"english": "A", "chinese": "乙", "domain": "manufacturer"},
        }})
        self.assertIsNone(names.resolve("A", "manufacturer"))
        self.assertEqual(names.resolve("A", "manufacturer", "manufacturer_NameA"), ("甲", "manufacturer_namea"))
        self.assertIsNone(names.resolve("Aa", "manufacturer"))

    def test_component_specs_are_not_names_and_models_are_preserved(self):
        for english, annotation in (("VK-00", "[量子 S1 军用 A]"),
                                    ("FR-66", "[护盾 S1 军用 A]"),
                                    ("JS-300", "[发电 S1 军用 A]"),
                                    ("SNS-R6", "[雷达 S1 竞赛 C]")):
            for text in (f"{english}\\n{annotation}", f"{annotation}\\n{english}",
                         f"{english}\n{annotation}"):
                with self.subTest(text=text):
                    self.assertEqual(loc.clean_label(text, english, group="item"), english)
        self.assertEqual(loc.clean_label("[量子 S1 军用 A]", "VK-00", group="item"), "")
        self.assertEqual(loc.clean_label("[-30%抗性|+20%绿区速度]\\n霍夫斯泰德",
                                        "Hofstede", group="item"), "霍夫斯泰德")

    def test_item_short_english_tail_is_removed_without_losing_model_tokens(self):
        examples = (("霍夫斯泰德-S1 型采矿激光器Hofstede-S1", "Hofstede-S1 Mining Laser", "霍夫斯泰德-S1 型采矿激光器"),
                    ("克莱恩-S2 型采矿激光器Klein-S2", "Klein-S2 Mining Laser", "克莱恩-S2 型采矿激光器"),
                    ("柳叶刀 MH1 型采矿激光器Lancet MH1", "Lancet MH1 Mining Laser", "柳叶刀 MH1 型采矿激光器"),
                    ("劳森采矿激光器Lawson", "Lawson Mining Laser", "劳森采矿激光器"),
                    ("S00 霍夫斯泰德Hofstede", "S00 Hofstede", "S00 霍夫斯泰德"),
                    ("5CA 阿库拉Akura", "5CA 'Akura'", "5CA 阿库拉"),
                    ("净采 模组Clearcut", "Clearcut Module", "净采 模组"),
                    ("狐火Foxfire", "FoxFire", "狐火"),
                    ("低温之星SL CryoStarSL", "Cryo-Star SL", "低温之星SL"),
                    ("离子奔涌Pro IonSurgePro", "IonSurge Pro", "离子奔涌Pro"))
        for text, english, expected in examples:
            with self.subTest(english=english):
                self.assertEqual(loc.clean_label(text, english, group="item"), expected)

    def test_item_cleaning_preserves_legitimate_mixed_names_and_unknown_suffixes(self):
        for text, english in (("德尔塔Max", "DeltaMax"), ("寒霜之星EX", "Frost-Star EX"),
                              ("四相电池MT", "QuadraCell MT"), ("星座 Mk IV 夜影涂装", "Constellation Mk IV Nightbreak Livery"),
                              ("[截面]火花 I-G", "Spark I-G"), ("劳森采矿激光器LawsonOther", "Lawson Mining Laser"),
                              ("劳森采矿激光器SuperLawson", "Lawson Mining Laser"), ("狐火SuperFoxFire", "FoxFire")):
            with self.subTest(text=text):
                self.assertEqual(loc.clean_label(text, english, group="item"), text)
        self.assertEqual(loc.clean_label("目标[蓝图]", "Target", group="other"), "目标[蓝图]")
        self.assertEqual(loc.clean_label("阿尔法 Alpha", "Alph", group="item"), "阿尔法 Alpha")

    def test_build_snapshot_uses_item_context_and_preserves_flagged_keys(self):
        entries = {"frontend_pu_version": "4.10.2"}
        for i in range(70000):
            key = f"item_name_{i}" if i < 7000 else f"other_{i}"
            entries[key] = "物品"
        entries["item_name_qdrv,p"] = "VK-00\\n[量子 S1 军用 A]"
        entries["item_mining_laser"] = "劳森采矿激光器Lawson\\n[+30%不稳定|-40%抗性]"
        with patch.object(loc, "parse_ini", return_value=entries):
            result = loc.build_snapshot(b"fixture", "4.10.2-live.12881860")
        self.assertEqual(result["entries"]["item_name_qdrv,p"]["chinese"], "VK-00")
        names = loc.OfficialNames(result)
        self.assertEqual(names.product({"name": "Lawson Mining Laser"}), ("劳森采矿激光器", "item_mining_laser"))
        loc.validate_snapshot(result, "4.10.2-live.12881860")

    def test_item_cleaning_never_removes_the_only_variant_identifier(self):
        for text, english in (("柳叶刀Lancet MH2", "Lancet MH2 Mining Laser"),
                              ("螺旋Helix II", "Helix II Mining Laser"),
                              ("低温之星CryoStarSL", "Cryo-Star SL"),
                              ("离子奔涌IonSurgePro", "IonSurge Pro"),
                              ("柳叶刀(Lancet MH2 Mining Laser)", "Lancet MH2 Mining Laser")):
            with self.subTest(text=text):
                self.assertEqual(loc.clean_label(text, english, group="item"), text)

    def test_snapshot_rejects_specification_only_item_names_even_with_valid_hash(self):
        entries = {f"item_name_{i}": {"english": f"Item {i}", "chinese": "物品", "domain": "item"}
                   for i in range(7000)}
        entries["item_name_0"]["chinese"] = "[量子 S1 军用 A]"
        payload = {"entries": entries, "metadata": {"series": "4.10", "sourceSha256": "a" * 64,
                                                   "entriesSha256": loc.entries_hash(entries)}}
        with self.assertRaisesRegex(RuntimeError, "specification"):
            loc.validate_snapshot(payload, "4.10.2-live.12881860")

    def test_slot_domain_does_not_confuse_generic_core_names(self):
        self.assertEqual(loc.domain("crafting_ui_slotname_core,P"), "slot")
        names = loc.OfficialNames({"entries": {
            "crafting_ui_slotname_core,p": {"english": "Core", "chinese": "核心", "domain": "slot"},
            "unrelated": {"english": "Core", "chinese": "其他", "domain": "other"},
        }})
        self.assertEqual(names.resolve("Core", "slot")[0], "核心")

    def test_item_full_name_does_not_conflict_with_short_or_vehicle_name(self):
        names = loc.OfficialNames({"entries": {
            "item_name_test": {"english": "Guardian", "chinese": "守卫", "domain": loc.domain("item_name_test")},
            "item_name_test_short": {"english": "Guardian", "chinese": "短名称", "domain": loc.domain("item_name_test_short")},
            "vehicle_name_test": {"english": "Guardian", "chinese": "守护者", "domain": loc.domain("vehicle_name_test")},
        }})
        self.assertEqual(names.resolve("Guardian", "item"), ("守卫", "item_name_test"))

    def test_planet_domain_does_not_confuse_company_name(self):
        self.assertEqual(loc.domain("Stanton3"), "location")
        self.assertEqual(loc.domain("manufacturer_NameARCC"), "manufacturer")

    def test_mineral_translation_preserves_signal_numbers(self):
        payload = {"materials": {"Borase": {"nameZh": "旧名", "locations": {"moons": [
            {"en": "Adir", "zh": "旧名", "signal": {"base": 3000, "values": [3000, 6000]}}
        ]}}}}
        signal = copy.deepcopy(payload["materials"]["Borase"]["locations"]["moons"][0]["signal"])
        loc.OfficialNames({"entries": {
            "items_commodities_borase": {"english": "Borase", "chinese": "波射石", "domain": "material"},
        }}).apply_minerals(payload)
        self.assertEqual(payload["materials"]["Borase"]["nameZh"], "波射石")
        self.assertEqual(payload["materials"]["Borase"]["locations"]["moons"][0]["signal"], signal)

    def test_ci_source_failure_cannot_silently_reuse_old_snapshot(self):
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), patch.object(loc, "load_snapshot", return_value={}), \
                patch.object(loc, "read_github_source", side_effect=RuntimeError("unavailable")), \
                patch.object(loc.subprocess, "run") as ssh:
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                loc.refresh_snapshot("4.10.1-live.12660092")
            ssh.assert_not_called()

    def test_unchanged_source_preserves_snapshot_without_bridge_fetch(self):
        raw, manifest = self.source()
        current = {"metadata": {"sourceSha256": manifest["sha256"], "importedAt": "unchanged", "adapterVersion": loc.ADAPTER_VERSION}}
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), patch.object(loc, "load_snapshot", return_value=current), \
                patch.object(loc, "read_github_source", return_value=(raw, {})), \
                patch.object(loc, "validate_snapshot"), patch.object(loc, "fetch_bytes") as fetch:
            snapshot, changed = loc.refresh_snapshot("4.10.1-live.12660092")
            self.assertIs(snapshot, current)
            self.assertFalse(changed)
            fetch.assert_not_called()

    def test_corrupt_snapshot_with_the_same_source_hash_is_rebuilt(self):
        raw, manifest = self.source()
        current = {"metadata": {"sourceSha256": manifest["sha256"], "adapterVersion": loc.ADAPTER_VERSION},
                   "entries": {"damaged": {"chinese": "坏条目"}}}
        candidate = {"metadata": {"sourceSha256": manifest["sha256"]}, "entries": {}}
        with (patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}),
              patch.object(loc, "load_snapshot", return_value=current),
              patch.object(loc, "read_github_source", return_value=(raw, {})),
              patch.object(loc, "fetch_bytes", side_effect=AssertionError("unexpected external request")),
              patch.object(loc, "build_snapshot", return_value=candidate),
              patch.object(loc, "validate_snapshot", side_effect=[RuntimeError("invalid cached entries"), None]) as validate):
            result, changed = loc.refresh_snapshot("4.10.2-live.12881860")
        self.assertTrue(changed)
        self.assertIs(result, candidate)
        self.assertEqual([call.args[0] for call in validate.call_args_list], [current, candidate])

    def test_new_source_or_adapter_revision_rebuilds_snapshot(self):
        raw, manifest = self.source()
        for source_hash, adapter in (("0" * 64, loc.ADAPTER_VERSION),
                                     (manifest["sha256"], loc.ADAPTER_VERSION - 1)):
            with self.subTest(source_hash=source_hash, adapter=adapter):
                current = {"metadata": {"sourceSha256": source_hash, "adapterVersion": adapter}}
                candidate = {"metadata": {}}
                with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), \
                        patch.object(loc, "load_snapshot", return_value=current), \
                        patch.object(loc, "read_github_source", return_value=(raw, {"inputCommit": "a" * 40})), \
                        patch.object(loc, "fetch_bytes", side_effect=AssertionError("unexpected external request")), \
                        patch.object(loc, "build_snapshot", return_value=candidate) as build, \
                        patch.object(loc, "validate_snapshot"):
                    result, changed = loc.refresh_snapshot("4.10.2-live.12881860")
                self.assertTrue(changed)
                self.assertIs(result, candidate)
                self.assertEqual(result["metadata"]["inputCommit"], "a" * 40)
                build.assert_called_once()

    def test_enhanced_fully_chinese_enhanced_round_trip_uses_current_hash_only(self):
        enhanced = "Frontend_PU_Version=4.10: Test\nitems_commodities_borase=波射石Borase\n".encode()
        fully_chinese = "Frontend_PU_Version=Alpha 4.10: Test\nitems_commodities_borase=波射石\n".encode()
        current = {}

        def build(raw, version):
            return {"metadata": {"adapterVersion": loc.ADAPTER_VERSION,
                                 "sourceSha256": hashlib.sha256(raw).hexdigest(),
                                 "importedAt": "preserved"},
                    "entries": {"items_commodities_borase": {"chinese": loc.clean_label(
                        loc.parse_ini(raw)["items_commodities_borase"], "Borase")}}}

        for raw in (enhanced, fully_chinese, enhanced):
            with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), \
                    patch.object(loc, "load_snapshot", return_value=current), \
                    patch.object(loc, "read_github_source", return_value=(raw, {})), \
                    patch.object(loc, "fetch_bytes", side_effect=AssertionError("unexpected external request")), \
                    patch.object(loc, "build_snapshot", side_effect=build), \
                    patch.object(loc, "validate_snapshot"):
                current, changed = loc.refresh_snapshot("4.10.2-live.12881860")
            self.assertTrue(changed)
            self.assertEqual(current["entries"]["items_commodities_borase"]["chinese"], "波射石")
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), \
                patch.object(loc, "load_snapshot", return_value=current), \
                patch.object(loc, "read_github_source", return_value=(enhanced, {"sourceUpdatedAt": "new-mtime"})), \
                patch.object(loc, "validate_snapshot"), patch.object(loc, "fetch_bytes") as fetch:
            unchanged, changed = loc.refresh_snapshot("4.10.2-live.12881860")
        self.assertFalse(changed)
        self.assertIs(unchanged, current)
        self.assertEqual(unchanged["metadata"]["importedAt"], "preserved")
        fetch.assert_not_called()

    def test_source_policy_accepts_chinese_packs_and_rejects_english_first_bilingual(self):
        labels = {f"item_name_test_{i}": f"Item {i}" for i in range(150)}
        for template in ("物品{index}", "物品{index}Item {index}", "物品{index}\\nItem {index}"):
            chinese = {key: template.format(index=i) for i, key in enumerate(labels)}
            result = loc.validate_chinese_source(chinese, labels)
            self.assertEqual(result["englishFirstBilingualCount"], 0)
        bilingual = {key: f"{english}\\n物品" for key, english in labels.items()}
        with self.assertRaisesRegex(RuntimeError, "not a permitted"):
            loc.validate_chinese_source(bilingual, labels)
        # English model names with Chinese metadata are not bilingual translations.
        metadata_only = {key: f"{english}\\n[量子 S1 军用 A]" for key, english in labels.items()}
        self.assertEqual(loc.validate_chinese_source(metadata_only, labels)["chineseNameCount"], 0)

    def test_snapshot_hash_and_series_must_be_valid(self):
        entries = {f"item_name_{i}": {"english": f"Item {i}", "chinese": "物品", "domain": "item"} for i in range(7000)}
        payload = {"entries": entries, "metadata": {"series": "4.10", "sourceSha256": "a" * 64, "entriesSha256": loc.entries_hash(entries)}}
        loc.validate_snapshot(payload, "4.10.1-live.1")
        with self.assertRaises(RuntimeError):
            loc.validate_snapshot(payload, "4.11.0-live.1")
        payload["entries"]["item_name_0"]["chinese"] = "坏数据"
        with self.assertRaises(RuntimeError):
            loc.validate_snapshot(payload, "4.10.1-live.1")

    def test_frontend_does_not_override_verified_material_name(self):
        app = (Path(__file__).resolve().parents[1] / "assets/app.js").read_text()
        self.assertIn('item.nameZh || flowcldMaterialLabels[item.name]', app)
        self.assertIn('info?.nameZh || flowcldMaterialLabels[name]', app)


if __name__ == "__main__":
    unittest.main()
