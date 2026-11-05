# 部署清单（腾讯云）

> 状态：**未部署**。目标是一台腾讯云服务器。下面的服务器参数（CVM / Lighthouse、系统版本、是否已有 nginx）**还没确认**，落地前先问清再动。

## 一、上线前必须改的三件事

| # | 做什么 | 在哪 | 不改的后果 |
|---|---|---|---|
| 1 | **换 `ACCESS_CODE`** | `app.py` 常量区 | 群里公开过的口令等于没锁 |
| 2 | **确认房间数据是空的** | `state.json` 的 `gomoku/draw/spy/duel` 的 `rooms` | 带着测试房间上线，房号被占、过期状态残留。**保留** `passes` 和 `users`。2026-11-05 已清空为 0，上线前再确认一次 |
| 3 | 确认静态白名单没被放开 | `app.py` 的 `static_allowed` | `state.json` / `app.py` 可被直读 = P0 泄露 |

改完重启，再跑一遍冒烟：

```bash
python validate.py
curl -s http://127.0.0.1:8787/api/state | head -c 200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/state.json   # 必须 404
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/app.py       # 必须 404
```

## 二、代码侧准备

- **只传代码，不传 `资料/`。** 代码总共约 3MB（含 38 张 webp）。聊天记录 125MB 留在本机。
- 上传清单：`app.py` `index.html` `validate.py` `data/` `stickers/` `vendor/` `docs/` `README.md` `PROJECT-BRIEF.md`
- 服务器上不需要 git（要也可以，仓库里本来就没有 `资料/` 和 `state.json`）。
- 依赖：**只要 Python 3.8+，没有 pip install。** 用系统自带 `python3` 即可。

## 三、服务器侧

```bash
# 1. 目录（别放 /root 下，用独立用户或 /opt）
mkdir -p /opt/group_quiz
# 2. 上传解压后
cd /opt/group_quiz && python3 -m py_compile app.py && python3 validate.py
# 3. 先前台跑一遍确认能起
HOST=127.0.0.1 PORT=8787 python3 app.py
```

**`HOST=127.0.0.1`**：让 nginx 反代，服务本身不直接对公网。
（如果不用 nginx、直接对外开放，才用 `HOST=0.0.0.0`，同时安全组只开那一个端口。）

### systemd

```ini
[Unit]
Description=group-quiz
After=network.target

[Service]
User=www-data
WorkingDirectory=/opt/group_quiz
Environment=HOST=127.0.0.1
Environment=PORT=8787
ExecStart=/usr/bin/python3 /opt/group_quiz/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload && systemctl enable --now group-quiz && journalctl -u group-quiz -f
```

### nginx

```nginx
server {
    listen 443 ssl http2;
    server_name your.domain;
    # ssl_certificate / ssl_certificate_key ...
    client_max_body_size 2m;

    location / {
        proxy_pass http://127.0.0.1:8787;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
server { listen 80; server_name your.domain; return 301 https://$host$request_uri; }
```

## 四、必须走 HTTPS 的原因

注册和登录是**明文 POST 密码**（服务端只保证存储是 PBKDF2 哈希，传输层没加密）。裸 HTTP 上线等于让同网段的人抓包。
**没有 HTTPS 就别开放注册**，先只让游客玩。

## 五、数据备份

唯一的持久状态就是 `state.json`（积分、图鉴、账号、房间）。

```bash
# 每天一次，保留 14 天；cp 而不是 mv，锁在进程里，文件是原子替换出来的
0 4 * * * cp /opt/group_quiz/state.json /opt/group_quiz/backup/state-$(date +\%F).json
```

备份目录放在 `资料` 之外、不进 git。**别在服务运行时直接编辑 `state.json`** —— 下次 `save_state` 会把它覆盖掉；要改就停服务改。

## 六、冒烟清单（上线后按顺序点）

- [ ] 无 `?k=` 访问 → 出拦截页；输对口令 → 进首页
- [ ] 首页积分牌有数；刷新不重复发每日首访 +5
- [ ] 小测 14 题走完 → 出卡 → 群史彩蛋能答
- [ ] 抽一次卡扣 20 分，图鉴多一张
- [ ] 五子棋：手机 A 建房 → 手机 B 进房 → 各下一子 → 五连判胜
- [ ] 手速 / 卧底 / 画猜 各开一局
- [ ] 注册一个账号 → 退出 → 登录 → 积分和图鉴还在
- [ ] `/state.json`、`/app.py`、`/data/spy_words.json` 全 404

## 七、还没定的

- 域名 / 是否已有备案（腾讯云国内节点要求 ICP 备案）
- CVM 还是 Lighthouse、系统版本
- 是否已有 nginx（有的话并入现有 server 块）
- 端口（默认 8787，安全组只开 443）

这几条确认后，把答案补进本节，别留在对话里。
