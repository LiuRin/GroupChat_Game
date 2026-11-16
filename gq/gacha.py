# -*- coding: utf-8 -*-
"""gq.gacha -- 抽卡引擎（I-04 批次 C 自 app.py 收编 + 配置化多池）

概率 / 价格 / 重复返分 / 卡池成员全部出自 data/gacha.json（进程启动读一次；
运行中的变更由 refresh() 热刷新，由 gq.store.refresh_master 在请求入口转发）。
引擎只认配置：**加卡池 = 配置里加一节，不动代码**。

  - rates    稀有度→概率（顺序即累加序，最后一段兜底）
  - cost     "1"/"10" 单抽/十连价格
  - dupe_refund  重复返分（缺省 2）
  - cards    显式卡 id 列表（可选）；缺省 = stickers.json 按稀有度的分组
             （STICKER_POOL，空组回落全图鉴）——「限定池」以后在这里填 id

最容易踩的三点：`data/gacha.json` 运行中改了会经 refresh() 热生效，但**旧池删池/改池名
没有契约保护**（只有 stickers/questions/personalities 有「旧 id 只增不减」契约），
大改卡池结构仍建议停服改；`rates`
的书写顺序就是抽取优先级；`cards` 用 dict 时缺某个稀有度不会被挡，而是回落全图鉴。
"""
import json
import os
import random

from gq import store as _store
from gq.store import ROOT, STICKER_DATA, STICKER_IDS, STICKER_POOL, _refresh_log

CONF_PATH = os.path.join(ROOT, "data", "gacha.json")
JOKERS_PATH = os.path.join(ROOT, "data", "rogue_jokers.json")
# import 期一次性读入（进程启动的原始加载）；运行中的变更由 refresh() 热刷新
with open(CONF_PATH, encoding="utf-8") as f:
    CONF = json.load(f)
# 表情包稀有度表（joker_fx 的 tier 从这里派生）：随 stickers.json 一起被 refresh() 重算
_STICKER_RARITY = {}
for _c in STICKER_DATA:
    if isinstance(_c, dict) and _c.get("id") is not None:
        _STICKER_RARITY[str(_c["id"])] = str(_c.get("rarity") or "")

# refresh() 自己的 mtime 缓存（与 store._master_mtimes 分开：gacha.json 不归 store 管）
_refresh_mtimes = {}


def _refresh_check(path, fn):
    """mtime 变了才执行 fn；无论成败记下 mtime（同一份坏文件不反复重读刷日志）。"""
    try:
        m = os.stat(path).st_mtime_ns
    except OSError:
        return
    if m == _refresh_mtimes.get(path):
        return
    _refresh_mtimes[path] = m
    fn()


def refresh():
    """gacha 配置热刷新（由 gq.store.refresh_master 在请求入口转发，永不抛异常）。

    - gacha.json 变 → CONF **原地更新**（clear()+update()）：app.py 与本模块全是
      直接引用 CONF / 从 CONF 派生的池条目，换新对象旧引用看不见。
    - stickers.json 变 → _STICKER_RARITY **原地重算**（贴纸表刚被 store 刷过或被
      契约拒绝；拒绝时表内容没变，重算是无害 no-op）。
    读失败 / 结构不对沿用旧配置只打一行日志；请求入口不该被配置文件搞挂。
    """
    # 路径经 _store.STICKERS 调用期取：路径常量可能在隔离测试里被指到临时副本，
    # 这里不能像数据容器那样靠 import 期绑定
    _refresh_check(_store.STICKERS, _rebuild_rarity)
    _refresh_check(CONF_PATH, _reload_conf)


def _rebuild_rarity():
    _STICKER_RARITY.clear()
    for c in STICKER_DATA:
        if isinstance(c, dict) and c.get("id") is not None:
            _STICKER_RARITY[str(c["id"])] = str(c.get("rarity") or "")


def _reload_conf():
    try:
        with open(CONF_PATH, encoding="utf-8") as f:
            new = json.load(f)
    except (ValueError, OSError) as e:
        _refresh_log("gacha.json 读取失败，沿用旧配置：%s" % e)
        return
    if not isinstance(new, dict) or not isinstance(new.get("pools"), dict) or not new["pools"]:
        _refresh_log("gacha.json 结构不对（缺 pools），拒绝刷新（保持旧配置）")
        return
    CONF.clear()
    CONF.update(new)


def pool(name=None):
    """取卡池配置；name 缺省 = default_pool。不存在抛 KeyError。"""
    name = name or CONF.get("default_pool", "base")
    ent = CONF["pools"].get(name)
    if ent is None:
        # 抛 KeyError 而不是回落默认池：池名写错要立刻暴露，不能静默按别的池价格扣分
        raise KeyError("没有这个卡池：%s" % name)
    return name, ent


def cost(ent, n):
    """单抽（n=1）/ 十连（n=10）的价格；配置的键是字符串 "1"/"10"，写成数字会 KeyError。"""
    return int(ent["cost"][str(n)])


def pick_rarity(ent):
    """按 rates 的顺序累加抽稀有度；顺序即优先级，最后一段兜底。"""
    r, acc = random.random(), 0.0
    for name, rate in ent["rates"].items():
        acc += rate
        if r < acc:
            return name
    # 浮点累加可能凑不满 1.0：落进缝里的概率归最后一档，所以最后一档永远抽得到
    return list(ent["rates"])[-1]


def card_for(ent, rarity):
    """在指定稀有度内等概率取一张卡；同稀有度重复不降权（纯随机，靠 dupe_refund 补偿）。"""
    # 池成员：cards 为 dict 时按稀有度取（如 {"SSR": ["39",...]}，UP 池不歪的关键）；
    # list 则全稀有度共用；缺省回落 stickers.json 的稀有度分组
    cards = ent.get("cards")
    if isinstance(cards, dict):
        members = cards.get(rarity)
    elif cards:
        members = cards
    else:
        members = None
    if members is None:
        # 图鉴里没有这个稀有度就回落全图鉴：旧配置加新档不会 500，但会抽到别档的卡
        members = STICKER_POOL.get(rarity) or sorted(STICKER_IDS)
    return random.choice(members)


def refund_for(ent, rarity):
    """该稀有度的重复返分；配置里没写这个稀有度就用 2 分。"""
    return int(ent.get("dupe_refund", {}).get(rarity, 2))


def luck_base(st):
    """欧气指数的分母基准：按玩家实际抽各池的次数加权该池 SSR 面值。
    硬编码 0.05 的话，纯抽 UP 池（SSR 10%）的玩家指数恒 ≈2.0，被系统盖章
    「双倍欧皇」，欧非榜系统性失真；没分池记录的老账号回落 0.05。"""
    num = den = 0.0
    for name, ent in CONF["pools"].items():
        pn = st.get("gacha_n_" + name, 0)
        if pn:
            num += pn
            den += pn * float(ent.get("rates", {}).get("SSR", 0.05))
    # 返回值是「该玩家的 SSR 基准概率」，欧气指数 = 实际 SSR 率 ÷ 它；0.05 是没分池记录时的假设
    return den / num if num else 0.05


def joker_fx():
    """贴纸 id → {name, desc, tier}：前端卡池/抽卡/图鉴的效果行（2026-11-15 拍板）。

    **每次调用现读** data/rogue_jokers.json：文件很小，且并行批次会持续往里加卡，
    import 期缓存会让新卡在重启前一直显示「下版本更新」。读坏/缺失回落空表——
    抽卡展示不能因为小丑表坏掉就 500。未映射的贴纸不出现，前端按未映射显示。
    tier 优先取小丑条目自带 tier，否则从 stickers.json 的稀有度派生。
    """
    try:
        with open(JOKERS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
    except (ValueError, OSError):
        return {}
    rows = raw.get("jokers") if isinstance(raw, dict) else raw
    out = {}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        sid = r.get("sticker")
        if sid is None:
            continue
        sid = str(sid)
        if len(sid) == 1 and sid.isdigit():   # 配置写 "7" 与 "07" 等价
            sid = "0" + sid
        out[sid] = {"name": str(r.get("name") or ""),
                    "desc": str(r.get("desc") or ""),
                    "tier": str(r.get("tier") or _STICKER_RARITY.get(sid, ""))}
    return out


def showcase():
    """前端池列表与预览（/api/gacha/pools）：ssr = 锁池的 SSR 成员（UP 池预览用），
    回落型池（常驻）为 null——前端只给说明不给列表。
    locks = 该池**显式锁定**的稀有度→张数（没锁的稀有度按 pick_card 的口径回落全图鉴），
    前端用它算「本池到底有多大」：不锁时只能按 104 张全图鉴说，UP 池就会和
    「SSR 必出本弹 N 张」自相矛盾（2026-11-16 修）。
    joker_fx 是与池无关的全局贴纸→小丑效果映射（见 joker_fx 的现读约定）。"""
    out = []
    for name, ent in CONF["pools"].items():
        cards = ent.get("cards")
        ssr = cards.get("SSR") if isinstance(cards, dict) else None
        locks = ({r: len(v) for r, v in cards.items() if v}
                 if isinstance(cards, dict) else None)
        # rates 原样下发给前端展示概率表，不做归一化：配置写错要能一眼看出来
        out.append({"name": name, "label": ent.get("label", name), "ssr": ssr,
                    "locks": locks, "rates": ent.get("rates", {})})
    return {"default": CONF.get("default_pool", "base"), "pools": out,
            "joker_fx": joker_fx()}
