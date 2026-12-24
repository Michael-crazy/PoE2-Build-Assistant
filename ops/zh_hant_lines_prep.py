"""Traditional Chinese (international client) text for mod lines the Tencent trade site gave in Simplified only.

PoB can show gems, passives, items and mods in Traditional Chinese (Options > In-game assistant). PoE2DB's
tables have both scripts, but the lines data/trade/stats.json fills in are Simplified. The international trade
API refuses automated requests, so their Traditional text comes from two open projects:
  ee2    Kvan7/Exiled-Exchange-2, renderer/public/data/{en,cmn-Hant}/stats.ndjson (the game's own stat text)
  i18n   woolkingx/PathOfBuilding-PoE2-i18n, locale/zh_TW/LC_MESSAGES/stats.po (same checks as
         ops/zh_tw_fallback_prep.py); used for lines ee2 has not
Only keys of data/terms/pob-localization/mods.json without zh_hant are written. A key with two different
translations in one source is left out of that source.

  python3 -B ops/zh_hant_lines_prep.py --ee2 <dir with en/stats.ndjson, cmn-Hant/stats.ndjson> --ee2-commit SHA \
      --i18n-po stats.po --i18n-commit SHA

Writes data/terms/zh-hant-lines/candidates.json, read by scripts/pob_localization.py --zh-hant.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "ops")]
import pob_localization as loc  # noqa: E402
import zh_tw_fallback_prep as i18n  # noqa: E402
from poe2db_terms import number_key  # noqa: E402

_SIGN_CODE = re.compile(r"\{(\d+):\+d\}")
_SIGNED = re.compile(r"^(?:bonded: )?# to ")


def template(en, zh):
    """English and Traditional text with '#' -> (key, entry) or None (rules of loc.trade_template)."""
    made = loc.trade_template(en.strip(), zh.strip())
    if not made or not made[0] or "{" in zh:
        return None
    key, entry = made
    text = entry["zh_hans"]
    # "# to Level of all Attack Skills": items show the sign, the stat text leaves it out.
    if _SIGNED.match(key) and text.count("#") == 1 and not re.search(r"[+-]#", text):
        text = text.replace("#", "+#")
    out = {"zh_hant": text}
    if "order" in entry:
        out["order"] = {"zh_hant": entry["order"]["zh_hans"]}
    return key, out


def matcher_pairs(en, hant):
    """(English string, Traditional string) pairs of one stat's matchers. Lists that differ (Chinese has no
    plural) pair every English form with the one Chinese form of the same direction."""
    def kind(m):
        return bool(m.get("negate")), m.get("value")
    if [kind(m) for m in en] == [kind(m) for m in hant]:
        return [(a["string"], b["string"]) for a, b in zip(en, hant)]
    if len(en) > 2 and any("value" in m for m in en):  # an option list ("Passives in Radius of #"): by its value
        options = {kind(m): m["string"] for m in hant}
        return [(a["string"], options[kind(a)]) for a in en if a.get("value") is not None and kind(a) in options]
    pairs = []
    for a in en:
        same = [b["string"] for b in hant if bool(b.get("negate")) == bool(a.get("negate"))]
        if len(same) == 1:
            pairs.append((a["string"], same[0]))
    return pairs


def unanimous(found):
    out = {}
    for key, values in found.items():
        if len({json.dumps(v, ensure_ascii=False, sort_keys=True) for v in values}) == 1:
            out[key] = values[0]
    return out


def read_ndjson(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def ee2_lines(en_rows, hant_rows):
    by_ref = defaultdict(list)
    for row in hant_rows:
        if row.get("ref"):
            by_ref[row["ref"]].append(row)
    found = defaultdict(list)
    for row in en_rows:
        rows = by_ref.get(row.get("ref"), [])
        if len(rows) != 1:
            continue
        for en, zh in matcher_pairs(row.get("matchers", []), rows[0].get("matchers", [])):
            made = template(en, zh)
            if made:
                found[made[0]].append(made[1])
    return unanimous(found)


def i18n_lines(text):
    found = defaultdict(list)
    for en, zh in i18n._PO_ENTRY.findall(text.replace("\r\n", "\n")):
        en, zh = _SIGN_CODE.sub(r"+{\1}", en), _SIGN_CODE.sub(r"+{\1}", zh)  # a format code left in: "{0:+d}"
        if en and zh:
            made = i18n.line_template(i18n.po_unescape(en), i18n.po_unescape(zh))
            if made:
                found[made[0]].append(made[1])
    return unanimous(found)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ee2", type=Path, required=True)
    parser.add_argument("--ee2-commit", required=True)
    parser.add_argument("--i18n-po", type=Path, required=True)
    parser.add_argument("--i18n-commit", required=True)
    parser.add_argument("--mods", type=Path, default=ROOT / "data/terms/pob-localization/mods.json")
    parser.add_argument("--out", type=Path, default=ROOT / "data/terms/zh-hant-lines/candidates.json")
    args = parser.parse_args(argv)
    lines = json.loads(args.mods.read_text(encoding="utf-8"))["lines"]
    # Lines a source filled on an earlier run count as missing too, so a rerun finds them again.
    need = {k for k, e in lines.items() if not e.get("zh_hant") or e.get("zh_hant_source")}
    ee2 = ee2_lines(read_ndjson(args.ee2 / "en/stats.ndjson"), read_ndjson(args.ee2 / "cmn-Hant/stats.ndjson"))
    po = i18n_lines(args.i18n_po.read_text(encoding="utf-8"))
    out = {}
    for key in sorted(need):
        for source, table in (("ee2", ee2), ("i18n-zh_TW", po)):
            if key in table:
                out[key] = {**table[key], "source": source}
                break
    data = {"source": {"ee2": {"project": "Kvan7/Exiled-Exchange-2", "commit": args.ee2_commit,
                               "files": [f"renderer/public/data/{lang}/stats.ndjson" for lang in ("en", "cmn-Hant")]},
                       "i18n-zh_TW": {"project": "woolkingx/PathOfBuilding-PoE2-i18n", "commit": args.i18n_commit,
                                      "files": ["locale/zh_TW/LC_MESSAGES/stats.po"]}},
            "lines": out}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    counts = {s: sum(e["source"] == s for e in out.values()) for s in ("ee2", "i18n-zh_TW")}
    print(json.dumps({"need": len(need), "found": len(out), **counts}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
