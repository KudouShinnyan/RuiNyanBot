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
import json
import os
import re
import subprocess
import sys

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
公钥授权全流程：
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


def configured(cfg=None):
    cfg = load_config() if cfg is None else cfg
    return bool(cfg.get("enabled") and cfg.get("host") and cfg.get("user")
                and cfg.get("identity_file"))


def menu_line(cfg=None):
    """专属菜单行：没配置返回空串（不显示）。"""
    if not configured(cfg):
        return ""
    return "/路由器　路由器 Tailscale 状态/查更新/更新/自启/重启（SSH 固定动作）"


def _validate(cfg):
    if not _HOST_RE.match(str(cfg.get("host", ""))):
        return "host 格式不对（只填 tailnet 名或 IP，不带空格和符号）。"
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
            f"{cfg['user']}@{cfg['host']}", remote]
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


def cmd(ctx, arg):
    # 主人私聊专属：群里/普通人不露不生效（与夺舍同档）
    if (ctx.get("group_kind") or "") != "c2c":
        return {"ok": True, "text": "这个在私聊里设置，群里不聊这个。"}
    if not (ctx.get("is_owner") or ctx.get("from_owner")):
        return {"ok": True, "text": "这个暂时只给指定的人用哦。"}
    arg = (arg or "").strip()
    cfg = load_config()
    if not configured(cfg):
        return {"ok": True, "text": SETUP_GUIDE}
    if not arg or arg in ("帮助", "help", "菜单"):
        return {"ok": True, "text": (
            "/路由器 子菜单（SSH 固定动作，不接受自由命令）\n"
            "/路由器 状态　tailscale-start.sh status\n"
            "/路由器 查更新　check-update\n"
            "/路由器 更新 确认　update（须带确认）\n"
            "/路由器 持久化　persist status（开机自启状态）\n"
            "/路由器 重启 确认　restart（须带确认）\n"
            "英文 status/check-update/update/persist/restart 同义。")}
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
