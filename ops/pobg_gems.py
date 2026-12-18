"""pobg_gems.py — POBG's gem records from the shared page cache, named the way the assistant names them.

collect(): POBG's collect_gems (listing pages and one /us/ detail page per gem; with POBG_POE2DB_CACHE
these are the pages scripts/poe2db_fetch.py `gems` keeps in the shared cache, so nothing is fetched
twice). apply(): every gem record gets the assistant's Simplified name (data/terms/poe2db-1.0/*_gems.json,
the names the assistant and its PoB show) and the Simplified description of the gem's PoB skill
(data/terms/pob-localization/gem_tooltips.json), in POBG's Chinese slot (`*_zh_tw`; POBG_ZH=cn answers
them as zh_cn).
"""
from __future__ import annotations

import json
from pathlib import Path

GEM_FILES = ("skill_gems", "spirit_gems", "support_gems")
DETAIL_FILES = ("skill_gems/Skill_Gems_Detail.jsonl", "spirit_gems/Spirit_Gems_Detail.jsonl",
                "support_skill_gems/Support_Gems_Detail.jsonl")
LISTING_FILES = ("skill_gems/Skill_Gems_Listing.jsonl", "spirit_gems/Spirit_Gems_Listing.jsonl",
                 "support_skill_gems/Support_Gems_Listing.jsonl")


def collect(work, env, module, offline=False):
    module(work, env, "src.scrapers.collect_gems", "--kind", "all", "--lang", "en",
           *(["--from-cache"] if offline else []))


def assistant_gems(terms):
    """{slug: {"en", "zh_hans", ...}} from the assistant's PoE2DB gem tables."""
    out = {}
    for name in GEM_FILES:
        path = Path(terms) / "poe2db-1.0" / f"{name}.json"
        for slug, gem in json.loads(path.read_text(encoding="utf-8"))["gems"].items():
            out.setdefault(slug, gem)
    return out


def descriptions(terms):
    """{page slug: Simplified description} from gem_tooltips.json; a page with several PoB skills takes
    its first skill that has one."""
    table = json.loads((Path(terms) / "pob-localization" / "gem_tooltips.json").read_text(encoding="utf-8"))
    out = {}
    for effect in table["effects"].values():
        text = effect.get("description")
        text = text.get("zh_hans") if isinstance(text, dict) else None
        if text and effect.get("page"):
            out.setdefault(effect["page"], text)
    return out


def _slug(record):
    return record.get("slug") or str(record.get("href") or "").rstrip("/").rsplit("/", 1)[-1]


def apply(work, terms):
    gems, texts = assistant_gems(terms), descriptions(terms)
    report = {}
    for rel in DETAIL_FILES + LISTING_FILES:
        path = Path(work) / "data" / rel
        if not path.exists():
            continue
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        named = described = 0
        for record in records:
            slug = _slug(record)
            gem = gems.get(slug)
            if gem and gem.get("zh_hans"):
                record["name_zh_tw"] = gem["zh_hans"]
                named += 1
            if rel in DETAIL_FILES and texts.get(slug):
                record["description_zh_tw"] = texts[slug]
                described += 1
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        report[rel] = {"records": len(records), "zh_names": named,
                       **({"zh_descriptions": described} if rel in DETAIL_FILES else {})}
    return {"gems": report}
