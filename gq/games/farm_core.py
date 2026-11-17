# -*- coding: utf-8 -*-
"""农场规则核心：操作内存状态，时间与业务日由调用方传入。"""
import math
from fractions import Fraction

from gq.points import curve_award, st_inc
from gq.economy import record as economy_record


def _steal_limit(sell, ratio):
    fraction = Fraction(str(ratio))
    return sell * fraction.numerator // fraction.denominator


def validate_config(config):
    """校验 economy.json 对象，返回错误字符串列表。"""
    errors = []
    if not isinstance(config, dict) or not isinstance(config.get('farm'), dict):
        return ['farm 配置必须是对象']
    farm = config['farm']
    if farm.get('Mode') not in ('open', 'drain'):
        errors.append('farm.Mode 必须为 open 或 drain')
    if type(farm.get('Plots')) is not int or farm['Plots'] != 6:
        errors.append('farm.Plots 必须为 6')
    logmax = farm.get('LogMax')
    if type(logmax) is not int or not 5 <= logmax <= 50:
        errors.append('farm.LogMax 必须为 5–50 的整数')
    steal = farm.get('Steal')
    if not isinstance(steal, dict):
        return errors + ['farm.Steal 必须是对象']
    ratio = steal.get('Ratio')
    ratio_ok = type(ratio) in (int, float) and 0 < ratio <= .5 and math.isfinite(ratio)
    if not ratio_ok:
        errors.append('farm.Steal.Ratio 必须大于 0 且不大于 0.5')
    for key in ('DailyCount', 'DailyPoints'):
        if type(steal.get(key)) is not int or steal[key] < 0:
            errors.append('farm.Steal.%s 必须为非负整数' % key)
    crops = farm.get('Crops')
    if not isinstance(crops, dict) or 'radish' not in crops:
        return errors + ['farm.Crops 必须包含 radish']
    for crop_id, crop in crops.items():
        if not isinstance(crop, dict):
            errors.append('farm.Crops.%s 必须是对象' % crop_id)
            continue
        for key in ('Name', 'Emoji'):
            if not isinstance(crop.get(key), str) or not crop[key].strip():
                errors.append('farm.Crops.%s.%s 不能为空' % (crop_id, key))
        for key, minimum in (('Cost', 1), ('Sell', 1), ('Grow', 86400), ('Owner', 3600)):
            if type(crop.get(key)) is not int or crop[key] < minimum:
                errors.append('farm.Crops.%s.%s 必须为不小于 %d 的整数' % (crop_id, key, minimum))
        cost, sell = crop.get('Cost'), crop.get('Sell')
        if type(cost) is int and type(sell) is int:
            if sell <= cost:
                errors.append('farm.Crops.%s 的售价必须大于成本' % crop_id)
            elif ratio_ok:
                try:
                    float(sell)
                except OverflowError:
                    errors.append('farm.Crops.%s 售价过大' % crop_id)
                else:
                    if _steal_limit(sell, ratio) > sell - cost:
                        errors.append('farm.Crops.%s 可偷金额不能超过利润' % crop_id)
    return errors


def empty_plots(count=6):
    return [{'Version': 0, 'Crop': None} for _ in range(count)]


def stage(plot, now):
    if plot['Crop'] is None:
        return 'empty'
    if now < plot['MatureAt']:
        return 'growing'
    return 'mature' if now < plot['OwnerUntil'] else 'stealable'


def plots_for(data, pid, count=6):
    return data.setdefault('farm', {}).setdefault('plots', {}).setdefault(pid, empty_plots(count))


def _daily(data, pid, day):
    daily = data.setdefault('farm', {}).setdefault('daily', {})
    if pid not in daily or daily[pid]['Day'] != day:
        daily[pid] = {'Day': day, 'Steals': 0, 'Nominal': 0}
    return daily[pid]


def _metrics(data, pid, day):
    days = data.setdefault('farm', {}).setdefault('economyDays', {})
    return days.setdefault(day, {}).setdefault(pid, {})


def _add_metrics(data, pid, day, **values):
    row = _metrics(data, pid, day)
    for key, value in values.items():
        row[key] = row.get(key, 0) + value


def _log(data, pid, cfg, row):
    log = data.setdefault('farm', {}).setdefault('logs', {}).setdefault(pid, [])
    log.append(row)
    del log[:-cfg['LogMax']]


def plant(data, pid, indexes, now, day, cfg):
    """按升序种指定空地，余额不足时结束；返回逐块明细。"""
    if cfg['Mode'] != 'open':
        raise ValueError('农场已停止种植')
    plots = plots_for(data, pid, cfg['Plots'])
    rec = data['passes'][pid]
    crop = cfg['Crops']['radish']
    result = []
    for index in sorted(set(indexes)):
        old = plots[index]
        if old['Crop'] is not None:
            continue
        if rec['pts'] < crop['Cost']:
            break
        rec['pts'] -= crop['Cost']
        economy_record(data, 'farm', day, at=now, Frozen=crop['Cost'])
        plot = {'Version': old['Version'] + 1, 'Crop': 'radish', 'Name': crop['Name'],
                'Emoji': crop['Emoji'], 'PlantedAt': now, 'MatureAt': now + crop['Grow'],
                'OwnerUntil': now + crop['Grow'] + crop['Owner'], 'Cost': crop['Cost'],
                'Sell': crop['Sell'], 'StealLimit': min(_steal_limit(crop['Sell'], cfg['Steal']['Ratio']),
                                                         crop['Sell'] - crop['Cost']),
                'Stolen': 0, 'Thief': None}
        plots[index] = plot
        row = {'Plot': index, 'Cost': crop['Cost'], 'Version': plot['Version']}
        result.append(row)
        _add_metrics(data, pid, day, PlantedCost=crop['Cost'], PlantCount=1)
        _log(data, pid, cfg, {'Time': now, 'Kind': 'plant', **row})
    return result


def harvest(data, pid, indexes, now, day, cfg):
    """逐块结算曲线、退本金并清空；返回逐块明细。"""
    plots = plots_for(data, pid, cfg['Plots'])
    rec = data['passes'][pid]
    result = []
    for index in sorted(set(indexes)):
        plot = plots[index]
        if stage(plot, now) not in ('mature', 'stealable'):
            continue
        nominal = plot['Sell'] - plot['Cost'] - plot['Stolen']
        profit = curve_award(rec, nominal, day)
        gain = plot['Cost'] + profit
        rec['pts'] += gain
        economy_record(data, 'farm', day, at=now, Released=plot['Cost'], Issued=profit)
        st_inc(rec, 'farm_h')
        st_inc(rec, 'farm_net', nominal)
        row = {'Plot': index, 'Cost': plot['Cost'], 'Nominal': nominal,
               'Profit': profit, 'Gain': gain, 'Stolen': plot['Stolen']}
        result.append(row)
        plots[index] = {'Version': plot['Version'] + 1, 'Crop': None}
        _add_metrics(data, pid, day, ReturnedCost=plot['Cost'], HarvestNominal=nominal,
                     HarvestActual=profit, HarvestCount=1)
        _log(data, pid, cfg, {'Time': now, 'Kind': 'harvest', **row})
    return result


def redeem(data, pid, indexes, now, day, cfg):
    """排干期间返还选中地块本金，不发利润。"""
    if cfg['Mode'] != 'drain':
        raise ValueError('农场未进入排干')
    plots = plots_for(data, pid, cfg['Plots'])
    rec = data['passes'][pid]
    result = []
    for index in sorted(set(indexes)):
        plot = plots[index]
        if plot['Crop'] is None:
            continue
        cost = plot['Cost']
        rec['pts'] += cost
        economy_record(data, 'farm', day, at=now, Released=cost)
        plots[index] = {'Version': plot['Version'] + 1, 'Crop': None}
        row = {'Plot': index, 'Cost': cost}
        result.append(row)
        _add_metrics(data, pid, day, RedeemedCost=cost, RedeemCount=1)
        _log(data, pid, cfg, {'Time': now, 'Kind': 'redeem', **row})
    return result


def steal(data, pid, target, index, now, day, cfg):
    """偷指定地块，按名义剩余额度计数并返回实际到账。"""
    if cfg['Mode'] != 'open':
        raise ValueError('农场已停止偷菜')
    if pid == target:
        raise ValueError('不能偷自己的菜')
    plot = data['farm']['plots'][target][index]
    if stage(plot, now) != 'stealable' or plot['Stolen'] or plot['StealLimit'] <= 0:
        raise ValueError('这块地不能偷')
    daily = _daily(data, pid, day)
    amount = min(plot['StealLimit'], cfg['Steal']['DailyPoints'] - daily['Nominal'])
    if daily['Steals'] >= cfg['Steal']['DailyCount'] or amount <= 0:
        raise ValueError('今日偷菜额度已用完')
    rec = data['passes'][pid]
    gain = curve_award(rec, amount, day)
    rec['pts'] += gain
    economy_record(data, 'farm', day, at=now, Issued=gain)
    daily['Steals'] += 1
    daily['Nominal'] += amount
    plot['Stolen'], plot['Thief'] = amount, pid
    plot['Version'] += 1
    st_inc(rec, 'farm_steals')
    st_inc(rec, 'farm_stolen', amount)
    st_inc(data['passes'][target], 'farm_lost', amount)
    _add_metrics(data, pid, day, StealNominal=amount, StealActual=gain, StealCount=1)
    _add_metrics(data, target, day, LostNominal=amount, LostCount=1)
    row = {'Plot': index, 'Target': target, 'Nominal': amount, 'Gain': gain}
    _log(data, pid, cfg, {'Time': now, 'Kind': 'steal', **row})
    _log(data, target, cfg, {'Time': now, 'Kind': 'lost', 'Plot': index, 'Thief': pid,
                             'Nominal': amount})
    return row
