# -*- coding: utf-8 -*-
"""农场 HTTP 编排；规则与经济模拟器共用 farm_core。"""
import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.parse import parse_qs, urlparse

from gq.auth import SECRET, pass_id
from gq.points import add_report, check_ach, pass_display
from gq.registry import register
from gq.store import LOCK, ROOT, load_state, registered_pass, save_state
from gq.games import farm_core as core

TTL = 7 * 86400
try:
    with open(os.path.join(ROOT, 'data', 'economy.json'), encoding='utf-8') as f:
        _config = json.load(f)
    CFG = None if core.validate_config(_config) else _config['farm']
except (OSError, ValueError):
    CFG = None


def _token(pid, now):
    body = '%s.%s.%s' % (int(now), secrets.token_hex(16), pid)
    signature = hmac.new(SECRET.encode(), ('farm:' + body).encode(), hashlib.sha256).hexdigest()
    return body + '.' + signature


def _valid_token(token, pid, now):
    if not isinstance(token, str):
        return False
    parts = token.split('.')
    if (len(parts) != 4 or parts[2] != pid or not parts[0].isascii()
            or not parts[0].isdigit() or len(parts[0]) > 12
            or len(parts[1]) != 32 or len(parts[3]) != 64
            or any(ch not in '0123456789abcdef' for ch in parts[1] + parts[3])):
        return False
    issued = int(parts[0])
    if issued > now or now - issued >= TTL:
        return False
    body = '.'.join(parts[:3])
    expected = hmac.new(SECRET.encode(), ('farm:' + body).encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(parts[3], expected)


def _board(data, pid):
    rows = []
    for player, rec in data.get('passes', {}).items():
        st = rec.get('st', {})
        if st.get('farm_h', 0) and registered_pass(data, player):
            rows.append({'PassId': player, 'Name': pass_display(data, player),
                         'Harvest': st['farm_h'], 'Net': st.get('farm_net', 0)})
    rows.sort(key=lambda row: (-row['Harvest'], -row['Net'], row['PassId']))
    for rank, row in enumerate(rows, 1):
        row['Rank'] = rank
    return rows[:10], next((row for row in rows if row['PassId'] == pid), None)


def _state(data, pid, now):
    registered = bool(pid and registered_pass(data, pid))
    state = {'Registered': registered, 'Mode': CFG['Mode'] if CFG else 'configError', 'ServerNow': now}
    if not registered:
        if CFG:
            state['Shop'] = dict(CFG['Crops']['radish'])
        return state
    farm = data.get('farm', {})
    plots = farm.get('plots', {}).get(pid, core.empty_plots())
    state['Points'] = data.get('passes', {}).get(pid, {}).get('pts', 0)
    state['Plots'] = [dict(plot, Plot=index, Stage=core.stage(plot, now)) for index, plot in enumerate(plots)]
    state['Locked'] = sum(plot['Cost'] for plot in plots if plot['Crop'] is not None)
    if not CFG:
        return state
    day = time.strftime('%Y-%m-%d', time.localtime(now))
    daily = farm.get('daily', {}).get(pid, {})
    steals = daily.get('Steals', 0) if daily.get('Day') == day else 0
    nominal = daily.get('Nominal', 0) if daily.get('Day') == day else 0
    remaining_count = max(0, CFG['Steal']['DailyCount'] - steals)
    remaining_points = max(0, CFG['Steal']['DailyPoints'] - nominal)
    stats = data.get('passes', {}).get(pid, {}).get('st', {})
    state.update(RequestId=_token(pid, now), Shop=dict(CFG['Crops']['radish']),
                 Today={'Steals': steals, 'Nominal': nominal, 'RemainingCount': remaining_count,
                        'RemainingPoints': remaining_points},
                 Stats={'Harvest': stats.get('farm_h', 0), 'Net': stats.get('farm_net', 0),
                        'Steals': stats.get('farm_steals', 0), 'Stolen': stats.get('farm_stolen', 0),
                        'Lost': stats.get('farm_lost', 0)},
                 Log=list(reversed(farm.get('logs', {}).get(pid, []))))
    neighbors = []
    for other, other_plots in farm.get('plots', {}).items():
        if other == pid or not registered_pass(data, other):
            continue
        visible = []
        for index, plot in enumerate(other_plots):
            if core.stage(plot, now) == 'stealable' and not plot['Stolen'] and plot['StealLimit']:
                visible.append({'Plot': index, 'Version': plot['Version'], 'Name': plot['Name'],
                                'Emoji': plot['Emoji'], 'Amount': min(plot['StealLimit'], remaining_points) if remaining_count else 0})
        if visible:
            neighbors.append({'PassId': other, 'Name': pass_display(data, other), 'Plots': visible})
    neighbors.sort(key=lambda row: (-len(row['Plots']), row['PassId']))
    state['Neighbors'] = neighbors[:20]
    state['Board'], state['MyRank'] = _board(data, pid)
    return state


def farm_state(h):
    qs = parse_qs(urlparse(h.path).query)
    pid = pass_id({'pass': qs.get('pass', [''])[0], 'sig': qs.get('sig', [''])[0]})
    with LOCK:
        data = load_state()
        h._json({'State': _state(data, pid, int(time.time()))})


def _targets(payload):
    targets = payload.get('Targets')
    if not isinstance(targets, list) or not targets or len(targets) > 6:
        raise ValueError('请选择地块')
    if any(not isinstance(x, dict) or type(x.get('Plot')) is not int or type(x.get('Version')) is not int
           or x['Plot'] < 0 or x['Plot'] >= 6 for x in targets):
        raise ValueError('地块参数不正确')
    if len({x['Plot'] for x in targets}) != len(targets):
        raise ValueError('地块不能重复')
    return sorted(targets, key=lambda x: x['Plot'])


def _action(h, payload, action):
    if CFG is None:
        h._json({'error': '农场配置不可用，请稍后再试'}, 503)
        return
    pid = pass_id(payload)
    with LOCK:
        data = load_state()
        now = int(time.time())
        if not pid or not registered_pass(data, pid):
            h._json({'error': '注册后才能使用农场', 'needRegister': True}, 403)
            return
        token = payload.get('RequestId')
        if not _valid_token(token, pid, now):
            h._json({'error': '请求令牌无效或已过期，请刷新'}, 409)
            return
        args = {key: value for key, value in payload.items() if key not in ('pass', 'sig', 'RequestId')}
        digest = hashlib.sha256(json.dumps([action, args], sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        farm = data.setdefault('farm', {})
        requests = farm.setdefault('requests', {}).setdefault(pid, {})
        saved = requests.get(token)
        if saved:
            if saved['Digest'] != digest:
                h._json({'error': '请求令牌已用于其他操作'}, 409)
                return
            h._json(dict(saved['Result'], State=_state(data, pid, now)))
            return
        for key, record in list(requests.items()):
            if record['Expires'] <= now:
                del requests[key]
        try:
            if action == 'steal':
                target, index, version = payload.get('Target'), payload.get('Plot'), payload.get('Version')
                if not isinstance(target, str) or not registered_pass(data, target) or target == pid:
                    raise ValueError('目标玩家不可用')
                if type(index) is not int or type(version) is not int or not 0 <= index < 6:
                    raise ValueError('地块参数不正确')
                plots = farm.get('plots', {}).get(target, core.empty_plots())
                targets = [{'Plot': index, 'Version': version}]
            else:
                targets = _targets(payload)
                plots = farm.get('plots', {}).get(pid, core.empty_plots())
            if any(t['Plot'] >= len(plots) or plots[t['Plot']]['Version'] != t['Version'] for t in targets):
                h._json({'error': '地块已变化，请刷新'}, 409)
                return
            day = time.strftime('%Y-%m-%d', time.localtime(now))
            if action == 'steal':
                if plots[index]['Crop'] is None:
                    raise ValueError('这块地不能偷')
                detail = core.steal(data, pid, target, index, now, day, CFG)
                result = {'Ok': True, 'Detail': detail, 'Gain': detail['Gain']}
            else:
                indexes = [t['Plot'] for t in targets]
                items = getattr(core, action)(data, pid, indexes, now, day, CFG)
                if not items:
                    raise ValueError('当前没有可操作的地块或积分不足')
                key = {'plant': 'Planted', 'harvest': 'Harvested', 'redeem': 'Redeemed'}[action]
                result = {'Ok': True, key: items, 'Gain': sum(row.get('Gain', row.get('Cost', 0) if action == 'redeem' else 0) for row in items)}
            if action in ('harvest', 'steal'):
                check_ach(data, pid, data['passes'][pid])
            if action == 'steal':
                report_at = farm.setdefault('reportAt', {})
                if now - report_at.get(pid, 0) >= 3600:
                    add_report(data, '%s 在农场偷得名义 %s 分，实际到账 %s 分' % (pass_display(data, pid), detail['Nominal'], detail['Gain']), pid)
                    report_at[pid] = now
            requests[token] = {'Digest': digest, 'Result': result, 'Expires': int(token.split('.')[0]) + TTL}
            save_state(data)
            h._json(dict(result, State=_state(data, pid, now)))
        except ValueError as exc:
            h._json({'error': str(exc)}, 400)


def plant(h, payload):
    _action(h, payload, 'plant')


def harvest(h, payload):
    _action(h, payload, 'harvest')


def steal(h, payload):
    _action(h, payload, 'steal')


def redeem(h, payload):
    _action(h, payload, 'redeem')


register('farm', routes={'plant': plant, 'harvest': harvest, 'steal': steal, 'redeem': redeem}, state_fn=farm_state)
