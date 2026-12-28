#!/usr/bin/env python3
"""本地多平台批量投稿 (2026-12-28): 创作产出(唱歌PV/动态漫等)一键投多平台。

能走接口的走本地接口, 不走网页点击; 没官方接口的平台只留浏览器
自动化骨架并标风险。全部平台默认关、空配置, 抄作业拉下来不会自己动;
只有主人私信能看/能改/能投, 群里不露不生效。

平台分档:
  B站   接口(biliup 社区工具, 扫码登录 cookie 本地存) 风险低-中:
        非官方接口, 平台改版可能失效, 异常投稿频率可能触发风控。
  抖音/快手/小红书 浏览器自动化骨架 风险高: 官方上传需企业资质,
        个人只能模拟网页操作, 有风控/限流/封号风险, 默认关且未接通
        时明说未接通, 不假装能投。
  YouTube 官方 Data API(OAuth) 风险低: 需自备 Google Cloud 项目
        与 OAuth 凭证, 有每日配额, 默认关。

凭证只存本地私有目录 data/publish/(0600)不入仓:
  config.json            平台开关与默认参数(空配置=全关)
  bilibili_cookies.json  biliup 登录态(扫码后由 biliup 写入)
  youtube_oauth.json     YouTube OAuth 凭证(占位, 自己填)
  records.json           投稿队列与结果记录(同文件哈希+平台防重投)
调用: publish.py cmd --ctx '<json>' --arg '<参数>'
      publish.py selftest
输出一行 JSON {ok, text}。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE) if os.path.basename(_HERE) == "core" else _HERE
DATA_DIR = os.environ.get("PUBLISH_DATA_DIR") or os.path.join(_ROOT, "data", "publish")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
RECORDS_PATH = os.path.join(DATA_DIR, "records.json")
BILI_COOKIES = os.path.join(DATA_DIR, "bilibili_cookies.json")
YT_OAUTH = os.path.join(DATA_DIR, "youtube_oauth.json")

# 平台适配器注册表: 方式/风险/默认开关。默认全关, 主人私信逐个开。
PLATFORMS = {
    "bilibili": {
        "name": "B站", "aliases": ["b站", "bilibili", "哔哩哔哩"],
        "method": "接口(biliup 本地命令行)",
        "risk": "低-中",
        "risk_note": "非官方接口(社区工具 biliup), 平台改版可能失效; "
                     "正常频率投稿一般没事, 批量刷投可能触发风控。",
        "default_on": False,
    },
    "douyin": {
        "name": "抖音", "aliases": ["抖音", "douyin"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "官方上传需企业资质, 个人只能模拟网页操作, "
                     "有风控/限流/封号风险。默认关, 开了也先确认能接受风险。",
        "default_on": False,
    },
    "kuaishou": {
        "name": "快手", "aliases": ["快手", "kuaishou"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "官方上传需企业资质, 个人只能模拟网页操作, "
                     "有风控/限流/封号风险。默认关, 开了也先确认能接受风险。",
        "default_on": False,
    },
    "xiaohongshu": {
        "name": "小红书", "aliases": ["小红书", "xiaohongshu", "xhs"],
        "method": "浏览器自动化(骨架, 未接通)",
        "risk": "高",
        "risk_note": "无公开投稿接口, 签名风控强, 模拟网页操作封号风险最高。"
                     "默认关, 开了也先确认能接受风险。",
        "default_on": False,
    },
    "youtube": {
        "name": "YouTube", "aliases": ["youtube", "油管", "yt"],
        "method": "官方 Data API(OAuth, 骨架)",
        "risk": "低",
        "risk_note": "官方接口, 需自备 Google Cloud 项目与 OAuth 凭证, "
                     "有每日上传配额。默认关。",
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
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_config():
    cfg = _load(CONFIG_PATH, {})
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

def make_package(video, cover="", title="", desc="", tags=None):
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
                "tid": load_config()["bilibili"].get("tid", 171),
            },
            "douyin": {"title": (title[:30] + (" " + topics if topics else ""))[:55],
                       "desc": desc},
            "kuaishou": {"title": (title[:30] + (" " + topics if topics else ""))[:55],
                         "desc": desc},
            "xiaohongshu": {"title": title[:20],
                            "desc": (desc + ("\n" + topics if topics else "")).strip()},
            "youtube": {"title": title[:100], "desc": desc, "tags": tags[:15]},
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

def biliup_bin():
    cfg = load_config()
    cand = cfg.get("bilibili", {}).get("biliup_path") or shutil.which("biliup")
    return cand or ""


def bilibili_argv(pkg, dtime=0):
    """拼 biliup upload 参数(不执行)。登录态路径钉死本地私有目录。"""
    v = pkg["platforms"]["bilibili"]
    cfg = load_config()["bilibili"]
    argv = [biliup_bin() or "biliup", "-u", BILI_COOKIES, "upload",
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


def publish_bilibili(pkg, dtime=0):
    if not biliup_bin():
        return {"ok": False, "text": "B站没投成: 本机没装 biliup。"
                "安装方式(自己装, 我不自动装第三方): 从 github.com/biliup/biliup "
                "下 Release 单文件放进 PATH, 或 uv tool install biliup。"
                "装好后扫码登录一次, 登录态存本地私有目录。"}
    if not os.path.exists(BILI_COOKIES):
        return {"ok": False, "text": "B站没投成: 还没扫码登录。"
                f"在终端跑 biliup -u {BILI_COOKIES} login 扫码一次就行, "
                "登录态只存本地私有目录(0600), 不进仓库。"}
    try:
        out = subprocess.run(bilibili_argv(pkg, dtime), capture_output=True,
                             text=True, timeout=1800)
    except Exception as e:
        return {"ok": False, "text": f"B站没投成: biliup 跑不起来({type(e).__name__}), 稍后再试。"}
    tail = (out.stdout + out.stderr).strip()[-500:]
    if out.returncode != 0:
        return {"ok": False, "text": f"B站没投成: biliup 报错, 尾部输出:\n{tail}"}
    return {"ok": True, "text": f"B站投稿已提交(审核中)。biliup 输出尾部:\n{tail}"}


# ---------------- 浏览器自动化/YouTube 骨架 ----------------

def publish_browser_skeleton(key, pkg):
    p = PLATFORMS[key]
    return {"ok": False, "text": f"{p['name']}没投: 浏览器自动化适配器还是骨架, 没接通, "
            f"不假装能投。风险{p['risk']}: {p['risk_note']}"
            "接通前请手动投稿(发布包文案可直接复制)。"}


def publish_youtube(pkg):
    if not os.path.exists(YT_OAUTH):
        return {"ok": False, "text": "YouTube 没投: 还没放 OAuth 凭证。"
                f"自备 Google Cloud 项目开通 YouTube Data API v3, 凭证放 {YT_OAUTH}"
                "(0600, 不入仓), 再接通上传骨架。"}
    return {"ok": False, "text": "YouTube 没投: OAuth 凭证在, 但上传骨架还没接通, 不假装能投。"}


ADAPTERS = {
    "bilibili": publish_bilibili,
    "douyin": lambda pkg: publish_browser_skeleton("douyin", pkg),
    "kuaishou": lambda pkg: publish_browser_skeleton("kuaishou", pkg),
    "xiaohongshu": lambda pkg: publish_browser_skeleton("xiaohongshu", pkg),
    "youtube": publish_youtube,
}


# ---------------- 队列与防重投 ----------------

def load_records():
    return _load(RECORDS_PATH, {"items": []})


def already_published(records, fhash, platform):
    return any(r.get("hash") == fhash and r.get("platform") == platform
               and r.get("status") == "ok" for r in records["items"])


def publish(pkg, targets, dtime=0):
    cfg = load_config()
    records = load_records()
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
        _save(RECORDS_PATH, records)
        res = (publish_bilibili(pkg, dtime) if k == "bilibili"
               else ADAPTERS[k](pkg))
        rec["status"] = "ok" if res["ok"] else "failed"
        rec["result"] = res["text"][:500]
        _save(RECORDS_PATH, records)
        out.append(res["text"])
    return "\n".join(out)


# ---------------- 指令 ----------------

def is_owner_private(ctx):
    if not ctx:
        return False
    if ctx.get("group_kind") not in (None, "c2c"):
        return False
    return bool(ctx.get("is_owner") or ctx.get("from_owner"))


def status_text():
    cfg = load_config()
    records = load_records()
    lines = ["【多平台投稿】默认全关, 逐个开才投。"]
    for k, p in PLATFORMS.items():
        on = "开" if cfg["enabled"].get(k) else "关"
        lines.append(f"- {p['name']}: {on} · {p['method']} · 风险{p['risk']}")
    lines.append(f"B站 biliup: {'已装' if biliup_bin() else '未装'} · "
                 f"登录态: {'有' if os.path.exists(BILI_COOKIES) else '无(需扫码)'}")
    recent = records["items"][-5:]
    if recent:
        lines.append("最近投稿记录:")
        for r in recent:
            lines.append(f"- {PLATFORMS[r['platform']]['name']} {r['status']} {r['title'][:30]}")
    lines.append("可复制指令单独成行, 文字版发 /投稿 文字:")
    lines.append("/投稿 状态")
    lines.append("/投稿 开关 B站 开")
    lines.append("/投稿 预览 成片路径 | 标题 | 标签1,标签2")
    lines.append("/投稿 发 B站 成片路径 | 标题 | 标签1,标签2")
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


def cmd(ctx, arg):
    if not is_owner_private(ctx):
        return {"ok": True, "text": ""}  # 群里/普通人不露不生效
    arg = (arg or "").strip()
    if not arg or arg in ("状态", "status"):
        return {"ok": True, "text": status_text()}
    if arg.startswith("开关"):
        rest = arg[2:].strip()
        m = re.match(r"(\S+)\s*(开|关|on|off)$", rest, re.I)
        if not m or m.group(1).lower() not in _ALIAS:
            return {"ok": True, "text": "格式: /投稿 开关 B站 开(平台: B站/抖音/快手/小红书/YouTube)"}
        k = _ALIAS[m.group(1).lower()]
        on = m.group(2).lower() in ("开", "on")
        cfg = load_config()
        cfg["enabled"][k] = on
        _save(CONFIG_PATH, cfg)
        p = PLATFORMS[k]
        warn = f"\n风险{p['risk']}: {p['risk_note']}" if on else ""
        return {"ok": True, "text": f"{p['name']}投稿已{'开' if on else '关'}。{warn}"}
    if arg.startswith("预览"):
        video, cover, title, desc, tags = _parse_pkg_arg(arg[2:].strip())
        if not video:
            return {"ok": True, "text": "格式: /投稿 预览 成片路径 | 标题 | 标签1,标签2"}
        pkg = make_package(video, cover, title, desc, tags)
        return {"ok": True, "text": preview_text(pkg, list(PLATFORMS))}
    if arg.startswith("发"):
        rest = arg[1:].strip()
        toks = rest.split(None, 1)
        targets = []
        if toks:
            for t in re.split(r"[,，+]", toks[0]):
                if t.strip().lower() in _ALIAS:
                    targets.append(_ALIAS[t.strip().lower()])
        if not targets or len(toks) < 2:
            return {"ok": True, "text": "格式: /投稿 发 B站 成片路径 | 标题 | 标签1,标签2"
                    "(多平台逗号隔开, 如 B站,YouTube)"}
        video, cover, title, desc, tags = _parse_pkg_arg(toks[1])
        if not os.path.exists(video):
            return {"ok": True, "text": f"成片文件不存在: {video}, 没投。"}
        pkg = make_package(video, cover, title, desc, tags)
        return {"ok": True, "text": publish(pkg, targets)}
    return {"ok": True, "text": status_text()}


def selftest():
    import tempfile
    global DATA_DIR, CONFIG_PATH, RECORDS_PATH, BILI_COOKIES, YT_OAUTH
    tmp = tempfile.mkdtemp(prefix="publish-selftest-")
    DATA_DIR = tmp
    CONFIG_PATH = os.path.join(tmp, "config.json")
    RECORDS_PATH = os.path.join(tmp, "records.json")
    BILI_COOKIES = os.path.join(tmp, "bilibili_cookies.json")
    YT_OAUTH = os.path.join(tmp, "youtube_oauth.json")
    video = os.path.join(tmp, "demo.mp4")
    with open(video, "wb") as f:
        f.write(b"fake-video-bytes")
    owner = {"is_owner": True, "group_kind": "c2c"}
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
    assert "upload" in argv and "--title" in argv and BILI_COOKIES in argv, argv
    # 未开启不投 + 风险说明
    r = cmd(owner, f"发 B站 {video} | 示例标题")["text"]
    assert "未开启" in r and "风险" in r, r
    r = cmd(owner, f"发 抖音 {video} | 示例标题")["text"]
    assert "未开启" in r and "封号" in r, r
    # 开关
    r = cmd(owner, "开关 抖音 开")["text"]
    assert "已开" in r and "风险高" in r, r
    # 开了抖音仍是骨架明说未接通
    r = cmd(owner, f"发 抖音 {video} | 示例标题")["text"]
    assert "骨架" in r and "没接通" in r, r
    cmd(owner, "开关 抖音 关")
    # 防重投
    records = {"items": [{"hash": file_hash(video), "platform": "bilibili",
                          "status": "ok", "title": "x"}]}
    assert already_published(records, file_hash(video), "bilibili")
    # 配置文件 0600
    cmd(owner, "开关 B站 开")
    assert oct(os.stat(CONFIG_PATH).st_mode)[-3:] == "600"
    print("publish selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--ctx", default="{}")
    ap.add_argument("--arg", default="")
    a = ap.parse_args()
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
