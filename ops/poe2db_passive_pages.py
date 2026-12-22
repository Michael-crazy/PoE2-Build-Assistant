#!/usr/bin/env python3
"""Simplified passive names and stat lines from PoE2DB's own pages, for the 1.0 tree (data_cn.json is English).

PoE2DB's tree file for the cn site (/data/passive-skill-tree/1.0/data_cn.json) is byte-identical to the us
file in the 1.0 season, while its cn pages are translated. This script reads those pages instead:

  anoint list   /us|cn/Amulets (one request each, already fetched for the item tables): every anointable
                notable with its name and stat lines, paired by position and slug
  ascendancies  /us|cn/Ascendancy_class: the ascendancy notables, keyed by ascendancy and English name
  node pages    /cn/<Name> (one page per passive name): every node with that name, keyed by
                PassiveSkillsHash (= the node's skill id in the tree and in PoB)
  quest rewards /cn/<Name> for PoB's 1.0 quest reward nodes and their choices (--pob), which PoE2DB's tree
                file does not have; same node page format, keyed by PassiveSkillsHash (a choice's effectId)
  item pages    /cn|us/<Name> for the gems, bases and uniques PoB has and PoE2DB's item class pages
                lack (coverage.json missing_names): the page's own popup name, "items"

  python3 -B ops/poe2db_passive_pages.py [--need <pob-localization dir>] [--pob <PoB checkout>] [--fetch] [--limit N] \
      --out data/terms/poe2db-1.0/pages/passive_pages.json

--need reads passives.json/fallback.json from a pob_localization run and lists the English names whose
Simplified text is missing or is the Traditional fill; with --fetch those names' node pages are fetched
through scripts/poe2db_fetch.py (shared cache, 4 s between requests, one process at a time). Without
--fetch only cached pages are used. scripts/pob_localization.py --tree-pages lays the table over the cn
tree for nodes whose cn name has no Chinese.
"""
import argparse
import html
import json
from pathlib import Path
import re
import sys
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import poe2db_fetch  # noqa: E402

FORMAT = "poe2db-passive-pages/1"
LICENSE_NOTE = (
    "PoE2DB (https://poe2db.tw) wiki content is available under CC BY-NC-SA 3.0 unless "
    "otherwise noted. Game data (c) Grinding Gear Games."
)
_CJK = re.compile(r"[㐀-鿿]")
_BLOCK = '<div class="col"><div class="d-flex border-top rounded">'
# passivePopup, notablePopup, keystonePopup, ascendancyPassivePopup, ...
_POPUP = re.compile(r'<div class="newItemPopup \w*(?:passive|Passive|notable|keystone|mastery|Mastery|jewel|Jewel)\w*Popup')


def _text(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def _lines(fragment):
    return [_text(x) for x in re.findall(r'<div class="implicitMod">(.*?)</div>', fragment, re.S)]


def parse_blocks(page):
    """Passive cards of a list page (Amulets anoint list, Ascendancy_class): slug, name, lines, the
    linked ascendancy slug (None on the anoint list)."""
    out = []
    starts = [m.start() for m in re.finditer(re.escape(_BLOCK), page)] + [len(page)]
    for start, end in zip(starts, starts[1:]):
        seg = page[start:end]
        name = re.search(r'<a class="PassiveSkills"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', seg, re.S)
        if not name:
            continue
        asc = re.search(r'<div class="property">[^<]*<span[^>]*><a class="[^"]*"[^>]*href="/\w+/([^"]+)"', seg)
        out.append({"slug": urllib.parse.unquote(name.group(1).split("/")[-1]), "name": _text(name.group(2)),
                    "lines": _lines(seg), "asc": urllib.parse.unquote(asc.group(1)) if asc else None})
    return out


def parse_node_page(page):
    """A /cn/<Name> page: one popup per node, then its ID and PassiveSkillsHash cards.
    Returns [{"hash", "id", "name", "en", "lines"}]."""
    out = []
    starts = [m.start() for m in _POPUP.finditer(page)] + [len(page)]
    for start, end in zip(starts, starts[1:]):
        seg = page[start:end]
        svg = seg.find("<svg")
        seg = seg if svg < 0 else seg[:svg]
        ident = re.search(r'<div class="name">PassiveSkillsHash</div>\s*<div class="value">(\d+)</div>', seg)
        if not ident:
            continue
        name = re.search(r'<div class="itemName[^"]*">(.*?)</div>', seg, re.S)
        # The English name closes the popup; a quest reward has its flavour text just before it.
        en = re.search(r'</div>\s*(?:</div>\s*)?<div>\s*([^<]+?)\s*</div>\s*</div>\s*</div>', seg)
        node_id = re.search(r'<div class="name">ID</div>\s*<div class="value">([^<]*)</div>', seg)
        stats = seg.split('<div class="Stats">', 1)
        out.append({"hash": ident.group(1), "id": node_id.group(1) if node_id else None,
                    "name": _text(name.group(1)) if name else "", "en": html.unescape(en.group(1)) if en else None,
                    "lines": _lines(stats[1].split('<div class="itemboximage">', 1)[0]) if len(stats) > 1 else []})
    return out


_ITEM_POPUP = re.compile(r'<div class="newItemPopup (Gem|Unique|Normal|normal)Popup')
ITEM_KINDS = {"Gem": "gem", "Unique": "unique", "Normal": "base", "normal": "base"}


def parse_item_name(page):
    """An item or gem page's own popup: (kind, name) from its first itemName, or None."""
    match = _ITEM_POPUP.search(page or "")
    if not match:
        return None
    name = re.search(r'<div class="itemName[^"]*">\s*<span class="lc">(.*?)</span>', page[match.end():], re.S)
    return (ITEM_KINDS[match.group(1)], _text(name.group(1))) if name else None


def slugs(name):
    """PoE2DB page names for an English passive name, most likely first (apostrophes dropped, spaces as
    underscores; a trailing underscore when a gem or item has the plain name)."""
    base = name.replace("'", "").replace("’", "").replace(" ", "_")
    return [base, base + "_"]


def pair_list_pages(us_page, cn_page):
    """Pair the us and cn cards of one list page by position; slugs must agree."""
    us, cn = parse_blocks(us_page), parse_blocks(cn_page)
    if len(us) != len(cn):
        raise ValueError(f"list pages differ: {len(us)} us cards, {len(cn)} cn cards")
    pairs = []
    for a, b in zip(us, cn):
        if (a["slug"], a["asc"]) != (b["slug"], b["asc"]):
            raise ValueError(f"list pages out of step at {a['slug']} / {b['slug']}")
        pairs.append((a, b))
    return pairs


def _entry(us, cn, source):
    if not _CJK.search(cn["name"]):
        return None
    return {"en": us["name"], "zh_hans": cn["name"], "en_lines": us["lines"], "lines": cn["lines"],
            "slug": us["slug"], "source": source}


def build(fetcher, need=(), fetch=False, limit=None, log=print, items=None):
    table = {"notables": {}, "ascendancies": {}, "nodes": {}, "items": {}}
    report = {"notables": 0, "notable_conflicts": [], "ascendancies": 0, "node_pages": {}, "names_not_found": []}
    used = []
    for page, section in (("Amulets", "notables"), ("Ascendancy_class", "ascendancies")):
        us, cn = fetcher.page("us", page), fetcher.page("cn", page)
        if not us or not cn:
            continue
        used += [poe2db_fetch.page_url("us", page), poe2db_fetch.page_url("cn", page)]
        for a, b in pair_list_pages(us, cn):
            entry = _entry(a, b, page)
            if not entry:
                continue
            key = f"{a['asc'].replace('_', ' ')}/{a['name']}" if section == "ascendancies" else a["name"]
            old = table[section].get(key)
            if old and (old["zh_hans"], old["lines"]) != (entry["zh_hans"], entry["lines"]):
                report["notable_conflicts"].append(key)
                continue
            table[section][key] = entry
    report["notables"] = len(table["notables"])
    report["ascendancies"] = len(table["ascendancies"])
    fetched = [0]

    def get(lang, slug):
        url = poe2db_fetch.page_url(lang, slug)
        if fetcher.cached_file(url) is None and not fetcher.is_missing(url):
            if not fetch or (limit is not None and fetched[0] >= limit):
                return url, False, None
            fetched[0] += 1
        return url, True, fetcher.get(url)

    for name in sorted(need):
        found = False
        for slug in slugs(name):
            url, available, page = get("cn", slug)
            if not available:
                break
            if page is None:  # 404: the page with a trailing underscore exists only next to this one
                break
            nodes = [n for n in parse_node_page(page) if n["en"] == name and _CJK.search(n["name"])]
            if not nodes:
                continue
            used.append(url)
            en_lines = {}
            if any(len(n["lines"]) > 1 for n in nodes):
                # Several lines: the us page gives their English, to put them in the tree's order.
                us_url, us_available, us_page = get("us", slug)
                if us_page:
                    used.append(us_url)
                    # The us popup's own name is the English one, so its name line under it can be blank:
                    # pair by PassiveSkillsHash.
                    hashes = {n["hash"] for n in nodes}
                    en_lines = {n["hash"]: n["lines"] for n in parse_node_page(us_page)
                                if n["hash"] in hashes and name in (n["en"], n["name"])}
            for node in nodes:
                entry = {"en": name, "zh_hans": node["name"], "lines": node["lines"], "slug": slug,
                         "source": "node-page"}
                if node["hash"] in en_lines:
                    entry["en_lines"] = en_lines[node["hash"]]
                table["nodes"][node["hash"]] = entry
            found = True
            break
        if not found:
            report["names_not_found"].append(name)
    report["node_pages"] = {"names": len(need), "nodes": len(table["nodes"]), "fetched_now": fetched[0]}
    # Gems, bases and uniques PoB has and the item class pages lack: the item's own page, its first
    # popup's name in cn and in us (the us name must be PoB's English name, the kind PoB's table).
    report["items_not_found"] = []
    for name, kind in sorted((items or {}).items()):
        slug = slugs(name)[0]
        url, available, page = get("cn", slug)
        cn = parse_item_name(page) if available and page else None
        if cn and cn[0] == kind and _CJK.search(cn[1]):
            us_url, us_available, us_page = get("us", slug)
            if us_available and parse_item_name(us_page) == (kind, name):
                used += [url, us_url]
                table["items"][name] = {"en": name, "zh_hans": cn[1], "kind": kind, "slug": slug, "source": "item-page"}
                continue
        report["items_not_found"].append(name)
    report["items"] = len(table["items"])
    manifest = fetcher.manifest()
    pages = {p.get("url"): p for p in manifest.get("pages", [])}
    sources = [pages.get(poe2db_fetch.normalize(u), {"url": u}) for u in sorted(set(used))]
    return table, report, sources


def need_names(localization):
    """English names whose Simplified passive text is missing or still the Traditional fill."""
    def lacking(entry):
        hans, hant = entry.get("zh_hans"), entry.get("zh_hant")
        return not (isinstance(hans, str) and _CJK.search(hans)) or hans == hant

    passives = json.loads((Path(localization) / "passives.json").read_text(encoding="utf-8"))
    names = set()
    entries = list(passives["nodes"].values()) + list(passives.get("node_options", {}).get("options", {}).values())
    tree_names = set()
    for entry in entries:
        if not entry.get("en"):
            continue
        tree_names.add(entry["en"])
        if lacking(entry) or any(isinstance(l, dict) and lacking(l) for l in entry.get("lines") or []):
            names.add(entry["en"])
    fallback = Path(localization) / "fallback.json"
    if fallback.is_file():  # names only the Traditional name table has (nodes PoB shows under another id)
        names |= {en for en in json.loads(fallback.read_text(encoding="utf-8"))["node_names"] if en not in tree_names}
    return names


def pob_page_names(pob_root):
    """English names of the PoB nodes and choices PoE2DB's 1.0 tree file lacks: the quest reward nodes
    (isQuestReward) and their choices, which have their own cn pages keyed by PassiveSkillsHash."""
    import pob_localization
    version = pob_localization.pob_tree_version(pob_root)
    nodes, _ = pob_localization.load_pob_tree(pob_root, version)
    names = set()
    for node in nodes.values():
        if not node.get("isQuestReward"):
            continue
        names.add(node.get("name"))
        for option in (node.get("options") or {}).values():
            option = pob_localization._unwrap(option)
            names.add(option.get("name"))
    return {name for name in names if name}


def need_items(localization):
    """{English name: kind} of the gems, bases and uniques pob_localization found no PoE2DB entry for, or
    only a Traditional name (coverage.json missing_names, zh_hans_english_names)."""
    coverage = json.loads((Path(localization) / "coverage.json").read_text(encoding="utf-8"))
    out = {}
    for table, kind in (("gems", "gem"), ("bases", "base"), ("uniques", "unique")):
        report = coverage.get(table, {})
        for name in (report.get("missing_names") or []) + (report.get("zh_hans_english_names") or []):
            out.setdefault(name, kind)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, default=poe2db_fetch.DEFAULT_CACHE)
    parser.add_argument("--need", type=Path, help="pob_localization output dir: names still lacking Simplified")
    parser.add_argument("--pob", type=Path, help="PoB checkout: also its quest reward nodes and their choices")
    parser.add_argument("--fetch", action="store_true", help="fetch the node pages not in the cache yet")
    parser.add_argument("--limit", type=int, help="fetch at most this many new pages")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    fetcher = poe2db_fetch.Fetcher(args.cache, offline=not args.fetch, log=lambda m: print("fetch", m, flush=True))
    need = need_names(args.need) if args.need else set()
    if args.pob:
        need |= pob_page_names(args.pob)
    items = need_items(args.need) if args.need and (args.need / "coverage.json").is_file() else {}
    previous = json.loads(args.out.read_text(encoding="utf-8")) if args.out.is_file() else {}
    table, report, sources = build(fetcher, need, args.fetch, args.limit, items=items)
    # Pages read in an earlier run stay (their names may be translated now and no longer "needed").
    # A list page that could not be read (--offline) leaves its earlier entries.
    for section in ["nodes", "items"] + [s for s in ("notables", "ascendancies") if not table[s]]:
        for key, entry in (previous.get(section) or {}).items():
            table[section].setdefault(key, entry)
    old_sources = {s.get("url"): s for s in (previous.get("metadata") or {}).get("sources", [])}
    for source in sources:
        old_sources[source.get("url")] = source
    meta = {"format": FORMAT, "site": poe2db_fetch.SITE, "license": LICENSE_NOTE,
            "sources": sorted(old_sources.values(), key=lambda s: s.get("url", ""))}
    out = {"metadata": meta, **{k: dict(sorted(v.items())) for k, v in table.items()}}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    report["nodes_total"] = len(out["nodes"])
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("names_not_found", "items_not_found")}, ensure_ascii=False))
    print("names not found:", len(report["names_not_found"]), "items not found:", len(report["items_not_found"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
