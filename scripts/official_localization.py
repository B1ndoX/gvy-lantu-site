"""NAS localization support for the existing refresh pipeline; no standalone CLI."""

from __future__ import annotations

import gzip
import io
import hashlib
import json
import os
import re
import shlex
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "data/official-localization/localization/starcitizen/nas-keyed-names.json"
NAS_PATH = "/volume1/docker/starcitizen-shared-input/localization/data/localization/chinese_(simplified)/global.ini"
# This export is an English localization-key bridge, never a source of gameplay stats.
LABEL_COMMIT = "f45ee0159780acc67578ac0b006a6d37aade6884"
LABEL_VERSION = "4.10.0-LIVE.12519617"
LABEL_URL = f"https://raw.githubusercontent.com/StarCitizenWiki/scunpacked-data/{LABEL_COMMIT}/labels.json"
SOURCE_REPO = "B1ndoX/gvy-lantu-site"
SOURCE_BRANCH = "nas-localization"
MAX_SOURCE_BYTES = 20 * 1024 * 1024
ADAPTER_VERSION = 6
SOURCE_POLICY = "nas-chinese-only-v1"
MISSION_TOKEN = re.compile(r"~mission\(([^()\r\n]+)\)", re.IGNORECASE)
MISSION_PLACEHOLDERS = {"LOCATION": "地点", "TARGET": "目标", "SHIP": "飞船", "OBJECTS": "目标物体", "CLAIM": "编号"}


def fetch_bytes(url: str, limit: int = MAX_SOURCE_BYTES) -> bytes:
    headers = {"User-Agent": "GVY Lantu Site/1.0"}
    if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as response:
                value = response.read(limit + 1)
            if len(value) > limit:
                raise ValueError("localization download exceeds size limit")
            return value
        except (OSError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


class LocalizationPending(RuntimeError):
    """A language source has not caught up with the gameplay series."""


def read_github_source(version: str) -> tuple[bytes, dict]:
    ref = json.loads(fetch_bytes(f"https://api.github.com/repos/{SOURCE_REPO}/git/ref/heads/{SOURCE_BRANCH}"))
    commit = (ref.get("object") or {}).get("sha", "")
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise RuntimeError("NAS source branch has no immutable commit SHA")
    base = f"https://raw.githubusercontent.com/{SOURCE_REPO}/{commit}"
    manifest = json.loads(fetch_bytes(f"{base}/source.json"))
    if (manifest.get("schemaVersion") != 1 or manifest.get("sourcePath") != NAS_PATH
            or manifest.get("versionPrecision") != "major-minor-only"
            or not re.fullmatch(r"[a-f0-9]{64}", str(manifest.get("sha256", "")))
            or type(manifest.get("byteLength")) is not int
            or not 0 < manifest["byteLength"] <= MAX_SOURCE_BYTES):
        raise RuntimeError("invalid NAS source manifest")
    if series(manifest.get("versionLabel", "")) != series(version):
        raise LocalizationPending("NAS source manifest series does not match selected LIVE")
    with gzip.GzipFile(fileobj=io.BytesIO(fetch_bytes(f"{base}/global.ini.gz"))) as stream:
        raw = stream.read(MAX_SOURCE_BYTES + 1)
    if len(raw) != manifest["byteLength"] or hashlib.sha256(raw).hexdigest() != manifest["sha256"]:
        raise RuntimeError("NAS source byte length or SHA256 mismatch; keeping verified cache")
    if keyed_value(parse_ini(raw), "frontend_pu_version") != manifest["versionLabel"]:
        raise RuntimeError("NAS source version label differs from manifest")
    print(f"NAS input verified at {commit}: {manifest['sha256']}")
    return raw, {"inputCommit": commit, "sourceUpdatedAt": manifest.get("sourceUpdatedAt", "")}


def series(version: str) -> str:
    match = re.match(r"(?:Alpha\s+)?(\d+\.\d+)(?:\D|$)", version, flags=re.IGNORECASE)
    if not match:
        raise RuntimeError(f"localization version is not identifiable: {version}")
    return match[1]


def keyed_value(entries: dict, key: str):
    base = key.casefold().removesuffix(",p")
    return entries.get(key.casefold(), entries.get(base, entries.get(base + ",p", "")))


def parse_ini(raw: bytes) -> dict[str, str]:
    entries = {}
    for line in raw.decode("utf-8-sig").splitlines():
        if not line or line.startswith((";", "#")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().casefold()
        base = key.removesuffix(",p")
        if any(k in entries and entries[k] != value.strip() for k in (base, base + ",p")):
            raise RuntimeError(f"conflicting localization key: {key}")
        entries[key] = value.strip()
    return entries


def is_item_annotation(text: str) -> bool:
    match = re.fullmatch(r"[\[\u3010]([^\]\u3011]+)[\]\u3011]", text)
    if not match:
        return False
    content = match[1]
    return bool(re.search(r"\bS\d+\b.*\s[A-D]$", content, flags=re.IGNORECASE)
                or ("|" in content and re.search(r"[%\uff05]", content)))


def item_name_aliases(english: str) -> list[str]:
    aliases = [english]
    for suffix in (" Mining Laser", " Module"):
        if english.endswith(suffix):
            aliases.append(english[:-len(suffix)])
    if match := re.fullmatch(r"S\d+\s+(.+)", english):
        aliases.append(match[1])
    if match := re.fullmatch(r".+\s['\"]([^'\"]+)['\"]", english):
        aliases.append(match[1])
    return sorted(set(aliases), key=len, reverse=True)


def preserves_item_codes(before: str, alias: str, *, variants: bool = False) -> bool:
    tokens = re.findall(r"[A-Za-z0-9]+", alias)
    codes = [token for token in tokens if any(character.isdigit() for character in token)
             or re.fullmatch(r"I{1,3}|IV|VI{0,3}|IX|X", token)
             or (variants and token in ("SL", "EX", "XL", "MHV", "MT", "MX", "Pro", "Max"))]
    return all(re.search(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])", before,
                         flags=re.IGNORECASE) for code in codes)


def clean_label(text: str, english: str, *, group: str = "other") -> str:
    lines = [re.sub(r"</?EM\d+>", "", line, flags=re.IGNORECASE).strip()
             for line in (text or "").replace("\\n", "\n").splitlines()]
    lines = [line for line in lines if line and not line.startswith(("[PH]", "(PH)", "<-=", "=", "@"))]
    if group == "item":
        lines = [line for line in lines if not is_item_annotation(line)]
    chinese_lines = [line for line in lines if re.search(r"[\u3400-\u9fff]", line)]
    if not chinese_lines:
        # Keep single official model/brand labels, not untranslated bilingual duplicates.
        if len(lines) != 1:
            return ""
        text = lines[0]
        if any(text == f"{english} {opening}{english}{closing}"
               for opening, closing in (("[", "]"), ("(", ")"), ("（", "）"))):
            return english
        return text
    text = chinese_lines[0]
    for opening, closing in (("[", "]"), ("(", ")"), ("（", "）")):
        if text.startswith(english) and text.endswith(closing):
            remainder = text[len(english):].strip()
            if remainder.startswith(opening):
                return remainder[len(opening):-len(closing)].strip()
    # Strip only an exact English label; retain mixed-language model and brand tokens.
    for suffix in (f"({english})", f"（{english}）", f"[{english}]", english):
        if suffix and text.endswith(suffix):
            before = text[:-len(suffix)]
            if group == "item" and suffix == english and re.search(r"[A-Za-z0-9_]$", before):
                continue
            if group == "item" and not preserves_item_codes(before, english):
                continue
            text = text[:-len(suffix)].strip()
            break
    if group == "item":
        # Match the same verified name/model, allowing only case and separators to differ.
        for alias in item_name_aliases(english):
            if not re.fullmatch(r"[A-Za-z0-9 -]+", alias):
                continue
            pattern = r"[ -]*".join(re.escape(token) for token in re.split(r"[ -]+", alias))
            match = re.search(rf"(?<![A-Za-z0-9_])(?:\({pattern}\)|\uff08{pattern}\uff09|\[{pattern}\]|{pattern})$",
                              text, flags=re.IGNORECASE)
            if (match and re.search(r"[\u3400-\u9fff]", text[:match.start()])
                    and preserves_item_codes(text[:match.start()], alias, variants=True)):
                text = text[:match.start()].strip()
                break
    if group == "material" and english == "Corundum" and text == "刚玉Corundom":
        text = "刚玉"
    return text


def domain(key: str) -> str:
    key = key.casefold().removesuffix(",p")
    if key.startswith("items_commodities_"):
        return "material"
    if key.startswith("manufacturer_name"):
        return "manufacturer"
    if key.startswith(("item_name", "item_mining_")) or (key.startswith("nozzle_") and key.endswith("_name")):
        return "item"
    if key.startswith("vehicle_name"):
        return "vehicle"
    if key.startswith("crafting_ui_slotname_"):
        return "slot"
    if key.startswith("statname_gpp_"):
        return "property"
    if key.startswith("rr_") or re.match(r"^(stanton|pyro|nyx)(\d|$|_?star$)", key) or key == "delamar":
        return "location"
    return "other"


def entries_hash(entries: dict) -> str:
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def validate_chinese_source(chinese: dict, labels: dict) -> dict[str, int]:
    named = english_first = 0
    for key, english in labels.items():
        key = key.lstrip("\ufeff").casefold()
        if (domain(key) == "other" or "desc" in key or not isinstance(english, str)
                or not english.strip() or len(english) > 160 or "\n" in english or "\\n" in english):
            continue
        lines = [re.sub(r"</?EM\d+>", "", line, flags=re.IGNORECASE).strip()
                 for line in keyed_value(chinese, key).replace("\\n", "\n").splitlines()]
        lines = [line for line in lines if line and not is_item_annotation(line)]
        if not lines or not any(re.search(r"[\u3400-\u9fff]", line) for line in lines):
            continue
        named += 1
        if len(lines) > 1 and lines[0] == english.strip():
            english_first += 1
    if english_first >= 100 and english_first * 2 >= named:
        raise RuntimeError("English-first bilingual localization is not a permitted NAS Chinese source; keeping verified cache")
    return {"chineseNameCount": named, "englishFirstBilingualCount": english_first}


def build_snapshot(raw: bytes, labels: dict, version: str, *, label_commit: str = LABEL_COMMIT, label_version: str = LABEL_VERSION) -> dict:
    chinese = parse_ini(raw)
    declared = keyed_value(chinese, "frontend_pu_version")
    if series(declared) != series(version) or series(label_version) != series(version):
        raise RuntimeError("NAS/English-key bridge series does not match the selected LIVE; no files replaced")
    if len(chinese) < 70000:
        raise RuntimeError("NAS localization coverage is unexpectedly low")
    source_format = validate_chinese_source(chinese, labels)
    entries = {}
    for key, english in labels.items():
        key = key.lstrip("\ufeff").casefold()
        if not isinstance(english, str) or not english.strip() or len(english) > 160:
            continue
        if "\n" in english or "\\n" in english or "desc" in key:
            continue
        group = domain(key)
        translated = clean_label(keyed_value(chinese, key), english.strip(), group=group)
        if translated:
            entries[key] = {"english": english.strip(), "chinese": translated, "domain": group}
    if sum(entry["domain"] == "item" for entry in entries.values()) < 7000:
        raise RuntimeError("NAS keyed item coverage is unexpectedly low")
    return {"metadata": {
        "adapterVersion": ADAPTER_VERSION,
        "sourcePolicy": SOURCE_POLICY,
        "sourceFormatCounts": source_format,
        "sourcePath": NAS_PATH,
        "sourceSha256": hashlib.sha256(raw).hexdigest(),
        "sourceVersionLabel": declared,
        "versionPrecision": "major-minor-only",
        "series": series(declared),
        "englishKeyCommit": label_commit,
        "englishKeyVersion": label_version,
        "englishKeyUrl": f"https://raw.githubusercontent.com/StarCitizenWiki/scunpacked-data/{label_commit}/labels.json",
        "exactBuildVerified": False,
        "entryCount": len(chinese),
        "keyedEntryCount": len(entries),
        "entriesSha256": entries_hash(entries),
        "importedAt": datetime.now(timezone.utc).isoformat(),
    }, "entries": entries}


def validate_snapshot(snapshot: dict, version: str) -> None:
    metadata = snapshot.get("metadata") or {}
    entries = snapshot.get("entries") or {}
    if not isinstance(metadata, dict) or not isinstance(entries, dict):
        raise RuntimeError("invalid NAS snapshot structure")
    if metadata.get("series") != series(version):
        raise RuntimeError("verified NAS localization snapshot does not match the LIVE series; sync from NAS locally")
    if not re.fullmatch(r"[a-f0-9]{64}", str(metadata.get("sourceSha256", ""))):
        raise RuntimeError("NAS snapshot has no verified source hash")
    if len(entries) < 7000 or entries_hash(entries) != metadata.get("entriesSha256"):
        raise RuntimeError("NAS snapshot entries are incomplete or their hash is invalid")
    if any(not isinstance(entry, dict) for entry in entries.values()):
        raise RuntimeError("invalid NAS snapshot entry")
    if any(entry.get("domain") == "item" and is_item_annotation(str(entry.get("chinese", "")))
           for entry in entries.values()):
        raise RuntimeError("NAS item name contains only a component specification or modifier annotation")
    if metadata.get("adapterVersion") == ADAPTER_VERSION and metadata.get("sourcePolicy") != SOURCE_POLICY:
        raise RuntimeError("NAS snapshot has not passed the current Chinese-source policy")


def load_snapshot(path: Path = SNAPSHOT) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def refresh_snapshot(version: str) -> tuple[dict, bool]:
    try:
        current = load_snapshot()
    except ValueError:
        current = {}
    current_metadata = current.get("metadata") if isinstance(current, dict) else None
    if os.environ.get("GITHUB_ACTIONS") == "true":
        raw, provenance = read_github_source(version)
    else:
        command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "nas"]
        raw = subprocess.run([*command, f"cat {shlex.quote(NAS_PATH)}"], check=True, capture_output=True, timeout=60).stdout
        remote_hash = subprocess.run(
            [*command, f"sha256sum {shlex.quote(NAS_PATH)}"], check=True, capture_output=True, timeout=30,
        ).stdout.decode().split()[0]
        if remote_hash != hashlib.sha256(raw).hexdigest():
            raise RuntimeError("NAS localization changed during read; retry without replacing files")
        provenance = {}
    if series(keyed_value(parse_ini(raw), "frontend_pu_version")) != series(version):
        raise LocalizationPending("Chinese localization is not on the selected LIVE series")
    source_hash = hashlib.sha256(raw).hexdigest()
    if (isinstance(current_metadata, dict) and source_hash == current_metadata.get("sourceSha256")
            and current_metadata.get("adapterVersion") == ADAPTER_VERSION):
        try:
            validate_snapshot(current, version)
        except RuntimeError:
            print("Local NAS localization snapshot failed validation; rebuilding from verified input")
        else:
            print(f"NAS localization unchanged: {source_hash}; retaining snapshot timestamp")
            return current, False
    from enrich_quality_stats import COMMIT_URL, source_sha_from_commit, source_version_from_commit
    bridge = json.loads(fetch_bytes(COMMIT_URL))
    label_commit = source_sha_from_commit(bridge)
    label_version = source_version_from_commit(bridge)
    if series(label_version) != series(version):
        raise LocalizationPending("English localization-key bridge series does not match selected LIVE")
    labels = json.loads(fetch_bytes(f"https://raw.githubusercontent.com/StarCitizenWiki/scunpacked-data/{label_commit}/labels.json").decode("utf-8-sig"))
    candidate = build_snapshot(raw, labels, version, label_commit=label_commit, label_version=label_version)
    candidate["metadata"].update(provenance)
    validate_snapshot(candidate, version)
    print(f"NAS localization verified: {source_hash}; series {series(version)} only, not an exact LIVE build")
    return candidate, True


class OfficialNames:
    def __init__(self, snapshot: dict):
        self.snapshot = snapshot
        self.entries = snapshot.get("entries") or {}
        self.by_name: dict[tuple[str, str], list[tuple[str, dict]]] = {}
        self.mission_titles: dict[tuple, tuple[str, str] | None] = {}
        for key, entry in self.entries.items():
            self.by_name.setdefault((entry["domain"], entry["english"]), []).append((key, entry))

    def resolve(self, name: str, group: str = "other", key: str = "") -> tuple[str, str] | None:
        if key and (entry := keyed_value(self.entries, key)) and entry["domain"] == group:
            value = clean_label(entry["chinese"], entry["english"], group=group) if group == "material" else entry["chinese"]
            return value, key.casefold()
        matches = self.by_name.get((group, name), [])
        if group == "item":
            full_names = [(entry_key, entry) for entry_key, entry in matches
                          if not entry_key.removesuffix(",p").endswith("_short")]
            matches = full_names or matches
        # Exact labels bridge SCMDB/UEX to game keys; conflicting keys are never guessed.
        if not matches or len({entry["chinese"] for _, entry in matches}) != 1:
            return None
        entry_key, entry = matches[0]
        value = clean_label(entry["chinese"], entry["english"], group=group) if group == "material" else entry["chinese"]
        return value, entry_key

    def resolve_mission_title(self, mission: dict) -> tuple[str, str] | None:
        title = mission.get("title") or ""
        key = (mission.get("titleKey") or "").lstrip("@").casefold()
        tokens = mission.get("titleTokens") or {}
        cache_key = (title, key, tuple(sorted(tokens.items())))
        if cache_key in self.mission_titles:
            return self.mission_titles[cache_key]
        result = self._resolve_mission_template(title, key, tokens)
        if result is None:
            exact = self.resolve(title, "other")
            if exact and not MISSION_TOKEN.search(exact[0]):
                result = exact
        self.mission_titles[cache_key] = result
        return result

    def _resolve_mission_template(self, title: str, key: str, tokens: dict) -> tuple[str, str] | None:
        entry = keyed_value(self.entries, key)
        if not entry or entry["domain"] != "other":
            return None
        english, chinese = entry["english"], entry["chinese"]
        values = {}
        for token, raw in tokens.items():
            if not isinstance(raw, str):
                return None
            if raw.startswith("@"):
                value = keyed_value(self.entries, raw.lstrip("@"))
                if value and not MISSION_TOKEN.search(value["english"] + value["chinese"]):
                    values[token.casefold()] = (value["english"], value["chinese"])
            else:
                values[token.casefold()] = (raw, raw)
        captures = {}
        pattern, cursor = "", 0
        for match in MISSION_TOKEN.finditer(english):
            pattern += re.escape(english[cursor:match.start()])
            token = match[1].casefold()
            if token in values:
                pattern += re.escape(values[token][0])
            elif token in captures:
                pattern += f"(?P={captures[token]})"
            else:
                name = f"p{len(captures)}"
                captures[token] = name
                pattern += f"(?P<{name}>.+?)"
            cursor = match.end()
        pattern += re.escape(english[cursor:])
        matched = re.fullmatch(pattern, title)
        if not matched:
            return None
        for token, name in captures.items():
            raw = matched[name]
            # Dynamic game locations/targets stay placeholders, never guessed names.
            placeholder = re.fullmatch(r"\[([A-Z_]+)\]", raw)
            if not placeholder:
                return None
            label = MISSION_PLACEHOLDERS.get(placeholder[1], placeholder[1])
            values[token] = (raw, f"[{label}]")
        if any(match[1].casefold() not in values for match in MISSION_TOKEN.finditer(chinese)):
            return None
        result = MISSION_TOKEN.sub(lambda match: values[match[1].casefold()][1], chinese)
        if MISSION_TOKEN.search(result):
            return None
        return result, key

    def apply_index(self, index: dict) -> dict:
        changes = []
        unresolved = set()

        def assign(target, field, raw, group, key=""):
            match = self.resolve(raw, group, key)
            if not match:
                if raw:
                    unresolved.add((group, raw))
                return
            value, localization_key = match
            if target.get(field) != value:
                changes.append({"english": raw, "field": field, "before": target.get(field), "after": value, "key": localization_key})
            target[field] = value
            target[field + "LocalizationKey"] = localization_key

        def assign_mission_title(mission):
            match = self.resolve_mission_title(mission)
            if match:
                value, key = match
                if mission.get("titleZh") != value:
                    changes.append({"english": mission.get("title", ""), "field": "titleZh", "before": mission.get("titleZh"), "after": value, "key": key})
                mission["titleZh"] = value
                mission["titleZhLocalizationKey"] = key
                mission["titleZhSource"] = "nas-official-mission"
            else:
                fallback = mission.get("titleZh") or ""
                for placeholder, label in MISSION_PLACEHOLDERS.items():
                    fallback = fallback.replace(f"[{placeholder}]", f"[{label}]")
                if fallback and fallback != mission.get("titleZh"):
                    changes.append({"english": mission.get("title", ""), "field": "titleZh", "before": mission.get("titleZh"), "after": fallback, "key": ""})
                    mission["titleZh"] = fallback
                mission["titleZhSource"] = "translation-fallback"
                mission.pop("titleZhLocalizationKey", None)
                if mission.get("title"):
                    unresolved.add(("mission", mission["title"]))

        for record in index.get("records") or []:
            zh = record.setdefault("zh", {})
            assign(zh, "name", record.get("name", ""), "item")
            if zh.get("nameLocalizationKey"):
                zh["nameSource"] = "nas-official-key"
            elif zh.get("nameSource") == "starcitizen-localization":
                zh["nameSource"] = "legacy-localization-fallback"
            code = (record.get("stats") or {}).get("manufacturerCode", "")
            assign(zh, "manufacturer", record.get("manufacturer", ""), "manufacturer", f"manufacturer_Name{code}" if code else "")
            stats_zh = record.setdefault("stats", {}).setdefault("zh", {})
            if zh.get("manufacturerLocalizationKey"):
                stats_zh["manufacturerCode"] = zh["manufacturer"]
                zh["manufacturerSource"] = "nas-official-key"
            for tier in record.get("tiers") or []:
                for slot in tier.get("slots") or []:
                    assign(slot, "nameZh", slot.get("name", ""), "slot")
                    for modifier in slot.get("modifiers") or []:
                        assign(modifier, "propertyNameZh", modifier.get("propertyName", ""), "property",
                               f"statname_gpp_{modifier.get('propertyKey', '')},p")
                        if modifier.get("propertyNameZhLocalizationKey"):
                            modifier["propertyNameSource"] = "nas-official-key"
                    for option in slot.get("options") or []:
                        group = "material" if option.get("kind") == "resource" or self.resolve(option.get("name", ""), "material") else "item"
                        assign(option, "nameZh", option.get("name", ""), group)
            for output in (record.get("dismantle") or {}).get("outputs") or []:
                group = "material" if output.get("kind") == "resource" or self.resolve(output.get("name", ""), "material") else "item"
                assign(output, "nameZh", output.get("name", ""), group)
            for source in record.get("sources") or []:
                for mission in source.get("missions") or []:
                    assign_mission_title(mission)
                    assign(mission, "factionZh", mission.get("faction", ""), "manufacturer")
                    faction_key = (mission.get("factionKey") or "").lstrip("@")
                    faction_entry = keyed_value(self.entries, faction_key)
                    if faction_entry and faction_entry["english"].casefold() == mission.get("faction", "").casefold():
                        assign(mission, "factionZh", mission.get("faction", ""), "other", faction_key)
        from build_data import reward_items
        reward_data = index.get("missionRewards") or {}
        for system in reward_data.get("systems") or []:
            assign(system, "nameZh", system.get("name", ""), "location")
        for location in (reward_data.get("locations") or {}).values():
            raw = location.get("name", "")
            assign(location, "nameZh", raw, "location", raw.lstrip("@") if raw.startswith("@") else "")
            assign(location, "systemZh", location.get("system", ""), "location")
        for mission in reward_data.get("missions", {}).values():
            requirements = mission.get("requirements") or {}
            for region in requirements.get("regions") or []:
                assign(region, "nameZh", region.get("name", ""), "location")
            for field in ("minStanding", "maxStanding"):
                standing = requirements.get(field)
                if standing:
                    assign(standing, "nameZh", standing.get("name", ""), "other", standing.get("nameKey", "").lstrip("@"))
            intros = [*requirements.get("requiredIntros", []), *requirements.get("linkedIntros", []),
                      *(requirements.get("completedContracts") or {}).get("candidates", []),
                      *(requirements.get("excludedContracts") or {}).get("candidates", [])]
            for intro in intros:
                assign_mission_title(intro)
            for reward in mission.get("items") or []:
                for item in reward_items(reward):
                    assign(item, "nameZh", item.get("name", ""), "item")
        metadata = self.snapshot.get("metadata") or {}
        index.setdefault("localization", {})["nasOfficial"] = {
            key: metadata[key] for key in ("sourceSha256", "sourceVersionLabel", "versionPrecision", "exactBuildVerified", "englishKeyCommit", "sourcePolicy")
            if key in metadata
        }
        return {"changes": changes, "unresolved": sorted(unresolved)}

    def apply_minerals(self, payload: dict) -> None:
        for name, material in (payload.get("materials") or {}).items():
            if match := self.resolve(name, "material"):
                material["nameZh"], material["nameLocalizationKey"] = match
            for locations in (material.get("locations") or {}).values():
                for location in locations:
                    for field, english_field in (("zh", "en"), ("systemZh", "systemEn"), ("parentZh", "parentEn")):
                        english = location.get(english_field, "")
                        if match := self.resolve(english, "location") or self.resolve(english):
                            location[field], location[field + "LocalizationKey"] = match


def material_rows(record: dict):
    for tier in record.get("tiers", []):
        for slot in tier.get("slots", []):
            yield from slot.get("options", [])
    yield from (record.get("dismantle") or {}).get("outputs", [])


def apply_pending_names(index: dict, previous: dict) -> None:
    """Carry only display strings, never gameplay fields or current-source claims."""
    records = {r["id"]: r for r in previous["records"]}
    materials = {}
    for prior_record in records.values():
        for row in material_rows(prior_record):
            if row.get("nameZh") and row.get("name"):
                materials.setdefault((row.get("kind"), row["name"]), set()).add(row["nameZh"])
    locations = (previous.get("missionRewards") or {}).get("locations", {})
    for identity, row in (index.get("missionRewards") or {}).get("locations", {}).items():
        prior = locations.get(identity, {})
        if all(row.get(key) == prior.get(key) for key in ("name", "system", "type")):
            for key in ("nameZh", "systemZh"):
                if prior.get(key):
                    row[key] = prior[key]
    missions = {m["id"]: m for r in records.values() for s in r.get("sources", [])
                for m in s.get("missions", []) if m.get("id")}
    for record in index["records"]:
        old = records.get(record["id"], {})
        for row in material_rows(record):
            matches = materials.get((row.get("kind"), row.get("name")), set())
            if len(matches) == 1:
                row.update(nameZh=next(iter(matches)), nameSource="previous-material")
        zh = record.setdefault("zh", {})
        prior = old.get("zh") or {}
        if (old.get("name") == record["name"] and prior.get("name")
                and prior.get("nameSource") not in {"google-polished", "english-original"}):
            zh.update(name=prior["name"], nameSource="previous-blueprint-id")
        elif zh.get("nameSource") not in {"flowcld-calibration", "starcitizen-localization"}:
            zh.update(name=record["name"], nameSource="english-original")
        if (record.get("manufacturer") and record["manufacturer"] == old.get("manufacturer")
                and prior.get("manufacturer")):
            zh.update(manufacturer=prior["manufacturer"], manufacturerSource="previous-blueprint-id")
            record.setdefault("stats", {}).setdefault("zh", {})["manufacturerCode"] = prior["manufacturer"]
        for source in record.get("sources", []):
            for mission in source.get("missions", []):
                before = missions.get(mission.get("id"), {})
                if before.get("titleZh") and all(before.get(k) == mission.get(k)
                                                  for k in ("title", "titleKey", "titleTokens")):
                    mission.update(titleZh=before["titleZh"], titleZhSource="previous-mission-id")
                if before.get("factionZh") and before.get("faction") == mission.get("faction"):
                    mission["factionZh"] = before["factionZh"]
    index.setdefault("localization", {})["pendingOfficial"] = True


def apply_verified_names(index: dict, path: Path = SNAPSHOT) -> dict:
    snapshot = load_snapshot(path)
    validate_snapshot(snapshot, index["version"])
    return OfficialNames(snapshot).apply_index(index)
