#!/usr/bin/env python3
"""Build ID-keyed zh_hans/zh_hant display tables for PoB from the PoE2DB terms (D01).

Gems by PoB gem key (Gems.lua) and grantedEffectId, item mods by PoB mod ID with line
templates, bases and uniques by English name. Unmatched PoB entries stay English: they are
only counted in the coverage report, never translated here.

python3 -B scripts/pob_localization.py --terms data/terms/poe2db-1.0 --pob /tmp/poe2-pob-source \
    --out data/terms/pob-localization
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from index_pob_classes import parse_classes, parse_versions, table_at
from poe2db_terms import fold_name, load_pob_gems, number_key

FORMAT = "poe2-pob-localization/1"
LANGS = ("zh_hans", "zh_hant")
GEM_TABLES = ("skill_gems", "support_gems", "spirit_gems", "meta_skill_gem", "lineage_supports")
MOD_FILES = ("ModItem", "ModJewel", "ModCorrupted", "ModFlask", "ModCharm", "ModIncursionLimb",
             "ModVeiled", "ModItemExclusive")

_MOD_LINE = re.compile(r'^\t\["([^"]+)"\] = \{ (.*?)statOrder', re.M)
_FIELD = re.compile(r'\b\w+ = "(?:[^"\\]|\\.)*",?')
_LUA_STR = re.compile(r'"((?:[^"\\]|\\.)*)"')


# --- PoB side ---------------------------------------------------------------

def load_pob_gem_keys(pob_root):
    """PoB gem key (as used in Gems.lua / saved builds' gemId) -> string fields."""
    text = (Path(pob_root) / "src" / "Data" / "Gems.lua").read_text(encoding="utf-8")
    keys = re.findall(r'\n\t\["([^"]+)"\] = \{', text)
    return dict(zip(keys, load_pob_gems(pob_root)))


def load_pob_mod_lines(pob_root):
    """{file: {mod ID: [English lines]}} for the item mod files PoB loads into data.itemMods."""
    out = {}
    for name in MOD_FILES:
        text = (Path(pob_root) / "src" / "Data" / f"{name}.lua").read_text(encoding="utf-8")
        out[name] = {m.group(1): [s.replace('\\"', '"') for s in _LUA_STR.findall(_FIELD.sub("", m.group(2)))]
                     for m in _MOD_LINE.finditer(text)}
    return out


def load_pob_base_names(pob_root):
    """Display names of PoB's bases. Up to v0.23 the table key is the name; from v0.24 the key is the
    game's base type id and the name is the entry's `name` field (several bases can share one name)."""
    names = set()
    for path in sorted((Path(pob_root) / "src" / "Data" / "Bases").glob("*.lua")):
        for key, name in re.findall(r'itemBases\["((?:[^"\\]|\\.)*)"\] = \{(?:\n\tname = "((?:[^"\\]|\\.)*)",)?',
                                    path.read_text(encoding="utf-8")):
            names.add(name or key)
    return {n.replace('\\"', '"') for n in names}


def load_pob_unique_names(pob_root):
    """Unique names: first line of each [[...]] block in src/Data/Uniques/*.lua (not Special/)."""
    names = set()
    for path in sorted((Path(pob_root) / "src" / "Data" / "Uniques").glob("*.lua")):
        for block in re.findall(r"\[\[\n(.*?)\]\]", path.read_text(encoding="utf-8"), re.S):
            names.add(block.strip().splitlines()[0].strip())
    return names


# --- PoE2DB side ------------------------------------------------------------

def load_terms(terms_dir):
    terms_dir = Path(terms_dir)
    tables = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(terms_dir.glob("*.json"))}
    return tables


def _names(entry):
    return {lang: entry[lang] for lang in LANGS if entry.get(lang)}


def _collect(by_key, key, value):
    if value not in by_key[key]:
        by_key[key].append(value)


def _resolve(by_key):
    """Keys with exactly one distinct translation are matched; the rest are ambiguous. Where only the
    Traditional differs (PoE2DB's pages are not all from one day) the first one is taken."""
    matched, ambiguous = {}, {}
    for key, values in sorted(by_key.items()):
        hans = {v.get("zh_hans") if isinstance(v, dict) else None for v in values}
        if len(values) == 1 or (len(hans) == 1 and _CJK.search(next(iter(hans)) or "")):
            matched[key] = values[0]
        else:
            ambiguous[key] = values
    return matched, ambiguous


# --- builders ---------------------------------------------------------------

def build_gems(tables, pob_gems):
    """Join on the D01 'pob' field (gameId), falling back to name / folded name."""
    by_game_id = {fields.get("gameId"): key for key, fields in pob_gems.items()}
    by_name = {}
    for key, fields in pob_gems.items():
        for name in (fields.get("name"), fields.get("baseTypeName")):
            if name:
                by_name.setdefault(fold_name(name), set()).add(key)
    found = defaultdict(list)
    poe2db_only = []
    for table in GEM_TABLES:
        for slug, gem in tables.get(table, {}).get("gems", {}).items():
            key = by_game_id.get(gem.get("pob", {}).get("gameId"))
            if key is None:
                keys = by_name.get(fold_name(gem["en"]), set())
                key = next(iter(keys)) if len(keys) == 1 else None
            if key is None:
                poe2db_only.append(gem["en"])
                continue
            _collect(found, key, _names(gem))
    matched, ambiguous = _resolve(found)
    gems = {key: {"en": pob_gems[key].get("name"), "grantedEffectId": pob_gems[key].get("grantedEffectId"), **names}
            for key, names in matched.items()}
    skills = defaultdict(list)
    for entry in gems.values():
        if entry["grantedEffectId"]:
            _collect(skills, entry["grantedEffectId"], {k: entry[k] for k in ("en",) + LANGS if k in entry})
    skills, skill_ambiguous = _resolve(skills)
    missing = sorted(set(pob_gems) - set(gems) - set(ambiguous))
    internal = [k for k in missing if "Ascendancy" in k or "PlayerDefault" in k]
    report = {"pob_total": len(pob_gems), "matched": len(gems), "missing": len(missing),
              "missing_ascendancy_or_default": len(internal),
              "ambiguous": len(ambiguous), "poe2db_only": len(poe2db_only),
              "skills_by_granted_effect": len(skills), "skills_ambiguous": len(skill_ambiguous),
              "missing_ids": missing, "ambiguous_ids": ambiguous, "poe2db_only_names": sorted(poe2db_only)}
    return {"gems": gems, "skills": skills}, report


def _line_template(pob_line, mod, index):
    """One PoB English line -> its zh templates, when PoE2DB has the same numeric template."""
    en = mod.get("en") or []
    if index >= len(en) or number_key(en[index]) != number_key(pob_line):
        return None
    out = {"key": number_key(pob_line)}
    for lang in LANGS:
        zh = mod.get(lang) or []
        if len(zh) != len(en) or zh[index].count("#") != en[index].count("#"):
            return None
        out[lang] = zh[index]
    return out


def build_mods(mods, pob_mods):
    """mods: merged PoE2DB mods.json 'mods'. pob_mods: {file: {id: lines}}."""
    table, report = {}, {"by_file": {}}
    for name, entries in pob_mods.items():
        stats = {"pob_total": len(entries), "matched": 0, "missing": 0, "ambiguous": 0}
        for ident, lines in entries.items():
            mod = mods.get(ident)
            if mod is None:
                stats["missing"] += 1
                continue
            # PoB's English can be the wording from before the last PoE2DB refresh ("previous").
            for text in [mod] + mod.get("previous", []):
                templates = [_line_template(line, text, i) for i, line in enumerate(lines)]
                if None not in templates:
                    break
            if not lines or None in templates:
                stats["ambiguous"] += 1
                report.setdefault("ambiguous_ids", {})[ident] = {"pob": lines, "poe2db": mod.get("en")}
                continue
            stats["matched"] += 1
            table[ident] = {"file": name, "lines": templates}
            affix = mod.get("affix") or {}
            if affix.get("en"):
                table[ident]["affix"] = affix
        report["by_file"][name] = stats
    all_pob = set().union(*(set(e) for e in pob_mods.values()))
    # IDs can repeat across files; the totals count each ID once.
    report["pob_total"] = len(all_pob)
    report["matched"] = len(table)
    report["missing"] = len(all_pob - set(mods))
    report["ambiguous"] = len(set(report.get("ambiguous_ids", {})) - set(table))
    report["poe2db_only"] = len(set(mods) - all_pob)
    return table, report


_VALUE = re.compile(r"\([+-]?\d+(?:\.\d+)?-[+-]?\d+(?:\.\d+)?\)|[+-]?\d+(?:\.\d+)?")


def localize_line(line, template, order=None):
    """Reference for the display layer: put the values of a PoB English line into a zh template.

    A sign written in the template stays unless the English value carries the other sign (then the
    English sign replaces it); without one a negative value keeps its minus. order (passive lines)
    lists the English value index for each '#' when the zh text reorders them."""
    values = _VALUE.findall(line)
    if len(values) != template.count("#"):
        return line
    if order:
        values = [values[i] for i in order]
    parts = template.split("#")
    out = [parts[0]]
    for value, rest in zip(values, parts[1:]):
        if not value.startswith("("):
            if out[-1][-1:] in ("+", "-"):
                if value[:1] in ("+", "-") and value[:1] != out[-1][-1:]:
                    out[-1] = out[-1][:-1] + value[:1]
                value = value.lstrip("+-")
            else:
                value = value.lstrip("+")
        out += [value, rest]
    return "".join(out)


def _by_name(tables, section, pob_names):
    found = defaultdict(list)
    for data in tables.values():
        for entry in (data.get(section) or {}).values():
            if entry.get("en") in pob_names:
                _collect(found, entry["en"], _names(entry))
    matched, ambiguous = _resolve(found)
    poe2db_names = {e.get("en") for d in tables.values() for e in (d.get(section) or {}).values()}
    missing = sorted(pob_names - set(matched) - set(ambiguous))
    report = {"pob_total": len(pob_names), "matched": len(matched), "missing": len(missing),
              "ambiguous": len(ambiguous), "poe2db_only": len(poe2db_names - pob_names),
              "missing_names": missing, "ambiguous_names": ambiguous}
    return matched, report


def build_uniques(tables, pob_names):
    """Names plus per-unique line templates (PoB unique lines carry no mod ID)."""
    names, report = _by_name(tables, "uniques", pob_names)
    lines = defaultdict(dict)
    for data in tables.values():
        for entry in (data.get("uniques") or {}).values():
            if entry.get("en") not in names:
                continue
            for line in entry.get("implicits", []) + entry.get("explicits", []) + entry.get("previous", []):
                # A modifier the languages break into lines differently ("\n" in it) is one line in PoB.
                whole = "\n" in line["en"]
                if whole or all(line.get(lang) for lang in LANGS):
                    found = lines[entry["en"]].setdefault(number_key(line["en"].replace("\n", " ")), {})
                    for lang in LANGS:
                        if line.get(lang):
                            found.setdefault(lang, line[lang].replace("\n", "" if _CJK.search(line[lang]) else " "))
    table = {name: {**zh, "lines": lines.get(name, {})} for name, zh in names.items()}
    return table, report


def build_line_index(mods):
    """Template key -> zh lines, for mod lines PoB shows without a mod ID (pasted or imported items)."""
    found = defaultdict(list)
    for mod in mods.values():
        for line in mod["lines"]:
            _collect(found, line["key"], {lang: line[lang] for lang in LANGS})
    return _resolve(found)


# --- Tencent trade site (Simplified fallback) ---------------------------------

TRADE_SOURCE = "tencent-trade"
_TRADE_NUMBER = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])")
_TRADE_RANGE_EN = re.compile(r"#\s+to\s+#")
_TRADE_RANGE_ZH = re.compile(r"#\s*(?:至|到|-|~)\s*#")
_UNIQUE_TAG = re.compile(r"^(?:\{[^}]*\})+")
_UNIQUE_HEADER = re.compile(r"^(?:Variant|Implicits|League|Source|Requires|LevelReq|Limited to|Radius|Has Alt Variant"
                            r"|Selected Variant|Item Level|Quality|Sockets|Rune|Upgrade|Corrupted|Mirrored)\b")


def load_pob_unique_lines(pob_root):
    """English mod lines of PoB's unique database (src/Data/Uniques/*.lua): name, base and header
    lines dropped, {variant:..}{tags:..} prefixes removed."""
    lines = set()
    for path in sorted((Path(pob_root) / "src" / "Data" / "Uniques").glob("*.lua")):
        for block in re.findall(r"\[\[\n(.*?)\]\]", path.read_text(encoding="utf-8"), re.S):
            for line in block.strip().splitlines()[2:]:
                line = _UNIQUE_TAG.sub("", line.strip())
                if line and not _UNIQUE_HEADER.match(line):
                    lines.add(line)
    return lines


def trade_template(en, zh):
    """One Tencent trade stat (English and Simplified text with '#') -> (number_key, entry) or None.

    Numbers the trade text writes out ('in the past 8 seconds', '2m') are values in PoB's lines, so
    they become '#' in the Simplified text too, in the order of the English values ('order' when the
    Chinese puts them elsewhere). A '+' the English writes before a value is kept. Texts with more
    than one '#' are used only as 'X to Y' ranges, where the order is known."""
    zh = re.sub(r"\s*\n\s*", "", zh).strip()
    if not zh or not _CJK.search(zh):
        return None
    holes = en.count("#")
    if zh.count("#") != holes or (holes > 1 and not (holes == 2 and _TRADE_RANGE_EN.search(en)
                                                     and _TRADE_RANGE_ZH.search(zh))):
        return None
    # English value slots in order: ('hole', i) for '#', ('lit', text) for a written number.
    slots, hole = [], 0
    for m in re.finditer(r"#|" + _TRADE_NUMBER.pattern, en):
        if m.group() == "#":
            slots.append(("hole", hole))
            hole += 1
        else:
            slots.append(("lit", m.group()))
    literals = [s[1] for s in slots if s[0] == "lit"]
    zh_numbers = _TRADE_NUMBER.findall(zh)
    if sorted(zh_numbers) != sorted(literals):
        return None
    if len(set(literals)) != len(literals):  # the same number twice: no way to tell them apart
        return None
    # Chinese '#' slots in order, each pointing at its English value index.
    order, hole = [], 0
    for m in re.finditer(r"#|" + _TRADE_NUMBER.pattern, zh):
        if m.group() == "#":
            order.append(slots.index(("hole", hole)))
            hole += 1
        else:
            order.append(slots.index(("lit", m.group())))
    template = _TRADE_NUMBER.sub("#", zh)
    # '+#' in the English: keep the plus in front of that value in the Chinese.
    plus = {i for i, m in enumerate(re.finditer(r"[+]?(?:#|" + _TRADE_NUMBER.pattern + ")", en))
            if m.group().startswith("+")}
    parts = template.split("#")
    text = parts[0]
    for j, rest in enumerate(parts[1:]):
        if order[j] in plus and text[-1:] not in ("+", "-"):
            text += "+"
        text += "#" + rest
    entry = {"zh_hans": text}
    if order != sorted(order):
        entry["order"] = {"zh_hans": order}  # same shape as the passive tables
    return number_key(en), entry


def load_trade_templates(path):
    """{number_key: entry} from data/trade/stats.json; keys with different Simplified texts are dropped.
    A '(Local)' stat also answers for the line without the suffix when nothing else does."""
    stats = json.loads(Path(path).read_text(encoding="utf-8"))
    found, local = defaultdict(list), defaultdict(list)
    for stat in stats.values():
        en, zh = stat.get("en") or "", stat.get("zh") or ""
        made = trade_template(en, zh)
        if made:
            _collect(found, *made)
        if en.endswith(" (Local)") and zh.endswith(" (区域)"):
            made = trade_template(en[: -len(" (Local)")], zh[: -len(" (区域)")])
            if made:
                _collect(local, *made)
    matched, ambiguous = _resolve(found)
    for key, entry in _resolve(local)[0].items():
        if key not in matched and key not in ambiguous:
            matched[key] = entry
    return matched, ambiguous


def build_trade_lines(trade, pob_lines, known):
    """Trade templates for every line key PoE2DB gave nothing for: PoB builds some lines at load time
    (Uniques/Special) and shows pasted items, so the table is not limited to the lines in its data
    files. pob_lines (mod files, unique database) only count the coverage; known: keys the PoE2DB
    tables already translate."""
    keys = {number_key(line) for line in pob_lines} - set(known)
    table = {key: {**entry, "source": TRADE_SOURCE} for key, entry in sorted(trade.items()) if key not in known}
    for key, entry in table.items():
        # The trade site writes "# to Level of all Spell Skills" without the sign items show ("+3 to ...").
        zh = entry.get("zh_hans") or ""
        if key.startswith("# to ") and zh.count("#") == 1 and not re.search(r"[+-]#", zh):
            entry["zh_hans"] = zh.replace("#", "+#")
    return table, {"pob_keys_without_poe2db": len(keys), "from_tencent_trade": len(keys & set(table)),
                   "trade_only_keys": len(set(table) - keys)}



SKILL_LEVEL_SOURCE = "tencent-trade+gem-names"


def build_skill_level_lines(gems, known):
    """'+(1-3) to Level of all Ice Nova Skills' for skills the trade site has no stat for: its one
    wording ('所有{skill}技能等级 +#', 235 of 235 stats) with the skill's PoE2DB Simplified name.
    Made for every named gem, since PoB builds these lines at load time (Uniques/Special/Generated.lua)."""
    names = defaultdict(list)
    for gem in gems.values():
        if gem.get("en") and _CJK.search(gem.get("zh_hans") or ""):
            _collect(names, gem["en"].lower(), gem["zh_hans"])
    names = _resolve(names)[0]
    table = {}
    for name, zh in names.items():
        key = number_key(f"+1 to Level of all {name} Skills")
        if key not in known:
            table[key] = {"zh_hans": f"所有{zh}技能等级 +#", "source": SKILL_LEVEL_SOURCE}
    return table

DERIVED_SUFFIX = "-opposite"
# increased <-> reduced, more <-> less: the game writes the opposite line with the opposite verb
# ("冷却回复速度提高 #%" / "冷却回复速度降低 #%"). Only one such word on each side.
_OPPOSITE_EN = {"increased": "reduced", "reduced": "increased", "more": "less", "less": "more"}
_OPPOSITE_ZH = {"zh_hans": {"提高": "降低", "降低": "提高", "增加": "减少", "减少": "增加", "加快": "减慢", "减慢": "加快",
                            "总增": "总降", "总降": "总增", "延长": "缩短", "缩短": "延长"},
                "zh_hant": {"提高": "降低", "降低": "提高", "增加": "減少", "減少": "增加", "加快": "減慢", "減慢": "加快",
                            "總增": "總降", "總降": "總增"}}


def build_opposite_lines(lines, known):
    """'#% reduced X' from a translated '#% increased X' (and the other way round, more/less) for keys
    no source has. Marked with the source it came from plus '-opposite'."""
    table = {}
    for key, entry in sorted(lines.items()):
        words = [w for w in key.split() if w in _OPPOSITE_EN]
        if len(words) != 1 or "#" not in key or (entry.get("source") or "").startswith(ZH_TW_SOURCE):
            continue
        target = " ".join(_OPPOSITE_EN[w] if w == words[0] else w for w in key.split())
        if target in lines or target in known or target in table:
            continue
        out = {}
        for lang, swap in _OPPOSITE_ZH.items():
            text = entry.get(lang)
            if not isinstance(text, str):
                continue
            hits = [w for w in swap if w in text]
            if len(hits) != 1 or text.count(hits[0]) != 1:
                out = {}
                break
            out[lang] = text.replace(hits[0], swap[hits[0]])
        if out.get("zh_hans"):
            if "order" in entry:
                out["order"] = entry["order"]
            out["source"] = (entry.get("source") or "poe2db") + DERIVED_SUFFIX
            table[target] = out
    return table


def drop_cut_traditional(lines):
    """PoB splits some unique lines ("Ignites you inflict spread to other Enemies that" / "Stay within 1.5
    metres ..."); PoE2DB's Traditional text breaks at another place, so a number of the next line can end up in
    this one. Such a text is dropped where Simplified is right. Returns how many."""
    dropped = 0
    for key, entry in lines.items():
        extra = Counter(_TRADE_NUMBER.findall(entry.get("zh_hant") or "")) - Counter(_TRADE_NUMBER.findall(entry.get("zh_hans") or ""))
        extra.pop("1", None)  # "in the past second", "per Combo"
        words = {_NUMBER_WORDS.get(w, "0" if w == "zero" else None) for w in key.split()}
        if _genuine(entry) and any(n not in words for n in extra):
            entry.pop("zh_hant")
            entry.pop("zh_hant_source", None)
            if isinstance(entry.get("order"), dict):
                entry["order"].pop("zh_hant", None)
            dropped += 1
    return dropped


ZH_HANT_NAMES = "names"  # Traditional line made from its Simplified line's known wording and a PoE2DB name
_SKILL_LEVEL_KEY = re.compile(r"^(bonded: )?# to level of all (.+) skills$")
_BONDED_ZH = "命定: "


def fill_traditional_lines(lines, gems, node_names, candidates, tables=None):
    """zh_hant for mod lines that have Simplified only (the Tencent trade site's, and those made from them).
    In order: PoE2DB's text of the same line on a passive or unique (`tables`: {key: [entry]}), the open
    projects' text (ops/zh_hant_lines_prep.py), 'Allocates <notable>' and
    '# to Level of all <gem> Skills' in the game's own wording with PoE2DB's Traditional names, the line under
    'Bonded:', and the opposite verb. Each entry gets `zh_hant_source`; the Simplified side is not touched.
    Returns {source: count}."""
    counts = Counter()

    def put(entry, text, source, order=None):
        entry["zh_hant"], entry["zh_hant_source"] = text, source
        if order:
            entry.setdefault("order", {})["zh_hant"] = order
        counts[source] += 1

    def missing():
        return [(k, e) for k, e in sorted(lines.items()) if not _CJK.search(e.get("zh_hant") or "")]

    names = defaultdict(list)
    for gem in gems.values():
        if gem.get("en") and _CJK.search(gem.get("zh_hant") or ""):
            _collect(names, gem["en"].lower(), gem["zh_hant"])
    names = _resolve(names)[0]
    notables = defaultdict(set)
    for en, zh in node_names:
        if _CJK.search(zh or ""):
            notables[en.lower()].add(zh)

    def take(key, entry, found):
        if found and found["zh_hant"].count("#") == (entry.get("zh_hans") or "").count("#"):
            put(entry, found["zh_hant"], found["source"], (found.get("order") or {}).get("zh_hant"))
            return True

    def derive():
        """From a line that has Traditional: the one under 'Bonded:' and the opposite verb. Twice, so
        'Bonded: reduced' can use an opposite made in the first pass."""
        swap = _OPPOSITE_ZH["zh_hant"]
        for _ in range(2):
            for key, entry in missing():
                base = lines.get(key[8:]) if key.startswith("bonded: ") else None
                if base and _CJK.search(base.get("zh_hant") or ""):
                    put(entry, _BONDED_ZH + base["zh_hant"], "bonded", (base.get("order") or {}).get("zh_hant"))
                    continue
                words = [w for w in key.split() if w in _OPPOSITE_EN]
                other = lines.get(" ".join(_OPPOSITE_EN.get(w, w) for w in key.split())) if len(words) == 1 else None
                text = (other or {}).get("zh_hant") or ""
                hits = [w for w in swap if w in text]
                if len(hits) == 1 and text.count(hits[0]) == 1:
                    put(entry, text.replace(hits[0], swap[hits[0]]), "opposite", (other.get("order") or {}).get("zh_hant"))

    for key, entry in missing():
        same = {json.dumps({"zh_hant": e["zh_hant"], "order": {"zh_hant": (e.get("order") or {}).get("zh_hant")}}, sort_keys=True)
                for e in (tables or {}).get(key, []) if _CJK.search(e.get("zh_hant") or "")}
        if len(same) == 1 and take(key, entry, {**json.loads(next(iter(same))), "source": "poe2db"}):
            continue
        found, skill = candidates.get(key), _SKILL_LEVEL_KEY.match(key)
        if found and found["source"] == "ee2" and take(key, entry, found):
            continue
        if key.startswith("allocates ") and len(notables.get(key[10:], ())) == 1:
            put(entry, "配置" + next(iter(notables[key[10:]])), ZH_HANT_NAMES)
        elif len(notables.get(key, ())) == 1:  # an item that grants a keystone writes its name alone
            put(entry, next(iter(notables[key])), ZH_HANT_NAMES)
        elif key.startswith("grants skill: level # ") and key[22:] in names:
            put(entry, f"賦予技能: 等級 # {names[key[22:]]}", ZH_HANT_NAMES)
        elif skill and skill.group(2) in names:
            put(entry, (_BONDED_ZH if skill.group(1) else "") + f"+#全部{names[skill.group(2)]}技能等級", ZH_HANT_NAMES)
    derive()
    for key, entry in missing():  # PathOfBuilding-PoE2-i18n's looser wording only for what is left
        take(key, entry, candidates.get(key))
    derive()
    return dict(sorted(counts.items()))


ZH_TW_SOURCE = "i18n-zh_TW"
PAGE_SOURCE = "poe2db-page"  # ops/poe2db_passive_pages.py "items": an item's own PoE2DB cn page
_GRANTS_EN = re.compile(r"^Grants Skill: Level # (.+)$")
_GRANTS_ZH = re.compile(r"^获得技能: 等级 # (.+)$")


def load_trade_skill_names(path):
    """Simplified skill names from the trade site's 'Grants Skill: Level # X' stats: {English: Chinese}."""
    found = defaultdict(list)
    for stat in json.loads(Path(path).read_text(encoding="utf-8")).values():
        en, zh = _GRANTS_EN.match(stat.get("en") or ""), _GRANTS_ZH.match((stat.get("zh") or "").strip())
        if en and zh and _CJK.search(zh.group(1)):
            _collect(found, en.group(1), zh.group(1).strip())
    return _resolve(found)[0]


def add_name_fallbacks(table, names, simplified=None, pages=None):
    """Names PoE2DB's item class tables have none for: Simplified first (the trade site's skill names,
    as items name the skills they grant, then PoE2DB's own cn page of the item), else Traditional (i18n zh_TW). names: {English: zh_hant}.
    table: {key: entry with 'en'} or {English: entry}. Returns {source: count}."""
    counts = {}
    for key, entry in table.items():
        en = entry.get("en", key)
        if _CJK.search(entry.get("zh_hans") or "") or _CJK.search(entry.get("zh_hant") or ""):
            continue
        if simplified and en in simplified:
            entry.update(zh_hans=simplified[en], source=TRADE_SOURCE)
        elif pages and en in pages:
            entry.update(zh_hans=pages[en], source=PAGE_SOURCE)
            if en in names:
                entry["zh_hant"] = names[en]
        elif en in names:
            entry.update(zh_hant=names[en], source=ZH_TW_SOURCE)
        else:
            continue
        counts[entry["source"]] = counts.get(entry["source"], 0) + 1
    return counts

# --- passive tree -------------------------------------------------------------

_CJK = re.compile(r"[\u3400-\u9fff]")
_MARKUP = re.compile(r"\[(?:[^\]|]*\|)?([^\]]*)\]")
POE2DB_TREE_URL = "https://poe2db.tw/data/passive-skill-tree/1.0/data_{us,cn,tw}.json"
TREE_KINDS = ("ascendancy", "keystone", "notable", "jewel_socket", "small", "mastery", "class_start")


def pob_tree_version(pob_root):
    """latestTreeVersion: the tree PoB uses for new builds."""
    return parse_versions((Path(pob_root) / "src" / "GameVersions.lua").read_text(encoding="utf-8"))[-1]["tree_version"]


def load_pob_tree(pob_root, version):
    """PoB tree.lua (the file PassiveTree.lua loads): {skill id: node fields}, {ascendancy internalId: name}."""
    path = Path(pob_root) / "src" / "TreeData" / version / "tree.lua"
    text = path.read_text(encoding="utf-8")
    start = re.search(r"^\tnodes=(\{)", text, re.M).start(1)
    nodes = {}
    for key, node in table_at(text, start, path, escaped_strings=True)["fields"].items():
        fields = {k: v["fields"] if isinstance(v, dict) else v for k, v in node["fields"].items()}
        # A 1_0 stat can hold several lines; PoB splits them when it loads the tree.
        fields["stats"] = [line for i in sorted(fields.get("stats") or {}) for line in fields["stats"][i].split("\n")]
        nodes[str(key)] = fields
    ascendancies = {asc["internal_id"]: asc["name_en"] for cls in parse_classes(text, path) for asc in cls["ascendancies"]}
    return nodes, ascendancies


def load_pob_classes(pob_root, version):
    """PoB tree.lua classes: {class name: [ascendancy internalIds]} (the class dropdown shows these names)."""
    path = Path(pob_root) / "src" / "TreeData" / version / "tree.lua"
    return {cls["name_en"]: [asc["internal_id"] for asc in cls["ascendancies"]]
            for cls in parse_classes(path.read_text(encoding="utf-8"), path)}


def build_classes(pob_classes, db):
    """Class names: a PoB class joins the PoE2DB tree class with the same English name whose ascendancy
    ids include the PoB class's ascendancy ids; the localized names come from the class with those ids."""
    def find(data, asc_ids):
        for cls in data["classes"]:
            ids = {a["id"] for a in cls["ascendancies"]}
            if asc_ids and set(asc_ids) <= ids:
                return cls
    table, unjoined = {}, []
    for name, asc_ids in sorted(pob_classes.items()):
        found = {lang: find(data, asc_ids) for lang, data in db.items()}
        if None in found.values() or _plain(found["en"]["name"]) != name:
            unjoined.append(name)
            continue
        table[name] = {lang: _plain(found[lang]["name"]) for lang in LANGS}
    return table, {"pob_total": len(pob_classes), "matched": len(table), "unjoined": unjoined}


_RAW_TREE_STAT = re.compile(r"[ -Z\\^-~]+ \[-?\d+\]|[a-z0-9%+]+(?:_[a-z0-9%+]+)+")  # a stat without a text: "can see monster categories [1]"


def _drop_extra_lines(stats, count):
    """A localized node's stats without the lines its English node lacks: raw stats, then (only while
    there are more than `count`) the note 需要<ascendancy notable> of the nodes that notable opens.
    PoE2DB's cn tree file has both since 2026-12-26."""
    stats = [s for s in stats if not _RAW_TREE_STAT.fullmatch(s.strip())]
    while len(stats) > count and stats[-1].startswith("需要"):
        stats = stats[:-1]
    return stats


def load_poe2db_tree(tree_dir):
    """PoE2DB passive tree data (/data/passive-skill-tree/<ver>/data_<lang>.json) for us/cn/tw."""
    db = {lang: json.loads((Path(tree_dir) / f"data_{code}.json").read_text(encoding="utf-8"))
          for lang, code in (("en", "us"), ("zh_hans", "cn"), ("zh_hant", "tw"))}
    for lang in ("zh_hans", "zh_hant"):
        for ident, node in db[lang]["nodes"].items():
            us = db["en"]["nodes"].get(ident)
            if us and node.get("stats") and len(node["stats"]) != len(us.get("stats", [])):
                node["stats"] = _drop_extra_lines(node["stats"], len(us.get("stats", [])))
    _align_cn_lines(db["en"]["nodes"], db["zh_hans"]["nodes"])
    return db


_STAT_KEYWORD = re.compile(r"\[([^\]|]+)(?:\|[^\]]*)?\]")


_DAMAGE_WORDS = {"fire": "火焰", "cold": "冰霜", "lightning": "闪电", "chaos": "混沌", "physical": "物理"}


def _stat_signature(stat):
    """What a stat has in every language: its numbers, the ids of its [Keyword|shown text] marks and the
    damage types it names."""
    text = _plain(stat)
    return (Counter(v.lstrip("+-") for v in _VALUE.findall(text)), Counter(_STAT_KEYWORD.findall(stat)),
            Counter(en for en, zh in _DAMAGE_WORDS.items() if zh in text or re.search(rf"\b{en}\b", text, re.I)))


def _stat_distance(a, b):
    return sum(5 * sum(((x - y) + (y - x)).values()) if i == 0 else sum(((x - y) + (y - x)).values())
               for i, (x, y) in enumerate(zip(a, b)))


def _align_cn_lines(us_nodes, cn_nodes):
    """Put the cn nodes' stats in the us order. Since 2026-12-26 the cn tree file lists a node's stats in
    another order, so position alone would give a line its neighbour's text. One-line nodes pair up by
    themselves; in the others a line is paired by a wording already paired elsewhere, then by its numbers
    and keyword ids where one pairing is clearly the nearest, then as the last one left. A line that cannot
    be told apart keeps its English text (counted as unjoined, never guessed). Returns the unpaired lines."""
    def key(stat):
        return number_key(_plain(stat))

    def shape(stat):
        return _VALUE.sub("#", _plain(stat)).strip()

    known, todo = defaultdict(set), {}
    for ident, us in us_nodes.items():
        cn = cn_nodes.get(ident)
        us_stats, cn_stats = us.get("stats") or [], (cn or {}).get("stats") or []
        if not us_stats or len(us_stats) != len(cn_stats) or not any(map(_CJK.search, cn_stats)):
            continue
        if len(us_stats) == 1:
            known[key(us_stats[0])].add(shape(cn_stats[0]))
        else:
            todo[ident] = ({i: None for i in range(len(us_stats))}, set(range(len(cn_stats))))

    def pair(ident, i, j):
        slots, free = todo[ident]
        slots[i] = j
        free.discard(j)
        known[key(us_nodes[ident]["stats"][i])].add(shape(cn_nodes[ident]["stats"][j]))

    changed = True
    while changed:
        changed = False
        for ident, (slots, free) in todo.items():
            us_stats, cn_stats = us_nodes[ident]["stats"], cn_nodes[ident]["stats"]
            for i in [i for i, j in slots.items() if j is None]:
                hits = [j for j in free if shape(cn_stats[j]) in known.get(key(us_stats[i]), ())
                        and _stat_signature(cn_stats[j])[0] == _stat_signature(us_stats[i])[0]]
                if len({cn_stats[j] for j in hits}) == 1:
                    pair(ident, i, hits[0])
                    changed = True
            open_slots = [i for i, j in slots.items() if j is None]
            if len(open_slots) == 1:
                pair(ident, open_slots[0], next(iter(free)))
                changed = True
                continue
            signs = {j: _stat_signature(cn_stats[j]) for j in free}
            distance = {(i, j): _stat_distance(_stat_signature(us_stats[i]), signs[j]) for i in open_slots for j in free}
            for i in open_slots:
                j = min(free, key=lambda j: distance[i, j]) if free else None
                if j is None or j not in free:
                    continue
                others = [distance[i, k] for k in signs if k != j] + [distance[k, j] for k in open_slots if k != i]
                if distance[i, j] < min(others, default=distance[i, j] + 1):
                    pair(ident, i, j)
                    changed = True
    unpaired = []
    for ident, (slots, _free) in todo.items():
        us_stats, cn_stats = us_nodes[ident]["stats"], cn_nodes[ident]["stats"]
        cn_nodes[ident]["stats"] = [us_stats[i] if j is None else cn_stats[j] for i, j in sorted(slots.items())]
        unpaired += [(ident, us_stats[i]) for i, j in slots.items() if j is None]
    return unpaired


def overlay_tree_pages(db, pages):
    """Lay PoE2DB's cn pages (ops/poe2db_passive_pages.py) over its cn tree file where that file still has
    English names (the 1.0 data_cn.json is the us file): node pages by skill id, then ascendancy notables by
    ascendancy and English name, then the anoint list's notables by English name. The page's English name
    must be the tree node's. Stat lines are taken only when the page has as many lines as the us node, so
    the per-line join stays aligned; otherwise the name alone. Returns {source: nodes} counts."""
    counts = defaultdict(int)
    us_nodes, cn_nodes = db["en"]["nodes"], db["zh_hans"]["nodes"]
    ascendancies = {a.get("id"): _plain(a.get("name") or "") for c in db["en"].get("classes") or []
                    for a in c.get("ascendancies") or [] if isinstance(a, dict)}
    for ident, node in us_nodes.items():
        cn = cn_nodes.get(ident)
        name = _plain(node.get("name") or "")
        if cn is None or not name:
            continue
        named = bool(_CJK.search(cn.get("name") or ""))
        if named and all(_CJK.search(stat) for stat in cn.get("stats", [])):
            continue
        entry = pages.get("nodes", {}).get(str(ident))
        if not entry and node.get("ascendancyName"):
            asc = ascendancies.get(node["ascendancyName"], node["ascendancyName"])
            entry = pages.get("ascendancies", {}).get(f"{asc}/{name}")
        if not entry and (node.get("isNotable") or node.get("isKeystone")) and not node.get("ascendancyName"):
            entry = pages.get("notables", {}).get(name)
        if not entry or entry.get("en") != name or not _CJK.search(entry.get("zh_hans") or ""):
            continue
        new = dict(cn) if named else dict(cn, name=entry["zh_hans"])
        stats = _page_stats([_plain(stat) for stat in node.get("stats", [])], entry)
        if named and stats and len(stats) == len(cn["stats"]):  # only the lines the tree file left English
            stats = [have if _CJK.search(have) else page for have, page in zip(cn["stats"], stats)]
        elif named:
            continue
        if stats:
            new["stats"] = stats
        counts[entry.get("source", "pages") + ("+lines" if stats else "")] += 1
        cn_nodes[ident] = new
    return dict(sorted(counts.items()))


def _page_stats(us_lines, entry):
    """The page's cn lines in the tree's stat order. Pages list a node's lines in another order than the
    tree file, so each us stat takes the cn line whose English line on the page has the same number_key;
    a stat without one, or wrapped over several lines in the tree file, stays English (the per-line join
    needs the same line count in every language). A page without English lines is used only for
    one-line nodes."""
    zh, en = entry.get("lines") or [], entry.get("en_lines")
    if en is None:
        return list(zh) if len(zh) == len(us_lines) == 1 and "\n" not in us_lines[0] else None
    if len(en) != len(zh):
        return None
    index = defaultdict(list)
    for i, line in enumerate(en):
        index[number_key(_plain(line))].append(i)
    out, used = [], 0
    for line in us_lines:
        hits = [] if "\n" in line else index.get(number_key(line), [])
        if len(hits) == 1:
            out.append(zh[hits[0]])
            used += 1
        else:
            out.append(line)
    return out if used else None


def page_entry(name, pob_lines, page):
    """{en, zh_hans, lines} for a PoB node or option PoE2DB's tree file does not have (the 1.0 quest
    rewards and their choices), from its own cn page (ops/poe2db_passive_pages.py, keyed by
    PassiveSkillsHash). None unless the page's English name is the node's and its name is Chinese.
    Lines join as in overlay_tree_pages; a line the page cannot place stays None."""
    if not page or page.get("en") != name or not _CJK.search(page.get("zh_hans") or ""):
        return None
    cn = _page_stats(pob_lines, page) or [None] * len(pob_lines)
    templates = []
    for en, zh in zip(pob_lines, cn):
        found = _zh_template(en, zh) if zh and _CJK.search(zh) else None
        if found:
            template = {"key": number_key(en), "zh_hans": found[0]}
            if found[1]:
                template["order"] = {"zh_hans": found[1]}
            templates.append(template)
        else:
            templates.append(None)
    _whole_stats(pob_lines, templates)
    return {"en": name, "zh_hans": page["zh_hans"], "lines": templates, "zh_hans_source": PAGE_SOURCE}


def tree_node_kind(node):
    if node.get("ascendancyName"):
        return "ascendancy"
    for flag, kind in (("isKeystone", "keystone"), ("isJewelSocket", "jewel_socket"), ("isNotable", "notable"),
                       ("isOnlyImage", "mastery"), ("classesStart", "class_start")):
        if node.get(flag):
            return kind
    return "small"


_UNDERLINE = re.compile(r"<underline>\{([^}]*)\}")  # tree 1.0: Grants Skill: <underline>{Scapegoat}


def _plain(text):
    return _MARKUP.sub(r"\1", _UNDERLINE.sub(r"\1", text))


def _stat_lines(node):
    return [line for stat in node.get("stats", []) for line in _plain(stat).split("\n")]


def _zh_template(en_line, zh_line):
    """(zh template, order) or None. The zh line's numbers become '#' when they are the en line's
    numbers; order[i] is the en value index for the i-th '#' when the zh line reorders distinct
    values (None = same order)."""
    en_values = [v.lstrip("+-") for v in _VALUE.findall(en_line)]
    zh_values = [v.lstrip("+-") for v in _VALUE.findall(zh_line)]
    if zh_values == en_values:
        return _VALUE.sub("#", zh_line), None
    if sorted(zh_values) == sorted(en_values) and len(set(en_values)) == len(en_values):
        return _VALUE.sub("#", zh_line), [en_values.index(v) for v in zh_values]
    return _zh_template_words(en_line, zh_line) or _zh_template_unit(en_line, zh_line, en_values)


_PER_ONE = re.compile(r"(?:(?<=每)|(?<=每有 )|(?<=每消耗 ))1(?![\d.%])")
_ONE = re.compile(r"(?<![\d.+-])1(?![\d.%])")


def _zh_template_unit(en_line, zh_line, en_values):
    """_zh_template for a zh line that writes a unit the en line leaves out: 每1點力量 for
    \"per Strength\", 過去1秒 for \"in the past second\". That 1 stays literal in the template."""
    for pattern in (_PER_ONE,) + ((_ONE,) if "1" not in en_values else ()):
        masked = pattern.sub("\0", zh_line)
        if masked != zh_line:
            found = _zh_template(en_line, masked)
            if found:
                return found[0].replace("\0", "1"), found[1]
    return None


_NUMBER_WORDS = {"a": "1", "an": "1", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
                 "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10", "zero": "0"}
_BULLET = re.compile(r"^\s*\u2022\s*")


def _unbullet(line):
    return _BULLET.sub("", line)


def loose_key(line):
    """Fallback key inside one node: PoE2DB writes '1 additional Projectiles' and '• 1 Helmet socket'
    where PoB writes 'an additional Projectile' and '1 Helmet socket'. Bullets go, number words
    become digits and a plural 's' is dropped from every word."""
    words = _unbullet(line).split(" ")
    words = [_NUMBER_WORDS.get(w.lower(), w) for w in words]
    return " ".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
                    for w in number_key(" ".join(words)).split(" "))


def _loose_template(pob_line, en_line, zh_line):
    """zh template for a PoB line joined by loose_key. A PoB line without digits (its numbers are
    words) gets the PoE2DB zh line as it is, once its numbers are checked against the en line."""
    en_line, zh_line = _unbullet(en_line), _unbullet(zh_line)
    zh = _zh_template(en_line, zh_line)
    if zh is None:
        return None
    if not _VALUE.findall(pob_line):
        words = " ".join(_NUMBER_WORDS.get(w.lower(), w) for w in pob_line.split(" "))
        en_values = [v.lstrip("+-") for v in _VALUE.findall(en_line)]
        if [v.lstrip("+-") for v in _VALUE.findall(words)] != en_values:
            return None
        return zh_line, None
    if len(_VALUE.findall(pob_line)) != len(_VALUE.findall(en_line)):
        return None
    return zh


def _word_values(en_line, articles):
    """[(value, fixed)] of an English line in order; number words ('eight', and 'a'/'an' when
    `articles`) are fixed values: PoB writes no digit for them, so the template keeps them literal."""
    words = [w for w in _NUMBER_WORDS if articles or w not in ("a", "an")]
    pattern = re.compile(_VALUE.pattern + r"|\b(" + "|".join(words) + r")\b", re.I)
    return [(_NUMBER_WORDS[m.group(1).lower()], True) if m.group(1) else (m.group(0).lstrip("+-"), False)
            for m in pattern.finditer(en_line)]


def _zh_template_words(en_line, zh_line):
    """_zh_template for an en line that writes some numbers as words (none if it writes none)."""
    zh_values = [v.lstrip("+-") for v in _VALUE.findall(zh_line)]
    for articles in (False, True):
        en = _word_values(en_line, articles)
        if not any(fixed for _, fixed in en) or sorted(zh_values) != sorted(v for v, _ in en):
            continue
        if [v for v, _ in en] != zh_values and len({v for v, _ in en}) != len(en):
            continue
        free = [i for i, (_, fixed) in enumerate(en) if not fixed]
        taken, order, parts = set(), [], []
        last = 0
        for m in _VALUE.finditer(zh_line):
            k = next(i for i, (v, _) in enumerate(en) if v == m.group(0).lstrip("+-") and i not in taken)
            taken.add(k)
            parts.append(zh_line[last:m.start()])
            if en[k][1]:
                parts.append(m.group(0))
            else:
                parts.append("#")
                order.append(free.index(k))
            last = m.end()
        parts.append(zh_line[last:])
        return "".join(parts), (None if order == sorted(order) else order)
    return None


def _join_node(name, pob_lines, found):
    """({en, zh names when the English names agree, lines}, problems) for one PoB node or option
    against its PoE2DB node in every language (found = {lang: node})."""
    problems = set()
    entry = {"en": name}
    if _plain(found["en"]["name"]) == name:
        entry.update({lang: _plain(found[lang]["name"]) for lang in LANGS})
    else:
        problems.add("name_differs")
    lines = {lang: _stat_lines(found[lang]) for lang in found}
    templates = [None] * len(pob_lines)
    if len({len(v) for v in lines.values()}) != 1:
        problems.add("zh_line_count_differs")
    else:
        index, loose = defaultdict(list), defaultdict(list)
        for i, line in enumerate(lines["en"]):
            index[number_key(line)].append(i)
            loose[loose_key(line)].append(i)
        for n, line in enumerate(pob_lines):
            # PoB writes "Spirit Reservation Efficiency" where PoE2DB still has "... of Skills".
            hits = index.get(number_key(line), []) or index.get(number_key(line) + " of skills", [])
            if len(hits) == 1:
                zh = {lang: _zh_template(lines["en"][hits[0]], lines[lang][hits[0]]) for lang in LANGS}
            else:
                hits = [] if hits else loose.get(loose_key(line), [])
                if len(hits) != 1:
                    problems.add("stat_lines_differ")
                    continue
                zh = {lang: _loose_template(line, lines["en"][hits[0]], lines[lang][hits[0]]) for lang in LANGS}
            zh = _translated(zh)
            if None in zh.values():
                problems.add("zh_numbers_differ")
                zh = {lang: t for lang, t in zh.items() if t is not None}
            if not zh:
                continue
            templates[n] = {"key": number_key(line), **{lang: t for lang, (t, _) in zh.items()}}
            order = {lang: o for lang, (_, o) in zh.items() if o}
            if order:
                templates[n]["order"] = order
        _whole_stats(pob_lines, templates)
    if None in templates and _rewrap(pob_lines, templates, found):
        problems -= {"zh_numbers_differ", "zh_line_count_differs", "stat_lines_differ"}
    entry["lines"] = templates
    return entry, problems


def _groups(pob_lines):
    """(start, end) of each stat: a continuation line starts lower case."""
    starts = [n for n, line in enumerate(pob_lines) if n == 0 or not line[:1].islower()]
    return list(zip(starts, starts[1:] + [len(pob_lines)]))


def _cut(template, owners, count):
    """Cut a zh stat template into `count` pieces for PoB's lines: owners[i] is the PoB line of the
    i-th '#'. A piece ends after the last '#' of its line (and the unit glued to it), at the next
    comma when there is one; a piece is never empty or punctuation alone. None when that cannot be done."""
    if owners != sorted(owners):
        return None
    marks = [m.start() for m in re.finditer("#", template)]
    pieces, start = [], 0
    for line in range(count - 1):
        own = [marks[i] for i, o in enumerate(owners) if o <= line]
        later = [marks[i] for i, o in enumerate(owners) if o > line]
        low = max((own[-1] + 1) if own else 0, start + 1)
        high = later[0] if later else len(template) - 1
        while low < high and template[low] in "%秒層点點個个次倍":
            low += 1
        if low > high:
            return None
        comma = template.find("，", low, high)
        cut = comma + 1 if comma != -1 else low if own else high
        pieces.append(template[start:cut])
        start = cut
    pieces.append(template[start:])
    return pieces if all(re.search(r"\w", piece) for piece in pieces) else None


def _rewrap(pob_lines, templates, found):
    """Stats PoE2DB's zh text wraps at other places than PoB's English: join the stat as a whole and
    give each PoB line the piece of the zh sentence that holds that line's numbers. Returns True
    when no line is left without a template."""
    entries = {lang: [_plain(stat) for stat in found[lang].get("stats", [])] for lang in found}
    if len({len(v) for v in entries.values()}) != 1:
        return False
    joined = defaultdict(list)
    for i, stat in enumerate(entries["en"]):
        joined[number_key(stat.replace("\n", " "))].append(i)
    for start, end in _groups(pob_lines):
        if None not in templates[start:end]:
            continue
        lines = pob_lines[start:end]
        hits = joined.get(number_key(" ".join(lines)), [])
        if len(hits) != 1:
            continue
        en = entries["en"][hits[0]].replace("\n", " ")
        owners_by_value = [n for n, line in enumerate(lines) for _ in _VALUE.findall(line)]
        made = [{"key": number_key(line)} for line in lines]
        for lang in LANGS:
            zh = _translated({lang: _zh_template(en, entries[lang][hits[0]].replace("\n", ""))}).get(lang)
            if not zh or zh[0].count("#") != len(owners_by_value):
                continue
            order = zh[1] or list(range(len(owners_by_value)))
            pieces = _cut(zh[0], [owners_by_value[i] for i in order], len(lines))
            if not pieces:
                continue
            taken = 0
            for n, piece in enumerate(pieces):
                first = owners_by_value.index(n) if n in owners_by_value else 0
                local = [i - first for i in order[taken:taken + piece.count("#")]]
                taken += piece.count("#")
                made[n][lang] = piece
                if local != sorted(local):
                    made[n].setdefault("order", {})[lang] = local
        if all(any(lang in line for lang in LANGS) for line in made):
            templates[start:end] = made
    return None not in templates


def _translated(zh):
    """zh templates without the languages PoE2DB still serves in English for this line (its cn tree
    at a season start); fill_simplified gives those the Traditional text."""
    return {lang: t for lang, t in zh.items() if t is None or _CJK.search(t[0]) or not re.search("[A-Za-z]{2}", t[0])}


def _whole_stats(pob_lines, templates):
    """A stat wrapped over several lines (continuations start lowercase) is used whole or not at all."""
    start = 0
    for n in range(1, len(pob_lines) + 1):
        if n == len(pob_lines) or not pob_lines[n][:1].islower():
            if None in templates[start:n]:
                templates[start:n] = [None] * (n - start)
            else:
                # A language missing on one line of the stat is dropped from the whole stat.
                missing = {lang for t in templates[start:n] for lang in LANGS if lang not in t}
                for i in range(start, n):
                    for lang in missing:
                        templates[i].pop(lang, None)
                        if templates[i].get("order"):
                            templates[i]["order"].pop(lang, None)
                    if not any(lang in templates[i] for lang in LANGS):
                        templates[i] = None
            start = n


def _unwrap(value):
    return {k: _unwrap(v) for k, v in value["fields"].items()} if isinstance(value, dict) and "fields" in value else value


def build_node_options(pob_nodes, db, pages=None):
    """Switchable node alternatives (PoB node.options: attribute choices keyed 1..n, class/ascendancy
    variants keyed by name). Their ids are not PoE2DB node ids, so the name comes from the PoE2DB
    nodes with the same English name and each stat line from PoE2DB tree lines with the same
    number_key; either is used only when every PoE2DB occurrence gives the same zh text."""
    db_nodes = {lang: data["nodes"] for lang, data in db.items()}
    # Per language: a language PoE2DB still serves in English on some nodes (its cn tree at a season
    # start, partly filled from its cn pages) does not make the other nodes' text ambiguous.
    names = defaultdict(lambda: defaultdict(set))
    # The same English name with the same stat lines: PoE2DB names small nodes by what they do, so one English
    # name ("Life Regeneration") can carry two zh names, one for "Regenerate #% of maximum Life per second" and
    # one for "#% increased Life Regeneration rate". An option whose name is ambiguous takes the name of the
    # PoE2DB nodes with its own lines when those agree.
    names_by_lines = defaultdict(lambda: defaultdict(set))
    line_index = defaultdict(lambda: defaultdict(set))
    for ident, node in db_nodes["en"].items():
        found = {lang: nodes.get(ident) for lang, nodes in db_nodes.items()}
        if "name" not in node or None in found.values():
            continue
        lines = {lang: _stat_lines(found[lang]) for lang in found}
        line_keys = tuple(number_key(line) for line in lines["en"])
        for lang in LANGS:
            zh_name = _plain(found[lang]["name"])
            if _CJK.search(zh_name):
                names[_plain(node["name"])][lang].add(zh_name)
                names_by_lines[(_plain(node["name"]), line_keys)][lang].add(zh_name)
        for i, line in enumerate(lines["en"]):
            for lang in LANGS:
                if len(lines[lang]) != len(lines["en"]):
                    continue
                zh = _translated({lang: _zh_template(line, lines[lang][i])})
                if zh.get(lang):
                    line_index[number_key(line)][lang].add(json.dumps(zh[lang], ensure_ascii=False))
    hosts, options = {}, {}
    overlay_only = 0
    for host, node in sorted(pob_nodes.items(), key=lambda kv: int(kv[0])):
        if not node.get("options"):
            continue
        hosts[host] = {}
        for key, option in node["options"].items():
            option = _unwrap(option)
            ident = option.get("id")
            # Quest reward choices carry an effectId (a passive hash) in place of an id; they are not on
            # PoE2DB's tree file, only on their own pages (keyed by that hash).
            effect = option.get("effectId")
            if ident is None and effect is not None and ((pages or {}).get(str(effect)) or {}).get("en") == option.get("name"):
                ident = effect
            if ident is None:  # frame overlay only: the host node's own text is shown
                overlay_only += 1
                continue
            hosts[host][str(key)] = str(ident)
            options.setdefault(str(ident), option)
    table, unjoined = {}, {}
    lines_total = lines_matched = names_matched = 0
    for ident, option in sorted(options.items(), key=lambda kv: int(kv[0])):
        pob_lines = [line for i in sorted(option.get("stats") or {}) for line in option["stats"][i].split("\n")]
        from_page = page_entry(option["name"], pob_lines, (pages or {}).get(ident))
        if from_page and option["name"] not in names:
            # Not on PoE2DB's tree (quest reward choices): the option's own cn page.
            table[ident] = from_page
            names_matched += 1
            lines_total += len(pob_lines)
            lines_matched += sum(t is not None for t in from_page["lines"])
            missing = [line for line, t in zip(pob_lines, from_page["lines"]) if t is None]
            if missing:
                unjoined[ident] = {"en": option["name"], "problems": ["lines_unjoined"], "lines": missing}
            continue
        entry = {"en": option["name"]}
        problems = []
        zh_names = names.get(option["name"], {})
        unique = {lang: next(iter(v)) for lang, v in zh_names.items() if len(v) == 1}
        if zh_names and len(unique) != len(zh_names):
            same_lines = names_by_lines.get((option["name"], tuple(number_key(line) for line in pob_lines)), {})
            if same_lines and all(len(v) == 1 for v in same_lines.values()) and set(same_lines) == set(zh_names):
                zh_names, unique = same_lines, {lang: next(iter(v)) for lang, v in same_lines.items()}
        if unique and len(unique) == len(zh_names):
            entry.update(unique)
            names_matched += 1
        else:
            problems.append("name_ambiguous" if zh_names else "name_not_in_poe2db")
        templates = []
        for line in pob_lines:
            key = number_key(line)
            found = line_index.get(key, {})
            hits = {lang: json.loads(next(iter(v))) for lang, v in found.items() if len(v) == 1}
            template = None
            if hits and len(hits) == len(found):
                template = {"key": key, **{lang: t for lang, (t, _) in hits.items()}}
                order = {lang: o for lang, (_, o) in hits.items() if o}
                if order:
                    template["order"] = order
            templates.append(template)
        _whole_stats(pob_lines, templates)
        missing = [line for line, t in zip(pob_lines, templates) if t is None]
        if missing:
            problems.append("lines_unjoined")
        entry["lines"] = templates
        table[ident] = entry
        lines_total += len(pob_lines)
        lines_matched += len(pob_lines) - len(missing)
        if problems:
            unjoined[ident] = {"en": option["name"], "problems": problems, "lines": missing}
    report = {"hosts": len(hosts), "option_slots": sum(len(v) for v in hosts.values()), "overlay_only": overlay_only,
              "pob_total": len(options), "matched": len(options) - len(unjoined), "missing": len(unjoined),
              "name_matched": names_matched, "lines_total": lines_total, "lines_matched": lines_matched,
              "unjoined": unjoined}
    return {"hosts": {host: slots for host, slots in hosts.items() if slots}, "options": table}, report


def build_passives(pob_nodes, pob_ascendancies, db, pob_classes=None, pages=None):
    """Join PoB tree nodes to PoE2DB nodes by skill id. Names only when the English names agree;
    stat lines by number_key within the node, so value changes between versions keep the template."""
    db_nodes = {lang: data["nodes"] for lang, data in db.items()}
    table = {}
    kinds = {k: {"pob_total": 0, "matched": 0, "name_matched": 0, "lines_total": 0, "lines_matched": 0}
             for k in TREE_KINDS}
    reasons = defaultdict(list)
    for ident, node in sorted(pob_nodes.items(), key=lambda kv: int(kv[0])):
        kind = tree_node_kind(node)
        stats = kinds[kind]
        stats["pob_total"] += 1
        pob_lines = node["stats"]
        stats["lines_total"] += len(pob_lines)
        found = {lang: nodes.get(ident) for lang, nodes in db_nodes.items()}
        if None in found.values():
            # PoE2DB's tree file lacks the 1.0 quest reward nodes; their own cn pages have them.
            entry = page_entry(node.get("name", ""), pob_lines, (pages or {}).get(ident))
            if entry is None:
                reasons["not_in_poe2db"].append(ident)
                continue
            table[ident] = {"kind": kind, **entry}
            stats["name_matched"] += 1
            stats["lines_matched"] += sum(t is not None for t in entry["lines"])
            if None in entry["lines"]:
                reasons["lines_from_page_unjoined"].append(ident)
            else:
                stats["matched"] += 1
            reasons["from_node_page"].append(ident)
            continue
        entry, problems = _join_node(node.get("name", ""), pob_lines, found)
        entry = {"kind": kind, **entry}
        if "name_differs" not in problems:
            stats["name_matched"] += 1
        for problem in problems:
            reasons[problem].append(ident)
        table[ident] = entry
        stats["lines_matched"] += sum(t is not None for t in entry["lines"])
        if not problems:
            stats["matched"] += 1
    db_asc = {lang: {a["id"]: _plain(a["name"]) for c in data["classes"] for a in c["ascendancies"] if a.get("name")}
              for lang, data in db.items()}
    ascendancies = {name: {lang: db_asc[lang][internal] for lang in LANGS}
                    for internal, name in pob_ascendancies.items()
                    if db_asc["en"].get(internal) == name and all(internal in db_asc[lang] for lang in LANGS)}
    for ident, entry in table.items():
        # A start node PoB names after its ascendancy, under an older name on PoE2DB.
        if pob_nodes[ident].get("isAscendancyStart") and "zh_hans" not in entry and entry["en"] in ascendancies:
            entry.update(ascendancies[entry["en"]])
    node_options, option_report = build_node_options(pob_nodes, db, pages)
    classes, class_report = build_classes(pob_classes or {}, db)
    report = {"pob_total": len(pob_nodes), "matched": sum(k["matched"] for k in kinds.values()),
              "missing": len(pob_nodes) - sum(k["matched"] for k in kinds.values()), "ambiguous": 0,
              "poe2db_only": len(set(db_nodes["en"]) - set(pob_nodes) - {"root"}),
              "by_kind": kinds, "reasons": {k: len(v) for k, v in sorted(reasons.items())},
              "reason_ids": dict(sorted(reasons.items())),
              "ascendancies": {"pob_total": len(pob_ascendancies), "matched": len(ascendancies)},
              "classes": class_report, "options": option_report}
    return {"nodes": table, "ascendancies": ascendancies, "classes": classes, "node_options": node_options}, report


def build(terms_dir, pob_root, pob_commit, tree_dir=None, trade=None, zh_tw=None, tree_pages=None, zh_hant=None):
    tables = load_terms(terms_dir)
    mods_table = tables.pop("mods")["mods"]
    gems, gem_report = build_gems(tables, load_pob_gem_keys(pob_root))
    mods, mod_report = build_mods(mods_table, load_pob_mod_lines(pob_root))
    lines, line_conflicts = build_line_index(mods)
    mod_report["line_index"] = {"keys": len(lines), "ambiguous": len(line_conflicts)}
    # Keys the display layer already translates; a key PoE2DB translates two ways (line_conflicts)
    # shows English there, so the sources below may fill it.
    known_keys = set(lines)
    if trade and Path(trade).is_file():
        # Lines PoE2DB has no template for (mods it lacks, unique lines): the official Simplified
        # text of the Tencent trade site, marked source "tencent-trade".
        templates, trade_conflicts = load_trade_templates(trade)
        pob_lines = [line for entries in load_pob_mod_lines(pob_root).values() for ls in entries.values()
                     for line in ls] + sorted(load_pob_unique_lines(pob_root))
        trade_lines, trade_report = build_trade_lines(templates, pob_lines, known_keys)
        lines.update(trade_lines)
        skill_levels = build_skill_level_lines(gems["gems"], known_keys | set(trade_lines))
        lines.update(skill_levels)
        trade_report["skill_levels_from_gem_names"] = len(skill_levels)
        mod_report["line_index"]["tencent_trade"] = {**trade_report, "trade_templates": len(templates),
                                                     "trade_ambiguous": len(trade_conflicts)}
    bases, base_report = _by_name(tables, "base_types", load_pob_base_names(pob_root))
    uniques, unique_report = build_uniques(tables, load_pob_unique_names(pob_root))
    meta = {"format": FORMAT, "pob_commit": pob_commit, "terms_version": "poe2db-1.0", "languages": list(LANGS)}
    passives = passive_report = None
    if tree_dir:
        version = pob_tree_version(pob_root)
        db = load_poe2db_tree(tree_dir)
        pages_report, page_nodes = None, None
        if tree_pages and Path(tree_pages).is_file():
            page_table = json.loads(Path(tree_pages).read_text(encoding="utf-8"))
            pages_report = overlay_tree_pages(db, page_table)
            page_nodes = page_table.get("nodes") or {}
        passives, passive_report = build_passives(*load_pob_tree(pob_root, version), db,
                                                  pob_classes=load_pob_classes(pob_root, version), pages=page_nodes)
        tree_meta = {"pob_tree_version": version, "poe2db_tree": POE2DB_TREE_URL}
        if pages_report is not None:
            passive_report["zh_hans_from_pages"] = pages_report
        previous = Path(tree_dir) / "previous"
        if previous.is_dir():  # the tree files of the season before, kept by hand at a season start
            pob_tree = load_pob_tree(pob_root, version)
            older, _ = build_passives(*pob_tree, load_poe2db_tree(previous),
                                      pob_classes=load_pob_classes(pob_root, version))
            passive_report["zh_hans_from_previous_tree"] = keep_simplified(passives, older)
        passives = {**meta, **tree_meta, **passives}
        passive_report = {**tree_meta, **passive_report}
    # Lines PoE2DB translates in another table (a passive's stat line, a unique's line) but has no item
    # mod template for: the same PoE2DB text, marked "poe2db-tree" / "poe2db-uniques".
    table_lines = build_table_lines(passives, uniques, set(lines) | known_keys)
    lines.update(table_lines)
    mod_report["line_index"]["poe2db_tables"] = dict(sorted(Counter(e["source"] for e in table_lines.values()).items()))
    opposite = build_opposite_lines(lines, known_keys)
    lines.update(opposite)
    mod_report["line_index"]["opposite_verb"] = len(opposite)
    item_pages = (json.loads(Path(tree_pages).read_text(encoding="utf-8")).get("items", {})
                  if tree_pages and Path(tree_pages).is_file() else {})

    def page_names(kind):
        return {en: e["zh_hans"] for en, e in item_pages.items() if e.get("kind") == kind and _CJK.search(e.get("zh_hans") or "")}

    # Names the item class pages left in English on the cn side: the item's own cn page, else (below) Traditional.
    for report, kind, entries in ((gem_report, "gem", list(gems["gems"].values()) + list(gems["skills"].values())),
                                  (base_report, "base", list(bases.values())), (unique_report, "unique", list(uniques.values()))):
        pages, english = page_names(kind), set()
        for entry in entries:
            en = entry.get("en")
            if en and not _CJK.search(entry.get("zh_hans") or "") and _CJK.search(entry.get("zh_hant") or ""):
                if en in pages:
                    entry.update(zh_hans=pages[en], zh_hans_source=PAGE_SOURCE)
                else:
                    english.add(en)
        report["zh_hans_english_names"] = sorted(english)
    fallback = None
    if zh_tw and Path(zh_tw).is_file():
        # Last source, for what PoE2DB and the trade site leave out: Traditional (i18n zh_TW), each
        # entry marked "source": "i18n-zh_TW"; fill_simplified below shows it in the Simplified UI too.
        candidates = json.loads(Path(zh_tw).read_text(encoding="utf-8"))
        names = candidates["names"]
        skill_names = load_trade_skill_names(trade) if trade and Path(trade).is_file() else {}
        missing_gems = {key: {"en": fields.get("name"), "grantedEffectId": fields.get("grantedEffectId")}
                        for key, fields in load_pob_gem_keys(pob_root).items()
                        if key not in gems["gems"] and fields.get("name") and "{" not in fields["name"]}
        gem_report["missing_names"] = sorted({e["en"] for e in missing_gems.values()})
        gem_report["fallback"] = add_name_fallbacks(missing_gems, names["gems"], skill_names, page_names("gem"))
        added = {k: v for k, v in missing_gems.items() if "source" in v}
        gems["gems"].update(added)
        for entry in added.values():
            if entry["grantedEffectId"] and entry["grantedEffectId"] not in gems["skills"]:
                gems["skills"][entry["grantedEffectId"]] = {k: entry[k] for k in ("en",) + LANGS if k in entry}
        missing = {n: {} for n in base_report["missing_names"]}
        base_report["fallback"] = add_name_fallbacks(missing, names["bases"], pages=page_names("base"))
        bases.update({k: v for k, v in missing.items() if v})
        missing = {n: {"lines": {}} for n in unique_report["missing_names"]}
        unique_report["fallback"] = add_name_fallbacks(missing, names["uniques"], pages=page_names("unique"))
        uniques.update({k: v for k, v in missing.items() if "source" in v})
        taken = {key: {**entry, "source": ZH_TW_SOURCE} for key, entry in candidates["lines"].items()
                 if key not in lines and key not in known_keys}
        lines.update(taken)
        mod_report["line_index"]["zh_tw_fallback"] = len(taken)
        # Node names PoB shows under another id than the tree's: PoE2DB's text for the same English name
        # where the tree has one translation, else the Traditional name.
        tree_names = tree_name_index(passives)
        node_names = {}
        for en, zh in sorted(names["node_names"].items()):
            found = tree_names.get(en)
            node_names[en] = ({**found, "source": "poe2db-tree"} if found
                              else {"zh_hant": zh, "source": ZH_TW_SOURCE})
        fallback = {"source": candidates["source"], "node_names": node_names}
    if zh_hant and Path(zh_hant).is_file():
        candidates = json.loads(Path(zh_hant).read_text(encoding="utf-8"))["lines"]
        nodes = [(e["en"], e["zh_hant"]) for group in ((passives or {}).get("nodes", {}), (fallback or {}).get("node_names", {}))
                 for e in [{"en": k, **v} for k, v in group.items()] if e.get("zh_hant")]
        poe2db_lines = defaultdict(list)
        for unique in uniques.values():
            for key, line in (unique.get("lines") or {}).items():
                poe2db_lines[key].append(line)
        for node in [*(passives or {}).get("nodes", {}).values(),
                     *(passives or {}).get("node_options", {}).get("options", {}).values()]:
            for line in node.get("lines") or []:
                if isinstance(line, dict):
                    poe2db_lines[line["key"]].append(line)
        mod_report["line_index"]["zh_hant"] = {
            **fill_traditional_lines(lines, gems["gems"], nodes, candidates, poe2db_lines),
            "simplified_only": sum(not e.get("zh_hant") for e in lines.values())}
    mod_report["line_index"]["zh_hant_cut"] = drop_cut_traditional(lines) + sum(
        drop_cut_traditional(unique.get("lines") or {}) for unique in uniques.values())
    out = {"gems": {**meta, **gems}, "mods": {**meta, "mods": mods, "lines": lines},
           "bases": {**meta, "bases": bases}, "uniques": {**meta, "uniques": uniques}}
    coverage = {**meta, "gems": gem_report, "mods": mod_report, "bases": base_report, "uniques": unique_report}
    if fallback:
        out["fallback"] = {**meta, **fallback}
        coverage["fallback"] = {"node_names": len(fallback["node_names"]),
                                "by_source": dict(sorted(Counter(e["source"] for e in fallback["node_names"].values())
                                                         .items()))}
    if passives is not None:
        out["passives"] = passives
        coverage["passives"] = passive_report
    for name, table in out.items():
        coverage[name]["zh_hans_from_zh_hant"] = fill_simplified(table)
    return out, coverage


def _genuine(entry, lang="zh_hans"):
    text = entry.get(lang) if isinstance(entry, dict) else None
    return text if isinstance(text, str) and _CJK.search(text) else None


def tree_name_index(passives):
    """English node name -> {zh_hans, zh_hant} when every tree node and option with that name that has
    PoE2DB text agrees (Simplified required). Read before fill_simplified."""
    found = defaultdict(lambda: defaultdict(set))
    if passives:
        entries = list(passives.get("nodes", {}).values()) + list(passives.get("node_options", {}).get("options", {}).values())
        for entry in entries:
            for lang in LANGS:
                if entry.get("en") and _genuine(entry, lang):
                    found[entry["en"]][lang].add(entry[lang])
    out = {}
    for en, langs in found.items():
        if len(langs.get("zh_hans", ())) == 1:
            out[en] = {lang: next(iter(v)) for lang, v in langs.items() if len(v) == 1}
    return out


def build_table_lines(passives, uniques, known):
    """Item line keys no mod template covers, from PoE2DB's passive lines (tree, cn pages, the season
    before), else from unique lines with the same number_key. Only a key with one Simplified text (and
    order) in that table, whatever its colons, or one most passives use, and as many '#' as the key. Read before fill_simplified, so the text is PoE2DB's."""
    found = defaultdict(lambda: defaultdict(Counter))
    if passives:
        entries = list(passives.get("nodes", {}).values()) + list(passives.get("node_options", {}).get("options", {}).values())
        for entry in entries:
            for line in entry.get("lines") or []:
                if isinstance(line, dict) and _genuine(line):
                    found[line["key"]]["poe2db-tree"][_line_value(line)] += 1
    for unique in (uniques or {}).values():
        for key, line in (unique.get("lines") or {}).items():
            if _genuine(line):
                found[key]["poe2db-uniques"][_line_value(line)] += 1
    table = {}
    for key, by_source in sorted(found.items()):
        if key in known:
            continue
        source = "poe2db-tree" if "poe2db-tree" in by_source else "poe2db-uniques"
        values = by_source[source]
        hans = Counter()
        for text, count in values.items():
            hans[_hans_order(json.loads(text))] += count
        (chosen, most), *others = hans.most_common()
        if others and (source != "poe2db-tree" or most == others[0][1]):
            continue
        value = next(v for v in map(json.loads, sorted(values)) if _hans_order(v) == chosen)
        if value["zh_hans"].count("#") != key.count("#"):
            continue
        table[key] = {**value, "source": source}
    return table


def _hans_order(value):
    return re.sub(r"\s*[:：]\s*", ":", value["zh_hans"]), str(value.get("order", {}).get("zh_hans"))


def _line_value(line):
    value = {lang: line[lang] for lang in LANGS if _genuine(line, lang)}
    order = {lang: o for lang, o in (line.get("order") or {}).items() if lang in value}
    if order:
        value["order"] = order
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def keep_simplified(new, old):
    """Simplified text PoE2DB had for the same English text in the tree of the season before, for
    entries its current cn tree leaves in English: same node name, same stat line key. Returns the count."""
    kept = 0
    if isinstance(new, dict) and isinstance(old, dict):
        hans = old.get("zh_hans")
        if (isinstance(hans, str) and _CJK.search(hans) and not _CJK.search(new.get("zh_hans") or "")
                and (new.get("en"), new.get("key")) == (old.get("en"), old.get("key"))):
            new["zh_hans"] = hans
            order = (old.get("order") or {}).get("zh_hans")
            if order:
                new.setdefault("order", {})["zh_hans"] = order
            elif isinstance(new.get("order"), dict):
                new["order"].pop("zh_hans", None)
            kept += 1
        kept += sum(keep_simplified(v, old[k]) for k, v in new.items() if k in old)
    elif isinstance(new, list) and isinstance(old, list):
        by_key = {item["key"]: item for item in old if isinstance(item, dict) and "key" in item}
        kept += sum(keep_simplified(item, by_key[item["key"]]) for item in new
                    if isinstance(item, dict) and item.get("key") in by_key)
    return kept


def fill_simplified(value):
    """Simplified where PoE2DB has it, else Traditional: an entry whose zh_hans is absent or still
    English (PoE2DB's cn pages at a season start) shows its zh_hant text. Returns how many were filled.
    Rerunning after PoE2DB translates the entry puts the Simplified text back."""
    filled = 0
    if isinstance(value, dict):
        hant = value.get("zh_hant")
        if isinstance(hant, str) and _CJK.search(hant) and not _CJK.search(value.get("zh_hans") or ""):
            value["zh_hans"] = hant
            order = value.get("order")
            if isinstance(order, dict):
                order.pop("zh_hans", None)
                if "zh_hant" in order:
                    order["zh_hans"] = order["zh_hant"]
            filled += 1
        filled += sum(fill_simplified(v) for v in value.values())
    elif isinstance(value, list):
        filled += sum(fill_simplified(v) for v in value)
    return filled


def summary_lines(coverage):
    rows = [f"PoB {coverage['pob_commit'][:7]} vs {coverage['terms_version']}",
            "category  pob_total  matched  missing  ambiguous  poe2db_only"]
    for cat in ("gems", "mods", "bases", "uniques", "passives"):
        if cat not in coverage:
            continue
        r = coverage[cat]
        rows.append(f"{cat:<9} {r['pob_total']:>9}  {r['matched']:>7}  {r['missing']:>7}  {r['ambiguous']:>9}  "
                    f"{r['poe2db_only']:>11}")
    for name, r in coverage["mods"]["by_file"].items():
        rows.append(f"  {name:<17} {r['pob_total']:>6}  {r['matched']:>7}  {r['missing']:>7}  {r['ambiguous']:>9}")
    trade = coverage["mods"].get("line_index", {}).get("tencent_trade")
    if trade:
        rows.append(f"mod lines from the Tencent trade site (Simplified): {trade['from_tencent_trade']} of "
                    f"{trade['pob_keys_without_poe2db']} PoB line keys PoE2DB has no template for")
    opposite = coverage["mods"].get("line_index", {}).get("opposite_verb")
    if opposite:
        rows.append(f"mod lines with the opposite verb (reduced/less from increased/more and back): {opposite}")
    if "passives" in coverage:
        p = coverage["passives"]
        rows.append(f"passives: PoB tree {p['pob_tree_version']} vs {p['poe2db_tree']} "
                    "(matched = name and every stat line)")
        rows.append("  kind          pob_total  matched  name_matched  lines_total  lines_matched")
        for kind, r in p["by_kind"].items():
            rows.append(f"  {kind:<13} {r['pob_total']:>9}  {r['matched']:>7}  {r['name_matched']:>12}  "
                        f"{r['lines_total']:>11}  {r['lines_matched']:>13}")
        rows.append("  reasons: " + ", ".join(f"{k} {v}" for k, v in p["reasons"].items()))
        rows.append(f"  ascendancy names: {p['ascendancies']['matched']}/{p['ascendancies']['pob_total']}")
        if "classes" in p:
            rows.append(f"  class names: {p['classes']['matched']}/{p['classes']['pob_total']}"
                        + (f" (unjoined: {', '.join(p['classes']['unjoined'])})" if p["classes"]["unjoined"] else ""))
        o = p["options"]
        rows.append(f"  node options: {o['hosts']} host nodes, {o['option_slots']} slots ({o['overlay_only']} overlay-only); "
                    f"distinct options {o['matched']}/{o['pob_total']}, names {o['name_matched']}, "
                    f"lines {o['lines_matched']}/{o['lines_total']}")
        for ident, u in o["unjoined"].items():
            rows.append(f"    unjoined {ident} {u['en']} [{', '.join(u['problems'])}]" +
                        (": " + " / ".join(u["lines"]) if u["lines"] else ""))
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--terms", required=True)
    parser.add_argument("--pob", required=True)
    parser.add_argument("--pob-commit", default=None, help="defaults to sources/pob.json commit")
    parser.add_argument("--out", required=True)
    parser.add_argument("--tree", help="dir with PoE2DB data_us/cn/tw.json passive tree files")
    parser.add_argument("--tree-pages", default=str(Path(__file__).resolve().parent.parent / "data" / "terms" / "poe2db-1.0"
                                                    / "pages" / "passive_pages.json"),
                        help="Simplified passive names/lines and item names from PoE2DB's cn pages (ops/poe2db_passive_pages.py), "
                             "laid over a cn tree file that is still English")
    parser.add_argument("--trade", default=str(Path(__file__).resolve().parent.parent / "data" / "trade" / "stats.json"),
                        help="Tencent trade stats (en/zh with '#') for lines PoE2DB has no template for")
    parser.add_argument("--zh-tw", default=str(Path(__file__).resolve().parent.parent / "data" / "terms" / "zh-tw-fallback"
                                                / "candidates.json"),
                        help="Traditional fallback (ops/zh_tw_fallback_prep.py) for names and lines still missing")
    parser.add_argument("--zh-hant", default=str(Path(__file__).resolve().parent.parent / "data" / "terms" / "zh-hant-lines"
                                                  / "candidates.json"),
                        help="Traditional text (ops/zh_hant_lines_prep.py) for mod lines with Simplified only")
    args = parser.parse_args(argv)
    commit = args.pob_commit or json.loads(
        (Path(__file__).resolve().parent.parent / "sources" / "pob.json").read_text(encoding="utf-8"))["commit"]
    out, coverage = build(args.terms, args.pob, commit, args.tree, args.trade, args.zh_tw, args.tree_pages,
                          args.zh_hant)
    dest = Path(args.out)
    dest.mkdir(parents=True, exist_ok=True)
    for name, data in {**out, "coverage": coverage}.items():
        (dest / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                          encoding="utf-8")
    text = "\n".join(summary_lines(coverage)) + "\n"
    (dest / "coverage.txt").write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
