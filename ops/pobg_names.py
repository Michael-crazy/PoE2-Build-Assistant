"""pobg_names.py — the names in POBG's item, currency and glossary data, made the assistant's.

POBG's collectors take Chinese names from poe2db's /cn/ pages, the same pages the assistant's tables come
from; where the two still differ (a page fixed later, a name PoB knows by another English spelling) the
assistant's name wins, so the MCP answers with the words the assistant and its PoB show:

- uniques and bases by English name: data/terms/pob-localization/{uniques,bases}.json
- a unique's base by the base's English name, the same table
- currency by page slug: data/terms/poe2db-1.0/stackable_currency.json
- entity index (lookup_entity) after it is built: gems by slug (data/terms/poe2db-1.0/*_gems.json),
  every other kind from its record, aliases rebuilt with the new name

glossary(): the Simplified glossary from the /us/ and /cn/ Keywords pages (POBG's src.zh_cn.overlay
glossary), read through the shared page cache.
"""
from __future__ import annotations

import json
from pathlib import Path

import pobg_gems


def _read(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _write(path, records):
    Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")


def _table(terms, name, key):
    return json.loads((Path(terms) / "pob-localization" / f"{name}.json").read_text(encoding="utf-8"))[key]


def glossary(work, env, module):
    module(work, env, "src.zh_cn.overlay", "glossary", ".")


def _rename(path, names, en_field="name", zh_field="name_zh_tw"):
    """Set each record's zh_field from names[record[en_field]]["zh_hans"]; returns (records, renamed, changed)."""
    if not Path(path).exists():
        return 0, 0, 0
    records = _read(path)
    renamed = changed = 0
    for record in records:
        zh = (names.get(record.get(en_field)) or {}).get("zh_hans")
        if zh:
            changed += record.get(zh_field) not in (None, zh)
            record[zh_field] = zh
            renamed += 1
    _write(path, records)
    return len(records), renamed, changed


def apply(work, terms):
    data = Path(work) / "data"
    uniques, bases = _table(terms, "uniques", "uniques"), _table(terms, "bases", "bases")
    currency = json.loads((Path(terms) / "poe2db-1.0" / "stackable_currency.json").read_text(encoding="utf-8"))
    currency = currency["currencies"]
    report = {}
    report["uniques"] = _rename(data / "items/uniques.jsonl", uniques, "name")
    report["unique_bases"] = _rename(data / "items/uniques.jsonl", bases, "base", "base_zh_tw")
    report["bases"] = _rename(data / "items/bases.jsonl", bases, "name")
    report["currency"] = _rename(data / "currency/currency.jsonl", currency, "slug")
    return {"names": {k: dict(zip(("records", "assistant_names", "changed"), v)) for k, v in report.items()}}


def index(work, terms):
    """Rename the built entity index's entries the way the records above were renamed."""
    from_records = {}
    data = Path(work) / "data"
    for rel in ("items/uniques.jsonl", "items/bases.jsonl", "currency/currency.jsonl"):
        if (data / rel).exists():
            for record in _read(data / rel):
                if record.get("slug") and record.get("name_zh_tw"):
                    from_records[(rel, record["slug"])] = record["name_zh_tw"]
    gems = pobg_gems.assistant_gems(terms)
    path = data / "catalog/entity_index.jsonl"
    entries = _read(path)
    renamed = 0
    for entry in entries:
        zh = None
        if entry.get("kind", "").endswith("_gem") or entry.get("kind") == "gem":
            zh = (gems.get(entry.get("slug")) or {}).get("zh_hans")
        elif entry.get("record_file"):
            zh = from_records.get((entry["record_file"].removeprefix("data/"), (entry.get("record_key") or {}).get("slug")))
        if zh and zh != entry.get("name_zh_tw"):
            old = entry.get("name_zh_tw")
            entry["name_zh_tw"] = zh
            aliases = [a for a in entry.get("aliases") or [] if a != old]
            entry["aliases"] = aliases + ([zh] if zh not in aliases else [])
            renamed += 1
    _write(path, entries)
    zh = sum(1 for e in entries if e.get("name_zh_tw"))
    return {"index": {"entries": len(entries), "with_zh": zh, "renamed_to_assistant": renamed}}
