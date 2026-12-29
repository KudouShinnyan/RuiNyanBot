#!/usr/bin/env python3
"""本地多平台批量投稿 (2026-12-28): 创作产出(唱歌PV/动态漫等)一键投多平台。

能走接口的走本地接口; 没官方接口/签名复刻不了的平台走浏览器
自动化(创作者中心网页流程)并标高风险。全部平台默认关、空配置, 抄作业拉下来不会自己动;
默认只有主人私信能用(默认关)。开关口径: 私信 /投稿 开|关=全局开放(主人,
不占专属菜单); 群里 /投稿 开|关|默认=管本群(主人/管理员, 群友不生效:
开=本群开, 关=本群关, 默认=恢复跟随全局), 群里不管全局。私信
/投稿 群开关 继续留着: 看各群状态、按群名 开|关|默认。开放后每人独立
配置/登录态/记录, 首次确认风险; 群里全流程可用, 状态只显示本人。

平台分档:
  B站   接口(biliup 社区工具, 扫码登录 cookie 本地存) 风险低-中:
        非官方接口, 平台改版可能失效, 异常投稿频率可能触发风控。
  抖音/快手 浏览器自动化 风险高 主人专属(机子浏览器登录/切账号麻烦/消耗大, 不开放群里群友, 纯本地跑不了): 创作者中心接口带 a_bogus/uifid
        设备指纹签名, 纯 cookie 直连过不去, 走 Playwright 浏览器自动化
        (注入本人 cookie 打开创作者中心上传页: 传视频/填标题话题/
        勾 AI 声明/点发布), 默认关; 首次开启自动装 Playwright+Chromium
        到本地私有目录。页面改版/风控验证会失败大白话, 不假装成功。
  小红书 创作者中心 ajax+cookie(实验) 风险高: 创作者接口 AES 签名
        (a1 派生)可本地算, 已按 permit->上传->建笔记接上, 字段未经
        真机验证, 失败大白话不假装; 签名风控强, 默认关。
  YouTube 官方 Data API(OAuth) 风险低: videos.insert 断点续传已接通,
        需自备 Google Cloud 项目与 OAuth 凭证(refresh_token 本地存),
        有每日配额, 默认关。
  Pixiv 网页 ajax 接口+登录 cookie 本地存 风险中: 非官方接口可能改版、
        频控严; AI 图自动带「AI生成」标签并标 AI 投稿(规约要求)。
        cookie 走邮件登记巡查(复用自动兑换扫信机制, 主题「投稿登记」,
        /投稿 绑定码 生成一次性码防绑错; 一封可带 Pixiv+5sing), 也可
        自己填本地文件; cookie 不经聊天传, 群里发不认。
投稿不带文件参数按平台类型默认投最近产出: Pixiv/小红书图文->最近图
(生图记录最后一张), B站/抖音/快手/YouTube->最近视频(动态漫/PV/MV/
生视频谁最新投谁), 音乐平台->最近音频(唱歌存档复用+编曲登记);
记录N 指定该类型第N个, 类型指定如 /投稿 B站 动态漫; B站/抖音等视频平台默认视频, /投稿 B站 音频 取最近音频(B站音频投稿未接通明说), 路径写法保留。
产出登记见 output_records.py / image_records.py。
  5sing 网页接口+登录 cookie 本地存 风险中: 非官方接口可能改版;
        AI 演唱自动标注 AI 合成口径。默认关。
  汽水音乐/网易云音乐人/QQ音乐人 浏览器自动化 风险高 主人私信专属(同上): 要先入驻
        实名认证, 走浏览器自动化打开音乐人后台传音频/填歌名文案/
        AI 标注/推进到签约页; 专辑/版权证明材料与签约短信验证码
        需本人配合(收码/补材料), 到那一步明说停在哪, 不假装成功。
        默认关。
  通用基座(2026-12-28): cookie 平台共用分人隔离登录文件+邮件登记
        (主题「投稿登记」一封多平台)+multipart/表单拼装+AI 标注+
        失败大白话, 各平台只写自己的接口差异。

凭证只存本地私有目录 data/publish/(0600)不入仓, 按账号哈希分人隔离:
  global.json            开放开关/每日上限/封禁名单(默认关/3条/空)
  users/<hash>/config.json            本人平台开关与默认参数(空=全关)
  users/<hash>/bilibili_cookies.json  本人 biliup 登录态(各扫各的码)
  users/<hash>/youtube_oauth.json     本人 YouTube OAuth 凭证(占位)
  users/<hash>/<平台>_cookies.json    本人各 cookie 平台登录态(邮件登记/自己填本地)
  users/<hash>/youtube_oauth.json     本人 YouTube OAuth 凭证(client/refresh_token)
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
    g.setdefault("group_off", {})    # 分群单独关: {"platform:group_key": 群名}
    g.setdefault("group_on", {})     # 分群单独开(覆盖全局关)
    g.setdefault("group_names", {})  # 见过的群名(私信按群名消歧用)
    return g


def save_global(g):
    _save(GLOBAL_PATH, g)


# ---------------- 分群开关(单独开/关, 没记录=跟随全局) ----

def _group_id(platform, group_key):
    return f"{platform or 'qq'}:{group_key}"


def publish_group_on(ctx, g=None):
    """本群投稿是否可用: 单独开>单独关>跟随全局。私信恒 True。"""
    if not ctx or ctx.get("group_kind") in (None, "c2c"):
        return True
    g = g if g is not None else load_global()
    if not ctx.get("group_key"):
        return bool(g.get("open"))
    gid = _group_id(ctx.get("platform"), ctx.get("group_key"))
    if gid in (g.get("group_on") or {}):
        return True
    if gid in (g.get("group_off") or {}):
        return False
    return bool(g.get("open"))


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
    for gid, name in (g.get("group_on") or {}).items():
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
    off = g.get("group_off") or {}; on = g.get("group_on") or {}
    lines = ["【投稿分群开关】",
             f"全局开放: {'开' if g['open'] else '关'}; 群里 /投稿 开|关|默认 管本群"
             "(开=本群开, 关=本群关, 默认=跟随全局), 私信不受分群影响。",
             "改: 群里发 /投稿 开|关|默认; 或私信 /投稿 群开关 群名 开|关|默认"]
    if known:
        for gid, name in sorted(known.items(), key=lambda kv: kv[1] or kv[0]):
            plat = gid.split(":", 1)[0]
            _st = "开(本群单独开)" if gid in on else "关(本群单独关)" if gid in off else "默认(跟随全局)"
            lines.append(f"- [{plat}] {name or '(没存群名)'}: {_st}")
    lines.append("(没列出的群在群里发一次 /投稿 就登记群名了)")
    return "\n".join(lines)


def handle_group_switch(g, rest):
    """主人私信 /投稿 群开关 [群名 开|关|默认]: 看各群/按群名改, 保留不删。"""
    rest = (rest or "").strip()
    if not rest:
        return group_switch_text(g)
    m = re.match(r"(.+?)\s*(开|关|默认|on|off|default)$", rest, re.I)
    if not m:
        return "格式: /投稿 群开关 群名 开|关|默认; 不带参数看各群状态。"
    query = m.group(1).strip(); _v = m.group(2).lower()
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
    off = g.setdefault("group_off", {}); onm = g.setdefault("group_on", {})
    off.pop(gid, None); onm.pop(gid, None)
    if _v in ("开", "on"):
        onm[gid] = name; _st = "开(本群单独开)"
    elif _v in ("关", "off"):
        off[gid] = name; _st = "关(本群单独关, 私信不受影响)"
    else:
        _st = f"默认(跟随全局, 当前全局{'开' if g['open'] else '关'})"
    save_global(g)
    return f"「{name}」投稿已{_st}。"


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
        "method": "浏览器自动化(创作者中心网页)",
        "risk": "高",
        "risk_note": "官方上传需企业资质; 创作者中心接口带 a_bogus/uifid "
                     "设备指纹签名, 纯 cookie 直连过不去, 走浏览器自动化"
                     "打开创作者中心上传(页面 JS 自己生成签名), 有风控/"
                     "限流/封号风险, 页面改版可能失效。默认关。",
        "cookie_file": "douyin_cookies.json",
        "manual_step": "cookie 过期/弹短信或滑块验证时需本人重新登记 cookie 或手动过验证。",
        "default_on": False,
    },
    "kuaishou": {
        "media": "video",
        "name": "快手", "aliases": ["快手", "kuaishou"],
        "method": "浏览器自动化(创作者中心网页)",
        "risk": "高",
        "risk_note": "官方上传需企业资质; 创作者中心接口带签名与设备校验, "
                     "纯 cookie 直连不稳, 走浏览器自动化打开创作者中心"
                     "上传, 有风控/限流/封号风险, 页面改版可能失效。默认关。",
        "cookie_file": "kuaishou_cookies.json",
        "manual_step": "cookie 过期/弹短信或滑块验证时需本人重新登记 cookie 或手动过验证。",
        "default_on": False,
    },
    "xiaohongshu": {
        "media": "image",
        "name": "小红书", "aliases": ["小红书", "xiaohongshu", "xhs"],
        "method": "接口(创作者中心 ajax+cookie, 实验)",
        "risk": "高",
        "risk_note": "无公开投稿接口, 创作者接口 AES 签名本地算(a1 派生), "
                     "字段未经真机验证, 签名风控强封号风险最高; AI 图自动"
                     "标注。默认关, 开了也先确认能接受风险。",
        "cookie_file": "xiaohongshu_cookies.json",
        "default_on": False,
    },
    "pixiv": {
        "media": "image",
        "name": "Pixiv", "aliases": ["pixiv", "p站", "ピクシブ"],
        "method": "接口(网页 ajax+登录cookie)",
        "risk": "中",
        "risk_note": "非官方接口, 平台改版可能失效, 频控严别刷投; "
                     "AI 图自动带 AI生成 标签并标 AI 投稿。默认关。",
        "cookie_file": "pixiv_cookies.json",
        "default_on": False,
    },
    "youtube": {
        "media": "video",
        "name": "YouTube", "aliases": ["youtube", "油管", "yt"],
        "method": "官方 Data API(OAuth)",
        "risk": "低",
        "risk_note": "官方接口 videos.insert 断点续传, 需自备 Google Cloud "
                     "项目与 OAuth 凭证, 有每日上传配额; AI 内容自动标"
                     "合成媒体。默认关。",
        "default_on": False,
    },
    "niconico": {
        "media": "video",
        "name": "niconico",
        "aliases": ["niconico", "nicovideo", "ニコニコ", "ニコニコ動画", "n站"],
        "method": "接口(网页投稿 ajax+cookie, 实验)",
        "risk": "中-高",
        "risk_note": "官方投稿 API 不公开, 走网页投稿内部接口+登录 cookie"
                     "(user_session), 字段未经真机验证、接口已更新过可能"
                     "失效; 规约对账号信息共享严格, cookie 只存自己本地"
                     "别给别人; AI 内容自动带 AI生成 标签与说明标注。默认关。",
        "cookie_file": "niconico_cookies.json",
        "default_on": False,
    },
    "5sing": {
        "media": "audio",
        "name": "5sing", "aliases": ["5sing", "五sing", "中国原创音乐基地"],
        "method": "接口(网页+登录cookie)",
        "risk": "中",
        "risk_note": "非官方网页接口, 平台改版可能失效, 频控别刷投; "
                     "AI 演唱自动标注 AI 合成。默认关。",
        "cookie_file": "5sing_cookies.json",
        "default_on": False,
    },
    "qishui": {
        "media": "audio",
        "name": "汽水音乐", "aliases": ["汽水音乐", "汽水", "qishui"],
        "method": "浏览器自动化(音乐人后台网页)",
        "risk": "高",
        "risk_note": "要先入驻抖音音乐开放平台音乐人并实名认证; 浏览器"
                     "自动化传音频/填歌名文案/AI 标注推进到签约页, 专辑/"
                     "版权证明与签约短信验证码需本人配合, 有风控/封号"
                     "风险。默认关。",
        "cookie_file": "qishui_cookies.json",
        "manual_step": "先入驻实名; 版权证明材料需本人备好, 签约短信验证码需本人收码确认。",
        "default_on": False,
    },
    "netease_musician": {
        "media": "audio",
        "name": "网易云音乐人", "aliases": ["网易云音乐人", "网易云", "netease"],
        "method": "浏览器自动化(音乐人后台网页)",
        "risk": "高",
        "risk_note": "要先入驻网易云音乐人并实名认证; 浏览器自动化传"
                     "音频/填歌名文案/AI 标注推进到签约页, 专辑/词曲信息"
                     "与签约短信验证码需本人配合, 风控严有封号风险。默认关。",
        "cookie_file": "netease_cookies.json",
        "manual_step": "先入驻实名; 词曲/专辑信息需本人核对, 签约短信验证码需本人收码确认。",
        "default_on": False,
    },
    "qq_musician": {
        "media": "audio",
        "name": "QQ音乐人", "aliases": ["qq音乐人", "qq音乐", "qqmusic"],
        "method": "浏览器自动化(音乐人后台网页)",
        "risk": "高",
        "risk_note": "要先入驻QQ音乐人并实名认证; 浏览器自动化传音频/"
                     "填歌名文案/AI 标注推进到签约页, 版权审核材料与签约"
                     "确认需本人配合, 有风控/封号风险。默认关。",
        "cookie_file": "qqmusic_cookies.json",
        "manual_step": "先入驻实名; 版权审核材料需本人备好, 签约确认/验证码需本人完成。",
        "default_on": False,
    },
}
_ALIAS = {a.lower(): k for k, v in PLATFORMS.items() for a in v["aliases"]}
# 浏览器自动化平台主人私信专属(2026-12-28 主人定): 要在机子浏览器
# 直接登录、切账号麻烦、消耗大要智能体盯, 不开放群里/群友私信;
# 接口类平台开放口径不变。群里/群友不露不用, 主人私信才显示可用。
BROWSER_PLATFORMS = ("douyin", "kuaishou", "qishui", "netease_musician",
                     "qq_musician")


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
            "douyin": {"title": (title[:30] + " " + (topics + " #AI生成").strip())[:55],
                       "desc": (desc + "\n内容由AI生成").strip(),
                       "tags": (tags + ["AI生成"])[:10], "ai_declaration": True},
            "kuaishou": {"title": (title[:30] + " " + (topics + " #AI生成").strip())[:55],
                         "desc": (desc + "\n内容由AI生成").strip(),
                         "tags": (tags + ["AI生成"])[:10], "ai_declaration": True},
            "xiaohongshu": {"title": title[:20],
                            "desc": (desc + "\n" + (topics + " #AI生成").strip()).strip(),
                            "tags": (tags + ["AI生成"])[:10], "ai_declaration": True},
            "youtube": {"title": title[:100],
                        "desc": (desc + "\nAI-generated content.").strip(),
                        "tags": tags[:15], "contains_synthetic_media": True},
            "pixiv": {"title": title[:100], "desc": desc,
                      "tags": (tags + ["AI生成"])[:10]},
            # niconico 日文文案: 标题≤100/说明带 AI 标注/标签≤6(平台上限)
            "niconico": {"title": title[:100],
                         "desc": (desc + "\n※AI生成コンテンツを含みます").strip(),
                         "tags": (tags[:5] + ["AI生成"])},
            "5sing": {"title": title[:50],
                      "desc": (desc + "\nAI合成演唱").strip(),
                      "tags": (tags + ["AI合成"])[:10]},
            "qishui": {"title": title[:50],
                       "desc": (desc + "\nAI创作").strip(),
                       "tags": (tags + ["AI创作"])[:10], "ai_declaration": True},
            "netease_musician": {"title": title[:50],
                                 "desc": (desc + "\nAI作品").strip(),
                                 "tags": (tags + ["AI作品"])[:10],
                                 "ai_declaration": True},
            "qq_musician": {"title": title[:50],
                            "desc": (desc + "\nAI创作").strip(),
                            "tags": (tags + ["AI创作"])[:10],
                            "ai_declaration": True},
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
        return {"ok": False, "text": f"biliup 没装成: {e}。稍后再发 /投稿 B站 开 重试,"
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
        msg = "登录超时(5分钟没扫), 重新发 /投稿 B站 开 再试"
    except Exception as e:
        msg = f"登录失败({type(e).__name__}), 重新发 /投稿 B站 开 再试"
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
                "一直没出来就重新发 /投稿 B站 开。"}
    if channel == "group":
        head = (f"{who}的投稿扫码(私信不通才发群里): 用 B站 App 扫这个码登录。\n"
                "扫完要本人确认才绑定生效, 别人扫了确认对不上会清除, 白扫。\n")
    else:
        head = "用 B站 App 扫这个码登录:\n"
    tail = ("\n扫完发 /投稿 状态 看扫到的账号并确认绑定(防别人扫); "
            if channel == "group" else
            "\n私信发码扫完直接绑定生效, 不用再确认; ")
    return {"ok": True, "text": head + qr + tail +
            "5分钟没扫会超时, 重发 /投稿 B站 开 即可。"}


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
        # 音频投稿(音频区)适配器未接通, 明说不假装。
        return {"ok": False, "text": "B站音频没投: 已按音频参数取到最近音频, "
                "但 B站音频投稿适配器未接通(biliup 只投视频), 不假装能投。"
                "想发音频可先做成 PV 投视频, 或手动投 B站音频区。"}
    if not biliup_bin():
        return {"ok": False, "text": "B站没投成: biliup 还没装。"
                "发 /投稿 B站 开 会自动装(官方仓 Release, 镜像通道)并拉扫码登录。"}
    if _pending_bind(key):
        return {"ok": False, "text": "B站没投成: 登录待确认绑定, 确认前不能投。\n"
                + _bind_prompt(key)}
    if not os.path.exists(upath(key, "bilibili_cookies.json")):
        return {"ok": False, "text": "B站没投成: 还没扫码登录(各扫各的码)。"
                "发 /投稿 B站 开 拉二维码扫一次就行, 登录态只存本地(0600)不入仓。"}
    try:
        out = subprocess.run(bilibili_argv(pkg, dtime, key), capture_output=True,
                             text=True, timeout=1800)
    except Exception as e:
        return {"ok": False, "text": f"B站没投成: biliup 跑不起来({type(e).__name__}), 稍后再试。"}
    tail = (out.stdout + out.stderr).strip()[-500:]
    if out.returncode != 0:
        return {"ok": False, "text": f"B站没投成: biliup 报错, 尾部输出:\n{tail}"}
    return {"ok": True, "text": f"B站投稿已提交(审核中)。biliup 输出尾部:\n{tail}"}



# ---------------- 通用 cookie+网页接口基座 ----------------
# Pixiv/5sing 的现成逻辑抽出来: 登录态分人隔离文件、cookie 头拼装、
# multipart/表单、HTTP(mockable)、失败大白话。各平台只写接口差异;
# 邮件登记(主题「投稿登记」一封多平台)对所有 cookie 平台通用。

COOKIE_PLATFORMS = [k for k, v in PLATFORMS.items() if v.get("cookie_file")]
# 邮件正文标签 -> 平台键(中文名/英文名都认)
_MAIL_LABELS = {}
for _k in COOKIE_PLATFORMS:
    for _a in PLATFORMS[_k]["aliases"] + [_k]:
        _MAIL_LABELS[_a.lower()] = _k
_MAIL_LABELS.update({"网易云": "netease_musician", "qq音乐": "qq_musician",
                     "汽水": "qishui", "xhs": "xiaohongshu"})

_HTTP_TRANSPORT = None  # selftest mock: fn(method,url,headers,data,timeout)->(status,headers,body)


def cookie_path(key, platform):
    return upath(key, PLATFORMS[platform]["cookie_file"])


def load_cookies(key, platform):
    d = _load(cookie_path(key, platform), {})
    if isinstance(d, dict) and d:
        return {str(a): str(b) for a, b in d.items() if b}
    return {}


def has_cookie(key, platform):
    return bool(load_cookies(key, platform))


def cookie_header(cookies):
    return "; ".join(f"{a}={b}" for a, b in cookies.items())


def no_cookie_text(platform, key, group=False):
    name = PLATFORMS[platform]["name"]
    where = "" if group else f" {cookie_path(key, platform)}"
    return (f"{name} 没投成: 还没放登录 cookie。cookie 走邮件登记"
            f"(/投稿 绑定码 生成码, 主题「{MAIL_SUBJECT}」正文写 "
            f"{name}: cookie名=值; 一封可带多平台)或自己填本地文件{where}"
            ' 格式 {"cookie名": "你的值"}(0600 不入仓), 不要发聊天里。')


def plain_fail(platform, what):
    return {"ok": False, "text": f"{PLATFORMS[platform]['name']} 没投成: {what}"
            "没假装成功, 稍后再试或手动投稿。"}


def http_request(method, url, headers=None, data=None, timeout=60):
    """统一 HTTP 出口: 返回 (status, headers小写dict, body bytes)。
    selftest 用 _HTTP_TRANSPORT mock, 不真联网。"""
    if _HTTP_TRANSPORT is not None:
        return _HTTP_TRANSPORT(method, url, headers or {}, data, timeout)
    req = urllib.request.Request(url, data=data, headers=headers or {},
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read()


def multipart_body(fields, file_field, filepath, mime="application/octet-stream",
                   filename=None):
    """拼 multipart/form-data: 返回 (body, content_type)。"""
    import uuid
    boundary = uuid.uuid4().hex
    body = b""
    for k, v in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="{k}"\r\n\r\n{v}\r\n').encode()
    if file_field and filepath:
        fn = filename or os.path.basename(filepath)
        with open(filepath, "rb") as f:
            blob = f.read()
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="{file_field}"; filename="{fn}"\r\n'
                 f"Content-Type: {mime}\r\n\r\n").encode() + blob + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def mime_of(path, default="application/octet-stream"):
    ext = os.path.splitext(path)[1].lower()
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp", ".mp4": "video/mp4",
            ".mov": "video/quicktime", ".webm": "video/webm",
            ".mp3": "audio/mpeg", ".wav": "audio/wav",
            ".flac": "audio/flac"}.get(ext, default)


def platform_payload(platform, pkg):
    """各平台投稿字段拼装(不联网, selftest mock 验): 文案+AI标注已在
    make_package 适配, 这里补平台特有字段。"""
    v = pkg["platforms"][platform]
    pay = {"title": v["title"], "desc": v.get("desc", ""),
           "tags": list(v.get("tags") or []), "file": pkg["video"],
           "cover": pkg.get("cover", ""), "ai_declaration": True}
    if platform == "pixiv":
        return pixiv_payload(pkg)
    if platform == "youtube":
        cfg = load_config().get("youtube", {})
        pay.update({"privacy": cfg.get("privacy", "private"),
                    "category_id": str(cfg.get("category_id", "10")),
                    "contains_synthetic_media": True})
    if platform in ("douyin", "kuaishou"):
        pay.update({"declaration": "内容由AI生成", "topics": pay["tags"]})
    if platform == "xiaohongshu":
        pay.update({"type": "image", "topics": pay["tags"]})
    if platform in ("qishui", "netease_musician", "qq_musician"):
        pay.update({"ai_tool": "其他", "need_contract_sms": True})
    if platform in BROWSER_SPECS:
        spec = BROWSER_SPECS[platform]
        pay.update({"browser_url": spec["url"], "browser_steps": list(spec["steps"]),
                    "manual_step": PLATFORMS[platform].get("manual_step", "")})
    if platform == "niconico":
        return niconico_payload(pkg)
    return pay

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
    d = load_cookies(key, "pixiv")
    return str(d.get("PHPSESSID") or d.get("cookie") or "")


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
        hdr = {"User-Agent": "Mozilla/5.0", "Cookie": f"PHPSESSID={sess}",
               "Referer": "https://www.pixiv.net/illustration/create"}
        _st, _h, raw = http_request(
            "GET", "https://www.pixiv.net/illustration/create", hdr, timeout=30)
        html = raw.decode("utf-8", "ignore")
        m = re.search(r'name="csrf-token" content="([^"]+)"', html) or \
            re.search(r'"token":"([0-9a-f]{32})"', html)
        if not m:
            return plain_fail("pixiv", "拿不到投稿令牌, 多半 cookie 过期了, "
                              "重新登记 cookie 再试。")
        pay = pixiv_payload(pkg)
        ext = os.path.splitext(pkg["video"])[1].lower() or ".png"
        body, ctype = multipart_body(
            {"title": pay["title"], "caption": pay["caption"],
             "tags": " ".join(pay["tags"]), "ai_type": str(pay["ai_type"]),
             "restrict": pay["restrict"]},
            "files[]", pkg["video"], mime_of(pkg["video"], "image/png"),
            filename=f"illust{ext}")
        hdr2 = dict(hdr, **{"Content-Type": ctype, "X-CSRF-Token": m.group(1)})
        _st, _h, raw = http_request(
            "POST", "https://www.pixiv.net/ajax/illust/upload", hdr2, body,
            timeout=120)
        resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
        if resp.get("error"):
            return plain_fail("pixiv", f"平台返回错误 {str(resp)[:200]}。")
        return {"ok": True, "text": "Pixiv 投稿已提交(已带 AI生成 标签)。"}
    except Exception as e:
        return plain_fail("pixiv", f"接口请求失败({type(e).__name__}), "
                          "可能是 cookie 过期/频控/接口改版。")


# ---------------- 5sing 适配器(网页接口+cookie) ----------------

def _5sing_cookie(key):
    return load_cookies(key, "5sing") or None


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
        _st, _h, raw = http_request(
            "POST", "https://5sing.kugou.com/upload",
            {"Cookie": cookie_header(cookie), "User-Agent": "Mozilla/5.0"},
            data, timeout=30)
        body = raw[:2000].decode("utf-8", "ignore")
        if "success" in body.lower() or '"code":0' in body.replace(" ", ""):
            return {"ok": True, "text": f"5sing 投稿已提交(审核中): {v['title']}"}
        return {"ok": False, "text": "5sing 没投成: 接口返回看不懂(可能改版或"
                "cookie 过期), 没假装成功。手动投一次或更新 cookie 再试。"}
    except Exception as e:
        return {"ok": False, "text": f"5sing 没投成: 接口请求失败({type(e).__name__}), "
                "可能改版/频控/cookie 过期, 稍后再试或手动投稿。"}


# ---------------- 小红书适配器(创作者中心 ajax, 实验) ----------------
# 研究结论(2026-12-28): 主站接口 x-s/x-s-common 签名太毒, 但创作者
# 中心接口是简化 AES-128-CBC 签名(a1 cookie 前16字节作 key、16-32
# 作 IV, 明文=接口路径+JSON), 本地可用 openssl 算; 流程 permit 拿
# 上传凭证 -> PUT 文件 -> 建笔记。字段未经真机验证, 失败大白话。

def _xhs_sign(cookies, api_str, data=None):
    """创作者接口签名: 返回 {x-s, x-t} 或 None(a1 不够长/openssl 不在)。"""
    import base64
    a1 = cookies.get("a1") or ""
    if len(a1) < 32 or not shutil.which("openssl"):
        return None
    payload = api_str + (json.dumps(data, ensure_ascii=False,
                                    separators=(",", ":")) if data else "")
    try:
        out = subprocess.run(
            ["openssl", "enc", "-aes-128-cbc",
             "-K", a1[:16].encode().hex(), "-iv", a1[16:32].encode().hex()],
            input=payload.encode(), capture_output=True, timeout=15)
        if out.returncode != 0 or not out.stdout:
            return None
        return {"x-s": base64.b64encode(out.stdout).decode(),
                "x-t": str(int(time.time() * 1000))}
    except Exception:
        return None


def publish_xiaohongshu(pkg, key="owner"):
    cookies = load_cookies(key, "xiaohongshu")
    if not cookies:
        return {"ok": False, "text": no_cookie_text("xiaohongshu", key)}
    if not cookies.get("web_session") or not cookies.get("a1"):
        return plain_fail("xiaohongshu", "cookie 不全(要 web_session+a1), "
                          "重新登记创作者中心 cookie。")
    pay = platform_payload("xiaohongshu", pkg)
    hdr = {"User-Agent": "Mozilla/5.0", "Cookie": cookie_header(cookies),
           "Referer": "https://creator.xiaohongshu.com/publish/publish"}
    try:
        # 1) 上传凭证
        permit_api = "/api/media/v1/upload/web/permit"
        sign = _xhs_sign(cookies, permit_api)
        if not sign:
            return plain_fail("xiaohongshu", "签名算不出来(a1 太短或本机"
                              "没 openssl), 没法走接口, 手动投。")
        st, _h, raw = http_request(
            "GET", "https://creator.xiaohongshu.com" + permit_api +
            "?biz_name=spectrum&scene=image&file_count=1&version=1&source=web",
            dict(hdr, **sign), timeout=30)
        resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
        data = resp.get("data") or {}
        permit = (data.get("uploadTempPermits") or [{}])[0]             if isinstance(data, dict) else {}
        token = permit.get("token") or data.get("token") or ""
        file_ids = permit.get("fileIds") or data.get("fileIds") or []
        if st != 200 or not token or not file_ids:
            return plain_fail("xiaohongshu", f"拿上传凭证失败(状态{st}, "
                              "可能 cookie 过期/签名被风控/接口改版)。")
        file_id = str(file_ids[0])
        # 2) PUT 文件(上传域不签名, 带临时 token)
        with open(pkg["video"], "rb") as f:
            blob = f.read()
        st, _h, _raw = http_request(
            "PUT", f"https://ros-upload.xiaohongshu.com/{file_id}",
            {"X-Cos-Security-Token": token,
             "Content-Type": mime_of(pkg["video"], "image/jpeg")},
            blob, timeout=120)
        if st not in (200, 201, 204):
            return plain_fail("xiaohongshu", f"图片上传失败(状态{st})。")
        # 3) 建笔记(自动带 AI生成 话题标注)
        note = {"common": {"type": "normal", "title": pay["title"],
                           "desc": pay["desc"], "source": '{"type":"web"}',
                           "business_binds": '{"version":1,"noteId":0}'},
                "image_info": {"images": [{"file_id": file_id}]},
                "video_info": None}
        sign = _xhs_sign(cookies, "/web_api/sns/v2/note", note)
        if not sign:
            return plain_fail("xiaohongshu", "建笔记签名算不出来。")
        st, _h, raw = http_request(
            "POST", "https://creator.xiaohongshu.com/web_api/sns/v2/note",
            dict(hdr, **sign, **{"Content-Type": "application/json"}),
            json.dumps(note, ensure_ascii=False).encode(), timeout=60)
        resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
        if st != 200 or resp.get("code") not in (0, None) or resp.get("success") is False:
            return plain_fail("xiaohongshu", f"建笔记失败(状态{st}, "
                              f"平台返回 {str(resp)[:160]})。")
        return {"ok": True, "text": "小红书笔记已提交(已带 AI生成 标注, 实验接口)。"}
    except Exception as e:
        return plain_fail("xiaohongshu", f"接口请求失败({type(e).__name__}), "
                          "可能 cookie 过期/签名风控/接口改版。")


# ---------------- YouTube 适配器(官方 Data API) ----------------
# videos.insert 断点续传: refresh_token 换 access_token -> 开会话拿
# Location -> PUT 文件。凭证 youtube_oauth.json:
# {client_id, client_secret, refresh_token} 或直接 {access_token}。

def youtube_payload(pkg, key="owner"):
    v = pkg["platforms"]["youtube"]
    cfg = load_config(key).get("youtube", {})
    return {"snippet": {"title": v["title"][:100], "description": v["desc"][:5000],
                        "tags": v["tags"],
                        "categoryId": str(cfg.get("category_id", "10"))},
            "status": {"privacyStatus": cfg.get("privacy", "private"),
                       "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": True}}


def _youtube_access_token(cred):
    if cred.get("access_token"):
        return str(cred["access_token"]), ""
    if not all(cred.get(k) for k in ("client_id", "client_secret", "refresh_token")):
        return "", "凭证不全(要 client_id/client_secret/refresh_token)"
    import urllib.parse
    data = urllib.parse.urlencode({
        "client_id": cred["client_id"], "client_secret": cred["client_secret"],
        "refresh_token": cred["refresh_token"],
        "grant_type": "refresh_token"}).encode()
    st, _h, raw = http_request(
        "POST", "https://oauth2.googleapis.com/token",
        {"Content-Type": "application/x-www-form-urlencoded"}, data, timeout=30)
    resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
    if st != 200 or not resp.get("access_token"):
        return "", f"refresh_token 换令牌失败(状态{st}, 可能过期/被撤销)"
    return resp["access_token"], ""


def publish_youtube(pkg, key="owner"):
    yt = upath(key, "youtube_oauth.json")
    cred = _load(yt, {})
    if not isinstance(cred, dict) or not cred:
        return {"ok": False, "text": "YouTube 没投成: 还没放 OAuth 凭证。"
                "自备 Google Cloud 项目开通 YouTube Data API v3, 用 "
                "youtube.upload 授权拿 refresh_token, 凭证放 "
                f"{yt} 格式 "
                '{"client_id":"…","client_secret":"…","refresh_token":"…"}'
                "(0600, 不入仓, 不要发聊天里)。"}
    try:
        token, err = _youtube_access_token(cred)
        if not token:
            return plain_fail("youtube", err + "。")
        size = os.path.getsize(pkg["video"])
        mime = mime_of(pkg["video"], "video/mp4")
        st, hdrs, raw = http_request(
            "POST", "https://www.googleapis.com/upload/youtube/v3/videos"
                    "?uploadType=resumable&part=snippet,status",
            {"Authorization": f"Bearer {token}",
             "Content-Type": "application/json",
             "X-Upload-Content-Length": str(size),
             "X-Upload-Content-Type": mime},
            json.dumps(youtube_payload(pkg, key)).encode(), timeout=60)
        session = hdrs.get("location") or ""
        if st not in (200, 201) or not session:
            return plain_fail("youtube", f"开上传会话失败(状态{st}, "
                              f"{raw[:160].decode('utf-8', 'ignore')})。")
        with open(pkg["video"], "rb") as f:
            blob = f.read()
        st, _h, raw = http_request(
            "PUT", session, {"Content-Type": mime,
                             "Content-Length": str(size)}, blob, timeout=600)
        resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
        if st not in (200, 201) or not resp.get("id"):
            return plain_fail("youtube", f"上传失败(状态{st}, "
                              f"{str(resp)[:160]})。")
        return {"ok": True, "text": f"YouTube 投稿已提交: https://youtu.be/{resp['id']}"
                "(已标 AI 合成媒体)"}
    except Exception as e:
        return plain_fail("youtube", f"接口请求失败({type(e).__name__})。")


# ---------------- niconico 适配器(网页投稿接口, 实验) ----------------
# 官方投稿 API 不公开; 网页投稿走 upload.nicovideo.jp 内部接口
# (N-garage): 建投稿 -> 取分片上传 URL -> 10MB 分片 qqfile 上传 ->
# ?done 报告 -> 元数据(标题/说明/标签)提交。接口已更新过, 字段
# 未经真机验证, 失败大白话不假装。cookie 要 user_session。

def niconico_payload(pkg):
    """拼 niconico 元数据(不联网): 日文说明带 AI 标注, 标签≤6。"""
    v = pkg["platforms"]["niconico"]
    tags = [t for t in v["tags"] if t != "AI生成"][:5] + ["AI生成"]
    return {"title": v["title"], "detail": v["desc"], "tags": tags,
            "genreKey": "none", "publish": True,
            "ai_declaration": True, "file": pkg["video"]}


def publish_niconico(pkg, key="owner"):
    cookies = load_cookies(key, "niconico")
    if not cookies:
        return {"ok": False, "text": no_cookie_text("niconico", key)}
    if not cookies.get("user_session"):
        return plain_fail("niconico", "cookie 不全(要 user_session), "
                          "重新登记登录 cookie。")
    pay = niconico_payload(pkg)
    hdr = {"User-Agent": "Mozilla/5.0", "Cookie": cookie_header(cookies),
           "X-Request-With": "N-garage",
           "Referer": "https://www.upload.nicovideo.jp/"}
    base = "https://www.upload.nicovideo.jp"
    try:
        # 1) 建投稿(同时只能一个在投, 冲突平台会报错)
        st, _h, raw = http_request("POST", base + "/v2/videos", hdr,
                                   b"", timeout=30)
        resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
        data = resp.get("data") or {}
        vid = data.get("id")
        if st not in (200, 201) or not vid:
            return plain_fail("niconico", f"建投稿失败(状态{st}, 可能 cookie "
                              "过期/已有投稿在进行/接口已更新)。")
        video_id = data.get("videoId") or f"sm{vid}"
        # 2) 取分片上传 URL
        st, _h, raw = http_request(
            "POST", f"{base}/v2/videos/{vid}/upload-chunk-stream", hdr,
            b"", timeout=30)
        resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
        chunk_path = (resp.get("data") or {}).get("url") or ""
        if st not in (200, 201) or not chunk_path:
            return plain_fail("niconico", f"拿分片上传地址失败(状态{st})。")
        chunk_url = chunk_path if chunk_path.startswith("http") \
            else base + chunk_path
        # 3) 10MB 分片上传(qqfile 协议)
        import uuid as _uuid
        qquuid = str(_uuid.uuid4())
        size = os.path.getsize(pkg["video"])
        chunk_size = 10000000
        total_parts = max(1, (size + chunk_size - 1) // chunk_size)
        fname = os.path.basename(pkg["video"]) or "movie.mp4"
        with open(pkg["video"], "rb") as f:
            for i in range(total_parts):
                blob = f.read(chunk_size)
                body, ctype = multipart_body(
                    {"qqpartindex": str(i),
                     "qqpartbyteoffset": str(i * chunk_size),
                     "qqchunksize": str(len(blob)),
                     "qqtotalparts": str(total_parts),
                     "qqtotalfilesize": str(size),
                     "qqfilename": fname, "qquuid": qquuid},
                    "qqfile", None, "application/octet-stream",
                    filename="blob")
                # multipart_body 读文件拼装, 分片是内存块: 手工补文件段
                boundary = ctype.split("boundary=")[1]
                body = body[:-(len(boundary) + 6)] + (
                    f"--{boundary}\r\nContent-Disposition: form-data; "
                    f'name="qqfile"; filename="blob"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                ).encode() + blob + f"\r\n--{boundary}--\r\n".encode()
                st, _h, raw = http_request(
                    "POST", chunk_url,
                    dict(hdr, **{"Content-Type": ctype,
                                 "X-Requested-With": "XMLHttpRequest"}),
                    body, timeout=300)
                resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
                if st != 200 or resp.get("success") is not True:
                    return plain_fail("niconico", f"分片{i + 1}/{total_parts} "
                                      f"上传失败(状态{st})。")
        # 4) 报告上传完成
        import urllib.parse
        qs = urllib.parse.urlencode(
            {"qquuid": qquuid, "qqfilename": fname,
             "qqtotalfilesize": str(size), "qqtotalparts": str(total_parts)})
        st, _h, raw = http_request("POST", chunk_url + "?done&" + qs, hdr,
                                   b"", timeout=60)
        resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
        if st != 200 or resp.get("success") is not True:
            return plain_fail("niconico", f"上传完成报告失败(状态{st})。")
        # 5) 元数据(标题/说明/标签, 自动带 AI生成)
        meta = {"id": vid, "title": pay["title"], "detail": pay["detail"],
                "signature": {"display": False}, "publish": True,
                "publishTimer": {"use": False},
                "community": {"belongs": False},
                "tags": pay["tags"], "genreKey": pay["genreKey"],
                "thumbnail": {"selectThumbnailIndex": "0",
                              "aspectBias": "STANDARD", "cropMode": 0,
                              "position": 0},
                "permissionSettings": {
                    "allowNgShareFlag": True, "allowOutsidePlayerFlag": True,
                    "allowUadFlag": True, "allowNicoliveFlag": True,
                    "allowUserTranslateFlag": True,
                    "allowRegularUserTagEditFlag": True},
                "notification": {"email": False},
                "excludeFromUploadList": False,
                "thanksMessage": {"isVisible": False, "content": ""}}
        st, _h, raw = http_request(
            "POST", f"{base}/v2/videos/{vid}",
            dict(hdr, **{"Content-Type": "application/json"}),
            json.dumps(meta, ensure_ascii=False).encode(), timeout=60)
        resp = json.loads(raw.decode("utf-8", "ignore") or "{}")
        if st != 200 or (resp.get("meta") or {}).get("status") not in (200, None):
            return plain_fail("niconico", f"元数据提交失败(状态{st}, "
                              f"平台返回 {str(resp)[:160]})。")
        return {"ok": True, "text": f"niconico 投稿已提交(实验接口, 已带 "
                f"AI生成 标注): https://www.nicovideo.jp/watch/{video_id}"}
    except Exception as e:
        return plain_fail("niconico", f"接口请求失败({type(e).__name__}), "
                          "可能 cookie 过期/接口已更新/频控。")


# ---------------- 浏览器自动化平台(抖音/快手/音乐人) ----------------
# 研究结论(2026-12-28): 抖音 a_bogus/uifid、快手签名设备校验都是
# 页面 JS 现场生成, 社区自动发布工具(social-auto-upload 等)全走
# Playwright 浏览器自动化打开创作者中心上传页; 音乐人后台同理,
# 且签约短信/版权材料环节只能本人配合。走得通就标高风险接通:
# 注入本人 cookie(分人隔离文件) -> 打开上传页 -> 传文件 -> 填
# 标题/文案/话题 -> 勾 AI 声明 -> 点发布/下一步 -> 判成功;
# 弹登录/验证/短信签约就明说停在哪一步需本人配合, 不假装成功。
# Playwright+Chromium 首次开启时自动装到 data/publish/(不进 PATH
# 不入仓, 与 biliup 同口径); 入口地址可在本人 config.json 的
# browser_urls 里覆盖(平台改版换地址不用改代码)。

BROWSER_SPECS = {
    "douyin": {
        "url": "https://creator.douyin.com/creator-micro/content/upload",
        "cookie_domain": ".douyin.com", "accept": "video",
        "steps": ["打开抖音创作者中心上传页", "上传视频", "填标题/话题",
                  "勾内容由AI生成声明", "点发布"],
        "title_hints": ["填写作品标题", "作品标题", "标题"],
        "desc_hints": ["填写简介", "作品简介", "简介", "描述"],
        "ai_texts": ["内容由AI生成", "AI生成", "使用AI", "AI创作"],
        "publish_texts": ["发布"],
        "success_texts": ["发布成功", "作品发布成功", "审核中"],
        "success_url": ["content/manage", "creator-micro/content"],
        "need_sms": False,
    },
    "kuaishou": {
        "url": "https://cp.kuaishou.com/article/publish/video",
        "cookie_domain": ".kuaishou.com", "accept": "video",
        "steps": ["打开快手创作者中心发布页", "上传视频", "填描述/话题",
                  "勾AI生成声明", "点发布"],
        "title_hints": ["作品标题", "标题"],
        "desc_hints": ["填写作品描述", "作品描述", "描述", "简介"],
        "ai_texts": ["内容由AI生成", "AI生成", "使用AI", "AI创作"],
        "publish_texts": ["发布"],
        "success_texts": ["发布成功", "审核中"],
        "success_url": ["manage/video"],
        "need_sms": False,
    },
    "qishui": {
        "url": "https://music.douyin.com/",
        "cookie_domain": ".douyin.com", "accept": "audio",
        "steps": ["打开抖音音乐开放平台/音乐人后台", "发布全曲上传音频",
                  "填歌名/文案", "勾AI创作标注", "下一步推进到签约页"],
        "title_hints": ["歌曲名称", "歌名", "标题"],
        "desc_hints": ["歌词", "简介", "描述"],
        "ai_texts": ["AI创作", "使用AI", "AI生成", "是否为AI"],
        "publish_texts": ["下一步", "提交", "发布", "保存"],
        "success_texts": ["提交成功", "上传成功", "审核中", "签约成功"],
        "success_url": [],
        "need_sms": True,
    },
    "netease_musician": {
        "url": "https://music.163.com/st/musician/",
        "cookie_domain": ".music.163.com", "accept": "audio",
        "steps": ["打开网易云音乐人后台", "发布歌曲上传音频",
                  "填歌名/文案", "标AI作品", "下一步推进到签约页"],
        "title_hints": ["歌曲名称", "歌名", "标题"],
        "desc_hints": ["歌词", "简介", "描述"],
        "ai_texts": ["AI作品", "AI创作", "使用AI", "AI生成"],
        "publish_texts": ["下一步", "提交", "发布", "保存"],
        "success_texts": ["提交成功", "发布成功", "审核中", "签约成功"],
        "success_url": [],
        "need_sms": True,
    },
    "qq_musician": {
        "url": "https://y.qq.com/musicsinger/",
        "cookie_domain": ".qq.com", "accept": "audio",
        "steps": ["打开QQ音乐人后台", "上传歌曲音频",
                  "填歌名/文案", "标AI创作", "下一步推进到签约/版权审核"],
        "title_hints": ["歌曲名称", "歌名", "标题"],
        "desc_hints": ["歌词", "简介", "描述"],
        "ai_texts": ["AI创作", "使用AI", "AI生成"],
        "publish_texts": ["下一步", "提交", "发布", "保存"],
        "success_texts": ["提交成功", "发布成功", "审核中", "签约成功"],
        "success_url": [],
        "need_sms": True,
    },
}

_BROWSER_TRANSPORT = None  # selftest mock: fn(platform,pkg,key,spec,cookies)->dict
_BROWSER_INSTALLER = None  # selftest mock: fn()->{ok,text}


def _browser_env_dirs():
    return (os.path.join(DATA_DIR, "pylibs"),
            os.path.join(DATA_DIR, "browsers"))


def _import_playwright():
    pylibs, browsers = _browser_env_dirs()
    if os.path.isdir(pylibs) and pylibs not in sys.path:
        sys.path.insert(0, pylibs)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", browsers)
    try:
        from playwright.sync_api import sync_playwright
        return sync_playwright
    except Exception:
        return None


def ensure_browser_env():
    """浏览器自动化环境: 已装跳过; 没装自动装 Playwright+Chromium
    到 data/publish/pylibs 与 browsers(本地私有, 不进 PATH 不入仓)。"""
    if _BROWSER_INSTALLER is not None:
        return _BROWSER_INSTALLER()
    if _import_playwright() is not None:
        return {"ok": True, "text": "浏览器自动化环境已装(Playwright)。"}
    pylibs, browsers = _browser_env_dirs()
    _ensure_dir()
    try:
        out = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--target", pylibs,
             "playwright"], capture_output=True, text=True, timeout=900)
        if out.returncode != 0:
            raise RuntimeError((out.stdout + out.stderr)[-300:])
        env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=browsers,
                   PYTHONPATH=pylibs)
        out = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            capture_output=True, text=True, timeout=1800, env=env)
        if out.returncode != 0:
            raise RuntimeError((out.stdout + out.stderr)[-300:])
    except Exception as e:
        return {"ok": False, "text": f"浏览器自动化环境没装成({e})。"
                "可自己装: pip install playwright && playwright install chromium, "
                "装好再开这个平台。"}
    if _import_playwright() is None:
        return {"ok": False, "text": "浏览器自动化环境装了但导入不进来, "
                "自己装 pip install playwright && playwright install chromium 再试。"}
    return {"ok": True, "text": "浏览器自动化环境已装到本地私有目录"
            "(Playwright+Chromium, 不进 PATH 不入仓)。"}


def _pw_click_text(page, texts, timeout=3000):
    """按可见文字点第一个能点的(按钮/单选/勾选声明), 点到返回文字。"""
    for t in texts:
        for loc in (page.get_by_role("button", name=t, exact=False),
                    page.get_by_text(t, exact=False)):
            try:
                loc.first.click(timeout=timeout)
                return t
            except Exception:
                continue
    return ""


def _pw_fill_hint(page, hints, value, timeout=3000):
    """按 placeholder 提示填第一个输入框/文本域/可编辑区。"""
    if not value:
        return False
    for h in hints:
        for loc in (page.get_by_placeholder(h, exact=False),
                    page.locator(f"input[placeholder*='{h}']"),
                    page.locator(f"textarea[placeholder*='{h}']")):
            try:
                loc.first.fill(value, timeout=timeout)
                return True
            except Exception:
                continue
    return False


def _page_text(page):
    try:
        return page.locator("body").inner_text(timeout=5000) or ""
    except Exception:
        return ""


def _run_browser_publish(platform, pkg, key, spec, cookies):
    """真浏览器流程(Playwright): 注入本人 cookie 操作创作者中心。
    任一步对不上大白话报停在哪一步, 截图存本人目录供排查。"""
    p = PLATFORMS[platform]
    sync_playwright = _import_playwright()
    if sync_playwright is None:
        return {"ok": False, "text": f"{p['name']}没投成: 浏览器自动化环境"
                "还没装。发 /投稿 " + p["name"] + " 开 会自动装"
                "(Playwright+Chromium 到本地私有目录), 或自己装 "
                "pip install playwright && playwright install chromium。"}
    pay = platform_payload(platform, pkg)
    url = (load_config(key).get("browser_urls") or {}).get(platform) \
        or spec["url"]
    shot = upath(key, f"browser_fail_{platform}.png")
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                ctx = browser.new_context(
                    locale="zh-CN",
                    viewport={"width": 1440, "height": 1000})
                ctx.add_cookies([
                    {"name": a, "value": b, "domain": spec["cookie_domain"],
                     "path": "/"} for a, b in cookies.items()])
                page = ctx.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3000)
                body = _page_text(page)
                if ("login" in page.url or "passport" in page.url
                        or "扫码登录" in body and "上传" not in body):
                    return plain_fail(platform, "打开后台是登录页, cookie "
                                      "多半过期了, 重新邮件登记 cookie。")
                # 传文件: 优先 accept 对口的文件框, 没有就第一个
                file_inputs = page.locator("input[type='file']")
                if file_inputs.count() == 0:
                    # 音乐人后台可能要先点发布/上传入口才出文件框
                    _pw_click_text(page, ["发布歌曲", "发布全曲", "上传歌曲",
                                          "上传视频", "发布", "上传"])
                    page.wait_for_timeout(2000)
                if file_inputs.count() == 0:
                    page.screenshot(path=shot)
                    return plain_fail(platform, "后台页面没找到上传文件框"
                                      "(可能没入驻实名/页面改版), 截图存本地了。")
                file_inputs.first.set_input_files(pkg["video"],
                                                  timeout=30000)
                # 等上传处理+表单渲染(进度条消失/表单出现, 最多等3分钟)
                deadline = time.time() + 180
                while time.time() < deadline:
                    page.wait_for_timeout(3000)
                    body = _page_text(page)
                    if any(h in body for h in spec["title_hints"] + ["发布"]):
                        break
                _pw_fill_hint(page, spec["title_hints"], pay["title"])
                desc = pay.get("desc", "")
                if platform in ("douyin", "kuaishou"):
                    desc = (pay["title"] + "\n" + desc).strip()
                _pw_fill_hint(page, spec["desc_hints"], desc[:1000])
                if pkg.get("cover"):
                    try:
                        imgs = page.locator("input[type='file'][accept*='image']")
                        if imgs.count():
                            imgs.first.set_input_files(pkg["cover"],
                                                       timeout=15000)
                    except Exception:
                        pass
                # AI 声明: 勾选/单选尽力点, 文案里已带 AI 标注兜底
                _pw_click_text(page, spec["ai_texts"], timeout=2000)
                # 发布/推进: 视频平台点发布; 音乐人连点下一步到签约页
                for _round in range(4 if spec["need_sms"] else 1):
                    body = _page_text(page)
                    if any(t in body for t in ("短信验证码", "手机验证码",
                                               "获取验证码", "签约授权",
                                               "批量签署", "版权证明")) \
                            and spec["need_sms"]:
                        page.screenshot(path=shot)
                        return {"ok": False, "text":
                                f"{p['name']}已自动传完音频并填好文案, "
                                "停在签约/版权材料这一步: "
                                + p.get("manual_step", "")
                                + "这一步需本人配合(收短信码/补材料), "
                                  "没假装投稿成功; 到后台接着完成签约即可。"}
                    clicked = _pw_click_text(page, spec["publish_texts"],
                                             timeout=5000)
                    if not clicked:
                        break
                    page.wait_for_timeout(4000)
                    body = _page_text(page)
                    if any(t in body for t in spec["success_texts"]) or \
                            any(u in page.url for u in spec["success_url"]):
                        return {"ok": True, "text":
                                f"{p['name']}投稿已提交(浏览器自动化, "
                                "已带 AI 标注, 审核中)。"}
                body = _page_text(page)
                if any(t in body for t in spec["success_texts"]) or \
                        any(u in page.url for u in spec["success_url"]):
                    return {"ok": True, "text":
                            f"{p['name']}投稿已提交(浏览器自动化, "
                            "已带 AI 标注, 审核中)。"}
                if spec["need_sms"] and any(
                        t in body for t in ("验证码", "签约", "版权")):
                    page.screenshot(path=shot)
                    return {"ok": False, "text":
                            f"{p['name']}已自动传完音频并填好文案, "
                            "停在签约/版权材料这一步: "
                            + p.get("manual_step", "")
                            + "需本人配合完成, 没假装投稿成功。"}
                page.screenshot(path=shot)
                return plain_fail(platform, "点了发布但没看到成功提示"
                                  "(可能风控验证/页面改版/表单没填全), "
                                  "截图存本地了, 到后台确认一下再重试, "
                                  "别连点防重复投稿。")
            finally:
                browser.close()
    except Exception as e:
        return plain_fail(platform, f"浏览器自动化跑失败({type(e).__name__}: "
                          f"{str(e)[:160]}), 可能页面改版/风控/网络问题。")


def publish_browser(platform, pkg, key="owner"):
    p = PLATFORMS[platform]
    cookies = load_cookies(key, platform)
    if not cookies:
        return {"ok": False, "text": no_cookie_text(platform, key) +
                f"({p['name']}走浏览器自动化打开后台投稿, 风险{p['risk']}; "
                + p.get("manual_step", "") + ")"}
    spec = BROWSER_SPECS[platform]
    if _BROWSER_TRANSPORT is not None:
        return _BROWSER_TRANSPORT(platform, pkg, key, spec, cookies)
    return _run_browser_publish(platform, pkg, key, spec, cookies)


def adapter(key_platform, pkg, key):
    if key_platform == "bilibili":
        return publish_bilibili(pkg, key=key)
    if key_platform == "youtube":
        return publish_youtube(pkg, key)
    if key_platform == "pixiv":
        return publish_pixiv(pkg, key)
    if key_platform == "5sing":
        return publish_5sing(pkg, key)
    if key_platform == "xiaohongshu":
        return publish_xiaohongshu(pkg, key)
    if key_platform == "niconico":
        return publish_niconico(pkg, key)
    if key_platform in BROWSER_SPECS:
        return publish_browser(key_platform, pkg, key)
    return plain_fail(key_platform, "没有这个平台的适配器。")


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
                       f"开启发 /投稿 {p['name']} 开")
            continue
        if fhash and already_published(records, fhash, k):
            out.append(f"{p['name']}: 这份成片之前投过了(同文件哈希), 不重投。")
            continue
        rec = {"hash": fhash, "platform": k, "title": pkg["title"],
               "video": pkg["video"], "ts": int(time.time()), "status": "queued"}
        records["items"].append(rec)
        _save(rec_path, records)
        try:
            res = (publish_bilibili(pkg, dtime, key) if k == "bilibili"
                   else adapter(k, pkg, key))
        except Exception as e:  # 一键多平台: 一家失败不中断其他平台
            res = {"ok": False, "text": f"{p['name']} 没投成: 报错({type(e).__name__}: {str(e)[:120]})"}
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
    "- Pixiv/5sing/小红书/niconico走非官方网页接口(小红书实验, 风险最高), 可能改版/\n"
    "  频控, AI 内容自动标注; YouTube 走官方 API;\n"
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


def gen_bind_code(ctx, key, owner=False):
    import secrets as _sec
    codes = _load(_bind_codes_path(), {}) or {}
    now = int(time.time())
    codes = {k: v for k, v in codes.items() if v.get("exp", 0) > now}
    code = _sec.token_hex(3).upper()
    codes[hashlib.sha256(code.encode()).hexdigest()[:16]] = {
        "key": key, "platform": (ctx or {}).get("platform") or "qq",
        "nickname": (ctx or {}).get("name") or "",
        "source_group": (ctx or {}).get("group_key") or "",
        "owner": bool(owner),
        "exp": now + 1800, "used": False}
    _save(_bind_codes_path(), codes)
    mail = _register_email()
    mail_line = (f"把 cookie 发邮件到 {mail}，主题「{MAIL_SUBJECT}」"
                 if mail else
                 f"邮箱登记还没配好（主人查自动兑换邮箱配置），配好后主题「{MAIL_SUBJECT}」发邮件；先自己填本地文件")
    return (f"绑定码 {code}（你专用、勿转发、30分钟过期作废）\n"
            f"{mail_line}\n"
            "邮件示例：\n"
            f"主题：{MAIL_SUBJECT}\n"
            "正文：\n"
            f"绑定码 {code}\n"
            "Pixiv: PHPSESSID=你的值\n"
            "5sing: cookie名=值; 另一个=值\n"
            "小红书: web_session=值; a1=值\n"
            "niconico: user_session=值\n"
            + (("抖音/快手/汽水音乐/网易云音乐人/QQ音乐人: cookie名=值"
               "(浏览器自动化主人专属, 机子浏览器登录注入后台)\n") if owner else "")
            + "一封可同时带多个平台，只写要登记的也行；"
            "扫信巡查自动落到你自己的登录文件并回信确认。"
            "cookie 千万别发聊天里（群里私信都不认），发了作废。")


def _parse_cookie_pairs(rest):
    rest = rest.strip()
    if rest.startswith("{"):
        try:
            d = json.loads(rest)
            if isinstance(d, dict):
                return {str(k): str(v) for k, v in d.items() if v}
        except Exception:
            pass
        return {}
    out = {}
    for pair in rest.split(";"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            if k.strip() and v.strip():
                out[k.strip()] = v.strip()
    return out


def parse_publish_registration(subject, body):
    """解析「投稿登记」邮件: 绑定码 + 各 cookie 平台一行一个
    (平台名: cookie名=值; ...), 裸 PHPSESSID 认 Pixiv。
    返回 dict 或 None(没解析出任一 cookie)。不回显 cookie 值。"""
    body = body or ""
    code_m = re.search(r"绑定码\s*[:：]?\s*([A-Za-z0-9]{6})", body)
    cookies = {}
    m = re.search(r"PHPSESSID\s*=\s*([^;\s]+)", body)
    if m:
        cookies["pixiv"] = {"PHPSESSID": m.group(1).strip()}
    labels = sorted(_MAIL_LABELS, key=len, reverse=True)
    for line in body.splitlines():
        mm = re.match(r"\s*([^:：]{1,20})\s*[:：]\s*(.+)$", line)
        if not mm:
            continue
        plat = _MAIL_LABELS.get(mm.group(1).strip().lower())
        if not plat:
            continue
        pairs = _parse_cookie_pairs(mm.group(2))
        if pairs:
            cookies.setdefault(plat, {}).update(pairs)
    if not cookies:
        return None
    nick_m = re.search(r"(?:QQ昵称|昵称)\s*[:：]\s*(.+)", body)
    return {"bind_code": code_m.group(1) if code_m else "",
            "cookies": cookies,
            "pixiv": cookies.get("pixiv", {}).get("PHPSESSID", ""),
            "5sing": cookies.get("5sing", {}),
            "nickname": nick_m.group(1).strip()[:32] if nick_m else ""}


def register_from_mail(subject, body, sender=""):
    """扫信侧调用: 校验绑定码后把 cookie 落到本人目录(0600)。
    返回 (ok, 说明, identity)；说明不含 cookie 值。"""
    parsed = parse_publish_registration(subject, body)
    if parsed is None:
        return False, (f"没解析出 cookie，未登记。格式：主题写「{MAIL_SUBJECT}」，"
                       "正文写绑定码，每平台一行「平台名: cookie名=值」"
                       "(Pixiv 可只写 PHPSESSID=你的值)。"), None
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
    for plat, pairs in parsed["cookies"].items():
        if plat in BROWSER_PLATFORMS and not item.get("owner"):
            continue  # 浏览器类主人专属, 群友登记不落

        _save(cookie_path(key, plat), pairs)
        done.append(PLATFORMS[plat]["name"])
    if not done:
        return False, "这几个平台是主人专属, 未登记、原信已删。", None
    return True, ("投稿登记成功：" + "、".join(done) +
                  " cookie 已落到你自己的登录文件（0600，只存本地）。"
                  "发 /投稿 状态 看登录状态，开平台就能投。"), item


def _plat_tag(k, cfg):
    """状态页平台短标: 名字+开关+方式短码+风险, 一行塞同类多个。"""
    p = PLATFORMS[k]
    on = "开" if cfg["enabled"].get(k) else "关"
    if "浏览器" in p["method"]:
        kind = "浏览器"
    elif "实验" in p["method"]:
        kind = "实验"
    elif "官方" in p["method"]:
        kind = "官方"
    else:
        kind = "接口"
    return f"{p['name']}{on}·{kind}·风险{p['risk']}"


def status_text(key="owner", owner=False, group=False):
    cfg = load_config(key)
    records = load_records(key)
    g = load_global()
    cookies = upath(key, "bilibili_cookies.json")
    _, login_done = _login_paths(key)
    # 标题只留短名(图片标题区放不下长句); 平台按媒体合并一行,
    # 指令只留常用, 一屏看清(2026-12-28 主人截图太长没同步)。
    lines = ["【多平台投稿】",
             "默认全关, 逐个开才投; 按人隔离, 不带文件投最近产出。"]
    if owner:
        lines.append(f"开放给所有人: {'开' if g['open'] else '关(只有你能用)'} · "
                     f"分群单独开 {len(g.get('group_on') or {})} 关 {len(g.get('group_off') or {})} 个群 · "
                     f"每人每日上限 {g['daily_limit']} 条 · 封禁 {len(g['banned'])} 人")
    for media, label in (("video", "视频"), ("image", "图片"),
                         ("audio", "音频")):
        ks = [k for k, v in PLATFORMS.items() if v["media"] == media
              and (owner or k not in BROWSER_PLATFORMS)]
        lines.append(f"{label}: " + " | ".join(_plat_tag(k, cfg) for k in ks))
    if owner:
        lines.append("浏览器类(抖音/快手/汽水/网易云/QQ音乐人)主人私信专属: "
                     "要在机子浏览器直接登录、切账号麻烦、消耗大要智能体盯、"
                     "风险高, 不开放群里/群友, 纯本地跑不了。")
    else:
        lines.append("抖音/快手无接口: 签名+设备指纹比较毒走不了接口, "
                     "浏览器版主人专属不开放群里。")
        lines.append("汽水/网易云/QQ音乐人无接口: 入驻实名+版权/签约短信"
                     "环节走不了接口, 浏览器版主人专属不开放群里。")
    bili = ("待确认绑定" if _pending_bind(key)
            else "已登录" if os.path.exists(cookies)
            else "未登录(开B站扫码)")
    _ck = " · ".join(
        f"{PLATFORMS[k]['name']}{'已放' if has_cookie(key, k) else '未放'}"
        for k in COOKIE_PLATFORMS if owner or k not in BROWSER_PLATFORMS)
    lines.append(f"登录: B站{bili} · cookie 登录 {_ck}")
    lines.append("cookie 邮件登记: /投稿 绑定码 拿码; 示例 主题「投稿登记」"
                 "正文「绑定码 XXXX / Pixiv: PHPSESSID=你的值」一封多平台, 别发聊天里。")
    if _pending_bind(key):
        lines.append("B站扫码待确认绑定: 是本人扫的发 /投稿 确认绑定, "
                     "不是发 /投稿 取消绑定(账号昵称只私信显示)。"
                     if group else _bind_prompt(key))
    elif os.path.exists(login_done) and not os.path.exists(cookies):
        lines.append("上次扫码: " + open(login_done, encoding="utf-8").read())
    if not owner:
        lines.append(f"今日已投 {today_count(records)}/{g['daily_limit']} 条")
    recent = [r for r in records["items"]
              if owner or r.get("platform") not in BROWSER_PLATFORMS][-3:]
    if recent:
        lines.append("你最近的投稿记录: " + "; ".join(
            f"{PLATFORMS[r['platform']]['name']} {r['status']} {r['title'][:20]}"
            for r in recent))
    lines.append("常用指令(文字版 /投稿 文字):")
    lines.append("/投稿 B站 开 —— 开B站投稿(关同理, 未登录扫码)")
    lines.append("/投稿 B站 —— 默认投最近视频(换平台名同理); /投稿 B站 音频 取最近音频(音频适配器未接通, 明说不假装)")
    lines.append("/投稿 视频|图片|音频 —— 一键投该类已开平台")
    lines.append("/投稿 资源 视频|图片|音频 —— 看自己产出列表(序号=记录N)")
    lines.append("/投稿 预览 [文件路径] | 标题 | 标签 —— 先看发布包不投, 路径可不带默认最近产出")
    lines.append("/投稿 绑定码 —— 拿邮件登记cookie的一次性码")
    lines.append("不带文件: Pixiv/小红书投最近图, "
                 + ("B站/抖音/快手/YouTube/niconico投最近视频"
                    "(B站 音频取最近音频), 5sing/汽水/音乐人投最近音频; "
                    if owner else
                    "B站/YouTube/niconico投最近视频(B站 音频取最近音频), "
                    "5sing投最近音频; ")
                 + "记录N/类型指定/路径写法都行, 没带标题先预览确认。")
    lines.append("B站扫码优先私信直接绑定; 私信不通发群里扫完要本人确认, "
                 "别人扫对不上清除。")
    if owner:
        lines.append("/投稿 开|关 —— 私信管全局开放")
        lines.append("/投稿 记录 —— 看各人投稿汇总")
    if group:
        lines.append("/投稿 开|关|默认 管本群(主人/管理员): 开=本群开 关=本群关 默认=跟随全局")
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
    """[文件路径] | 标题 | 标签1,标签2 | 简介(路径可不带默认最近产出, 后三段可省)。"""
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
    B站/抖音/快手/YouTube/niconico->视频, 音乐平台->音频); 类型指定(动态漫/PV/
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

MEDIA_ALIAS = {"视频": "video", "音频": "audio", "图片": "image", "图": "image",
               "video": "video", "audio": "audio", "image": "image"}


def _logged_in(key, k):
    """一键筛选已登录: B站扫码 cookie(待确认不算)/YouTube OAuth/cookie 平台。"""
    if k == "bilibili":
        return (os.path.exists(upath(key, "bilibili_cookies.json"))
                and not _pending_bind(key))
    if k == "youtube":
        return os.path.exists(upath(key, "youtube_oauth.json"))
    if k in COOKIE_PLATFORMS:
        return has_cookie(key, k)
    return False


def _oneclick_plan(key, media, owner_person, cfg):
    """一键同类平台分拣: 已开+已登录才投, 其余逐个报跳过原因。"""
    eligible, skipped = [], []
    for k, v in PLATFORMS.items():
        if v["media"] != media:
            continue
        if k in BROWSER_PLATFORMS and not owner_person:
            skipped.append(f"{v['name']}: 跳过(浏览器主人专属, 群里/群友不投)")
        elif not cfg["enabled"].get(k):
            skipped.append(f"{v['name']}: 跳过(没开, 发 /投稿 {v['name']} 开)")
        elif not _logged_in(key, k):
            skipped.append(f"{v['name']}: 跳过(没登录)")
        else:
            eligible.append(k)
    return eligible, skipped



def resources_text(key, media=None):
    """本人产出资源列表: 序号与记录N 对应(1=最近), 只看自己的。
    带类型列该类最近10条; 不带列三类各最近5条(序号按类算)。"""
    try:
        import output_records
    except ImportError:
        return "产出记录模块不在, 没法列资源。"
    labels = {"video": "视频", "image": "图片", "audio": "音频"}
    hints = {"image": "先 /生图 生成", "video": "先做个动态漫/PV/生视频",
             "audio": "先 /唱歌 或 /编曲"}
    def _fmt(i, r):
        ts = r.get("ts") or 0
        when = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "时间不详"
        title = (r.get("title") or "无标题").replace("\n", " ")[:36]
        gone = "" if os.path.exists(r.get("path") or "") else " (文件已不在)"
        return f"{i}. {when} {r.get('kind') or labels.get(r.get('media'), '')} {title}{gone}"
    if media:
        items = output_records.items_newest_first(key, media=media)[:10]
        lines = [f"【你的{labels[media]}资源】序号=记录N(1=最近), "
                 f"投第2个如 /投稿 B站 记录2 | 标题"]
        if not items:
            lines.append(f"还没有{labels[media]}产出记录。{hints[media]}。")
        lines += [_fmt(i, r) for i, r in enumerate(items, 1)]
        return "\n".join(lines)
    lines = ["【你的资源】序号按类算=记录N(1=最近), "
             "看单类发 /投稿 资源 视频(或 图片/音频)"]
    for m in ("video", "image", "audio"):
        items = output_records.items_newest_first(key, media=m)[:5]
        lines.append(f"{labels[m]}:")
        if not items:
            lines.append(f"  还没有。{hints[m]}。")
        lines += ["  " + _fmt(i, r) for i, r in enumerate(items, 1)]
    return "\n".join(lines)

def cmd(ctx, arg):
    arg = (arg or "").strip()
    g = load_global()
    owner = is_owner_private(ctx)  # 主人专属只认私信
    in_group = bool(ctx and ctx.get("group_kind") not in (None, "c2c"))
    owner_person = bool(ctx and (ctx.get("is_owner") or ctx.get("from_owner")))
    mention = f"<@{ctx['raw_id']}> " if in_group and ctx.get("raw_id") else ""
    if in_group:
        _remember_group(ctx, g)
    # 开关口径: 私信裸开/关=全局(主人, 见下); 群里 开|关|默认=管本群
    # (主人/管理员): 开=本群开, 关=本群关, 默认=恢复跟随全局。群里不管全局。
    if in_group and arg.startswith("全局"):
        if owner_person or ctx.get("is_admin") or ctx.get("rule_break"):
            return {"ok": True, "text": mention + "群里不管全局: 本群发 /投稿 开|关|默认"
                    "(默认=跟随全局); 全局开关私信发 /投稿 开|关。"}
        return {"ok": True, "text": ""}
    _swm = re.match(r"(开|关|默认|on|off|default)$", arg, re.I)
    if in_group and _swm:
        if not (owner_person or ctx.get("is_admin") or ctx.get("rule_break")):
            return {"ok": True, "text": ""}  # 群友不生效
        _v = _swm.group(1).lower()
        _gid = _group_id(ctx.get("platform"), ctx.get("group_key"))
        _off = g.setdefault("group_off", {}); _onm = g.setdefault("group_on", {})
        _off.pop(_gid, None); _onm.pop(_gid, None)
        _name = str(ctx.get("group_name") or ctx.get("channel_name") or "")
        if _v in ("开", "on"):
            _onm[_gid] = _name; _st = "开(本群单独开)"
        elif _v in ("关", "off"):
            _off[_gid] = _name; _st = "关(本群单独关, 私信不受影响)"
        else:
            _st = f"默认(跟随全局, 当前全局{'开' if g['open'] else '关'})"
        save_global(g)
        return {"ok": True, "text": mention + f"本群投稿已{_st}。"}
    if in_group and not publish_group_on(ctx, g):
        # 本群关/跟随全局关: 群里不露状态页; 但显式查状态给一句通用
        # 未开放提示(菜单示例原样实测也要有回话, 不露任何配置/账号)
        if arg in ("状态", "status"):
            return {"ok": True, "text": mention + "投稿功能当前还没开放"
                    "（默认关），主人私信 /投稿 状态 看状态；开放后群里也能用。"}
        return {"ok": True, "text": ""}
    if in_group and (arg.startswith(("上限", "封禁", "解封", "群开关")) or arg == "汇总"):
        return {"ok": True, "text": ""}  # 主人专属群里不露不生效(群开关旧写法只私信兼容)
    key = user_key(ctx)
    if not key:
        return {"ok": True, "text": ""}
    if owner_person:
        migrate_owner(key)
    elif not g["open"] and not (in_group and publish_group_on(ctx, g)):
        # 没开放: 只有主人能用(本群单独开的群除外); 显式查状态同上给通用提示
        if arg in ("状态", "status"):
            return {"ok": True, "text": mention + "投稿功能当前还没开放"
                    "（默认关），主人私信 /投稿 状态 看状态；开放后群里也能用。"}
        return {"ok": True, "text": ""}
    if key in g["banned"]:
        return {"ok": True, "text": mention + "你的投稿功能已被主人封禁, 不能用。"}
    cfg = load_config(key)
    if not owner_person:
        # 浏览器类主人专属: 群友群里/私信开关投稿不露不生效;
        # 主人群里发指令生效(菜单/状态页仍显示群里同款不露专属行)
        _first = re.split(r"[,，+\s]", arg, 1)[0].strip().lower() if arg else ""
        _sw = re.match(r"(\S+?)\s*(开|关|on|off)$", arg, re.I)
        _tgt = _ALIAS.get(_first) or (_ALIAS.get(_sw.group(1).lower())
                                      if _sw else None)
        if _tgt in BROWSER_PLATFORMS:
            return {"ok": True, "text": ""}
    if not owner_person and not cfg.get("risk_confirmed") and arg not in ("确认绑定", "取消绑定", "绑定码") and not arg.startswith(("资源", "资源列表")):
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
        return {"ok": True, "text": mention + gen_bind_code(ctx, key, owner=owner)}
    # 主人管理指令
    # 开放开关: /投稿 开|关(裸开/关=全局开放, 平台名+开/关=平台开关不撞)。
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
        for r in [x for x in recs if owner_person or x.get("platform") not in BROWSER_PLATFORMS][-10:]:
            lines.append(f"- {PLATFORMS[r['platform']]['name']} {r['status']} {r['title'][:30]}")
        return {"ok": True, "text": mention + "\n".join(lines)}
    if arg.startswith(("资源列表", "资源")):
        _rest = arg[4:].strip() if arg.startswith("资源列表") else arg[2:].strip()
        if not _rest:
            return {"ok": True, "text": mention + resources_text(key)}
        _m = MEDIA_ALIAS.get(_rest.lower())
        if not _m:
            return {"ok": True, "text": mention + "格式: /投稿 资源 [视频|图片|音频], "
                    "不带类型列三类最近几条。"}
        return {"ok": True, "text": mention + resources_text(key, _m)}
    if arg in ("确认绑定", "取消绑定"):
        # 只认发起扫码的账号: 待确认存在本人目录, 别人发只动自己的(没有就明说)
        pend = _pending_bind(key)
        if not pend:
            return {"ok": True, "text": mention + "你没有待确认的B站绑定(可能已确认/已超时清掉)。"
                    "要绑发 /投稿 B站 开 扫码。"}
        if arg == "取消绑定":
            _clear_bili_login(key)
            return {"ok": True, "text": mention + "已取消绑定并清掉登录态。不是你扫的就对了, "
                    "要绑自己的发 /投稿 B站 开 重新扫。"}
        try:
            os.remove(_pending_bind_path(key))
        except OSError:
            pass
        nick = pend.get("nickname") or "昵称没取到"
        return {"ok": True, "text": mention + ("B站绑定已确认生效, 可以投稿了。" if in_group else f"B站账号({nick})已确认绑定生效, 可以投稿了。")}
    if not arg or arg in ("状态", "status"):
        return {"ok": True, "text": mention + status_text(key, owner, group=in_group)}
    # 平台开关: /投稿 B站 开|关(平台名+开/关; 平台名 alone=投稿,
    # 私信裸开/关=全局, 群里开/关/默认=本群)。旧 /投稿 开关 B站 开
    # 不保留兼容, 只回新写法提示不生效。
    if arg.startswith("开关"):
        return {"ok": True, "text": mention + "写法简化了: 平台开关发 /投稿 B站 开 或 /投稿 B站 关(不用带「开关」)。"
                "平台: B站/Pixiv/" + ("抖音/快手/" if owner else "")
                + "小红书/YouTube/niconico/5sing"
                + ("/汽水音乐/网易云音乐人/QQ音乐人" if owner else "")}
    m = re.match(r"(\S+?)\s*(开|关|on|off)$", arg, re.I)
    if m and m.group(1).lower() in _ALIAS and len(arg.split()) <= 2:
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
        if k in COOKIE_PLATFORMS and on and not has_cookie(key, k):
            text += (f"\n{PLATFORMS[k]['name']} 登录: cookie 走邮件登记"
                     f"(/投稿 绑定码 生成码, 主题「投稿登记」正文写 "
                     f"{PLATFORMS[k]['name']}: cookie名=值; 一封可带多平台)"
                     "或自己填本地文件"
                     + ("" if in_group else f" {cookie_path(key, k)}")
                     + ' 格式 {"cookie名": "你的值"}(0600 不入仓), 不要发聊天里。')
        if k in BROWSER_SPECS and on:
            env = ensure_browser_env()
            text += "\n" + env["text"]
            text += (f"\n{k and PLATFORMS[k]['name']}走浏览器自动化打开后台投稿"
                     f"(风险{PLATFORMS[k]['risk']}); "
                     + PLATFORMS[k].get("manual_step", ""))
        if k == "youtube" and on and not os.path.exists(upath(key, "youtube_oauth.json")):
            text += ("\nYouTube 登录: 自备 Google Cloud 项目开通 Data API v3, "
                     "youtube.upload 授权拿 refresh_token, 凭证自己填本地文件"
                     + ("" if in_group else f" {upath(key, 'youtube_oauth.json')}")
                     + ' 格式 {"client_id":"…","client_secret":"…",'
                       '"refresh_token":"…"}(0600 不入仓, 不要发聊天里)。')
        if k == "bilibili" and not on:
            text += "\n(biliup 和你的登录态保留, 只是停用)"
        return {"ok": True, "text": mention + text}
    if arg.startswith("预览"):
        video, cover, title, desc, tags = _parse_pkg_arg(arg[2:].strip())
        if not video:
            return {"ok": True, "text": "格式: /投稿 预览 [文件路径] | 标题 | 标签1,标签2(路径可不带, 默认最近产出)"}
        pkg = make_package(video, cover, title, desc, tags, key)
        return {"ok": True, "text": mention + preview_text(pkg, [k for k in PLATFORMS if owner_person or k not in BROWSER_PLATFORMS])}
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
        _tg = [t for t in pend["targets"] if owner_person or t not in BROWSER_PLATFORMS]
        if not _tg:
            return {"ok": True, "text": ""}
        _skip = list(pend.get("skipped") or [])
        if not owner_person:  # 每日上限按条计: 一键几家算几条, 超的跳过
            _remain = max(0, g["daily_limit"] - today_count(load_records(key)))
            if len(_tg) > _remain:
                _skip += [f"{PLATFORMS[t]['name']}: 跳过(今日上限 {g['daily_limit']} 条已满)"
                          for t in _tg[_remain:]]
                _tg = _tg[:_remain]
            if not _tg:
                return {"ok": True, "text": mention + "\n".join(_skip)}
        _txt = publish(pkg, _tg, key=key)
        if _skip:
            _txt += "\n" + "\n".join(_skip)
        if not owner_person:
            cfg = load_config(key)
            cfg["last_publish_ts"] = int(time.time())
            if "没投" in _txt or "报错" in _txt:
                cfg["fail_until"] = int(time.time()) + FAIL_COOLDOWN
            _save(upath(key, "config.json"), cfg)
        return {"ok": True, "text": mention + _txt}
    # 一键多平台简写: /投稿 视频|音频|图片 [记录N|路径|类型] [| 标题 | 标签]
    # 投该类所有已开+已登录平台, 默认最近对应资源; 没标题先预览汇总确认。
    # /投稿 一键 视频 旧写法保留兼容, 示例只写简写。
    if arg.startswith("一键") or re.match(r"(视频|音频|图片|图)(\s|\||$)", arg):
        _rest = arg[2:].strip() if arg.startswith("一键") else arg
        _m = re.match(r"(视频|音频|图片|图|video|audio|image)\s*(.*)$", _rest, re.I | re.S)
        if not _m:
            return {"ok": True, "text": mention + "格式: /投稿 视频(或 音频/图片)"
                    " [| 标题 | 标签1,标签2]; 投该类已开+已登录的全部平台, "
                    "默认取最近对应产出, 没带标题先预览确认。"}
        _media = MEDIA_ALIAS[_m.group(1).lower()]
        _rest2 = _m.group(2).strip()
        if _rest2.startswith("|"):
            _rest2 = "最近 " + _rest2
        video, cover, title, desc, tags = _parse_pkg_arg(_rest2)
        if (video and not title and video not in KIND_TOKENS
                and not re.match(r"(最近|最新|last|记录\d+|第\d+[张个首]?)$", video, re.I)
                and not os.path.exists(video)):
            title, video = video, "最近"  # /投稿 视频 我的标题
        if not video:
            video = "最近"
        _all = [k for k, v in PLATFORMS.items() if v["media"] == _media]
        video, default_title, note = resolve_media(key, video, _all)
        if not video:
            return {"ok": True, "text": mention + note}
        if not os.path.exists(video):
            return {"ok": True, "text": mention + f"成片文件不存在: {video}, 没投。"}
        cfg = load_config(key)
        eligible, skipped = _oneclick_plan(key, _media, owner_person, cfg)
        _label = {"video": "视频", "audio": "音频", "image": "图片"}[_media]
        if not eligible:
            return {"ok": True, "text": mention + f"【一键{_label}】没有已开+已登录的平台, 没投。\n"
                    + "\n".join(skipped)}
        if not title:
            _t = default_title or os.path.splitext(os.path.basename(video))[0]
            pkg = make_package(video, cover, _t, desc, tags, key)
            cfg["pending_publish"] = {"targets": eligible, "video": video,
                                      "title": _t, "tags": tags,
                                      "skipped": skipped, "oneclick": _media}
            _save(upath(key, "config.json"), cfg)
            return {"ok": True, "text": mention + preview_text(pkg, eligible)
                    + (f"\n({note})" if note else "")
                    + ("\n" + "\n".join(skipped) if skipped else "")
                    + f"\n确认投这 {len(eligible)} 家发 /投稿 确认; "
                      f"改标题重发: /投稿 {_label} | 你的标题 | 标签"}
        if not owner_person:
            now = int(time.time())
            if cfg.get("fail_until", 0) > now:
                return {"ok": True, "text": mention + f"上次投稿失败还在冷却, 约{(cfg['fail_until']-now+59)//60}分钟后再试。"}
            if now - cfg.get("last_publish_ts", 0) < MIN_INTERVAL:
                return {"ok": True, "text": mention + "投太快了, 间隔一分钟再投下一条。"}
            _remain = max(0, g["daily_limit"] - today_count(load_records(key)))
            if _remain <= 0:
                return {"ok": True, "text": mention + f"今天已投满 {g['daily_limit']} 条(每人每日上限), 明天再投。"}
            if len(eligible) > _remain:  # 上限按条计, 超的跳过不整批拒
                skipped += [f"{PLATFORMS[t]['name']}: 跳过(今日上限 {g['daily_limit']} 条, 这批只投前 {_remain} 家)"
                            for t in eligible[_remain:]]
                eligible = eligible[:_remain]
        pkg = make_package(video, cover, title, desc, tags, key)
        text = publish(pkg, eligible, key=key)
        if note:
            text = f"({note})\n" + text
        if skipped:
            text += "\n" + "\n".join(skipped)
        if not owner_person:
            cfg = load_config(key)
            cfg["last_publish_ts"] = int(time.time())
            if "没投" in text or "报错" in text:
                cfg["fail_until"] = int(time.time()) + FAIL_COOLDOWN
            _save(upath(key, "config.json"), cfg)
        return {"ok": True, "text": mention + text}
    # 平台名作子命令直接投: /投稿 Pixiv [文件|标题|标签], 不带文件默认
    # 最后一张; 平台名+开/关已在上面作平台开关, 这里平台名 alone/带文件=投稿。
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
        if not owner_person:
            targets = [t for t in targets if t not in BROWSER_PLATFORMS]
            if not targets:
                return {"ok": True, "text": ""}
        if not targets:
            return {"ok": True, "text": "格式: /投稿 Pixiv(不带文件默认投最后生成的图)"
                    " 或 /投稿 B站 文件路径 | 标题 | 标签1,标签2(路径可不带默认最近产出, 多平台逗号隔开)"}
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
    globals()["_BROWSER_INSTALLER"] = lambda: {"ok": True, "text": "浏览器自动化环境已装(mock)。"}
    okey = user_key(owner)
    # 默认全关
    cfg = load_config()
    assert not any(cfg["enabled"].values()), cfg
    # 群里不露状态页, 显式查状态只回通用未开放提示
    assert "还没开放" in cmd({"is_owner": True, "group_kind": "group"}, "状态")["text"]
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
    r = cmd(owner, "抖音 开")["text"]
    assert "已开" in r and "风险高" in r, r
    # 开了抖音走浏览器自动化: 没 cookie 明说邮件登记(不假装)
    assert "浏览器自动化" in r and "风险高" in r, r
    r = cmd(owner, f"抖音 {video} | 示例标题")["text"]
    assert "没投成" in r and "投稿登记" in r and "骨架" not in r, r
    cmd(owner, "抖音 关")
    # 简化开关: 旧写法不生效只提示新写法; 粘连 B站开 也认(此处抖音关)
    r = cmd(owner, "开关 抖音 开")["text"]
    assert "写法简化了" in r and not load_config(okey)["enabled"]["douyin"], r
    r = cmd(owner, "抖音开")["text"]
    assert "已开" in r and load_config(okey)["enabled"]["douyin"], r
    cmd(owner, "抖音 关")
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
    r = cmd(owner, "B站 开")["text"]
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
        f.write("登录超时(5分钟没扫), 重新发 /投稿 B站 开 再试")
    # 超时提示进状态页
    assert "登录超时" in status_text(okey, True)
    # ---- 分人/开放开关 ----
    alice = {"group_kind": "c2c", "uid": "aliceuid", "platform": "qq"}
    bob = {"group_kind": "c2c", "uid": "bobuid", "platform": "tg"}
    akey, bkey = user_key(alice), user_key(bob)
    assert akey != bkey and akey != okey
    # 默认关: 他人查状态只回通用未开放提示, 不露状态页
    assert "还没开放" in cmd(alice, "状态")["text"]
    assert "还没开放" in cmd({"group_kind": "group", "uid": "aliceuid"}, "状态")["text"]
    # 主人开放: 新写法 /投稿 开
    r = cmd(owner, "开")["text"]; assert "开放给所有人" in r, r
    assert load_global()["open"]
    # 开放后群里全流程: 未确认风险先弹风险, 确认后群里出本人状态页
    galice0 = {"group_kind": "group", "uid": "aliceuid", "platform": "qq",
               "raw_id": "aliceopenid123"}
    r = cmd(galice0, "")["text"]
    assert "风险提示" in r, r
    r = cmd({"group_kind": "group", "uid": "aliceuid"}, "B站 开")["text"]
    assert "风险提示" in r, r
    # 首次风险确认流程
    r = cmd(alice, "状态")["text"]; assert "风险提示" in r and "确认风险" in r, r
    r = cmd(alice, f"B站 {video} | x")["text"]; assert "风险提示" in r, r
    r = cmd(alice, "确认风险")["text"]; assert "已启用" in r, r
    r = cmd(alice, "状态")["text"]; assert "多平台投稿" in r and "今日已投" in r, r
    # 群里状态页只显示本人, 不露主人专属行; 预览/记录群里可用
    r = cmd(galice0, "")["text"]
    assert "多平台投稿" in r and "开放给所有人" not in r and "/投稿 上限" not in r, r
    _pv = cmd(galice0, f"预览 {video} | 示例标题")["text"]
    assert "dry-run" in _pv and "抖音" not in _pv and "汽水" not in _pv, _pv
    assert "投稿记录" in cmd(galice0, "记录")["text"]
    # 浏览器类主人专属: 群友群里/私信不露不生效; 主人群里发指令生效
    # (菜单/状态页仍群里同款不露专属行, 见下 gowner 状态断言)
    for _ctx in (galice0, alice):
        for _a in ("抖音 开", "快手 开", "汽水音乐 开", "网易云音乐人 开",
                   "QQ音乐人 开", f"抖音 {video} | 示例标题", "抖音"):
            assert cmd(_ctx, _a)["text"] == "", (_ctx, _a)
    _gown = {"group_kind": "group", "uid": "owneruid", "is_owner": True, "raw_id": "o1"}
    assert "已开" in cmd(_gown, "抖音 开")["text"]
    assert load_config(okey)["enabled"]["douyin"]
    assert "没投成" in cmd(_gown, f"抖音 {video} | 示例标题")["text"]  # 没cookie明说, 指令生效
    cmd(_gown, "抖音 关")
    assert not load_config(okey)["enabled"]["douyin"]
    assert not load_config(akey)["enabled"]["douyin"]
    assert "签名+设备指纹比较毒" in r and "主人专属不开放群里" in r, r
    assert "抖音关" not in r and "汽水音乐关" not in r, r
    _st_alice = cmd(alice, "状态")["text"]
    assert "B站" in _st_alice and "签名+设备指纹比较毒" in _st_alice \
        and "入驻实名+版权/签约短信" in _st_alice, _st_alice
    _st_owner = cmd(owner, "状态")["text"]
    assert "抖音" in _st_owner and "主人私信专属" in _st_owner \
        and "机子浏览器" in _st_owner and "纯本地跑不了" in _st_owner, _st_owner
    assert "抖音" not in cmd(alice, "绑定码")["text"]
    assert "抖音" in cmd(owner, "绑定码")["text"]
    _c = load_config(akey); _c.pop("fail_until", None); _c.pop("last_publish_ts", None); _save(upath(akey, "config.json"), _c)
    # 上限/汇总/封禁群里不露不生效; 裸关群里=管本群(新口径, 全局不变)
    gowner = {"group_kind": "group", "uid": "owneruid", "is_owner": True}
    assert "本群投稿已关" in cmd(gowner, "关")["text"] and load_global()["open"]
    assert "本群投稿已开" in cmd(gowner, "开")["text"]
    for a in ("上限 9", "汇总", "封禁 xxxxxxxx"):
        assert cmd(gowner, a)["text"] == "", a
    assert load_global()["open"] and load_global()["daily_limit"] == 3
    r = cmd(gowner, "状态")["text"]
    assert "多平台投稿" in r and "开放给所有人" not in r, r
    # 图片菜单标题区只放短标题, 副信息在正文首行(防右边缘裁切)
    assert r.splitlines()[0] == "【多平台投稿】", r.splitlines()[0]
    assert "默认全关" in r.splitlines()[1], r.splitlines()[1]
    assert len(r.splitlines()) <= 24 and "视频:" in r and "骨架" not in r, r
    assert "/投稿 B站 音频" in r and "音频适配器未接通" in r, r
    # 分人隔离(接口类): alice 开 Pixiv 不影响 bob/owner
    cmd(alice, "Pixiv 开")
    assert load_config(akey)["enabled"]["pixiv"]
    assert not load_config(bkey)["enabled"]["pixiv"]
    cmd(alice, "Pixiv 关")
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
    assert "还没开放" in cmd(alice, "状态")["text"]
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
    r = cmd(owner, "Pixiv 开")["text"]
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
    r = cmd(owner, "5sing 开")["text"]
    assert "风险中" in r and "5sing_cookies.json" in r, r
    r = cmd(owner, "5sing")["text"]
    assert "dry-run" in r and "现编一首" in r, r
    r = cmd(owner, "确认")["text"]
    assert "没投成" in r and "5sing_cookies.json" in r, r
    pkg5 = make_package(aud, "", "歌名", "", ["原创"])
    assert "AI合成" in pkg5["platforms"]["5sing"]["tags"]
    # 汽水/网易云/QQ音乐人浏览器自动化: 默认关风险高, 没 cookie 明说登记+入驻
    for plat in ("汽水音乐", "网易云音乐人", "QQ音乐人"):
        r = cmd(owner, f"{plat} 开")["text"]
        assert "风险高" in r and "浏览器自动化" in r and "入驻" in r, (plat, r)
        r = cmd(owner, f"{plat} | 歌名")["text"]
        assert "没投成" in r and "投稿登记" in r and "骨架" not in r, (plat, r)
        cmd(owner, f"{plat} 关")
    # B站音频参数: 取最近音频, 适配器未接通明说(先开B站开关)
    cmd(owner, "B站 开")
    r = cmd(owner, "B站 音频 | 音频标题")["text"]
    assert "音频" in r and "未接通" in r and "不假装" in r, r
    cmd(owner, "B站 关")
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
    cmd(alice, "B站 开")  # 已装biliup+待确认: 回确认提示不重扫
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
        # 群里发 B站 开: 二维码直接回群里(私信不通路径)
        r = cmd(galice, "B站 开")["text"]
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
    assert "还没开放" in cmd(gq, "状态")["text"]  # 分群关不露
    assert "多平台投稿" in cmd(gq2, "状态")["text"]  # 别群不受影响
    assert "多平台投稿" in cmd(alice, "状态")["text"]  # 私信照用
    r = cmd(owner, "群开关 萌群 关")["text"]
    assert "撞了" in r and "示例萌群分群" in r, r
    r = cmd(owner, "群开关 不存在的群 关")["text"]
    assert "没找到" in r, r
    # 群里发群开关不露不生效; 非主人私信不生效
    assert cmd({**gq2, "is_owner": True}, "群开关 示例萌群 开")["text"] == ""
    assert "还没开放" in cmd(gq, "状态")["text"]
    # 全局关全不露, 分群设置保留; 重开总闸分群关仍关
    cmd(owner, "关")
    assert "还没开放" in cmd(gq2, "状态")["text"]
    assert load_global()["group_off"], "全局关分群设置应保留"
    r = cmd(owner, "开")["text"]
    assert "分群单独关" in r, r
    assert "还没开放" in cmd(gq, "状态")["text"] and "多平台投稿" in cmd(gq2, "状态")["text"]
    # 开回来恢复
    r = cmd(owner, "群开关 示例萌群 默认")["text"]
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
        cmd(owner, "群开关 示例萌群 默认")
    except ImportError:
        pass

    # ---- 新开关口径: 群里开/关/默认管本群, 群里不管全局 ----
    _gadmin = {**gq, "uid": "adminuid", "is_admin": True, "raw_id": "adm1"}
    r = cmd(_gadmin, "关")["text"]; assert "本群单独关" in r, r
    assert "还没开放" in cmd(gq, "状态")["text"] and load_global()["open"]
    assert cmd(gq, "开")["text"] == "" and cmd(gq, "默认")["text"] == ""  # 群友不生效
    assert "还没开放" in cmd(gq, "状态")["text"]
    r = cmd(_gadmin, "默认")["text"]; assert "跟随全局" in r, r
    assert "多平台投稿" in cmd(gq, "状态")["text"]  # 全局开, 默认跟随开
    r = cmd(_gadmin, "全局 关")["text"]; assert "群里不管全局" in r and load_global()["open"], r
    cmd(owner, "关")  # 私信管全局
    assert "还没开放" in cmd(gq, "状态")["text"]  # 默认跟随全局关
    r = cmd(_gadmin, "开")["text"]; assert "本群单独开" in r, r
    assert "多平台投稿" in cmd(gq, "状态")["text"]  # 本群开覆盖全局关
    r = cmd(_gadmin, "默认")["text"]; assert "跟随全局" in r, r
    assert "还没开放" in cmd(gq, "状态")["text"]
    cmd(owner, "开")
    assert "开|关|默认" in cmd(gq, "状态")["text"]  # 状态页新示例
    assert "私信管全局" in cmd(owner, "状态")["text"]
    try:
        import diss as _diss
        assert "/投稿" not in _diss.render_exclusive(owner=True)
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
    # ---- 通用基座 + 浏览器自动化平台(2026-12-28) ----
    # payload 拼装: 各平台 AI 标注
    _pkg = make_package(vid2, "", "示例歌", "说明", ["原创"])
    for _plat in ("douyin", "kuaishou", "xiaohongshu", "qishui",
                  "netease_musician", "qq_musician", "youtube"):
        _pay = platform_payload(_plat, _pkg)
        assert _pay["ai_declaration"] or _pay.get("contains_synthetic_media"), _plat
        assert any("AI" in t for t in _pay["tags"]) or _plat == "youtube", _plat
    assert youtube_payload(_pkg, okey)["status"]["containsSyntheticMedia"] is True
    # 浏览器自动化五平台: 状态标浏览器+风险高不标骨架; payload 带流程
    for _plat in ("douyin", "kuaishou", "qishui", "netease_musician",
                  "qq_musician"):
        assert PLATFORMS[_plat]["risk"] == "高"
        assert "浏览器" in _plat_tag(_plat, load_config(okey))
        _pay = platform_payload(_plat, _pkg)
        assert _pay["browser_url"] and _pay["browser_steps"], _pay
        assert _pay["manual_step"], _pay
    assert "骨架" not in status_text(okey)
    # mock 浏览器流程: 五平台 cookie 注入+步骤拼装, 成功回提交
    _browser_calls = []
    def _mock_browser(platform, pkg, key, spec, cookies):
        _browser_calls.append((platform, spec["url"], dict(cookies)))
        pay = platform_payload(platform, pkg)
        assert pay["ai_declaration"] and pay["browser_steps"], pay
        return {"ok": True, "text": f"{PLATFORMS[platform]['name']}投稿已提交"
                "(浏览器自动化, 已带 AI 标注, 审核中)。"}
    globals()["_BROWSER_TRANSPORT"] = _mock_browser
    try:
        for _plat in ("douyin", "kuaishou", "qishui", "netease_musician",
                      "qq_musician"):
            _save(cookie_path(okey, _plat), {"sessionid": "fake-" + _plat})
            _r = publish_browser(_plat, _pkg, okey)
            assert _r["ok"] and "浏览器自动化" in _r["text"], _r
        assert len(_browser_calls) == 5, _browser_calls
        assert all(c[2].get("sessionid", "").startswith("fake-")
                   for c in _browser_calls), _browser_calls
        # 音乐人停签约短信: 明说需本人配合不假装成功
        globals()["_BROWSER_TRANSPORT"] = lambda platform, pkg, key, spec, cookies: {
            "ok": False, "text": f"{PLATFORMS[platform]['name']}已自动传完音频"
            "并填好文案, 停在签约/版权材料这一步: 签约短信验证码需本人"
            "收码确认, 没假装投稿成功。"}
        _r = publish_browser("qishui", _pkg, okey)
        assert not _r["ok"] and "本人" in _r["text"] and "没假装" in _r["text"], _r
    finally:
        globals()["_BROWSER_TRANSPORT"] = None
    # 邮件登记扩到全部 cookie 平台: 一封多平台落文件 0600 不串人
    r = cmd(bob, "绑定码")["text"]
    _code2 = re.search(r"绑定码 ([A-Z0-9]{6})", r).group(1)
    ok, note, _ = register_from_mail(
        "投稿登记",
        f"绑定码 {_code2}\n小红书: web_session=fake-ws; a1=" + "a" * 40 +
        "\n抖音: sessionid=fake-dy\n汽水音乐: sid=fake-qs",
        "b@example.com")
    assert ok and "小红书" in note and "抖音" not in note and "fake" not in note, note
    assert has_cookie(bkey, "xiaohongshu") and not has_cookie(bkey, "douyin")
    assert not has_cookie(bkey, "qishui")
    assert oct(os.stat(cookie_path(bkey, "xiaohongshu")).st_mode)[-3:] == "600"
    # YouTube 真上传路径 mock: refresh 换令牌->开会话->PUT->id
    _save(upath(okey, "youtube_oauth.json"),
          {"client_id": "cid", "client_secret": "sec", "refresh_token": "rt"})
    _calls = []
    def _mock_yt(method, url, headers, data, timeout):
        _calls.append((method, url))
        if "oauth2.googleapis.com" in url:
            return 200, {}, json.dumps({"access_token": "at"}).encode()
        if "uploadType=resumable" in url:
            assert headers.get("Authorization") == "Bearer at"
            return 200, {"location": "https://upload.example/session"}, b""
        assert url == "https://upload.example/session" and method == "PUT"
        return 201, {}, json.dumps({"id": "vid123"}).encode()
    globals()["_HTTP_TRANSPORT"] = _mock_yt
    try:
        _r = publish_youtube(_pkg, okey)
        assert _r["ok"] and "youtu.be/vid123" in _r["text"], _r
        assert len(_calls) == 3, _calls
    finally:
        globals()["_HTTP_TRANSPORT"] = None
    # 小红书实验接口 mock: permit->PUT->建笔记, 签名头带上
    _xhs_calls = []
    def _mock_xhs(method, url, headers, data, timeout):
        _xhs_calls.append((method, url, headers))
        if "permit" in url:
            assert headers.get("x-s") and headers.get("x-t"), headers
            return 200, {}, json.dumps({"data": {"uploadTempPermits": [
                {"token": "tok", "fileIds": ["fid1"]}]}}).encode()
        if method == "PUT":
            assert headers.get("X-Cos-Security-Token") == "tok"
            return 200, {}, b""
        assert "sns/v2/note" in url and headers.get("x-s")
        assert "AI生成" in data.decode()
        return 200, {}, json.dumps({"code": 0, "success": True}).encode()
    globals()["_HTTP_TRANSPORT"] = _mock_xhs
    try:
        _r = publish_xiaohongshu(make_package(img2, "", "示例图", "", ["原创"]), bkey)
        assert _r["ok"] and "小红书" in _r["text"], _r
        assert len(_xhs_calls) == 3, _xhs_calls
    finally:
        globals()["_HTTP_TRANSPORT"] = None
    # 小红书没 cookie 明说邮件登记; 状态页 cookie 汇总
    _r = publish_xiaohongshu(_pkg, okey)
    assert not _r["ok"] and "投稿登记" in _r["text"], _r
    assert "cookie 登录" in status_text(bkey) and "小红书已放" in status_text(bkey)
    # ---- niconico 实验适配器 ----
    assert PLATFORMS["niconico"]["media"] == "video"
    assert not PLATFORMS["niconico"]["default_on"]
    assert "中-高" in PLATFORMS["niconico"]["risk"]
    _npay = niconico_payload(make_package(vid2, "", "示例動画", "説明",
                                         ["歌ってみた"] * 9))
    assert "AI生成" in _npay["tags"] and len(_npay["tags"]) <= 6, _npay
    assert "AI生成" in _npay["detail"], _npay
    # 没 cookie 明说邮件登记; 状态页含 niconico
    _r = publish_niconico(_pkg, okey)
    assert not _r["ok"] and "投稿登记" in _r["text"], _r
    assert "niconico" in status_text(okey)
    # 邮件登记 niconico 行落文件 0600 不串人
    r = cmd(alice, "绑定码")["text"]
    assert "niconico: user_session" in r, r
    _code3 = re.search(r"绑定码 ([A-Z0-9]{6})", r).group(1)
    ok, note, _ = register_from_mail(
        "投稿登记", f"绑定码 {_code3}\nniconico: user_session=fake-nico",
        "a@example.com")
    assert ok and "niconico" in note and "fake" not in note, note
    assert has_cookie(akey, "niconico") and not has_cookie(bkey, "niconico")
    assert oct(os.stat(cookie_path(akey, "niconico")).st_mode)[-3:] == "600"
    # mock 全流程: 建投稿->分片URL->qqfile分片->done->元数据带AI标签
    _nico_calls = []
    def _mock_nico(method, url, headers, data, timeout):
        _nico_calls.append((method, url))
        assert "user_session=fake-nico" in headers.get("Cookie", ""), headers
        assert headers.get("X-Request-With") == "N-garage", headers
        if url.endswith("/v2/videos"):
            return 201, {}, json.dumps({"meta": {"status": 201}, "data": {
                "id": 123, "videoId": "sm123"}}).encode()
        if url.endswith("/upload-chunk-stream"):
            return 201, {}, json.dumps({"meta": {"status": 201}, "data": {
                "url": "/v2/videos/123/file/chunks", "token": "t"}}).encode()
        if "?done" in url:
            return 200, {}, json.dumps({"success": True}).encode()
        if "/file/chunks" in url:
            assert b'name="qqfile"' in data and b"qqpartindex" in data, data[:200]
            return 200, {}, json.dumps({"success": True}).encode()
        assert url.endswith("/v2/videos/123"), url
        assert "AI生成" in data.decode(), data[:200]
        return 200, {}, json.dumps({"meta": {"status": 200}}).encode()
    globals()["_HTTP_TRANSPORT"] = _mock_nico
    try:
        _r = publish_niconico(make_package(vid2, "", "示例動画", "", ["原创"]), akey)
        assert _r["ok"] and "nicovideo.jp/watch/sm123" in _r["text"], _r
        assert len(_nico_calls) == 5, _nico_calls
    finally:
        globals()["_HTTP_TRANSPORT"] = None
    # ---- 一键多平台(分视频/音频/图片, mock 汇总) ----
    assert "/投稿 视频|图片|音频" in status_text(okey) and "成片路径" not in status_text(okey)
    assert "/投稿 一键" not in status_text(okey)
    # alice 图片类: Pixiv 开+cookie(已登记 niconico 不算图), 小红书没开 -> 跳过报原因
    _c = load_config(akey); _c["enabled"]["pixiv"] = True
    _c.pop("fail_until", None); _c.pop("last_publish_ts", None)
    _save(upath(akey, "config.json"), _c)
    _save(cookie_path(akey, "pixiv"), {"PHPSESSID": "fake-px"})
    _save(upath(akey, "records.json"), {"items": []})
    image_records.register("aliceuid", "qq", "一键示例图", img2, "私信")
    _http_calls = []
    def _mock_px(method, url, headers, data, timeout):
        _http_calls.append(url)
        if "upload" in url:
            return 200, {}, json.dumps({"error": False, "body": {"illust_id": 42}}).encode()
        return 200, {}, b'<meta name="csrf-token" content="tok123">' 
    globals()["_HTTP_TRANSPORT"] = _mock_px
    try:
        # 没标题先预览汇总确认, 不真投
        r = cmd(alice, "图片")["text"]
        assert "dry-run" in r and "Pixiv" in r and "小红书: 跳过(没开" in r and "/投稿 确认" in r, r
        assert not _http_calls, _http_calls
        r = cmd(alice, "确认")["text"]
        assert "Pixiv" in r and "小红书: 跳过" in r, r
        # 带标题直投; 同文件防重投
        _c = load_config(akey); _c.pop("last_publish_ts", None); _c.pop("fail_until", None)
        _save(upath(akey, "config.json"), _c)
        r = cmd(alice, "一键 图片 | 一键示例图 | 原创")["text"]  # 旧写法兼容
        assert "不重投" in r and "小红书: 跳过(没开" in r, r
    finally:
        globals()["_HTTP_TRANSPORT"] = None
    # 群友一键视频: 浏览器平台跳过报主人专属; 接口类没开/没登录逐个报
    r = cmd(galice0, f"视频 {video} | 示例视频")["text"]
    assert "抖音: 跳过(浏览器主人专属" in r and "快手: 跳过(浏览器主人专属" in r, r
    assert "B站: 跳过" in r and "YouTube: 跳过" in r, r
    # 主人群里一键视频: 浏览器平台生效参与(开+cookie mock 成功), 菜单仍群版
    _c = load_config(okey); _c["enabled"]["douyin"] = True
    _save(upath(okey, "config.json"), _c)
    _save(cookie_path(okey, "douyin"), {"sessionid": "fake-dy2"})
    globals()["_BROWSER_TRANSPORT"] = _mock_browser
    try:
        r = cmd(_gown, f"视频 {video} | 主人群一键")["text"]
        assert "抖音投稿已提交" in r and "浏览器主人专属" not in r, r
        assert "快手: 跳过(没开" in r, r
    finally:
        globals()["_BROWSER_TRANSPORT"] = None
        _c = load_config(okey); _c["enabled"]["douyin"] = False
        _save(upath(okey, "config.json"), _c)
    # 一家失败不中断: publish 异常平台后继续
    _orig_adapter = globals()["adapter"]
    globals()["adapter"] = lambda k, pkg, key: (_ for _ in ()).throw(RuntimeError("boom")) if k == "pixiv" else {"ok": True, "text": f"{PLATFORMS[k]['name']} ok"}
    try:
        _c = load_config(akey); _c["enabled"]["xiaohongshu"] = True
        _save(upath(akey, "config.json"), _c)
        _save(cookie_path(akey, "xiaohongshu"), {"web_session": "fake", "a1": "a" * 40})
        _img3 = os.path.join(tmp, "pic3.png")
        with open(_img3, "wb") as f:
            f.write(b"fake-png3")
        r = publish(make_package(_img3, "", "失败不中断", "", []), ["pixiv", "xiaohongshu"], key=akey)
        assert "Pixiv 没投成" in r and "小红书 ok" in r, r
    finally:
        globals()["adapter"] = _orig_adapter
    # 一键音频分拣: 5sing 接口类, 音乐人浏览器主人专属(群友跳过/主人参与判定)
    _el, _sk = _oneclick_plan(akey, "audio", False, load_config(akey))
    assert any("汽水音乐: 跳过(浏览器主人专属" in x for x in _sk), _sk
    assert "5sing" not in _el  # alice 没开 5sing
    _el2, _sk2 = _oneclick_plan(okey, "audio", True, load_config(okey))
    assert not any("浏览器主人专属" in x for x in _sk2), _sk2

    # ---- 资源列表(只看自己的, 序号=记录N) ----
    assert "/投稿 资源 视频|图片|音频" in status_text(okey)
    r = cmd(alice, "资源 图片")["text"]
    assert "【你的图片资源】" in r and "1. " in r and "一键示例图" in r, r
    r = cmd(alice, "资源")["text"]
    assert "【你的资源】" in r and "视频:" in r and "图片:" in r and "音频:" in r, r
    r = cmd(alice, "资源列表 音频")["text"]
    assert "【你的音频资源】" in r, r
    r = cmd(alice, "资源 乱写")["text"]
    assert "格式: /投稿 资源" in r, r
    _carol = {"group_kind": "c2c", "uid": "caroluid", "platform": "qq"}
    _ck = user_key(_carol)
    _cc = load_config(_ck); _cc["risk_confirmed"] = True
    _save(upath(_ck, "config.json"), _cc)
    r = cmd(_carol, "资源 图片")["text"]
    assert "还没有图片产出记录" in r and "一键示例图" not in r, r  # 不串人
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
