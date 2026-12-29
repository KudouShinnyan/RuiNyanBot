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
