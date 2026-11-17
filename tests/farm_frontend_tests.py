#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""隔离浏览器验证农场凭证、超时、焦点和响应式状态。"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright
from scenario_tests import Srv, _acc
from p2_frontend_tests import session
from gq.auth import ACCESS_CODE


class FarmFrontendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(channel=os.environ.get('P2_BROWSER_CHANNEL', 'chrome'), headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.server = Srv()
        self.account = _acc(self.server, 'farmbrowser', '农夫')

    def tearDown(self):
        self.server.close()

    def open_farm(self, page, base, gate=False):
        page.goto(base + ('/?k=' + ACCESS_CODE if gate else ''), wait_until='domcontentloaded', timeout=15000)
        page.wait_for_function("() => typeof window.GQ_PASSINFO === 'function' && !!window.GQ_PASSINFO()?.id")
        page.locator('[data-go="farm"]').click()
        page.locator('#farmTab-plots').wait_for(timeout=10000)

    def test_gate_cookie_recovery(self):
        with session(self.browser, self.server, self.account) as (page, base):
            self.open_farm(page, base, gate=True)
            page.context.clear_cookies()
            with page.expect_response(lambda r: '/api/farm/state?' in r.url and r.status == 401, timeout=10000):
                page.locator('#farmRefresh').click()
            page.wait_for_function("() => performance.getEntriesByType('navigation')[0].redirectCount > 0", timeout=10000)
            self.assertTrue(any(cookie['name'] == 'gq_gate' for cookie in page.context.cookies()))

    def test_pending_request_survives_timeout(self):
        with session(self.browser, self.server, self.account) as (page, base):
            self.open_farm(page, base)
            points = self.server.read_state()['passes'][self.account['pass']]['pts']
            page.evaluate('''() => {
              const originalFetch=window.fetch, originalTimeout=window.setTimeout;
              window.setTimeout=(fn,ms,...args)=>originalTimeout(fn,ms===15000?50:ms,...args);
              window.fetch=(url,opts)=>String(url).includes('/api/farm/plant')
                ? new Promise((resolve,reject)=>opts.signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError'))))
                : originalFetch(url,opts);
            }''')
            page.locator('[data-farm-action="plant-all"]').click()
            page.locator('#farmRetry:enabled').wait_for(timeout=10000)
            self.assertIn('结果待确认', page.locator('#farmPanel').inner_text())
            self.assertEqual(self.server.read_state()['passes'][self.account['pass']]['pts'], points)

    def test_uncertain_request_survives_rejected_retry(self):
        with session(self.browser, self.server, self.account) as (page, base):
            self.open_farm(page, base)
            bodies = []

            def respond(route):
                bodies.append(route.request.post_data_json)
                if len(bodies) == 1:
                    route.fulfill(status=503, json={'error': '暂时不可用'})
                else:
                    route.fulfill(status=409, json={'error': '请求令牌无效或已过期，请刷新'})

            page.route('**/api/farm/plant', respond)
            page.locator('[data-farm-action="plant-all"]').click()
            page.locator('#farmRetry:enabled').wait_for()
            page.reload(wait_until='domcontentloaded')
            page.wait_for_function("() => typeof window.GQ_PASSINFO === 'function' && !!window.GQ_PASSINFO()?.id")
            page.locator('[data-go="farm"]').click()
            page.locator('#farmRetry:enabled').click()
            page.get_by_text('无法自动确认上次操作结果', exact=False).wait_for()
            self.assertEqual(bodies[0], bodies[1])
            self.assertEqual(page.locator('#farmRetry').count(), 1)
            page.locator('#farmDismiss').click()
            page.locator('.ui-modal-cancel').click()
            self.assertEqual(page.locator('#farmRetry').count(), 1)
            page.locator('#farmDismiss').click()
            page.locator('.ui-modal-ok').click()
            self.assertEqual(page.locator('#farmRetry').count(), 0)

    def test_insufficient_points_game_entry(self):
        with session(self.browser, self.server, self.account, viewport={'width': 360, 'height': 800}) as (page, base):
            self.open_farm(page, base)
            page.locator('#farmPlantAll').click()
            entry = page.locator('#farmEarnPoints')
            entry.wait_for(timeout=10000)
            self.assertIn('还差', entry.locator('..').inner_text())
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 360)
            entry.focus()
            page.keyboard.press('Enter')
            self.assertTrue(page.locator('#view-home').is_visible())
            self.assertTrue(page.locator('#view-farm').is_hidden())

    def test_focus_tabs_and_viewports(self):
        for width, height in ((360, 800), (390, 844), (768, 900), (844, 390), (1280, 800)):
            with self.subTest(viewport=(width, height)):
                with session(self.browser, self.server, self.account, viewport={'width': width, 'height': height}) as (page, base):
                    self.open_farm(page, base)
                    page.locator('#farmPlot-0').focus()
                    page.evaluate("() => import('/js/farm.js').then(m => m.farmRefresh())")
                    self.assertEqual(page.evaluate('document.activeElement.id'), 'farmPlot-0')
                    page.locator('#farmTab-plots').focus()
                    page.keyboard.press('ArrowRight')
                    self.assertEqual(page.evaluate('document.activeElement.id'), 'farmTab-neighbors')
                    self.assertEqual(page.locator('#farmTabPanel').get_attribute('aria-labelledby'), 'farmTab-neighbors')
                    self.assertEqual(page.locator('[role=tab][tabindex="0"]').count(), 1)
                    self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width)

    def test_maintenance_and_config_error(self):
        with session(self.browser, self.server, self.account) as (page, base):
            self.open_farm(page, base)
            page.route('**/api/farm/state?*', lambda route: route.fulfill(status=503, json={'error': '维护中'}))
            page.locator('#farmRefresh').click()
            page.get_by_role('alert').wait_for(timeout=10000)
            self.assertIn('维护中', page.locator('#farmPanel').inner_text())
            page.unroute_all(behavior='wait')
            page.route('**/api/farm/state?*', lambda route: route.fulfill(status=200, json={'State': {
                'Registered': True, 'Mode': 'configError', 'ServerNow': 1800000000,
                'Points': 105, 'Locked': 80, 'Plots': [{'Plot': 0, 'Version': 1, 'Crop': 'radish',
                    'Stage': 'growing', 'Name': '萝卜', 'Emoji': '🥕', 'MatureAt': 1800086400,
                    'OwnerUntil': 1800172800, 'Cost': 80, 'Sell': 100, 'Stolen': 0}]}}))
            page.locator('#farmRefresh').click()
            page.get_by_text('农场配置暂不可用', exact=False).wait_for(timeout=10000)
            self.assertEqual(page.locator('[data-farm-action]').count(), 0)
            page.unroute_all(behavior='wait')
            page.route('**/api/farm/state?*', lambda route: route.fulfill(status=200, json={'State': {
                'Registered': True, 'Mode': 'drain', 'ServerNow': 1800000000,
                'Points': 105, 'Locked': 80, 'Plots': [{'Plot': 0, 'Version': 1, 'Crop': 'radish',
                    'Stage': 'growing', 'Name': '萝卜', 'Emoji': '🥕', 'MatureAt': 1800086400,
                    'OwnerUntil': 1800172800, 'Cost': 80, 'Sell': 100, 'Stolen': 0}]}}))
            page.locator('#farmRefresh').click()
            page.get_by_text('农场正在停止运营', exact=False).wait_for(timeout=10000)
            self.assertEqual(page.locator('[data-farm-action="redeem"]').count(), 1)
            self.assertEqual(page.locator('[data-farm-action="plant"]').count(), 0)


if __name__ == '__main__':
    unittest.main()
