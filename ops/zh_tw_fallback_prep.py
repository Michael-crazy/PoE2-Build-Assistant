"""Traditional (zh_TW) fallback for PoB names and mod lines PoE2DB and the Tencent trade site leave out.

The user's rule for gaps: Simplified where a source has it, else Traditional for now. This collects the
Traditional text of the PathOfBuilding-PoE2-i18n project (locale/zh_TW/LC_MESSAGES/*.po at a release
tag; the zh_CN side has only interface strings) for what PoB shows:
  names   passive node names (every tree version PoB ships), gem, base and unique names
  lines   mod and passive stat lines as number templates ('#'), from stats.po and passives.po
stats.po holds whole lines with their numbers; a line becomes a template only when its numbers are
exactly the numbers of the English line, and lines in a machine word order ("(12-14)%提高傷害單手武器",
"+10對所有屬性") or with English left in are dropped.

Writes data/terms/zh-tw-fallback/candidates.json. scripts/pob_localization.py uses it last, after
PoE2DB and the Tencent trade site, and marks every entry it takes with its source.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pob_localization as loc  # noqa: E402
from poe2db_terms import number_key  # noqa: E402

PO_FILES = ("passives", "skills", "items", "stats", "pob")
_PO_ENTRY = re.compile(r'^msgid "((?:[^"\\]|\\.)*)"\nmsgstr "((?:[^"\\]|\\.)*)"', re.M)
_MARKUP = re.compile(r"\[(?:[^\]|]*\|)?([^\]]*)\]")
_PLACE = re.compile(r"\{\d+\}")
# Value first, then the verb or the stat: word order of a machine translation.
_MACHINE = re.compile(r"^[+\-]?(?:#|\(?[\d.]+(?:-[\d.]+)?\)?)%?\s*(?:增加|減少|提高|降低|更多|更少|對|的)")
_LATIN = re.compile(r"[A-Za-z]{3,}")
# Text that starts with the value keeps the English word order when the English line has a verb or a
# condition ("#%火焰承受傷害" for "#% increased Fire Damage taken", the verb lost); the game never
# writes that. A plain "+# <stat>" line ("+# 敏捷需求") is fine.
_VALUE_FIRST = re.compile(r"^[+\-]?#")
_ORDERED = re.compile(r"\b(?:increased|reduced|more|less|chance|while|during|per|with|at|on|taken|when|if|for|of|by|as|"
                      r"from|in|to be|slower|faster)\b")
# A range where PoB has one value: the text of a mod's roll ("(#-#)%冰冷"), often cut short.
_RANGE = re.compile(r"\(\s*[#\d.]+\s*-\s*[#\d.]+\s*\)")


def po_unescape(text):
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), text)


def read_po(source, tag, name):
    text = subprocess.run(["git", "-C", str(source), "show", f"{tag}:locale/zh_TW/LC_MESSAGES/{name}.po"],
                          capture_output=True, text=True, check=True).stdout
    out = {}
    for en, zh in _PO_ENTRY.findall(text):
        if en and zh:
            out.setdefault(po_unescape(en), []).append(po_unescape(zh))
    return out


def clean(zh):
    return _MARKUP.sub(r"\1", zh).replace("\n", "").strip()


def line_template(en, zh):
    """A stats.po / passives.po line -> (key, {zh_hant, order}) or None (see the module docstring)."""
    zh = clean(_PLACE.sub("#", zh))
    if not loc._CJK.search(zh) or _LATIN.search(zh) or _MACHINE.match(zh) or _RANGE.search(zh):
        return None
    made = loc.trade_template(_PLACE.sub("#", en), zh)
    if not made:
        return None
    key, entry = made
    if _VALUE_FIRST.match(entry["zh_hans"]) and _ORDERED.search(key):
        return None
    out = {"zh_hant": entry["zh_hans"]}
    if "order" in entry:
        out["order"] = {"zh_hant": entry["order"]["zh_hans"]}
    return key, out


def pob_shown(pob_root):
    """English names and lines PoB shows: {kind: set}."""
    trees = sorted(p.name for p in (Path(pob_root) / "src" / "TreeData").iterdir()
                   if (p / "tree.lua").exists() and re.fullmatch(r"\d+_\d+", p.name))
    node_names, tree_lines = set(), set()
    for version in trees:
        nodes, _ = loc.load_pob_tree(pob_root, version)
        for node in nodes.values():
            if isinstance(node.get("name"), str):
                node_names.add(node["name"].strip())
            tree_lines.update(line for line in node.get("stats") or [] if isinstance(line, str))
    lines = {line for entries in loc.load_pob_mod_lines(pob_root).values() for ls in entries.values() for line in ls}
    lines |= loc.load_pob_unique_lines(pob_root) | tree_lines
    gems = {f.get("name") for f in loc.load_pob_gem_keys(pob_root).values() if f.get("name")}
    return {"node_names": node_names, "gems": gems, "bases": loc.load_pob_base_names(pob_root),
            "uniques": loc.load_pob_unique_names(pob_root), "lines": lines}


def unanimous(values):
    values = list(dict.fromkeys(values))
    return values[0] if len(values) == 1 else None


def build(po, shown):
    names = {}
    for kind, files in (("node_names", ("passives",)), ("gems", ("skills", "pob")), ("bases", ("items",)),
                        ("uniques", ("items",))):
        table = {}
        for name in sorted(shown[kind]):
            for f in files:
                zh = unanimous(clean(z) for z in po[f].get(name, []))
                if zh and loc._CJK.search(zh) and not _LATIN.search(zh):
                    table[name] = zh
                    break
        names[kind] = table
    keys = {number_key(line): line for line in shown["lines"]}
    found = {}
    for f in ("passives", "stats"):
        for en, zhs in po[f].items():
            key = number_key(_PLACE.sub("#", en))
            if key not in keys:
                continue
            for zh in zhs:
                made = line_template(en, zh)
                if made and made[0] == key:
                    found.setdefault(key, []).append(json.dumps(made[1], ensure_ascii=False, sort_keys=True))
    lines = {}
    for key, values in sorted(found.items()):
        counts = {v: values.count(v) for v in values}
        best = max(counts.values())
        winners = [v for v, n in counts.items() if n == best]
        if len(winners) == 1:  # the most frequent translation; ties are left out
            lines[key] = json.loads(winners[0])
    return {"names": names, "lines": lines}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--i18n", type=Path, default=Path.home() / ".local/state/poe2-assistant/i18n/source",
                        help="git checkout of woolkingx/PathOfBuilding-PoE2-i18n")
    parser.add_argument("--tag", default="v0.23.1-i1")
    parser.add_argument("--pob", type=Path, required=True, help="PoB tree (sources/pob.json commit)")
    parser.add_argument("--out", type=Path, default=ROOT / "data/terms/zh-tw-fallback/candidates.json")
    args = parser.parse_args(argv)
    commit = subprocess.run(["git", "-C", str(args.i18n), "rev-list", "-n1", args.tag], capture_output=True,
                            text=True, check=True).stdout.strip()
    po = {name: read_po(args.i18n, args.tag, name) for name in PO_FILES}
    out = build(po, pob_shown(args.pob))
    out["source"] = {"project": "woolkingx/PathOfBuilding-PoE2-i18n", "tag": args.tag, "commit": commit,
                     "files": [f"locale/zh_TW/LC_MESSAGES/{n}.po" for n in PO_FILES]}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"names: " + ", ".join(f"{k} {len(v)}" for k, v in out["names"].items()) + f"; lines {len(out['lines'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
