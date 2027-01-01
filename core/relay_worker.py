#!/usr/bin/env python3
"""生成侧监听: 订阅自己主题, 有任务生成, 成品分块回传(可选, 默认关)。

跑在生成侧账号机器上。配置 relay_worker.json(0600, 不入仓):
  {"peer": "backup", "mqtt": {"host": "...", "port": 1883,
   "username": "...", "password": "...", "prefix": "ruinyan/dispatch",
   "socks5": "127.0.0.1:3130"},
   "generate_cmd": ["python3", "gen.py", "{task_file}", "{out_file}"]}
generate_cmd 收到任务 JSON 文件路径与成品输出路径, 生成后把成品写到
out_file; 没配 generate_cmd 时只回测试图(协议验证用, 任务带 test=true
才回, 正式任务明说没配生成命令标失败, 不冒充)。
taskId 去重: 已处理记 data/worker_done.json, 重复任务不重生成。
心跳: 保留消息报在线, 主号看 peers 在线状态选号。
"""
import argparse, json, os, subprocess, sys, time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import dispatch_bridge as mr

CFG_PATH = os.environ.get("RELAY_WORKER_CFG") or os.path.join(BASE, "relay_worker.json")
DONE_PATH = os.path.join(BASE, "data", "worker_done.json")


def load_cfg():
    with open(CFG_PATH, encoding="utf-8") as f:
        return json.load(f)


def done_ids():
    try:
        with open(DONE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def mark_done(task_id, name):
    d = done_ids()
    d[task_id] = {"name": name, "at": time.time()}
    os.makedirs(os.path.dirname(DONE_PATH), exist_ok=True)
    tmp = DONE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, DONE_PATH)


def test_image(task):
    """协议验证测试图: 纯标准库拼一张 PPM 转不了 webp, 直接回 PNG 最小图。
    正式生成走 generate_cmd(内置生图由智能体接, 见 README)。"""
    import struct, zlib
    w, h = 64, 64
    raw = b""
    seed = sum(task.get("task_id", "x").encode())
    for y in range(h):
        raw += b"\x00" + bytes(
            [(seed + x * 3) % 256, (seed + y * 4) % 256, 200] for x in range(w)
        ).replace(b"", b"") if False else b"\x00" + b"".join(
            bytes([(seed + x * 3) % 256, (seed + y * 4) % 256, 200])
            for x in range(w))

    def chunk(t, d):
        c = t + d
        return struct.pack("!I", len(d)) + c + struct.pack("!I", zlib.crc32(c) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack("!IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw))
           + chunk(b"IEND", b""))
    return png, "mqtt-test.png"


def handle_task(cfg, client, prefix, peer, task):
    task_id = task["task_id"]
    if task_id in done_ids():
        print(f"重复任务 {task_id}, 跳过", flush=True)
        return
    try:
        cmd = cfg.get("generate_cmd")
        if cmd:
            os.makedirs(os.path.join(BASE, "data"), exist_ok=True)
            tf = os.path.join(BASE, "data", f"task-{task_id}.json")
            of = os.path.join(BASE, "data", f"out-{task_id}.bin")
            with open(tf, "w", encoding="utf-8") as f:
                json.dump(task, f, ensure_ascii=False)
            argv = [a.replace("{task_file}", tf).replace("{out_file}", of)
                    for a in cmd]
            subprocess.run(argv, check=True, timeout=1800)
            with open(of, "rb") as f:
                data = f.read()
            name = task.get("result_name") or f"{task_id}.bin"
        elif task.get("test"):
            data, name = test_image(task)
        elif cfg.get("inbox_mode"):
            # 智能体生成(内置生图等脚本调不了): 任务落 inbox, 等智能体把
            # 成品写到 outbox/<task_id>.bin, 脚本再分块回传
            inbox = os.path.join(BASE, "data", "relay_inbox")
            outbox = os.path.join(BASE, "data", "relay_outbox")
            os.makedirs(inbox, exist_ok=True); os.makedirs(outbox, exist_ok=True)
            with open(os.path.join(inbox, task_id + ".json"), "w",
                      encoding="utf-8") as f:
                json.dump(task, f, ensure_ascii=False)
            out_path = os.path.join(outbox, task_id + ".bin")
            deadline = time.time() + int(cfg.get("inbox_timeout", 1500))
            while time.time() < deadline:
                if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                    time.sleep(1)  # 等写完
                    with open(out_path, "rb") as f:
                        data = f.read()
                    break
                time.sleep(3)
            else:
                raise RuntimeError("等智能体生成超时")
            name = task.get("result_name") or f"{task_id}.bin"
        else:
            raise RuntimeError("生成侧没配 generate_cmd, 正式任务做不了")
        mr.publish_result(client, prefix, task_id, name, data, peer)
        mark_done(task_id, name)
        print(f"完成 {task_id} {name} {len(data)}B", flush=True)
    except Exception as e:
        client.publish(f"{prefix}/fail/{task_id}",
                       json.dumps({"task_id": task_id, "reason": str(e)[:300]},
                                  ensure_ascii=False))
        print(f"失败 {task_id}: {e}", flush=True)


def run(once=False):
    cfg = load_cfg()
    peer = cfg["peer"]
    prefix = (cfg.get("mqtt") or {}).get("prefix") or mr.DEFAULT_PREFIX
    backoff = 2
    while True:
        try:
            client = mr.client_from_cfg(cfg, f"ruinyan-worker-{peer}").connect()
            client.subscribe([f"{prefix}/task/{peer}"])
            client.publish(f"{prefix}/heartbeat/{peer}",
                           json.dumps({"peer": peer, "at": time.time()}),
                           retain=True)
            print(f"已连 broker, 订阅 {prefix}/task/{peer}", flush=True)
            backoff = 2
            last_hb = time.time()
            while True:
                msg = client.poll(timeout=10)
                if time.time() - last_hb > 120:
                    client.publish(f"{prefix}/heartbeat/{peer}",
                                   json.dumps({"peer": peer, "at": time.time()}),
                                   retain=True)
                    last_hb = time.time()
                if not msg:
                    if once:
                        return
                    continue
                topic, payload = msg
                task = json.loads(payload.decode())
                handle_task(cfg, client, prefix, peer, task)
                if once:
                    return
        except Exception as e:
            print(f"连接断开 {e}, {backoff}s 后重连", flush=True)
            if once:
                raise
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["run", "once"])
    a = p.parse_args()
    run(once=a.action == "once")
