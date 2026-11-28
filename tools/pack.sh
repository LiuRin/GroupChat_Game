#!/bin/bash
# pack.sh -- 打部署包（本机 Git Bash 用，项目根无关：路径从脚本自身推导）
#
# 按 docs/DEPLOY.md 第二节清单打包「最小能运行的文件」；文档 / 线上数据 / 本机
# 副产品一律不进包。产物 + md5 落 _backup/deploy/（不进 git）。可选 openssl 加密，
# 写法与 DEPLOY.md 第二节一致（密钥真值只存在于服务器本机的 gq/secrets_local.py，
# 包里没有它——部署机首次部署或换机时要手工建该文件，见 gq/secrets_local.example.py）。
#
# 用法：
#   bash tools/pack.sh                     # 明文包 gq-<时间戳>.tgz + .md5
#   bash tools/pack.sh --encrypt           # 顺手生成随机临时口令加密（口令只打印一次）
#   bash tools/pack.sh --encrypt --pass <口令>
#   GQ_PACK_PASS=<口令> bash tools/pack.sh --encrypt
#
# 注意：加密口令每次临时起一个、用完就废（DEPLOY.md 明文规矩），脚本绝不存它。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TS="$(date +%Y%m%d-%H%M)"
OUT_DIR="${GQ_PACK_OUT:-$ROOT/_backup/deploy}"
ENCRYPT=0
PASS=""

while [ $# -gt 0 ]; do
    case "$1" in
        --encrypt) ENCRYPT=1 ;;
        --pass)    PASS="${2:?--pass 后面要跟口令}"; shift ;;
        --out)     OUT_DIR="$2"; shift ;;
        *) echo "未知参数：$1（可用：--encrypt / --pass <口令> / --out <目录>）" >&2; exit 2 ;;
    esac
    shift
done

log() { echo "[$(date '+%F %T')] $*"; }

# ---- 打包清单（docs/DEPLOY.md 第二节，2026-11-13 拍板「文档不上服务器」）----
INCLUDE=(
    app.py ops.py index.html validate.py regress.py regress_baseline.json
    gq mahjong js data stickers vendor tests tools
)
# 排除 = 双保险：进包清单本来就不含这些，但目录内部可能混进副产品
# （tests/__pycache__、gq/*.pyc、.log、部署侧 compat 产物），一并挡住。
# vendor/rapfi/compat 与 run-rapfi.sh 是部署侧用 tools/build_rapfi_compat.sh
# 现场重建的产物（不进 git），本机若残留也不该带上——版本以服务器脚本产物为准。
EXCLUDE=(
    --exclude='__pycache__' --exclude='*.pyc' --exclude='*.log'
    --exclude='docs' --exclude='*.md'
    --exclude='_backup' --exclude='.tmp' --exclude='.workbuddy' --exclude='.git'
    --exclude='state.json' --exclude='plays.db*' --exclude='access.log*' --exclude='data/flags.json'
    --exclude='gq/secrets_local.py'   # 密钥真值只在部署机本机，绝不进包（自检还会再查一遍）
    --exclude='资料'
    --exclude='vendor/rapfi/compat' --exclude='vendor/rapfi/run-rapfi.sh'
)

mkdir -p "$OUT_DIR"
PKG="$OUT_DIR/gq-$TS.tgz"

log "开始打包：$ROOT"
tar czf "$PKG" -C "$ROOT" "${EXCLUDE[@]}" -- "${INCLUDE[@]}"

# ---- 自检：包里绝不允许出现的东西（半包/带私货当场失败，别等服务器上发现）----
if tar tzf "$PKG" | grep -E '(^|/)(state\.json|plays\.db[^/]*|access\.log[^/]*)$|(^|/)data/flags\.json$|(^|/)gq/secrets_local\.py$|(^|/)docs/|(^|/)__pycache__/|\.md$'; then
    log "ERROR：包里出现了不该带的东西（线上数据 / 密钥 / 文档 / 缓存），见上面 grep 命中"
    exit 1
fi

N_FILES=$(tar tzf "$PKG" | grep -vc '/$')     # 不含目录条目
SIZE=$(du -h "$PKG" | cut -f1)
log "打包完成：$PKG（$SIZE，$N_FILES 个文件）"

# ---- md5：服务器侧解包前必须先对上（「别带着半个包解压」）----
# 在包目录内用**文件名**生成：md5sum -c 用的路径写死在文件里，绝对路径/本机路径会让
# 服务器侧校验直接找错地方
( cd "$OUT_DIR" && md5sum "$(basename "$PKG")" ) | tee "$PKG.md5"

# ---- 可选加密（DEPLOY.md 第二节的三段式中转流程第 1 段）----
if [ "$ENCRYPT" = 1 ]; then
    if [ -z "$PASS" ]; then
        if [ -n "${GQ_PACK_PASS:-}" ]; then
            PASS="$GQ_PACK_PASS"
        else
            PASS="$(openssl rand -base64 18)"   # 临时口令：随机生成，只打印这一次
        fi
    fi
    ENC="$PKG.enc"
    openssl enc -aes-256-cbc -pbkdf2 -in "$PKG" -out "$ENC" -pass pass:"$PASS"
    ( cd "$OUT_DIR" && md5sum "$(basename "$ENC")" ) | tee "$ENC.md5"
    log "加密完成：$ENC"
    echo "=============================================================="
    echo "本次临时口令（只显示这一次，用完即废，别写进任何文件）："
    echo "  $PASS"
    echo "=============================================================="
fi

log "上传后服务器侧执行：bash tools/deploy.sh <包路径>"
