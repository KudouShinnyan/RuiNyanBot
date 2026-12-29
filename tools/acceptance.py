#!/usr/bin/env python3
"""首次搭建验收：示例原样实测 + 默认关审计 + 脱敏扫描。

抄作业装完先跑这个，验过才算搭好，没验不声称可用：

  python3 tools/acceptance.py            # 抽样示例 + 默认关 + 脱敏
  python3 tools/acceptance.py --full     # 菜单 example 逐条全量跑
  python3 tools/acceptance.py --selftests  # 另跑各模块离线 selftest

做什么：
1. 打印实际菜单条数与角色数。数法：菜单目录
   data/batch1/menu_catalog.json 是 list，目录条数=len(list)，
   隐藏条数=hidden 为 true 的条数，可见=目录-隐藏；角色数=
   data/plugin/<game>_characters.json 的 characters 长度。
   文档里的数字以这里打印的为准，过期就改文档。
2. 隔离临时目录跑菜单 example：把仓复制到临时目录再调
   core/ruimiao_plugin.py，状态文件只写临时目录，不污染本仓。
   抽样模式跑 README 核心验证示例原样 + 代表性指令，断言
   ok=true 且有文本/图片；全量模式逐条跑目录里每条 example，
   断言输出是一行合法 JSON（追问/需 AI/联网失败的 ok=false
   会列出但不算崩，超时/无 JSON/崩溃算失败）。
3. 解析各 example 配置断言默认关：巡检、投稿、群管、怼人、
   自动兑换、NoneBot 兼容层、cookie 上传、微信、B站自动解析、
   股票巡检。无 @ 插话（ambient）没有独立配置文件，断言
   providers/ambient.py 存在且各适配器 example 里没有把
   ambient 打开的开关（默认关靠桥接/上层配置）。
4. 跑 tools/scan_secrets.py 脱敏扫描，0 命中才过。
5. --selftests：统一入口跑各模块离线 selftest（不联网）。

退出码 0=全过，1=有失败项（逐项打印）。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# README「核心验证」示例原样 + 代表性无参/带参指令（抽样模式）
SAMPLE_EXAMPLES = [
    "/菜单", "/材料 芙宁娜", "#签到", "/抽闷砖", "/我的闷砖",
    "/生图", "/唱歌编曲", "/运势", "/攻略 芙宁娜", "/兑换码",
    "/余额", "/塔罗", "/吃什么", "/音乐", "/投稿 状态",
]
SELFTESTS = [
    ["providers/base.py", "--selftest"],
    ["providers/action_parse.py", "--selftest"],
    ["providers/ambient.py", "--selftest"],
    ["providers/brain_menu.py", "--selftest"],
    ["core/templates.py", "--selftest"],
    ["core/context_contract.py", "--selftest"],
    ["core/claim_queue.py", "claim-sim"],
    ["core/prompt_state.py", "--selftest"],
    ["examples/private-overlay/overlay.py", "--selftest"],
    ["adapters/wechat/ilink.py", "--selftest"],
]

failures = []


def check(name, ok, detail=""):
    print(f"  [{'过' if ok else '败'}] {name}" + (f" —— {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def load_json(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return json.load(f)


def counts():
    catalog = load_json("data/batch1/menu_catalog.json")
    hidden = [c for c in catalog if c.get("hidden")]
    print(f"菜单目录 {len(catalog)} 条（可见 {len(catalog) - len(hidden)}、"
          f"隐藏 {len(hidden)}）")
    for game, label in [("genshin", "原神"), ("starrail", "星铁"),
                        ("zzz", "绝区零"), ("bh3", "崩坏三")]:
        rel = f"data/plugin/{game}_characters.json"
        if os.path.exists(os.path.join(ROOT, rel)):
            n = len(load_json(rel).get("characters") or [])
            print(f"角色数据 {label} {n} 个（{rel}）")
    return catalog


def default_off():
    print("默认关审计（解析 example 配置）：")
    w = load_json("examples/watch_switches.example.json")
    check("巡检三项默认关",
          all(w[k]["enabled"] is False for k in ("codes", "stock", "mail")))
    pub = load_json("examples/publish.example.json")
    check("投稿默认关（不开放+各平台关）",
          pub["global"]["open"] is False
          and not any(pub["platforms"].values()))
    ga = load_json("examples/group_admin.example.json")
    g = next(iter(ga["groups"].values()))
    check("群管默认全关",
          g["enabled"] is False and g["mute"] is False
          and g["kick"] is False and g["welcome"]["enabled"] is False)
    diss = load_json("examples/diss_config.example.json")
    check("怼人默认关", diss["enabled"] is False)
    mys = load_json("core/mys_redeem_config.example.json")
    check("自动兑换默认关",
          mys["enabled"] is False and mys["dm_intake_enabled"] is False)
    nb = load_json("adapters/nonebot-compat/config.example.json")
    check("NoneBot 兼容层默认关", nb["enabled"] is False)
    prov = load_json("providers/config.example.json")
    check("cookie 上传/自动切换默认关（config 只装状态）",
          prov["upload_enabled"] is False
          and prov["auto_switch"]["enabled"] is False
          and "capabilities" not in prov)
    wx = load_json("adapters/wechat/config.example.json")
    check("微信 ClawBot 默认关", wx["enabled"] is False)
    routing = load_json("examples/codes_routing.example.json")
    check("微信群推码默认关", routing["wechat_enabled"] is False)
    link = load_json("examples/link_auto.example.json")
    check("B站自动解析默认关", link["bili_enabled_groups"] == [])
    stock = load_json("tools/stock_watch_config.example.json")
    check("股票巡检默认关", stock["enabled"] is False)
    # ambient 无独立配置：适配器 example 里不得有打开它的开关
    ambient_on = []
    for dirpath, _dirs, files in os.walk(os.path.join(ROOT, "adapters")):
        for fn in files:
            if fn == "config.example.json":
                try:
                    cfg = json.load(open(os.path.join(dirpath, fn),
                                         encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                for k, v in cfg.items():
                    if "ambient" in k and v is True:
                        ambient_on.append(os.path.join(dirpath, fn))
    check("无@插话默认关（无 example 把它打开）",
          os.path.exists(os.path.join(ROOT, "providers/ambient.py"))
          and not ambient_on, ";".join(ambient_on))


def run_core(workdir, text, timeout=30):
    env = dict(os.environ, HOME=workdir)
    p = subprocess.run(
        [sys.executable, os.path.join(workdir, "core/ruimiao_plugin.py"),
         text, "--name", "昵称", "--user-id", "123456",
         "--group", "示例群"],
        capture_output=True, text=True, timeout=timeout,
        cwd=workdir, env=env)
    line = (p.stdout or "").strip().splitlines()
    return json.loads(line[-1]) if line else None


def examples(catalog, full):
    print("菜单 example 实测（隔离临时目录）：")
    with tempfile.TemporaryDirectory(prefix="ruinyan-accept-") as tmp:
        work = os.path.join(tmp, "repo")
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
            "__pycache__", "vendor", ".git", "*.pyc", "menu_image"))
        if full:
            todo = [c["example"] for c in catalog]
            not_ok, crashed = [], []
            for ex in todo:
                try:
                    r = run_core(work, ex, timeout=20)
                except Exception as e:  # 超时/无 JSON/崩溃
                    crashed.append(f"{ex}（{type(e).__name__}）")
                    continue
                if not isinstance(r, dict) or "ok" not in r:
                    crashed.append(f"{ex}（输出非预期 JSON）")
                elif not r["ok"]:
                    not_ok.append(ex)
            print(f"  全量 {len(todo)} 条：ok {len(todo) - len(not_ok) - len(crashed)}、"
                  f"ok=false（追问/需AI/联网类）{len(not_ok)}、崩溃 {len(crashed)}")
            if not_ok:
                print("  ok=false 示例（前 20）：" + "、".join(not_ok[:20]))
            check("全量 example 无崩溃", not crashed, "、".join(crashed[:20]))
        else:
            for ex in SAMPLE_EXAMPLES:
                try:
                    r = run_core(work, ex)
                    ok = bool(r and r.get("ok")
                              and (r.get("text") or r.get("image_path")
                                   or r.get("text_fallback")))
                    detail = "" if ok else str(r)[:120]
                except Exception as e:
                    ok, detail = False, f"{type(e).__name__}: {e}"
                check(f"示例原样 {ex}", ok, detail)


def scan():
    print("脱敏扫描：")
    p = subprocess.run([sys.executable,
                        os.path.join(ROOT, "tools/scan_secrets.py"), ROOT],
                       capture_output=True, text=True)
    tail = (p.stdout or "").strip().splitlines()[-1:] or [""]
    check("scan_secrets 0 命中", p.returncode == 0, tail[0])


def selftests():
    print("模块 selftest（离线）：")
    for argv in SELFTESTS:
        rel = argv[0]
        if not os.path.exists(os.path.join(ROOT, rel)):
            check(f"selftest {rel}", False, "文件缺失")
            continue
        try:
            p = subprocess.run([sys.executable, os.path.join(ROOT, rel)]
                               + argv[1:], capture_output=True, text=True,
                               timeout=120, cwd=ROOT)
            ok = p.returncode == 0
            detail = "" if ok else (p.stdout + p.stderr).strip()[-200:]
        except Exception as e:
            ok, detail = False, f"{type(e).__name__}: {e}"
        check(f"selftest {rel}", ok, detail)


def main(argv):
    catalog = counts()
    default_off()
    examples(catalog, full="--full" in argv)
    scan()
    if "--selftests" in argv:
        selftests()
    if failures:
        print(f"\n验收失败 {len(failures)} 项：" + "、".join(failures))
        return 1
    print("\n验收通过：示例原样跑通、默认关审计过、脱敏 0 命中。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
