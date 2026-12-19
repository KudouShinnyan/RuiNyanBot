#!/usr/bin/env python3
"""OneBot v11 正向 WebSocket 转发适配器（NapCat / Gensokyo 常用）。

纯标准库最小 WS 客户端：握手 + 帧编解码（客户端帧掩码、ping/pong、
分片重组）。连上 OneBot 的 WS 地址后收事件、发动作，逻辑与 HTTP 版一致：
提取纯文本 -> 只转发斜杠指令/关键词 -> 调核心 -> send_group_msg 发回。
配置见 config.example.json，复制为 config.json 后改。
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
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

DEFAULTS = {
    "ws_url": "ws://127.0.0.1:3001",
    "access_token": "",
    "self_id": "",
    "group_whitelist": [],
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
def extract_text(event, self_id=""):
    msg = event.get("message", "")
    parts = []
    if isinstance(msg, list):
        for seg in msg:
            if seg.get("type") == "text":
                parts.append(seg.get("data", {}).get("text", ""))
            elif seg.get("type") == "at":
                qq = str(seg.get("data", {}).get("qq", ""))
                if not (self_id and qq == str(self_id)):
                    parts.append(f"@{qq} ")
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


def call_core(cfg, text, name, user_id, group):
    core = cfg.get("core_path") or CORE
    p = subprocess.run(
        [sys.executable, core, text, "--name", str(name),
         "--user-id", str(user_id), "--group", str(group or "")],
        capture_output=True, text=True, timeout=90)
    lines = (p.stdout or "").strip().splitlines()
    return json.loads(lines[-1]) if lines else {"ok": False}


def handle_event(cfg, ws, event):
    if event.get("post_type") != "message":
        return
    self_id = cfg.get("self_id") or event.get("self_id", "")
    text = extract_text(event, self_id)
    if not should_forward(text, cfg):
        return
    group_id = event.get("group_id")
    if event.get("message_type") == "group":
        wl = [str(g) for g in cfg.get("group_whitelist", [])]
        if wl and str(group_id) not in wl:
            return
    sender = event.get("sender", {}) or {}
    name = sender.get("card") or sender.get("nickname") or str(event.get("user_id"))
    reply = call_core(cfg, text, name, event.get("user_id"), group_id)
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
    ws.send_text(json.dumps({"action": action, "params": params,
                             "echo": "ruimiao"}, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    args = ap.parse_args()
    cfg = load_config(args.config)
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
    main()
