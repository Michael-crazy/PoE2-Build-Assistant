"""Tests for ops/poe2db_passive_pages.py: PoE2DB list and node pages, no fetching."""
import unittest

import poe2db_passive_pages as pp

BLOCK = '<div class="col"><div class="d-flex border-top rounded">'


def card(slug, name, lines, asc=None):
    prop = (f'<div class="property">x: <span class=\'colourDefault\'><a class="Warrior" href="/{asc[0]}/{asc[1]}">'
            f'{asc[2]}</a></span></div>' if asc else "")
    mods = "".join(f'<div class="implicitMod">{line}</div>' for line in lines)
    return (f'{BLOCK}<div class="flex-shrink-0"></div><div class="flex-grow-1 ms-2"><div>'
            f'<a class="PassiveSkills" data-hover="?s=x" href="{slug}">{name}</a></div>{prop}'
            f'<div class="separator"></div>{mods}</div></div></div>')


def popup(ident, hash_, name, en, lines, kind="passive"):
    mods = "".join(f'<div class="implicitMod">{line}</div>' for line in lines)
    return f'''<div class="newItemPopup {kind}Popup  item-popup--poe2 "
>
    <div class="itemHeader singleLine">
        <div class="itemName typeLine">
            <span class="lc">{name}</span>
        </div>
    </div>
    <div class="content">
        <div class="Stats">
            {mods}
        </div>
        <div>
            {en}
        </div>
    </div>
</div>
    <div class="itemboximage"></div>
</div>
</div><div class="row"><div class="col">
<div class="card name-value p-1">
<div class="name">ID</div>
<div class="value">{ident}</div>
</div>
</div><div class="col">
<div class="card name-value p-1">
<div class="name">PassiveSkillsHash</div>
<div class="value">{hash_}</div>
</div>
</div></div>'''


class ListPageTests(unittest.TestCase):
    def test_cards_with_lines_and_ascendancy(self):
        page = card("Earthbreaker", "裂地之灵", ["猛击 <span class='mod-value'>35</span>% 几率"], ("cn", "Titan", "泰坦"))
        page += card("Heavy_Buffer", "厚重缓冲", ["A", "B"])
        blocks = pp.parse_blocks(page)
        self.assertEqual(blocks[0], {"slug": "Earthbreaker", "name": "裂地之灵", "lines": ["猛击 35% 几率"], "asc": "Titan"})
        self.assertEqual(blocks[1]["asc"], None)
        self.assertEqual(blocks[1]["lines"], ["A", "B"])

    def test_pairs_by_position_and_slug(self):
        us = card("A_b", "A b", ["x"]) + card("C", "C", ["y"])
        cn = card("A_b", "甲", ["叉"]) + card("C", "丙", ["歪"])
        pairs = pp.pair_list_pages(us, cn)
        self.assertEqual([(a["name"], b["name"]) for a, b in pairs], [("A b", "甲"), ("C", "丙")])
        with self.assertRaises(ValueError):
            pp.pair_list_pages(us, card("C", "丙", ["歪"]) + card("A_b", "甲", ["叉"]))
        with self.assertRaises(ValueError):
            pp.pair_list_pages(us, cn + card("D", "丁", []))

    def test_entry_needs_chinese(self):
        a = {"slug": "C", "name": "C", "lines": ["y"]}
        self.assertIsNone(pp._entry(a, dict(a), "Amulets"))
        self.assertEqual(pp._entry(a, {"slug": "C", "name": "丙", "lines": ["歪"]}, "Amulets"),
                         {"en": "C", "zh_hans": "丙", "en_lines": ["y"], "lines": ["歪"], "slug": "C", "source": "Amulets"})


class NodePageTests(unittest.TestCase):
    def test_one_entry_per_node_by_hash(self):
        page = (popup("enemies_on_full_life1", 61800, "伏击暴击伤害", "Ambush Critical Damage",
                      ["暴击伤害加成提高 <span class='mod-value'>30</span>%"])
                + popup("enemies_on_full_life2", 52630, "伏击暴击伤害", "Ambush Critical Damage", ["甲", "乙"], "notable")
                + '<div class="newItemPopup keywordPopup">词</div>'
                + popup("k", 7, "火之化身", "Avatar of Fire", ["丙"], "keystone"))
        nodes = pp.parse_node_page(page)
        self.assertEqual(nodes[0], {"hash": "61800", "id": "enemies_on_full_life1", "name": "伏击暴击伤害",
                                    "en": "Ambush Critical Damage", "lines": ["暴击伤害加成提高 30%"]})
        self.assertEqual((nodes[1]["hash"], nodes[1]["lines"]), ("52630", ["甲", "乙"]))
        self.assertEqual([n["hash"] for n in nodes], ["61800", "52630", "7"])

    def test_slugs(self):
        self.assertEqual(pp.slugs("Mind's Eye"), ["Minds_Eye", "Minds_Eye_"])


class ItemPageTests(unittest.TestCase):
    def test_item_popup_name_and_kind(self):
        unique = ('<div class="newItemPopup keywordPopup">词</div><div class="newItemPopup UniquePopup item-popup--poe2 " > '
                  '<div class="itemHeader doubleLine"> <div class="itemName"> <span class="lc">浮华</span> </div> '
                  '<div class="itemName typeLine"> <span class="lc">宝钻</span> </div></div>')
        base = '<div class="newItemPopup NormalPopup x"> <div class="itemName typeLine"> <span class="lc">宁静之腿</span> </div>'
        self.assertEqual(pp.parse_item_name(unique), ("unique", "浮华"))
        self.assertEqual(pp.parse_item_name(base), ("base", "宁静之腿"))
        self.assertIsNone(pp.parse_item_name('<div class="newItemPopup passivePopup">'))


if __name__ == "__main__":
    unittest.main()
