import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import item_recognition_check as check  # noqa: E402
import item_text  # noqa: E402

META = {"metadata": {"item_class": "Two_Hand_Swords"}}


class ItemRecognitionTests(unittest.TestCase):
    def setUp(self):
        self.terms = item_text._TERMS
        self.addCleanup(lambda: setattr(item_text, "_TERMS", self.terms))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name) / "poe2db"
        self.dir.mkdir()
        self.table = {**META, "base_types": {
            "Old": {"en": "Arced Longsword", "zh_hans": "弧刃长剑", "implicits": [], "not_on_page": True},
            "Arced_Blade": {"en": "Arced Blade", "zh_hans": "弧刃长剑", "implicits": []}},
            "uniques": {"Hiltless": {
                "en": "Hiltless", "zh_hans": "无击", "base": {"en": "Arced Blade", "zh_hans": "弧刃长剑"}, "implicits": [],
                "explicits": [{"en": "You are Blood-Soaked", "zh_hans": "你处于浸血状态"},
                              {"en": "Attacks deal # to # Added Physical\nDamage per 10 Blood Loss on you",
                               "zh_hans": "你每有 10 点失血，攻击\n附加 # 到 # 点物理伤害"}]}}}
        self.save()

    def save(self):
        (self.dir / "mods.json").write_text(json.dumps({"mods": {}}), encoding="utf-8")
        (self.dir / "two_hand_swords.json").write_text(json.dumps(self.table, ensure_ascii=False), encoding="utf-8")
        item_text._TERMS = item_text.Terms(self.dir)

    ROW = ("uniques", "Hiltless", "无击", "Arced Blade", "弧刃长剑",
           ["You are Blood-Soaked", "Attacks deal 3 to 6 Added Physical", "Damage per 10 Blood Loss on you"],
           ["你处于浸血状态", "你每有 10 点失血，攻击", "附加 3 到 6 点物理伤害"])

    def test_modifier_with_numbers_on_other_lines(self):
        self.assertEqual(check.problems_of(self.ROW), [])
        new, _, total = check.check(check.table_items(self.dir), {})
        self.assertEqual((new, total), ({}, 2))  # the base the pages dropped is not checked

    def test_dropped_unique_is_a_problem(self):
        del self.table["uniques"]["Hiltless"]
        self.save()
        self.assertEqual([what for what, _ in check.problems_of(self.ROW)], ["name", "line", "line", "line"])

    def test_known_problem_is_let_through(self):
        row = ("base_types", "Other Sword", "弧刃长剑", None, None, [], [])
        self.assertEqual(check.check([row], {})[0], {"Other Sword": [("name", "弧刃长剑 -> Arced Blade")]})
        self.assertEqual(check.check([row], {"Other Sword|name": "reason"})[:2], ({}, {"Other Sword|name"}))

    def test_item_not_in_the_game_gives_way(self):
        self.table["base_types"] = {
            "DNT": {"en": "[DNT-UNUSED] Arced Blade", "zh_hans": "弧刃长剑", "implicits": []}, **self.table["base_types"]}
        self.save()
        self.assertEqual(check.check(check.table_items(self.dir), {})[0], {})

    def test_committed_affix_names_are_plain_text(self):
        mods = json.loads((item_text.DATA / "mods.json").read_text(encoding="utf-8"))["mods"]
        self.assertEqual([key for key, mod in mods.items() if "<" in str(mod.get("affix"))], [])

    def test_committed_radius_jewel_lines(self):
        item_text._TERMS = item_text.Terms()
        lines = json.loads((item_text.DATA / "pages/trade_radius_lines.json").read_text(encoding="utf-8"))["lines"]
        self.assertGreater(len(lines), 150)
        for line in lines.values():
            text = line["zh_hans"][0].replace("#", "3")
            result = item_text.parse_item("\n".join([
                "物品类别: 珠宝", "稀有度: 稀有", "苦痛 之眼", "失落的蓝玉", "--------", "物品等级: 80", "--------", text]))
            with self.subTest(text):
                self.assertEqual(result["unrecognized"], [])
                self.assertIn("Passive Skills in Radius also grant ", result["text"])
                self.assertIn("\nRadius: Small\n", result["text"])

    def test_committed_tables(self):
        item_text._TERMS = item_text.Terms()
        known = json.loads(check.KNOWN.read_text(encoding="utf-8"))["known"]
        self.assertEqual(check.check(check.table_items(item_text.DATA), known)[0], {})


if __name__ == "__main__":
    unittest.main()
