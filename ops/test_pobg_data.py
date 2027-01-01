"""Tests for the POBG data generator's parts: ops/pobg_tree.py, pobg_gems.py, pobg_names.py, pobg_data.py."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import unittest.mock

import pobg_data
import pobg_gems
import pobg_names
import pobg_tree


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def terms(root):
    """A small copy of the assistant's tables the generator reads."""
    write_json(root / "pob-localization/uniques.json", {"uniques": {"Wanderlust": {"zh_hans": "漫游者"}}})
    write_json(root / "pob-localization/bases.json", {"bases": {"Wrapped Sandals": {"zh_hans": "缠布便鞋"}}})
    write_json(root / "poe2db-1.0/stackable_currency.json",
               {"currencies": {"Orb_of_Alchemy": {"en": "Orb of Alchemy", "zh_hans": "点金石"}}})
    for name, slug, zh in (("skill_gems", "Fireball", "火球"), ("spirit_gems", "Grim_Feast", "饕餮飨宴"),
                           ("support_gems", "Fork", "分裂")):
        write_json(root / f"poe2db-1.0/{name}.json", {"gems": {slug: {"en": slug, "zh_hans": zh}}})
    write_json(root / "pob-localization/gem_tooltips.json", {"effects": {
        "FireballPlayer": {"page": "Fireball", "description": {"zh_hans": "发射一个火球。"}},
        "Other": {"page": "Fork", "description": "not a table"}}})
    return root


class HtmlParserTests(unittest.TestCase):
    def run_with(self, output):
        done = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
        with unittest.mock.patch.object(pobg_data.subprocess, "run", return_value=done):
            pobg_data.check_html_parser()

    def test_a_parser_that_loses_lines_stops_the_run(self):
        self.run_with("[0, 0]\n")
        for output in ("[0, 1]\n", ""):
            with self.assertRaises(SystemExit):
                self.run_with(output)


class TreeTests(unittest.TestCase):
    def test_plain_turns_numbered_tables_into_lists(self):
        table = {"fields": {1: "a", 2: {"fields": {"x": 1}}}}
        self.assertEqual(pobg_tree.plain(table), ["a", {"x": 1}])
        self.assertEqual(pobg_tree.plain({"fields": {2: "b", 3: "c"}}), {"2": "b", "3": "c"})

    def test_group_ids_with_gaps_keep_their_place(self):
        groups = pobg_tree.plain({"fields": {1: {"fields": {"x": 10}}, 3: {"fields": {"x": 30}}}})
        self.assertEqual(pobg_tree.group_list(groups), [{"x": 10}, None, {"x": 30}])
        self.assertEqual(pobg_tree.group_list([{"x": 10}]), [{"x": 10}])

    def test_quest_reward_nodes_are_left_out_of_the_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "src/TreeData/1_0/tree.lua"
            path.parent.mkdir(parents=True)
            path.write_text("return {\n\tgroups={ [1]={ x=1, y=2 } },\n\tnodes={\n"
                            "\t\t[11]={ skill=11, stringId=\"life1\", stats={ [1]=\"a\" } },\n"
                            "\t\t[22]={ skill=22, stringId=\"QuestFlagRewardPassiveSkullUsed\", stats={ [1]=\"b\" } }\n\t}\n}\n",
                            encoding="utf-8")
            self.assertEqual(list(pobg_tree.load_tree(tmp, "1_0")["nodes"]), ["11"])

    def test_node_lines_keep_english_without_a_template(self):
        node = {"stats": ["10% increased Fire Damage", "+5 to Strength"]}
        entry = {"lines": [{"key": "#% increased fire damage", "zh_hans": "火焰伤害提高 #%"}]}
        en, zh = pobg_tree.node_lines(node, entry)
        self.assertEqual(en, node["stats"])
        self.assertEqual(zh[1], "+5 to Strength")
        self.assertIn("10", zh[0])
        self.assertIn("火焰伤害", zh[0])

    def test_tree_files_lay_pob_names_over_poe2db(self):
        pob = {"nodes": {"7": {"skill": 7, "name": "Heat", "stats": ["+5 to Strength"]},
                         "9": {"skill": 9, "name": "New", "stats": []}}}
        db = {"nodes": {"a": {"skill": 7, "name": "Old", "stats": []}},
              "classes": [{"name": "Witch", "ascendancies": [{"name": "[Lich|Lich]"}]}]}
        passives = {"nodes": {"7": {"zh_hans": "热量", "lines": []}},
                    "classes": {"Witch": {"zh_hans": "女巫"}}, "ascendancies": {"Lich": {"zh_hans": "巫妖"}}}
        en, zh, report = pobg_tree.tree_files(pob, db, passives)
        self.assertEqual(en["nodes"]["a"]["name"], "Heat")
        self.assertEqual(zh["nodes"]["a"]["name"], "热量")
        self.assertEqual(zh["nodes"]["9"]["name"], "New")      # a PoB-only node, kept in English
        self.assertEqual(zh["classes"][0]["name"], "女巫")
        self.assertEqual(zh["classes"][0]["ascendancies"][0]["name"], "巫妖")
        self.assertEqual(db["nodes"]["a"]["name"], "Old")      # the input is not changed
        self.assertEqual((report["nodes"], report["pob_only"], report["ascendancies_zh"]), (2, 1, 1))


class NameTests(unittest.TestCase):
    def test_gems_take_the_assistant_names_and_descriptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            work, table = Path(tmp) / "work", terms(Path(tmp) / "terms")
            detail = work / "data/skill_gems/Skill_Gems_Detail.jsonl"
            listing = work / "data/support_skill_gems/Support_Gems_Listing.jsonl"
            write_jsonl(detail, [{"slug": "Fireball", "name_zh_tw": "火球術"}, {"slug": "Unknown"}])
            write_jsonl(listing, [{"href": "https://poe2db.tw/us/Fork"}])
            report = pobg_gems.apply(work, table)["gems"]
            self.assertEqual(read_jsonl(detail)[0], {"slug": "Fireball", "name_zh_tw": "火球",
                                                     "description_zh_tw": "发射一个火球。"})
            self.assertNotIn("name_zh_tw", read_jsonl(detail)[1])
            self.assertEqual(read_jsonl(listing)[0]["name_zh_tw"], "分裂")
            self.assertEqual(report["skill_gems/Skill_Gems_Detail.jsonl"],
                             {"records": 2, "zh_names": 1, "zh_descriptions": 1})

    def test_items_and_currency_take_the_assistant_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            work, table = Path(tmp) / "work", terms(Path(tmp) / "terms")
            data = work / "data"
            write_jsonl(data / "items/uniques.jsonl", [{"slug": "Wanderlust", "name": "Wanderlust",
                                                        "name_zh_tw": "流浪者", "base": "Wrapped Sandals"}])
            write_jsonl(data / "items/bases.jsonl", [{"slug": "Wrapped_Sandals", "name": "Wrapped Sandals"}])
            write_jsonl(data / "currency/currency.jsonl", [{"slug": "Orb_of_Alchemy", "name_zh_tw": "点金石"}])
            report = pobg_names.apply(work, table)["names"]
            unique = read_jsonl(data / "items/uniques.jsonl")[0]
            self.assertEqual((unique["name_zh_tw"], unique["base_zh_tw"]), ("漫游者", "缠布便鞋"))
            self.assertEqual(read_jsonl(data / "items/bases.jsonl")[0]["name_zh_tw"], "缠布便鞋")
            self.assertEqual(report["uniques"], {"records": 1, "assistant_names": 1, "changed": 1})
            self.assertEqual(report["currency"], {"records": 1, "assistant_names": 1, "changed": 0})

    def test_index_takes_the_record_and_gem_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            work, table = Path(tmp) / "work", terms(Path(tmp) / "terms")
            data = work / "data"
            write_jsonl(data / "items/uniques.jsonl", [{"slug": "Wanderlust", "name_zh_tw": "漫游者"}])
            write_jsonl(data / "catalog/entity_index.jsonl", [
                {"slug": "Fireball", "kind": "skill_gem", "name_zh_tw": "火球術", "aliases": ["fireball", "火球術"]},
                {"slug": "Wanderlust", "kind": "item_unique", "name_zh_tw": "流浪者", "aliases": ["wanderlust", "流浪者"],
                 "record_file": "data/items/uniques.jsonl", "record_key": {"slug": "Wanderlust"}},
                {"slug": "Accuracy", "kind": "keyword", "name_zh_tw": "命中", "aliases": ["accuracy", "命中"],
                 "record_file": "data/kg/keywords.jsonl", "record_key": {"slug": "Accuracy"}}])
            report = pobg_names.index(work, table)["index"]
            rows = read_jsonl(data / "catalog/entity_index.jsonl")
            self.assertEqual(rows[0]["aliases"], ["fireball", "火球"])
            self.assertEqual((rows[1]["name_zh_tw"], rows[1]["aliases"]), ("漫游者", ["wanderlust", "漫游者"]))
            self.assertEqual(rows[2]["name_zh_tw"], "命中")
            self.assertEqual(report, {"entries": 3, "with_zh": 3, "renamed_to_assistant": 2})


class KeywordTests(unittest.TestCase):
    def test_slugs_from_pobgs_own_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            work, pobg, rel = Path(tmp, "work"), Path(tmp, "pobg"), "passive_tree/passive_nodes.jsonl"
            write_jsonl(pobg / "data" / rel, [{"id": "4", "name": "Shock Chance", "keyword_slugs": ["Shock", "Hit"]},
                                              {"id": "5", "name": "Old Name", "keyword_slugs": ["Armour"]}])
            write_jsonl(work / "data" / rel, [{"id": "4", "name": "Shock Chance", "keyword_slugs": ["Hit", "Stun"]},
                                              {"id": "5", "name": "New Name", "keyword_slugs": []}])
            gems = "skill_gems/Skill_Gems_Listing.jsonl"
            write_jsonl(pobg / "data" / gems, [{"slug": "Arc", "name": "Arc", "tag_slugs": ["Spells", "Lightning"]}])
            write_jsonl(work / "data" / gems, [{"slug": "Arc", "name": "Arc", "tag_slugs": []}])
            self.assertEqual(pobg_names.keywords(work, pobg), {rel: [1, 1], gems: [1, 0]})
            self.assertEqual(read_jsonl(work / "data" / gems), [{"slug": "Arc", "name": "Arc", "tag_slugs": ["Spells", "Lightning"]}])
            self.assertEqual([r["keyword_slugs"] for r in read_jsonl(work / "data" / rel)], [["Shock", "Hit", "Stun"], []])


class GeneratorTests(unittest.TestCase):
    def test_work_copy_has_working_tree_files_and_the_kept_overlay_sets(self):
        with tempfile.TemporaryDirectory() as tmp:
            pobg, work = Path(tmp) / "pobg", Path(tmp) / "work"
            write_json(pobg / "src/zh_cn/catalog.json", {"sources": {}})
            write_jsonl(pobg / "data/campaign/areas.jsonl", [{"name_zh_tw": "河岸"}])
            write_jsonl(pobg / "data/zh_cn/campaign/areas.jsonl", [{"name_zh_tw": "污流河畔"}])
            write_jsonl(pobg / "data/zh_cn/items/bases.jsonl", [{"old": True}])
            subprocess.run(["git", "init", "-q", str(pobg)], check=True)
            subprocess.run(["git", "-C", str(pobg), "add", "-A"], check=True)
            write_json(pobg / "src/zh_cn/catalog.json", {"sources": {"edited": True}})   # not committed
            pobg_data.make_work(pobg, work)
            self.assertEqual(json.loads((work / "src/zh_cn/catalog.json").read_text())["sources"], {"edited": True})
            self.assertEqual(read_jsonl(work / "data/campaign/areas.jsonl"), [{"name_zh_tw": "污流河畔"}])
            self.assertFalse((work / "data/zh_cn").exists())
            self.assertFalse((work / "data/items").exists())   # a generated set is never taken from the overlay

    def test_copy_out_replaces_only_generated_sets(self):
        with tempfile.TemporaryDirectory() as tmp:
            pobg, work = Path(tmp) / "pobg", Path(tmp) / "work"
            write_jsonl(pobg / "data/zh_cn/items/gone.jsonl", [{}])
            write_jsonl(pobg / "data/zh_cn/atlas/a.jsonl", [{}])
            write_jsonl(work / "data/items/bases.jsonl", [{}])
            write_jsonl(work / "data/atlas/a.jsonl", [{"new": 1}])
            self.assertEqual(pobg_data.copy_out(work, pobg), ["items"])
            self.assertEqual(sorted(p.name for p in (pobg / "data/zh_cn/items").iterdir()), ["bases.jsonl"])
            self.assertEqual(read_jsonl(pobg / "data/zh_cn/atlas/a.jsonl"), [{}])

    def test_copy_out_takes_the_gem_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            pobg, work = Path(tmp) / "pobg", Path(tmp) / "work"
            write_jsonl(pobg / "data/pob/gems.json", [{"old": 1}])
            write_jsonl(work / "data/pob/gems.json", [{"new": 1}])
            self.assertEqual(pobg_data.copy_out(work, pobg), ["pob"])
            self.assertEqual(read_jsonl(pobg / "data/pob/gems.json"), [{"new": 1}])

    def test_unknown_step_is_refused(self):
        with self.assertRaises(SystemExit):
            pobg_data.main(["--pobg", "/p", "--engine", "/e", "--only", "passives,nope"])


if __name__ == "__main__":
    unittest.main()
