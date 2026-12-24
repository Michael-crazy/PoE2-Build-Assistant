"""Traditional text for Simplified-only mod lines: the open projects' files and the join into the tables."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ops"), str(ROOT / "scripts")]
import pob_localization as loc  # noqa: E402
import zh_hant_lines_prep as prep  # noqa: E402


class SourceTests(unittest.TestCase):
    def test_template_shows_the_sign_and_written_numbers(self):
        self.assertEqual(prep.template("# to Level of all Attack Skills", "#全部攻擊技能等級"),
                         ("# to level of all attack skills", {"zh_hant": "+#全部攻擊技能等級"}))
        self.assertEqual(prep.template("#% increased Damage per 10 Strength", "每10點力量，增加#%傷害"),
                         ("#% increased damage per # strength",
                          {"zh_hant": "每#點力量，增加#%傷害", "order": {"zh_hant": [1, 0]}}))
        self.assertIsNone(prep.template("# to # Damage per # Life", "每#生命#至#傷害"))  # order unknown

    def test_matchers_pair_by_direction_and_option(self):
        en = [{"string": "#% increased X"}, {"string": "#% reduced X", "negate": True}]
        zh = [{"string": "增加#%X"}, {"string": "減少#%X", "negate": True}]
        self.assertEqual(prep.matcher_pairs(en, zh), [("#% increased X", "增加#%X"), ("#% reduced X", "減少#%X")])
        plural = [{"string": "# Charm Slots"}, {"string": "# Charm Slot", "value": 1}]
        self.assertEqual([zh for _, zh in prep.matcher_pairs(plural, [{"string": "#護符欄位"}])], ["#護符欄位"] * 2)
        options = [{"string": f"Allocates {n}", "value": v} for n, v in (("A", 1), ("B", 2), ("C", 3))]
        self.assertEqual(prep.matcher_pairs(options, [{"string": "配置丙", "value": 3}, {"string": "配置甲", "value": 1}]),
                         [("Allocates A", "配置甲"), ("Allocates C", "配置丙")])

    def test_two_translations_are_left_out(self):
        row = lambda ref, text: {"ref": ref, "matchers": [{"string": text}]}  # noqa: E731
        got = prep.ee2_lines([row("a", "Cannot X"), row("b", "Cannot X"), row("c", "Can Y")],
                             [row("a", "無法甲"), row("b", "不能甲"), row("c", "可以乙")])
        self.assertEqual(got, {"can y": {"zh_hant": "可以乙"}})

    def test_i18n_format_code(self):
        got = prep.i18n_lines('msgid "{0:+d} to Level of all Hazard Skill Gems"\nmsgstr "所有危險技能寶石等級 {0:+d}"\n')
        self.assertEqual(got, {"# to level of all hazard skill gems": {"zh_hant": "所有危險技能寶石等級 +#"}})


class FillTests(unittest.TestCase):
    def test_sources_in_order(self):
        def hans(text, **more):
            return {"zh_hans": text, "source": "tencent-trade", **more}
        lines = {
            "#% increased x": hans("x提高 #%"), "#% reduced x": hans("x降低 #%"), "bonded: #% reduced x": hans("羁绊： x降低 #%"),
            "allocates overload": hans("配置 超载"), "overload": hans("超载"), "# to level of all ice nova skills": hans("所有冰霜新星技能等级 +#"),
            "grants skill: level # ice nova": hans("获得技能: 等级 # 冰霜新星"), "from a unique": hans("传奇"),
            "count differs": hans("# 个"), "nothing": hans("没有"), "has it": {"zh_hans": "有", "zh_hant": "原有"},
        }
        before = {k: v["zh_hans"] for k, v in lines.items()}
        counts = loc.fill_traditional_lines(
            lines, {"g": {"en": "Ice Nova", "zh_hant": "冰霜新星"}}, [("Overload", "過載")],
            {"#% increased x": {"zh_hant": "增加#%x", "source": "ee2"}, "from a unique": {"zh_hant": "別的", "source": "ee2"},
             "count differs": {"zh_hant": "沒有", "source": "ee2"}, "has it": {"zh_hant": "別的", "source": "ee2"}},
            {"from a unique": [{"zh_hant": "傳奇"}]})
        self.assertEqual({k: v.get("zh_hant") for k, v in lines.items()}, {
            "#% increased x": "增加#%x", "#% reduced x": "減少#%x", "bonded: #% reduced x": "命定: 減少#%x",
            "allocates overload": "配置過載", "overload": "過載", "# to level of all ice nova skills": "+#全部冰霜新星技能等級",
            "grants skill: level # ice nova": "賦予技能: 等級 # 冰霜新星", "from a unique": "傳奇",
            "count differs": None, "nothing": None, "has it": "原有"})
        self.assertEqual({k: v["zh_hans"] for k, v in lines.items()}, before)
        self.assertEqual(counts, {"bonded": 1, "ee2": 1, "names": 4, "opposite": 1, "poe2db": 1})


if __name__ == "__main__":
    unittest.main()
