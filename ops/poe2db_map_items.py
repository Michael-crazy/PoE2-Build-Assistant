"""Tablets and Waystones for the Tencent price check: names and modifiers in every language.

  python3 ops/poe2db_map_items.py --cache DIR [--fetch] --out data/terms/poe2db-1.0/pages/map_items.json

PoB has neither item, so they stay out of the class tables (which feed PoB's terms and the MCP data); only
scripts/item_text.py reads this file. A tablet's own page has its base line, its modifiers (ModsView) and its
uniques. The Waystones page lists the 16 tiers and two plain tables: the modifiers and the desecrated ones.
Lines a page shows only as a raw stat ("map pack size +% final from map [16]") are item properties in the game.
"""
import argparse
import hashlib
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import poe2db_terms as terms  # noqa: E402

TABLETS = [f"{name}_Tablet" for name in ("Abyss", "Breach", "Delirium", "Expedition", "Irradiated", "Overseer",
                                         "Ritual", "Temple")]
WAYSTONES = "Waystones"
PAGES = TABLETS + [WAYSTONES]
_TABLE = re.compile(r'id="([^"]*Mods)" class="tab-pane.*?<tbody[^>]*>(.*?)</tbody>', re.S)
_TIER = re.compile(r'<a class="whiteitem Map"[^>]*href="(?:/\w+/)?(Waystone_[^"]*Tier_\d+[^"]*)">([^<]+)</a>')


def tablet_base(page):
    """The page's own base: its name and base line (the first implicit, before the uniques' cards)."""
    name = html.unescape(re.search(r'property="og:title" content="([^"]*)"', page).group(1))
    return {"name": name, "implicits": terms._blocks(page.split('class="UniqueItem"')[0], "implicitMod")[:1]}


def waystone_mods(page):
    """Both tables' rows as ModsView-like entries, in page order."""
    rows = []
    for name, body in _TABLE.findall(page):
        desecrated = name.startswith("Desecrated")
        for row in re.findall(r"<tr>(.*?)</tr>", body, re.S):
            first, kind, text = re.findall(r"<td>(.*?)</td>", row, re.S)
            text = terms._RAW_STAT.sub("", terms._BADGE.sub("", text)).strip()
            rows.append({"Level": "0" if desecrated else first, "Name": first if desecrated else "",
                         "ModGenerationTypeID": terms._AFFIX_TYPES[kind], "str": re.sub(r"^(?:<br\s*/?>)+", "", text)})
    return rows


def pair_by_place(rows, prefix, mods):
    """Pair entries by place (the lists are the same in every language) into mods. Neither the plain tables nor
    a tablet's hover links give a mod ID: it is made from the English text, and a repeated text is kept once."""
    sizes = {side: len(found) for side, found in rows.items()}
    if len(set(sizes.values())) != 1:
        raise ValueError(f"{prefix}: the lists differ in length {sizes}")
    kept = {side: [] for side in rows}
    for index, us in enumerate(rows["us"]):
        if not us["str"]:
            continue
        lines, ranges = terms.parse_mod_text(us["str"])
        text = json.dumps([us["ModGenerationTypeID"], lines, ranges])
        code = prefix + hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
        if code in mods or any(entry["Code"] == code for entry in kept["us"]):
            continue
        for side in rows:
            kept[side].append(dict(rows[side][index], Code=code))
    return terms.pair_mods(*({"normal": kept[side]} if side in kept else None for side in terms.SIDES), mods=mods)[1]


def add_trade_wordings(mods, stats):
    """The Tencent trade site words a few lines differently from PoE2DB; either can be the client's."""
    wordings = {}
    for stat in stats.values():
        if re.match("怪物|玩家|区域|地图", stat["zh"]):  # "Monster Damage Penetrates" is mistranslated as a minion's
            wordings.setdefault(stat["en"], set()).add(stat["zh"])
    for mod in mods.values():
        for en, zh in zip(mod["en"], mod["zh_hans"]):
            for other in sorted(wordings.get(en, ())):
                if re.sub(r"\s", "", other) != re.sub(r"\s", "", zh):
                    mod.setdefault("previous", []).append({"en": [en], "zh_hans": [other]})


def build(cache):
    mismatches = []
    tablets = {"mods": {}, "base_types": {}, "uniques": {}}
    for slug in TABLETS:
        pages = terms._read_pages(cache, slug)
        data = {side: terms.extract_modsview(page) for side, page in pages.items()}
        problems = pair_by_place({side: [dict(entry) for entry in found["normal"]] for side, found in data.items()},
                                 "Tablet", tablets["mods"])
        bases = {side: {slug: tablet_base(page)} for side, page in pages.items()}
        uniques = {side: terms.parse_items(page)[1] for side, page in pages.items()}
        for kind, key, items in (("base", "base_types", bases), ("unique", "uniques", uniques)):
            found, more = terms.pair_items(items["us"], items["cn"], kind, items.get("tw"))
            tablets[key].update(found)
            problems += more
        mismatches += [dict(problem, page=slug) for problem in problems]
    pages = terms._read_pages(cache, WAYSTONES)
    mods = {}
    problems = pair_by_place({side: waystone_mods(page) for side, page in pages.items()}, "Waystone", mods)
    tiers = {side: {slug: {"name": html.unescape(name).strip(), "implicits": []} for slug, name in _TIER.findall(page)}
             for side, page in pages.items()}
    bases, more = terms.pair_items(tiers["us"], tiers["cn"], "base", tiers.get("tw"))
    mismatches += [dict(problem, page=WAYSTONES) for problem in problems + more]
    return {"Tablet": tablets, "Waystones": {"mods": mods, "base_types": bases, "uniques": {}}}, mismatches


def slim(classes):
    for table in classes.values():
        table["mods"] = {key: {name: mod[name] for name in ("generation_type", "affix", "en", "zh_hans", "zh_hant", "ranges",
                                                        "previous") if name in mod} for key, mod in sorted(table["mods"].items())}
    return classes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--fetch", action="store_true", help="fetch pages missing from the cache")
    parser.add_argument("--trade", type=Path, default=ROOT / "data/trade/stats.json", help="Tencent trade stats")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    terms.FETCH = args.fetch
    classes, mismatches = build(args.cache)
    for table in classes.values():
        add_trade_wordings(table["mods"], json.loads(args.trade.read_text(encoding="utf-8")))
    slim(classes)
    if len(classes["Waystones"]["base_types"]) != 16 or len(classes["Tablet"]["base_types"]) != len(TABLETS):
        raise SystemExit("a tablet or a Waystone tier is missing")
    record = {"metadata": {"version": terms.TABLE_VERSION, "script": "ops/poe2db_map_items.py",
                           "pages": [f"https://poe2db.tw/{{us,cn,tw}}/{page}" for page in PAGES],
                           "license": terms.LICENSE_NOTE},
              "classes": classes}
    args.out.write_text(json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for problem in mismatches:
        print("mismatch", json.dumps(problem, ensure_ascii=False))
    print({name: {key: len(part) for key, part in table.items()} for name, table in classes.items()})


if __name__ == "__main__":
    main()
