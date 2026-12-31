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
没填/没 enabled：专属菜单不显示路由器行；主人私信发
/路由器 一键启用，自动探测现有 Tailscale 节点、SSH 配置与密钥，
试通后自动写配置（0600）。缺公钥授权时自动生成专用密钥并回公钥
与添加引导，不让用户手填 json/敲 keygen。撤销发 /路由器 停用。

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

SETUP_GUIDE = """路由器菜单还没启用（默认关）。
发 /路由器 一键启用：自动探测现有 Tailscale（本机/路由器节点）、
现有 SSH 配置与密钥，试通后自动写好配置，不用手填 json。
缺公钥授权时会生成专用密钥并把公钥发你；也可发 /路由器 设置密码 密码 用密码兜底（经私信有留聊天记录风险，用完可删）。按提示加到路由器后
再发一次 /路由器 一键启用 就行。"""


def load_config(path=None):
    try:
        with open(path or CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def _password_path():
    return os.environ.get("ROUTER_MENU_PASSWORD_FILE") or os.path.join(DATA_DIR, "router-password.txt")

def _load_password():
    try:
        return open(_password_path(), encoding="utf-8").read().rstrip("\n")
    except Exception:
        return ""

def set_password(pw):
    pw = str(pw or "")
    if len(pw) < 1 or len(pw) > 128 or "\n" in pw or "\r" in pw:
        return {"ok": True, "text": "密码格式不对（1-128 位、不要换行）。"}
    os.makedirs(os.path.dirname(os.path.abspath(_password_path())), exist_ok=True)
    fd = os.open(_password_path(), os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(pw + "\n")
    try: os.chmod(_password_path(), 0o600)
    except Exception: pass
    cfg = load_config(); cfg["password_auth"] = True
    if cfg.get("enabled"):
        _write_config(cfg)
    return {"ok": True, "text": ("路由器 SSH 密码已存本地（0600，不回显、不入仓），密钥优先、密码兜底。\n"
            "提醒：密码经私信发送会经过聊天平台、可能留在聊天记录里；用完发 /路由器 删除密码 就能删掉改回只用密钥。\n"
            "还没启用的话发 /路由器 一键启用，会自动用密码试连。")}

def delete_password():
    try: os.remove(_password_path())
    except FileNotFoundError: pass
    cfg = load_config()
    if "password_auth" in cfg:
        cfg.pop("password_auth", None); _write_config(cfg)
    return {"ok": True, "text": "路由器 SSH 密码已删，改回只用密钥。"}

def password_status():
    return {"ok": True, "text": ("已设置 SSH 密码（本地 0600，密钥优先、密码兜底；删除发 /路由器 删除密码）。"
            if _load_password() else
            "没设置 SSH 密码。设置发 /路由器 设置密码 你的密码（经私信发送有留在聊天记录的风险，用完可删）。")}

def enabled(cfg=None):
    cfg = load_config() if cfg is None else cfg
    return bool(cfg.get("enabled"))


def configured(cfg=None):
    """SSH 动作就绪：enabled 且 host/user/identity_file 齐。"""
    cfg = load_config() if cfg is None else cfg
    return bool(cfg.get("enabled") and cfg.get("host") and cfg.get("user")
                and (cfg.get("identity_file") or cfg.get("password_auth")))


def menu_line(cfg=None):
    """专属菜单行：没配置返回空串（不显示）。"""
    if not enabled(cfg):
        return ""
    return "/路由器　总览/状态/设备/网络/软件包/代理/兑换/通知/终端/配置 + Tailscale 连接"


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
        if ip in ipaddress.ip_network("100.64.0.0/10"):
            return False  # tailnet CGNAT 不是局域网
        return ip.is_private and not ip.is_loopback or ip.is_loopback
    except Exception:
        return False

def _is_tailnet_ip(host):
    try:
        return ipaddress.ip_address(str(host)) in ipaddress.ip_network("100.64.0.0/10")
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


_SOCKS_HELPER = """#!/usr/bin/env python3
# SOCKS5 ProxyCommand helper (Bot 自带, 给 ssh 经 userspace Tailscale 连 tailnet)
import socket, struct, sys
proxy_host, proxy_port, host, port = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
s = socket.create_connection((proxy_host, proxy_port), timeout=15)
s.sendall(b"\x05\x01\x00")
assert s.recv(2) == b"\x05\x00"
try:
    addr = socket.inet_aton(host); req = b"\x05\x01\x00\x01" + addr
except Exception:
    h = host.encode(); req = b"\x05\x01\x00\x03" + bytes([len(h)]) + h
s.sendall(req + struct.pack(">H", port))
head = s.recv(4)
assert head[1] == 0, head
atyp = head[3]
if atyp == 1: s.recv(4)
elif atyp == 3: s.recv(s.recv(1)[0])
elif atyp == 4: s.recv(16)
s.recv(2)
import threading
def pump(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d: break
            b.sendall(d)
    except Exception: pass
    try: b.shutdown(socket.SHUT_WR)
    except Exception: pass
t = threading.Thread(target=pump, args=(s, sys.stdout.buffer.raw if hasattr(sys.stdout.buffer, "raw") else sys.stdout.buffer), daemon=True)
t.start()
pump(sys.stdin.buffer.raw if hasattr(sys.stdin.buffer, "raw") else sys.stdin.buffer, s)
"""


def _socks5(cfg):
    """userspace Tailscale 的 socks5 地址：cfg 显式填，或 Win 精简版已装标记。"""
    if os.environ.get("ROUTER_MENU_NO_PROXY"):
        return ""
    if cfg.get("socks5"):
        return str(cfg["socks5"])
    marker = os.path.join(DATA_DIR, "tailscale-win", "userspace.json")
    if not os.path.isfile(marker):
        marker = os.path.join(DATA_DIR, "tailscale-mac", "userspace.json")
    if os.path.isfile(marker):
        try:
            return str(json.load(open(marker, encoding="utf-8")).get("socks5") or "127.0.0.1:1055")
        except Exception:
            return "127.0.0.1:1055"
    return ""


def _ssh_argv(cfg, remote):
    identity = os.path.expanduser(str(cfg["identity_file"]))
    argv = [os.environ.get("ROUTER_MENU_SSH_BIN") or "ssh",
            "-i", identity, "-p", str(int(cfg.get("port") or 22)),
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "HostKeyAlgorithms=+ssh-rsa",
            "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa"]
    direct, lan_host, _ = lan_direct(cfg)
    host = lan_host if direct else str(cfg.get("host", ""))
    if cfg.get("proxy_command") and not direct:
        argv += ["-o", "ProxyCommand=" + str(cfg["proxy_command"])]
        argv += [f"{cfg['user']}@{host}", remote]
        return argv
    socks = _socks5(cfg)
    if socks and not direct and ":" in socks:
        sh, sp = socks.rsplit(":", 1)
        helper = os.path.join(DATA_DIR, "socks5_proxy.py")
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            if not os.path.isfile(helper):
                with open(helper, "w", encoding="utf-8") as f:
                    f.write(_SOCKS_HELPER)
        except Exception:
            pass
        argv += ["-o", f'ProxyCommand="{sys.executable}" "{helper}" {sh} {sp} %h %p']
    argv += [f"{cfg['user']}@{host}", remote]
    return argv



def _find_ssh_client(cfg):
    """探测 SSH 客户端：env 指定 > ssh > dbclient > paramiko > 无。
    Docker 容器常没 ssh，不假设有。"""
    env_bin = os.environ.get("ROUTER_MENU_SSH_BIN")
    if env_bin:
        return ("ssh", env_bin)
    for name in ("ssh", "dbclient"):
        path = shutil.which(name)
        if path:
            return (name, path)
    try:
        import paramiko  # noqa
        return ("paramiko", "")
    except Exception:
        pass
    # Bot 目录按需装的 paramiko
    deps = os.path.join(DATA_DIR, "pydeps")
    if os.path.isdir(os.path.join(deps, "paramiko")):
        if deps not in sys.path:
            sys.path.insert(0, deps)
        try:
            import paramiko  # noqa
            return ("paramiko", "")
        except Exception:
            pass
    return ("", "")


def _install_paramiko(cfg):
    """按需 pip 装 paramiko 到 Bot 目录 data/pydeps（不装系统）。"""
    deps = os.path.join(DATA_DIR, "pydeps")
    os.makedirs(deps, exist_ok=True)
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                            "--target", deps, "paramiko"],
                           capture_output=True, text=True, timeout=180)
    except Exception as e:
        return False, f"pip 装 paramiko 没跑起来：{e}"
    if r.returncode != 0:
        return False, ("pip 装 paramiko 失败（容器可能没 pip/没网）。"
                       "镜像里加 openssh-client，或手动 pip install paramiko。")
    if deps not in sys.path:
        sys.path.insert(0, deps)
    return True, ""


def _paramiko_exec(cfg, remote, timeout, use_password=False):
    import paramiko
    direct, lan_host, _ = lan_direct(cfg)
    host = lan_host if direct else str(cfg.get("host", ""))
    identity = os.path.expanduser(str(cfg.get("identity_file") or ""))
    pkey = None
    for cls in (() if use_password or not identity else (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey)):
        try:
            pkey = cls.from_private_key_file(identity)
            break
        except Exception:
            continue
    sock = None
    if cfg.get("proxy_command") and not direct:
        argv += ["-o", "ProxyCommand=" + str(cfg["proxy_command"])]
        argv += [f"{cfg['user']}@{host}", remote]
        return argv
    socks = _socks5(cfg)
    if socks and not direct and ":" in socks:
        sh, sp = socks.rsplit(":", 1)
        helper = os.path.join(DATA_DIR, "socks5_proxy.py")
        os.makedirs(DATA_DIR, exist_ok=True)
        if not os.path.isfile(helper):
            with open(helper, "w", encoding="utf-8") as f:
                f.write(_SOCKS_HELPER)
        sock = paramiko.ProxyCommand(
            f'"{sys.executable}" "{helper}" {sh} {sp} {host} {int(cfg.get("port") or 22)}')
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, port=int(cfg.get("port") or 22), username=str(cfg["user"]),
                   pkey=pkey, password=(_load_password() if use_password else None),
                   sock=sock, timeout=10, banner_timeout=10,
                   auth_timeout=10, look_for_keys=False, allow_agent=False)
    _in, out, err = client.exec_command(remote, timeout=timeout)
    rc = out.channel.recv_exit_status()
    body = out.read().decode("utf-8", "replace")
    ebody = err.read().decode("utf-8", "replace")
    client.close()
    return rc, body, ebody


def _password_exec(cfg, remote, timeout, pw_override=None):
    """密码兜底：dbclient 走 DROPBEAR_PASSWORD 环境变量，否则 paramiko。
    密码不进命令行参数、不回显。"""
    pw = _load_password() if pw_override is None else pw_override
    if pw_override is None and not pw:
        return None, "没设置 SSH 密码。", ""
    dbclient = os.environ.get("ROUTER_MENU_DBCLIENT_BIN") or shutil.which("dbclient")
    direct, lan_host, _ = lan_direct(cfg)
    host = lan_host if direct else str(cfg.get("host", ""))
    if dbclient and not cfg.get("proxy_command") and not (_socks5(cfg) and not direct):
        env = dict(os.environ); env["DROPBEAR_PASSWORD"] = pw
        try:
            r = subprocess.run([dbclient, "-p", str(int(cfg.get("port") or 22)), "-y",
                                f"{cfg['user']}@{host}", remote],
                               capture_output=True, text=True, timeout=timeout, env=env)
            return r.returncode, r.stdout or "", r.stderr or ""
        except Exception as e:
            return None, f"dbclient 密码连接失败：{e}", ""
    ok, msg = _install_paramiko(cfg) if _find_ssh_client(cfg)[0] != "paramiko" else (True, "")
    if not ok:
        return None, "密码连接需要 paramiko 或 dbclient。" + msg, ""
    try:
        return _paramiko_exec(cfg, remote, timeout, use_password=True)
    except Exception as e:
        return None, f"paramiko 密码连接失败：{e}", ""

def _ssh_exec(cfg, remote, timeout):
    """统一 SSH 执行：ssh/dbclient 子进程，或 paramiko 纯 Python。
    返回 (rc, stdout, stderr)；rc=None 时 stdout 是给用户的说明。"""
    kind, path = _find_ssh_client(cfg)
    if not kind:
        ok, msg = _install_paramiko(cfg)
        if not ok:
            return None, ("本机/容器没有 ssh 客户端（Docker 里常见）。"
                          + msg), ""
        kind = "paramiko"
    if kind == "paramiko":
        if not cfg.get("identity_file") and _load_password():
            return _password_exec(cfg, remote, timeout)
        try:
            return _paramiko_exec(cfg, remote, timeout)
        except Exception as e:
            if _load_password() and re.search(r"auth|permission", str(e), re.I):
                return _password_exec(cfg, remote, timeout)
            return None, f"paramiko SSH 连接失败：{e}（tailnet/公钥/路由器在线先确认）", ""
    if kind == "dbclient":
        direct, lan_host, _ = lan_direct(cfg)
        host = lan_host if direct else str(cfg.get("host", ""))
        if _socks5(cfg) and not direct:
            # dbclient 不支持 ProxyCommand，走 paramiko 经 socks
            ok, msg = _install_paramiko(cfg) if _find_ssh_client(cfg)[0] != "paramiko" else (True, "")
            if ok:
                try:
                    return _paramiko_exec(cfg, remote, timeout)
                except Exception as e:
                    return None, f"paramiko SSH 连接失败：{e}", ""
            return None, "只有 dbclient 且要经 socks5 连 tailnet，它不支持 ProxyCommand。" + msg, ""
        argv = [path, "-i", os.path.expanduser(str(cfg["identity_file"])),
                "-p", str(int(cfg.get("port") or 22)), "-y",
                f"{cfg['user']}@{host}", remote]
    else:
        argv = _ssh_argv(cfg, remote)
        argv[0] = path
    if not cfg.get("identity_file") and _load_password():
        return _password_exec(cfg, remote, timeout)
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        out, err = r.stdout or "", r.stderr or ""
        # 密钥优先：只有明确认证失败才密码兜底，避免远程命令重复执行
        if r.returncode != 0 and _load_password() and re.search(
                r"Permission denied|Authentication failed|auth.*fail", out + err, re.I):
            return _password_exec(cfg, remote, timeout)
        return r.returncode, out, err
    except subprocess.TimeoutExpired:
        return None, "路由器 SSH 超时（tailnet 通不通、路由器在不在线先确认）。", ""
    except FileNotFoundError:
        return None, "SSH 客户端不见了，装 openssh-client 或 paramiko 后再试。", ""



def run_action(action, cfg=None, ssh_bin=None):
    cfg = load_config() if cfg is None else cfg
    err = _validate(cfg)
    if err:
        return {"ok": True, "text": err}
    script = str(cfg.get("script") or "/data/tailscale-start.sh")
    remote = f"{script} {action}"  # action 只来自固定表，不拼用户输入
    if ssh_bin:
        os.environ["ROUTER_MENU_SSH_BIN"] = ssh_bin
    rc, out_raw, err_raw = _ssh_exec(cfg, remote, int(cfg.get("timeout") or 30))
    if rc is None:
        return {"ok": True, "text": out_raw}
    class _R: pass
    r = _R(); r.returncode = rc
    out = out_raw.strip()
    err_out = err_raw.strip()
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
    """本机 Tailscale 状态：不只看二进制/脚本。
    判据顺序：脚本 status -> 现有 tailscale 节点 -> 进程 -> SOCKS/代理
    -> 路由器可达。任一通都算运行中，文案不自相矛盾。"""
    script = _local_script(cfg)
    if os.path.isfile(script):
        try:
            r = subprocess.run(["sh", script, "status", "--json"],
                               capture_output=True, text=True, timeout=15,
                               env=_script_env(cfg))
            d = json.loads(r.stdout.strip().splitlines()[-1])
            if d.get("running"):
                d.setdefault("source", "本机脚本"); return d
        except Exception:
            pass
    try:
        peers, self_ip = _tailscale_peers()
    except Exception:
        peers, self_ip = [], ""
    if peers or self_ip:
        return {"running": True, "version": "", "hostname": self_ip or "",
                "source": "现有 Tailscale 节点", "peers": len(peers)}
    for pat in ("tailscaled", "tailscale-small"):
        try:
            r = subprocess.run(["pgrep", "-f", pat], capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                return {"running": True, "source": "Tailscale 进程"}
        except Exception:
            pass
    socks = _socks5(cfg)
    if socks and ":" in socks:
        sh, sp = socks.rsplit(":", 1)
        if _tcp_reachable(sh, int(sp), timeout=2):
            return {"running": True, "source": "Tailscale SOCKS5"}
    if cfg.get("proxy_command"):
        return {"running": True, "source": "现有 Tailscale 代理通道"}
    host = str(cfg.get("host") or "")
    if host and _is_tailnet_ip(host) and _tcp_reachable(host, int(cfg.get("port") or 22), timeout=2):
        return {"running": True, "source": "路由器 tailnet 可达"}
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


def _win_arch():
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "amd64"


def _win_dir(cfg):
    return os.path.expanduser(str(cfg.get("windows_tailscale_dir")
                                  or os.path.join(DATA_DIR, "tailscale-win")))


def _win_start_userspace(cfg, exe_dir):
    """userspace-networking + socks5 跑 tailscaled（无 TUN、无服务、无管理员）。
    state 存 Bot 目录；SSH 经 socks5 连路由器 tailnet 地址。
    限制：没有 TUN 网卡，本机其他程序不能直连 tailnet，只有走 socks5
    代理的（咱的 SSH）能通；exit node/子网路由这类 TUN 功能用不了。"""
    tailscaled = os.path.join(exe_dir, "tailscaled.exe")
    tailscale = os.path.join(exe_dir, "tailscale.exe")
    socks = str(cfg.get("socks5") or "127.0.0.1:1055")
    state_dir = os.path.join(DATA_DIR, "tailscale-state")
    os.makedirs(state_dir, exist_ok=True)
    os.makedirs(exe_dir, exist_ok=True)
    with open(os.path.join(exe_dir, "userspace.json"), "w", encoding="utf-8") as f:
        json.dump({"socks5": socks, "mode": "userspace-networking"}, f)
    log_path = os.path.join(DATA_DIR, "tailscale-win.log")
    with open(log_path, "ab") as logf:
        subprocess.Popen([tailscaled, "--tun=userspace-networking",
                          f"--socks5-server={socks}",
                          f"--state={os.path.join(state_dir, 'tailscaled.state')}"],
                         stdout=logf, stderr=subprocess.STDOUT,
                         start_new_session=True)
    time.sleep(2)
    auth = ""
    if os.path.isfile(tailscale):
        try:
            r = subprocess.run([tailscale, "up", f"--hostname={cfg.get('hostname') or 'ruinyan-bot'}"],
                               capture_output=True, text=True, timeout=25)
            m = _AUTH_URL_RE.search((r.stdout or "") + (r.stderr or ""))
            auth = m.group(0) if m else ""
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            m = _AUTH_URL_RE.search(out)
            auth = m.group(0) if m else ""
        except Exception:
            pass
    note = ("Windows 精简版已用 userspace-networking + socks5 "
            f"({socks}) 启动，state 存 Bot 目录，不装服务、不要管理员。"
            "无 TUN 限制：本机其他程序不能直连 tailnet，只有走 socks5 的 SSH 能通，"
            "exit node/子网路由用不了。")
    if auth:
        return {"ok": True, "text": note + f"\n等你授权加入 tailnet：\n{auth}\n批准后发 /路由器 连接。"}
    return {"ok": True, "text": note + "\n没拿到登录链接（可能已登录），发 /路由器 连接 试连路由器。"}


def install_windows(cfg, confirm_admin=False):
    """Windows：默认不装 msi、不要 UAC/管理员。
    优先自编精简版 tailscale-small.exe（cfg windows_slim_url，amd64/arm64）；
    没有就下官方 MSI 用 msiexec /a 静默解压（管理映像，不安装）取
    tailscale.exe/tailscaled.exe 到 Bot 目录，userspace+socks5 运行。
    只有 cfg windows_install_mode=msi 才走系统安装（须确认管理员）。"""
    exe = _windows_tailscale_exe(cfg)
    if exe and not cfg.get("_force_windows_slim"):
        try:
            r = subprocess.run([exe, "status", "--json"], capture_output=True,
                               text=True, timeout=15)
            state = json.loads(r.stdout or "{}").get("BackendState", "")
        except Exception:
            state = ""
        if state == "Running":
            return {"ok": True, "text": "本机 Tailscale 已装并运行中（Windows 官方版），不重复装。"}
    win_dir = _win_dir(cfg)
    if os.path.isfile(os.path.join(win_dir, "tailscaled.exe")):
        return _win_start_userspace(cfg, win_dir)
    os.makedirs(win_dir, exist_ok=True)
    # 1) 自编精简版
    slim_url = cfg.get("windows_slim_url")
    if slim_url is None:
        slim_url = ("https://github.com/KudouShinnyan/router-tailscale/"
                    "releases/latest/download/tailscale-small-windows-{arch}.exe")
    slim_url = str(slim_url or "")
    if slim_url:
        url = slim_url.replace("{arch}", _win_arch())
        try:
            with urllib.request.urlopen(url, timeout=120) as resp:
                data = resp.read(200 * 1024 * 1024)
        except Exception:
            slim_url = ""  # 精简版还没出包/下载失败: 回退官方 MSI 解压
            url = ""
        if url:
            want = str(cfg.get("windows_slim_sha256") or "")
            if not want:
                try:
                    with urllib.request.urlopen(url + ".sha256", timeout=30) as resp:
                        want = resp.read().decode().split()[0]
                except Exception:
                    want = ""
            if want:
                import hashlib
                if hashlib.sha256(data).hexdigest() != want.lower():
                    return {"ok": True, "text": "精简版 sha256 校验失败，不安装。"}
            # 精简版单文件双用：同一 exe 按 argv0 分 tailscale/tailscaled
            for name in ("tailscale.exe", "tailscaled.exe"):
                with open(os.path.join(win_dir, name), "wb") as f:
                    f.write(data)
                try: os.chmod(os.path.join(win_dir, name), 0o755)
                except Exception: pass
            return _win_start_userspace(cfg, win_dir)
    # 2) 官方 MSI 解压取 exe（msiexec /a，不安装不要管理员）
    if str(cfg.get("windows_install_mode") or "") == "msi" and not confirm_admin:
        return {"ok": True, "text": (
            "配置选了系统安装 msi，需要管理员。确认后发 /路由器 Tailscale启动 确认管理员；"
            "不想弹 UAC 就删掉 windows_install_mode，默认解压精简跑。")}
    url = str(cfg.get("msi_url") or DEFAULT_MSI_URL)
    os.makedirs(DATA_DIR, exist_ok=True)
    msi = os.path.join(DATA_DIR, "tailscale-setup.msi")
    try:
        with urllib.request.urlopen(url, timeout=120) as resp:
            data = resp.read(200 * 1024 * 1024)
    except Exception as e:
        return {"ok": True, "text": f"下载官方 msi 失败（{url}）：{e}。没装上。"}
    want = str(cfg.get("msi_sha256") or "")
    if want:
        import hashlib
        if hashlib.sha256(data).hexdigest() != want.lower():
            return {"ok": True, "text": "msi sha256 校验失败，不解压。"}
    with open(msi, "wb") as f:
        f.write(data)
    extract_dir = os.path.join(DATA_DIR, "tailscale-msi-extract")
    msiexec = str(cfg.get("msiexec_bin") or "msiexec")
    if str(cfg.get("windows_install_mode") or "") == "msi":
        argv = [msiexec, "/i", msi, "/quiet", "/norestart"]
    else:
        argv = [msiexec, "/a", msi, "/qn", f"TARGETDIR={extract_dir}"]
    try:
        r = subprocess.run(argv, capture_output=True, text=True,
                           timeout=int(cfg.get("install_wait_seconds") or 300))
    except Exception as e:
        return {"ok": True, "text": f"msiexec 没跑起来：{e}。"}
    if r.returncode != 0:
        return {"ok": True, "text": f"msiexec 失败（退出码 {r.returncode}），没装上。"}
    if str(cfg.get("windows_install_mode") or "") == "msi":
        return {"ok": True, "text": "Tailscale msi 已静默装好。发 /路由器 Tailscale启动 登录授权。"}
    found = {}
    for dirpath, _dirs, files in os.walk(extract_dir):
        for fn in files:
            if fn.lower() in ("tailscale.exe", "tailscaled.exe"):
                found[fn.lower()] = os.path.join(dirpath, fn)
    if "tailscaled.exe" not in found:
        return {"ok": True, "text": "MSI 解压完没找到 tailscaled.exe，没装上（官方包结构可能变了）。"}
    import shutil as _sh
    for name, src in found.items():
        _sh.copyfile(src, os.path.join(win_dir, name))
        try:
            os.chmod(os.path.join(win_dir, name), 0o755)
        except Exception:
            pass
    return _win_start_userspace(cfg, win_dir)

def install_darwin(cfg):
    """macOS：拉精简版 tailscale-small-darwin-<arch> 到 Bot 目录，
    userspace-networking + socks5 运行，state 存 Bot 目录，不要管理员。
    无 TUN 限制同 Windows：只有走 socks5 的 SSH 能通。"""
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "amd64"
    mac_dir = os.path.expanduser(str(cfg.get("darwin_tailscale_dir")
                                     or os.path.join(DATA_DIR, "tailscale-mac")))
    exe = os.path.join(mac_dir, "tailscale-small")
    if not os.path.isfile(exe):
        url = str(cfg.get("darwin_slim_url") or
                  "https://github.com/KudouShinnyan/router-tailscale/"
                  "releases/latest/download/tailscale-small-darwin-{arch}").replace("{arch}", arch)
        try:
            with urllib.request.urlopen(url, timeout=120) as resp:
                data = resp.read(200 * 1024 * 1024)
        except Exception as e:
            return {"ok": True, "text": f"下载 macOS 精简版失败（{url}）：{e}。没装上。"}
        want = str(cfg.get("darwin_slim_sha256") or "")
        if not want:
            try:
                with urllib.request.urlopen(url + ".sha256", timeout=30) as resp:
                    want = resp.read().decode().split()[0]
            except Exception:
                want = ""
        if want:
            import hashlib
            if hashlib.sha256(data).hexdigest() != want.lower():
                return {"ok": True, "text": "macOS 精简版 sha256 校验失败，不安装。"}
        os.makedirs(mac_dir, exist_ok=True)
        with open(exe, "wb") as f:
            f.write(data)
        os.chmod(exe, 0o755)
    # 二合一按文件名切换：软链接 tailscale=命令
    cli = os.path.join(mac_dir, "tailscale")
    try:
        if not os.path.exists(cli):
            os.symlink(exe, cli)
    except Exception:
        cli = exe
    socks = str(cfg.get("socks5") or "127.0.0.1:1055")
    state_dir = os.path.join(DATA_DIR, "tailscale-state")
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(mac_dir, "userspace.json"), "w", encoding="utf-8") as f:
        json.dump({"socks5": socks, "mode": "userspace-networking"}, f)
    # socks 标记也放 win 目录同名位置供 _socks5 读取（统一标记）
    log_path = os.path.join(DATA_DIR, "tailscale-mac.log")
    with open(log_path, "ab") as logf:
        subprocess.Popen([exe, "--tun=userspace-networking",
                          f"--socks5-server={socks}",
                          f"--state={os.path.join(state_dir, 'tailscaled.state')}"],
                         stdout=logf, stderr=subprocess.STDOUT,
                         start_new_session=True)
    time.sleep(2)
    auth = ""
    try:
        r = subprocess.run([cli, "up", f"--hostname={cfg.get('hostname') or 'ruinyan-bot'}"],
                           capture_output=True, text=True, timeout=25)
        m = _AUTH_URL_RE.search((r.stdout or "") + (r.stderr or ""))
        auth = m.group(0) if m else ""
    except Exception:
        pass
    note = (f"macOS 精简版已用 userspace-networking + socks5 ({socks}) 启动，"
            "state 存 Bot 目录，不要管理员。无 TUN 限制：只有走 socks5 的 SSH 能通。")
    if auth:
        return {"ok": True, "text": note + f"\n等你授权加入 tailnet：\n{auth}\n批准后发 /路由器 连接。"}
    return {"ok": True, "text": note + "\n没拿到登录链接（可能已登录），发 /路由器 连接 试连。"}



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
    if platform.system() == "Darwin" or cfg.get("_force_darwin"):
        return install_darwin(cfg)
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


# ===== 路由器联动菜单全套（2026-12-31）=====
# 固定动作白名单：子命令 -> 路由器上固定脚本/命令模板。用户参数只进
# 校验过的占位（名字/包名/IP/MAC/路径正则），不拼自由命令。
# 路由器根目录 cfg router_root（默认 /data/ruinyan-router）。
_CAT_ALIASES = {
    "总览": "overview", "總覽": "overview", "overview": "overview", "概要": "overview",
    "状态": "status", "狀態": "status", "status": "status", "状態": "status",
    "设备": "devices", "設備": "devices", "devices": "devices", "デバイス": "devices",
    "网络": "network", "網路": "network", "network": "network", "ネットワーク": "network",
    "软件包": "packages", "軟體包": "packages", "packages": "packages", "パッケージ": "packages",
    "代理": "proxy", "proxy": "proxy", "プロキシ": "proxy",
    "兑换": "redeem", "兌換": "redeem", "redeem": "redeem", "交換": "redeem",
    "通知": "notify", "notify": "notify", "通知設定": "notify",
    "终端": "terminal", "終端": "terminal", "terminal": "terminal", "ターミナル": "terminal",
    "配置": "config", "config": "config", "設定": "config",
    "连接": "connect", "連接": "connect", "connect": "connect", "接続": "connect",
    "自启": "autostart", "自啟": "autostart", "autostart": "autostart", "自動起動": "autostart",
    "任务": "tasks", "任務": "tasks", "tasks": "tasks", "タスク": "tasks",
    "快捷命令": "shortcuts", "shortcuts": "shortcuts", "ショートカット": "shortcuts",
    "文件": "files", "檔案": "files", "files": "files", "ファイル": "files",
    "日志": "logs", "日誌": "logs", "logs": "logs", "ログ": "logs",
    "连接查看": "connections", "連接查看": "connections", "connections": "connections", "接続一覧": "connections",
    "定时": "cron", "定時": "cron", "cron": "cron", "スケジュール": "cron",
    "存储": "storage", "存儲": "storage", "storage": "storage", "ストレージ": "storage",
}
_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-\u4e00-\u9fff]{1,64}$")
_PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+_.\-]{0,63}$")
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
_PATH_RE = re.compile(r"^/[A-Za-z0-9_./\-]{0,200}$")


def _root(cfg):
    r = str(cfg.get("router_root") or "/data/ruinyan-router")
    return r if _PATH_RE.match(r) else "/data/ruinyan-router"


def _tool(cfg, name, args=""):
    return f"sh {_root(cfg)}/tools/{name}/{name}.sh {args}".strip()


def _tool_checked(cfg, name, args, label, timeout=120):
    path = f"{_root(cfg)}/tools/{name}/{name}.sh"
    remote = (f"if [ -f {path} ]; then sh {path} {args}; "
              f"else echo '{label}还没装/路由器端未就绪，先更新 RuiNyanRouter。'; fi")
    return run_remote(remote, label, cfg, timeout=timeout)


def run_remote(remote, label, cfg=None, timeout=None):
    cfg = load_config() if cfg is None else cfg
    err = _validate(cfg)
    if err:
        return {"ok": True, "text": err}
    rc, out_raw, err_raw = _ssh_exec(cfg, remote, int(timeout or cfg.get("timeout") or 60))
    if rc is None:
        return {"ok": True, "text": out_raw}
    class _R: pass
    r = _R(); r.returncode = rc
    body = out_raw.strip() or err_raw.strip() or "（无输出）"
    if len(body) > 3000:
        body = body[:3000] + "\n…（太长截断）"
    head = label + ("" if r.returncode == 0 else f"（退出码 {r.returncode}）")
    return {"ok": True, "text": f"{head}：\n{body}"}


def _need_confirm(what, example):
    return {"ok": True, "text": f"「{what}」会动路由器，确认执行发 {example} 确认。"}


def _term_state_path():
    return os.path.join(DATA_DIR, "router-terminal.json")


def _term_cwd():
    try:
        return json.load(open(_term_state_path(), encoding="utf-8")).get("cwd") or "/data"
    except Exception:
        return "/data"


def _set_term_cwd(cwd):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(_term_state_path(), "w", encoding="utf-8") as f:
            json.dump({"cwd": cwd}, f)
    except Exception:
        pass


UDP_RELAY_HELP = """Discord 语音 UDP 中继（udp-relay，不限路由器）
Discord 语音走 UDP。Bot 机器 UDP 出网被禁时，语音包改经 TCP
连到中继端的 udp-relay，由中继端代发 UDP 到 Discord 语音
服务器，回包原路返回；文字聊天不受影响，不用中继。
中继端不限路由器：Windows/macOS/Linux/NAS/小主机任一台
UDP 通畅、Bot 能 TCP 够到的机器都能跑 udp-relay（Extras
自研包有各平台版）；路由器只是常见一端，RuiNyanRouter 网页
「网络」页 UDP 中继卡（或软件包装 udp-relay）是现成入口，
启用后监听只绑回环/局域网/tailnet，默认端口 1056，token
鉴权只存中继端 600 不回显，已有语音中继部署会被卡片认领
不打断。固定目标保持 off（每连接指定，语音模式）。
Bot 端配置入口：Discord 侧车 data/voice_channel.json 顶层加
"udp_relay": {"host": "<中继端tailnet或局域网地址>", "port": 1056, "token": "<与中继端同一份>"}
或环境变量 VC_UDP_RELAY=host:port + VC_UDP_RELAY_TOKEN。
token 不要发群里、不要入仓；换 token 后两边同步。
中继在 tailnet 时 Bot 经 Tailscale 通道连过去。语音频道跑在
Bot 机器上，正常 UDP 通畅时直连 Discord 不用中继；UDP 被禁
才配 udp_relay。"""

MENU_TEXT = """/路由器 子菜单（主人私信专属，固定动作，不接受自由命令）
/路由器 总览　在线/型号/运行时间/闪存RAM/网页地址
/路由器 状态　Tailscale 状态（查更新/更新 确认/持久化/重启 确认 同旧）
/路由器 设备　在线设备+已存唤醒设备；设备 唤醒 名字；设备 拉黑 MAC或IP [分钟] 确认；设备 限速 IP kbps 确认；设备 解禁 MAC或IP 确认
/路由器 网络　WiFi/访客/DDNS/端口转发/UDP中继状态；网络 UDP中继 看DC语音中继说明
/路由器 软件包　已装与更新；软件包 查更新；软件包 安装 组件名 确认；软件包 卸载 组件名 确认；软件包 opkg 搜索 关键词；软件包 opkg 兼容 包名；软件包 opkg 已装
/路由器 代理　内核/节点状态；代理 节点；代理 切节点 策略组 节点 确认；代理 测速 节点
/路由器 兑换　米哈游四款+寒霜/无尽巡查自动兑换状态（登记走邮件模板，不在这里收 cookie/玩家ID）
/路由器 通知　提醒渠道/订阅巡检/股票盯盘状态；通知 测试 确认
/路由器 终端　当前路径；终端 cd 路径；终端 ls [路径]；终端 whoami/hostname/uptime/df/free；终端 SSH客户端；终端 SSH连接 主机名 确认
/路由器 配置　只读/备份状态；配置 备份 确认；配置 恢复出厂 预览；配置 恢复出厂 确认；配置 卸载 预览；配置 卸载 确认（Tailscale 不动）
/路由器 自启　自启列表；自启 启用 确认；自启 停用 确认；自启 开 项 确认；自启 关 项 确认
/路由器 任务　进程列表；任务 搜索 词；任务 结束 PID 确认
/路由器 快捷命令　PATH/alias 状态；快捷命令 启用 确认；快捷命令 停用 确认
/路由器 文件　列表/占用；文件 列表 路径；文件 占用 路径；文件 删除 路径 确认
/路由器 日志　日志汇总；日志 搜索 词；日志 级别 error
/路由器 连接查看　当前连接/排行
/路由器 定时　定时任务列表；定时 删除 行号 确认
/路由器 存储　占用排行；存储 清理 确认
/路由器 连接　同内网直连/异地走 tailnet 判路并连通测试
/路由器 Tailscale状态　本机+路由器 Tailscale 状态
/路由器 Tailscale启动　本机没装按需拉精简版（Win 解压官方包 userspace+socks5，不要管理员/无TUN），给登录链接
/路由器 安装tailscale　同 Tailscale启动（旧名）
繁/日/英别名同义：總覽/設備/網路/軟體包/兌換/終端、概要/デバイス/ネットワーク/パッケージ/プロキシ/交換/ターミナル/設定/接続、overview/devices/network/packages/proxy/redeem/notify/terminal/config/connect/autostart/tasks/shortcuts/files/logs/connections/cron/storage。
图片版含需复制指令，底部提示：文字版发 /路由器 文字。"""


BASIC_MENU = """/路由器 子菜单（已连上，路由器还没装 RuiNyanRouter，只露基础管理）
/路由器 总览　在线/型号/运行时间/闪存RAM
/路由器 状态　Tailscale 状态
/路由器 设备　邻居表只读（装了 RuiNyanRouter 才有唤醒/拉黑/限速）
/路由器 网络　接口/路由只读
/路由器 终端　当前路径；cd/ls/whoami/hostname/uptime/df/free 白名单
/路由器 连接　同内网直连/异地 tailnet 判路
/路由器 Tailscale状态 / Tailscale启动
/路由器 安装RuiNyanRouter 确认　SSH 拉整包安装，装完回报网页地址
装好后自动露全套：软件包/代理/兑换/通知/配置。
图片版含需复制指令，底部提示：文字版发 /路由器 文字。"""

CONNECT_MENU = """/路由器 还没连上（只露连接入口）
前提：路由器已开 SSH。没开先按官方/机型方法开 SSH，再授权公钥
（/路由器 帮助 看全流程），不绕其他路装。
Tailscale 只打通网络，SSH 才执行命令。
/路由器 连接　同内网直连/异地 tailnet 判路连通
/路由器 Tailscale启动　本机没装按需拉精简版（Win/macOS userspace+socks5 不要管理员），给登录链接
/路由器 Tailscale状态　本机+路由器状态
连上并探测到 RuiNyanRouter 后露全套菜单。"""


def _write_config(cfg):
    os.makedirs(os.path.dirname(os.path.abspath(CONFIG_PATH)), exist_ok=True)
    fd=os.open(CONFIG_PATH, os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        json.dump(cfg,f,ensure_ascii=False,indent=2); f.write("\n")
    try: os.chmod(CONFIG_PATH,0o600)
    except Exception: pass

def _candidate_keys():
    home=os.path.expanduser("~"); sshdir=os.path.join(home,".ssh"); out=[]
    try: names=sorted(os.listdir(sshdir))
    except Exception: names=[]
    def rank(n):
        low=n.lower()
        return (0 if "router" in low else 1 if n in ("id_ed25519","id_rsa","id_ecdsa") else 2, n)
    for n in sorted(names,key=rank):
        path=os.path.join(sshdir,n)
        if n.endswith(".pub") or n in ("config","known_hosts","known_hosts.old","authorized_keys"): continue
        if os.path.isfile(path):
            try:
                head=open(path,encoding="utf-8",errors="ignore").read(80)
            except Exception: continue
            if "PRIVATE KEY" in head: out.append(path)
    return out[:8]

def _ssh_config_hosts():
    path=os.path.join(os.path.expanduser("~"),".ssh","config"); out=[]; cur=None
    try: lines=open(path,encoding="utf-8",errors="ignore").read().splitlines()
    except Exception: return out
    for line in lines:
        line=line.strip()
        if not line or line.startswith("#"): continue
        parts=line.split(None,1)
        if len(parts)<2: continue
        k,v=parts[0].lower(),parts[1].strip()
        if k=="host":
            if cur and cur.get("host"): out.append(cur)
            cur={"name":v.split()[0]} if "*" not in v else None
        elif cur is not None:
            if k=="hostname": cur["host"]=v
            elif k=="user": cur["user"]=v
            elif k=="port" and v.isdigit(): cur["port"]=int(v)
            elif k=="identityfile": cur["identity_file"]=os.path.expanduser(v)
            elif k=="proxycommand": cur["proxy_command"]=v
    if cur and cur.get("host"): out.append(cur)
    return [c for c in out if _HOST_RE.match(str(c.get("host","")))]

def _tailscale_peers():
    """现有 Tailscale：标准 status --json，托管包装器退文本解析。"""
    binp=os.environ.get("ROUTER_MENU_TAILSCALE_BIN") or shutil.which("tailscale")
    if not binp: return [], ""
    peers=[]; self_ip=""
    try:
        r=subprocess.run([binp,"status","--json"],capture_output=True,text=True,timeout=8)
        d=json.loads(r.stdout or "{}")
        self_ip=((d.get("Self") or {}).get("TailscaleIPs") or [""])[0]
        for peer in (d.get("Peer") or {}).values():
            ips=peer.get("TailscaleIPs") or []
            if not ips: continue
            routes=peer.get("PrimaryRoutes") or peer.get("AllowedIPs") or []
            peers.append({"host":ips[0],"name":peer.get("HostName") or peer.get("DNSName") or ips[0],
                          "online":bool(peer.get("Online",True)),"routes":routes,
                          "exit":bool(peer.get("ExitNode") or peer.get("ExitNodeOption"))})
    except Exception:
        pass
    if not peers:
        try:
            r=subprocess.run([binp,"status"],capture_output=True,text=True,timeout=8)
            cur=None
            for line in (r.stdout or "").splitlines():
                m=re.match(r"^(\S+)\s+(\d+\.\d+\.\d+\.\d+)",line)
                if m and not line.startswith(("100.",)):
                    cur={"host":m.group(2),"name":m.group(1),"online":True,"routes":[],"exit":False}
                    peers.append(cur); continue
                if cur and "routes" in line:
                    cur["routes"].append(line.strip().split()[-1])
                    if "0.0.0.0/0" in line: cur["exit"]=True
                m2=re.match(r"^(100\.\d+\.\d+\.\d+)$",line.strip())
                if m2 and not self_ip: self_ip=m2.group(1)
        except Exception:
            pass
    def rank(peer):
        name=str(peer.get("name","")).lower(); routes=peer.get("routes") or []
        score=0
        if peer.get("exit"): score-=4
        if any("/24" in str(x) or "/16" in str(x) for x in routes): score-=3
        if any(x in name for x in ("router","xiaoqiang","openwrt","miwifi","gateway")): score-=2
        if not peer.get("online",True): score+=5
        return score
    return sorted(peers,key=rank)[:6], self_ip

def _gateway_ip():
    clues=_gateway_and_mac("")
    for c in clues:
        m=re.search(r"(\d+\.\d+\.\d+\.\d+)",c)
        if m: return m.group(1)
    return ""

def _existing_proxy_command():
    if os.environ.get("ROUTER_MENU_NO_PROXY"):
        return ""
    if os.environ.get("ROUTER_MENU_PROXY_COMMAND"):
        return os.environ["ROUTER_MENU_PROXY_COMMAND"]
    for cand in (os.path.expanduser("~/workspace/router-ops/router_ssh_proxy.py"),
                 os.path.join(os.path.dirname(os.path.abspath(DATA_DIR)),"router-ops","router_ssh_proxy.py")):
        if os.path.isfile(cand) and (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")):
            return f'"{sys.executable}" "{cand}" 127.0.0.1 %p'
    return ""

def _detect_candidates():
    cands=[]; seen=set()
    def add(c):
        key=(c.get("host"),c.get("user","root"),c.get("identity_file",""),c.get("proxy_command",""))
        if c.get("host") and key not in seen:
            seen.add(key); cands.append(c)
    keys=_candidate_keys()
    for c in _ssh_config_hosts():
        base={"host":c["host"],"user":c.get("user") or "root","port":c.get("port") or 22,"source":"SSH 配置 "+c.get("name","")}
        if c.get("proxy_command"): base["proxy_command"]=c["proxy_command"]
        for k in ([c["identity_file"]] if c.get("identity_file") else keys): add({**base,"identity_file":k})
    peers,self_ip=_tailscale_peers(); proxy=_existing_proxy_command()
    for peer in peers:
        base={"host":peer["host"],"user":"root","port":22,"source":"Tailscale 节点 "+str(peer.get("name") or peer["host"])}
        if proxy: base["proxy_command"]=proxy
        for k in keys: add({**base,"identity_file":k})
    gw=_gateway_ip()
    if gw:
        for k in keys: add({"host":gw,"user":"root","port":22,"identity_file":k,"source":"局域网网关"})
    if _load_password() and not keys:
        hosts=[(p["host"],"Tailscale 节点 "+str(p.get("name") or p["host"])) for p in peers]
        if gw: hosts.append((gw,"局域网网关"))
        for h,src in hosts:
            c={"host":h,"user":"root","port":22,"identity_file":"","source":src}
            if proxy and h.startswith("100."): c["proxy_command"]=proxy
            add(c)
    return cands,peers,self_ip,keys

def _try_candidate(cand):
    cfg={"enabled":True,"host":cand["host"],"user":cand.get("user") or "root",
         "port":cand.get("port") or 22,"identity_file":cand["identity_file"],
         "script":"/data/tailscale-start.sh","timeout":10}
    if cand.get("proxy_command"): cfg["proxy_command"]=cand["proxy_command"]
    if _load_password(): cfg["password_auth"]=True
    # 无代理时先探端口，省得逐把密钥等超时
    if not cfg.get("proxy_command") and not _socks5(cfg) and not _is_tailnet_ip(cfg["host"]):
        if not _tcp_reachable(cfg["host"],cfg["port"],timeout=2): return None
    rc,out,err=_ssh_exec(cfg,"echo RUINYAN_SSH_OK",12)
    return cfg if rc==0 and "RUINYAN_SSH_OK" in out else None

def pubkey_guide(pub):
    """发公钥同时给添加步骤：小米/OpenWrt/通用 Linux 分开，公钥单独成行方便复制。"""
    return (
        "公钥单独这一行，长按/点选复制：\n"
        f"{pub}\n"
        "怎么加（按你的路由器选一种，先用现有方式登上路由器终端）：\n"
        "【小米原厂（已开 SSH）】\n"
        "mkdir -p /data/router-ssh /etc/dropbear\n"
        f"echo '{pub}' >> /data/router-ssh/authorized_keys\n"
        f"echo '{pub}' >> /etc/dropbear/authorized_keys\n"
        "chmod 600 /data/router-ssh/authorized_keys /etc/dropbear/authorized_keys\n"
        "（/data 那份重启不丢，SSH 自动恢复会带回；没装 RuiNyanRouter 也先放 /data 持久目录。）\n"
        "【OpenWrt】\n"
        "mkdir -p /etc/dropbear\n"
        f"echo '{pub}' >> /etc/dropbear/authorized_keys\n"
        "chmod 600 /etc/dropbear/authorized_keys\n"
        "（也可在 LuCI「系统→管理权→SSH 密钥」粘贴上面那行公钥保存。）\n"
        "【通用 Linux】\n"
        "mkdir -p ~/.ssh\n"
        f"echo '{pub}' >> ~/.ssh/authorized_keys\n"
        "chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys\n"
        "加完回我一句：/路由器 一键启用\n"
        "我会重新试连验证，通了就直接启用菜单，不用再填任何配置。")


def auto_enable():
    cands,peers,self_ip,keys=_detect_candidates()
    deadline=time.time()+75
    for cand in cands[:24]:
        if time.time()>deadline: break
        cfg=_try_candidate(cand)
        if cfg:
            gw=_gateway_ip()
            if gw and gw!=cfg["host"] and _tcp_reachable(gw,22,timeout=1): cfg["lan_host"]=gw
            _write_config(cfg)
            state=probe_router(cfg,force=True)
            extra={"installed":"已探测到 RuiNyanRouter，全套菜单已露。",
                   "missing":"路由器还没装 RuiNyanRouter，只露基础管理，可发 /路由器 安装RuiNyanRouter 确认。"}.get(state,"菜单已启用。")
            return {"ok":True,"text":f"已一键启用：{cand.get('source','现有配置')}，SSH 通（密钥优先、密码兜底），配置已自动写好。\n{extra}\n发 /路由器 看菜单。"}
    # 没试通：生成/复用专用密钥，给公钥引导，配置先写好待授权
    host=""
    if peers: host=peers[0]["host"]
    elif cands: host=cands[0]["host"]
    else: host=_gateway_ip()
    if not host:
        return {"ok":True,"text":"没探测到现有 Tailscale 节点，也没找到路由器地址。\n先发 /路由器 Tailscale启动 登录同一 tailnet，或确认 Bot 与路由器同内网，再发 /路由器 一键启用。"}
    sshdir=os.path.join(os.path.expanduser("~"),".ssh"); os.makedirs(sshdir,exist_ok=True)
    try: os.chmod(sshdir,0o700)
    except Exception: pass
    identity=os.path.join(sshdir,"ruinyan-router")
    if not os.path.isfile(identity+".pub"):
        keygen=shutil.which("ssh-keygen")
        if not keygen:
            return {"ok":True,"text":"探测到路由器但公钥没授权，本机又没有 ssh-keygen 生成不了密钥。装 openssh-client 后再发 /路由器 一键启用。"}
        r=subprocess.run([keygen,"-t","ed25519","-f",identity,"-N","","-C","ruinyan-router"],
                         capture_output=True,text=True,timeout=20)
        if r.returncode!=0:
            return {"ok":True,"text":"生成专用密钥失败："+(r.stderr or r.stdout or "")[:300]}
    pub=open(identity+".pub",encoding="utf-8").read().strip()
    cfg={"enabled":True,"host":host,"user":"root","port":22,"identity_file":identity,
         "script":"/data/tailscale-start.sh","timeout":30}
    proxy=_existing_proxy_command()
    if proxy and host.startswith("100."): cfg["proxy_command"]=proxy
    _write_config(cfg)
    return {"ok":True,"text":("探测到路由器，但现有密钥还没授权。已生成专用密钥并写好配置，只差把公钥加到路由器。\n"
            + pubkey_guide(pub))}

def auto_disable():
    cfg=load_config(); cfg["enabled"]=False; _write_config(cfg)
    return {"ok":True,"text":"路由器菜单已停用，专属菜单不再显示这一行。再启用发 /路由器 一键启用。"}


# 常见默认密码极小清单：仅主人私信确认后各试一次，默认不自动试，防锁防爆破
_DEFAULT_PW_TRIALS = [("root",""),("root","root"),("root","admin"),
                      ("admin","admin"),("admin",""),("root","password"),
                      ("root","123456"),("admin","123456")]

def _trial_cfg(host,user):
    cfg={"enabled":True,"host":host,"user":user,"port":22,"identity_file":"",
         "script":"/data/tailscale-start.sh","timeout":10}
    proxy=_existing_proxy_command()
    if proxy and str(host).startswith("100."): cfg["proxy_command"]=proxy
    return cfg

def trial_default_passwords(confirm=False):
    if not confirm:
        return {"ok":True,"text":("试默认密码只在你确认后跑：极小清单（root/admin/空/厂商常见共 "
                f"{len(_DEFAULT_PW_TRIALS)} 组）各试一次即停，不循环不爆破，防账号锁定。\n"
                "只对你自己的路由器用。确认执行发 /路由器 试默认密码 确认。")}
    cfg0=load_config(); hosts=[]
    if cfg0.get("host"): hosts.append(str(cfg0["host"]))
    peers=_tailscale_peers()[0]
    for peer in peers:
        if peer["host"] not in hosts: hosts.append(peer["host"])
    gw=_gateway_ip()
    if gw and gw not in hosts: hosts.append(gw)
    if not hosts:
        return {"ok":True,"text":"没探测到路由器地址，先 /路由器 Tailscale启动 登录同一 tailnet 再试。"}
    host=hosts[0]
    # 先探端口/通道，够不到就不试密码，免得白触发锁定计数
    probe=_trial_cfg(host,"root")
    if not probe.get("proxy_command") and not _is_tailnet_ip(host) and not _tcp_reachable(host,22,timeout=3):
        return {"ok":True,"text":f"路由器 {host} SSH 端口没通，没试密码。先确认路由器已开 SSH。"}
    old_pw=_load_password()
    for user,pw in _DEFAULT_PW_TRIALS:
        # 临时写密码文件供 _password_exec 读取，试完恢复/保留成功的那组
        fd=os.open(_password_path(),os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f: f.write(pw+"\n")
        try: os.chmod(_password_path(),0o600)
        except Exception: pass
        rc,out,err=_password_exec(_trial_cfg(host,user),"echo RUINYAN_SSH_OK",12,pw_override=pw)
        if rc==0 and "RUINYAN_SSH_OK" in out:
            cfg=_trial_cfg(host,user); cfg["password_auth"]=True; cfg["timeout"]=30
            _write_config(cfg)
            return {"ok":True,"text":(f"默认密码试通了（用户 {user}，密码不回显），已存本地 0600 并启用菜单。\n"
                    "强烈建议马上改掉路由器默认密码。更稳的是换密钥授权：发 /路由器 换密钥授权 确认，"
                    "会自动生成专用密钥、把公钥加到路由器、验证免密后删掉本地密码。")}
        if rc is None and "连接失败" in out and "auth" not in out.lower():
            break  # 通道问题，停试防锁
        time.sleep(1)
    # 全失败恢复原密码文件
    if old_pw:
        fd=os.open(_password_path(),os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f: f.write(old_pw+"\n")
    else:
        try: os.remove(_password_path())
        except FileNotFoundError: pass
    return {"ok":True,"text":"极小清单各试一次都没通，已停（不继续试，防锁定）。确认路由器 SSH 已开，或发 /路由器 设置密码 密码 用你自己的密码。"}

def swap_to_key(confirm=False):
    if not confirm:
        return {"ok":True,"text":"换密钥授权会生成专用密钥、经当前密码连接把公钥加到路由器、验证免密后删本地密码。确认执行发 /路由器 换密钥授权 确认。"}
    cfg=load_config()
    if not cfg.get("host"):
        return {"ok":True,"text":"还没探测到路由器，先 /路由器 一键启用 或 /路由器 试默认密码 确认。"}
    sshdir=os.path.join(os.path.expanduser("~"),".ssh"); os.makedirs(sshdir,exist_ok=True)
    identity=os.path.join(sshdir,"ruinyan-router")
    if not os.path.isfile(identity+".pub"):
        keygen=shutil.which("ssh-keygen")
        if not keygen: return {"ok":True,"text":"本机没有 ssh-keygen，生成不了密钥。"}
        r=subprocess.run([keygen,"-t","ed25519","-f",identity,"-N","","-C","ruinyan-router"],
                         capture_output=True,text=True,timeout=20)
        if r.returncode!=0: return {"ok":True,"text":"生成密钥失败："+(r.stderr or "")[:200]}
    pub=open(identity+".pub",encoding="utf-8").read().strip()
    if not re.match(r"^ssh-[A-Za-z0-9@._-]+ [A-Za-z0-9+/=]+( .*)?$",pub):
        return {"ok":True,"text":"公钥格式异常，没写入路由器。"}
    remote=("mkdir -p /etc/dropbear ~/.ssh; "
            f"grep -qxF '{pub}' /etc/dropbear/authorized_keys 2>/dev/null || echo '{pub}' >> /etc/dropbear/authorized_keys; "
            f"grep -qxF '{pub}' ~/.ssh/authorized_keys 2>/dev/null || echo '{pub}' >> ~/.ssh/authorized_keys; "
            "chmod 600 /etc/dropbear/authorized_keys ~/.ssh/authorized_keys 2>/dev/null; echo RUINYAN_KEY_ADDED")
    r=run_remote(remote,"换密钥授权",cfg,timeout=30)
    if "RUINYAN_KEY_ADDED" not in r["text"]:
        return {"ok":True,"text":"公钥没加进去（当前连接可能没通）：\n"+r["text"]}
    cfg["identity_file"]=identity; cfg["enabled"]=True; _write_config(cfg)
    # 验证免密：临时移走密码文件，确保走密钥
    pw_path=_password_path(); bak=pw_path+".bak-swap"
    moved=False
    try:
        if os.path.isfile(pw_path): os.rename(pw_path,bak); moved=True
        rc,out,err=_ssh_exec(cfg,"echo RUINYAN_SSH_OK",15)
    finally:
        if moved and os.path.isfile(bak): os.rename(bak,pw_path)
    if rc==0 and "RUINYAN_SSH_OK" in out:
        delete_password()
        return {"ok":True,"text":"已换密钥授权：公钥已加到路由器、免密验证通，本地密码已删。记得把路由器默认密码也改掉。"}
    return {"ok":True,"text":"公钥已写入但免密没验证通，本地密码先保留兜底。发 /路由器 连接 看诊断。"}


def probe_router(cfg=None, force=False):
    """连上后探测装没装 RuiNyanRouter。返回 installed|missing|unreachable。
    结果缓存 10 分钟（data/router-probe.json），force 绕过。"""
    cfg = load_config() if cfg is None else cfg
    if not configured(cfg):
        return "unreachable"
    cache = os.path.join(DATA_DIR, "router-probe.json")
    if not force:
        try:
            d = json.load(open(cache, encoding="utf-8"))
            ttl = 20 if d.get("result") == "unreachable" else 600
            if time.time() - float(d.get("ts") or 0) < ttl and d.get("host") == cfg.get("host"):
                return str(d.get("result") or "unreachable")
        except Exception:
            pass
    r = run_remote(f"test -f {_root(cfg)}/ruinyan-router.sh && echo RUINYAN_INSTALLED || echo RUINYAN_MISSING",
                   "探测", cfg, timeout=20)
    if "RUINYAN_INSTALLED" in r["text"]:
        result = "installed"
    elif "RUINYAN_MISSING" in r["text"]:
        result = "missing"
    else:
        result = "unreachable"
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "host": cfg.get("host"), "result": result}, f)
    except Exception:
        pass
    return result


def install_complete_hint(status_text):
    """与路由器脚本同一显隐判据：探测到 Tailscale 地址才显示
    tailnet 地址与外网提示；没装只给局域网/ruinyan.home。
    每地址单独一行方便复制，提示单独一行，标注内网/外网用途。"""
    def grab(key):
        m = re.search(rf"^{key}=(\S+)", status_text, re.M)
        return m.group(1) if m else ""
    lan_url = grab("lan_url") or "http://ruinyan.home:18080/"
    lan_ip = grab("lan_ip")
    port_m = re.search(r":(\d+)/?$", lan_url)
    port = port_m.group(1) if port_m else "18080"
    ts_url = grab("tailscale_url")
    has_ts = bool(ts_url) or "tailnet 地址" in status_text or "tailnet IP" in status_text
    lines = ["", "网页地址（要登录）：", "局域网域名（内网用）：", lan_url]
    if lan_ip:
        lines += ["局域网地址（内网用）：", f"http://{lan_ip}:{port}/"]
    if has_ts:
        if ts_url:
            lines += ["tailnet 地址（外网装 Tailscale 用）：", ts_url]
        lines.append("外网装对应平台 Tailscale 客户端，登同一账号后用 tailnet 地址打开；内网不用 tailnet 地址。")
        if ("subnet_route=yes" in status_text or "子网路由已生效" in status_text) and lan_ip:
            lines += ["子网路由已生效，外网经 Tailscale 用局域网地址也行：", f"http://{lan_ip}:{port}/"]
    lines.append("发 /路由器 看全套菜单。")
    return "\n".join(lines)

def install_ruinyanrouter(cfg, confirm):
    if not confirm:
        return {"ok": True, "text": "前提路由器已开 SSH 并授权公钥（没开先开 SSH，/路由器 帮助 看流程，不绕其他路）。安装 RuiNyanRouter 会 SSH 到路由器拉整包解到 "
                f"{_root(cfg)} 并启动网页（默认开、要登录）。确认执行发 /路由器 安装RuiNyanRouter 确认。"}
    root = _root(cfg)
    remote = (
        f"mkdir -p {root} && cd /tmp && "
        "(curl -fsSL -o ruinyanrouter.tar.gz https://github.com/KudouShinnyan/RuiNyanRouter/archive/refs/heads/main.tar.gz "
        "|| curl -fsSL -o ruinyanrouter.tar.gz https://gh-proxy.com/https://github.com/KudouShinnyan/RuiNyanRouter/archive/refs/heads/main.tar.gz) && "
        f"tar -xzf ruinyanrouter.tar.gz -C {root} --strip-components=1 && "
        f"sh {root}/tools/web-ui/web-ui.sh start; "
        f"echo 安装完成; sh {root}/tools/web-ui/web-ui.sh status")
    r = run_remote(remote, "安装 RuiNyanRouter", cfg, timeout=300)
    probe_router(cfg, force=True)
    r["text"] += install_complete_hint(r["text"])
    return r



def _tcp_via_socks(socks, host, port, timeout=5):
    import struct as _st
    sh, sp = socks.rsplit(":", 1)
    try:
        s = socket.create_connection((sh, int(sp)), timeout=timeout)
        s.sendall(b"\x05\x01\x00")
        if s.recv(2) != b"\x05\x00":
            return False
        try:
            addr = socket.inet_aton(host); req = b"\x05\x01\x00\x01" + addr
        except Exception:
            h = host.encode(); req = b"\x05\x01\x00\x03" + bytes([len(h)]) + h
        s.sendall(req + _st.pack(">H", int(port)))
        head = s.recv(4)
        s.close()
        return len(head) == 4 and head[1] == 0
    except Exception:
        return False


def connect_diag(cfg):
    """探测与实际 SSH 同路径：先走真实 SSH 通道（SOCKS/代理/tailnet）
    验证，SSH 通即判端口开。不直连 TCP 探 tailnet 地址误判没开 SSH。"""
    lines = []
    direct, lan_host, clues = lan_direct(cfg)
    port = int(cfg.get("port") or 22)
    host = lan_host if direct else str(cfg.get("host", ""))
    if direct:
        lines.append(f"1 网络：同内网直连 {lan_host}，不用 Tailscale。")
    elif cfg.get("proxy_command"):
        lines.append(f"1 网络：经现有 Tailscale 代理通道够路由器 {host}。")
    elif _socks5(cfg):
        lines.append(f"1 网络：经 Tailscale SOCKS5 ({_socks5(cfg)}) 够路由器 {host}。")
    else:
        lines.append(f"1 网络：异地经 tailnet 够路由器 {host or '(未填 host)'}。")
    if not configured(cfg):
        lines.append("还没连通，发 /路由器 一键启用 自动探测现有 Tailscale 与密钥。")
        return {"ok": True, "text": "\n".join(lines)}
    # 与实际 SSH 同路径验证：通了端口必然开着
    r = run_remote("echo RUINYAN_SSH_OK", "SSH 验证", cfg, timeout=20)
    if "RUINYAN_SSH_OK" in r["text"]:
        lines.append(f"2 SSH 端口：{host}:{port} 开着（实际 SSH 已通）。")
        lines.append("3 认证：通（密钥优先、密码兜底）。")
        state = probe_router(cfg, force=True)
        lines.append("RuiNyanRouter：" + {"installed": "已装，全套菜单已露。",
                                          "missing": "还没装，只露基础管理，可 /路由器 安装RuiNyanRouter 确认。",
                                          }.get(state, "探测没结果。"))
        return {"ok": True, "text": "\n".join(lines)}
    # 没通才分层：端口探测也走同路径（SOCKS 走 SOCKS，代理通道不直连误判）
    socks = _socks5(cfg)
    if direct:
        port_open = _tcp_reachable(host, port, timeout=3)
    elif socks:
        port_open = _tcp_via_socks(socks, host, port)
    elif cfg.get("proxy_command") or _is_tailnet_ip(host):
        port_open = None  # 通道不透明/普通网络够不到 tailnet，直连探会误判
    else:
        port_open = _tcp_reachable(host, port, timeout=3) if host else False
    if port_open is False:
        lines.append(f"2 SSH 端口：同路径探测 {host}:{port} 没通。路由器本身 SSH 可能没开，"
                     "先按官方/机型方法开 SSH，开好再发 /路由器 连接。")
    elif port_open is None:
        lines.append("2 SSH 通道：实际 SSH 没通（经代理/tailnet 通道探测，不直连误判端口）。"
                     "先确认路由器在线、tailnet 通，再发 /路由器 一键启用 重新探测密钥。")
    else:
        lines.append(f"2 SSH 端口：{host}:{port} 开着。")
        lines.append("3 认证：没通。发 /路由器 一键启用 重新探测，或按公钥引导添加授权；"
                     "也可用 /路由器 设置密码 密码 兜底。")
    lines.append(r["text"])
    return {"ok": True, "text": "\n".join(lines)}

def _category(cat, rest, confirm, cfg):
    """rest: 子参数列表；confirm: 是否带确认。返回结果 dict。"""
    script = str(cfg.get("script") or "/data/tailscale-start.sh")
    _probe = probe_router(cfg)
    if _probe == "unreachable":
        _probe = probe_router(cfg, force=True)
    installed = _probe == "installed"
    if cat in ("packages", "proxy", "redeem", "notify", "config", "autostart", "tasks", "shortcuts", "files", "logs", "connections", "cron", "storage") and not installed:
        return {"ok": True, "text": "路由器还没装 RuiNyanRouter，这项先不露。装：/路由器 安装RuiNyanRouter 确认，装好自动露全套。"}
    if cat == "devices" and not installed:
        if rest:
            return {"ok": True, "text": "没装 RuiNyanRouter 时设备只读；唤醒/拉黑/限速装好后才有。/路由器 安装RuiNyanRouter 确认"}
        return run_remote("ip neigh 2>/dev/null || arp -a 2>/dev/null || cat /proc/net/arp",
                          "路由器设备（只读）", cfg)
    if cat == "network" and rest and rest[0] in ("UDP中继", "udp-relay", "语音中继", "中继"):
        if not installed:
            return {"ok": True, "text": UDP_RELAY_HELP + "\n路由器还没装 RuiNyanRouter：先 /路由器 安装RuiNyanRouter 确认，装好在网页「网络」页开 UDP 中继卡。"}
        r = run_remote(_tool(cfg, "udp-relay", "status"), "路由器 UDP 中继状态", cfg)
        return {"ok": True, "text": UDP_RELAY_HELP + "\n" + r["text"]}
    if cat == "network" and not installed:
        return run_remote("ip addr 2>/dev/null | head -40; echo ---; ip route 2>/dev/null",
                          "路由器网络（只读）", cfg)
    if cat == "overview":
        remote = ("echo 主机: $(hostname); uptime; "
                  "df -h /data 2>/dev/null | tail -1; "
                  "free 2>/dev/null | head -2; "
                  f"{script} status 2>/dev/null | head -5; "
                  f"echo 网页: http://$(hostname -i 2>/dev/null | awk '{{print $1}}'):18080/")
        return run_remote(remote, "路由器总览", cfg)
    if cat == "status":
        return run_action("status", cfg)
    if cat == "devices":
        if not rest:
            return run_remote(_tool(cfg, "device-watch", "list") + "; echo ---; "
                              + _tool(cfg, "wol", "list"), "路由器设备", cfg)
        sub, args = rest[0], rest[1:]
        if sub in ("唤醒", "wake") and len(args) == 1 and _NAME_RE.match(args[0]):
            return run_remote(_tool(cfg, "wol", f"wake '{args[0]}'"), f"唤醒 {args[0]}", cfg)
        if sub in ("拉黑", "block") and args and (_MAC_RE.match(args[0]) or _is_private_ip(args[0])):
            mins = args[1] if len(args) > 1 and args[1].isdigit() else ""
            if not confirm:
                return _need_confirm("拉黑", f"/路由器 设备 拉黑 {args[0]}" + (f" {mins}" if mins else ""))
            return run_remote(_tool(cfg, "device-control", f"block {args[0]} {mins}".strip()),
                              f"拉黑 {args[0]}", cfg)
        if sub in ("解禁", "unblock") and args and (_MAC_RE.match(args[0]) or _is_private_ip(args[0])):
            if not confirm:
                return _need_confirm("解禁", f"/路由器 设备 解禁 {args[0]}")
            return run_remote(_tool(cfg, "device-control", f"unblock {args[0]}"),
                              f"解禁 {args[0]}", cfg)
        if sub in ("限速", "limit") and len(args) == 2 and _is_private_ip(args[0]) and args[1].isdigit():
            if not confirm:
                return _need_confirm("限速", f"/路由器 设备 限速 {args[0]} {args[1]}")
            return run_remote(_tool(cfg, "device-control", f"limit {args[0]} {args[1]}"),
                              f"限速 {args[0]}", cfg)
        return {"ok": True, "text": "设备子命令：唤醒 名字 / 拉黑 MAC或IP [分钟] 确认 / 解禁 MAC或IP 确认 / 限速 IP kbps 确认。"}
    if cat == "network":
        parts = [f"echo == {n}; " + _tool(cfg, n, "status")
                 for n in ("wifi-settings", "guest-ssid", "ddns", "port-forward", "udp-relay")]
        return run_remote("; ".join(parts), "路由器网络", cfg)
    if cat == "packages":
        if not rest:
            return run_remote(_tool(cfg, "extras", "list"), "软件包", cfg, timeout=120)
        sub, args = rest[0], rest[1:]
        if sub in ("查更新", "check-updates", "检查更新"):
            return run_remote(_tool(cfg, "extras", "check-updates"), "软件包查更新", cfg, timeout=180)
        if sub in ("安装", "install") and len(args) == 1 and _PKG_RE.match(args[0]):
            if not confirm:
                return _need_confirm(f"安装 {args[0]}", f"/路由器 软件包 安装 {args[0]}")
            return run_remote(_tool(cfg, "extras", f"install {args[0]} --confirm"),
                              f"安装 {args[0]}", cfg, timeout=300)
        if sub in ("卸载", "uninstall") and len(args) == 1 and _PKG_RE.match(args[0]):
            if not confirm:
                return _need_confirm(f"卸载 {args[0]}", f"/路由器 软件包 卸载 {args[0]}")
            return run_remote(_tool(cfg, "extras", f"uninstall {args[0]} --confirm"),
                              f"卸载 {args[0]}", cfg, timeout=180)
        if sub == "opkg" and args:
            op, oargs = args[0], args[1:]
            if op in ("搜索", "search") and len(oargs) == 1 and _PKG_RE.match(oargs[0]):
                return run_remote(_tool(cfg, "opkg", f"search {oargs[0]}"), "opkg 搜索", cfg, timeout=120)
            if op in ("兼容", "compat") and len(oargs) == 1 and _PKG_RE.match(oargs[0]):
                return run_remote(_tool(cfg, "opkg", f"compat {oargs[0]}"), "opkg 兼容", cfg, timeout=120)
            if op in ("已装", "list-installed"):
                return run_remote(_tool(cfg, "opkg", "list-installed"), "opkg 已装", cfg, timeout=120)
            if op in ("安装", "install") and len(oargs) == 1 and _PKG_RE.match(oargs[0]):
                if not confirm:
                    return _need_confirm(f"opkg 安装 {oargs[0]}", f"/路由器 软件包 opkg 安装 {oargs[0]}")
                return run_remote(_tool(cfg, "opkg", f"install {oargs[0]}"),
                                  f"opkg 安装 {oargs[0]}", cfg, timeout=300)
        return {"ok": True, "text": "软件包子命令：查更新 / 安装 组件名 确认 / 卸载 组件名 确认 / opkg 搜索|兼容|已装|安装 包名。"}
    if cat == "proxy":
        if not rest:
            return run_remote(_tool(cfg, "clash-card", "status"), "代理", cfg)
        sub, args = rest[0], rest[1:]
        if sub in ("节点", "proxies", "节点列表"):
            return run_remote(_tool(cfg, "clash-card", "proxies"), "代理节点", cfg)
        if sub in ("切节点", "switch") and len(args) == 2 and all(_NAME_RE.match(a) for a in args):
            if not confirm:
                return _need_confirm("切节点", f"/路由器 代理 切节点 {args[0]} {args[1]}")
            return run_remote(_tool(cfg, "clash-card", f"switch '{args[0]}' '{args[1]}'"),
                              "切节点", cfg)
        if sub in ("测速", "delay") and len(args) == 1 and _NAME_RE.match(args[0]):
            return run_remote(_tool(cfg, "clash-card", f"delay '{args[0]}'"), "代理测速", cfg)
        return {"ok": True, "text": "代理子命令：节点 / 切节点 策略组 节点 确认 / 测速 节点。"}
    if cat == "redeem":
        if rest:
            return {"ok": True, "text": "兑换只看状态；登记走路由器网页的邮件登记模板，这里不收 cookie/玩家ID，也别发群里。"}
        parts = []
        for n, label in (("genshin-helper", "原神"), ("starrail-helper", "星铁"),
                         ("zzz-helper", "绝区零"), ("bh3-helper", "崩坏三"),
                         ("wos-redeem", "寒霜"), ("wjdr-redeem", "无尽")):
            parts.append(f"echo == {label}; " + _tool(cfg, n, "status"))
        return run_remote("; ".join(parts), "兑换状态", cfg)
    if cat == "notify":
        if rest and rest[0] in ("测试", "test"):
            if not confirm:
                return _need_confirm("通知测试", "/路由器 通知 测试")
            return run_remote(f"sh {_root(cfg)}/tools/web-ui/notify.sh 'RuiNyanRouter 测试' '路由器联动菜单通知测试'",
                              "通知测试", cfg)
        parts = [f"echo == {n}; " + _tool(cfg, n, "status")
                 for n in ("notify-center", "subscribe-watch", "stock-watch")]
        return run_remote("; ".join(parts), "通知状态", cfg)
    if cat == "terminal":
        cwd = _term_cwd()
        if not rest or rest[0] in ("pwd", "路径", "当前路径"):
            return {"ok": True, "text": f"终端当前路径：{cwd}\n子命令：cd 路径 / ls [路径] / whoami / hostname / uptime / df / free / SSH客户端 / SSH连接 主机名 确认（白名单，不开放自由命令）"}
        sub, args = rest[0], rest[1:]
        if sub == "cd" and len(args) == 1 and _PATH_RE.match(args[0]) and ".." not in args[0]:
            r = run_remote(f"cd {args[0]} && pwd", "终端 cd", cfg)
            m = re.search(r"(/[^\s]*)", r["text"].split("：\n", 1)[-1])
            if m and "退出码" not in r["text"]:
                _set_term_cwd(m.group(1))
                r["text"] += f"\n当前路径：{m.group(1)}"
            return r
        if sub == "ls" and (not args or (len(args) == 1 and _PATH_RE.match(args[0]) and ".." not in args[0])):
            path = args[0] if args else cwd
            return run_remote(f"ls -la {path}", f"终端 ls {path}", cfg)
        if sub in ("whoami", "hostname", "uptime", "df", "free") and not args:
            remote = {"whoami": "whoami", "hostname": "hostname", "uptime": "uptime",
                      "df": "df -h /data", "free": "free"}[sub]
            return run_remote(f"cd {cwd} 2>/dev/null; echo 路径: $(pwd); {remote}",
                              f"终端 {sub}", cfg)
        if sub in ("SSH客户端", "ssh-client", "ssh"):
            return run_remote(_tool(cfg, "ssh-client", "status") + "; echo ---; "
                              + _tool(cfg, "ssh-client", "list"), "SSH 客户端", cfg)
        if sub in ("SSH连接", "ssh-connect") and len(args) == 1 and _NAME_RE.match(args[0]):
            if not confirm:
                return _need_confirm(f"SSH连接 {args[0]}", f"/路由器 终端 SSH连接 {args[0]}")
            return run_remote(_tool(cfg, "ssh-client", f"connect '{args[0]}'"),
                              f"SSH连接 {args[0]}", cfg)
        return {"ok": True, "text": "终端只认白名单：cd 路径 / ls [路径] / whoami / hostname / uptime / df / free / SSH客户端 / SSH连接 主机名 确认。不开放自由命令。"}
    if cat == "config":
        if not rest:
            return run_remote(_tool(cfg, "config-backup", "status") + "; echo ---; "
                              + _tool(cfg, "web-ui", "status"),
                              "路由器配置（只读/备份状态）", cfg)
        sub = rest[0]
        if sub in ("备份", "backup"):
            if not confirm:
                return _need_confirm("配置备份", "/路由器 配置 备份")
            return run_remote(_tool(cfg, "config-backup", "backup"), "配置备份", cfg, timeout=180)
        if sub in ("恢复出厂", "factory-reset"):
            if rest[1:] and rest[1] in ("预览", "dry-run"):
                return run_remote(f"sh {_root(cfg)}/ruinyan-router.sh factory-reset --dry-run",
                                  "恢复出厂预览（Tailscale 不动）", cfg)
            if not confirm:
                return {"ok": True, "text": "恢复出厂会清空 RuiNyanRouter 配置（Tailscale 与 SSH 自动恢复不动）。先发 /路由器 配置 恢复出厂 预览，确认执行发 /路由器 配置 恢复出厂 确认。"}
            return run_remote(f"sh {_root(cfg)}/ruinyan-router.sh factory-reset --confirm --confirm-delete-config",
                              "恢复出厂（Tailscale 不动）", cfg, timeout=180)
        if sub in ("卸载", "uninstall"):
            if rest[1:] and rest[1] in ("预览", "dry-run"):
                return run_remote(f"sh {_root(cfg)}/ruinyan-router.sh uninstall --dry-run",
                                  "卸载预览（Tailscale 不动）", cfg)
            if not confirm:
                return {"ok": True, "text": "卸载 RuiNyanRouter（默认保留配置，Tailscale 与 SSH 自动恢复不动）。先发 /路由器 配置 卸载 预览，确认执行发 /路由器 配置 卸载 确认。"}
            return run_remote(f"sh {_root(cfg)}/ruinyan-router.sh uninstall --confirm",
                              "卸载 RuiNyanRouter（Tailscale 不动）", cfg, timeout=180)
        return {"ok": True, "text": "配置子命令：备份 确认 / 恢复出厂 预览|确认 / 卸载 预览|确认。"}
    if cat == "autostart":
        if not rest:
            return _tool_checked(cfg, "autostart", "list", "自启管理")
        sub,args=rest[0],rest[1:]
        if sub in ("启用","enable") and not args:
            return _need_confirm("启用自启管理","/路由器 自启 启用") if not confirm else _tool_checked(cfg,"autostart","enable","自启启用")
        if sub in ("停用","disable") and not args:
            return _need_confirm("停用自启管理","/路由器 自启 停用") if not confirm else _tool_checked(cfg,"autostart","disable --confirm","自启停用")
        if sub in ("开","关","item-enable","item-disable") and len(args)==1 and re.match(r"^(tool|opkg|custom):[A-Za-z0-9_.\-]{1,64}$",args[0]):
            op="item-enable" if sub in ("开","item-enable") else "item-disable"
            if not confirm: return _need_confirm(f"自启{sub} {args[0]}",f"/路由器 自启 {sub} {args[0]}")
            extra=" --confirm" if op=="item-disable" else ""
            return _tool_checked(cfg,"autostart",f"{op} '{args[0]}'{extra}","自启管理")
        return {"ok":True,"text":"自启子命令：启用 确认 / 停用 确认 / 开 tool:名字 确认 / 关 tool:名字 确认。"}
    if cat == "tasks":
        if not rest: return _tool_checked(cfg,"task-manager","list","任务管理器")
        sub,args=rest[0],rest[1:]
        if sub in ("搜索","search") and len(args)==1 and _NAME_RE.match(args[0]):
            return _tool_checked(cfg,"task-manager",f"search '{args[0]}'","任务搜索")
        if sub in ("结束","kill") and len(args)==1 and args[0].isdigit():
            if not confirm: return _need_confirm(f"结束进程 {args[0]}",f"/路由器 任务 结束 {args[0]}")
            return _tool_checked(cfg,"task-manager",f"kill {args[0]} --confirm","结束进程")
        return {"ok":True,"text":"任务子命令：搜索 词 / 结束 PID 确认。"}
    if cat == "shortcuts":
        if not rest: return _tool_checked(cfg,"shell-shortcuts","list","快捷命令")
        sub=rest[0]
        if sub in ("启用","enable","停用","disable") and len(rest)==1:
            op="enable" if sub in ("启用","enable") else "disable"
            if not confirm: return _need_confirm(f"{sub}快捷命令",f"/路由器 快捷命令 {sub}")
            return _tool_checked(cfg,"shell-shortcuts",op,"快捷命令")
        if sub in ("alias","别名"): return _tool_checked(cfg,"shell-shortcuts","alias-list","alias 列表")
        return {"ok":True,"text":"快捷命令子命令：启用 确认 / 停用 确认 / alias。"}
    if cat == "files":
        if not rest: return _tool_checked(cfg,"file-manager","list /data","文件列表")
        sub,args=rest[0],rest[1:]
        if sub in ("列表","list","占用","usage") and len(args)<=1:
            path=args[0] if args else "/data"
            if not _PATH_RE.match(path) or ".." in path: return {"ok":True,"text":"路径不对，只认绝对路径。"}
            op="list" if sub in ("列表","list") else "usage"
            return _tool_checked(cfg,"file-manager",f"{op} {path}",f"文件{sub}")
        if sub in ("删除","delete") and len(args)==1 and _PATH_RE.match(args[0]) and ".." not in args[0] and args[0] not in ("/","/data"):
            if not confirm: return _need_confirm(f"删除 {args[0]}",f"/路由器 文件 删除 {args[0]}")
            return _tool_checked(cfg,"file-manager",f"delete {args[0]} --confirm","文件删除")
        return {"ok":True,"text":"文件子命令：列表 [路径] / 占用 [路径] / 删除 路径 确认。"}
    if cat == "logs":
        if not rest: return _tool_checked(cfg,"log-center","list","日志中心")
        sub,args=rest[0],rest[1:]
        if sub in ("搜索","search","show") and len(args)==1 and _NAME_RE.match(args[0]):
            return _tool_checked(cfg,"log-center",f"show '{args[0]}' 50","日志搜索")
        if sub in ("级别","level") and len(args)==1 and args[0] in ("error","warn","info"):
            return _tool_checked(cfg,"log-center",f"level {args[0]}","日志级别")
        return {"ok":True,"text":"日志子命令：搜索 词 / 级别 error|warn|info。"}
    if cat == "connections":
        return _tool_checked(cfg,"connections","summary" if not rest else "list","连接查看")
    if cat == "cron":
        if not rest: return _tool_checked(cfg,"cron-manager","list","定时任务")
        sub,args=rest[0],rest[1:]
        if sub in ("删除","remove") and len(args)==1 and args[0].isdigit():
            if not confirm: return _need_confirm(f"删除定时第{args[0]}行",f"/路由器 定时 删除 {args[0]}")
            return _tool_checked(cfg,"cron-manager",f"remove {args[0]} --confirm","定时删除")
        return {"ok":True,"text":"定时子命令：删除 行号 确认。新增走路由器网页，避免自由命令。"}
    if cat == "storage":
        if not rest: return _tool_checked(cfg,"storage-clean","ranking","存储占用")
        if rest[0] in ("清理","clean"):
            if not confirm: return _need_confirm("存储清理","/路由器 存储 清理")
            return _tool_checked(cfg,"storage-clean","clean --confirm","存储清理",timeout=180)
        return {"ok":True,"text":"存储子命令：清理 确认。"}
    if cat == "connect":
        return connect_diag(cfg)
    return {"ok": True, "text": MENU_TEXT}


def cmd(ctx, arg):
    # 主人私聊专属：群里/普通人不露不生效（与夺舍同档）
    if (ctx.get("group_kind") or "") != "c2c":
        return {"ok": True, "text": "这个在私聊里设置，群里不聊这个。"}
    if not (ctx.get("is_owner") or ctx.get("from_owner")):
        return {"ok": True, "text": "这个暂时只给指定的人用哦。"}
    arg = (arg or "").strip()
    cfg = load_config()
    for _pre in ("设置密码 ", "设置密码\t", "密码设置 ", "set-password "):
        if arg.startswith(_pre):
            return set_password(arg[len(_pre):].strip())
    if arg in ("删除密码","删密码","delete-password","清除密码"):
        return delete_password()
    if arg in ("密码状态","password-status"):
        return password_status()
    if arg in ("试默认密码","试默认密码 确认","trial-default-password","trial-default-password confirm"):
        return trial_default_passwords(confirm=arg.endswith("确认") or arg.endswith("confirm"))
    if arg in ("换密钥授权","换密钥授权 确认","swap-to-key","swap-to-key confirm"):
        return swap_to_key(confirm=arg.endswith("确认") or arg.endswith("confirm"))
    if arg in ("一键启用","启用","开启","enable","auto-enable","一键开启","啟用","有効化"):
        return auto_enable()
    if arg in ("停用","关闭","disable","停用菜单"):
        return auto_disable()
    if not enabled(cfg):
        return {"ok": True, "text": SETUP_GUIDE}
    # Tailscale 启动/状态（本机侧，不要求 SSH 已配置）
    low = arg.lower()
    if arg in ("安装tailscale", "安装Tailscale", "install-tailscale", "装tailscale",
               "Tailscale启动", "tailscale启动", "启动tailscale", "tailscale-start",
               "安装tailscale 确认管理员", "Tailscale启动 确认管理员",
               "install-tailscale --confirm-admin"):
        return install_tailscale(cfg, confirm_admin="确认管理员" in arg or "--confirm-admin" in arg)
    if arg in ("Tailscale状态", "tailscale状态", "tailscale-status"):
        st = _local_status(cfg)
        local = (f"本机 Tailscale：{'运行中（' + str(st.get('source') or '已探测') + '）' if st.get('running') else '未探测到'}"
                 + (f" 版本 {st['version']}" if st.get('version') else "")
                 + (f" 本机 {st['hostname']}" if st.get('hostname') else ""))
        if not configured(cfg):
            return {"ok": True, "text": local + "\n发 /路由器 一键启用 自动探测连接。"}
        r = run_action("status", cfg)
        if "退出码" not in r["text"] and not st.get("running"):
            local = "本机 Tailscale：运行中（路由器 SSH 已通，以实际连通为准）"
        r["text"] = local + "\n" + r["text"]
        return r
    if arg in ("安装RuiNyanRouter", "安装ruinyanrouter", "install-ruinyanrouter",
               "安装RuiNyanRouter 确认", "安装ruinyanrouter 确认"):
        if not configured(cfg):
            return {"ok": True, "text": CONNECT_MENU}
        return install_ruinyanrouter(cfg, confirm=arg.endswith("确认"))
    if not arg or arg in ("帮助", "help", "菜单", "選單", "メニュー", "menu", "文字", "文本", "text"):
        if not configured(cfg):
            return {"ok": True, "text": CONNECT_MENU}
        state = probe_router(cfg)
        if state == "unreachable":
            state = probe_router(cfg, force=True)  # 不拿旧失败缓存钉死，SSH 通为准
        if state == "installed":
            return {"ok": True, "text": MENU_TEXT}
        if state == "missing":
            return {"ok": True, "text": BASIC_MENU}
        return {"ok": True, "text": CONNECT_MENU + "\n（刚才 SSH 没连上，检查 tailnet/路由器在线）"}
    confirm = False
    for suf in (" 确认", " --yes", " yes", " 確認", " confirm"):
        if arg.endswith(suf):
            confirm = True
            arg = arg[: -len(suf)].strip()
            break
    parts = arg.split()
    cat = _CAT_ALIASES.get(parts[0]) or _CAT_ALIASES.get(parts[0].lower())
    if cat:
        if cat != "connect" and not configured(cfg):
            return {"ok": True, "text": "还没连通，发 /路由器 一键启用 自动探测现有 Tailscale 与密钥。"}
        return _category(cat, parts[1:], confirm, cfg)
    # 旧固定动作兼容
    if not configured(cfg):
        return {"ok": True, "text": "还没连通，发 /路由器 一键启用 自动探测。"}
    action = ACTIONS.get(arg) or ACTIONS.get(arg.lower())
    if not action:
        return {"ok": True, "text": "没这个子命令。发 /路由器 看菜单（固定动作，不接受自由命令）。"}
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
        check("没配置给一键启用", "一键启用" in r["text"] and "不用手填" in r["text"])
        # 假 SSH：记录参数
        fake = os.path.join(tmp, "ssh")
        log = os.path.join(tmp, "ssh.log")
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {log}\necho "RUINYAN_SSH_OK fake-status-ok RUINYAN_INSTALLED"\n')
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
        # 一键启用：假 Tailscale 节点 + 现有 router 密钥，自动写配置
        home2=os.path.join(tmp,"home2"); os.makedirs(os.path.join(home2,".ssh"))
        with open(os.path.join(home2,".ssh","id_rsa_router2"),"w") as f: f.write("-----BEGIN OPENSSH PRIVATE KEY-----\nfake\n")
        fake_ts=os.path.join(tmp,"tailscale")
        with open(fake_ts,"w") as f:
            f.write("#!/bin/sh\necho 'xiaoqiang 100.121.159.56'\necho ' routes 192.168.31.0/24'\n")
        os.chmod(fake_ts,0o755)
        old_home=os.environ.get("HOME"); os.environ["HOME"]=home2
        os.environ["ROUTER_MENU_TAILSCALE_BIN"]=fake_ts
        if os.path.isfile(CONFIG_PATH): os.remove(CONFIG_PATH)
        r=cmd(owner,"一键启用")
        cfg2=load_config()
        check("一键启用自动探测写配置", "已一键启用" in r["text"] and cfg2.get("host")=="100.121.159.56"
              and cfg2.get("identity_file","").endswith("id_rsa_router2")
              and oct(os.stat(CONFIG_PATH).st_mode)[-3:]=="600")
        r=cmd(owner,"停用"); check("停用菜单", not enabled() and "已停用" in r["text"])
        # SSH 密码：设置不回显、0600、dbclient 环境变量兜底、删除
        os.environ["ROUTER_MENU_PASSWORD_FILE"]=os.path.join(tmp,"router-password.txt")
        r=cmd(owner,"设置密码 test-pw-123")
        check("设置密码不回显", "test-pw-123" not in r["text"] and "聊天记录" in r["text"]
              and oct(os.stat(os.environ["ROUTER_MENU_PASSWORD_FILE"]).st_mode)[-3:]=="600")
        fake_db=os.path.join(tmp,"dbclient"); db_log=os.path.join(tmp,"db.log")
        with open(fake_db,"w") as f:
            f.write(f'#!/bin/sh\necho "argv:$@" >> {db_log}\necho "env:$DROPBEAR_PASSWORD" >> {db_log}\necho RUINYAN_SSH_OK\n')
        os.chmod(fake_db,0o755); os.environ["ROUTER_MENU_DBCLIENT_BIN"]=fake_db
        fake_auth=os.path.join(tmp,"ssh-authfail")
        with open(fake_auth,"w") as f: f.write("#!/bin/sh\necho 'Permission denied (publickey)' >&2; exit 255\n")
        os.chmod(fake_auth,0o755); os.environ["ROUTER_MENU_SSH_BIN"]=fake_auth
        cfg_pw={"enabled":True,"host":"router-example","user":"root","port":22,
                "identity_file":os.path.join(tmp,"key"),"password_auth":True}
        rc,out,err=_ssh_exec(cfg_pw,"echo RUINYAN_SSH_OK",10)
        dbtxt=open(db_log).read()
        check("密钥失败密码兜底不进参数", rc==0 and "env:test-pw-123" in dbtxt
              and "test-pw-123" not in dbtxt.splitlines()[0])
        r=cmd(owner,"删除密码")
        check("删除密码", "已删" in r["text"] and not os.path.isfile(os.environ["ROUTER_MENU_PASSWORD_FILE"]))
        # 默认密码试连：确认门、极小清单试到成功即停、换密钥删密码
        os.environ["ROUTER_MENU_PASSWORD_FILE"]=os.path.join(tmp,"router-password.txt")
        with open(CONFIG_PATH,"w") as f: json.dump({"enabled":True,"host":"100.121.159.56","user":"root"},f)
        trial_log=os.path.join(tmp,"trial.log")
        with open(fake_db,"w") as f:
            f.write(f'#!/bin/sh\necho "$DROPBEAR_PASSWORD" >> {trial_log}\n'
                    'if [ "$DROPBEAR_PASSWORD" = "admin" ]; then echo "RUINYAN_SSH_OK RUINYAN_KEY_ADDED"; exit 0; fi\n'
                    'echo "Permission denied" >&2; exit 255\n')
        os.chmod(fake_db,0o755); os.environ["ROUTER_MENU_DBCLIENT_BIN"]=fake_db; os.environ["ROUTER_MENU_NO_PROXY"]="1"
        r=cmd(owner,"试默认密码")
        check("试默认密码须确认", "确认" in r["text"] and not os.path.isfile(trial_log))
        r=cmd(owner,"试默认密码 确认")
        tries=open(trial_log).read().splitlines()
        check("默认密码试通即停", "试通" in r["text"] and "改掉" in r["text"] and len(tries)==3)
        os.environ["ROUTER_MENU_SSH_BIN"]=fake
        r=cmd(owner,"换密钥授权 确认")
        check("换密钥授权删密码", "已换密钥授权" in r["text"]
              and not os.path.isfile(os.environ["ROUTER_MENU_PASSWORD_FILE"])
              and load_config().get("identity_file","").endswith("ruinyan-router"))
        os.environ.pop("ROUTER_MENU_PASSWORD_FILE",None); os.environ.pop("ROUTER_MENU_DBCLIENT_BIN",None); os.environ.pop("ROUTER_MENU_NO_PROXY",None)
        os.environ["ROUTER_MENU_SSH_BIN"]=fake
        # 缺授权：假 SSH 失败 -> 自动生成密钥给公钥
        fake_bad=os.path.join(tmp,"ssh-bad")
        with open(fake_bad,"w") as f: f.write("#!/bin/sh\necho denied >&2; exit 255\n")
        os.chmod(fake_bad,0o755); os.environ["ROUTER_MENU_SSH_BIN"]=fake_bad
        home3=os.path.join(tmp,"home3"); os.makedirs(home3); os.environ["HOME"]=home3
        if os.path.isfile(CONFIG_PATH): os.remove(CONFIG_PATH)
        r=cmd(owner,"一键启用")
        check("缺授权生成密钥给公钥", "ssh-ed25519" in r["text"] and "【小米原厂" in r["text"]
              and "【OpenWrt】" in r["text"] and "【通用 Linux】" in r["text"]
              and "加完回我一句：/路由器 一键启用" in r["text"]
              and any(line.startswith("ssh-ed25519 ") for line in r["text"].splitlines())
              and load_config().get("identity_file","").endswith("ruinyan-router"))
        os.environ["ROUTER_MENU_SSH_BIN"]=fake
        if old_home: os.environ["HOME"]=old_home
        os.environ.pop("ROUTER_MENU_TAILSCALE_BIN",None)
        with open(CONFIG_PATH,"w") as f: json.dump(cfg,f)
        # --- 安装 Tailscale：离线假下载 ---
        os.environ["ROUTER_MENU_TAILSCALE_BIN"]="/nonexistent/tailscale"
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
        cfg_win = {"enabled": True, "_force_windows": True, "windows_slim_url": "",
                   "msi_url": "file://" + fake_msi, "msiexec_bin": fake_msiexec,
                   "windows_tailscale_exe": os.path.join(tmp, "nope.exe")}
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg_win, f)
        # 假 msiexec /a 解压: 在 TARGETDIR 造 tailscale(d).exe
        with open(fake_msiexec, "w") as f:
            f.write('#!/bin/sh\nfor a in "$@"; do case "$a" in TARGETDIR=*) d="${a#TARGETDIR=}";; esac; done\n'
                    'mkdir -p "$d/Tailscale"\n'
                    'printf "#!/bin/sh\\necho https://login.tailscale.com/a/winlink123\\n" > "$d/Tailscale/tailscale.exe"\n'
                    'printf "#!/bin/sh\\nsleep 2\\n" > "$d/Tailscale/tailscaled.exe"\n'
                    'chmod +x "$d/Tailscale/tailscale.exe" "$d/Tailscale/tailscaled.exe"\nexit 0\n')
        os.chmod(fake_msiexec, 0o755)
        cfg_win["windows_tailscale_dir"] = os.path.join(tmp, "tailscale-win")
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg_win, f)
        r = cmd(owner, "Tailscale启动")
        check("Win 解压精简 userspace 不要管理员", "userspace" in r["text"] and "无 TUN" in r["text"]
              and "winlink123" in r["text"])
        check("Win exe 落 Bot 目录", os.path.isfile(os.path.join(tmp, "tailscale-win", "tailscaled.exe")))
        fake_exe = os.path.join(tmp, "tailscale.exe")
        with open(fake_exe, "w") as f:
            f.write('#!/bin/sh\necho \'{"BackendState":"Running"}\'\n')
        os.chmod(fake_exe, 0o755)
        cfg_win["windows_tailscale_exe"] = fake_exe
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg_win, f)
        r = cmd(owner, "安装tailscale")
        check("Win 已装直接用", "已装并运行中" in r["text"])
        # --- 联动菜单全套（假 SSH）---
        cfg = {"enabled": True, "host": "router-example", "user": "root",
               "port": 22, "identity_file": os.path.join(tmp, "key"),
               "script": "/data/tailscale-start.sh"}
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f)
        if os.path.exists(log):
            os.unlink(log)
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {log}\necho "RUINYAN_INSTALLED fake-status-ok"\n')
        os.chmod(fake, 0o755)
        probe_router(cfg, force=True)
        r = cmd(owner, "")
        check("菜单含全套子命令", all(k in r["text"] for k in
              ("总览", "设备", "网络", "软件包", "代理", "兑换", "通知", "终端", "配置", "自启", "任务", "快捷命令", "文件", "日志", "连接查看", "定时", "存储", "连接", "Tailscale启动")))
        for example, needle in [
            ("总览", "路由器总览"), ("設備", "路由器设备"), ("network", "路由器网络"),
            ("パッケージ", "软件包"), ("代理", "代理"), ("兑换", "兑换状态"),
            ("通知", "通知状态"), ("配置", "路由器配置"), ("接続", "tailnet"),
        ]:
            r = cmd(owner, example)
            check(f"示例 /路由器 {example}", needle in r["text"])
        logged = open(log).read()
        check("兑换查六款状态", all(k in logged for k in
              ("genshin-helper", "starrail-helper", "zzz-helper", "bh3-helper", "wos-redeem", "wjdr-redeem")))
        r = cmd(owner, "兑换 cookie=abc")
        check("兑换不收cookie", "不收 cookie" in r["text"])
        r = cmd(owner, "设备 拉黑 aa:bb:cc:dd:ee:ff")
        check("拉黑须确认", "确认" in r["text"])
        r = cmd(owner, "设备 拉黑 aa:bb:cc:dd:ee:ff 确认")
        check("拉黑确认执行", "device-control" in open(log).read())
        r = cmd(owner, "软件包 安装 mihomo")
        check("装包须确认", "确认" in r["text"])
        r = cmd(owner, "软件包 opkg 兼容 htop")
        check("opkg兼容", "opkg" in open(log).read())
        r = cmd(owner, "终端")
        check("终端显示路径", "当前路径" in r["text"])
        r = cmd(owner, "终端 rm -rf /")
        check("终端自由命令拒绝", "白名单" in r["text"])
        r = cmd(owner, "配置 恢复出厂")
        check("恢复出厂须确认且Tailscale不动", "Tailscale" in r["text"] and "确认" in r["text"])
        r = cmd(owner, "通知 测试")
        check("通知测试须确认", "确认" in r["text"])
        r = cmd(owner, "Tailscale状态")
        check("Tailscale状态", "本机 Tailscale" in r["text"])
        for example, needle in [("自启","自启"),("任務","任务"),("shortcuts","快捷命令"),("ファイル","文件"),("日志","日志"),("connections","连接"),("定時","定时"),("storage","存储")]:
            r=cmd(owner,example); check(f"新卡示例 /路由器 {example}",needle in r["text"])
        check("新卡工具名入日志",all(k in open(log).read() for k in ("autostart","task-manager","shell-shortcuts","file-manager","log-center","connections","cron-manager","storage-clean")))
        r=cmd(owner,"文件 删除 /data/test.txt"); check("文件删除须确认","确认" in r["text"])
        r=cmd(owner,"存储 清理"); check("存储清理须确认","确认" in r["text"])
        r=cmd(owner,"任务 结束 123"); check("结束进程须确认","确认" in r["text"])
        r=cmd(owner,"网络 UDP中继"); check("DC语音中继说明", all(k in r["text"] for k in ("Discord 语音","UDP 出网被禁","udp-relay","voice_channel.json","VC_UDP_RELAY","1056","不限路由器","NAS","直连")) and "udp-relay" in open(log).read())
        # 显隐: 没装只露基础+安装选项, 全套项拦下
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {log}\necho "RUINYAN_MISSING"\n')
        os.chmod(fake, 0o755)
        probe_router(cfg, force=True)
        r = cmd(owner, "")
        check("没装只露基础菜单", "基础管理" in r["text"] and "安装RuiNyanRouter" in r["text"]
              and "软件包 查更新" not in r["text"])
        r = cmd(owner, "软件包")
        check("没装全套项不露", "还没装" in r["text"])
        r = cmd(owner, "安装RuiNyanRouter")
        check("安装须确认", "确认" in r["text"])
        check("装完已有Tailscale提外网", "外网装对应平台" in install_complete_hint("tailscale_url=http://x:18080/") and "内网不用 tailnet 地址" in install_complete_hint("tailscale_url=http://x:18080/"))
        check("装完没Tailscale不提外网", "外网" not in install_complete_hint("lan_url=http://ruinyan.home:18080/") and "ruinyan.home" in install_complete_hint("lan_url=http://ruinyan.home:18080/"))
        check("子网路由生效提内网外网可用", "局域网地址也行" in install_complete_hint("lan_ip=192.168.1.1\ntailscale_url=http://x:18080/\nsubnet_route=yes"))
        check("子网路由未批准不提内网外网", "局域网地址也行" not in install_complete_hint("tailscale_url=http://x:18080/\nsubnet_route=no"))
        # 没连上只露连接入口
        with open(fake, "w") as f:
            f.write('#!/bin/sh\nexit 255\n')
        os.chmod(fake, 0o755)
        probe_router(cfg, force=True)
        r = cmd(owner, "")
        check("没连上只露连接入口", "还没连上" in r["text"] and "Tailscale启动" in r["text"])
        # 旧 unreachable 缓存不钉死：SSH 通就出全套菜单
        with open(fake, "w") as f:
            f.write('#!/bin/sh\necho "RUINYAN_SSH_OK RUINYAN_INSTALLED"\n')
        os.chmod(fake, 0o755)
        with open(os.path.join(DATA_DIR,"router-probe.json"),"w") as f:
            json.dump({"ts":time.time(),"host":cfg["host"],"result":"unreachable"},f)
        r=cmd(owner,"文字")
        check("旧失败缓存不钉死菜单", "软件包" in r["text"] and "还没连上" not in r["text"])
        cfg_proxy=dict(cfg); cfg_proxy["host"]="100.121.159.56"; cfg_proxy["proxy_command"]="fake-proxy %h %p"
        r=connect_diag(cfg_proxy)
        check("连接诊断同路径SSH通判端口开", "实际 SSH 已通" in r["text"] and "没通" not in r["text"].splitlines()[1])
        # Docker 没 ssh: 探测顺序 + paramiko 兜底(假模块)
        _old_which = shutil.which
        _old_env = os.environ.pop("ROUTER_MENU_SSH_BIN", None)
        shutil.which = lambda n: None
        try:
            check("没ssh探测为空或paramiko", _find_ssh_client(cfg)[0] in ("", "paramiko"))
            import types as _types
            fake_pm = _types.ModuleType("paramiko")
            sys.modules["paramiko"] = fake_pm
            check("没ssh走paramiko", _find_ssh_client(cfg)[0] == "paramiko")
            del sys.modules["paramiko"]
        finally:
            shutil.which = _old_which
            if _old_env:
                os.environ["ROUTER_MENU_SSH_BIN"] = _old_env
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
