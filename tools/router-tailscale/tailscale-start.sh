#!/bin/sh
# 小米路由器原厂固件 Tailscale 出口节点开机脚本
# 自后台：被 UCI firewall include 调用时 stdin 不是终端，脚本会等
# 网络/下载/up 授权，前台跑会阻塞防火墙启动（路由器长时间橙灯、
# tailscale 还起不来）。所以非终端调用时先后台重跑自身、父进程
# 立即退出；SSH 里手动跑（有终端）保持前台，登录链接直接显示。
# 调试想强制前台：TAILSCALE_START_FOREGROUND=1 /data/tailscale-start.sh
if [ -z "${TAILSCALE_START_BG:-}" ] && [ -z "${TAILSCALE_START_FOREGROUND:-}" ] && [ ! -t 0 ]; then
    case "$0" in
        *tailscale-start.sh) SELF="$0" ;;
        *) SELF="/data/tailscale-start.sh" ;;
    esac
    # 双重 fork 脱离父进程，输出进日志，父进程立刻返回不阻塞启动
    ( TAILSCALE_START_BG=1 "$SELF" "$@" >>/tmp/tailscale-start.log 2>&1 </dev/null & )
    exit 0
fi
# 防重复：同一时间只允许一个 worker（防火墙 reload 会再次触发
# include，手动跑也可能和开机自启撞上）。锁放 /tmp，重启自动清；
# 持有者已死（被 kill -9 等）时清掉残锁接管。
LOCK_DIR="/tmp/tailscale-start.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    OLD_PID=$(cat "$LOCK_DIR/pid" 2>/dev/null)
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
        echo "[tailscale-start] another instance running (pid $OLD_PID), skip"
        exit 0
    fi
    rm -rf "$LOCK_DIR"
    mkdir "$LOCK_DIR" 2>/dev/null || exit 0
fi
echo $$ > "$LOCK_DIR/pid"
trap 'rm -rf "$LOCK_DIR"' EXIT
# 三种存放模式（MODE 环境变量或第一个参数，默认 split）：
#   split     tailscaled 放 /data、tailscale 放 /tmp 用完删（AX3000T 默认，极限省内存）
#   both-data 两个都放 /data（空间够时，重启不用重新下载；/tmp 是 RAM，放 /data 省内存）
#   both-tmp  两个都放 /tmp（/data 实在没空间时，但 /tmp 占 RAM，内存紧慎用）
# 选模式：改下面这行的默认值，或传参 ./tailscale-start.sh both-data，
# 或环境变量 MODE=both-data ./tailscale-start.sh（传参优先于环境变量）。
MODE="${1:-${MODE:-split}}"
# 登录状态存 /data/tailscale/state，重启不用重新授权。
# 幂等：已在运行直接退出；下载失败重试；可反复手动执行。
# AX3000T 只有 256MB 内存，默认 TUN 模式一启动路由器就重启，
# 所以固定用户态网络（--tun=userspace-networking，不建 TUN、不改
# 防火墙），并用 GOMEMLIMIT 压住 Go 堆内存。用户态出口节点只
# 转发 TCP/UDP（和 ping），微信长连是 TCP，够用。
# 优先拉精简二合一单文件 tailscale-small（裁剪功能+UPX，约4.3MB，
# 同一文件按文件名切换：叫 tailscale 是命令、其他名字是守护进程），
# 直接放 /data 就够；拉不到才回退旧版 tailscale+tailscaled 双文件
# （三种存放模式只对回退双文件生效）。

RELEASE_TAG="${RELEASE_TAG:-router-tailscale-v1.106.6}"
# 下载源逐个尝试：直连 GitHub 不通就换镜像，哪个能用用哪个。
# MIRRORS 是加在完整 GitHub URL 前面的前缀，空格分隔，可用环境变量覆盖。
GH_URL="https://github.com/KudouShinnyan/RuiNyanBot/releases/download/$RELEASE_TAG"
MIRRORS="${MIRRORS:-DIRECT https://mirror.ghproxy.com/ https://gh-proxy.com/ https://ghfast.top/ https://ghproxy.net/}"
case "$MODE" in
    split)     TAILSCALED_DIR="/data/tailscale-bin"; TAILSCALE_DIR="/tmp/tailscale-bin" ;;
    both-data) TAILSCALED_DIR="/data/tailscale-bin"; TAILSCALE_DIR="/data/tailscale-bin" ;;
    both-tmp)  TAILSCALED_DIR="/tmp/tailscale-bin";  TAILSCALE_DIR="/tmp/tailscale-bin" ;;
    *) echo "unknown MODE: $MODE (split|both-data|both-tmp)" >&2; exit 1 ;;
esac
# 可选 swap：SWAP_MB>0 时在 /data 建 swap 文件（闪存磨损，内存实在不够再开）
SWAP_MB="${SWAP_MB:-0}"
STATE_DIR="/data/tailscale"
SOCKET="/tmp/tailscaled.sock"
LOG="/tmp/tailscale-start.log"
# 可选校验：填上 Release 里两个文件的 sha256 后自动校验，留空只做体积检查
TAILSCALE_SHA256="${TAILSCALE_SHA256:-}"
TAILSCALED_SHA256="${TAILSCALED_SHA256:-}"
# 精简二合一单文件的 sha256（v1.106.6 精简版，换版本时同步改）
SMALL_SHA256="${SMALL_SHA256:-47b719b099fd0f4b3167755eadd9bbf0500f4d0633e8c7ede10aa660f4f0efd4}"

log() { echo "[tailscale-start] $*" >> "$LOG"; echo "[tailscale-start] $*"; }

mkdir -p "$TAILSCALED_DIR" "$TAILSCALE_DIR" "$STATE_DIR"

# 已在运行就不重复启动
if [ -x /data/tailscale-bin/tailscale ] && /data/tailscale-bin/tailscale --socket="$SOCKET" status >/dev/null 2>&1; then
    log "already running, skip"
    exit 0
fi
if [ -x "$TAILSCALE_DIR/tailscale" ] && "$TAILSCALE_DIR/tailscale" --socket="$SOCKET" status >/dev/null 2>&1; then
    log "already running, skip"
    exit 0
fi
if pidof tailscaled >/dev/null 2>&1; then
    log "tailscaled process exists, skip"
    exit 0
fi

fetch() {
    # $1=URL $2=保存路径
    if command -v curl >/dev/null 2>&1; then
        curl -fL --connect-timeout 15 --max-time 300 -o "$2" "$1" 2>>"$LOG"
    else
        wget -T 30 -O "$2" "$1" 2>>"$LOG"
    fi
}

download() {
    # $1=文件名 $2=期望sha256(可空)
    # 逐个源尝试（直连+镜像），整轮失败再重试一轮；
    # 校验：体积>1MB、sha256(填了才查)、能执行 --version，任一不过换下一个源
    name="$1"; want="$2"; round=1
    if [ -n "$3" ]; then dest="$3"
    elif [ "$name" = "tailscaled" ]; then dest="$TAILSCALED_DIR/$name"; else dest="$TAILSCALE_DIR/$name"; fi
    mkdir -p "$(dirname "$dest")"
    # /data 里的文件重启还在，已有且能执行就跳过下载
    case "$dest" in /data/*)
        if [ -x "$dest" ] && "$dest" --version >/dev/null 2>&1; then log "$name exists in /data, skip download"; return 0; fi ;;
    esac
    while [ "$round" -le 2 ]; do
        for prefix in $MIRRORS; do
            if [ "$prefix" = "DIRECT" ]; then url="${GH_URL}/$name"; else url="${prefix}${GH_URL}/$name"; fi
            log "downloading $name from $prefix (round $round)"
            rm -f "$dest.tmp"
            fetch "$url" "$dest.tmp" || { log "fetch failed, next source"; continue; }
            size=$(wc -c < "$dest.tmp" 2>/dev/null || echo 0)
            if [ "$size" -le 1000000 ]; then
                log "$name too small ($size bytes), next source"; continue
            fi
            if [ -n "$want" ] && command -v sha256sum >/dev/null 2>&1; then
                got=$(sha256sum "$dest.tmp" | cut -d' ' -f1)
                if [ "$got" != "$want" ]; then
                    log "$name sha256 mismatch, next source"; continue
                fi
            fi
            chmod +x "$dest.tmp"
            if ! "$dest.tmp" --version >/dev/null 2>&1; then
                log "$name not executable, next source"; continue
            fi
            mv "$dest.tmp" "$dest"
            log "$name ok ($size bytes, via $prefix)"
            return 0
        done
        round=$((round+1)); sleep 5
    done
    rm -f "$dest.tmp"
    log "$name download failed from all sources"
    return 1
}

# 等网络就绪（开机时 WAN 可能还没拨上）
i=0
while [ "$i" -lt 30 ]; do
    if ping -c1 -W2 223.5.5.5 >/dev/null 2>&1; then break; fi
    i=$((i+1)); sleep 2
done

# 优先精简二合一单文件（约4.3MB，放 /data 不占 RAM；both-tmp 模式放 /tmp）
if [ "$MODE" = "both-tmp" ]; then SMALL_DIR="/tmp/tailscale-bin"; else SMALL_DIR="/data/tailscale-bin"; fi
USE_SMALL=0
if download tailscale-small "$SMALL_SHA256" "$SMALL_DIR/tailscale-small"; then
    USE_SMALL=1
    # 同一文件按文件名切换：软链接叫 tailscale 当命令用
    ln -sf "$SMALL_DIR/tailscale-small" "$SMALL_DIR/tailscale"
    DAEMON="$SMALL_DIR/tailscale-small"; CLI="$SMALL_DIR/tailscale"
    log "using small combined binary"
else
    log "small binary unavailable, fallback to tailscale+tailscaled"
    download tailscaled "$TAILSCALED_SHA256" || exit 1
    download tailscale "$TAILSCALE_SHA256" || exit 1
    DAEMON="$TAILSCALED_DIR/tailscaled"; CLI="$TAILSCALE_DIR/tailscale"
fi

# 可选 swap
if [ "$SWAP_MB" -gt 0 ] 2>/dev/null && ! grep -q tailscale-swapfile /proc/swaps 2>/dev/null; then
    if [ ! -f /data/tailscale-swapfile ]; then
        log "creating ${SWAP_MB}MB swapfile"
        dd if=/dev/zero of=/data/tailscale-swapfile bs=1M count="$SWAP_MB" 2>>"$LOG" && mkswap /data/tailscale-swapfile >>"$LOG" 2>&1
    fi
    swapon /data/tailscale-swapfile 2>>"$LOG" && log "swap on" || log "swap failed, continue"
fi

# 可选 SOCKS5：SOCKS5_ADDR=0.0.0.0:1055 时用户态网络额外开 SOCKS5 代理，
# 对端连不上出口节点模式时可经 tailnet IP:1055 走路由器出口（无认证，
# 只在 tailnet/局域网内用，不要映射到公网）。
SOCKS5_ADDR="${SOCKS5_ADDR:-}"
log "starting tailscaled (mode=$MODE, userspace-networking, GOMEMLIMIT=${GOMEMLIMIT:-32MiB})"
if [ -n "$SOCKS5_ADDR" ]; then
    GOMEMLIMIT="${GOMEMLIMIT:-32MiB}" GOGC="${GOGC:-50}" \
        "$DAEMON" --tun=userspace-networking --socks5-server="$SOCKS5_ADDR" \
        --state="$STATE_DIR/state" --socket="$SOCKET" >>"$LOG" 2>&1 &
else
    GOMEMLIMIT="${GOMEMLIMIT:-32MiB}" GOGC="${GOGC:-50}" \
        "$DAEMON" --tun=userspace-networking \
        --state="$STATE_DIR/state" --socket="$SOCKET" >>"$LOG" 2>&1 &
fi

# 等 socket 起来
i=0
while [ "$i" -lt 30 ]; do
    [ -S "$SOCKET" ] && break
    i=$((i+1)); sleep 1
done
[ -S "$SOCKET" ] || { log "socket not ready"; exit 1; }

# 登录：默认连官方控制面，首次运行把登录链接打印到终端（同时记
# 日志），打开授权后脚本自动继续，再在 Tailscale 后台批准出口节点。
# 只有确实连不上官方控制面时，才可选改用自建 Headscale（非默认）：
#   LOGIN_SERVER=https://<你的headscale地址> AUTH_KEY=hskey-auth-... \
#     /data/tailscale-start.sh
# AUTH_KEY 是 Headscale 的 preauth key，凭证，不要写进仓库/群聊；
# 也可以把这两个值写进 /data/tailscale/login.env（chmod 600）开机自启时读。
[ -f "$STATE_DIR/login.env" ] && . "$STATE_DIR/login.env"
LOGIN_SERVER="${LOGIN_SERVER:-}"
AUTH_KEY="${AUTH_KEY:-}"
HOSTNAME_OPT="${HOSTNAME_OPT:-router}"
# up 首次运行会卡住等授权，登录链接只出现在日志里。后台跑 up，
# 轮询本次新增日志提取链接打到终端，免得对着没输出的 SSH 干等。
LOG_LINES_BEFORE=$(wc -l < "$LOG" 2>/dev/null || echo 0)
extract_auth_url() {
    # 只看本次 up 之后的新增日志，避免捞到上次过期的旧链接
    tail -n "+$((LOG_LINES_BEFORE + 1))" "$LOG" 2>/dev/null | \
        sed -n 's/.*\(https:\/\/login\.tailscale\.com\/a\/[A-Za-z0-9_-]*\).*/\1/p' | \
        tail -n 1
}
if [ -n "$LOGIN_SERVER" ]; then
    log "tailscale up --login-server $LOGIN_SERVER --advertise-exit-node"
    if [ -n "$AUTH_KEY" ]; then
        "$CLI" --socket="$SOCKET" up --login-server "$LOGIN_SERVER" \
            --authkey "$AUTH_KEY" --hostname "$HOSTNAME_OPT" \
            --advertise-exit-node >>"$LOG" 2>&1 &
    else
        "$CLI" --socket="$SOCKET" up --login-server "$LOGIN_SERVER" \
            --hostname "$HOSTNAME_OPT" --advertise-exit-node >>"$LOG" 2>&1 &
    fi
else
    log "tailscale up --advertise-exit-node"
    "$CLI" --socket="$SOCKET" up --advertise-exit-node >>"$LOG" 2>&1 &
fi
UP_PID=$!
PRINTED_URL=""
WAIT_TICKS=0
while kill -0 "$UP_PID" 2>/dev/null; do
    AUTH_URL=$(extract_auth_url)
    if [ -n "$AUTH_URL" ] && [ "$AUTH_URL" != "$PRINTED_URL" ]; then
        PRINTED_URL="$AUTH_URL"
        echo ""
        echo "========================================"
        echo "请打开下面链接授权登录 Tailscale："
        echo "$AUTH_URL"
        echo "授权完成后脚本会自动继续，请勿关闭终端。"
        echo "========================================"
        echo ""
    fi
    WAIT_TICKS=$((WAIT_TICKS + 1))
    if [ -n "$PRINTED_URL" ] && [ $((WAIT_TICKS % 30)) -eq 0 ]; then
        echo "[tailscale-start] 等待授权中……链接：$PRINTED_URL"
    fi
    sleep 2
done
wait "$UP_PID"
UP_RC=$?
# up 刚结束时链接可能还没来得及打印，补打一次
if [ -z "$PRINTED_URL" ]; then
    AUTH_URL=$(extract_auth_url)
    if [ -n "$AUTH_URL" ]; then
        echo ""
        echo "请打开下面链接授权登录 Tailscale："
        echo "$AUTH_URL"
        echo ""
    fi
fi
# split 模式回退双文件时：tailscale 命令用完删掉，释放 /tmp(RAM)；精简版是软链接不用删
if [ "$USE_SMALL" = "0" ] && [ "$MODE" = "split" ]; then rm -f "$TAILSCALE_DIR/tailscale"; fi
if [ "$UP_RC" -ne 0 ]; then
    log "tailscale up failed (rc=$UP_RC), see $LOG"
    exit "$UP_RC"
fi
log "done"
