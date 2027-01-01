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
import argparse, hashlib, json, os, sys, time

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("QQ_DATA_DIR") or os.path.join(BASE, "data")
QUEUE = os.environ.get("DISPATCH_QUEUE_DIR") or os.path.join(DATA, "dispatch_queue")
CFG_PATH = os.environ.get("DISPATCH_BRIDGE_CFG") or os.path.join(DATA, "dispatch_bridge.json")
sys.path.insert(0, BASE)
import generation_dispatch as gd

STATES = ("pending", "claimed", "done", "failed")
CLAIM_TIMEOUT = 1200  # 与慢任务 20 分钟回收对齐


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
    dec = gd.decide(t, title, kind)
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
    return {"ok": bool(task), "task": task, "fallback": "main", "finish": fin}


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


def status():
    return {"ok": True,
            "counts": {s: len(_list(s)) for s in STATES},
            "peers_configured": sorted(peer_connections()),
            "boards": board_config(),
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
        assert failed["fallback"] == "main" and failed["task"]["prompt"]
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
    elif a.action == "status":
        out = status()
    else:
        out = {"ok": False, "error": f"未知 action {a.action}"}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
