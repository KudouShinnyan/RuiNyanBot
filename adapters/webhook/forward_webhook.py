#!/usr/bin/env python3
"""通用 HTTP webhook 转发适配器。

收任意 JSON（字段映射可配），调核心 ruimiao_plugin.py，
secret 必须在 config.json 里设置（为空拒绝启动、拒绝处理，默认关），
回复直接放在响应 JSON 里；若请求带 reply_url 字段（或配置了
default_reply_url），再把回复 POST 回去。纯标准库。
配置见 config.example.json，复制为 config.json 后改。
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "core", "ruimiao_plugin.py"))

DEFAULTS = {
    "listen_host": "127.0.0.1",
    "listen_port": 5702,
    "secret": "",                   # 必填：为空拒绝启动；请求头 X-Ruimiao-Secret 须一致
    "field_map": {                  # 你的 JSON 字段 -> 核心字段
        "text": "text", "name": "name", "user_id": "user_id",
        "group": "group", "reply_url": "reply_url",
    },
    "default_reply_url": "",
    "keywords": ["运势", "签到", "菜单", "海龟汤", "抽卡"],
    "trigger_prefix": "/",
    "core_path": "",
}


def load_config(path):
    cfg = dict(DEFAULTS)
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def dig(obj, dotted):
    """支持点号路径取嵌套字段，如 message.text。"""
    cur = obj
    for part in str(dotted).split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def should_forward(text, cfg):
    if not text:
        return False
    prefix = cfg.get("trigger_prefix", "/")
    if prefix and text.startswith(prefix):
        return True
    first = text.split()[0] if text.split() else ""
    return first in cfg.get("keywords", [])


def call_core(cfg, text, name, user_id, group):
    core = cfg.get("core_path") or CORE
    p = subprocess.run(
        [sys.executable, core, text, "--name", str(name or "群友"),
         "--user-id", str(user_id or name or "guest"),
         "--group", str(group or "")],
        capture_output=True, text=True, timeout=90)
    lines = (p.stdout or "").strip().splitlines()
    return json.loads(lines[-1]) if lines else {"ok": False, "error": "核心无输出"}


def handle_payload(cfg, payload):
    fm = cfg["field_map"]
    text = str(dig(payload, fm["text"]) or "").strip()
    if not should_forward(text, cfg):
        return {"ok": True, "skipped": True}
    reply = call_core(cfg, text, dig(payload, fm["name"]),
                      dig(payload, fm["user_id"]), dig(payload, fm["group"]))
    reply_url = dig(payload, fm.get("reply_url", "reply_url")) \
        or cfg.get("default_reply_url")
    if reply_url and reply.get("text"):
        data = json.dumps({"text": reply["text"],
                           "image_path": reply.get("image_path")},
                          ensure_ascii=False).encode()
        req = urllib.request.Request(
            reply_url, data=data,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
        reply["posted_to"] = reply_url
    return reply


def serve(cfg):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if not cfg.get("secret"):
                return self._send(403, {"ok": False, "error":
                    "secret 未配置，拒绝处理：请在 config.json 设置 secret，"
                    "请求头带 X-Ruimiao-Secret"})
            if self.headers.get("X-Ruimiao-Secret") != cfg["secret"]:
                return self._send(403, {"ok": False, "error": "bad secret"})
            try:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                result = handle_payload(cfg, json.loads(body.decode() or "{}"))
                self._send(200, result)
            except Exception as e:
                self._send(500, {"ok": False, "error": str(e)})

        def _send(self, code, obj):
            data = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    if not cfg.get("secret"):
        print("拒绝启动：secret 未配置（默认关）。复制 config.example.json "
              "为 config.json 并设置 secret，调用方请求头带 "
              "X-Ruimiao-Secret 一致才处理。", file=sys.stderr)
        return 2
    srv = HTTPServer((cfg["listen_host"], int(cfg["listen_port"])), Handler)
    print(f"listening on {cfg['listen_host']}:{cfg['listen_port']}")
    srv.serve_forever()


def selftest():
    checks = [
        ("空secret拒绝启动", serve(dict(DEFAULTS)) == 2),
        ("指令识别", should_forward("/菜单", DEFAULTS)
         and not should_forward("闲聊", DEFAULTS)),
        ("字段嵌套取值", dig({"message": {"text": "hi"}}, "message.text") == "hi"),
    ]
    for name, cond in checks:
        print(("PASS " if cond else "FAIL ") + name)
    print(f"selftest: {sum(c for _, c in checks)}/{len(checks)} passed")
    return 0 if all(c for _, c in checks) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--selftest", action="store_true", help="离线自测")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(selftest())
    sys.exit(serve(load_config(args.config)) or 0)
