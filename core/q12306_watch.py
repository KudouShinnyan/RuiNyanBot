#!/usr/bin/env python3
"""12306 余票提醒（只提醒，不登录、不订票、不抢票）。

默认关: config.json 里 watch_enabled 不为 true、或没有订阅时,
poll 直接返回, 不巡查、不常驻。登记只认主人/信任名单私信,
群里不登记、不露私人路线; 通知走 owner_ops 主人私信出口
(没配通知出口时明说 not_configured, 不假装发了)。

指令（私信）:
  /余票提醒 添加 明天 广州南 虎门 [车次] [席别]
  /余票提醒 列表
  /余票提醒 删除 <编号>
  /余票提醒 开启|关闭|状态
巡查: python3 q12306_watch.py poll   # timer/cron 低频调用, 默认关
自测: python3 q12306_watch.py selftest
"""
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import q12306 as q

SEAT_NAMES = [name for _, name in q.SEATS]
USAGE = ("余票提醒（主人/信任名单私信登记，通知发主人私信；群里只查票）：\n"
         "/余票提醒 添加 明天 广州南 虎门\n"
         "/余票提醒 添加 广州南 虎门 明天 G123 二等\n"
         "/余票提醒 列表\n"
         "/余票提醒 删除 1\n"
         "/余票提醒 开启（默认关，开了才低频巡查）")


def subs_path():
    return os.path.join(q.DATA_DIR, "subscriptions.json")


def load_subs():
    d = q.load_json_heal(subs_path(), [])
    return d if isinstance(d, list) else []


def save_subs(subs):
    q.atomic_write_json(subs_path(), subs)


def watch_enabled(cfg=None):
    cfg = q.load_config() if cfg is None else cfg
    env = os.environ.get("Q12306_WATCH")
    if env is not None:
        return env.strip() in ("1", "true", "yes", "on")
    return bool(cfg.get("watch_enabled"))


def set_watch_enabled(on):
    cfg = q.load_config()
    cfg["watch_enabled"] = bool(on)
    q.atomic_write_json(q.CONFIG_PATH, cfg)


def parse_add(tokens):
    train = seat = None
    rest = []
    for t in tokens:
        if re.fullmatch(r"[GDCZTKgdcztk]\d{1,5}", t):
            train = t.upper()
        elif t in SEAT_NAMES:
            seat = t
        elif t.endswith("座") and t[:-1] in SEAT_NAMES:
            seat = t[:-1]
        else:
            rest.append(t)
    date, frm, to, _ = q.parse_query(rest, {})
    return {"date": date, "from": frm, "to": to,
            "train": train, "seat": seat}


def _fmt_sub(i, s):
    extra = " ".join(x for x in (s.get("train"), s.get("seat")) if x)
    return (f"{i}. {s['date']} {s['from']}->{s['to']}"
            + (f" {extra}" if extra else "")
            + (f"（最后成功 {s['last_success']}）"
               if s.get("last_success") else ""))


def handle(ctx, arg):
    try:
        import owner_ops
        designated = owner_ops.designated(ctx)
        is_dm = owner_ops.is_dm(ctx)
    except Exception:
        designated = bool(ctx.get("is_owner") or ctx.get("rule_break"))
        is_dm = ctx.get("group_kind") == "c2c"
    if not is_dm:
        return "余票提醒在私信里登记，群里发「查票 明天 广州南 虎门」直接查就行。"
    if not designated:
        return "余票提醒只对主人和信任名单开放。"
    parts = (arg or "").split()
    if not parts or parts[0] in ("帮助", "help", "说明"):
        return (USAGE + f"\n当前状态：{'开' if watch_enabled() else '关（默认）'}"
                f"，订阅 {len(load_subs())} 条。")
    cmd, rest = parts[0], parts[1:]
    subs = load_subs()
    if cmd in ("添加", "add", "订阅"):
        try:
            sub = parse_add(rest)
        except q.UserError as e:
            return str(e) + "\n" + USAGE
        for s in subs:
            if all(s.get(k) == sub[k] for k in sub):
                return "这条已经登记过了：\n" + _fmt_sub(subs.index(s) + 1, s)
        sub.update({"created": int(time.time()), "last_state": None,
                    "last_check": 0, "failures": 0, "last_success": ""})
        subs.append(sub)
        save_subs(subs)
        return ("已登记：\n" + _fmt_sub(len(subs), sub)
                + ("\n巡查已开，有票变化私信通知。" if watch_enabled()
                   else "\n巡查还关着，发 /余票提醒 开启 才开始低频巡查。"))
    if cmd in ("列表", "list", "查看"):
        if not subs:
            return "还没有余票提醒订阅。\n" + USAGE
        return ("余票提醒订阅（巡查"
                + ("开" if watch_enabled() else "关") + "）：\n"
                + "\n".join(_fmt_sub(i + 1, s) for i, s in enumerate(subs)))
    if cmd in ("删除", "取消", "del", "remove"):
        if not rest or not rest[0].isdigit():
            return "删哪条？发 /余票提醒 删除 编号，先 /余票提醒 列表 看编号。"
        i = int(rest[0]) - 1
        if not (0 <= i < len(subs)):
            return f"没有第 {rest[0]} 条，一共 {len(subs)} 条。"
        gone = subs.pop(i)
        save_subs(subs)
        return "已删除：\n" + _fmt_sub(i + 1, gone)
    if cmd in ("开启", "开", "on"):
        set_watch_enabled(True)
        return "余票提醒巡查已开：低频合并查相同路线，有票变化私信通知。timer/cron 接法见 core/q12306.md。"
    if cmd in ("关闭", "关", "off"):
        set_watch_enabled(False)
        return "余票提醒巡查已关，订阅保留不删。"
    if cmd in ("状态", "status"):
        return (f"余票提醒：巡查{'开' if watch_enabled() else '关（默认）'}，"
                f"订阅 {len(subs)} 条。")
    return USAGE


def _available(v):
    return v == "有" or (str(v).isdigit() and int(v) > 0)


def match_state(sub, trains):
    sig, lines = [], []
    for t in trains:
        if sub.get("train") and t["车次"] != sub["train"]:
            continue
        for seat, v in t["席别"].items():
            if sub.get("seat") and seat != sub["seat"]:
                continue
            if _available(v):
                sig.append((t["车次"], seat, v))
                lines.append(f"{t['车次']} {t['出发']}->{t['到达']} {seat}{v}")
    return sorted(sig), lines


def interval_secs(date_iso, now=None):
    try:
        d = datetime.date.fromisoformat(date_iso)
    except ValueError:
        return 6 * 3600
    days = (d - q.shanghai_today()).days
    base = 6 * 3600 if days > 3 else 3600 if days >= 1 else 15 * 60
    jitter = int(hashlib.sha256(date_iso.encode()).hexdigest()[:4], 16) % 120
    return base + jitter


def poll(now=None, query_fn=None, notify_fn=None):
    now = time.time() if now is None else now
    if not watch_enabled():
        return {"ok": True, "skipped": "disabled", "notified": 0}
    subs = load_subs()
    today = q.shanghai_today().isoformat()
    alive = [s for s in subs if s.get("date", "") >= today]
    if len(alive) != len(subs):
        subs = alive
        save_subs(subs)
    if not subs:
        return {"ok": True, "skipped": "no_subs", "notified": 0}
    query_fn = query_fn or (lambda d, f, t: q.query(d, f, t))
    if notify_fn is None:
        def notify_fn(text):
            import owner_ops
            return owner_ops.notify("general", text)
    groups = {}
    for s in subs:
        groups.setdefault((s["date"], s["from"], s["to"]), []).append(s)
    notified = 0
    for (date, frm, to), members in groups.items():
        due = [s for s in members
               if not s.get("last_check")
               or now - s.get("last_check", 0) >=
               interval_secs(date, now) * (2 ** min(s.get("failures", 0), 5))]
        if not due:
            continue
        try:
            trains = query_fn(date, frm, to)
        except Exception:
            for s in due:
                s["failures"] = s.get("failures", 0) + 1
                s["last_check"] = now
            continue
        stamp = datetime.datetime.now(
            datetime.timezone(datetime.timedelta(hours=8))).strftime("%m-%d %H:%M")
        for s in due:
            s["failures"] = 0
            s["last_check"] = now
            s["last_success"] = stamp
            sig, lines = match_state(s, trains)
            sig_key = json.dumps(sig, ensure_ascii=False)
            if sig and sig_key != s.get("last_state"):
                text = (f"🎫 余票提醒 {date} {frm}->{to}\n"
                        + "\n".join(lines[:10])
                        + "\n去 12306 官方 App 下单或候补，票不等人，"
                          "不保证现在还有。")
                r = notify_fn(text)
                if isinstance(r, dict) and r.get("notify_status") == "not_configured":
                    s["notify_pending"] = text
                else:
                    s.pop("notify_pending", None)
                    notified += 1
            s["last_state"] = sig_key
    save_subs(subs)
    return {"ok": True, "notified": notified, "subs": len(subs)}


def selftest():
    import shutil
    tmp = tempfile.mkdtemp(prefix="q12306-watch-")
    old_data, old_cfg = q.DATA_DIR, q.CONFIG_PATH
    old_env = os.environ.pop("Q12306_WATCH", None)
    try:
        q.DATA_DIR = tmp
        q.CONFIG_PATH = os.path.join(tmp, "config.json")
        owner_dm = {"is_owner": True, "group_kind": "c2c", "uid": "o1"}
        group = {"is_owner": True, "group_kind": "group",
                 "group_key": "g1", "uid": "o1"}
        stranger = {"group_kind": "c2c", "uid": "x"}
        assert "私信里登记" in handle(group, "添加 明天 广州南 虎门")
        assert load_subs() == []
        assert "只对主人" in handle(stranger, "添加 明天 广州南 虎门")
        out = handle(owner_dm, "添加 明天 广州南 虎门 G123 二等")
        assert "已登记" in out and "巡查还关着" in out, out
        assert "已登记" in handle(owner_dm, "添加 广州南 虎门 明天")
        assert "1." in handle(owner_dm, "列表")
        called = []
        r = poll(query_fn=lambda *a: called.append(a) or [])
        assert r["skipped"] == "disabled" and not called
        handle(owner_dm, "开启")
        assert watch_enabled()
        trains = [{"车次": "G123", "出发": "08:00", "到达": "08:30",
                   "历时": "00:30", "席别": {"二等": "有", "一等": "无"}}]
        notes = []
        r = poll(now=100000, query_fn=lambda *a: called.append(a) or trains,
                 notify_fn=lambda t: notes.append(t) or {"ok": True})
        assert len(called) == 1 and r["notified"] == 2, (called, r)
        assert "12306 官方 App" in notes[0]
        r = poll(now=100000 + 7200,
                 query_fn=lambda *a: called.append(a) or trains,
                 notify_fn=lambda t: notes.append(t) or {"ok": True})
        assert r["notified"] == 0
        poll(now=100000 + 20000,
             query_fn=lambda *a: (_ for _ in ()).throw(RuntimeError()),
             notify_fn=lambda t: {"ok": True})
        assert all(s["failures"] == 1 for s in load_subs())
        subs = load_subs()
        subs.append({"date": "2020-01-01", "from": "广州南", "to": "虎门",
                     "train": None, "seat": None, "last_check": 0})
        save_subs(subs)
        poll(now=100000 + 40000, query_fn=lambda *a: trains,
             notify_fn=lambda t: {"ok": True})
        assert all(s["date"] >= q.shanghai_today().isoformat()
                   for s in load_subs())
        assert "已删除" in handle(owner_dm, "删除 1")
        assert oct(os.stat(subs_path()).st_mode)[-3:] == "600"
        print("q12306_watch selftest ok")
    finally:
        q.DATA_DIR, q.CONFIG_PATH = old_data, old_cfg
        if old_env is not None:
            os.environ["Q12306_WATCH"] = old_env
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "selftest":
        selftest()
        return 0
    if argv and argv[0] == "poll":
        print(json.dumps(poll(), ensure_ascii=False))
        return 0
    if argv and argv[0] == "cmd":
        arg, ctx = "", {}
        i = 1
        while i < len(argv):
            if argv[i] == "--arg" and i + 1 < len(argv):
                arg = argv[i + 1]; i += 2
            elif argv[i] == "--ctx" and i + 1 < len(argv):
                try:
                    ctx = json.loads(argv[i + 1])
                except Exception:
                    ctx = {}
                i += 2
            else:
                i += 1
        print(json.dumps({"ok": True, "text": handle(ctx, arg)},
                         ensure_ascii=False))
        return 0
    print(USAGE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
