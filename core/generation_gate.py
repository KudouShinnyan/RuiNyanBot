#!/usr/bin/env python3
"""生成设置 (2026-12-20 锐锐批准): 唱歌/生视频/生图按需限制。

配置 data/generation_settings.json (0600):
  每样 {who: designated|all|off, cooldown_min, daily_limit, daily_scope: user|group}
  默认 本地唱歌=所有人/冷却3分, Suno唱歌=指定的人不限次(两档分开配);
       生视频=所有人/冷却30分/每群每天5条;
       生图=所有人不限。指定的人(主人+信任名单,认账号哈希)默认不受限:
       不吃冷却、不占每日额度(菜单不显示这条); 生视频同时只跑1条,
       指定的人也要等当前跑完。
用量 data/generation_usage.json (0600, 游戏日界凌晨4点)。

CLI:
  show  --ctx <json> [--arg <自然语言改设置>]   /生成设置 秒回(主人改/鼻毛看)
  apply --text <自然语言> --uid <哈希> [--from-owner 1]   AI私信路径改设置
  check --type sing_local|sing_suno|video|image（sing=本地唱歌旧别名） --uid <哈希> [--group <群标识>]
        [--platform qq] [--designated 1]        只查不记账
  start 同 check 参数: 查+记账(+生视频占进行中锁), 放行才记
  record 同 check 参数: 只记账(已生成后补记)
  finish --type video                           清生视频进行中标记
check/start 输出 JSON: {ok, allowed, reason, text, retry_after_min}
"""
import argparse, fcntl, hashlib, json, os, re, sys, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("QQ_DATA_DIR") or os.path.join(BASE, "data")
CFG_PATH = os.environ.get("GEN_SETTINGS_PATH") or os.path.join(
    DATA, "generation_settings.json")
USAGE_PATH = os.environ.get("GEN_USAGE_PATH") or os.path.join(
    DATA, "generation_usage.json")
TZ = ZoneInfo("Asia/Shanghai")
VIDEO_STALE_SECS = 1800  # 进行中标记超过30分钟视为死掉, 自动释放

TYPES = {"sing_local": "本地唱歌", "sing_suno": "Suno唱歌",
         "video": "生视频", "image": "生图"}
TYPE_ALIASES = {"sing": "sing_local"}  # 旧 type/旧配置 sing = 本地唱歌档
DEFAULTS = {
    # 唱歌分两档(2026-12-24锐锐定): 本地音源所有人冷却3分;
    # Suno完整编曲指定的人不限次(积分硬额度), 两档分别配/分别记账。
    "sing_local": {"who": "all", "cooldown_min": 3,
                   "daily_limit": 0, "daily_scope": "user"},
    "sing_suno": {"who": "designated", "cooldown_min": 0,
                  "daily_limit": 0, "daily_scope": "user"},
    "video": {"who": "all", "cooldown_min": 30,
              "daily_limit": 5, "daily_scope": "group"},
    "image": {"who": "all", "cooldown_min": 0,
              "daily_limit": 0, "daily_scope": "user"},
}
IMAGE_PROVIDERS = {"builtin": "内置", "local": "本地", "auto": "自动"}
ANIMA_HOME = os.environ.get("ANIMA_HOME") or os.path.join(
    os.path.expanduser("~"), "workspace", "anima")
# 本地默认模型 v1.2 Q6_K(8步); 旧 v1.1 Q4 只作文档备选, 本地不保留
ANIMA_MODELS = ["anima-turbo-v1.2-Q6_K.gguf"]
ANIMA_FILES = ["bin-lowmem/sd-cli", "qwen3-q4.gguf",
               "vae.safetensors", "taew.safetensors"]


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


def game_day():
    return (datetime.now(TZ) - timedelta(hours=4)).strftime("%Y-%m-%d")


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
    if isinstance(raw.get("sing"), dict) and "sing_local" not in raw:
        raw = dict(raw); raw["sing_local"] = raw["sing"]  # 旧配置迁移
    cfg = {"image_provider": raw.get("image_provider")
           if raw.get("image_provider") in IMAGE_PROVIDERS else "builtin",
           "video_provider": raw.get("video_provider")
           if raw.get("video_provider") in IMAGE_PROVIDERS else "builtin"}
    for t, d in DEFAULTS.items():
        c = dict(d)
        if isinstance(raw.get(t), dict):
            c.update({k: v for k, v in raw[t].items() if k in d})
        cfg[t] = c
    return cfg


def save_cfg(cfg):
    _save(CFG_PATH, cfg)


def designated_hashes():
    """主人+信任名单的账号哈希集合(uid 同为 sha256(openid)[:16])。"""
    out = set()
    allow = _load(os.path.join(DATA, "allow.json"), {})
    for o in allow.get("owner_openids") or []:
        out.add(hashlib.sha256(str(o).encode()).hexdigest()[:16])
    trusted = (_load(os.path.join(DATA, "trusted_users.json"), {})
               or {}).get("trusted") or []
    for t in trusted:
        if t.get("member_openid"):
            out.add(hashlib.sha256(
                str(t["member_openid"]).encode()).hexdigest()[:16])
    return out


def is_designated(uid, ctx=None, flag=False):
    if flag:
        return True
    if ctx and (ctx.get("is_owner") or ctx.get("rule_break")
                or ctx.get("from_owner")):
        return True
    return bool(uid) and str(uid) in designated_hashes()


def is_owner_ctx(ctx):
    """真主人: from_owner + allow.json 核对(QQ); TG/DC 私聊 is_owner。"""
    if not ctx:
        return False
    if (ctx.get("platform") or "qq") == "qq":
        allow = _load(os.path.join(DATA, "allow.json"), {})
        return bool(ctx.get("from_owner")) and \
            ctx.get("raw_id") in (allow.get("owner_openids") or [])
    return bool(ctx.get("is_owner"))


# ---------------- 渲染 ----------------

def _line(t, c):
    who = {"designated": "指定的人", "all": "所有人", "off": "关"}[c["who"]]
    parts = [who]
    if c["who"] != "off":
        if c["cooldown_min"]:
            parts.append(f"冷却 {c['cooldown_min']} 分钟")
        if c["daily_limit"]:
            scope = "每群每天" if c["daily_scope"] == "group" else "每人每天"
            unit = {"sing_local": "首", "sing_suno": "首",
                    "video": "条", "image": "张"}[t]
            parts.append(f"{scope} {c['daily_limit']} {unit}")
        if not c["cooldown_min"] and not c["daily_limit"]:
            parts.append("不限次" if t.startswith("sing") else "不限")
    return f"{TYPES[t]}：{' · '.join(parts)}"


def _dispatch_line():
    try:
        import generation_dispatch as gd
        cfg = gd.load_cfg()
        if not cfg["enabled"]:
            return "调度：关（生成全在主号）"
        pr = cfg.get("priority") or []
        who = ("优先" + "".join(gd.peer_label(a) for a in pr)) if pr else "默认顺序"
        return f"调度：开 · {who}"
    except Exception:
        return "调度：关（生成全在主号）"


def render(cfg=None):
    cfg = cfg or load_cfg()
    return "\n".join([
        "生成设置（私聊里直接说就能改）",
        _line("sing_local", cfg["sing_local"]),
        _line("sing_suno", cfg["sing_suno"]),
        _line("video", cfg["video"]),
        _line("image", cfg["image"]),
        f"生图来源：{IMAGE_PROVIDERS[cfg['image_provider']]}（内置/本地/自动，默认内置）",
        f"生视频来源：{IMAGE_PROVIDERS[cfg['video_provider']]}（内置/本地/自动，默认内置；本地 Wan 备用，缺模型先跑 tools/download_models.py download wan2.1-t2v-1.3b-q4）",
        _dispatch_line() + "（改法：「优先备用号」「优先2号3号」「优先主号2号」「调度关」）",
        "改法示例：「本地唱歌冷却改 10 分钟」「Suno唱歌放开给所有人，每人每天 1 首」「生视频冷却改 10 分钟」「生图切本地」「生图来源改自动」「生图切内置」「生视频切本地」",
        "只说「唱歌」默认改本地唱歌档；Suno档要带 Suno 说。",
    ])


# ---------------- 自然语言改设置 ----------------

# Suno档必须带 suno 词; 只说唱歌/点歌默认本地档(旧口径兼容)
TYPE_WORDS = [("sing_suno", r"suno[^，。]*?(唱歌|点歌|版|档)?|(唱歌|点歌)[^，。]*?suno"),
              ("sing_local", r"本地[^，。]*?(唱歌|点歌|音源)|唱歌|点歌"),
              ("video", r"生视频|视频"), ("image", r"生图|图片|画图")]
NUM = r"(\d+)\s*(分钟|分|小时|次|首|条|张)?"


def parse_change(text):
    """返回 (changes dict, error)。解析不出/含糊返回 error 追问, 不乱改。"""
    text = (text or "").strip()
    if not text:
        return None, "想改哪样？比如「生视频冷却改 10 分钟」。"
    t = None
    for key, pat in TYPE_WORDS:
        if re.search(pat, text, re.I):  # Suno 大小写都认
            t = key
            break
    if not t:
        return None, "没听清改哪样，本地唱歌、Suno唱歌、生视频还是生图？比如「生视频冷却改 10 分钟」。"
    if t in ("image", "video"):
        m = re.search(r"(?:来源|provider)?\s*(?:切|换|改|用|走)\s*(?:到|成)?\s*(本地|内置|自动)", text, re.I)
        if m and not re.search(r"冷却|每天|指定|所有人|关", text):
            prov = {"本地": "local", "内置": "builtin", "自动": "auto"}[m.group(1)]
            return {t + "_provider": prov}, None
    if False:  # 旧生图分支已并入上面
        m = re.search(r"(?:来源|provider)?\s*(?:切|换|改|用|走)\s*(?:到|成)?\s*(本地|内置|自动)", text, re.I)
        if m and not re.search(r"冷却|每天|指定|所有人|关掉|关闭", text):
            return {"image_provider": {"本地": "local", "内置": "builtin", "自动": "auto"}[m.group(1)]}, None
    ch = {}
    if re.search(r"关掉|关闭|停掉|不要了|禁用", text):
        ch["who"] = "off"
    elif re.search(r"只给指定的人|只限指定的人|指定的人专属|收回", text):
        ch["who"] = "designated"
    elif re.search(r"放开给所有人|所有人都能|给所有人|开放", text):
        ch["who"] = "all"
    elif re.search(r"打开|开启|恢复", text):
        ch["who"] = "all"
    m = re.search(r"冷却\s*(?:改|设|加)?\s*(?:成|为)?\s*" + NUM, text)
    if m:
        n = int(m.group(1))
        ch["cooldown_min"] = n * 60 if m.group(2) == "小时" else n
    if re.search(r"取消冷却|不要冷却|无冷却", text):
        ch["cooldown_min"] = 0
    m = re.search(r"每群每天\s*(?:最多)?\s*" + NUM, text)
    if m:
        ch["daily_limit"], ch["daily_scope"] = int(m.group(1)), "group"
    m = re.search(r"每人每天\s*(?:最多)?\s*" + NUM, text)
    if m:
        ch["daily_limit"], ch["daily_scope"] = int(m.group(1)), "user"
    if re.search(r"不限次|取消上限|不要上限|不限量", text):
        ch["daily_limit"] = 0
    if not ch:
        return None, (f"没听清{TYPES[t]}要改成什么样。可以说「{TYPES[t]}冷却改 10 分钟」"
                      f"「{TYPES[t]}改成只给指定的人」「{TYPES[t]}关掉」。")
    return {t: ch}, None


def apply_change(text):
    bare = {"唱歌": ("sing_local", "sing_suno"), "本地唱歌": ("sing_local",),
            "suno唱歌": ("sing_suno",), "suno": ("sing_suno",),
            "生视频": ("video",), "生图": ("image",)}
    key = re.sub(r"\s+", "", (text or "").strip().lower())
    if key in bare:  # /生成设置 唱歌 = 看这两档口径, 不是改设置
        cfg = load_cfg()
        lines = [_line(t, cfg[t]) for t in bare[key]]
        if "image" in bare[key]:
            lines.append(f"生图来源：{IMAGE_PROVIDERS[cfg['image_provider']]}（内置/本地/自动）")
        lines.append("改法：「本地唱歌冷却改 10 分钟」「Suno唱歌改成只给指定的人」；"
                     "只说「唱歌」默认改本地档。")
        return {"ok": True, "text": "\n".join(lines), "settings": cfg}
    # 调度切换(主人私聊/主聊说一声同理): 写 generation_dispatch 配置文件
    m = re.search(r"优先\s*((?:备用号|主号|本机|2号|二号|3号|三号|[、，,\s和])+)", text or "")
    if m:
        import generation_dispatch
        out = generation_dispatch.set_priority(m.group(1))
        return {"ok": out["ok"], "text": out["text"] + "\n" + render()}
    m = re.search(r"三边并行|多账号并行|并行生成|生成调度|调度", text or "")
    if m and re.search(r"开|关", text):
        import generation_dispatch
        out = generation_dispatch.set_enabled("关" not in text)
        return {"ok": True, "text": out["text"] + "\n" + render()}
    changes, err = parse_change(text)
    if err:
        return {"ok": True, "text": err}
    cfg = load_cfg()
    for t, ch in changes.items():
        if t in ("image_provider", "video_provider"):
            cfg[t] = ch
        else:
            cfg[t].update(ch)
    save_cfg(cfg)
    desc = [f"生图来源：{IMAGE_PROVIDERS[cfg['image_provider']]}" if t == "image_provider"
            else _line(t, cfg[t]) for t in changes]
    lines = ["好，" + "；".join(desc) + "。"]
    others = [TYPES[t] for t in TYPES if t not in changes
              and not (t == "image" and "image_provider" in changes)]
    lines.append("、".join(others) + "不变。")
    return {"ok": True, "text": "\n".join(lines), "settings": cfg}


# ---------------- 用量/门禁 ----------------

def _with_usage(fn):
    os.makedirs(os.path.dirname(USAGE_PATH), exist_ok=True)
    fd = os.open(USAGE_PATH + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        usage = _load(USAGE_PATH, {})
        if usage.get("day") != game_day():
            usage = {"day": game_day(), "users": {}, "groups": {},
                     "running": usage.get("running") or {}}
        usage.setdefault("users", {})
        usage.setdefault("groups", {})
        usage.setdefault("running", {})
        result = fn(usage)
        _save(USAGE_PATH, usage)
        return result
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def gate(t, uid, group, platform, designated, record=False, start=False):
    """检查(可选记账)。返回 dict。指定的人不受冷却/额度, 视频锁仍等。"""
    t = TYPE_ALIASES.get(t, t)
    cfg = load_cfg()[t]
    name = TYPES[t]
    if cfg["who"] == "off":
        return {"ok": True, "allowed": False, "reason": "off",
                "text": f"{name}暂时关着，先不生成了。"}
    if cfg["who"] == "designated" and not designated:
        return {"ok": True, "allowed": False, "reason": "designated_only",
                "text": f"{name}暂时只给指定的人用哦。"}
    now = time.time()
    gkey = f"{platform}:{group}" if group else f"{platform}:c2c:{uid}"

    def check(usage):
        if t == "video":
            run = usage["running"].get("video") or {}
            if run.get("at") and now - float(run["at"]) < VIDEO_STALE_SECS:
                return {"ok": True, "allowed": False, "reason": "busy",
                        "text": "正有一条视频在生成，等它好了再来。"}
        if not designated:
            u = usage["users"].get(f"{t}:{uid}") or {}
            if cfg["cooldown_min"]:
                wait = cfg["cooldown_min"] * 60 - (now - float(u.get("last") or 0))
                if wait > 0:
                    mins = max(1, int(wait // 60) + (1 if wait % 60 else 0))
                    return {"ok": True, "allowed": False, "reason": "cooldown",
                            "retry_after_min": mins,
                            "text": f"{name}刚用过，歇会儿，{mins} 分钟后再来。"}
            if cfg["daily_limit"]:
                if cfg["daily_scope"] == "group":
                    cnt = int(usage["groups"].get(f"{t}:{gkey}") or 0)
                    if cnt >= cfg["daily_limit"]:
                        return {"ok": True, "allowed": False, "reason": "daily",
                                "text": f"这个群今天{name}已经满 {cfg['daily_limit']} 条啦，明天再来。"}
                elif int(u.get("count") or 0) >= cfg["daily_limit"]:
                    return {"ok": True, "allowed": False, "reason": "daily",
                            "text": f"今天{name}已经满 {cfg['daily_limit']} 次啦，明天再来。"}
        if record or start:
            if not designated:
                u = usage["users"].setdefault(f"{t}:{uid}", {})
                u["last"] = now
                u["count"] = int(u.get("count") or 0) + 1
                usage["groups"][f"{t}:{gkey}"] = \
                    int(usage["groups"].get(f"{t}:{gkey}") or 0) + 1
            if start and t == "video":
                usage["running"]["video"] = {"uid": uid, "at": now}
        return {"ok": True, "allowed": True, "reason": "ok", "text": ""}

    return _with_usage(check)


def record_only(t, uid, group, platform, designated):
    t = TYPE_ALIASES.get(t, t)
    if designated:
        return {"ok": True, "allowed": True, "reason": "ok", "text": ""}
    gkey = f"{platform}:{group}" if group else f"{platform}:c2c:{uid}"
    now = time.time()

    def rec(usage):
        u = usage["users"].setdefault(f"{t}:{uid}", {})
        u["last"] = now
        u["count"] = int(u.get("count") or 0) + 1
        usage["groups"][f"{t}:{gkey}"] = \
            int(usage["groups"].get(f"{t}:{gkey}") or 0) + 1
        return {"ok": True, "allowed": True, "reason": "ok", "text": ""}
    return _with_usage(rec)


def finish(t):
    def fin(usage):
        usage["running"].pop(t, None)
        return {"ok": True, "text": ""}
    return _with_usage(fin)


def provider_info():
    missing = [f for f in ANIMA_FILES
               if not os.path.isfile(os.path.join(ANIMA_HOME, f))]
    model = next((m for m in ANIMA_MODELS
                  if os.path.isfile(os.path.join(ANIMA_HOME, m))), None)
    if not model:
        missing.append("模型(" + "/".join(ANIMA_MODELS) + ")")
    snapref = os.path.isfile(os.path.join(ANIMA_HOME, "snapref_v3.safetensors"))
    cfg = load_cfg()
    return {"ok": True, "provider": cfg["image_provider"],
            "provider_name": IMAGE_PROVIDERS[cfg["image_provider"]],
            "anima_home": ANIMA_HOME, "anima_installed": not missing,
            "anima_missing": missing, "anima_model": model,
            "anima_steps": 8 if model and "v1.2" in model else 4,
            "snapref_installed": snapref,
            "text": f"生图来源：{IMAGE_PROVIDERS[cfg['image_provider']]}"
                    + (f"，本地 anima 已装好（{model}）" if not missing else
                       f"，本地 anima 还没装好（缺 {', '.join(missing)}）")}


# ---------------- CLI ----------------

def main():
    p = argparse.ArgumentParser()
    p.add_argument("action")
    p.add_argument("--ctx", default="{}")
    p.add_argument("--arg", default="")
    p.add_argument("--text", default="")
    p.add_argument("--type", default="")
    p.add_argument("--uid", default="")
    p.add_argument("--group", default="")
    p.add_argument("--platform", default="qq")
    p.add_argument("--designated", type=int, default=0)
    p.add_argument("--internal", type=int, default=0)  # 锐喵主动(怼人生图等), 同唱歌internal不被普通人限额拦
    p.add_argument("--from-owner", type=int, default=0)
    a = p.parse_args()
    try:
        ctx = json.loads(a.ctx)
    except Exception:
        ctx = {}

    if a.action == "show":
        # /生成设置 秒回: 指定的人可看, 只有主人能改
        if ctx.get("group_kind") != "c2c":
            emit({"ok": True, "text": "这个在私聊里设置，群里不聊这个。"})
        if not is_designated(ctx.get("uid"), ctx):
            emit({"ok": True, "text": "这个暂时只给指定的人用哦。"})
        text = (a.arg or "").strip()
        if text:
            if not is_owner_ctx(ctx):
                emit({"ok": True, "text": "生成设置只有主人能改，你可以看当前口径：\n"
                                          + render()})
            emit(apply_change(text))
        emit({"ok": True, "text": render()})

    if a.action == "apply":
        # AI 私信路径: 主人自然语言改设置, 身份由调用方按 ctx 核对后传旗
        if not a.from_owner and not is_owner_ctx(ctx):
            emit({"ok": True, "text": "生成设置只有主人能改。"})
        emit(apply_change(a.text or a.arg))

    if a.action == "provider":
        emit(provider_info())
    if a.action in ("check", "start", "record", "finish"):
        t = TYPE_ALIASES.get(a.type, a.type)
        if t not in TYPES:
            emit({"ok": False,
                  "error": "type 必须是 sing_local/sing_suno/video/image"})
        if a.action == "finish":
            emit(finish(t))
        designated = is_designated(a.uid, ctx, bool(a.designated) or bool(a.internal))
        if a.action == "record":
            emit(record_only(t, a.uid, a.group, a.platform, designated))
        emit(gate(t, a.uid, a.group, a.platform, designated,
                  start=(a.action == "start")))
    emit({"ok": False, "error": f"未知 action {a.action}"})


if __name__ == "__main__":
    main()
