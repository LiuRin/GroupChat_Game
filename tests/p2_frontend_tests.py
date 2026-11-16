#!/usr/bin/env python
"""P2-04～08 浏览器行为回归，依赖测试环境的 Playwright Chromium

服务复用 scenario_tests.Srv，状态和日志均写临时目录
用法：python p2_frontend_tests.py
使用已安装 Chrome：P2_BROWSER_CHANNEL=chrome python p2_frontend_tests.py
"""
import contextlib
import json
import os
import sys
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright
import scenario_tests as ST


@contextlib.contextmanager
def session(browser, sv, account=None, viewport=None, touch=False):
    base = "http://127.0.0.1:%d" % sv.port
    context = browser.new_context(viewport=viewport or {"width": 1280, "height": 900},
                                  reduced_motion="reduce", has_touch=touch)
    name, _, value = sv.cookie.partition("=")
    context.add_cookies([{"name": name, "value": value, "url": base}])
    if account:
        saved = {"id": account["pass"], "sig": account["sig"], "name": account["name"],
                 "uid": account["id"], "authed": True, "reg": True}
        context.add_init_script("localStorage.setItem('gq-pass', %s)" % json.dumps(json.dumps(saved)))
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        yield page, base
        assert not errors, errors
    finally:
        context.close()


def ready(page, polling=False):
    page.wait_for_load_state("domcontentloaded" if polling else "networkidle")
    page.wait_for_function("document.querySelectorAll('#dexGrid .dex-cell').length > 0")
    page.wait_for_function("!!JSON.parse(localStorage.getItem('gq-pass') || '{}').id")


def test_registration_cancel(browser, sv):
    with session(browser, sv) as (page, base):
        page.goto(base)
        ready(page)
        count = page.locator(".module").count()
        assert count > 0
        assert page.locator(".view .view").count() == 0
        assert page.locator("#modCount").inner_text() == "%d MODULES" % count
        ST.rec("P2 浏览器首页入口数量与显示一致", True)
        for close in ("escape", "backdrop", "button"):
            page.evaluate("""() => {
                window.p2Busy=true; window.p2Status=null;
                import('/js/http.js').then(m => m.apiPost('/api/gacha/draw',{n:1}))
                  .then(r => { window.p2Status=r.status; })
                  .finally(() => { window.p2Busy=false; });
            }""")
            page.locator("#pmClose").wait_for(state="visible")
            if close == "escape":
                page.keyboard.press("Escape")
            elif close == "backdrop":
                page.locator("#typeModal").click(position={"x": 3, "y": 3})
            else:
                page.locator("#pmClose").click()
            page.wait_for_function("window.p2Busy === false")
            assert page.evaluate("window.p2Status") == 403
            assert page.locator("#typeModal").is_hidden()
            ST.rec("P2 浏览器注册取消释放原请求：" + close, True)


def test_invites(browser, sv, host, guest):
    for game in ("spy", "draw", "duel", "ddz", "mj", "lianli"):
        status, room = sv.post("/api/" + game + "/create",
                               {"name": host["name"], "pass": host["pass"], "sig": host["sig"]})
        assert status == 200, (game, status)
        with session(browser, sv, guest) as (page, base):
            joins = []
            page.on("request", lambda request: joins.append(request.url)
                    if urlparse(request.url).path == "/api/" + game + "/join" else None)
            page.goto(base + "/?" + game + "=" + room["room"] + "&keep=1")
            ready(page, polling=True)
            page.wait_for_function("game => !document.getElementById('view-'+game).hidden", arg=game)
            page.wait_for_function("game => !!JSON.parse(localStorage.getItem('gq-'+game) || '{}').room", arg=game)
            assert len(joins) == 1, (game, len(joins))
            assert game + "=" not in page.url and "keep=1" in page.url
            page.reload()
            ready(page)
            assert len(joins) == 1, (game, "invite repeated on refresh")
            ST.rec("P2 浏览器邀请自动进房并清除房号：" + game, True)


def test_num_timer(browser, sv):
    with session(browser, sv) as (page, base):
        page.route("**/api/num/start", lambda route: route.fulfill(json={
            "token": "p2-num", "level": 4, "lives": 3, "view": {"digits": "1234"}}))
        page.route("**/api/num/end", lambda route: route.fulfill(json={"ok": True}))
        page.goto(base)
        ready(page)
        page.clock.install()
        page.locator('[data-go="num"]:visible').first.click()
        page.locator("#numGo0").click()
        page.locator("#numDigits").wait_for(state="visible")
        page.clock.fast_forward(1000)
        page.locator('[data-go="home"]:visible').first.click()
        page.locator('[data-go="num"]:visible').first.click()
        page.locator("#numGo0").click()
        page.locator("#numDigits").wait_for(state="visible")
        page.clock.fast_forward(2800)
        assert page.locator("#numDigits").inner_text() == "1234"
        assert page.locator("#numIn").is_hidden()
        page.clock.fast_forward(1000)
        assert page.locator("#numDigits").inner_text() == "藏好了，凭记忆输回来"
        assert page.locator("#numIn").is_visible()
        assert page.locator("#numIn").evaluate("el => el === document.activeElement")
        ST.rec("P2 浏览器验证码旧局定时器不提前隐藏新局数字", True)
        page.route("**/api/num/clear", lambda route: route.fulfill(json={
            "over": True, "level": 4, "tier": "P2 test", "gain": 0}))
        page.locator("#numIn").fill("1234")
        page.locator("#numGo").click()
        page.get_by_role("button", name="再来一局", exact=True).click()
        page.locator("#numDigits").wait_for(state="visible")
        assert page.locator("#numDigits").inner_text() == "1234"
        ST.rec("P2 浏览器验证码拆分后结算与重新开始正常", True)


def test_multiline(browser, sv, account):
    text = "第一行 <tag> & 原文\n第二行\n第三行"
    status, _ = sv.post("/api/message", {"text": text, "pass": account["pass"], "sig": account["sig"]})
    assert status == 200
    message = next(m for m in sv.read_state()["messages"] if m.get("text") == text)
    with session(browser, sv, account) as (page, base):
        page.goto(base)
        ready(page)
        page.locator('[data-go="board"]:visible').first.click()
        page.locator('[data-edit-msg="' + message["id"] + '"]').click()
        editor = page.locator('[id="me-' + message["id"] + '"]')
        assert editor.evaluate("el => el.tagName") == "TEXTAREA"
        assert editor.input_value() == text
        with page.expect_response("**/api/message/edit") as response:
            page.locator('[data-save-msg="' + message["id"] + '"]').click()
        assert response.value.status == 200
        saved = next(m for m in sv.read_state()["messages"] if m["id"] == message["id"])
        assert saved["text"] == text
        ST.rec("P2 浏览器多行留言不修改保存后换行与转义文本保持一致", True)


def mines_open_sets(page):
    """本地快照 opened 坐标集合 vs DOM .open 格子坐标集合——下标映射错一处就不相等"""
    return page.evaluate("""() => {
        const snap = JSON.parse(localStorage.getItem('gq-mines-live') || '{}');
        const s = (snap.opened || []).map(c => c.x + ',' + c.y).sort().join(';');
        const d = [...document.querySelectorAll('#mnGrid .mn-cell.open')]
            .map(el => el.dataset.x + ',' + el.dataset.y).sort().join(';');
        return [s, d];
    }""")


def test_mines_desktop_expert(browser, sv, account):
    with session(browser, sv, account) as (page, base):
        page.goto(base)
        ready(page)
        page.locator('[data-go="mines"]:visible').first.click()
        page.wait_for_function("!!document.getElementById('mnGrid')")
        assert "repeat(9" in page.evaluate("document.getElementById('mnGrid').style.gridTemplateColumns")
        page.locator('#mnDiff [data-d="exp"]').click()
        page.wait_for_function(
            "document.getElementById('mnGrid') && "
            "document.getElementById('mnGrid').style.gridTemplateColumns.startsWith('repeat(30')")
        assert page.evaluate("document.querySelectorAll('#mnGrid .mn-cell').length") == 480
        px = page.evaluate(
            "parseFloat(getComputedStyle(document.getElementById('mnGrid')).getPropertyValue('--mncell'))")
        assert px >= 28, px
        page.evaluate("document.querySelector('#mnGrid .mn-cell[data-x=\"0\"][data-y=\"0\"]').click()")
        page.wait_for_function("document.querySelectorAll('#mnGrid .mn-cell.open').length > 0")
        snap, dom = mines_open_sets(page)
        assert snap == dom and len(snap) > 0, (snap[:80], dom[:80])
        ST.rec("P2 浏览器扫雷桌面高级局维持横排 30 列，开格映射与快照一致", True)


def test_mines_portrait_vertical(browser, sv, account):
    with session(browser, sv, account, viewport={"width": 390, "height": 844}, touch=True) as (page, base):
        page.goto(base)
        ready(page)
        page.locator('[data-go="mines"]:visible').first.click()
        page.wait_for_function("!!document.getElementById('mnGrid')")
        page.locator('#mnDiff [data-d="exp"]').click()
        page.wait_for_function(
            "document.getElementById('mnGrid') && "
            "document.getElementById('mnGrid').style.gridTemplateColumns.startsWith('repeat(16')")
        assert page.evaluate("document.querySelectorAll('#mnGrid .mn-cell').length") == 480
        # 竖排映射：视觉行 = 逻辑 x，children[x*rows+y] 应是 (x,y)——横排公式会取到错位的格子
        assert page.evaluate(
            "(() => { const el = document.getElementById('mnGrid').children[2*16+5];"
            " return el.dataset.x + '-' + el.dataset.y; })()") == "2-5"
        # 棋盘宽不溢出视口；拍板 A：竖排格径下限 20
        assert page.evaluate(
            "document.getElementById('mnGrid').getBoundingClientRect().width") <= 390
        px = page.evaluate(
            "parseFloat(getComputedStyle(document.getElementById('mnGrid')).getPropertyValue('--mncell'))")
        assert px >= 20, px
        ST.rec("P2 浏览器扫雷手机竖屏高级局转竖排 16×30，格径≥20 不溢出", True)
        # 真人路径：长按 (1,4) 插旗——走 I-01d 的 500ms 计时器分支（合成 Touch 验代码路径）
        page.evaluate(
            "document.querySelector('#mnGrid .mn-cell[data-x=\"1\"][data-y=\"4\"]')"
            ".dispatchEvent(new TouchEvent('touchstart', {bubbles: true}))")
        page.wait_for_timeout(700)
        assert page.evaluate(
            "document.querySelector('#mnGrid .mn-cell[data-x=\"1\"][data-y=\"4\"]').classList.contains('flag')")
        assert page.evaluate("document.querySelectorAll('#mnGrid .mn-cell.flag').length") == 1
        assert page.evaluate("document.getElementById('mnLeft').textContent") == "98"
        ST.rec("P2 浏览器扫雷竖排长按插旗生效且剩余雷数同步", True)
        # 首击 (0,0)（服务端保证安全）：开格集合与快照一致
        page.evaluate("document.querySelector('#mnGrid .mn-cell[data-x=\"0\"][data-y=\"0\"]').click()")
        page.wait_for_function("document.querySelectorAll('#mnGrid .mn-cell.open').length > 0")
        snap, dom = mines_open_sets(page)
        assert snap == dom and len(snap) > 0, (snap[:80], dom[:80])
        # 刷新接回旧局：恢复路径在竖排下重画，开格+旗一个不丢
        page.reload()
        ready(page)
        page.locator('[data-go="mines"]:visible').first.click()
        page.wait_for_function(
            "document.getElementById('mnGrid') && "
            "document.getElementById('mnGrid').style.gridTemplateColumns.startsWith('repeat(16')")
        snap, dom = mines_open_sets(page)
        assert snap == dom and len(snap) > 0
        assert page.evaluate("document.querySelectorAll('#mnGrid .mn-cell.flag').length") == 1
        ST.rec("P2 浏览器扫雷竖排刷新恢复：开格与旗完整接回", True)
        # 转横屏：方向翻转整块重建为横排 30 列，开格/旗不丢；再转回竖排同样
        page.set_viewport_size({"width": 844, "height": 390})
        page.wait_for_function(
            "document.getElementById('mnGrid') && "
            "document.getElementById('mnGrid').style.gridTemplateColumns.startsWith('repeat(30')")
        snap, dom = mines_open_sets(page)
        assert snap == dom and len(snap) > 0
        assert page.evaluate("document.querySelectorAll('#mnGrid .mn-cell.flag').length") == 1
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_function(
            "document.getElementById('mnGrid') && "
            "document.getElementById('mnGrid').style.gridTemplateColumns.startsWith('repeat(16')")
        snap, dom = mines_open_sets(page)
        assert snap == dom and len(snap) > 0
        ST.rec("P2 浏览器扫雷旋转横竖往返重建，快照涂回无丢失", True)


def test_boot_failure(browser, sv, path, malformed=False):
    with session(browser, sv) as (page, base):
        page.clock.install()
        page.add_init_script("""window.p2Heartbeats=0;
            const startInterval=window.setInterval;
            window.setInterval=function(fn, ms, ...args){
              if(ms===10000) window.p2Heartbeats++;
              return startInterval(fn, ms, ...args);
            };""")
        route_pattern = "**/" + path
        page.route(route_pattern, lambda route: route.fulfill(
            status=200 if malformed else 503,
            content_type="application/json", body="{}" if malformed else '{"error":"P2 test failure"}'))
        page.goto(base)
        page.wait_for_load_state("networkidle")
        page.locator("#bootError").wait_for(state="visible")
        page.wait_for_function("!!JSON.parse(localStorage.getItem('gq-pass') || '{}').id")
        assert page.locator("#authChip").is_visible()
        assert page.evaluate("window.p2Heartbeats") == 1
        rooms = []
        page.on("request", lambda request: rooms.append(request.url)
                if urlparse(request.url).path == "/api/rooms" else None)
        with page.expect_request("**/api/rooms"):
            page.clock.fast_forward(10000)
        page.wait_for_function("window.p2Heartbeats === 1")
        page.wait_for_load_state("networkidle")
        assert rooms, path
        page.unroute(route_pattern)
        page.locator("#bootRetry").click()
        ready(page)
        assert page.locator("#bootError").is_hidden()
        assert page.evaluate("window.p2Heartbeats") == 1
        ST.rec("P2 浏览器首页失败不阻断身份与心跳，重试恢复：" + path
               + ("（错误结构）" if malformed else ""), True)


def test_identity_lifecycle(browser, sv, account):
    with session(browser, sv, account) as (page, base):
        page.clock.install()
        page.route("**/api/pass/boot", lambda route: route.fulfill(
            status=500, json={"error": "storage temporarily unavailable"}))
        page.goto(base)
        ready(page)
        saved = page.evaluate("JSON.parse(localStorage.getItem('gq-pass'))")
        assert saved["id"] == account["pass"] and saved["sig"] == account["sig"]
        assert saved["authed"] is True
        assert page.locator("#authChip").inner_text() == account["name"]
        ST.rec("审查修复：boot 500 保留已有身份", True)
        page.unroute("**/api/pass/boot")
        with page.expect_response("**/api/pass/boot") as response:
            page.clock.fast_forward(10000)
        assert response.value.status == 200
        page.wait_for_function("import('/js/store.js').then(m => !m.S.bootFailed)")
        ST.rec("审查修复：boot 失败后心跳重试恢复", True)

    # 只写一次身份，刷新后不靠 add_init_script 再注入，验证真实退出结果
    with session(browser, sv) as (page, base):
        page.goto(base)
        ready(page)
        page.evaluate("saved => localStorage.setItem('gq-pass', JSON.stringify(saved))", {
            "id": account["pass"], "sig": account["sig"], "name": account["name"],
            "uid": account["id"], "authed": True, "reg": True})
        page.reload()
        ready(page)
        page.wait_for_function("name => document.getElementById('authChip').textContent === name",
                               arg=account["name"])
        page.evaluate("""() => {
            localStorage.setItem('gq-ddz', JSON.stringify({room:'audit',token:'private-seat'}));
            localStorage.setItem('gq-mj-away', JSON.stringify({room:'audit',token:'private-seat'}));
            localStorage.setItem('gq-rogue-live', JSON.stringify({token:'private-solo'}));
        }""")
        page.locator("#authChip").click()
        page.locator("#pmLogout").click()
        page.wait_for_function("old => { const p=JSON.parse(localStorage.getItem('gq-pass')||'null');"
                               "return p && p.id && p.id !== old && !p.reg && !p.authed; }",
                               arg=account["pass"])
        for key in ("gq-ddz", "gq-mj-away", "gq-rogue-live"):
            assert page.evaluate("key => localStorage.getItem(key)", key) is None
        page.reload()
        ready(page)
        saved = page.evaluate("JSON.parse(localStorage.getItem('gq-pass'))")
        assert saved["id"] != account["pass"] and saved["reg"] is False
        assert account["pass"] in sv.read_state()["passes"]
        assert page.locator("#authChip").inner_text() == "游客 · 登录"
        ST.rec("审查修复：退出清理账号与座位凭证，刷新保持游客，账号数据保留", True)


def test_stocks2_favorite(browser, sv, account):
    with session(browser, sv, account) as (page, base):
        page.goto(base)
        ready(page)
        page.locator('[data-go="stocks2"]:visible').first.click()
        button = page.locator('[data-sk2act="fav"]')
        button.wait_for(state="visible")
        assert page.locator('[data-sk2act="reset"]').count() == 0
        for label in ("★ 已自选", "★ 加自选"):
            with page.expect_response("**/api/stocks2/favorite") as response:
                button.click()
            assert response.value.status == 200
            page.wait_for_function("label => document.querySelector('[data-sk2act=\"fav\"]').textContent === label",
                                   arg=label)
        ST.rec("审查修复：自选添加/移除与重渲染后绑定正常，空重置入口已移除", True)


def test_breakout_relaunch_clock(browser, sv, account):
    with session(browser, sv, account) as (page, base):
        page.goto(base)
        ready(page)
        page.clock.install()
        page.locator('[data-go="breakout"]:visible').first.click()
        page.locator('[data-bkdiff="easy"]').click()
        page.locator("#bkStageWrap").wait_for(state="visible")
        page.evaluate("import('/js/breakout.js').then(m => { m.BK.paused=true; })")
        page.locator("#bkStage").click()
        first = page.evaluate("import('/js/breakout.js').then(m => m.BK.t0)")
        page.clock.fast_forward(60000)
        page.evaluate("import('/js/breakout.js').then(m => { m.BK.ball.stuck=true; m.BK.lives--; })")
        page.locator("#bkStage").click()
        assert page.evaluate("import('/js/breakout.js').then(m => m.BK.t0)") == first
        page.clock.fast_forward(1000)
        with page.expect_request("**/api/breakout/end") as request:
            page.locator('[data-bkact="quit"]').click()
        assert request.value.post_data_json["secs"] >= 61
        ST.rec("审查修复：丢命再次发球保留整局时钟，结算累计至少 61 秒", True)


def test_rogue_reduced_motion(browser, sv, account):
    for width in (1280, 390):
        with session(browser, sv, account, {"width": width, "height": 900}) as (page, base):
            page.goto(base)
            ready(page)
            page.locator('[data-go="rogue"]:visible').first.click()
            with page.expect_response("**/api/rogue/new") as response:
                page.locator('[data-rgact="new"]:visible').click()
            assert response.value.status == 200
            assert all(card.get("cid") for card in response.value.json()["state"]["hand"])
            for turn in range(4):
                page.locator('[data-rgact="sort"]:enabled').wait_for(state="visible")
                page.keyboard.press("1")
                with page.expect_response("**/api/rogue/play") as response:
                    page.locator('[data-rgact="play"]').click()
                assert response.value.status == 200
                state = response.value.json()["state"]
                assert state["phase"] == ("over" if turn == 3 else "blind")
            assert len(state["hand"]) == 7
            page.get_by_role("button", name="再来一局", exact=True).wait_for(state="visible")
            assert page.evaluate("localStorage.getItem('gq-rogue-live')") is None
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            ST.rec("审查修复：肉鸽减弱动效连续四手并正常终局 %dpx" % width, True)

            with page.expect_response("**/api/rogue/new") as response:
                page.get_by_role("button", name="再来一局", exact=True).click()
            assert response.value.status == 200
            token = response.value.json()["token"]
            ST._edit_state(sv, lambda data: data["rogue"]["sessions"][token].update(
                {"roundScore": 1000000}))
            page.locator('[data-rgact="sort"]:enabled').wait_for(state="visible")
            page.keyboard.press("1")
            with page.expect_response("**/api/rogue/play") as response:
                page.locator('[data-rgact="play"]').click()
            assert response.value.json().get("blindCleared") is True
            page.locator('[data-rgact="next"]:enabled').wait_for(state="visible")
            with page.expect_response("**/api/rogue/shop") as response:
                page.locator('[data-rgact="next"]').click()
            assert response.value.json()["state"]["phase"] == "blind"
            page.locator('[data-rgact="sort"]:enabled').wait_for(state="visible")
            ST.rec("审查修复：肉鸽减弱动效通关进商店再进入下一关 %dpx" % width, True)


def main():
    sv = ST.Srv({"STOCKS_HISTORY_DAYS": "2", "GQ_ROGUE_GATE": "0"})
    try:
        host = ST._acc(sv, "p2_web_host", "WebHost")
        guest = ST._acc(sv, "p2_web_guest", "WebGuest")
        miner = ST._acc(sv, "p2_web_miner", "WebMiner")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, channel=os.environ.get("P2_BROWSER_CHANNEL"))
            try:
                test_registration_cancel(browser, sv)
                test_identity_lifecycle(browser, sv, host)
                test_stocks2_favorite(browser, sv, guest)
                test_breakout_relaunch_clock(browser, sv, guest)
                test_rogue_reduced_motion(browser, sv, guest)
                test_invites(browser, sv, host, guest)
                test_num_timer(browser, sv)
                test_multiline(browser, sv, guest)
                test_mines_desktop_expert(browser, sv, miner)
                test_mines_portrait_vertical(browser, sv, miner)
                for path in ("data/questions.json", "data/personalities.json", "api/state", "api/stickers"):
                    test_boot_failure(browser, sv, path)
                test_boot_failure(browser, sv, "api/stickers", malformed=True)
            finally:
                browser.close()
    finally:
        sv.close()
    print("%d/%d PASS" % (len(ST.RESULTS), len(ST.RESULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
