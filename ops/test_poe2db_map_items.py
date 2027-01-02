import json
import unittest

import poe2db_map_items as maps
from poe2db_map_items import terms


def table(name, rows):
    return f'<div id="{name}" class="tab-pane"><table><tbody>' + "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows) + "</tbody></table></div>"


RAW = '<br><span class="secondary">map pack size +% final from map [16]</span>'
VALUE = '<span class="mod-value">(15<span class="ndash">—</span>19)</span>'


class WaystoneTests(unittest.TestCase):
    def pages(self, more=()):
        us = [["1", "Prefix", f"Monsters deal {VALUE}% of Damage as Extra Chaos{RAW}"], ["1", "Prefix", RAW[4:]]]
        cn = [["1", "前缀", f"怪物造成等同于 {VALUE}% 伤害的额外混沌伤害{RAW}"], ["1", "前缀", RAW[4:]], *more]
        return {"us": table("DesecratedWaystoneMods", [["Abyssal", "Prefix", "Area is overrun"]]) + table("WaystonesMods", us),
                "cn": table("DesecratedWaystoneMods", [["深渊的", "前缀", "区域被占据"]]) + table("引路石Mods", cn)}

    def pair(self, pages):
        mods = {}
        rows = {side: maps.waystone_mods(page) for side, page in pages.items()}
        return mods, maps.pair_by_place(rows, "Waystone", mods)

    def test_rows_pair_by_place_without_the_raw_stats(self):
        mods, problems = self.pair(self.pages())
        self.assertEqual(problems, [])
        self.assertEqual([mod["zh_hans"] for mod in mods.values()], [["区域被占据"], ["怪物造成等同于 #% 伤害的额外混沌伤害"]])
        self.assertEqual([mod.get("affix") for mod in mods.values()], [{"en": "Abyssal", "zh_hans": "深渊的"}, None])

    def test_lists_of_different_length_are_an_error(self):
        with self.assertRaises(ValueError):
            self.pair(self.pages(more=[["1", "后缀", "多出来的一条"]]))

    def test_trade_site_wording_is_kept_beside_the_page_text(self):
        mods, _ = self.pair(self.pages())
        maps.add_trade_wordings(mods, {
            "a": {"en": "Monsters deal #% of Damage as Extra Chaos", "zh": "怪物造成相当于伤害 #% 的额外混沌伤害"},
            "b": {"en": "Area is overrun", "zh": "召唤生物的伤害"}})
        self.assertEqual([mod.get("previous") for mod in mods.values()], [None, [
            {"en": ["Monsters deal #% of Damage as Extra Chaos"], "zh_hans": ["怪物造成相当于伤害 #% 的额外混沌伤害"]}]])


class CommittedTableTests(unittest.TestCase):
    def test_every_tablet_and_tier_has_its_chinese_name(self):
        classes = json.loads((maps.ROOT / "data/terms/poe2db-1.0/pages/map_items.json").read_text(encoding="utf-8"))["classes"]
        self.assertEqual(sorted(classes["Tablet"]["base_types"]), sorted(maps.TABLETS))
        self.assertEqual({base["zh_hans"] for base in classes["Waystones"]["base_types"].values()},
                         {f"引路石（ {tier} 阶）" for tier in range(1, 17)})
        for entry in (*classes["Tablet"]["base_types"].values(), *classes["Tablet"]["uniques"].values()):
            self.assertRegex(entry["zh_hans"], "[一-鿿]")
            self.assertIn({"en": "# uses remaining", "zh_hans": "剩余次数：#"},
                          [{key: line[key] for key in ("en", "zh_hans")} for line in entry["implicits"]])


if __name__ == "__main__":
    unittest.main()
