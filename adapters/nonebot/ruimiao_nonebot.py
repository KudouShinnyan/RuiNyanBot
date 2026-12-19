"""NoneBot2 插件形态：锐喵秒回指令。

用法：把本文件放进 NoneBot 项目的插件目录（如 src/plugins/），
并在配置里指向 ruimiao-plugin-pack 的核心入口；或把整个包放在
NoneBot 项目旁，默认按相对路径找 ../../core/ruimiao_plugin.py。
NoneBot 配置项（.env）：RUIMIAO_CORE=/path/to/RuiNyanBot/core/ruimiao_plugin.py
                     RUIMIAO_KEYWORDS=运势,签到,菜单（可选）
无 NoneBot 环境时本文件可被 import 做逻辑单测（matcher 部分自动跳过）。
"""
import asyncio
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CORE = os.path.normpath(os.path.join(HERE, "..", "..", "core", "ruimiao_plugin.py"))
KEYWORDS = ["运势", "签到", "菜单", "海龟汤", "抽卡"]


def core_path():
    return os.environ.get("RUIMIAO_CORE") or DEFAULT_CORE


def should_forward(text, keywords=None):
    text = (text or "").strip()
    if not text:
        return False
    if text.startswith("/") or text.startswith("／"):
        return True
    first = text.split()[0] if text.split() else ""
    return first in (keywords or KEYWORDS)


def call_core_sync(text, name, user_id, group):
    p = subprocess.run(
        [sys.executable, core_path(), text, "--name", str(name),
         "--user-id", str(user_id), "--group", str(group or "")],
        capture_output=True, text=True, timeout=90)
    lines = (p.stdout or "").strip().splitlines()
    return json.loads(lines[-1]) if lines else {"ok": False}


async def call_core(text, name, user_id, group):
    return await asyncio.to_thread(call_core_sync, text, name, user_id, group)


try:
    from nonebot import on_message, get_driver
    from nonebot.adapters import Event
    from nonebot.rule import Rule

    cfg = get_driver().config
    _kw = getattr(cfg, "ruimiao_keywords", None)
    if _kw:
        KEYWORDS = [k.strip() for k in str(_kw).split(",") if k.strip()]

    async def _rule(event: Event) -> bool:
        try:
            return should_forward(event.get_plaintext(), KEYWORDS)
        except Exception:
            return False

    matcher = on_message(rule=Rule(_rule), priority=50, block=True)

    @matcher.handle()
    async def _(event: Event):
        text = event.get_plaintext().strip()
        sender = getattr(event, "sender", None)
        name = (getattr(sender, "card", None)
                or getattr(sender, "nickname", None)
                or str(event.get_user_id()))
        group = getattr(event, "group_id", None)
        reply = await call_core(text, name, event.get_user_id(), group)
        if reply.get("text"):
            msg = reply["text"]
            if reply.get("image_path"):
                # OneBot v11 适配器可用 MessageSegment.image；
                # 其他适配器退化为文本路径提示。
                try:
                    from nonebot.adapters.onebot.v11 import MessageSegment
                    await matcher.send(MessageSegment.image(
                        "file://" + reply["image_path"]))
                except Exception:
                    msg += f"\n（图片：{reply['image_path']}）"
            await matcher.finish(msg)
except ImportError:
    matcher = None  # 无 NoneBot 环境：仅逻辑函数可用
