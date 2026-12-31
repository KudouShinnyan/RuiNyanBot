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

Bot 机器没装 Tailscale 时，先在 `data/router.json` 写
`{"enabled": true}`（默认关，没填专属菜单不显示），发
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
`tailscale.exe status` 直接用，未登录给登录链接。登录后填 host/user/
identity_file，SSH 动作才可用。本机二进制/状态默认放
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

## 公钥授权全流程

1. 本机生成专用密钥对（不复用个人主密钥）：

   ```sh
   ssh-keygen -t ed25519 -f ~/.ssh/ruinyan-router -N "" -C ruinyan-router
   ```

2. 公钥加到路由器（先用现有方式登路由器）：

   ```sh
   cat ~/.ssh/ruinyan-router.pub   # 复制这一行
   # 路由器上（dropbear 常见位置）：
   mkdir -p /etc/dropbear && echo '<公钥行>' >> /etc/dropbear/authorized_keys
   # 普通 Linux 则是 ~/.ssh/authorized_keys，权限 600
   ```

   `/etc` 重启不持久的机型，把公钥副本放持久目录开机恢复，见
   [RuiNyanRouter](https://github.com/KudouShinnyan/RuiNyanRouter)
   仓 `tools/router-ssh/`。

3. 验证免密（不问密码直接出状态才算通；问密码说明公钥没生效，
   不要把密码填进配置）：

   ```sh
   ssh -i ~/.ssh/ruinyan-router -o BatchMode=yes <user>@<路由器tailnet名或100.x地址> '/data/tailscale-start.sh status'
   ```

4. 填私有配置 `data/router.json`（0600，不入仓，`.gitignore` 已挡；
   模板 `data/router.example.json`）：

   ```json
   {"enabled": true, "host": "<tailnet名或100.x>", "user": "root",
    "port": 22, "identity_file": "~/.ssh/ruinyan-router",
    "script": "/data/tailscale-start.sh"}
   ```

   填好后专属菜单出现 `/路由器`。地址与密钥只存本地私有配置，
   回复不回显私钥路径。

撤销：删路由器 `authorized_keys` 里 `ruinyan-router` 那行 +
本机删密钥对 + 配置 `enabled` 改 `false`，菜单行随之消失。

## 联动菜单全套（2026-12-31）

`/路由器` 无参出子菜单（图片模式出图，底部提示 `/路由器 文字`；
带参结果走文字可复制）。子命令固定动作白名单，危险动作须带
`确认`，不开放自由命令，群里/普通人不露：

| 指令 | 说明 |
|---|---|
| `/路由器 总览` | 在线/型号/运行时间/闪存RAM/网页地址 |
| `/路由器 设备` | 在线+已存唤醒设备；`设备 唤醒 名字`；`设备 拉黑/解禁 MAC或IP 确认`；`设备 限速 IP kbps 确认` |
| `/路由器 网络` | WiFi/访客/DDNS/端口转发/UDP中继状态 |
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
