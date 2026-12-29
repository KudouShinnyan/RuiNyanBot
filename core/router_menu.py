#!/usr/bin/env python3
"""专属菜单连路由器（纯本地，默认关）。

主人私聊 /路由器 子菜单，经 Tailscale SSH 到路由器执行固定动作
（tailscale-start.sh 的 status/check-update/update/persist status/restart），
不接受自由命令、不拼用户输入进远程命令。群里/普通人不露不生效。

私有配置 data/router.json（0600，不入仓，.gitignore 已挡）：
    {"enabled": true, "host": "<路由器 tailnet 名或 100.x 地址>",
     "user": "root", "port": 22,
     "identity_file": "<本机私钥路径>",
     "script": "/data/tailscale-start.sh", "timeout": 30}
没填/没 enabled：专属菜单不显示路由器行；主人直达 /路由器 看公钥
授权全流程说明。地址与密钥只存本地私有配置，回复不回显私钥路径。

公钥授权全流程（/路由器 帮助 同文，见 core/router-menu.md）：
  1) 本机生成专用密钥对（不复用个人主密钥）：
     ssh-keygen -t ed25519 -f ~/.ssh/ruinyan-router -N "" -C ruinyan-router
  2) 把公钥加到路由器 authorized_keys（先用现有方式登路由器）：
     cat ~/.ssh/ruinyan-router.pub   # 复制这一行
     路由器上: mkdir -p /etc/dropbear && echo '<公钥行>' >> /etc/dropbear/authorized_keys
     （OpenWrt/dropbear 常见位置；普通 Linux 是 ~/.ssh/authorized_keys，权限 600）
     /etc 重启不持久的机型把公钥副本放持久目录开机恢复，
     见 RuiNyanRouter 仓 tools/router-ssh/。
  3) 验证免密：ssh -i ~/.ssh/ruinyan-router -o BatchMode=yes <user>@<host> '/data/tailscale-start.sh status'
     能直接出状态、不问密码才算通；问密码说明公钥没生效，别把密码填进配置。
  4) 填 data/router.json（enabled/host/user/identity_file）后专属菜单出现 /路由器。
  撤销：删路由器 authorized_keys 里 ruinyan-router 那行 + 本机删密钥对
  + router.json 改 enabled:false，菜单行随之消失。

调用: python3 router_menu.py cmd --ctx '<json>' --arg '<参数>'
      python3 router_menu.py --selftest   # 离线假 SSH 自测
输出一行 JSON {ok, text}。
"""
import argparse
import ipaddress
import json
import platform
import shutil
import socket
import os
import re
import subprocess
import sys
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE) if os.path.basename(_HERE) == "core" else _HERE
DATA_DIR = os.environ.get("ROUTER_MENU_DATA_DIR") or os.path.join(_ROOT, "data")
CONFIG_PATH = os.environ.get("ROUTER_MENU_CONFIG") or os.path.join(DATA_DIR, "router.json")

ACTIONS = {
    "status": "status", "状态": "status",
    "check-update": "check-update", "查更新": "check-update", "检查更新": "check-update",
    "update": "update", "更新": "update",
    "persist": "persist status", "persist status": "persist status",
    "持久化": "persist status", "自启状态": "persist status",
    "restart": "restart", "重启": "restart",
}
CONFIRM_ACTIONS = {"update", "restart"}
_SCRIPT_RE = re.compile(r"^/[A-Za-z0-9_./-]+$")
_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_USER_RE = re.compile(r"^[A-Za-z0-9._-]+$")

SETUP_GUIDE = """路由器还没配置（默认关，没填私有配置专属菜单不显示这一行）。
先建 data/router.json 写 {"enabled": true}（0600，不入仓），专属菜单出现 /路由器；
发 /路由器 安装tailscale 本机按架构下载校验并启动 Tailscale、给登录链接授权加入 tailnet。
公钥授权全流程（登录后填 host/user/identity_file，SSH 动作才可用）：
1) 本机生成专用密钥对（不复用个人主密钥）：
ssh-keygen -t ed25519 -f ~/.ssh/ruinyan-router -N "" -C ruinyan-router
2) 公钥加到路由器（先用现有方式登路由器）：
cat ~/.ssh/ruinyan-router.pub
路由器上执行：mkdir -p /etc/dropbear && echo '<上面那行公钥>' >> /etc/dropbear/authorized_keys
普通 Linux 则是 ~/.ssh/authorized_keys（权限 600）。/etc 重启不持久的机型，公钥副本放持久目录开机恢复，见 RuiNyanRouter 仓 tools/router-ssh/。
3) 验证免密（不问密码直接出状态才算通）：
ssh -i ~/.ssh/ruinyan-router -o BatchMode=yes <user>@<路由器tailnet名或100.x地址> '/data/tailscale-start.sh status'
4) 填私有配置 data/router.json（0600，不入仓）：
{"enabled": true, "host": "<tailnet名或100.x>", "user": "root", "port": 22, "identity_file": "~/.ssh/ruinyan-router", "script": "/data/tailscale-start.sh"}
填好后专属菜单出现 /路由器，固定动作 status/check-update/update/persist status/restart。
撤销：删路由器 authorized_keys 里 ruinyan-router 那行 + 本机删密钥对 + 配置 enabled 改 false。"""


def load_config(path=None):
    try:
        with open(path or CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def enabled(cfg=None):
    cfg = load_config() if cfg is None else cfg
    return bool(cfg.get("enabled"))


def configured(cfg=None):
    """SSH 动作就绪：enabled 且 host/user/identity_file 齐。"""
    cfg = load_config() if cfg is None else cfg
    return bool(cfg.get("enabled") and cfg.get("host") and cfg.get("user")
                and cfg.get("identity_file"))


def menu_line(cfg=None):
    """专属菜单行：没配置返回空串（不显示）。"""
    if not enabled(cfg):
        return ""
    return "/路由器　本机 Tailscale 安装/状态 + 路由器 SSH 固定动作"


def _validate(cfg):
    if not _HOST_RE.match(str(cfg.get("host", ""))):
        return "host 格式不对（只填 tailnet 名或 IP，不带空格和符号）。"
    if cfg.get("lan_host") and not _HOST_RE.match(str(cfg["lan_host"])):
        return "lan_host 格式不对。"
    if not _USER_RE.match(str(cfg.get("user", ""))):
        return "user 格式不对。"
    if not _SCRIPT_RE.match(str(cfg.get("script") or "/data/tailscale-start.sh")):
        return "script 路径格式不对（须是绝对路径）。"
    try:
        port = int(cfg.get("port") or 22)
        if not 1 <= port <= 65535:
            raise ValueError
    except Exception:
        return "port 不对。"
    return ""


def _is_private_ip(host):
    try:
        ip = ipaddress.ip_address(str(host))
        return ip.is_private and not ip.is_loopback or ip.is_loopback
    except Exception:
        return False


def _tcp_reachable(host, port, timeout=2):
    try:
        with socket.create_connection((str(host), int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _gateway_and_mac(lan_host):
    """网关/MAC 线索（只作同内网佐证，不单独下结论）。"""
    clues = []
    try:
        if platform.system() == "Windows":
            out = subprocess.run(["route", "print", "0.0.0.0"], capture_output=True,
                                 text=True, timeout=5).stdout
        else:
            out = subprocess.run(["ip", "route", "show", "default"],
                                 capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"(?:default via|0\.0\.0\.0\s+0\.0\.0\.0\s+)(\d+\.\d+\.\d+\.\d+)", out)
        if m:
            clues.append(f"网关 {m.group(1)}")
    except Exception:
        pass
    try:
        out = subprocess.run(["arp", "-a", str(lan_host)], capture_output=True,
                             text=True, timeout=5).stdout
        m = re.search(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}", out)
        if m:
            clues.append(f"MAC {m.group(0)}")
    except Exception:
        pass
    return clues


def lan_direct(cfg=None):
    """同一内网判定：lan_host（或 host 本身是内网 IP）且 SSH 端口可达
    => 直连内网，跳过 Tailscale 安装。返回 (bool, host, 线索列表)。"""
    cfg = load_config() if cfg is None else cfg
    lan_host = cfg.get("lan_host") or (cfg.get("host") if _is_private_ip(cfg.get("host", "")) else "")
    if not lan_host or not _is_private_ip(lan_host):
        return False, "", []
    port = int(cfg.get("port") or 22)
    if not _tcp_reachable(lan_host, port, timeout=float(cfg.get("lan_probe_timeout") or 2)):
        return False, str(lan_host), ["内网 IP SSH 不可达"]
    return True, str(lan_host), _gateway_and_mac(lan_host)


def effective_host(cfg=None):
    cfg = load_config() if cfg is None else cfg
    direct, lan_host, _ = lan_direct(cfg)
    return lan_host if direct else str(cfg.get("host", ""))


def run_action(action, cfg=None, ssh_bin=None):
    cfg = load_config() if cfg is None else cfg
    err = _validate(cfg)
    if err:
        return {"ok": True, "text": err}
    script = str(cfg.get("script") or "/data/tailscale-start.sh")
    remote = f"{script} {action}"  # action 只来自固定表，不拼用户输入
    identity = os.path.expanduser(str(cfg["identity_file"]))
    argv = [ssh_bin or os.environ.get("ROUTER_MENU_SSH_BIN") or "ssh",
            "-i", identity, "-p", str(int(cfg.get("port") or 22)),
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=accept-new",
            f"{cfg['user']}@{effective_host(cfg)}", remote]
    try:
        r = subprocess.run(argv, capture_output=True, text=True,
                           timeout=int(cfg.get("timeout") or 30))
    except subprocess.TimeoutExpired:
        return {"ok": True, "text": "路由器 SSH 超时（tailnet 通不通、路由器在不在线先确认）。"}
    except FileNotFoundError:
        return {"ok": True, "text": "本机没有 ssh 命令，装 openssh-client 后再试。"}
    out = (r.stdout or "").strip()
    err_out = (r.stderr or "").strip()
    body = out or err_out or "（无输出）"
    if len(body) > 3000:
        body = body[:3000] + "\n…（太长截断）"
    head = f"路由器 {action}" + ("" if r.returncode == 0 else f"（退出码 {r.returncode}）")
    return {"ok": True, "text": f"{head}：\n{body}"}


DEFAULT_SCRIPT_URL = ("https://raw.githubusercontent.com/KudouShinnyan/"
                      "router-tailscale/main/tailscale-start.sh")
_AUTH_URL_RE = re.compile(r"https://login\.tailscale\.com/a/[A-Za-z0-9_-]+")


def _local_script(cfg):
    return os.path.expanduser(str(cfg.get("local_script")
                                  or os.path.join(DATA_DIR, "tailscale-start.sh")))


def _script_env(cfg):
    env = dict(os.environ)
    env.setdefault("TAILSCALE_START_FOREGROUND", "1")
    env.setdefault("TAILSCALE_BIN_DIR", os.path.join(DATA_DIR, "tailscale-bin"))
    env.setdefault("TAILSCALE_STATE_DIR", os.path.join(DATA_DIR, "tailscale-state"))
    env.setdefault("TAILSCALE_LOG", os.path.join(DATA_DIR, "tailscale-start.log"))
    for k, v in (cfg.get("env") or {}).items():
        if re.match(r"^TAILSCALE_[A-Z_]+$", str(k)):
            env[str(k)] = str(v)
    return env


def _local_status(cfg):
    """已装脚本的 status --json；没装/读不出返回 {}。"""
    script = _local_script(cfg)
    if not os.path.isfile(script):
        return {}
    try:
        r = subprocess.run(["sh", script, "status", "--json"],
                           capture_output=True, text=True, timeout=15,
                           env=_script_env(cfg))
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {}


def _download_script(cfg):
    """下载 tailscale-start.sh 本体（下载/校验二进制的逻辑在脚本里，不另写）。
    返回 (ok, 说明)。"""
    url = str(cfg.get("script_url") or DEFAULT_SCRIPT_URL)
    script = _local_script(cfg)
    os.makedirs(os.path.dirname(script) or ".", exist_ok=True)
    tmp = script + ".tmp"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            data = resp.read(2 * 1024 * 1024)
    except Exception as e:
        return False, f"下载 tailscale-start.sh 失败（{url}）：{e}。没装上，网络通了再试。"
    text = data.decode("utf-8", "replace")
    if "tailscale-small" not in text or "SCRIPT_VERSION" not in text:
        return False, "下载到的不是 tailscale-start.sh（内容校验不过），不安装。"
    with open(tmp, "wb") as f:
        f.write(data)
    chk = subprocess.run(["sh", "-n", tmp], capture_output=True, text=True)
    if chk.returncode != 0:
        os.unlink(tmp)
        return False, "下载的脚本语法校验不过，不安装。"
    os.chmod(tmp, 0o755)
    os.replace(tmp, script)
    return True, ""


DEFAULT_MSI_URL = "https://pkgs.tailscale.com/stable/tailscale-setup-latest.msi"


def _windows_tailscale_exe(cfg):
    cand = cfg.get("windows_tailscale_exe") or shutil.which("tailscale")
    if cand and os.path.isfile(str(cand)):
        return str(cand)
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        path = os.path.join(base, "Tailscale", "tailscale.exe")
        if os.path.isfile(path):
            return path
    return ""


def install_windows(cfg, confirm_admin=False):
    """Windows：官方 msi 静默安装。已装直接用；静默安装需管理员，
    没确认不执行、明说要管理员确认（UAC/管理员终端）。"""
    exe = _windows_tailscale_exe(cfg)
    if exe:
        try:
            r = subprocess.run([exe, "status", "--json"], capture_output=True,
                               text=True, timeout=15)
            st = json.loads(r.stdout or "{}")
            state = st.get("BackendState", "")
        except Exception:
            state = ""
        if state == "Running":
            return {"ok": True, "text": "本机 Tailscale 已装并运行中（Windows 官方版），不重复装。"}
        # 已装未登录：tailscale up 给登录链接
        try:
            r = subprocess.run([exe, "up"], capture_output=True, text=True, timeout=20)
            m = _AUTH_URL_RE.search((r.stdout or "") + (r.stderr or ""))
            if m:
                return {"ok": True, "text": f"Tailscale 已装，等你授权加入 tailnet：\n{m.group(0)}"}
        except subprocess.TimeoutExpired as e:
            m = _AUTH_URL_RE.search(((e.stdout or b"").decode("utf-8", "replace")
                                      if isinstance(e.stdout, bytes) else (e.stdout or "")))
            if m:
                return {"ok": True, "text": f"Tailscale 已装，等你授权加入 tailnet：\n{m.group(0)}"}
        return {"ok": True, "text": f"Tailscale 已装（状态 {state or '未知'}），在托盘图标登录后发 /路由器 安装tailscale 看状态。"}
    if not confirm_admin:
        return {"ok": True, "text": (
            "Windows 没装 Tailscale。官方 msi 静默安装需要管理员权限，"
            "确认后发 /路由器 安装tailscale 确认管理员（会弹 UAC 或需管理员终端，"
            "没管理员装不上会明说）。")}
    url = str(cfg.get("msi_url") or DEFAULT_MSI_URL)
    os.makedirs(DATA_DIR, exist_ok=True)
    msi = os.path.join(DATA_DIR, "tailscale-setup.msi")
    try:
        with urllib.request.urlopen(url, timeout=120) as resp:
            data = resp.read(200 * 1024 * 1024)
    except Exception as e:
        return {"ok": True, "text": f"下载官方 msi 失败（{url}）：{e}。没装上。"}
    import hashlib
    want = str(cfg.get("msi_sha256") or "")
    if want and hashlib.sha256(data).hexdigest() != want.lower():
        return {"ok": True, "text": "msi sha256 校验失败，不安装。"}
    with open(msi, "wb") as f:
        f.write(data)
    msiexec = str(cfg.get("msiexec_bin") or "msiexec")
    try:
        r = subprocess.run([msiexec, "/i", msi, "/quiet", "/norestart"],
                           capture_output=True, text=True,
                           timeout=int(cfg.get("install_wait_seconds") or 300))
    except Exception as e:
        return {"ok": True, "text": f"msi 静默安装没跑起来：{e}。多半是没管理员权限。"}
    if r.returncode != 0:
        return {"ok": True, "text": (
            f"msi 静默安装失败（退出码 {r.returncode}），没装上。"
            "常见原因：没管理员权限/UAC 被拒。用管理员终端装或确认 UAC 后重试。")}
    return {"ok": True, "text": "Tailscale msi 已静默装好。发 /路由器 安装tailscale 登录授权加入 tailnet。"}


def install_tailscale(cfg=None, confirm_admin=False):
    """Bot 机器没装 Tailscale 时按需拉取并运行：复用 router-tailscale
    的 tailscale-start.sh（按架构下载+sha256 校验二进制、启动、打印
    登录链接都在脚本里）。已装运行中只报状态不重复装。登录链接出现
    即返回让主人授权，脚本留后台继续等授权完成。"""
    cfg = load_config() if cfg is None else cfg
    direct, lan_host, clues = lan_direct(cfg)
    if direct:
        clue = ("（" + "，".join(clues) + "）") if clues else ""
        return {"ok": True, "text": (
            f"Bot 机器与路由器在同一内网{clue}，SSH 直连 {lan_host}，"
            "跳过 Tailscale 安装。填好 user/identity_file 后 /路由器 状态 直接走内网。")}
    if platform.system() == "Windows" or cfg.get("_force_windows"):
        return install_windows(cfg, confirm_admin=confirm_admin)
    st = _local_status(cfg)
    if st.get("running"):
        return {"ok": True, "text": (
            f"本机 Tailscale 已装并运行中，不重复装。版本 {st.get('version') or '?'}"
            f"，设备名 {st.get('hostname') or '?'}。/路由器 状态 查路由器那边。")}
    script = _local_script(cfg)
    if not os.path.isfile(script):
        ok, msg = _download_script(cfg)
        if not ok:
            return {"ok": True, "text": msg}
    os.makedirs(DATA_DIR, exist_ok=True)
    log_path = os.path.join(DATA_DIR, "router-install.log")
    wait_s = int(cfg.get("install_wait_seconds") or 90)
    with open(log_path, "w", encoding="utf-8") as logf:
        proc = subprocess.Popen(["sh", script], stdout=logf,
                                stderr=subprocess.STDOUT,
                                env=_script_env(cfg), start_new_session=True)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        try:
            log_text = open(log_path, encoding="utf-8", errors="replace").read()
        except Exception:
            log_text = ""
        m = _AUTH_URL_RE.search(log_text)
        if m and proc.poll() is None:
            return {"ok": True, "text": (
                "Tailscale 已下载校验并启动，等你授权加入 tailnet：\n"
                f"{m.group(0)}\n"
                "打开链接批准这台设备；授权完发 /路由器 安装tailscale 看状态，"
                "登录后 SSH 动作才可用。")}
        if proc.poll() is not None:
            break
        time.sleep(0.3)
    try:
        log_text = open(log_path, encoding="utf-8", errors="replace").read()
    except Exception:
        log_text = ""
    m = _AUTH_URL_RE.search(log_text)
    if proc.poll() is None:
        tail = log_text.strip()[-800:]
        return {"ok": True, "text": (
            "Tailscale 安装还在后台跑（下载/启动中），稍后发 /路由器 安装tailscale 看结果。"
            + (f"\n登录链接：{m.group(0)}" if m else f"\n最近输出：{tail}"))}
    if proc.returncode == 0:
        st = _local_status(cfg)
        return {"ok": True, "text": (
            f"Tailscale 已装好并登录。版本 {st.get('version') or '?'}"
            f"，设备名 {st.get('hostname') or '?'}。填好 host/user/identity_file 后 SSH 动作可用。")}
    tail = log_text.strip()[-1200:]
    if "sha256" in log_text or "校验" in log_text:
        head = "Tailscale 二进制下载校验失败，没装上（脚本已回滚/未替换）。"
    elif "download" in log_text.lower() or "下载" in log_text:
        head = "Tailscale 下载失败，没装上。"
    else:
        head = f"Tailscale 安装失败（退出码 {proc.returncode}），没装上。"
    return {"ok": True, "text": f"{head}\n最近输出：{tail}"}


def cmd(ctx, arg):
    # 主人私聊专属：群里/普通人不露不生效（与夺舍同档）
    if (ctx.get("group_kind") or "") != "c2c":
        return {"ok": True, "text": "这个在私聊里设置，群里不聊这个。"}
    if not (ctx.get("is_owner") or ctx.get("from_owner")):
        return {"ok": True, "text": "这个暂时只给指定的人用哦。"}
    arg = (arg or "").strip()
    cfg = load_config()
    if not enabled(cfg):
        return {"ok": True, "text": SETUP_GUIDE}
    if arg in ("安装tailscale", "安装Tailscale", "install-tailscale", "装tailscale",
               "安装tailscale 确认管理员", "install-tailscale --confirm-admin"):
        return install_tailscale(cfg, confirm_admin="确认管理员" in arg or "--confirm-admin" in arg)
    if not arg or arg in ("帮助", "help", "菜单"):
        ssh_note = "" if configured(cfg) else "（SSH 还没填 host/user/identity_file，先装 Tailscale 并补配置）\n"
        return {"ok": True, "text": (
            "/路由器 子菜单（固定动作，不接受自由命令）\n"
            "/路由器 安装tailscale　本机没装时按架构(arm64/armv7/mips/x86_64)拉精简版 tailscale-small 校验启动，给登录链接；已装显示状态\n"
            + ssh_note +
            "/路由器 状态　路由器 tailscale-start.sh status\n"
            "/路由器 查更新　check-update\n"
            "/路由器 更新 确认　update（须带确认）\n"
            "/路由器 持久化　persist status（开机自启状态）\n"
            "/路由器 重启 确认　restart（须带确认）\n"
            "英文 status/check-update/update/persist/restart 同义。")}
    if not configured(cfg):
        return {"ok": True, "text": "SSH 还没填齐 host/user/identity_file，先 /路由器 安装tailscale 登录，再按帮助补配置。"}
    confirm = False
    for suf in (" 确认", " --yes", " yes"):
        if arg.endswith(suf):
            confirm = True
            arg = arg[: -len(suf)].strip()
            break
    action = ACTIONS.get(arg) or ACTIONS.get(arg.lower())
    if not action:
        return {"ok": True, "text": "只有固定动作：状态/查更新/更新/持久化/重启（英文同义），不接受自由命令。"}
    if action in CONFIRM_ACTIONS and not confirm:
        return {"ok": True, "text": f"「{arg}」会动路由器，确认执行发 /路由器 {arg} 确认。"}
    return run_action(action, cfg)


def selftest():
    import tempfile
    passed = failed = 0

    def check(name, cond):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"ok - {name}")
        else:
            failed += 1
            print(f"FAIL - {name}")

    owner = {"group_kind": "c2c", "is_owner": True}
    global CONFIG_PATH
    with tempfile.TemporaryDirectory() as tmp:
        # 默认关/没配置：菜单不显示，直达给公钥流程
        CONFIG_PATH = os.path.join(tmp, "router.json")
        check("没配置菜单不显示", menu_line() == "")
        r = cmd(owner, "")
        check("没配置给公钥流程", "ssh-keygen" in r["text"] and "authorized_keys" in r["text"]
              and "撤销" in r["text"] and "BatchMode" in r["text"])
        # 假 SSH：记录参数
        fake = os.path.join(tmp, "ssh")
        log = os.path.join(tmp, "ssh.log")
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {log}\necho "fake-status-ok"\n')
        os.chmod(fake, 0o755)
        os.environ["ROUTER_MENU_SSH_BIN"] = fake
        cfg = {"enabled": True, "host": "router-example", "user": "root",
               "port": 22, "identity_file": os.path.join(tmp, "key"),
               "script": "/data/tailscale-start.sh"}
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f)
        check("配置后菜单显示", "/路由器" in menu_line())
        r = cmd(owner, "状态")
        check("status 固定动作", "fake-status-ok" in r["text"])
        logged = open(log).read()
        check("SSH 参数含 BatchMode 与固定远程命令",
              "BatchMode=yes" in logged and "/data/tailscale-start.sh status" in logged
              and "root@router-example" in logged)
        r = cmd(owner, "更新")
        check("update 须确认", "确认" in r["text"] and "update" not in open(log).read().splitlines()[-1])
        r = cmd(owner, "更新 确认")
        check("update 确认后执行", "fake-status-ok" in r["text"]
              and "tailscale-start.sh update" in open(log).read())
        r = cmd(owner, "status; rm -rf /")
        check("自由命令拒绝", "固定动作" in r["text"])
        r = cmd({"group_kind": "acg", "is_owner": True}, "状态")
        check("群里不生效", "私聊" in r["text"])
        r = cmd({"group_kind": "c2c"}, "状态")
        check("普通人不露", "指定的人" in r["text"])
        # enabled=false 即使填了也不显示
        cfg["enabled"] = False
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f)
        check("enabled=false 不显示", menu_line() == "")
        # --- 安装 Tailscale：离线假下载 ---
        fake_script = os.path.join(tmp, "fake-tailscale-start.sh")
        with open(fake_script, "w") as f:
            f.write('#!/bin/sh\n# tailscale-small SCRIPT_VERSION="9.9.9"\n'
                    'if [ "$1" = "status" ]; then echo \'{"running":false,"version":null}\'; exit 0; fi\n'
                    'echo "请打开链接授权 https://login.tailscale.com/a/faketoken123"\n'
                    'sleep 5\n')
        cfg = {"enabled": True, "local_script": os.path.join(tmp, "local", "tailscale-start.sh"),
               "script_url": "file://" + fake_script, "install_wait_seconds": 10}
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f)
        check("enabled 未填 SSH 也显示菜单", "/路由器" in menu_line())
        r = cmd(owner, "安装tailscale")
        check("假下载给登录链接", "login.tailscale.com/a/faketoken123" in r["text"])
        check("脚本已下载落盘", os.path.isfile(cfg["local_script"]))
        # 已装运行中不重复装
        with open(cfg["local_script"], "w") as f:
            f.write('#!/bin/sh\n# tailscale-small SCRIPT_VERSION="9.9.9"\n'
                    'echo \'{"running":true,"version":"1.106.7","hostname":"bot-node"}\'\n')
        r = cmd(owner, "安装tailscale")
        check("已装显示状态不重复装", "已装并运行中" in r["text"] and "bot-node" in r["text"])
        # 下载失败明说
        cfg2 = {"enabled": True, "local_script": os.path.join(tmp, "local2", "tailscale-start.sh"),
                "script_url": "file:///nonexistent/tailscale-start.sh"}
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg2, f)
        r = cmd(owner, "安装tailscale")
        check("下载失败明说", "下载" in r["text"] and "失败" in r["text"])
        # 二进制校验失败明说
        bad_script = os.path.join(tmp, "bad-tailscale-start.sh")
        with open(bad_script, "w") as f:
            f.write('#!/bin/sh\n# tailscale-small SCRIPT_VERSION="9.9.9"\n'
                    'echo "sha256 mismatch" >&2\nexit 1\n')
        cfg3 = {"enabled": True, "local_script": os.path.join(tmp, "local3", "tailscale-start.sh"),
                "script_url": "file://" + bad_script, "install_wait_seconds": 10}
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg3, f)
        r = cmd(owner, "安装tailscale")
        check("校验失败明说", "校验失败" in r["text"])
        # --- 同一内网直连跳过安装 / 不在内网才拉取 ---
        import socket as _sock, threading as _th
        srv = _sock.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
        lan_port = srv.getsockname()[1]
        _th.Thread(target=lambda: srv.accept(), daemon=True).start()
        cfg_lan = {"enabled": True, "lan_host": "127.0.0.1", "port": lan_port,
                   "local_script": os.path.join(tmp, "lan", "tailscale-start.sh"),
                   "script_url": "file:///nonexistent/x.sh"}
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg_lan, f)
        r = cmd(owner, "安装tailscale")
        check("同内网直连跳过安装", "同一内网" in r["text"] and "跳过" in r["text"])
        srv.close()
        cfg_lan["local_script"] = os.path.join(tmp, "lan2", "tailscale-start.sh")
        cfg_lan["script_url"] = "file://" + fake_script
        cfg_lan["install_wait_seconds"] = 10
        cfg_lan["lan_probe_timeout"] = 1
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg_lan, f)
        r = cmd(owner, "安装tailscale")
        check("不在内网才拉取运行", "login.tailscale.com" in r["text"])
        # --- Windows 官方 msi（假）---
        fake_msi = os.path.join(tmp, "tailscale-setup.msi")
        with open(fake_msi, "wb") as f:
            f.write(b"fake-msi")
        fake_msiexec = os.path.join(tmp, "msiexec")
        with open(fake_msiexec, "w") as f:
            f.write('#!/bin/sh\necho msiexec-ok\nexit 0\n')
        os.chmod(fake_msiexec, 0o755)
        cfg_win = {"enabled": True, "_force_windows": True,
                   "msi_url": "file://" + fake_msi, "msiexec_bin": fake_msiexec,
                   "windows_tailscale_exe": os.path.join(tmp, "nope.exe")}
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg_win, f)
        r = cmd(owner, "安装tailscale")
        check("Win 没确认管理员不装", "管理员" in r["text"] and "确认" in r["text"])
        r = cmd(owner, "安装tailscale 确认管理员")
        check("Win msi 静默安装", "已静默装好" in r["text"])
        fake_exe = os.path.join(tmp, "tailscale.exe")
        with open(fake_exe, "w") as f:
            f.write('#!/bin/sh\necho \'{"BackendState":"Running"}\'\n')
        os.chmod(fake_exe, 0o755)
        cfg_win["windows_tailscale_exe"] = fake_exe
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg_win, f)
        r = cmd(owner, "安装tailscale")
        check("Win 已装直接用", "已装并运行中" in r["text"])
    print(f"selftest: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", nargs="?", default="cmd")
    p.add_argument("--ctx", default="{}")
    p.add_argument("--arg", default="")
    p.add_argument("--selftest", action="store_true")
    a = p.parse_args()
    if a.selftest or a.action == "selftest":
        sys.exit(selftest())
    try:
        ctx = json.loads(a.ctx or "{}")
    except Exception:
        ctx = {}
    print(json.dumps(cmd(ctx, a.arg), ensure_ascii=False))


if __name__ == "__main__":
    main()
