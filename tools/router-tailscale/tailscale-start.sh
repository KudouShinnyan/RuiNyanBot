#!/bin/sh
# 小米路由器原厂固件 Tailscale 出口节点脚本
# 测试设备：小米 AX3000T（RD03）原厂固件，其他小米原厂固件设备可参考。
# 只有精简二合一单文件 tailscale-small（约4.3MB，同一文件按文件名切换：
# 软链接叫 tailscale 是命令、其他名字是守护进程）。
# 存放模式（默认 data，持久）：
#   data = /data/tailscale-bin（闪存，重启还在、不占内存，开机自启默认这个）
#   tmp  = /tmp/tailscale-bin（RAM，只本次临时，重启重新下载、占内存）
# 手动临时试 tmp：/data/tailscale-start.sh tmp（只这一次，不改脚本、不影响自启）
# 开机自启想用 tmp：改下面 MODE 默认值那行 data 改 tmp（UCI path 不带参数，
# 只写 /data/tailscale-start.sh，靠脚本顶部默认值决定）
# 登录状态存 /data/tailscale/state，重启不用重新授权。
# AX3000T 只有 256MB 内存，默认 TUN 模式一启动路由器就重启，
# 所以固定用户态网络（--tun=userspace-networking，不建 TUN、不改防火墙），
# 并用 GOMEMLIMIT 压住 Go 堆内存。用户态出口只转发 TCP/UDP（和 ping），
# 微信长连是 TCP，够用。
# 自后台：被 UCI firewall include 调用时 stdin 不是终端，前台跑会阻塞
# 防火墙启动，所以非终端调用先后台重跑自身、父进程立即退出；
# SSH 手动跑保持前台，登录链接直接显示在终端。
# 调试强制前台：TAILSCALE_START_FOREGROUND=1 /data/tailscale-start.sh
# ↓↓ 存放模式默认值：data（默认持久）/ tmp（每次开机重新下载）。
#    开机自启想用 tmp 就把这行改成 MODE="tmp"；手动传参只临时覆盖这一次。
MODE="data"
if [ -z "${TAILSCALE_START_BG:-}" ] && [ -z "${TAILSCALE_START_FOREGROUND:-}" ] && [ ! -t 0 ]; then
    case "$0" in
        *tailscale-start.sh) SELF="$0" ;;
        *) SELF="/data/tailscale-start.sh" ;;
    esac
    ( TAILSCALE_START_BG=1 "$SELF" "$@" >>/tmp/tailscale-start.log 2>&1 </dev/null & )
    exit 0
fi
# 防重复：同一时间只允许一个 worker（防火墙 reload 会再次触发，
# 手动跑也可能和自启撞上）。锁放 /tmp，重启自动清。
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

# 传参临时覆盖顶部默认值（只本次）；不传参用顶部 MODE（自启走这个）
MODE="${1:-$MODE}"
case "$MODE" in
    data) BIN_DIR="/data/tailscale-bin" ;;
    tmp)  BIN_DIR="/tmp/tailscale-bin" ;;
    *) echo "unknown MODE: $MODE (data|tmp)" >&2; exit 1 ;;
esac
STATE_DIR="/data/tailscale"
SOCKET="/tmp/tailscaled.sock"
LOG="/tmp/tailscale-start.log"
RELEASE_TAG="${RELEASE_TAG:-router-tailscale-v1.106.6}"
GH_URL="https://github.com/KudouShinnyan/RuiNyanBot/releases/download/$RELEASE_TAG"
# 下载源逐个尝试：直连 GitHub 不通就换镜像，哪个能用用哪个
MIRRORS="${MIRRORS:-DIRECT https://mirror.ghproxy.com/ https://gh-proxy.com/ https://ghfast.top/ https://ghproxy.net/}"
# tailscale-small 的 sha256（v1.106.6 精简版，换版本时同步改）
SMALL_SHA256="${SMALL_SHA256:-47b719b099fd0f4b3167755eadd9bbf0500f4d0633e8c7ede10aa660f4f0efd4}"

log() { echo "[tailscale-start] $*" >> "$LOG"; echo "[tailscale-start] $*"; }
mkdir -p "$BIN_DIR" "$STATE_DIR"
DAEMON="$BIN_DIR/tailscale-small"
CLI="$BIN_DIR/tailscale"

# 已在运行就不重复启动
if [ -x "$CLI" ] && "$CLI" --socket="$SOCKET" status >/dev/null 2>&1; then
    log "already running, skip"; exit 0
fi
if pidof tailscale-small >/dev/null 2>&1; then
    log "tailscale-small process exists, skip"; exit 0
fi

fetch() {
    if command -v curl >/dev/null 2>&1; then
        curl -fL --connect-timeout 15 --max-time 300 -o "$2" "$1" 2>>"$LOG"
    else
        wget -T 30 -O "$2" "$1" 2>>"$LOG"
    fi
}

download_small() {
    # /data 里的文件重启还在，已有且能执行就跳过下载
    if [ "$MODE" = "data" ] && [ -x "$DAEMON" ] && "$DAEMON" --version >/dev/null 2>&1; then
        log "tailscale-small exists in /data, skip download"; return 0
    fi
    round=1
    while [ "$round" -le 2 ]; do
        for prefix in $MIRRORS; do
            if [ "$prefix" = "DIRECT" ]; then url="${GH_URL}/tailscale-small"; else url="${prefix}${GH_URL}/tailscale-small"; fi
            log "downloading tailscale-small from $prefix (round $round)"
            rm -f "$DAEMON.tmp"
            fetch "$url" "$DAEMON.tmp" || { log "fetch failed, next source"; continue; }
            size=$(wc -c < "$DAEMON.tmp" 2>/dev/null || echo 0)
            if [ "$size" -le 1000000 ]; then log "too small ($size bytes), next source"; continue; fi
            if [ -n "$SMALL_SHA256" ] && command -v sha256sum >/dev/null 2>&1; then
                got=$(sha256sum "$DAEMON.tmp" | cut -d' ' -f1)
                if [ "$got" != "$SMALL_SHA256" ]; then log "sha256 mismatch, next source"; continue; fi
            fi
            chmod +x "$DAEMON.tmp"
            if ! "$DAEMON.tmp" --version >/dev/null 2>&1; then log "not executable, next source"; continue; fi
            mv "$DAEMON.tmp" "$DAEMON"
            log "tailscale-small ok ($size bytes, via $prefix)"
            return 0
        done
        round=$((round+1)); sleep 5
    done
    rm -f "$DAEMON.tmp"
    log "tailscale-small download failed from all sources"
    return 1
}

# 等网络就绪（开机时 WAN 可能还没拨上）
i=0
while [ "$i" -lt 30 ]; do
    ping -c1 -W2 223.5.5.5 >/dev/null 2>&1 && break
    i=$((i+1)); sleep 2
done

download_small || exit 1
ln -sf "$DAEMON" "$CLI"

log "starting tailscaled (userspace-networking, GOMEMLIMIT=${GOMEMLIMIT:-32MiB})"
GOMEMLIMIT="${GOMEMLIMIT:-32MiB}" GOGC="${GOGC:-50}" \
    "$DAEMON" --tun=userspace-networking \
    --state="$STATE_DIR/state" --socket="$SOCKET" >>"$LOG" 2>&1 &

i=0
while [ "$i" -lt 30 ]; do
    [ -S "$SOCKET" ] && break
    i=$((i+1)); sleep 1
done
[ -S "$SOCKET" ] || { log "socket not ready"; exit 1; }

# 登录官方控制面。首次运行 up 会卡住等授权、链接只进日志，
# 所以后台跑 up 并轮询本次新增日志，把链接打印到终端。
LOG_LINES_BEFORE=$(wc -l < "$LOG" 2>/dev/null || echo 0)
extract_auth_url() {
    tail -n "+$((LOG_LINES_BEFORE + 1))" "$LOG" 2>/dev/null | \
        sed -n 's/.*\(https:\/\/login\.tailscale\.com\/a\/[A-Za-z0-9_-]*\).*/\1/p' | tail -n 1
}
log "tailscale up --advertise-exit-node"
"$CLI" --socket="$SOCKET" up --advertise-exit-node >>"$LOG" 2>&1 &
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
wait "$UP_PID"; UP_RC=$?
if [ -z "$PRINTED_URL" ]; then
    AUTH_URL=$(extract_auth_url)
    if [ -n "$AUTH_URL" ]; then
        echo ""; echo "请打开下面链接授权登录 Tailscale："; echo "$AUTH_URL"; echo ""
    fi
fi
if [ "$UP_RC" -ne 0 ]; then
    log "tailscale up failed (rc=$UP_RC), see $LOG"; exit "$UP_RC"
fi
log "done"
