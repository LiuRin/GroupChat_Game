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
from unittest.mock import patch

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


def test_offline_apply_preserves_other_fields():
    """持独占锁的快照只保存一次，荣誉修改保留积分和其它记录。"""
    import ops
    data, pid = _data()
    data["passes"][pid]["pts"] = 115
    data["messages"] = [{"text": "keep"}]
    with patch.object(ops.app, "save_state") as save:
        st, got_pid, name, before, msg = ops._honor_apply(
            data, pid, {"color": "violet", "pre": "star", "post": None, "title": "内测"}, False)
    saved = data["passes"][pid]
    rec("停服荣誉修改：单次保存且保留积分和其它记录",
        st == "ok" and got_pid == pid and save.call_count == 1
        and saved["pts"] == 115 and saved["honor"]["c"] == "violet"
        and data["messages"] == [{"text": "keep"}])


def test_live_is_rejected_without_save():
    """旧 --live 用法明确拒绝，不再以读回重试假装并发安全。"""
    import ops
    data, pid = _data()
    with patch.object(ops.app, "save_state") as save:
        result = ops.cmd_honor(data, [pid, "--color", "rose", "--live"])
    rec("--live：拒绝且不写入荣誉或账本",
        result == 2 and not save.called and "honor" not in data["passes"][pid])


def test_nameplate_tier_style():
    """2026-11-17：佩戴铭牌 → 名字按档位变色 + ✨ 前缀；后台 honor 显式项优先。"""
    data, pid = _data()
    r = data["passes"][pid]
    r["cosmetics"] = {"nameplate": "rg_hand1e24"}
    h = honor_of(data, pid)
    rec("佩戴彩虹铭牌 → 名字 rainbow + ✨ 前缀",
        h == {"c": "rainbow", "pre": HONOR_SYMBOLS["glow"], "post": "", "t": "",
              "src": "nameplate"}, h)
    r["honor"] = {"c": "violet", "pre": "star"}
    h = honor_of(data, pid)
    rec("后台 honor 显式颜色/前缀覆盖铭牌默认值",
        h == {"c": "violet", "pre": HONOR_SYMBOLS["star"], "post": "", "t": ""}, h)
    r["cosmetics"] = {"nameplate": "mj_kokushi"}
    r["honor"] = {}
    h = honor_of(data, pid)
    rec("麻将金铭牌 → 金色 + ✨", h == {"c": "gold", "pre": HONOR_SYMBOLS["glow"],
                                      "post": "", "t": "", "src": "nameplate"}, h)
    r["cosmetics"] = {"nameplate": "not_a_nameplate"}
    rec("非铭牌 id 不产生名字装饰", honor_of(data, pid) is None)


def main():
    for fn in (test_none_when_absent, test_full_combo, test_invalid_tokens_dropped,
               test_title_sanitize, test_set_partial_keep, test_set_reject_bad,
               test_clear, test_text_summary, test_offline_apply_preserves_other_fields,
               test_live_is_rejected_without_save, test_nameplate_tier_style):
        try:
            fn()
        except Exception:
            rec(fn.__name__ + " 异常", False, traceback.format_exc())
    bad = [x for x in ST.RESULTS if not x[1]]
    print("\n%d/%d PASS" % (len(ST.RESULTS) - len(bad), len(ST.RESULTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
