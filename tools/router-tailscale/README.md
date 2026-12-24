# 路由器 Tailscale 出口节点（小米原厂固件）

把家里路由器变成 Tailscale 出口节点：外地/国外机器加入同一 tailnet 后，
流量经家里宽带出去，拿到的是家里宽带的国内出口 IP。

**什么时候需要**：机器人跑在国外机器上、出口 IP 被国内服务（如微信协议端）
拒绝时才走这条路。机器本身在国内、能直连的，不用折腾这个。
没有路由器可当出口、想先试免费隧道的，看
[`../wechat-exit/README.md`](../wechat-exit/README.md)
（WARP 等实测记录，扫码登录未测、不保证可行）。

## 适用情况

- 小米 AX3000T（RD03）等原厂固件路由器，保留米家，不刷 OpenWrt。
- `/data` 可用空间只有约 20MB。脚本优先拉精简二合一单文件
  `tailscale-small`（约 4.3MB，直接放 `/data` 就够）；拉不到才
  回退旧版两个二进制（UPX 压缩后约 15+20MB，塞不下，所以有
  三种存放模式，见下）。登录状态存 `/data`。
  注意 `/tmp` 是 RAM：文件放 `/tmp` 等于占内存，放 `/data`（闪存）
  不占内存。
- AX3000T 内存只有 256MB：实测默认 TUN 模式 tailscaled 一启动
  路由器就重启。脚本固定用用户态网络
  （`--tun=userspace-networking`，不建 TUN、不改防火墙），并设
  `GOMEMLIMIT=32MiB`（可用同名环境变量覆盖）压住内存。
  用户态出口节点只转发 TCP/UDP（和 ping），其他 IP 协议不过；
  微信长连是 TCP，够用。内存大的路由器想用 TUN 模式，
  自己改脚本去掉这个参数。
- 已刷 OpenWrt 的不用这套：直接 `opkg install tailscale` 或用
  LuCI 的 Tailscale 插件，状态和开机自启都由系统管。

## 准备：原厂固件开 SSH 并固化

1. 电脑连路由器 Wi-Fi/网线，下载 XMiR-Patcher
   （GitHub 搜 `openwrt-xiaomi/xmir-patcher`），运行 `run.bat`。
2. 选 2「连接设备」（`2 - Connect to device (install exploit)`），
   输入路由器后台密码，工具会开启 SSH（22 端口）。
   路由器 IP 不是默认的，先选 1 改
   （`1 - Set IP-address`）。
3. 再选 6「固化 SSH」（`6 - Install permanent SSH`），
   重启后 SSH 还在。完事选 0 退出（`0 - Exit`）。
4. 验证：`ssh root@<路由器IP>`，密码默认 `root` 或后台改过的密码。
   WinSCP 选 SCP 协议也能连。

这一步不刷机、不影响米家；只是多了一个 root SSH，局域网内使用，
不要把 22 端口映射到公网。

## 二进制从哪来

arm64 二进制放在本仓库 Release：tag `router-tailscale-v1.106.6`，
不进仓库本体，免得克隆变重。里面有三份：

- `tailscale-small`（优先，约 4.3MB）：精简二合一。官方源码
  v1.106.6 用 `ts_include_cli` 合并命令与守护进程，再用
  `ts_omit_*` 裁掉用不上的功能（只保留出口节点、用户态网络、
  NAT 穿透、DNS 等必需项），`-trimpath -ldflags="-s -w"` 后
  UPX `--best --lzma` 压缩。同一文件按文件名切换：软链接叫
  `tailscale` 时是命令、其他名字是守护进程。sha256：
  `47b719b099fd0f4b3167755eadd9bbf0500f4d0633e8c7ede10aa660f4f0efd4`
  （脚本默认就校验它，换版本改 `SMALL_SHA256`）。
  注意裁剪版只做出口节点这一件事：SSH、Serve/Funnel、Taildrop、
  TUN/OS 路由等功能都没有，内存大的机器想用全功能走旧版双文件。
- `tailscale` / `tailscaled`（回退，UPX 后约 15+20MB）：官方
  静态版原样压缩，精简版拉不到时脚本自动回退用这套。

脚本默认从该 Release 下载：先直连 GitHub，不通逐个换镜像源
（mirror.ghproxy.com、gh-proxy.com、ghfast.top、ghproxy.net），
哪个能用用哪个；下载后校验体积、sha256 和可执行性，不过就换
下一个源。镜像列表可用环境变量 `MIRRORS` 覆盖（空格分隔的
前缀，`DIRECT` 表示直连），版本用 `RELEASE_TAG` 覆盖。
回退双文件想校验完整性，把 sha256 填进脚本的
`TAILSCALE_SHA256` / `TAILSCALED_SHA256`（或同名环境变量）。

## 三种存放模式（回退双文件时）

精简版单文件约 4.3MB，默认直接放 `/data/tailscale-bin/`，
不用选模式（`both-tmp` 时放 `/tmp`）。下面三种模式只在回退
旧版双文件时生效，脚本第一个参数或 `MODE` 环境变量选，
默认 `split`：

| 模式 | tailscaled | tailscale | 取舍 |
|---|---|---|---|
| `split`（默认） | `/data` | `/tmp`，用完删 | 极限省内存：常驻的放闪存不占 RAM，命令文件临时占 RAM 用完释放。AX3000T 用这个。/data 只需约 20MB 放 tailscaled |
| `both-data` | `/data` | `/data` | /data 空间够（≥36MB）时最省心：重启不用重新下载，也不占 RAM |
| `both-tmp` | `/tmp` | `/tmp` | /data 实在没空间时；但两个文件约 36MB 全占 RAM，256MB 内存的机器容易重启，慎用 |

/data 里的二进制重启还在，脚本检测到能执行就跳过下载；
/tmp 里的每次开机重新拉。

内存还是不够可开 swap（闪存磨损、速度慢，实在不行再开）：
`SWAP_MB=64 /data/tailscale-start.sh`，在 /data 建 64MB swap 文件。
`GOMEMLIMIT` 也可调，如 `GOMEMLIMIT=48MiB`。

## 安装开机脚本

路由器自带 `wget` 不支持 https，拉脚本用 `curl`。SSH 登录路由器后
直接跑（经 gh-proxy 镜像，国内一般通）：

```sh
curl -L -o /data/tailscale-start.sh https://gh-proxy.com/https://raw.githubusercontent.com/KudouShinnyan/RuiNyanBot/main/tools/router-tailscale/tailscale-start.sh && chmod +x /data/tailscale-start.sh && /data/tailscale-start.sh
```

镜像不通就换直连版（或把 `gh-proxy.com` 换成其他镜像前缀，
如 `mirror.ghproxy.com`）：

```sh
curl -L -o /data/tailscale-start.sh https://raw.githubusercontent.com/KudouShinnyan/RuiNyanBot/main/tools/router-tailscale/tailscale-start.sh && chmod +x /data/tailscale-start.sh && /data/tailscale-start.sh
```

也可以电脑下载 `tailscale-start.sh` 用 WinSCP 传到路由器 `/data/`，
再 `chmod +x` 后手动跑一次验证。

开机自启：小米原厂固件开机时会还原 `/etc` 等核心目录，
`/etc/rc.local`、`/data/auto_ssh/auto_ssh.sh` 这类钩子靠不住
（实测 auto_ssh.sh 没被执行）。正确做法是利用 UCI 防火墙
include：UCI 配置存在闪存里不被还原，防火墙启动时执行
`/data` 下的脚本。SSH 里整段跑：

```sh
uci set firewall.tailscale=include
uci set firewall.tailscale.type='script'
uci set firewall.tailscale.path='/data/tailscale-start.sh'
uci set firewall.tailscale.enabled='1'
uci commit firewall
```

注意 `path` 只写脚本路径本身，**不要**在引号里加 `&`
（写成 `'/data/tailscale-start.sh &'` 是错的，防火墙找不到
这个文件）。脚本会自己后台化：被防火墙 include 调用时
（stdin 不是终端）先后台重跑自身、父进程立即退出，不阻塞
防火墙和路由器启动；SSH 里手动跑保持前台，登录链接直接
显示在终端。验证配置：`uci show firewall.tailscale`；
重启后 `ps | grep tailscale` 应能看到进程，
日志在 `/tmp/tailscale-start.log`。

脚本是幂等的：已在运行直接退出，同一时间只允许一个
worker（防火墙 reload 再次触发 include、或手动跑和自启
撞上都不会重复启动），下载失败自动重试，
开机 WAN 没拨上会先等网络。

## 首次登录授权

第一次跑，`tailscale up` 会打印一个登录链接（在终端输出和
`/tmp/tailscale-start.log` 里），浏览器打开用你的 Tailscale 账号授权。
然后到 Tailscale 管理后台，找到这台路由器设备，
在 Exit Node 处批准它当出口节点（Edit route settings →
勾选 Use as exit node）。

之后状态存在 `/data/tailscale/state`，重启自动拉二进制、自动上线，
不用再授权。出口 IP 是家里宽带的、相对稳定，不用频繁重登；
宽带 IP 老变才容易被踢。

## 使用方（国外机器）

同一 tailnet 的机器上：

```sh
tailscale up --exit-node=<路由器设备名>
```

或在后台/客户端里选这台路由器为出口节点。只让特定程序走出口的，
按各自工具的代理/路由设置来，不必全机流量都绕。

## 卸载

```sh
killall tailscaled
uci delete firewall.tailscale
uci commit firewall
rm -rf /data/tailscale /data/tailscale-bin /data/tailscale-swapfile /data/tailscale-start.sh
# 旧版说明加过 auto_ssh.sh 那一行的，也一并删掉
```

`/tmp` 里的二进制和 socket 重启自动消失。

## 可选：自建 Headscale 控制面

默认走官方控制面 `controlplane.tailscale.com`，`tailscale up`
会给出登录链接，打开授权即可，不需要自建任何东西。
注意登录链接可能只出现在日志里、终端前台不显示，
脚本已处理为提取链接打印到终端；卡着没输出时先看
`/tmp/tailscale-start.log`，别急着判定连不上。

只有确实连不上官方控制面时，才考虑自建
[Headscale](https://headscale.net) 当控制面（可选，非默认路径）：
跑在能被路由器访问到的机器上，客户端用 `--login-server`
指过去，不用重新编译。免费隧道地址约 1 小时过期、
换地址要同步改配置，只适合临时验证；长期用要有固定域名。
服务端建用户和 preauth key 后，路由器端把
`LOGIN_SERVER`/`AUTH_KEY` 写进 `/data/tailscale/login.env`
（chmod 600，key 是凭证不要发群里/进仓库），脚本会自动带
`up --login-server ... --authkey ... --advertise-exit-node`。
删掉 `login.env` 即回到官方控制面。
`SOCKS5_ADDR` 可选：对端不支持出口节点模式时，
可经路由器 tailnet IP 的 1055 端口 SOCKS5 走家里出口；
SOCKS5 无认证，只在 tailnet/局域网内用，不要映射公网。
