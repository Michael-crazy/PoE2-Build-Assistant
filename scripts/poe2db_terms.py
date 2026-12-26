"""Build PoE2DB Simplified / Traditional Chinese / English term tables from cached pages.

Reads pages through the shared PoE2DB fetcher (``scripts/poe2db_fetch.py``: cache
``manifest.json``, ``us|cn|tw/<Class>.html``), offline unless ``--fetch`` is given (then
missing pages are fetched 4 s apart into the cache), plus optional ``poecharm/zh-rCN``. Item class pages embed a ``new ModsView({...})`` JSON object; the
us, cn and tw lists are in the same order, so mods pair by section and index and are
checked against each other. Base items, uniques and gems pair by href slug.

Output: one ``<class>.json`` per page (mods by ID, rune socketables, base types,
uniques, or gems) and, when several classes are built, ``mods.json``: every mod ID
once with its templates and the classes it appears on, for reverse matching.

Usage:
  python3 scripts/poe2db_terms.py --cache DIR [--fetch] --pob /tmp/poe2-pob-source \
      --out data/terms/poe2db-1.0 --evidence reports/poe2db-terms Rings
"""

import argparse
import ast
import csv
import hashlib
import html
import json
import re
import sys
import unicodedata
import urllib.parse
from collections import Counter
from pathlib import Path

import poe2db_fetch
from item_text import CJK, skeleton

FETCH = False   # --fetch: let _read_pages fetch pages missing from the cache
_FETCHERS = {}

TABLE_VERSION = "poe2db-1.0"
LICENSE_NOTE = (
    "PoE2DB (https://poe2db.tw) wiki content is available under CC BY-NC-SA 3.0 unless "
    "otherwise noted; bulk use pending confirmation with the site owner. "
    "Game data (c) Grinding Gear Games."
)
# ModGenerationTypeID values seen on PoE2DB item pages.
GENERATION_TYPES = {"1": "Prefix", "2": "Suffix", "3": "Unique", "5": "Corrupted"}

_NDASH = re.compile(r'<span class="ndash">\s*—\s*</span>')
_VALUE_SPAN = re.compile(r"""<span class=['"]mod-value['"]>(.*?)</span>""")  # double quotes since 2026-12-26
_VALUE = re.compile(r"\((-?\d+(?:\.\d+)?)—(-?\d+(?:\.\d+)?)\)|(-?\d+(?:\.\d+)?)")
_TAG = re.compile(r"<[^>]+>")
_RAW_STAT = re.compile(r'(?:<br\s*/?>)?<span class="secondary">[^<>]*\[-?\d+\]</span>')  # stats without a game text
_MOD_ID = re.compile(r"Data%5CMods%2F([^&\"]+)")


def parse_mod_text(markup):
    """Return (lines, ranges): template lines with '#' placeholders and [min, max] per value."""
    ranges = []

    def value(match):
        inner = match.group(1)

        def number(m):
            if m.group(3) is not None:
                ranges.append([float(m.group(3))] * 2)
            else:
                ranges.append([float(m.group(1)), float(m.group(2))])
            return "#"

        return _VALUE.sub(number, inner, count=1)

    text = _VALUE_SPAN.sub(value, _NDASH.sub("—", _RAW_STAT.sub("", markup)))
    lines = []
    for part in re.split(r"<br\s*/?>|\n", text):
        line = re.sub(r"\s+", " ", html.unescape(_TAG.sub("", part))).strip()
        if line:
            lines.append(line)
    return lines, ranges


def extract_modsview(page):
    marker = "new ModsView("
    start = page.find(marker)
    if start < 0:
        raise ValueError("page has no ModsView data")
    data, _ = json.JSONDecoder().raw_decode(page, start + len(marker))
    return data


# Class -> its page where the name differs. A coin has one base with a page of its own; the class page is empty.
ITEM_PAGES = {"Coin": "Prosperos_Coin"}
_MOD_TABLE = re.compile(r'id="[^"]*Mods" class="tab-pane.*?<tbody[^>]*>(.*?)</tbody>', re.S)
_BADGE = re.compile(r'<span class="badge[^>]*>.*?</span>', re.S)
_AFFIX_TYPES = {"Prefix": "1", "前缀": "1", "前綴": "1", "Suffix": "2", "后缀": "2", "後綴": "2"}


def mod_table(page):
    """A page's plain mod table (Level, Pre/Suf, Description) as ModsView-like data, or None.

    The rows carry neither a mod ID nor an affix name (single_base_mods makes the IDs)."""
    table = _MOD_TABLE.search(page)
    if not table:
        return None
    rows = [re.findall(r"<td>(.*?)</td>", row, re.S) for row in re.findall(r"<tr>(.*?)</tr>", table.group(1), re.S)]
    return {"normal": [{"Level": level, "ModGenerationTypeID": _AFFIX_TYPES[kind], "str": _RAW_STAT.sub("", _BADGE.sub("", text).strip())}
                       for level, kind, text in rows if _RAW_STAT.sub("", text).strip()]}


def single_base_mods(pages):
    """{side: data} of mod_table for a class with one base; every row gets an ID made from its English text."""
    data = {side: mod_table(page) for side, page in pages.items()}
    data = {side: table for side, table in data.items() if table}
    if "us" in data:
        for row in data["us"]["normal"]:
            lines, ranges = parse_mod_text(row["str"])
            key = json.dumps([row["ModGenerationTypeID"], lines, ranges])
            row["Code"] = "Coin" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    return data


def page_base(pages, slug):
    """The base an item's own page is about: {side: ({slug: base}, {})}, as _items returns."""
    return {side: ({slug: {"name": html.unescape(re.search(r'property="og:title" content="([^"]*)"', page).group(1)),
                           "implicits": []}}, {}) for side, page in pages.items()}


def mod_sections(data):
    """[(section, entries)] of a page's mod table. Since 1.0.1 the runes, soul cores, idols ... have a list
    each (Rune, UniqueRune, SoulCore, Idol, AbyssalEye ...); they are one section, "socketable", by the
    type their entries give, as on the earlier pages."""
    sections = {}
    for key, entries in data.items():
        if isinstance(entries, list) and entries and isinstance(entries[0], dict):
            section = "socketable" if entries[0].get("type") == "socketable" else key
            sections.setdefault(section, []).extend(entries)
    return list(sections.items())


def mod_id(entry):
    if entry.get("Code"):
        return entry["Code"]
    m = _MOD_ID.search(entry.get("hover", ""))
    return urllib.parse.unquote(m.group(1)) if m else None


def link_text(markup):
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub("", markup))).strip()


def _cards(page):
    # Tab ids are localised (RingsItem / 戒指物品), so scan every tab pane's cards.
    cards = []
    for pane in page.split('class="tab-pane')[1:]:
        cards.extend(pane.split('<div class="col">')[1:])
    return cards


def _slug(href, seen):
    """href slug; repeated cards (variants such as Two-Stone Ring) get '#2', '#3' in page order."""
    slug = re.sub(r"^/(us|cn|tw)/", "", href)
    seen[slug] += 1
    return slug if seen[slug] == 1 else f"{slug}#{seen[slug]}"


def _blocks(card, cls):
    """[(lines, ranges)] for each modifier of a card: one <div>, whatever lines it is broken into."""
    blocks = [parse_mod_text(part) for part in re.findall(rf'<div class="{cls}">(.*?)</div>', card, re.S)]
    return [(lines, ranges) for lines, ranges in blocks if lines]


def parse_items(page):
    """Base types and uniques keyed by href slug."""
    bases, uniques, seen = {}, {}, Counter()
    for card in _cards(page):
        m = re.search(r'<a class="whiteitem[^"]*"[^>]*href="([^"]+)">([^<]+)</a>', card)
        if m:
            bases[_slug(m.group(1), seen)] = {"name": html.unescape(m.group(2)).strip(),
                                        "implicits": _blocks(card, "implicitMod")}
            continue
        m = re.search(r'<a class="UniqueItem"[^>]*href="([^"]+)"><span class="uniqueName">(.*?)</span>\s*'
                      r'<span class="uniqueTypeLine">(.*?)</span>', card)
        if m:
            uniques[_slug(m.group(1), seen)] = {"name": link_text(m.group(2)), "base": link_text(m.group(3)),
                                                "implicits": _blocks(card, "implicitMod"),
                                                "explicits": _blocks(card, "explicitMod")}
    return bases, uniques


def _range_key(ranges):
    return sorted(tuple(r) for r in ranges)


LANGS = (("zh_hans", "cn"), ("zh_hant", "tw"))


SOCKET_SECTIONS = ("socketable", "bonded")
_SOCKET_BASE = re.compile(r"BaseItemTypes%2F([^&\"]+)")
_HREF = re.compile(r'href="([^"]+)"')
_ITEM_TYPE = re.compile(r'<div class="name">Type</div>\s*<div class="value">(Metadata/Items/[^<\s]+)</div>')
_ITEM_ID = re.compile(r"Metadata/Items/[A-Za-z0-9_/]+")


def known_socketables(folder):
    """{English name: base item ID} of the runes and soul cores in earlier class tables in `folder`."""
    known = {}
    for path in sorted(Path(folder).glob("*.json")):
        try:
            table = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for ident, rune in (table.get("socketables") or {}).items() if isinstance(table, dict) else ():
            known.setdefault(rune.get("name", {}).get("en"), ident)
    known.pop(None, None)
    return known


def socket_resolver(read_page, known=None):
    """Base item ID (Metadata/Items/SoulCores/...) of a rune or soul core entry.

    Before 1.0 the entry's Name linked BaseItemTypes/<ID>; on 1.0 pages it links only the item page
    (href="Lesser_Desert_Rune"). Then the ID comes from `known` (English name -> ID, from earlier
    tables: IDs do not change) or from the item page's Type field (read_page(name) -> HTML or None)."""
    known = dict(known or {})

    def resolve(entry):
        name = entry.get("Name", "")
        m = _SOCKET_BASE.search(name)
        if m:
            return urllib.parse.unquote(m.group(1))
        en = link_text(name)
        if en in known:
            return known[en]
        href = _HREF.search(name)
        page = read_page(html.unescape(href.group(1))) if href else None
        if page:
            found = _ITEM_TYPE.search(page)
            ids = {found.group(1)} if found else set(_ITEM_ID.findall(page))
            if len(ids) == 1:
                known[en] = ids.pop()
                return known[en]
        return None
    return resolve


ESSENCE_SECTIONS = ("essence", "perfect_essence")


_HOVER = re.compile(r'data-hover="([^"]+)"')


def _hover_keys(entries):
    """(item link, nth time it appears) for each entry, or None when an entry has no link."""
    keys, seen = [], {}
    for entry in entries:
        m = _HOVER.search(entry.get("Name", ""))
        if not m:
            return None
        n = seen[m.group(1)] = seen.get(m.group(1), 0) + 1
        keys.append((m.group(1), n))
    return keys


def pick_one_lines(us_data):
    """Essence display lines shared by several mod IDs, e.g. '+# to Strength, Dexterity or
    Intelligence' or a defence line that picks the mod matching the base."""
    ids = {}
    for section, entries in mod_sections(us_data):
        if section in ESSENCE_SECTIONS:
            for entry in entries:
                ids.setdefault(tuple(parse_mod_text(entry["str"])[0]), set()).add(mod_id(entry))
    return {text for text, idents in ids.items() if len(idents) > 1}


def pair_mods(us_data, cn_data, tw_data=None, socketables=None, mods=None, resolve_id=None, socket_id=None):
    """Pair cn/tw mod lists with us by section and index. Returns (mods by id, mismatches).

    Rune and soul core lines (socketable/bonded) carry no mod ID; when a socketables dict
    is given they are collected there, keyed by the socketable's base item ID. Pass mods
    to merge several pages (attribute sub-pages) into one class table. Entries whose hover
    is a hashed link carry no ID; resolve_id(entry, en_lines) may supply it. socket_id(entry) gives a
    rune's base item ID where its Name no longer links it (socket_resolver)."""
    mods = {} if mods is None else mods
    mismatches = []
    pick_one = pick_one_lines(us_data)
    pages = [(lang, side, dict(mod_sections(data)))
             for (lang, side), data in zip(LANGS, (cn_data, tw_data)) if data is not None]
    for section, us_list in mod_sections(us_data):
        # Rune lists can differ between languages on one page (1.0's Targes lists 16 runes
        # in English and 95 in Chinese), so socketables pair by their item link, which is
        # the same hash in every language; other sections pair by index.
        by_hover = section in SOCKET_SECTIONS and all(
            _hover_keys(us_list) is not None and _hover_keys(sections.get(section, [])) is not None
            for _, _, sections in pages)
        for _, side, sections in pages:
            if by_hover:
                local_list = sections.get(section, [])
                local_keys = _hover_keys(local_list)
                us_set = set(_hover_keys(us_list))
                missing = sum(k not in set(local_keys) and not (
                    len(local_list) == len(us_list) and local_keys[i] not in us_set)
                    for i, k in enumerate(_hover_keys(us_list)))
                if missing:
                    mismatches.append({"section": section, "problem": "missing on side", "side": side,
                                       "us": len(us_list), side: len(sections.get(section, [])),
                                       "missing": missing})
            elif len(sections.get(section, [])) != len(us_list):
                mismatches.append({"section": section, "problem": "list length", "side": side,
                                   "us": len(us_list), side: len(sections.get(section, []))})
        local_lookup = {side: (dict(zip(_hover_keys(sections.get(section, [])), sections.get(section, [])))
                               if by_hover else None)
                        for _, side, sections in pages}
        us_keys = _hover_keys(us_list) if by_hover else None
        us_key_set = set(us_keys or ())
        for index, us in enumerate(us_list):
            ident = mod_id(us)
            en_lines, en_ranges = parse_mod_text(us["str"])
            if ident is None and resolve_id and section not in SOCKET_SECTIONS:
                ident = resolve_id(us, en_lines)
            record = {
                "id": ident, "section": section, "index": index,
                "family": us.get("ModFamilyList", []), "generation_type": us.get("ModGenerationTypeID"),
                "level": int(us["Level"]), "en": en_lines, "ranges": en_ranges,
            }
            socket = None
            if ident is None and section in SOCKET_SECTIONS and socketables is not None:
                m = _SOCKET_BASE.search(us.get("Name", ""))
                socket = urllib.parse.unquote(m.group(1)) if m else (socket_id(us) if socket_id else None)
            problems = ([] if ident is not None or socket else
                        ["no base item id on socketable"] if section in SOCKET_SECTIONS else ["no mod id on us entry"])
            names = {}
            for lang, side, sections in pages:
                local_list = sections.get(section, [])
                if by_hover:
                    local = local_lookup[side].get(us_keys[index])
                    # One rune's link can differ by language (1.0 Gloves: Legacy of Candlemaker); with
                    # lists of equal length, the entry at the same place is it if no English entry links it.
                    if (local is None and len(local_list) == len(us_list)
                            and _hover_keys([local_list[index]])[0] not in us_key_set):
                        local = local_list[index]
                else:
                    local = local_list[index] if index < len(local_list) else None
                if local is None:
                    problems.append(f"missing on {side} page")
                    continue
                zh_lines, zh_ranges = parse_mod_text(local["str"])
                record[lang] = zh_lines
                names[lang] = local.get("Name", "")
                for key in ("ModFamilyList", "ModGenerationTypeID", "Level"):
                    if us.get(key) != local.get(key):
                        problems.append(f"{key}: us={us.get(key)!r} {side}={local.get(key)!r}")
                if _range_key(en_ranges) != _range_key(zh_ranges):
                    problems.append(f"ranges: us={en_ranges} {side}={zh_ranges}")
                if len(en_lines) != len(zh_lines):
                    problems.append(f"line count: us={len(en_lines)} {side}={len(zh_lines)}")
                local_ident = local.get("Code") or (local.get("Name") if us.get("Name") == ident else None)
                if local_ident and local_ident != ident:
                    problems.append(f"id: us={ident} {side}={local_ident}")
            if socket and not problems:
                entry = socketables.setdefault(socket, {"name": {"en": link_text(us.get("Name", "")),
                                                                 **{l: link_text(n) for l, n in names.items()}},
                                                        "lines": []})
                line = {k: record[k] for k in ("en", "zh_hans", "zh_hant", "ranges") if k in record}
                entry["lines"].append(dict(line, section=section))
                continue
            if section in ESSENCE_SECTIONS:
                record["essence"] = {"en": link_text(us.get("Name", "")),
                                     **{lang: link_text(name) for lang, name in names.items()}}
            elif us.get("Name") and us.get("Name") != ident and "<" not in us["Name"]:
                # (a liquid's entry names the currency that gives the mod, as a link: not an affix name)
                record["affix"] = {"en": us["Name"], **names}
            if problems:
                mismatches.append({"section": section, "index": index, "id": ident, "en": en_lines,
                                   **{lang: record.get(lang) for lang, _, _ in pages}, "problems": problems})
                continue
            _merge(mods, record, mismatches, section in ESSENCE_SECTIONS and tuple(en_lines) in pick_one)
    return mods, mismatches


TEXT_KEYS = ("en", "zh_hans", "zh_hant", "ranges")


def _merge(mods, record, mismatches, pick_one=False):
    """pick_one: the record's text is an essence pick-one line; it goes on the essence
    entry only, and the mod's own text comes from a section that shows it."""
    ident = record["id"]
    section = record.pop("section")
    record.pop("index")
    essence = record.pop("essence", None)
    if pick_one:
        essence = dict(essence, line={k: record.pop(k) for k in TEXT_KEYS if k in record})
    existing = mods.get(ident)
    if existing is None:
        record["sections"] = [section]
        record["essences"] = [essence] if essence else []
        mods[ident] = record
        return
    if pick_one or "en" not in existing:
        if "en" not in existing and not pick_one:
            existing.update({k: record[k] for k in TEXT_KEYS + ("affix",) if k in record})
        if section not in existing["sections"]:
            existing["sections"].append(section)
        if essence and essence not in existing["essences"]:
            existing["essences"].append(essence)
        return
    if essence and existing["en"] != record["en"]:
        # Essences such as "+# to Strength, Dexterity or Intelligence" show a pick-one line
        # for several mod IDs; keep that display text on the essence entry.
        essence = dict(essence, line={k: record[k] for k in ("en", "zh_hans", "zh_hant") if k in record})
        if essence not in existing["essences"]:
            existing["essences"].append(essence)
        return
    for key in ("en", "zh_hans", "zh_hant", "ranges", "family", "level"):
        if existing.get(key) != record.get(key):
            mismatches.append({"section": section, "id": ident, "problems": [
                f"repeated id differs in {key}: {existing.get(key)!r} vs {record.get(key)!r}"]})
            return
    if section not in existing["sections"]:
        existing["sections"].append(section)
    if essence and essence not in existing["essences"]:
        existing["essences"].append(essence)
    if "affix" in record and "affix" not in existing:
        existing["affix"] = record["affix"]


def _write_constants(block, count):
    """The block with its fixed values written out when that leaves `count` placeholders, else None.

    One language can show a constant the other leaves out or writes as text ("触发技能有 100% 的几率..." /
    "Trigger skills refund half of Energy spent")."""
    lines, ranges = block
    if sum(line.count("#") for line in lines) != len(ranges) or \
            len([r for r in ranges if r[0] != r[1]]) != count:
        return None
    values = iter(ranges)

    def value(_):
        lo, hi = next(values)
        return "#" if lo != hi else f"{lo:g}"
    return [re.sub("#", value, line) for line in lines], [r for r in ranges if r[0] != r[1]]


def _pair_block(en, local):
    """The local lines of one modifier that belong to the English lines, or None when its values differ
    (another number of them, other ranges, or another order: '#' slots are filled in order).

    Returns (lines, whole): whole is True when the languages break the sentence differently, so that only
    the modifier as a whole corresponds (Hiltless: "附加 # 到 # 点物理伤害" is in the second Chinese line,
    "deal # to # Added Physical" in the first English one)."""
    count = sum(line.count("#") for line in en[0])
    if sum(line.count("#") for line in local[0]) != count:
        local = _write_constants(local, count)
        if local is None:
            return None
        en = en[0], [r for r in en[1] if r[0] != r[1]] if len(local[1]) != len(en[1]) else en[1]
    if en[1] != local[1]:
        return None
    lines = local[0]
    return lines, [x.count("#") for x in en[0]] != [x.count("#") for x in lines]


def pair_items(us_items, cn_items, kind, tw_items=None):
    """Pair items by slug; slugs missing from a side are reported, not paired.

    Modifiers pair one by one, in page order. A modifier whose lines correspond gives one entry per line;
    a language that breaks it differently gets an entry of the whole modifier, lines joined by "\\n". One that
    cannot be paired is reported and left without that language; the item itself is always kept."""
    pairs, mismatches = {}, []
    sides = [(lang, side, items) for (lang, side), items in zip(LANGS, (cn_items, tw_items)) if items is not None]
    for slug in sorted(set(us_items).union(*(items for _, _, items in sides))):
        us = us_items.get(slug)
        missing = [side for side, items in [("us", us_items)] + [(s, i) for _, s, i in sides] if slug not in items]
        if missing:
            mismatches.append({"kind": kind, "slug": slug, "problems": ["missing on " + "/".join(missing)]})
            continue
        entry = {"en": us["name"], **{lang: items[slug]["name"] for lang, _, items in sides}}
        if "base" in us:
            entry["base"] = {"en": us["base"], **{lang: items[slug]["base"] for lang, _, items in sides}}
        problems = []
        for key in ("implicits", "explicits"):
            if key not in us:
                continue
            entry[key] = []
            paired = {}
            for lang, side, items in sides:
                local = items[slug][key]
                if len(local) != len(us[key]):
                    problems.append(f"{key}: us has {len(us[key])} modifiers, {side} has {len(local)}")
                    continue
                for number, (en, other) in enumerate(zip(us[key], local)):
                    found = _pair_block(en, other)
                    if found is None:
                        problems.append(f"{key} differ: us={en[0]} {side}={other[0]}")
                    else:
                        paired.setdefault(number, {})[lang] = found
            for number, (en_lines, _) in enumerate(us[key]):
                local = paired.get(number, {})
                by_line = {lang: lines for lang, (lines, whole) in local.items() if not whole}
                whole = {lang: "\n".join(lines) for lang, (lines, whole) in local.items() if whole}
                if by_line or not whole:
                    entry[key] += [{"en": line, **{lang: lines[i] for lang, lines in by_line.items()}}
                                   for i, line in enumerate(en_lines)]
                if whole:
                    entry[key].append({"en": "\n".join(en_lines), **whole})
        if problems:
            mismatches.append({"kind": kind, "slug": slug, "en": us["name"], "problems": problems})
        pairs[slug] = entry
    return pairs, mismatches


# --- gems -------------------------------------------------------------------

# Gem links are coloured (gem_red/gem_green/gem_blue) or plain "gemitem" (gems without a colour,
# e.g. grenades, crossbow and most newer skills); both are gems, the colour is "" for the latter.
_GEM_LINK = re.compile(r'<a class="gem(?:_(\w+)|item)" data-hover="([^"]*)" href="/(?:us|cn|tw)/([^"]+)">([^<]+)</a>(.*?)'
                       r'(?=<a class="gem(?:_\w+|item)" data-hover="[^"]*" href="/(?:us|cn|tw)/[^"]+">[^<]+</a>|$)', re.S)
_GEM_TAGS = re.compile(r'<div class="(?:gem_tags small|default)">(.*?)</div>', re.S)
_KEYWORD = re.compile(r'<a data-keyword="(\w+)"[^>]*>([^<]*)</a>|<a class="GemTags KeywordPopups" href="(\w+)"[^>]*>([^<]*)</a>')


def parse_gems(page):
    """Gems keyed by href slug: colour, tags (keyword id -> text), description lines.

    Gem lists come as tables (name and tags) or cards (also a description), depending
    on page and language, so only name and tags are compared across languages."""
    gems = {}
    for colour, hover, href, name, rest in _GEM_LINK.findall(page):
        slug = urllib.parse.unquote(href)
        if slug in gems:
            continue
        tags_html = _GEM_TAGS.search(rest)
        tags = []
        if tags_html and tags_html.start() < 20:
            for m in _KEYWORD.finditer(tags_html.group(1)):
                tags.append([m.group(1) or m.group(3), link_text(m.group(2) or m.group(4))])
        effect = re.search(r"GemEffects%2F([^&\"]+)", hover)
        gem = {"name": html.unescape(name).strip(), "colour": colour, "tags": tags}
        if effect:
            gem["gem_effect"] = urllib.parse.unquote(effect.group(1))
        if tags_html and tags_html.start() < 20:
            desc = rest[tags_html.end():].split("</div>", 1)[0]
            lines = parse_mod_text(desc)[0] if "<tr" not in desc else []
            if lines:
                gem["description"] = lines
        gems[slug] = gem
    return gems


def pair_gems(us_gems, localized):
    """localized: {lang: gems}. Pair names and tag texts by slug and tag order."""
    pairs, mismatches = {}, []
    for slug in sorted(set(us_gems).union(*localized.values())):
        missing = [lang for lang, gems in [("en", us_gems)] + list(localized.items()) if slug not in gems]
        if missing:
            mismatches.append({"kind": "gem", "slug": slug, "problems": ["missing in " + "/".join(missing)]})
            continue
        us = us_gems[slug]
        entry = {"en": us["name"], **{lang: gems[slug]["name"] for lang, gems in localized.items()},
                 "colour": us["colour"], "tags": [{"id": k, "en": t} for k, t in us["tags"]]}
        if "gem_effect" in us:
            entry["gem_effect"] = us["gem_effect"]
        problems = []
        for lang, gems in localized.items():
            local = gems[slug]
            # Card layouts name tags by page link (Support) rather than keyword id (SupportGem).
            if len(local["tags"]) != len(us["tags"]):
                problems.append(f"tag count differs in {lang}: {us['tags']} vs {local['tags']}")
            for tag, (_, text) in zip(entry["tags"], local["tags"]):
                tag[lang] = text
            if "description" in local:
                entry.setdefault("description", {})[lang] = local["description"]
        if "description" in us:
            entry.setdefault("description", {})["en"] = us["description"]
        if problems:
            mismatches.append({"kind": "gem", "slug": slug, "en": us["name"], "problems": problems})
        pairs[slug] = entry
    return pairs, mismatches


def load_pob_gems(pob_root):
    """Gem string fields (name, baseTypeName, gameId, variantId, ...) from PoB src/Data/Gems.lua."""
    text = (Path(pob_root) / "src" / "Data" / "Gems.lua").read_text(encoding="utf-8")
    return [dict(re.findall(r'\n\t\t(\w+) = "((?:[^"\\]|\\.)*)"', block))
            for block in re.findall(r'\n\t\["[^"]+"\] = \{(.*?)\n\t\}', text, re.S)]


def fold_name(name):
    """Oisín's Oath -> oisin's oath: PoB names drop diacritics."""
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).lower()


POB_GEM_KEYS = ("gameId", "variantId", "grantedEffectId")


def gem_pob_join(gems, pob_gems):
    """Join by PoB name, then diacritic-folded name, baseTypeName, then PoE2DB GemEffects ID = variantId."""
    lookups = {"name": {}, "folded_name": {}, "baseTypeName": {}, "variantId": {}}
    for fields in pob_gems:
        for key, value in (("name", fields.get("name")), ("folded_name", fold_name(fields.get("name", ""))),
                           ("baseTypeName", fields.get("baseTypeName")), ("variantId", fields.get("variantId"))):
            if value:
                lookups[key].setdefault(value, {k: fields[k] for k in POB_GEM_KEYS if k in fields})
    report = {"joined": 0, "joined_by": Counter(), "missing_in_pob": []}
    for slug, gem in gems.items():
        keys = {"name": gem["en"], "folded_name": fold_name(gem["en"]), "baseTypeName": gem["en"],
                "variantId": gem.get("gem_effect")}
        by = next((k for k, v in keys.items() if v and v in lookups[k]), None)
        if by is None:
            report["missing_in_pob"].append({"slug": slug, "en": gem["en"], "gem_effect": gem.get("gem_effect")})
            continue
        report["joined"] += 1
        report["joined_by"][by] += 1
        gem["pob"] = lookups[by][keys[by]]
    report["joined_by"] = dict(report["joined_by"])
    return report


# --- PoB join ---------------------------------------------------------------

_POB_MOD = re.compile(r'^\t\["([^"]+)"\] = \{ (?:type = "([^"]*)", )?affix = "((?:[^"\\]|\\.)*)", (.*?)statOrder', re.M)
# PoB writes a radius jewel mod without its first words and adds them when it loads (Modules/Data.lua).
_POB_NODE_TYPES = {"1": "Small Passive Skills in Radius also grant ", "2": "Notable Passive Skills in Radius also grant "}
_LUA_STR = re.compile(r'"((?:[^"\\]|\\.)*)"')


def load_pob_mods(pob_root):
    mods = {}
    for path in sorted((Path(pob_root) / "src" / "Data").glob("Mod*.lua")):
        for m in _POB_MOD.finditer(path.read_text(encoding="utf-8")):
            lines = [s.replace('\\"', '"') for s in _LUA_STR.findall(m.group(4))]
            rest = m.string[m.end():m.string.find("\n", m.end())]
            level = re.search(r"\blevel = (\d+)", rest)
            group = re.search(r'\bgroup = "([^"]*)"', rest)
            node_type = re.search(r"\bnodeType = (\d)", rest)
            if lines and node_type:
                lines[0] = _POB_NODE_TYPES.get(node_type.group(1), "") + lines[0]
            weights = re.search(r"weightKey = \{ (.*?)\}", rest)
            mods.setdefault(m.group(1), {"file": path.name, "type": m.group(2), "affix": m.group(3),
                                         "level": int(level.group(1)) if level else None, "lines": lines,
                                         "group": group.group(1) if group else None,
                                         "weight_keys": _LUA_STR.findall(weights.group(1)) if weights else []})
    return mods


def pob_id_resolver(pob_mods):
    """Mod ID from PoB for a page entry whose hover link no longer names it (PoE2DB 1.0 hashes it).

    - Corrupted and corruption-upgrade entries name the mod by its ID: used when PoB has that ID with the
      same template.
    - Otherwise by affix name, level and template. When several PoB mods fit (a global and a local mod
      share an affix, e.g. IncreasedEvasionRating1 and LocalIncreasedEvasionRating1), the entry's spawn
      tags (spawn_no, PoB's weightKey) and then its mod families (PoB's group) decide; no ID unless
      exactly one is left. Where the wording differs from PoB's, affix, level, spawn tags, family and
      line count together must name exactly one mod."""
    index, loose = {}, {}
    for ident, mod in pob_mods.items():
        key = (mod["affix"], mod["level"], tuple(number_key(x) for x in mod["lines"]))
        index.setdefault(key, []).append(ident)
        loose.setdefault((mod["affix"], mod["level"]), []).append(ident)

    def resolve(entry, en_lines):
        template = tuple(number_key(x) for x in en_lines)
        named = pob_mods.get(entry.get("Name") or "")
        if named is not None and tuple(number_key(x) for x in named["lines"]) == template:
            return entry["Name"]
        found = index.get((entry.get("Name"), int(entry["Level"]), template), [])
        spawn = _tags(entry.get("spawn_no"))
        if len(found) > 1 and spawn:
            found = [i for i in found if _tags(pob_mods[i].get("weight_keys")) == spawn] or found
        families = _page_list(entry.get("ModFamilyList"))
        if len(found) > 1 and families:
            found = [i for i in found if pob_mods[i].get("group") in families] or found
        if not found and spawn and families and entry.get("Name"):
            # Wording differs from PoB's ("... of Skills"): same affix, level, spawn tags,
            # family and line count still name one mod.
            found = [i for i in loose.get((entry["Name"], int(entry["Level"])), [])
                     if _tags(pob_mods[i].get("weight_keys")) == spawn and pob_mods[i].get("group") in families
                     and len(pob_mods[i]["lines"]) == len(template)]
        return found[0] if len(found) == 1 else None
    return resolve


def _page_list(value):
    """A page field holding a list; PoE2DB writes some as Python list text ("['a', 'b']")."""
    if isinstance(value, str):
        try:
            value = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            return []
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else []


# The page's spawn tags end in "default" where PoB's jewel weight keys end in "jewel".
_GENERIC_TAGS = {"default", "jewel"}


def _tags(value):
    return set(_page_list(value)) - _GENERIC_TAGS


def number_key(text):
    """Template comparison key: every number or range becomes '#', signs and spacing dropped."""
    text = re.sub(r"\{\d+(?::[^}]*)?\}", "#", text)  # {0} and format placeholders such as {0:+%}
    text = re.sub(r"\(-?\d+(?:\.\d+)?[-—]-?\d+(?:\.\d+)?\)|-?\d+(?:\.\d+)?", "#", text)
    text = re.sub(r"[+-]#", "#", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def pob_join(mods, pob_mods, id_scope):
    """Join page mods to PoB by ID. id_scope: PoB IDs that can roll on this item class."""
    report = {"joined": 0, "text_differs": [], "missing_in_pob": [], "missing_on_page": []}
    for ident, mod in sorted(mods.items()):
        pob = pob_mods.get(ident)
        if pob is None:
            report["missing_in_pob"].append({"id": ident, "en": mod.get("en"), "sections": mod["sections"]})
            continue
        report["joined"] += 1
        mod["pob_file"] = pob["file"]
        if "en" in mod and [number_key(x) for x in mod["en"]] != [number_key(x) for x in pob["lines"]]:
            report["text_differs"].append({"id": ident, "poe2db": mod["en"], "pob": pob["lines"]})
    report["missing_on_page"] = sorted(set(id_scope) - set(mods))
    return report


def load_pob_base_tags(pob_root):
    """PoB base name -> set of item tags, from src/Data/Bases/*.lua."""
    bases = {}
    for path in sorted((Path(pob_root) / "src" / "Data" / "Bases").glob("*.lua")):
        text = path.read_text(encoding="utf-8")
        # v0.24+: the key is the base type id and the name a field; bases sharing a name pool their tags
        for m in re.finditer(r'itemBases\["((?:[^"\\]|\\.)*)"\] = \{(?:\n\tname = "((?:[^"\\]|\\.)*)",)?'
                             r'[^{}]*?\n\ttags = \{ (.*?)\}', text, re.S):
            bases.setdefault(m.group(2) or m.group(1), set()).update(re.findall(r"(\w+) = true", m.group(3)))
    return bases


def pob_ids_for_tags(pob_root, tag_sets):
    """PoB mod IDs that can roll on an item with any of tag_sets.

    As in the game, the first weightKey the item has decides the weight."""
    ids = []
    for path in sorted((Path(pob_root) / "src" / "Data").glob("Mod*.lua")):
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r'\t\["([^"]+)"\].*?weightKey = \{ (.*?)\}, weightVal = \{ (.*?) \}', line)
            if not m:
                continue
            keys = _LUA_STR.findall(m.group(2))
            vals = [v.strip() for v in m.group(3).split(",")]
            for tags in tag_sets:
                hit = next((i for i, k in enumerate(keys) if k in tags), None)
                if hit is not None and hit < len(vals) and vals[hit] not in ("0", ""):
                    ids.append(m.group(1))
                    break
    return ids


# --- PoeCharm cross-check --------------------------------------------------

def load_csv_pairs(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [row for row in csv.reader(f) if len(row) == 2]


def zh_key(text):
    return re.sub(r"\s+", "", number_key(text))


def poecharm_check(mods, bases, uniques, poecharm_dir):
    root = Path(poecharm_dir)
    stats = {}
    for en, zh in load_csv_pairs(root / "statDescriptions.csv"):
        stats.setdefault(number_key(en), []).append(zh)
    names = {}
    for path in sorted(root.glob("Items_*.csv")) + sorted(root.glob("Uniques*.csv")):
        for en, zh in load_csv_pairs(path):
            names.setdefault(en, set()).add(zh)
    report = {"mod_lines": {"agree": 0, "differ": [], "absent": []},
              "names": {"agree": 0, "differ": [], "absent": []}}
    seen = set()
    for ident, mod in sorted(mods.items()):
        for en, zh in zip(mod.get("en", []), mod.get("zh_hans", [])):
            if en in seen:
                continue
            seen.add(en)
            candidates = stats.get(number_key(en))
            bucket = report["mod_lines"]
            if not candidates:
                bucket["absent"].append({"id": ident, "en": en, "poe2db": zh})
            elif any(zh_key(c) == zh_key(zh) for c in candidates):
                bucket["agree"] += 1
            else:
                bucket["differ"].append({"id": ident, "en": en, "poe2db": zh, "poecharm": candidates})
    name_pairs = [(v["en"], v["zh_hans"]) for v in bases.values()]
    name_pairs += [(v["en"], v["zh_hans"]) for v in uniques.values()]
    for en, zh in sorted(set(name_pairs)):
        bucket = report["names"]
        if en not in names:
            bucket["absent"].append({"en": en, "poe2db": zh})
        elif zh in names[en]:
            bucket["agree"] += 1
        else:
            bucket["differ"].append({"en": en, "poe2db": zh, "poecharm": sorted(names[en])})
    return report


# --- driver ----------------------------------------------------------------

GEM_PAGES = {"Skill_Gems", "Support_Gems", "Spirit_Gems", "Meta_Skill_Gem", "Lineage_Supports"}
_ATTRS = ("str", "dex", "int", "str_dex", "str_int", "dex_int")
# Class pages that list only items; their mod lists are on these sub-pages.
SUBPAGES = {
    "Body_Armours": [f"Body_Armours_{a}" for a in _ATTRS + ("str_dex_int",)],
    **{c: [f"{c}_{a}" for a in _ATTRS] for c in ("Helmets", "Gloves", "Boots")},
    # PoE2DB 1.0 (2026-12) dropped Shields_str/_str_dex/_str_int (404): Shields is a hub page now, and the
    # shields (with their own mods) are on one page per type (ITEM_SUBPAGES).
    "Shields": ["Tower_Shields", "Crest_Shields", "Targes"],
    # Radius jewels roll their own mods ("Small Passive Skills in Radius also grant ..."), one page per base.
    "Jewels": ["Ruby", "Emerald", "Sapphire", "Diamond", "Timeless_Jewel", "Basic_Jewel",
               "Time-Lost_Ruby", "Time-Lost_Emerald", "Time-Lost_Sapphire", "Time-Lost_Diamond"],
    # Mods that only spawn on the "cannon" base (grenade cooldown suffixes) are on its own
    # base page, not on the class page.
    "Crossbows": ["Trarthan_Cannon"],
}
# Class pages whose base types and uniques are on their SUBPAGES too (the class page lists none or some).
ITEM_SUBPAGES = {"Shields"}
SIDES = ("us",) + tuple(side for _, side in LANGS)
CURRENCY_PAGES = {"Stackable_Currency"}
# Short currency ids used in "~b/o 5 exalted" price notes (PoE2 trade site), by page slug.
# Written by hand from the trade site's currency list; ids not listed here stay unknown.
TRADE_IDS = {
    "Orb_of_Transmutation": "transmute", "Greater_Orb_of_Transmutation": "greater-orb-of-transmutation",
    "Perfect_Orb_of_Transmutation": "perfect-orb-of-transmutation",
    "Orb_of_Augmentation": "aug", "Greater_Orb_of_Augmentation": "greater-orb-of-augmentation",
    "Perfect_Orb_of_Augmentation": "perfect-orb-of-augmentation",
    "Orb_of_Chance": "chance", "Orb_of_Alchemy": "alch",
    "Regal_Orb": "regal", "Greater_Regal_Orb": "greater-regal-orb", "Perfect_Regal_Orb": "perfect-regal-orb",
    "Exalted_Orb": "exalted", "Greater_Exalted_Orb": "greater-exalted-orb", "Perfect_Exalted_Orb": "perfect-exalted-orb",
    "Chaos_Orb": "chaos", "Greater_Chaos_Orb": "greater-chaos-orb", "Perfect_Chaos_Orb": "perfect-chaos-orb",
    "Vaal_Orb": "vaal", "Divine_Orb": "divine", "Orb_of_Annulment": "annul", "Mirror_of_Kalandra": "mirror",
    "Artificers_Orb": "artificers", "Scroll_of_Wisdom": "wisdom", "Armourers_Scrap": "scrap",
    "Blacksmiths_Whetstone": "whetstone", "Arcanists_Etcher": "etcher", "Glassblowers_Bauble": "bauble",
    "Gemcutters_Prism": "gcp", "Lesser_Jewellers_Orb": "lesser-jewellers-orb",
    "Greater_Jewellers_Orb": "greater-jewellers-orb", "Perfect_Jewellers_Orb": "perfect-jewellers-orb",
    "Fracturing_Orb": "fracturing-orb", "Hinekoras_Lock": "hinekoras-lock",
    "Transmutation_Shard": "transmutation-shard", "Chance_Shard": "chance-shard",
    "Regal_Shard": "regal-shard", "Artificers_Shard": "artificers-shard",
}
_CURRENCY_LINK = re.compile(r'<a class="item_currency[^"]*"[^>]*href="([^"]+)">(?:<img[^>]*>)?([^<]+)</a>')


def parse_currency(page):
    """Currency names keyed by href slug; returns (names, slugs listed twice with different names)."""
    names, clashes = {}, []
    for href, name in _CURRENCY_LINK.findall(page):
        slug, name = urllib.parse.unquote(href), html.unescape(name).strip()
        if names.setdefault(slug, name) != name:
            clashes.append(slug)
    return names, clashes


def pair_currency(us_names, localized):
    """localized: {lang: names}. Pair by slug; trade ids from TRADE_IDS."""
    pairs, mismatches = {}, []
    for slug in sorted(set(us_names).union(*localized.values())):
        missing = [lang for lang, names in [("en", us_names)] + list(localized.items()) if slug not in names]
        if missing:
            mismatches.append({"kind": "currency", "slug": slug, "problems": ["missing in " + "/".join(missing)]})
            continue
        entry = {"en": us_names[slug], **{lang: names[slug] for lang, names in localized.items()}}
        if slug in TRADE_IDS:
            entry["trade_id"] = TRADE_IDS[slug]
        pairs[slug] = entry
    for slug in sorted(set(TRADE_IDS) - set(pairs)):
        mismatches.append({"kind": "currency", "slug": slug, "problems": ["trade id slug not on page"]})
    return pairs, mismatches


def _metadata(item_class, sides, manifest, **extra):
    files = {f"{side}/{page}.html" for side in sides for page in [ITEM_PAGES.get(item_class, item_class)] + SUBPAGES.get(item_class, [])}
    return {
        "version": TABLE_VERSION, "item_class": item_class,
        "site_version": manifest.get("site_version"),
        "sources": [p for p in manifest.get("pages", []) if p.get("file") in files],
        "license": LICENSE_NOTE, "manifest_license_note": manifest.get("license_note"),
        "languages": ["en"] + [lang for lang, side in LANGS if side in sides],
        **extra,
    }


def _fetcher(cache):
    key = (str(cache), FETCH)
    if key not in _FETCHERS:
        _FETCHERS[key] = poe2db_fetch.Fetcher(cache, offline=not FETCH, log=lambda m: print("fetch", m, flush=True))
    return _FETCHERS[key]


def _read_pages(cache, page):
    """Pages from the shared fetcher (cache/<side>/<page>.html or wherever the manifest says), or the
    flat test layout cache/<page>.<side>.html."""
    pages = {}
    for side in SIDES:
        flat = cache / f"{page}.{side}.html"
        text = _fetcher(cache).page(side, page)
        if text is None and flat.exists():
            text = flat.read_text(encoding="utf-8")
        if text is not None:
            pages[side] = text
    return pages


def _modsviews(pages):
    data = {}
    for side, page in pages.items():
        try:
            data[side] = extract_modsview(page)
        except ValueError:
            pass  # hub pages (armour, shields, jewels, runes) list items only
    return data


def _items(cache, item_class, pages):
    """{side: (bases, uniques)} from the class page, plus its sub pages for ITEM_SUBPAGES."""
    sources = [pages] + ([_read_pages(cache, p) for p in SUBPAGES[item_class]] if item_class in ITEM_SUBPAGES else [])
    items = {}
    for source in sources:
        for side, page in source.items():
            bases, uniques = items.setdefault(side, ({}, {}))
            more_bases, more_uniques = parse_items(page)[:2]
            bases.update({k: v for k, v in more_bases.items() if k not in bases})
            uniques.update({k: v for k, v in more_uniques.items() if k not in uniques})
    return items


def build_class(cache, item_class, manifest, resolve_id=None, socket_id=None):
    """Returns (table, mismatches, us ModsView data list). Missing tw pages are skipped.

    Mods of SUBPAGES are merged into their parent class table."""
    single = ITEM_PAGES.get(item_class)
    pages = _read_pages(cache, single or item_class)
    if item_class in CURRENCY_PAGES:
        parsed = {side: parse_currency(page) for side, page in pages.items()}
        currencies, mismatches = pair_currency(parsed["us"][0], {
            lang: parsed[side][0] for lang, side in LANGS if side in parsed})
        mismatches += [{"kind": "currency", "slug": slug, "side": side, "problems": ["listed twice with different names"]}
                       for side, (_, clashes) in parsed.items() for slug in clashes]
        meta = _metadata(item_class, pages, manifest,
                         currency_join="currencies pair by href slug; 'trade_id' is the short id used in "
                                       "'~b/o' / '~price' notes, written by hand for common currencies")
        return {"metadata": meta, "currencies": currencies}, mismatches, []
    if item_class in GEM_PAGES:
        gems, mismatches = pair_gems(parse_gems(pages["us"]), {
            lang: parse_gems(pages[side]) for lang, side in LANGS if side in pages})
        meta = _metadata(item_class, pages, manifest,
                         gem_join="gems pair by href slug; 'pob' holds PoB Data/Gems.lua ids joined by English name")
        return {"metadata": meta, "gems": gems}, mismatches, []
    mismatches, mods, socketables, us_data = [], {}, {}, []
    for page in [item_class] + SUBPAGES.get(item_class, []):
        data = (single_base_mods(pages) if single else
                _modsviews(pages if page == item_class else _read_pages(cache, page)))
        if "us" not in data:
            continue
        _, page_mm = pair_mods(data["us"], data.get("cn"), data.get("tw"), socketables, mods, resolve_id,
                               socket_id or socket_resolver(lambda name: _fetcher(cache).page("us", name)))
        mismatches += [dict(m, page=page) for m in page_mm]
        us_data.append(data["us"])
    items = page_base(pages, single) if single else _items(cache, item_class, pages)
    bases, base_mm = pair_items(items["us"][0], items["cn"][0], "base", items.get("tw", (None,))[0])
    uniques, unique_mm = pair_items(items["us"][1], items["cn"][1], "unique", items.get("tw", (None, None))[1])
    meta = _metadata(item_class, pages, manifest,
                     item_class_code=us_data[0].get("opt", {}).get("ItemClassesCode") if us_data else None,
                     mods_source=("mod table on the base's page" if us_data and single else "ModsView" if us_data else "none: page embeds no ModsView data"),
                     placeholders="'#' replaces each rolled value; ranges lists [min, max] per '#' in English order",
                     generation_types=GENERATION_TYPES)
    table = {"metadata": meta, "mods": mods, "socketables": socketables, "base_types": bases, "uniques": uniques}
    return table, mismatches + base_mm + unique_mm, us_data


KEEP_KEYS = ("mods", "socketables", "base_types", "uniques", "gems", "currencies")


def class_slug(item_class):
    return item_class.lower().replace(" ", "_")


def _read_table(path):
    try:
        table = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return table if isinstance(table, dict) else None


TEXT_LANGS = ("zh_hans", "zh_hant")


RADIUS_LINE = re.compile(r"^(?:Small|Notable) Passive Skills in Radius also grant ")


def trade_radius_lines(stats):
    """{stat id: {en, zh_hans}}: radius jewel modifiers as the Tencent trade site words them.

    The jewel pages list only what can roll now; jewels from before 1.0 carry others, and the site still
    knows them. It writes added values without their sign ("# to maximum Life"), items and PoB with it."""
    lines = {}
    for key, stat in sorted(stats.items()):
        en, zh = stat.get("en") or "", stat.get("zh") or ""
        if RADIUS_LINE.match(en) and CJK.search(zh) and en.count("#") == zh.count("#"):
            lines.setdefault(en, (key.partition(".")[2],
                                  {"en": [re.sub(r" grant (#%?) to ", r" grant +\1 to ", en)], "zh_hans": [zh]}))
    return dict(lines.values())


def client_wordings(trade):
    """{English template skeleton: Simplified template skeletons} of the Tencent trade site's stat list
    (data/trade/stats.json), which words modifiers as the Tencent client does."""
    found = {}
    for stat in trade.values():
        found.setdefault(skeleton(re.sub(r"\s*\(Local\)$", "", stat["en"])), set()).add(skeleton(stat["zh"]))
    return found


def _joined(text):
    return "\n".join(text) if isinstance(text, list) else text


def _wording(record):
    return tuple(skeleton(_joined(record.get(lang) or "")) for lang in ("en",) + TEXT_LANGS)


def _prefer_text(new, old, client):
    """Chinese of `old` that stays in front for the same English text: where the page shows English, and
    where the Tencent trade site words the modifier as `old` and not as the page does."""
    chosen = dict(new)
    if skeleton(_joined(new["en"])) != skeleton(_joined(old["en"])):
        return chosen
    for lang in TEXT_LANGS:
        was, now = _joined(old.get(lang) or ""), _joined(new.get(lang) or "")
        if not was or skeleton(was) == skeleton(now) or was.count("#") != _joined(new["en"]).count("#"):
            continue
        known = client.get(skeleton(_joined(new["en"])), ()) if lang == "zh_hans" else ()
        if not CJK.search(now) or (skeleton(was) in known and skeleton(now) not in known):
            chosen[lang] = old[lang]
    return chosen


def _add_previous(record, olds, current):
    """record["previous"]: the texts of `olds` with a wording, in English or Chinese, no text of `current`
    has, once each (PoB and EE2 can still have the former English)."""
    have = [{w[i] for w in map(_wording, current)} for i in range(1 + len(TEXT_LANGS))]
    kept, seen = [], set()
    for old in olds:
        wording = _wording(old)
        if wording in seen or not any(wording[1:]) or not any(text and text not in have[i] for i, text in enumerate(wording)):
            continue
        seen.add(wording)
        kept.append({k: old[k] for k in TEXT_KEYS + ("section",) if k in old})
    if kept:
        record["previous"] = kept


def _merge_names(new, old):
    """Chinese names: the page's, except where it shows English; former ones go to previous_names."""
    for lang in TEXT_LANGS:
        was = old.get(lang)
        if was and CJK.search(was) and not CJK.search(new.get(lang) or ""):
            new[lang] = was
        former = [n for n in [was] + (old.get("previous_names") or {}).get(lang, [])
                  if n and CJK.search(n) and n != new.get(lang)]
        if former:
            new.setdefault("previous_names", {})[lang] = list(dict.fromkeys(former))


def merge_record(kind, new, old, client):
    """`new` (from the pages) with what `old` (the table it replaces) knows and the pages no longer show.
    Items made before a rewording, and clients that still use it, keep translating."""
    new = dict(new)
    if kind == "mods":
        if new.get("en") and old.get("en"):
            page = dict(new)
            new.update(_prefer_text(new, old, client))
            _add_previous(new, [old, page] + old.get("previous", []), [new])
        return new
    if kind == "socketables":
        names = dict(new["name"])
        _merge_names(names, old["name"])
        olds = {}
        for line in old["lines"]:
            olds.setdefault((line["section"], skeleton(_joined(line["en"]))), line)
        page = new["lines"]
        new["name"] = names
        new["lines"] = [_prefer_text(line, was, client) if was else line for line in page
                        for was in [olds.get((line["section"], skeleton(_joined(line["en"]))))]]
        _add_previous(new, old["lines"] + page + old.get("previous", []), new["lines"])
        return new
    _merge_names(new, old)
    if kind in ("base_types", "uniques"):
        before = [line for key in ("implicits", "explicits") for line in old.get(key, [])]
        olds, page = {}, []
        for line in before:
            olds.setdefault(skeleton(line["en"]), line)
        for key in ("implicits", "explicits"):
            if key in new:
                page += new[key]
                new[key] = [_prefer_text(line, olds[skeleton(line["en"])], client)
                            if skeleton(line["en"]) in olds else line for line in new[key]]
        _add_previous(new, before + page + old.get("previous", []),
                      [line for key in ("implicits", "explicits") for line in new.get(key, [])])
    return new


def carry_forward(tables, previous, keep_text=False, client=None):
    """Keep entries of the tables being replaced that no page lists any more.

    A new season takes mods, runes, bases and gems out of PoE2DB's lists, but items that carry them
    still exist and still need translating. An entry is kept only when no new table of the same kind has
    its key (one that moved to another class is not copied back). Changes the tables in place; returns
    {class: {kind: [kept keys]}}.

    Entries both have take the pages' text; a wording that changed stays beside it as "previous" (names:
    "previous_names"), see merge_record. client: client_wordings() of the Tencent trade site.

    keep_text: entries both tables have keep the previous record too, so only new keys come from the
    pages. For a refresh where the pages' wording is not the game's: PoE2DB's 1.0 cn pages of 12-18
    word runes unlike the Tencent client (获得等同于#%伤害的额外火焰伤害 for 获得相当于伤害 #% 的额外火焰伤害)."""
    present = {k: set() for k in KEEP_KEYS}
    for table in tables.values():
        for k in KEEP_KEYS:
            present[k].update(table.get(k) or {})
    old_mods = {}
    for old in previous.values():
        for key, mod in ((old or {}).get("mods") or {}).items():
            if "<" in str(mod.get("affix")):  # tables before 2026-12-20 had currency links for some
                del mod["affix"]
            old_mods.setdefault(key, mod)
    kept = {}
    for item_class, table in tables.items():
        old = previous.get(item_class) or {}
        for k in KEEP_KEYS:
            if k not in table or not isinstance(old.get(k), dict):
                continue
            missing = sorted(key for key in old[k] if key not in present[k])
            for key in missing:
                table[k][key] = old[k][key]
                if k in ("base_types", "uniques") and not keep_text:
                    # A renamed base keeps its old entry too, often with the same Chinese name.
                    table[k][key] = {**old[k][key], "not_on_page": True}
            if not keep_text:
                for key in table[k]:
                    if key in old[k] and key not in missing:
                        table[k][key] = merge_record(k, table[k][key], old[k][key], client or {})
                    elif k == "mods" and key in old_mods:  # new on this class, known on another
                        table[k][key] = merge_record(k, table[k][key], old_mods[key], client or {})
            else:
                for key in table[k]:
                    if key in old[k]:
                        table[k][key] = old[k][key]
                    elif k == "mods" and key in old_mods:  # new on this class, known on another
                        table[k][key] = dict(table[k][key], **{t: old_mods[key][t] for t in TEXT_KEYS + ("affix",)
                                                               if t in old_mods[key]})
            if missing:
                table[k] = dict(sorted(table[k].items()))
                kept.setdefault(item_class, {})[k] = missing
    return kept


def merge_mods(tables):
    """One reverse-matching index: mod ID -> texts plus the classes it appears on."""
    merged, conflicts = {}, []
    for item_class, table in tables.items():
        for ident, mod in table.get("mods", {}).items():
            entry = {k: mod[k] for k in TEXT_KEYS + ("family", "generation_type", "level", "affix", "previous")
                     if k in mod}
            existing = merged.get(ident)
            if existing is None:
                merged[ident] = dict(entry, classes=[item_class], essences=[])
            elif "en" not in entry or "en" not in existing:
                for k, v in entry.items():
                    existing.setdefault(k, v)
                existing["classes"].append(item_class)
            elif any(existing.get(k) != entry.get(k) for k in ("en", "zh_hans", "zh_hant")):
                conflicts.append({"id": ident, "classes": existing["classes"] + [item_class],
                                  "first": {k: existing.get(k) for k in ("en", "zh_hans", "zh_hant")},
                                  "other": {k: entry.get(k) for k in ("en", "zh_hans", "zh_hant")}})
                existing["classes"].append(item_class)
            else:
                existing["classes"].append(item_class)
                if "previous" in entry:
                    existing.setdefault("previous", []).extend(
                        p for p in entry["previous"] if p not in existing.get("previous", []))
            for essence in mod.get("essences", []):
                if essence not in merged[ident]["essences"]:
                    merged[ident]["essences"].append(essence)
    return merged, conflicts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--pob", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--fetch", action="store_true", help="fetch pages missing from the cache (4 s apart)")
    parser.add_argument("--add-only", action="store_true",
                        help="keep every entry the tables in --out already have; add only new keys from the pages")
    parser.add_argument("--trade", type=Path, default=Path(__file__).resolve().parents[1] / "data/trade/stats.json",
                        help="Tencent trade site stats: which wording the Tencent client uses")
    parser.add_argument("classes", nargs="+", help="page names, e.g. Rings Amulets Skill_Gems")
    args = parser.parse_args(argv)
    global FETCH
    FETCH = args.fetch
    manifest_path = args.cache / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    pob_mods = load_pob_mods(args.pob) if args.pob else None
    pob_bases = load_pob_base_tags(args.pob) if args.pob else None
    resolve_id = pob_id_resolver(pob_mods) if pob_mods else None
    pob_gems = load_pob_gems(args.pob) if args.pob and (args.pob / "src/Data/Gems.lua").exists() else None
    args.out.mkdir(parents=True, exist_ok=True)
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=True)
    tables, summaries = {}, {}
    # Runes and soul cores keep their IDs across seasons: the tables being replaced name them.
    socket_id = socket_resolver(lambda name: _fetcher(args.cache).page("us", name), known_socketables(args.out))
    for item_class in args.classes:
        table, mismatches, us_data = build_class(args.cache, item_class, manifest, resolve_id, socket_id)
        slug = class_slug(item_class)
        summary = {"mismatches": len(mismatches)}
        if "currencies" in table:
            summary.update(currencies=len(table["currencies"]),
                           trade_ids=sum("trade_id" in c for c in table["currencies"].values()))
        elif "gems" in table:
            summary["gems"] = len(table["gems"])
            if pob_gems is not None:
                report = gem_pob_join(table["gems"], pob_gems)
                summary.update(pob_joined=report["joined"], missing_in_pob=len(report["missing_in_pob"]))
                if args.evidence:
                    _write(args.evidence / f"{slug}-pob-join.json", report)
        else:
            summary.update(mods=len(table["mods"]), socketables=len(table["socketables"]), base_types=len(table["base_types"]),
                           uniques=len(table["uniques"]),
                           page_entries=sum(len(v) for data in us_data for _, v in mod_sections(data)))
        if pob_mods is not None and us_data:
            tag_sets = [pob_bases[b["en"]] for b in table["base_types"].values() if b["en"] in pob_bases]
            if not tag_sets:
                tag_sets = [{(us_data[0].get("opt", {}).get("ItemClassesCode") or "").lower(), "default"}]
            report = pob_join(table["mods"], pob_mods, pob_ids_for_tags(args.pob, tag_sets))
            summary.update(pob_joined=report["joined"], pob_text_differs=len(report["text_differs"]),
                           missing_in_pob=len(report["missing_in_pob"]),
                           pob_only=len(report["missing_on_page"]))
            if args.evidence:
                _write(args.evidence / f"{slug}-pob-join.json", report)
        poecharm = args.cache / "poecharm" / "zh-rCN"
        if poecharm.is_dir():
            if "currencies" in table:
                check = {}
            elif "gems" in table:
                check = poecharm_check({}, table["gems"], {}, poecharm)
            else:
                check = poecharm_check(table["mods"], table["base_types"], table["uniques"], poecharm)
            summary["poecharm"] = {k: {"agree": v["agree"], "differ": len(v["differ"]), "absent": len(v["absent"])}
                                   for k, v in check.items()}
            if args.evidence:
                _write(args.evidence / f"{slug}-poecharm-check.json", check)
        table["metadata"]["summary"] = summary
        if args.evidence:
            _write(args.evidence / f"{slug}-mismatches.json", mismatches)
        tables[item_class] = table
        summaries[item_class] = summary
        print(item_class, json.dumps(summary, ensure_ascii=False))
    kept = carry_forward(tables, {c: _read_table(args.out / f"{class_slug(c)}.json") for c in tables},
                         keep_text=args.add_only,
                         client=client_wordings(json.loads(args.trade.read_text(encoding="utf-8")))
                         if args.trade.is_file() else {})
    for item_class, table in tables.items():
        if kept.get(item_class):
            summaries[item_class]["kept_from_previous"] = {k: len(v) for k, v in kept[item_class].items()}
            print(item_class, "kept from the previous table", summaries[item_class]["kept_from_previous"])
        if args.add_only:
            table["metadata"]["add_only"] = "entries the previous table had keep its text; only new keys are from these pages"
        _write(args.out / f"{class_slug(item_class)}.json", table)
    if "Jewels" in tables and args.trade.is_file():
        (args.out / "pages").mkdir(exist_ok=True)
        _write(args.out / "pages/trade_radius_lines.json", {
            "metadata": {"source": "Tencent trade site stats (data/trade/stats.json)", "class": "Jewels"},
            "lines": trade_radius_lines(json.loads(args.trade.read_text(encoding="utf-8")))})
    if args.evidence:
        _write(args.evidence / "kept-from-previous.json", kept)
    if len(args.classes) > 1:
        merged, conflicts = merge_mods(tables)
        _write(args.out / "mods.json", {
            "metadata": {"version": TABLE_VERSION, "site_version": manifest.get("site_version"),
                         "license": LICENSE_NOTE, "classes": [c for c in args.classes if tables[c].get("mods")],
                         "layout": "mod ID -> en/zh_hans/zh_hant templates ('#' per value), ranges, classes, essences; "
                                   "an essence 'line' is a pick-one display text shared by several IDs, "
                                   "not the mod's own text (mods seen only that way have no en); "
                                   "per-class files hold the same mods plus base types, uniques and socketables",
                         "conflicts": len(conflicts)},
            "mods": dict(sorted(merged.items()))})
        if args.evidence:
            _write(args.evidence / "mods-merge-conflicts.json", conflicts)
            _write(args.evidence / "summary.json", summaries)
        print("merged mods", len(merged), "conflicts", len(conflicts))
    return 0


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
