# -*- coding: utf-8 -*-
"""gq.games.mj -- 璃魂麻将（四人半庄日麻，硬防伪，服务端权威；2026-11-06 牌桌批二作）

规则（用户拍板，见 docs/ROADMAP.md「牌桌批」）：
  1. 4 人半庄（东1–南4），25000 点起，赤宝牌 + 食坦，立直 + 里宝 + 供托 + 本场。
  2. 分工：役种/符翻/点数全由 vendored `mahjong` 库算（mahjong/VENDORED.md）；
     本模块只做局流程：配牌、摸打、鸣牌窗口（荣和>杠碰>吃，8 秒）、连庄/供托/
     本场、流局（九种九牌/四风连打/四杠散了/三家和/四家立直/荒牌流局）。
  3. 断线代打（无 AI）：轮到掉线者自动摸切（摸啥打啥），鸣牌窗口自动过；回来即接管。
  4. 积分：grant_daily("mj", 6 局/天)，终局顺位 1st +10 / 2nd +6 / 3rd +3 / 4th +1。

v1 简化（都记在案）：
  - 双响自动成立（有人荣和即连带所有能荣的，三家荣和=途中流局）；包牌/流し満貣/天和/人和不做；
  - 杠（含加杠）一律立即翻新宝牌；立直后允许暗杠与明杠、禁加杠，打牌强制摸切；
  - 途中流局一律连庄加本场（标准），荒牌流局听牌收费（3000 点由未听分摊）。

牌 ID：136 格式 = mahjong 库原生（0..135，红五 16/52/88，字牌 108..135）；34 格式 = id//4。
手牌存 token->list；任何 view 不带别人的手牌、里宝指示牌、牌墙内容。
"""
import random
import time

from gq.registry import register
from gq.rooms import (PRESENCE, beat, find_player, is_gone, live_shared_room,
                      prune_members, shared_room_shell, settle_bets)
from gq.playlog import log_play
from gq.points import avatar_of, nameplate_of, add_report, check_ach, grant_daily, pass_record, st_inc
from gq.store import LOCK, load_state, save_state

from mahjong.hand_calculating.hand import HandCalculator
from mahjong.hand_calculating.hand_config import HandConfig, OptionalRules
from mahjong.meld import Meld
from mahjong.shanten import Shanten

MJ_PLAYER_MAX = 4
CLAIM_SECS = 8          # 鸣牌窗口
DISCARD_SECS = 20       # 摸牌后的思考时间
MJ_BID_CAP = 6          # mj 每日限 6 局（按次）；曲线批**没**跟着 ×3，同 ddz——它也是下注流量闸
PLACE_PTS = (10, 6, 3, 1)
START_PTS = 25000
WIND34 = (27, 28, 29, 30)   # 东南西北（34 格式）
WIND_ZH = ("东", "南", "西", "北")
AKA = (16, 52, 88)
TERMINALS = frozenset((0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33))
# 日麻规则：有赤宝牌、有食坦；其余可选规则保持库默认
MJ_OPTIONS = OptionalRules(has_aka_dora=True, has_open_tanyao=True)


def t34(t):
    """136 id -> 34 型（`//4`）：同型 4 张的 id 只差 0..3，除完即合并。

    向听、鸣牌候选、库入参都用 34 型；红五 16/52/88 也算同型的 5。
    """
    return t // 4


def tile_zh(t):
    """136 id -> 中文短名（3m / 0s=红5 / 中 / 东）。log 用。"""
    ty = t34(t)
    red = t in AKA
    if ty < 9:
        return ("0" if red else str(ty + 1)) + "m"
    if ty < 18:
        return ("0" if red else str(ty - 8)) + "p"
    if ty < 27:
        return ("0" if red else str(ty - 17)) + "s"
    return ("东", "南", "西", "北", "白", "发", "中")[ty - 27]


def tiles_zh(tiles):
    """一组 136 id -> 排序后的中文牌面串（红五写作 `0m/0p/0s`），只给 log 与牌谱用。"""
    return " ".join(tile_zh(t) for t in sorted(tiles, key=t34))


def seat_wind(room, seat):
    """座位号 -> 相对风下标 0..3（0=东=亲家）；返回的是 WIND34 的下标，不是牌号本身。"""
    return (seat - room["dealer"]) % 4


def round_wind(room):
    """场风下标：0=东场（hand 0..3）、1=南场（hand 4..7）；同样只是 WIND34 的下标。"""
    return 0 if room["hand"] < 4 else 1


def round_label(room):
    """局名文案（`东3局`），log 与 handLabel 用。"""
    return "{}{}局".format(WIND_ZH[round_wind(room)], room["hand"] % 4 + 1)


# phase 状态机（改动流程前先看这张表）：
#   None    还没开局（status=lobby），view 不渲染牌桌
#   discard 该 turn 的人手里有 drawn，等摸打；call 有牌待鸣，pending 存 offers 与 8 秒 deadline
#   wait    无人可鸣或全员过，等下家摸牌；over 半庄终了，只供展示 standings
# 合法迁移：discard→call|wait（打牌/加杠）、call→discard（鸣牌或加杠成立）、
#   wait→discard（mj_advance 摸牌）、任意 playing 态→over（mj_settle_game）；和了/流局后立刻发新局。
# ---------- 房间与发牌 ----------
def mj_room(code, token, name, pid):
    """新房间骨架（status=lobby，phase=None）：座位 = players 下标，身份 = token。

    手牌类数据一律按 token 存（hands/melds/rivers/riichi/ippatsu），座位顺序整局不变
    （换人只改 token/name，见 gq.rooms 的补座），所以 `players.index(me)` 恒等于座次。
    `drawn` 是刚摸的那张，单独存放、不在 hands 里——判「有没有摸牌」只看它。
    这里只列老字段；daburu/firstDiscards/totalHands/eastOnly 等后加的键由发牌与开局
    函数补写，读侧一律 `.get(默认)`，兼容 state.json 里存着的旧房间。
    """
    return {"code": code, "created": time.time(), "activity": time.time(),
            "host": token, "status": "lobby", "phase": None,
            "players": [{"token": token, "name": name, "pass": pid, "score": 0}],
            "gameNo": 0, "hand": 0, "honba": 0, "kyoutaku": 0, "dealer": 0,
            "turn": 0, "drawn": None, "rinshan": False, "pending": None,
            "turnDeadline": None, "doraCount": 1, "firstAround": 0, "kans": 0,
            "wall": [], "deadwall": [], "dora": [],
            "hands": {}, "melds": {}, "rivers": {}, "riichi": {}, "ippatsu": {},
            "furiten": {}, "points": [START_PTS] * 4, "log": [], "standings": [], "_gains": {}}


def mj_deal_hand(room, now, rng):
    """发一局：洗 136 张、每人 13 张、亲家先摸，并清掉上局的副露/河/立直/一发等临时态。

    deadwall 固定取洗好的前 14 张：前 doraCount 张当宝牌指示牌，岭上补牌从尾部 pop，
    所以杠多少次也摸不走指示牌；doraCount 随杠 +1，等于「顺序多亮一张」。
    """
    pool = list(range(136))
    rng.shuffle(pool)
    room["deadwall"] = pool[:14]
    room["wall"] = pool[14:]
    room["hands"] = {}
    room["melds"] = {p["token"]: [] for p in room["players"]}
    room["rivers"] = {p["token"]: [] for p in room["players"]}
    room["riichi"] = {p["token"]: False for p in room["players"]}
    room["ippatsu"] = {p["token"]: False for p in room["players"]}
    room["furiten"] = {p["token"]: False for p in room["players"]}
    room["daburu"] = {p["token"]: False for p in room["players"]}
    room["doraCount"] = 1
    room["kans"] = 0
    room["firstAround"] = 0
    room["firstDiscards"] = []
    room["pending"] = None
    room["drawn"] = None
    room["rinshan"] = False
    for p in room["players"]:
        room["hands"][p["token"]] = sorted((room["wall"].pop() for _ in range(13)), key=t34)
    room["turn"] = room["dealer"]
    room["drawn"] = room["wall"].pop()      # 亲家先摸
    room["phase"] = "discard"
    room["turnDeadline"] = now + DISCARD_SECS
    room["log"].append("{}{}本場：{} 亲家（余 {} 张）".format(
        round_label(room), room["honba"], room["players"][room["dealer"]]["name"], len(room["wall"])))
    del room["log"][:-60]


def mj_start_game(room, now, rng=None):
    """房主开局（gq.rooms 的 start 壳调）：定局数/庄家/初始点数，发第一局。

    startOpts 是壳按白名单透传的开局选项（目前只有 eastOnly），读完即 pop，只在开局有效。
    庄家按 gameNo 轮转：同一房间连开几局，首庄会依次换人。
    """
    # 拍板口 14（2026-11-07）：东风战开关——房主开局时 startOpts.eastOnly=true
    # 只打东 1-东 4（4 局），摸鱼坐得住；缺省仍是半庄 8 局
    opts = room.get("startOpts") or {}
    room["totalHands"] = 4 if opts.get("eastOnly") else 8
    room["eastOnly"] = bool(opts.get("eastOnly"))
    room.pop("startOpts", None)
    for p in room["players"]:
        p["score"] = 0
    room["gameNo"] = room.get("gameNo", 0) + 1
    room["status"] = "playing"
    room["hand"] = 0
    room["honba"] = 0
    room["kyoutaku"] = 0
    room["points"] = [START_PTS] * len(room["players"])
    room["dealer"] = (room["gameNo"] - 1) % len(room["players"])
    room["log"] = []
    mj_deal_hand(room, now, rng or random.Random())


def mj_current(room):
    """当前该行动的人（turn 是座位下标）；下标越界返回 None，view/tick 靠它兜底。"""
    if 0 <= room["turn"] < len(room["players"]):
        return room["players"][room["turn"]]
    return None


def mj_meld_objs(room, token):
    """把本文件的 meld dict 转成库的 Meld：库只认 type/tiles/opened，from 之类记账字段不用给。"""
    return [Meld(meld_type=m["type"], tiles=m["tiles"], opened=m["opened"])
            for m in (room["melds"].get(token) or [])]


def mj_dora_indicators(room):
    """宝牌指示牌：宝牌数 = 1 + 杠数（明杠/暗杠/加杠都算），指示牌从 deadwall 头部顺序取。"""
    return room["deadwall"][:room["doraCount"]]


def mj_ura_indicators(room):
    """里宝指示牌：紧接表宝指示牌之后的同一批张（杠几次就多亮几张）。

    M-08：原来里宝直接复用表宝指示牌，立直和牌宝牌翻倍算。deadwall 共 14 张，
    表宝从头部取、里宝紧随其后，岭上补牌从尾部 pop，三批互不重叠。"""
    n = room["doraCount"]
    return room["deadwall"][n:2 * n]


def mj_is_menzen(room, token):
    # R-2（P1 修复）：门清 = 没有明牌副露（暗杠 opened=False 不破坏门清）。
    # 原写法 all(m["opened"]) 方向写反——碰吃后恒判门清、暗杠后反而判非门清
    return all(not m["opened"] for m in (room["melds"].get(token) or []))


def mj_closed_34(room, token):
    """闭门手牌的 34 型计数数组（库的入参格式），不含副露与和牌张。"""
    arr = [0] * 34
    for t in (room["hands"].get(token) or []):
        arr[t34(t)] += 1
    return arr


# ---------- 和了/听牌判定（全走库） ----------
def mj_eval(room, seat, win_tile, is_tsumo, is_rinshan=False, is_chankan=False,
            is_houtei=False, is_haitei=False):
    """完整点数判定；役无/未和/型崩 -> None。"""
    token = room["players"][seat]["token"]
    # vendored 库契约 = 整手牌含副露（divider 分解/ meld 校验都按整手算）：
    # 只传闭牌+和牌张会让 meld_tile_not_in_hand 判不出任何役 → 吃碰杠一次就整局废人
    meld_tiles = [t for m in (room["melds"].get(token) or []) for t in m["tiles"]]
    tiles = (room["hands"].get(token) or []) + meld_tiles + [win_tile]
    riichi = room["riichi"].get(token, False)
    # 供托（每根 1000，和牌者一份）与本场（自摸每家 +100 / 荣和 +300）都以「根数」交给库，
    # 由库折进 cost 的 *_bonus；结算时只清零 kyoutaku，别再自己加一遍。
    config = HandConfig(
        is_tsumo=is_tsumo, is_riichi=riichi,
        is_ippatsu=room["ippatsu"].get(token, False),
        is_rinshan=is_rinshan, is_chankan=is_chankan,
        is_haitei=is_haitei, is_houtei=is_houtei,
        is_daburu_riichi=room["daburu"].get(token, False),
        player_wind=WIND34[seat_wind(room, seat)],
        round_wind=WIND34[round_wind(room)],
        kyoutaku_number=room["kyoutaku"], tsumi_number=room["honba"],
        options=MJ_OPTIONS)
    # 里宝指示牌只对立的直生效（库内部也只在 riichi / 双立直时才数里宝）。
    ura = mj_ura_indicators(room) if riichi else None
    res = HandCalculator.estimate_hand_value(
        tiles, win_tile, melds=mj_meld_objs(room, token),
        dora_indicators=mj_dora_indicators(room), ura_dora_indicators=ura,
        config=config)
    # 库把「无役」也归到 error（no_yaku），所以 error 是主判据；`not res.yaku` 只是兜底。
    if res.error is not None or not res.yaku:
        return None
    return res


# 铭牌级稀有役：yaku_id -> 生涯计数键。id 对应 mahjong/hand_calculating/yaku_list/
# （役满在 yakuman/ 子目录）。双倍版单独成条（2026-11-07 用户拍板：点数翻倍、牌面
# 也该分开）：112=国士十三面、113=四暗刻単騎。**114（純正九蓮）不拆**——本库九莲
# 的听牌形唯一（1112345678999），和牌张计数必为 2/4，101（普通九莲）实际不可达，
# 所有九莲都按 114 二倍役满结算。清一色(39) 是 6 番大役不算役满，用户点名同列铭牌。
MJ_PLAQUE_YAKU = {
    39: "mj_chinitsu", 100: "mj_kokushi", 112: "mj_kokushi13",
    101: "mj_chuuren", 114: "mj_chuuren", 108: "mj_chinroto",
    105: "mj_ryuisou", 107: "mj_tsuisou", 103: "mj_daisangen",
    102: "mj_suuankou", 113: "mj_suuankou_tanki", 115: "mj_tenhou", 116: "mj_chiihou",
}


def mj_record_win(room, data, seat, res, rinshan=False, chankan=False,
                  houtei=False, haitei=False):
    """和牌成交埋点（自摸 / 荣和各成交点调用一次）：稀有役与翻数档进生涯统计。
    res.han >= 13 即役满级（多个役满叠加更高）；ippatsu 读成交瞬间的 room 状态，
    必须在 mj_end_hand 重置之前调用。铭牌役按 res.yaku 里的 yaku_id 精确判定。"""
    pid = (room["players"][seat] or {}).get("pass")
    if not pid:
        return
    rec = pass_record(data, pid)
    token = room["players"][seat]["token"]
    st_inc(rec, "mj_wins")
    if res.han >= 8:
        st_inc(rec, "mj_han8")
    if res.han >= 13:
        st_inc(rec, "mj_yakuman")
    if room["ippatsu"].get(token, False):
        st_inc(rec, "mj_ippatsu")
    if houtei or haitei:
        st_inc(rec, "mj_last")
    if rinshan:
        st_inc(rec, "mj_rinshan")
    if chankan:
        st_inc(rec, "mj_chankan")
    for y in (getattr(res, "yaku", None) or []):
        key = MJ_PLAQUE_YAKU.get(getattr(y, "yaku_id", None))
        if key:
            st_inc(rec, key)
    check_ach(data, pid, rec)


def mj_log_hand(room, how, seat, res=None, tile=None, from_seat=None, gain=None,
                reason=None, tenpai=None):
    """牌谱落库（plays.db, game=mj_hand，2026-11-07 用户拍板）：每局和了/流局一行，
    不做玩家可见历史——只给我们查统计 / 捞炸裂牌谱（extra.ym=true = 役满级）。
    行结构：result=ron/tsumo/ryuukyoku，score=和牌者得点，extra={hand,honba,kyoutaku,
    seat,from,han,fu,points,tiles,yakus,ym} / 流局 {hand,honba,reason,tenpai}。
    extra 组装包 try——与 log_play 同纪律，日志绝不拖垮对局。"""
    try:
        p = room["players"][seat] if seat is not None else None
        extra = {"hand": room.get("hand"), "honba": room.get("honba"),
                 "kyoutaku": room.get("kyoutaku")}
        if res is not None:
            hand = room["hands"].get((p or {}).get("token")) or []
            extra.update({
                "seat": seat, "from": (room["players"][from_seat]["name"]
                                       if from_seat is not None else None),
                "han": res.han, "fu": res.fu, "points": gain,
                "tiles": tiles_zh(hand + ([tile] if tile is not None else [])),
                "yakus": [getattr(y, "name", "?") for y in (getattr(res, "yaku", None) or [])],
                "ym": bool(res.han >= 13)})
        else:
            extra.update({"reason": reason, "tenpai": tenpai or []})
        log_play("mj_hand", (p or {}).get("pass"), (p or {}).get("name") or "",
                 how, gain, extra)
    except Exception:
        pass


def mj_is_tenpai(room, token):
    """听牌判定：门清部分向听 0（副露每组再减 2；四对/国士也算）。
    中间态守卫（I-22）：Shanten 只吃完整手形——闭手 + 副露×3 必须 =13/14 张，
    鸣牌结算/打牌进行中的过渡张数（如 12 张）直接判非听牌，喂库会 raise。"""
    melds = room["melds"].get(token) or []
    closed = mj_closed_34(room, token)
    n = sum(closed)
    if n not in (13 - 3 * len(melds), 14 - 3 * len(melds)):
        return False
    sh = Shanten().calculate_shanten(closed,
                                     use_chiitoitsu=not melds, use_kokushi=not melds)
    # M-06：库按闭手张数自己推出已有几组副露（init_mentsu=(14-张数)//3），
    # 再减 2×组数是重复扣减——副露玩家 1 向听会被当听牌。按库返回值直接判。
    return sh <= 0


def mj_furiten_block(room, token, seat):
    """振听（M-09，只影响荣和，自摸不受限）：
    - 临时振听：本局上一次听牌过的荣和机会点了「过」（furiten[token]=True，打牌时清）；
    - 永久振听：自家牌河里已有任意一张当前听得起的牌（每局重新计算）。
    手里不是 13 张（含副露折算）的过渡态一律不判，避免喂库崩溃。"""
    if (room.get("furiten") or {}).get(token):
        return True
    river = {t34(x["t"]) for x in (room["rivers"].get(token) or [])}
    if not river:
        return False
    closed = mj_closed_34(room, token)
    if sum(closed) != 13 - 3 * len(room["melds"].get(token) or []):
        return False
    for ty in river:
        if closed[ty] >= 4:
            continue
        if mj_eval(room, seat, ty * 4, False) is not None:
            return True
    return False


# ---------- 鸣牌候选（服务端权威，只发"合法的"） ----------
def mj_claims_for(room, tile, from_seat, now=None):
    """对一张打出的牌，其余三家的合法鸣牌：ron > 杠 > 碰 > 吃（仅下家、门清限）。
    掉线（宽限已过）的座位不参与鸣牌——自动过，不挡窗口。"""
    offers = {}
    d34 = t34(tile)
    base = (d34 // 9) * 9
    for i, p in enumerate(room["players"]):
        if i == from_seat or is_gone(p, now):
            continue
        hand = room["hands"].get(p["token"]) or []
        cnt = sum(1 for t in hand if t34(t) == d34)
        kinds = []
        # 这里只为「给不给荣和按钮」预演一次；真结算在 mj_resolve_rons 里重算。
        # M-09：振听者不给荣和按钮（临时过牌 + 自家河里有听牌张都算）。
        if (mj_eval(room, i, tile, False, is_houtei=not room["wall"])
                and not mj_furiten_block(room, p["token"], i)):
            kinds.append("ron")
        if cnt >= 3 and not room["riichi"].get(p["token"]):
            kinds.append("kan")   # 立直后暗杠以外的杠全禁：明杠破门清 → OPEN_HAND_RIICHI 永远和不了
        if cnt >= 2 and not room["riichi"].get(p["token"]):
            kinds.append("pon")   # 立直后吃碰杠全禁，别给死按钮
        if (i == (from_seat + 1) % 4 and d34 < 27
                and not room["riichi"].get(p["token"])):
            for a in (d34 - 2, d34 - 1, d34):
                if a < base or a + 2 > base + 8:
                    continue
                need = [a, a + 1, a + 2]
                need.remove(d34)
                pool = [t34(t) for t in hand]
                if all(n in pool for n in need):
                    kinds.append("chi")
                    break
        if kinds:
            offers[i] = kinds
    return offers


# ---------- 行动：打牌 ----------
def _open_call_window(room, data, me, tile, now):
    """牌已进河。四风连打检查 -> 建鸣牌窗口 -> 或进 wait 等 tick 推进。"""
    seat = room["players"].index(me)
    room["drawn"] = None
    # M-09：自己打牌即解除临时振听（永久振听另按牌河实时判）。
    room.setdefault("furiten", {})[me["token"]] = False
    room["firstDiscards"].append(t34(tile))
    # 四风连打：第一巡四家首打同一种风牌 -> 途中流局（鸣牌后 firstAround 置 99，不再命中）
    if (room["firstAround"] < 4 and len(room["firstDiscards"]) == 4
            and len(set(room["firstDiscards"])) == 1 and t34(tile) in WIND34):
        return mj_abortive(room, data, "四风连打", now)
    offers = mj_claims_for(room, tile, seat, now)
    if offers:
        room["pending"] = {"tile": tile, "from": seat, "offers": offers,
                           "houtei": not room["wall"], "chankan": False,
                           "deadline": now + CLAIM_SECS}
        room["phase"] = "call"
    else:
        room["phase"] = "wait"
    return None


def mj_discard(room, data, me, tile, riichi=False, now=None):
    """当前玩家打牌；riichi=True 同时宣言立直。tile 可以是手里的，也可以是刚摸的
    （drawn 单独存放，不在手牌数组里）。返回错误文案或 None。"""
    now = now or time.time()
    if room["phase"] != "discard":
        return "现在不能打牌"
    if me["token"] != room["players"][room["turn"]]["token"]:
        return "还没轮到你"
    hand = room["hands"].get(me["token"]) or []
    is_drawn = tile == room.get("drawn")
    if not is_drawn and tile not in hand:
        return "手牌里没有这张"
    if room["riichi"].get(me["token"]) and not is_drawn:
        return "立直后只能摸切"
    seat = room["players"].index(me)
    room["ippatsu"][me["token"]] = False   # 打牌即出一发窗口；立直宣言在下面会重新点亮
    if riichi:
        if room["riichi"].get(me["token"]):
            return "你已经立直了"
        if not mj_is_menzen(room, me["token"]):
            return "副露过就不能立直了"
        if room["points"][seat] < 1000:
            return "点数不足 1000，立不了直"
        # P2-20：资格以「含本次摸牌、完成拟打出后」的手牌判定，见下方 R-8 校验
        # R-1：打出变换——摸牌折回手牌再移除
        # 先留快照：下面若判出「打出后不听牌」要整手回滚，drawn 也得一起还原。
        hand_snapshot = hand[:]
        drawn_snapshot = room["drawn"]
        if not is_drawn:
            # M-01：鸣牌后 drawn 为 None（吃碰杠已把摸牌用完/岭上另存），
            # 直接 append 会把 None 混进手牌，后续 sorted(hand, key=t34) 崩溃。
            if room.get("drawn") is not None:
                hand.append(room["drawn"])
            hand.remove(tile)
            room["drawn"] = None
        # R-8：打出后校验仍听牌——原代码只查打牌前的 13 张就放行，玩家可打出
        # 破坏听型的张后自毁。is_drawn 时手牌不变，天然校验通过
        if not mj_is_tenpai(room, me["token"]):
            room["hands"][me["token"]] = hand_snapshot
            room["drawn"] = drawn_snapshot
            return "打出这张就不是听牌了，换一张立"
        room["riichi"][me["token"]] = True
        room["ippatsu"][me["token"]] = True
        room["daburu"][me["token"]] = room["firstAround"] < 4 and not any(
            room["melds"][p["token"]] for p in room["players"])
        # 立直棒进供托：1 根 = 1000 点，随后由库折成 kyoutaku_bonus，这里只记点数流出。
        room["points"][seat] -= 1000
        room["kyoutaku"] += 1
        room["rivers"][me["token"]].append({"t": tile, "riichi": True})
        room["log"].append("{} 立直！（供托 {} 根）".format(me["name"], room["kyoutaku"]))
        if sum(1 for p in room["players"] if room["riichi"][p["token"]]) == 4:
            return mj_abortive(room, data, "四家立直", now)
        return _open_call_window(room, data, me, tile, now)
    if is_drawn:
        room["drawn"] = None
    else:
        # R-1（P0 修复）：打手牌张时，刚摸的牌要折回手牌——原来 drawn 被下游
        # _open_call_window 无条件清掉，闭牌从此少一张，玩家永久听不了牌/和不了牌
        # M-01：吃碰后 drawn 为 None，不能把 None 折进手牌（否则 sorted 崩、房间 500）。
        if room.get("drawn") is not None:
            hand.append(room["drawn"])
        hand.remove(tile)
        room["drawn"] = None
    room["rivers"][me["token"]].append({"t": tile, "riichi": False})
    return _open_call_window(room, data, me, tile, now)


def mj_advance(room, data, now):
    """无人鸣牌：下家摸牌（或荒牌流局）。"""
    room["pending"] = None
    if not room["wall"]:
        return mj_ryuukyoku(room, data, now)
    room["turn"] = (room["turn"] + 1) % len(room["players"])
    # 一发窗口 = 「立直宣言后到自己的下一次打牌前、中途无人鸣牌」——
    # 关窗点在打牌（mj_discard）与鸣牌（mj_do_call），不在摸牌：
    # 原来在这里清「即将行动者」的旗，立直者自家摸牌自摸反而判不出一发。
    room["drawn"] = room["wall"].pop()
    room["rinshan"] = False
    room["phase"] = "discard"
    room["turnDeadline"] = now + DISCARD_SECS
    room["firstAround"] += 1
    return None


# ---------- 行动：鸣牌 ----------
def _take_from_hand(hand, types_needed):
    """按 34 型从手牌取牌，返回 136 id 列表。"""
    taken = []
    for ty in types_needed:
        for t in hand:
            if t34(t) == ty and t not in taken:
                taken.append(t)
                break
    return taken


def mj_resolve_rons(room, data, now, is_chankan=False):
    """荣和结算：所有能荣的一起和（=三家则途中流局）。返回是否发生荣和。"""
    pending = room.get("pending") or {}
    winners = []
    for seat, kinds in pending.get("offers", {}).items():
        if "ron" not in kinds:
            continue
        res = mj_eval(room, seat, pending["tile"], False, is_chankan=is_chankan,
                      is_rinshan=pending.get("rinshan", False),
                      is_houtei=pending.get("houtei", False))
        if res:
            winners.append((seat, res))
    if not winners:
        return False
    # 三家和了按途中流局处理：不结算点数，直接连庄重发（v1 简化，见模块头）。
    if len(winners) >= 3:
        room["pending"] = None
        mj_abortive(room, data, "三家和了", now)
        return True
    tile = pending["tile"]
    from_seat = pending["from"]
    deltas = [0] * len(room["players"])
    parts = []
    for idx, (seat, res) in enumerate(winners):
        cost = res.cost
        # 立直棒只归「这批赢家里的第一个」：双响时不能把同一批供托领两遍。
        # M-02：供托是立直时已扣进池子的钱，只补给和牌者；放铳者只付
        # 「手牌点数 + 本场」，不再额外替池子付一遍（否则每根立直棒净蒸发 1000）。
        base = cost["main"] + cost["main_bonus"]
        gain = base + (cost["kyoutaku_bonus"] if idx == 0 else 0)
        deltas[seat] += gain
        # 双响时同一个放铳者要付两份，点数可为负（v1 不处理负分/破产）。
        deltas[from_seat] -= base
        parts.append("{} {}番{}符 {}点".format(
            room["players"][seat]["name"], res.han, res.fu, gain))
        mj_log_hand(room, "ron", seat, res=res, tile=tile, from_seat=from_seat, gain=gain)
    for i, d in enumerate(deltas):
        room["points"][i] += d
    for seat, res in winners:
        mj_record_win(room, data, seat, res, rinshan=pending.get("rinshan", False),
                      chankan=is_chankan, houtei=pending.get("houtei", False))
    room["kyoutaku"] = 0
    room["log"].append("{} 荣和 {} 的 {}（{}）".format(
        "、".join(room["players"][s]["name"] for s, _ in winners),
        room["players"][from_seat]["name"], tile_zh(tile), "；".join(parts)))
    # M-03：连庄看「和牌者是不是亲家」，不是放铳者——原写法亲家放铳会无限连庄、
    # 亲家荣和反而换庄。双响时任一和牌者是亲家即连庄。
    renchan = any(seat == room["dealer"] for seat, _ in winners)
    mj_end_hand(room, data, renchan=renchan, now=now)
    return True


def mj_do_call(room, data, me, kind, tiles, now):
    """执行吃/碰/明杠。tiles=组副露用手里的牌（吃 2 张、碰 2 张、明杠 3 张，136 id）。"""
    now = now or time.time()
    pending = room.get("pending")
    if not pending or room["phase"] != "call":
        return "现在没有可鸣的牌"
    if pending.get("chankan"):
        return "现在是抢杠窗口，只能荣或过"
    seat = room["players"].index(me)
    kinds = pending["offers"].get(seat) or []
    if kind not in kinds:
        return "你不能这样鸣"
    if any("ron" in (o or []) for i, o in pending["offers"].items() if i != seat):
        return "这张牌有人荣和，鸣不了"   # 荣和 > 杠碰吃（模块头注释承诺的优先级）
    # M-10：碰/杠优先于吃——下家不能抢在别人碰/杠之前把同一张吃走。
    others = [o or [] for i, o in pending["offers"].items() if i != seat]
    if kind == "chi" and any("pon" in o or "kan" in o for o in others):
        return "这张牌有人要碰/杠，吃不了"
    if kind == "pon" and any("kan" in o for o in others):
        return "这张牌有人要杠，碰不了"
    if kind in ("chi", "pon", "kan") and room["riichi"].get(me["token"]):
        return "立直后不能再吃碰杠"
    tile = pending["tile"]
    from_seat = pending["from"]
    hand = room["hands"].get(me["token"]) or []
    d34 = t34(tile)
    if kind == "chi":
        tys = sorted(t34(t) for t in tiles)
        # 整体校验:两张手里牌 + 鸣牌要拼成同花色 3 连（顺子）。
        # 旧判定只查「手里两张相邻」：既放过 5m+5m6m 这种非法顺子，又误拒 4m+6m 鸣 5m 的合法拆分
        trip = sorted(tys + [d34])
        if (len(tys) != 2 or trip[1] != trip[0] + 1 or trip[2] != trip[1] + 1
                or trip[2] // 9 != trip[0] // 9 or trip[0] // 9 >= 3):
            return "吃的两张要能和这张连成同花色顺子"
        taken = _take_from_hand(hand, tys)
        if len(taken) != 2:
            return "手牌凑不出这组顺子"
        meld = {"type": "chi", "tiles": sorted(taken + [tile], key=t34),
                "opened": True, "from": from_seat}
    elif kind == "pon":
        taken = _take_from_hand(hand, [t34(tile)] * 2)
        if len(taken) != 2:
            return "手牌凑不出这张的碰"
        meld = {"type": "pon", "tiles": sorted(taken + [tile], key=t34),
                "opened": True, "from": from_seat}
    elif kind == "kan":
        taken = _take_from_hand(hand, [t34(tile)] * 3)
        if len(taken) != 3:
            return "手牌凑不出这张的杠"
        meld = {"type": "kan", "tiles": sorted(taken + [tile], key=t34),
                "opened": True, "from": from_seat}
    else:
        return "不是能执行的鸣牌"
    for t in taken:
        hand.remove(t)
    room["melds"][me["token"]].append(meld)
    room["pending"] = None
    if room["firstAround"] < 4:
        for k in room["daburu"]:
            room["daburu"][k] = False   # 第一巡内有人鸣牌，双立直不成立（标准规则）
    room["firstAround"] = 99            # 有人鸣牌：第一巡相关（一发/四风连打）全关
    for k in room["ippatsu"]:
        room["ippatsu"][k] = False
    room["turn"] = seat
    room["drawn"] = None
    if kind == "kan":
        room["kans"] += 1
        room["doraCount"] += 1
        room["log"].append("{} 明杠 {} 的 {}".format(
            me["name"], room["players"][from_seat]["name"], tile_zh(tile)))
        if room["kans"] >= 4:
            return mj_abortive(room, data, "四杠散了", now)
        room["drawn"] = room["deadwall"].pop()   # 岭上补牌
        room["rinshan"] = True
    else:
        room["log"].append("{} {} 了 {} 的 {}".format(
            me["name"], "吃" if kind == "chi" else "碰",
            room["players"][from_seat]["name"], tile_zh(tile)))
        room["rinshan"] = False
    room["phase"] = "discard"
    room["turnDeadline"] = now + DISCARD_SECS
    return None


def mj_kakan(room, data, me, tile, now):
    """加杠：碰过的刻子 + 手里第 4 张。先开抢杠窗口，无人抢才成立。"""
    now = now or time.time()
    if room["phase"] != "discard" or room["drawn"] is None:
        return "现在不能加杠"
    if me["token"] != room["players"][room["turn"]]["token"]:
        return "还没轮到你"
    if room["riichi"].get(me["token"]):
        return "立直后不能加杠"
    hand = room["hands"].get(me["token"]) or []
    if tile not in hand and tile != room["drawn"]:
        return "手牌里没有这张"
    d34 = t34(tile)
    if not any(m["type"] == "pon" and t34(m["tiles"][0]) == d34
               for m in room["melds"].get(me["token"]) or []):
        return "没碰过这张，加不了杠"
    seat = room["players"].index(me)
    # 抢杠窗口只开荣和：offers 里只留 ron，别给出「抢杠碰」的按钮。
    offers = {i: ["ron"] for i, kinds in mj_claims_for(room, tile, seat, now).items() if "ron" in kinds}
    if offers:
        room["pending"] = {"tile": tile, "from": seat, "offers": offers,
                           "houtei": False, "chankan": True,
                           "kakanToken": me["token"], "deadline": now + CLAIM_SECS}
        room["phase"] = "call"
        # M-04：窗口期先把手里的摸牌挪走（不让别人看到），但必须快照下来，
        # 关窗 / 抢杠失败后由 _finish_kakan 回填——否则杠后少一张牌，永远和不了。
        room["_kakanDrawn"] = room["drawn"]
        room["drawn"] = None
        return None
    return _finish_kakan(room, data, me, me["token"], tile, now)


def _finish_kakan(room, data, me, token, tile, now):
    """加杠真正成立：碰升级成 shouminkan、翻新宝牌、补岭上牌。

    两个入口：没人能抢（mj_kakan 直接调）、抢杠窗口全员过后（mj_act / mj_auto 分流调）。
    type 必须写 shouminkan——库把 KAN/SHOUMINKAN 同等当杠算符，留在 pon 会少算杠符与杠子役。
    """
    d34 = t34(tile)
    melds = room["melds"].get(token) or []
    stash = room.pop("_kakanDrawn", None)   # M-04：抢杠窗口期暂存的摸牌
    target = next((m for m in melds if m["type"] == "pon" and t34(m["tiles"][0]) == d34), None)
    if target is None:
        if room.get("drawn") is None:
            room["drawn"] = stash        # 异常路径也别吞掉玩家的摸牌
        room["phase"] = "discard"
        return "找不到要加杠的碰"
    target["type"] = "shouminkan"
    target["tiles"].append(tile)
    hand = room["hands"].get(token) or []
    if tile in hand:
        hand.remove(tile)      # tile 也可能就是刚摸的那张（已不在手牌数组）
        # M-04：加杠张取自手牌时，原来摸到的那张不能丢——先折回手牌再补岭上，
        # 否则玩家平白少一张牌（杠后张数错、听不了/和不了）。
        restore = room["drawn"] if room.get("drawn") is not None else stash
        if restore is not None:
            hand.append(restore)
    room["drawn"] = None
    # R-5：加杠也是杠——kans/doraCount 要 +1，四杠散了计数不能漏
    room["kans"] += 1
    room["doraCount"] += 1
    if room["kans"] >= 4:
        return mj_abortive(room, data, "四杠散了", now)
    room["drawn"] = room["deadwall"].pop()
    room["rinshan"] = True
    room["phase"] = "discard"
    room["turnDeadline"] = now + DISCARD_SECS
    return None


def mj_ankan(room, data, me, tile, now):
    """暗杠：手里 + 刚摸的牌凑齐 4 张同型。"""
    now = now or time.time()
    if room["phase"] != "discard" or room["drawn"] is None:
        return "现在不能暗杠"
    if me["token"] != room["players"][room["turn"]]["token"]:
        return "还没轮到你"
    hand = room["hands"].get(me["token"]) or []
    d34 = t34(tile)
    # R-3（P1 修复）：按同型出现次数拆分——hand 里数出来几张、drawn 是不是该型，
    # 各取所需。原代码 `room["drawn"] not in same` 是值比对，手牌里已有同 id 时
    # 会误判 drawn_used=False，导致「手里 3 张 + 摸到第 4 张」的实战主路径必拒
    hand_ct = sum(1 for t in hand if t34(t) == d34)
    drawn_used = t34(room["drawn"]) == d34 and hand_ct < 4
    total = hand_ct + (1 if drawn_used else 0)
    if tile not in hand and tile != room["drawn"]:
        return "手牌里没有这张"
    if total != 4:
        return "暗杠要凑齐 4 张"
    same = [t for t in hand if t34(t) == d34][:4]
    if drawn_used:
        same.append(room["drawn"])
    # 只 remove 真在手牌数组里的张（摸牌张单独存放，不在 hand 里）
    hand_part = same[:len(same) - (1 if drawn_used else 0)]
    for t in hand_part:
        hand.remove(t)
    # M-05：暗杠张全取自手牌时，原来摸到的那张要折回手牌再补岭上，
    # 否则和 M-04 同根因——玩家平白少一张牌。
    if not drawn_used and room.get("drawn") is not None:
        hand.append(room["drawn"])
    room["drawn"] = None
    room["melds"][me["token"]].append(
        {"type": "kan", "tiles": sorted(same, key=t34), "opened": False, "from": -1})
    room["kans"] += 1
    room["doraCount"] += 1
    if room["firstAround"] < 4:
        for k in room["daburu"]:
            room["daburu"][k] = False   # 第一巡内暗杠，双立直不成立（标准规则）
    room["log"].append("{} 暗杠 {}".format(me["name"], tile_zh(tile)))
    room["drawn"] = None
    if room["kans"] >= 4:
        return mj_abortive(room, data, "四杠散了", now)
    room["drawn"] = room["deadwall"].pop()
    room["rinshan"] = True
    room["phase"] = "discard"
    room["turnDeadline"] = now + DISCARD_SECS
    return None


# ---------- 行动：自摸 / 九种九牌 ----------
def mj_tsumo(room, data, me, now):
    """自摸结算：库的 cost 里 main/additional 都是「单家支付额」，所以要按亲/闲乘人数。

    亲家：三家各付 main+main_bonus；闲家：亲家付 main+main_bonus、另两家各付
    additional+additional_bonus；kyoutaku_bonus（供托）只给和牌者一次。
    """
    now = now or time.time()
    if room["phase"] != "discard" or room["drawn"] is None:
        return "现在不能自摸"
    if me["token"] != room["players"][room["turn"]]["token"]:
        return "还没轮到你"
    seat = room["players"].index(me)
    tile = room["drawn"]
    res = mj_eval(room, seat, tile, True, is_rinshan=room["rinshan"],
                  is_haitei=not room["wall"])
    if not res:
        return "这把还不能和"
    cost = res.cost
    deltas = [0] * len(room["players"])
    dealer = seat == room["dealer"]
    if dealer:
        pay = cost["main"] + cost["main_bonus"]
        for i in range(4):
            if i != seat:
                deltas[i] -= pay
        deltas[seat] += pay * 3 + cost["kyoutaku_bonus"]
    else:
        dealer_pay = cost["main"] + cost["main_bonus"]
        other_pay = cost["additional"] + cost["additional_bonus"]
        for i in range(4):
            if i == seat:
                continue
            deltas[i] -= dealer_pay if i == room["dealer"] else other_pay
        deltas[seat] += dealer_pay + other_pay * 2 + cost["kyoutaku_bonus"]
    for i in range(4):
        room["points"][i] += deltas[i]
    mj_record_win(room, data, seat, res, rinshan=room["rinshan"],
                  houtei=False, haitei=not room["wall"])
    room["kyoutaku"] = 0
    room["log"].append("{} 自摸 {}（{}番{}符，{}点）".format(
        me["name"], tile_zh(tile), res.han, res.fu, deltas[seat]))
    room["log"].append("和牌：" + tiles_zh(room["hands"][me["token"]] + [tile]))
    mj_log_hand(room, "tsumo", seat, res=res, tile=tile, gain=deltas[seat])
    mj_end_hand(room, data, renchan=dealer, now=now)
    return None


def mj_nine(room, data, me, now):
    """九种九牌：自家第一巡且 ≥9 种幺九字牌。"""
    now = now or time.time()
    if room["phase"] != "discard" or room["drawn"] is None:
        return "现在不能宣告九种九牌"
    if me["token"] != room["players"][room["turn"]]["token"]:
        return "还没轮到你"
    if room["firstAround"] >= 4:
        return "只有第一巡能宣告"
    hand = (room["hands"].get(me["token"]) or []) + [room["drawn"]]
    if len({t34(t) for t in hand if t34(t) in TERMINALS}) < 9:
        return "幺九字牌不足 9 种"
    return mj_abortive(room, data, "九种九牌", now)


# ---------- 收尾：流局 / 换局 / 终局 ----------
def mj_abortive(room, data, reason, now):
    """途中流局：亲家连庄（同局重打）、本场+1、供托留在桌上。"""
    room["pending"] = None
    # M-04：窗口期流局/作废同样要丢弃抢杠快照，否则残值会活到下一局（潜伏泄漏）。
    room.pop("_kakanDrawn", None)
    # 途中流局不吃听牌罚符、不动点数；立直棒留在桌上（不清 kyoutaku），本场 +1 后重发。
    room["log"].append("{}——途中流局，{} 连庄".format(reason, room["players"][room["dealer"]]["name"]))
    mj_log_hand(room, "ryuukyoku", None, reason=reason)
    room["honba"] += 1
    mj_deal_hand(room, now, random.Random())
    return None


def mj_ryuukyoku(room, data, now):
    """荒牌流局：3000 点由未听分摊给听牌；亲听连庄。"""
    room["pending"] = None
    room.pop("_kakanDrawn", None)   # M-04：荒牌流局同样丢弃抢杠快照
    tenpai = [i for i in range(4)
              if mj_is_tenpai(room, room["players"][i]["token"])]
    room["log"].append("牌墙摸空，流局（听牌 {} 家）".format(len(tenpai)))
    mj_log_hand(room, "ryuukyoku", None, reason="荒牌流局",
                tenpai=[room["players"][i]["name"] for i in tenpai])
    if 0 < len(tenpai) < 4:
        # 标准 3000 点罚符：听牌 n 家每家收 3000/n，未听每家付 3000/(4-n)；全听/全不听不收付。
        share = {1: 3000, 2: 1500, 3: 1000}[len(tenpai)]
        deltas = [0] * 4
        for i in range(4):
            if i in tenpai:
                deltas[i] += share
            else:
                deltas[i] -= 3000 // (4 - len(tenpai))
        for i in range(4):
            room["points"][i] += deltas[i]
        room["log"].append("听牌 {}（未听各付 {}）".format(
            "、".join(room["players"][i]["name"] for i in tenpai), 3000 // (4 - len(tenpai))))
    renchan = room["dealer"] in tenpai
    room["honba"] += 1
    # R-7：荒牌流局亲听连庄——局数不进（标准规则），否则东风战下流局提前耗完 4 局
    if not renchan:
        room["hand"] += 1
        room["dealer"] = (room["dealer"] + 1) % 4
    if room["hand"] >= room.get("totalHands", 8):
        return mj_settle_game(room, data, now)
    mj_deal_hand(room, now, random.Random())
    return None


def mj_end_hand(room, data, renchan, now):
    """有人和了：亲家和=连庄本场+1；否则换庄本场清零。终局判定。"""
    room["pending"] = None
    room.pop("_kakanDrawn", None)     # M-04：抢杠窗口里被抢和时，暂存摸牌随本局作废
    if renchan:
        room["honba"] += 1
        room["log"].append("亲家连庄（{} 本场）".format(room["honba"]))
    else:
        room["honba"] = 0
        room["hand"] += 1
        room["dealer"] = (room["dealer"] + 1) % 4
        room["log"].append("换庄：下局 {} 亲家".format(room["players"][room["dealer"]]["name"]))
    # totalHands 是后加的键（东风战开关）：老房间没有，缺省按半庄 8 局。
    if room["hand"] >= room.get("totalHands", 8):
        return mj_settle_game(room, data, now)
    mj_deal_hand(room, now, random.Random())
    return None


def mj_settle_game(room, data, now):
    """半庄终了：顺位积分（1st+10/2nd+6/3rd+3/4th+1，日限 6 局）、战报、游玩日志。"""
    order = sorted(range(len(room["players"])), key=lambda i: -room["points"][i])
    room["phase"] = "over"
    gains = {}
    hards = {}
    # I-11 下注结算：每人按（最终点数−25000)×底注÷25000 换算积分变动。
    # 底注自 2026-11-07 放宽到 5 的倍数（原 250 整倍数才能整除）→ 除不尽时
    # 每人四舍五入取最接近的整分（|误差|<0.5 分），余数随头名找平一起兜底，
    # 总和严格守恒（供托余棒不回池的漂移本来也走这条路径找平）。
    bet = room.get("bet") or 0
    bets = {}
    if bet:
        # +12500 是半个 25000：整数除法向下取整，加半个单位才等价四舍五入到整分。
        changes = [((room["points"][i] - START_PTS) * bet + 12500) // 25000
                   for i in range(len(room["players"]))]
        changes[order[0]] -= sum(changes)   # 头名找平：总和归零
        pays = [(room["players"][i].get("pass"), -changes[i])
                for i in range(len(room["players"])) if changes[i] < 0]
        recv = [(room["players"][i].get("pass"), changes[i])
                for i in range(len(room["players"])) if changes[i] > 0]
        # settle_bets 只做搬运（余额不足按余额扣），返回实际净变动，也就是 standings 里的 chg。
        bets = settle_bets(data, pays, recv)
    for rank, seat in enumerate(order):
        p = room["players"][seat]
        # 每日 6 局限次在这里生效：超限改发 1 分辛苦分，但名次统计与战报照记，生涯数据不吃限次。
        flag = {}
        got = grant_daily(data, p.get("pass"), "mj", MJ_BID_CAP, PLACE_PTS[rank], out=flag) if p.get("pass") else 0
        if got:
            gains[p["token"]] = got
            if flag.get("hardship"):
                hards[p["token"]] = True
        rec = pass_record(data, p.get("pass")) if p.get("pass") else None
        if rec:
            st_inc(rec, "mj_{}".format(rank + 1))
            check_ach(data, p["pass"], rec)
            log_play("mj", p["pass"], p["name"], "rank{}".format(rank + 1), got,
                     extra={"final": room["points"][seat]})
        if rank == 0 and p.get("pass"):
            add_report(data, "{} 麻将半庄头名（{} 点）".format(p["name"], room["points"][seat]), p.get("pass"))
        p["score"] = rank + 1
    room["_gains"] = gains
    room["_hardship"] = hards
    room["_bets"] = bets
    room["standings"] = [{"name": room["players"][i]["name"],
                          "pts": room["points"][i], "rank": order.index(i) + 1,
                          "chg": bets.get(room["players"][i].get("pass"), 0)}
                         for i in range(len(room["players"]))]
    room["log"].append("半庄终了！头名 {}{}".format(
        room["players"][order[0]]["name"],
        " · 底注 {}".format(bet) if bet else ""))
    return None


# ---------- 行动总入口 ----------
def mj_act(room, data, me, payload, now):
    """统一行动分发。payload.kind: discard/riichi/tsumo/ankan/kakan/nine/
    chi/pon/kan/ron/pass。返回错误文案或 None。"""
    kind = str(payload.get("kind", ""))
    now = now or time.time()
    if room["status"] != "playing":
        return "对局还没开始"
    # 两类行动对应两种 phase：鸣牌窗口类要 phase=="call"，自家手番类要 phase=="discard"；
    # 这里只粗筛，逐项校验在各 mj_* 里——别在错窗口直接改状态。
    if kind in ("chi", "pon", "kan", "ron", "pass"):
        pending = room.get("pending")
        if not pending or room["phase"] != "call":
            return "现在没有可鸣的牌"
        seat = room["players"].index(me)
        if seat not in pending["offers"] and kind != "pass":
            return "轮不到你鸣"
        if kind == "pass":
            if "ron" in (pending["offers"].get(seat) or []):
                # M-09：能荣却点了过 -> 临时振听，直到自己下一次打牌（自摸不受限）。
                room.setdefault("furiten", {})[me["token"]] = True
            pending["offers"].pop(seat, None)
            if not pending["offers"]:
                # 全员都点了「过」：立即推进，别死等 8 秒窗口（一局被 N×8s 拖长）
                room["pending"] = None
                if pending.get("chankan"):
                    # R-6（A-51 引入的回归修复）：抢杠窗口全员过 → 加杠成立，
                    # 必须走 _finish_kakan 分流，否则加杠被静默取消、宝牌不翻
                    ktok = pending.get("kakanToken")
                    kme = next((p for p in room["players"] if p["token"] == ktok), None)
                    room["phase"] = "discard"
                    return _finish_kakan(room, data, kme, ktok, pending["tile"], now)
                room["phase"] = "wait"
                mj_advance(room, data, now)
                return None
            room["pending"] = pending
            return None
        if kind == "ron":
            if pending.get("chankan"):
                ok = mj_resolve_rons(room, data, now, is_chankan=True)
                if not ok:
                    return "抢杠没和成"
                return None
            ok = mj_resolve_rons(room, data, now)
            if not ok:
                return "荣和没成立"
            return None
        return mj_do_call(room, data, me, kind, payload.get("tiles") or [], now)
    if kind == "discard":
        return mj_discard(room, data, me, int(payload.get("tile", -1)), now=now)
    if kind == "riichi":
        return mj_discard(room, data, me, int(payload.get("tile", -1)), riichi=True, now=now)
    if kind == "tsumo":
        return mj_tsumo(room, data, me, now)
    if kind == "ankan":
        return mj_ankan(room, data, me, int(payload.get("tile", -1)), now)
    if kind == "kakan":
        return mj_kakan(room, data, me, int(payload.get("tile", -1)), now)
    if kind == "nine":
        return mj_nine(room, data, me, now)
    return "不认识的行动"


# ---------- 代打（tick） ----------
def mj_auto(room, data, now):
    """确定性代打：摸切 / 鸣牌窗口全过。"""
    me = mj_current(room)
    if me is None:
        return False
    if room["phase"] == "discard":
        hand = room["hands"].get(me["token"]) or []
        # 有摸牌就摸切；没有（刚吃碰完）就退化成打最大的一张，保证对局总能往前走。
        tile = room["drawn"] if room["drawn"] is not None else (sorted(hand, key=t34)[-1] if hand else None)
        if tile is None:
            return False
        return mj_discard(room, data, me, tile, now=now) is None
    if room["phase"] == "call":
        pending = room.get("pending") or {}
        if pending.get("chankan") and pending.get("kakanToken"):
            kakan_me = next((p for p in room["players"] if p["token"] == pending["kakanToken"]), None)
            room["pending"] = None
            room["phase"] = "discard"
            if kakan_me:
                return _finish_kakan(room, data, kakan_me, pending["kakanToken"], pending["tile"], now) is None
            return False
        # M-09：窗口超时/代打全过等同于「能荣却过了」-> 标临时振听。
        for i, o in (pending.get("offers") or {}).items():
            if "ron" in (o or []):
                room.setdefault("furiten", {})[room["players"][i]["token"]] = True
        room["pending"] = None
        room["phase"] = "wait"
        # I-14③：全过与下家摸牌并在同一次 tick 连做，砍掉「再等一次轮询」的 ~700ms
        mj_advance(room, data, now)
        return True
    return False


def mj_tick(room, data, now):
    """state 轮询惰性推进：wait→下家摸牌；出牌超时/掉线→摸切；鸣牌超时→全过。"""
    if room["status"] != "playing" or room["phase"] not in ("discard", "call", "wait"):
        return False
    # 没有后台线程：/api/state 每次轮询在 LOCK 内先调这里再出 view，超时推进全靠它。
    if room["phase"] == "wait":
        return mj_advance(room, data, now) is None
    me = mj_current(room)
    if me is None:
        return False
    gone = is_gone(me, now)
    if room["phase"] == "discard":
        timeout = now > (room.get("turnDeadline") or 0)
        if gone or timeout:
            return mj_auto(room, data, now)
        return False
    # call 窗口：没人行动且到点 -> 全过（或完成被抢杠拦下的加杠）
    pending = room.get("pending") or {}
    if now > (pending.get("deadline") or 0):
        return mj_auto(room, data, now)
    return False


# ---------- 视图 ----------
def mj_view(r, code, token, now=None, data=None):
    """构造给前端的视图：按 token 定制，不带别人的手牌、牌墙内容和里宝指示牌。

    每次轮询都会调（进来先 beat 心跳），所以只读 room、不推进对局——推进是 mj_tick 的事。
    """
    now = now or time.time()
    pres = PRESENCE.setdefault(code, {})
    if token:
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    me = find_player(r, token) if token else None
    my_seat = r["players"].index(me) if me in r["players"] else None
    cur = mj_current(r)
    playing = r["status"] == "playing"
    seats = []
    for i, p in enumerate(r["players"]):
        seats.append({
            "name": p["name"], "av": avatar_of(data, p.get("pass")), "here": p["token"] in members, "left": bool(p.get("left")),
            # I-31②③：pid 给「点名字看档案」，np 给「铭牌玩家名字金色」；匿名（无 pid）前端降级为纯文本
            "pid": p.get("pass") or None, "np": nameplate_of(data, p.get("pass")),
            "pts": (r.get("points") or [START_PTS] * 4)[i],
            "wind": WIND_ZH[seat_wind(r, i)] if playing else "",
            "isDealer": playing and i == r.get("dealer"),
            "riichi": bool(r.get("riichi", {}).get(p["token"])),
            "nHand": len(r.get("hands", {}).get(p["token"]) or []),
            "melds": r.get("melds", {}).get(p["token"]) or [],
            "river": [d["t"] for d in r.get("rivers", {}).get(p["token"]) or []],
            "riverRiichi": [j for j, d in enumerate(r.get("rivers", {}).get(p["token"]) or [])
                            if d["riichi"]],
        })
    st = {"code": code, "status": r["status"], "phase": r["phase"],
          "host": token == r["host"], "gameNo": r.get("gameNo", 0),
          "bet": r.get("bet", 0),
          "handLabel": (round_label(r) + "{}本場".format(r["honba"])) if playing else "",
          "wallLeft": len(r.get("wall") or []),
          "dora": mj_dora_indicators(r) if playing else [],
          "kyoutaku": r.get("kyoutaku", 0),
          "seats": seats,
          "turnName": cur["name"] if cur else "",
          # I-15b：行动者剩余时限全局下发——观战/等待回合也算得出倒计时（原来只藏在 you 里）
          "turnEndsAt": int(r["turnDeadline"] * 1000) if r.get("turnDeadline") else None,
          "serverNow": int(now * 1000),
          "log": r["log"][-8:]}
    if r["phase"] == "call" and r.get("pending"):
        st["claimTile"] = r["pending"]["tile"]
        st["claimFrom"] = r["players"][r["pending"]["from"]]["name"]
        st["claimEndsAt"] = int(r["pending"]["deadline"] * 1000)
        if me and my_seat is not None and my_seat in r["pending"]["offers"]:
            st["myClaims"] = r["pending"]["offers"][my_seat]
    if me and playing and my_seat is not None:
        hand = sorted(r["hands"].get(token) or [], key=t34)
        opts = {"tsumo": False, "riichi": False, "ankan": [], "kakan": [], "nine": False}
        # 可用行动由服务端预判下发（自摸/立直/暗杠/加杠/九种），前端只负责亮按钮；
        # 判定口径必须与 mj_act 里的校验一致，否则会出现「按钮点了报错」。
        if my_seat == r["turn"] and r["phase"] == "discard" and r["drawn"] is not None:
            opts["tsumo"] = bool(mj_eval(r, my_seat, r["drawn"], True,
                                         is_rinshan=r["rinshan"], is_haitei=not r["wall"]))
            opts["riichi"] = (not r["riichi"].get(token)) and mj_is_menzen(r, token) \
                and mj_is_tenpai(r, token) and r["points"][my_seat] >= 1000
            hand_all = hand + [r["drawn"]]
            cnt = {}
            for t in hand_all:
                cnt.setdefault(t34(t), []).append(t)
            opts["ankan"] = [v[0] for v in cnt.values() if len(v) == 4]
            opts["kakan"] = [v[0] for v in cnt.values() if len(v) == 1 and any(
                m["type"] == "pon" and t34(m["tiles"][0]) == v[0]
                for m in r["melds"].get(token) or [])]
            opts["nine"] = r["firstAround"] < 4 and len(
                {t34(t) for t in hand_all if t34(t) in TERMINALS}) >= 9
        st["you"] = {"name": me["name"], "hand": hand,
                     "drawn": r["drawn"] if my_seat == r["turn"] else None,
                     "seat": my_seat, "wind": WIND_ZH[seat_wind(r, my_seat)],
                     "isDealer": my_seat == r.get("dealer"),
                     "riichi": bool(r["riichi"].get(token)),
                     "isTurn": my_seat == r["turn"] and r["phase"] == "discard",
                     "opts": opts,
                     "turnEndsAt": int(r["turnDeadline"] * 1000) if r.get("turnDeadline") else None}
        # 拍板口 14：听牌提示——是否听牌 + 待哪些牌（副露后也能算，34 型逐个试和）。
        # 摸鱼群水平参差，零辅助的新手全程陪跑；速查表在前端
        tenpai = mj_is_tenpai(r, token)
        waits = []
        if tenpai:
            closed = mj_closed_34(r, token)
            meld_ct = sum(len(m["tiles"]) for m in (r["melds"].get(token) or []))
            need = 14 - meld_ct                       # 整手含和牌张的张数
            for ty in range(34):
                if closed[ty] >= 4:
                    continue
                res = mj_eval(r, my_seat, ty * 4, False)
                if res is not None:
                    waits.append(tile_zh(ty * 4))
        st["you"]["tenpai"] = tenpai
        st["you"]["waits"] = waits
    if r["phase"] == "over":
        st["standings"] = r.get("standings") or []
        if me:
            st["myGain"] = (r.get("_gains") or {}).get(token, 0)
            st["myHardship"] = bool((r.get("_hardship") or {}).get(token))
    return st


# ---------- 路由（I-04 批次 A 自 app.py if-chain 迁入；create/join/start 走 gq.rooms 牌桌壳） ----------

def mj_act_route(h, payload):
    """act 路由：校验 tiles 形状 -> 持 LOCK 取房 -> mj_act 分发 -> 落盘并回最新 view。

    取房、行动、存盘、构造 view 全在同一把 LOCK 内，回给前端的状态与刚落盘的一致。
    """
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    act = payload.get("act") if isinstance(payload.get("act"), dict) else payload
    tiles = act.get("tiles")
    if tiles is not None and (not isinstance(tiles, list)
                              or any(not isinstance(t, int) for t in tiles)):
        h._json({"error": "tiles 得是牌号数组"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "mj", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        now = time.time()
        try:
            err = mj_act(room, data, me, act, now)
        except (TypeError, ValueError):
            err = "行动参数不对"
        if err:
            h._json({"error": err}, 400)
            return
        room["activity"] = now
        save_state(data)
        h._json({"state": mj_view(room, code, token, now, data=data)})
    return


_routes = shared_room_shell("mj", "麻将", MJ_PLAYER_MAX, mj_room, mj_start_game)
_routes["act"] = mj_act_route


# ---------- 段位（I-04 批次 C 自 gq/points.py 随游戏迁入） ----------
MJ_TIERS = ((20, "雀圣"), (10, "役满常客"), (5, "副露老手"), (1, "初学立直"), (0, "刚碰第一坎"))

def mj_tier(firsts):
    """生涯头名数 -> 段位名：MJ_TIERS 从高到低取第一个达标的阈值。"""
    for th, name in MJ_TIERS:
        if firsts >= th:
            return name
    return "刚碰第一坎"

# room_game=True：mj 进 ROOM_GAMES，房号分配/大厅/room/leave 都按共享牌桌走。
register("mj", tier_fn=mj_tier, routes=_routes, view=mj_view, tick=mj_tick, room_game=True, max_players=MJ_PLAYER_MAX)
