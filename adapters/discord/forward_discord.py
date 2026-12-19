#!/usr/bin/env python3
"""Discord 适配器（最小骨架，依赖 discord.py）。

流程：监听频道消息 -> 只转发 /、# 指令或关键词（或 @ 机器人）->
调核心 core/ruimiao_plugin.py -> 回复文本/图片。
不含 AI 对话、斜杠命令注册、按钮、主动推送等上层逻辑。

用法：pip install discord.py
  cp config.example.json config.json，填 bot_token 后
  python3 forward_discord.py
并在 Discord 开发者后台给机器人打开 Message Content Intent。
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "core", "ruimiao_plugin.py"))
DEFAULTS = {"bot_token": "", "core_path": "",
            "keywords": ["运势", "签到", "菜单", "海龟汤", "抽卡"],
            "channel_whitelist": []}


def load_cfg():
    cfg = dict(DEFAULTS)
    p = os.path.join(HERE, "config.json")
    if os.path.exists(p):
        cfg.update(json.load(open(p, encoding="utf-8")))
    cfg["bot_token"] = os.environ.get("DISCORD_BOT_TOKEN") or cfg["bot_token"]
    return cfg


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
        print("先在 config.json 填 bot_token（或设环境变量 DISCORD_BOT_TOKEN）")
        return 1
    try:
        import discord
    except ImportError:
        print("需要先 pip install discord.py")
        return 1

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)

    @client.event
    async def on_message(message):
        if message.author.bot:
            return
        if cfg["channel_whitelist"] and \
                message.channel.id not in cfg["channel_whitelist"]:
            return
        text = message.content.strip()
        if client.user and f"<@{client.user.id}>" in text:
            text = text.replace(f"<@{client.user.id}>", "").strip()
        head = text.split()[0] if text else ""
        if not (head[:1] in ("/", "#") or head in cfg["keywords"]):
            return
        try:
            r = call_core(cfg, text, message.author.display_name,
                          message.author.id, message.channel.id)
        except Exception as e:
            r = {"ok": False, "error": str(e)}
        if r.get("image_path") and os.path.exists(r["image_path"]):
            await message.channel.send(
                r.get("text") or None, file=discord.File(r["image_path"]))
        elif r.get("text"):
            await message.channel.send(r["text"][:2000])

    client.run(cfg["bot_token"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
