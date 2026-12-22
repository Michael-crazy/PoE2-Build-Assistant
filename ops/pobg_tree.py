"""pobg_tree.py — the passive tree inputs of POBG's collect_passives, made from the assistant's own data.

ops/pobg_data.py calls prepare() before `python -m src.scrapers.collect_passives --offline` runs in its
work copy of POBG. collect_passives reads three files from its cache; this module writes them:

- output/cache/pob2/tree_<v>.json: PoB's TreeData/<v>/tree.lua of the engine the assistant pins (the 1.0
  tree ships as Lua only). Read with the assistant's Lua table reader (never executes Lua). A 1.0 stat can
  hold several lines; they are split, as PoB does when it loads the tree.
- output/cache/pob2/QuestRewards_<v>.lua: the engine's src/Data/QuestRewards.lua.
- output/cache/poe2db_tree/data_<poe2db v>_{en,zh-tw}.json: poe2db's tree viewer file (data_us.json,
  through the shared page cache) for classes, ascendancy ids and points. Its nodes carry PoB's English
  name and lines ("en"), and the assistant's Simplified name and lines ("zh-tw", the Chinese slot):
  data/terms/pob-localization/passives.json, the table the assistant's PoB shows. poe2db's own 1.0
  data_cn.json has English names, so it is not used.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import shutil

from index_pob_classes import table_at
from pob_localization import localize_line, pob_tree_version

# PoB's QuestRewards.lua as of b21d413dc, for PoB checkouts after upstream #2951 removed it (data/pob/README.md).
QUEST_REWARDS = Path(__file__).resolve().parents[1] / "data" / "pob" / "QuestRewards.lua"
POE2DB_TREE = "https://poe2db.tw/data/passive-skill-tree/{version}/data_us.json"
_CJK = re.compile(r"[\u3400-\u9fff]")


def tree_version(engine):
    """PoB's latest tree version (e.g. 1_0)."""
    return pob_tree_version(engine)


def poe2db_version(version):
    """PoB 1_0 -> poe2db 1.0."""
    return version.replace("_", ".")


def plain(value):
    """table_at's {"fields": ...} tables as JSON values: 1..n keys become a list."""
    if isinstance(value, dict) and "fields" in value:
        fields = value["fields"]
        keys = list(fields)
        if keys and all(isinstance(k, int) for k in keys) and sorted(keys) == list(range(1, len(keys) + 1)):
            return [plain(fields[k]) for k in sorted(keys)]
        return {str(k): plain(v) for k, v in fields.items()}
    return value


def load_tree(engine, version):
    path = Path(engine) / "src" / "TreeData" / version / "tree.lua"
    text = path.read_text(encoding="utf-8")
    tree = plain(table_at(text, text.index("{", text.index("return")), path, escaped_strings=True))
    for node in tree["nodes"].values():
        if isinstance(node, dict) and node.get("stats"):
            node["stats"] = [line for stat in node["stats"] for line in str(stat).split("\n")]
    tree["groups"] = group_list(tree["groups"])
    # Quest rewards PoB keeps as free nodes off the tree: nobody can path to them, and the MCP has them
    # from QuestRewards.lua.
    tree["nodes"] = {key: node for key, node in tree["nodes"].items()
                     if not (isinstance(node, dict) and str(node.get("stringId", "")).startswith("QuestFlagRewardPassive"))}
    return tree


def group_list(groups):
    """Groups as the list collect_passives indexes (group id g is at g - 1). An export may leave ids
    out; the table is then keyed, and a missing id becomes None."""
    if isinstance(groups, dict):
        return [groups.get(str(i)) for i in range(1, max(map(int, groups), default=0) + 1)]
    return groups


def node_lines(node, entry):
    """(en lines, zh lines) for one PoB node: zh from the assistant's templates, English where it has none."""
    en = list(node.get("stats") or [])
    zh = []
    templates = (entry or {}).get("lines") or []
    for i, line in enumerate(en):
        template = templates[i] if i < len(templates) else None
        text = None
        if template and template.get("zh_hans"):
            text = localize_line(line, template["zh_hans"], (template.get("order") or {}).get("zh_hans"))
        zh.append(text or line)
    return en, zh


def tree_files(pob_tree, poe2db_us, passives):
    """(en, zh) tree viewer files: poe2db's file with every PoB node's names and lines laid over it."""
    en, zh = copy.deepcopy(poe2db_us), copy.deepcopy(poe2db_us)
    report = {"nodes": 0, "zh_names": 0, "lines": 0, "zh_lines": 0, "pob_only": 0}
    by_skill = {lang: {str(n.get("skill")): key for key, n in doc["nodes"].items() if isinstance(n, dict) and "skill" in n}
                for lang, doc in (("en", en), ("zh", zh))}
    for ident, node in pob_tree["nodes"].items():
        if not isinstance(node, dict) or "skill" not in node and ident == "root":
            continue
        skill = str(node.get("skill", ident))
        entry = passives["nodes"].get(skill)
        en_lines, zh_lines = node_lines(node, entry)
        name = node.get("name") or ""
        zh_name = (entry or {}).get("zh_hans") or ""
        zh_name = zh_name if _CJK.search(zh_name) else name
        for lang, doc, nm, lines in (("en", en, name, en_lines), ("zh", zh, zh_name, zh_lines)):
            key = by_skill[lang].get(skill)
            if key is None:
                key = skill
                doc["nodes"][key] = {"skill": int(skill) if skill.isdigit() else skill}
                if lang == "en":
                    report["pob_only"] += 1
            doc["nodes"][key]["name"] = nm
            doc["nodes"][key]["stats"] = lines
        report["nodes"] += 1
        report["zh_names"] += zh_name != name or bool(_CJK.search(name))
        report["lines"] += len(en_lines)
        report["zh_lines"] += sum(bool(_CJK.search(z)) for z in zh_lines)
    asc_zh = {name: v.get("zh_hans") for name, v in passives.get("ascendancies", {}).items()}
    cls_zh = {name: v.get("zh_hans") for name, v in passives.get("classes", {}).items()}
    for cls in zh.get("classes") or []:
        cls["name"] = cls_zh.get(plain_name(cls.get("name"))) or cls.get("name")
        for asc in cls.get("ascendancies") or []:
            asc["name"] = asc_zh.get(plain_name(asc.get("name"))) or asc.get("name")
    report["classes_zh"] = sum(bool(_CJK.search(str(c.get("name")))) for c in zh.get("classes") or [])
    report["ascendancies_zh"] = sum(bool(_CJK.search(str(a.get("name"))))
                                    for c in zh.get("classes") or [] for a in c.get("ascendancies") or [])
    return en, zh, report


def plain_name(name):
    return re.sub(r"\[(?:[^\]|]*\|)?([^\]]*)\]", r"\1", str(name or "")).strip()


def prepare(work, engine, fetcher, passives_path):
    work, engine = Path(work), Path(engine)
    version = tree_version(engine)
    pob2 = work / "output" / "cache" / "pob2"
    pob2.mkdir(parents=True, exist_ok=True)
    tree = load_tree(engine, version)
    (pob2 / f"tree_{version}.json").write_text(json.dumps(tree, ensure_ascii=False), encoding="utf-8")
    rewards = engine / "src" / "Data" / "QuestRewards.lua"
    if not rewards.exists():  # removed upstream in v0.27.0 (#2951); POBG still reads its act table
        rewards = QUEST_REWARDS
    shutil.copyfile(rewards, pob2 / f"QuestRewards_{version}.lua")

    db_version = poe2db_version(version)
    text = fetcher.get(POE2DB_TREE.format(version=db_version))
    if text is None:
        raise SystemExit(f"poe2db tree data {db_version} is not in the page cache (and not on the site)")
    passives = json.loads(Path(passives_path).read_text(encoding="utf-8"))
    en, zh, report = tree_files(tree, json.loads(text), passives)
    out = work / "output" / "cache" / "poe2db_tree"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"data_{db_version}_en.json").write_text(json.dumps(en, ensure_ascii=False), encoding="utf-8")
    (out / f"data_{db_version}_zh-tw.json").write_text(json.dumps(zh, ensure_ascii=False), encoding="utf-8")
    set_catalog_versions(work, version, db_version)
    print(json.dumps({"tree_version": version, "poe2db_tree": db_version, **report}, ensure_ascii=False), flush=True)
    return report


def set_catalog_versions(work, version, db_version):
    """The work copy's zh_cn catalog names the tree versions the files above are for."""
    path = Path(work) / "src" / "zh_cn" / "catalog.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    sources = catalog.setdefault("sources", {})
    sources.setdefault("pob2_tree", {})["version"] = version
    sources.setdefault("passive_tree_data", {})["version"] = db_version
    path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
