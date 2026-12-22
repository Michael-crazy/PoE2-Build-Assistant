"""U07: WeGame share -> PoB character import.

Unit tests run the converter (scripts/wegame_import.py) on the fixture bundles in
tests/fixtures/u07. The engine test needs POB_ENGINE = our PoB branch with
src/Modules/AssistantWeGameImport.lua: a headless PoB imports the fixture through the import
tab (requests answered from the fixture, converter run synchronously), runs the calculations,
saves the build and loads it again.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wegame_import as w  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests/fixtures/u07'
SYNTHETIC = FIXTURES / 'share.synthetic.json'
REAL = FIXTURES / 'share.real-anon.json'
RUNTIME = Path.home() / '.local/state/poe2-assistant/p02-runtime'
LUAJIT = RUNTIME / 'LuaJIT/src/luajit'
ENGINE = Path(os.environ.get('POB_ENGINE', '/nonexistent'))
MODULE = ENGINE / 'src/Modules/AssistantWeGameImport.lua'


def bundle():
    return json.loads(SYNTHETIC.read_text(encoding='utf-8'))


def new_report():
    return {'items': 0, 'items_skipped': [], 'lines': [], 'names': 0, 'gems': 0, 'gems_missing': [], 'jewels': 0}


class ShareLinkTests(unittest.TestCase):
    def test_link_and_bare_code(self):
        code = '9n5NvUOuWoMukCmoJH_IrUzNspwtJHqe-JYx'
        self.assertEqual(w.share_code(f'https://www.wegame.com.cn/helper/poe2/#/share/{code}'), code)
        self.assertEqual(w.share_code(f'  https://www.wegame.com.cn/helper/poe2/#/share/{code}/ \n'), code)
        self.assertEqual(w.share_code(code), code)

    def test_rejects_other_text(self):
        for text in ('', 'https://www.wegame.com.cn/helper/poe2/', 'abc', 'https://poe2db.tw/cn/qq_build?name=x'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                w.share_code(text)

    def test_request_body_is_what_the_share_page_sends(self):
        body = w.request_body({'openid': 'o', 'role_id': '7', 'area': 0}, 'CODE')
        self.assertEqual(body, {'area': 0, 'openid': 'o', 'role_id': '7', 'share_code': 'CODE', 'from_src': 'poe2_helper'})

    def test_anonymise_drops_account_data(self):
        raw = {'role_info': {'nick_name': 'n', 'share_code': 's', 'role': {'openid': 'o', 'account_name': 'a', 'name': 'r',
                                                                           'league_id': '1', 'level': 9}}}
        text = json.dumps(w.anonymise(raw))
        for secret in ('"n"', '"s"', '"o"', '"a"', '"r"', 'league_id'):
            self.assertNotIn(secret, text)
        self.assertIn('"level": 9', text)


class ItemTests(unittest.TestCase):
    def setUp(self):
        self.items = {i['id']: i for i in bundle()['equipments']['equipments']}

    def test_rare_gloves(self):
        report = new_report()
        item = w.convert_item(self.items['u07-gloves'], report, 'g')
        self.assertEqual((item['typeLine'], item['frameType'], item['ilvl'], item['name']), ('Grim Gloves', 2, 81, '精魂 护指'))
        self.assertEqual(item['explicitMods'][:5], ['Adds 13 to 18 Cold damage to Attacks', '97% increased Energy Shield',
                                                     '+39% to Fire Resistance', 'Gain 35 Mana per enemy killed',
                                                     '16% increased Energy Shield Recharge Rate'])
        self.assertEqual(item['explicitMods'][5], {'description': '+44 to maximum Energy Shield', 'flags': {'desecrated': True}})
        self.assertEqual(item['runeMods'], ['20% increased Magnitude of Damaging Ailments you inflict',
                                            '15% Life Recovery from Flasks also applies to Runic Ward'])
        self.assertEqual(item['socketedItems'], [{'baseType': 'Iron Rune', 'typeLine': 'Iron Rune', 'socket': 0}])
        self.assertEqual([p['name'] for p in item['properties']], ['Quality', 'Energy Shield'])
        self.assertEqual([r['name'] for r in item['requirements']], ['Level', 'Int'])
        self.assertTrue(item['corrupted'])
        self.assertEqual(report['lines'], [])
        self.assertEqual(report['names'], 1)  # rare names have no table: the Chinese name is kept (P05b)

    def test_unique_body_armour(self):
        report = new_report()
        item = w.convert_item(self.items['u07-body'], report, 'b')
        self.assertEqual((item['name'], item['typeLine'], item['frameType']), ('Reverie', 'Runemastered Shaman Mantle', 3))
        self.assertEqual(len(item['explicitMods']), 8)
        self.assertIn('-10% to Fire Resistance', item['explicitMods'])
        self.assertEqual(len(item['implicitMods']), 1)
        self.assertEqual(report['lines'], [])

    def test_normal_items(self):
        report = new_report()
        flask = w.convert_item(self.items['u07-flask'], report, 'f')
        self.assertEqual((flask['typeLine'], flask['name'], flask['frameType']), ('Ultimate Life Flask', '', 0))

    def test_unknown_base_and_line_are_reported(self):
        report = new_report()
        self.assertIsNone(w.convert_item(self.items['u07-unknown'], report, 'h'))
        self.assertEqual(report['items_skipped'][0]['text'], '不存在的基底')
        self.assertEqual(report['lines'][0]['text'], '测试生命增加 5')

    def test_mods_as_objects_and_markup(self):
        item = copy.deepcopy(self.items['u07-gloves'])
        item['explicitMods'] = [{'description': '[Resistances|火焰抗性] +39%'}]
        item.pop('desecratedMods')
        converted = w.convert_item(item, new_report(), 'g')
        self.assertEqual(converted['explicitMods'], ['+39% to Fire Resistance'])


class TreeAndSkillTests(unittest.TestCase):
    def test_tree(self):
        tree = w.convert_tree(bundle()['talent_tree']['talent_tree'], new_report())
        self.assertEqual(len(tree['hashes']), 108)
        self.assertEqual((len(tree['specialisations']['set1']), len(tree['specialisations']['set2'])), (16, 16))
        self.assertEqual({k: v['name'] for k, v in tree['skill_overrides'].items()},
                         {'722': 'Dexterity', '4059': 'Intelligence', '2582': 'Strength'})
        self.assertEqual(tree['quest_choice_hashes'], [])

    def test_empty_overrides_are_quest_choices(self):
        data = bundle()['talent_tree']['talent_tree']
        data['skill_overrides'] = dict(data['skill_overrides'], **{'61963': None, '7855': None})
        tree = w.convert_tree(data, new_report())
        self.assertEqual(tree['quest_choice_hashes'], [7855, 61963])
        self.assertNotIn('7855', tree['skill_overrides'])

    def test_chosen_options_carry_their_lines_in_english(self):
        # 1.0: a chosen quest reward comes with its Chinese name and lines; PoB's side picks the option by the lines.
        data = bundle()['talent_tree']['talent_tree']
        data['skill_overrides'] = dict(data['skill_overrides'], **{
            '7855': {'id': 'QuestFlagRewardPassiveTattoo3Used', 'isFree': True, 'name': '努葛玛呼的火焰文身',
                     'stats': ['[Resistances|火焰抗性] +5%']},
            '22820': {'id': 'QuestFlagRewardPassiveMedallionHyenaActive', 'isFree': True, 'name': '烈日部族遗物',
                      'stats': ['[Charm|咒符]效果的持续时间延长 30%', '[Charm|咒符]栏 +1']}})
        tree = w.convert_tree(data, new_report())
        self.assertEqual(tree['skill_overrides']['7855'], {'name': '努葛玛呼的火焰文身', 'stats_en': ['+5% to Fire Resistance']})
        self.assertEqual(tree['skill_overrides']['22820']['stats_en'], ['30% increased Charm Effect Duration', '+1 Charm Slots'])
        self.assertEqual(tree['quest_choice_hashes'], [])

    def test_jewel_radius_of_both_seasons(self):
        # 0.x shares: PoB's radius x 1.2; 1.0 shares: x 0.84 (PoB's PassiveTreeJewelDistanceMultiplier).
        for radius in (1200, 840):
            report = new_report()
            self.assertEqual(w.jewel_radius({'jewel_data': {'3': {'radius': radius}}}, 3, report, 'jewel'),
                             {'displayMode': 0, 'name': 'Radius', 'values': [['Small', 0]]})
            self.assertEqual(report['lines'], [])
        report = new_report()
        self.assertIsNone(w.jewel_radius({'jewel_data': {'3': {'radius': 999}}}, 3, report, 'jewel'))
        self.assertEqual(report['lines'][0]['text'], '999')

    def test_whole_character(self):
        result = w.convert(bundle())
        character, report = result['character'], result['report']
        self.assertEqual((character['class'], character['level']), ('Acolyte of Chayula', 91))
        self.assertEqual([e['inventoryId'] for e in character['equipment']], ['Gloves', 'BodyArmour', 'Flask', 'Weapon'])
        self.assertEqual(character['jewels'][0]['socketNodeId'], 61834)
        self.assertEqual(character['jewels'][0]['inventoryId'], 'PassiveJewels')
        # GetJewels: jewel_data is a JSON string; lines come from mod_descriptions[].values[0]
        self.assertEqual((character['jewels'][0]['typeLine'], character['jewels'][0]['frameType']), ('Time-Lost Sapphire', 2))
        self.assertEqual(character['jewels'][0]['explicitMods'], ['6% increased Exposure Effect', '2% increased Intelligence'])
        skills = character['skills']
        self.assertEqual([s['typeLine'] for s in skills], ['Into the Breach', 'Herald of Ash'])
        self.assertEqual([g['typeLine'] for g in skills[0]['socketedItems']], ['Remnant Potency III', 'Selfless Remnants'])
        self.assertTrue(all(g['support'] for g in skills[0]['socketedItems']))
        self.assertEqual(skills[0]['properties'], [{'name': 'Level', 'values': [['20', 0]]}])
        self.assertEqual((report['equipment'], report['jewels'], report['gems'], report['lines_unconverted']), (4, 1, 5, 1))
        self.assertEqual(report['gems_missing'], [{'where': 'skill2', 'text': '测试不存在的技能'}])

    def test_failed_share_is_an_error(self):
        broken = bundle()
        broken['equipments'] = json.loads((FIXTURES / 'expired-equipments.json').read_text(encoding='utf-8'))
        with self.assertRaisesRegex(RuntimeError, '8000014'):
            w.convert(broken)

    def test_jewels_and_skills_are_optional(self):
        partial = bundle()
        partial['jewels'] = partial['skills'] = json.loads((FIXTURES / 'expired-equipments.json').read_text(encoding='utf-8'))
        result = w.convert(partial)
        self.assertEqual((result['character']['jewels'], result['character']['skills']), ([], []))

    def test_cli_writes_error_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'b.json'
            broken = bundle()
            broken['talent_tree'] = {'result': {'error_code': 8000014, 'error_message': 'WG_COMM_ERR_SEND'}}
            path.write_text(json.dumps(broken), encoding='utf-8')
            out = Path(directory) / 'o.json'
            self.assertEqual(w.main(['convert', str(path), '--out', str(out)]), 1)
            self.assertIn('GetTalentTree', json.loads(out.read_text(encoding='utf-8'))['error'])


class Tencent10WordingTests(unittest.TestCase):
    """Lines the Tencent 1.0 client writes differently from PoE2DB (R09)."""

    def test_charm_slot_written_as_zhoufulan(self):
        english, _, status, _ = w.match_line('具有 1 个咒符栏', ['implicit'], 'zh_hans', {'class': 'Belts'})
        self.assertEqual((english, status), ('Has 1 Charm Slots', 'matched'))

    def test_boss_faces_sent_in_english(self):
        report = {'lines': []}
        self.assertEqual(w.convert_quest_stats(['10 Broken Boss Faces', '55 个毁面首领'], report),
                         ['10 Broken Boss Faces', '55 Broken Boss Faces'])
        self.assertEqual(report['lines'], [])


class RealShareTests(unittest.TestCase):
    """The user's own Tencent character (share of 2026-11-21), anonymised."""

    @classmethod
    def setUpClass(cls):
        cls.bundle = json.loads(REAL.read_text(encoding='utf-8'))
        cls.result = w.convert(cls.bundle)

    def test_fixture_is_anonymous(self):
        role = self.bundle['role_info']['role']
        self.assertEqual((role['openid'], role['name'], role['account_name'], role['role_id']), ('<removed>',) * 3 + ('1',))
        self.assertNotIn('league_id', role)
        self.assertEqual(self.bundle['role_info']['share_code'], '<removed>')
        self.assertNotIn('poecdn', json.dumps(self.bundle))

    def test_coverage(self):
        report = self.result['report']
        self.assertEqual((report['equipment'], report['jewels'], report['gems'], report['items_skipped'], report['gems_missing']),
                         (15, 6, 49, [], []))
        # P05b: the five lines U07 left are all converted or are no modifier of their own.
        self.assertEqual(report['lines'], [])
        self.assertEqual(sorted(line['text'] for line in report['dropped']),
                         sorted(['由奥杜尔之热情铸造 (rune)', '未连结至天赋树的情况下配置']))
        self.assertEqual(report['names'], 11)

    def test_p05b_lines_and_rare_names(self):
        character = self.result['character']
        items = {item['inventoryId']: item for item in character['equipment']}
        self.assertIn('33% increased Cooldown Recovery Rate for Grenade Skills', items['Weapon2']['explicitMods'])
        self.assertEqual(items['Gloves']['name'], '精魂 护指')
        self.assertEqual(items['Weapon']['runeMods'][0], 'Gain 12% of Damage as Extra Fire Damage')
        jewels = {jewel['x']: jewel for jewel in character['jewels']}
        self.assertEqual((jewels[11]['name'], jewels[11]['explicitMods']),
                         ('Prism of Belief', ['+2 to Level of all Flameblast Skills']))
        self.assertEqual((jewels[12]['name'], jewels[12]['explicitMods']), ('From Nothing', [
            'Passives in Radius of Pain Attunement can be Allocated without being connected to your tree']))
        # talent_tree.jewel_data["12"].radius 1200 = PoB "Small" (1000) x 1.2; PoB needs it for From Nothing.
        self.assertEqual([p for p in jewels[12]['properties'] if p['name'] == 'Radius'],
                         [{'displayMode': 0, 'name': 'Radius', 'values': [['Small', 0]]}])
        self.assertEqual([p['name'] for p in jewels[11]['properties']], [])
        self.assertEqual(jewels[14]['name'], '鹰翼明亮')

    def test_character_and_tree(self):
        character = self.result['character']
        self.assertEqual((character['class'], character['level']), ('Gemling Legionnaire', 94))
        tree = character['passives']
        self.assertEqual((len(tree['hashes']), len(tree['specialisations']['set1']), len(tree['specialisations']['set2'])), (104, 23, 23))
        self.assertEqual(len(tree['skill_overrides']), 48)
        self.assertIn('+100 to Spirit', tree['quest_stats'])
        self.assertIn('55 Broken Boss Faces', tree['quest_stats'])
        self.assertEqual(len(tree['quest_stats']), 19)

    def test_items(self):
        items = {item['inventoryId']: item for item in self.result['character']['equipment']}
        self.assertEqual(items['Amulet']['enchantMods'], ['Allocates Paragon'])
        self.assertEqual((items['BodyArmour']['name'], items['BodyArmour']['typeLine']), ('Reverie', 'Runemastered Shaman Mantle'))
        self.assertEqual([s['typeLine'] for s in items['Weapon']['socketedItems']],
                         ['Passion of Aldur', "Hedgewitch Assandra's Rune of Wisdom", 'Perfect Desert Rune'])
        self.assertEqual(items['Weapon2']['typeLine'], 'Trarthan Cannon')
        self.assertIn('+32 to Dexterity', items['Weapon2']['explicitMods'])
        jewels = self.result['character']['jewels']
        self.assertEqual([j['x'] for j in jewels], [11, 12, 14, 15, 16, 20])
        self.assertEqual(jewels[2]['explicitMods'][0], '17% increased maximum Energy Shield')

    def test_gem_level_from_gem(self):
        skills = {s['typeLine']: s for s in self.result['character']['skills']}
        self.assertEqual(skills['Flameblast']['properties'][:2], [
            {'displayMode': 0, 'name': 'Level', 'type': 5, 'values': [['21', 1]]},
            {'name': '', 'values': [['20 Levels from Gem', 0]]}])
        self.assertEqual(len(skills['Plague Bearer']['socketedItems']), 4)


def run_driver(bundle_path):
    with tempfile.TemporaryDirectory() as user:
        env = dict(os.environ, LUA_PATH='../runtime/lua/?.lua;../runtime/lua/?/init.lua;;', LUA_CPATH=f'{RUNTIME}/?.so;;',
                   U07_BUNDLE=str(bundle_path), U07_USER=user, POE2_ASSISTANT_PYTHON=sys.executable,
                   POE2_ASSISTANT_BACKEND_SCRIPTS=str(ROOT / 'scripts'), POE2_ASSISTANT_LOCALE='zh-CN',
                   # Headless PoB has no script path to find poe2-assistant/terms from.
                   POE2_ASSISTANT_TERMS_DIR=str(ENGINE / 'poe2-assistant/terms'))
        done = subprocess.run([str(LUAJIT), str(ROOT / 'scripts/wegame_import_driver.lua')], cwd=ENGINE / 'src', env=env,
                              capture_output=True, timeout=600)
        return json.loads(done.stdout.decode('utf-8')), list(Path(user).rglob('*.json'))


ENGINE_READY = MODULE.exists() and LUAJIT.exists()


@unittest.skipUnless(ENGINE_READY, 'POB_ENGINE has no AssistantWeGameImport.lua, or luajit missing')
class RealEngineImportTests(unittest.TestCase):
    """Real share (a 0.x season character) through PoB: items, jewels, gems and slots. Its passives are not
    checked: most of them are cut off from the class start on the 1.0 tree."""

    @classmethod
    def setUpClass(cls):
        cls.result, cls.leftovers = run_driver(REAL)

    def test_import(self):
        self.assertTrue(self.result['ok'], self.result.get('error'))
        self.assertIn('导入完成：装备 15 件，珠宝 6，宝石 49', self.result['status'])
        imported = self.result['imported']
        self.assertEqual((imported['class'], imported['ascendancy'], imported['level']), ('Mercenary', 'Gemling Legionnaire', 94))
        self.assertEqual(sorted(imported['slots']), sorted([
            'Amulet', 'Belt', 'Body Armour', 'Boots', 'Charm 1', 'Charm 2', 'Charm 3', 'Flask 1', 'Flask 2', 'Gloves', 'Helmet',
            'Ring 1', 'Ring 2', 'Weapon 1', 'Weapon 1 Swap', 'Jewel 7960', 'Jewel 46882', 'Jewel 61419', 'Jewel 2491',
            'Jewel 54127', 'Jewel 21984']))
        self.assertEqual(len(self.result['imported']['groups']), 13)
        self.assertTrue(all(g['ok'] for group in imported['groups'] for g in group))
        self.assertEqual(self.leftovers, [])


@unittest.skipUnless(ENGINE_READY, 'POB_ENGINE has no AssistantWeGameImport.lua, or luajit missing')
class EngineImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result, cls.leftovers = run_driver(SYNTHETIC)

    def test_import_runs_without_errors(self):
        self.assertTrue(self.result['ok'], self.result.get('error'))
        # 664 (a 0.x node in this fixture) is not in PoB's 1.0 tree.
        self.assertTrue(self.result['status'].endswith('3 处未转换（见控制台），^xFF99221 个天赋点 PoB 天赋树里没有（见控制台）'),
                        self.result['status'])
        self.assertIn('导入完成：装备 4 件，珠宝 1，宝石 5', self.result['status'])
        self.assertEqual(self.leftovers, [])

    def test_requests_match_the_share_page(self):
        methods = [r['method'] for r in self.result['requests']]
        self.assertEqual(methods, ['GetRoleInfo', 'GetEquipments', 'GetTalentTree', 'GetJewels', 'GetSkills'])
        for request in self.result['requests']:
            self.assertEqual(request['header'], 'Content-Type: application/json')
            self.assertEqual(request['body']['from_src'], 'poe2_helper')
        self.assertEqual(self.result['requests'][1]['body']['role_id'], '1')

    def test_saved_build_reloads_the_same(self):
        self.assertTrue(self.result['reloadOk'], self.result.get('reloadError'))
        self.assertEqual(self.result['reloaded'], self.result['imported'])


def run_changed(change):
    data = bundle()
    change(data['talent_tree']['talent_tree'])
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'share.json'
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return run_driver(path)


@unittest.skipUnless(ENGINE_READY, 'POB_ENGINE has no AssistantWeGameImport.lua, or luajit missing')
class UnknownTreeNodeTests(unittest.TestCase):
    """0.x-style share (quest rewards listed in quest_stats): hashes PoB does not know are named, not dropped silently."""

    @classmethod
    def setUpClass(cls):
        def change(tree):
            tree['hashes'] = list(tree['hashes']) + [1, 2]
            tree['specialisations'] = {'set1': [2, 3]}
            tree['quest_stats'] = ['+20 生命上限']
        cls.result, cls.leftovers = run_changed(change)

    def test_status_counts_unknown_nodes(self):
        self.assertTrue(self.result['ok'], self.result.get('error'))
        # 1, 2, 3 are not passive hashes in any tree; 664 is the fixture's own 0.x node.
        self.assertIn('4 个天赋点 PoB 天赋树里没有（见控制台）', self.result['status'])

    def test_console_lists_them(self):
        lines = [line for line in self.result['console'] if '天赋树里没有' in line]
        self.assertEqual(lines, ['WeGame 导入天赋点 PoB 天赋树里没有（4 个，未分配）：1, 2, 3, 664'])

    def test_known_nodes_still_import(self):
        plain, _ = run_driver(SYNTHETIC)
        self.assertEqual(self.result['imported']['allocated'], plain['imported']['allocated'])



@unittest.skipUnless(ENGINE_READY, 'POB_ENGINE has no AssistantWeGameImport.lua, or luajit missing')
class QuestNodeTests(unittest.TestCase):
    """1.0 share: quest_stats holds only the boss faces and each quest reward is a tree hash, which PoB's 1.0
    tree has as a quest reward node (upstream #2970); the ones with an empty skill override are choices."""

    @classmethod
    def setUpClass(cls):
        def change(tree):
            # 7753 Uhtred's Boon (+10 Spirit), 14354 Gemrot Skull (+30 Spirit), 7855 Tattoo of Ngamahu (a choice)
            tree['hashes'] = list(tree['hashes']) + [7753, 14354, 7855]
            tree['skill_overrides'] = dict(tree['skill_overrides'], **{'7855': None})
            tree['quest_stats'] = ['47 [BrokenFace|Broken Boss Faces]']
        cls.result, cls.leftovers = run_changed(change)
        cls.plain, _ = run_changed(lambda tree: tree.update(quest_stats=['47 [BrokenFace|Broken Boss Faces]']))

    def test_status(self):
        self.assertTrue(self.result['ok'], self.result.get('error'))
        self.assertIn('剧情奖励 3 个已在天赋树分配，^xFF99221 个剧情选择奖励请在天赋树上选', self.result['status'])
        # 664, the fixture's 0.x node, is the only hash the tree does not have.
        self.assertIn('^xFF99221 个天赋点 PoB 天赋树里没有', self.result['status'])

    def test_console(self):
        lines = [line for line in self.result['console'] if '剧情奖励' in line]
        # Names from PoE2DB's own cn pages (PoE2DB's tree file has no quest reward nodes).
        self.assertEqual(lines, ['WeGame 导入剧情奖励：天赋树剧情节点 乌崔德的恩典、宝石枯朽徽记、努葛玛呼的文身；'
                                 '选择奖励 1 个（WeGame 没给选项，在天赋树上选）'])

    def test_rewards_reach_the_calculation(self):
        mine, plain = self.result['imported']['output'], self.plain['imported']['output']
        self.assertEqual((plain['Spirit'], mine['Spirit']), (0, 40))
        self.assertEqual(self.result['imported']['allocated'], self.plain['imported']['allocated'] + 3)

    def test_saved_build_reloads_the_same(self):
        self.assertTrue(self.result['reloadOk'], self.result.get('reloadError'))
        self.assertEqual(self.result['reloaded'], self.result['imported'])


@unittest.skipUnless(ENGINE_READY, 'POB_ENGINE has no AssistantWeGameImport.lua, or luajit missing')
class QuestChoiceTests(unittest.TestCase):
    """1.0 share with the quest reward choice made: the option with the same lines is chosen on the tree."""

    @classmethod
    def setUpClass(cls):
        def change(tree):
            tree['hashes'] = list(tree['hashes']) + [7855]
            tree['skill_overrides'] = dict(tree['skill_overrides'], **{'7855': {
                'id': 'QuestFlagRewardPassiveTattoo3Used', 'isFree': True, 'name': '努葛玛呼的火焰文身',
                'stats': ['[Resistances|火焰抗性] +5%']}})
            tree['quest_stats'] = ['47 [BrokenFace|Broken Boss Faces]']
        cls.result, _ = run_changed(change)
        cls.plain, _ = run_changed(lambda tree: tree.update(quest_stats=['47 [BrokenFace|Broken Boss Faces]']))

    def test_status_and_console(self):
        self.assertTrue(self.result['ok'], self.result.get('error'))
        self.assertIn('剧情奖励 1 个已在天赋树分配', self.result['status'])
        self.assertNotIn('剧情选择奖励', self.result['status'])
        self.assertIn('WeGame 导入剧情奖励：天赋树剧情节点 努葛玛呼的火焰文身', self.result['console'])

    def test_option_reaches_the_calculation(self):
        mine, plain = self.result['imported']['output'], self.plain['imported']['output']
        self.assertEqual(mine['FireResist'] - plain['FireResist'], 5)
        self.assertEqual(mine['Str'], plain['Str'])

    def test_saved_build_reloads_the_same(self):
        self.assertTrue(self.result['reloadOk'], self.result.get('reloadError'))
        self.assertEqual(self.result['reloaded'], self.result['imported'])


if __name__ == '__main__':
    unittest.main()
