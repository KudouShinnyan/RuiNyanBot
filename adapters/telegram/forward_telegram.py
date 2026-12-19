#!/usr/bin/env python3
"""Telegram 适配器（最小骨架，纯标准库长轮询）。

流程：getUpdates 收消息 -> 只转发 /、# 指令或关键词 -> 调核心
core/ruimiao_plugin.py -> sendMessage / sendPhoto 发回。
不含 AI 对话、按钮菜单、主动推送等上层逻辑，需要的自己在骨架上加。

用法：cp config.example.json config.json，填 bot_token 后
  python3 forward_telegram.py
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "core", "ruimiao_plugin.py"))
DEFAULTS = {"bot_token": "", "core_path": "", "keywords": ["运势", "签到", "菜单"],
            "chat_whitelist": []}


def load_cfg():
    cfg = dict(DEFAULTS)
    p = os.path.join(HERE, "config.json")
    if os.path.exists(p):
        cfg.update(json.load(open(p, encoding="utf-8")))
    cfg["bot_token"] = os.environ.get("TELEGRAM_BOT_TOKEN") or cfg["bot_token"]
    return cfg


def api(cfg, method, params=None, timeout=35):
    url = f"https://api.telegram.org/bot{cfg['bot_token']}/{method}"
    data = urllib.parse.urlencode(params or {}).encode()
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def call_core(cfg, text, name, user_id, group):
    core = cfg.get("core_path") or CORE
    p = subprocess.run([sys.executable, core, text, "--name", str(name),
                        "--user-id", str(user_id), "--group", str(group)],
                       capture_output=True, text=True, timeout=60)
    lines = (p.stdout or "").strip().splitlines()
    return json.loads(lines[-1]) if lines else {"ok": False, "error": "核心无输出"}


def main():
    cfg = load_cfg()
    if not cfg["bot_token"] or cfg["bot_token"].startswith("YOUR_"):
        print("先在 config.json 填 bot_token（或设环境变量 TELEGRAM_BOT_TOKEN）")
        return 1
    offset = None
    print("Telegram 适配器长轮询中，Ctrl-C 退出")
    while True:
        try:
            resp = api(cfg, "getUpdates",
                       {"timeout": 30, **({"offset": offset} if offset else {})})
        except Exception as e:
            print("getUpdates 失败，5 秒后重试：", e)
            time.sleep(5)
            continue
        for upd in resp.get("result", []):
            offset = upd["update_id"] + 1
            msg = upd.get("message") or {}
            text = (msg.get("text") or "").strip()
            chat_id = (msg.get("chat") or {}).get("id")
            if not text or chat_id is None:
                continue
            if cfg["chat_whitelist"] and chat_id not in cfg["chat_whitelist"]:
                continue
            # 群里指令常带 @BotName 后缀，剥掉再判断
            head = text.split()[0].split("@")[0]
            if not (head[:1] in ("/", "#") or head in cfg["keywords"]):
                continue
            sender = msg.get("from") or {}
            name = sender.get("first_name") or "群友"
            try:
                r = call_core(cfg, head + text[len(text.split()[0]):],
                              name, sender.get("id"), chat_id)
            except Exception as e:
                r = {"ok": False, "error": str(e)}
            if r.get("text"):
                api(cfg, "sendMessage", {"chat_id": chat_id, "text": r["text"][:4000]})
            # 带图时用 sendPhoto 上传本地文件（multipart，略：按需补）
            if r.get("image_path"):
                api(cfg, "sendMessage",
                    {"chat_id": chat_id, "text": f"（图片文件：{r['image_path']}）"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
