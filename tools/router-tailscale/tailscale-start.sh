#!/bin/sh
# 小米路由器原厂固件 Tailscale 出口节点开机脚本
# /data 空间小：二进制每次开机从 GitHub Release 拉到 /tmp 执行，
# 登录状态存 /data/tailscale/state，重启不用重新授权。
# 幂等：已在运行直接退出；下载失败重试；可反复手动执行。
# AX3000T 只有 256MB 内存，默认 TUN 模式一启动路由器就重启，
# 所以固定用户态网络（--tun=userspace-networking，不建 TUN、不改
# 防火墙），并用 GOMEMLIMIT 压住 Go 堆内存。用户态出口节点只
# 转发 TCP/UDP（和 ping），微信长连是 TCP，够用。

RELEASE_TAG="${RELEASE_TAG:-router-tailscale-v1.106.6}"
# 下载源逐个尝试：直连 GitHub 不通就换镜像，哪个能用用哪个。
# MIRRORS 是加在完整 GitHub URL 前面的前缀，空格分隔，可用环境变量覆盖。
GH_URL="https://github.com/KudouShinnyan/RuiNyanBot/releases/download/$RELEASE_TAG"
MIRRORS="${MIRRORS:-DIRECT https://mirror.ghproxy.com/ https://gh-proxy.com/ https://ghfast.top/ https://ghproxy.net/}"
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
    name="$1"; want="$2"; dest="$BIN_DIR/$name"; round=1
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

download tailscaled "$TAILSCALED_SHA256" || exit 1
download tailscale "$TAILSCALE_SHA256" || exit 1

log "starting tailscaled (userspace-networking, GOMEMLIMIT=${GOMEMLIMIT:-64MiB})"
GOMEMLIMIT="${GOMEMLIMIT:-64MiB}" GOGC="${GOGC:-50}" \
    "$BIN_DIR/tailscaled" --tun=userspace-networking \
    --state="$STATE_DIR/state" --socket="$SOCKET" >>"$LOG" 2>&1 &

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
