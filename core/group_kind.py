#!/usr/bin/env python3
"""群游戏类型定义(纯本地可用): data/group_kinds.json 按 platform:group_key 存
acg(米哈游)/wos(寒霜无尽)/mixed(兼顾)/unknown(未定,默认,不推码)。
管理员群内 /群类型 寒霜|米哈游|兼顾|未定 设置, /群类型 查看(改本群)。
主人私信 /群类型 看各批准群当前类型列表, /群类型 编号或群名 类型 改指定群
(专属菜单入口, 只主人本人, 指定的人不露; 2026-12-28 主人定)。
也可直接改配置文件: {"qq:<group_key>": "wos"}。"""
import json, os, sys
BASE = os.path.dirname(os.path.abspath(__file__))
PATH = os.environ.get("GROUP_KINDS_PATH") or os.path.join(BASE, "data", "group_kinds.json")
ALIASES = {"acg":"acg","米哈游":"acg","原神":"acg","星铁":"acg","wos":"wos","寒霜":"wos","无尽":"wos",
 "mixed":"mixed","兼顾":"mixed","unknown":"unknown","未定":"unknown","清除":"unknown"}
LABELS = {"acg":"米哈游(acg)","wos":"寒霜/无尽(wos)","mixed":"兼顾(mixed)","unknown":"未定(unknown,不推码)"}
PLAT_LABELS = {"qq":"QQ","tg":"Telegram","dc":"Discord","discord":"Discord","wechat":"微信"}
def _load_json(path):
    try: return json.load(open(path, encoding="utf-8"))
    except Exception: return {}
def load():
    return _load_json(PATH)
def get(platform, group_key):
    return load().get(f"{platform}:{group_key}") or "unknown"
def set_kind(platform, group_key, kind):
    d = load(); d[f"{platform}:{group_key}"] = kind
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"; json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, PATH); os.chmod(PATH, 0o600)
def _data_path(env, *parts):
    return os.environ.get(env) or os.path.join(BASE, *parts)
def _routing_groups():
    out = {}
    for g in _load_json(_data_path("CODES_ROUTING_PATH", "data", "codes_routing.json")).get("groups", []):
        gid = g.get("group_openid") or g.get("channel_id")
        plat = {"qq":"qq","discord":"dc","dc":"dc","tg":"tg","telegram":"tg"}.get(g.get("channel"), g.get("channel"))
        if gid and plat:
            out[f"{plat}:{gid}"] = {"name": g.get("name") or "", "platform": plat,
                                    "group_key": gid, "games": g.get("games") or []}
    return out
def known_groups():
    """批准/见过的群汇总: migration 记录 + 路由配置 + 已设类型 + QQ 批准名单。
    返回 [(key, {name, platform, group_key, games?}), ...] 稳定排序供编号消歧。"""
    out = {}
    try:
        sys.path.insert(0, BASE)
        import migration as _mig
        for k, g in (_mig.known_groups() or {}).items():
            out[k] = dict(g)
    except Exception:
        pass
    for k, g in _routing_groups().items():
        cur = out.setdefault(k, {})
        for f in ("name", "platform", "group_key", "games"):
            if g.get(f) and not cur.get(f):
                cur[f] = g[f]
    for k in load():
        if ":" in k:
            out.setdefault(k, {"platform": k.split(":", 1)[0], "group_key": k.split(":", 1)[1]})
    allow = _load_json(_data_path("ALLOW_PATH", "data", "allow.json"))
    approved_qq = {str(x) for x in allow.get("approved_groups") or []}
    for gid in approved_qq:
        out.setdefault(f"qq:{gid}", {"platform": "qq", "group_key": gid})
    if approved_qq:  # QQ 只列批准群, 见过但未批准/旧群不混进来
        out = {k: g for k, g in out.items()
               if not k.startswith("qq:") or k.split(":", 1)[1] in approved_qq}
    items = []
    for k, g in out.items():
        plat = g.get("platform") or k.split(":", 1)[0]
        gk = g.get("group_key") or k.split(":", 1)[1]
        items.append((k, {"name": g.get("name") or "", "platform": plat,
                          "group_key": gk, "games": g.get("games") or [],
                          "last_seen": g.get("last_seen") or 0}))
    # 有群名的在前, 再按平台/群名排, 编号每次一致
    items.sort(key=lambda kv: (0 if kv[1]["name"] else 1, kv[1]["platform"],
                               kv[1]["name"], str(kv[1]["group_key"])))
    return items
def effective_kind(key, g):
    """当前生效类型: 显式设置优先; 否则路由 games 推导; QQ/TG 默认米哈游套
    (与 qq.mjs groupKind / telegram 口径一致), 其余未定。"""
    explicit = load().get(key)
    if explicit in LABELS:
        return explicit, True
    games = g.get("games") or []
    wos = "hanshuang" in games or "wujin" in games
    acg = any(x in games for x in ("genshin", "starrail", "zzz", "bh3"))
    if wos and acg: return "mixed", False
    if wos: return "wos", False
    if acg: return "acg", False
    if g.get("platform") in ("qq", "tg"): return "acg", False
    return "unknown", False
def _display_name(g):
    return g.get("name") or f"(群名没存到·{PLAT_LABELS.get(g.get('platform'), g.get('platform'))}群)"
def _list_text(items):
    lines = ["各批准群当前类型（私信改：/群类型 编号或群名 米哈游|寒霜|兼顾|未定）："]
    for i, (k, g) in enumerate(items, 1):
        kind, explicit = effective_kind(k, g)
        src = "" if explicit else "（默认）"
        lines.append(f"{i}. {_display_name(g)}（{PLAT_LABELS.get(g['platform'], g['platform'])}）"
                     f"：{LABELS[kind]}{src}")
    lines.append("群里发 /群类型 类型 还是改本群；这里改的是指定群，菜单显隐与推码默认跟着走。")
    return "\n".join(lines)
def _pick(items, token):
    token = (token or "").strip()
    if token.isdigit() and 1 <= int(token) <= len(items):
        return items[int(token) - 1], None
    hits = [it for it in items if it[1].get("name") == token]
    if len(hits) == 1:
        return hits[0], None
    if len(hits) > 1:
        return None, hits
    try:
        sys.path.insert(0, BASE)
        import migration as _mig
        fuzzy = [it for it in items if it[1].get("name")
                 and _mig._similar(token, it[1]["name"]) >= 0.85]
    except Exception:
        fuzzy = [it for it in items if token and token in (it[1].get("name") or "")]
    if len(fuzzy) == 1:
        return fuzzy[0], None
    if len(fuzzy) > 1:
        return None, fuzzy
    return None, []
def handle_private(ctx, arg):
    if not (ctx.get("from_owner") or ctx.get("is_owner")):
        return "这个暂时只给指定的人用哦。"
    items = known_groups()
    a = (arg or "").strip()
    if not a or a in ("列表", "查看", "list"):
        if not items:
            return "还没记录到批准群。群里发 /群类型 类型 先给本群设一个，这里就会列出来。"
        return _list_text(items)
    parts = a.rsplit(None, 1)
    if len(parts) < 2 or ALIASES.get(parts[1].lower()) is None:
        return ("用法：/群类型 看各群类型列表；/群类型 编号或群名 米哈游|寒霜|兼顾|未定 改指定群。\n"
                + _list_text(items))
    token, kind = parts[0].strip(), ALIASES[parts[1].lower()]
    picked, ambiguous = _pick(items, token)
    if ambiguous:
        lines = [f"叫「{token}」的群有 {len(ambiguous)} 个，带编号改更准："]
        for k, g in ambiguous:
            idx = [i for i, it in enumerate(items, 1) if it[0] == k][0]
            lines.append(f"{idx}. {_display_name(g)}（{PLAT_LABELS.get(g['platform'], g['platform'])}）")
        return "\n".join(lines)
    if not picked:
        return f"没找到「{token}」这个群，先 /群类型 看列表对编号。\n" + _list_text(items)
    key, g = picked
    set_kind(g["platform"], g["group_key"], kind)
    return (f"「{_display_name(g)}」（{PLAT_LABELS.get(g['platform'], g['platform'])}）"
            f"类型已设为{LABELS[kind]}，菜单和兑换码推送按这个走。")
def handle(ctx, arg):
    if ctx.get("group_kind") == "c2c" or not ctx.get("group_key"):
        return handle_private(ctx, arg)
    cur = ctx.get("group_kind") or get(ctx.get("platform"), ctx.get("group_key"))
    a = (arg or "").strip()
    if not a:
        return (f"本群类型：{LABELS.get(cur,cur)}。管理员可改：/群类型 米哈游|寒霜|兼顾|未定"
                "（菜单按类型显隐，兑换码推送按类型走，未定不推码）。")
    kind = ALIASES.get(a.lower())
    if not kind:
        return "没认出这个类型，写 米哈游 / 寒霜 / 兼顾 / 未定。"
    if not (ctx.get("is_owner") or ctx.get("is_admin") or ctx.get("rule_break")):
        return "群类型只有主人/管理员能改。"
    set_kind(ctx.get("platform"), ctx.get("group_key"), kind)
    return f"本群类型已设为{LABELS[kind]}，菜单和兑换码推送按这个走。"
def selftest():
    import tempfile
    global PATH
    old = PATH
    with tempfile.TemporaryDirectory() as td:
        os.environ["GROUP_KINDS_PATH"] = os.path.join(td, "kinds.json")
        os.environ["MIGRATION_PATH"] = os.path.join(td, "migration.json")
        os.environ["CODES_ROUTING_PATH"] = os.path.join(td, "routing.json")
        os.environ["ALLOW_PATH"] = os.path.join(td, "allow.json")
        PATH = os.environ["GROUP_KINDS_PATH"]
        json.dump({"groups": [
            {"channel": "qq", "group_openid": "g1", "name": "示例原神群", "games": ["genshin"]},
            {"channel": "qq", "group_openid": "g2", "name": "示例寒霜群", "games": ["hanshuang"]},
        ]}, open(os.environ["CODES_ROUTING_PATH"], "w", encoding="utf-8"), ensure_ascii=False)
        json.dump({"approved_groups": ["g1", "g2", "g3"]},
                  open(os.environ["ALLOW_PATH"], "w", encoding="utf-8"))
        owner_dm = {"group_kind": "c2c", "group_key": "", "platform": "qq",
                    "is_owner": True, "from_owner": True}
        lst = handle(owner_dm, "")
        assert "示例原神群" in lst and "米哈游" in lst, lst
        assert "示例寒霜群" in lst and "寒霜" in lst, lst
        # 群名改
        r = handle(owner_dm, "示例原神群 寒霜")
        assert "已设为" in r and get("qq", "g1") == "wos", r
        # 编号改(列表顺序: 有名在前按群名排, 示例原神群=1 示例寒霜群=2)
        r = handle(owner_dm, "2 兼顾")
        assert get("qq", "g2") == "mixed", r
        # 非主人私信不露
        r = handle({"group_kind": "c2c", "group_key": "", "platform": "qq",
                    "rule_break": True}, "")
        assert "示例" not in r, r
        # 群里改本群不变
        gctx = {"group_kind": "acg", "group_key": "g9", "platform": "qq", "is_admin": True}
        assert "本群类型" in handle(gctx, "")
        assert "已设为" in handle(gctx, "寒霜") and get("qq", "g9") == "wos"
        assert "只有主人/管理员" in handle(
            {"group_kind": "acg", "group_key": "g9", "platform": "qq"}, "米哈游")
    PATH = old
    for k in ("GROUP_KINDS_PATH", "MIGRATION_PATH", "CODES_ROUTING_PATH", "ALLOW_PATH"):
        os.environ.pop(k, None)
    return {"ok": True}
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        print(json.dumps(selftest(), ensure_ascii=False))
