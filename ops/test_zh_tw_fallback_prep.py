import unittest

import zh_tw_fallback_prep as prep


class LineTemplateTests(unittest.TestCase):
    def test_numbers_of_the_english_line_become_values(self):
        self.assertEqual(prep.line_template("40% increased Critical Hit Chance against Enemies that are on Full Life",
                                            "對滿血的敵人，暴擊率提高 40%"),
                         ("#% increased critical hit chance against enemies that are on full life",
                          {"zh_hant": "對滿血的敵人，暴擊率提高 #%"}))

    def test_placeholders_and_markup(self):
        self.assertEqual(prep.line_template("Recover {0}% of Maximum Mana when you collect a Remnant",
                                            "當你拾取[Remnant|痕跡]時，恢復{0}%最大魔力")[1],
                         {"zh_hant": "當你拾取痕跡時，恢復#%最大魔力"})

    def test_machine_word_order_ranges_and_other_numbers_are_dropped(self):
        self.assertIsNone(prep.line_template("10% increased Damage with One Handed Weapons", "(12-14)%提高傷害單手武器"))
        self.assertIsNone(prep.line_template("+10 to all Attributes", "+10對所有屬性"))
        self.assertIsNone(prep.line_template("10% increased Cold Damage", "(10-20)%冰冷"))
        self.assertIsNone(prep.line_template("40% increased Critical Hit Chance", "暴擊率提高 100%"))
        self.assertIsNone(prep.line_template("20% increased Fire Damage taken", "20%火焰承受傷害"))

    def test_value_first_is_kept_for_a_plain_added_stat(self):
        self.assertEqual(prep.line_template("+2 to Maximum Divine Charges", "+2最大神聖充能")[1],
                         {"zh_hant": "+#最大神聖充能"})
        self.assertEqual(prep.line_template("+5 Dexterity Requirement", "+5 敏捷需求")[1], {"zh_hant": "+# 敏捷需求"})
        self.assertIsNone(prep.line_template("+5 Armour while stationary", "+5護甲在站立"))


if __name__ == "__main__":
    unittest.main()
