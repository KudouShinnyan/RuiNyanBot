#!/usr/bin/env python3
"""QQ 官方机器人适配器（最小骨架，纯标准库）。

走官方机器人开放平台的 webhook 回调 + HTTP API：
  收到群 @ 消息事件 -> 只转发 /、# 指令或关键词 -> 调核心
  core/ruimiao_plugin.py -> 用群消息接口被动回复。

注意：这是骨架，未含 AI 对话、主动发言、群管、图片上传等上层逻辑；
回调签名校验、事件字段以 QQ 官方机器人文档
（https://bot.q.qq.com/wiki/）为准，部署前请对照最新文档核一遍。
webhook 需要公网 HTTPS 地址；不想暴露端口的可以改走官方 WebSocket 网关，
事件结构相同，转发逻辑不用改。

用法：cp config.example.json config.json，填 app_id / app_secret 后
  python3 forward_qq_official.py
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "core", "ruimiao_plugin.py"))
DEFAULTS = {"app_id": "", "app_secret": "", "listen_host": "127.0.0.1",
            "listen_port": 5703, "core_path": "",
            "keywords": ["运势", "签到", "菜单", "海龟汤", "抽卡"],
            "group_whitelist": []}
_token_cache = {"value": "", "expires_at": 0}


def load_cfg():
    cfg = dict(DEFAULTS)
    p = os.path.join(HERE, "config.json")
    if os.path.exists(p):
        cfg.update(json.load(open(p, encoding="utf-8")))
    cfg["app_id"] = os.environ.get("QQ_BOT_APP_ID") or cfg["app_id"]
    cfg["app_secret"] = os.environ.get("QQ_BOT_APP_SECRET") or cfg["app_secret"]
    return cfg


def access_token(cfg):
    if _token_cache["value"] and time.time() < _token_cache["expires_at"] - 60:
        return _token_cache["value"]
    body = json.dumps({"appId": cfg["app_id"],
                       "clientSecret": cfg["app_secret"]}).encode()
    req = urllib.request.Request(
        "https://bots.qq.com/app/getAppAccessToken", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.load(r)
    _token_cache["value"] = d["access_token"]
    _token_cache["expires_at"] = time.time() + int(d.get("expires_in", 7200))
    return _token_cache["value"]


def send_group_msg(cfg, group_openid, content, msg_id=None):
    body = {"content": content[:4000], "msg_type": 0}
    if msg_id:
        body["msg_id"] = msg_id  # 被动回复，带上触发消息 id
    req = urllib.request.Request(
        f"https://api.sgroup.qq.com/v2/groups/{group_openid}/messages",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"QQBot {access_token(cfg)}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def call_core(cfg, text, name, user_id, group):
    core = cfg.get("core_path") or CORE
    p = subprocess.run([sys.executable, core, text, "--name", str(name),
                        "--user-id", str(user_id), "--group", str(group)],
                       capture_output=True, text=True, timeout=60)
    lines = (p.stdout or "").strip().splitlines()
    return json.loads(lines[-1]) if lines else {"ok": False, "error": "核心无输出"}


def make_handler(cfg):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            try:
                payload = json.loads(
                    self.rfile.read(int(self.headers.get("Content-Length", 0))))
            except Exception:
                payload = {}
            # op=13：回调地址校验，按官方文档回 plain_token 的签名
            if payload.get("op") == 13:
                d = payload.get("d") or {}
                sig = hashlib.sha256(
                    (str(d.get("event_ts", "")) + str(d.get("plain_token", "")))
                    .encode()).hexdigest()
                return self._reply({"plain_token": d.get("plain_token"),
                                    "signature": sig})
            # TODO: 生产环境请按官方文档校验请求头签名再处理事件
            event = payload.get("d") or {}
            content = re.sub(r"<@!?\w+>", "", event.get("content") or "").strip()
            group_openid = event.get("group_openid") or ""
            author = event.get("author") or {}
            head = content.split()[0] if content else ""
            if content and group_openid and (
                    head[:1] in ("/", "#") or head in cfg["keywords"]) and (
                    not cfg["group_whitelist"]
                    or group_openid in cfg["group_whitelist"]):
                # 官方给的是 openid 不是真 QQ 号；用它做稳定身份即可
                user_id = author.get("member_openid") or author.get("id") or ""
                try:
                    r = call_core(cfg, content, "群友", user_id, group_openid)
                    if r.get("text"):
                        send_group_msg(cfg, group_openid, r["text"],
                                       msg_id=event.get("id"))
                except Exception as e:
                    print("处理失败：", e)
            self._reply({"op": 12})  # 回调 ACK，具体以官方文档为准

        def _reply(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


def main():
    cfg = load_cfg()
    if not cfg["app_id"] or cfg["app_id"].startswith("YOUR_"):
        print("先在 config.json 填 app_id / app_secret"
              "（或设环境变量 QQ_BOT_APP_ID / QQ_BOT_APP_SECRET）")
        return 1
    srv = HTTPServer((cfg["listen_host"], cfg["listen_port"]), make_handler(cfg))
    print(f"QQ 官方机器人 webhook 监听 {cfg['listen_host']}:{cfg['listen_port']}")
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
