#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""全站实际铸分、回收和本金聚合口径。"""
import copy
import json
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gq import gacha
from gq.games import farm_core, gomokuai, stocks
from gq.points import grant_repeat, transfer
from gq.store import today
from scenario_tests import H, Srv, _acc


class EconomyLedgerTests(unittest.TestCase):
    def setUp(self):
        self.data = {'passes': {'p': {'pts': 480, 'st': {}}, 'q': {'pts': 0, 'st': {}}},
                     'users': {'p': {'pass': 'p'}, 'q': {'pass': 'q'}}, 'farm': {}}
        with open(os.path.join(ROOT, 'data', 'economy.json'), encoding='utf-8') as f:
            self.cfg = json.load(f)['farm']

    def row(self, source, day=None):
        return self.data['economyLedger']['Days'][day or today()][source]

    def test_rewards_and_transfer(self):
        self.assertEqual(grant_repeat(self.data, 'p', 20), 20)
        self.assertEqual(transfer(self.data, 'p', 'q', 10), None)
        self.assertEqual(self.row('rewards'), {'Issued': 20})
        self.assertEqual(self.data['economyLedger']['Coverage'], 'Unverified')
        self.assertEqual(set(self.data['economyLedger']['Days'][today()]), {'rewards'})

    def test_farm_actual_and_locked(self):
        cfg = copy.deepcopy(self.cfg)
        day = '2026-01-01'
        farm_core.plant(self.data, 'p', [0, 1], 1000, day, cfg)
        farm_core.steal(self.data, 'q', 'p', 0, 173800, day, cfg)
        farm_core.harvest(self.data, 'p', [0], 173800, day, cfg)
        cfg['Mode'] = 'drain'
        farm_core.redeem(self.data, 'p', [1], 173800, day, cfg)
        self.assertEqual(self.row('farm', day), {'Frozen': 160, 'Issued': 20, 'Released': 160})
        self.assertEqual(self.data['passes']['p']['pts'] + self.data['passes']['q']['pts'], 500)
        self.assertEqual(self.data['economyLedger']['StartedAt'], 1000)

    def test_stock_profits_losses_and_liquidation(self):
        rec = self.data['passes']['p']
        port = {'realized': 0}
        stocks._settle_long(self.data, port, rec, 12, 10, 1, 10.1)
        self.assertEqual(self.row('stocks'), {'Released': 101.0, 'Issued': 18.0})
        stocks._settle_short(self.data, port, rec, {'n': 10, 'm': 100, 'p0': 10}, 10, 15, 1)
        self.assertEqual(self.row('stocks')['Recovered'], 51)
        self.data['stocks'] = {'ports': {'p': {'shorts': {'x': {'n': 10, 'm': 100, 'p0': 10}}}}}
        with patch.object(stocks, '_name', return_value='x'):
            stocks._wipe_shorts(self.data, 'x', 20)
        self.assertEqual(self.row('stocks')['Recovered'], 151)
        self.assertEqual(self.row('stocks')['Released'], 301)

    def test_expired_bet_loss_and_settled_session(self):
        sessions = {'playing': {'status': 'playing', 'bet': 20},
                    'over': {'status': 'over', 'bet': 20}}
        gomokuai._discard(self.data, sessions, 'playing')
        gomokuai._discard(self.data, sessions, 'over')
        self.assertEqual(self.row('gomokuai'), {'Released': 20, 'Recovered': 20})


class GomokuCleanupTests(unittest.TestCase):
    def test_full_capacity_reject_does_not_discard(self):
        sessions = {str(i): {'status': 'playing', 'bet': 20, 'activity': 1800000000}
                    for i in range(gomokuai.MAX_SESSIONS)}
        data = {'passes': {}, 'users': {}, 'gomokuai': {'sessions': sessions}}
        snapshot = copy.deepcopy(data)
        handler = H()
        with patch.object(gomokuai, 'load_state', return_value=data), \
             patch.object(gomokuai, 'save_state') as save, \
             patch.object(gomokuai, 'pass_id', return_value=None), \
             patch.object(gomokuai.time, 'time', return_value=1800000001):
            gomokuai.gomokuai_new(handler, {'diff': 1, 'bet': 20})
        self.assertEqual(handler.resp[0], 400)
        save.assert_not_called()
        self.assertEqual(set(data['gomokuai']['sessions']), set(snapshot['gomokuai']['sessions']))
        self.assertNotIn('economyLedger', data)

    def test_expired_cleanup_persists_once_even_when_state_missing(self):
        sessions = {'old': {'status': 'playing', 'bet': 20, 'activity': 1}}
        data = {'passes': {}, 'users': {}, 'gomokuai': {'sessions': sessions}}
        saved = []
        handler = H('/api/gomokuai/state?token=old')
        with patch.object(gomokuai, 'load_state', return_value=data), \
             patch.object(gomokuai, 'save_state', side_effect=lambda state: saved.append(copy.deepcopy(state))), \
             patch.object(gomokuai.time, 'time', return_value=1800000000):
            gomokuai.gomokuai_state(handler)
            gomokuai.gomokuai_state(handler)
        self.assertEqual(handler.resp[0], 404)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]['gomokuai']['sessions'], {})
        row = saved[0]['economyLedger']['Days'][today()]['gomokuai']
        self.assertEqual(row, {'Released': 20, 'Recovered': 20})


class EconomyHttpTests(unittest.TestCase):
    def test_welcome_gacha_and_replay(self):
        server = Srv()
        try:
            account = _acc(server, 'ledgeruser', '玩家')
            before = server.read_state()
            self.assertEqual(before['economyLedger']['Days'][today()]['welcome']['Issued'], 180)
            auth = {'pass': account['pass'], 'sig': account['sig'], 'n': 10}
            # 十连单价从配置现读（关服福利 cost=0 时这里应当是 0）
            cost10 = gacha.cost(gacha.pool(None)[1], 10)
            code, result = server.post('/api/gacha/draw', auth)
            self.assertEqual(code, 200)
            code, replay = server.post('/api/gacha/draw', auth)
            self.assertEqual(code, 200)
            self.assertTrue(replay['dedupe'])
            after = server.read_state()
            # 免费卡池（cost=0）时 record() 会跳过 0 值，gacha 这一行可能整个不存在
            row = after['economyLedger']['Days'][today()].get('gacha', {})
            refunds = sum(card['refund'] for card in result['cards'])
            self.assertEqual(row.get('Recovered', 0), cost10)
            self.assertEqual(row.get('Refunded', 0), refunds)
            self.assertEqual(result['pts'], 180 - cost10 + refunds)
        finally:
            server.close()


if __name__ == '__main__':
    unittest.main()
