#!/usr/bin/env python3
"""主人跨平台通知 + 新群批准 + 专属运维命令(2026-12-24)。

1) notify(): 扫码登录/持续夺舍新地址/源挂/验证码/批准新群等主人通知。
   通知出口配置化: owner_notify.json 配 commands{平台:[命令...]}
   (命令从 stdin 读正文, 各适配器 --notify-owner 即此形态) 或
   platforms 列表(走既有桥出口); 默认空/没文件=不通知,
   结果带 notify_status=not_configured 明说, 不假装发了。
   微信小号 paused.flag 存在时扫码类通知全渠道拦截(不改走其他渠道推码)。
   日志只记 kind/平台/状态, 不记正文(可能含地址/口令)。
2) 新群批准: 被拉进未批准群 register_group() 登记(带 platform+adapter
   维度)并私信主人附平台/群名, 主人私信 /批准群 <编号> 或
   /拒绝群 <编号>; 没批准群里安静。同群登记通知 1 小时节流;
   拒绝后 7 天抑制期不再登记/通知(过了可重新登记); 账本封顶
   500 条、pending/rejected 超 30 天清理、文件锁+原子写。
   批准即时生效: 各适配器每次判定查配置白名单∪账本 approved
   (账本路径 group_approvals_file 配置化, 默认 core/data/)。
3) 专属命令(私信指定的人): /信任名单 /重启桥接 /清缓存 /备份导出 /怼人目标。
纯本地可跑; 路径可用环境变量覆盖(OWNER_OPS_DATA_DIR 等), 公开仓默认空配置不误跑。
"""
import contextlib, hashlib, json, os, shutil, subprocess, sys, tarfile, time
try:
    import fcntl
except ImportError:
    fcntl = None
BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA = os.environ.get("OWNER_OPS_DATA_DIR") or os.path.join(BASE, "data")
def _p(env, *parts): return os.environ.get(env) or os.path.join(*parts)
QQ_DIR = _p("QQ_BRIDGE_DIR", BASE if os.path.exists(os.path.join(BASE, "qq.mjs")) else os.path.join(ROOT, "qq-bridge"))
TG_DIR = _p("TG_BRIDGE_DIR", ROOT, "telegram-bridge")
DC_DIR = _p("DC_BRIDGE_DIR", ROOT, "discord-bridge")
WX_DIR = _p("WX_BRIDGE_DIR", ROOT, "wechat-bridge")
APPROVALS = os.environ.get("OWNER_OPS_APPROVALS_FILE") or os.path.join(DATA, "group_approvals.json")
NOTIFY_CONFIG = os.environ.get("OWNER_OPS_NOTIFY_CONFIG") or os.path.join(DATA, "owner_notify.json")
PLATFORMS = ("qq", "tg", "dc", "wx", "wechat")
REGISTER_THROTTLE_SECS = 3600       # 同群登记通知节流 1 小时
REJECT_SUPPRESS_SECS = 7 * 86400    # 拒绝后抑制期 7 天
LEDGER_CAP = 500
LEDGER_TTL_SECS = 30 * 86400        # pending/rejected 超 30 天清理
LOG = os.path.join(DATA, "owner_notify_log.jsonl")
KINDS = {"qr": "扫码登录", "possession": "持续夺舍", "source_down": "源挂了",
         "captcha": "验证码", "group_approve": "批准新群", "general": "通知"}
def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except Exception: return default
def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600); os.replace(tmp, path)
def designated_ids():
    """指定的人名单: 默认只有主人(is_owner); 额外 designated_ids
    配置在 DATA/designated_ids.json({"designated_ids":[...]}) 或
    环境变量 OWNER_OPS_DESIGNATED_IDS(逗号分隔)。dispatch 路由
    owner_ops 在 rule_break 补齐之前, 指定的人靠这份名单认账号,
    不靠昵称, 也不等 rule_break。"""
    ids = {x.strip() for x in
           os.environ.get("OWNER_OPS_DESIGNATED_IDS", "").split(",")
           if x.strip()}
    data = _load(os.path.join(DATA, "designated_ids.json"), {})
    rows = data.get("designated_ids") if isinstance(data, dict) else data
    ids |= {str(x) for x in (rows or []) if str(x)}
    return ids
def designated(ctx):
    if ctx.get("is_owner") or ctx.get("rule_break") or ctx.get("from_owner"):
        return True
    ids = {str(ctx.get(k)) for k in ("uid", "user_id", "raw_id")
           if ctx.get(k)}
    ids |= {str(x) for x in (ctx.get("identity_ids") or []) if str(x)}
    return bool(ids & designated_ids())
def is_dm(ctx): return ctx.get("group_kind") == "c2c" or (not ctx.get("group_key") and ctx.get("group_kind") in (None, "", "c2c"))
def _log(kind, platform, status):
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": int(time.time()), "kind": kind,
                                "platform": platform, "status": status}) + "\n")
    except Exception: pass
def _run(cmd, text, timeout=60):
    if os.environ.get("OWNER_NOTIFY_DRY_RUN") == "1":
        return "dry_run"
    try:
        r = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=timeout)
        out = (r.stdout or "").strip()
        try:
            st = json.loads(out.splitlines()[-1]).get("status", "")
        except Exception: st = ""
        if st in ("sent", "ok", "dry_run"): return "sent"
        if st: return st[:40]
        return "sent" if r.returncode == 0 else f"exit{r.returncode}"
    except subprocess.TimeoutExpired: return "timeout_uncertain"
    except Exception as e: return type(e).__name__
def _senders(text, file=None, force=False):
    """各平台主人私信出口; 没配/没绑定就跳过(能发哪边发哪边)。"""
    out = []
    if os.path.exists(os.path.join(QQ_DIR, "qq.mjs")):
        cmd = ["node", os.path.join(QQ_DIR, "qq.mjs"), "notify-owner"]
        if file: cmd += ["--file", file]
        if force: cmd += ["--owner-initiated"]
        out.append(("qq", cmd))
    cred = _load(os.path.join(TG_DIR, "data", "credentials.json"), {})
    if cred.get("owner_id") and os.path.exists(os.path.join(TG_DIR, "telegram.py")):
        out.append(("tg", [sys.executable, os.path.join(TG_DIR, "telegram.py"),
                           "send-chat", str(cred["owner_id"])]))
    allow = _load(os.path.join(DC_DIR, "data", "allow.json"), {})
    if allow.get("owner_id") and os.path.exists(os.path.join(DC_DIR, "discord.mjs")):
        out.append(("dc", ["node", os.path.join(DC_DIR, "discord.mjs"), "send"]))
    if os.path.exists(os.path.join(WX_DIR, "ilink.py")) and \
            os.path.exists(os.path.join(WX_DIR, "data", "session.json")):
        cmd = [sys.executable, os.path.join(WX_DIR, "ilink.py"),
               "send-media" if file else "send"]
        if file: cmd += ["--file", file]
        out.append(("wx", cmd))
    return out
def notify(kind, text, file=None, platforms=None, force=False,
           notify_config_path=None):
    # force=主人主动指令拉的(如/微信登录), 绕过 paused 拦截; 自动催扫码仍拦
    kind = kind if kind in KINDS else "general"
    if kind == "qr" and not force and os.path.exists(os.path.join(ROOT, "wechat-desktop", "paused.flag")):
        _log(kind, "-", "blocked_wechat_paused")
        return {"ok": False, "status": "blocked_wechat_paused",
                "notify_status": "blocked_wechat_paused", "results": {}}
    cfg = _load(notify_config_path or NOTIFY_CONFIG, {})
    if not isinstance(cfg, dict):
        cfg = {}
    commands = cfg.get("commands") or {}
    want = platforms or cfg.get("platforms") or []
    if not commands and not want:
        # 默认空=不通知, 明说 not_configured, 不假装发了
        _log(kind, "-", "not_configured")
        return {"ok": False, "kind": kind, "results": {},
                "notify_status": "not_configured"}
    results = {}
    if commands:
        for plat, cmd in commands.items():
            if want and plat not in want:
                continue
            if isinstance(cmd, list) and cmd:
                results[plat] = _run([str(c) for c in cmd], text)
                _log(kind, plat, results[plat])
    else:
        for plat, cmd in _senders(text, file, force):
            if plat not in want:
                continue
            results[plat] = _run(cmd, text)
            _log(kind, plat, results[plat])
    sent = any(v in ("sent", "dry_run") for v in results.values())
    return {"ok": sent, "kind": kind, "results": results,
            "notify_status": "sent" if sent else "failed"}
# ---------------- 新群批准 ----------------
@contextlib.contextmanager
def _ledger_lock(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
def _prune_ledger(store, now):
    rows = []
    for e in store.get("pending") or []:
        if e.get("status") in ("pending", "rejected") and \
                now - int(e.get("last_at") or e.get("ts") or 0) > LEDGER_TTL_SECS:
            continue
        rows.append(e)
    if len(rows) > LEDGER_CAP:  # 先丢最旧非 approved, approved 尽量留
        approved = [e for e in rows if e.get("status") == "approved"]
        others = [e for e in rows if e.get("status") != "approved"]
        keep_others = max(0, LEDGER_CAP - len(approved))
        rows = approved + others[-keep_others:] if keep_others else approved[-LEDGER_CAP:]
    store["pending"] = rows
    return store
def _gid(platform, adapter, key):
    return hashlib.sha256(
        f"{platform}:{adapter or ''}:{key}".encode()).hexdigest()[:8]
def _find_entry(store, platform, adapter, key):
    for e in store.get("pending") or []:
        if str(e.get("platform")) == str(platform) and \
                str(e.get("key")) == str(key) and \
                (not e.get("adapter") or not adapter or
                 str(e["adapter"]) == str(adapter)):
            return e
    return None
def register_group(platform, key, name="", notify_owner=True, adapter="",
                   approvals_path=None, notify_config_path=None, now=None):
    """未批准群登记: 同群 1 小时节流通知; rejected 7 天抑制期;
    未知 platform 直接报错不登记。返回带 notify_status。"""
    key = str(key or "").strip()
    if platform not in PLATFORMS:
        return {"ok": False, "error": f"未知 platform: {platform}",
                "notify_status": "not_registered"}
    if not key:
        return {"ok": False, "error": "no key",
                "notify_status": "not_registered"}
    now = int(time.time() if now is None else now)
    path = approvals_path or APPROVALS
    with _ledger_lock(path):
        store = _prune_ledger(_load(path, {"pending": []}), now)
        hit = _find_entry(store, platform, adapter, key)
        if hit is not None:
            hit["count"] = hit.get("count", 1) + 1
            hit["last_at"] = now
            if name:
                hit["name"] = name
            if adapter and not hit.get("adapter"):
                hit["adapter"] = adapter
            if hit.get("status") == "approved":
                _save(path, store)
                return {"ok": True, "id": hit["id"], "new": False,
                        "status": "approved",
                        "notify_status": "already_approved"}
            if hit.get("status") == "rejected" and \
                    now - int(hit.get("decided_at") or 0) < REJECT_SUPPRESS_SECS:
                _save(path, store)
                return {"ok": True, "id": hit["id"], "new": False,
                        "status": "rejected",
                        "notify_status": "rejected_suppressed"}
            if hit.get("status") == "rejected":  # 抑制期过, 重新待批准
                hit["status"] = "pending"
                hit.pop("decided_at", None)
                hit["last_notify_at"] = 0
            throttled = now - int(hit.get("last_notify_at") or 0) < REGISTER_THROTTLE_SECS
            if not throttled:
                hit["last_notify_at"] = now
            _save(path, store)
            entry, is_new = hit, False
        else:
            entry = {"id": _gid(platform, adapter, key),
                     "platform": platform, "adapter": adapter or "",
                     "key": key, "name": name or "", "ts": now,
                     "last_at": now, "last_notify_at": now, "count": 1,
                     "status": "pending"}
            store["pending"].append(entry)
            _prune_ledger(store, now)
            _save(path, store)
            is_new, throttled = True, False
    if throttled:
        return {"ok": True, "id": entry["id"], "new": is_new,
                "status": "pending", "notify_status": "throttled"}
    if notify_owner:
        plat = {"qq": "QQ", "tg": "Telegram", "dc": "Discord",
                "wx": "微信", "wechat": "微信"}.get(platform, platform)
        r = notify("group_approve",
                   f"被拉进未批准的{plat}群「{name or entry.get('name') or '群名拿不到'}」，还没开始服务。\n"
                   f"批准发 /批准群 {entry['id']}，拒绝发 /拒绝群 {entry['id']}（私信发就行）。",
                   notify_config_path=notify_config_path)
        return {"ok": True, "id": entry["id"], "new": is_new,
                "status": "pending",
                "notify_status": r.get("notify_status", "failed")}
    return {"ok": True, "id": entry["id"], "new": is_new,
            "status": "pending", "notify_status": "disabled"}
def _apply_approve(entry):
    """账本 approved 即时生效是主路径(适配器查账本); 这里再兼容写
    旧桥 allow.json(目录存在才写)。未知 platform 报错。"""
    plat, key = entry["platform"], entry["key"]
    if plat not in PLATFORMS:
        return f"未知 platform「{plat}」，批准不了，先核对登记来源。"
    try:
        if plat == "qq" and os.path.isdir(os.path.join(QQ_DIR, "data")):
            p = os.path.join(QQ_DIR, "data", "allow.json"); a = _load(p, {})
            a.setdefault("approved_groups", [])
            if key not in a["approved_groups"]: a["approved_groups"].append(key)
            _save(p, a)
        elif plat == "tg" and os.path.isdir(os.path.join(TG_DIR, "data")):
            p = os.path.join(TG_DIR, "data", "allow.json"); a = _load(p, {})
            a.setdefault("approved_chats", [])
            k = int(key)
            if k not in a["approved_chats"]: a["approved_chats"].append(k)
            _save(p, a)
        elif plat == "dc" and os.path.isdir(os.path.join(DC_DIR, "data")):
            p = os.path.join(DC_DIR, "data", "allow.json"); a = _load(p, {})
            a.setdefault("approved_channels", [])
            if str(key) not in [str(x) for x in a["approved_channels"]]:
                a["approved_channels"].append(str(key))
            _save(p, a)
    except Exception as e:
        return f"批准记录好了，但写{plat}批准名单失败（{type(e).__name__}），稍后再试一次。"
    return ""
def handle_approval(ctx, arg, action, approvals_path=None):
    if not is_dm(ctx): return "这个在私聊里处理，群里不聊这个。"
    if not designated(ctx): return "这个暂时只给指定的人用哦。"
    path = approvals_path or APPROVALS
    with _ledger_lock(path):
        store = _prune_ledger(_load(path, {"pending": []}),
                              int(time.time()))
        pend = [e for e in store["pending"] if e.get("status") == "pending"]
        if action == "list":
            if not pend: return "没有待批准的新群。"
            lines = ["待批准新群："]
            for e in pend:
                lines.append(f"· {e['platform']}/{e.get('adapter') or '-'}「{e.get('name') or '群名拿不到'}」"
                             f" /批准群 {e['id']} /拒绝群 {e['id']}")
            return "\n".join(lines)
        gid = (arg or "").strip().split()[0] if (arg or "").strip() else ""
        if not gid and len(pend) == 1: gid = pend[0]["id"]
        hit = next((e for e in pend if e["id"] == gid), None)
        if not hit:
            return "没找到这个编号，发 /待批准群 看列表。" if gid else \
                "有多个待批准，发 /待批准群 看编号再批准。"
        if action == "approve" and hit.get("platform") not in PLATFORMS:
            return f"未知 platform「{hit.get('platform')}」，批准不了，先核对登记来源。"
        hit["status"] = "approved" if action == "approve" else "rejected"
        hit["decided_at"] = int(time.time()); hit["last_at"] = hit["decided_at"]
        _save(path, store)
    if action == "reject":
        return f"好，{hit['platform']}群「{hit.get('name') or hit['id']}」不批准，继续安静（7天内不再登记提醒）。"
    err = _apply_approve(hit)
    return err or f"批准了，{hit['platform']}群「{hit.get('name') or hit['id']}」开始服务。"
# ---------------- 专属运维命令 ----------------
def _trusted_path(): return os.path.join(DATA, "trusted_users.json")
def handle_trusted(ctx, arg):
    parts = (arg or "").strip().split()
    data = _load(_trusted_path(), {"trusted": []})
    trusted = data.get("trusted") or []
    if not parts or parts[0] in ("列表", "list"):
        if not trusted: return "信任名单是空的。加人：/信任名单 加 <昵称>（账号标识在群记录里对上才生效）"
        return "信任名单：\n" + "\n".join(
            f"· {t.get('name') or '未命名'}" for t in trusted) + \
            "\n加：/信任名单 加 <昵称>　删：/信任名单 删 <昵称>"
    if parts[0] in ("加", "添加", "add") and len(parts) > 1:
        name = parts[1]
        if any(t.get("name") == name for t in trusted): return f"「{name}」已经在信任名单里了。"
        # 账号标识靠群记录昵称解析(同 diss resolve), 对不上不硬加防冒充
        hashes = []
        try:
            sys.path.insert(0, BASE); import diss
            hashes = list(diss.resolve_nickname(name) or [])
        except Exception: pass
        if len(hashes) != 1:
            return f"群记录里叫「{name}」的账号候选{len(hashes)}个，对不上不硬加，确认是哪个群的谁再说。"
        trusted.append({"name": name, "uid_hash": hashes[0],
                        "scope": "专属命令增删(2026-12-24)", "added_at": int(time.time())})
        data["trusted"] = trusted; _save(_trusted_path(), data)
        return f"「{name}」加进信任名单了。"
    if parts[0] in ("删", "删除", "remove", "del") and len(parts) > 1:
        name = parts[1]; before = len(trusted)
        data["trusted"] = [t for t in trusted if t.get("name") != name]
        if len(data["trusted"]) == before: return f"信任名单里没有「{name}」。"
        _save(_trusted_path(), data); return f"「{name}」从信任名单删了。"
    return "用法：/信任名单（看）/信任名单 加 <昵称>/信任名单 删 <昵称>"
BRIDGES = {"qq": "qq-bridge", "tg": "telegram-bridge", "dc": "discord-bridge",
           "微信": "wechat-bridge", "wx": "wechat-bridge"}
def handle_restart(ctx, arg):
    name = (arg or "").strip().lower()
    targets = [BRIDGES[name]] if name in BRIDGES else list(dict.fromkeys(BRIDGES.values()))
    if name and name not in BRIDGES:
        return "用法：/重启桥接（全部）或 /重启桥接 qq|tg|dc|微信"
    if os.environ.get("OWNER_OPS_DRY_RUN") == "1":
        return "（演练）会重启：" + "、".join(targets)
    done, fail = [], []
    for unit in targets:
        try:
            r = subprocess.run(["systemctl", "restart", unit],
                               capture_output=True, text=True, timeout=60)
            (done if r.returncode == 0 else fail).append(unit)
        except Exception: fail.append(unit)
    return ("重启好了：" + "、".join(done) if done else "") + \
           ("\n没重启成：" + "、".join(fail) + "（看门狗会兜底拉起）" if fail else "")
CACHE_PATTERNS = ("*_cache.json", "caps_cache.json", "image_reuse_index.json")
def handle_clear_cache(ctx, arg):
    import glob
    freed, n = 0, 0
    for pat in CACHE_PATTERNS:
        for p in glob.glob(os.path.join(DATA, pat)):
            try:
                freed += os.path.getsize(p); os.remove(p); n += 1
            except Exception: pass
    for d in ("__pycache__",):
        p = os.path.join(BASE, d)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True); n += 1
    return f"缓存清了（{n}项，约{freed//1024}KB），下次用会自动重建。"
def handle_backup(ctx, arg):
    out_dir = os.path.join(DATA, "backups"); os.makedirs(out_dir, exist_ok=True)
    name = f"backup-{time.strftime('%Y%m%d%H%M%S')}.tar.gz"
    path = os.path.join(out_dir, name)
    skip = ("credentials", "cookie", "token", "secret", "session", "allow.json",
            "diss_config", "trusted_users", "backups", "chatlog", "queue")
    count = 0
    with tarfile.open(path, "w:gz") as tar:
        for root, dirs, files in os.walk(DATA):
            dirs[:] = [d for d in dirs if not any(s in d.lower() for s in skip)]
            for fn in files:
                if any(s in fn.lower() for s in skip): continue
                if not fn.endswith((".json", ".md", ".txt")): continue
                full = os.path.join(root, fn)
                tar.add(full, arcname=os.path.relpath(full, DATA)); count += 1
    os.chmod(path, 0o600)
    return (f"备份导出好了：data/backups/{name}（{count}个配置/状态文件，"
            "不含凭证/名单/聊天记录）。")
def handle_diss_target(ctx, arg):
    parts = (arg or "").strip().split()
    sys.path.insert(0, BASE)
    try: import diss
    except Exception: return "怼人模块没找到。"
    cfg = diss.load(); targets = cfg.get("targets") or []
    if not parts or parts[0] in ("列表", "list"):
        names = "、".join(t.get("nickname", "?") for t in targets) or "（空）"
        return f"怼人目标：{names}\n添加：/怼人目标 添加 <昵称>　删除：/怼人目标 删除 <昵称>"
    if parts[0] in ("加", "添加", "add") and len(parts) > 1:
        r = subprocess.run([sys.executable, os.path.join(BASE, "diss.py"),
                            "add-target", parts[1]], capture_output=True, text=True, timeout=30)
        try: return json.loads(r.stdout.strip().splitlines()[-1]).get("text") or \
                    json.loads(r.stdout.strip().splitlines()[-1]).get("error", "没加上。")
        except Exception: return "没加上，群记录里对不上这个昵称。"
    if parts[0] in ("删", "删除", "remove", "del") and len(parts) > 1:
        r = subprocess.run([sys.executable, os.path.join(BASE, "diss.py"),
                            "remove-target", parts[1]], capture_output=True, text=True, timeout=30)
        try:
            d = json.loads(r.stdout.strip().splitlines()[-1])
            return d.get("text") or d.get("error", "没删掉。")
        except Exception: return "没删掉。"
    return "用法：/怼人目标（看）/怼人目标 添加 <昵称>/怼人目标 删除 <昵称>"
def handle(ctx, cmd, arg):
    if not is_dm(ctx): return "这个在私聊里设置，群里不聊这个。"
    if not designated(ctx): return "这个暂时只给指定的人用哦。"
    if cmd in ("批准群",): return handle_approval(ctx, arg, "approve")
    if cmd in ("拒绝群",): return handle_approval(ctx, arg, "reject")
    if cmd in ("待批准群", "新群批准"): return handle_approval(ctx, arg, "list")
    if cmd == "信任名单": return handle_trusted(ctx, arg)
    if cmd == "重启桥接": return handle_restart(ctx, arg)
    if cmd == "清缓存": return handle_clear_cache(ctx, arg)
    if cmd == "备份导出": return handle_backup(ctx, arg)
    if cmd == "怼人目标": return handle_diss_target(ctx, arg)
    if cmd in ("怼人形式", "怼人冷却", "怼人文案池","怼人文案", "怼人开关", "怼人关键词"):
        sys.path.insert(0, BASE)
        try:
            import diss as _diss
            return _diss.handle_fixed_command(cmd, arg)
        except Exception:
            return "怼人模块没找到。"
    return "没这个专属命令。"
def main():
    import argparse
    p = argparse.ArgumentParser(); sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("notify"); n.add_argument("--kind", default="general")
    n.add_argument("--file", default=None); n.add_argument("--platforms", default="")
    r = sub.add_parser("register-group"); r.add_argument("--platform", required=True)
    r.add_argument("--key", required=True); r.add_argument("--name", default="")
    r.add_argument("--adapter", default="")
    r.add_argument("--no-notify", action="store_true")
    a = p.parse_args()
    if a.cmd == "notify":
        text = sys.stdin.read().strip()
        print(json.dumps(notify(a.kind, text, a.file,
                                [x for x in a.platforms.split(",") if x] or None),
                         ensure_ascii=False))
    else:
        print(json.dumps(register_group(a.platform, a.key, a.name,
                                        not a.no_notify, adapter=a.adapter),
                         ensure_ascii=False))
def selftest():
    import tempfile
    ok = []
    def check(name, cond):
        ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name)
    with tempfile.TemporaryDirectory() as td:
        ap = os.path.join(td, "group_approvals.json")
        nc = os.path.join(td, "owner_notify.json")
        _now = int(time.time())
        r1 = register_group("qq", "G1", "测试群", adapter="qq-official",
                            approvals_path=ap, notify_config_path=nc,
                            now=_now)
        check("登记带adapter维度、默认不通知明说",
              r1["ok"] and r1["new"]
              and r1["notify_status"] == "not_configured")
        r2 = register_group("qq", "G1", "测试群", adapter="qq-official",
                            approvals_path=ap, notify_config_path=nc,
                            now=_now + 60)
        check("同群1小时节流", r2["notify_status"] == "throttled"
              and not r2["new"])
        check("未知platform登记报错",
              not register_group("myspace", "G1", approvals_path=ap)["ok"])
        ctx = {"group_kind": "c2c", "is_owner": True}
        check("待批准列表带adapter",
              "qq-official" in handle_approval(ctx, "", "list",
                                               approvals_path=ap))
        check("拒绝后抑制期不再登记通知",
              "不批准" in handle_approval(ctx, r1["id"], "reject",
                                           approvals_path=ap)
              and register_group("qq", "G1", adapter="qq-official",
                                 approvals_path=ap,
                                 notify_config_path=nc,
                                 now=int(time.time()) + 60)
              ["notify_status"] == "rejected_suppressed")
        # 抑制期过重新登记 + 批准
        store = _load(ap, {})
        store["pending"][0]["decided_at"] = int(time.time()) - REJECT_SUPPRESS_SECS - 1
        _save(ap, store)
        r3 = register_group("qq", "G1", adapter="qq-official",
                            approvals_path=ap, notify_config_path=nc)
        check("抑制期过重新待批准、批准落账本",
              r3["status"] == "pending"
              and "开始服务" in handle_approval(ctx, r3["id"], "approve",
                                                 approvals_path=ap)
              and _load(ap, {})["pending"][0]["status"] == "approved")
        check("非指定的人不能批准",
              "指定的人" in handle_approval(
                  {"group_kind": "c2c", "uid": "stranger"}, r3["id"],
                  "approve", approvals_path=ap))
        os.environ["OWNER_OPS_DESIGNATED_IDS"] = "des1"
        try:
            check("designated_ids认账号(不等rule_break)、默认只有主人",
                  designated({"uid": "des1"})
                  and not designated({"uid": "other"})
                  and designated({"is_owner": True}))
        finally:
            os.environ.pop("OWNER_OPS_DESIGNATED_IDS", None)
        _save(nc, {"commands": {"qq": [sys.executable, "-c",
                 "import sys,json;sys.stdin.read();"
                 "print(json.dumps({'status':'sent'}))"]}})
        check("通知出口配置化commands可发",
              notify("general", "hi", notify_config_path=nc)
              ["notify_status"] == "sent")
        store = {"pending": [{"id": str(i), "platform": "qq",
                              "key": f"G{i}", "status": "pending",
                              "ts": 0, "last_at": int(time.time())}
                             for i in range(LEDGER_CAP + 50)]}
        check("账本封顶", len(_prune_ledger(store, int(time.time()))
                              ["pending"]) == LEDGER_CAP)
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1
if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    main()
