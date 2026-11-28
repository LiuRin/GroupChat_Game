#!/bin/bash
# deploy.sh -- 服务器侧部署（在服务器上跑；本机只负责 tools/pack.sh）
#
# 用法：
#   bash tools/deploy.sh /tmp/gq-20261116-1200.tgz            # 默认 = 测试服
#   bash tools/deploy.sh /tmp/gq-...tgz --dir /opt/group_quiz_test --unit group-quiz-test
#   bash tools/deploy.sh /tmp/gq-...tgz --prod                # 正式服，需二次确认
#
# 固定步骤：staging 解包 + 语法预检（目标目录的 python，失败不动正式目录）
#   → 备份（state.json + plays.db 走 sqlite backup API + 部署前代码快照，不自动删旧备份）
#   → 解包安装 → 密钥真值就位断言（gq/secrets_local.py / unit Environment=，包里不含它）
#   → 确认静态文件已就位 → systemctl restart → 健康检查（401 / 带 k 303 / 带 cookie /api/state 200）
#   → 任何失败打印用本次备份回滚的完整指令。
#
# 本脚本不改 systemd 单元、不碰防火墙；新机器先按 docs/DEPLOY.md 第四节/第五节配好。
set -euo pipefail

log() { echo "[$(date '+%F %T')] $*"; }
die() { log "ERROR: $*"; exit 1; }

PKG=""
DIR=""          # 空 = 未显式指定，按 PROD 与默认表取
UNIT=""
PROD=0
PY="${GQ_DEPLOY_PYTHON:-/opt/miniconda3/bin/python}"   # 系统 python3 是 3.8，跑不动 mahjong/（match 语法）

POSITIONAL=()
while [ $# -gt 0 ]; do
    case "$1" in
        --dir)  DIR="${2:?--dir 后面要跟目录}"; shift ;;
        --unit) UNIT="${2:?--unit 后面要跟单元名}"; shift ;;
        --prod) PROD=1 ;;
        *) POSITIONAL+=("$1") ;;
    esac
    shift
done

PKG="${POSITIONAL[0]:-}"
[ -n "$PKG" ] || die "用法：tools/deploy.sh <包路径> [--dir ...] [--unit ...] [--prod]"

# ---- 默认目标 = 测试服；--prod 才允许正式服（目录/单元都换） ----
if [ "$PROD" = 1 ]; then
    DIR="${DIR:-/opt/group_quiz}"
    UNIT="${UNIT:-group-quiz}"
else
    DIR="${DIR:-/opt/group_quiz_test}"
    UNIT="${UNIT:-group-quiz-test}"
fi

log "==== 部署开始：包=$PKG 目标=$DIR 单元=$UNIT 模式=$([ "$PROD" = 1 ] && echo 正式 || echo 测试) ===="

# ---- --prod 二次确认（防手滑把调试包拍上正式服） ----
if [ "$PROD" = 1 ]; then
    log "这是【正式服】部署：线上群友正在用，回滚要靠下面的备份。"
    read -p "确认部署正式服？输入大写 PROD 继续: " ans
    [ "$ans" = "PROD" ] || die "未确认，已取消（什么都没动）"
fi

# ---- 前置检查：工具、包、目录、python、单元都在，才许往下走 ----
for c in systemctl tar curl md5sum python3 openssl; do
    command -v "$c" >/dev/null 2>&1 || die "缺工具：$c"
done
[ -f "$PKG" ] || die "包不存在：$PKG"
[ -d "$DIR" ] || die "目标目录不存在（新机器请先按 DEPLOY.md 建目录装 python）：$DIR"
[ -x "$PY" ] || die "找不到目标 python：$PY（系统 python3 是 3.8 跑不动 mahjong/；可用环境变量 GQ_DEPLOY_PYTHON 指到 miniconda）"
systemctl cat "$UNIT.service" >/dev/null 2>&1 || die "systemd 单元不存在：$UNIT（本脚本不改单元，先按 DEPLOY.md 第五节配好）"
# 包的 md5：pack.sh 会生成 <包>.md5，服务器侧对得上才解包（「别带着半个包解压」）
if [ -f "$PKG.md5" ]; then
    ( cd "$(dirname "$PKG")" && md5sum -c "$(basename "$PKG").md5" ) \
        || die "包 md5 校验失败——传输不完整，重传，别解包"
    log "包 md5 校验通过"
else
    log "警告：没有 $PKG.md5，跳过包完整性校验（建议以后用 pack.sh 的产物，自带 .md5）"
fi

TS="$(date +%F-%H%M)"
BK="$DIR/backup/$TS"
mkdir -p "$BK"

# ---- 1) staging 解包 + 语法预检：失败时正式目录一个字节都没动 ----
STAGE="$(mktemp -d /tmp/gq-deploy-stage.XXXXXX)"
log "staging 解包 → $STAGE"
tar xzf "$PKG" -C "$STAGE"
log "语法预检（目标 python：$PY）"
( cd "$STAGE" && "$PY" -m py_compile app.py ops.py validate.py regress.py ) \
    || { rm -rf "$STAGE"; die "py_compile 预检失败，正式目录未动；请重查这个包"; }
( cd "$STAGE" && "$PY" validate.py ) \
    || { rm -rf "$STAGE"; die "validate.py 预检失败（题库/数据结构），正式目录未动"; }
log "预检通过"

# 关键文件指纹：装完之后拿来对（半包 = 装完对不上）
MD5_STAGE_INDEX=$(md5sum "$STAGE/index.html" | cut -d' ' -f1)
MD5_STAGE_BOOT=$(md5sum "$STAGE/js/boot.js" | cut -d' ' -f1)

# ---- 2) 备份（不自动删除旧备份） ----
log "备份运行时数据 + 部署前代码快照 → $BK"
if [ -f "$DIR/state.json" ]; then
    # 服务运行中 cp：save_state 是 tmp + os.replace 原子替换，拿到的要么旧要么新完整文件
    cp -a "$DIR/state.json" "$BK/state.json"
    log "已备份 state.json"
fi
if [ -f "$DIR/plays.db" ]; then
    # sqlite backup API：把 WAL 里未合并的记录一起收进单文件快照，运行中可安全执行
    "$PY" - "$DIR" "$BK" <<'PYEOF'
import sqlite3, sys
s = sqlite3.connect(sys.argv[1] + '/plays.db')
d = sqlite3.connect(sys.argv[2] + '/plays.db')
s.backup(d); d.close(); s.close()
PYEOF
    log "已备份 plays.db（sqlite backup API 单文件快照）"
fi
# 部署前代码快照：回滚用的就是它（vendor 权重大，但回滚必须完整）
( cd "$DIR" && tar czf "$BK/code-before.tgz" \
    --exclude='backup' --exclude='state.json*' --exclude='plays.db*' \
    --exclude='access.log*' --exclude='__pycache__' --exclude='*.pyc' --exclude='.tmp' \
    app.py ops.py index.html validate.py regress.py regress_baseline.json \
    gq mahjong js data stickers vendor tests tools 2>/dev/null ) \
    || log "警告：代码快照部分缺失（新机器首次部署可忽略）"
log "已快照部署前代码 → $BK/code-before.tgz"

# ---- 3) 密钥真值保护（开源脱敏后仓库只有占位符，真值在部署机本机） ----
# 包里刻意不含 gq/secrets_local.py（pack.sh 排除+自检），tar 覆盖不删除，
# 正常部署它原地不动；这里只在解包前断言一次，防新机器/误删后部署成占位符门。
UNIT_ENV="$(systemctl show "$UNIT" -p Environment 2>/dev/null || true)"
if [ ! -f "$DIR/gq/secrets_local.py" ] && ! printf '%s' "$UNIT_ENV" | grep -q 'GQ_ACCESS_CODE'; then
    die "$DIR/gq/secrets_local.py 不存在且 systemd 单元也没配 GQ_ACCESS_CODE——部署出来是占位符门；先按 gq/secrets_local.example.py 建好真值文件再部署"
fi
log "密钥真值就位检查通过（gq/secrets_local.py 或 unit Environment=）"

# ---- 4) 解包安装（先备份后解包，顺序不能反） ----
log "解包安装 → $DIR"
mkdir -p "$DIR"
# 维护开关由服务器在线管理，部署包不能覆盖正在生效的开关
rm -f "$STAGE/data/flags.json"
cp -a "$STAGE"/. "$DIR"/
rm -rf "$STAGE"

# ---- 5)（已并入第 3 步）auth.py 现在仓库/部署机同文（只有占位符），无需备份还原 ----

# ---- 6) 先确认静态文件已就位（ARCHITECTURE 第六节顺序坑：js 先于 index.html 生效） ----
for f in index.html js/boot.js app.py gq/auth.py data stickers vendor; do
    [ -e "$DIR/$f" ] || die "安装后缺 $f —— 疑似半包，别重启，看回滚段"
done
[ "$(md5sum "$DIR/index.html" | cut -d' ' -f1)" = "$MD5_STAGE_INDEX" ] \
    || die "index.html md5 与包内不一致 —— 半包/覆盖失败，别重启，看回滚段"
[ "$(md5sum "$DIR/js/boot.js" | cut -d' ' -f1)" = "$MD5_STAGE_BOOT" ] \
    || die "js/boot.js md5 与包内不一致 —— 半包/覆盖失败，别重启，看回滚段"
log "静态文件已就位（index.html / js/boot.js 与包内逐字节一致）"

# 提醒 tar 覆盖不删除（DEPLOY.md 第三节坑 1）：仓库删掉的东西不会自动从服务器消失
log "提醒：tar 只覆盖不删除。仓库里已移除的文件会留在服务器上，按 DEPLOY.md 第三节做一次文件清单 diff"

# ---- 7) 权限（www-data 写不了 state.json = 积分落不了盘，DEPLOY.md 第五节） ----
if id www-data >/dev/null 2>&1; then
    chown -R www-data:www-data "$DIR"
    log "已 chown www-data:www-data $DIR"
else
    log "警告：没有 www-data 用户，跳过 chown（单元 User 若不是 www-data 可忽略）"
fi

# ---- 8) 重启 ----
log "systemctl restart $UNIT"
systemctl restart "$UNIT"

# ---- 9) 健康检查（轮询）：401 伪装 / 带 k 303 / 带 cookie /api/state 200 ----
PORT=$(systemctl show "$UNIT" -p Environment 2>/dev/null | tr ' ' '\n' | sed -n 's/^PORT=//p' | head -1 || true)
PORT="${PORT:-$([ "$PROD" = 1 ] && echo 8787 || echo 8788)}"
# 口令与实例同源解析：env -i 读 $DIR/gq/secrets_local.py → 兜底 unit Environment= 的
# GQ_ACCESS_CODE → 还是占位符就中止（不猜、不打印真值）
CODE=$(env -i "$PY" -c "import sys; sys.path.insert(0, '$DIR'); import gq.auth as a; print(a.ACCESS_CODE)")
if [ "${CODE:-CHANGE_ME}" = "CHANGE_ME" ]; then
    CODE=$(printf '%s' "$UNIT_ENV" | tr ' ' '\n' | sed -n 's/^GQ_ACCESS_CODE=//p' | head -1 || true)
fi
[ -n "${CODE:-}" ] && [ "$CODE" != "CHANGE_ME" ] \
    || die "拿不到口令真值（gq/secrets_local.py 与 unit Environment= 都没有），健康检查无法做进站 303"
JAR="$(mktemp)"
log "健康检查目标 127.0.0.1:$PORT（口令与实例同源解析，值不打印）"

HEALTH_OK=0
for i in $(seq 1 15); do
    C401=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/" || echo 000)
    C303=$(curl -s -o /dev/null -w '%{http_code}' -c "$JAR" "http://127.0.0.1:$PORT/?k=$CODE" || echo 000)
    CST=$(curl -s -o /dev/null -w '%{http_code}' -b "$JAR" "http://127.0.0.1:$PORT/api/state" || echo 000)
    if [ "$C401" = "401" ] && [ "$C303" = "303" ] && [ "$CST" = "200" ]; then
        HEALTH_OK=1
        break
    fi
    log "第 $i 次探测：401=$C401 303=$C303 state=$CST（未就绪，2s 后重试）"
    sleep 2
done
rm -f "$JAR"

# ---- 结果：失败打印回滚指令（用本次备份），不自动执行 ----
if [ "$HEALTH_OK" != 1 ]; then
    log "健康检查失败（401 伪装 / 进站 303 / api/state 200 至少一项不对）。服务现状：systemctl status $UNIT；日志：journalctl -u $UNIT -n 50"
    cat <<EOF

------ 回滚指令（人工确认后执行；本脚本不会自动回滚） ------
  # 1) 如农场已开放，先执行 ops.py maint farm on --hard，再停服
  systemctl stop $UNIT
  # 2) 备份并核对当前 state.json 和 plays.db；不要直接恢复部署前快照
  #    快照之后可能有新交易，恢复旧账本会丢失这些交易
  # 3) 若回滚到没有农场的版本，使用当前版本 ops.py farm-refund 返还本金
  #    核对全部地块本金已处理，再进行代码回滚
  # 4) 对比当前文件与 $BK/code-before.tgz：旧包覆盖不会删除新模块
  #    若旧包不含 gq/games/farm.py 或 farm_core.py，确认本金处理后移除对应残留
  #    另核对其他新增模块，再恢复代码；保留 data/flags.json
  tar xzf $BK/code-before.tgz --exclude=data/flags.json -C $DIR
  # 5) 检查残留模块及农场接口，确认账本和维护状态后再起服
  chown -R www-data:www-data $DIR
  systemctl start $UNIT
  # 6) 复查：journalctl -u $UNIT -f；核对接口及维护开关
------------------------------------------------------------
EOF
    exit 1
fi

log "==== 部署成功：$DIR（$UNIT，端口 $PORT）；本次备份/快照在 $BK（不自动清理） ===="
log "后续冒烟按 docs/DEPLOY.md 第六节人工过一遍（小测/抽卡/对局/注册登录/白名单 404）"
