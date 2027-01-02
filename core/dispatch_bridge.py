#!/usr/bin/env python3
"""调度桥: 群 worker 写本地队列, 主号 hook 监听派其他号生成(可选, 默认关)。

为什么要有它: 群 hook worker 没有给其他账号发消息的入口, decide 派了
其他号也喊不动, 只能回退主号。调度桥补这一环:
  群 worker --enqueue--> data/dispatch_queue/pending/<task_id>.json
  主号 hook 每 5 秒 hook-check, 有新任务就 wake 主号 worker
  主号 worker claim-next 领任务, 把任务写到传话板(共享 Space),
  只发一句短通知给对应账号(不带附件, 不用批文件); 对方在传话板
  认领生成, 成品上传文件交换板并在传话板标完成(带文件板文件 id),
  主号从文件板取成品发回原群后 board-complete
  对方失败/超时 fail, 回 fallback=main, 主号自己生成不让群友等没下文

本地形态: 只写本地文件队列, 不联网、不存凭证。其他账号的连接 id
放 data/dispatch_bridge.json(0600, 不入仓):
  {"peers": {"backup": "<connection_id>", "third": "<connection_id>"},
   "relay_board": "<传话板 Space slug>", "file_board": "<文件交换板 slug>"}
传话板/文件板是主号主持、其他号可用的共享 Space; 没配板时退回
连接消息派活+附件回成品(要批文件), 配了板就全程不用批文件。
调度开关与选号仍归 generation_dispatch.py; 关时 enqueue 永远回 main
不写队列, 单机照常。

CLI:
  enqueue --type image|video|sing --kind builtin|local --title 简述
          --prompt-file <文件|-> --reply-to <原消息id> [--platform qq]
          [--caption 配文] [--ref 参考图路径]...
          回 account=main 就本机生成; queued=true 就已入队, worker
          先 claim-release 原消息再结束, 不要自己生成也不要 finish
  claim-next              主号 hook worker 领最老一件(原子改名防重复领)
  board-payload --id <task_id>  输出写传话板的任务载荷+对方操作口径
  notify-text --id <task_id>    输出给对方的一句短通知(无附件不批文件)
  board-complete --id <task_id> --file-id <文件板id> [--file-name <名>]
                                成品已从文件板取回发群后收尾
  complete --id <task_id> [--result-file <成品路径>]
  fail --id <task_id> [--reason ...]   回 fallback 与原任务, 主号回退生成
  reap [--timeout-secs 1200]           claimed 超时未回的判失败回退
  hook-check              hook 脚本用: 输出 wake/silent 决策(带去重状态)
  status / selftest
"""
import argparse, hashlib, json, os, socket, struct, sys, threading, time

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("QQ_DATA_DIR") or os.path.join(BASE, "data")
QUEUE = os.environ.get("DISPATCH_QUEUE_DIR") or os.path.join(DATA, "dispatch_queue")
CFG_PATH = os.environ.get("DISPATCH_BRIDGE_CFG") or os.path.join(DATA, "dispatch_bridge.json")
sys.path.insert(0, BASE)
try:
    import generation_dispatch as gd
except Exception:  # 生成侧只用协议部分, 没选号模块也能 import
    gd = None

STATES = ("pending", "claimed", "done", "failed")
CLAIM_TIMEOUT = 1200  # 与慢任务 20 分钟回收对齐

# --- MQTT 中继协议核心(桥对桥, 生成侧 relay_worker import 本文件) ---

import socket, struct

CHUNK = 262144
DEFAULT_PREFIX = "ruinyan/dispatch"


def _enc_len(n):
    out = b""
    while True:
        b = n % 128
        n //= 128
        if n:
            out += bytes([b | 0x80])
        else:
            out += bytes([b])
            return out


def _enc_str(s):
    b = s.encode() if isinstance(s, str) else s
    return struct.pack("!H", len(b)) + b


class MqttError(Exception):
    pass


class MqttClient:
    def __init__(self, host, port=1883, username="", password="",
                 client_id="", keepalive=60, socks5=None, timeout=15):
        self.host, self.port = host, int(port)
        self.username, self.password = username, password
        self.client_id = client_id or f"ruinyan-{os.getpid()}"
        self.keepalive, self.socks5, self.timeout = keepalive, socks5, timeout
        self.sock = None
        self._pid = 0
        self._buf = b""
        self._last_send = 0
        self._send_lock = threading.Lock()
        self._closed = False

    def _connect_sock(self):
        if self.socks5 and self.socks5.startswith("http://"):
            # Muse 机器 Tailscale 走运行时 HTTP 代理 CONNECT(端口3130选 tailnet)
            from urllib.parse import urlparse
            u = urlparse(self.socks5)
            s = socket.create_connection((u.hostname, u.port), timeout=self.timeout)
            req = f"CONNECT {self.host}:{self.port} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n\r\n"
            s.sendall(req.encode())
            resp = b""
            while b"\r\n\r\n" not in resp:
                chunk = s.recv(4096)
                if not chunk:
                    raise MqttError("HTTP CONNECT 代理断开")
                resp += chunk
            if b" 200" not in resp.split(b"\r\n")[0]:
                raise MqttError(f"HTTP CONNECT 失败: {resp[:80]!r}")
            return s
        if self.socks5:
            ph, pp = self.socks5.rsplit(":", 1)
            s = socket.create_connection((ph, int(pp)), timeout=self.timeout)
            s.sendall(b"\x05\x01\x00")
            r = s.recv(2)
            if len(r) < 2 or r[1] != 0:
                raise MqttError("SOCKS5 握手失败")
            try:
                addr = socket.inet_aton(self.host)
                req = b"\x05\x01\x00\x01" + addr
            except OSError:
                hb = self.host.encode()
                req = b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb
            s.sendall(req + struct.pack("!H", self.port))
            head = s.recv(4)
            if len(head) < 4 or head[1] != 0:
                raise MqttError(f"SOCKS5 连接 broker 失败 rep={head[1] if len(head)>1 else '?'}")
            atyp = head[3]
            if atyp == 1:
                s.recv(6)
            elif atyp == 3:
                ln = s.recv(1)[0]
                s.recv(ln + 2)
            elif atyp == 4:
                s.recv(18)
            return s
        return socket.create_connection((self.host, self.port), timeout=self.timeout)

    def connect(self):
        self.sock = self._connect_sock()
        flags = 0x02  # clean session
        payload = _enc_str(self.client_id)
        if self.username:
            flags |= 0x80
            payload += _enc_str(self.username)
            if self.password:
                flags |= 0x40
                payload += _enc_str(self.password)
        var = _enc_str("MQTT") + bytes([4, flags]) + struct.pack("!H", self.keepalive)
        self._send(0x10, var + payload)
        typ, body, _ = self._read_packet(self.timeout)
        if typ != 0x20 or len(body) < 2 or body[1] != 0:
            raise MqttError(f"broker 拒绝连接 rc={body[1] if len(body)>1 else '?'}")
        # 后台 ping: 生成侧 handle_task 阻塞等成品、主号等成品时 poll 不跑,
        # 没 ping 会被 broker keepalive/代理空闲超时踢掉(真机33秒断过)
        threading.Thread(target=self._ping_loop, daemon=True).start()
        return self

    def _ping_loop(self):
        while not self._closed:
            time.sleep(15)
            if self._closed:
                return
            if time.time() - self._last_send > 10:
                try:
                    self._send(0xC0, b"")
                except Exception:
                    return

    def _send(self, typ, body):
        with self._send_lock:
            self.sock.sendall(bytes([typ]) + _enc_len(len(body)) + body)
            self._last_send = time.time()

    def _recv_exact(self, n, deadline):
        while len(self._buf) < n:
            remain = deadline - time.time()
            if remain <= 0:
                raise TimeoutError("mqtt read timeout")
            self.sock.settimeout(remain)
            chunk = self.sock.recv(65536)
            if not chunk:
                raise MqttError("broker 断开")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _read_packet(self, timeout):
        deadline = time.time() + timeout
        first = self._recv_exact(1, deadline)[0]
        mult, length = 1, 0
        while True:
            b = self._recv_exact(1, deadline)[0]
            length += (b & 0x7F) * mult
            mult *= 128
            if not (b & 0x80):
                break
        body = self._recv_exact(length, deadline) if length else b""
        return first & 0xF0, body, first & 0x0F

    def _next_pid(self):
        self._pid = self._pid % 65535 + 1
        return self._pid

    def publish(self, topic, payload, qos=1, retain=False, wait_ack=True):
        if isinstance(payload, str):
            payload = payload.encode()
        body = _enc_str(topic)
        pid = self._next_pid() if qos else 0
        if qos:
            body += struct.pack("!H", pid)
        body += payload
        self._send(0x30 | (qos << 1) | (1 if retain else 0), body)
        if qos == 1 and wait_ack:
            self.wait_acks(1)

    def wait_acks(self, n):
        deadline = time.time() + self.timeout * max(1, n)
        got = 0
        while got < n and time.time() < deadline:
            typ, b, _ = self._read_packet(max(1, deadline - time.time()))
            if typ == 0x40:  # PUBACK
                got += 1
            else:
                self._stash(typ, b)
        if got < n:
            raise MqttError("PUBACK 超时")

    _inbox = None

    def _stash(self, typ, body):
        if self._inbox is None:
            self._inbox = []
        self._inbox.append((typ, body))

    def subscribe(self, topics, qos=1):
        pid = self._next_pid()
        body = struct.pack("!H", pid)
        for t in topics:
            body += _enc_str(t) + bytes([qos])
        self._send(0x82, body)
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            typ, b, _ = self._read_packet(max(1, deadline - time.time()))
            if typ == 0x90:
                return
            self._stash(typ, b)
        raise MqttError("SUBACK 超时")

    def poll(self, timeout=5):
        """收一条消息, 回 (topic, payload) 或 None(超时)。自动 PUBACK/PING。"""
        deadline = time.time() + timeout
        while True:
            if self._inbox:
                typ, body = self._inbox.pop(0)
            else:
                remain = deadline - time.time()
                if remain <= 0:
                    if time.time() - self._last_send > self.keepalive * 0.7:
                        self._send(0xC0, b"")
                    return None
                try:
                    typ, body, flags = self._read_packet(remain)
                except TimeoutError:
                    if time.time() - self._last_send > self.keepalive * 0.7:
                        self._send(0xC0, b"")
                    return None
                if typ == 0x30:
                    qos = (flags >> 1) & 3
                    tlen = struct.unpack("!H", body[:2])[0]
                    topic = body[2:2 + tlen].decode()
                    off = 2 + tlen
                    if qos:
                        pid = body[off:off + 2]
                        off += 2
                        self._send(0x40, pid)
                    return topic, body[off:]
                continue
            if typ == 0x30:
                tlen = struct.unpack("!H", body[:2])[0]
                topic = body[2:2 + tlen].decode()
                off = 2 + tlen
                # stash 里没存 flags, QoS1 消息带 pid 两字节: 靠订阅 qos 判断不可靠,
                # 实际 publish 等 PUBACK 期间收到的是同连接订阅消息, 生成侧/主号
                # 都先订阅后发布, 这里按带 pid 处理(订阅 qos=1)。
                off += 2
                return topic, body[off:]

    def close(self):
        self._closed = True
        try:
            if self.sock:
                self._send(0xE0, b"")
                self.sock.close()
        except Exception:
            pass
        self.sock = None


def chunk_bytes(data, size=CHUNK):
    return [data[i:i + size] for i in range(0, len(data), size)] or [b""]


def result_meta(task_id, name, data, peer=""):
    return {"task_id": task_id, "name": name, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "chunks": len(chunk_bytes(data)), "peer": peer, "at": time.time()}


def publish_result(client, prefix, task_id, name, data, peer=""):
    meta = result_meta(task_id, name, data, peer)
    # 保留消息: 代理连接约30秒会被掐, 主号断线重连后还能收齐成品
    client.publish(f"{prefix}/result/{task_id}/meta",
                   json.dumps(meta, ensure_ascii=False), retain=True)
    # 分块流水线: 全发出去再收 PUBACK, 不逐块等确认(代理延迟下逐块等太慢)
    parts = chunk_bytes(data)
    for i, part in enumerate(parts):
        client.publish(f"{prefix}/result/{task_id}/{i}", part, wait_ack=False, retain=True)
    client.wait_acks(len(parts))
    return meta


class ResultCollector:
    """收成品分块, 收齐回 (meta, data), 哈希不对抛错。"""

    def __init__(self, task_id):
        self.task_id = task_id
        self.meta = None
        self.parts = {}

    def feed(self, topic, payload):
        parts = topic.split("/")
        if len(parts) < 2 or parts[-2] != self.task_id:
            return None
        key = parts[-1]
        if key == "meta":
            self.meta = json.loads(payload.decode())
        elif key.isdigit():
            self.parts[int(key)] = payload
        if self.meta and len(self.parts) >= self.meta["chunks"]:
            data = b"".join(self.parts[i] for i in range(self.meta["chunks"]))
            if len(data) != self.meta["size"]:
                raise MqttError("成品大小对不上")
            if hashlib.sha256(data).hexdigest() != self.meta["sha256"]:
                raise MqttError("成品哈希对不上")
            return self.meta, data
        return None


def client_from_cfg(cfg, client_id):
    m = cfg.get("mqtt") or {}
    return MqttClient(m.get("host", ""), m.get("port", 1883),
                      m.get("username", ""), m.get("password", ""),
                      client_id=f"{client_id}-{os.getpid()}", socks5=m.get("socks5") or None)



# --- 调度队列 ---


def _dir(state):
    d = os.path.join(QUEUE, state)
    os.makedirs(d, exist_ok=True)
    return d


def _write(path, obj):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _list(state):
    d = _dir(state)
    out = []
    for name in sorted(os.listdir(d)):
        if name.endswith(".json"):
            try:
                out.append(_read(os.path.join(d, name)))
            except Exception:
                pass
    return sorted(out, key=lambda t: t.get("created_at") or 0)


def peer_connections():
    try:
        cfg = _read(CFG_PATH)
        peers = cfg.get("peers") or {}
        return {str(k): str(v) for k, v in peers.items() if v}
    except Exception:
        return {}


def board_config():
    try:
        cfg = _read(CFG_PATH)
        return {"relay_board": str(cfg.get("relay_board") or ""),
                "file_board": str(cfg.get("file_board") or "")}
    except Exception:
        return {"relay_board": "", "file_board": ""}


def find_task(task_id):
    for state in STATES:
        path = os.path.join(_dir(state), task_id + ".json")
        if os.path.exists(path):
            return _read(path)
    return None


def board_payload(task_id):
    task = find_task(task_id)
    if not task:
        return {"ok": False, "error": f"任务不存在 {task_id}"}
    boards = board_config()
    return {"ok": True, **boards, "task": {
        k: task.get(k) for k in
        ("task_id", "type", "kind", "account", "title", "prompt", "refs")},
        "peer_instructions": (
            "在传话板认领这件(认领防重复, 已被认领就别做); 按 prompt 生成"
            "(refs 是参考图名, 用自己库存同名图, 没有就按描述生成并注明); "
            "小文件成品上传文件交换板(文件名带 task_id 前缀、备注写 task_id), "
            "图片/视频成品传文件板卡 $file 限制就走连接附件回主号并在板上注明; "
            "在传话板标完成并填文件板文件 id/文件名; 再发一句短消息回主号"
            "连接(只带 task_id 和文件 id, 不要发附件, 免得批文件); "
            "失败也在传话板标失败带原因。不要自己发群, 主号取成品发原群。")}


def notify_text(task_id):
    task = find_task(task_id)
    if not task:
        return {"ok": False, "error": f"任务不存在 {task_id}"}
    boards = board_config()
    return {"ok": True, "connection_id": peer_connections().get(task["account"], ""),
            "text": (f"传话板新任务 {task_id}: {task.get('title','')}。"
                     f"去传话板({boards['relay_board'] or '未配'})认领生成, "
                     f"成品传文件交换板({boards['file_board'] or '未配'})"
                     "标完成带文件 id, 别发附件。")}


def board_complete(task_id, file_id, file_name=""):
    task = _move(task_id, "done", {"result_board_file_id": str(file_id),
                                   "result_board_file_name": file_name})
    fin = gd.finish(task_id, ok=True)
    return {"ok": bool(task), "task": task, "finish": fin}


def enqueue(t, kind, title, prompt, reply_to, platform="qq", caption="", refs=None):
    unavailable = set()
    mc = mqtt_config()
    if mc.get("relay") == "mqtt" and mc["enabled"]:
        # 心跳超5分钟视为不通, 跳过不派(看门狗拉起后自动恢复)
        try:
            peers = mqtt_peers_online(timeout=3).get("peers") or {}
            unavailable = {p for p in gd.load_cfg()["peers"]
                           if time.time() - float((peers.get(p) or {}).get("at") or 0) > 300}
        except Exception:
            unavailable = set(gd.load_cfg()["peers"])
    dec = gd.decide(t, title, kind, unavailable=unavailable)
    if dec["account"] == "main":
        return {"ok": True, "queued": False, "account": "main",
                "task_id": dec["task_id"], "enabled": dec["enabled"]}
    task = {"task_id": dec["task_id"], "type": t, "kind": kind,
            "account": dec["account"], "title": title[:120],
            "prompt": prompt[:8000], "refs": list(refs or [])[:8],
            "reply": {"platform": platform, "reply_to": reply_to,
                      "caption": caption[:500]},
            "created_at": time.time(), "status": "pending"}
    _write(os.path.join(_dir("pending"), task["task_id"] + ".json"), task)
    return {"ok": True, "queued": True, "account": dec["account"],
            "task_id": task["task_id"], "enabled": True}


def claim_next():
    for task in _list("pending"):
        src = os.path.join(_dir("pending"), task["task_id"] + ".json")
        dst = os.path.join(_dir("claimed"), task["task_id"] + ".json")
        try:
            os.rename(src, dst)  # 原子改名, 两个 worker 只有一个领到
        except FileNotFoundError:
            continue
        task["status"] = "claimed"
        task["claimed_at"] = time.time()
        task["connection_id"] = peer_connections().get(task["account"], "")
        _write(dst, task)
        return {"ok": True, "empty": False, "task": task}
    return {"ok": True, "empty": True}


def _move(task_id, to_state, extra):
    for state in ("claimed", "pending"):
        src = os.path.join(_dir(state), task_id + ".json")
        if os.path.exists(src):
            task = _read(src)
            task.update(extra)
            task["status"] = to_state
            task["finished_at"] = time.time()
            _write(os.path.join(_dir(to_state), task_id + ".json"), task)
            os.remove(src)
            return task
    return None


def complete(task_id, result_file=""):
    task = _move(task_id, "done", {"result_file": result_file})
    fin = gd.finish(task_id, ok=True)
    return {"ok": bool(task), "task": task, "finish": fin}


def fail(task_id, reason=""):
    task = _move(task_id, "failed", {"fail_reason": reason[:500]})
    fin = gd.finish(task_id, ok=False)
    return {"ok": bool(task), "task": task, "fallback": fin.get("fallback") or "main", "finish": fin}


def reap(timeout=CLAIM_TIMEOUT):
    now = time.time()
    out = []
    for task in _list("claimed"):
        if now - float(task.get("claimed_at") or task.get("created_at") or now) > timeout:
            out.append(fail(task["task_id"], "claimed 超时未回, 回退主号"))
    return {"ok": True, "reaped": [r["task"]["task_id"] for r in out if r["task"]]}


def hook_check():
    """hook 轮询决策: 有新 pending 或 claimed 超时才 wake, 同批不重复唤醒。"""
    pending = _list("pending")
    stale = [t for t in _list("claimed")
             if time.time() - float(t.get("claimed_at") or t.get("created_at") or 0)
             > CLAIM_TIMEOUT]
    if not pending and not stale:
        return {"decision": "silent", "reason": "dispatch queue empty"}
    sig_src = ",".join(t["task_id"] for t in pending + stale)
    sig = hashlib.sha256(sig_src.encode()).hexdigest()[:16]
    state_path = os.path.join(QUEUE, ".hook_state.json")
    try:
        prev = _read(state_path)
    except Exception:
        prev = {}
    now = time.time()
    if prev.get("sig") == sig and now - float(prev.get("at") or 0) < 120:
        return {"decision": "silent", "reason": "already woke for this batch"}
    os.makedirs(QUEUE, exist_ok=True)
    _write(state_path, {"sig": sig, "at": now})
    return {"decision": "wake",
            "reason": f"dispatch pending={len(pending)} stale={len(stale)}",
            "pending": [t["task_id"] for t in pending],
            "stale": [t["task_id"] for t in stale]}


def mqtt_config():
    """MQTT 中继配置(默认关): dispatch_bridge.json 里 mqtt 段。
    {"enabled": true, "host": "...", "port": 1883, "username": "...",
     "password": "...", "prefix": "ruinyan/dispatch", "socks5": "127.0.0.1:3130"}
    凭证只进本地 0600 不入仓。relay 字段 mqtt|board 选日常主力, 板作兜底。"""
    try:
        cfg = _read(CFG_PATH)
    except Exception:
        cfg = {}
    m = cfg.get("mqtt") or {}
    return {"enabled": bool(m.get("enabled")), "relay": cfg.get("relay") or "board",
            **{k: m.get(k) for k in
               ("host", "port", "username", "password", "prefix", "socks5")}}


def mqtt_send(task_id):
    """把 claimed/pending 任务经 MQTT 发给对应 peer, 不用跨账号指令。"""
    task = find_task(task_id)
    if not task:
        return {"ok": False, "error": f"任务不存在 {task_id}"}
    mc = mqtt_config()
    if not mc["enabled"] or not mc.get("host"):
        return {"ok": False, "error": "MQTT 中继未启用/未配 broker"}
    prefix = mc.get("prefix") or DEFAULT_PREFIX
    client = client_from_cfg({"mqtt": mc}, "ruinyan-main").connect()
    try:
        payload = {k: task.get(k) for k in
                   ("task_id", "type", "kind", "account", "title", "prompt",
                    "refs", "test", "result_name")}
        client.publish(f"{prefix}/task/{task['account']}",
                       json.dumps(payload, ensure_ascii=False))
    finally:
        client.close()
    return {"ok": True, "task_id": task_id, "peer": task["account"],
            "topic": f"{prefix}/task/{task['account']}"}


def _mqtt_collect(task_id, out_path, timeout, task=None):
    """订阅成品收齐落盘; 连接被代理掐断就重连重订阅(成品保留消息),
    有 task 时每轮重发任务(生成侧去重/成品已在 outbox 时秒回)。"""
    mc = mqtt_config()
    if not mc["enabled"] or not mc.get("host"):
        return {"ok": False, "error": "MQTT 中继未启用/未配 broker",
                "fallback": "main"}
    prefix = mc.get("prefix") or DEFAULT_PREFIX
    started = time.time()
    col = ResultCollector(task_id)
    rounds = 0
    while time.time() - started < timeout:
        rounds += 1
        client = None
        try:
            client = client_from_cfg({"mqtt": mc}, "ruinyan-main").connect()
            client.subscribe([f"{prefix}/result/{task_id}/#",
                              f"{prefix}/fail/{task_id}"])
            if task is not None:
                payload = {k: task.get(k) for k in
                           ("task_id", "type", "kind", "account", "title",
                            "prompt", "refs", "test", "result_name")}
                client.publish(f"{prefix}/task/{task['account']}",
                               json.dumps(payload, ensure_ascii=False))
            while time.time() - started < timeout:
                msg = client.poll(timeout=10)
                if not msg:
                    continue
                topic, body = msg
                if topic.endswith(f"/fail/{task_id}"):
                    reason = json.loads(body.decode()).get("reason", "")
                    return {"ok": False, "error": f"生成侧失败: {reason}",
                            "fallback": "main"}
                got = col.feed(topic, body)
                if got:
                    meta, data = got
                    with open(out_path, "wb") as f:
                        f.write(data)
                    # 清保留成品, 免得 broker 一直存着
                    try:
                        client.publish(f"{prefix}/result/{task_id}/meta",
                                       b"", retain=True)
                        for i in range(meta["chunks"]):
                            client.publish(f"{prefix}/result/{task_id}/{i}",
                                           b"", retain=True)
                    except Exception:
                        pass
                    return {"ok": True, "task_id": task_id, "meta": meta,
                            "path": out_path, "bytes": len(data),
                            "secs": round(time.time() - started, 2),
                            "reconnects": rounds - 1}
        except (MqttError, OSError, TimeoutError):
            time.sleep(2)
        finally:
            if client:
                client.close()
    return {"ok": False, "error": "等成品超时", "fallback": "main"}


def mqtt_wait(task_id, out_path, timeout=600):
    return _mqtt_collect(task_id, out_path, timeout)


def mqtt_roundtrip(task_id, out_path, timeout=600):
    """先订阅成品再派任务, 收齐拼好落盘。日常主力走这条。"""
    task = find_task(task_id)
    if not task:
        return {"ok": False, "error": f"任务不存在 {task_id}", "fallback": "main"}
    return _mqtt_collect(task_id, out_path, timeout, task=task)


def mqtt_peers_online(timeout=5):
    """读心跳保留消息看哪些 peer 在线。"""
    mc = mqtt_config()
    if not mc["enabled"] or not mc.get("host"):
        return {"ok": False, "error": "MQTT 中继未启用/未配 broker"}
    prefix = mc.get("prefix") or DEFAULT_PREFIX
    client = client_from_cfg({"mqtt": mc}, "ruinyan-main").connect()
    peers = {}
    try:
        client.subscribe([f"{prefix}/heartbeat/+"])
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = client.poll(timeout=max(1, deadline - time.time()))
            if not msg:
                break
            topic, payload = msg
            try:
                peers[topic.rsplit("/", 1)[-1]] = json.loads(payload.decode())
            except Exception:
                pass
    finally:
        client.close()
    return {"ok": True, "peers": peers}


def status():
    return {"ok": True,
            "counts": {s: len(_list(s)) for s in STATES},
            "peers_configured": sorted(peer_connections()),
            "boards": board_config(), "mqtt": {k: v for k, v in mqtt_config().items() if k != "password"},
            "dispatch": gd.status()}


def selftest():
    import tempfile
    global QUEUE, CFG_PATH
    with tempfile.TemporaryDirectory() as d:
        QUEUE = os.path.join(d, "queue")
        CFG_PATH = os.path.join(d, "bridge.json")
        gd.CFG_PATH = os.path.join(d, "cfg.json")
        gd.STATE_PATH = os.path.join(d, "state.json")
        _write(CFG_PATH, {"peers": {"peer1": "conn-1", "peer2": "conn-2"}})
        # 默认关: 回 main 不入队
        r = enqueue("image", "builtin", "关时", "画猫", "m1")
        assert r["account"] == "main" and not r["queued"], r
        gd.finish(r["task_id"])
        gd.set_enabled(True)
        cfg = gd.load_cfg(); cfg["peers"] = ["peer1", "peer2"]; gd._save(gd.CFG_PATH, cfg)
        # builtin 连发两件分派 peer1/peer2 入队
        a = enqueue("image", "builtin", "一", "画一", "m2", caption="一来了")
        b = enqueue("image", "builtin", "二", "画二", "m3")
        assert a["queued"] and b["queued"] and a["account"] != b["account"], (a, b)
        assert hook_check()["decision"] == "wake"
        assert hook_check()["decision"] == "silent"  # 同批不重复唤醒
        c1 = claim_next(); c2 = claim_next(); c3 = claim_next()
        assert not c1["empty"] and not c2["empty"] and c3["empty"]
        assert c1["task"]["connection_id"] in ("conn-1", "conn-2")
        assert c1["task"]["reply"]["reply_to"] in ("m2", "m3")
        done = complete(c1["task"]["task_id"], "/tmp/x.png")
        assert done["ok"] and done["task"]["status"] == "done"
        failed = fail(c2["task"]["task_id"], "对方失败")
        assert failed["fallback"] in ("peer1", "peer2", "main") and failed["task"]["prompt"]
        # 超时回收
        e = enqueue("image", "builtin", "三", "画三", "m4")
        assert e["queued"]
        ce = claim_next()
        p = os.path.join(_dir("claimed"), ce["task"]["task_id"] + ".json")
        t = _read(p); t["claimed_at"] = time.time() - CLAIM_TIMEOUT - 1; _write(p, t)
        assert reap()["reaped"] == [ce["task"]["task_id"]]
        assert hook_check()["decision"] == "silent"
        # 传话板协议: 载荷/短通知/文件板收尾
        _write(CFG_PATH, {"peers": {"peer1": "conn-1", "peer2": "conn-2"},
                          "relay_board": "relay-x", "file_board": "files-x"})
        f = enqueue("image", "builtin", "板", "画板", "m5")
        assert f["queued"]
        cf = claim_next()
        bp = board_payload(cf["task"]["task_id"])
        assert bp["relay_board"] == "relay-x" and bp["file_board"] == "files-x"
        assert bp["task"]["prompt"] == "画板" and "不要发附件" in bp["peer_instructions"]
        nt = notify_text(cf["task"]["task_id"])
        assert cf["task"]["task_id"] in nt["text"] and "别发附件" in nt["text"]
        bc = board_complete(cf["task"]["task_id"], 42, "x.png")
        assert bc["ok"] and bc["task"]["result_board_file_id"] == "42"
        st = status()
        assert st["counts"] == {"pending": 0, "claimed": 0, "done": 2, "failed": 2}, st
    print("dispatch_bridge selftest ok")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action")
    p.add_argument("--type", default="image")
    p.add_argument("--kind", default="local", choices=["builtin", "local"])
    p.add_argument("--title", default="")
    p.add_argument("--prompt", default="")
    p.add_argument("--prompt-file", default="")
    p.add_argument("--reply-to", default="")
    p.add_argument("--platform", default="qq")
    p.add_argument("--caption", default="")
    p.add_argument("--ref", action="append", default=[])
    p.add_argument("--id", default="")
    p.add_argument("--result-file", default="")
    p.add_argument("--reason", default="")
    p.add_argument("--timeout-secs", type=int, default=CLAIM_TIMEOUT)
    p.add_argument("--file-id", default="")
    p.add_argument("--file-name", default="")
    p.add_argument("--out", default="")
    p.add_argument("--wait-secs", type=int, default=600)
    a = p.parse_args()
    if a.action == "selftest":
        selftest(); return
    if a.action == "enqueue":
        prompt = a.prompt
        if a.prompt_file == "-":
            prompt = sys.stdin.read()
        elif a.prompt_file:
            with open(a.prompt_file, encoding="utf-8") as f:
                prompt = f.read()
        out = enqueue(a.type, a.kind, a.title, prompt, a.reply_to,
                      a.platform, a.caption, a.ref)
    elif a.action == "claim-next":
        out = claim_next()
    elif a.action == "board-payload":
        out = board_payload(a.id)
    elif a.action == "notify-text":
        out = notify_text(a.id)
    elif a.action == "board-complete":
        out = board_complete(a.id, a.file_id, a.file_name)
    elif a.action == "complete":
        out = complete(a.id, a.result_file)
    elif a.action == "fail":
        out = fail(a.id, a.reason)
    elif a.action == "reap":
        out = reap(a.timeout_secs)
    elif a.action == "hook-check":
        out = hook_check()
    elif a.action == "mqtt-send":
        out = mqtt_send(a.id)
    elif a.action == "mqtt-wait":
        out = mqtt_wait(a.id, a.out or f"/tmp/{a.id}.bin", a.wait_secs)
    elif a.action == "mqtt-roundtrip":
        out = mqtt_roundtrip(a.id, a.out or f"/tmp/{a.id}.bin", a.wait_secs)
    elif a.action == "mqtt-peers":
        out = mqtt_peers_online()
    elif a.action == "status":
        out = status()
    else:
        out = {"ok": False, "error": f"未知 action {a.action}"}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
