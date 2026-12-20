#!/usr/bin/env python3
"""Before a release: does the price check's translation (scripts/item_text.py) know every unique and base type?

    python -B ops/item_recognition_check.py [--pobg <POBG checkout>] [--terms data/terms/poe2db-1.0]
    python -B ops/item_recognition_check.py --report          # prints the same, always exit 0

An item Tencent clients copy is turned into English from data/terms/poe2db-1.0; one the table lacks shows up
as an unknown item. Each unique and base type is written as such a copy (Simplified, lowest rolls) and
translated. The run fails when

  - the name or the base type does not come out as the item's English name;
  - a modifier that has Chinese is not translated, or comes out as another text.

Items come from the tables themselves and, with --pobg (default $POBG_HOME), from the MCP's data
(data/zh_cn/items/*.jsonl, only read): it is parsed from the same PoE2DB pages by other code, so an item our
parser drops is still in it. Known gaps, each with its reason, are in data/terms/recognition-known.json;
one that no longer happens is reported so that it gets removed.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import item_text  # noqa: E402

KNOWN = ROOT / "data/terms/recognition-known.json"
RANGE = re.compile(r"\(([+-]?\d+(?:\.\d+)?)\s*[—–-]\s*[+-]?\d+(?:\.\d+)?\)")


def lowest(line):
    """'(90—130)% increased' -> '90% increased'; '#' (our templates) -> '7'."""
    return RANGE.sub(r"\1", line).replace("#", "7")


def lines_of(texts):
    return [lowest(part) for text in texts for part in (text or "").split("\n") if part.strip()]


def plain(text):
    """For comparing: no values, signs, spaces or plural s."""
    return re.sub(r"[+-]|s\b", "", item_text.NUMBER.sub("#", text.replace(" (implicit)", ""))).replace(" ", "").casefold()


def has_chinese(text):
    return bool(item_text.CJK.search(text or ""))


def table_items(terms):
    """(kind, English name, Simplified names, English base, Simplified base, English lines, Simplified lines)"""
    # Runes and idols are also listed as base types of the classes they fit; only their names can be on a copy.
    runes = json.loads((Path(terms) / "augment.json").read_text(encoding="utf-8")).get("base_types", {}) \
        if (Path(terms) / "augment.json").is_file() else {}
    for path in sorted(Path(terms).glob("*.json")):
        table = json.loads(path.read_text(encoding="utf-8"))
        for kind in ("uniques", "base_types"):
            for key, entry in (table.get(kind) or {}).items():
                if path.stem == "augment" or key in runes:
                    entry = {**entry, "implicits": [], "explicits": []}
                if entry.get("not_on_page"):
                    continue  # its Chinese name may be another item's now
                mods = [m for key in ("implicits", "explicits") for m in entry.get(key, []) if has_chinese(m.get("zh_hans"))]
                base = entry.get("base") or {}
                yield (kind, entry["en"], entry.get("zh_hans"), base.get("en"), base.get("zh_hans"),
                       lines_of(m["en"] for m in mods), lines_of(m["zh_hans"] for m in mods))


def pobg_items(pobg):
    for kind, name in (("uniques", "uniques.jsonl"), ("base_types", "bases.jsonl")):
        path = Path(pobg) / "data/zh_cn/items" / name
        for row in path.read_text(encoding="utf-8").splitlines():
            if not row.strip():
                continue
            row = json.loads(row)
            yield (kind, row["name"], row.get("name_zh_tw"), row.get("base"), row.get("base_zh_tw"),
                   *(lines_of(line for key in ("implicits", "mods") for line in row.get(key + side, []))
                     for side in ("", "_zh_tw")))


def problems_of(item):
    """[(what, text)] for one item: name, base, or the Simplified modifier lines that do not translate."""
    kind, en, zh, base_en, base_zh, en_lines, zh_lines = item
    if not has_chinese(zh):
        return []  # PoE2DB has no Simplified name: nothing to look up
    unique = kind == "uniques"
    names = [zh] + ([base_zh] if unique and has_chinese(base_zh) else [])
    text = "\n".join(["稀有度: " + ("传奇" if unique else "普通"), *names, "--------", "物品等级: 80", "--------",
                      *(line + ("" if unique else " (implicit)") for line in zh_lines)])
    result = item_text.parse_item(text, "zh_hans")
    out = []
    got = [line for line in result["lines"] if line["kind"] == "name"]
    if unique:
        if got[0]["english"] != en:
            out.append(("name", f"{zh} -> {got[0]['english']}"))
        if len(names) > 1 and result["base"] != base_en:
            out.append(("base", f"{base_zh} -> {result['base']}"))
    elif result["base"] != en:
        out.append(("name", f"{zh} -> {result['base']}"))
    mods = [line for line in result["lines"] if line["section"] == 2 and line["kind"] != "separator"]
    wanted = plain("".join(en_lines))
    for line in mods:
        if line["kind"] in ("joined", "marker"):
            continue
        if not has_chinese(line["text"]):
            continue  # "20% less [random stat]": the page has no Chinese for it
        if line["status"] != "matched":
            out.append(("line", line["text"]))
        elif plain(line["english"].replace("\n", "")) not in wanted:
            out.append(("other text", f"{line['text']} -> {line['english']}"))
    return out


def check(items, known, wording=True):
    """({English name: [(what, text)]}, known ones seen, items checked). wording=False: that a modifier is
    translated counts, not into which words (the MCP's data can pair a page's stale line with a new one)."""
    new, seen, total = {}, set(), 0
    for item in items:
        if item[1].startswith("[DNT"):
            continue  # the game's own mark for an item that cannot be found
        total += 1
        for what, text in problems_of(item):
            if what == "other text" and not wording:
                continue
            key = f"{item[1]}|{what}"
            if key in known:
                seen.add(key)
            elif (what, text) not in new.setdefault(item[1], []):
                new[item[1]].append((what, text))
    return {k: v for k, v in new.items() if v}, seen, total


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--terms", type=Path, default=item_text.DATA)
    parser.add_argument("--pobg", type=Path, default=os.environ.get("POBG_HOME") or None)
    parser.add_argument("--known", type=Path, default=KNOWN)
    parser.add_argument("--report", action="store_true", help="只报告，不因问题失败")
    args = parser.parse_args(argv)
    item_text._TERMS = item_text.Terms(args.terms)
    known = json.loads(args.known.read_text(encoding="utf-8"))["known"] if args.known.is_file() else {}
    problems, seen_all, totals = {}, set(), {}
    sources = {"助手的表": table_items(args.terms)}
    if args.pobg:
        sources["MCP 数据"] = pobg_items(args.pobg)
    for label, items in sources.items():
        new, seen, totals[label] = check(items, known, wording=label == "助手的表")
        seen_all |= seen
        if new:
            problems[label] = new
    stale = sorted(set(known) - seen_all) if args.pobg else []
    count = sum(len(v) for v in problems.values())
    print(json.dumps({"ok": not count, "checked": totals, "known": len(seen_all), "known_no_longer_seen": stale,
                      "problems": problems}, ensure_ascii=False, indent=1))
    if count and not args.report:
        print(f"[item-check] 查价翻译认不全 {count} 件装备，不能发版", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
