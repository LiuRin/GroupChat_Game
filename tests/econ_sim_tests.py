#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""农场模拟的配对账目、参数和可复现性测试。"""
import copy
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.econ_sim import make_agents, make_schedules, report, simulate

with open(os.path.join(ROOT, 'data', 'economy.json'), encoding='utf-8') as f:
    CONFIG = json.load(f)['farm']


class EconomySimulationTests(unittest.TestCase):
    def test_daily_and_player_accounting(self):
        result = report(CONFIG, make_agents(15), 28, 20261115)
        self.assertEqual(sum(day['Issued'] for day in result['Daily']), result['AllIssued'])
        self.assertEqual(sum(day['BaselineIssued'] for day in result['Daily']), result['BaselineIssued'])
        self.assertEqual(sum(day['NetSupplyDifference'] for day in result['Daily']), result['NetSupplyDifference'])
        self.assertEqual(sum(day['FarmIssued'] for day in result['Daily']), result['FarmIssued'])
        self.assertEqual(sum(player['Locked'] for player in result['Players']), result['Locked'])
        self.assertEqual(result['Daily'][-1]['Locked'], result['Locked'])
        self.assertEqual(sum(player['Sink'] for player in result['Players']), result['Sinks'])
        self.assertEqual(sum(player['HarvestActual'] + player['StealActual']
                             for player in result['Players']), result['FarmIssued'])
        self.assertEqual(sum(player['StealNominal'] for player in result['Players']),
                         sum(player['LostNominal'] for player in result['Players']))
        self.assertEqual(result, report(CONFIG, make_agents(15), 28, 20261115))

    def test_price_override_does_not_use_default_harvest_limit(self):
        cfg = copy.deepcopy(CONFIG)
        cfg['Crops']['radish']['Sell'] = 200
        result = report(cfg, make_agents(15), 28, 20261115)
        self.assertGreater(max(day['HarvestNominal'] for day in result['Daily']), 120)
        self.assertEqual(sum(day['FarmIssued'] for day in result['Daily']), result['FarmIssued'])

    def test_only_successful_planting_counts_as_participation(self):
        agents = [{'pid': str(i), 'kind': 'farmer', 'initial': 0} for i in range(15)]
        result = report(CONFIG, agents, 1, 20261115)
        self.assertEqual(result['Counts']['plant'], 0)
        self.assertEqual(result['Participants'], 0)
        self.assertEqual(result['ParticipationRate'], 0)

    def test_wealth_gini_includes_locked_principal_and_baseline(self):
        agents = make_agents(15)
        result = report(CONFIG, agents, 28, 20261115)
        baseline = simulate(CONFIG, agents, 28, 20261115, False)

        def pairwise_gini(values):
            return sum(abs(a - b) for a in values for b in values) / (2 * len(values) * sum(values))

        balances = [player['Balance'] for player in result['Players']]
        wealth = [player['Balance'] + player['Locked'] for player in result['Players']]
        base = [baseline['data']['passes'][agent['pid']]['pts'] for agent in agents]
        self.assertAlmostEqual(result['BalanceGini'], pairwise_gini(balances))
        self.assertAlmostEqual(result['WealthGini'], pairwise_gini(wealth))
        self.assertAlmostEqual(result['BaselineBalanceGini'], pairwise_gini(base))
        self.assertAlmostEqual(result['BaselineWealthGini'], pairwise_gini(base))
        self.assertNotAlmostEqual(result['BalanceGini'], result['WealthGini'])

    def test_sensitivity_scenario(self):
        agents = make_agents(15)
        inactive = report(CONFIG, agents, 28, 20261115, farm_activity=0)
        self.assertEqual(inactive['FarmIssued'], 0)
        self.assertEqual(inactive['Counts']['plant'], 0)
        scenario = report(CONFIG, agents, 28, 20261115, farm_activity=0.5, income_scale=2, spend_scale=0)
        self.assertGreater(scenario['FarmIssued'], 0)
        self.assertEqual(scenario['Sinks'], 0)
        self.assertEqual(scenario, report(CONFIG, agents, 28, 20261115, farm_activity=0.5, income_scale=2, spend_scale=0))

    def test_activity_sampling_preserves_other_schedules(self):
        agents = make_agents(15)
        full = make_schedules(agents, 28, 20261115, 1)
        half = make_schedules(agents, 28, 20261115, .5)
        for key in full:
            self.assertFalse(half[key]['active'] and not full[key]['active'])
            for field in ('other_hour', 'farm_hour', 'steal_hour'):
                self.assertEqual(half[key][field], full[key][field])
        self.assertLess(sum(row['active'] for row in half.values()),
                        sum(row['active'] for row in full.values()))

    def test_zero_steal_caps(self):
        for field in ('DailyCount', 'DailyPoints'):
            cfg = copy.deepcopy(CONFIG)
            cfg['Steal'][field] = 0
            result = simulate(cfg, make_agents(15), 28, 20261115)
            self.assertEqual(result['counts']['steal'], 0)
            self.assertGreater(result['counts']['harvest'], 0)

    def test_undefined_farm_ratio_cannot_pass(self):
        result = report(CONFIG, make_agents(15), 1, 20261115)
        self.assertIsNone(result['Gates']['Top10Share']['Value'])
        self.assertFalse(result['Pass'])


if __name__ == '__main__':
    unittest.main()
