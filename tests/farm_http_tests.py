#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""隔离 HTTP 服务验证农场身份、幂等和版本。"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import urlencode

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from scenario_tests import Srv, _acc, H
from gq.auth import sign
from gq.games import farm
from gq.games import farm_core


class FarmHttpTests(unittest.TestCase):
    def setUp(self):
        self.server = Srv()
        self.account = _acc(self.server, 'farmuser', '农夫')
        self.auth = {k: self.account[k] for k in ('pass', 'sig')}

    def tearDown(self):
        self.server.close()

    def state(self):
        code, body = self.server.get('/api/farm/state?' + urlencode(self.auth))
        self.assertEqual(code, 200)
        return body['State']

    def test_plant_replay_and_conflict(self):
        state = self.state()
        self.assertTrue(state['Registered'])
        self.assertGreaterEqual(state['Points'], 80)
        body = dict(self.auth, RequestId=state['RequestId'], Targets=[{'Plot': 0, 'Version': 0}])
        code, result = self.server.post('/api/farm/plant', body)
        self.assertEqual(code, 200, result)
        self.assertEqual(result['State']['Points'], state['Points'] - 80)
        code, replay = self.server.post('/api/farm/plant', body)
        self.assertEqual(code, 200)
        self.assertEqual(replay['State']['Points'], result['State']['Points'])
        changed = dict(body, Targets=[{'Plot': 1, 'Version': 0}])
        self.assertEqual(self.server.post('/api/farm/plant', changed)[0], 409)
        stale = dict(body, RequestId=replay['State']['RequestId'])
        self.assertEqual(self.server.post('/api/farm/plant', stale)[0], 409)
        self.assertEqual(self.server.get('/api/leaderboard?board=farm')[0], 200)

    def test_malformed_request_tokens(self):
        state = self.state()
        parts = state['RequestId'].split('.')
        tokens = ['².' + '.'.join(parts[1:]),
                  '.'.join(parts[:3]) + '.雪',
                  '9' * 5000 + '.' + '.'.join(parts[1:])]
        for token in tokens:
            payload = dict(self.auth, RequestId=token, Targets=[{'Plot': 0, 'Version': 0}])
            self.assertEqual(self.server.post('/api/farm/plant', payload)[0], 409)
        self.assertEqual(self.state()['Points'], state['Points'])

    def test_http_steal_race(self):
        second = _acc(self.server, 'farmthief', '访客')
        third = _acc(self.server, 'farmother', '邻居')
        state = self.state()
        plant = dict(self.auth, RequestId=state['RequestId'], Targets=[{'Plot': 0, 'Version': 0}])
        self.assertEqual(self.server.post('/api/farm/plant', plant)[0], 200)
        self.server.proc.terminate()
        self.server.proc.wait(5)
        data = self.server.read_state()
        plot = data['farm']['plots'][self.auth['pass']][0]
        plot['MatureAt'] = int(time.time()) - 86401
        plot['OwnerUntil'] = int(time.time()) - 1
        with open(self.server.state, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        env = dict(os.environ, HOST='127.0.0.1', PORT=str(self.server.port), GQ_STATE=self.server.state,
                   GQ_PLAYLOG=os.path.join(self.server.dir, 'plays.db'))
        self.server.proc = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.server.cookie = self.server._boot()
        bodies = []
        for acc in (second, third):
            auth = {k: acc[k] for k in ('pass', 'sig')}
            status, result = self.server.get('/api/farm/state?' + urlencode(auth))
            self.assertEqual(status, 200)
            bodies.append(dict(auth, RequestId=result['State']['RequestId'], Target=self.auth['pass'], Plot=0, Version=1))
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda body: self.server.post('/api/farm/steal', body), bodies))
        self.assertEqual(sorted(code for code, _ in results), [200, 409])
        final = self.server.read_state()
        self.assertEqual(final['farm']['plots'][self.auth['pass']][0]['Stolen'], 20)

    def test_offline_refund_lock_and_repeat(self):
        state = self.state()
        body = dict(self.auth, RequestId=state['RequestId'], Targets=[{'Plot': 0, 'Version': 0}])
        self.assertEqual(self.server.post('/api/farm/plant', body)[0], 200)
        env = dict(os.environ, GQ_STATE=self.server.state, GQ_PLAYLOG=os.path.join(self.server.dir, 'plays.db'))
        cmd = [sys.executable, os.path.join(ROOT, 'ops.py'), 'farm-refund']
        run = lambda: subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True)
        self.assertEqual(run().returncode, 3)
        self.server.proc.terminate()
        self.server.proc.wait(5)
        self.assertEqual(run().returncode, 0)
        after = self.server.read_state()
        self.assertEqual(after['passes'][self.auth['pass']]['pts'], state['Points'])
        self.assertEqual(after['farm']['plots'][self.auth['pass']][0]['Crop'], None)
        self.assertEqual(run().returncode, 0)
        self.assertEqual(self.server.read_state(), after)

    def test_http_save_failure_preserves_ledger(self):
        state = self.state()
        before = self.server.read_state()
        self.server.proc.terminate()
        self.server.proc.wait(5)
        env = dict(os.environ, HOST='127.0.0.1', PORT=str(self.server.port), GQ_STATE=self.server.state,
                   GQ_PLAYLOG=os.path.join(self.server.dir, 'plays.db'))
        script = "import runpy; import gq.games.farm as f; exec('def fail(data): raise OSError(\\\"test write failure\\\")'); f.save_state=fail; runpy.run_path('app.py', run_name='__main__')"
        self.server.proc = subprocess.Popen([sys.executable, '-c', script], cwd=ROOT, env=env,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.server.cookie = self.server._boot()
        body = dict(self.auth, RequestId=state['RequestId'], Targets=[{'Plot': 0, 'Version': 0}])
        code, response = self.server.post('/api/farm/plant', body)
        self.assertEqual(code, 500)
        self.assertNotIn('test write failure', json.dumps(response))
        self.assertEqual(self.server.read_state(), before)

    def test_http_corrupt_config_restart_preserves_principal(self):
        state = self.state()
        body = dict(self.auth, RequestId=state['RequestId'], Targets=[{'Plot': 0, 'Version': 0}])
        self.assertEqual(self.server.post('/api/farm/plant', body)[0], 200)
        self.server.proc.terminate()
        self.server.proc.wait(5)
        config_path = os.path.join(self.server.dir, 'broken-economy.json')
        with open(config_path, 'w', encoding='utf-8') as f:
            f.write('{broken')
        env = dict(os.environ, HOST='127.0.0.1', PORT=str(self.server.port), GQ_STATE=self.server.state,
                   GQ_PLAYLOG=os.path.join(self.server.dir, 'plays.db'), FARM_TEST_CONFIG=config_path)
        script = '''import builtins, os, runpy
original = builtins.open
def isolated_open(path, *args, **kwargs):
    if isinstance(path, (str, bytes, os.PathLike)) and os.fsdecode(path).replace("\\\\", "/").endswith("/data/economy.json"):
        path = os.environ['FARM_TEST_CONFIG']
    return original(path, *args, **kwargs)
builtins.open = isolated_open
runpy.run_path('app.py', run_name='__main__')'''
        self.server.proc = subprocess.Popen([sys.executable, '-c', script], cwd=ROOT, env=env,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.server.cookie = self.server._boot()
        expected_points = state['Points'] - 80
        state = self.state()
        self.assertEqual((state['Mode'], state['Locked'], state['Points']), ('configError', 80, expected_points))
        self.assertEqual(self.server.post('/api/farm/harvest', self.auth)[0], 503)

    def test_anonymous_is_read_only(self):
        code, response = self.server.get('/api/farm/state')
        self.assertEqual(code, 200)
        self.assertFalse(response['State']['Registered'])
        code, response = self.server.post('/api/farm/plant', {'Targets': []})
        self.assertEqual(code, 403)


class FarmMaintenanceTests(unittest.TestCase):
    def test_invalid_extreme_config_import(self):
        cases = []
        for field in ('Ratio', 'Sell'):
            config = {'farm': copy.deepcopy(farm.CFG)}
            if field == 'Ratio':
                config['farm']['Steal']['Ratio'] = 10 ** 400
            else:
                config['farm']['Crops']['radish']['Sell'] = 10 ** 400
            self.assertTrue(farm_core.validate_config(config))
            cases.append(config)
        with tempfile.TemporaryDirectory(prefix='farm_config_') as tmp:
            os.mkdir(os.path.join(tmp, 'data'))
            for config in cases:
                with open(os.path.join(tmp, 'data', 'economy.json'), 'w', encoding='utf-8') as f:
                    json.dump(config, f)
                script = 'import sys, gq.store; gq.store.ROOT=sys.argv[1]; import gq.games.farm as f; assert f.CFG is None'
                run = subprocess.run([sys.executable, '-c', script, tmp], cwd=ROOT, capture_output=True)
                self.assertEqual(run.returncode, 0, run.stderr)

    def test_hard_blocks_get_and_post(self):
        with tempfile.TemporaryDirectory(prefix='farm_flags_') as tmp:
            path = os.path.join(tmp, 'flags.json')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'maintenance': {'farm': {'on': True, 'mode': 'hard', 'reason': '维护'}}}, f)
            server = Srv({'GQ_FLAGS_PATH': path})
            try:
                account = _acc(server, 'farmhard', '农夫')
                auth = {k: account[k] for k in ('pass', 'sig')}
                self.assertEqual(server.get('/api/farm/state?' + urlencode(auth))[0], 503)
                self.assertEqual(server.post('/api/farm/plant', auth)[0], 503)
                self.assertEqual(server.post('/api/farm/plant', {})[0], 503)
                self.assertEqual(server.post('/api/farm/plant', {'pass': 'invalid', 'sig': 'invalid'})[0], 503)
            finally:
                server.close()


class FarmActionTests(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.data = {'passes': {'owner': {'pts': 480, 'st': {}}, 'thief': {'pts': 0, 'st': {}}},
                     'users': {'owner': {'pass': 'owner'}, 'thief': {'pass': 'thief'}}, 'farm': {}}
        self.config = copy.deepcopy(farm.CFG)
        self.patches = [patch.object(farm, 'CFG', self.config),
                        patch.object(farm, 'load_state', side_effect=lambda: copy.deepcopy(self.data)),
                        patch.object(farm, 'save_state', side_effect=self.save),
                        patch.object(farm.time, 'time', side_effect=lambda: self.now)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def save(self, data):
        self.data = copy.deepcopy(data)

    def action(self, name, pid, **body):
        handler = H()
        body.update({'pass': pid, 'sig': sign(pid), 'RequestId': body.get('RequestId', farm._token(pid, self.now))})
        getattr(farm, name)(handler, body)
        return handler.resp

    def test_theft_and_harvest_accounting(self):
        code, result = self.action('plant', 'owner', Targets=[{'Plot': 0, 'Version': 0}, {'Plot': 1, 'Version': 0}])
        self.assertEqual(code, 200)
        self.now += 172800
        code, first = self.action('steal', 'thief', Target='owner', Plot=0, Version=1)
        self.assertEqual((code, first['Detail']['Nominal'], first['Gain']), (200, 20, 20))
        code, second = self.action('steal', 'thief', Target='owner', Plot=1, Version=1)
        self.assertEqual((code, second['Detail']['Nominal']), (200, 10))
        self.assertEqual(self.action('steal', 'thief', Target='owner', Plot=0, Version=1)[0], 409)
        code, result = self.action('harvest', 'owner', Targets=[{'Plot': 0, 'Version': 2}, {'Plot': 1, 'Version': 2}])
        self.assertEqual((code, result['Gain']), (200, 170))
        self.assertEqual(self.data['passes']['owner']['pts'], 490)
        self.assertEqual(self.data['passes']['thief']['pts'], 30)
        self.assertIn('farm_first', self.data['passes']['owner']['ach'])
        metrics = self.data['farm']['economyDays'][time.strftime('%Y-%m-%d', time.localtime(self.now))]
        self.assertEqual((metrics['owner']['HarvestNominal'], metrics['thief']['StealNominal']), (10, 30))

    def test_lock_queue_uses_time_after_lock(self):
        self.now = int(time.mktime((2026, 1, 1, 23, 59, 59, 0, 0, -1)))
        old_day = time.strftime('%Y-%m-%d', time.localtime(self.now))
        self.data['farm']['daily'] = {'owner': {'Day': old_day, 'Steals': 3, 'Nominal': 30}}
        token = farm._token('owner', self.now - farm.TTL + 1)
        started = threading.Event()
        def queued():
            started.set()
            return self.action('plant', 'owner', RequestId=token, Targets=[{'Plot': 0, 'Version': 0}])
        with ThreadPoolExecutor(max_workers=1) as executor:
            with farm.LOCK:
                future = executor.submit(queued)
                self.assertTrue(started.wait(2))
                self.now += 2
            self.assertEqual(future.result()[0], 409)
        code, result = self.action('plant', 'owner', Targets=[{'Plot': 0, 'Version': 0}])
        self.assertEqual(code, 200)
        self.assertEqual(result['State']['Today']['Nominal'], 0)
        self.assertIn(time.strftime('%Y-%m-%d', time.localtime(self.now)), self.data['farm']['economyDays'])

    def test_expired_and_drain(self):
        token = farm._token('owner', self.now - farm.TTL)
        self.assertEqual(self.action('plant', 'owner', RequestId=token, Targets=[{'Plot': 0, 'Version': 0}])[0], 409)
        self.assertEqual(self.action('plant', 'owner', Targets=[{'Plot': 0, 'Version': 0}])[0], 200)
        self.config['Mode'] = 'drain'
        self.assertEqual(self.action('plant', 'owner', Targets=[{'Plot': 1, 'Version': 0}])[0], 400)
        code, result = self.action('redeem', 'owner', Targets=[{'Plot': 0, 'Version': 1}])
        self.assertEqual((code, result['Gain'], result['State']['Points']), (200, 80, 480))

    def test_concurrent_steal_and_save_failure(self):
        self.data['passes']['other'] = {'pts': 0, 'st': {}}
        self.data['users']['other'] = {'pass': 'other'}
        self.action('plant', 'owner', Targets=[{'Plot': 0, 'Version': 0}])
        self.now += 172800
        def steal(pid):
            return self.action('steal', pid, Target='owner', Plot=0, Version=1)[0]
        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(steal, ['thief', 'other'])), [200, 409])
        before = copy.deepcopy(self.data)
        with patch.object(farm, 'save_state', side_effect=OSError('write failed')):
            with self.assertRaises(OSError):
                self.action('harvest', 'owner', Targets=[{'Plot': 0, 'Version': 2}])
        self.assertEqual(self.data, before)

    def test_config_error_preserves_frozen_state(self):
        self.action('plant', 'owner', Targets=[{'Plot': 0, 'Version': 0}])
        with patch.object(farm, 'CFG', None):
            state = farm._state(self.data, 'owner', self.now)
            self.assertEqual((state['Mode'], state['Locked'], state['Points']), ('configError', 80, 400))
            self.assertEqual(self.action('harvest', 'owner', Targets=[{'Plot': 0, 'Version': 1}])[0], 503)


if __name__ == '__main__':
    unittest.main()
