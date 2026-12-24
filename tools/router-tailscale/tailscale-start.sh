#!/bin/sh
# 小米路由器原厂固件 Tailscale 出口节点开机脚本
# /data 空间小：二进制每次开机从 GitHub Release 拉到 /tmp 执行，
# 登录状态存 /data/tailscale/state，重启不用重新授权。
# 幂等：已在运行直接退出；下载失败重试；可反复手动执行。

RELEASE_TAG="${RELEASE_TAG:-router-tailscale-v1.106.6}"
BASE_URL="${BASE_URL:-https://github.com/KudouShinnyan/RuiNyanBot/releases/download/$RELEASE_TAG}"
BIN_DIR="/tmp/tailscale-bin"
STATE_DIR="/data/tailscale"
SOCKET="/tmp/tailscaled.sock"
LOG="/tmp/tailscale-start.log"
# 可选校验：填上 Release 里两个文件的 sha256 后自动校验，留空只做体积检查
TAILSCALE_SHA256="${TAILSCALE_SHA256:-}"
TAILSCALED_SHA256="${TAILSCALED_SHA256:-}"

log() { echo "[tailscale-start] $*" >> "$LOG"; echo "[tailscale-start] $*"; }

mkdir -p "$BIN_DIR" "$STATE_DIR"

# 已在运行就不重复启动
if [ -x "$BIN_DIR/tailscale" ] && "$BIN_DIR/tailscale" --socket="$SOCKET" status >/dev/null 2>&1; then
    log "already running, skip"
    exit 0
fi
if pidof tailscaled >/dev/null 2>&1; then
    log "tailscaled process exists, skip"
    exit 0
fi

download() {
    # $1=文件名 $2=期望sha256(可空)
    name="$1"; want="$2"; dest="$BIN_DIR/$name"; try=1
    while [ "$try" -le 5 ]; do
        log "downloading $name (try $try)"
        if command -v curl >/dev/null 2>&1; then
            curl -fL --connect-timeout 15 -o "$dest.tmp" "$BASE_URL/$name" 2>>"$LOG"
        else
            wget -O "$dest.tmp" "$BASE_URL/$name" 2>>"$LOG"
        fi
        size=$(wc -c < "$dest.tmp" 2>/dev/null || echo 0)
        if [ "$size" -gt 1000000 ]; then
            if [ -n "$want" ] && command -v sha256sum >/dev/null 2>&1; then
                got=$(sha256sum "$dest.tmp" | cut -d' ' -f1)
                if [ "$got" != "$want" ]; then
                    log "$name sha256 mismatch, retry"
                    rm -f "$dest.tmp"; try=$((try+1)); sleep 5; continue
                fi
            fi
            mv "$dest.tmp" "$dest"; chmod +x "$dest"
            log "$name ok ($size bytes)"
            return 0
        fi
        log "$name download failed or too small ($size bytes), retry"
        rm -f "$dest.tmp"; try=$((try+1)); sleep 5
    done
    log "$name download failed after 5 tries"
    return 1
}

# 等网络就绪（开机时 WAN 可能还没拨上）
i=0
while [ "$i" -lt 30 ]; do
    if ping -c1 -W2 223.5.5.5 >/dev/null 2>&1; then break; fi
    i=$((i+1)); sleep 2
done

download tailscaled "$TAILSCALED_SHA256" || exit 1
download tailscale "$TAILSCALE_SHA256" || exit 1

log "starting tailscaled"
"$BIN_DIR/tailscaled" --state="$STATE_DIR/state" --socket="$SOCKET" >>"$LOG" 2>&1 &

# 等 socket 起来
i=0
while [ "$i" -lt 30 ]; do
    [ -S "$SOCKET" ] && break
    i=$((i+1)); sleep 1
done
[ -S "$SOCKET" ] || { log "socket not ready"; exit 1; }

# 首次运行会打印登录链接到日志，打开授权后在 Tailscale 后台批准出口节点
log "tailscale up --advertise-exit-node"
"$BIN_DIR/tailscale" --socket="$SOCKET" up --advertise-exit-node >>"$LOG" 2>&1
log "done"
