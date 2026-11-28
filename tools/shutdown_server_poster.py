# -*- coding: utf-8 -*-
"""服务器侧关服数据卡：读 server_stats.json → deliverables/shutdown/ 出 5 张 1080×1440 暗色卡。

用法：
    python tools/shutdown_server_poster.py --stats _backup/20261128/server/server_stats.json

口径与统计见 tools/shutdown_server.py 头注释。视觉沿用 shutdown_poster.py 的 BASE_CSS。
"""
import argparse
import json
from pathlib import Path

from shutdown_poster import BASE_CSS

OUT = Path(__file__).resolve().parent.parent / "deliverables" / "shutdown"
W = "一二三四五六日"

EXTRA_CSS = """
  .page{padding-bottom:64px}
  .sub{margin-top:12px; font-size:25px; color:var(--muted); letter-spacing:.08em}
  .kpi{margin-top:40px; width:100%; display:grid; grid-template-columns:1fr 1fr 1fr}
  .kpi > div{padding:22px 10px; border-bottom:1px solid var(--line)}
  .kpi > div:nth-child(3n+2){border-left:1px solid var(--line); border-right:1px solid var(--line)}
  .kpi .k{font-size:19px; letter-spacing:.2em; color:var(--hint)}
  .kpi .v{margin-top:10px; font-size:28px; color:var(--ink); font-family:Consolas,"Microsoft YaHei",monospace; white-space:nowrap}
  .kpi .v em{display:block; margin-top:7px; font-style:normal; color:var(--mint); font-size:19px;
    letter-spacing:.05em; font-family:"Microsoft YaHei",sans-serif}
  table.t{width:100%; border-collapse:collapse; margin-top:26px; font-size:20px; table-layout:fixed}
  table.t.small{font-size:17px}
  table.t th{color:var(--hint); font-weight:400; letter-spacing:.14em; font-size:15px;
    text-align:left; padding:0 8px 10px; border-bottom:1px solid var(--line)}
  table.t td{padding:9px 8px; text-align:left; color:var(--ink); border-bottom:1px solid rgba(37,49,63,.55);
    font-family:Consolas,"Microsoft YaHei",monospace; overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
  table.t tr:last-child td{border-bottom:none}
  table.t td.hi{color:var(--amber)}
  table.t td.dim{color:var(--muted)}
  table.t td.r,table.t th.r{text-align:right}
  table.t.small td,table.t.small th{padding:6px 6px}
  .foot{margin-top:18px; font-size:16px; color:var(--hint); line-height:1.65; letter-spacing:.02em; text-align:left}
  .foot b{color:var(--muted); font-weight:400}
  .chart{margin-top:22px; width:100%}
  .cap{margin-top:16px; font-size:18px; color:var(--hint); letter-spacing:.16em}
"""


def card(eyebrow, body, hero="", date="2026.11.28 · SERVER RETIREMENT CEREMONY"):
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<style>{BASE_CSS}{EXTRA_CSS}</style></head>
<body>
  <div class="carbon"></div><div class="frame"></div>
  <div class="page">
    <div class="brand"><span class="dot"></span><b>群友小站</b><span>GROUP&nbsp;QUIZ</span></div>
    <div class="eyebrow">{eyebrow}</div>
    {hero}
    {body}
    <div class="date">{date}</div>
  </div>
</body></html>"""


def hero_block(num, unit, sub="", size=150):
    u = (f"<span style='font-size:.32em;font-style:italic;margin-left:12px;color:var(--amber)'>{unit}</span>"
         if unit else "")
    s = f"<div class='sub'>{sub}</div>" if sub else ""
    return (f"<div class='num' style='font-size:{size}px'>{num}{u}</div>"
            f"<div class='num-rule'></div>{s}")


def kpi_row(items):
    return "<div class='kpi'>" + "".join(
        f"<div><div class='k'>{k}</div><div class='v'>{v}<em>{note}</em></div></div>"
        for k, v, note in items) + "</div>"


# ------------------------------------------------------------------ 08 总览

def build_overview(st):
    t = st["totals"]
    m = st["monitor"]
    rt, ins = m["runtime"], m["instance"]
    cpus = [p["cpu"] for p in m["daily_points"]]
    mems = [p["mem"] for p in m["daily_points"]]
    cpu_avg, mem_avg = sum(cpus) / len(cpus), sum(mems) / len(mems)

    kpi = [
        ("实例规格", "2 核 · 2 GB", "50 GB SSD · 广州四区"),
        ("公网带宽", "4 Mbps", "300 GB / 月 流量包"),
        ("连续运行", "23 天 22 小时", "一次没重启"),
        ("部署版本", f"{rt['deploys']} 次", "全部带备份与预检"),
        ("系统盘占用", rt["disk_used"], f"{rt['disk_pct']}% · 备份占 166 MB"),
        ("公网流量", "16.5 GB", "占套餐 5.5%"),
        ("CPU 峰值", f"{m['peaks']['cpu']}%", f"日均 {cpu_avg:.1f}%"),
        ("内存峰值", f"{m['peaks']['mem']}%", f"日均 {mem_avg:.1f}%"),
        ("宕机 / OOM", "0 次", "零重启、零 OOM"),
    ]
    rows = [
        ("同时在线峰值", f"{t['peak_online']} 人", "小时口径；30 分钟滑窗上界 9 人"),
        ("真实玩家", f"{t['players']} 人", f"{t['plays_real']} 局有效对局（剔测试号）"),
        ("门禁拦截", f"{t['gate_blocked']:,} 次", f"来自 {t['attack_ips']} 个 IP，无一攻破"),
        ("进程内存", f"{rt['mem_used_mb']} / {rt['mem_total_mb']} MB", "退役前实测常驻"),
        ("TCP 连接", f"{m['live']['tcp_total']} 条", f"estab {m['live']['tcp_estab']} · timewait {m['live']['tcp_timewait']}"),
    ]
    trs = "".join(
        f"<tr><td class='dim' style='width:30%'>{a}</td><td class='hi' style='width:26%'>{b}</td>"
        f"<td class='dim' style='font-size:16px'>{c}</td></tr>" for a, b, c in rows)
    body = f"""
    {kpi_row(kpi)}
    <table class='t'><tr><th style='width:30%'>项目</th><th style='width:26%'>数值</th><th>备注</th></tr>{trs}</table>
    <div class='foot'>资源取轻量云监控日粒度峰值；运行时长、磁盘、流量、连接数为 11-28 15:35 实测。
    <b>{ins['id']} · {ins['region']}</b> · 2026-11-04 开机 · 2026-12-04 到期。</div>"""
    return card("INFRASTRUCTURE · 服务器侧", body,
                hero=hero_block("24", "天", "开服到关服，一次没宕"))


# ------------------------------------------------------------------ 09 在线峰值

def build_online(st):
    t, days = st["totals"], st["daily"]
    peak = t["peak_online"]
    n = len(days)
    H, ymax, gap, pad_l = 300, 8, 6, 26
    bw = (888 - pad_l - gap * (n - 1)) / n
    parts = []
    for g in (4, 8):
        y = H - (g / ymax) * H
        parts.append(f"<line x1='{pad_l}' y1='{y:.1f}' x2='888' y2='{y:.1f}' "
                     f"stroke='rgba(37,49,63,.85)' stroke-dasharray='3 5'/>")
        parts.append(f"<text x='{pad_l - 8}' y='{y + 4:.1f}' fill='#687D94' font-size='12' "
                     f"text-anchor='end' font-family='Consolas,monospace'>{g}</text>")
    for i, d in enumerate(days):
        v = d["peak_online"]
        h = max((v / ymax) * H, 2.5) if v else 2.5
        x = pad_l + i * (bw + gap)
        y = H - h
        if v >= peak:
            fill = "#F2B544"
        elif v >= 5:
            fill = "rgba(242,181,68,.62)"
        elif v:
            fill = "rgba(242,181,68,.34)"
        else:
            fill = "rgba(37,49,63,.85)"
        parts.append(f"<rect x='{x:.1f}' y='{y:.1f}' width='{bw:.1f}' height='{h:.1f}' fill='{fill}' rx='2'/>")
        if v and (v >= peak or i % 3 == 0):
            parts.append(f"<text x='{x + bw / 2:.1f}' y='{y - 7:.1f}' fill='#9CAEC2' font-size='13' "
                         f"text-anchor='middle' font-family='Consolas,monospace'>{v}</text>")
        if i % 3 == 0:
            parts.append(f"<text x='{x + bw / 2:.1f}' y='{H + 21}' fill='#5B6E83' font-size='12' "
                         f"text-anchor='middle' font-family='Consolas,monospace'>{d['date'][5:]}</text>")
    svg = (f"<svg class='chart' viewBox='0 -14 888 {H + 44}' width='100%' height='{H + 44}'>"
           + "".join(parts) + "</svg>")

    avg_peak = sum(d["peak_online"] for d in days) / n
    kpi = [
        ("日均峰值", f"{avg_peak:.1f} 人", "24 天逐日峰值的平均"),
        ("≥5 人的日子", f"{st['days_ge5']} 天", "真正坐满一屋子的场次"),
        ("整日零对局", f"{len(st['empty_days'])} 天", "11-09 ~ 11-12 四连空"),
    ]
    trs = "".join(
        f"<tr><td class='hi'>{p['date']}</td><td class='r dim'>{p['hour']:02d}:00 – {p['hour']:02d}:59</td>"
        f"<td class='r hi'>{p['n']} 人</td></tr>" for p in st["peak_hours"][:5])
    body = f"""
    {svg}
    {kpi_row(kpi).replace("class='kpi'", "class='kpi' style='margin-top:26px'")}
    <table class='t' style='margin-top:18px'>
      <tr><th style='width:38%'>全期并列顶格时段</th><th class='r' style='width:38%'>时间</th><th class='r'>在场</th></tr>{trs}
    </table>
    <div class='foot'>口径：<b>「在场」= 该自然小时内有过一局记录的通行证去重数</b>，测试号已剔除；
    同一 30 分钟滑窗跨整点会多 1 人（上界 {t['burst30']} 人 @ {t['burst30_at'][5:]}）。
    页面上没有心跳，所以这是<b>行为在线</b>——真人只会更多，不会更少。</div>"""
    return card("CONCURRENCY · 同时在线", body,
                hero=hero_block(str(peak), "人",
                                f"峰值同时在线 · {t['peak_at'][5:].replace('-', '/')} 开服第 2 天"))


# ------------------------------------------------------------------ 10 热力

def build_heat(st):
    heat, peak = st["heat_online"], st["totals"]["peak_online"]
    cw, ch, gp, left, top = 31, 34, 4, 58, 30
    cells = []
    for c in range(24):
        x = left + c * (cw + gp) + cw / 2
        cells.append(f"<text x='{x}' y='{top - 10}' fill='#687D94' font-size='12' "
                     f"text-anchor='middle' font-family='Consolas,monospace'>{c:02d}</text>")
    # 五档配色：没人 / 1-2 / 3-4 / 5-6 / 顶格
    def tone(v):
        if not v:
            return "rgba(37,49,63,.32)", ""
        if v >= 7:
            return "#F2B544", "#0B0F17"
        if v >= 5:
            return "rgba(242,181,68,.72)", "#221A08"
        if v >= 3:
            return "rgba(242,181,68,.46)", "#F6EBD8"
        return "rgba(242,181,68,.24)", "#EAF1F8"

    for r in range(7):
        for c in range(24):
            v = heat[r][c]
            fill, col = tone(v)
            x, y = left + c * (cw + gp), top + r * (ch + gp)
            cells.append(f"<rect x='{x}' y='{y}' width='{cw}' height='{ch}' fill='{fill}' rx='3'/>")
            if v:
                weight = " font-weight='700'" if v >= peak else ""
                cells.append(f"<text x='{x + cw / 2}' y='{y + 22}' fill='{col}' font-size='14'{weight} "
                             f"text-anchor='middle' font-family='Consolas,monospace'>{v}</text>")
        cells.append(f"<text x='{left - 14}' y='{top + r * (ch + gp) + 22}' fill='#9CAEC2' font-size='15' "
                     f"text-anchor='end' font-family='Microsoft YaHei'>周{W[r]}</text>")
    hgt = top + 7 * (ch + gp) + 4
    svg = (f"<svg class='chart' viewBox='0 0 {left + 24 * (cw + gp) + 2} {hgt}' width='100%' height='{hgt}'>"
           + "".join(cells) + "</svg>")

    tot = sum(sum(r) for r in heat) or 1
    weekend = (sum(heat[5]) + sum(heat[6])) / tot * 100
    clock = st["top_clock"][:4]
    trs = "".join(
        f"<tr><td class='hi'>{c['hour']:02d}:00</td><td class='r'>{c['n']} 人次</td>"
        f"<td style='width:52%'><div style='height:8px;background:rgba(242,181,68,.8);"
        f"width:{c['n'] / clock[0]['n'] * 100:.0f}%;border-radius:3px'></div></td></tr>"
        for c in clock)
    body = f"""
    {svg}
    {kpi_row([
        ("峰值钟点", f"{clock[0]['hour']:02d}:00", f"全期累计 {clock[0]['n']} 人次"),
        ("周末贡献", f"{weekend:.0f}%", "两天占掉三分之一还多"),
        ("挂零天数", f"{len(st['empty_days'])} 天", "24 天里一整局都没有"),
    ])}
    <table class='t' style='margin-top:14px'>
      <tr><th style='width:20%'>钟点</th><th class='r' style='width:22%'>累计在场</th><th>热度</th></tr>{trs}
    </table>
    <div class='foot'>格子数字 = 该星期几、该钟点历史上最多同时在场几人；亮琥珀 = 顶格 {peak} 人，深色 = 没人。
    节律一目了然：<b>午后 15–17 点</b>和<b>夜里 22–23 点</b>是两个场，凌晨 1–7 点基本只有挂机。</div>"""
    return card("RHYTHM · 活跃节律", body,
                hero=hero_block(f"{sum(d['plays'] for d in st['daily'])}", "局",
                                "24 天有效对局，压在 22 个人身上"))


# ------------------------------------------------------------------ 11 门禁

def build_gate(st):
    t = st["totals"]
    days = st["daily"]
    n = len(days)
    # 11-09 那条 1249 的柱子主要不是攻击：1189 次是站内页面自己掉了门禁 cookie 在空转。
    # 所以柱子拆两段——浅色 = 自家轮询，红色 = 真正的外来请求。
    H, gap, pad_l = 210, 5, 26
    ymax = max(d["gate_blocked"] for d in days)
    bw = (888 - pad_l - gap * (n - 1)) / n
    parts = []
    for i, d in enumerate(days):
        poll, ext = d["gate_poll"], d["gate_ext"]
        hp = (poll / ymax) * H
        he = (ext / ymax) * H
        x = pad_l + i * (bw + gap)
        ye = H - he
        yp = ye - hp
        if he:
            parts.append(f"<rect x='{x:.1f}' y='{ye:.1f}' width='{bw:.1f}' height='{max(he,2):.1f}' "
                         f"fill='rgba(240,115,111,.85)' rx='2'/>")
        if hp:
            parts.append(f"<rect x='{x:.1f}' y='{yp:.1f}' width='{bw:.1f}' height='{max(hp,2):.1f}' "
                         f"fill='rgba(242,181,68,.30)' rx='2'/>")
        if poll + ext > 400:
            parts.append(f"<text x='{x + bw / 2:.1f}' y='{yp - 6:.1f}' fill='#9CAEC2' font-size='13' "
                         f"text-anchor='middle' font-family='Consolas,monospace'>{poll + ext}</text>")
        if i % 4 == 0:
            parts.append(f"<text x='{x + bw / 2:.1f}' y='{H + 20}' fill='#5B6E83' font-size='12' "
                         f"text-anchor='middle' font-family='Consolas,monospace'>{d['date'][5:]}</text>")
    svg = (f"<svg class='chart' viewBox='0 -14 888 {H + 42}' width='100%' height='{H + 42}'>"
           + "".join(parts) + "</svg>")

    trs = "".join(
        f"<tr><td class='dim' style='width:8%'>{i + 1}</td><td style='width:26%'>{ip}</td>"
        f"<td class='r hi' style='width:16%'>{cnt}</td><td class='dim' style='font-size:16px;padding-left:22px'>"
        f"{'扫段器' if cnt > 150 else ('云主机探针' if ip.startswith(('106.55', '81.71', '172.105', '139.224')) else '零散探测')}</td></tr>"
        for i, (ip, cnt) in enumerate(st["top_blocked_ips"][:5]))
    d09 = next((d for d in days if d["date"] == "2026-11-09"), None)
    body = f"""
    {kpi_row([
        ("门禁拦下", f"{t['gate_blocked']:,} 次", f"其中 {t['gate_poll']:,} 次是自家页面空转"),
        ("真正外来", f"{t['gate_ext']:,} 次", f"{t['attack_ips']} 个 IP，日均 97 次"),
        ("成功越权", "0 次", "428 次进站全带正确口令"),
    ])}
    <div class='cap'>每日拦截量 · 浅色 = 站内页面轮询，红色 = 外来请求</div>
    {svg}
    <table class='t' style='margin-top:16px'>
      <tr><th style='width:8%'>#</th><th style='width:26%'>外来 IP</th><th class='r' style='width:16%'>401 次数</th>
          <th style='padding-left:22px'>画像</th></tr>{trs}
    </table>
    <div class='foot'>11-09 那根 {d09['gate_blocked']} 的柱子是个误会：其中 <b>{d09['gate_poll']} 次是站长自己的标签页</b>
    在空转（10:35–12:14，每 10 秒一对 /api/rooms + /api/state，全部 401），真正的外来请求只有 {d09['gate_ext']} 次。
    全期剔除自家轮询后，外来 {t['gate_ext']:,} 次来自 {t['attack_ips']} 个 IP，最凶的单个 IP {st['top_blocked_ips'][0][1]} 次；
    <b>428 次成功进站全部带着唯一正确口令，没有一次是靠猜进来的。</b></div>"""
    return card("SECURITY · 门禁与扫描", body,
                hero=hero_block(f"{t['gate_blocked']:,}", "次", "被拦在门外的请求，一个都没进来", size=118))


# ------------------------------------------------------------------ 12 逐日表

def build_daily(st):
    trs = []
    for d in st["daily"]:
        peak = d["peak_online"]
        cls = "hi" if peak >= 7 else ("" if peak else "dim")
        trs.append(
            f"<tr><td class='dim'>{d['date'][5:]}</td><td class='r'>{d['plays']}</td>"
            f"<td class='r'>{d['ex_gacha']}</td><td class='r'>{d['dau']}</td>"
            f"<td class='r {cls}'>{peak}</td><td class='r dim'>{d['peak_at'] or '—'}</td>"
            f"<td class='r dim'>{d['gate_blocked']}</td></tr>")
    body = f"""
    <table class='t small'>
      <tr><th style='width:16%'>日期</th><th class='r' style='width:14%'>对局</th>
          <th class='r' style='width:15%'>非抽卡</th><th class='r' style='width:13%'>活跃</th>
          <th class='r' style='width:16%'>峰值在线</th><th class='r' style='width:14%'>峰值时段</th>
          <th class='r'>拦截</th></tr>
      {''.join(trs)}
    </table>
    <div class='foot'>对局/活跃只算 22 个真实通行证（测试号剔除）；抽卡占全站 74%，所以「非抽卡」才是
    真在玩的人数温度。11-09 ~ 11-12 四天挂零：前一半在挨扫，后一半在憋肉鸽牌。</div>"""
    return card("DAILY LOG · 逐日运行表", body,
                hero=hero_block("24", "行", "一天的服务器，一天的账", size=140))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stats", required=True)
    args = ap.parse_args()
    st = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    files = {
        "S1_server_overview.html": build_overview(st),
        "S2_online_peak.html": build_online(st),
        "S3_activity_heat.html": build_heat(st),
        "S4_access_gate.html": build_gate(st),
        "S5_daily_table.html": build_daily(st),
    }
    for name, html in files.items():
        (OUT / name).write_text(html, encoding="utf-8")
        print(f"  → {name}")


if __name__ == "__main__":
    main()
