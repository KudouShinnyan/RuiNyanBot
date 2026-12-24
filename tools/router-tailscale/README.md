# 路由器 Tailscale 出口节点（支持 SSH 的小空间路由器）

把家里路由器变成 Tailscale 出口节点：外地/国外机器加入同一 tailnet 后，
流量经家里宽带出去，拿到家里宽带的国内出口 IP。

**什么时候需要**：机器人跑在国外机器上、出口 IP 被国内服务（如微信协议端）
拒绝时才走这条路。机器在国内能直连的不用折腾。没有路由器当出口、
想先试免费隧道的，看 [`../wechat-exit/README.md`](../wechat-exit/README.md)
（WARP 等实测记录，扫码登录未测、不保证可行）。

## 适用情况

- 通用条件：路由器支持 SSH（能拿到 root SSH，不限原厂还是类 OpenWrt
  底子；不是所有原厂固件都行）、有 `/data` 之类持久目录、
  闪存/内存小装不下官方 tailscale。满足这些的设备都可按本流程参考，差异自担。
- **实测例子：小米 AX3000T（RD03）原厂固件**，保留米家、不刷 OpenWrt，
  以下流程在这台上实测跑通；文中具体数字（/data 剩余、256MB 内存、
  橙灯转蓝等）是这台的实测值，其他设备按自身情况调整。
- 只有精简二合一单文件 `tailscale-small`（约 4.3MB）：官方源码 v1.106.6
  用 `ts_include_cli` 合并命令与守护进程，`ts_omit_*` 裁掉用不上的功能
  （只留出口节点、用户态网络、NAT 穿透、DNS 等必需项），
  `-trimpath -ldflags="-s -w"` 后 UPX `--best --lzma`。同一文件按文件名
  切换：软链接叫 `tailscale` 是命令、其他名字是守护进程。裁剪版只做
  出口节点：SSH、Serve/Funnel、Taildrop、TUN/OS 路由等都没有。
  二进制放本仓库 Release（tag `router-tailscale-v1.106.6`，Pre-release），
  不进仓库本体。sha256：
  `8fdcdd6602bacfb0fe40fb62a81eb7903e94c6d84489487988b11915ec7cd96b`
  （4,320,800 字节；脚本默认校验，`/data` 里旧版 sha 对不上会自动
  重新下载覆盖，换版本改 `SMALL_SHA256`）。保留 SOCKS5
  （`outboundproxy` 没裁）：脚本探测 `--help` 有 `socks5-server`
  就带 `--socks5-server=0.0.0.0:1055` 启动，使用方连路由器
  tailnet IP:1055 经家里宽带出去；`SOCKS5_ADDR` 环境变量可改
  地址、设空关闭，旧版二进制没这参数则不加。
- 存放模式默认 `data`（持久）：放 `/data/tailscale-bin/`（闪存，重启还在、
  不占内存，实测机 `/data` 约剩 20MB 也够），开机自启默认这个。
  `tmp` 放 `/tmp`（RAM，重启重新下载、占内存）。
  存放由脚本顶部 `MODE` 那行决定，手动和开机自启都按它：
  想用 `tmp` 把 `MODE="data"` 改成 `MODE="tmp"`；
  UCI `path` 不带参数，只写脚本路径。
  登录状态存 `/data/tailscale/state`。
- 小内存机（实测机 256MB）：实测默认 TUN 模式一启动路由器就重启。脚本固定
  用户态网络（`--tun=userspace-networking`，不建 TUN、不改防火墙），
  `GOMEMLIMIT=32MiB`（可同名环境变量覆盖）压内存。用户态出口只转发
  TCP/UDP（和 ping），微信长连是 TCP，够用。
- 已刷 OpenWrt 的不用这套：`opkg install tailscale` 或 LuCI 插件。

## 流程（实测跑通）

### 1. 开 SSH 并固化（小米实测例子）

1. 电脑连路由器 Wi-Fi/网线，下载 XMiR-Patcher
   （GitHub 搜 `openwrt-xiaomi/xmir-patcher`），运行 `run.bat`。
2. 选 2「连接设备」（`2 - Connect to device (install exploit)`），
   输入路由器后台密码开启 SSH。IP 非默认先选 1（`1 - Set IP-address`）。
3. 选 6「固化 SSH」（`6 - Install permanent SSH`），重启后 SSH 还在。
   完事选 0 退出（`0 - Exit`）。
4. 验证：`ssh root@<路由器IP>`，密码默认 `root` 或后台改过的。
   WinSCP 选 SCP 也能连。

不刷机、不影响原厂功能（实测机米家照常）；只是多一个 root SSH，
不要把 22 端口映射到公网。其他设备按各自开 SSH 的方法来（原厂固件不一定都能开），
拿到 root SSH 后后面的步骤通用。

### 2. curl 拉脚本并首次运行

路由器自带 `wget` 不支持 https，用 `curl`。SSH 登录后整段跑
（经 gh-proxy 镜像，国内一般通）：

```sh
curl -L -o /data/tailscale-start.sh https://gh-proxy.com/https://raw.githubusercontent.com/KudouShinnyan/RuiNyanBot/main/tools/router-tailscale/tailscale-start.sh && chmod +x /data/tailscale-start.sh && /data/tailscale-start.sh
```

镜像不通换直连（或把 `gh-proxy.com` 换其他镜像前缀如
`mirror.ghproxy.com`）：

```sh
curl -L -o /data/tailscale-start.sh https://raw.githubusercontent.com/KudouShinnyan/RuiNyanBot/main/tools/router-tailscale/tailscale-start.sh && chmod +x /data/tailscale-start.sh && /data/tailscale-start.sh
```

也可以电脑下载脚本用 WinSCP 传到 `/data/` 再 `chmod +x` 手动跑。
放 `/tmp`：先改脚本顶部 `MODE="tmp"` 再跑，自启也按这个值。

脚本下载 `tailscale-small` 时先直连 GitHub，不通逐个换镜像
（mirror.ghproxy.com、gh-proxy.com、ghfast.top、ghproxy.net），
校验体积、sha256、可执行性，不过换下一个源。镜像列表 `MIRRORS`、
版本 `RELEASE_TAG` 可环境变量覆盖。

### 3. 两次授权（两个不同链接，都只在第一次）

整个流程要授权**两次**，是两个不同的链接、批准两台不同的设备，
别混：

**第一次：授权路由器加入。** 首次运行脚本，路由器 SSH 终端会直接
显示登录链接（脚本从日志提取打印，卡着没输出先看
`/tmp/tailscale-start.log`，别判定连不上——实测官方控制面
`controlplane.tailscale.com` 路由器直连能通，卡住多半是等授权）。
浏览器打开这个链接，用 Tailscale 账号授权（可选 GitHub 等登录方式，
固定用同一个），批准的是**路由器这台设备**加入 tailnet。
授权后脚本自动继续。再到 Tailscale 管理后台找到这台路由器，
Edit route settings 勾选 Use as exit node 批准出口节点。

**第二次：授权智能体/使用方机器加入。** 路由器上线后，智能体
（或要走出口的那台国外机器）加入同一 tailnet 时，会**单独再出
一个批准链接**，由智能体发给主人，主人打开点批准，批准的是
**智能体那台设备**。这个链接不是路由器终端里那个，路由器那边
也不会显示。

两次都只在设备第一次加入时出现。之后路由器状态存
`/data/tailscale/state`，重启自动上线不用再授权；智能体那边
同理，加入过就不用重复批准。出口 IP 是家里宽带的、相对稳定，
不用频繁重登。

### 4. UCI firewall include 开机自启

不少路由器固件（实测的小米原厂固件即如此）开机还原 `/etc` 等核心目录，`/etc/rc.local`、
`/data/auto_ssh/auto_ssh.sh` 钩子靠不住（实测 auto_ssh.sh 没被执行）。
用 UCI 防火墙 include：UCI 配置存闪存不被还原，防火墙启动时执行
`/data` 脚本。SSH 整段跑：

```sh
uci set firewall.tailscale=include
uci set firewall.tailscale.type='script'
uci set firewall.tailscale.path='/data/tailscale-start.sh'
uci set firewall.tailscale.enabled='1'
uci commit firewall
```

`path` 只写路径本身，**不要**在引号里加 `&`；存放模式由脚本顶部 `MODE` 决定（默认 `data`，想每次开机下载改 `tmp`）。脚本自己后台化：
被防火墙调用（stdin 非终端）先后台重跑、父进程立即退出不阻塞启动；
SSH 手动跑前台显示链接。脚本幂等、防重复（防火墙 reload/手动撞自启
不会重复启动），开机 WAN 没拨上会等网络。

验证：`uci show firewall.tailscale`；重启路由器（实测机橙灯转蓝稍久属正常），
`ps | grep tailscale` 应有进程，日志 `/tmp/tailscale-start.log`。

## 使用方（国外机器）

智能体/国外机器第一次加入同一 tailnet 时单独出批准链接给主人点
（见第 3 节第二次授权，和路由器那个链接不同）。加入后两条路：

- **全机走出口节点**：`tailscale up --exit-node=<路由器设备名>`
  或客户端/后台选，整台机器流量经家里宽带。
- **只让特定程序走**：脚本在路由器上开了 SOCKS5
  （tailnet IP:1055），程序连这个 SOCKS 就经家里宽带出去，
  不必全机绕。微信协议端不认代理环境变量，本地模式具体怎么
  把它塞进 SOCKS（`LD_PRELOAD` preload）见
  [`../wechat-exit/README.md`](../wechat-exit/README.md)
  「本地模式怎么连路由器 SOCKS」。

## 卸载

```sh
killall tailscale-small
uci delete firewall.tailscale
uci commit firewall
rm -rf /data/tailscale /data/tailscale-bin /data/tailscale-start.sh
```

`/tmp` 里文件重启自动消失。
