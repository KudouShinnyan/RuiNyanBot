#!/usr/bin/env python3
"""怼人模板化(2026-12-19锐锐定): 配置 data/diss_config.json(0600)。

目标名单/骂词表/指代词/形式比例/按群开关都在配置里, 不再写死某个人。
设置只走私信自然语言: 锐锐/人已魔私信说「以后某某骂你就怼回去」,
AI 理解是谁后调本脚本 CLI 落配置; 对不上账号就追问, 不硬猜。
群里不露设置过程, 普通人无权。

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
            return cfg
    except Exception:
        pass
    cfg = default_config()
    save(cfg)
    return cfg


def save(cfg):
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
    targets = "、".join(t.get("nickname", "?") for t in cfg.get("targets") or []) or "（还没设）"
    ratio = cfg.get("form_ratio") or {}
    form = "多数文字、偶尔语音/生图整人、很少唱歌"
    if ratio:
        form += (f"（文字{round(ratio.get('text',0)*100)}%/语音{round(ratio.get('voice',0)*100)}%"
                 f"/唱歌{round(ratio.get('sing',0)*100)}%/生图{round(ratio.get('image',0)*100)}%）")
    state = "开着" if cfg.get("enabled") else "关着"
    return "\n".join([
        "/怼人设置",
        "━━━━━━━━",
        f"状态：{state}",
        f"当前目标：{targets}",
        f"关键词：骂词表{len(cfg.get('insult_words') or [])}个 + 指代词"
        f"（{'/'.join(cfg.get('ref_words') or [])}）",
        f"形式：{form}",
        "━━━━━━━━",
        "加目标：私信说「以后某某骂你就怼回去」",
        "删目标：私信说「别怼某某了」",
        "改关键词：私信说「怼人关键词加上某某」",
        "开关：私信说「怼人关掉/打开」",
        "（设置只在私信，群里不露）",
    ])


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
