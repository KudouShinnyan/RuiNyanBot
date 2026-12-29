#!/usr/bin/env python3
"""OneBot v11 HTTP 转发适配器（go-cqhttp / NapCat / Gensokyo）。

模式 A（默认）：起本地 HTTP 服务接收 OneBot HTTP 上报事件，
  在 go-cqhttp/NapCat 配置里把 post 地址指到 http://本机:端口/ 即可。
模式 B（--poll）：用 go-cqhttp 私有扩展 get_updates 长轮询拉事件
  （NapCat/Gensokyo 无此接口，请用模式 A 或 WS 适配器）。

收到群/私聊消息 -> 提取纯文本（剥 CQ 码与 @机器人）-> 只转发斜杠指令
或配置关键词 -> 调核心 ruimiao_plugin.py -> send_group_msg/send_private_msg 发回。
纯标准库。配置见 config.example.json，复制为 config.json 后改。
共享口径见 ../../COMMON.md；离线自测：--selftest。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "..", "core", "ruimiao_plugin.py"))
sys.path.insert(0, os.path.dirname(CORE))
import context_contract as _contract  # noqa: E402  上下文契约单一定义
import prompt_state as _prompt  # noqa: E402  秒回追问共享实现
import inbound_seen as _seen  # noqa: E402

DEFAULTS = {
    "api_base": "http://127.0.0.1:5700",
    "access_token": "",
    "listen_host": "127.0.0.1",
    "listen_port": 5701,
    "self_id": "",
    "group_whitelist": [],          # 批准群号列表；空=没有批准群，群消息全部无视（默认关）
    "keywords": ["运势", "签到", "菜单", "海龟汤", "抽卡"],
    "trigger_prefix": "/",          # 斜杠指令前缀；空字符串=任意文本都转发
    "core_path": "",                # 留空=包内核心入口
    "nickname_map": {},             # QQ号 -> 昵称（@ 改昵称显示）
    "owner_ids": [], "trusted_ids": [], "admin_ids": [],
    "group_kinds": {}, "default_group_kind": "acg",
    "default_language": "zh",
    "prompt_state_file": "prompt_state.json",
    "private_whitelist": [],       # 私聊只主人+信任+此名单，空不全放行
    "seen_file": "seen.json",
    "delivery_log": "delivery_log.jsonl",
    "group_approvals_file": "",
    "owner_notify_file": "",
}


class DeliveryLog(_contract.DeliveryLog):
    def __init__(self, path):
        super().__init__(path, base_dir=HERE)


def _log(cfg):
    return DeliveryLog(cfg.get("delivery_log") or "delivery_log.jsonl")


def send_msg(cfg, action, params, inbound_id=None):
    """发送+投递去重：key 带入站 id 与内容哈希。"""
    group = params.get("group_id") or f"c2c:{params.get('user_id')}"
    kind = "image" if "[CQ:image" in str(params.get("message", "")) \
        else "text"
    key = _contract.dedup_key("onebot-http", kind, group, inbound_id, 0,
                              str(params.get("message", "")))
    log = _log(cfg)
    if log.seen(key):
        return {"skipped": "duplicate", "dedup_key": key}
    try:
        resp = api_call(cfg, action, params)
    except Exception as e:
        log.record(dedup_key=key, status="unknown", error=str(e)[:300])
        raise
    mid = ((resp or {}).get("data") or {}).get("message_id")
    log.record(dedup_key=key, status="sent", message_id=mid)
    return resp

# 异步指令：后台慢慢做，桥接层已处理，不触发「刚才没响应」误报。
# B站链接自动解析默认关闭（见 ../../COMMON.md），显式 /B站解析 才解析。
ASYNC_COMMANDS = ("说", "说话", "语音回", "唱歌", "编曲", "唱歌编曲",
                  "生图", "生视频", "画图", "改图", "面板", "深渊",
                  "speak", "sing", "arrange", "歌う", "編曲")


def command_head(text):
    t = (text or "").strip().replace("／", "/")
    if t[:1] in ("/", "#"):
        t = t[1:].strip()
    return t.split()[0] if t.split() else ""


def is_async_command(text):
    head = command_head(text)
    return any(head == c or head.startswith(c) for c in ASYNC_COMMANDS)


def wait_hint_text(can_proactive=True):
    base = "收到啦，这个要花一点时间，做好了马上发出来，稍等一下哦。"
    if can_proactive:
        return base
    return base + "要是等太久还没发出来就是回复窗口过了，再 @ 我一下就行。"


def load_config(path):
    cfg = dict(DEFAULTS)
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def extract_text(event, self_id="", nickname_map=None):
    """从 OneBot 事件提取纯文本：支持消息段数组与 CQ 码字符串。"""
    msg = event.get("message", "")
    parts = []
    if isinstance(msg, list):
        for seg in msg:
            t = seg.get("type")
            if t == "text":
                parts.append(seg.get("data", {}).get("text", ""))
            elif t == "at":
                qq = str(seg.get("data", {}).get("qq", ""))
                if self_id and qq == str(self_id):
                    continue  # @机器人 本身剥掉
                nick = seg.get("data", {}).get("name") or \
                    (nickname_map or {}).get(qq)
                parts.append(f"@{nick} " if nick else f"@{qq} ")
    else:
        text = str(msg)
        if self_id:
            text = re.sub(r"\[CQ:at,qq=%s\]" % re.escape(str(self_id)), "", text)
        text = re.sub(r"\[CQ:[^\]]+\]", "", text)
        parts.append(text)
    return "".join(parts).strip()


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
        [sys.executable, core, text, "--name", str(name),
         "--user-id", str(user_id), "--group", str(group or "")],
        env=env,
        capture_output=True, text=True, timeout=90)
    lines = (p.stdout or "").strip().splitlines()
    if lines:
        return json.loads(lines[-1])
    return {"ok": False, "error": "核心无输出"}


def api_call(cfg, action, params):
    url = cfg["api_base"].rstrip("/") + "/" + action
    data = json.dumps(params).encode()
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    if cfg.get("access_token"):
        req.add_header("Authorization", "Bearer " + cfg["access_token"])
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())



def event_context(cfg, event, self_id, adapter):
    """OneBot 事件 -> 契约 context（引用/附件/mentions 从消息段提取）。"""
    msg = event.get("message", "")
    quoted, attachments, mentions = None, [], []
    if isinstance(msg, list):
        for seg in msg:
            t, data = seg.get("type"), seg.get("data") or {}
            if t == "reply":
                quoted = {"message_id": data.get("id")}
            elif t in ("image", "record", "video", "file"):
                attachments.append({"type": t, "file": data.get("file", ""),
                                    "url": data.get("url", "")})
            elif t == "at":
                mentions.append({"uid": data.get("qq"),
                                 "name": data.get("name") or ""})
    else:
        m = re.search(r"\[CQ:reply,id=(\d+)\]", str(msg))
        if m:
            quoted = {"message_id": m.group(1)}
        mentions = [{"uid": q, "name": ""}
                    for q in re.findall(r"\[CQ:at,qq=(\d+)", str(msg))]
        attachments = [{"type": t, "file": f} for t, f in re.findall(
            r"\[CQ:(image|record|video|file),file=([^,\]]+)", str(msg))]
    sender = event.get("sender", {}) or {}
    is_group = event.get("message_type") == "group"
    return _contract.build_context(
        cfg, adapter=adapter, platform="qq", user_id=event.get("user_id"),
        name=sender.get("card") or sender.get("nickname") or "群友",
        group_key=event.get("group_id") if is_group
        else f"c2c:{event.get('user_id')}",
        is_group=is_group, message_id=event.get("message_id"),
        quoted=quoted, has_quote=bool(quoted), attachments=attachments,
        mentions=mentions, extra={"group_id": event.get("group_id")})


def prompt_step(cfg, context, user_id, text, self_id=""):
    return _prompt.store_for(cfg, HERE).resolve(
        context["group_key"], user_id, text,
        mentioned_bot=any(str(m.get("uid")) == str(self_id)
                          for m in context.get("mentions") or []),
        has_attachments=bool(context.get("attachments")))


def note_prompt(cfg, context, user_id, result):
    _prompt.store_for(cfg, HERE).note_result(
        context["group_key"], user_id, result)


def handle_event(cfg, event):
    if event.get("post_type") == "notice" and \
            event.get("notice_type") == "group_increase" and \
            str(event.get("user_id")) == str(
                cfg.get("self_id") or event.get("self_id") or ""):
        # 自己被拉入新群：未批准登记，群里安静
        if not _contract.is_approved_group(
                cfg, HERE, "qq", "onebot-http",
                cfg.get("group_whitelist", []), event.get("group_id")):
            _contract.register_unapproved(
                cfg, HERE, "qq", "onebot-http", event.get("group_id"),
                event.get("group_name") or "")
        return None
    if event.get("post_type") != "message":
        return None
    self_id = cfg.get("self_id") or event.get("self_id", "")
    text = extract_text(event, self_id, cfg.get("nickname_map"))
    user_id = event.get("user_id")
    group_id = event.get("group_id")
    if event.get("message_type") == "group":
        if not _contract.is_approved_group(
                cfg, HERE, "qq", "onebot-http",
                cfg.get("group_whitelist", []), group_id):
            _contract.register_unapproved(
                cfg, HERE, "qq", "onebot-http", group_id,
                (event.get("sender") or {}).get("group_name")
                or event.get("group_name") or "")
            return None  # 未批准群登记后安静
    elif not _contract.private_allowed(cfg, [user_id]):
        return None  # 私聊只主人+信任+显式名单
    store = _seen.store_for(cfg, HERE)
    if store.check_and_mark("onebot-http", "message",
                            group_id if event.get("message_type") == "group"
                            else f"c2c:{user_id}",
                            event.get("message_id")):
        return None
    context = event_context(cfg, event, self_id, "onebot-http")
    pr = prompt_step(cfg, context, user_id, text, self_id)
    if pr["action"] == "cancel":
        act = "send_group_msg" if event.get("message_type") == "group" \
            else "send_private_msg"
        key = "group_id" if act == "send_group_msg" else "user_id"
        return send_msg(cfg, act, {key: group_id if key == "group_id"
                                   else user_id, "message": "好，取消了。"},
                        inbound_id=event.get("message_id"))
    if pr["action"] == "answer":
        text = pr["text"]
    elif not should_forward(text, cfg):
        return None
    sender = event.get("sender", {}) or {}
    name = sender.get("card") or sender.get("nickname") or str(user_id)
    reply = call_core(cfg, text, name, user_id, group_id, context)
    note_prompt(cfg, context, user_id, reply)
    try:
        sys.path.insert(0, os.path.dirname(CORE)); import reserved_qq
        for a in reserved_qq.collect(reply, group_id):
            api_call(cfg, a["action"], a["params"])
    except Exception as e:
        print("reserved action error:", e, file=sys.stderr)
    if not reply.get("ok") and not reply.get("text"):
        return None
    msg = reply.get("text", "")
    if reply.get("image_path"):
        msg += f"\n[CQ:image,file=file://{reply['image_path']}]"
    if event.get("message_type") == "group":
        return send_msg(cfg, "send_group_msg",
                        {"group_id": group_id, "message": msg},
                        inbound_id=event.get("message_id"))
    return send_msg(cfg, "send_private_msg",
                    {"user_id": user_id, "message": msg},
                    inbound_id=event.get("message_id"))


def serve(cfg):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                event = json.loads(body.decode() or "{}")
                handle_event(cfg, event)
            except Exception as e:
                print("handle error:", e, file=sys.stderr)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def log_message(self, *a):
            pass

    srv = HTTPServer((cfg["listen_host"], int(cfg["listen_port"])), Handler)
    print(f"listening on {cfg['listen_host']}:{cfg['listen_port']}")
    srv.serve_forever()


def poll(cfg):
    offset = 0
    while True:
        try:
            resp = api_call(cfg, "get_updates",
                            {"offset": offset, "timeout": 30})
            for event in resp.get("data", []) or []:
                offset = max(offset, int(event.get("update_id", 0)) + 1)
                try:
                    handle_event(cfg, event)
                except Exception as e:
                    print("handle error:", e, file=sys.stderr)
        except Exception as e:
            print("poll error:", e, file=sys.stderr)
            import time
            time.sleep(5)


def selftest():
    cfg = dict(DEFAULTS, nickname_map={"20001": "阿明"})
    ev = {"message": [{"type": "at", "data": {"qq": "10000"}},
                      {"type": "text", "data": {"text": "/敲 "}},
                      {"type": "at", "data": {"qq": "20001"}}]}
    # 白名单默认关：空名单群消息无视、批准群放行、私聊陌生人丢弃（桩掉核心与 API）
    global call_core, api_call
    _cc, _ac = call_core, api_call
    call_core = lambda *a: {"ok": True, "text": "好"}
    api_call = lambda cfg_, act, params: {"action": act, "params": params}
    import tempfile as _tf0
    _td0 = _tf0.mkdtemp()
    _base = dict(DEFAULTS, seen_file=os.path.join(_td0, "seen.json"),
                 delivery_log=os.path.join(_td0, "delivery.jsonl"),
                 group_approvals_file=os.path.join(_td0, "appr.json"),
                 owner_notify_file=os.path.join(_td0, "notify.json"),
                 prompt_state_file=os.path.join(_td0, "p.json"))
    gev = {"post_type": "message", "message_type": "group", "group_id": 555,
           "message_id": 1,
           "user_id": 20001, "message": "/菜单", "sender": {"nickname": "阿明"}}
    pev = dict(gev, message_type="private")
    try:
        wl_checks = [
            ("空白名单群消息无视", handle_event(dict(_base), gev) is None),
            ("批准群放行", (handle_event(dict(_base, group_whitelist=[555]), gev)
                            or {}).get("action") == "send_group_msg"),
            ("未批准群无视", handle_event(dict(_base, group_whitelist=[999]), gev) is None),
            ("私聊陌生人丢弃、主人放行",
             handle_event(dict(_base), pev) is None
             and (handle_event(dict(_base, owner_ids=[20001]), pev)
                  or {}).get("action") == "send_private_msg"),
        ]
    finally:
        call_core, api_call = _cc, _ac
    checks = wl_checks + [
        ("@自己删掉+昵称", extract_text(ev, "10000", cfg["nickname_map"])
         == "/敲 @阿明"),
        ("指令识别", should_forward("/菜单", cfg)
         and should_forward("运势", cfg)
         and not should_forward("闲聊", cfg)),
        ("异步指令名单", is_async_command("/唱歌 主题")
         and not is_async_command("/菜单")),
        ("等待提示口径", "再 @ 我一下" in wait_hint_text(False)
         and "回复窗口" not in wait_hint_text(True)),
    ]
    _ctx = event_context(dict(DEFAULTS, owner_ids=[20001]),
                         dict(gev, message=[
                             {"type": "reply", "data": {"id": "5"}},
                             {"type": "at", "data": {"qq": "10000"}},
                             {"type": "image", "data": {
                                 "file": "a.png",
                                 "url": "https://example.invalid/a.png"}}]),
                         "10000", "onebot-http")
    checks += [
        ("契约 ctx：platform=qq/主人/引用附件",
         _ctx["platform"] == "qq" and _ctx["adapter"] == "onebot-http"
         and _ctx["is_owner"] and _ctx["has_quote"]
         and _ctx["image_url"].endswith("a.png")),
    ]
    import tempfile
    with tempfile.TemporaryDirectory() as _td:
        _pcfg = dict(DEFAULTS, group_whitelist=[555],
                     prompt_state_file=os.path.join(_td, "p.json"))
        note_prompt(_pcfg, _ctx, 20001, {"prompt_cmd": "面板"})
        checks.append(("追问：/面板后回UID命中",
                       prompt_step(_pcfg, _ctx, 20001, "100000001")["text"]
                       == "/面板 100000001"))
        note_prompt(_pcfg, _ctx, 20001, {"prompt_cmd": "面板"})
        checks.append(("追问后@走AI不被吞",
                       prompt_step(_pcfg, _ctx, 20001, "@锐喵 看看",
                                   self_id="10000")["action"] == "ai"))
    for name, cond in checks:
        print(("PASS " if cond else "FAIL ") + name)
    print(f"selftest: {sum(c for _, c in checks)}/{len(checks)} passed")
    return 0 if all(c for _, c in checks) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--poll", action="store_true", help="get_updates 长轮询模式")
    ap.add_argument("--selftest", action="store_true", help="离线自测")
    ap.add_argument("--notify-owner", action="store_true",
                    help="stdin 读正文发主人私信")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(selftest())
    cfg = load_config(args.config)
    if args.notify_owner:
        text = sys.stdin.read().strip()
        owners = list(cfg.get("owner_ids", []) or cfg.get("admin_ids", []))
        if not owners or not text:
            print(json.dumps({"status": "not_configured"},
                             ensure_ascii=False)); sys.exit(0)
        try:
            send_msg(cfg, "send_private_msg",
                     {"user_id": owners[0], "message": text})
            print(json.dumps({"status": "sent"}, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"status": "failed",
                              "error": type(e).__name__},
                             ensure_ascii=False))
        sys.exit(0)
    poll(cfg) if args.poll else serve(cfg)
