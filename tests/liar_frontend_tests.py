#!/usr/bin/env python
"""骗子酒馆浏览器实流：python liar_frontend_tests.py（本机 Chrome）"""
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright, expect
from scenario_tests import Srv, _acc


def main():
    sv = Srv()
    try:
        accounts = [_acc(sv, "liar_ui%d" % i, "酒馆玩家%d" % i) for i in range(3)]
        base = "http://127.0.0.1:%d" % sv.port
        output = Path(".tmp/liar-browser")
        output.mkdir(parents=True, exist_ok=True)
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, channel="chrome")
            contexts, pages = [], []
            cookie_name, _, cookie_value = sv.cookie.partition("=")
            for a in accounts + [None]:
                ctx = browser.new_context(viewport={"width": 1366, "height": 900}, reduced_motion="reduce")
                ctx.add_cookies([{"name": cookie_name, "value": cookie_value, "url": base}])
                if a:
                    saved = {"id": a["pass"], "sig": a["sig"], "name": a["name"], "uid": a["id"], "authed": True, "reg": True}
                    ctx.add_init_script("localStorage.setItem('gq-pass', %s)" % json.dumps(json.dumps(saved)))
                p = ctx.new_page()
                p.on("pageerror", lambda error: errors.append(str(error)))
                p.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
                p.goto(base)
                p.wait_for_load_state("networkidle")
                assert p.locator('.module').count() == 18
                assert p.locator('#modCount').inner_text() == '18 MODULES', (p.locator('#modCount').inner_text(), errors)
                contexts.append(ctx)
                pages.append(p)
            host, guest, third, spectator = pages
            host.locator('[data-go="liar"]').first.click()
            host.locator("#liarCreate").click()
            host.locator(".liar-seat").first.wait_for()
            code = host.locator("#liarGame .g-code").inner_text()
            guest.goto(base + "/?liar=" + code + "&keep=1")
            guest.wait_for_function("!!JSON.parse(localStorage.getItem('gq-liar') || '{}').room")
            guest.locator(".liar-seat").nth(1).wait_for()
            assert "liar=" not in guest.url and "keep=1" in guest.url
            expect(host.locator('[data-liact="start"]')).to_be_enabled()
            host.locator('[data-liact="start"]').click()
            for p in (host, guest):
                expect(p.locator(".liar-hand .liar-card")).to_have_count(5)
            spectator.goto(base + "/?liar=" + code)
            spectator.wait_for_function("!!JSON.parse(localStorage.getItem('gq-liar') || '{}').room")
            expect(spectator.locator(".liar-hand .liar-card")).to_have_count(0)
            expect(spectator.locator('#liarGame .tbl-hint')).to_contain_text('观战')
            print("PASS 首页入口、双人开局、邀请清理、匿名观战与私密手牌")

            def state():
                token = json.loads(host.evaluate("localStorage.getItem('gq-liar')"))["token"]
                status, response = sv.get("/api/liar/state?room=%s&token=%s" % (code, token))
                assert status == 200, response
                return response["state"]

            def wait_revision(p, revision):
                p.evaluate("async () => { window.liarTest = (await import('/js/liar.js')).LIAR; }")
                p.wait_for_function("rev => window.liarTest.view && window.liarTest.view.Revision >= rev", arg=revision)

            # 在首轮判罚之前验暂离，避免随机第一枪直接结束双人局
            before = json.loads(host.evaluate("localStorage.getItem('gq-liar')"))
            hand_before = state()['You']['Hand']
            host.locator('[data-liact="exit"]').click()
            host.locator("#liarBack").wait_for()
            host.locator("#liarBack").click()
            host.locator(".liar-seat").first.wait_for()
            assert json.loads(host.evaluate("localStorage.getItem('gq-liar')")) == before
            assert state()['You']['Hand'] == hand_before
            host.reload()
            host.wait_for_load_state("networkidle")
            host.locator('[data-go="liar"]').first.click()
            host.locator(".liar-seat").first.wait_for()
            assert json.loads(host.evaluate("localStorage.getItem('gq-liar')")) == before
            print("PASS 暂离回桌与刷新保留原座位和手牌")

            balances = [sv.post('/api/pass/profile', {'pass': a['pass'], 'sig': a['sig']})[1]['pts'] for a in accounts]
            st = state()
            actor = pages[st["TurnSeat"]]
            expect(actor.locator("[data-licard]").first).to_be_enabled()
            actor.locator("[data-licard]").first.focus()
            actor.keyboard.press("Space")
            expect(actor.locator('[data-licard][aria-pressed="true"]')).to_have_count(1)
            # 下一拍轮询不能把当前牌的键盘焦点清掉
            actor.wait_for_function("document.activeElement.hasAttribute('data-licard')")
            actor.locator("#liarGame").screenshot(path=str(output / "desktop.png"))
            for width in (375, 390, 1920):
                actor.set_viewport_size({"width": width, "height": 900})
                actor.wait_for_function('w => innerWidth === w', arg=width)
                expect(actor.locator('.liar-hand .liar-card').first).to_be_visible()
                assert actor.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                widths = actor.locator(".liar-hand .liar-card").evaluate_all("els => els.map(e=>e.getBoundingClientRect().width)")
                assert all(w >= 44 for w in widths), widths
                assert actor.locator(".liar-hand .liar-card").evaluate_all("els => els.every(e=>e.getBoundingClientRect().left>=0 && e.getBoundingClientRect().right<=innerWidth)"), width
                if width == 390:
                    actor.locator("#liarGame").screenshot(path=str(output / "mobile.png"))
            actor.set_viewport_size({"width": 1366, "height": 900})
            actor.locator('[data-liact="play"]').click()
            wait_revision(actor, st["Revision"] + 1)
            next_st = state()
            caller = pages[next_st["TurnSeat"]]
            caller.locator('[data-liact="challenge"]').click()
            caller.locator(".liar-reveal").wait_for()
            assert caller.locator(".liar-shown .liar-card").count() == 1
            caller.locator("#liarGame").screenshot(path=str(output / "reveal.png"))
            print("PASS 键盘选牌、375/390/1920 宽布局、扣牌、质疑与揭牌判罚")

            # 每轮真实出牌 + 质疑，经过实际 5 秒揭牌窗口，直到最后一人存活
            for _ in range(48):
                st = state()
                wait_revision(host, st['Revision'])
                if st["Phase"] == "over":
                    break
                if st["Phase"] == "reveal":
                    host.wait_for_function("() => window.liarTest.view.Phase !== 'reveal'", timeout=10000)
                    continue
                actor = pages[st["TurnSeat"]]
                wait_revision(actor, st["Revision"])
                if st["Last"]:
                    actor.locator('[data-liact="challenge"]').click()
                else:
                    actor.locator("[data-licard]").first.click()
                    actor.locator('[data-liact="play"]').click()
                wait_revision(actor, st["Revision"] + 1)
            st = state()
            assert st["Phase"] == "over", st["Phase"]
            assert sum(p["Alive"] for p in st["Players"]) == 1
            winner_seat = st["WinnerSeat"]
            for i, a in enumerate(accounts[:2]):
                profile = sv.post('/api/pass/profile', {'pass': a['pass'], 'sig': a['sig']})[1]
                assert profile['pts'] == balances[i] + (8 if i == winner_seat else 0), profile['pts']
                assert profile['st']['liar_n'] == 1
                first = next(a for a in profile['ach'] if a['id'] == 'liar_first')
                assert first['unlocked'] == (i == winner_seat)
                wait_revision(pages[i], st['Revision'])
                expect(pages[i].locator('#liarGame .tbl-hint').filter(has_text='本局到账')).to_contain_text('+%d 分' % (8 if i == winner_seat else 0))
            reports = sv.get('/api/reports')[1]['reports']
            assert any('骗子酒馆活到了最后' in r['txt'] for r in reports), reports
            db = sqlite3.connect((Path(sv.dir) / 'plays.db').as_uri() + '?mode=ro', uri=True)
            try:
                rows = db.execute("SELECT result, score FROM plays WHERE game='liar'").fetchall()
                assert sorted(rows) == [('lose', 0), ('win', 8)], rows
            finally:
                db.close()
            print('PASS 终局实际积分、首次获胜成就、全局战报与逐人对局流水')
            host.locator('[data-liact="start"]').wait_for()
            host.locator("#liarGame").screenshot(path=str(output / "over.png"))
            host.locator('[data-liact="start"]').click()
            expect(host.locator(".liar-hand .liar-card")).to_have_count(5)
            assert state()["Round"] == 1
            print("PASS 完整对局、淘汰终局、再开一局")

            # 三人桌由非下家点击质疑，核对真实发起者与判罚对象
            tokens = []
            for i, a in enumerate(accounts):
                payload = {"name": a["name"], "pass": a["pass"], "sig": a["sig"]}
                if i:
                    payload["room"] = multi_code
                status, joined = sv.post("/api/liar/" + ("join" if i else "create"), payload)
                assert status == 200, joined
                multi_code = joined["room"]
                tokens.append(joined["token"])
            _, started = sv.post("/api/liar/start", {"room": multi_code, "token": tokens[0]})
            for i, p in enumerate((host, guest, third)):
                p.evaluate("saved => localStorage.setItem('gq-liar', JSON.stringify(saved))",
                           {"room": multi_code, "token": tokens[i]})
                p.goto(base + "/?liar=" + multi_code)
                p.wait_for_load_state("networkidle")
                expect(p.locator('.liar-hand .liar-card')).to_have_count(5)
                expect(p.locator('[data-liact="challenge"]')).to_have_count(0)
            st = started["state"]
            seat = st["TurnSeat"]
            actor = pages[seat]
            actor.locator('[data-licard]').first.click()
            actor.locator('[data-liact="play"]').click()
            wait_revision(actor, st["Revision"] + 1)
            played = sv.get("/api/liar/state?room=%s&token=%s" % (multi_code, tokens[seat]))[1]["state"]
            caller_seat = next(i for i in range(3) if i not in (seat, played["TurnSeat"]))
            caller = pages[caller_seat]
            for i, p in enumerate((host, guest, third)):
                wait_revision(p, played["Revision"])
                expect(p.locator('[data-liact="challenge"]')).to_have_count(0 if i == seat else 1)
                if i != played["TurnSeat"]:
                    expect(p.locator('[data-liact="play"]')).to_have_count(0)
            spectator.goto(base + "/?liar=" + multi_code)
            expect(spectator.locator('#liarGame .tbl-hint')).to_contain_text('观战')
            expect(spectator.locator('[data-liact="challenge"]')).to_have_count(0)
            caller.locator('[data-liact="challenge"]').click()
            caller.locator('.liar-reveal').wait_for()
            resolved = sv.get("/api/liar/state?room=%s&token=%s" % (multi_code, tokens[caller_seat]))[1]["state"]
            reveal = resolved["Reveal"]
            assert reveal["CallerSeat"] == caller_seat, reveal
            assert reveal["LoserSeat"] == (caller_seat if reveal["Honest"] else seat), reveal
            assert resolved["Players"][played["TurnSeat"]]["Shots"] == 0
            expect(caller.locator('[data-liact="challenge"]')).to_have_count(0)
            caller.locator('#liarGame').screenshot(path=str(output / 'nonturn-challenge.png'))
            print("PASS 三人非下家质疑、自身与观战禁用、实际发起者判罚")
            winner_page = pages[winner_seat]
            winner_page.locator('#view-liar [data-go="home"]').click()
            winner_page.locator('#myProfileGo').click()
            panel = winner_page.locator('#profPanel')
            for name in ('最后一杯', '你先别急', '这把我验了', '耐活王'):
                expect(panel.locator('.ach-tile b').filter(has_text=name)).to_be_visible()
            expect(panel.locator('.d-item').filter(has_text='骗子酒馆')).to_contain_text('存活到最后 1 / 1 局')
            wear = panel.locator('[data-wear="liar_first"]')
            expect(wear).to_be_enabled()
            wear.click()
            expect(panel.locator('[data-wear="liar_first"]')).to_have_text('佩戴中')
            panel.locator('.ach-tile').filter(has_text='耐活王').screenshot(path=str(output / 'survivor-achievement.png'))
            print('PASS 个人资料显示酒馆战绩、四个趣味成就与成就佩戴')
            assert not errors, errors
            print("PASS 页面运行时与控制台零错误")
            for ctx in contexts:
                ctx.close()
            browser.close()
    finally:
        sv.close()


if __name__ == "__main__":
    main()
