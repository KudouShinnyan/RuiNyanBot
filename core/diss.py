#!/usr/bin/env python3
"""怼人模板化(2026-12-19锐锐定): 配置 data/diss_config.json(0600)。

目标名单/骂词表/指代词/形式比例/按群开关都在配置里, 不再写死某个人。
设置只走私信自然语言: 锐锐/人已魔私信说「以后某某骂你就怼回去」,
AI 理解是谁后调本脚本 CLI 落配置; 对不上账号就追问, 不硬猜。
群里不露设置过程, 普通人无权。

固定命令(主人/信任私信, 纯本地/半智能体兜底; 智能体模式直接
大白话说「以后某某骂你就怼回去」即可, 不用背命令):
  /怼人目标 添加|删除 <昵称>  /怼人形式 <文字 语音 唱歌 生图%>
  /怼人冷却 [秒|作息 秒]  /怼人文案 添加|删除 <池名> <文案>
  /怼人文案池 列表|查看 <池名>|新建 <池名> [触发]|删除 <池名>|恢复 <池名>
  /怼人文案池 绑定|解绑 <池名> <昵称>   (文案池注册表, 按需增减;
  默认内置 通用/作息/工作 三池, 目标可绑多池, 纯本地可用)
  /怼人开关 开|关|群开 <群标识>|群关 <群标识>  /怼人关键词 添加|删除 [指代] <词>

CLI(供AI/维护调用, 输出JSON):
  diss.py show
  diss.py add-target <昵称> [--hash <sender_uid哈希>]
  diss.py remove-target <昵称>
  diss.py add-keyword <词> [--ref] / remove-keyword <词> [--ref]
  diss.py on|off
  diss.py pick-form [--seed N]   按 form_ratio 抽回怼形式(text/voice/sing/image)
  diss.py set-form <text,voice,sing,image 百分比>  如 70,15,5,10
  diss.py group-off <group_openid> / group-on <group_openid>
add-target 不带 --hash 时从 data/chatlog.jsonl 按 sender_name 精确匹配
找 sender_uid; 找不到/多个候选返回 ok:false + candidates, 让AI追问。
"""
import argparse, json, os, random, re, sys

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.environ.get("DISS_CONFIG_PATH") or os.path.join(BASE, "data", "diss_config.json")
CHATLOG = os.path.join(BASE, "data", "chatlog.jsonl")
LEGACY = os.path.join(BASE, "data", "feilong_watch.json")

DEFAULT_INSULT = ["笨", "蠢", "废物", "垃圾", "傻逼", "傻子", "弱智", "智障",
                  "白痴", "脑残", "没脑子", "低能", "废柴", "人工智障",
                  "不会唱歌", "唱歌难听"]
DEFAULT_REF = ["AI", "muse", "缪斯", "机器人", "耗子", "老鼠", "模型"]

# 作息查房型 watch(2026-12-23): 独立于骂词的语义触发——某人总盯着
# 主人作息/催睡觉/阴阳白天出现时怼。patterns 粗筛入队, AI 精准判断
# 是不是在阴阳主人作息, 是才按 reply_templates 抽一句改口吻怼,
# 不提任何具体旧事; 说自己没睡/正常关心/聊别人作息安静不发。
SCHEDULE_WATCH = {
    "kind": "schedule_teasing",
    "cooldown_seconds": 300,
    "form": "text",
    "patterns": [
        r"(群主|锐锐|他|你).{0,6}(还不睡|怎么还不睡|不睡觉|没睡觉|还没睡|睡不睡)",
        r"(还不睡觉|还不睡|怎么还没睡|还没睡啊|还没睡呢|还没睡吗|不睡觉吗|睡不睡觉)",
        r"白天.{0,8}(还醒着|没睡|不睡|出现|冒泡|在群里|还在线)",
        r"(不是|以为|还以为).{0,6}白天.{0,4}睡",
        r"(作息|熬夜|通宵).{0,6}(群主|锐锐|他|你)",
        r"(群主|锐锐).{0,6}(作息|熬夜|通宵|白天睡)",
        # 固定话术变体(2026-12-26): 指向群主/锐锐问做什么工作也算查房式
        # 盯人; 必须带群主/锐锐指向, 普通问职业/修空调梗讨论不命中,
        # 且触发本身只认配置目标账号哈希, 普通人说同样的话不入队。
        r"(群主|锐锐).{0,8}(做什么工作|干什么工作|什么工作|做什么的|干啥的|干什么的)",
        r"(感兴趣|好奇).{0,6}(群主|锐锐).{0,8}(工作|做什么|干什么|干啥)",
        r"(做什么工作的|干什么工作的).{0,4}(群主|锐锐)",
        # 无「感兴趣」版(2026-12-26补充): 裸问也算, 因触发只认目标
        # 账号哈希, 普通人说不入队; 修空调梗语境在 match 里排除。
        r"(做什么工作|干什么工作|做什么工作的|干什么工作的)",
    ],
    "reply_templates": [
        "又来查房了？群主醒着犯法啊",
        "谁规定我白天必须睡，你给我排的班？",
        "作息警察下班吧，没人给你发工资",
        "你是闹钟成精了？天天催人睡觉",
        "我白天出现你难受，那你闭眼",
        "群主不睡你睡不着是吧",
        "白天冒泡还要跟你报备？",
        "你熬不住就睡，别盯着别人作息找平衡",
        "你自己不也醒着呢，查房的先交代自己作息",
    ],
    # 工作类单独文案池(2026-12-26): 做什么工作不是查房, 不套查房文案
    "job_reply_templates": [
        "又查户口了？群主做什么工作还要跟你报备",
        "对群主这么感兴趣，暗恋就直说",
        "群主的工作是当群主，你的工作是打听群主？",
        "问这么细，你是来应聘还是来相亲",
        "群主做什么工作关你什么事，工资又不分你",
    ],
    "note": "只怼盯作息/催睡觉/阴阳白天出现/指向群主问做什么工作的固定话术, 不提具体旧事; 一句收, 冷却内不连怼",
}

def match_schedule_watch(text, watch=None):
    """作息查房语义粗筛: 命中返回 True。自述没睡不算。"""
    t = str(text or "").strip()
    if not t or re.match(r"^(我|俺|咱)(还)?(没睡|不睡|睡不着|熬夜|通宵)", t):
        return False
    if re.search(r"师傅|空调|修空调", t):  # 修空调梗正常讨论不算查房
        return False
    pats = (watch or SCHEDULE_WATCH).get("patterns") or []
    return any(re.search(pat, t) for pat in pats)


def default_config():
    cfg = {
        "enabled": True,
        "targets": [],
        "insult_words": list(DEFAULT_INSULT),
        "ref_words": list(DEFAULT_REF),
        "form_ratio": {"text": 0.7, "voice": 0.15, "sing": 0.05, "image": 0.1},
        "cooldown_seconds": 45,
        "reply_templates": ["就这？骂人都没新词了", "我有名字，叫锐喵，别张口就来",
                            "嘴硬是你的本事，怼回去是我的"],
        "groups": {"default_enabled": True, "disabled_groups": []},
        "note": "怼人配置(2026-12-19模板化): 私信自然语言设置, 群里不露;"
                "目标认sender_uid哈希(sha256(member_openid)前16位)防冒充昵称",
    }
    # 旧写死名单迁移: 大叔迁入行为不变
    try:
        legacy = json.load(open(LEGACY, encoding="utf-8"))
        hashes = legacy.get("sender_uid_hashes") or []
        names = legacy.get("nicknames") or []
        if hashes or names:
            cfg["targets"].append({
                "nickname": names[0] if names else "目标",
                "sender_uid_hashes": hashes,
            })
    except Exception:
        pass
    return cfg


# ---- 文案池注册表(2026-12-26): 不固定通用/作息, 按需增减 ----
# 每池 {id,name,trigger,builtin,templates,bound[昵称]}; 目标可绑多池。
# 默认内置三池; 内置池可删(记 deleted_builtin 防自动复活), 可恢复。
# 旧字段 cfg.reply_templates / watch.reply_templates / job_reply_templates
# 与池双向同步(保存时池->旧字段), 旧代码/口径读旧字段不丢文案。
BUILTIN_POOLS = [
    {"id": "general", "name": "通用", "trigger": "骂人/阴阳锐喵或主人"},
    {"id": "schedule", "name": "作息", "trigger": "盯作息/催睡觉/阴阳白天出现"},
    {"id": "job", "name": "工作", "trigger": "指向群主问做什么工作"},
]
def _builtin_templates(pid):
    if pid == "general":
        return ["就这？骂人都没新词了", "我有名字，叫锐喵，别张口就来",
                "嘴硬是你的本事，怼回去是我的"]
    if pid == "schedule":
        return list(SCHEDULE_WATCH["reply_templates"])
    if pid == "job":
        return list(SCHEDULE_WATCH["job_reply_templates"])
    return []

def ensure_pools(cfg):
    """旧配置迁移建池(不丢文案) + 补齐结构。返回是否改动。"""
    changed = False
    pools = cfg.get("pools")
    if not isinstance(pools, list):
        pools = []
        watch_names = [t.get("nickname") for t in cfg.get("targets") or [] if t.get("watch")]
        plain_names = [t.get("nickname") for t in cfg.get("targets") or [] if not t.get("watch")]
        def merged(key):
            out = []
            for t in cfg.get("targets") or []:
                for x in ((t.get("watch") or {}).get(key) or []):
                    if x not in out: out.append(x)
            return out
        seeds = {"general": (list(cfg.get("reply_templates") or []) or _builtin_templates("general"), plain_names),
                 "schedule": (merged("reply_templates") or _builtin_templates("schedule"), watch_names),
                 "job": (merged("job_reply_templates") or _builtin_templates("job"), watch_names)}
        for b in BUILTIN_POOLS:
            tpl, bound = seeds[b["id"]]
            pools.append({**b, "builtin": True, "templates": tpl,
                          "bound": [n for n in bound if n]})
        cfg["pools"] = pools; changed = True
    for pool in pools:
        for k, v in (("templates", []), ("bound", []), ("trigger", "自定义"),
                     ("builtin", False)):
            if k not in pool:
                pool[k] = v; changed = True
    return changed

def sync_legacy(cfg):
    """池 -> 旧字段, 供仍读旧字段的代码/口径。"""
    by_id = {p.get("id"): p for p in cfg.get("pools") or []}
    if "general" in by_id:
        cfg["reply_templates"] = list(by_id["general"].get("templates") or [])
    for t in cfg.get("targets") or []:
        w = t.get("watch")
        if w:
            if "schedule" in by_id:
                w["reply_templates"] = list(by_id["schedule"].get("templates") or [])
            if "job" in by_id:
                w["job_reply_templates"] = list(by_id["job"].get("templates") or [])

def find_pool(cfg, name):
    name = (name or "").strip()
    for pool in cfg.get("pools") or []:
        if name in (pool.get("name"), pool.get("id")):
            return pool
    return None

def pool_names(cfg):
    return "、".join(p.get("name", "?") for p in cfg.get("pools") or []) or "（无）"


def load():
    try:
        cfg = json.load(open(CONFIG, encoding="utf-8"))
        if isinstance(cfg, dict) and "targets" in cfg:
            r = cfg.get("form_ratio") or {}
            if "image" not in r:  # 2026-12-21 加生图整人: 旧默认80/15/5迁70/15/5/10
                if abs(r.get("text",0)-0.8)<1e-9 and abs(r.get("voice",0)-0.15)<1e-9 and abs(r.get("sing",0)-0.05)<1e-9:
                    cfg["form_ratio"] = {"text":0.7,"voice":0.15,"sing":0.05,"image":0.1}
                else:
                    r["image"] = 0.0; cfg["form_ratio"] = r
                save(cfg)
            if "cooldown_seconds" not in cfg:
                cfg["cooldown_seconds"] = 45
            if ensure_pools(cfg):
                save(cfg)
            return cfg
    except Exception:
        pass
    cfg = default_config()
    save(cfg)
    return cfg


def save(cfg):
    if isinstance(cfg.get("pools"), list):
        sync_legacy(cfg)
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG)


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


def resolve_nickname(name):
    """chatlog 里按 sender_name 精确匹配 sender_uid, 返回 {uid: count}。"""
    found = {}
    try:
        with open(CHATLOG, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get("sender_name") == name and e.get("sender_uid"):
                    found[e["sender_uid"]] = found.get(e["sender_uid"], 0) + 1
    except Exception:
        pass
    return found


def render_settings(cfg=None):
    cfg = cfg or load()
    ratio = cfg.get("form_ratio") or {}
    form = (f"文字{round(ratio.get('text',0)*100)}%/语音{round(ratio.get('voice',0)*100)}%"
            f"/唱歌{round(ratio.get('sing',0)*100)}%/生图{round(ratio.get('image',0)*100)}%")
    lines = [
        "/怼人设置",
        "━━━━━━━━",
        "智能体模式直接大白话说就行，如「以后某某骂你就怼回去」"
        "「别怼某某了」「语音少一点」；下面固定命令是纯本地/半智能体兜底。",
        f"状态：{'开着' if cfg.get('enabled') else '关着'}",
    ]
    ensure_pools(cfg)
    targets = cfg.get("targets") or []
    if not targets:
        lines.append("【目标】还没设")
    for t in targets:
        name = t.get("nickname", "?")
        watch = t.get("watch") or {}
        bound = [p["name"] for p in cfg.get("pools") or [] if name in (p.get("bound") or [])]
        if watch:
            lines += [
                f"【watch · {name}】",
                "触发：盯作息/催睡觉/阴阳白天出现 + 指向群主问做什么工作（只认本人账号）",
                f"冷却：{watch.get('cooldown_seconds', 300)}秒（独立）",
                f"绑定文案池：{'、'.join(bound) or '无'}",
            ]
        else:
            lines += [
                f"【通用怼人 · {name}】",
                f"触发：骂词{len(cfg.get('insult_words') or [])}个 + 指代词"
                f"（{'/'.join(cfg.get('ref_words') or [])}）粗筛，精准判断真骂才怼",
                f"形式：{form}　冷却：{cfg.get('cooldown_seconds', 45)}秒",
                f"绑定文案池：{'、'.join(bound) or '无'}",
            ]
    lines.append("【文案池】按需增减，目标可绑多池")
    for p in cfg.get("pools") or []:
        lines.append(f"· {p.get('name')}池{'（内置）' if p.get('builtin') else ''}"
                     f" {len(p.get('templates') or [])}句 · 触发：{p.get('trigger')}"
                     f" · 绑定：{'、'.join(p.get('bound') or []) or '无'}")
    lines += [
        "━━━━━━━━",
        "固定命令（私信发，群里不露）：",
        "/怼人目标 添加 昵称",
        "/怼人目标 删除 昵称",
        "/怼人形式 70 15 5 10　文字/语音/唱歌/生图百分比",
        "/怼人冷却 45　通用冷却秒数；/怼人冷却 作息 300 改 watch",
        "/怼人文案池 列表　/怼人文案池 查看 池名（文案内容+绑定谁）",
        "/怼人文案池 新建 池名　/怼人文案池 删除 池名　/怼人文案池 恢复 通用",
        "/怼人文案池 绑定 池名 昵称　/怼人文案池 解绑 池名 昵称",
        "/怼人文案 添加 池名 文案　/怼人文案 删除 池名 文案或编号",
        "/怼人关键词 添加 词　/怼人关键词 添加 指代 词",
        "/怼人开关 开　/怼人开关 关　/怼人开关 群关 群标识",
        "复制指令：/怼人设置 文字",
        "（设置只在私信，群里不露）",
    ]
    return "\n".join(lines)


def _pool_view(cfg, pool):
    out = [f"【{pool.get('name')}池{'（内置）' if pool.get('builtin') else ''}"
           f" {len(pool.get('templates') or [])}句】",
           f"触发：{pool.get('trigger')}",
           f"绑定：{'、'.join(pool.get('bound') or []) or '无'}"]
    out += [f"{i+1}. {x}" for i, x in enumerate(pool.get("templates") or [])]
    return "\n".join(out)

def handle_pool_command(cfg, parts):
    ensure_pools(cfg)
    act = parts[0] if parts else "列表"
    if act in ("列表", "list"):
        out = ["【怼人文案池】按需增减，目标可绑多池"]
        for p in cfg.get("pools") or []:
            out.append(f"· {p.get('name')}池{'（内置）' if p.get('builtin') else ''}"
                       f" {len(p.get('templates') or [])}句 · 触发：{p.get('trigger')}"
                       f" · 绑定：{'、'.join(p.get('bound') or []) or '无'}")
        out.append("查看内容：/怼人文案池 查看 池名　新建：/怼人文案池 新建 池名")
        return "\n".join(out)
    if act in ("查看", "看") and len(parts) > 1:
        pool = find_pool(cfg, parts[1])
        return _pool_view(cfg, pool) if pool else f"没有「{parts[1]}」池，现在有：{pool_names(cfg)}"
    if act in ("新建", "加") and len(parts) > 1:
        name = parts[1]
        if find_pool(cfg, name):
            return f"「{name}」池已经有了，发 /怼人文案池 查看 {name} 看内容。"
        trigger = " ".join(parts[2:]).strip() or "自定义（绑定目标命中时智能体判断选用）"
        cfg["pools"].append({"id": "pool_" + name, "name": name, "trigger": trigger,
                             "builtin": False, "templates": [], "bound": []})
        save(cfg)
        return (f"新建「{name}」池了。加文案：/怼人文案 添加 {name} 文案；"
                f"绑人：/怼人文案池 绑定 {name} 昵称")
    if act in ("删除", "删") and len(parts) > 1:
        pool = find_pool(cfg, parts[1])
        if not pool:
            return f"没有「{parts[1]}」池，现在有：{pool_names(cfg)}"
        cfg["pools"].remove(pool)
        if pool.get("builtin"):
            cfg.setdefault("deleted_builtin_pools", [])
            if pool["id"] not in cfg["deleted_builtin_pools"]:
                cfg["deleted_builtin_pools"].append(pool["id"])
        save(cfg)
        extra = f"内置池可恢复：/怼人文案池 恢复 {pool['name']}" if pool.get("builtin") else ""
        return f"「{pool['name']}」池删了（{len(pool.get('templates') or [])}句）。{extra}"
    if act == "恢复" and len(parts) > 1:
        b = next((x for x in BUILTIN_POOLS if parts[1] in (x["name"], x["id"])), None)
        if not b:
            return "只能恢复内置池：通用、作息、工作。"
        if find_pool(cfg, b["name"]):
            return f"「{b['name']}」池还在，不用恢复。"
        watch_names = [t.get("nickname") for t in cfg.get("targets") or [] if t.get("watch")]
        plain_names = [t.get("nickname") for t in cfg.get("targets") or [] if not t.get("watch")]
        bound = plain_names if b["id"] == "general" else watch_names
        cfg["pools"].append({**b, "builtin": True,
                             "templates": _builtin_templates(b["id"]),
                             "bound": [n for n in bound if n]})
        if b["id"] in (cfg.get("deleted_builtin_pools") or []):
            cfg["deleted_builtin_pools"].remove(b["id"])
        save(cfg)
        return f"「{b['name']}」池恢复了（默认{len(_builtin_templates(b['id']))}句）。"
    if act in ("绑定", "解绑") and len(parts) > 2:
        pool = find_pool(cfg, parts[1])
        if not pool:
            return f"没有「{parts[1]}」池，现在有：{pool_names(cfg)}"
        nick = " ".join(parts[2:]).strip()
        if nick not in [t.get("nickname") for t in cfg.get("targets") or []]:
            return (f"目标里没有「{nick}」，先 /怼人目标 添加 {nick}，"
                    "再绑池。现有目标：" + "、".join(
                        t.get("nickname", "?") for t in cfg.get("targets") or []))
        bound = pool.setdefault("bound", [])
        if act == "绑定":
            if nick not in bound: bound.append(nick)
            save(cfg); return f"「{pool['name']}」池绑上「{nick}」了，现在绑：{'、'.join(bound)}"
        if nick in bound: bound.remove(nick)
        save(cfg); return f"「{pool['name']}」池解绑「{nick}」了，现在绑：{'、'.join(bound) or '无'}"
    return ("用法：/怼人文案池 列表　/怼人文案池 查看 池名　/怼人文案池 新建 池名 [触发]\n"
            "/怼人文案池 删除 池名　/怼人文案池 恢复 通用　/怼人文案池 绑定 池名 昵称　/怼人文案池 解绑 池名 昵称")


def handle_fixed_command(cmd, arg):
    """固定命令入口(/怼人形式等), 返回回复文本。权限由调用方把关。"""
    cfg = load()
    parts = (arg or "").strip().split()
    if cmd == "怼人形式":
        if not parts:
            r = cfg.get("form_ratio") or {}
            return (f"当前形式：文字{round(r.get('text',0)*100)}%/语音{round(r.get('voice',0)*100)}%"
                    f"/唱歌{round(r.get('sing',0)*100)}%/生图{round(r.get('image',0)*100)}%\n"
                    "改：/怼人形式 70 15 5 10")
        try:
            vals = [float(v) for v in re.split(r"[,，\s]+", (arg or "").strip()) if v]
            assert len(vals) == 4 and all(v >= 0 for v in vals) and sum(vals) > 0
        except Exception:
            return "格式：/怼人形式 文字 语音 唱歌 生图 百分比，如 /怼人形式 70 15 5 10"
        tot = sum(vals)
        cfg["form_ratio"] = {k: round(v/tot, 4)
                             for k, v in zip(("text","voice","sing","image"), vals)}
        save(cfg)
        return handle_fixed_command("怼人形式", "")
    if cmd == "怼人冷却":
        watch_cd = [str((t.get("watch") or {}).get("cooldown_seconds", 300))
                    for t in cfg.get("targets") or [] if t.get("watch")]
        if not parts:
            return (f"通用冷却 {cfg.get('cooldown_seconds', 45)} 秒"
                    + (f"，watch 冷却 {'/'.join(watch_cd)} 秒" if watch_cd else "")
                    + "\n改：/怼人冷却 60　watch：/怼人冷却 作息 300")
        kind = "作息" if parts[0] in ("作息", "watch") else ""
        num = parts[1] if kind and len(parts) > 1 else parts[0]
        try:
            secs = int(num); assert 0 <= secs <= 86400
        except Exception:
            return "格式：/怼人冷却 60　或　/怼人冷却 作息 300"
        if kind:
            n = 0
            for t in cfg.get("targets") or []:
                if t.get("watch"):
                    t["watch"]["cooldown_seconds"] = secs; n += 1
            if not n:
                return "还没有 watch 目标，先加作息 watch 再改冷却。"
            save(cfg); return f"watch 冷却改成 {secs} 秒了（{n}个目标）。"
        cfg["cooldown_seconds"] = secs; save(cfg)
        return f"通用怼人冷却改成 {secs} 秒了。"
    if cmd == "怼人文案池":
        return handle_pool_command(cfg, parts)
    if cmd == "怼人文案":
        ensure_pools(cfg)
        if not parts or parts[0] in ("列表", "list"):
            if len(parts) > 1:
                pool = find_pool(cfg, parts[1])
                return _pool_view(cfg, pool) if pool else f"没有「{parts[1]}」池，现在有：{pool_names(cfg)}"
            return handle_pool_command(cfg, ["列表"])
        act = parts[0]
        if act not in ("添加", "加", "删除", "删"):
            return "用法：/怼人文案 添加 池名 文案　/怼人文案 删除 池名 文案或编号　/怼人文案 列表 [池名]"
        rest = parts[1:]
        pool = find_pool(cfg, rest[0]) if rest else None
        if pool:
            rest = rest[1:]
        else:
            pool = find_pool(cfg, "通用")
            if not pool:
                return f"没说清哪个池，现在有：{pool_names(cfg)}。格式：/怼人文案 {act} 池名 文案"
        text = " ".join(rest).strip()
        if not text:
            return f"没说文案。格式：/怼人文案 {act} {pool['name']} 文案"
        tpl = pool.setdefault("templates", [])
        if act in ("添加", "加"):
            if text not in tpl:
                tpl.append(text)
            save(cfg); return f"「{pool['name']}」池加上「{text}」了（共{len(tpl)}句）。"
        if text in tpl:
            tpl.remove(text)
        elif text.isdigit() and 1 <= int(text) <= len(tpl):
            text = tpl.pop(int(text) - 1)
        else:
            return f"「{pool['name']}」池里没找到「{text}」，发 /怼人文案池 查看 {pool['name']} 看编号。"
        save(cfg); return f"「{pool['name']}」池删掉「{text}」了（剩{len(tpl)}句）。"
    if cmd == "怼人开关":
        if not parts:
            dis = (cfg.get("groups") or {}).get("disabled_groups") or []
            return (f"怼人{'开着' if cfg.get('enabled') else '关着'}"
                    f"（单独关掉的群 {len(dis)} 个）\n"
                    "改：/怼人开关 开|关　单群：/怼人开关 群关 群标识")
        if parts[0] in ("开", "打开", "on"):
            cfg["enabled"] = True; save(cfg); return "怼人打开了。"
        if parts[0] in ("关", "关掉", "off"):
            cfg["enabled"] = False; save(cfg); return "怼人关掉了，安静挨骂。"
        if parts[0] in ("群开", "群关") and len(parts) > 1:
            groups = cfg.setdefault("groups", {"default_enabled": True, "disabled_groups": []})
            dis = groups.setdefault("disabled_groups", [])
            gid = parts[1]
            if parts[0] == "群关" and gid not in dis:
                dis.append(gid)
            if parts[0] == "群开" and gid in dis:
                dis.remove(gid)
            save(cfg)
            return f"这个群怼人已{'关' if parts[0]=='群关' else '开'}。"
        return "用法：/怼人开关 开|关　/怼人开关 群关 群标识　/怼人开关 群开 群标识"
    if cmd == "怼人关键词":
        if not parts or parts[0] in ("列表", "list"):
            return (f"骂词{len(cfg.get('insult_words') or [])}个：{'、'.join(cfg.get('insult_words') or [])}\n"
                    f"指代词：{'、'.join(cfg.get('ref_words') or [])}\n"
                    "加：/怼人关键词 添加 词　指代：/怼人关键词 添加 指代 词")
        act, rest = parts[0], parts[1:]
        ref = bool(rest and rest[0] == "指代")
        if ref:
            rest = rest[1:]
        word = " ".join(rest).strip()
        if act not in ("添加", "加", "删除", "删") or not word:
            return "用法：/怼人关键词 添加 [指代] 词　/怼人关键词 删除 [指代] 词"
        words = cfg.setdefault("ref_words" if ref else "insult_words", [])
        if act in ("添加", "加"):
            if word not in words:
                words.append(word)
            save(cfg); return f"怼人{'指代' if ref else ''}关键词加上「{word}」了。"
        if word in words:
            words.remove(word); save(cfg)
            return f"怼人关键词去掉「{word}」了。"
        return f"关键词里没有「{word}」。"
    return "没这个怼人命令。"


def render_exclusive(owner=False):
    lines = [
        "/专属功能",
        "━━━━━━━━",
        "/唱歌 suno 主题　Suno完整编曲版点歌（默认指定的人，生成设置可改；本地音源版所有人可点）",
        "/怼人设置　怼人目标/关键词/开关（私信设置）",
    ]
    if owner:  # 夺舍/大脑只给主人本人, 鼻毛版不露 (2026-12-20/26)
        lines.append("/大脑　大脑切换（智能体/API/cookie各站/纯本地）与凭证管理，/大脑帮助 看取 cookie与智谱填法")
        lines.append("/夺舍　锐喵CQ 夺舍状态与隧道开关")
    lines.append("/群迁移　私信选目标群迁移旧群设置（导出/导入兜底）")
    lines.append("/待批准群　看待批准新群，/批准群 编号 /拒绝群 编号")
    lines.append("/信任名单　信任名单增删（加/删 昵称）")
    lines.append("/重启桥接　重启桥接（可带 qq|tg|dc|微信）")
    lines.append("/清缓存　清本地缓存")
    lines.append("/备份导出　导出配置/状态备份（不含凭证）")
    lines.append("/怼人目标　怼人目标增删（加/删 昵称）")
    lines.append("/更新　插件数据/图库/模板/Agent WeChat 更新（备份，失败自动回退）")
    lines.append("/微信登录　拉 Agent WeChat 扫码二维码（重推 开|关，默认关）")
    lines.append("/生成设置　本地唱歌/Suno唱歌/生视频/生图的限制开关")
    try:
        sys.path.insert(0, BASE)
        import local_sing
        _vs = local_sing.voice_settings()
        lines.append(f"/音源设置　默认音源 {_vs['default_name']} / "
                     f"默认回退 {_vs['fallback_name']}"
                     f"（挑选 {_vs['fallback_pick_seconds']} 秒）")
    except Exception:
        lines.append("/音源设置　默认音源/默认回退音源")
    try:
        import image_mode as _im
        _cfg = _im.load_config()
        _lb = {"image": "图片", "text": "文本"}
        lines.append(f"/显示模式　菜单{_lb[_cfg['menu']]}/面板{_lb[_cfg['panel']]}（主人改）")
    except Exception:
        lines.append("/显示模式　菜单/面板 图片或文本切换")
    # 巡检三项全专属(2026-12-24): 订阅页不再显示, 只在私聊专属菜单列状态与开关
    lines.append("━━━━━━━━")
    lines.append("巡检（开关只有指定的人能改，加 开|关）：")
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import watch_status as _ws
        for _item, _cmd in (("codes", "/兑换码巡检"), ("stock", "/股票巡检"),
                            ("mail", "/邮箱巡检")):
            lines.append(f"{_cmd}　{'已开启' if _ws.switch_enabled(_item) else '已关闭'}"
                         f" · {_ws.state_text(_item, 'zh')}")
    except Exception:
        lines += ["/兑换码巡检　看状态，加 开|关 改开关",
                  "/股票巡检　看状态，加 开|关 改开关",
                  "/邮箱巡检　看状态，加 开|关 改开关"]
    lines += [
        "━━━━━━━━",
        "这些只对指定的人开放，群里不点名。",
    ]
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action")
    p.add_argument("arg", nargs="?", default="")
    p.add_argument("--hash", default="")
    p.add_argument("--ref", action="store_true")
    p.add_argument("--ctx", default="{}")  # dispatch run() 统一传参, 本脚本不用
    p.add_argument("--arg", default="")
    p.add_argument("--seed", type=int, default=None)
    a = p.parse_args()
    cfg = load()
    if a.action == "show":
        emit({"ok": True, "text": render_settings(cfg),
              "targets": [t.get("nickname") for t in cfg.get("targets") or []],
              "enabled": bool(cfg.get("enabled"))})
    if a.action == "exclusive":
        try:
            _ctx = json.loads(a.ctx)
        except Exception:
            _ctx = {}
        emit({"ok": True, "text": render_exclusive(
            owner=bool(_ctx.get("from_owner")))})
    if a.action == "add-target":
        name = a.arg.strip()
        if not name:
            emit({"ok": False, "error": "没说清是谁，追问一下昵称"})
        hashes = [a.hash] if a.hash else []
        if not hashes:
            found = resolve_nickname(name)
            if not found:
                emit({"ok": False, "need_confirm": True,
                      "error": f"群记录里没找到叫「{name}」的发言账号，追问确认是哪个群的谁"})
            if len(found) > 1:
                emit({"ok": False, "need_confirm": True,
                      "error": f"叫「{name}」的有{len(found)}个账号，追问确认是哪一个"})
            hashes = list(found)
        for t in cfg["targets"]:
            if set(t.get("sender_uid_hashes") or []) & set(hashes):
                t["nickname"] = name
                save(cfg)
                emit({"ok": True, "text": f"「{name}」已经在怼人目标里了，昵称已更新。"})
        cfg["targets"].append({"nickname": name, "sender_uid_hashes": hashes})
        save(cfg)
        emit({"ok": True, "text": f"好，以后「{name}」骂我/阴阳我，我就怼回去。群里不提这事。"})
    if a.action == "remove-target":
        name = a.arg.strip()
        before = len(cfg["targets"])
        cfg["targets"] = [t for t in cfg["targets"] if t.get("nickname") != name]
        if len(cfg["targets"]) == before:
            emit({"ok": False, "error": f"目标里没有「{name}」，现在有："
                  + "、".join(t.get("nickname", "?") for t in cfg["targets"])})
        save(cfg)
        emit({"ok": True, "text": f"好，不怼「{name}」了。"})
    if a.action in ("add-keyword", "remove-keyword"):
        key = "ref_words" if a.ref else "insult_words"
        word = a.arg.strip()
        if not word:
            emit({"ok": False, "error": "没说清加哪个词"})
        words = cfg.setdefault(key, [])
        if a.action == "add-keyword":
            if word not in words:
                words.append(word)
            save(cfg)
            emit({"ok": True, "text": f"怼人{'指代' if a.ref else ''}关键词加上「{word}」了。"})
        if word in words:
            words.remove(word)
            save(cfg)
            emit({"ok": True, "text": f"怼人关键词去掉「{word}」了。"})
        emit({"ok": False, "error": f"关键词里没有「{word}」"})
    if a.action == "add-schedule-watch":
        name = a.arg.strip()
        if not name:
            emit({"ok": False, "error": "没说清是谁"})
        hashes = [a.hash] if a.hash else []
        if not hashes:
            found = resolve_nickname(name)
            if len(found) != 1:
                emit({"ok": False, "need_confirm": True,
                      "error": f"群记录里「{name}」账号候选{len(found)}个, 追问确认"})
            hashes = list(found)
        for t in cfg["targets"]:
            if set(t.get("sender_uid_hashes") or []) & set(hashes):
                t["nickname"] = name; t["watch"] = SCHEDULE_WATCH
                save(cfg)
                emit({"ok": True, "text": f"好, 以后「{name}」盯作息催睡觉我就怼回去。"})
        cfg["targets"].append({"nickname": name, "sender_uid_hashes": hashes,
                               "watch": SCHEDULE_WATCH})
        save(cfg)
        emit({"ok": True, "text": f"好, 以后「{name}」盯作息催睡觉我就怼回去。"})
    if a.action == "check-watch":
        emit({"ok": True, "hit": match_schedule_watch(a.arg)})
    if a.action == "pick-form":
        ratio = cfg.get("form_ratio") or {}
        forms = [(k, max(0.0, float(ratio.get(k, 0)))) for k in ("text","voice","sing","image")]
        total = sum(w for _, w in forms)
        if total <= 0:
            emit({"ok": True, "form": "text"})
        rng = random.Random(a.seed) if a.seed is not None else random
        x = rng.random() * total; acc = 0.0
        for k, w in forms:
            acc += w
            if x < acc:
                emit({"ok": True, "form": k})
        emit({"ok": True, "form": "text"})
    if a.action == "set-form":
        try:
            vals = [float(v) for v in a.arg.replace("，", ",").split(",")]
            assert len(vals) == 4 and all(v >= 0 for v in vals) and sum(vals) > 0
        except Exception:
            emit({"ok": False, "error": "格式：set-form 文字,语音,唱歌,生图 百分比，如 70,15,5,10"})
        tot = sum(vals)
        cfg["form_ratio"] = {k: round(v/tot, 4) for k, v in zip(("text","voice","sing","image"), vals)}
        save(cfg)
        emit({"ok": True, "text": render_settings(cfg), "form_ratio": cfg["form_ratio"]})
    if a.action in ("on", "off"):
        cfg["enabled"] = a.action == "on"
        save(cfg)
        emit({"ok": True, "text": "怼人打开了。" if cfg["enabled"] else "怼人关掉了，安静挨骂。"})
    if a.action in ("group-on", "group-off"):
        groups = cfg.setdefault("groups", {"default_enabled": True, "disabled_groups": []})
        disabled = groups.setdefault("disabled_groups", [])
        if a.action == "group-off" and a.arg not in disabled:
            disabled.append(a.arg)
        if a.action == "group-on" and a.arg in disabled:
            disabled.remove(a.arg)
        save(cfg)
        emit({"ok": True, "text": "这个群怼人已" + ("关" if a.action == "group-off" else "开") + "。"})
    emit({"ok": False, "error": f"未知动作 {a.action}"})


if __name__ == "__main__":
    main()
