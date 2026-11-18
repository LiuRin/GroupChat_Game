# -*- coding: utf-8 -*-
"""gq.points -- 经济层（P0 重构步骤 3，从 app.py 原样搬出）

含：通行证记账（pass_record / grant_daily / 每日计数重置）、生涯统计助手
（st_inc / st_min）、段位表与段位函数、成就定义与评估（check_ach）、
战报（add_report）与显示名解析（pass_display / report_fix_names）。

最易踩：本模块只改内存 dict，持 LOCK 与 save_state 一律是调用方的事；
重复性发分必须过 grant_repeat（R1 的唯一匿名拦截 + R2 的唯一 0.3 系数都在那里）；
一次性、玩家间转移、消费返还按下面的约定不走曲线。
"""
import re
import time

from gq.store import STICKER_IDS, registered_pass, today
from gq.economy import record as economy_record


# 外观槽位（I-02/I-04 批次 C）：按 slot 建模，**别写死成单个 avatar 字段**——
# 头像框 / 名片背景 / 聊天气泡 / 称号样式以后各占一个槽，模型不用动。
# 素材来源现只开了贴纸（I-02 决策分叉①），上传图片是后续批次。
# I-12 加两个佩戴槽：nameplate=铭牌（稀有役成就），badge=普通成就。
APPEARANCE_SLOTS = ("avatar", "nameplate", "badge")

# 铭牌清单：前端 boot.js 的 NP_ACH 与 achfx.js 的 NP 必须同步（三处一致）。
# 系统层不能 import 游戏层（validate.py 的架构卫生只管单向，反向依赖同样不许），所以在这里显式列；
# 一致性由 .tmp 单测与 docs 兜住（改动任一处都要同步另两处）。
NAMEPLATE_IDS = frozenset(("mj_chinitsu", "mj_kokushi", "mj_kokushi13", "mj_chuuren", "mj_chinroto",
                           "mj_ryuisou", "mj_tsuisou", "mj_daisangen", "mj_suuankou",
                           "mj_suuankou_tanki", "mj_tenhou", "mj_chiihou",
                           "gkai_d5_white",
                           # 肉鸽 v4 五档（2026-11-18 ROGUE-CC-V4 §2）：铜以上全部可佩戴。
                           # rg_stake_green/purple/gold、rg_cc_risk3/5、rg_endless5 是已有
                           # id 改档位（id 不动保护已解锁记录），其余为本批新增。
                           "rg_hand1e10", "rg_hand1e14", "rg_hand1e20", "rg_hand1e24",
                           "rg_stake_green", "rg_stake_purple", "rg_stake_gold", "rg_stake_crown",
                           "rg_chal_bronze", "rg_chal_silver", "rg_chal_gold", "rg_chal_rainbow",
                           "rg_cc_risk3", "rg_cc_risk5", "rg_cc_risk9", "rg_cc_risk13",
                           "rg_endless5", "rg_endless10", "rg_endless11", "rg_endless12",
                           "rg_deck_all", "rg_pure"))

# 铭牌档位（2026-11-17 用户拍板；2026-11-18 v4 五档扩展）：铜/银/金/彩虹四档，
# 只影响铭牌揭幕与展示配色。麻将 12 枚稀有役保持金；五子棋「执白传说」降铜；
# 肉鸽按 ROGUE-CC-V4 §2/§4 全表入档（rg_hand1e14/20/24 维持银/金/彩虹不动，
# 等玩家峰值数据出来再调价）。没列出的成就 = 普通 toast，不参与铭牌档位。
ACH_TIERS = {
    **{k: "gold" for k in ("mj_chinitsu", "mj_kokushi", "mj_kokushi13", "mj_chuuren",
                           "mj_chinroto", "mj_ryuisou", "mj_tsuisou", "mj_daisangen",
                           "mj_suuankou", "mj_suuankou_tanki", "mj_tenhou", "mj_chiihou")},
    "gkai_d5_white": "bronze",
    # 肉鸽 v4 五档（RW 难度奖励层 + 无尽重标）
    "rg_hand1e10": "bronze",
    "rg_hand1e14": "silver",
    "rg_hand1e20": "gold",
    "rg_hand1e24": "rainbow",
    "rg_stake_green": "bronze",
    "rg_stake_purple": "silver",
    "rg_stake_gold": "gold",
    "rg_stake_crown": "rainbow",
    "rg_chal_bronze": "bronze",
    "rg_chal_silver": "silver",
    "rg_chal_gold": "gold",
    "rg_chal_rainbow": "rainbow",
    "rg_cc_risk3": "bronze",
    "rg_cc_risk5": "silver",
    "rg_cc_risk9": "gold",
    "rg_cc_risk13": "rainbow",
    "rg_endless5": "bronze",
    "rg_endless10": "silver",
    "rg_endless11": "gold",
    "rg_endless12": "rainbow",
    "rg_deck_all": "gold",
    "rg_pure": "silver",
}

# ---- 荣誉标识（2026-11-15 用户拍板：表彰积极测试的群友）----
# 定位：**后台专属**装饰——只能 ops.py / 直接改 state.json 授予，用户侧
# /api/pass/appearance 不开放这个字段（这就是「只有后台改数据才有」的实现）。
# 四项可独立组合：名字颜色 c / 前缀符号 pre / 后缀符号 post / 称号 t。
# 安全口径：颜色与符号都是**令牌白名单**，服务端只下发字典内的字符（前端仍会 esc，
# 双保险）；符号用单字符 glyph 而非 emoji——跨端宽度稳定，不会把座位名撑开。
# 数据库形状：passes[pid]["honor"] = {"c":"violet","pre":"star","post":"crown","t":"内测老兵"}
HONOR_COLORS = ("amber", "violet", "mint", "sky", "rose",
                "bronze", "silver", "gold", "rainbow")
HONOR_SYMBOLS = {
    "star": "✦", "spark": "✧", "glow": "✨", "crown": "♛", "fire": "⚡", "flask": "⚗",
    "heart": "♥", "leaf": "❀", "note": "♪", "gear": "⚙", "flag": "⚑",
}
HONOR_TITLE_MAX = 8


def _honor_title(raw):
    """称号清洗：只留可打印字符、去尖括号、裁到 8 字（防注入 + 防撑破座位名）。"""
    return "".join(ch for ch in str(raw or "")
                   if ch.isprintable() and ch not in "<>")[:HONOR_TITLE_MAX].strip()


def honor_of(data, pid):
    """读取名字装饰 → {"c","pre","post","t"}；没有或全非法返回 None。

    2026-11-17：佩戴铭牌（nameplate 槽）也参与名字装饰——按 ACH_TIERS 的档位
    给颜色 + 前缀 ✨；后台 honor 同项优先（显式授予的 c/pre 覆盖铭牌默认值）。
    只读、只回显白名单内的值（非法 token 直接丢弃，不猜）；pre/post 下发的是
    HONOR_SYMBOLS 里的字符本身，前端拿到后仍需 esc。
    """
    if not pid:
        return None
    rec = (data.get("passes") or {}).get(pid)
    h = rec.get("honor") if isinstance(rec, dict) else None
    h = h if isinstance(h, dict) else {}
    tier = ""
    if isinstance(rec, dict):
        worn = (rec.get("cosmetics") or {}).get("nameplate")
        tier = ACH_TIERS.get(str(worn or "")) or ""
    color = h.get("c") if h.get("c") in HONOR_COLORS else (tier or "")
    pre = HONOR_SYMBOLS.get(str(h.get("pre") or ""), "")
    if not pre and tier:
        pre = HONOR_SYMBOLS["glow"]      # 铭牌默认前缀：✨
    post = HONOR_SYMBOLS.get(str(h.get("post") or ""), "")
    title = _honor_title(h.get("t"))
    if not (color or pre or post or title):
        return None
    out = {"c": color, "pre": pre, "post": post, "t": title}
    if tier and not (h.get("c") or h.get("pre") or h.get("post") or title):
        out["src"] = "nameplate"     # 纯铭牌派生：前端不弹「站主授予」揭幕
    return out


def set_honor(rec, color=None, pre=None, post=None, title=None, clear=False):
    """后台授予/修改荣誉标识 → (ok, msg)。clear=True 先清空再按参数写。

    未提供的项保持原值（方便只换颜色）；传空串表示清掉该项；非法颜色/符号直接拒绝，
    不做静默降级——后台命令打错了要能看出来。
    """
    if clear:
        rec.pop("honor", None)
        if color is None and pre is None and post is None and title is None:
            return True, "已清空荣誉标识"
    h = dict(rec.get("honor") or {})
    if color is not None:
        if color and color not in HONOR_COLORS:
            return False, "颜色只能是：%s" % " / ".join(HONOR_COLORS)
        h["c"] = color
    if pre is not None:
        if pre and pre not in HONOR_SYMBOLS:
            return False, "前缀符号只能是：%s" % " / ".join(HONOR_SYMBOLS)
        h["pre"] = pre
    if post is not None:
        if post and post not in HONOR_SYMBOLS:
            return False, "后缀符号只能是：%s" % " / ".join(HONOR_SYMBOLS)
        h["post"] = post
    if title is not None:
        t = _honor_title(title)
        if title and not t:
            return False, "称号不能只有控制字符（最多 %d 字）" % HONOR_TITLE_MAX
        h["t"] = t
    h = {k: v for k, v in h.items() if v}
    if h:
        rec["honor"] = h
        return True, "已设置荣誉标识 %s" % h
    rec.pop("honor", None)
    return True, "已清空荣誉标识"


def honor_text(rec):
    """给 ops.py 打印用的一行摘要。"""
    h = (rec or {}).get("honor") or {}
    if not h:
        return "(无)"
    bits = []
    if h.get("c"):
        bits.append("颜色=%s" % h["c"])
    if h.get("pre"):
        bits.append("前缀=%s(%s)" % (h["pre"], HONOR_SYMBOLS.get(h["pre"], "?")))
    if h.get("post"):
        bits.append("后缀=%s(%s)" % (h["post"], HONOR_SYMBOLS.get(h["post"], "?")))
    if h.get("t"):
        bits.append("称号=%s" % h["t"])
    return "、".join(bits)


def avatar_of(data, pid):
    """玩家头像贴纸 id（I-03）：未登录 / 未设置返回 ""，前端兜底昵称首字。"""
    if not pid:
        return ""
    rec = data.get("passes", {}).get(pid)
    av = (rec.get("cosmetics") or {}).get("avatar") if rec else None
    return av or ""


def nameplate_of(data, pid):
    """佩戴中的铭牌显示名（I-31③）：没戴 / 未登录返回 None（与 gomoku 侧字段约定一致）。
    下发名字而不是 id：前端不必再带一份成就表才能上色，`np` 有值就代表「这是个铭牌玩家」。
    能不能戴由 set_appearance 校验（只认已解锁的铭牌），这里只负责读出来。"""
    if not pid:
        return None
    rec = data.get("passes", {}).get(pid)
    if not rec:
        return None
    return _ACH_NAME.get((rec.get("cosmetics") or {}).get("nameplate") or "") or None


def pass_record(data, pid):
    """取（必要时建）通行证档案；缺字段就地补齐，跨天重置每日计数字段。

    返回活引用——调用方持 LOCK、改完自行 save_state；每日计数键：gk/rx/du/sp/dw/dz/mj/ll/liar
    """
    passes = data.setdefault("passes", {})
    rec = passes.setdefault(pid, {"pts": 0, "owned": [], "day": today(), "gk": 0, "rx": 0, "wk": "",
                                  "du": 0, "sp": 0, "dw": 0, "dz": 0, "mj": 0, "ll": 0, "liar": 0,
                                  "name": "", "ach": [], "st": {}, "cosmetics": {}})
    rec.setdefault("cosmetics", {})     # 老记录自愈：没有装扮位的补空槽表
    rec.setdefault("owned", [])         # 老记录自愈：缺图鉴表的补空表（boot 直接 rec["owned"]，缺了就 500）
    # 跨天只清「每天几次」的计数：pts / 生涯 st / 成就 / 图鉴一律不动
    if rec.get("day") != today():
        rec.update({"day": today(), "gk": 0, "rx": 0, "du": 0, "sp": 0, "dw": 0, "dz": 0, "mj": 0, "ll": 0, "liar": 0})
    return rec


def set_appearance(rec, slot, value):
    """设置装扮 / 佩戴槽；返回 None=成功 或错误文案。value=None 清空该槽。
    avatar = 已拥有的贴纸（I-02 决策分叉①；上传图另批）；
    nameplate = 已解锁的铭牌（稀有役成就）；
    badge = 已解锁的普通成就——铭牌不占这格，两槽不能戴同一张（I-12 拍板：双槽）。"""
    if slot not in APPEARANCE_SLOTS:
        return "没有这个装扮位"
    if value is not None:
        if not isinstance(value, str):
            return "这个槽只认 id 或 null"
        if slot == "avatar":
            if value not in rec.get("owned", []):
                return "得先拥有这张贴纸才能戴上"
        else:
            # 两槽互斥写成异或：铭牌只能进 nameplate 位，普通成就只能进 badge 位
            if (value in NAMEPLATE_IDS) != (slot == "nameplate"):
                return ("铭牌是稀有役成就，戴在铭牌位上" if slot == "nameplate"
                        else "这一格戴普通成就，铭牌走铭牌位")
            if value not in rec.get("ach", []):
                return "得先解锁这条成就才能戴上"
    rec.setdefault("cosmetics", {})[slot] = value
    return None


SOFT_DECAY = 0.3          # R2（2026-11-08 拍板）：越过当日阈值后的发放系数，全站只此一处


def soft_amount(x):
    """R2 唯一系数入口：×0.3 向下取整、最低 0。

    不兜底是刻意的：名义 1 分的渠道（踩雷、投降参与分）越阈值后 int(0.3)=0，
    这是用户拍板的预期效果，**不要**为它加 max(1, ...)。
    """
    return max(0, int(x * SOFT_DECAY))


def grant_daily(data, pid, key, cap, pts, out=None):
    """每日限次渠道：次数只作阈值（R2），不再「到点归零」。返回实际到账。

    越过 cap 后照常计数（额度不再回收），但应得值经 grant_repeat 乘 0.3 向下取整；
    out["hardship"]=True 表示本局已降速（回包键名沿用旧名，前端文案已改成「收益降速」）。
    """
    if not pid or not registered_pass(data, pid):
        return 0                      # R1：匿名通行证不产生任何收益
    rec = pass_record(data, pid)
    over = rec.get(key, 0) >= cap     # 阈值判定只看「本次之前」的次数
    rec[key] = rec.get(key, 0) + 1
    return grant_repeat(data, pid, pts, over=over, out=out)


# ---------- 收益递减曲线（2026-11-06 拍板机制，数值 ⚖ 可调）----------
# 按**当日名义收入**（游戏原本该给的分）累计分五档发放：越拿越少，顶档之上每次固定 +1。
# 普通玩家（≤150/天）全程 100% 无感；重度玩家名义 750 时到账约 490，比旧的硬 cap 略松，
# 但永远"还有得拿"。全站铸分口都从 curve_award 过（grant_daily / grant_solo / 每日首访 /
# 每周小测），消费返还（抽卡返分）、一次性（迎新 +180）、玩家间转移（下注）、在场奖励
# （官方红包）**不进曲线**——理由见 docs/ISSUES.md 第一部分「收益递减曲线」。
CURVE_BANDS = ((150, 1.0), (300, 0.8), (500, 0.6), (750, 0.4))
CURVE_TAIL = 1            # 顶档（750）之上：每次结算固定发这么多


def _curve_reset(rec, day=None):
    """跨天把当日名义累计清零；模拟器可传业务日。"""
    day = today() if day is None else day
    if rec.get("earn_day") != day:
        rec["earn_day"] = day
        rec["earn_nominal"] = 0
    return rec


def curve_award(rec, nominal, day=None):
    """名义 pts → 实际到账（分段边际求和）。就地推进 earn_day/earn_nominal，
    调用方负责 `rec["pts"] += 返回值`。pts<=0 不发、也不推进累计。"""
    nominal = int(nominal)
    if nominal <= 0:
        return 0
    _curve_reset(rec, day)
    base = rec.get("earn_nominal", 0)
    cur, left, give, tail = base, nominal, 0.0, False
    # 分段边际：每段只对「还没用掉的名义额度」按该段费率计价，不是整笔套最高档
    for hi, rate in CURVE_BANDS:
        if left <= 0 or cur >= hi:
            continue
        seg = min(left, hi - cur)
        give += seg * rate
        left -= seg
        cur += seg
    # 越过最后一档的部分不按比例发，只加固定 CURVE_TAIL——「顶档之后照样一直能拿」靠它
    if left > 0:
        tail = True
    rec["earn_nominal"] = base + nominal
    # 兜底：名义 >0 时至少到账 1。500–750 档的小额名义（如麻将四位 +1）会被四舍五入成 0，
    # 与「每局还能拿到东西」的承诺冲突；750 之上本来就是 +1，不受 max 影响。
    return max(1, int(round(give)) + (CURVE_TAIL if tail else 0))


CURVE_TOP = CURVE_BANDS[-1][0]   # 750：单人曲线顶档，同时是单人渠道的「当日阈值」


def grant_repeat(data, pid, nominal, over=False, out=None, by_curve=True):
    """全站唯一的重复性发分口（R1/R2）：匿名不发；先算应得，越过阈值再乘 0.3 向下取整。

    R1：`registered_pass` 是唯一口径，匿名通行证（含老 pass）一律 0——已有 pts 保留不动。
    R2：系数只在 soft_amount 里算；各游戏不要再自己乘系数或加 max(1, ...) 兜底。
    by_curve=False 只给「官方红包」这类设计上就不进曲线的在场奖励用。
    """
    if not pid or not registered_pass(data, pid):
        return 0
    rec = pass_record(data, pid)
    give = _settle(rec, nominal, over, by_curve)
    rec["pts"] += give
    economy_record(data, 'rewards', Issued=give)
    if over and out is not None:
        out["hardship"] = True
    return give


def _settle(rec, nominal, over, by_curve=True):
    """「先按现有曲线算应得，再乘系数」的唯一实现点。"""
    base = curve_award(rec, nominal) if by_curve else int(nominal)
    return soft_amount(base) if over else base


def curve_state(rec):
    """(当日名义累计, 下一笔的边际发放率)；发放率 0 = 已在顶档之上，每次固定 +1。"""
    _curve_reset(rec)
    n = rec.get("earn_nominal", 0)
    for hi, rate in CURVE_BANDS:
        if n < hi:
            return n, rate
    return n, 0.0


# ---------- 单人游戏发放（曲线批改造）----------
# 原「全部单人游戏共享每日 100 分预算」（2026-11-05 晚拍板）已取消：硬顶会让曲线
# 的二档以后全部失效，I-10「一天 100 来得太早」的诉求就落不了地。现在单人同走曲线；
# R2（2026-11-08）把曲线顶档 750 定为阈值：越过之后应得值 ×0.3 向下取整（1 分渠道归 0）。
def grant_solo(data, pid, pts, out=None):
    """单人游戏发分：曲线就是它的每日阈值——越过顶档后 ×0.3 向下取整（名义 1 分 → 0）。

    曲线本身照旧分段计算（先算应得），R2 只在「已到顶档」时再叠系数；没有别的硬顶。
    """
    if not pid or not registered_pass(data, pid):
        return 0
    rec = pass_record(data, pid)
    _curve_reset(rec)
    over = rec.get("earn_nominal", 0) >= CURVE_TOP
    return grant_repeat(data, pid, pts, over=over, out=out)


# ---------- career stats / tiers / achievements ----------
# 阈值单位毫秒，表必须升序；末尾 10**9 是「怎么都够不着」的兜底档
RXR_TIERS = ((200, "脊髓反射"), (250, "满分档"), (300, "正常人类"), (400, "反射弧偏长"), (10 ** 9, "还在加载"))

ACH_DEFS = [
    ("farm_first", "初次收获", "第一次收获农作物"),
    ("farm_thief", "田间访客", "累计成功偷菜 10 次"),
    ("gk_first", "落子无悔", "赢下第一局五子棋"),
    ("gk_ten", "棋盘钉子户", "五子棋生涯 10 胜"),
    ("gk_thirty", "老登棋圣", "五子棋生涯 30 胜"),
    ("gkai_d1", "人机热身", "击败入门 AI（五子棋）"),
    ("gkai_d2", "小试锋芒", "击败进阶 AI（五子棋）"),
    ("gkai_d3", "引擎挑战者", "击败对手 AI（五子棋，3 秒档）"),
    ("gkai_d4", "必胜级破壁人", "击败必胜级 AI（五子棋，对方固定执黑）"),
    # 铭牌 · 传说（金框组，2026-11-13 用户拍板）：执白掀翻必胜级——理论必败位的胜利。
    # id 沿用 gkai_d5_white（历史成就改名会丢已解锁记录），条件挂在新 D4 的白局胜场。
    ("gkai_d5_white", "执白传说", "执白掀翻必胜级 AI（五子棋）"),
    ("duel_300", "300ms 俱乐部", "手速对决跑进 300ms"),
    ("duel_200", "电竞选手", "手速对决跑进 200ms"),
    ("duel_150", "闪电本闪", "手速对决跑进 150ms"),
    ("duel_100", "你开挂了？", "手速对决跑进 100ms"),
    ("rx_300", "正常人类", "反应测试跑进 300ms"),
    ("rx_250", "满分档", "反应测试跑进 250ms"),
    ("rx_200", "脊髓反射", "反应测试跑进 200ms"),
    ("rx_150", "迅雷不及掩耳", "反应测试跑进 150ms"),
    ("rx_100", "人体外挂", "反应测试跑进 100ms"),
    ("rx_50", "物理学不存在了", "反应测试跑进 50ms"),
    ("spy_first", "火眼金睛", "第一次赢下卧底局"),
    ("spy_five", "卧底克星", "赢下 5 局卧底"),
    ("spy_ten", "卧底影帝", "赢下 10 局卧底"),
    ("dw_first", "灵魂画手", "第一次有人猜中你的画"),
    ("dw_ten", "人体打印机", "你的画被猜中 10 次"),
    ("dg_first", "读心初现", "第一次猜中别人的画"),
    ("dg_ten", "读心术士", "猜中别人的画 10 次"),
    ("gacha_ssr", "初尝欧气", "抽到第一张 SSR"),
    ("gacha_3", "欧皇血脉", "累计抽到 3 张 SSR"),
    ("gacha_full", "图鉴收藏家", "集齐全部表情包"),
    ("quiz_done", "群内人形自走卡", "完成一次群内小测"),
    ("rich", "小有积蓄", "积分攒到 200"),
    ("chimp_8", "一眼记住", "数字翻牌记忆记住 8 个"),
    ("chimp_10", "黑猩猩本猩", "数字翻牌记忆记住 10 个（京大猴子水平）"),
    ("num_9", "电话簿成精", "验证码记忆背下 9 位"),
    ("seq_10", "十步灯神", "顺序记忆连对 10 步"),
    ("mines_i", "雷区老手", "扫雷中级通关一次"),
    ("mines_e", "扫雷机器人", "扫雷高级通关一次"),
    ("liar_first", "最后一杯", "第一次成为骗子酒馆最后的幸存者"),
    ("liar_triple", "你先别急", "同一局连续三次翻牌都由你发起，不要求质疑成功"),
    ("liar_detective", "这把我验了", "骗子酒馆累计成功识破三次谎言"),
    ("liar_survive5", "耐活王", "骗子酒馆同一局累计击发五次仍存活，只剩最后一膛"),
    ("dz_first", "叫分起步", "赢下第一局斗地主"),
    ("dz_ten", "牌桌钉子户", "斗地主生涯 10 胜"),
    ("dz_spring", "春天制造机", "斗地主打出一次春天"),
    ("dz_rocket", "王炸压场", "斗地主打出王炸"),
    ("dz_backspring", "绝地反击", "斗地主打出反春天"),
    ("mj_first", "初学立直", "麻将首次头名"),
    ("mj_ten", "雀圣在世", "麻将头名 10 次"),
    ("mj_han8", "倍满火力", "麻将单局和出 8 番以上"),
    ("mj_yakuman", "役满本满", "麻将和出役满级大牌（13 番以上）"),
    ("mj_ippatsu", "一发入魂", "立直后一发和牌"),
    ("mj_last", "海底捞月", "麻将摸/和牌墙最后一张"),
    ("mj_rinshan", "岭上开花", "杠上开花自摸"),
    ("mj_chankan", "抢杠和了", "抢别人的加杠和牌"),
    # 铭牌 · 稀有役（前端按 id 单独成组、金框展示）；判定走 mj_record_win 按 yaku_id 埋点
    ("mj_chinitsu", "清一色", "和出清一色"),
    ("mj_kokushi", "国士无双", "和出国士无双（十三幺）"),
    ("mj_kokushi13", "国士无双·十三面", "和出国士无双十三面待ち（二倍役满，听牌时 13 种全单张）"),
    ("mj_chuuren", "九莲宝灯", "和出纯正九莲宝灯"),
    ("mj_chinroto", "清老头", "和出清老头"),
    ("mj_ryuisou", "绿一色", "和出绿一色"),
    ("mj_tsuisou", "字一色", "和出字一色"),
    ("mj_daisangen", "大三元", "和出大三元"),
    ("mj_suuankou", "四暗刻", "自摸和出四暗刻（荣和成刻的那组算明刻，不算）"),
    ("mj_suuankou_tanki", "四暗刻単騎", "和出四暗刻単騎（二倍役满，单骑听对子）"),
    ("mj_tenhou", "天和", "亲家起手配牌天听即和"),
    ("mj_chiihou", "地和", "子家第一巡一发和牌"),
    # 肉鸽牌局（2026-11-15 用户拍板：更皮版命名，三枚普通成就；
    # 2026-11-18 v4：rg_endless5 随无尽曲线重标到 depth 27，档位铜）
    ("rg_clear3", "第一次掀桌", "第一次打穿三章（击败第 3 章 Boss）"),
    ("rg_endless5", "不下班的人", "无尽层击败第 1 个 Boss（总第 27 层）"),
    ("rg_endless10", "加班狂魔", "无尽层击败 Ante 10 Boss（总第 30 层）"),
    ("rg_endless11", "深夜常客", "无尽层击败 Ante 11 Boss（总第 33 层）"),
    ("rg_endless12", "再也不回家", "无尽层击败 Ante 12 Boss（总第 36 层）"),
    ("rg_hand5000", "爆分选手", "单次出牌得分达到 5000"),
    ("rg_hand1e10", "百亿俱乐部", "单次出牌 ≥100 亿（10^10）——爆分选手的下一站"),
    # 铭牌 · 超高伤害（2026-11-15 首枚 1e14；2026-11-17 四档化：银/金/彩虹）
    ("rg_hand1e14", "百万亿俱乐部",
     "「当你的财富等同于人类一整年的生产力，俱乐部的大门为你敞开。」——单次出牌 ≥100 万亿"),
    ("rg_hand1e20", "垓秒之外",
     "「从第一缕篝火到今夜的牌桌，不过垓分之一瞬。」——单次出牌 ≥1 垓（10^20）"),
    ("rg_hand1e24", "可观测宇宙的序章",
     "「可观测宇宙中所有的恒星，加起来大约是这个数字。你单手托起了整片夜空——而夜空甚至没有察觉。」——单次出牌 ≥1 秭（10^24）"),
    # 难度奖励层（RW，2026-11-18；v4 五档扩展见 ROGUE-CC-V4 §2/§4）：赌注/挑战/
    # 危机合约的高难成就——只按里程碑给，不每个难度一枚；判定走 rogue 终局结算
    # 写入的 st 键（认输不算）。已有 id（rg_stake_green/purple/gold、rg_cc_risk3/5、
    # rg_endless5）只改档位映射与文案，不改 id（保护已解锁记录）。
    ("rg_stake_green", "加档起步", "打穿主局时赌注达到绿色（红色之上再来一档）"),
    ("rg_stake_purple", "紫到发光", "打穿主局时赌注达到紫色"),
    ("rg_stake_gold", "金光护体", "打穿主局时赌注达到金色（赌注顶配）"),
    ("rg_stake_crown", "戴冠上桌", "金色赌注 + 合约 Lv5 同一局打穿主局"),
    ("rg_challenge_5", "挑战常客", "累计完成 5 个不同挑战（目标达成且打完整局）"),
    ("rg_challenge_10", "挑战专业户", "累计完成 10 个不同挑战"),
    ("rg_challenge_20", "挑战全制霸", "累计完成 20 个不同挑战（现役挑战表清版）"),
    ("rg_chal_bronze", "青铜挑战赛", "铜档挑战 6 个全部通关"),
    ("rg_chal_silver", "白银挑战赛", "银档挑战 5 个全部通关"),
    ("rg_chal_gold", "黄金挑战赛", "金档挑战 6 个全部通关"),
    ("rg_chal_rainbow", "彩虹大满贯", "全部 21 个挑战通关（含普通 3 个）"),
    ("rg_cc_risk3", "合约接单", "自然终局时危机合约风险等级 ≥3"),
    ("rg_cc_risk5", "合约顶配", "自然终局时危机合约风险等级 ≥5"),
    ("rg_cc_risk9", "风险鉴赏家", "自然终局时危机合约风险等级 ≥9"),
    ("rg_cc_risk13", "为风险而生", "自然终局时危机合约风险等级 ≥13"),
    # v4 其他奖励（ROGUE-CC-V4 §11）：牌组精通 / 纯净局
    ("rg_deck_all", "全牌组制霸", "16 套牌组各首次打穿主局（牌组精通全收）"),
    ("rg_pure", "纯净主义者", "纯净局（白赌注·无挑战·无合约·无道具）打穿主局"),
    # 弹球消砖块（2026-11-15 breakout-dev）：分数服务端重算，段位按分难度最高分
    ("bkn_first", "破壁首胜", "第一次通关弹球消砖块"),
    ("bkn_m", "砖厂监理", "弹球消砖块标准难度通关一次"),
    ("bkn_h", "破壁机本机", "弹球消砖块疯狂难度通关一次"),
    ("bkn_2000", "高分选手", "弹球消砖块单局分数 2000+（疯狂满分 2390，2500 不可达）"),
]

_ACH_NAME = {key: name for key, name, _desc in ACH_DEFS}   # 铭牌 id → 显示名（nameplate_of 用）


def st_inc(rec, key, n=1):
    """生涯计数 +n，返回累计值。键名就是各游戏的埋点统计名，改名等于丢掉历史。"""
    st = rec.setdefault("st", {})
    st[key] = st.get(key, 0) + n
    return st[key]


def st_min(rec, key, val):
    """生涯纪录取小（毫秒类「越小越好」）。判空必须用 is None——0 也是合法纪录。"""
    st = rec.setdefault("st", {})
    if st.get(key) is None or val < st[key]:
        st[key] = val


def st_max(rec, key, val):
    # span/分数类"越大越好"的生涯纪录（st_min 的镜像）
    st = rec.setdefault("st", {})
    if st.get(key) is None or val > st[key]:
        st[key] = val


def pass_display(data, pid):
    """显示名：档案名 → 绑定账号名 → `无名氏·<pid 后 4 位>`。

    最后那个格式是契约：report_fix_names 的 `_ANON_TAG` 正则按它反查，改格式要一起改。
    """
    if not pid:
        return "无名氏"
    rec = data.get("passes", {}).get(pid, {})
    if rec.get("name"):
        return rec["name"]
    for u in data.get("users", {}).values():
        if u.get("pass") == pid and u.get("name"):
            return u["name"]
    return "无名氏·" + pid[-4:] if pid else "无名氏"


def transfer(data, from_pid, to_pid, amount):
    """积分转移原语（I-04 批次 C，炸金花下注的前置）：双方在场、转出方余额够。

    只做守恒搬运，**不抽水、不设日上限**——抽水/日赢上限/破产保护是玩法层的
    护栏，由炸金花拍板数值后套在调用处（ROADMAP「新一批」⚖ 项）。
    调用方持 LOCK、自行 save_state。返回 None=成功，或错误文案。
    """
    amount = int(amount)
    if amount <= 0:
        return "转移数额得是正数"
    src = data.get("passes", {}).get(from_pid)
    dst = data.get("passes", {}).get(to_pid)
    if src is None or dst is None:
        return "双方都得有通行证"
    if src.get("pts", 0) < amount:
        return "积分不够"
    src["pts"] = src.get("pts", 0) - amount
    dst["pts"] = dst.get("pts", 0) + amount
    return None


def transfer_clamped(data, from_pid, to_pid, amount):
    """下注结算用的余额钳制版：转出方余额不足就按余额扣（扣到 0 为止）。

    陪你玩牌的人可能局中在别处花了分，结算时严格 transfer 会整笔失败
    把结算卡死；这里改成「有多少扣多少」——守恒仍成立，输家不欠账。
    返回实际转移数额（0 = 没动）。调用方持 LOCK、自行 save_state。
    """
    amount = int(amount)
    if amount <= 0:
        return 0
    src = data.get("passes", {}).get(from_pid)
    dst = data.get("passes", {}).get(to_pid)
    if src is None or dst is None or dst is src:
        return 0
    amount = min(amount, max(src.get("pts", 0), 0))
    if amount <= 0:
        return 0
    src["pts"] = src.get("pts", 0) - amount
    dst["pts"] = dst.get("pts", 0) + amount
    return amount


def add_report(data, txt, pid=None, pin_days=0):
    """写一条战报。pin_days>0 的是铭牌解锁播报：带绝对时间戳，置顶到到期为止。

    原来的 t 只有月日时分（跨年无法判断 7 天），所以置顶判断一律用 ts/pin_until。
    40 条上限必须保护有效置顶项，否则 7 天内战报一多就会把播报挤掉。"""
    reps = data.setdefault("reports", [])
    row = {"t": time.strftime("%m-%d %H:%M"), "txt": txt, "pid": pid}
    if pin_days:
        now = time.time()
        row["ts"] = now
        row["pin_until"] = now + pin_days * 86400
        row["np"] = 1
    reps.append(row)
    now = time.time()
    # 有效置顶最多留最新 12 条：连续开铭牌也不至于把普通战报全挤掉
    pinned = [r for r in reps if r.get("pin_until", 0) > now][-12:]
    normal = [r for r in reps if not (r.get("pin_until", 0) > now)]
    # 就地切片赋值（reps 是调用方持有的同一个 list）；置顶固定排末尾，普通项只留最近 (40-置顶数) 条
    reps[:] = normal[-(40 - len(pinned)):] + pinned


_ANON_TAG = re.compile(r"无名氏·([0-9a-f]{4})")


def report_fix_names(data, txt):
    """把战报里烘死的匿名占位名重渲染成当前显示名；后 4 位撞车（多个 pid 同尾）原样保留。

    只改要展示的文本，不回写 data。
    """
    # reports bake the display name in at event time; anonymous shows as
    # 无名氏·<pid[-4:]>. re-render those to the CURRENT name so "played
    # anonymous, registered later" reads right. last-4 collisions stay as-is.
    def sub(m):
        suf = m.group(1)
        hits = [p for p in data.get("passes", {}) if p.endswith(suf)]
        if len(hits) != 1:
            return m.group(0)
        disp = pass_display(data, hits[0])
        # only swap when the pass has a real name now (account binding counts)
        if disp == "无名氏" or disp == "无名氏·" + suf:
            return m.group(0)
        return disp
    return _ANON_TAG.sub(sub, txt)


def check_ach(data, pid, rec):
    """按 ACH_DEFS 全量评估成就：新达成的写进 rec["ach"] 并进战报，返回本次解锁的名字列表。

    幂等：已解锁的不会再触发播报。不做 save_state，调用方负责。铭牌级单独成条并置顶。
    """
    # achievements are pure functions over the stats block; new ones hit the report feed
    have = set(rec.get("ach", []))
    st = rec.get("st", {})
    # 这张表与 ACH_DEFS 按 key 一一对应：新增成就两处都要加，只加 ACH_DEFS 的话
    # conds.get(key) 是 None，永远解不开也不会报错
    conds = {
        "farm_first": st.get("farm_h", 0) >= 1,
        "farm_thief": st.get("farm_steals", 0) >= 10,
        "gk_first": st.get("gk_w", 0) >= 1,
        "gk_ten": st.get("gk_w", 0) >= 10,
        "gk_thirty": st.get("gk_w", 0) >= 30,
        # 五子棋人机：分难度首胜（gomokuai._settle 按 gkai_w_d{d}/_white 埋点）
        "gkai_d1": st.get("gkai_w_d1", 0) >= 1,
        "gkai_d2": st.get("gkai_w_d2", 0) >= 1,
        "gkai_d3": st.get("gkai_w_d3", 0) >= 1,
        "gkai_d4": st.get("gkai_w_d4", 0) >= 1,
        # 金铭牌「执白传说」：新 D4 = 固定 AI 执黑、玩家执白，所有 D4 胜场都是白局胜场；
        # 历史键 gkai_w_d5_white（旧 12s 档白胜）也并入条件，保老玩家不掉
        "gkai_d5_white": st.get("gkai_w_d4_white", 0) >= 1 or st.get("gkai_w_d5_white", 0) >= 1,
        "duel_300": st.get("duel_best") is not None and st["duel_best"] <= 300,
        "duel_200": st.get("duel_best") is not None and st["duel_best"] <= 200,
        "duel_150": st.get("duel_best") is not None and st["duel_best"] <= 150,
        "duel_100": st.get("duel_best") is not None and st["duel_best"] <= 100,
        "rx_300": st.get("rx_best") is not None and st["rx_best"] <= 300,
        "rx_250": st.get("rx_best") is not None and st["rx_best"] <= 250,
        "rx_200": st.get("rx_best") is not None and st["rx_best"] <= 200,
        "rx_150": st.get("rx_best") is not None and st["rx_best"] <= 150,
        "rx_100": st.get("rx_best") is not None and st["rx_best"] <= 100,
        "rx_50": st.get("rx_best") is not None and st["rx_best"] <= 50,
        "spy_first": st.get("sp_w", 0) >= 1,
        "spy_five": st.get("sp_w", 0) >= 5,
        "spy_ten": st.get("sp_w", 0) >= 10,
        "dw_first": st.get("dw_p", 0) >= 1,
        "dw_ten": st.get("dw_p", 0) >= 10,
        "dg_first": st.get("dw_g", 0) >= 1,
        "dg_ten": st.get("dw_g", 0) >= 10,
        "gacha_ssr": st.get("gacha_ssr", 0) >= 1,
        "gacha_3": st.get("gacha_ssr", 0) >= 3,
        "gacha_full": len(rec.get("owned", [])) >= len(STICKER_IDS) and STICKER_IDS,
        "quiz_done": bool(rec.get("quiz_card")),
        "rich": rec.get("pts", 0) >= 200,
        "chimp_8": (st.get("chimp_best") or 0) >= 8,
        "chimp_10": (st.get("chimp_best") or 0) >= 10,
        "num_9": (st.get("num_best") or 0) >= 9,
        "seq_10": (st.get("seq_best") or 0) >= 10,
        "mines_i": st.get("mines_best_inter") is not None,
        "mines_e": st.get("mines_best_exp") is not None,
        # 弹球消砖块：bkn_w 胜场 / bkn_best_* 分难度最高分（breakout.end 埋点）
        "bkn_first": st.get("bkn_w", 0) >= 1,
        "bkn_m": st.get("bkn_w_normal", 0) >= 1,
        "bkn_h": st.get("bkn_w_hard", 0) >= 1,
        "bkn_2000": max(st.get("bkn_best_easy", 0), st.get("bkn_best_normal", 0),
                        st.get("bkn_best_hard", 0)) >= 2000,
        "liar_first": st.get("liar_w", 0) >= 1,
        "liar_triple": st.get("liar_challenge_streak", 0) >= 3,
        "liar_detective": st.get("liar_caught", 0) >= 3,
        "liar_survive5": st.get("liar_survive5", 0) >= 1,
        "dz_first": st.get("dz_w", 0) + st.get("dz_f", 0) >= 1,
        "dz_ten": st.get("dz_w", 0) + st.get("dz_f", 0) >= 10,
        "dz_spring": st.get("dz_spring", 0) >= 1,
        "dz_rocket": st.get("dz_rocket", 0) >= 1,
        "dz_backspring": st.get("dz_backspring", 0) >= 1,
        "mj_first": st.get("mj_1", 0) >= 1,
        "mj_ten": st.get("mj_1", 0) >= 10,
        "mj_han8": st.get("mj_han8", 0) >= 1,
        "mj_yakuman": st.get("mj_yakuman", 0) >= 1,
        "mj_ippatsu": st.get("mj_ippatsu", 0) >= 1,
        "mj_last": st.get("mj_last", 0) >= 1,
        "mj_rinshan": st.get("mj_rinshan", 0) >= 1,
        "mj_chankan": st.get("mj_chankan", 0) >= 1,
        # 铭牌 · 稀有役：mj_record_win 按 yaku_id 精确埋点的计数键
        "mj_chinitsu": st.get("mj_chinitsu", 0) >= 1,
        "mj_kokushi": st.get("mj_kokushi", 0) >= 1,
        "mj_kokushi13": st.get("mj_kokushi13", 0) >= 1,
        "mj_chuuren": st.get("mj_chuuren", 0) >= 1,
        "mj_chinroto": st.get("mj_chinroto", 0) >= 1,
        "mj_ryuisou": st.get("mj_ryuisou", 0) >= 1,
        "mj_tsuisou": st.get("mj_tsuisou", 0) >= 1,
        "mj_daisangen": st.get("mj_daisangen", 0) >= 1,
        "mj_suuankou": st.get("mj_suuankou", 0) >= 1,
        "mj_suuankou_tanki": st.get("mj_suuankou_tanki", 0) >= 1,
        "mj_tenhou": st.get("mj_tenhou", 0) >= 1,
        "mj_chiihou": st.get("mj_chiihou", 0) >= 1,
        # 肉鸽牌局：首胜优先看 cleared3（击败第 3 章 Boss 时落会话），老局用
        # best_depth>=10（进了无尽层）兜底；无尽档 v4 重标（Ante 9/10/11/12
        # Boss = 总深度 27/30/33/36）；单手最高分由终局 st_max rogue_max_hand 写入
        "rg_clear3": st.get("rogue_clear3", 0) >= 1 or st.get("rogue_best_depth", 0) >= 10,
        "rg_endless5": st.get("rogue_best_depth", 0) >= 27,
        "rg_endless10": st.get("rogue_best_depth", 0) >= 30,
        "rg_endless11": st.get("rogue_best_depth", 0) >= 33,
        "rg_endless12": st.get("rogue_best_depth", 0) >= 36,
        "rg_hand5000": st.get("rogue_max_hand", 0) >= 5000,
        "rg_hand1e10": st.get("rogue_max_hand", 0) >= 10_000_000_000,
        "rg_hand1e14": st.get("rogue_max_hand", 0) >= 100_000_000_000_000,
        "rg_hand1e20": st.get("rogue_max_hand", 0) >= 100_000_000_000_000_000_000,
        "rg_hand1e24": st.get("rogue_max_hand", 0) >= 1_000_000_000_000_000_000_000_000,
        # 难度奖励层（RW，2026-11-18；v4 五档）：赌注/挑战/合约里程碑。st 键由
        # rogue 终局结算写入（rogue_stake_clear 只在打穿主局、rogue_cc_risk_best
        # 只在自然终局更新——「认输不算」口径埋在写入侧，判定侧只读数字）。
        # rogue_chal_tier_n = {bronze/silver/gold: 该档全清数}（挑战档位全清，
        # tier 由 data/rogue_challenges.json 提供，缺失按 normal 不计档）；
        # rogue_challenge_all / rogue_crown_stake_cc / rogue_deck_clear(_n) /
        # rogue_pure_clear 均由 rogue 结算在自然终局写入。注意 1e14/1e20/1e24
        # 三枚暂读 rogue_max_hand（不区分纯净局）；要排除非纯净局时切到
        # rogue_max_hand_pure（rogue 结算已同步埋点）只改这三行。
        "rg_stake_green": st.get("rogue_stake_clear", 0) >= 2,
        "rg_stake_purple": st.get("rogue_stake_clear", 0) >= 5,
        "rg_stake_gold": st.get("rogue_stake_clear", 0) >= 7,
        "rg_stake_crown": st.get("rogue_crown_stake_cc", 0) >= 1,
        "rg_challenge_5": st.get("rogue_challenge_done_n", 0) >= 5,
        "rg_challenge_10": st.get("rogue_challenge_done_n", 0) >= 10,
        "rg_challenge_20": st.get("rogue_challenge_done_n", 0) >= 20,
        "rg_chal_bronze": (st.get("rogue_chal_tier_n") or {}).get("bronze", 0) >= 6,
        "rg_chal_silver": (st.get("rogue_chal_tier_n") or {}).get("silver", 0) >= 5,
        "rg_chal_gold": (st.get("rogue_chal_tier_n") or {}).get("gold", 0) >= 6,
        "rg_chal_rainbow": st.get("rogue_challenge_all", 0) >= 1,
        "rg_cc_risk3": st.get("rogue_cc_risk_best", 0) >= 3,
        "rg_cc_risk5": st.get("rogue_cc_risk_best", 0) >= 5,
        "rg_cc_risk9": st.get("rogue_cc_risk_best", 0) >= 9,
        "rg_cc_risk13": st.get("rogue_cc_risk_best", 0) >= 13,
        "rg_deck_all": st.get("rogue_deck_clear_n", 0) >= 16,
        "rg_pure": st.get("rogue_pure_clear", 0) >= 1,
    }
    news = []
    for key, name, desc in ACH_DEFS:
        if key not in have and conds.get(key):
            rec.setdefault("ach", []).append(key)
            news.append((key, name))
    if news:
        disp = pass_display(data, pid)
        # 铭牌级单独成条：全站金色播报 + 战报置顶 7 天（用户 2026-11-07 拍板）。
        # 不和普通成就合并，否则「国士无双」会被淹没在一串成就名里。
        for key, name in news:
            if key in NAMEPLATE_IDS:
                add_report(data, "{} 解锁铭牌「{}」".format(disp, name), pid, pin_days=7)
        plain = [name for key, name in news if key not in NAMEPLATE_IDS]
        if plain:
            add_report(data, "{} 解锁成就 {}".format(
                disp, "".join("「%s」" % n for n in plain)), pid)
    return [name for _key, name in news]


def rx_tier(best):
    """反应测试用时（毫秒）→ 段位名。阈值是「小于等于」，越大越差；None = 从没测过。"""
    if best is None:
        return "还没测过"
    for th, name in RXR_TIERS:
        if best <= th:
            return name
    return "还在加载"


