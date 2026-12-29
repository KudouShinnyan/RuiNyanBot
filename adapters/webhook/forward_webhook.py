#!/usr/bin/env python3
"""通用 HTTP webhook 转发适配器。

收任意 JSON（字段映射可配），调核心 ruimiao_plugin.py，
secret 必须在 config.json 里设置（为空拒绝启动、拒绝处理，默认关）；
secret 持有者即受信——能冒充任意 user_id（含主人）发指令，
secret 只给可信调用方，不要发进群/公开仓。webhook 无群概念，
不做新群登记，group 字段只是调用方自报的会话键。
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
sys.path.insert(0, os.path.dirname(CORE))
import context_contract as _contract  # noqa: E402
import prompt_state as _prompt  # noqa: E402
import inbound_seen as _seen  # noqa: E402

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
    "owner_ids": [], "admin_ids": [], "trusted_ids": [],
    "group_kinds": {}, "default_group_kind": "acg",
    "default_language": "zh",
    "prompt_state_file": "prompt_state.json",
    "seen_file": "seen.json",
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


def call_core(cfg, text, name, user_id, group, context=None):
    core = cfg.get("core_path") or CORE
    env = dict(os.environ)
    if context is not None:
        env["RUIMIAO_CONTEXT"] = json.dumps(context, ensure_ascii=False)
    p = subprocess.run(
        [sys.executable, core, text, "--name", str(name or "群友"),
         "--user-id", str(user_id or name or "guest"),
         "--group", str(group or "")],
        capture_output=True, text=True, timeout=90, env=env)
    lines = (p.stdout or "").strip().splitlines()
    return json.loads(lines[-1]) if lines else {"ok": False, "error": "核心无输出"}


def handle_payload(cfg, payload):
    fm = cfg["field_map"]
    text = str(dig(payload, fm["text"]) or "").strip()
    name = dig(payload, fm["name"])
    user_id = dig(payload, fm["user_id"]) or name or "guest"
    group = dig(payload, fm["group"])
    # 调用方可在 payload.context 带契约字段（platform/lang/引用/附件等），
    # 缺省 platform=webhook；主人判定仍按本机配置，不信 payload 自称。
    raw_ctx = payload.get("context") if isinstance(payload, dict) else None
    context = _contract.build_context(
        cfg, adapter="webhook",
        platform=(raw_ctx or {}).get("platform") or "webhook",
        user_id=user_id, name=name or "群友",
        group_key=group or f"c2c:{user_id}", is_group=bool(group),
        message_id=(raw_ctx or {}).get("message_id", ""),
        quoted=(raw_ctx or {}).get("quoted"),
        quoted_text=(raw_ctx or {}).get("quoted_text", ""),
        quoted_name=(raw_ctx or {}).get("quoted_name", ""),
        has_quote=bool((raw_ctx or {}).get("has_quote")),
        attachments=(raw_ctx or {}).get("attachments") or [],
        mentions=(raw_ctx or {}).get("mentions") or [],
        menu_lang=(raw_ctx or {}).get("menu_lang"))
    # 入站去重：payload 带 message_id（context.message_id）才去重，
    # 没带不标记（防无 id 请求互杀）
    seen_store = _seen.store_for(cfg, HERE)
    if seen_store.check_and_mark("webhook", "message",
                                 context["group_key"],
                                 context.get("message_id")):
        return {"ok": True, "skipped": True, "duplicate": True}
    store = _prompt.store_for(cfg, HERE)
    pr = store.resolve(context["group_key"], user_id, text,
                       mentioned_bot=bool((raw_ctx or {}).get("mentioned_bot")),
                       has_attachments=bool(context["attachments"]))
    if pr["action"] == "cancel":
        return {"ok": True, "text": "好，取消了。"}
    if pr["action"] == "answer":
        text = pr["text"]
    elif not should_forward(text, cfg):
        return {"ok": True, "skipped": True}
    reply = call_core(cfg, text, name, user_id, group, context)
    store.note_result(context["group_key"], user_id, reply)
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
    import tempfile
    with tempfile.TemporaryDirectory() as _td:
        _cfg = dict(DEFAULTS, secret="x",
                    prompt_state_file=os.path.join(_td, "p.json"))
        _seen = []
        global call_core
        _cc = call_core
        call_core = lambda cfg, text, name, uid, group, context=None: (
            _seen.append((text, context)),
            {"ok": True, "prompt_cmd": "面板", "text": "发UID"})[1]
        try:
            handle_payload(_cfg, {"text": "/面板", "name": "阿明",
                                  "user_id": "u1", "group": "g1"})
            r = handle_payload(_cfg, {"text": "100000001", "name": "阿明",
                                      "user_id": "u1", "group": "g1"})
        finally:
            call_core = _cc
        checks.append(("契约 ctx platform=webhook + 追问回UID命中",
                       _seen[0][1]["platform"] == "webhook"
                       and _seen[1][0] == "/面板 100000001"))
        _cfg2 = dict(_cfg, seen_file=os.path.join(_td, "seen.json"),
                     prompt_state_file=os.path.join(_td, "p2.json"))
        call_core = lambda cfg, text, name, uid, group, context=None: \
            {"ok": True, "text": "好"}
        try:
            _pay = {"text": "/菜单", "name": "阿明", "user_id": "u1",
                    "group": "g1", "context": {"message_id": "w1"}}
            _r1 = handle_payload(_cfg2, _pay)
            _r2 = handle_payload(_cfg2, _pay)
        finally:
            call_core = _cc
        checks.append(("webhook重放去重（带message_id）",
                       _r1.get("text") == "好" and _r2.get("duplicate")))
    for name, cond in checks:
        print(("PASS " if cond else "FAIL ") + name)
    print(f"selftest: {sum(c for _, c in checks)}/{len(checks)} passed")
    return 0 if all(c for _, c in checks) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--selftest", action="store_true", help="离线自测")
    ap.add_argument("--notify-owner", action="store_true",
                    help="webhook 无主人私信通道")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(selftest())
    if args.notify_owner:
        sys.stdin.read()
        print(json.dumps({"status": "not_available",
                          "error": "webhook 无群/私信概念，通知出口请配"
                                   "其他适配器 --notify-owner"},
                         ensure_ascii=False))
        sys.exit(0)
    sys.exit(serve(load_config(args.config)) or 0)
