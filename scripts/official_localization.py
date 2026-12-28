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
SOURCE_REPO = "B1ndoX/gvy-lantu-site"
SOURCE_BRANCH = "nas-localization"
MAX_SOURCE_BYTES = 20 * 1024 * 1024
ADAPTER_VERSION = 11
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


def read_github_source(version: str, current: dict | None = None) -> tuple[bytes | None, dict]:
    ref = json.loads(fetch_bytes(f"https://api.github.com/repos/{SOURCE_REPO}/git/ref/heads/{SOURCE_BRANCH}"))
    commit = (ref.get("object") or {}).get("sha", "")
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise RuntimeError("NAS source branch has no immutable commit SHA")
    metadata = (current or {}).get("metadata") or {}
    previous = metadata.get("inputCommit")
    if previous == commit and metadata.get("series") == series(version) and metadata.get("adapterVersion") == ADAPTER_VERSION:
        try:
            validate_snapshot(current, version)
        except RuntimeError:
            print("Invalid cached names; recovering from immutable input")
        else:
            return None, {"inputCommit": commit}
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
    if previous and previous != commit and metadata.get("series") == series(version):
        if not re.fullmatch(r"[a-f0-9]{40}", previous):
            raise RuntimeError("invalid previous NAS source commit")
        comparison = json.loads(fetch_bytes(
            f"https://api.github.com/repos/{SOURCE_REPO}/compare/{previous}...{commit}?per_page=1"))
        if comparison.get("status") != "ahead":
            raise RuntimeError("NAS input history did not advance; refusing stale or diverged input")
    compressed = fetch_bytes(f"{base}/global.ini.gz")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            raw = stream.read(MAX_SOURCE_BYTES + 1)
    except (gzip.BadGzipFile, EOFError) as error:
        raise RuntimeError("invalid compressed NAS input") from error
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
    return bool(re.search(r"\bS\d+\b.*\s(?:[A-D]|定制)$", content, flags=re.IGNORECASE)
                or ("|" in content and re.search(r"[%\uff05\d]", content)))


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
    if key.startswith(("item_name", "item_mining_")) or (
            key.startswith(("nozzle_", "item_fuelnozzle_", "itemgathering_", "item_scraper_",
                            "item_cargo_shipmining_pod_")) and key.endswith("_name")):
        return "item"
    if key.startswith("vehicle_name"):
        return "vehicle"
    if key.startswith("crafting_ui_slotname_"):
        return "slot"
    if key.startswith("statname_gpp_"):
        return "property"
    if (re.fullmatch(r"nyx_socialstation_\d+|collector_station_\d+_name|executivehangar_p\d+_l\d+", key)
            or re.fullmatch(r"(?:asteroidcluster_\d+base_pyro_encounter|ab_mine_pyro)_region[a-z_]+_\d+", key)
            or key in ("miningasteroidbase_001", "asteroidcluster_001", "maps_amenities_clinic")):
        return "mission-location"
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
                or len(english) > 160 or "\n" in english or "\\n" in english):
            continue
        lines = [re.sub(r"</?EM\d+>", "", line, flags=re.IGNORECASE).strip()
                 for line in keyed_value(chinese, key).replace("\\n", "\n").splitlines()]
        lines = [line for line in lines if line and not is_item_annotation(line)]
        if not lines or not any(re.search(r"[\u3400-\u9fff]", line) for line in lines):
            continue
        named += 1
        if english and len(lines) > 1 and lines[0] == english.strip():
            english_first += 1
    if english_first >= 100 and english_first * 2 >= named:
        raise RuntimeError("English-first bilingual localization is not a permitted NAS Chinese source; keeping verified cache")
    return {"chineseNameCount": named, "englishFirstBilingualCount": english_first}


def native_labels(chinese: dict) -> dict:
    """Index only display fields. Never import an English dictionary or ship the raw INI."""
    labels = {}
    for key, text in chinese.items():
        group = domain(key)
        if re.search(r"(?:^|_)(?:desc|description|des)(?:_|$)", key) or len(text) > 500:
            continue
        if group == "other" and not (
            "title" in key or "_name_" in key or "repui" in key
            or key.startswith(("repstanding_", "repscope_", "haulcargo_", "hurston_danger_",
                               "destroyitems_", "mg_battaglia_", "generic_locations_"))
        ):
            continue
        parts = [v.strip() for v in text.split("\\n") if v.strip() and not is_item_annotation(v.strip())]
        if not parts:
            continue
        # An isolated English line is evidence; a mixed model string is not.
        labels[key] = next((v for v in parts if v.isascii() and re.search("[A-Za-z]", v)
                            and not v.startswith(("[", "@", "<"))), "")
    return labels


def mission_copy(text: str) -> str:
    """Strip appended community lists, not gameplay data from the contract."""
    text = text.replace("\\n", "\n")
    text = re.sub(r"</?EM\d+>", "", text, flags=re.I)
    text = re.split(r"(?m)^[ *]*\[任务蓝图奖励\]", text, maxsplit=1)[0]
    text = re.sub(r"(?m)^(?:\*{4,}|>)[ /]*|[ /]*(?:\*{4,}|<)$", "", text)
    text = re.sub(r"(?m)^\*\*([^*\n]+)\*\*$", r"\1", text)
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    if len(text) > 2400 or re.search(r"反馈群|数据来自|蓝图池\s*\d|https?://|scmdb\.|<[/a-z]", text, re.I):
        return ""
    return text


def mission_entries(chinese: dict):
    for key, text in chinese.items():
        base = key.removesuffix(",p")
        if "[任务蓝图奖励]" in text or ("desc" in key and "~mission(" in text):
            value = mission_copy(text)
            if value and re.search(r"[\u3400-\u9fff]", value):
                yield key, "briefing", value
        elif (base.endswith("_from") or "_from_" in base or
              base.startswith(("maps_amenities_careerboard_", "contractscope_", "mission_contractor_", "missiongivers_",
                               "freightelevator_", "industrial_hint_", "destoryitems_", "refuelrequest_",
                               "fueltype_", "covalex_signoff_", "ftl_signoff_", "mineabletype_type_",
                               "battaglia_rpt_rarity_")) or base.endswith("system")):
            value = mission_copy(text)
            if value and len(value) <= 240:
                yield key, "mission-label", value


def build_snapshot(raw: bytes, version: str) -> dict:
    chinese = parse_ini(raw)
    declared = keyed_value(chinese, "frontend_pu_version")
    if series(declared) != series(version):
        raise RuntimeError("NAS series does not match the selected LIVE; no files replaced")
    if len(chinese) < 70000:
        raise RuntimeError("NAS localization coverage is unexpectedly low")
    labels = native_labels(chinese)
    source_format = validate_chinese_source(chinese, labels)
    entries = {}
    for key, english in labels.items():
        group = domain(key)
        value = chinese[key]
        if group == "other":
            value = re.sub(r"<EM3>.*?</EM3>", "", value, flags=re.I)
            value = re.sub(r"\\n(?=~mission\()", " ", value)
        translated = clean_label(value, english, group=group)
        if translated and not (group == "item" and is_item_annotation(translated)):
            entries[key] = {"english": english, "chinese": translated, "domain": group}
    for key, group, value in mission_entries(chinese):
        entries.setdefault(key, {"english": "", "chinese": value, "domain": group})
    items = [e for e in entries.values() if e["domain"] == "item"]
    if sum(bool(re.search(r"[\u3400-\u9fff]", e["chinese"])) for e in items) < len(items) // 2:
        raise RuntimeError("NAS Chinese item coverage is unexpectedly low")
    if len(items) < 7000:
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
        raw, provenance = read_github_source(version, current if isinstance(current_metadata, dict) else None)
        if raw is None:
            print("Reusing verified localization at unchanged NAS commit")
            return current, False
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
    if (isinstance(current_metadata, dict) and current_metadata.get("series") == series(version)
            and source_hash != current_metadata.get("sourceSha256")):
        if source_hash in current_metadata.get("supersededHashes", []):
            raise RuntimeError("refusing replay of a superseded NAS input")
        old_time, new_time = current_metadata.get("sourceUpdatedAt"), provenance.get("sourceUpdatedAt")
        if old_time and new_time and datetime.fromisoformat(new_time) < datetime.fromisoformat(old_time):
            raise RuntimeError("refusing older NAS source revision")
    if (isinstance(current_metadata, dict) and source_hash == current_metadata.get("sourceSha256")
            and current_metadata.get("adapterVersion") == ADAPTER_VERSION):
        try:
            validate_snapshot(current, version)
        except RuntimeError:
            print("Local NAS localization snapshot failed validation; rebuilding from verified input")
        else:
            print(f"NAS localization unchanged: {source_hash}; retaining snapshot timestamp")
            return current, False
    candidate = build_snapshot(raw, version)
    candidate["metadata"].update(provenance)
    if isinstance(current_metadata, dict) and current_metadata.get("series") == series(version):
        history = current_metadata.get("supersededHashes", [])
        if current_metadata.get("sourceSha256") not in (None, source_hash):
            history = [current_metadata["sourceSha256"], *history]
        if history:
            candidate["metadata"]["supersededHashes"] = history[:16]
    validate_snapshot(candidate, version)
    print(f"NAS localization verified: {source_hash}; series {series(version)} only, not an exact LIVE build")
    return candidate, True


def loses_chinese(before, after) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", before or "") and not re.search(r"[\u3400-\u9fff]", after or ""))


def compatible_size(record: dict, key: str) -> bool:
    size = (record.get("stats") or {}).get("size")
    if size is None or (record.get("category") or {}).get("id") not in {"ship_weapon", "ship_component"}:
        return True
    return all(int(n) == size for n in re.findall(r"(?:^|_)s(\d+)(?=_|,|$)", key, re.I))


class OfficialNames:
    def __init__(self, snapshot: dict):
        self.snapshot = snapshot
        self.entries = snapshot.get("entries") or {}
        self.by_name: dict[tuple[str, str], list[tuple[str, dict]]] = {}
        self.mission_titles: dict[tuple, tuple[str, str] | None] = {}
        self.suffixes = {}
        for key, entry in self.entries.items():
            if entry["english"]:
                self.by_name.setdefault((entry["domain"], entry["english"]), []).append((key, entry))
            if entry["domain"] == "item" and not key.removesuffix(",p").endswith("_short"):
                # Only index complete trailing labels following Chinese text, not fragments of codes.
                match = re.search(r"[\u3400-\u9fff]\s*([A-Za-z0-9][A-Za-z0-9 '-]*)$", entry["chinese"])
                if match:
                    self.suffixes.setdefault(match[1].casefold(), []).append(key)

    def equipment_description(self, record: dict) -> str:
        """Only describe unnamed equipment; a hull suffix is not a product name."""
        kind = record.get("type")
        if kind not in ("cooler", "radar") or record.get("name") != "Unnamed blueprint":
            return ""
        tag = (record.get("tag") or "").casefold()
        stem = tag.removesuffix("_scitem").removesuffix("_temp")
        match = re.fullmatch(r"bp_craft_(cool|radr)_(?:[a-z]+_)?s(\d+)_(?:[a-z]+_)?([a-z]+)", stem)
        if not match or match[1] != {"cooler": "cool", "radar": "radr"}[kind]:
            return ""
        size = int(match[2])
        stats = record.get("stats") or {}
        if (record.get("subtype") != f"size{size}" or stats.get("size") not in (None, size)
                or stats.get("attachType") not in (None, "", kind.title())):
            return ""
        ships = {v["chinese"] for k, v in self.entries.items() if v["domain"] == "vehicle"
                 and re.fullmatch(r"vehicle_name[a-z]+_" + match[3] + r"_short(?:,p)?", k)
                 and re.search(r"[\u3400-\u9fff]", v["chinese"])}
        if len(ships) != 1 or not any(
                k.removesuffix(",p").endswith("_" + match[3]) and v["domain"] == "vehicle"
                and v["english"].casefold().split()[-1:] == [match[3]]
                for k, v in self.entries.items()):
            return ""
        return f"{'冷却器' if kind == 'cooler' else '雷达'}（S{size} {ships.pop()}）"

    def identity_product(self, record: dict, name: str) -> tuple[str, str] | None:
        tag = (record.get("tag") or "").casefold()
        if not tag.startswith("bp_"):
            return None
        stem = tag.removeprefix("bp_").removeprefix("craft_").removesuffix("_scitem")
        stats = record.get("stats") or {}
        size, mount = stats.get("size"), stats.get("attachType")
        keys = ["item_name" + stem, "item_name_" + stem]
        if mount == "WeaponMining" and size == 0:
            if stem == "mining_laser_grin_arbor_s0" and name == "Arbor MHV Mining Laser":
                keys.append("item_mining_mininglaser_greycat_default_s0")
            if stem == "mining_laser_thcn_helix_s0" and name == "S0 Helix":
                keys.append("item_namemining_head_s00_helix_scitem")
        matches = {}
        for key in keys:
            if key not in self.entries:
                key += ",p"
            entry = self.entries.get(key)
            if not entry or entry["domain"] != "item":
                continue
            en = entry["english"]
            value = clean_label(entry["chinese"], name, group="item")
            if not value:
                continue
            valid = en == name
            if not en:
                maker = str(stats.get("manufacturerCode")).lower()
                valid = (mount == "QuantumDrive" and isinstance(size, int)
                         and stem == f"qdrv_{maker}_s{size:02}_{name.lower()}" and entry["chinese"].endswith(name))
                if key.startswith(("item_mining_mininglaser_", "item_namemining_head_")):
                    valid = any(entry["chinese"].endswith(alias) for alias in item_name_aliases(name))
            # Only accept known bilingual inconsistencies with independent variant evidence.
            if mount == "WeaponGun" and isinstance(size, int):
                if stem == f"hrst_laserscattergun_s{size}" and name == f"Dominance-{size} Scattergun":
                    valid |= en == f"Dominance-{size}" and value.startswith(f"统治-{size} ")
                if stem == f"klwe_laserrepeater_s{size}" and re.fullmatch(r"CF-\d+ \w+ Repeater", name):
                    model = name.split()[0]
                    valid |= (en == f"{model} Bulldog Repeater" and value.startswith(model + " ")
                              and value == record.get("zh", {}).get("name")
                              and record.get("zh", {}).get("nameSource") == "previous-blueprint-id")
            if mount == "Char_Armor_Helmet" and re.fullmatch(r"fta_medium_helmet_\d+_\d+_\d+", stem):
                valid |= (name.startswith("Strata Helmet ") and en == name.replace("Strata ", "Ambrose ", 1)
                          and value.startswith("岩层 头盔 ") and value == record.get("zh", {}).get("name")
                          and record.get("zh", {}).get("nameSource") == "previous-blueprint-id")
            if valid and compatible_size(record, key):
                matches[value] = key
        return next(iter(matches.items())) if len(matches) == 1 else None

    def product(self, record: dict) -> tuple[str, str] | None:
        name = record.get("name", "").strip()
        if not name or name == "Unnamed blueprint":
            return None
        name = name.replace("\xa0", " ")
        prior = record.get("zh") or {}
        history = prior.get("previousNameKey")
        if history and compatible_size(record, history) and (entry := keyed_value(self.entries, history)) and entry["domain"] == "item":
            if not entry["english"] and clean_label(entry["chinese"], name, group="item") == prior.get("name"):
                return prior["name"], history
        exact = self.resolve(name, "item", product=record)
        if exact:
            return exact
        identity = self.identity_product(record, name)
        if identity:
            return identity
        if self.by_name.get(("item", name)):
            return None
        tag = (record.get("tag") or "").casefold()
        keys = set()
        if tag.startswith("bp_craft_"):
            stem = tag.removeprefix("bp_craft_")
            keys.update(prefix + suffix for prefix in ("item_name", "item_name_")
                        for suffix in (stem, stem.removesuffix("_scitem")))
        for alias in item_name_aliases(name):
            keys.update(self.suffixes.get(alias.casefold(), []))
        matches = {}
        for key in sorted(keys):
            entry = keyed_value(self.entries, key)
            if not entry or entry["domain"] != "item" or not compatible_size(record, key):
                continue
            if entry["english"] and entry["english"].casefold() != name.casefold():
                continue
            value = clean_label(entry["chinese"], name, group="item")
            if value:
                matches[value] = key
        if len(matches) == 1:
            return next(iter(matches.items()))
        return None

    def resolve(self, name: str, group: str = "other", key: str = "", *, product=None) -> tuple[str, str] | None:
        if not key and name:
            if group == "material":
                slug = re.sub(r"[ ()]+", "_", name.casefold()).strip("_")
                slug = {"recycled_material_composite": "type_rmc", "degnous_root": "degnousroot",
                        "valakkar_fang_apex": "valakkarfang_apex"}.get(slug, slug)
                key = "items_commodities_" + slug
            elif group == "slot":
                slug = name.replace(" ", "").casefold()
                key = "crafting_ui_slotname_" + {"armoredcarapace": "armouredcarapace",
                    "segmentpaneling": "segmentpanelling", "signalprovessor": "signalprocessor",
                    "powerregulator": "regulator"}.get(slug, slug)
            elif group == "location":
                key = name.lstrip("@")
        if key and (entry := keyed_value(self.entries, key)) and entry["domain"] == group:
            value = entry["chinese"]
            if group == "material":
                if name and value.casefold().endswith(name.casefold()):
                    value = value[:-len(name)].strip() or value
                value = clean_label(value, name, group=group)
            return (value, key.casefold()) if value else None
        matches = self.by_name.get((group, name), [])
        if group == "item" and not matches and name.startswith("Monolith Armor "):
            # SCMDB includes the category before the body part; keep slot and paint exact.
            matches = self.by_name.get((group, name.replace("Monolith Armor ", "Monolith ", 1)), [])
        if group == "item":
            if product:
                matches = [(k, v) for k, v in matches if compatible_size(product, k)]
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
        if not entry or entry["domain"] != "other" or not key:
            return None
        english, chinese = entry["english"], entry["chinese"]
        if not english:
            # SCMDB owns the title key and substitutions. Missing live variables must
            # correspond to explicit placeholders in the same contract.
            substitutions = {k.casefold(): v for k, v in tokens.items()}
            values = {}
            for match in MISSION_TOKEN.finditer(chinese):
                token = match[1].casefold()
                raw = substitutions.get(token)
                if raw is None:
                    field = token.split("|")[0].upper()
                    field = "TARGET" if field == "TARGETNAME" else field
                    if field not in MISSION_PLACEHOLDERS or f"[{field}]" not in title:
                        return None
                    raw = f"[{MISSION_PLACEHOLDERS[field]}]"
                elif isinstance(raw, str) and raw.startswith("@"):
                    linked = keyed_value(self.entries, raw[1:])
                    raw = linked and linked["chinese"]
                if not isinstance(raw, str) or not raw.strip() or "~mission(" in raw.casefold():
                    return None
                values[token] = raw
            result = MISSION_TOKEN.sub(lambda m: values[m[1].casefold()], chinese)
            return (result, key) if result and "~mission(" not in result.casefold() else None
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

    def mission_description(self, key: str, tokens: dict) -> str:
        entry = keyed_value(self.entries, key.lstrip("@"))
        if not entry or entry["domain"] != "briefing":
            return ""
        dynamic = {
            "targetname": "目标", "ambushtarget": "伏击目标", "location": "地点", "destination": "目的地",
            "pickuplocation": "取货地点", "pickup1": "取货地点 1", "system": "星系", "approvalcode": "授权码",
            "ship": "飞船", "item": "物品", "item1": "物品 1", "objects": "目标物体", "hint_tool": "所需工具",
            "hint_location": "采矿地点提示", "missionmaxscusize": "最大货箱规格", "contractor|destroyprobeamount": "数量",
            "fueltype": "燃料类型", "refuelrequest": "加油需求", "multitosingletoken": "取货地点",
            "singletomultitoken": "交付地点", "location|cavesize": "洞穴规模",
            "resources": "指定矿物", "mineabletype": "矿体类型", "rarity": "稀有度提示",
        }
        substitutions = {k.casefold(): v for k, v in tokens.items()}

        def replace(match):
            token = match[1].casefold()
            raw = substitutions.get(token, "")
            if raw.startswith("@"):
                linked = keyed_value(self.entries, raw[1:])
                raw = linked["chinese"] if linked and linked["domain"] != "briefing" else ""
            if raw and len(raw) <= 160 and not re.search(r"[~<>@\\\n]", raw):
                return raw
            field = token.split("|")[0]
            if numbered := re.fullmatch(r"location0?(\d+)", field):
                return f"[地点 {numbered[1]}]"
            label = dynamic.get(token) or dynamic.get(field)
            return f"[{label}]" if label else "~"

        result = MISSION_TOKEN.sub(replace, entry["chinese"])
        return "" if "~" in result else mission_copy(result)

    def apply_mission_access(self, requirements: dict, tokens: dict) -> None:
        for row in mission_labels(requirements):
            key = (row.get("nameKey") or "").lstrip("@")
            entry = keyed_value(self.entries, key)
            if not entry or entry["domain"] not in ("mission-label", "other"):
                continue
            value = entry["chinese"]
            if (re.search(r"[\u3400-\u9fff]", value) and not re.search(r"[~<>@\\\n]", value)
                    and (not entry["english"] or entry["english"].casefold() == row["name"].casefold())):
                row["nameZh"] = value
        issuer = requirements.get("issuer")
        if issuer and not issuer.get("nameZh"):
            # Only use an exact organization label from this contract, never the guild by default.
            aliases = {row["nameZh"] for key in ("minStanding", "maxStanding")
                       for row in requirements.get(key, {}).get("owners", [])
                       if row.get("name") == issuer.get("name") and row.get("nameZh")}
            if len(aliases) == 1:
                issuer["nameZh"] = aliases.pop()
        description = self.mission_description(requirements.get("descriptionKey", ""), tokens)
        if description:
            requirements["descriptionZh"] = description

    def mission_place(self, place: dict) -> tuple[str, str] | None:
        """Resolve only verified location labels; keep dynamic station and cluster IDs."""
        name = place.get("name") or ""
        match = self.resolve(name, "mission-location")
        if match and re.search(r"[\u3400-\u9fff]", match[0]):
            return (f"{match[0]} ({name})", match[1]) if name.startswith(("RAB-", "RMB-", "PYAM-")) else match
        if place.get("type") == "LandingZone" and name == "Levski" and place.get("system") in ("Nyx", "", None):
            return self.resolve(name, "other", "text_level_info_subtitle_levski")
        if name.endswith(" System") and self.resolve(name.removesuffix(" System"), "location"):
            return self.resolve(name, "mission-label", name.replace(" ", ""))
        if name == "Asteroid Mining Base":
            return self.resolve(name, "mission-location", "miningasteroidbase_001")
        if cluster := re.fullmatch(r"Cluster ([A-Z]{3}-\d+)", name):
            label = self.resolve("Cluster", "mission-location", "asteroidcluster_001")
            if label:
                return f"{label[0]} {cluster[1]}", label[1]
        if clinic := re.fullmatch(r"(PYAM-FARSTAT-\d+-\d+) Clinic", name):
            label = self.resolve("Clinic", "mission-location", "maps_amenities_clinic")
            if label:
                return f"{clinic[1]} {label[0]}", label[1]
        return None

    def apply_index(self, index: dict) -> dict:
        changes = []
        unresolved = set()
        contract_tokens = {}

        def assign(target, field, raw, group, key=""):
            match = self.resolve(raw, group, key)
            if not match and group == "location" and field == "nameZh" and "type" in target:
                match = self.mission_place(target)
                if match and not re.search(r"[\u3400-\u9fff]", match[0]):
                    match = None
            if not match or loses_chinese(target.get(field), match[0]):
                if raw:
                    unresolved.add((group, raw))
                return
            value, localization_key = match
            if target.get(field) != value:
                changes.append({"english": raw, "field": field, "before": target.get(field), "after": value, "key": localization_key})
            target[field] = value
            target[field + "LocalizationKey"] = localization_key
            if field == "nameZh" and group in {"item", "material"}:
                target["nameSource"] = "nas-official-key"

        def assign_mission_title(mission):
            match = self.resolve_mission_title(mission)
            if match and not loses_chinese(mission.get("titleZh"), match[0]):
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
            before = zh.get("name", "") if zh.get("nameSource") == "previous-blueprint-id" else ""
            product = self.product(record)
            if product and not loses_chinese(zh.get("name"), product[0]):
                zh["name"], zh["nameLocalizationKey"] = product
                zh.pop("previousNameKey", None)
                zh["nameMatch"] = "exact" if self.resolve(record["name"], "item", product=record) == product else "identity"
            elif description := self.equipment_description(record):
                zh.update(name=description, nameSource="equipment-description")
            elif record.get("name"):
                unresolved.add(("item", record["name"]))
                if before:
                    candidates = {k for alias in item_name_aliases(record["name"])
                                  for k in self.suffixes.get(alias.casefold(), [])}
                    candidates.update(k for k, _ in self.by_name.get(("item", record["name"]), []))
                    stem = (record.get("tag") or "").casefold().removeprefix("bp_craft_").removesuffix("_scitem")
                    candidates.update(k for k in ("item_name" + stem, "item_name_" + stem) if k in self.entries)
                    if len(candidates) > 1 and any(
                            clean_label(self.entries[k]["chinese"], record["name"], group="item") == before
                            for k in candidates):
                        zh["nameMatch"] = "multiple-retained"
            if before and before != zh.get("name") and re.search(r"[\u3400-\u9fff]", before):
                zh["nameAliases"] = list(dict.fromkeys([before, *zh.get("nameAliases", [])]))[:3]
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
                    contract_tokens[mission.get("id")] = mission.get("titleTokens") or {}
                    assign_mission_title(mission)
                    assign(mission, "factionZh", mission.get("faction", ""), "manufacturer")
                    faction_key = (mission.get("factionKey") or "").lstrip("@")
                    faction_entry = keyed_value(self.entries, faction_key)
                    if faction_entry and (not faction_entry["english"] or
                                          faction_entry["english"].casefold() == mission.get("faction", "").casefold()):
                        assign(mission, "factionZh", mission.get("faction", ""), "other", faction_key)
        from build_data import reward_items
        reward_data = index.get("missionRewards") or {}
        for system in reward_data.get("systems") or []:
            assign(system, "nameZh", system.get("name", ""), "location")
        places = list((reward_data.get("locations") or {}).values())
        for location in places:
            raw = location.get("name", "")
            assign(location, "nameZh", raw, "location", raw.lstrip("@") if raw.startswith("@") else "")
            assign(location, "systemZh", location.get("system", ""), "location")
        # Synthetic references may repeat the same named place without its translation.
        inherit_labels([p for p in places if not p.get("nameZh") and p.get("system")],
                       places, ("name", "system", "type"))
        for mid, mission in reward_data.get("missions", {}).items():
            requirements = mission.get("requirements") or {}
            self.apply_mission_access(requirements, contract_tokens.get(mid, {}))
            for region in requirements.get("regions") or []:
                assign(region, "nameZh", region.get("name", ""), "location")
            for field in ("minStanding", "maxStanding"):
                standing = requirements.get(field)
                if standing:
                    assign(standing, "nameZh", standing.get("name", ""), "other", standing.get("nameKey", "").lstrip("@"))
            for intro in mission_intros(requirements):
                assign_mission_title(intro)
            for reward in mission.get("items") or []:
                for item in reward_items(reward):
                    group = "vehicle" if item.get("itemType") == "vehicle" else "item"
                    assign(item, "nameZh", item.get("name", ""), group)
        metadata = self.snapshot.get("metadata") or {}
        index.setdefault("localization", {})["nasOfficial"] = {
            key: metadata[key] for key in ("sourceSha256", "sourceVersionLabel", "versionPrecision", "exactBuildVerified", "adapterVersion", "sourcePolicy")
            if key in metadata
        }
        return {"changes": changes, "unresolved": sorted(unresolved)}

    def apply_minerals(self, payload: dict) -> None:
        for name, material in (payload.get("materials") or {}).items():
            match = self.resolve(name, "material")
            if match and not loses_chinese(material.get("nameZh"), match[0]):
                material["nameZh"], material["nameLocalizationKey"] = match
            for locations in (material.get("locations") or {}).values():
                for location in locations:
                    for field, english_field in (("zh", "en"), ("systemZh", "systemEn"), ("parentZh", "parentEn")):
                        english = location.get(english_field, "")
                        match = self.resolve(english, "location") or self.resolve(english)
                        if match and not loses_chinese(location.get(field), match[0]):
                            location[field], location[field + "LocalizationKey"] = match


def material_rows(record: dict):
    for tier in record.get("tiers", []):
        for slot in tier.get("slots", []):
            yield from slot.get("options", [])
    yield from (record.get("dismantle") or {}).get("outputs", [])


def mission_labels(req: dict):
    for key in ("issuer", "board"):
        if (req.get(key) or {}).get("name"):
            yield req[key]
    reach = (req.get("board") or {}).get("reach")
    if reach:
        yield reach
    for key in ("minStanding", "maxStanding"):
        yield from (req.get(key) or {}).get("owners", [])
    for group in req.get("additionalStandings", []):
        if group.get("owner"):
            yield group["owner"]
        for key in ("minStanding", "maxStanding"):
            if group.get(key, {}).get("name"):
                yield group[key]


def mission_intros(req: dict):
    for field in ("requiredIntros", "linkedIntros"):
        yield from req.get(field) or []
    for field in ("completedContracts", "excludedContracts"):
        yield from (req.get(field) or {}).get("candidates") or []


def inherit_labels(rows, previous, identity, target="nameZh"):
    """Unordered rows: only inherit unique display text on matching raw identity."""
    def key(row):
        return json.dumps([row.get(k) for k in identity], sort_keys=True)

    labels = {}
    for row in previous:
        if row.get(identity[0]) and row.get(target):
            labels.setdefault(key(row), set()).add(row[target])
    for row in rows:
        matches = labels.get(key(row))
        if matches and len(matches) == 1:
            value = next(iter(matches))
            if re.search(r"[\u3400-\u9fff]", value):
                row[target] = value
                if target == "titleZh":
                    row["titleZhSource"] = "previous-mission-id"
                elif target == "propertyNameZh":
                    row["propertyNameSource"] = "previous-property"


def inherit_reward_labels(current: dict, previous: dict) -> None:
    from build_data import reward_items

    def items(detail):
        for reward in detail.get("items") or []:
            yield from reward_items(reward)

    inherit_labels(current.get("systems", []), previous.get("systems", []), ("name",))
    for mid, detail in current.get("missions", {}).items():
        prior = previous.get("missions", {}).get(mid, {})
        req, old = detail.get("requirements") or {}, prior.get("requirements") or {}
        inherit_labels(mission_labels(req), mission_labels(old), ("name", "nameKey", "guid", "id"))
        inherit_labels(req.get("regions", []), old.get("regions", []), ("name", "system"))
        for field in ("minStanding", "maxStanding"):
            inherit_labels([req.get(field) or {}], [old.get(field) or {}], ("name", "nameKey"))
        inherit_labels(mission_intros(req), mission_intros(old), ("title", "titleKey", "titleTokens", "id"), "titleZh")
        inherit_labels(items(detail), items(prior), ("name", "itemType", "entityClass", "nameKey"))


def apply_fallback_names(index: dict, previous: dict) -> None:
    """Carry only display strings, never gameplay fields or current-source claims."""
    records = {r["id"]: r for r in previous["records"]}
    materials = {}
    for prior_record in records.values():
        for row in material_rows(prior_record):
            if row.get("nameZh") and row.get("name"):
                materials.setdefault((row.get("kind"), row["name"]), set()).add(row["nameZh"])
    locations = (previous.get("missionRewards") or {}).get("locations", {})
    inherit_reward_labels(index.get("missionRewards") or {}, previous.get("missionRewards") or {})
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
        if old.get("name") == record["name"]:
            slots = [s for t in record.get("tiers", []) for s in t.get("slots", [])]
            prior_slots = [s for t in old.get("tiers", []) for s in t.get("slots", [])]
            inherit_labels(slots, prior_slots, ("name",))
            inherit_labels((m for s in slots for m in s.get("modifiers", [])),
                           (m for s in prior_slots for m in s.get("modifiers", [])),
                           ("propertyKey", "propertyName"), "propertyNameZh")
        for row in material_rows(record):
            matches = materials.get((row.get("kind"), row.get("name")), set())
            if len(matches) == 1:
                row.update(nameZh=next(iter(matches)), nameSource="previous-material")
        zh = record.setdefault("zh", {})
        prior = old.get("zh") or {}
        if (old.get("name") == record["name"] and prior.get("name")
                and prior.get("nameSource") not in {"google-polished", "english-original"}):
            zh.update(name=prior["name"], nameSource="previous-blueprint-id")
            if prior.get("nameAliases"):
                zh["nameAliases"] = prior["nameAliases"]
            prior_key = prior.get("nameLocalizationKey") or prior.get("previousNameKey")
            if prior_key and compatible_size(record, prior_key):
                zh["previousNameKey"] = prior_key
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
                if before.get("factionZh") and all(before.get(k) == mission.get(k) for k in ("faction", "factionKey")):
                    mission["factionZh"] = before["factionZh"]
                if "~mission(" in (mission.get("titleZh") or "").casefold():
                    mission.update(titleZh=mission.get("title") or "", titleZhSource="original")


def apply_verified_names(index: dict, path: Path = SNAPSHOT) -> dict:
    snapshot = load_snapshot(path)
    validate_snapshot(snapshot, index["version"])
    return OfficialNames(snapshot).apply_index(index)


def validate_name_continuity(index: dict, previous: dict) -> None:
    prior = {r["id"]: r for r in previous.get("records", [])}
    for record in index["records"]:
        old = prior.get(record["id"], {})
        before = (old.get("zh") or {}).get("name") or ""
        now = (record.get("zh") or {}).get("name") or ""
        if not compatible_size(record, (record.get("zh") or {}).get("nameLocalizationKey") or ""):
            raise RuntimeError(f"localization key conflicts with product size: {record['id']}")
        if is_item_annotation(now):
            raise RuntimeError(f"specification in place of product name: {record['id']}")
        if old.get("name") == record.get("name") and loses_chinese(before, now):
            raise RuntimeError(f"lost Chinese product name: {record['id']}")
