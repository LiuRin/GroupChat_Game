#!/usr/bin/env python
"""P2-14/15/16/18 注册门禁与维护开关的隔离 HTTP 回归

复用 scenario_tests.Srv 的临时状态、日志和端口，不读写真实账本
用法：python p2_access_tests.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scenario_tests as ST


def credentials(account):
    return {"pass": account["pass"], "sig": account["sig"]}


def test_access(sv):
    accounts = [ST._acc(sv, "p2_user%d" % i, "P2User%d" % i) for i in range(8)]
    _, anonymous = sv.post("/api/pass/boot", {})
    anon = credentials(anonymous)
    host = credentials(accounts[0])

    _, created = sv.post("/api/lianli/create", dict(host, name="LianliHost"))
    code = created["room"]
    status, response = sv.post("/api/lianli/join", dict(anon, room=code, name="Anonymous"))
    ST.rec("P2 连连看大厅匿名入座需要注册",
           status == 403 and response.get("needRegister") is True)
    status, _ = sv.post("/api/lianli/start", {"room": code, "token": created["token"]})
    assert status == 200
    status, response = sv.post("/api/lianli/join", dict(anon, room=code, name="Anonymous"))
    ST.rec("P2 连连看局中匿名补位需要注册",
           status == 403 and response.get("needRegister") is True)
    for account in accounts[1:4]:
        status, response = sv.post("/api/lianli/join",
                                   dict(credentials(account), room=code, name=account["name"]))
        assert status == 200 and response.get("token")
    status, response = sv.post("/api/lianli/join", dict(anon, room=code, name="Anonymous"))
    ST.rec("P2 连连看满员允许匿名观战",
           status == 200 and response.get("spectator") is True and not response.get("token"))
    ST._edit_state(sv, lambda data: data["lianli"]["rooms"][code]["players"][-1].update({"left": True}))
    status, response = sv.post("/api/lianli/join", dict(anon, room=code, name="Anonymous"))
    ST.rec("P2 连连看有离场行时仍按活跃座位拦截匿名补位",
           status == 403 and response.get("needRegister") is True)

    _, created = sv.post("/api/duel/create", dict(host, name="DuelHost"))
    code = created["room"]
    for i, account in enumerate(accounts[1:], 2):
        if i >= 3:
            status, response = sv.post("/api/duel/join", dict(anon, room=code, name="Anonymous"))
            ST.rec("P2 手速第 %d 个座位拒绝匿名入座" % i,
                   status == 403 and response.get("needRegister") is True)
        status, response = sv.post("/api/duel/join",
                                   dict(credentials(account), room=code, name=account["name"]))
        assert status == 200 and response.get("token")
    status, response = sv.post("/api/duel/join", dict(anon, room=code, name="Anonymous"))
    ST.rec("P2 手速满八人允许匿名观战",
           status == 200 and response.get("spectator") is True and not response.get("token"))

    _, created = sv.post("/api/gomoku/create", dict(host, name="GomokuHost"))
    code = created["room"]
    _, spectator = sv.post("/api/gomoku/join", dict(anon, room=code, name="Anonymous", spec=True))
    status, response = sv.post("/api/gomoku/takeover",
                               {"room": code, "token": spectator["spec"], "seat": "white"})
    ST.rec("P2 五子棋匿名观众不能接盘入座",
           status == 403 and response.get("needRegister") is True)
    _, spectator = sv.post("/api/gomoku/join",
                            dict(credentials(accounts[1]), room=code, name="Registered", spec=True))
    status, response = sv.post("/api/gomoku/takeover",
                               {"room": code, "token": spectator["spec"], "seat": "white"})
    ST.rec("P2 五子棋注册观众只带观战凭证可以接盘",
           status == 200 and response.get("color") == "white"
           and sv.read_state()["gomoku"]["rooms"][code]["seatPass"]["white"] == accounts[1]["pass"])

    ST._edit_state(sv, lambda data: data.setdefault("maintenance", {}).update(
        {"gomoku": {"on": True, "reason": "P2 maintenance test"}}))
    status, response = sv.get("/api/gomoku/state?room=" + code)
    ST.rec("P2 五子棋维护拦截状态查询", status == 503 and response.get("maintenance") is True)
    for action, payload in (
        ("create", dict(host, name="Maintenance")),
        ("join", dict(credentials(accounts[2]), room=code, name="Maintenance")),
        ("move", {"room": code, "token": created["token"], "x": 7, "y": 7}),
    ):
        status, response = sv.post("/api/gomoku/" + action, payload)
        ST.rec("P2 五子棋维护拦截 " + action, status == 503 and response.get("maintenance") is True)
    ST._edit_state(sv, lambda data: data["maintenance"]["gomoku"].update({"on": False}))
    status, _ = sv.get("/api/gomoku/state?room=" + code)
    ST.rec("P2 五子棋关闭维护后恢复查询", status == 200)


def main():
    sv = ST.Srv()
    try:
        test_access(sv)
    finally:
        sv.close()
    failed = [result for result in ST.RESULTS if not result[1]]
    print("%d/%d PASS" % (len(ST.RESULTS) - len(failed), len(ST.RESULTS)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
