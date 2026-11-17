# -*- coding: utf-8 -*-
"""农场经济模拟；行为和外部收入均为合成假设，不代表线上实测。

用法：python tools/econ_sim.py --days 28 --agents 15 --seed 20261115
"""
import argparse
import datetime
import json
import math
import os
import random
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from gq.games import farm_core as farm
from gq.points import curve_award

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

KINDS = ('farmer', 'casual', 'thief', 'absentee', 'newbie', 'whale', 'minimal')
# 外部名义收入和消费是人工假设，不是历史数据
OTHER_NOMINAL = {'farmer': 20, 'casual': 12, 'thief': 20, 'absentee': 10,
                 'newbie': 10, 'whale': 120, 'minimal': 5}


def make_agents(count):
    if count < 15:
        raise ValueError('至少 15 个 agent 才能覆盖七种角色及三种新手')
    kinds = list(KINDS) * 2 + ['newbie']
    kinds.extend(KINDS[i % len(KINDS)] for i in range(count - len(kinds)))
    newbies = 0
    agents = []
    for index, kind in enumerate(kinds):
        initial = 1000
        if kind == 'newbie':
            initial = (180, 0, 20)[newbies % 3]
            newbies += 1
        agents.append({'pid': str(index), 'kind': kind, 'initial': initial})
    return agents


def _locked(data, pid=None):
    plots = data['farm'].get('plots', {})
    groups = [plots.get(pid, [])] if pid is not None else plots.values()
    return sum(plot['Cost'] for group in groups for plot in group if plot['Crop'] is not None)


def _gini(values):
    values = sorted(values)
    total = sum(values)
    return (sum((2 * i - len(values) - 1) * value for i, value in enumerate(values, 1)) /
            (len(values) * total)) if total else None


def make_schedules(agents, days, seed, farm_activity):
    # 独立抽样活跃率，避免改变其他行为的随机序列
    other_rng = random.Random('%s:other' % seed)
    farm_rng = random.Random('%s:farm' % seed)
    activity_rng = random.Random('%s:activity' % seed)
    schedules = {}
    for day_index in range(days):
        for agent in agents:
            pid, kind = agent['pid'], agent['kind']
            active = kind != 'minimal' and (kind != 'casual' or farm_rng.random() < .7) \
                     and (kind != 'absentee' or day_index % 3 == 0)
            schedules[day_index, pid] = {
                'other_hour': other_rng.randrange(8, 13),
                'active': active and activity_rng.random() < farm_activity,
                'farm_hour': farm_rng.randrange(12, 22),
                'steal_hour': farm_rng.randrange(12, 22),
            }
    return schedules


def simulate(cfg, agents, days, seed, with_farm=True, with_steal=True,
             farm_activity=1.0, income_scale=1.0, spend_scale=1.0):
    schedules = make_schedules(agents, days, seed, farm_activity)
    data = {'passes': {a['pid']: {'pts': a['initial'], 'st': {}} for a in agents}, 'farm': {}}
    total_issued = sink = 0
    daily_totals = []
    counts = {'harvest': 0, 'steal': 0, 'plant': 0}
    per_player = {a['pid']: {'OtherIssued': 0, 'Sink': 0} for a in agents}
    start = int(time.mktime((2026, 1, 1, 0, 0, 0, 0, 0, -1)))
    for day_index in range(days):
        issued_today = sink_today = 0
        # 每个模拟日为连续 24 小时，结算日以事件时刻的服务器本地日期为准
        day_rows = {}
        for hour in range(24):
            now = start + (day_index * 24 + hour) * 3600
            day = time.strftime('%Y-%m-%d', time.localtime(now))
            row = day_rows.setdefault(day, {'Day': day, 'Issued': 0, 'Sink': 0})
            for agent in agents:
                pid, kind = agent['pid'], agent['kind']
                schedule = schedules[day_index, pid]
                if schedule['other_hour'] != hour or (kind == 'minimal' and day_index != 0):
                    continue
                rec = data['passes'][pid]
                other = curve_award(rec, int(OTHER_NOMINAL[kind] * income_scale), day)
                rec['pts'] += other
                total_issued += other
                issued_today += other
                row['Issued'] += other
                per_player[pid]['OtherIssued'] += other
                if kind == 'whale':
                    # 固定名义消费，保证配对组消费计划相同；余额不足时仅消费余额
                    spent = min(rec['pts'], int((OTHER_NOMINAL[kind] // 2) * spend_scale))
                    rec['pts'] -= spent
                    sink += spent
                    sink_today += spent
                    row['Sink'] += spent
                    per_player[pid]['Sink'] += spent
            if not with_farm:
                row['Locked'] = 0
                continue
            for agent in agents:
                pid, kind = agent['pid'], agent['kind']
                schedule = schedules[day_index, pid]
                if not schedule['active'] or schedule['farm_hour'] != hour:
                    continue
                plots = farm.plots_for(data, pid, cfg['Plots'])
                harvested = farm.harvest(data, pid, list(range(len(plots))), now, day, cfg)
                counts['harvest'] += len(harvested)
                issued = sum(item['Profit'] for item in harvested)
                total_issued += issued
                issued_today += issued
                row['Issued'] += issued
                desired = 2 if kind == 'casual' else 4 if kind == 'thief' else cfg['Plots']
                planted = farm.plant(data, pid, list(range(desired)), now, day, cfg)
                counts['plant'] += len(planted)
            if with_steal:
                for agent in agents:
                    pid = agent['pid']
                    schedule = schedules[day_index, pid]
                    if agent['kind'] != 'thief' or not schedule['active'] or schedule['steal_hour'] != hour:
                        continue
                    for victim in agents:
                        target = victim['pid']
                        if target == pid or target not in data['farm'].get('plots', {}):
                            continue
                        for index, plot in enumerate(data['farm']['plots'][target]):
                            if farm.stage(plot, now) != 'stealable' or plot['Stolen'] or not plot['StealLimit']:
                                continue
                            daily = data['farm'].get('daily', {}).get(pid, {})
                            steals = daily['Steals'] if daily.get('Day') == day else 0
                            nominal = daily['Nominal'] if daily.get('Day') == day else 0
                            if steals >= cfg['Steal']['DailyCount'] or nominal >= cfg['Steal']['DailyPoints']:
                                break
                            old_version = plot['Version']
                            stolen = farm.steal(data, pid, target, index, now, day, cfg)
                            assert plot['Version'] == old_version + 1 and plot['Stolen'] == stolen['Nominal']
                            counts['steal'] += 1
                            issued_today += stolen['Gain']
                            total_issued += stolen['Gain']
                            row['Issued'] += stolen['Gain']
            row['Locked'] = _locked(data)
            assert all(r['pts'] >= 0 for r in data['passes'].values())
        assert sum(row['Issued'] for row in day_rows.values()) == issued_today
        assert sum(row['Sink'] for row in day_rows.values()) == sink_today
        for row in day_rows.values():
            if daily_totals and daily_totals[-1]['Day'] == row['Day']:
                daily_totals[-1]['Issued'] += row['Issued']
                daily_totals[-1]['Sink'] += row['Sink']
                daily_totals[-1]['Locked'] = row['Locked']
            else:
                daily_totals.append(row)
    farm_rows = data['farm'].get('economyDays', {})
    crop = cfg['Crops']['radish']
    for day, rows in farm_rows.items():
        calendar_day = datetime.date.fromisoformat(day)
        next_day = calendar_day + datetime.timedelta(days=1)
        local_midnight = time.mktime(calendar_day.timetuple())
        next_midnight = time.mktime(next_day.timetuple())
        cycles = math.ceil((next_midnight - local_midnight) / crop['Grow'])
        daily_harvest_limit = cycles * cfg['Plots'] * (crop['Sell'] - crop['Cost'])
        for row in rows.values():
            assert row.get('HarvestNominal', 0) <= daily_harvest_limit, (day, row)
            assert row.get('StealNominal', 0) <= cfg['Steal']['DailyPoints'], (day, row)
            assert row.get('StealCount', 0) <= cfg['Steal']['DailyCount'], (day, row)
    locked = _locked(data)
    assert sum(r['pts'] for r in data['passes'].values()) + locked == sum(a['initial'] for a in agents) + total_issued - sink
    planted_nominal = counts['plant'] * (crop['Sell'] - crop['Cost'])
    pending_nominal = sum(plot['Sell'] - plot['Cost'] - plot['Stolen']
                          for plots in data['farm'].get('plots', {}).values()
                          for plot in plots if plot['Crop'] is not None)
    settled_nominal = sum(row.get('HarvestNominal', 0) + row.get('StealNominal', 0)
                          for rows in farm_rows.values() for row in rows.values())
    assert planted_nominal == pending_nominal + settled_nominal
    for row in daily_totals:
        metrics = farm_rows.get(row['Day'], {})
        row['NetSupply'] = row['Issued'] - row['Sink']
        row['FarmIssued'] = sum(r.get('HarvestActual', 0) + r.get('StealActual', 0) for r in metrics.values())
        row['HarvestNominal'] = sum(r.get('HarvestNominal', 0) for r in metrics.values())
        row['StealNominal'] = sum(r.get('StealNominal', 0) for r in metrics.values())
        row['LostNominal'] = sum(r.get('LostNominal', 0) for r in metrics.values())
        row['HarvestCount'] = sum(r.get('HarvestCount', 0) for r in metrics.values())
        row['StealCount'] = sum(r.get('StealCount', 0) for r in metrics.values())
    return {'data': data, 'issued': total_issued, 'sink': sink, 'days': daily_totals,
            'counts': counts, 'per_player': per_player}


def report(cfg, agents, days, seed, farm_activity=1.0, income_scale=1.0, spend_scale=1.0):
    scenario = {'farm_activity': farm_activity, 'income_scale': income_scale, 'spend_scale': spend_scale}
    baseline = simulate(cfg, agents, days, seed, False, **scenario)
    result = simulate(cfg, agents, days, seed, True, **scenario)
    no_steal = simulate(cfg, agents, days, seed, True, False, **scenario)
    by_pid = {a['pid']: {'HarvestActual': 0, 'StealActual': 0, 'HarvestNominal': 0,
                         'StealNominal': 0, 'LostNominal': 0, 'HarvestCount': 0,
                         'StealCount': 0} for a in agents}
    for rows in result['data']['farm'].get('economyDays', {}).values():
        for pid, row in rows.items():
            for key in by_pid[pid]:
                by_pid[pid][key] += row.get(key, 0)
    incomes = sorted((r['HarvestActual'] + r['StealActual'] for r in by_pid.values()), reverse=True)
    farm_income = sum(incomes)
    balances = [result['data']['passes'][a['pid']]['pts'] for a in agents]
    wealth = [result['data']['passes'][a['pid']]['pts'] + _locked(result['data'], a['pid']) for a in agents]
    baseline_balances = [baseline['data']['passes'][a['pid']]['pts'] for a in agents]
    baseline_wealth = [baseline['data']['passes'][a['pid']]['pts'] + _locked(baseline['data'], a['pid'])
                       for a in agents]
    top = sum(incomes[:math.ceil(len(agents) * .1)]) / farm_income if farm_income else None
    share = farm_income / result['issued'] if result['issued'] else None
    base_net = baseline['issued'] - baseline['sink']
    net = result['issued'] - result['sink']
    change = (net - base_net) / base_net if base_net > 0 else None
    gates = {'FarmShare': (share, .25), 'Top10Share': (top, .40), 'NetSupplyGrowth': (change, .15)}
    passed = all(value is not None and value <= threshold for value, threshold in gates.values())
    no_steal_farm = sum(row['FarmIssued'] for row in no_steal['days'])
    base_by_day = {row['Day']: row for row in baseline['days']}
    daily = []
    for row in result['days']:
        base = base_by_day[row['Day']]
        daily.append({**row, 'BaselineIssued': base['Issued'], 'BaselineSink': base['Sink'],
                      'BaselineNetSupply': base['NetSupply'],
                      'NetSupplyDifference': row['NetSupply'] - base['NetSupply']})
    participants = len({pid for rows in result['data']['farm'].get('economyDays', {}).values()
                        for pid, row in rows.items() if row.get('PlantCount', 0)})
    output = {'Assumptions': {'Scenario': scenario, 'OtherDailyNominal': OTHER_NOMINAL,
                               'OtherTimes': '每日8至12点均匀随机，仅首访者只在第1天获得外部收入',
                               'WhaleSpend': '每天消费60乘消费倍数，不足时消费余额',
                               'FarmTimes': '逐小时推进；每人每日12至21点各随机一次访问和偷菜，休闲70%，缺席者每三天一次',
                               'Initial': '普通1000，新手180/0/20；人工假设，不是线上数据',
                               'Calendar': '从2026-01-01当地零点起按连续小时推进，结算日使用服务端本地日期'},
              'Days': days, 'Agents': len(agents), 'Seed': seed, 'BaselineIssued': baseline['issued'],
              'BaselineNetSupply': base_net, 'FarmIssued': farm_income,
              'AllIssued': result['issued'], 'NetSupply': net, 'NetSupplyDifference': net - base_net,
              'Sinks': result['sink'], 'Locked': _locked(result['data']),
              'NoStealTotalIssued': no_steal['issued'], 'NoStealFarmIssued': no_steal_farm,
              'Counts': result['counts'], 'BalanceGini': _gini(balances), 'WealthGini': _gini(wealth),
              'BaselineBalanceGini': _gini(baseline_balances), 'BaselineWealthGini': _gini(baseline_wealth),
              'Participants': participants,
              'ParticipationRate': participants / len(agents),
              'Gates': {k: {'Value': v, 'Limit': limit, 'Pass': v is not None and v <= limit}
                        for k, (v, limit) in gates.items()},
              'Players': [{'Pid': a['pid'], 'Kind': a['kind'], 'Balance': result['data']['passes'][a['pid']]['pts'],
                           'Locked': _locked(result['data'], a['pid']), **result['per_player'][a['pid']],
                           **by_pid[a['pid']]} for a in agents],
              'Daily': daily, 'Pass': passed}
    return output


def main():
    ap = argparse.ArgumentParser(description='农场 28 天经济模拟（合成行为）')
    ap.add_argument('--days', type=int, default=28)
    ap.add_argument('--agents', type=int, default=15)
    ap.add_argument('--seed', type=int, default=20261115)
    ap.add_argument('--sell', type=int, help='仅模拟时覆盖名义售价，不修改配置')
    ap.add_argument('--grow-hours', type=int, help='仅模拟时覆盖生长小时数，不修改配置')
    ap.add_argument('--ratio', type=float, help='仅模拟时覆盖可偷比例，不修改配置')
    ap.add_argument('--farm-activity', type=float, default=1.0, help='农场访问概率倍数，0–1')
    ap.add_argument('--income-scale', type=float, default=1.0, help='外部名义收入倍数')
    ap.add_argument('--spend-scale', type=float, default=1.0, help='外部消费倍数')
    args = ap.parse_args()
    if args.days <= 0:
        ap.error('--days 必须大于 0')
    if not 0 <= args.farm_activity <= 1 or not math.isfinite(args.income_scale) or not math.isfinite(args.spend_scale) or args.income_scale < 0 or args.spend_scale < 0:
        ap.error('活动率须在 0–1，收入及消费倍数须为非负有限数')
    with open(os.path.join(ROOT, 'data', 'economy.json'), encoding='utf-8') as f:
        config = json.load(f)
    crop = config['farm']['Crops']['radish']
    if args.sell is not None:
        crop['Sell'] = args.sell
    if args.grow_hours is not None:
        crop['Grow'] = args.grow_hours * 3600
    if args.ratio is not None:
        config['farm']['Steal']['Ratio'] = args.ratio
    errors = farm.validate_config(config)
    if errors:
        ap.error('; '.join(errors))
    result = report(config['farm'], make_agents(args.agents), args.days, args.seed,
                    args.farm_activity, args.income_scale, args.spend_scale)
    result['FarmConfig'] = config['farm']
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['Pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
