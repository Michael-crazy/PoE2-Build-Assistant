import contextlib
import io
import json
import shutil
from pathlib import Path
import tempfile
import unittest

import pob_localization as loc

GEMS_LUA = '''return {
\t["Metadata/Items/Gems/SkillGemIceNova"] = {
\t\tname = "Ice Nova",
\t\tbaseTypeName = "Ice Nova",
\t\tgameId = "Metadata/Items/Gem/SkillGemIceNova",
\t\tvariantId = "IceNova",
\t\tgrantedEffectId = "IceNovaPlayer",
\t},
\t["Metadata/Items/Gems/SkillGemDreadBanner"] = {
\t\tname = "Dread Banner",
\t\tgameId = "Metadata/Items/Gem/SkillGemDreadBanner",
\t\tgrantedEffectId = "DreadBannerPlayer",
\t},
}
'''
MOD_ITEM = '''return {
\t["Strength1"] = { type = "Suffix", affix = "of the Brute", "+(5-8) to Strength", statOrder = { 992 }, level = 1 },
\t["Chain1"] = { type = "Suffix", affix = "of Chains", "Attacks Chain an additional time", statOrder = { 5 }, level = 1 },
\t["OldMod1"] = { type = "Prefix", affix = "Old", "(1-2)% increased Old", statOrder = { 6 }, level = 1 },
}
'''
EMPTY_MODS = "return {\n}\n"
BASES = 'itemBases["Stellar Amulet"] = {\n\ttype = "Amulet",\n}\nitemBases["Fishing Rod"] = {\n}\n'
UNIQUES = '''return {
[[
Astramentis
Stellar Amulet
Implicits: 1
{tags:attribute}+(5-7) to all Attributes
{tags:physical,attack}-4 Physical Damage taken from Attack Hits
]],[[
Thunderfist
Leather Gloves
]],
}
'''
TERMS = {
    "skill_gems": {"gems": {
        "Ice_Nova": {"en": "Ice Nova", "zh_hans": "冰霜新星", "zh_hant": "冰霜新星",
                     "pob": {"gameId": "Metadata/Items/Gem/SkillGemIceNova"}},
        "Abyssal_Pact": {"en": "Abyssal Pact", "zh_hans": "深渊契约", "zh_hant": "深淵冥約"}}},
    "amulets": {
        "base_types": {"Stellar_Amulet": {"en": "Stellar Amulet", "zh_hans": "星辉项链", "zh_hant": "恆星項鍊"}},
        "uniques": {"Astramentis": {
            "en": "Astramentis", "zh_hans": "均衡之符", "zh_hant": "均衡之符",
            "implicits": [{"en": "+# to all Attributes", "zh_hans": "+# 全属性", "zh_hant": "+#點全部能力值"}],
            "explicits": [{"en": "# Physical Damage taken from Attack Hits", "zh_hans": "攻击击中承受 # 物理伤害",
                           "zh_hant": "#受到的攻擊擊中物理傷害"}]}}},
    "gloves": {"uniques": {"Thunderfist": {"en": "Thunderfist", "zh_hans": "轰天雷", "zh_hant": "雷拳"}}},
    "rings": {"uniques": {"Thunderfist": {"en": "Thunderfist", "zh_hans": "雷拳", "zh_hant": "轟天雷"}}},
    "mods": {"mods": {
        "Strength1": {"en": ["+# to Strength"], "zh_hans": ["+# 力量"], "zh_hant": ["+#點力量"],
                      "affix": {"en": "of the Brute", "zh_hans": "野蛮之", "zh_hant": "野蠻之"}},
        "Chain1": {"en": ["Attacks Chain # additional times"], "zh_hans": ["攻击额外连锁 # 次"],
                   "zh_hant": ["攻擊額外連鎖 # 次"]},
        "NewIn10": {"en": ["# new"], "zh_hans": ["# 新"], "zh_hant": ["# 新"]}}},
}

TREE_FIXTURE = Path(__file__).resolve().parent.parent / "tests/fixtures/p03/tree"


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        data = root / "pob" / "src" / "Data"
        (data / "Bases").mkdir(parents=True)
        (data / "Uniques").mkdir()
        (data / "Gems.lua").write_text(GEMS_LUA, encoding="utf-8")
        for name in loc.MOD_FILES:
            (data / f"{name}.lua").write_text(MOD_ITEM if name == "ModItem" else EMPTY_MODS, encoding="utf-8")
        (data / "Bases" / "amulet.lua").write_text(BASES, encoding="utf-8")
        (data / "Uniques" / "amulet.lua").write_text(UNIQUES, encoding="utf-8")
        terms = root / "terms"
        terms.mkdir()
        for name, table in TERMS.items():
            (terms / f"{name}.json").write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")
        shutil.copytree(TREE_FIXTURE / "pob" / "src", data.parent, dirs_exist_ok=True)
        cls.out = root / "out"
        with contextlib.redirect_stdout(io.StringIO()):
            loc.main(["--terms", str(terms), "--pob", str(root / "pob"), "--pob-commit", "abc1234",
                      "--out", str(cls.out), "--tree", str(TREE_FIXTURE / "poe2db"), "--trade=", "--zh-tw="])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def read(self, name):
        return json.loads((self.out / f"{name}.json").read_text(encoding="utf-8"))

    def test_gems_keyed_by_pob_key_and_granted_effect(self):
        gems = self.read("gems")
        self.assertEqual(gems["gems"]["Metadata/Items/Gems/SkillGemIceNova"]["zh_hans"], "冰霜新星")
        self.assertEqual(gems["skills"]["IceNovaPlayer"]["zh_hant"], "冰霜新星")
        self.assertNotIn("Metadata/Items/Gems/SkillGemDreadBanner", gems["gems"])

    def test_mod_templates_only_when_pob_template_agrees(self):
        mods = self.read("mods")["mods"]
        self.assertEqual(mods["Strength1"]["lines"], [{"key": "# to strength", "zh_hans": "+# 力量",
                                                       "zh_hant": "+#點力量"}])
        self.assertNotIn("Chain1", mods)
        self.assertEqual(self.read("mods")["lines"]["# to strength"]["zh_hant"], "+#點力量")

    def test_bases_and_uniques_by_english_name(self):
        self.assertEqual(self.read("bases")["bases"]["Stellar Amulet"]["zh_hans"], "星辉项链")
        uniques = self.read("uniques")["uniques"]
        self.assertEqual(uniques["Astramentis"]["lines"]["# to all attributes"]["zh_hans"], "+# 全属性")
        self.assertNotIn("Thunderfist", uniques)

    def test_only_the_traditional_differs(self):
        names = {"Thunderfist": [{"zh_hans": "轰天雷", "zh_hant": "雷拳"}, {"zh_hans": "轰天雷", "zh_hant": "轟天雷"}]}
        self.assertEqual(loc._resolve(names), ({"Thunderfist": {"zh_hans": "轰天雷", "zh_hant": "雷拳"}}, {}))

    def test_unique_modifier_broken_differently_and_former_wording(self):
        tables = {"x": {"uniques": {"A": {
            "en": "A", "zh_hans": "甲", "zh_hant": "甲", "implicits": [],
            "explicits": [{"en": "Attacks deal # Added\nDamage on you", "zh_hans": "你的攻击\n附加 # 点伤害"}],
            "previous": [{"en": "+# to Strength", "zh_hans": "+# 力量", "zh_hant": "+#點力量"}]}}}}
        self.assertEqual(loc.build_uniques(tables, {"A"})[0]["A"]["lines"], {
            "attacks deal # added damage on you": {"zh_hans": "你的攻击附加 # 点伤害"},
            "# to strength": {"zh_hans": "+# 力量", "zh_hant": "+#點力量"}})

    def test_coverage_counts(self):
        cov = self.read("coverage")
        self.assertEqual(cov["pob_commit"], "abc1234")
        self.assertEqual({k: cov["gems"][k] for k in ("pob_total", "matched", "missing", "ambiguous", "poe2db_only")},
                         {"pob_total": 2, "matched": 1, "missing": 1, "ambiguous": 0, "poe2db_only": 1})
        self.assertEqual({k: cov["mods"][k] for k in ("pob_total", "matched", "missing", "ambiguous", "poe2db_only")},
                         {"pob_total": 3, "matched": 1, "missing": 1, "ambiguous": 1, "poe2db_only": 1})
        self.assertEqual((cov["bases"]["matched"], cov["bases"]["missing_names"]), (1, ["Fishing Rod"]))
        self.assertEqual(cov["uniques"]["ambiguous"], 1)
        self.assertIn("gems", (self.out / "coverage.txt").read_text(encoding="utf-8"))
        self.assertEqual((cov["passives"]["pob_tree_version"], cov["passives"]["matched"]), ("0_5", 8))
        self.assertEqual(self.read("passives")["nodes"]["4"]["zh_hans"], "感电几率")


class BaseNameTests(unittest.TestCase):
    def test_names_from_keys_and_from_name_fields(self):
        # PoB v0.24+ keys bases by base type id; the name is a field and can repeat
        with tempfile.TemporaryDirectory() as tmp:
            bases = Path(tmp) / "src" / "Data" / "Bases"
            bases.mkdir(parents=True)
            (bases / "old.lua").write_text(BASES, encoding="utf-8")
            (bases / "new.lua").write_text(
                'itemBases["Metadata/Items/Rings/FourRing1"] = {\n\tname = "Gold Ring",\n\ttype = "Ring",\n}\n'
                'itemBases["Metadata/Items/Rings/FourRing1b"] = {\n\tname = "Gold Ring",\n\ttype = "Ring",\n}\n',
                encoding="utf-8")
            self.assertEqual(loc.load_pob_base_names(tmp), {"Stellar Amulet", "Fishing Rod", "Gold Ring"})


class PassiveTreeTests(unittest.TestCase):
    """Fixture: 14 nodes cut from PoB 601768b tree.lua 0_5 and the PoE2DB tree 4.5 cache; node 52 removed
    from the PoE2DB side, node 70000 is PoE2DB-only. Option hosts 59 (overlay only), 722 (attributes),
    1143 (Druid) and 2516 (Abyssal Lich) are PoB-only; PoE2DB 51690/20303 (Life Regeneration, two zh
    names, one per stat line) and 38776 (Dexterity) supply option text."""

    @classmethod
    def setUpClass(cls):
        nodes, ascendancies = loc.load_pob_tree(TREE_FIXTURE / "pob", loc.pob_tree_version(TREE_FIXTURE / "pob"))
        cls.table, cls.report = loc.build_passives(nodes, ascendancies, loc.load_poe2db_tree(TREE_FIXTURE / "poe2db"))
        cls.nodes = cls.table["nodes"]

    def test_names_and_lines_by_skill_id(self):
        node = self.nodes["18684"]
        self.assertEqual((node["kind"], node["zh_hans"], node["zh_hant"]), ("keystone", "火之化身", "火之化身"))
        self.assertEqual(node["lines"][0], {"key": "#% of damage converted to fire damage",
                                            "zh_hans": "#% 的伤害转化为火焰伤害", "zh_hant": "#%的傷害轉換成火焰傷害"})
        self.assertEqual(self.nodes["240"]["kind"], "mastery")
        self.assertEqual(self.nodes["2491"]["zh_hans"], "珠宝插槽")

    def test_reordered_values_carry_order(self):
        line = self.nodes["3281"]["lines"][0]
        self.assertEqual(line["order"], {"zh_hans": [1, 0], "zh_hant": [1, 0]})
        self.assertEqual(loc.localize_line("2% increased Spell Damage per 10 Strength", line["zh_hans"],
                                           line["order"]["zh_hans"]), "每 10 点力量会使法术伤害提高 2%")
        self.assertNotIn("zh_hant", self.nodes["516"]["lines"][0].get("order", {}))

    def test_version_differences_stay_english(self):
        # A start node PoE2DB has under another name takes the ascendancy's name, not PoE2DB's node name.
        self.assertEqual(self.nodes["9994"]["zh_hans"], "祈求者")
        self.assertEqual(self.nodes["11335"]["lines"][0]["zh_hans"], "赋予 # 天赋点数")  # "Point" vs "Points"
        # wrapped stat whose zh puts the number elsewhere: the zh sentence is cut at the PoB line (R07)
        self.assertEqual([line.get("zh_hant") for line in self.nodes["14226"]["lines"]],
                         ["副手無裝備且你的主手裝備單手軍用武器時，得到#%", "更多技能速度"])
        self.assertNotIn("zh_hans", self.nodes["14226"]["lines"][1])  # the zh_hans sentence ends with the number
        self.assertNotIn("52", self.nodes)

    def test_coverage(self):
        r = self.report
        self.assertEqual((r["pob_total"], r["matched"], r["poe2db_only"]), (14, 8, 4))
        self.assertEqual(r["reasons"], {"name_differs": 1, "not_in_poe2db": 5})
        self.assertEqual(self.table["ascendancies"]["Invoker"], {"zh_hans": "祈求者", "zh_hant": "祈靈者"})

    def test_node_options_by_name_and_line(self):
        options = self.table["node_options"]
        self.assertEqual(options["hosts"], {"722": {"1": "26297", "2": "14927", "3": "57022"},
                                            "1143": {"Druid": "57726"}, "2516": {"Abyssal Lich": "11705"}})
        dex = options["options"]["14927"]
        self.assertEqual((dex["zh_hans"], dex["lines"][0]["zh_hans"]), ("敏捷", "# 敏捷"))
        # Two PoE2DB "Life Regeneration" nodes with different zh names: the option takes the name of the one
        # with its own line (51690, per second), and the line comes from that 0.5% node
        regen = options["options"]["57726"]
        self.assertEqual((regen["zh_hans"], regen["zh_hant"]), ("生命回复", "生命回復"))
        self.assertEqual(loc.localize_line("Regenerate 0.2% of maximum Life per second", regen["lines"][0]["zh_hans"]),
                         "生命每秒再生 0.2%")
        self.assertEqual(options["options"]["11705"]["lines"], [None])

    def test_node_option_coverage_lists_unjoined(self):
        o = self.report["options"]
        self.assertEqual({k: o[k] for k in ("hosts", "option_slots", "overlay_only", "pob_total", "matched",
                                            "lines_total", "lines_matched")},
                         {"hosts": 4, "option_slots": 5, "overlay_only": 1, "pob_total": 5, "matched": 2,
                          "lines_total": 5, "lines_matched": 2})
        self.assertNotIn("57726", o["unjoined"])
        self.assertEqual(o["unjoined"]["11705"]["problems"], ["name_not_in_poe2db", "lines_unjoined"])


class LooseLineTests(unittest.TestCase):
    """P10: PoB number words, PoE2DB plurals and bullets."""

    def test_loose_key(self):
        self.assertEqual(loc.loose_key("Grenade Skills Fire an additional Projectile"),
                         loc.loose_key("Grenade Skills Fire 1 additional Projectiles"))
        self.assertEqual(loc.loose_key("1 Helmet socket"), loc.loose_key("\u2022 1 Helmet socket"))
        self.assertEqual(loc.loose_key("+1 Charm Slot"), "# charm slot")

    def test_word_number_line_gets_literal_zh(self):
        self.assertEqual(loc._loose_template("Grenade Skills Fire an additional Projectile",
                                             "Grenade Skills Fire 1 additional Projectiles", "榴弹技能发射 1 个额外投射物"),
                         ("榴弹技能发射 1 个额外投射物", None))
        self.assertEqual(loc._loose_template("1 Helmet socket", "\u2022 1 Helmet socket", "\u2022 1 个头盔插槽"),
                         ("# 个头盔插槽", None))
        # a number word that is not the PoE2DB number, or zh numbers that are not the en numbers, stay unjoined
        self.assertIsNone(loc._loose_template("Skills fire two additional Projectiles", "Skills fire 1 additional Projectiles",
                                              "技能额外发射 1 个投射物"))
        self.assertIsNone(loc._loose_template("Skills fire an additional Projectile", "Skills fire 1 additional Projectiles",
                                              "技能额外发射 2 个投射物"))

    def test_number_words_stay_literal(self):
        en = "15% increased Melee Damage if you've dealt a Projectile Attack Hit in the past eight seconds"
        template, order = loc._zh_template(en, "若你在过去 8 秒内造成过投射物攻击击中，近战伤害提高 15%")
        self.assertEqual((template, order), ("若你在过去 8 秒内造成过投射物攻击击中，近战伤害提高 #%", None))
        self.assertEqual(loc.localize_line(en.replace("15%", "30%"), template), "若你在过去 8 秒内造成过投射物攻击击中，近战伤害提高 30%")
        self.assertIsNone(loc._zh_template("Every five Rage grants 2% increased Damage", "每 6 点怒火使伤害提高 2%"))

    def test_class_names_join_by_ascendancy_ids(self):
        db = {lang: {"classes": [{"name": name, "ascendancies": [{"id": "Warrior1"}, {"id": "Warrior2"}]}]}
              for lang, name in (("en", "Warrior"), ("zh_hans", "战士"), ("zh_hant", "戰士"))}
        table, report = loc.build_classes({"Warrior": ["Warrior1"], "Witch": ["Witch1"]}, db)
        self.assertEqual(table, {"Warrior": {"zh_hans": "战士", "zh_hant": "戰士"}})
        self.assertEqual(report, {"pob_total": 2, "matched": 1, "unjoined": ["Witch"]})


class OppositeLineTests(unittest.TestCase):
    def test_reduced_from_increased_and_less_from_more(self):
        lines = {"#% increased cooldown recovery rate": {"zh_hans": "冷却回复速度提高 #%", "source": "tencent-trade"},
                 "#% more cast speed": {"zh_hans": "施法速度总增 #%", "zh_hant": "施放速度總增 #%"},
                 "#% increased fire damage taken": {"zh_hans": "#%火焰承受傷害", "source": "i18n-zh_TW"},
                 "#% increased spell damage": {"zh_hans": "法术伤害提高 #%"},
                 "#% reduced spell damage": {"zh_hans": "法术伤害降低 #%"}}
        out = loc.build_opposite_lines(lines, set())
        self.assertEqual(out["#% reduced cooldown recovery rate"],
                         {"zh_hans": "冷却回复速度降低 #%", "source": "tencent-trade-opposite"})
        self.assertEqual(out["#% less cast speed"],
                         {"zh_hans": "施法速度总降 #%", "zh_hant": "施放速度總降 #%", "source": "poe2db-opposite"})
        self.assertNotIn("#% reduced fire damage taken", out)
        self.assertEqual(len(out), 2)


class TradeTemplateTests(unittest.TestCase):
    def test_plain_line(self):
        self.assertEqual(loc.trade_template("#% reduced Mana Cost of Skills", "技能魔力消耗降低 #%"),
                         ("#% reduced mana cost of skills", {"zh_hans": "技能魔力消耗降低 #%"}))

    def test_plus_of_the_english_value_is_kept(self):
        key, entry = loc.trade_template("+# to maximum Spirit per 25 maximum Life", "每 25 生命上限使精魂上限 #")
        self.assertEqual(key, "# to maximum spirit per # maximum life")
        self.assertEqual(entry, {"zh_hans": "每 # 生命上限使精魂上限 +#", "order": {"zh_hans": [1, 0]}})
        self.assertEqual(loc.localize_line("+5 to maximum Spirit per 30 maximum Life", entry["zh_hans"],
                                           entry["order"]["zh_hans"]), "每 30 生命上限使精魂上限 +5")

    def test_written_numbers_become_values(self):
        key, entry = loc.trade_template("Projectiles deal #% increased Damage with Hits against Enemies further than 6m",
                                        "投射物对 6 米外的\n敌人造成的击中伤害提高 #%")
        self.assertEqual(entry["zh_hans"], "投射物对 # 米外的敌人造成的击中伤害提高 #%")
        self.assertEqual(entry["order"], {"zh_hans": [1, 0]})

    def test_ranges_only_as_x_to_y(self):
        self.assertEqual(loc.trade_template("Adds # to # Fire Damage", "附加 # - # 基础火焰伤害")[1],
                         {"zh_hans": "附加 # - # 基础火焰伤害"})
        self.assertIsNone(loc.trade_template("# Life and # Mana", "# 魔力和 # 生命"))

    def test_unmatched_numbers_or_english_text_are_skipped(self):
        self.assertIsNone(loc.trade_template("#% increased Damage per 5 Strength", "每 10 点力量使伤害提高 #%"))
        self.assertIsNone(loc.trade_template("#% increased Damage", "#% increased Damage"))
        self.assertIsNone(loc.trade_template("# to # in 2 or 2 seconds", "2 秒或 2 秒 # - #"))

    def test_trade_lines_with_a_bare_added_value_show_the_plus_sign(self):
        trade = {"# to level of all spell skills": {"zh_hans": "所有法术技能等级 #"},
                 "# to # added damage": {"zh_hans": "附加 # - # 伤害"}}
        table, _ = loc.build_trade_lines(trade, [], set())
        template = table["# to level of all spell skills"]["zh_hans"]
        self.assertEqual(loc.localize_line("+3 to Level of all Spell Skills", template), "所有法术技能等级 +3")
        self.assertEqual(loc.localize_line("-1 to Level of all Spell Skills", template), "所有法术技能等级 -1")
        self.assertEqual(table["# to # added damage"]["zh_hans"], "附加 # - # 伤害")

    def test_trade_lines_only_where_poe2db_has_none(self):
        trade = {"# to strength": {"zh_hans": "+# 力量"}, "#% reduced mana cost of skills": {"zh_hans": "技能魔力消耗降低 #%"}}
        table, report = loc.build_trade_lines(trade, ["+5 to Strength", "8% reduced Mana Cost of Skills", "Unknown"],
                                              {"# to strength"})
        self.assertEqual(table, {"#% reduced mana cost of skills": {"zh_hans": "技能魔力消耗降低 #%",
                                                                     "source": "tencent-trade"}})
        self.assertEqual(report, {"pob_keys_without_poe2db": 2, "from_tencent_trade": 1, "trade_only_keys": 0})


class LocalizeLineTests(unittest.TestCase):
    def test_values_fill_template_and_keep_meaningful_signs(self):
        self.assertEqual(loc.localize_line("+7 to Strength", "+# 力量"), "+7 力量")
        self.assertEqual(loc.localize_line("-4 Physical Damage taken from Attack Hits", "攻击击中承受 # 物理伤害"),
                         "攻击击中承受 -4 物理伤害")
        self.assertEqual(loc.localize_line("+(5-8) to Strength", "+# 力量"), "+(5-8) 力量")

    def test_value_count_mismatch_keeps_english(self):
        self.assertEqual(loc.localize_line("Attacks Chain an additional time", "攻击额外连锁 # 次"),
                         "Attacks Chain an additional time")



class Tree10Test(unittest.TestCase):
    """PoE2DB tree 1.0 at launch: data_cn.json is the English file, classes list unnamed ascendancies,
    and PoB tree 1_0 keeps several lines in one stat."""

    def _tree(self, tmp, cn_names):
        def data(names, asc):
            return {"classes": [{"name": names[0], "ascendancies": [{"id": "Ranger1", "name": asc},
                                                                    {"id": "Ranger2", "name": None}]}],
                    "nodes": {"7": {"skill": 7, "name": names[1], "stats": [names[2]]}}}
        en = ("Ranger", "Avatar of Fire", "75% of Damage Converted to Fire Damage\nDeal no Non-Fire Damage")
        tw = ("遊俠", "火之化身", "75%傷害轉換為火焰傷害\n不造成非火焰傷害")
        for code, names, asc in (("us", en, "Deadeye"), ("tw", tw, "銳眼"), ("cn", cn_names or en, "Deadeye" if not cn_names else "锐眼")):
            (Path(tmp) / f"data_{code}.json").write_text(json.dumps(data(names, asc)), encoding="utf-8")
        return loc.load_poe2db_tree(tmp)

    def test_untranslated_simplified_tree_shows_traditional(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = self._tree(tmp, None)
        nodes = {"7": {"name": "Avatar of Fire", "isKeystone": True,
                       "stats": ["75% of Damage Converted to Fire Damage", "Deal no Non-Fire Damage"]}}
        table, report = loc.build_passives(nodes, {"Ranger1": "Deadeye"}, db)
        self.assertEqual(table["nodes"]["7"]["zh_hans"], "Avatar of Fire")  # PoE2DB's cn file as it is
        self.assertEqual(loc.fill_simplified(table), 4)  # name, two lines, ascendancy
        self.assertEqual(table["nodes"]["7"]["zh_hans"], "火之化身")
        self.assertEqual([line["zh_hans"] for line in table["nodes"]["7"]["lines"]],
                         ["#%傷害轉換為火焰傷害", "不造成非火焰傷害"])
        self.assertEqual(table["ascendancies"], {"Deadeye": {"zh_hans": "銳眼", "zh_hant": "銳眼"}})
        self.assertEqual(report["matched"], 1)

    def test_renamed_start_node_takes_the_ascendancy_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = self._tree(tmp, ("游侠", "火之化身", "75%伤害转换为火焰伤害\n不造成非火焰伤害"))
        nodes = {"7": {"name": "Deadeye", "ascendancyName": "Deadeye", "isAscendancyStart": True, "stats": []}}
        table, _ = loc.build_passives(nodes, {"Ranger1": "Deadeye"}, db)
        self.assertEqual(table["nodes"]["7"]["zh_hans"], "锐眼")
        nodes["7"]["isAscendancyStart"] = False
        table, _ = loc.build_passives(nodes, {"Ranger1": "Deadeye"}, db)
        self.assertNotIn("zh_hans", table["nodes"]["7"])

    def test_line_without_of_skills_joins_the_longer_poe2db_line(self):
        found = {lang: {"name": "Efficiency", "stats": [text]} for lang, text in (
            ("en", "5% increased Spirit Reservation Efficiency of Skills"),
            ("zh_hans", "技能的精魂保留效能提高 5%"), ("zh_hant", "技能增加5%精魂保留效用"))}
        entry, problems = loc._join_node("Efficiency", ["5% increased Spirit Reservation Efficiency"], found)
        self.assertEqual(problems, set())
        self.assertEqual(entry["lines"][0]["key"], "#% increased spirit reservation efficiency")
        self.assertEqual(entry["lines"][0]["zh_hans"], "技能的精魂保留效能提高 #%")

    def test_translated_simplified_tree_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = self._tree(tmp, ("游侠", "火之化身", "75%伤害转换为火焰伤害\n不造成非火焰伤害"))
        nodes = {"7": {"name": "Avatar of Fire", "stats": ["75% of Damage Converted to Fire Damage", "Deal no Non-Fire Damage"]}}
        table, _ = loc.build_passives(nodes, {"Ranger1": "Deadeye"}, db)
        self.assertEqual(loc.fill_simplified(table), 0)
        self.assertEqual(table["nodes"]["7"]["zh_hans"], "火之化身")
        self.assertEqual(table["nodes"]["7"]["lines"][1]["zh_hans"], "不造成非火焰伤害")

    def test_keep_simplified_from_the_previous_tree(self):
        new = {"nodes": {"7": {"en": "Avatar of Fire", "zh_hans": "Avatar of Fire", "zh_hant": "火之化身",
                               "lines": [{"key": "a", "zh_hant": "甲#"}, {"key": "new", "zh_hant": "新"}]},
                         "8": {"en": "Renamed", "zh_hant": "改名"}}}
        old = {"nodes": {"7": {"en": "Avatar of Fire", "zh_hans": "火之化身", "zh_hant": "火之化身",
                               "lines": [{"key": "gone", "zh_hans": "旧"}, {"key": "a", "zh_hans": "#甲", "order": {"zh_hans": [1, 0]}}]},
                         "8": {"en": "Old Name", "zh_hans": "旧名"}}}
        self.assertEqual(loc.keep_simplified(new, old), 2)
        self.assertEqual(new["nodes"]["7"]["zh_hans"], "火之化身")
        self.assertEqual(new["nodes"]["7"]["lines"][0], {"key": "a", "zh_hant": "甲#", "zh_hans": "#甲", "order": {"zh_hans": [1, 0]}})
        self.assertEqual(loc.fill_simplified(new), 2)  # the new line and the renamed node
        self.assertEqual((new["nodes"]["7"]["lines"][1]["zh_hans"], new["nodes"]["8"]["zh_hans"]), ("新", "改名"))

    def test_underlined_skill_name_is_plain_text(self):
        self.assertEqual(loc._plain("賦予技能: <underline>{替死鬼}"), "賦予技能: 替死鬼")
        self.assertEqual(loc._plain("Grants Skill: <underline>{[Scapegoat]}"), "Grants Skill: Scapegoat")

    def test_unit_written_only_in_zh_stays_literal(self):
        self.assertEqual(loc._zh_template("+3 to Stun Threshold per Strength", "每1點力量使暈眩門檻+3"), ("每1點力量使暈眩門檻#", None))
        self.assertEqual(loc._zh_template("Gain 1 Reaper\x27s Touch per Power of slain Rare or Unique Enemies",
                                          "擊殺的稀有或傳奇敵人每1強度獲得1死神之觸"), ("擊殺的稀有或傳奇敵人每1強度獲得#死神之觸", None))
        self.assertEqual(loc._zh_template("Take 50% less Damage over Time if you\x27ve started taking Damage over Time in the past second",
                                          "若在過去1秒內開始受到持續傷害，則減少50%受到的持續傷害"),
                         ("若在過去1秒內開始受到持續傷害，則減少#%受到的持續傷害", None))
        self.assertIsNone(loc._zh_template("Create 3 Tempests with 40% less Durability", "創造3道擁有50%更少耐久的風暴"))
        self.assertEqual(loc.localize_line("+2 to Stun Threshold per Strength", "每1點力量使暈眩門檻#"), "每1點力量使暈眩門檻2")

    def _rewrapped(self, pob_lines, en_stats, tw_stats):
        found = {"en": {"name": "N", "stats": en_stats}, "zh_hans": {"name": "N", "stats": en_stats},
                 "zh_hant": {"name": "名", "stats": tw_stats}}
        entry, problems = loc._join_node("N", pob_lines, found)
        return [line and (line.get("zh_hant"), (line.get("order") or {}).get("zh_hant")) for line in entry["lines"]], problems

    def test_zh_sentence_wrapped_elsewhere_is_cut_at_pob_lines(self):
        pob = ["Bolts fired by Crossbow Attacks have 30% chance to not", "expend Ammunition if you've Reloaded Recently"]
        lines, problems = self._rewrapped(pob, ["\n".join(pob)], ["若你近期裝填過時，十字弓攻擊發射的弩箭有30%機率不會消耗彈藥"])
        self.assertEqual(lines, [("若你近期裝填過時，十字弓攻擊發射的弩箭有#%", None), ("機率不會消耗彈藥", None)])
        self.assertEqual(problems, set())
        self.assertEqual("".join(loc.localize_line(e, z) for e, (z, _) in zip(pob, lines)),
                         "若你近期裝填過時，十字弓攻擊發射的弩箭有30%機率不會消耗彈藥")

    def test_zh_sentence_with_numbers_on_other_lines(self):
        pob = ["10% chance for Enemies you Kill to Explode, dealing 100%", "of their maximum Life as Physical Damage",
               "Chance is doubled against Undead and Demons"]
        lines, _ = self._rewrapped(pob, ["\n".join(pob[:2]), pob[2]],
                                   ["你擊殺的敵人有10%機率爆炸，造成等同於\n其最大生命100%的物理傷害", "對於不死族和惡魔，該機率加倍"])
        self.assertEqual(lines[0][0] + lines[1][0], "你擊殺的敵人有#%機率爆炸，造成等同於其最大生命#%的物理傷害")
        self.assertEqual(lines[0][0].count("#"), 2)
        self.assertEqual(lines[2], ("對於不死族和惡魔，該機率加倍", None))

    def test_zh_sentence_with_numbers_in_the_other_line_order_stays_english(self):
        pob = ["25% increased Mana Cost Efficiency of Attacks if you've", "used a Mana Flask in the past 8 seconds"]
        lines, problems = self._rewrapped(pob, ["\n".join(pob)], ["若你在過去8秒內使用過魔力藥劑，\n增加25%攻擊魔力消耗效用"])
        self.assertEqual(lines, [None, None])
        self.assertTrue(problems)

    def test_fill_simplified_per_entry(self):
        table = {"a": {"en": "Blade Vortex", "zh_hans": "Blade Vortex", "zh_hant": "刀鋒漩渦"},
                 "b": {"en": "Spark", "zh_hans": "电球", "zh_hant": "電球"},
                 "c": {"en": "X", "zh_hant": "甲"},
                 "lines": [{"key": "k", "zh_hans": "# to Life", "zh_hant": "#生命", "order": {"zh_hant": [1, 0]}},
                           {"key": "n", "zh_hans": "#", "zh_hant": "#"}]}
        self.assertEqual(loc.fill_simplified(table), 3)
        self.assertEqual((table["a"]["zh_hans"], table["b"]["zh_hans"], table["c"]["zh_hans"]), ("刀鋒漩渦", "电球", "甲"))
        self.assertEqual(table["lines"][0], {"key": "k", "zh_hans": "#生命", "zh_hant": "#生命",
                                             "order": {"zh_hant": [1, 0], "zh_hans": [1, 0]}})
        self.assertEqual(table["lines"][1]["zh_hans"], "#")


class TreePagesTest(unittest.TestCase):
    """PoE2DB's cn pages over the 1.0 cn tree file, which is the us file."""

    def _db(self):
        us = {"classes": [{"name": "Warrior", "ascendancies": [{"id": "Warrior1", "name": "Titan"}]}],
              "nodes": {"1": {"name": "Heavy Buffer", "isNotable": True, "stats": ["10% increased Armour", "+5 to Strength"]},
                        "2": {"name": "Earthbreaker", "ascendancyName": "Warrior1", "isNotable": True,
                              "stats": ["35% chance to Aftershock"]},
                        "3": {"name": "Ambush Damage", "stats": ["30% increased Ambush Damage"]},
                        "4": {"name": "Wrapped", "isNotable": True, "stats": ["Bolts have 30% chance to not\nexpend Ammunition", "+5 to Strength"]},
                        "5": {"name": "Already", "stats": []}}}
        cn = json.loads(json.dumps(us))
        cn["nodes"]["5"]["name"] = "已有"
        return {"en": us, "zh_hans": cn}

    def test_overlay_by_hash_ascendancy_and_notable(self):
        db = self._db()
        pages = {"notables": {"Heavy Buffer": {"en": "Heavy Buffer", "zh_hans": "厚重缓冲", "source": "Amulets",
                                               "en_lines": ["+5 to Strength", "10% increased Armour"], "lines": ["+5 力量", "护甲提高 10%"]},
                              "Wrapped": {"en": "Wrapped", "zh_hans": "折行", "source": "Amulets",
                                          "en_lines": ["Bolts have 30% chance to not expend Ammunition", "+5 to Strength"],
                                          "lines": ["弩箭 30% 不消耗", "+5 力量"]}},
                 "ascendancies": {"Titan/Earthbreaker": {"en": "Earthbreaker", "zh_hans": "裂地之灵", "source": "Ascendancy_class",
                                                          "en_lines": ["35% chance to Aftershock"], "lines": ["35% 几率余震"]}},
                 "nodes": {"3": {"en": "Ambush Damage", "zh_hans": "伏击伤害", "source": "node-page", "lines": ["伏击伤害提高 30%"]},
                           "5": {"en": "Already", "zh_hans": "别的", "source": "node-page", "lines": []}}}
        counts = loc.overlay_tree_pages(db, pages)
        cn = db["zh_hans"]["nodes"]
        self.assertEqual(cn["1"], {"name": "厚重缓冲", "isNotable": True, "stats": ["护甲提高 10%", "+5 力量"]})  # tree order
        self.assertEqual((cn["2"]["name"], cn["2"]["stats"]), ("裂地之灵", ["35% 几率余震"]))
        self.assertEqual(cn["3"]["stats"], ["伏击伤害提高 30%"])  # one line without English lines
        self.assertEqual(cn["4"]["stats"], ["Bolts have 30% chance to not\nexpend Ammunition", "+5 力量"])  # wrapped stays English
        self.assertEqual(cn["5"]["name"], "已有")  # cn file already translated
        self.assertEqual(counts, {"Amulets+lines": 2, "Ascendancy_class+lines": 1, "node-page+lines": 1})

    def test_page_with_another_english_name_is_skipped(self):
        db = self._db()
        loc.overlay_tree_pages(db, {"nodes": {"3": {"en": "Other", "zh_hans": "别的", "lines": []}}})
        self.assertEqual(db["zh_hans"]["nodes"]["3"]["name"], "Ambush Damage")

    def test_page_stats(self):
        entry = {"en_lines": ["+5 to Strength", "+5 to Strength"], "lines": ["甲", "乙"]}
        self.assertIsNone(loc._page_stats(["+5 to Strength"], entry))  # two candidates
        self.assertIsNone(loc._page_stats(["+5 to Strength"], {"en_lines": ["a"], "lines": []}))
        self.assertIsNone(loc._page_stats(["a", "b"], {"lines": ["甲", "乙"]}))  # no English lines, two stats
        self.assertEqual(loc._page_stats(["+6 to Strength", "x"], {"en_lines": ["+5 to Strength"], "lines": ["力量 +5"]}),
                         ["力量 +5", "x"])

    def test_tree_name_index_needs_one_simplified_name(self):
        passives = {"nodes": {"1": {"en": "A", "zh_hans": "甲", "zh_hant": "甲"}, "2": {"en": "A", "zh_hans": "甲", "zh_hant": "钾"},
                              "3": {"en": "B", "zh_hans": "乙"}, "4": {"en": "B", "zh_hans": "已"},
                              "5": {"en": "C", "zh_hans": "C", "zh_hant": "丙"}},
                    "node_options": {"options": {"x": {"en": "D", "zh_hans": "丁"}}}}
        self.assertEqual(loc.tree_name_index(passives), {"A": {"zh_hans": "甲"}, "D": {"zh_hans": "丁"}})

    def test_table_lines_only_for_unknown_keys_with_one_text(self):
        passives = {"nodes": {"1": {"lines": [{"key": "# to strength", "zh_hans": "力量 #"},
                                              {"key": "#% increased armour", "zh_hans": "护甲提高 #%"},
                                              {"key": "# to dexterity", "zh_hans": "敏捷 #"},
                                              {"key": "# to intelligence", "zh_hans": "Intelligence #"}]},
                              "2": {"lines": [{"key": "# to dexterity", "zh_hans": "敏 #"}]}}}
        uniques = {"U": {"lines": {"# to strength": {"zh_hans": "力量 #"}, "#% more x": {"zh_hans": "更多 #% 叉"},
                                   "# to # x": {"zh_hans": "叉 #"}}}}
        table = loc.build_table_lines(passives, uniques, {"#% increased armour"})
        self.assertEqual(table, {"# to strength": {"zh_hans": "力量 #", "source": "poe2db-tree"},
                                 "#% more x": {"zh_hans": "更多 #% 叉", "source": "poe2db-uniques"}})

    def test_table_line_two_wordings_take_the_one_most_passives_use(self):
        def node(text):
            return {"lines": [{"key": "opening blows deal #% increased damage", "zh_hans": text}]}
        nodes = {"1": node("起手打击造成的伤害提高 #%"), "2": node("起手重击造成的伤害提高 #%")}
        self.assertEqual(loc.build_table_lines({"nodes": nodes}, {}, set()), {})
        nodes["3"] = node("起手重击造成的伤害提高 #%")
        table = loc.build_table_lines({"nodes": nodes}, {}, set())
        self.assertEqual([v["zh_hans"] for v in table.values()], ["起手重击造成的伤害提高 #%"])


class QuestRewardPagesTest(unittest.TestCase):
    """PoB 1.0 quest reward nodes are not on PoE2DB's tree file; their own cn pages name them and their
    choices (keyed by the choice's effectId)."""

    def test_node_and_choices_from_pages(self):
        db = {lang: {"classes": [], "nodes": {}} for lang in ("en", "zh_hans", "zh_hant")}
        nodes = {"7855": {"name": "Tattoo of Ngamahu", "isQuestReward": True, "isMultipleChoiceVariant": True, "stats": [],
                          "options": {1: {"fields": {"effectId": 28411, "name": "Strength Tattoo of Ngamahu",
                                                     "stats": {1: "+5 to Strength"}}},
                                      2: {"fields": {"effectId": 47471, "name": "Fire Tattoo of Ngamahu",
                                                     "stats": {1: "+5% to Fire Resistance"}}}}},
                 "14354": {"name": "Gemrot Skull", "isQuestReward": True, "stats": ["+30 to Spirit"]}}
        pages = {"7855": {"en": "Tattoo of Ngamahu", "zh_hans": "努葛玛呼的文身", "lines": []},
                 "28411": {"en": "Strength Tattoo of Ngamahu", "zh_hans": "努葛玛呼的力量文身", "lines": ["+5 力量"]},
                 "14354": {"en": "Gemrot Skull", "zh_hans": "宝石枯朽徽记", "lines": ["+30 精魂"]}}
        table, report = loc.build_passives(nodes, {}, db, pages=pages)
        self.assertEqual(table["nodes"]["7855"]["zh_hans"], "努葛玛呼的文身")
        self.assertEqual((table["nodes"]["14354"]["zh_hans"], table["nodes"]["14354"]["lines"][0]["key"]),
                         ("宝石枯朽徽记", loc.number_key("+30 to Spirit")))
        options = table["node_options"]
        self.assertEqual(options["hosts"]["7855"], {"1": "28411"})  # the choice without a page keeps English
        self.assertEqual(options["options"]["28411"]["zh_hans"], "努葛玛呼的力量文身")
        self.assertEqual(options["options"]["28411"]["lines"][0]["zh_hans"], "# 力量")
        self.assertEqual(report["reasons"]["from_node_page"], 2)


class NameFallbackTest(unittest.TestCase):
    def test_trade_then_poe2db_page_then_traditional(self):
        table = {"a": {"en": "Ice Fragments"}, "b": {"en": "Spark"}, "c": {"en": "Old"}, "d": {"en": "Kept", "zh_hans": "留"}}
        counts = loc.add_name_fallbacks(table, {"Ice Fragments": "寒冰碎片", "Old": "舊"}, {"Spark": "电球", "Ice Fragments": "冰片"},
                                        {"Ice Fragments": "冰霜碎片", "Kept": "别"})
        self.assertEqual(table["a"], {"en": "Ice Fragments", "zh_hans": "冰片", "source": "tencent-trade"})
        table = {"a": {"en": "Ice Fragments"}}
        loc.add_name_fallbacks(table, {"Ice Fragments": "寒冰碎片"}, {}, {"Ice Fragments": "冰霜碎片"})
        self.assertEqual(table["a"], {"en": "Ice Fragments", "zh_hans": "冰霜碎片", "zh_hant": "寒冰碎片", "source": "poe2db-page"})
        table = {"b": {"en": "Spark"}, "c": {"en": "Old"}, "d": {"en": "Kept", "zh_hans": "留"}}
        counts = loc.add_name_fallbacks(table, {"Old": "舊"}, {"Spark": "电球"}, {"Kept": "别"})
        self.assertEqual((table["b"]["source"], table["c"]["source"], table["d"]), ("tencent-trade", "i18n-zh_TW", {"en": "Kept", "zh_hans": "留"}))
        self.assertEqual(counts, {"tencent-trade": 1, "i18n-zh_TW": 1})


class TreeExtraLinesTest(unittest.TestCase):
    """PoE2DB's cn tree file (2026-12-26) lists raw stats and a "needs <notable>" note among a node's stats."""

    def test_raw_stats_and_note_are_dropped(self):
        drop = loc._drop_extra_lines
        self.assertEqual(drop(["移动速度提高 3%", "需要无踪之道"], 1), ["移动速度提高 3%"])
        self.assertEqual(drop(["对[Undead|亡灵]敌人的伤害提高 30%", "can see monster categories [1]"], 1),
                         ["对[Undead|亡灵]敌人的伤害提高 30%"])
        self.assertEqual(drop([" 获得技能: 虚空和鸣", "carried_spectral_bell"], 1), [" 获得技能: 虚空和鸣"])
        self.assertEqual(drop(["赋予[A|奇术活力]", "gain random charge every X ms from total [5000]"], 1), ["赋予[A|奇术活力]"])

    def test_lines_in_another_order_are_paired_by_content(self):
        us = {"1": {"stats": ["10% increased [Spell] Damage", "+10 to [Strength]"]},
              "2": {"stats": ["15% increased Alpha", "15% increased Beta"]},
              "3": {"stats": ["20% increased Beta"]},
              "4": {"stats": ["5% increased Gamma", "5% increased Delta"]}}
        cn = {"1": {"stats": ["+10 [Strength|力量]", "[Spell|法术]伤害提高 10%"]},
              "2": {"stats": ["乙提高 15%", "甲提高 15%"]},
              "3": {"stats": ["乙提高 20%"]},
              "4": {"stats": ["丙提高 5%", "丁提高 5%"]}}
        unpaired = loc._align_cn_lines(us, cn)
        self.assertEqual(cn["1"]["stats"], ["[Spell|法术]伤害提高 10%", "+10 [Strength|力量]"])
        self.assertEqual(cn["2"]["stats"], ["甲提高 15%", "乙提高 15%"])
        self.assertEqual(cn["4"]["stats"], us["4"]["stats"])  # cannot be told apart: stays English
        self.assertEqual(len(unpaired), 2)

    def test_a_real_line_stays(self):
        self.assertEqual(loc._drop_extra_lines(["甲 [Hit|击中]", "需要两把武器"], 2), ["甲 [Hit|击中]", "需要两把武器"])


if __name__ == "__main__":
    unittest.main()
