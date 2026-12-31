# 专属菜单连路由器（纯本地，默认关）

主人私聊 `/路由器` 子菜单，经 Tailscale SSH 到路由器执行
[router-tailscale](https://github.com/KudouShinnyan/router-tailscale)
的 `tailscale-start.sh` 固定动作。群菜单/普通人不露不生效；
没填私有配置时专属菜单不显示这一行。实现 `core/router_menu.py`，
离线自测 `python3 core/router_menu.py --selftest`（假 SSH）。

固定动作（不接受自由命令，用户输入不拼进远程命令）：

先判同一内网：配置填 `lan_host`（路由器内网 IP）后，菜单先探
内网 SSH 端口可达（网关/MAC 作佐证线索），同局域网就直连内网
SSH、跳过 Tailscale 安装，SSH 动作也优先走内网；内网不可达
才走 Tailscale 拉取运行。

启用不用手填配置：主人私信发 `/路由器 一键启用`，自动探测
现有 Tailscale（本机/路由器节点）、SSH 配置与密钥，试通后自动
写 `data/router.json`（0600，不入仓）；缺公钥授权时自动生成
专用密钥并回公钥与添加引导。停用发 `/路由器 停用`。
Bot 机器没装 Tailscale 时，发
`/路由器 安装tailscale`：本地脚本下载 router-tailscale 的
`tailscale-start.sh`（内容/语法校验后落盘），由它按本机架构
（arm64/armv7/mips 小端/x86_64，另 x86）拉 router-tailscale
Release 的精简版 `tailscale-small-<架构>` 包、sha256 校验后
运行（不另编、不装官方大包），启动并打印登录链接，菜单把链接给主人授权
加入 tailnet；脚本留后台等授权完成。已装运行中只显示状态不
重复装。下载/校验失败明说没装上。Windows 走官方 msi
（`pkgs.tailscale.com/stable/tailscale-setup-latest.msi`）静默
安装，须主人发 `/路由器 安装tailscale 确认管理员` 才执行
（UAC/管理员终端，没管理员明说装不上）；已装检测
`tailscale.exe status` 直接用，未登录给登录链接。登录后发 `/路由器 一键启用` 自动探测写配置，SSH 动作才可用。本机二进制/状态默认放
`data/tailscale-bin/`、`data/tailscale-state/`（配置
`local_script`/`script_url`/`env` 可改，env 只认 `TAILSCALE_*`）。

| 指令 | 远程动作 |
|---|---|
| `/路由器 安装tailscale` | 本机下载校验启动 Tailscale，给登录链接 |
| `/路由器 状态`（status） | `tailscale-start.sh status` |
| `/路由器 查更新`（check-update） | `check-update` |
| `/路由器 更新 确认`（update） | `update`，须带确认 |
| `/路由器 持久化`（persist） | `persist status` |
| `/路由器 重启 确认`（restart） | `restart`，须带确认 |

## 一键启用与密码兜底

`/路由器 一键启用` 自动探测：现有 Tailscale 节点（优先带子网
路由/exit 的路由器节点）、`~/.ssh/config`、现有密钥
（`*router*` 优先）、局域网网关，逐个试 SSH，通了自动写
`data/router.json`（0600）。都没授权时自动生成专用密钥
`~/.ssh/ruinyan-router` 并回公钥：把公钥加到路由器
`/etc/dropbear/authorized_keys`（普通 Linux
`~/.ssh/authorized_keys`）后再发一次一键启用。

密码兜底：`/路由器 设置密码 密码` 存本地
`data/router-password.txt`（0600，不回显、不入仓），密钥优先、
认证失败才用密码（paramiko，或 dbclient 的
`DROPBEAR_PASSWORD` 环境变量，密码不进命令行参数）。
密码经私信发送会经过聊天平台、可能留在聊天记录里，用完发
`/路由器 删除密码` 删掉改回只用密钥；`/路由器 密码状态` 查状态。

默认密码试连默认不自动试：`/路由器 试默认密码` 先说明，
主人私信发 `/路由器 试默认密码 确认` 才跑极小清单
（root/admin/空/厂商常见共 8 组）各试一次即停，防锁防爆破，
只对自己的路由器用。试通提示改掉默认密码，并可发
`/路由器 换密钥授权 确认` 一键生成密钥、加公钥、验证免密后删本地密码。

## 联动菜单全套（2026-12-31）

`/路由器` 无参出子菜单（图片模式出图，底部提示 `/路由器 文字`；
带参结果走文字可复制）。子命令固定动作白名单，危险动作须带
`确认`，不开放自由命令，群里/普通人不露：

| 指令 | 说明 |
|---|---|
| `/路由器 总览` | 在线/型号/运行时间/闪存RAM/网页地址 |
| `/路由器 设备` | 在线+已存唤醒设备；`设备 唤醒 名字`；`设备 拉黑/解禁 MAC或IP 确认`；`设备 限速 IP kbps 确认` |
| `/路由器 网络` | WiFi/访客/DDNS/端口转发/UDP中继状态；`网络 UDP中继` 看 DC 语音中继说明+状态 |
| `/路由器 软件包` | 已装与更新；`查更新`；`安装/卸载 组件名 确认`；`opkg 搜索/兼容/已装/安装 包名` |
| `/路由器 代理` | 内核状态；`节点`；`切节点 组 节点 确认`；`测速 节点` |
| `/路由器 兑换` | 米哈游四款+寒霜/无尽状态（登记走邮件模板，不收 cookie/玩家ID） |
| `/路由器 通知` | 渠道/订阅/股票状态；`通知 测试 确认` |
| `/路由器 终端` | 当前路径；`cd/ls/whoami/hostname/uptime/df/free` 白名单；`SSH客户端`；`SSH连接 主机名 确认` |
| `/路由器 配置` | 只读/备份状态；`备份 确认`；`恢复出厂 预览/确认`；`卸载 预览/确认`（Tailscale 不动） |
| `/路由器 自启` | 自启列表；`启用/停用 确认`；`开/关 tool:名字 确认` |
| `/路由器 任务` | 进程列表；`搜索 词`；`结束 PID 确认` |
| `/路由器 快捷命令` | PATH/alias 状态；`启用/停用 确认`；`alias` |
| `/路由器 文件` | `列表/占用 [路径]`；`删除 路径 确认` |
| `/路由器 日志` | 汇总；`搜索 词`；`级别 error` |
| `/路由器 连接查看` | 当前连接/排行 |
| `/路由器 定时` | 列表；`删除 行号 确认` |
| `/路由器 存储` | 占用排行；`清理 确认` |
| `/路由器 一键启用` / `停用` | 自动探测现有 Tailscale/密钥写配置 / 停用菜单 |
| `/路由器 设置密码 密码` / `删除密码` | 密码兜底（私信发送有风险，用完可删） |
| `/路由器 试默认密码 确认` / `换密钥授权 确认` | 极小清单各试一次 / 一键换密钥删密码 |
| `/路由器 连接` | 同内网直连/异地 tailnet 判路连通 |
| `/路由器 Tailscale状态` / `Tailscale启动` | 本机+路由器状态 / 按需拉精简版给登录链接 |

繁/日/英别名同义（總覽/設備/網路/軟體包/兌換/終端、
概要/デバイス/ネットワーク/パッケージ/プロキシ/交換/ターミナル/
設定/接続、overview/devices/network/packages/proxy/redeem/
notify/terminal/config/connect；指令名 `/ルーター`、`/router`）。

Windows 本机 Tailscale 默认不装 MSI、不要 UAC/管理员：优先
`windows_slim_url` 自编精简版（amd64/arm64），否则下官方 MSI
用 `msiexec /a` 静默解压取 `tailscale.exe`/`tailscaled.exe`
到 `data/tailscale-win/`，以 `--tun=userspace-networking
--socks5-server=127.0.0.1:1055` 运行，state 存 Bot 目录，
SSH 经 socks5（自带 ProxyCommand helper）连路由器 tailnet
地址。无 TUN 限制：本机其他程序不能直连 tailnet，只有走
socks5 的 SSH 能通，exit node/子网路由用不了。只有配置
`windows_install_mode: "msi"` 才系统安装（须确认管理员）。

显隐：没连上只露连接/Tailscale 入口；连上探测路由器装没装
RuiNyanRouter（`ruinyan-router.sh` 在不在，缓存 10 分钟），
没装只露基础管理（总览/状态/设备只读/网络只读/终端/Tailscale）
加 `/路由器 安装RuiNyanRouter 确认`（SSH 拉整包安装、回报网页
地址）；装了才露软件包/代理/兑换/通知/配置全套。
macOS 本机同样拉精简版 userspace+socks5，不要管理员。

Docker 场景：Bot/Tailscale 在容器里可能没 SSH 客户端，菜单不假设
容器有 ssh。探测顺序：`ROUTER_MENU_SSH_BIN` > `ssh` > `dbclient`
> paramiko（纯 Python SSH）；都没有时按需 `pip install --target
data/pydeps paramiko` 装到 Bot 目录（不装系统），经 Tailscale
SOCKS5 代理连路由器 tailnet 地址。dbclient 不支持 ProxyCommand，
要经 socks 时自动改走 paramiko。镜像能改的话加 `openssh-client`
更省事（可选）：`apt-get install -y openssh-client` 或
`apk add openssh-client`；不加也能用 paramiko 兜底。
安装口径：直接 SSH 装最方便，前提装时路由器已开 SSH；没开时
菜单引导开 SSH/授权公钥，不绕其他路。

分层别混：Tailscale 只打通网络（同内网不用，异地经 tailnet/SOCKS
够到路由器），SSH 才执行命令。探测 ssh/dbclient/paramiko 是探
Bot 运行环境有没有 SSH 客户端，不是探 Tailscale 容器；Tailscale
单独跑 Docker 时，Bot 经它的 SOCKS5（或共享网络）够到路由器即可，
命令仍由 Bot 这边的 SSH 客户端执行。
探测顺序：网络够不够到 → 路由器 SSH 端口开没开 → 公钥通不通。
Tailscale 通只说明网络可能通，路由器 SSH 开没开、公钥授权没
授权不一定；端口没通引导开 SSH，公钥没通引导授权。
精简版 Tailscale 的 SSH 功能已裁掉，不用找回；菜单只认路由器
本身的 SSH（dropbear）。Docker 里 Tailscale 的 SSH 只进容器、
管不了路由器宿主机，也没必要。

## Discord 语音 UDP 中继

Discord 语音走 UDP。Bot 机器 UDP 出网被禁时，语音包改经 TCP
连到中继端的 udp-relay，由中继端代发 UDP 到 Discord 语音
服务器，回包原路返回；文字聊天不受影响，不用中继。主人私信
发 `/路由器 网络 UDP中继` 看说明和路由器端状态。

- 中继端不限路由器：Windows/macOS/Linux/NAS/小主机任一台
  UDP 通畅、Bot 能 TCP 够到的机器都能跑 udp-relay（Extras
  自研包有各平台版）；路由器只是常见一端，RuiNyanRouter 网页
  「网络」页 UDP 中继卡（本体是 RuiNyanRouter-Extras 的
  `udp-relay` 包，软件包页装）是现成入口，启用后监听只绑
  回环/局域网/tailnet，默认端口 1056，token 鉴权只存中继端
  600 不回显；已有语音中继部署会被卡片认领不打断。
  固定目标保持 `off`（每连接指定目标，语音模式）。
- Bot 端配置入口：Discord 侧车 `data/voice_channel.json` 顶层加
  `"udp_relay": {"host": "<中继端tailnet或局域网地址>", "port": 1056, "token": "<与中继端同一份>"}`，
  或环境变量 `VC_UDP_RELAY=host:port` + `VC_UDP_RELAY_TOKEN`。
  中继在 tailnet 时 Bot 经 Tailscale 通道连过去。
- token 不要发群里、不要入仓；中继端轮换 token 后 Bot 端同步换。
- 没配中继且 UDP 通畅时不用开，语音 UDP 直连 Discord；
  配了 `udp_relay` 才走中继。语音频道本身跑在 Bot 机器上，
  中继端只转发包。依赖与硬件要求见 Discord 适配器 README
  「语音频道运行位置与要求」。
