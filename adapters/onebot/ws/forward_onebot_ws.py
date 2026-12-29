#!/usr/bin/env python3
"""OneBot v11 正向 WebSocket 转发适配器（NapCat / Gensokyo 常用）。

纯标准库最小 WS 客户端：握手 + 帧编解码（客户端帧掩码、ping/pong、
分片重组）。连上 OneBot 的 WS 地址后收事件、发动作，逻辑与 HTTP 版一致：
提取纯文本 -> 只转发斜杠指令/关键词 -> 调核心 -> send_group_msg 发回。
配置见 config.example.json，复制为 config.json 后改。
共享口径见 ../../COMMON.md；离线自测：--selftest。
"""
import argparse
import base64
import hashlib
import json
import os
import re
import socket
import struct
import subprocess
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "..", "core", "ruimiao_plugin.py"))
sys.path.insert(0, os.path.dirname(CORE))
import context_contract as _contract  # noqa: E402  上下文契约单一定义
import prompt_state as _prompt  # noqa: E402  秒回追问共享实现
import inbound_seen as _seen  # noqa: E402
import threading
import time
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

DEFAULTS = {
    "ws_url": "ws://127.0.0.1:3001",
    "access_token": "",
    "self_id": "",
    "group_whitelist": [],          # 批准群号列表；空=没有批准群，群消息全部无视（默认关）
    "keywords": ["运势", "签到", "菜单", "海龟汤", "抽卡"],
    "trigger_prefix": "/",
    "core_path": "",
    "nickname_map": {},
    "owner_ids": [], "trusted_ids": [], "admin_ids": [],
    "group_kinds": {}, "default_group_kind": "acg",
    "default_language": "zh",
    "prompt_state_file": "prompt_state.json",
    "private_whitelist": [],
    "seen_file": "seen.json",
    "delivery_log": "delivery_log.jsonl",
    "group_approvals_file": "",
    "owner_notify_file": "",
}


class DeliveryLog(_contract.DeliveryLog):
    def __init__(self, path):
        super().__init__(path, base_dir=HERE)


def send_action(cfg, ws, action, params, inbound_id=None):
    group = params.get("group_id") or f"c2c:{params.get('user_id')}"
    kind = "image" if "[CQ:image" in str(params.get("message", "")) \
        else "text"
    key = _contract.dedup_key("onebot-ws", kind, group, inbound_id, 0,
                              str(params.get("message", "")))
    log = DeliveryLog(cfg.get("delivery_log") or "delivery_log.jsonl")
    if log.seen(key):
        return {"skipped": "duplicate", "dedup_key": key}
    try:
        ws.send_text(json.dumps({"action": action, "params": params,
                                 "echo": "ruinyanbot"},
                                ensure_ascii=False))
    except Exception as e:
        log.record(dedup_key=key, status="unknown", error=str(e)[:300])
        raise
    log.record(dedup_key=key, status="sent")
    return {"action": action, "params": params}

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


# ---------------------------------------------------------------- WS 帧
def encode_frame(payload, opcode=0x1, mask_key=None):
    """编码客户端帧（必须掩码）。payload: bytes。"""
    if isinstance(payload, str):
        payload = payload.encode()
    mask_key = mask_key or os.urandom(4)
    header = bytearray([0x80 | opcode])
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header += struct.pack(">H", n)
    else:
        header.append(0x80 | 127)
        header += struct.pack(">Q", n)
    header += mask_key
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return bytes(header) + masked


def decode_frame(buf):
    """从缓冲区解一帧，返回 (opcode, payload_bytes, 剩余buf)；不完整返回 None。"""
    if len(buf) < 2:
        return None
    b0, b1 = buf[0], buf[1]
    fin, opcode = bool(b0 & 0x80), b0 & 0x0F
    masked, n = bool(b1 & 0x80), b1 & 0x7F
    pos = 2
    if n == 126:
        if len(buf) < pos + 2:
            return None
        n = struct.unpack(">H", buf[pos:pos + 2])[0]
        pos += 2
    elif n == 127:
        if len(buf) < pos + 8:
            return None
        n = struct.unpack(">Q", buf[pos:pos + 8])[0]
        pos += 8
    mask_key = None
    if masked:
        if len(buf) < pos + 4:
            return None
        mask_key = buf[pos:pos + 4]
        pos += 4
    if len(buf) < pos + n:
        return None
    payload = bytearray(buf[pos:pos + n])
    if mask_key:
        for i in range(n):
            payload[i] ^= mask_key[i % 4]
    return fin, opcode, bytes(payload), buf[pos + n:]


class WSClient:
    def __init__(self, url, token=""):
        u = urllib.parse.urlparse(url)
        self.host, self.port = u.hostname, u.port or 80
        self.path = u.path or "/"
        if u.query:
            self.path += "?" + u.query
        self.token = token
        self.sock = None
        self.buf = b""
        self.fragments = []

    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [f"GET {self.path} HTTP/1.1",
                 f"Host: {self.host}:{self.port}",
                 "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}",
                 "Sec-WebSocket-Version: 13"]
        if self.token:
            lines.append(f"Authorization: Bearer {self.token}")
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("握手时连接关闭")
            resp += chunk
        head, self.buf = resp.split(b"\r\n\r\n", 1)
        if b" 101" not in head.split(b"\r\n")[0]:
            raise ConnectionError(f"握手失败: {head.splitlines()[0]!r}")
        expect = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        if expect.encode() not in head:
            raise ConnectionError("Sec-WebSocket-Accept 校验失败")
        self.sock.settimeout(None)

    def send_text(self, text):
        self.sock.sendall(encode_frame(text))

    def recv_text(self):
        """收一条完整文本消息；自动回 pong；连接关闭返回 None。"""
        while True:
            frame = decode_frame(self.buf)
            if frame is None:
                chunk = self.sock.recv(65536)
                if not chunk:
                    return None
                self.buf += chunk
                continue
            fin, opcode, payload, self.buf = frame
            if opcode == 0x9:      # ping
                self.sock.sendall(encode_frame(payload, opcode=0xA))
                continue
            if opcode == 0x8:      # close
                return None
            if opcode in (0x1, 0x2, 0x0):
                self.fragments.append(payload)
                if fin:
                    data = b"".join(self.fragments)
                    self.fragments = []
                    return data.decode("utf-8", "replace")


# ---------------------------------------------------------------- 业务
def extract_text(event, self_id="", nickname_map=None):
    msg = event.get("message", "")
    parts = []
    if isinstance(msg, list):
        for seg in msg:
            if seg.get("type") == "text":
                parts.append(seg.get("data", {}).get("text", ""))
            elif seg.get("type") == "at":
                qq = str(seg.get("data", {}).get("qq", ""))
                if not (self_id and qq == str(self_id)):
                    nick = seg.get("data", {}).get("name") or \
                        (nickname_map or {}).get(qq)
                    parts.append(f"@{nick} " if nick else f"@{qq} ")
    else:
        text = str(msg)
        if self_id:
            text = re.sub(r"\[CQ:at,qq=%s\]" % re.escape(str(self_id)), "", text)
        parts.append(re.sub(r"\[CQ:[^\]]+\]", "", text))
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
    return json.loads(lines[-1]) if lines else {"ok": False}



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


def handle_event(cfg, ws, event):
    if event.get("post_type") == "notice" and \
            event.get("notice_type") == "group_increase" and \
            str(event.get("user_id")) == str(
                cfg.get("self_id") or event.get("self_id") or ""):
        if not _contract.is_approved_group(
                cfg, HERE, "qq", "onebot-ws",
                cfg.get("group_whitelist", []), event.get("group_id")):
            _contract.register_unapproved(
                cfg, HERE, "qq", "onebot-ws", event.get("group_id"),
                event.get("group_name") or "")
        return
    if event.get("post_type") != "message":
        return
    self_id = cfg.get("self_id") or event.get("self_id", "")
    text = extract_text(event, self_id, cfg.get("nickname_map"))
    group_id = event.get("group_id")
    if event.get("message_type") == "group":
        if not _contract.is_approved_group(
                cfg, HERE, "qq", "onebot-ws",
                cfg.get("group_whitelist", []), group_id):
            _contract.register_unapproved(
                cfg, HERE, "qq", "onebot-ws", group_id,
                event.get("group_name") or "")
            return
    elif not _contract.private_allowed(cfg, [event.get("user_id")]):
        return
    store = _seen.store_for(cfg, HERE)
    if store.check_and_mark(
            "onebot-ws", "message",
            group_id if event.get("message_type") == "group"
            else f"c2c:{event.get('user_id')}",
            event.get("message_id")):
        return
    context = event_context(cfg, event, self_id, "onebot-ws")
    pr = prompt_step(cfg, context, event.get("user_id"), text, self_id)
    if pr["action"] == "cancel":
        act = "send_group_msg" if event.get("message_type") == "group" \
            else "send_private_msg"
        params = ({"group_id": group_id} if act == "send_group_msg"
                  else {"user_id": event.get("user_id")})
        params["message"] = "好，取消了。"
        send_action(cfg, ws, act, params,
                    inbound_id=event.get("message_id"))
        return
    if pr["action"] == "answer":
        text = pr["text"]
    elif not should_forward(text, cfg):
        return
    sender = event.get("sender", {}) or {}
    name = sender.get("card") or sender.get("nickname") or str(event.get("user_id"))
    reply = call_core(cfg, text, name, event.get("user_id"), group_id,
                      context)
    note_prompt(cfg, context, event.get("user_id"), reply)
    try:
        sys.path.insert(0, os.path.dirname(CORE)); import reserved_qq
        for a in reserved_qq.collect(reply, group_id):
            ws.send_text(json.dumps(a, ensure_ascii=False))
    except Exception:
        pass
    if not reply.get("text"):
        return
    msg = reply["text"]
    if reply.get("image_path"):
        msg += f"\n[CQ:image,file=file://{reply['image_path']}]"
    if event.get("message_type") == "group":
        action, params = "send_group_msg", {"group_id": group_id, "message": msg}
    else:
        action, params = "send_private_msg", {
            "user_id": event.get("user_id"), "message": msg}
    send_action(cfg, ws, action, params,
                inbound_id=event.get("message_id"))


def selftest():
    cfg = dict(DEFAULTS, nickname_map={"20001": "阿明"})
    ev = {"message": [{"type": "at", "data": {"qq": "10000"}},
                      {"type": "text", "data": {"text": "/敲 "}},
                      {"type": "at", "data": {"qq": "20001"}}]}
    frame = encode_frame("hello", mask_key=b"\x01\x02\x03\x04")
    fin, opcode, payload, rest = decode_frame(frame)
    # 白名单默认关：空名单群消息无视、批准群放行、私聊陌生人丢弃（桩掉核心与 WS）
    global call_core
    _cc = call_core
    call_core = lambda *a: {"ok": True, "text": "好"}
    sent = []
    class _FakeWS:
        def send_text(self, t):
            sent.append(json.loads(t))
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
    try:
        handle_event(dict(_base), _FakeWS(), gev)
        n_empty = len(sent)
        handle_event(dict(_base, group_whitelist=[555]), _FakeWS(), gev)
        n_ok = len(sent)
        handle_event(dict(_base), _FakeWS(), dict(gev, message_type="private"))
        n_stranger = len(sent)
        handle_event(dict(_base, owner_ids=[20001]), _FakeWS(),
                     dict(gev, message_type="private", message_id=2))
        n_priv = len(sent)
    finally:
        call_core = _cc
    checks = [
        ("空白名单群消息无视", n_empty == 0),
        ("批准群放行", n_ok == 1 and sent[0]["action"] == "send_group_msg"),
        ("私聊陌生人丢弃、主人放行", n_stranger == 1 and n_priv == 2
         and sent[1]["action"] == "send_private_msg"),
        ("@自己删掉+昵称", extract_text(ev, "10000", cfg["nickname_map"])
         == "/敲 @阿明"),
        ("WS 帧编解码", fin and opcode == 1 and payload == b"hello"
         and rest == b""),
        ("指令识别", should_forward("/菜单", cfg)
         and not should_forward("闲聊", cfg)),
        ("异步指令名单", is_async_command("/编曲")
         and not is_async_command("/菜单")),
    ]
    _ctx = event_context(dict(DEFAULTS, owner_ids=[20001]),
                         dict(gev, message=[
                             {"type": "reply", "data": {"id": "5"}},
                             {"type": "at", "data": {"qq": "10000"}},
                             {"type": "image", "data": {
                                 "file": "a.png",
                                 "url": "https://example.invalid/a.png"}}]),
                         "10000", "onebot-ws")
    checks.append(("契约 ctx：platform=qq/主人/引用附件",
                   _ctx["platform"] == "qq"
                   and _ctx["adapter"] == "onebot-ws"
                   and _ctx["is_owner"] and _ctx["has_quote"]
                   and _ctx["image_url"].endswith("a.png")))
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--selftest", action="store_true", help="离线自测")
    ap.add_argument("--notify-owner", action="store_true",
                    help="stdin 读正文发主人私信")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    cfg = load_config(args.config)
    if args.notify_owner:
        text = sys.stdin.read().strip()
        owners = list(cfg.get("owner_ids", []) or cfg.get("admin_ids", []))
        if not owners or not text:
            print(json.dumps({"status": "not_configured"},
                             ensure_ascii=False)); return 0
        try:
            ws = WSClient(cfg["ws_url"], cfg.get("access_token", ""))
            ws.connect()
            send_action(cfg, ws, "send_private_msg",
                        {"user_id": owners[0], "message": text})
            print(json.dumps({"status": "sent"}, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"status": "failed",
                              "error": type(e).__name__},
                             ensure_ascii=False))
        return 0
    import time
    while True:  # 断线重连
        try:
            ws = WSClient(cfg["ws_url"], cfg.get("access_token", ""))
            ws.connect()
            print("connected", cfg["ws_url"])
            while True:
                raw = ws.recv_text()
                if raw is None:
                    break
                try:
                    handle_event(cfg, ws, json.loads(raw))
                except Exception as e:
                    print("handle error:", e, file=sys.stderr)
        except Exception as e:
            print("ws error, 5s 后重连:", e, file=sys.stderr)
            time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
