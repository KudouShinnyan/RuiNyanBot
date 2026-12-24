#!/usr/bin/env python3
"""/更新 统一入口(专属, 私信指定的人, 纯本地可跑, 2026-12-24)。
无参列可更新项; 带参更新对应项: 插件数据/图库/模板/Agent WeChat(微信)。
每项本地脚本执行, 更新前备份, 失败自动回退并报原因。"""
import hashlib, json, os, platform, re, shutil, subprocess, sys, time, urllib.request
BASE = os.path.dirname(os.path.abspath(__file__))
BK = os.environ.get("UPDATE_BACKUP_DIR") or os.path.join(BASE, "data", "update_backups")
WX_DIR = os.environ.get("AGENT_WECHAT_DIR") or os.path.join(os.path.dirname(BASE), "agent-wechat")
WX_REPO = os.environ.get("AGENT_WECHAT_REPO") or "thisnick/agent-wechat"
ITEMS = {
 "插件数据": ("plugin", ["data/plugin"], [sys.executable, "guide.py", "sync", "all"], 900),
 "图库": ("gallery", ["data/gallery"], [sys.executable, "gallery.py", "sync", "--quick"], 1800),
 "模板": ("template", ["data/template_lib.json"], [sys.executable, "template_lib.py", "replenish"], 300),
}
ALIASES = {"插件": "插件数据", "数据": "插件数据", "plugin": "插件数据",
 "gallery": "图库", "图片": "图库", "template": "模板", "模板库": "模板",
 "微信": "微信", "agentwechat": "微信", "agent-wechat": "微信", "wx": "微信",
 "全部": "全部", "all": "全部"}
def designated(ctx):
    return bool(ctx.get("is_owner") or ctx.get("rule_break") or ctx.get("from_owner"))
def is_dm(ctx): return ctx.get("group_kind") == "c2c" or not ctx.get("group_key")
def _backup(name, paths):
    dst = os.path.join(BK, f"{name}-{time.strftime('%Y%m%d%H%M%S')}")
    os.makedirs(dst, exist_ok=True); saved = []
    for rel in paths:
        src = rel if os.path.isabs(rel) else os.path.join(BASE, rel)
        if not os.path.exists(src): continue
        to = os.path.join(dst, os.path.basename(src.rstrip("/")))
        if os.path.isdir(src): shutil.copytree(src, to)
        else: shutil.copy2(src, to)
        saved.append((src, to))
    return dst, saved
def _rollback(saved):
    for src, to in saved:
        try:
            if os.path.isdir(src): shutil.rmtree(src)
            elif os.path.exists(src): os.remove(src)
            if os.path.isdir(to): shutil.copytree(to, src)
            else: shutil.copy2(to, src)
        except Exception: pass
def _run_item(label):
    name, paths, cmd, timeout = ITEMS[label]
    _, saved = _backup(name, paths)
    try:
        r = subprocess.run(cmd, cwd=BASE, capture_output=True, text=True, timeout=timeout)
        out = (r.stdout or "").strip()
        ok = r.returncode == 0
        detail = ""
        try:
            d = json.loads(out.splitlines()[-1]) if out else {}
            ok = ok and d.get("ok", True) is not False
            if label == "插件数据" and d.get("results"):
                detail = "、".join(f"{x.get('game')} {x.get('count','?')}个" for x in d["results"] if x.get("ok"))
            elif label == "模板":
                detail = "本周已补过" if "already" in out or "'arrange_style': 0" in out else "已补库"
            elif label == "图库":
                detail = f"新增{d.get('yunzai_downloaded_new',0)+d.get('lolicon_new',0)+d.get('npc_new',0)}张"
            if not ok: detail = str(d.get("error") or d)[:160]
        except Exception:
            detail = out[-160:] if not ok else ("本周已补过" if label == "模板" else "")
        if not ok:
            _rollback(saved)
            return f"❌ {label}更新失败，已自动回退。原因：{detail or (r.stderr or '')[-160:] or '脚本报错'}"
        return f"✅ {label}更新好了{('（'+detail+'）') if detail else ''}。"
    except subprocess.TimeoutExpired:
        _rollback(saved); return f"❌ {label}更新超时，已自动回退。"
    except Exception as e:
        _rollback(saved); return f"❌ {label}更新失败，已自动回退。原因：{type(e).__name__}"
def _wx_version(path):
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=20)
        m = re.search(r"(\d+\.\d+\.\d+)", r.stdout + r.stderr)
        return m.group(1) if m else ""
    except Exception: return ""
def _run_wx():
    wx = os.path.join(WX_DIR, "wx")
    if not os.path.exists(wx):
        return "❌ 没找到 Agent WeChat（agent-wechat/wx），先装好再更新。"
    cur = _wx_version(wx)
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{WX_REPO}/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "RuiNyanBot"})
        rel = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except Exception as e:
        return f"❌ 查 Agent WeChat 最新版失败（当前 {cur or '未知'}），没动旧版。原因：{type(e).__name__}"
    tag = str(rel.get("tag_name") or "").lstrip("v")
    if cur and tag and cur == tag:
        return f"✅ Agent WeChat 已是最新版 {cur}，不用更新。"
    arch = "arm64" if platform.machine() in ("aarch64", "arm64") else "x64"
    asset = next((a for a in rel.get("assets", [])
                  if f"linux-{arch}" in a.get("name", "") and "wx" in a.get("name", "")), None)
    if not asset:
        return f"❌ 最新版 {tag} 没找到 linux-{arch} 的 wx 包，没动旧版 {cur}。"
    _, saved = _backup("agent-wechat", [wx])
    tmp = wx + ".new"
    try:
        req = urllib.request.Request(asset["browser_download_url"],
                                     headers={"User-Agent": "RuiNyanBot"})
        data = urllib.request.urlopen(req, timeout=300).read()
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:") and hashlib.sha256(data).hexdigest() != digest[7:]:
            raise ValueError("sha256校验不过")
        open(tmp, "wb").write(data); os.chmod(tmp, 0o755)
        new = _wx_version(tmp)
        if not new: raise ValueError("新版跑不起来")
        os.replace(tmp, wx)
        if _wx_version(wx) != new: raise ValueError("替换后验证失败")
        return f"✅ Agent WeChat 更新好了：{cur or '旧版'} → {new}（旧版已备份，登录态没动）。"
    except Exception as e:
        try: os.remove(tmp)
        except Exception: pass
        _rollback(saved)
        return f"❌ Agent WeChat 更新失败，已自动回退 {cur}。原因：{e if isinstance(e, ValueError) else type(e).__name__}"
def handle(ctx, arg=""):
    if not is_dm(ctx) or not designated(ctx):
        return "这个在私聊里看哦。" if not is_dm(ctx) else "这个暂时只给指定的人看哦。"
    a = (arg or "").strip()
    if not a:
        return ("可更新项（发 /更新 <项>）：\n"
                "/更新 插件数据　角色攻略/材料/别名数据集\n"
                "/更新 图库　角色图库补新图\n"
                "/更新 模板　唱歌/编曲/动态漫等模板补库\n"
                "/更新 微信　Agent WeChat 客户端\n"
                "/更新 全部　上面全更新（比较久）\n"
                "更新前自动备份，失败自动回退。")
    label = ALIASES.get(a.lower().replace(" ", ""), a)
    if label == "全部":
        return "\n".join([_run_item(x) for x in ITEMS] + [_run_wx()])
    if label == "微信": return _run_wx()
    if label in ITEMS: return _run_item(label)
    return f"没这个更新项「{a}」，发 /更新 看可更新项。"
if __name__ == "__main__":
    print(handle({"group_kind": "c2c", "is_owner": True}, " ".join(sys.argv[1:])))
