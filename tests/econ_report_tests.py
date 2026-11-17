# -*- coding: utf-8 -*-
"""全站经济报告不能把缺失账目或对照误判为通过。"""
import datetime
import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.econ_report import report


class EconomyReportTests(unittest.TestCase):
    def test_missing_ledger_is_not_a_pass(self):
        result = report({}, '2026-01-01', '2026-01-28')
        self.assertFalse(result['Pass'])
        self.assertIsNone(result['FarmShare'])
        self.assertIsNone(result['Issued'])

    def test_aggregates_observed_flows_without_claiming_coverage(self):
        started = int(time.mktime(datetime.datetime(2026, 1, 1, 12).timetuple()))
        data = {'economyLedger': {'Version': 1, 'StartedAt': started, 'Coverage': 'Unverified', 'Days': {
            '2026-01-01': {'rewards': {'Issued': 1000}},
            '2026-01-02': {'farm': {'Issued': 20, 'Frozen': 80, 'Released': 80},
                           'rewards': {'Issued': 80},
                           'gacha': {'Recovered': 50, 'Refunded': 10}},
            '2026-02-01': {'farm': {'Issued': 500}},
        }}}
        result = report(data, '2026-01-02', '2026-01-29')
        self.assertEqual((result['Issued'], result['Recovered'], result['FarmIssued']), (100, 40, 20))
        self.assertAlmostEqual(result['FarmShare'], .2)
        self.assertEqual(result['Coverage'], 'Unverified')
        self.assertIsNone(result['NetSupplyGrowth'])
        self.assertFalse(result['Pass'])
        partial = report(data, '2026-01-01', '2026-01-28')
        self.assertTrue(any('不完整' in reason for reason in partial['Reasons']))

    def test_invalid_interval(self):
        with self.assertRaises(ValueError):
            report({}, '2026-01-02', '2026-01-01')


if __name__ == '__main__':
    unittest.main()
