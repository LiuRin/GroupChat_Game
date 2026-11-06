# -*- coding: utf-8 -*-
"""gq.gacha -- 抽卡引擎（I-04 批次 C 自 app.py 收编 + 配置化多池）

概率 / 价格 / 重复返分 / 卡池成员全部出自 data/gacha.json（改配置 → 重启生效，
与 questions.json 同约定）。引擎只认配置：**加卡池 = 配置里加一节，不动代码**。

  - rates    稀有度→概率（顺序即累加序，最后一段兜底）
  - cost     "1"/"10" 单抽/十连价格
  - dupe_refund  重复返分（缺省 2）
  - cards    显式卡 id 列表（可选）；缺省 = stickers.json 按稀有度的分组
             （STICKER_POOL，空组回落全图鉴）——「限定池」以后在这里填 id
"""
import json
import os
import random

from gq.store import ROOT, STICKER_IDS, STICKER_POOL

CONF_PATH = os.path.join(ROOT, "data", "gacha.json")
with open(CONF_PATH, encoding="utf-8") as f:
    CONF = json.load(f)


def pool(name=None):
    """取卡池配置；name 缺省 = default_pool。不存在抛 KeyError。"""
    name = name or CONF.get("default_pool", "base")
    ent = CONF["pools"].get(name)
    if ent is None:
        raise KeyError("没有这个卡池：%s" % name)
    return name, ent


def cost(ent, n):
    return int(ent["cost"][str(n)])


def pick_rarity(ent):
    r, acc = random.random(), 0.0
    for name, rate in ent["rates"].items():
        acc += rate
        if r < acc:
            return name
    return list(ent["rates"])[-1]


def card_for(ent, rarity):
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
        members = STICKER_POOL.get(rarity) or sorted(STICKER_IDS)
    return random.choice(members)


def refund_for(ent, rarity):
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
    return den / num if num else 0.05


def showcase():
    """前端池列表与预览（/api/gacha/pools）：ssr = 锁池的 SSR 成员（UP 池预览用），
    回落型池（常驻）为 null——前端只给说明不给列表。"""
    out = []
    for name, ent in CONF["pools"].items():
        cards = ent.get("cards")
        ssr = cards.get("SSR") if isinstance(cards, dict) else None
        out.append({"name": name, "label": ent.get("label", name), "ssr": ssr,
                    "rates": ent.get("rates", {})})
    return {"default": CONF.get("default_pool", "base"), "pools": out}
