#!/usr/bin/env python3
"""多账号并行生成调度(可选, 默认关)。

单机/纯本地模式不受影响: enabled=false 时 decide 永远回 main。
开启后: 内置(kind=builtin)优先派其他号不吃主号额度, 都满才回主号;
本地(kind=local, 默认)谁空闲谁跑, 主号先满才派空闲号;
任务板登记防重复、成品走文件交换回主号、失败回退主号——
这三步由主号智能体按 core/dispatch-bridge/README.md 执行,
本模块只做本地记账与选号, 不联网、不存凭证。

配置 data/generation_dispatch.json (0600):
  {enabled: false, peers: ["peer1","peer2"], priority: "",
   capacity: {image:1,video:1,sing:1}}
  peers 可增删任意多个(名字自定); 空列表或只有主号就是本机跑。
  priority 留空=默认(内置优先其他号/本地优先主号); 填有序列表如
  ["backup","third"] / ["main","backup"], 顺序即优先级, 没列的号
  只在列的都忙/不通/失败时补上兜底, 不参与正常优先级。
  主人私聊 /生成设置 说「优先备用号/优先2号3号/优先主号2号/调度关」
  (备用号统称 peers 按顺序)即改这里的配置文件, 不临时定义。
状态 data/generation_dispatch_state.json: 在跑任务 {id,type,account,at,title}
超时(默认30分)未 finish 视为死掉自动释放。

CLI:
  decide --type image|video|sing [--kind builtin|local] [--title ...]  选号并登记
  finish --id <id> [--ok 0]                     完成/失败释放; ok=0 回 fallback=main
  status                                        当前配置与在跑
  set --enabled 1|0 [--priority main|<peer>|]   开关/优先号(主人私聊路径调用)
  selftest                                      隔离自测
"""
import argparse, fcntl, json, os, re, sys, time, uuid

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("QQ_DATA_DIR") or os.path.join(BASE, "data")
CFG_PATH = os.environ.get("GEN_DISPATCH_CFG") or os.path.join(
    DATA, "generation_dispatch.json")
STATE_PATH = os.environ.get("GEN_DISPATCH_STATE") or os.path.join(
    DATA, "generation_dispatch_state.json")
TYPES = ("image", "video", "sing")

STALE_SECS = 1800
DEFAULT_CFG = {"enabled": False, "peers": [], "priority": [],
               "capacity": {"image": 1, "video": 1, "sing": 1}}


def _load(path, dflt):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return dflt


def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_cfg():
    raw = _load(CFG_PATH, {})
    cfg = dict(DEFAULT_CFG)
    cfg["capacity"] = dict(DEFAULT_CFG["capacity"])
    if isinstance(raw, dict):
        if isinstance(raw.get("enabled"), bool):
            cfg["enabled"] = raw["enabled"]
        peers = [str(p)[:32] for p in (raw.get("peers") or [])
                 if str(p).strip() and str(p) != "main"]
        cfg["peers"] = list(dict.fromkeys(peers))
        pr = raw.get("priority")
        if pr == "peers":
            pr = list(cfg["peers"])
        elif isinstance(pr, str):
            pr = [pr] if pr else []
        cfg["priority"] = list(dict.fromkeys(
            x for x in (pr or []) if x == "main" or x in cfg["peers"]))
        if isinstance(raw.get("capacity"), dict):
            for t in TYPES:
                v = raw["capacity"].get(t)
                if isinstance(v, int) and 1 <= v <= 4:
                    cfg["capacity"][t] = v
    return cfg


def _with_state(fn):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    fd = os.open(STATE_PATH + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        st = _load(STATE_PATH, {"running": []})
        now = time.time()
        st["running"] = [r for r in st.get("running") or []
                         if now - float(r.get("at") or 0) < STALE_SECS]
        result = fn(st)
        _save(STATE_PATH, st)
        return result
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def decide(t, title="", kind="local", unavailable=()):
    cfg = load_cfg()
    cap = cfg["capacity"].get(t, 1)

    def pick(st):
        counts = {a: 0 for a in ["main"] + cfg["peers"]}
        for r in st["running"]:
            if r.get("type") == t and r.get("account") in counts:
                counts[r["account"]] += 1
        idle = [p for p in cfg["peers"] if counts[p] < cap and p not in unavailable]
        if not cfg["enabled"]:
            account = "main"
        elif cfg["priority"]:
            # 列的按顺序优先; 没列的只在列的都忙时兜底补上
            order = cfg["priority"] + [a for a in ["main"] + cfg["peers"]
                                       if a not in cfg["priority"]]
            account = next((a for a in order if counts[a] < cap and a not in unavailable), "main")
        elif kind == "builtin" and idle:
            account = min(idle, key=lambda p: counts[p])
        elif counts["main"] < cap:
            account = "main"
        else:
            account = min(idle, key=lambda p: counts[p]) if idle else "main"
        task = {"id": uuid.uuid4().hex[:12], "type": t,
                "account": account, "kind": kind, "at": time.time(), "title": title[:120]}
        st["running"].append(task)
        return {"ok": True, "account": account, "task_id": task["id"],
                "enabled": cfg["enabled"], "counts": counts,
                "queued_on_main": account == "main" and counts["main"] >= cap}
    return _with_state(pick)


def finish(task_id, ok=True):
    def fin(st):
        hit = [r for r in st["running"] if r.get("id") == task_id]
        st["running"] = [r for r in st["running"] if r.get("id") != task_id]
        account = hit[0]["account"] if hit else None
        cfg = load_cfg()
        # 失败补派: 先列内下一个, 列内都试过才没列的兜底
        order = cfg["priority"] + [a for a in ["main"] + cfg["peers"]
                                   if a not in cfg["priority"]]
        nxt = order[order.index(account) + 1:] if account in order else order
        return {"ok": True, "found": bool(hit), "account": account,
                "fallback": (nxt[0] if nxt else "main")
                if (not ok and account is not None) else None}
    return _with_state(fin)


def status():
    cfg = load_cfg()
    return _with_state(lambda st: {"ok": True, "config": cfg,
                                   "running": st["running"]})


def set_enabled(enabled):
    cfg = load_cfg()
    cfg["enabled"] = bool(enabled)
    _save(CFG_PATH, cfg)
    return {"ok": True, "enabled": cfg["enabled"],
            "text": "多账号并行生成调度已开：主号忙时派空闲号，失败回退主号。"
                    if cfg["enabled"] else
                    "多账号并行生成调度已关：生成全在主号单机跑。"}


PEER_ALIASES = {"主号": "main", "本机": "main", "2号": "backup",
                "二号": "backup", "3号": "third", "三号": "third"}
PEER_LABELS = {"main": "主号", "backup": "2号", "third": "3号"}


def peer_label(name):
    return PEER_LABELS.get(name, name)


def set_priority(names):
    """优先有序列表写配置文件; names 可为说法串或列表。

    说法: 主号/2号/3号/备用号(统称 peers 按顺序)/peer 名, 可连列
    如「2号3号」「主号2号」, 顺序即优先级; 没列的只兜底。
    """
    cfg = load_cfg()
    if isinstance(names, str):
        toks = re.findall(r"备用号|主号|本机|2号|二号|3号|三号|[A-Za-z0-9_-]+",
                          names)
    else:
        toks = [str(x) for x in names]
    order = []
    for t in toks:
        if t == "备用号":
            if not cfg["peers"]:
                return {"ok": False, "text": "配置里还没配备用号（peers 为空），"
                        "先在配置文件 peers 里加上再切。"}
            order += cfg["peers"]
            continue
        target = PEER_ALIASES.get(t, t)
        if target != "main" and target not in cfg["peers"]:
            return {"ok": False,
                    "text": f"配置里没有「{t}」这个号，先在配置文件 peers 里加上再切。"}
        order.append(target)
    order = list(dict.fromkeys(order))
    if not order:
        return {"ok": False, "text": "没听清优先谁，可以说「优先备用号」"
                "「优先2号3号」「优先主号2号」。"}
    cfg["priority"] = order
    cfg["enabled"] = True
    _save(CFG_PATH, cfg)
    label = "".join(peer_label(a) for a in order)
    return {"ok": True, "enabled": True, "priority": order,
            "text": f"调度优先{label}：按这个顺序派，没列的号只在列的都忙/"
                    "不通/失败时补上兜底。（已写配置文件）"}


def selftest():
    import tempfile
    global CFG_PATH, STATE_PATH
    with tempfile.TemporaryDirectory() as d:
        CFG_PATH = os.path.join(d, "cfg.json")
        STATE_PATH = os.path.join(d, "state.json")
        first = decide("image")
        assert first["account"] == "main"  # 默认关
        finish(first["task_id"])
        set_enabled(True)
        cfg = load_cfg(); cfg["peers"] = ["peer1", "peer2"]; _save(CFG_PATH, cfg)
        a = decide("image", "一"); b = decide("image", "二")
        c = decide("image", "三"); e = decide("image", "四")
        assert (a["account"], b["account"], c["account"]) == \
            ("main", "peer1", "peer2"), (a, b, c)
        assert e["account"] == "main" and e["queued_on_main"]
        assert decide("sing")["account"] == "main"  # 按类型分开算
        f = finish(b["task_id"], ok=False)
        assert f["fallback"] == "peer2"  # 失败先补下一个号
        assert decide("image")["account"] == "peer1"  # 释放后复用
        bi = decide("video", kind="builtin")
        assert bi["account"] in ("peer1", "peer2"), bi
        finish(bi["task_id"])
        # 优先号切换: 别名解析 + 写配置 + 两种 kind 都先派优先号
        _save(STATE_PATH, {"running": []})  # 清在跑, 优先号断言不受占用干扰
        cfg = load_cfg(); cfg["peers"] = ["backup", "third"]; _save(CFG_PATH, cfg)
        assert set_priority("备用号")["priority"] == ["backup", "third"]
        assert load_cfg()["enabled"]
        assert decide("image")["account"] == "backup"  # local 也先派备用号
        assert decide("image")["account"] == "third"   # 备用号按顺序顺延
        assert decide("image")["account"] == "main"    # 列的都忙, 没列的兜底
        _save(STATE_PATH, {"running": []})
        assert set_priority("3号")["priority"] == ["third"]
        assert decide("image")["account"] == "third"   # 单列也行
        _save(STATE_PATH, {"running": []})
        assert set_priority("主号2号")["priority"] == ["main", "backup"]
        assert decide("image", kind="builtin")["account"] == "main"
        assert decide("image", kind="builtin")["account"] == "backup"
        assert decide("image", kind="builtin")["account"] == "third"  # 没列兜底
        assert not set_priority("9号")["ok"]  # 没配的号不乱切
        _save(STATE_PATH, {"running": []})
        set_priority("备用号")
        x = decide("image"); assert x["account"] == "backup"
        assert finish(x["task_id"], ok=False)["fallback"] == "third"  # 列内下一个补派
        assert decide("image", unavailable={"backup"})["account"] == "third"  # 不通跳过
        assert decide("image", unavailable={"backup", "third"})["account"] == "main"
        set_enabled(False)
        assert decide("video")["account"] == "main"
    print("generation_dispatch selftest ok")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action")
    p.add_argument("--type", default="image")
    p.add_argument("--title", default="")
    p.add_argument("--kind", default="local", choices=["builtin", "local"])
    p.add_argument("--id", default="")
    p.add_argument("--ok", type=int, default=1)
    p.add_argument("--enabled", type=int, default=0)
    p.add_argument("--priority", default=None)
    a = p.parse_args()
    if a.action == "selftest":
        selftest(); return
    if a.action == "decide":
        if a.type not in TYPES:
            print(json.dumps({"ok": False, "error": "type 必须是 image/video/sing"},
                             ensure_ascii=False)); return
        out = decide(a.type, a.title, a.kind)
    elif a.action == "finish":
        out = finish(a.id, bool(a.ok))
    elif a.action == "status":
        out = status()
    elif a.action == "set":
        out = (set_priority(a.priority) if a.priority is not None
               else set_enabled(bool(a.enabled)))
    else:
        out = {"ok": False, "error": f"未知 action {a.action}"}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
