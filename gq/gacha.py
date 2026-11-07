# -*- coding: utf-8 -*-
"""gq.gacha -- 抽卡引擎（I-04 批次 C 自 app.py 收编 + 配置化多池）

概率 / 价格 / 重复返分 / 卡池成员全部出自 data/gacha.json（改配置 → 重启生效，
与 questions.json 同约定）。引擎只认配置：**加卡池 = 配置里加一节，不动代码**。

  - rates    稀有度→概率（顺序即累加序，最后一段兜底）
  - cost     "1"/"10" 单抽/十连价格
  - dupe_refund  重复返分（缺省 2）
  - cards    显式卡 id 列表（可选）；缺省 = stickers.json 按稀有度的分组
             （STICKER_POOL，空组回落全图鉴）——「限定池」以后在这里填 id

最容易踩的三点：`data/gacha.json` 只在 import 时读一次（运行中改了不生效）；`rates`
的书写顺序就是抽取优先级；`cards` 用 dict 时缺某个稀有度不会被挡，而是回落全图鉴。
"""
import json
import os
import random

from gq.store import ROOT, STICKER_IDS, STICKER_POOL

CONF_PATH = os.path.join(ROOT, "data", "gacha.json")
# import 期一次性读入（与题库/表情包同约定）：文件缺失直接起不来，运行中改配置无效
with open(CONF_PATH, encoding="utf-8") as f:
    CONF = json.load(f)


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


def showcase():
    """前端池列表与预览（/api/gacha/pools）：ssr = 锁池的 SSR 成员（UP 池预览用），
    回落型池（常驻）为 null——前端只给说明不给列表。"""
    out = []
    for name, ent in CONF["pools"].items():
        cards = ent.get("cards")
        ssr = cards.get("SSR") if isinstance(cards, dict) else None
        # rates 原样下发给前端展示概率表，不做归一化：配置写错要能一眼看出来
        out.append({"name": name, "label": ent.get("label", name), "ssr": ssr,
                    "rates": ent.get("rates", {})})
    return {"default": CONF.get("default_pool", "base"), "pools": out}
