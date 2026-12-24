"""P03 display layer (PoB src/Modules/AssistantTerms.lua) against the Python reference.

Runs only when POB_ENGINE is a PoB tree that has the module (our patch branch); the pinned
upstream engine has none, so the regular suite skips it. ops/rebase_check.py runs the suite
with the branch tree, and ops/check_pob_terms.py does the full headless check on builds.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pob_localization as loc  # noqa: E402
from poe2db_terms import number_key  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LUAJIT = Path.home() / ".local/state/poe2-assistant/p02-runtime/LuaJIT/src/luajit"
ENGINE = Path(os.environ.get("POB_ENGINE", "/nonexistent"))
MODULE = ENGINE / "src/Modules/AssistantTerms.lua"

LINES = [
    "+7 to Strength", "-4 Physical Damage taken from Attack Hits", "+(5-8) to Strength",
    "(30-60)% increased Melee Damage", "Adds 3 to 5 Physical Damage", "Regenerate 0.2% of maximum Life per second",
    "-10% to Fire Resistance", "2% increased Spell Damage per 10 Strength", "  Gain {0}  Rage  ",
    "(10—20)% increased Armour", "+-5 odd", "Level 20", "+(10-20) to maximum Life",
]
CASES = [
    ("+7 to Strength", "+# 力量", None),
    ("-4 Physical Damage taken from Attack Hits", "攻击击中承受 # 物理伤害", None),
    ("+(5-8) to Strength", "+# 力量", None),
    ("-10% to Fire Resistance", "+#% 火焰抗性", None),
    ("+10% to Fire Resistance", "-#% 火焰抗性", None),
    ("2% increased Spell Damage per 10 Strength", "每 # 点力量会使法术伤害提高 #%", [1, 0]),
    ("Adds 3 to 5 Physical Damage", "附加 # - # 基础物理伤害", None),
    ("Adds 3 to 5 Physical Damage", "附加 # 基础物理伤害", None),
    ("(30-60)% increased Melee Damage", "近战伤害提高 #%", None),
]


@unittest.skipUnless(MODULE.exists() and LUAJIT.exists(), "POB_ENGINE has no AssistantTerms.lua")
class LuaParityTests(unittest.TestCase):
    def lua(self, script):
        prelude = (f"package.path = {json.dumps(str(ENGINE / 'runtime/lua/?.lua'))} .. ';' .. package.path "
                   f"T = dofile({json.dumps(str(MODULE))}) json = require('dkjson')")
        out = subprocess.run([str(LUAJIT), "-e", prelude + " " + script], capture_output=True, text=True,
                             env=dict(os.environ, POE2_ASSISTANT_LOCALE="zh-CN"), check=True)
        return json.loads(out.stdout)

    def test_number_key_matches_python(self):
        got = self.lua(f"local r = {{}} for i, l in ipairs(json.decode({json.dumps(json.dumps(LINES))})) do "
                       "r[i] = T.numberKey(l) end print(json.encode(r))")
        self.assertEqual(got, [number_key(line) for line in LINES])

    def test_fill_matches_python(self):
        cases = [[line, template, order or json.loads("null")] for line, template, order in CASES]
        got = self.lua(f"local r = {{}} for i, c in ipairs(json.decode({json.dumps(json.dumps(cases))}, 1, json.null)) do "
                       "local order = c[3] ~= json.null and c[3] or nil "
                       "r[i] = T.fill(c[1], c[2], order) or c[1] end print(json.encode(r))")
        self.assertEqual(got, [loc.localize_line(line, template, order) for line, template, order in CASES])

    def test_fill_takes_the_order_of_its_language(self):
        # The tables keep one order per language ({"zh_hans": [1, 0]}), as pob_localization writes it.
        got = self.lua('print(json.encode({ T.fill("2% increased Spell Damage per 10 Strength", '
                       '"每 # 点力量会使法术伤害提高 #%", { zh_hans = { 1, 0 }, zh_hant = { 1, 0 } }) }))')
        self.assertEqual(got, ["每 10 点力量会使法术伤害提高 2%"])


@unittest.skipUnless(MODULE.exists() and LUAJIT.exists() and "savedLanguage" in MODULE.read_text(encoding="utf-8"),
                     "POB_ENGINE has no choice of the language of game terms")
class TermsLanguageTests(unittest.TestCase):
    """Options > In-game assistant > game terms: Traditional names and lines, Simplified where there is none."""

    TABLES = {
        "gems": {"gems": {"a": {"en": "Spark", "zh_hans": "电球"}, "b": {"en": "Herald of Ash", "zh_hans": "灰烬之捷", "zh_hant": "灰燼之捷"},
                          "c": {"en": "Parry", "zh_hans": "招架"}},
                 "skills": {"s": {"en": "Spark", "zh_hans": "电球", "zh_hant": "電球"}}},
        "mods": {"lines": {"# to armour per # strength": {"zh_hans": "每 # 点力量，护甲 +#", "zh_hant": "+#護甲，每#力量",
                                                          "order": {"zh_hans": [1, 0]}},
                           "#% increased x per # y": {"zh_hans": "每 # y 使 x 提高 #%", "order": {"zh_hans": [1, 0]}}}},
        "bases": {"bases": {"Heavy Belt": {"zh_hans": "重革腰带", "zh_hant": "重革腰帶"}}},
        "uniques": {"uniques": {"Old": {"zh_hans": "旧物", "zh_hant": "Old", "lines": {}}}},
        "passives": {"nodes": {"1": {"en": "Overload", "kind": "notable", "zh_hans": "超载", "zh_hant": "過載", "lines": []}}},
        "gem_tooltips": {"effects": {}, "tags": {"Fire": "火焰", "AoE": "效果区域"}, "labels": {}, "values": {},
                         "statset_labels": {}, "zh_hant": {"tags": {"AoE": "範圍效果"}, "labels": {}, "statset_labels": {}}},
        "fallback": {"node_names": {}},
    }

    def run_lua(self, script, choice=None):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "terms").mkdir()
            for name, table in self.TABLES.items():
                (folder / "terms" / f"{name}.json").write_text(json.dumps(table), encoding="utf-8")
            (folder / "data/apt-data").mkdir(parents=True)
            saved = folder / "data/apt-data/pob-terms-language.txt"
            if choice is not None:
                saved.write_text(choice, encoding="utf-8")
            prelude = (f"package.path = {json.dumps(str(ENGINE / 'runtime/lua/?.lua'))} .. ';' .. package.path "
                       f"MakeDir = function() end T = dofile({json.dumps(str(MODULE))}) json = require('dkjson') ")
            out = subprocess.run([str(LUAJIT), "-e", prelude + script], capture_output=True, text=True, check=True,
                                 env=dict(os.environ, POE2_ASSISTANT_LOCALE="zh-CN", POE2_ASSISTANT_TERMS_DIR=str(folder / "terms"),
                                          POE2_ASSISTANT_DATA_DIR=str(folder / "data")))
            return json.loads(out.stdout), saved.read_text(encoding="utf-8") if saved.exists() else None

    SHOWN = ("print(json.encode({ T.gemNameText('Herald of Ash'), T.gemName({ id = 'a', name = 'Spark' }), T.gemNameText('Spark'), "
             "T.gemNameText('Parry'), T.baseName('Heavy Belt'), T.uniqueName('Old'), "
             "T.modLine('+3 to Armour per 10 Strength'), T.modLine('5% increased X per 7 Y'), "
             "T.gemTooltipLine('   ^x7F7F7FFire, AoE'), T.gameText('Overload') or 'none', T.gameText('Shock') or 'none' }))")

    def test_simplified_without_a_choice(self):
        for choice in (None, "zh_hans", "rubbish"):
            shown, _ = self.run_lua(self.SHOWN, choice)
            self.assertEqual(shown, ["灰烬之捷", "电球", "电球", "招架", "重革腰带", "旧物", "每 10 点力量，护甲 +3",
                                     "每 7 y 使 x 提高 5%", "   ^x7F7F7F火焰, 效果区域", "none", "none"])

    def test_traditional(self):
        shown, _ = self.run_lua(self.SHOWN, "zh_hant\n")
        self.assertEqual(shown, ["灰燼之捷", "電球", "電球", "招架", "重革腰帶", "旧物", "+3護甲，每10力量",
                                 "每 7 y 使 x 提高 5%", "   ^x7F7F7F火焰, 範圍效果", "過載", "none"])

    def test_save_is_read_back(self):
        shown, saved = self.run_lua("local ok = T.saveLanguage('zh_hant') print(json.encode({ ok, T.savedLanguage(), T.lang }))")
        self.assertEqual((shown, saved), ([True, "zh_hant", "zh_hans"], "zh_hant\n"))  # used after a restart


class SignTests(unittest.TestCase):
    def test_english_sign_wins_over_template_sign(self):
        self.assertEqual(loc.localize_line("-10% to Fire Resistance", "+#% 火焰抗性"), "-10% 火焰抗性")
        self.assertEqual(loc.localize_line("+10% to Fire Resistance", "-#% 火焰抗性"), "+10% 火焰抗性")
        self.assertEqual(loc.localize_line("10% to Fire Resistance", "+#% 火焰抗性"), "+10% 火焰抗性")


if __name__ == "__main__":
    unittest.main()
