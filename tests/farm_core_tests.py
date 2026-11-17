#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""农场纯规则与经济口径回归，不访问生产状态。"""
import copy
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from gq.games import farm_core as farm
from gq.points import curve_award
from tools.econ_sim import make_agents, simulate

with open(os.path.join(ROOT, 'data', 'economy.json'), encoding='utf-8') as f:
    CONFIG = json.load(f)


class FarmCoreTests(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(CONFIG['farm'])
        self.data = {'passes': {'owner': {'pts': 480, 'st': {}},
                                'thief': {'pts': 0, 'st': {}},
                                'other': {'pts': 0, 'st': {}}}, 'farm': {}}
        self.day = '2026-01-01'

    def test_config(self):
        self.assertEqual(farm.validate_config(CONFIG), [])
        bad = copy.deepcopy(CONFIG)
        bad['farm']['Crops']['radish']['Grow'] = 3600
        self.assertTrue(farm.validate_config(bad))
        bad = copy.deepcopy(CONFIG)
        bad['farm']['Steal']['Ratio'] = .5
        self.assertTrue(farm.validate_config(bad))

    def test_decimal_steal_limit(self):
        config = copy.deepcopy(CONFIG)
        config['farm']['Crops']['radish']['Cost'] = 70
        config['farm']['Steal']['Ratio'] = 0.29
        self.assertEqual(farm.validate_config(config), [])
        farm.plant(self.data, 'owner', [0], 0, self.day, config['farm'])
        self.assertEqual(self.data['farm']['plots']['owner'][0]['StealLimit'], 29)
        config['farm']['Crops']['radish']['Cost'] = 72
        self.assertTrue(farm.validate_config(config))

    def test_curve_business_day(self):
        rec = {}
        self.assertEqual(curve_award(rec, 750, '2026-01-01'), 490)
        self.assertEqual(curve_award(rec, 20, '2026-01-01'), 1)
        self.assertEqual(curve_award(rec, 20, '2026-01-02'), 20)

    def test_maturity_and_partial_steal(self):
        farm.plant(self.data, 'owner', [0, 1], 1000, self.day, self.cfg)
        plots = self.data['farm']['plots']['owner']
        self.assertEqual(farm.stage(plots[0], 1000 + 86400 - 1), 'growing')
        self.assertEqual(farm.stage(plots[0], 1000 + 86400), 'mature')
        self.assertEqual(farm.stage(plots[0], 1000 + 172800), 'stealable')
        first = farm.steal(self.data, 'thief', 'owner', 0, 1000 + 172800, '2026-01-03', self.cfg)
        second = farm.steal(self.data, 'thief', 'owner', 1, 1000 + 172800, '2026-01-03', self.cfg)
        self.assertEqual((first['Nominal'], second['Nominal']), (20, 10))
        with self.assertRaises(ValueError):
            farm.steal(self.data, 'other', 'owner', 1, 1000 + 172800, '2026-01-03', self.cfg)
        rows = farm.harvest(self.data, 'owner', [0, 1], 1000 + 172800, '2026-01-03', self.cfg)
        self.assertEqual([r['Gain'] for r in rows], [80, 90])
        self.assertEqual(self.data['passes']['owner']['pts'], 490)
        self.assertEqual(self.data['passes']['thief']['pts'], 30)
        self.assertEqual(self.data['passes']['owner']['st']['farm_lost'], 30)

    def test_frozen_pricing_and_redeem(self):
        farm.plant(self.data, 'owner', [0], 0, self.day, self.cfg)
        self.cfg['Crops']['radish']['Cost'] = 50
        self.cfg['Steal']['Ratio'] = .5
        farm.steal(self.data, 'thief', 'owner', 0, 172800, '2026-01-03', self.cfg)
        self.assertEqual(self.data['farm']['plots']['owner'][0]['Stolen'], 20)
        self.cfg['Mode'] = 'drain'
        self.assertEqual(farm.redeem(self.data, 'owner', [0], 172800, '2026-01-03', self.cfg)[0]['Cost'], 80)
        self.assertEqual(farm.redeem(self.data, 'owner', [0], 172800, '2026-01-03', self.cfg), [])
        self.assertEqual(self.data['passes']['owner']['pts'], 480)

    def test_batch_matches_individual_at_curve_tail(self):
        farm.plant(self.data, 'owner', [0, 1, 2, 3, 4, 5], 0, self.day, self.cfg)
        self.data['passes']['owner']['earn_day'] = '2026-01-02'
        self.data['passes']['owner']['earn_nominal'] = 750
        copy_data = copy.deepcopy(self.data)
        batch = farm.harvest(self.data, 'owner', range(6), 86400, '2026-01-02', self.cfg)
        single = []
        for i in range(6):
            single += farm.harvest(copy_data, 'owner', [i], 86400, '2026-01-02', self.cfg)
        self.assertEqual(batch, single)
        self.assertEqual(sum(row['Profit'] for row in batch), 6)

    def test_simulation_deterministic_and_balanced(self):
        agents = make_agents(15)
        a = simulate(self.cfg, agents, 28, 20261115)
        b = simulate(self.cfg, agents, 28, 20261115)
        self.assertEqual(a, b)
        self.assertGreater(a['counts']['steal'], 0)
        self.assertEqual(len(a['days']), 28)


if __name__ == '__main__':
    unittest.main()
