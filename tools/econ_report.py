# -*- coding: utf-8 -*-
"""按日期查看全站积分账目；覆盖未核实和缺少对照时不判质量门通过。"""
import argparse
import datetime
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from gq.store import load_state


def report(data, start, end):
    start_date = datetime.date.fromisoformat(start)
    end_date = datetime.date.fromisoformat(end)
    if end_date < start_date:
        raise ValueError('结束日期不能早于开始日期')
    ledger = data.get('economyLedger')
    result = {'Start': start, 'End': end, 'Coverage': 'Unverified', 'StartedAt': None,
              'Issued': None, 'Recovered': None, 'FarmIssued': None,
              'FarmShare': None, 'FarmShareLimit': 0.25,
              'NetSupplyGrowth': None, 'Top10Share': None, 'Pass': False,
              'Reasons': ['账目覆盖范围尚未核实，不能判定质量门通过',
                          '缺少同期无农场对照，无法计算净供应增幅',
                          '真实玩家统计口径尚未确定，无法计算收入集中度']}
    if not ledger:
        result['Reasons'].append('没有全站经济账目')
        return result
    result['StartedAt'] = ledger['StartedAt']
    started_day = time.strftime('%Y-%m-%d', time.localtime(ledger['StartedAt']))
    if start <= started_day:
        result['Reasons'].append('所选区间包含账目启用前或启用当天的不完整数据')
    if (end_date - start_date).days + 1 != 28:
        result['Reasons'].append('所选区间不是质量门要求的 28 天')
    issued = recovered = farm_issued = 0
    for day, sources in ledger['Days'].items():
        if start <= day <= end:
            for source, row in sources.items():
                issued += row.get('Issued', 0)
                recovered += row.get('Recovered', 0) - row.get('Refunded', 0)
                if source == 'farm':
                    farm_issued += row.get('Issued', 0)
    result['Issued'] = round(issued, 2)
    result['Recovered'] = round(recovered, 2)
    result['FarmIssued'] = round(farm_issued, 2)
    if issued > 0:
        result['FarmShare'] = farm_issued / issued
    else:
        result['Reasons'].append('所选区间没有可用的发分总额')
    return result


def main():
    parser = argparse.ArgumentParser(description='查看全站经济账目和农场质量门状态')
    parser.add_argument('--start', required=True, help='开始日期 YYYY-MM-DD')
    parser.add_argument('--end', required=True, help='结束日期 YYYY-MM-DD')
    args = parser.parse_args()
    print(json.dumps(report(load_state(), args.start, args.end), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
