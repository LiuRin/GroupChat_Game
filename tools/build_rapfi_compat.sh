#!/bin/sh
# build_rapfi_compat.sh —— 重建 vendor/rapfi 的兼容运行时（在目标 Linux x86_64 上执行）
#
# 为什么需要它：
#   vendor/rapfi/pbrain-rapfi-linux-clang-avx2 是在新发行版上编译的，要
#   GLIBC_2.32~2.34 / GLIBCXX_3.4.29-30 / CXXABI_1.3.13；部署机是 Ubuntu 20.04
#   (glibc 2.31)，直接跑报 "version 'GLIBC_2.34' not found"。引擎起不来时
#   gq/games/gomoku_ai.py 会静默退回随机落子 —— D3-D5「高手/必胜级」实际是乱下，
#   押注 x5/x25 可被稳赚。所以这个兼容层是经济安全的一部分，不是可选项。
#
# 做法：取 jammy 的 libc6 / libstdc++6 / libgcc-s1 解包，做独立运行时目录，
#       不动系统 glibc（系统里那套 2.31 继续给 Python 和别的东西用）。
#
# 用法（在目标服务器上，任意 cwd）：
#   sh tools/build_rapfi_compat.sh                        # 目标 = <仓库根>/vendor/rapfi
#   sh tools/build_rapfi_compat.sh /opt/group_quiz/vendor/rapfi
#   MIRROR=http://... sh tools/build_rapfi_compat.sh      # 换镜像
#
# 产物（不入 git，.gitignore 已挡）：
#   vendor/rapfi/compat/         libc 2.35 / libstdc++ 12 / libgcc_s 12 + ld-linux
#   vendor/rapfi/run-rapfi.sh    包装脚本，systemd 的 GQ_RAPFI_BIN 指向它
#
# 之后必须做的一步（脚本会再提醒一次）：
#   在 systemd 单元里加
#     Environment=GQ_RAPFI_BIN=/opt/group_quiz/vendor/rapfi/run-rapfi.sh
#   然后 daemon-reload + restart，否则代码仍走默认路径、AI 静默退化。
#
# 什么时候该删掉这层：服务器 glibc >= 2.34（如升级到 Ubuntu 22.04+）时，
#   删 compat/ 与 run-rapfi.sh、去掉 GQ_RAPFI_BIN，引擎直接跑仓库自带二进制。
set -eu

MIRROR="${MIRROR:-http://mirrors.tencentyun.com/ubuntu}"
DEST="${1:-$(cd "$(dirname "$0")/.." && pwd)/vendor/rapfi}"

# jammy 的包版本（2026-11-13 实测可用）。镜像换版时脚本会自动抓同前缀的最新包。
LIBC_VER="${LIBC_VER:-2.35-0ubuntu3.15}"
GCC_VER="${GCC_VER:-12.3.0-1ubuntu1~22.04.3}"

LIBC_DEB="libc6_${LIBC_VER}_amd64.deb"
STDCXX_DEB="libstdc++6_${GCC_VER}_amd64.deb"
LIBGCC_DEB="libgcc-s1_${GCC_VER}_amd64.deb"

# 需要落进 compat/ 的文件。libgcc_s.so.1 必须来自 gcc-12 那份 —— 沿用系统的
# gcc-10 版会 C++ 运行时混版，引擎抛 std::system_error: Invalid argument 直接崩。
COMPAT_FILES="libc.so.6 libm.so.6 libpthread.so.0 libdl.so.2 librt.so.1 \
ld-linux-x86-64.so.2 libstdc++.so.6 libgcc_s.so.1"

say() { printf '%s\n' "$*" >&2; }
die() { say "错误：$*"; exit 1; }

command -v dpkg-deb >/dev/null 2>&1 || die "没有 dpkg-deb（这不是 Debian/Ubuntu 系？）"
[ -d "$DEST" ] || die "目标目录不存在：$DEST（先部署仓库代码）"
[ -f "$DEST/pbrain-rapfi-linux-clang-avx2" ] || say "警告：$DEST 下没有 pbrain-rapfi-linux-clang-avx2，仍继续"

fetch() { # $1=url $2=保存路径
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --connect-timeout 15 "$1" -o "$2"
    elif command -v wget >/dev/null 2>&1; then
        wget -q -T 15 "$1" -O "$2"
    else
        die "curl / wget 都没有"
    fi
}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT INT TERM

# 精确版本 404 时，去 pool 目录索引里抓同前缀的最新包（镜像会滚动换版）
pick_from_index() { # $1=pool 子目录(如 glibc) $2=文件名前缀(如 libc6_2.35-0ubuntu3.)
    idx="$TMP/idx"
    fetch "$MIRROR/pool/main/g/$1/" "$idx" || return 1
    grep -o "$2[^\"'<>]*_amd64\.deb" "$idx" | sort -u | tail -1
}

get_deb() { # $1=pool 子目录 $2=精确文件名 $3=文件名前缀 ; 回显落盘路径
    f="$TMP/$2"
    if fetch "$MIRROR/pool/main/g/$1/$2" "$f" 2>/dev/null; then
        printf '%s\n' "$f"
        return 0
    fi
    say "  $2 在镜像上取不到，改用同前缀最新包…"
    n=$(pick_from_index "$1" "$3") || return 1
    [ -n "$n" ] || return 1
    say "  改用 $n"
    fetch "$MIRROR/pool/main/g/$1/$n" "$TMP/$n" || return 1
    printf '%s\n' "$TMP/$n"
}

say "镜像 $MIRROR"
say "目标 $DEST"
say "取包…"
LIBC=$(get_deb glibc "$LIBC_DEB" "libc6_${LIBC_VER%%-*}-")      || die "libc6 取不到"
STDCXX=$(get_deb gcc-12 "$STDCXX_DEB" "libstdc++6_${GCC_VER%%-*}-") || die "libstdc++6 取不到"
LIBGCC=$(get_deb gcc-12 "$LIBGCC_DEB" "libgcc-s1_${GCC_VER%%-*}-")   || die "libgcc-s1 取不到"

say "解包…"
ROOT="$TMP/root"
mkdir -p "$ROOT"
for deb in "$LIBC" "$STDCXX" "$LIBGCC"; do
    dpkg-deb -x "$deb" "$ROOT" || die "解包失败：$deb"
done

mkdir -p "$DEST/compat"
for f in $COMPAT_FILES; do
    src=$(find "$ROOT" -type f -name "$f" | head -1)
    [ -n "$src" ] || die "解包里找不到 $f"
    cp -f "$src" "$DEST/compat/$f"
    say "  + $f  <-  ${src#$ROOT}"
done

# 包装脚本：用 compat 里的加载器 + 库路径跑仓库自带二进制
cat > "$DEST/run-rapfi.sh" <<'EOS'
#!/bin/sh
# 由 tools/build_rapfi_compat.sh 生成，勿手改（重跑脚本即可覆盖）。
# systemd 单元里用 Environment=GQ_RAPFI_BIN=<此文件绝对路径> 指过来。
D=$(cd "$(dirname "$0")" && pwd)
exec "$D/compat/ld-linux-x86-64.so.2" --library-path "$D/compat" \
     "$D/pbrain-rapfi-linux-clang-avx2" "$@"
EOS
chmod +x "$DEST/run-rapfi.sh"

say ""
say "自检（START 15 应回 OK，BEGIN 应回一对坐标）："
if [ -x "$DEST/pbrain-rapfi-linux-clang-avx2" ] && [ -f "$DEST/config.toml" ]; then
    out=$( cd "$DEST" && printf 'START 15\nDONE\nBEGIN\n' | ./run-rapfi.sh 2>&1 | head -5 ) || true
    printf '%s\n' "$out" >&2
    case "$out" in
        *OK*) say "  -> 引擎可运行" ;;
        *GLIBC*|*GLIBCXX*|*system_error*|*"not found"*)
            say "  -> 自检失败，先把上面的报错贴出来，别上线" ;;
        *) say "  -> 输出不像预期，人工确认一下" ;;
    esac
else
    say "  跳过（缺二进制或 config.toml，cwd 必须是 vendor/rapfi）"
fi

say ""
say "文件指纹（换机复原可比对）："
( cd "$DEST/compat" && sha256sum $COMPAT_FILES ) >&2 || true

say ""
say "还需手工做一步（否则代码仍走默认路径、AI 静默退化成随机落子）："
say "  systemd 单元加 Environment=GQ_RAPFI_BIN=$DEST/run-rapfi.sh"
say "  systemctl daemon-reload && systemctl restart <unit>"
