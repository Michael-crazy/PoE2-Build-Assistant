"""U06 command channel: the assistant adds an item to the build open in PoB;
M12: it replaces the item in one slot (undoable, unsaved).
Fake PoB threads cover sequence numbers, stale results, a PoB that is gone,
has no build open, dies or does not answer; a headless PoB from our branch
(POB_ENGINE = the branch tree) covers the real add."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from assistant_backend import Backend, BackendError, parse_params, pob_item_text
import pob_command
import pob_live
from pob_server import LINUX_RUNTIME
from test_pob_live import live_engine, snapshot
from test_pob_server import REAL, SOCKET_PATH

ROOT = Path(__file__).resolve().parents[1]
ARMOUR = (ROOT / 'tests/fixtures/p05/real/intl-zh-hant-body-armour-advanced.txt').read_text(encoding='utf-8-sig')
RARE_NAME = '末日的 救贖者'
PID = os.getpid()  # a running process for the fake PoB


def running(pid):
    return 0.0


class FakePoB(threading.Thread):
    """Answers each command file the way AssistantCommands.lua does."""

    def __init__(self, directory, pid=PID, status='added', extra=None):
        super().__init__(daemon=True)
        self.request = directory / f'{pid}.json'
        self.answer = directory / f'{pid}.result.json'
        self.status, self.seen, self.stopped = status, [], threading.Event()
        self.extra = extra or {}

    def run(self):
        while not self.stopped.is_set():
            if self.request.exists():
                command = json.loads(self.request.read_text(encoding='utf-8'))
                self.request.unlink()
                self.seen.append(command)
                temp = self.answer.with_name('answer.tmp')
                temp.write_text(json.dumps({'protocol': 'pob-command/1', 'seq': command['seq'],
                                            'status': self.status, 'itemId': 7, **self.extra}),
                                encoding='utf-8')
                os.replace(temp, self.answer)
            time.sleep(0.01)


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.user = Path(self.directory.name)
        self.live = self.user / pob_live.LIVE_DIR
        self.live.mkdir(parents=True)
        self.commands = self.user / pob_command.COMMAND_DIR
        self.pob = None

    def tearDown(self):
        if self.pob:
            self.pob.stopped.set()
            self.pob.join()
        self.directory.cleanup()

    def publish(self, **meta):
        (self.live / f'{PID}.xml').write_text(snapshot(PID, 1, **meta), encoding='utf-8')

    def start_pob(self, **options):
        self.commands.mkdir(exist_ok=True)
        self.pob = FakePoB(self.commands, **options)
        self.pob.start()

    def send(self, **options):
        target = pob_command.find_pob(self.user, started=running)
        return pob_command.send(target, {'command': 'add-item', 'item_text': 'x'}, started=running, **options)

    def test_sequence_numbers_grow_and_the_result_is_read_back(self):
        self.publish()
        self.start_pob()
        self.assertEqual(self.send()['seq'], 1)
        self.assertEqual(self.send()['seq'], 2)
        self.assertEqual([c['seq'] for c in self.pob.seen], [1, 2])
        self.assertEqual(self.pob.seen[0]['protocol'], 'pob-command/1')
        self.assertEqual([p.name for p in self.commands.iterdir()], [f'{PID}.result.json'])  # command taken

    def test_a_result_left_from_an_earlier_command_is_not_taken(self):
        self.publish()
        self.commands.mkdir()
        (self.commands / f'{PID}.result.json').write_text('{"seq": 5, "status": "exists"}', encoding='utf-8')
        self.start_pob()
        result = self.send()
        self.assertEqual((result['seq'], result['status']), (6, 'added'))

    def test_pob_not_running_or_without_a_build(self):
        with self.assertRaises(pob_command.CommandError) as caught:
            self.send()
        self.assertEqual((caught.exception.code, str(caught.exception)), ('pob-not-running', 'PoB 未运行，无法加入'))
        self.publish(closed=True)
        with self.assertRaises(pob_command.CommandError) as caught:
            self.send()
        self.assertEqual(caught.exception.code, 'pob-no-build')

    def test_dead_pob_snapshot_counts_as_not_running(self):
        self.publish()
        with self.assertRaises(pob_command.CommandError) as caught:
            pob_command.find_pob(self.user, started=lambda pid: None)
        self.assertEqual(caught.exception.code, 'pob-not-running')
        self.assertEqual(list(self.live.iterdir()), [])  # the stale snapshot is removed

    def test_pob_exiting_while_waiting_withdraws_the_command(self):
        self.publish()
        target = pob_command.find_pob(self.user, started=running)
        alive = iter([0.0, 0.0, None])
        with self.assertRaises(pob_command.CommandError) as caught:
            pob_command.send(target, {'command': 'add-item'}, started=lambda pid: next(alive))
        self.assertEqual(caught.exception.code, 'pob-not-running')
        self.assertFalse((self.commands / f'{PID}.json').exists())

    def test_pob_not_answering_withdraws_the_command(self):
        self.publish()
        with self.assertRaises(pob_command.CommandError) as caught:
            self.send(timeout=0.2)
        self.assertEqual(caught.exception.code, 'pob-timeout')
        self.assertFalse((self.commands / f'{PID}.json').exists())

    def backend_add(self, status):
        self.publish()
        self.start_pob(status=status)
        # The fake PoB's pid is this test process, which really runs.
        return Backend(None, pob_user_dir=self.user).add_to_pob({'item_text': ARMOUR, 'game': {'language': 'cmn-Hant'}})

    def test_backend_sends_english_text_with_the_chinese_rare_name(self):
        result = self.backend_add('added')
        self.assertEqual((result['status'], result['message']), ('added', f'已加入 PoB：{RARE_NAME}'))
        text = self.pob.seen[0]['item_text']
        self.assertEqual(text.split('\n')[:4], ['Item Class: Body Armours', 'Rarity: Rare', RARE_NAME,
                                                'Runeforged Shrouded Mail'])
        self.assertNotIn('Unnamed Rare', text)

    def test_backend_reports_an_item_already_in_the_list(self):
        self.assertEqual(self.backend_add('exists')['message'], f'已存在：{RARE_NAME}')

    def test_backend_refuses_items_that_cannot_be_equipped(self):
        with self.assertRaises(BackendError) as caught:
            Backend(None).add_to_pob({'item_text': 'Item Class: Stackable Currency\nRarity: Currency\nOrb of Nothing'})
        self.assertEqual(caught.exception.code, 'not-equippable')

    # ---- M12 replace-in-pob ----

    def backend_replace(self, status='replaced', extra=None, **params):
        self.publish()
        self.start_pob(status=status, extra=extra)
        return Backend(None, pob_user_dir=self.user).replace_in_pob(
            {'item_text': ARMOUR, 'game': {'language': 'cmn-Hant'}, 'slot': 'Body Armour', **params})

    def test_replace_sends_the_slot_and_names_the_previous_item(self):
        previous = {'name': 'Old Coat, Runeforged Shrouded Mail', 'title': 'Old Coat', 'baseName': 'Runeforged Shrouded Mail',
                    'rarity': 'RARE'}
        result = self.backend_replace(extra={'previous': previous, 'added': True})
        command = self.pob.seen[0]
        self.assertEqual((command['command'], command['slot']), ('replace-item', 'Body Armour'))
        self.assertTrue(command['item_text'].startswith('Item Class: Body Armours\nRarity: Rare\n' + RARE_NAME))
        self.assertEqual((result['status'], result['label'], result['added']), ('replaced', '胸甲', True))
        self.assertTrue(result['message'].startswith(f'已替换胸甲：{RARE_NAME}（原为 Old Coat '), result['message'])
        self.assertTrue(result['message'].endswith('。BD 未保存，可在 PoB 装备页按 Ctrl+Z 撤销'))

    def test_replace_reports_the_off_hand_taken_off_and_the_overlay_label(self):
        displaced = {'slot': 'Weapon 2', 'name': 'P02 Focus, Hallowed Focus', 'title': 'P02 Focus',
                     'baseName': 'Hallowed Focus', 'rarity': 'RARE'}
        result = self.backend_replace(extra={'displaced': displaced}, slot_label='副武器组 1')
        self.assertIn('已替换副武器组 1：', result['message'])
        self.assertIn('，已卸下武器 2：P02 Focus ', result['message'])

    def test_replace_of_the_item_already_in_the_slot(self):
        result = self.backend_replace(status='equipped')
        self.assertEqual(result['message'], f'胸甲已经是这件装备：{RARE_NAME}')

    def test_replace_passes_pob_refusals_on(self):
        with self.assertRaises(BackendError) as caught:
            self.backend_replace(status='error', extra={'code': 'slot-mismatch', 'message': '这件装备不能放进这个槽位'})
        self.assertEqual((caught.exception.code, str(caught.exception)), ('slot-mismatch', '这件装备不能放进这个槽位'))

    def test_replace_needs_a_slot_and_pob(self):
        with self.assertRaises(BackendError) as caught:
            Backend(None, pob_user_dir=self.user).replace_in_pob({'item_text': ARMOUR})
        self.assertEqual(caught.exception.code, 'bad-request')
        with self.assertRaises(BackendError) as caught:
            Backend(None, pob_user_dir=self.user).replace_in_pob({'item_text': ARMOUR, 'slot': 'Body Armour'})
        self.assertEqual((caught.exception.code, str(caught.exception)), ('pob-not-running', 'PoB 未运行，无法替换'))

    def test_replace_refuses_when_pob_has_another_build_open(self):
        self.publish(path=str(self.user / 'Builds/Now.xml'))
        backend = Backend(None, pob_user_dir=self.user)
        params = {'item_text': ARMOUR, 'slot': 'Body Armour'}
        with self.assertRaises(BackendError) as caught:
            backend.replace_in_pob({**params, 'build_path': str(self.user / 'Builds/Then.xml')})
        self.assertEqual(caught.exception.code, 'build-changed')
        with self.assertRaises(BackendError) as caught:
            backend.replace_in_pob({**params, 'build_path': None})  # evaluated against a new, unsaved build
        self.assertEqual(caught.exception.code, 'build-changed')
        self.assertFalse(self.commands.exists() and any(self.commands.iterdir()))  # nothing sent
        self.start_pob(status='replaced')
        same = backend.replace_in_pob({**params, 'build_path': str(self.user / 'Builds/../Builds/Now.xml')})
        self.assertEqual(same['status'], 'replaced')  # the command went through

    def test_placeholder_is_only_replaced_for_rare_names(self):
        ring = parse_params({'item_text': 'Rarity: Rare\nP02 Ring\nRuby Ring\n+50 to maximum Life'})
        self.assertEqual(pob_item_text(ring), ring['text'])


@unittest.skipUnless(live_engine() and (live_engine() / 'src/Modules/AssistantCommands.lua').exists(),
                     'POB_ENGINE is not our PoB branch with U06, or luajit missing')
class RealAddTests(unittest.TestCase):
    """A headless PoB from our branch takes the command the real application would."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.user = Path(self.directory.name)
        self.build = self.user / 'Builds/Saved.xml'
        self.build.parent.mkdir()
        shutil.copyfile(REAL / 'build.xml', self.build)
        self.before = self.build.read_bytes()
        self.live = self.user / pob_live.LIVE_DIR
        self.commands = self.user / pob_command.COMMAND_DIR
        self.live.mkdir(parents=True)
        self.commands.mkdir()
        env = dict(os.environ, LUA_PATH='../runtime/lua/?.lua;../runtime/lua/?/init.lua;;',
                   LUA_CPATH=f'{LINUX_RUNTIME}/?.so;;')
        self.pob = subprocess.Popen([str(LINUX_RUNTIME / 'LuaJIT/src/luajit'), str(ROOT / 'scripts/pob_command_driver.lua'),
                                     str(self.live) + '/', str(self.commands) + '/', str(self.build)],
                                    cwd=live_engine() / 'src', env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, encoding='utf-8')
        self.assertEqual(self.pob.stdout.readline(), '@@ready\n')
        self.backend = Backend(None, pob_user_dir=self.user)

    def tearDown(self):
        self.pob.kill()
        self.pob.wait()
        self.pob.stdin.close()
        self.pob.stdout.close()
        self.directory.cleanup()

    def command(self, line):
        self.pob.stdin.write(line + '\n')
        self.pob.stdin.flush()
        reply = self.pob.stdout.readline()
        if reply != '@@done\n':
            self.assertEqual(self.pob.stdout.readline(), '@@done\n')
            return json.loads(reply)
        return None

    def add(self):
        """Run add-to-pob while the headless PoB keeps running frames."""
        outcome = {}

        def call():
            try:
                outcome['result'] = self.backend.add_to_pob({'item_text': ARMOUR, 'game': {'language': 'cmn-Hant'}})
            except BackendError as error:
                outcome['error'] = error
        thread = threading.Thread(target=call)
        thread.start()
        while thread.is_alive():
            self.command('frame')
            time.sleep(0.05)
        if 'error' in outcome:
            raise outcome['error']
        return outcome['result']

    def test_add_lists_the_item_unequipped_unsaved_and_selected(self):
        before = self.command('items')
        self.assertFalse(before['itemsModified'])
        result = self.add()
        self.assertEqual((result['status'], result['message']), ('added', f'已加入 PoB：{RARE_NAME}'))
        self.command('frame')  # the build counts unsaved edits at the start of a frame
        after = self.command('items')
        self.assertEqual(len(after['items']), len(before['items']) + 1)
        added = after['items'][-1]
        self.assertEqual((added['id'], added['title'], added['baseName'], added['equipped']),
                         (result['item_id'], RARE_NAME, 'Runeforged Shrouded Mail', False))
        self.assertIn('Runic Ward: 118', added['raw'])  # P05's English text
        self.assertEqual([i['equipped'] for i in after['items'][:-1]], [i['equipped'] for i in before['items']])
        self.assertTrue(after['itemsModified'])
        self.assertTrue(after['unsaved'])
        self.assertEqual(after['selected'], added['id'])
        # The same item again: reported, not added twice.
        again = self.add()
        self.assertEqual((again['status'], again['message'], again['item_id']), ('exists', f'已存在：{RARE_NAME}', added['id']))
        self.assertEqual(len(self.command('items')['items']), len(after['items']))
        self.assertEqual(self.build.read_bytes(), self.before)
        self.assertEqual(sorted(p.name for p in self.commands.iterdir()), [f'{self.pob.pid}.result.json'])

    def test_closed_build_and_exited_pob(self):
        self.command('close')
        with self.assertRaises(BackendError) as caught:
            self.add()
        self.assertEqual(caught.exception.code, 'pob-no-build')
        self.pob.kill()
        self.pob.wait()
        with self.assertRaises(BackendError) as caught:
            self.backend.add_to_pob({'item_text': ARMOUR})
        self.assertEqual((caught.exception.code, str(caught.exception)), ('pob-not-running', 'PoB 未运行，无法加入'))


class RealReplaceTests(RealAddTests):
    """M12: replace-item in a headless PoB from our branch (POB_ENGINE with M12)."""

    def setUp(self):
        if 'replace-item' not in (live_engine() / 'src/Modules/AssistantCommands.lua').read_text(encoding='utf-8'):
            self.skipTest('POB_ENGINE is not our PoB branch with M12')
        super().setUp()

    def replace(self, text, slot, language='cmn-Hans', **params):
        """Run replace-in-pob while the headless PoB keeps running frames."""
        outcome = {}

        def call():
            try:
                outcome['result'] = self.backend.replace_in_pob(
                    {'item_text': text, 'game': {'language': language}, 'slot': slot, **params})
            except BackendError as error:
                outcome['error'] = error
        thread = threading.Thread(target=call)
        thread.start()
        while thread.is_alive():
            self.command('frame')
            time.sleep(0.05)
        if 'error' in outcome:
            raise outcome['error']
        self.command('frame')  # the build counts unsaved edits at the start of a frame
        return outcome['result']

    def fixture(self, name):
        return (ROOT / 'tests/fixtures/p05/real' / name).read_text(encoding='utf-8-sig')

    def by_id(self, state, item_id):
        return next(i for i in state['items'] if i['id'] == item_id)

    test_add_lists_the_item_unequipped_unsaved_and_selected = None  # RealAddTests runs it

    def test_closed_build_and_exited_pob(self):
        self.command('close')
        with self.assertRaises(BackendError) as caught:
            self.replace(ARMOUR, 'Body Armour', 'cmn-Hant')
        self.assertEqual((caught.exception.code, str(caught.exception)), ('pob-no-build', 'PoB 没有打开 BD，无法替换'))

    def test_tencent_item_into_an_empty_slot_unsaved_and_undone(self):
        before = self.command('items')
        self.assertNotIn('Gloves', before['slots'])
        result = self.replace(self.fixture('tencent-gloves-advanced.txt'), 'Gloves')
        self.assertEqual((result['status'], result['label'], result['added']), ('replaced', '手套', True))
        self.assertEqual(result['message'], '已替换手套：精魂 护指。BD 未保存，可在 PoB 装备页按 Ctrl+Z 撤销')
        after = self.command('items')
        self.assertEqual(after['slots']['Gloves'], result['item_id'])
        gloves = self.by_id(after, result['item_id'])
        self.assertEqual((gloves['title'], gloves['equipped']), ('精魂 护指', True))
        self.assertIn('\nGrim Gloves\n', gloves['raw'])  # P05's English text, not the Tencent client's
        self.assertTrue(after['unsaved'] and after['itemsModified'])
        self.assertEqual(after['selected'], result['item_id'])
        self.assertEqual({k: v for k, v in after['slots'].items() if k != 'Gloves'}, before['slots'])
        self.command('undo')
        undone = self.command('items')
        self.assertEqual(undone['slots'], before['slots'])
        self.assertEqual(len(undone['items']), len(before['items']))  # one Ctrl+Z also takes it off the list
        self.assertEqual(self.build.read_bytes(), self.before)

    def test_replacing_an_equipped_item_and_undo_puts_it_back(self):
        first = self.replace(ARMOUR, 'Body Armour', 'cmn-Hant', slot_label='胸甲')
        middle = self.command('items')
        second = self.replace(self.fixture('tencent-unique-body-armour-advanced.txt'), 'Body Armour')
        self.assertEqual(second['status'], 'replaced')
        self.assertIn('（原为 末日的 救贖者 ', second['message'])
        self.assertNotEqual(second['item_id'], first['item_id'])
        self.assertEqual(self.command('items')['slots']['Body Armour'], second['item_id'])
        self.command('undo')
        self.assertEqual(self.command('items'), {**middle, 'selected': self.command('items')['selected']})
        # The same item again: already there, nothing changes and no undo step is added.
        again = self.replace(ARMOUR, 'Body Armour', 'cmn-Hant')
        self.assertEqual((again['status'], again['item_id']), ('equipped', first['item_id']))
        self.assertEqual(self.command('items')['items'], middle['items'])

    def test_an_item_in_the_list_is_equipped_not_added_again(self):
        added = self.add()
        result = self.replace(ARMOUR, 'Body Armour', 'cmn-Hant')
        self.assertEqual((result['status'], result['added'], result['item_id']), ('replaced', False, added['item_id']))

    def test_two_handed_weapon_takes_the_off_hand_off(self):
        before = self.command('items')
        self.assertIn('Weapon 2', before['slots'])  # P02 Focus
        result = self.replace(self.fixture('tencent-rare-crossbow-grenade-cooldown.txt'), 'Weapon 1')
        self.assertIn('，已卸下武器 2：P02 Focus', result['message'])
        after = self.command('items')
        self.assertEqual(after['slots'].get('Weapon 1'), result['item_id'])
        self.assertNotIn('Weapon 2', after['slots'])
        self.command('undo')
        self.assertEqual(self.command('items')['slots'], before['slots'])

    def test_jewel_goes_only_into_an_allocated_socket(self):
        jewel = self.fixture('intl-zh-hant-jewel-advanced.txt')
        with self.assertRaises(BackendError) as caught:
            self.replace(jewel, 'Jewel 60735', 'cmn-Hant', slot_label='珠宝槽 1')
        self.assertEqual(caught.exception.code, 'slot-unavailable')
        socketed = self.user / 'Builds/Socket.xml'
        text = self.build.read_text(encoding='utf-8')
        self.assertIn('nodes="50459"', text)
        socketed.write_text(text.replace('nodes="50459"', f'nodes="{SOCKET_PATH}"'), encoding='utf-8')
        self.command(f'load {socketed}')
        result = self.replace(jewel, 'Jewel 60735', 'cmn-Hant', slot_label='珠宝槽 1')
        self.assertEqual(result['status'], 'replaced')
        self.assertTrue(result['message'].startswith('已替换珠宝槽 1：'))
        self.assertEqual(self.command('items')['slots']['Jewel 60735'], result['item_id'])

    def test_refusals_change_nothing(self):
        before = self.command('items')
        boots = self.fixture('tencent-rare-boots-desecrated-crafted.txt')
        cases = (('Gloves', 'slot-mismatch'), ('Ring 3', 'slot-unavailable'), ('Nowhere', 'unknown-slot'))
        for slot, code in cases:
            with self.subTest(slot=slot), self.assertRaises(BackendError) as caught:
                self.replace(boots, slot)
            self.assertEqual(caught.exception.code, code)
        ring = 'Item Class: Rings\nRarity: Rare\nP02 Ring\nRuby Ring\n--------\n+50 to maximum Life'
        with self.assertRaises(BackendError) as caught:
            self.replace(ring, 'Ring 3', 'en')  # needs a passive this build does not have
        self.assertEqual(caught.exception.code, 'slot-unavailable')
        after = self.command('items')
        self.assertEqual((after['items'], after['slots'], after['unsaved']),
                         (before['items'], before['slots'], before['unsaved']))


if __name__ == '__main__':
    unittest.main()
