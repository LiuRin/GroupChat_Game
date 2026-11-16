#!/usr/bin/env python
"""模拟炒股二回归：首次落盘、委托累计佣金、部分成交撤单、旧委托及日切榜单

只使用内存快照，不读取或写入真实 state.json / plays.db
运行：python tests/stocks2_tests.py
"""
import copy
import json
import math
import os
import sys
import unittest
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scenario_tests as ST
import gq.games.stocks2 as SK
from gq.auth import sign

PID = 'stocks2-test'
SID = 'ALHS'
NOW = 1710000000.0
AUTH = {'pass': PID, 'sig': sign(PID)}


def _data():
    return {'passes': {}, 'users': {'trader': {'pass': PID, 'name': 'Trader'}}}


@contextmanager
def _store(initial):
    persisted = copy.deepcopy(initial)
    saves = []

    def save(data):
        saves.append(copy.deepcopy(data))
        persisted.clear()
        persisted.update(copy.deepcopy(data))

    with patch.multiple(SK, LOCK=nullcontext(),
                        load_state=lambda: copy.deepcopy(persisted), save_state=save):
        yield persisted, saves


class Stocks2Tests(unittest.TestCase):
    def setUp(self):
        self.clock = patch.object(SK, 'time', SimpleNamespace(time=lambda: NOW))
        self.history = patch.object(SK, 'HISTORY_DAYS', 2)
        self.ticks = patch.object(SK, 'TICKS_PER_DAY', 4)
        for p in (self.clock, self.history, self.ticks):
            p.start()
            self.addCleanup(p.stop)

    def market(self, cash=2009.0):
        data = _data()
        mkt = SK._market(data)
        st = mkt['stocks'][SID]
        st.update(last=10.0, lf=math.log(10), lpc=math.log(10), halted=False)
        root = data['stocks2']
        port = SK._port(root, PID)
        port['cash'] = cash
        return data, mkt, root, port

    def quote(self, asks=(), bids=()):
        return {'mid': 10.0, 'asks': [{'price': p, 'qty': n} for p, n in asks],
                'bids': [{'price': p, 'qty': n} for p, n in bids],
                'up': 11.0, 'dn': 9.0, 'at_up': False, 'at_dn': False, 'seal': 0}

    def state(self, authed=False):
        query = '?pass=%s&sig=%s' % (PID, sign(PID)) if authed else ''
        h = ST.H('/api/stocks2/state' + query)
        SK.stocks_state(h)
        self.assertEqual(ST.status(h), 200)
        return ST.body(h)['state']

    def order(self, side='buy', qty=200, price=10.02):
        h = ST.H('/api/stocks2/order')
        SK.stocks_order(h, dict(AUTH, sid=SID, side=side, qty=qty, price=price))
        self.assertEqual(ST.status(h), 200, ST.body(h))
        return ST.body(h)['oid']

    def test_first_market_is_saved_once(self):
        with _store(_data()) as (persisted, saves):
            first = self.state()
            self.assertEqual(len(saves), 1)
            self.assertEqual(first['day'], 2)
            self.assertEqual(len(first['sel']['bars']), 2)
            checkpoint = copy.deepcopy(persisted['stocks2']['market'])
            second = self.state()
            self.assertEqual(len(saves), 1)
            self.assertEqual(second['sel'], first['sel'])
            self.assertEqual(persisted['stocks2']['market'], checkpoint)

    def test_account_and_peak_are_saved_without_tick(self):
        with _store(_data()) as (persisted, saves):
            self.state()
            view = self.state(authed=True)
            self.assertEqual(len(saves), 2)
            self.assertEqual(view['me']['cash'], SK.START_CASH)
            self.assertEqual(persisted['passes'][PID]['st']['sk2_peak'], SK.START_CASH)
            self.state(authed=True)
            self.assertEqual(len(saves), 2)
            persisted['stocks2']['ports'][PID]['cash'] += 7
            self.state(authed=True)
            self.assertEqual(len(saves), 3)
            self.assertEqual(persisted['passes'][PID]['st']['sk2_peak'], SK.START_CASH + 7)
            self.state(authed=True)
            self.assertEqual(len(saves), 3)

    def test_split_buy_never_makes_available_cash_negative(self):
        data, _, _, _ = self.market()
        with _store(data) as (persisted, _), patch.object(SK, '_quote',
                side_effect=lambda *args: self.quote(asks=[(10.01, 100)])):
            oid = self.order()
            root = persisted['stocks2']
            port, o = root['ports'][PID], root['orders'][oid]
            self.assertEqual((o['filled'], port['cash'], o['frozen']), (100, 1.0, 1002.0))
            self.assertEqual((o['filled_amount'], o['commission_paid']), (1001.0, 5.0))
            self.assertEqual(SK._total(port, root['market'], root['orders'], PID), 2003.0)
            SK._exec(root['market'], root, root['orders'], o, 10.02, 100, self.quote(), {})
            self.assertEqual((o['status'], o['frozen'], port['cash']), ('已成', 0.0, 1.0))
            self.assertEqual([t['commission'] for t in port['trades']], [5.0, 0.0])
            self.assertEqual((port['fees'], o['filled_amount']), (5.0, 2003.0))

    def test_partial_order_keeps_cumulative_fees_after_json_restart(self):
        data, _, _, _ = self.market()
        with _store(data) as (persisted, _), patch.object(SK, '_quote',
                side_effect=lambda *args: self.quote(asks=[(10.01, 100)])):
            oid = self.order()
            restarted = json.loads(json.dumps(persisted))
        root = restarted['stocks2']
        port, o = root['ports'][PID], root['orders'][oid]
        port['trades'] = []
        self.assertFalse(SK._migrate_order_fees(root))
        SK._exec(root['market'], root, root['orders'], o, 10.02, 100, self.quote(), {})
        self.assertEqual((port['cash'], port['fees'], o['commission_paid']), (1.0, 5.0, 5.0))
        self.assertEqual(port['trades'][0]['commission'], 0.0)

    def test_partial_cancel_refunds_only_remaining_freeze(self):
        data, _, _, _ = self.market()
        with _store(data) as (persisted, _), patch.object(SK, '_quote',
                side_effect=lambda *args: self.quote(asks=[(10.01, 100)])):
            oid = self.order()
            h = ST.H('/api/stocks2/cancel')
            SK.stocks_cancel(h, dict(AUTH, oid=oid))
            self.assertEqual(ST.status(h), 200)
            root = persisted['stocks2']
            port, o = root['ports'][PID], root['orders'][oid]
            self.assertEqual((port['cash'], port['fees'], o['frozen']), (1003.0, 5.0, 0.0))
            self.assertEqual((o['status'], port['positions'][SID]['qty']), ('已撤', 100))
            SK.stocks_cancel(h, dict(AUTH, oid=oid))
            self.assertEqual(ST.status(h), 400)
            self.assertEqual(persisted['stocks2']['ports'][PID]['cash'], 1003.0)

    def test_commission_above_minimum_uses_total_filled_amount(self):
        data, mkt, root, port = self.market(cash=100225.05)
        with _store(data) as (persisted, _), patch.object(SK, '_quote',
                side_effect=lambda *args: self.quote(asks=[(10.00, 3333), (10.01, 3333), (10.02, 3334)])):
            oid = self.order(qty=10000)
            root = persisted['stocks2']
            port, o = root['ports'][PID], root['orders'][oid]
            self.assertEqual(o['filled_amount'], 100100.01)
            self.assertEqual(o['commission_paid'], 25.03)
            self.assertEqual(port['fees'], 25.03)
            self.assertAlmostEqual(sum(t['commission'] for t in port['trades']), 25.03)
            self.assertEqual(port['cash'], 100.01)
            self.assertEqual(o['frozen'], 0.0)

    def test_split_sell_charges_one_minimum_and_keeps_t_plus_one(self):
        data, _, root, port = self.market()
        port['positions'][SID] = {'qty': 200, 'avail': 200, 'cost': 9.0}
        with _store(data) as (persisted, _), patch.object(SK, '_quote',
                side_effect=lambda *args: self.quote(bids=[(10.02, 100), (10.01, 100)])):
            oid = self.order(side='sell', price=10.0)
            root = persisted['stocks2']
            port, o = root['ports'][PID], root['orders'][oid]
            self.assertEqual((o['status'], o['commission_paid']), ('已成', 5.0))
            self.assertEqual(port['fees'], 6.0)
            self.assertEqual((port['cash'], port['frozen_cash']), (2009.0, 1997.0))
            self.assertNotIn(SID, port['positions'])
            SK._settle(root['market'], root, root['orders'])
            self.assertEqual((port['cash'], port['frozen_cash']), (4006.0, 0.0))

    def legacy(self, complete=True, side='buy'):
        data, mkt, root, port = self.market(cash=-1.5)
        order = {'oid': 'legacy', 'uid': PID, 'sid': SID, 'name': 'Legacy',
                 'side': side, 'price': 10.02, 'qty': 200, 'filled': 100,
                 'frozen': 1004.5 if side == 'buy' else 0.0,
                 'status': '部成', 'day': mkt['day'], 'ts': NOW, 'cost': 9.0}
        root['orders'][order['oid']] = order
        port['positions'][SID] = {'qty': 100, 'avail': 0, 'cost': 10.06}
        port['trades'] = [{'oid': 'legacy', 'qty': 100 if complete else 50,
                           'amount': 1001.0 if complete else 500.5, 'commission': 5.0}]
        port['fees'] = 5.0
        return data

    def test_legacy_partial_order_recovers_cumulative_fees(self):
        with _store(self.legacy()) as (persisted, saves):
            self.state()
            root = persisted['stocks2']
            port, o = root['ports'][PID], root['orders']['legacy']
            self.assertEqual(len(saves), 1)
            self.assertEqual((o['filled_amount'], o['commission_paid']), (1001.0, 5.0))
            self.assertEqual((port['cash'], o['frozen']), (1.0, 1002.0))
            self.state()
            self.assertEqual(len(saves), 1)
            SK._exec(root['market'], root, root['orders'], o, 10.02, 100, self.quote(), {})
            self.assertEqual((port['cash'], port['fees'], o['commission_paid']), (1.0, 5.0, 5.0))

    def test_legacy_overcharged_fees_are_not_charged_again(self):
        data = self.legacy()
        root = data['stocks2']
        port = root['ports'][PID]
        port['cash'] = 1000.0
        port['fees'] = 10.0
        port['trades'] = [{'oid': 'legacy', 'qty': 50, 'amount': 500.5, 'commission': 5.0},
                          {'oid': 'legacy', 'qty': 50, 'amount': 500.5, 'commission': 5.0}]
        SK._migrate_order_fees(root)
        o = root['orders']['legacy']
        SK._exec(root['market'], root, root['orders'], o, 10.02, 100, self.quote(), {})
        self.assertEqual((o['commission_paid'], port['fees']), (10.0, 10.0))
        self.assertEqual(port['trades'][-1]['commission'], 0.0)

    def test_truncated_legacy_history_cancels_remainder_and_returns_funds(self):
        with _store(self.legacy(complete=False)) as (persisted, saves):
            self.state()
            root = persisted['stocks2']
            port, o = root['ports'][PID], root['orders']['legacy']
            self.assertEqual((o['status'], o['frozen'], port['cash']), ('已撤', 0.0, 1003.0))
            self.assertEqual(port['positions'][SID]['qty'], 100)
            self.assertIn('历史交割记录不全', o['note'])
            self.state()
            self.assertEqual(len(saves), 1)

    def test_truncated_legacy_sell_returns_unfilled_shares(self):
        data = self.legacy(complete=False, side='sell')
        root = data['stocks2']
        self.assertTrue(SK._migrate_order_fees(root))
        self.assertEqual(root['orders']['legacy']['status'], '已撤')
        self.assertEqual(root['ports'][PID]['positions'][SID]['avail'], 100)

    def test_cancel_truncated_legacy_buy_saves_refund_once(self):
        with _store(self.legacy(complete=False)) as (persisted, saves):
            h = ST.H('/api/stocks2/cancel')
            SK.stocks_cancel(h, dict(AUTH, oid='legacy'))
            self.assertEqual(ST.status(h), 200, ST.body(h))
            self.assertEqual(len(saves), 1)
            root = persisted['stocks2']
            port, o = root['ports'][PID], root['orders']['legacy']
            self.assertEqual((o['status'], o['frozen'], port['cash']), ('已撤', 0.0, 1003.0))
            self.assertEqual((port['fees'], port['positions'][SID]['qty']), (5.0, 100))
            self.assertEqual(ST.body(h)['state']['me']['cash'], 1003.0)
            checkpoint = copy.deepcopy(persisted)
            SK.stocks_cancel(h, dict(AUTH, oid='legacy'))
            self.assertEqual(ST.status(h), 400)
            self.assertEqual(len(saves), 1)
            self.assertEqual(persisted, checkpoint)

    def test_cancel_truncated_legacy_sell_saves_unfreeze_once(self):
        data = self.legacy(complete=False, side='sell')
        port = data['stocks2']['ports'][PID]
        port.update(cash=1000.0, frozen_cash=990.5, fees=10.5, realized=101.0)
        port['positions'][SID]['cost'] = 9.0
        with _store(data) as (persisted, saves):
            h = ST.H('/api/stocks2/cancel')
            SK.stocks_cancel(h, dict(AUTH, oid='legacy'))
            self.assertEqual(ST.status(h), 200, ST.body(h))
            self.assertEqual(len(saves), 1)
            root = persisted['stocks2']
            port, o = root['ports'][PID], root['orders']['legacy']
            self.assertEqual((o['status'], o['frozen']), ('已撤', 0.0))
            self.assertEqual(port['positions'][SID], {'qty': 100, 'avail': 100, 'cost': 9.0})
            self.assertEqual((port['cash'], port['frozen_cash'], port['fees'], port['realized']),
                             (1000.0, 990.5, 10.5, 101.0))
            self.assertEqual(ST.body(h)['state']['me']['holdings'][0]['avail'], 100)
            checkpoint = copy.deepcopy(persisted)
            SK.stocks_cancel(h, dict(AUTH, oid='legacy'))
            self.assertEqual(ST.status(h), 400)
            self.assertEqual(len(saves), 1)
            self.assertEqual(persisted, checkpoint)

    def test_daily_dragon_is_empty_then_counts_only_new_day(self):
        data, _, _, _ = self.market(cash=10000.0)
        with _store(data) as (persisted, _), patch.object(SK, '_quote',
                side_effect=lambda *args: self.quote(asks=[(10.01, 200)])):
            self.order()
            root = persisted['stocks2']
            mkt = root['market']
            self.assertEqual(root['dragon_acc'][PID], 2002.0)
            day = mkt['day']
            SK._settle(mkt, root, root['orders'])
            view = SK.stocks_view(persisted, PID, SID)
            self.assertEqual(view['dragon'], {'day': day + 1, 'rows': []})
            oid = 'new-day'
            o = dict(root['orders'][next(iter(root['orders']))], oid=oid,
                     qty=100, filled=0, filled_amount=0.0, commission_paid=0.0,
                     frozen=1007.0, status='已报', day=mkt['day'])
            root['orders'][oid] = o
            SK._freeze(root, o)
            SK._exec(mkt, root, root['orders'], o, 10.02, 100, self.quote(), {})
            self.assertEqual(root['dragon_acc'], {PID: 1002.0})
            self.assertEqual(SK.stocks_view(persisted, PID, SID)['dragon']['rows'][0]['amount'], 1002.0)


if __name__ == '__main__':
    unittest.main()
