#!/usr/bin/env python
"""荣誉标识批测试（2026-11-15 用户拍板：表彰积极测试的群友）。

覆盖：白名单（颜色/符号）/ 非法 token 丢弃不猜 / 称号清洗与 8 字裁断 /
后台授予的部分更新（只换颜色不清其它）/ 非法值拒绝且不改记录 / --clear /
honor_text 摘要。浏览器侧的下发与渲染由 .tmp/honor-check/verify.py 负责。

隔离红线：只碰内存 dict，不读写真实 state.json / plays.db（本文件不需要服务器）。
用法：python tests/honor_tests.py   全绿退出码 0，任何 FAIL 退出码 1。
"""
import os
import sys
import traceback

try:
    sys.stdout.reconfigure(errors="backslashreplace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scenario_tests as ST
from gq.points import (HONOR_COLORS, HONOR_SYMBOLS, HONOR_TITLE_MAX,
                       honor_of, honor_text, set_honor)


def rec(name, ok, extra=""):
    """scenario_tests.rec 的包：detail 强制转字符串（它内部是字符串拼接）。"""
    ST.rec(name, ok, "" if extra == "" else str(extra))


def _data(honor=None):
    rec_ = {"pts": 0, "owned": [], "name": "测试群友"}
    if honor is not None:
        rec_["honor"] = honor
    return {"passes": {"p" * 32: rec_}}, "p" * 32


def test_none_when_absent():
    data, pid = _data()
    rec("没有 honor 字段 → honor_of 返回 None", honor_of(data, pid) is None)
    rec("未知 pid / 空 pid 返回 None",
        honor_of(data, "x" * 32) is None and honor_of(data, None) is None)


def test_full_combo():
    data, pid = _data({"c": "violet", "pre": "star", "post": "crown", "t": "内测老兵"})
    h = honor_of(data, pid)
    rec("四项齐全：颜色/前缀/后缀/称号原样下发",
        h == {"c": "violet", "pre": HONOR_SYMBOLS["star"], "post": HONOR_SYMBOLS["crown"],
              "t": "内测老兵"}, h)


def test_invalid_tokens_dropped():
    data, pid = _data({"c": "red;background:url(x)", "pre": "nope", "post": "<script>", "t": ""})
    rec("非法颜色/符号一律丢弃（不猜、不回显）→ 空荣誉 = None", honor_of(data, pid) is None)
    data, pid = _data({"c": "amber", "pre": "bogus", "t": "<b>老兵</b>"})
    h = honor_of(data, pid)
    rec("合法颜色保留、非法前缀丢弃、称号去尖括号",
        h == {"c": "amber", "pre": "", "post": "", "t": "b老兵/b"}, h)


def test_title_sanitize():
    data, pid = _data({"t": "一二三四五六七八九十"})
    h = honor_of(data, pid)
    rec("称号裁到 8 字", bool(h) and len(h["t"]) == HONOR_TITLE_MAX, h)
    data, pid = _data({"t": "  \x00\n "})
    rec("称号只有空白/控制字符 → 当没有", honor_of(data, pid) is None)


def test_set_partial_keep():
    data, pid = _data()
    r = data["passes"][pid]
    ok, _ = set_honor(r, color="violet")
    rec("首次授予颜色成功", ok and r.get("honor") == {"c": "violet"}, r.get("honor"))
    ok, _ = set_honor(r, pre="star", title="老兵")
    rec("后续只加前缀/称号时保留已有颜色",
        ok and r["honor"] == {"c": "violet", "pre": "star", "t": "老兵"}, r.get("honor"))
    ok, _ = set_honor(r, color="")
    rec("传空串 = 清掉该项（其它保留）",
        ok and r["honor"] == {"pre": "star", "t": "老兵"}, r.get("honor"))


def test_set_reject_bad():
    data, pid = _data({"c": "mint"})
    r = data["passes"][pid]
    before = dict(r["honor"])
    ok, msg = set_honor(r, color="purple")
    rec("非法颜色被拒 + 记录不变", (not ok) and r["honor"] == before and "颜色" in msg, msg)
    ok, msg = set_honor(r, post="skull")
    rec("非法后缀被拒 + 记录不变", (not ok) and r["honor"] == before, msg)


def test_clear():
    data, pid = _data({"c": "sky", "pre": "spark"})
    r = data["passes"][pid]
    ok, _ = set_honor(r, clear=True)
    rec("--clear 清空整条荣誉", ok and "honor" not in r)
    ok, _ = set_honor(r, color="rose")
    ok2, _ = set_honor(r, title="测试")
    rec("清空后仍可重新授予", ok and ok2 and r["honor"].get("c") == "rose", r.get("honor"))


def test_text_summary():
    data, pid = _data({"c": "amber", "pre": "fire", "t": "内测"})
    r = data["passes"][pid]
    t = honor_text(r)
    rec("honor_text 摘要包含颜色/前缀/称号",
        "颜色=amber" in t and "前缀=fire(" in t and "称号=内测" in t, t)
    rec("无荣誉时摘要为（无）", honor_text({}) == "(无)")


def _patch_store(ops, initial, persist_on):
    """把 ops.app 的读写换成内存假 store：第 N 次写盘「被服务端整份写盘冲掉」。

    persist_on = None 表示永远落盘；传一组序号表示只有这些次写盘真的生效，
    其余次写盘静默丢失（模拟「服务先 load 旧副本 → 我们写 → 服务再 save」）。
    """
    import copy
    store = {"data": copy.deepcopy(initial), "saves": [0]}
    orig = (ops.app.load_state, ops.app.save_state)

    def load():
        return copy.deepcopy(store["data"])

    def save(d):
        store["saves"][0] += 1
        n = store["saves"][0]
        if persist_on is not None and n not in persist_on:
            return
        store["data"] = copy.deepcopy(d)

    ops.app.load_state, ops.app.save_state = load, save
    return store, orig


def test_live_retry_after_overwrite():
    """--live 热改：第一次写盘被并发整份写盘冲掉 → 读回发现丢了 → 自动重写成功。"""
    import ops
    pid = "l" * 32
    initial = {"passes": {pid: {"name": "热改君"}}, "users": {}}
    store, orig = _patch_store(ops, initial, persist_on=[2])
    try:
        st, got_pid, name, before, msg = ops._honor_apply(
            "热改君", {"color": "violet", "pre": "star", "post": None, "title": "热改"},
            False, True)
    finally:
        ops.app.load_state, ops.app.save_state = orig
    saved = (store["data"]["passes"][pid] or {}).get("honor") or {}
    rec("--live：写盘被冲掉后自动重写并确认（重试 1 次）",
        st == "ok" and store["saves"][0] == 2 and saved.get("c") == "violet",
        {"status": st, "saves": store["saves"][0], "saved": saved})


def test_live_gives_up_loudly():
    """--live 一直抢不到（模拟服务端每 100ms 都在整份覆盖）→ 必须明确报 lost，不假装成功。"""
    import ops
    pid = "l" * 32
    initial = {"passes": {pid: {"name": "抢不过君"}}, "users": {}}
    store, orig = _patch_store(ops, initial, persist_on=[])
    try:
        st, got_pid, name, before, msg = ops._honor_apply(
            "抢不过君", {"color": "rose", "pre": None, "post": None, "title": None},
            False, True)
    finally:
        ops.app.load_state, ops.app.save_state = orig
    rec("--live：4 次都被覆盖时报 lost（不谎报成功）",
        st == "lost" and store["saves"][0] == 4, {"status": st, "saves": store["saves"][0]})


def main():
    for fn in (test_none_when_absent, test_full_combo, test_invalid_tokens_dropped,
               test_title_sanitize, test_set_partial_keep, test_set_reject_bad,
               test_clear, test_text_summary, test_live_retry_after_overwrite,
               test_live_gives_up_loudly):
        try:
            fn()
        except Exception:
            rec(fn.__name__ + " 异常", False, traceback.format_exc())
    bad = [x for x in ST.RESULTS if not x[1]]
    print("\n%d/%d PASS" % (len(ST.RESULTS) - len(bad), len(ST.RESULTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
