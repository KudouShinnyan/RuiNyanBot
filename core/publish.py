#!/usr/bin/env python3
"""本地多平台批量投稿 (2026-12-28): 创作产出(唱歌PV/动态漫等)一键投多平台。

能走接口的走本地接口, 不走网页点击; 没官方接口的平台只留浏览器
自动化骨架并标风险。全部平台默认关、空配置, 抄作业拉下来不会自己动;
默认只有主人私信能用; 主人可 /投稿 开 放给所有人、/投稿 关 关闭开放(默认关),
开放后每人独立配置/登录态/记录, 首次使用先确认风险; 私信不一定通,
开放后群里也能全流程用(状态只显示本人配置, 主人专属仍只私信)。
分群开关(2026-12-28): 全局开放是总闸, 主人私信 /投稿 群开关 群名 开|关
可单独关某群(只记关的群, 没记录=跟随全局, 与 /群开关 同口径);
分群关的群菜单不露、群里不用, 私信不受影响; 全局关时分群设置保留。

平台分档:
  B站   接口(biliup 社区工具, 扫码登录 cookie 本地存) 风险低-中:
        非官方接口, 平台改版可能失效, 异常投稿频率可能触发风控。
  抖音/快手/小红书 浏览器自动化骨架 风险高: 官方上传需企业资质,
        个人只能模拟网页操作, 有风控/限流/封号风险, 默认关且未接通
        时明说未接通, 不假装能投。
  YouTube 官方 Data API(OAuth) 风险低: 需自备 Google Cloud 项目
        与 OAuth 凭证, 有每日配额, 默认关。
  Pixiv 网页 ajax 接口+登录 cookie 本地存 风险中: 非官方接口可能改版、
        频控严; AI 图自动带「AI生成」标签并标 AI 投稿(规约要求)。
        cookie 走邮件登记巡查(复用自动兑换扫信机制, 主题「投稿登记」,
        /投稿 绑定码 生成一次性码防绑错; 一封可带 Pixiv+5sing), 也可
        自己填本地文件; cookie 不经聊天传, 群里发不认。
投稿不带文件参数按平台类型默认投最近产出: Pixiv/小红书图文->最近图
(生图记录最后一张), B站/抖音/快手/YouTube->最近视频(动态漫/PV/MV/
生视频谁最新投谁), 音乐平台->最近音频(唱歌存档复用+编曲登记);
记录N 指定该类型第N个, 类型指定如 /投稿 B站 动态漫; B站/抖音等视频平台默认视频, /投稿 B站 音频 取最近音频(B站音频投稿骨架未接通明说), 路径写法保留。
产出登记见 output_records.py / image_records.py。
  5sing 网页接口+登录 cookie 本地存 风险中: 非官方接口可能改版;
        AI 演唱自动标注 AI 合成口径。默认关。
  汽水音乐/网易云音乐人/QQ音乐人 骨架 风险高: 要先入驻实名认证,
        官方上传不对个人开放接口, 只能浏览器自动化, 默认关未接通明说。

凭证只存本地私有目录 data/publish/(0600)不入仓, 按账号哈希分人隔离:
  global.json            开放开关/每日上限/封禁名单(默认关/3条/空)
  users/<hash>/config.json            本人平台开关与默认参数(空=全关)
  users/<hash>/bilibili_cookies.json  本人 biliup 登录态(各扫各的码)
  users/<hash>/youtube_oauth.json     本人 YouTube OAuth 凭证(占位)
  users/<hash>/pixiv_cookies.json     本人 Pixiv 登录 cookie(邮件登记/自己填本地)
  users/<hash>/5sing_cookies.json     本人 5sing 登录 cookie(同上)
  bind_codes.json        投稿邮件登记绑定码(哈希存, 30分钟过期)
  users/<hash>/records.json           本人投稿记录(防重投/每日上限按人算)
主人旧版平铺文件首次使用自动迁移进自己的 users/<hash>/。
调用: publish.py cmd --ctx '<json>' --arg '<参数>'
      publish.py selftest
输出一行 JSON {ok, text}。
"""
import argparse
import hashlib
import json
import os
import re
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE) if os.path.basename(_HERE) == "core" else _HERE
DATA_DIR = os.environ.get("PUBLISH_DATA_DIR") or os.path.join(_ROOT, "data", "publish")
GLOBAL_PATH = os.path.join(DATA_DIR, "global.json")
# 旧版主人平铺路径(迁移来源, 迁移后不再用)
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
RECORDS_PATH = os.path.join(DATA_DIR, "records.json")
BILI_COOKIES = os.path.join(DATA_DIR, "bilibili_cookies.json")
YT_OAUTH = os.path.join(DATA_DIR, "youtube_oauth.json")
DEFAULT_DAILY_LIMIT = 3
MAIL_SUBJECT = "投稿登记"   # 邮件登记主题(与自动兑换「自动兑换登记」分开, 同一扫信入口分发)
MIN_INTERVAL = 60        # 非主人两次投稿最小间隔(秒)
FAIL_COOLDOWN = 600      # 非主人投稿失败后冷却(秒)


def user_key(ctx):
    """账号哈希键: 平台+ctx.uid(本身已是哈希)再哈希, 不存原始标识。"""
    uid = str((ctx or {}).get("uid") or "")
    if not uid:
        return "owner" if is_owner_private(ctx) else ""
    return hashlib.sha256(f"{(ctx or {}).get('platform') or 'qq'}:{uid}"
                          .encode()).hexdigest()[:16]


def user_dir(key):
    return os.path.join(DATA_DIR, "users", key)


def upath(key, name):
    return os.path.join(user_dir(key), name)


def load_global():
    g = _load(GLOBAL_PATH, {})
    g.setdefault("open", False)
    g.setdefault("daily_limit", DEFAULT_DAILY_LIMIT)
    g.setdefault("banned", [])
    g.setdefault("group_off", {})    # 分群关: {"platform:group_key": 群名}
    g.setdefault("group_names", {})  # 见过的群名(私信按群名消歧用)
    return g


def save_global(g):
    _save(GLOBAL_PATH, g)


# ---------------- 分群开关(复用群配置口径: 只记关, 没记录=跟随全局) ----

def _group_id(platform, group_key):
    return f"{platform or 'qq'}:{group_key}"


def publish_group_on(ctx, g=None):
    """本群投稿是否可用: 全局总闸开且本群没被单独关。私信恒 True。"""
    if not ctx or ctx.get("group_kind") in (None, "c2c") or not ctx.get("group_key"):
        return True
    g = g if g is not None else load_global()
    return _group_id(ctx.get("platform"), ctx.get("group_key")) not in (g.get("group_off") or {})


def known_publish_groups(g=None):
    """私信按群名消歧认的群: 兑换码路由表登记名 + 见过的群名 + 分群关记录。
    返回 {platform:group_key: 群名}。"""
    g = g if g is not None else load_global()
    out = {}
    try:
        routing = _load(os.path.join(os.path.dirname(DATA_DIR),
                                     "codes_routing.json"), {})
        for e in routing.get("groups") or []:
            if e.get("channel") == "qq" and e.get("group_openid"):
                out[_group_id("qq", e["group_openid"])] = e.get("name") or ""
            elif e.get("channel") == "discord" and e.get("channel_id"):
                out[_group_id("dc", e["channel_id"])] = e.get("name") or ""
    except Exception:
        pass
    for gid, name in (g.get("group_names") or {}).items():
        if name:
            out[gid] = name
    for gid, name in (g.get("group_off") or {}).items():
        out.setdefault(gid, name or "")
    return out


def _remember_group(ctx, g):
    """群里见过就记群名, 私信分群开关才能按群名找。"""
    name = str(ctx.get("group_name") or ctx.get("channel_name")
               or ctx.get("chat_title") or ctx.get("group_title") or "").strip()
    if not name or not ctx.get("group_key"):
        return
    gid = _group_id(ctx.get("platform"), ctx.get("group_key"))
    if (g.get("group_names") or {}).get(gid) != name:
        g.setdefault("group_names", {})[gid] = name
        save_global(g)


def group_switch_text(g):
    known = known_publish_groups(g)
    off = g.get("group_off") or {}
    lines = ["【投稿分群开关】",
             f"全局开放: {'开(总闸)' if g['open'] else '关(总闸关, 分群设置保留不生效)'}; "
             "没单独关的群跟随全局, 私信不受分群影响。",
             "改: /投稿 群开关 群名 开|关(群名可写片段, 撞名会列候选)"]
    if known:
        for gid, name in sorted(known.items(), key=lambda kv: kv[1] or kv[0]):
            plat = gid.split(":", 1)[0]
            lines.append(f"- [{plat}] {name or '(没存群名)'}: "
                         f"{'关(单独关)' if gid in off else '开(跟随全局)'}")
    lines.append("(没列出的群在群里发一次 /投稿 就登记群名了)")
    return "\n".join(lines)


def handle_group_switch(g, rest):
    """主人私信 /投稿 群开关 [群名 开|关]。"""
    rest = (rest or "").strip()
    if not rest:
        return group_switch_text(g)
    m = re.match(r"(.+?)\s*(开|关|on|off)$", rest, re.I)
    if not m:
        return "格式: /投稿 群开关 群名 开|关; 不带参数看各群状态。"
    query, on = m.group(1).strip(), m.group(2).lower() in ("开", "on")
    known = known_publish_groups(g)
    exact = [(gid, n) for gid, n in known.items() if n == query]
    hits = exact or [(gid, n) for gid, n in known.items()
                     if query.lower() in (n or "").lower()]
    if not hits:
        return (f"没找到名字带「{query}」的群。发 /投稿 群开关 看已登记的群; "
                "没登记的群先在群里发一次 /投稿 就记下了。")
    if len(hits) > 1:
        cand = "、".join(f"[{gid.split(':', 1)[0]}]{n}" for gid, n in hits)
        return f"「{query}」撞了 {len(hits)} 个群: {cand}。写全名再发。"
    gid, name = hits[0]
    off = g.setdefault("group_off", {})
    if on:
        off.pop(gid, None)
    else:
        off[gid] = name
    save_global(g)
    tail = "" if g["open"] else "(全局总闸还关着, 设置先保留, 开总闸后生效)"
    return (f"「{name}」投稿已{'开(跟随全局)' if on else '单独关: 本群菜单不露、群里不用, 私信不受影响'}。{tail}")


def migrate_owner(key):
    """主人旧平铺文件迁进 users/<hash>/(只迁一次, 不覆盖已有)。"""
    pairs = [(CONFIG_PATH, "config.json"), (RECORDS_PATH, "records.json"),
             (BILI_COOKIES, "bilibili_cookies.json"),
             (YT_OAUTH, "youtube_oauth.json")]
    if not any(os.path.exists(a) for a, _ in pairs):
        return
    os.makedirs(user_dir(key), exist_ok=True)
    try:
        os.chmod(user_dir(key), 0o700)
    except OSError:
        pass
    for src, name in pairs:
        dst = upath(key, name)
        if os.path.exists(src) and not os.path.exists(dst):
            os.replace(src, dst)
            os.chmod(dst, 0o600)

# 平台适配器注册表: 方式/风险/默认开关。默认全关, 主人私信逐个开。
PLATFORMS = {
    "bilibili": {
        "media": "video",
        "name": "B站", "aliases": ["b站", "bilibili", "哔哩哔哩"],
        "method": "接口(biliup 本地命令行)",
        "risk": "低-中",
        "risk_note": "非官方接口(社区工具 biliup), 平台改版可能失效; "
                     "正常频率投稿一般没事, 批量刷投可能触发风控。",
        "default_on": False,
    },
    "douyin": {
        "media": "video",
        "name": "抖音", "aliases": ["抖音", "douyin"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "官方上传需企业资质, 个人只能模拟网页操作, "
                     "有风控/限流/封号风险。默认关, 开了也先确认能接受风险。",
        "default_on": False,
    },
    "kuaishou": {
        "media": "video",
        "name": "快手", "aliases": ["快手", "kuaishou"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "官方上传需企业资质, 个人只能模拟网页操作, "
                     "有风控/限流/封号风险。默认关, 开了也先确认能接受风险。",
        "default_on": False,
    },
    "xiaohongshu": {
        "media": "image",
        "name": "小红书", "aliases": ["小红书", "xiaohongshu", "xhs"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "无公开投稿接口, 签名风控强, 模拟网页操作封号风险最高。"
                     "默认关, 开了也先确认能接受风险。",
        "default_on": False,
    },
    "pixiv": {
        "media": "image",
        "name": "Pixiv", "aliases": ["pixiv", "p站", "ピクシブ"],
        "method": "接口(网页 ajax+登录cookie)",
        "risk": "中",
        "risk_note": "非官方接口, 平台改版可能失效, 频控严别刷投; "
                     "AI 图自动带 AI生成 标签并标 AI 投稿。默认关。",
        "default_on": False,
    },
    "youtube": {
        "media": "video",
        "name": "YouTube", "aliases": ["youtube", "油管", "yt"],
        "method": "官方 Data API(OAuth, 骨架)",
        "risk": "低",
        "risk_note": "官方接口, 需自备 Google Cloud 项目与 OAuth 凭证, "
                     "有每日上传配额。默认关。",
        "default_on": False,
    },
    "5sing": {
        "media": "audio",
        "name": "5sing", "aliases": ["5sing", "五sing", "中国原创音乐基地"],
        "method": "接口(网页+登录cookie)",
        "risk": "中",
        "risk_note": "非官方网页接口, 平台改版可能失效, 频控别刷投; "
                     "AI 演唱自动标注 AI 合成。默认关。",
        "default_on": False,
    },
    "qishui": {
        "media": "audio",
        "name": "汽水音乐", "aliases": ["汽水音乐", "汽水", "qishui"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "要先入驻抖音音乐开放平台音乐人并实名认证, 官方上传"
                     "不对个人开放接口, 只能模拟网页操作, 有风控/封号风险。"
                     "默认关, 开了也先确认能接受风险。",
        "default_on": False,
    },
    "netease_musician": {
        "media": "audio",
        "name": "网易云音乐人", "aliases": ["网易云音乐人", "网易云", "netease"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "要先入驻网易云音乐人并实名认证, 投稿接口非官方、"
                     "风控严, 模拟网页操作有封号风险。默认关。",
        "default_on": False,
    },
    "qq_musician": {
        "media": "audio",
        "name": "QQ音乐人", "aliases": ["qq音乐人", "qq音乐", "qqmusic"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "要先入驻QQ音乐人并实名认证, 官方上传不对个人开放"
                     "接口, 只能模拟网页操作, 有风控/封号风险。默认关。",
        "default_on": False,
    },
}
_ALIAS = {a.lower(): k for k, v in PLATFORMS.items() for a in v["aliases"]}


def _ensure_dir():
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        os.chmod(DATA_DIR, 0o700)
    except OSError:
        pass


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, obj):
    _ensure_dir()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        os.chmod(os.path.dirname(path), 0o700)
    except OSError:
        pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_config(key="owner"):
    cfg = _load(upath(key, "config.json"), {})
    cfg.setdefault("enabled", {})
    for k, v in PLATFORMS.items():
        cfg["enabled"].setdefault(k, v["default_on"])
    cfg.setdefault("bilibili", {"tid": 171, "tags": [], "copyright": 1})
    cfg.setdefault("youtube", {"privacy": "private", "category_id": "10"})
    return cfg


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------- 发布包: 各平台文案适配 ----------------

def make_package(video, cover="", title="", desc="", tags=None, key="owner"):
    """成片+封面+基础文案 -> 各平台适配文案。纯本地拼装不联网。"""
    tags = [t.strip().lstrip("#") for t in (tags or []) if t.strip()]
    title = (title or os.path.splitext(os.path.basename(video))[0]).strip()
    desc = (desc or "").strip()
    topics = " ".join("#" + t for t in tags)
    return {
        "video": video, "cover": cover, "title": title,
        "desc": desc, "tags": tags,
        "platforms": {
            "bilibili": {
                "title": title[:80], "desc": desc,
                "tags": tags[:10],
                "tid": load_config(key)["bilibili"].get("tid", 171),
            },
            "douyin": {"title": (title[:30] + (" " + topics if topics else ""))[:55],
                       "desc": desc},
            "kuaishou": {"title": (title[:30] + (" " + topics if topics else ""))[:55],
                         "desc": desc},
            "xiaohongshu": {"title": title[:20],
                            "desc": (desc + ("\n" + topics if topics else "")).strip()},
            "youtube": {"title": title[:100], "desc": desc, "tags": tags[:15]},
            "pixiv": {"title": title[:100], "desc": desc,
                      "tags": (tags + ["AI生成"])[:10]},
            "5sing": {"title": title[:50],
                      "desc": (desc + "\nAI合成演唱").strip(),
                      "tags": (tags + ["AI合成"])[:10]},
            "qishui": {"title": title[:50], "desc": desc, "tags": tags[:10]},
            "netease_musician": {"title": title[:50], "desc": desc,
                                 "tags": tags[:10]},
            "qq_musician": {"title": title[:50], "desc": desc,
                            "tags": tags[:10]},
        },
    }


def preview_text(pkg, targets):
    lines = ["【投稿预览 dry-run, 还没真发】",
             f"成片: {pkg['video']}" + (f"  封面: {pkg['cover']}" if pkg["cover"] else "")]
    for k in targets:
        p, v = PLATFORMS[k], pkg["platforms"][k]
        lines.append(f"- {p['name']}({p['method']}, 风险{p['risk']}): {v['title']}")
        if v.get("tags"):
            lines.append(f"  标签: {', '.join(v['tags'])}")
        if v.get("desc"):
            lines.append(f"  简介: {v['desc'][:80]}")
    return "\n".join(lines)


# ---------------- B站适配器(biliup) ----------------

BIN_DIR = os.path.join(DATA_DIR, "bin")
LOCAL_BILIUP = os.path.join(BIN_DIR, "biliup")
# GitHub 镜像通道(与 router-tailscale 同一份列表): 直连不通逐个换,
# 来源只认官方仓 biliup/biliup Release, 镜像只做通道。
MIRRORS = ["", "https://mirror.ghproxy.com/", "https://gh-proxy.com/",
           "https://ghfast.top/", "https://ghproxy.net/"]


def biliup_bin():
    cfg = load_config()
    cand = cfg.get("bilibili", {}).get("biliup_path") or shutil.which("biliup")
    if cand:
        return cand
    return LOCAL_BILIUP if os.access(LOCAL_BILIUP, os.X_OK) else ""


def _fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "RuiNyanBot"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_mirrored(url, fetch=None):
    """直连+镜像逐个试, 返回 (bytes, 通道名); 全失败抛 RuntimeError。"""
    fetch = fetch or _fetch
    errs = []
    for m in MIRRORS:
        try:
            data = fetch(m + url)
            if data:
                return data, (m or "直连")
        except Exception as e:
            errs.append(f"{m or '直连'}:{type(e).__name__}")
    raise RuntimeError("下载失败, 各通道都不通(" + ", ".join(errs) + ")")


def _arch():
    m = platform.machine().lower()
    return {"x86_64": "x86_64", "amd64": "x86_64",
            "aarch64": "aarch64", "arm64": "aarch64"}.get(m, m)


def install_biliup(fetch=None):
    """从官方仓 Release 下对应架构单文件到 data/publish/bin/(不进PATH不入仓)。"""
    if biliup_bin():
        return {"ok": True, "text": "biliup 已装。"}
    api = "https://api.github.com/repos/biliup/biliup/releases/latest"
    try:
        raw, via = fetch_mirrored(api, fetch)
        rel = json.loads(raw)
        tag = rel["tag_name"]
        suffix = f"-{_arch()}-linux.tar.xz"
        asset = next(a["name"] for a in rel["assets"]
                     if a["name"].startswith("biliupR-")
                     and a["name"].endswith(suffix))
        url = f"https://github.com/biliup/biliup/releases/download/{tag}/{asset}"
        blob, via = fetch_mirrored(url, fetch)
    except Exception as e:
        return {"ok": False, "text": f"biliup 没装成: {e}。稍后再发 /投稿 开关 B站 开 重试,"
                "或自己从 github.com/biliup/biliup 下 Release 放进 PATH。"}
    if len(blob) < 1_000_000:
        return {"ok": False, "text": "biliup 没装成: 下载到的文件太小, 不像真的, 已丢弃。"}
    _ensure_dir()
    os.makedirs(BIN_DIR, exist_ok=True)
    tmp = os.path.join(BIN_DIR, ".biliup.tar.xz")
    try:
        with open(tmp, "wb") as f:
            f.write(blob)
        with tarfile.open(tmp) as tf:
            member = next(m for m in tf.getmembers()
                          if os.path.basename(m.name) == "biliup" and m.isfile())
            src = tf.extractfile(member)
            with open(LOCAL_BILIUP + ".tmp", "wb") as f:
                shutil.copyfileobj(src, f)
        os.chmod(LOCAL_BILIUP + ".tmp", 0o755)
        if os.path.getsize(LOCAL_BILIUP + ".tmp") < 1_000_000:
            raise RuntimeError("解出的 biliup 太小")
        os.replace(LOCAL_BILIUP + ".tmp", LOCAL_BILIUP)
        out = subprocess.run([LOCAL_BILIUP, "--help"], capture_output=True,
                             text=True, timeout=30)
        if out.returncode != 0 and "biliup" not in (out.stdout + out.stderr).lower():
            raise RuntimeError("biliup 跑不起来")
    except Exception as e:
        return {"ok": False, "text": f"biliup 没装成: 解包/校验失败({e}), 没假装装好。"}
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return {"ok": True, "text": f"biliup {tag} 已装到本地私有目录(经{via})。"}


def _login_paths(key):
    return upath(key, "bili_login.out"), upath(key, "bili_login.done")


BIND_CONFIRM_TTL = 600  # 扫码后10分钟内当事人确认, 超时清登录态重扫


def _pending_bind_path(key):
    return upath(key, "bili_pending_bind.json")


def _clear_bili_login(key):
    for name in ("bilibili_cookies.json", "bili_pending_bind.json"):
        try:
            os.remove(upath(key, name))
        except OSError:
            pass


def _extract_nickname(key):
    """从 biliup 登录态里找昵称(能取到就显示, 取不到明说)。"""
    d = _load(upath(key, "bilibili_cookies.json"), {})
    found = []
    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k.lower() in ("uname", "nickname", "username", "name") and isinstance(v, str) and v.strip():
                    found.append(v.strip())
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(d)
    return found[0][:30] if found else ""


def _pending_bind(key):
    """待确认绑定(扫码成功未确认); 超时自动清登录态。"""
    pend = _load(_pending_bind_path(key), None)
    if not pend:
        return None
    if time.time() > pend.get("expires", 0):
        _clear_bili_login(key)
        return None
    return pend


def _bind_prompt(key):
    pend = _pending_bind(key)
    if not pend:
        return ""
    nick = pend.get("nickname") or "昵称没取到"
    return (f"B站扫码成功, 扫到的账号: {nick}。这是你的账号吗?"
            "是发 /投稿 确认绑定 生效; 不是(别人扫的)发 /投稿 取消绑定 "
            "立即解绑清登录态。10分钟不确认自动清掉需重扫, "
            "确认前不能用这个登录态投稿。")


def _bili_login_helper(key="owner", channel="private"):
    """后台子进程: 跑 biliup login, 输出落本人目录供主进程取二维码。"""
    _ensure_dir()
    os.makedirs(user_dir(key), exist_ok=True)
    cookies = upath(key, "bilibili_cookies.json")
    LOGIN_OUT, LOGIN_DONE = _login_paths(key)
    for p in (LOGIN_OUT, LOGIN_DONE):
        if os.path.exists(p):
            os.remove(p)
    try:
        with open(LOGIN_OUT, "w", encoding="utf-8") as f:
            out = subprocess.run([biliup_bin(), "-u", cookies, "login"],
                                 stdout=f, stderr=subprocess.STDOUT,
                                 timeout=300)
        ok = out.returncode == 0 and os.path.exists(cookies)
        if ok:
            os.chmod(cookies, 0o600)
            if channel == "group":
                # 二维码发群里才防别人扫: 待确认, 当事人确认才生效
                _save(_pending_bind_path(key),
                      {"created": time.time(),
                       "expires": time.time() + BIND_CONFIRM_TTL,
                       "nickname": _extract_nickname(key)})
            # 私信发码: 只有本人能扫, 扫完直接绑定生效不用追问
        msg = ("扫码成功, 待当事人确认绑定(发 /投稿 状态 看账号确认)"
               if ok and channel == "group" else
               "扫码成功, 已绑定生效" if ok else "登录没完成(超时或扫码取消)")
    except subprocess.TimeoutExpired:
        msg = "登录超时(5分钟没扫), 重新发 /投稿 开关 B站 开 再试"
    except Exception as e:
        msg = f"登录失败({type(e).__name__}), 重新发 /投稿 开关 B站 开 再试"
    with open(LOGIN_DONE, "w", encoding="utf-8") as f:
        f.write(msg)


def start_bili_login(key="owner", wait_qr=25, channel="private", who=""):
    """拉起扫码登录, 等二维码出现后返回。

    二维码优先私信; 私信不通时发他发起的群(channel="group")也行,
    别人扫了不要紧: 扫完待当事人确认, 对不上就清除登录态。
    """
    cookies = upath(key, "bilibili_cookies.json")
    LOGIN_OUT, LOGIN_DONE = _login_paths(key)
    if os.path.exists(cookies):
        if _pending_bind(key):
            return {"ok": True, "text": ("B站扫码待确认绑定: 是本人扫的发 /投稿 确认绑定, 不是发 /投稿 取消绑定(账号昵称只私信显示)。" if channel == "group" else _bind_prompt(key))}
        if os.path.exists(_pending_bind_path(key)):
            pass  # 已超时清态, 继续拉新码
        else:
            return {"ok": True, "text": "B站已登录, 不用再扫。"}
    if not biliup_bin():
        return {"ok": False, "text": "biliup 还没装好, 登录没拉起。"}
    _ensure_dir()
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "bili-login", key, channel],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    deadline = time.time() + wait_qr
    qr = ""
    while time.time() < deadline:
        if os.path.exists(LOGIN_DONE):
            break
        if os.path.exists(LOGIN_OUT):
            qr = open(LOGIN_OUT, encoding="utf-8", errors="ignore").read().strip()
            if len(qr) > 50:
                break
        time.sleep(0.5)
    if os.path.exists(LOGIN_DONE) and not os.path.exists(cookies):
        return {"ok": False, "text": open(LOGIN_DONE, encoding="utf-8").read()}
    if not qr:
        return {"ok": False, "text": "扫码登录已拉起但二维码还没出来, 稍等发 /投稿 状态 看结果;"
                "一直没出来就重新发 /投稿 开关 B站 开。"}
    if channel == "group":
        head = (f"{who}的投稿扫码(私信不通才发群里): 用 B站 App 扫这个码登录。\n"
                "扫完要本人确认才绑定生效, 别人扫了确认对不上会清除, 白扫。\n")
    else:
        head = "用 B站 App 扫这个码登录:\n"
    tail = ("\n扫完发 /投稿 状态 看扫到的账号并确认绑定(防别人扫); "
            if channel == "group" else
            "\n私信发码扫完直接绑定生效, 不用再确认; ")
    return {"ok": True, "text": head + qr + tail +
            "5分钟没扫会超时, 重发 /投稿 开关 B站 开 即可。"}


def bilibili_argv(pkg, dtime=0, key="owner"):
    """拼 biliup upload 参数(不执行)。登录态路径钉死本地私有目录。"""
    v = pkg["platforms"]["bilibili"]
    cfg = load_config(key)["bilibili"]
    argv = [biliup_bin() or "biliup", "-u", upath(key, "bilibili_cookies.json"), "upload",
            "--title", v["title"], "--tid", str(v["tid"]),
            "--copyright", str(cfg.get("copyright", 1))]
    if v["desc"]:
        argv += ["--desc", v["desc"]]
    if v["tags"]:
        argv += ["--tag", ",".join(v["tags"])]
    if pkg["cover"]:
        argv += ["--cover", pkg["cover"]]
    if dtime:
        argv += ["--dtime", str(int(dtime))]
    argv.append(pkg["video"])
    return argv


AUDIO_EXTS = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac")


def publish_bilibili(pkg, dtime=0, key="owner"):
    if pkg["video"].lower().endswith(AUDIO_EXTS):
        # B站默认视频; /投稿 B站 音频 取最近音频, 但 biliup 是视频投稿,
        # 音频投稿(音频区)适配器还是骨架, 明说不假装。
        return {"ok": False, "text": "B站音频没投: 已按音频参数取到最近音频, "
                "但 B站音频投稿适配器还是骨架(biliup 只投视频), 没接通不假装能投。"
                "想发音频可先做成 PV 投视频, 或手动投 B站音频区。"}
    if not biliup_bin():
        return {"ok": False, "text": "B站没投成: biliup 还没装。"
                "发 /投稿 开关 B站 开 会自动装(官方仓 Release, 镜像通道)并拉扫码登录。"}
    if _pending_bind(key):
        return {"ok": False, "text": "B站没投成: 登录待确认绑定, 确认前不能投。\n"
                + _bind_prompt(key)}
    if not os.path.exists(upath(key, "bilibili_cookies.json")):
        return {"ok": False, "text": "B站没投成: 还没扫码登录(各扫各的码)。"
                "发 /投稿 开关 B站 开 拉二维码扫一次就行, 登录态只存本地(0600)不入仓。"}
    try:
        out = subprocess.run(bilibili_argv(pkg, dtime, key), capture_output=True,
                             text=True, timeout=1800)
    except Exception as e:
        return {"ok": False, "text": f"B站没投成: biliup 跑不起来({type(e).__name__}), 稍后再试。"}
    tail = (out.stdout + out.stderr).strip()[-500:]
    if out.returncode != 0:
        return {"ok": False, "text": f"B站没投成: biliup 报错, 尾部输出:\n{tail}"}
    return {"ok": True, "text": f"B站投稿已提交(审核中)。biliup 输出尾部:\n{tail}"}


# ---------------- Pixiv 适配器(网页 ajax) ----------------

def pixiv_payload(pkg):
    """拼 Pixiv 投稿字段(不联网): 自动带 AI生成 标签 + AI 投稿标记。"""
    v = pkg["platforms"]["pixiv"]
    tags = list(v["tags"])
    if "AI生成" not in tags:
        tags.append("AI生成")
    return {"title": v["title"], "caption": v["desc"], "tags": tags[:10],
            "ai_type": 2, "restrict": "public", "file": pkg["video"]}


def _pixiv_cookie(key):
    p = upath(key, "pixiv_cookies.json")
    if not os.path.exists(p):
        return ""
    d = _load(p, {})
    if isinstance(d, dict):
        return str(d.get("PHPSESSID") or d.get("cookie") or "")
    return ""


def publish_pixiv(pkg, key="owner"):
    sess = _pixiv_cookie(key)
    if not sess:
        return {"ok": False, "text": "Pixiv 没投成: 还没放登录 cookie。"
                "Pixiv 没扫码登录这条路, cookie 走邮件登记(/投稿 绑定码, 主题「投稿登记」)或自己在本地文件填: "
                f"{upath(key, 'pixiv_cookies.json')}"
                ' 格式 {"PHPSESSID": "你的值"}(0600, 不入仓); '
                "cookie 不要发聊天里。填好再投。"}
    # 网页 ajax 投稿: 取 csrf 后 multipart 上传。非官方接口, 失败大白话。
    try:
        import urllib.parse
        import uuid
        hdr = {"User-Agent": "Mozilla/5.0", "Cookie": f"PHPSESSID={sess}",
               "Referer": "https://www.pixiv.net/illustration/create"}
        req = urllib.request.Request(
            "https://www.pixiv.net/illustration/create", headers=hdr)
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("utf-8", "ignore")
        m = re.search(r'name="csrf-token" content="([^"]+)"', html) or \
            re.search(r'"token":"([0-9a-f]{32})"', html)
        if not m:
            return {"ok": False, "text": "Pixiv 没投成: 拿不到投稿令牌, "
                    "多半 cookie 过期了, 重新填本地文件再试。"}
        csrf = m.group(1)
        pay = pixiv_payload(pkg)
        boundary = uuid.uuid4().hex
        body = b""
        fields = {"title": pay["title"], "caption": pay["caption"],
                  "tags": " ".join(pay["tags"]), "ai_type": str(pay["ai_type"]),
                  "restrict": pay["restrict"]}
        for k, v in fields.items():
            body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                     f'name="{k}"\r\n\r\n{v}\r\n').encode()
        ext = os.path.splitext(pkg["video"])[1].lower() or ".png"
        mime = {".png": "image/png", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg", ".gif": "image/gif"}.get(ext, "image/png")
        with open(pkg["video"], "rb") as f:
            blob = f.read()
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="files[]"; filename="illust{ext}"\r\n'
                 f"Content-Type: {mime}\r\n\r\n").encode() + blob + b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        hdr2 = dict(hdr, **{"Content-Type": f"multipart/form-data; boundary={boundary}",
                            "X-CSRF-Token": csrf})
        req = urllib.request.Request("https://www.pixiv.net/ajax/illust/upload",
                                     data=body, headers=hdr2, method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.loads(r.read().decode("utf-8", "ignore") or "{}")
        if resp.get("error"):
            return {"ok": False, "text": f"Pixiv 没投成: 平台返回错误 {str(resp)[:200]}"}
        return {"ok": True, "text": "Pixiv 投稿已提交(已带 AI生成 标签)。"}
    except Exception as e:
        return {"ok": False, "text": f"Pixiv 没投成: 接口请求失败({type(e).__name__}), "
                "可能是 cookie 过期/频控/接口改版, 稍后再试或手动投。"}


# ---------------- 5sing 适配器(网页接口+cookie) ----------------

def _5sing_cookie(key):
    d = _load(upath(key, "5sing_cookies.json"), {})
    return d if isinstance(d, dict) and d else None


def publish_5sing(pkg, key="owner"):
    cookie = _5sing_cookie(key)
    if not cookie:
        return {"ok": False, "text": "5sing 没投成: 还没放登录 cookie。"
                "cookie 走邮件登记(/投稿 绑定码, 主题「投稿登记」发 5sing: cookie名=值)或自己填进本地文件 "
                f"{upath(key, '5sing_cookies.json')}"
                ' 格式 {"cookie名": "你的值"}(0600 不入仓), 不要发聊天里。'}
    # 网页投稿接口字段未经真机验证: 失败大白话不假装成功
    try:
        import urllib.parse
        v = pkg["platforms"]["5sing"]
        data = urllib.parse.urlencode({
            "title": v["title"], "desc": v["desc"],
            "tags": ",".join(v["tags"]), "ai": "1"}).encode()
        req = urllib.request.Request(
            "https://5sing.kugou.com/upload", data=data,
            headers={"Cookie": "; ".join(f"{a}={b}" for a, b in cookie.items()),
                     "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read(2000).decode("utf-8", "ignore")
        if "success" in body.lower() or '"code":0' in body.replace(" ", ""):
            return {"ok": True, "text": f"5sing 投稿已提交(审核中): {v['title']}"}
        return {"ok": False, "text": "5sing 没投成: 接口返回看不懂(可能改版或"
                "cookie 过期), 没假装成功。手动投一次或更新 cookie 再试。"}
    except Exception as e:
        return {"ok": False, "text": f"5sing 没投成: 接口请求失败({type(e).__name__}), "
                "可能改版/频控/cookie 过期, 稍后再试或手动投稿。"}


# ---------------- 浏览器自动化/YouTube 骨架 ----------------

def publish_browser_skeleton(key, pkg):
    p = PLATFORMS[key]
    return {"ok": False, "text": f"{p['name']}没投: 浏览器自动化适配器还是骨架, 没接通, "
            f"不假装能投。风险{p['risk']}: {p['risk_note']}"
            "接通前请手动投稿(发布包文案可直接复制)。"}


def publish_youtube(pkg, key="owner"):
    yt = upath(key, "youtube_oauth.json")
    if not os.path.exists(yt):
        return {"ok": False, "text": "YouTube 没投: 还没放 OAuth 凭证。"
                f"自备 Google Cloud 项目开通 YouTube Data API v3, 凭证放 {yt}"
                "(0600, 不入仓), 再接通上传骨架。"}
    return {"ok": False, "text": "YouTube 没投: OAuth 凭证在, 但上传骨架还没接通, 不假装能投。"}


def adapter(key_platform, pkg, key):
    if key_platform == "bilibili":
        return publish_bilibili(pkg, key=key)
    if key_platform == "youtube":
        return publish_youtube(pkg, key)
    if key_platform == "pixiv":
        return publish_pixiv(pkg, key)
    if key_platform == "5sing":
        return publish_5sing(pkg, key)
    return publish_browser_skeleton(key_platform, pkg)


# ---------------- 队列与防重投 ----------------

def load_records(key="owner"):
    return _load(upath(key, "records.json"), {"items": []})


def today_count(records):
    today = time.strftime("%Y-%m-%d")
    return sum(1 for r in records["items"]
               if r.get("status") == "ok"
               and time.strftime("%Y-%m-%d", time.localtime(r.get("ts", 0))) == today)


def already_published(records, fhash, platform):
    return any(r.get("hash") == fhash and r.get("platform") == platform
               and r.get("status") == "ok" for r in records["items"])


def publish(pkg, targets, dtime=0, key="owner"):
    cfg = load_config(key)
    records = load_records(key)
    rec_path = upath(key, "records.json")
    fhash = file_hash(pkg["video"]) if os.path.exists(pkg["video"]) else ""
    out = []
    for k in targets:
        p = PLATFORMS[k]
        if not cfg["enabled"].get(k):
            out.append(f"{p['name']}: 未开启, 没投。风险{p['risk']}: {p['risk_note']}"
                       f"开启发 /投稿 开关 {p['name']} 开")
            continue
        if fhash and already_published(records, fhash, k):
            out.append(f"{p['name']}: 这份成片之前投过了(同文件哈希), 不重投。")
            continue
        rec = {"hash": fhash, "platform": k, "title": pkg["title"],
               "video": pkg["video"], "ts": int(time.time()), "status": "queued"}
        records["items"].append(rec)
        _save(rec_path, records)
        res = (publish_bilibili(pkg, dtime, key) if k == "bilibili"
               else adapter(k, pkg, key))
        rec["status"] = "ok" if res["ok"] else "failed"
        rec["result"] = res["text"][:500]
        _save(rec_path, records)
        out.append(res["text"])
    return "\n".join(out)


# ---------------- 指令 ----------------

def is_owner_private(ctx):
    if not ctx:
        return False
    if ctx.get("group_kind") not in (None, "c2c"):
        return False
    return bool(ctx.get("is_owner") or ctx.get("from_owner"))


RISK_CONFIRM_TEXT = (
    "【投稿风险提示, 首次使用先确认】\n"
    "- B站走非官方接口(biliup), 平台改版可能失效, 异常频率可能触发风控;\n"
    "- 抖音/快手/小红书是浏览器自动化骨架, 有风控/限流/封号风险(小红书最高);\n"
    "- Pixiv/5sing 走非官方网页接口, 可能改版/频控, AI 图/演唱自动标注;\n"
    "- 汽水/网易云音乐人/QQ音乐人要先入驻实名, 骨架未接通有封号风险;\n"
    "- 投到你自己的账号, 内容审核与账号后果算你本人; 登录态只存本地按人隔离, 各扫各的码;\n"
    "- 每人每日投稿有上限, 失败有冷却, 滥用会被封禁投稿功能。\n"
    "能接受就发: /投稿 确认风险\n"
    "不接受就别发, 不启用没有任何影响。")


# ---------------- Pixiv/5sing cookie 邮件登记(复用自动兑换扫信) ----------------
# 主题「投稿登记」与自动兑换「自动兑换登记」分开: 同一扫信账号/同一巡查
# 入口(mys_redeem scan-mail)按主题分发, 扫信账号跟随口径一致。绑定码
# /投稿 绑定码 生成, 一次性、30分钟过期、绑账号哈希防绑错人; 一封邮件
# 可同时带 Pixiv+5sing。cookie 不进聊天/日志/仓, 处理后原信删除(扫信侧)。

def _bind_codes_path():
    return os.path.join(DATA_DIR, "bind_codes.json")


def _register_email():
    """能展示的登记邮箱: 跟随自动兑换扫信账号(配置不自洽不展示)。"""
    try:
        import mys_redeem
        return mys_redeem.effective_register_email()
    except Exception:
        return ""


def gen_bind_code(ctx, key):
    import secrets as _sec
    codes = _load(_bind_codes_path(), {}) or {}
    now = int(time.time())
    codes = {k: v for k, v in codes.items() if v.get("exp", 0) > now}
    code = _sec.token_hex(3).upper()
    codes[hashlib.sha256(code.encode()).hexdigest()[:16]] = {
        "key": key, "platform": (ctx or {}).get("platform") or "qq",
        "nickname": (ctx or {}).get("name") or "",
        "source_group": (ctx or {}).get("group_key") or "",
        "exp": now + 1800, "used": False}
    _save(_bind_codes_path(), codes)
    mail = _register_email()
    mail_line = (f"把 cookie 发邮件到 {mail}，主题「{MAIL_SUBJECT}」"
                 if mail else
                 f"邮箱登记还没配好（主人查自动兑换邮箱配置），配好后主题「{MAIL_SUBJECT}」发邮件；先自己填本地文件")
    return (f"绑定码 {code}（你专用、勿转发、30分钟过期作废）\n"
            f"{mail_line}，正文写：\n"
            f"绑定码 {code}\n"
            "Pixiv: PHPSESSID=你的值\n"
            "5sing: cookie名=值; 另一个=值\n"
            "一封可同时带 Pixiv+5sing，只写要登记的那个也行；"
            "扫信巡查自动落到你自己的登录文件并回信确认。"
            "cookie 千万别发聊天里（群里私信都不认），发了作废。")


def parse_publish_registration(subject, body):
    """解析「投稿登记」邮件: 绑定码 + Pixiv PHPSESSID + 5sing cookie。
    返回 dict 或 None(没解析出任一 cookie)。不回显 cookie 值。"""
    body = body or ""
    code_m = re.search(r"绑定码\s*[:：]?\s*([A-Za-z0-9]{6})", body)
    pixiv = ""
    m = re.search(r"PHPSESSID\s*=\s*([^;\s]+)", body)
    if m:
        pixiv = m.group(1).strip()
    five = {}
    for line in body.splitlines():
        if re.match(r"\s*(5sing|五sing)\s*[:：]", line, re.I):
            rest = re.split(r"[:：]", line, maxsplit=1)[1].strip()
            if rest.startswith("{"):
                try:
                    d = json.loads(rest)
                    if isinstance(d, dict):
                        five = {str(k): str(v) for k, v in d.items() if v}
                except Exception:
                    pass
            else:
                for pair in rest.split(";"):
                    if "=" in pair:
                        k, v = pair.split("=", 1)
                        if k.strip() and v.strip():
                            five[k.strip()] = v.strip()
    if not pixiv and not five:
        return None
    nick_m = re.search(r"(?:QQ昵称|昵称)\s*[:：]\s*(.+)", body)
    return {"bind_code": code_m.group(1) if code_m else "",
            "pixiv": pixiv, "5sing": five,
            "nickname": nick_m.group(1).strip()[:32] if nick_m else ""}


def register_from_mail(subject, body, sender=""):
    """扫信侧调用: 校验绑定码后把 cookie 落到本人目录(0600)。
    返回 (ok, 说明, identity)；说明不含 cookie 值。"""
    parsed = parse_publish_registration(subject, body)
    if parsed is None:
        return False, (f"没解析出 cookie，未登记。格式：主题写「{MAIL_SUBJECT}」，"
                       "正文写绑定码，Pixiv 写 PHPSESSID=你的值，"
                       "5sing 写 5sing: cookie名=值。"), None
    if not parsed["bind_code"]:
        return False, ("没带绑定码，未登记（防绑错人）。先发 /投稿 绑定码 "
                       "生成，再带码发邮件。"), None
    codes = _load(_bind_codes_path(), {}) or {}
    h = hashlib.sha256(parsed["bind_code"].upper().encode()).hexdigest()[:16]
    item = codes.get(h)
    if not item:
        return False, "绑定码不对（没生成过或已作废），重新发 /投稿 绑定码 生成。cookie 未登记、原信已删。", None
    if item.get("used"):
        return False, "绑定码已用过，作废。重新发 /投稿 绑定码 生成新码。cookie 未登记、原信已删。", None
    if item.get("exp", 0) <= int(time.time()):
        return False, "绑定码已过期作废，重新发 /投稿 绑定码 生成新码。cookie 未登记、原信已删。", None
    if parsed["nickname"] and item.get("nickname") and \
            parsed["nickname"] != item["nickname"]:
        return False, "绑定码和昵称对不上，防绑错冒用，未登记、原信已删。", None
    item["used"] = True
    codes[h] = item
    _save(_bind_codes_path(), codes)
    key = item["key"]
    done = []
    if parsed["pixiv"]:
        _save(upath(key, "pixiv_cookies.json"), {"PHPSESSID": parsed["pixiv"]})
        done.append("Pixiv")
    if parsed["5sing"]:
        _save(upath(key, "5sing_cookies.json"), parsed["5sing"])
        done.append("5sing")
    return True, ("投稿登记成功：" + "、".join(done) +
                  " cookie 已落到你自己的登录文件（0600，只存本地）。"
                  "发 /投稿 状态 看登录状态，开平台就能投。"), item


def status_text(key="owner", owner=False, group=False):
    cfg = load_config(key)
    records = load_records(key)
    g = load_global()
    cookies = upath(key, "bilibili_cookies.json")
    _, login_done = _login_paths(key)
    # 标题只留短名: 图片菜单标题区放不下长句会被右边缘裁掉(2026-12-28
    # 锐锐截图), 副信息挪正文首行, 文字版同口径。
    lines = ["【多平台投稿】",
             "默认全关, 逐个开才投。配置/登录态按人隔离。"]
    if owner:
        lines.append(f"开放给所有人: {'开' if g['open'] else '关(只有你能用)'} · "
                     f"分群单独关 {len(g.get('group_off') or {})} 个群 · "
                     f"每人每日上限 {g['daily_limit']} 条 · 封禁 {len(g['banned'])} 人")
    for k, p in PLATFORMS.items():
        on = "开" if cfg["enabled"].get(k) else "关"
        lines.append(f"- {p['name']}: {on} · {p['method']} · 风险{p['risk']}")
    lines.append(f"B站 biliup: {'已装' if biliup_bin() else '未装(开B站自动装)'} · "
                 f"你的登录: {'待确认绑定' if _pending_bind(key) else '已登录' if os.path.exists(cookies) else '未登录(开B站扫码)'}")
    if _pending_bind(key):
        lines.append("B站扫码待确认绑定: 是本人扫的发 /投稿 确认绑定, "
                     "不是发 /投稿 取消绑定(账号昵称只私信显示)。"
                     if group else _bind_prompt(key))
    elif os.path.exists(login_done) and not os.path.exists(cookies):
        lines.append("上次扫码: " + open(login_done, encoding="utf-8").read())
    if not owner:
        lines.append(f"今日已投 {today_count(records)}/{g['daily_limit']} 条")
    recent = records["items"][-5:]
    if recent:
        lines.append("你最近的投稿记录:")
        for r in recent:
            lines.append(f"- {PLATFORMS[r['platform']]['name']} {r['status']} {r['title'][:30]}")
    lines.append("可复制指令单独成行, 文字版发 /投稿 文字:")
    lines.append("/投稿 状态")
    lines.append("/投稿 开关 B站 开")
    lines.append("/投稿 预览 成片路径 | 标题 | 标签1,标签2")
    lines.append("/投稿 B站 成片路径 | 标题 | 标签1,标签2")
    lines.append("/投稿 Pixiv")
    lines.append("/投稿 B站")
    lines.append("/投稿 5sing")
    lines.append("/投稿 绑定码")
    lines.append("不带文件按平台默认投最近产出: Pixiv/小红书->最近图, B站/抖音/快手/YouTube->最近视频, 5sing/汽水/音乐人->最近音频")
    lines.append("记录N 投该类型第N个; 类型指定如 /投稿 B站 动态漫; /投稿 B站 音频 投最近音频(音频投稿骨架)"); lines.append("路径写法保留")
    lines.append("B站扫码二维码优先私信(扫完直接绑定); 私信不通发群里也行, 群里发码扫完要本人确认才绑定, 别人扫对不上清除。")
    lines.append(f"Pixiv 登录: {'已放cookie' if _pixiv_cookie(key) else '未放'} · "
                 f"5sing 登录: {'已放cookie' if _5sing_cookie(key) else '未放'}"
                 "(邮件登记: /投稿 绑定码 生成码, 主题「投稿登记」发 cookie; "
                 "也可自己填本地文件, cookie 不要发聊天里)")
    if owner:
        lines.append("/投稿 开")
        lines.append("/投稿 关")
        lines.append("/投稿 群开关")
        lines.append("/投稿 上限 3")
        lines.append("/投稿 记录")
    return "\n".join(lines)


def summary_text():
    """主人查汇总: 各人条数/最近结果, 不露 cookie 与原始标识(只哈希前缀)。"""
    base = os.path.join(DATA_DIR, "users")
    lines = ["【投稿汇总】", "只显示哈希前缀与条数, 不露登录态。"]
    total = 0
    if os.path.isdir(base):
        for key in sorted(os.listdir(base)):
            rec = _load(upath(key, "records.json"), {"items": []})
            if not rec["items"]:
                continue
            ok = sum(1 for r in rec["items"] if r.get("status") == "ok")
            total += ok
            last = rec["items"][-1]
            lines.append(f"- {key[:8]}… 共{len(rec['items'])}次 成功{ok} "
                         f"最近:{PLATFORMS[last['platform']]['name']} {last['status']} {last['title'][:20]}")
    if total == 0 and len(lines) == 2:
        lines.append("还没有投稿记录。")
    lines.append("封禁某人: /投稿 封禁 <哈希前缀> ; 解封: /投稿 解封 <哈希前缀>")
    return "\n".join(lines)


def _parse_pkg_arg(rest):
    """成片路径 | 标题 | 标签1,标签2 | 简介(后三段可省)。"""
    parts = [s.strip() for s in rest.split("|")]
    video = parts[0] if parts else ""
    title = parts[1] if len(parts) > 1 else ""
    tags = re.split(r"[,，\s]+", parts[2]) if len(parts) > 2 else []
    desc = parts[3] if len(parts) > 3 else ""
    cover = ""
    m = re.search(r"\s封面[:：](\S+)$", video)
    if m:
        cover, video = m.group(1), video[:m.start()].strip()
    return video, cover, title, desc, [t for t in tags if t]


MEDIA_LABEL = {"image": "图", "video": "视频", "audio": "音频"}
KIND_TOKENS = ("动态漫", "生视频", "PV", "MV", "视频", "唱歌", "编曲",
               "音频", "音乐", "生图", "改图", "图")


def resolve_media(key, token, targets=None):
    """文件参数解析: 空/最近=按平台类型取最近产出(Pixiv/小红书图文->图,
    B站/抖音/快手/YouTube->视频, 音乐平台->音频); 类型指定(动态漫/PV/
    唱歌等)=该类型最近; 记录N=该类型第N个; 其余按路径。
    返回 (path, 默认标题, 说明) 或 (None, '', 错误)。"""
    token = (token or "").strip()
    kind = None
    for kt in KIND_TOKENS:
        if token.lower() == kt.lower():
            kind = kt
            break
    if token and not kind and not re.match(
            r"(最近|最新|last|记录\d+|第\d+[张个首]?)$", token, re.I):
        return token, "", ""
    medias = {PLATFORMS[t].get("media", "video") for t in (targets or [])}
    if len(medias) > 1 and not kind:
        return None, "", ("这几个平台要的产出类型不一样(图/视频/音频混了), "
                          "默认最近没法一份通投, 分开投或带文件路径。")
    media = medias.pop() if medias else "image"
    if kind:
        try:
            import output_records
            media = output_records.media_of(kind) or media
        except ImportError:
            pass
    n = 1
    m = re.search(r"(\d+)", token)
    if m:
        n = int(m.group(1))
    try:
        import output_records
    except ImportError:
        return None, "", "产出记录模块不在, 没法默认取最近产出, 请带文件路径。"
    # 通用词(视频/音频/图/音乐)只定媒体类型, 不按 kind 精确过滤
    rec = output_records.get_nth(
        key, n, media=media,
        kind=None if kind in ("视频", "音频", "图", "音乐") else kind)
    label = kind or MEDIA_LABEL.get(media, media)
    if not rec:
        hint = {"image": "先 /生图 生成", "video": "先做个动态漫/PV/生视频",
                "audio": "先 /唱歌 或 /编曲"}[media]
        return None, "", (f"你还没有{label}产出记录, 没法默认投最近的。"
                          f"{hint}, 或带文件路径投。")
    if not os.path.exists(rec["path"]):
        return None, "", f"最近的{label}文件已不存在(记录失效), 换一个或带路径投。"
    note = f"{rec.get('kind') or label}记录第{n}个"
    return rec["path"], (rec.get("title") or "")[:40], note

def cmd(ctx, arg):
    arg = (arg or "").strip()
    g = load_global()
    owner = is_owner_private(ctx)  # 主人专属只认私信
    in_group = bool(ctx and ctx.get("group_kind") not in (None, "c2c"))
    owner_person = bool(ctx and (ctx.get("is_owner") or ctx.get("from_owner")))
    mention = f"<@{ctx['raw_id']}> " if in_group and ctx.get("raw_id") else ""
    if in_group:
        _remember_group(ctx, g)
    if in_group and (not g["open"] or not publish_group_on(ctx, g)):
        return {"ok": True, "text": ""}  # 没开放/分群关: 群里不露, 主人也一样
    if in_group and (arg.lower() in ("开", "关", "on", "off")
                     or arg.startswith(("上限", "封禁", "解封", "群开关")) or arg == "汇总"):
        return {"ok": True, "text": ""}  # 主人专属群里不露不生效
    key = user_key(ctx)
    if not key:
        return {"ok": True, "text": ""}
    if owner_person:
        migrate_owner(key)
    elif not g["open"]:
        return {"ok": True, "text": ""}  # 没开放: 只有主人能用
    if key in g["banned"]:
        return {"ok": True, "text": mention + "你的投稿功能已被主人封禁, 不能用。"}
    cfg = load_config(key)
    if not owner_person and not cfg.get("risk_confirmed") and arg not in ("确认绑定", "取消绑定", "绑定码"):
        if arg == "确认风险":
            cfg["risk_confirmed"] = True
            _save(upath(key, "config.json"), cfg)
            return {"ok": True, "text": mention + "已确认风险, 你的投稿已启用(默认全关, 逐个开)。"
                    "发 /投稿 状态 看各平台与风险。"}
        return {"ok": True, "text": mention + RISK_CONFIRM_TEXT}
    if re.search(r"PHPSESSID\s*=|cookie\s*[:：]\s*\S+=", arg, re.I):
        return {"ok": True, "text": mention + "cookie 不要发聊天里（群里私信都不认、发了作废，"
                "建议撤回）。走邮件登记：发 /投稿 绑定码 生成绑定码，"
                f"主题「{MAIL_SUBJECT}」把 cookie 发邮件登记，或自己填本地文件。"}
    if arg == "绑定码":
        return {"ok": True, "text": mention + gen_bind_code(ctx, key)}
    # 主人管理指令
    # 开放开关: /投稿 开|关(裸开/关无子命令占用, 开关须带平台不撞)。
    # 仅主人, 非主人落状态页不生效。
    if owner and arg.lower() in ("开", "关", "on", "off"):
        m = re.match(r"(开|关|on|off)$", arg, re.I)
        g["open"] = m.group(1).lower() in ("开", "on")
        save_global(g)
        return {"ok": True, "text": "投稿已开放给所有人: 每人独立配置/登录态, 首次先确认风险, "
                f"每日上限 {g['daily_limit']} 条, 群里私信都能用(状态只显示本人"
                + (f"; 分群单独关的 {len(g.get('group_off') or {})} 个群仍关" if g.get("group_off") else "")
                + ")。" if g["open"]
                else "投稿已关闭开放, 只有你能用(各人配置保留)。"}
    if owner and arg.startswith("群开关"):
        return {"ok": True, "text": handle_group_switch(g, arg[3:])}
    if owner and arg.startswith("上限"):
        m = re.match(r"上限\s*(\d+)$", arg)
        if not m:
            return {"ok": True, "text": "格式: /投稿 上限 3(每人每日条数)"}
        g["daily_limit"] = max(0, int(m.group(1)))
        save_global(g)
        return {"ok": True, "text": f"每人每日投稿上限已设为 {g['daily_limit']} 条(你本人不受限)。"}
    if owner and (arg.startswith("封禁") or arg.startswith("解封")):
        ban = arg.startswith("封禁")
        target = arg[2:].strip().lower()
        if not target:
            return {"ok": True, "text": "格式: /投稿 封禁 <哈希前缀>(/投稿 记录 里看前缀)"}
        base = os.path.join(DATA_DIR, "users")
        hits = [k for k in (os.listdir(base) if os.path.isdir(base) else [])
                if k.startswith(target)]
        if len(hits) != 1:
            # 没投稿记录的人也可能要封: 前缀够长就按前缀存
            if len(target) < 8:
                return {"ok": True, "text": f"没找到唯一匹配的人({len(hits)}个), 前缀写长一点。"}
            hits = [target]
        t = hits[0]
        if ban and t not in g["banned"]:
            g["banned"].append(t)
        if not ban:
            g["banned"] = [b for b in g["banned"] if not b.startswith(target)]
        save_global(g)
        return {"ok": True, "text": f"已{'封禁' if ban else '解封'} {t[:8]}… 的投稿功能。"}
    if owner and arg in ("记录", "汇总"):
        return {"ok": True, "text": summary_text()}
    if arg == "记录":
        recs = load_records(key)["items"]
        if not recs:
            return {"ok": True, "text": mention + "你还没有投稿记录。"}
        lines = ["【你的投稿记录】"]
        for r in recs[-10:]:
            lines.append(f"- {PLATFORMS[r['platform']]['name']} {r['status']} {r['title'][:30]}")
        return {"ok": True, "text": mention + "\n".join(lines)}
    if arg in ("确认绑定", "取消绑定"):
        # 只认发起扫码的账号: 待确认存在本人目录, 别人发只动自己的(没有就明说)
        pend = _pending_bind(key)
        if not pend:
            return {"ok": True, "text": mention + "你没有待确认的B站绑定(可能已确认/已超时清掉)。"
                    "要绑发 /投稿 开关 B站 开 扫码。"}
        if arg == "取消绑定":
            _clear_bili_login(key)
            return {"ok": True, "text": mention + "已取消绑定并清掉登录态。不是你扫的就对了, "
                    "要绑自己的发 /投稿 开关 B站 开 重新扫。"}
        try:
            os.remove(_pending_bind_path(key))
        except OSError:
            pass
        nick = pend.get("nickname") or "昵称没取到"
        return {"ok": True, "text": mention + ("B站绑定已确认生效, 可以投稿了。" if in_group else f"B站账号({nick})已确认绑定生效, 可以投稿了。")}
    if not arg or arg in ("状态", "status"):
        return {"ok": True, "text": mention + status_text(key, owner, group=in_group)}
    if arg.startswith("开关"):
        rest = arg[2:].strip()
        m = re.match(r"(\S+)\s*(开|关|on|off)$", rest, re.I)
        if not m or m.group(1).lower() not in _ALIAS:
            return {"ok": True, "text": "格式: /投稿 开关 B站 开(平台: B站/Pixiv/抖音/快手/小红书/YouTube/5sing/汽水音乐/网易云音乐人/QQ音乐人)"}
        k = _ALIAS[m.group(1).lower()]
        on = m.group(2).lower() in ("开", "on")
        cfg = load_config(key)
        cfg["enabled"][k] = on
        _save(upath(key, "config.json"), cfg)
        p = PLATFORMS[k]
        warn = f"\n风险{p['risk']}: {p['risk_note']}" if on else ""
        text = f"你的{p['name']}投稿已{'开' if on else '关'}。{warn}"
        if k == "bilibili" and on:
            inst = install_biliup()
            text += "\n" + inst["text"]
            if inst["ok"]:
                text += "\n" + start_bili_login(key, channel="group" if in_group else "private", who=(mention.strip() or ctx.get("name") or "你"))["text"]
        if k == "pixiv" and on and not _pixiv_cookie(key):
            text += ("\nPixiv 登录: 没扫码这条路, cookie 走邮件登记"
                     "(/投稿 绑定码 生成码, 主题「投稿登记」发 PHPSESSID=你的值)"
                     "或自己填本地文件"
                     + ("" if in_group else f" {upath(key, 'pixiv_cookies.json')}")
                     + ' 格式 {"PHPSESSID": "你的值"}(0600 不入仓), 不要发聊天里。')
        if k == "5sing" and on and not _5sing_cookie(key):
            text += ("\n5sing 登录: cookie 走邮件登记"
                     "(/投稿 绑定码 生成码, 主题「投稿登记」发 5sing: cookie名=值; 可与 Pixiv 同一封)"
                     "或自己填本地文件"
                     + ("" if in_group else f" {upath(key, '5sing_cookies.json')}")
                     + ' 格式 {"cookie名": "你的值"}(0600 不入仓), 不要发聊天里。')
        if k in ("qishui", "netease_musician", "qq_musician") and on:
            text += ("\n注意: 这是骨架还没接通, 开了也投不了, 先入驻实名认证,"
                     "接通前手动投稿。")
        if k == "bilibili" and not on:
            text += "\n(biliup 和你的登录态保留, 只是停用)"
        return {"ok": True, "text": mention + text}
    if arg.startswith("预览"):
        video, cover, title, desc, tags = _parse_pkg_arg(arg[2:].strip())
        if not video:
            return {"ok": True, "text": "格式: /投稿 预览 成片路径 | 标题 | 标签1,标签2"}
        pkg = make_package(video, cover, title, desc, tags, key)
        return {"ok": True, "text": mention + preview_text(pkg, list(PLATFORMS))}
    if arg == "确认":
        pend = cfg.get("pending_publish")
        if not pend:
            return {"ok": True, "text": "没有待确认的投稿。先发 /投稿 Pixiv 看预览。"}
        cfg.pop("pending_publish", None)
        _save(upath(key, "config.json"), cfg)
        if not os.path.exists(pend["video"]):
            return {"ok": True, "text": "待确认的成片文件已不存在, 没投。"}
        pkg = make_package(pend["video"], "", pend["title"], "",
                           pend.get("tags") or [], key)
        return {"ok": True, "text": mention + publish(pkg, pend["targets"], key=key)}
    # 平台名作子命令直接投: /投稿 Pixiv [文件|标题|标签], 不带文件默认
    # 最后一张; 与状态/开关/开/关/上限/记录/预览/确认风险不撞(平台名不在其中)。
    # 旧「发」写法不保留兼容。
    if arg.split(None, 1) and all(
            t.strip().lower() in _ALIAS
            for t in re.split(r"[,，+]", arg.split(None, 1)[0])):
        rest = arg
        toks = rest.split(None, 1)
        targets = []
        if toks:
            for t in re.split(r"[,，+]", toks[0]):
                if t.strip().lower() in _ALIAS:
                    targets.append(_ALIAS[t.strip().lower()])
        if not targets:
            return {"ok": True, "text": "格式: /投稿 Pixiv(不带文件默认投最后生成的图)"
                    " 或 /投稿 B站 成片路径 | 标题 | 标签1,标签2(多平台逗号隔开)"}
        # 文件参数可省略: /投稿 Pixiv / /投稿 Pixiv | 标题 | 标签
        rest2 = toks[1] if len(toks) > 1 else ""
        if rest2.startswith("|"):
            rest2 = "最近 " + rest2
        video, cover, title, desc, tags = _parse_pkg_arg(rest2)
        video, default_title, note = resolve_media(key, video, targets)
        if not video:
            return {"ok": True, "text": note}
        if not os.path.exists(video):
            return {"ok": True, "text": f"成片文件不存在: {video}, 没投。"}
        if not title and default_title:
            # 默认最后一张且没带标题: 用提示词摘要当标题先预览确认
            pkg = make_package(video, cover, default_title, desc, tags, key)
            cfg = load_config(key)
            cfg["pending_publish"] = {"targets": targets, "video": video,
                                      "title": default_title, "tags": tags}
            _save(upath(key, "config.json"), cfg)
            return {"ok": True, "text": preview_text(pkg, targets) +
                    f"\n({note}, 标题用提示词摘要)确认投发 /投稿 确认; "
                    "想改标题重发: /投稿 " +
                    ",".join(PLATFORMS[t]["name"] for t in targets) +
                    " 最近 | 你的标题 | 标签"}
        if not owner_person:
            now = int(time.time())
            if cfg.get("fail_until", 0) > now:
                return {"ok": True, "text": f"上次投稿失败还在冷却, 约{(cfg['fail_until']-now+59)//60}分钟后再试。"}
            if now - cfg.get("last_publish_ts", 0) < MIN_INTERVAL:
                return {"ok": True, "text": "投太快了, 间隔一分钟再投下一条。"}
            if today_count(load_records(key)) >= g["daily_limit"]:
                return {"ok": True, "text": f"今天已投满 {g['daily_limit']} 条(每人每日上限), 明天再投。"}
        pkg = make_package(video, cover, title, desc, tags, key)
        text = publish(pkg, targets, key=key)
        if note:
            text = f"({note})\n" + text
        if not owner_person:
            cfg = load_config(key)
            cfg["last_publish_ts"] = int(time.time())
            if "没投" in text or "未开启" in text or "报错" in text:
                cfg["fail_until"] = int(time.time()) + FAIL_COOLDOWN
            _save(upath(key, "config.json"), cfg)
        return {"ok": True, "text": mention + text}
    return {"ok": True, "text": mention + status_text(key, owner, group=in_group)}


def selftest():
    import tempfile
    global DATA_DIR, CONFIG_PATH, RECORDS_PATH, BILI_COOKIES, YT_OAUTH, GLOBAL_PATH
    global BIN_DIR, LOCAL_BILIUP
    tmp = tempfile.mkdtemp(prefix="publish-selftest-")
    DATA_DIR = tmp
    BIN_DIR = os.path.join(tmp, "bin"); LOCAL_BILIUP = os.path.join(BIN_DIR, "biliup")
    GLOBAL_PATH = os.path.join(tmp, "global.json")
    CONFIG_PATH = os.path.join(tmp, "config.json")
    RECORDS_PATH = os.path.join(tmp, "records.json")
    BILI_COOKIES = os.path.join(tmp, "bilibili_cookies.json")
    YT_OAUTH = os.path.join(tmp, "youtube_oauth.json")
    video = os.path.join(tmp, "demo.mp4")
    with open(video, "wb") as f:
        f.write(b"fake-video-bytes")
    owner = {"is_owner": True, "group_kind": "c2c", "uid": "owneruid", "platform": "qq"}
    okey = user_key(owner)
    # 默认全关
    cfg = load_config()
    assert not any(cfg["enabled"].values()), cfg
    # 群里不露
    assert cmd({"is_owner": True, "group_kind": "group"}, "状态")["text"] == ""
    assert cmd({"group_kind": "c2c"}, "状态")["text"] == ""
    # 状态/预览(dry-run 示例原样)
    st = cmd(owner, "状态")["text"]
    assert "默认全关" in st and "/投稿 预览" in st, st
    pv = cmd(owner, f"预览 {video} | 示例标题 | 唱歌,整活")["text"]
    assert "dry-run" in pv and "B站" in pv and "抖音" in pv, pv
    # 文案适配截断
    pkg = make_package(video, "", "长" * 100, "简介", ["a"] * 20)
    assert len(pkg["platforms"]["bilibili"]["title"]) == 80
    assert len(pkg["platforms"]["bilibili"]["tags"]) == 10
    assert len(pkg["platforms"]["xiaohongshu"]["title"]) == 20
    # biliup 参数拼装(不执行)
    argv = bilibili_argv(make_package(video, "", "示例标题", "", ["唱歌"]))
    assert "upload" in argv and "--title" in argv and upath("owner", "bilibili_cookies.json") in argv, argv
    # 未开启不投 + 风险说明
    r = cmd(owner, f"B站 {video} | 示例标题")["text"]
    assert "未开启" in r and "风险" in r, r
    r = cmd(owner, f"抖音 {video} | 示例标题")["text"]
    assert "未开启" in r and "封号" in r, r
    # 开关
    r = cmd(owner, "开关 抖音 开")["text"]
    assert "已开" in r and "风险高" in r, r
    # 开了抖音仍是骨架明说未接通
    r = cmd(owner, f"抖音 {video} | 示例标题")["text"]
    assert "骨架" in r and "没接通" in r, r
    cmd(owner, "开关 抖音 关")
    # 防重投
    records = {"items": [{"hash": file_hash(video), "platform": "bilibili",
                          "status": "ok", "title": "x"}]}
    assert already_published(records, file_hash(video), "bilibili")
    # 配置文件 0600(预置假 biliup+登录态, 开关不联网不扫码)
    os.makedirs(BIN_DIR, exist_ok=True)
    with open(LOCAL_BILIUP, "w") as f:
        f.write("#!/bin/sh\necho biliup-fake\n")
    os.chmod(LOCAL_BILIUP, 0o755)
    os.makedirs(user_dir(okey), exist_ok=True)
    with open(upath(okey, "bilibili_cookies.json"), "w") as f:
        f.write("{}")
    r = cmd(owner, "开关 B站 开")["text"]
    assert "已装" in r and "已登录" in r, r
    os.remove(LOCAL_BILIUP); os.remove(upath(okey, "bilibili_cookies.json"))
    assert oct(os.stat(upath(okey, "config.json")).st_mode)[-3:] == "600"
    # B站一条龙: mock下载(镜像逐个试) + 已登录跳过 + 二维码超时
    import io
    fake = os.path.join(tmp, "biliup")
    with open(fake, "w") as f:
        f.write("#!/bin/sh\necho biliup-fake\n#")
        import base64 as _b64
        f.write(_b64.b64encode(os.urandom(1200000)).decode())
    os.chmod(fake, 0o755)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tf:
        tf.add(fake, arcname="biliupR-v0.0.0/biliup")
    rel = json.dumps({"tag_name": "v0.0.0", "assets": [
        {"name": f"biliupR-v0.0.0-{_arch()}-linux.tar.xz"}]}).encode()
    calls = []
    def mock_fetch(url):
        calls.append(url)
        if url.startswith(MIRRORS[1]) or url.startswith("https://api.github"):
            if "api.github" in url and not url.startswith(MIRRORS[1]):
                raise OSError("direct down")
            return rel if "api.github" in url else buf.getvalue()
        raise OSError("down")
    r = install_biliup(fetch=mock_fetch)
    assert r["ok"] and os.access(LOCAL_BILIUP, os.X_OK), r
    assert any(c.startswith(MIRRORS[1]) for c in calls), calls  # 直连失败换镜像
    assert install_biliup(fetch=mock_fetch)["text"] == "biliup 已装。"
    os.makedirs(user_dir(okey), exist_ok=True)
    with open(upath(okey, "bilibili_cookies.json"), "w") as f:
        f.write("{}")
    assert "已登录" in start_bili_login(okey)["text"]  # 已登录跳过扫码
    os.remove(upath(okey, "bilibili_cookies.json"))
    with open(_login_paths(okey)[1], "w") as f:
        f.write("登录超时(5分钟没扫), 重新发 /投稿 开关 B站 开 再试")
    # 超时提示进状态页
    assert "登录超时" in status_text(okey, True)
    # ---- 分人/开放开关 ----
    alice = {"group_kind": "c2c", "uid": "aliceuid", "platform": "qq"}
    bob = {"group_kind": "c2c", "uid": "bobuid", "platform": "tg"}
    akey, bkey = user_key(alice), user_key(bob)
    assert akey != bkey and akey != okey
    # 默认关: 他人私信不露, 群里不露
    assert cmd(alice, "状态")["text"] == ""
    assert cmd({"group_kind": "group", "uid": "aliceuid"}, "状态")["text"] == ""
    # 主人开放: 新写法 /投稿 开
    r = cmd(owner, "开")["text"]; assert "开放给所有人" in r, r
    assert load_global()["open"]
    # 开放后群里全流程: 未确认风险先弹风险, 确认后群里出本人状态页
    galice0 = {"group_kind": "group", "uid": "aliceuid", "platform": "qq",
               "raw_id": "aliceopenid123"}
    r = cmd(galice0, "")["text"]
    assert "风险提示" in r, r
    r = cmd({"group_kind": "group", "uid": "aliceuid"}, "开关 B站 开")["text"]
    assert "风险提示" in r, r
    # 首次风险确认流程
    r = cmd(alice, "状态")["text"]; assert "风险提示" in r and "确认风险" in r, r
    r = cmd(alice, f"B站 {video} | x")["text"]; assert "风险提示" in r, r
    r = cmd(alice, "确认风险")["text"]; assert "已启用" in r, r
    r = cmd(alice, "状态")["text"]; assert "多平台投稿" in r and "今日已投" in r, r
    # 群里状态页只显示本人, 不露主人专属行; 预览/记录群里可用
    r = cmd(galice0, "")["text"]
    assert "多平台投稿" in r and "开放给所有人" not in r and "/投稿 上限" not in r, r
    assert "dry-run" in cmd(galice0, f"预览 {video} | 示例标题")["text"]
    assert "投稿记录" in cmd(galice0, "记录")["text"]
    assert "未开启" in cmd(galice0, f"抖音 {video} | 示例标题")["text"]  # 群里投稿流程通到平台门
    _c = load_config(akey); _c.pop("fail_until", None); _c.pop("last_publish_ts", None); _save(upath(akey, "config.json"), _c)
    # 主人专属群里不露不生效(主人本人也一样)
    gowner = {"group_kind": "group", "uid": "owneruid", "is_owner": True}
    for a in ("关", "上限 9", "汇总", "封禁 xxxxxxxx"):
        assert cmd(gowner, a)["text"] == "", a
    assert load_global()["open"] and load_global()["daily_limit"] == 3
    r = cmd(gowner, "状态")["text"]
    assert "多平台投稿" in r and "开放给所有人" not in r, r
    # 图片菜单标题区只放短标题, 副信息在正文首行(防右边缘裁切)
    assert r.splitlines()[0] == "【多平台投稿】", r.splitlines()[0]
    assert "默认全关" in r.splitlines()[1], r.splitlines()[1]
    # 分人隔离: alice 开抖音不影响 bob/owner; alice 登录态不串 bob
    cmd(alice, "开关 抖音 开")
    assert load_config(akey)["enabled"]["douyin"]
    assert not load_config(bkey)["enabled"]["douyin"]
    assert not load_config(okey)["enabled"]["douyin"]
    os.makedirs(user_dir(akey), exist_ok=True)
    with open(upath(akey, "bilibili_cookies.json"), "w") as f:
        f.write("{}")
    assert "已登录" in status_text(akey) and "未登录" in status_text(bkey)
    # 每日上限: 塞满 alice 今日记录
    recs = {"items": [{"hash": "h%d" % i, "platform": "bilibili", "status": "ok",
                       "title": "t", "ts": int(time.time())} for i in range(3)]}
    _save(upath(akey, "records.json"), recs)
    r = cmd(alice, f"B站 {video} | 示例标题")["text"]
    assert "上限" in r, r
    # 主人调上限/汇总/封禁解封
    assert "上限已设为 5" in cmd(owner, "上限 5")["text"]
    r = cmd(owner, "记录")["text"]
    assert akey[:8] in r and "cookie" not in r.lower(), r
    assert "已封禁" in cmd(owner, f"封禁 {akey[:8]}")["text"]
    assert "封禁" in cmd(alice, "状态")["text"]
    assert "已解封" in cmd(owner, f"解封 {akey[:8]}")["text"]
    assert "多平台投稿" in cmd(alice, "状态")["text"]
    # 主人旧平铺迁移
    with open(CONFIG_PATH, "w") as f:
        f.write("{}")
    migrate_owner("migkey")
    assert os.path.exists(upath("migkey", "config.json"))
    assert not os.path.exists(CONFIG_PATH)
    # 非主人发 /投稿 开 不生效(落状态页, 开放状态不变)
    cmd(owner, "关"); assert not load_global()["open"]
    other = {"group_kind": "c2c", "uid": "otheruid", "platform": "qq"}
    assert cmd(other, "开")["text"] == ""  # 没开放时非主人不露
    assert not load_global()["open"]
    # 旧写法 /投稿 开放 开 已删: 不生效(落状态页)
    cmd(owner, "开放 开"); assert not load_global()["open"]
    cmd(owner, "开"); assert load_global()["open"]
    # 关闭开放恢复只有主人
    cmd(owner, "关")
    assert cmd(alice, "状态")["text"] == ""
    # ---- Pixiv + 生图记录联动 ----
    import image_records
    image_records.DATA_DIR = os.path.join(tmp, "image_records")
    img = os.path.join(tmp, "pic.png")
    with open(img, "wb") as f:
        f.write(b"fake-png")
    img2 = os.path.join(tmp, "pic2.png")
    with open(img2, "wb") as f:
        f.write(b"fake-png2")
    image_records.register("owneruid", "qq", "戴墨镜的猫", img, "私信")
    image_records.register("owneruid", "qq", "夜市霓虹少女", img2, "群")
    # Pixiv 字段拼装(mock不真投) + AI标签自动带
    pay = pixiv_payload(make_package(img2, "", "示例标题", "说明", ["原创"]))
    assert "AI生成" in pay["tags"] and pay["ai_type"] == 2, pay
    assert "pixiv" in PLATFORMS and not load_config(okey)["enabled"]["pixiv"]
    r = cmd(owner, "开关 Pixiv 开")["text"]
    assert "风险中" in r and "pixiv_cookies.json" in r, r
    # 不带文件默认最后一张 + 没标题先预览确认
    r = cmd(owner, f"Pixiv")["text"]
    assert "dry-run" in r and "夜市霓虹少女" in r and "/投稿 确认" in r, r
    # 确认后真投路径: 没 cookie 明说填法(mock到此, 不联网)
    r = cmd(owner, "确认")["text"]
    assert "没投成" in r and "PHPSESSID" in r, r
    # 记录N 指定第2张带标题直投(没cookie明说, 且认的是第2张)
    r = cmd(owner, f"Pixiv 记录2 | 我的标题 | 原创")["text"]
    assert "生图记录第2个" in r and "没投成" in r, r
    # 最近带标题
    r = cmd(owner, f"Pixiv 最近 | 标题2")["text"]
    assert "生图记录第1个" in r, r
    # ---- 统一产出记录: 视频/音频默认最近 ----
    import output_records
    output_records.DATA_DIR = os.path.join(tmp, "output_records")
    output_records.SING_ARCHIVE_DIR = os.path.join(tmp, "sing_archive")
    os.makedirs(output_records.SING_ARCHIVE_DIR, exist_ok=True)
    vid = os.path.join(tmp, "comic.mp4"); open(vid, "wb").write(b"v")
    vid2 = os.path.join(tmp, "pv.mp4"); open(vid2, "wb").write(b"v2")
    aud = os.path.join(tmp, "song.mp3"); open(aud, "wb").write(b"a")
    assert output_records.register("owneruid", "qq", "动态漫", vid, "雨天借伞")["ok"]
    assert output_records.register("owneruid", "qq", "PV", vid2, "某首歌PV")["ok"]
    assert output_records.register("owneruid", "qq", "编曲", aud, "现编一首")["ok"]
    # B站默认最近视频=PV(谁最新投谁), 没标题预览确认
    r = cmd(owner, "B站")["text"]
    assert "dry-run" in r and "某首歌PV" in r, r
    cmd(owner, "确认")  # B站未开/未登录明说, 不真投
    # 类型指定取最近动态漫
    r = cmd(owner, "B站 动态漫 | 借伞标题")["text"]
    assert "动态漫记录第1个" in r, r
    # 记录N 视频第2个=动态漫
    r = cmd(owner, "B站 记录2 | 标题")["text"]
    assert "动态漫记录第2个" in r, r
    # 5sing 默认最近音频 + 开关提示 cookie + 没 cookie 明说
    assert "5sing" in PLATFORMS and PLATFORMS["5sing"]["media"] == "audio"
    r = cmd(owner, "开关 5sing 开")["text"]
    assert "风险中" in r and "5sing_cookies.json" in r, r
    r = cmd(owner, "5sing")["text"]
    assert "dry-run" in r and "现编一首" in r, r
    r = cmd(owner, "确认")["text"]
    assert "没投成" in r and "5sing_cookies.json" in r, r
    pkg5 = make_package(aud, "", "歌名", "", ["原创"])
    assert "AI合成" in pkg5["platforms"]["5sing"]["tags"]
    # 汽水/网易云/QQ音乐人骨架: 默认关风险高, 开了明说未接通
    for plat in ("汽水音乐", "网易云音乐人", "QQ音乐人"):
        r = cmd(owner, f"开关 {plat} 开")["text"]
        assert "风险高" in r and "骨架" in r and "入驻" in r, (plat, r)
        r = cmd(owner, f"{plat} | 歌名")["text"]
        assert "骨架" in r and "不假装" in r, (plat, r)
        cmd(owner, f"开关 {plat} 关")
    # B站音频参数: 取最近音频, 适配器骨架明说(先开B站开关)
    cmd(owner, "开关 B站 开")
    r = cmd(owner, "B站 音频 | 音频标题")["text"]
    assert "音频" in r and "骨架" in r and "不假装" in r, r
    cmd(owner, "开关 B站 关")
    # 图+视频混投默认最近明说分开
    r = cmd(owner, "Pixiv,B站")["text"]
    assert "分开投" in r, r
    # 没产出明说(alice 无视频)
    cmd(owner, "开"); cmd(alice, "确认风险")
    r = cmd(alice, "B站")["text"]
    assert "还没有视频产出" in r, r
    cmd(owner, "关")
    # 按人隔离: alice 没记录默认投不了
    cmd(owner, "开")
    cmd(alice, "确认风险")
    r = cmd(alice, f"Pixiv")["text"]
    assert "还没有图产出" in r, r
    cmd(owner, "关")
    # 旧「发」写法不保留: 落状态页不投稿
    r = cmd(owner, "发 Pixiv")["text"]
    assert "多平台投稿" in r and "dry-run" not in r, r
    # 群菜单三处可见性(2026-12-28): 开放后群 ctx 的创作分类页/
    # 处理工具子菜单/菜单搜投稿都含 /投稿 且搜索精确匹配排第一;
    # 关闭后三处都消失。catalog 本地与公开仓两种布局都认。
    try:
        import batch1_foundation as _f
        _here = os.path.dirname(os.path.abspath(__file__))
        _cat_path = next((q for q in (
            os.path.join(_here, "data", "batch1", "menu_catalog.json"),
            os.path.join(_here, "..", "data", "batch1", "menu_catalog.json"),
        ) if os.path.exists(q)), None)
        if _cat_path:
            with open(_cat_path, encoding="utf-8") as _fh:
                _catalog = json.load(_fh)
            _gctx = {"group_kind": "acg", "platform": "qq", "is_owner": False}
            _orig_open = _f._publish_open
            try:
                _f._publish_open = lambda ctx=None: True
                assert "/投稿" in _f.menu_category(_gctx, _catalog, "创作")
                assert "/投稿" in _f.menu_subcategory(
                    _gctx, _catalog, "创作", "处理工具")
                _sea = _f.menu_search(_gctx, _catalog, "投稿")
                assert _sea.index("🚀 /投稿") < _sea.index("/投稿箱"), _sea
                _f._publish_open = lambda ctx=None: False
                assert "/投稿" not in _f.menu_category(_gctx, _catalog, "创作")
                assert "/投稿" not in _f.menu_subcategory(
                    _gctx, _catalog, "创作", "处理工具")
                assert "🚀 /投稿" not in _f.menu_search(_gctx, _catalog, "投稿")
            finally:
                _f._publish_open = _orig_open
    except ImportError:
        pass
    # ---- 扫码防别人扫: 待确认绑定 ----
    cmd(owner, "开")  # 前面关过开放, 重开供 alice/bob 用
    # alice 扫码成功(mock 登录态+待确认), 确认前不可投
    os.makedirs(user_dir(akey), exist_ok=True)
    with open(upath(akey, "bilibili_cookies.json"), "w") as f:
        json.dump({"token_info": {"uname": "示例昵称"}}, f)
    _save(_pending_bind_path(akey),
          {"created": time.time(), "expires": time.time() + BIND_CONFIRM_TTL,
           "nickname": _extract_nickname(akey)})
    cmd(alice, "开关 B站 开")  # 已装biliup+待确认: 回确认提示不重扫
    r = status_text(akey)
    assert "示例昵称" in r and "确认绑定" in r and "待确认" in r, r
    r = publish_bilibili(make_package(video, "", "示例标题", "", []), key=akey)
    assert not r["ok"] and "待确认" in r["text"], r
    # 别人确认不生效: bob 发确认绑定不动 alice
    cmd(bob, "确认风险")
    r = cmd(bob, "确认绑定")["text"]
    assert "没有待确认" in r, r
    assert _pending_bind(akey), "bob 确认不应动 alice 待确认"
    # 当事人取消: 立即清登录态
    r = cmd(alice, "取消绑定")["text"]
    assert "已取消" in r and not os.path.exists(upath(akey, "bilibili_cookies.json")), r
    # 重新扫后确认生效: 待确认消失, 不再拦投稿(走到 biliup 报错也算过门)
    with open(upath(akey, "bilibili_cookies.json"), "w") as f:
        json.dump({"uname": "示例昵称"}, f)
    _save(_pending_bind_path(akey),
          {"created": time.time(), "expires": time.time() + BIND_CONFIRM_TTL,
           "nickname": "示例昵称"})
    r = cmd(alice, "确认绑定")["text"]
    assert "已确认绑定生效" in r and not _pending_bind(akey), r
    # 超时清态
    _save(_pending_bind_path(akey),
          {"created": time.time() - 700, "expires": time.time() - 100,
           "nickname": "示例昵称"})
    assert _pending_bind(akey) is None
    assert not os.path.exists(upath(akey, "bilibili_cookies.json")), "超时应清登录态"
    # 群里 @ 提醒确认(不露昵称) + 群里确认绑定只认本人
    with open(upath(akey, "bilibili_cookies.json"), "w") as f:
        json.dump({"uname": "示例昵称"}, f)
    _save(_pending_bind_path(akey),
          {"created": time.time(), "expires": time.time() + BIND_CONFIRM_TTL,
           "nickname": "示例昵称"})
    galice = {"group_kind": "group", "uid": "aliceuid", "platform": "qq",
              "raw_id": "aliceopenid123"}
    r = cmd(galice, "状态")["text"]
    assert "<@aliceopenid123>" in r and "确认绑定" in r and "示例昵称" not in r, r
    gbob = {"group_kind": "group", "uid": "bobuid", "platform": "qq",
            "raw_id": "bobopenid123"}
    r = cmd(gbob, "确认绑定")["text"]
    assert "没有待确认" in r and _pending_bind(akey), r
    r = cmd(galice, "确认绑定")["text"]
    assert "已确认生效" in r and "示例昵称" not in r and not _pending_bind(akey), r
    # 二维码投递: 私信通走私信文案, 私信不通发群带说明
    _orig_bin = globals()["biliup_bin"]
    globals()["biliup_bin"] = lambda: "/bin/true"
    _orig_popen = subprocess.Popen
    def _fake_popen(*a, **k):
        os.makedirs(user_dir(akey), exist_ok=True)
        with open(_login_paths(akey)[0], "w") as f:
            f.write("QRCODE-" + "x" * 80)
        class _P: pass
        return _P()
    subprocess.Popen = _fake_popen
    try:
        for pth in (upath(akey, "bilibili_cookies.json"), _login_paths(akey)[1]):
            if os.path.exists(pth):
                os.remove(pth)
        r = start_bili_login(akey, wait_qr=2)["text"]
        assert "扫这个码登录" in r and "发群里" not in r, r
        r = start_bili_login(akey, wait_qr=2, channel="group",
                             who="<@aliceopenid123>")["text"]
        assert "私信不通才发群里" in r and "别人扫了确认对不上会清除" in r, r
        # 群里发开关B站开: 二维码直接回群里(私信不通路径)
        r = cmd(galice, "开关 B站 开")["text"]
        assert "私信不通才发群里" in r and "QRCODE-" in r, r
    finally:
        subprocess.Popen = _orig_popen
        globals()["biliup_bin"] = _orig_bin
    # 别人扫了对不上: 当事人取消绑定清登录态
    with open(upath(akey, "bilibili_cookies.json"), "w") as f:
        json.dump({"uname": "别人昵称"}, f)
    _save(_pending_bind_path(akey),
          {"created": time.time(), "expires": time.time() + BIND_CONFIRM_TTL,
           "nickname": "别人昵称"})
    r = cmd(galice, "取消绑定")["text"]
    assert "已取消" in r and not os.path.exists(upath(akey, "bilibili_cookies.json")), r
    # 私信发码直接绑定不追问; 群里发码才待确认(helper 层)
    _orig_bin2 = globals()["biliup_bin"]
    globals()["biliup_bin"] = lambda: "/bin/true"
    _orig_run = subprocess.run
    def _fake_run(argv, **k):
        with open(upath(akey, "bilibili_cookies.json"), "w") as f:
            json.dump({"uname": "示例昵称"}, f)
        class _R: returncode = 0
        return _R()
    subprocess.run = _fake_run
    try:
        _bili_login_helper(akey, "private")
        assert not _pending_bind(akey), "私信发码不应待确认"
        assert "已绑定生效" in open(_login_paths(akey)[1]).read()
        _bili_login_helper(akey, "group")
        assert _pending_bind(akey), "群里发码应待确认"
        cmd(galice, "取消绑定")
    finally:
        subprocess.run = _orig_run
        globals()["biliup_bin"] = _orig_bin2
    # ---- 分群开关: 全局总闸 + 单独关某群 ----
    cmd(owner, "开")
    gq = {"group_kind": "group", "uid": "aliceuid", "platform": "qq",
          "group_key": "gkey-meng", "group_name": "示例萌群",
          "raw_id": "aliceopenid123"}
    gq2 = {**gq, "group_key": "gkey-chen", "group_name": "示例萌群分群"}
    assert "多平台投稿" in cmd(gq, "状态")["text"]  # 见过记群名
    assert "多平台投稿" in cmd(gq2, "状态")["text"]
    r = cmd(owner, "群开关")["text"]
    assert "示例萌群" in r and "跟随全局" in r, r
    # 消歧: 片段撞两个群列候选不生效
    r = cmd(owner, "群开关 示例萌群 关")["text"]
    assert "单独关" in r, r  # 全名精确命中优先
    assert cmd(gq, "状态")["text"] == ""  # 分群关不露
    assert "多平台投稿" in cmd(gq2, "状态")["text"]  # 别群不受影响
    assert "多平台投稿" in cmd(alice, "状态")["text"]  # 私信照用
    r = cmd(owner, "群开关 萌群 关")["text"]
    assert "撞了" in r and "示例萌群分群" in r, r
    r = cmd(owner, "群开关 不存在的群 关")["text"]
    assert "没找到" in r, r
    # 群里发群开关不露不生效; 非主人私信不生效
    assert cmd({**gq2, "is_owner": True}, "群开关 示例萌群 开")["text"] == ""
    assert cmd(gq, "状态")["text"] == ""
    # 全局关全不露, 分群设置保留; 重开总闸分群关仍关
    cmd(owner, "关")
    assert cmd(gq2, "状态")["text"] == ""
    assert load_global()["group_off"], "全局关分群设置应保留"
    r = cmd(owner, "开")["text"]
    assert "分群单独关" in r, r
    assert cmd(gq, "状态")["text"] == "" and "多平台投稿" in cmd(gq2, "状态")["text"]
    # 开回来恢复
    r = cmd(owner, "群开关 示例萌群 开")["text"]
    assert "跟随全局" in r and "多平台投稿" in cmd(gq, "状态")["text"], r
    # 菜单显隐按分群: foundation _publish_open(ctx) 真读 global.json
    try:
        import batch1_foundation as _f2
        # foundation 按 BASE_DIR/data/publish/global.json 读, 自测 tmp 不在那:
        # 直接验 publish_group_on 逻辑 + 菜单函数签名接受 ctx
        assert publish_group_on(gq)
        cmd(owner, "群开关 示例萌群 关")
        assert not publish_group_on(gq) and publish_group_on(gq2)
        assert publish_group_on(alice)  # 私信恒可用
        cmd(owner, "群开关 示例萌群 开")
    except ImportError:
        pass

    # ---- Pixiv/5sing cookie 邮件登记 ----
    r = cmd(alice, "绑定码")["text"]
    assert "投稿登记" in r and "PHPSESSID" in r, r
    _code = re.search(r"绑定码 ([A-Z0-9]{6})", r).group(1)
    # 绑定码错不落
    ok, note, _ = register_from_mail("投稿登记", "绑定码 ZZZZZZ\nPixiv: PHPSESSID=fake1", "a@example.com")
    assert not ok and not os.path.exists(upath(akey, "pixiv_cookies.json")), note
    # 一封多平台落文件 0600
    ok, note, ident = register_from_mail(
        "投稿登记",
        f"绑定码 {_code}\nPixiv: PHPSESSID=fake-sess\n5sing: a=1; b=2",
        "a@example.com")
    assert ok and "Pixiv" in note and "5sing" in note and "fake" not in note, note
    assert _pixiv_cookie(akey) == "fake-sess" and _5sing_cookie(akey) == {"a": "1", "b": "2"}
    assert oct(os.stat(upath(akey, "pixiv_cookies.json")).st_mode)[-3:] == "600"
    assert oct(os.stat(upath(akey, "5sing_cookies.json")).st_mode)[-3:] == "600"
    assert not _pixiv_cookie(bkey)  # 不串人
    # 码用过作废
    ok, note, _ = register_from_mail("投稿登记", f"绑定码 {_code}\nPHPSESSID=fake2", "a@example.com")
    assert not ok and "已用过" in note, note
    # 群里发 cookie 不认
    r = cmd(galice0, "PHPSESSID=fake3")["text"]
    assert "不要发聊天" in r and "投稿登记" in r, r
    assert "邮件登记" in status_text(akey)
    print("publish selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--ctx", default="{}")
    ap.add_argument("--arg", default="")
    a = ap.parse_args()
    if a.cmd == "bili-login":
        _bili_login_helper(sys.argv[2] if len(sys.argv) > 2 else "owner",
                           sys.argv[3] if len(sys.argv) > 3 else "private")
        return
    if a.cmd == "selftest":
        selftest()
        return
    ctx = json.loads(a.ctx or "{}")
    if a.cmd == "cmd":
        print(json.dumps(cmd(ctx, a.arg), ensure_ascii=False))
        return
    print(json.dumps({"ok": False, "error": f"unknown cmd {a.cmd}"},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
