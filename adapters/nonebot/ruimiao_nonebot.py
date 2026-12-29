"""NoneBot2 插件形态：锐喵秒回指令。

用法：把本文件放进 NoneBot 项目的插件目录（如 src/plugins/），
并在配置里指向 ruimiao-plugin-pack 的核心入口；或把整个包放在
NoneBot 项目旁，默认按相对路径找 ../../core/ruimiao_plugin.py。
NoneBot 配置项（.env）：RUIMIAO_CORE=/path/to/RuiNyanBot/core/ruimiao_plugin.py
                     RUIMIAO_KEYWORDS=运势,签到,菜单（可选）
                     RUIMIAO_APPROVED_GROUPS=群号,群号（批准群；空=群消息
                       全部无视、默认关；批准账本 approved 即时生效）
                     RUIMIAO_OWNER_IDS=QQ号（主人，is_owner）
                     RUIMIAO_TRUSTED_IDS=QQ号（信任名单）
                     RUIMIAO_PRIVATE_WHITELIST=QQ号（显式私聊名单；
                       私聊只主人+信任+此名单，空不全放行）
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


def _core_modules():
    sys.path.insert(0, os.path.dirname(core_path()))
    import context_contract
    import inbound_seen
    import prompt_state
    return context_contract, prompt_state, inbound_seen


def _env_ids(name):
    return [x.strip() for x in os.environ.get(name, "").split(",")
            if x.strip()]


def _cfg():
    return {"owner_ids": _env_ids("RUIMIAO_OWNER_IDS"),
            "trusted_ids": _env_ids("RUIMIAO_TRUSTED_IDS"),
            "private_whitelist": _env_ids("RUIMIAO_PRIVATE_WHITELIST"),
            "group_approvals_file":
                os.environ.get("RUIMIAO_GROUP_APPROVALS_FILE", ""),
            "owner_notify_file":
                os.environ.get("RUIMIAO_OWNER_NOTIFY_FILE", "")}


def approved_group(group):
    """批准群判定：RUIMIAO_APPROVED_GROUPS∪账本 approved；
    空=无批准群（默认关）。私聊（group 为空）走 private_allowed。"""
    if not group:
        return True
    contract, _, _ = _core_modules()
    return contract.is_approved_group(
        _cfg(), HERE, "qq", "nonebot",
        _env_ids("RUIMIAO_APPROVED_GROUPS"), group)


def private_allowed(user_id):
    contract, _, _ = _core_modules()
    return contract.private_allowed(_cfg(), [user_id])


def build_context(name, user_id, group):
    contract, _, _ = _core_modules()
    cfg = _cfg()
    return contract.build_context(
        cfg, adapter="nonebot", platform="qq", user_id=user_id, name=name,
        group_key=group or f"c2c:{user_id}", is_group=bool(group))


def call_core_sync(text, name, user_id, group, context=None):
    env = dict(os.environ)
    if context is not None:
        env["RUIMIAO_CONTEXT"] = json.dumps(context, ensure_ascii=False)
    p = subprocess.run(
        [sys.executable, core_path(), text, "--name", str(name),
         "--user-id", str(user_id), "--group", str(group or "")],
        capture_output=True, text=True, timeout=90, env=env)
    lines = (p.stdout or "").strip().splitlines()
    return json.loads(lines[-1]) if lines else {"ok": False}


async def call_core(text, name, user_id, group, context=None):
    return await asyncio.to_thread(call_core_sync, text, name, user_id,
                                   group, context)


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
            group = getattr(event, "group_id", None)
            if group and not approved_group(group):
                contract, _, _ = _core_modules()
                contract.register_unapproved(
                    _cfg(), HERE, "qq", "nonebot", group,
                    getattr(event, "group_name", "") or "")
                return False
            if not group and not private_allowed(event.get_user_id()):
                return False  # 私聊陌生人全丢弃
            text = event.get_plaintext()
            if should_forward(text, KEYWORDS):
                return True
            # 追问答案（不带斜杠）也要进来，如 /面板 后回 UID
            _, prompt_state, _ = _core_modules()
            store = prompt_state.PromptStore(
                os.environ.get("RUIMIAO_PROMPT_STATE")
                or os.path.join(HERE, "prompt_state.json"))
            group = getattr(event, "group_id", None)
            key = group or f"c2c:{event.get_user_id()}"
            rec = store.peek(key, event.get_user_id())
            return bool(rec and prompt_state.valid_answer(rec["cmd"],
                                                          text.strip()))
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
        if group and not approved_group(group):
            return  # 未批准群无视（rule 已登记）
        if not group and not private_allowed(event.get_user_id()):
            return
        _, prompt_state, inbound_seen = _core_modules()
        store = inbound_seen.SeenStore(
            os.environ.get("RUIMIAO_SEEN_FILE")
            or os.path.join(HERE, "seen.json"))
        if store.check_and_mark(
                "nonebot", "message",
                group or f"c2c:{event.get_user_id()}",
                getattr(event, "message_id", None)):
            return  # 重放去重
        context = build_context(name, event.get_user_id(), group)
        store = prompt_state.PromptStore(
            os.environ.get("RUIMIAO_PROMPT_STATE")
            or os.path.join(HERE, "prompt_state.json"))
        pr = store.resolve(context["group_key"], event.get_user_id(), text,
                           mentioned_bot=bool(getattr(event, "to_me", False)))
        if pr["action"] == "cancel":
            await matcher.finish("好，取消了。")
        if pr["action"] == "answer":
            text = pr["text"]
        reply = await call_core(text, name, event.get_user_id(), group,
                                context)
        store.note_result(context["group_key"], event.get_user_id(), reply)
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


def selftest():
    os.environ.pop("RUIMIAO_APPROVED_GROUPS", None)
    for _k in ("RUIMIAO_TRUSTED_IDS", "RUIMIAO_PRIVATE_WHITELIST",
               "RUIMIAO_OWNER_IDS"):
        os.environ.pop(_k, None)
    checks = [
        ("空白名单群无视、私聊陌生人丢弃",
         not approved_group(12345) and not private_allowed(20001)),
    ]
    os.environ["RUIMIAO_APPROVED_GROUPS"] = "12345,678"
    os.environ["RUIMIAO_OWNER_IDS"] = "20001"
    try:
        ctx = build_context("阿明", 20001, 12345)
        checks.append(("批准群放行+契约ctx platform=qq/主人+私聊主人放行",
                       approved_group(12345) and ctx["platform"] == "qq"
                       and ctx["adapter"] == "nonebot" and ctx["is_owner"]
                       and private_allowed(20001)))
    finally:
        os.environ.pop("RUIMIAO_APPROVED_GROUPS", None)
        os.environ.pop("RUIMIAO_OWNER_IDS", None)
    for name, cond in checks:
        print(("PASS " if cond else "FAIL ") + name)
    print(f"selftest: {sum(c for _, c in checks)}/{len(checks)} passed")
    return 0 if all(c for _, c in checks) else 1


if __name__ == "__main__":
    if "--notify-owner" in sys.argv:
        sys.stdin.read()
        print(json.dumps({"status": "not_available",
                          "error": "NoneBot 插件形态无独立进程发主人"
                                   "私信，通知出口请配其他适配器"},
                         ensure_ascii=False))
        sys.exit(0)
    sys.exit(selftest() if "--selftest" in sys.argv else 0)
