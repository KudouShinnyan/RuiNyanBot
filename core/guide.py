#!/usr/bin/env python3
"""Local plugin character data for fast QQ replies.

Like Yunzai-style plugins, character guide/material data lives in local
JSON datasets under data/plugin/ and fast replies are filled from there
without touching the network. Bilibili game Wiki (BWIKI) is only the
upstream source for periodic sync and for supplementing a local miss.

Usage:
  guide.py genshin|starrail <角色名> [--materials]
  guide.py sync [genshin|starrail|all]
Output: one line JSON {ok, text} or {ok:false, error}.
"""
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root; data/ lives there
PLUGIN_DIR = os.path.join(BASE, "data", "plugin")
os.makedirs(PLUGIN_DIR, exist_ok=True)
UA = "Mozilla/5.0 RuiMiaoQQBot/1.0"
SITES = {"genshin": "ys", "starrail": "sr"}
MANUAL_ALIASES = {
    "genshin": {
        "水神": "芙宁娜", "仆人": "阿蕾奇诺", "公子": "达达利亚",
        "散兵": "流浪者", "雷神": "雷电将军", "岩神": "钟离",
        "风神": "温迪", "草神": "纳西妲", "火神": "玛薇卡",
        "冰神": "安娜丝塔夏",
    },
    "starrail": {
        "卡妈": "卡芙卡", "饮月": "丹恒·饮月", "龙尊": "丹恒·饮月",
    },
}


def load_aliases(game):
    """Local alias table (miao-plugin reference data) + manual overrides."""
    aliases = {}
    try:
        with open(os.path.join(PLUGIN_DIR, "aliases.json"),
                  encoding="utf-8") as f:
            data = json.load(f)
            aliases.update(data.get(game, {}))
            aliases.update(data.get("learned", {}).get(game, {}))
    except Exception:
        pass
    aliases.update(MANUAL_ALIASES.get(game, {}))
    return aliases


def dataset_path(game):
    return os.path.join(PLUGIN_DIR, f"{game}_characters.json")


def load_dataset(game):
    try:
        with open(dataset_path(game), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("characters"), dict):
            return d
    except Exception:
        pass
    return {"game": game, "source": "哔哩哔哩游戏Wiki",
            "updated_at": None, "characters": {}}


def save_dataset(game, dataset):
    path = dataset_path(game)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def api(site, params):
    url = f"https://wiki.biligame.com/{site}/api.php?" + urllib.parse.urlencode(
        {**params, "format": "json"})
    # BWIKI truncates Python urllib responses (IncompleteRead) from this
    # network; curl --compressed reliably returns the full JSON.
    last_err = None
    for _ in range(3):
        try:
            r = subprocess.run(
                ["curl", "-fsS", "-L", "--compressed",
                 "-A", UA, "--max-time", "30", url],
                capture_output=True, timeout=35, check=True)
            return json.loads(r.stdout.decode("utf-8"))
        except Exception as e:
            last_err = e
            time.sleep(0.5)
    raise last_err


def template_params(wikitext, name):
    m = re.search(r"\{\{" + re.escape(name) + r"\b(.*?)\n\}\}", wikitext, re.S)
    if not m:
        return {}
    params = {}
    for line in m.group(1).splitlines():
        line = line.strip()
        if line.startswith("|") and "=" in line:
            k, v = line[1:].split("=", 1)
            v = re.sub(r"<!--.*?-->", "", v)
            v = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", v)
            params[k.strip()] = re.sub(r"\{\{[^{}]*\}\}", "", v).strip()
    return params


def render(record, materials_only=False):
    name = record["name"]
    out = []
    if record.get("basic") and not materials_only:
        out.append("【基本】" + " · ".join(record["basic"]))
    for title, lines in record.get("materials", {}).items():
        if lines:
            out.append(f"【{title}】\n" + "\n".join(lines))
    if not out:
        return None
    return (f"{name}（本地插件数据）\n" + "\n".join(out))[:1800]


def parse_character(game, name, wikitext):
    site = SITES[game]
    record = {
        "name": name,
        "basic": [],
        "materials": {},
        "url": f"https://wiki.biligame.com/{site}/{urllib.parse.quote(name)}",
        "updated_at": datetime.datetime.now(
            datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
    }
    if game == "starrail":
        basic = template_params(wikitext, "角色图鉴")
        if not basic:
            return None
        record["basic"] = [basic[k] for k in
                           ("稀有度", "元素属性", "命途", "阵营")
                           if basic.get(k)]
        keys = ("命途材料", "晋阶属性材料", "晋阶系列材料", "周本材料")
        lines = [f"{k}：{basic[k]}" for k in keys if basic.get(k)]
        if lines:
            record["materials"]["培养材料"] = lines
    else:
        basic = template_params(wikitext, "角色")
        if not basic:
            return None
        record["basic"] = [basic[k] for k in
                           ("稀有度", "元素属性", "武器类型", "所属")
                           if basic.get(k)]
        asc = template_params(wikitext, "角色/突破简")
        lines = [f"{k}：{v}" for k, v in asc.items()
                 if v and "新天赋" not in k]
        if lines:
            record["materials"]["突破材料"] = lines
        talent = template_params(wikitext, "角色/技能升级材料简")
        lines = [f"{k}：{v}" for k, v in talent.items() if v]
        if lines:
            record["materials"]["天赋材料"] = lines[:10]
    if not record["materials"]:
        return None
    record["guide_text"] = render(record, materials_only=False)
    record["materials_text"] = render(record, materials_only=True)
    return record


def resolve_name(game, name):
    aliases = load_aliases(game)
    if name in aliases:
        return aliases[name]
    core = name
    for suffix in ("大人", "先生", "小姐", "姐姐", "哥哥", "老师"):
        if core.endswith(suffix) and len(core) > len(suffix):
            core = core[:-len(suffix)]
            break
    if core in aliases:
        return aliases[core]
    hits = [(len(a), target) for a, target in aliases.items()
            if len(a) >= 2 and a in name]
    if hits:
        return max(hits)[1]
    return core


def local_lookup(game, name):
    dataset = load_dataset(game)
    chars = dataset["characters"]
    query = resolve_name(game, name)
    if query in chars:
        return chars[query]
    hits = [rec for key, rec in chars.items() if query and query in key]
    if len(hits) == 1:
        return hits[0]
    return None


def save_learned_alias(game, alias, canonical):
    if not alias or alias == canonical:
        return
    path = os.path.join(PLUGIN_DIR, "aliases.json")
    import fcntl
    fd = os.open(path + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            data = {}
        except Exception:
            return  # 坏JSON不覆盖别名表
        data.setdefault("learned", {}).setdefault(game, {})[alias] = canonical
        tmp = f"{path}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        return
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)


def fetch_remote(game, name):
    """Supplement a local miss from Wiki and store it locally.

    Strategy: local hit answers instantly; a local miss is never answered
    with a bare "not found" first. Try the exact Wiki title, then Wiki
    search for nicknames, store whatever is found (plus the learned
    alias) so the next ask is a local instant hit.
    """
    site = SITES[game]
    query = resolve_name(game, name)
    candidates = [query]
    try:
        d = api(site, {"action": "query", "list": "search",
                       "srsearch": query, "srlimit": "5"})
        for hit in d.get("query", {}).get("search", []):
            title = hit.get("title", "")
            if title and ":" not in title and "/" not in title \
                    and title not in candidates \
                    and (query in title or title in query):
                candidates.append(title)
    except Exception:
        pass
    saw_page = False
    for title in candidates:
        try:
            d = api(site, {"action": "parse", "prop": "wikitext",
                           "page": title})
        except Exception:
            continue  # one candidate failing must not abandon the rest
        if "error" in d:
            continue
        saw_page = True
        record = parse_character(game, title, d["parse"]["wikitext"]["*"])
        if not record:
            continue
        dataset = load_dataset(game)
        dataset["characters"][title] = record
        dataset["updated_at"] = record["updated_at"]
        save_dataset(game, dataset)
        save_learned_alias(game, name, title)
        return record, None
    if saw_page:
        return None, f"查过了，「{name}」相关页面里没解析到材料"
    return None, f"本地查过、Wiki也搜过了，没找到「{name}」（也可能是Wiki暂时连不上，稍后再试）"


def fetch(game, name, materials_only=False):
    record = local_lookup(game, name)
    if record is None:
        record, error = fetch_remote(game, name)
        if record is None:
            return {"ok": False, "error": error}
    text = record.get("materials_text" if materials_only else "guide_text")
    if not text:
        text = render(record, materials_only=materials_only)
    if not text:
        return {"ok": False, "error": f"「{name}」本地数据不完整"}
    return {"ok": True, "text": text, "url": record.get("url"),
            "source": "local-plugin-data"}


def sync_aliases():
    """Refresh local alias table from miao-plugin reference data (read-only)."""
    out = {
        "source": "yoimiya-kokomi/miao-plugin resources/meta-*/character/alias.js",
        "updated_at": datetime.datetime.now(
            datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
    }
    for game, meta in (("genshin", "meta-gs"), ("starrail", "meta-sr")):
        url = ("https://raw.githubusercontent.com/yoimiya-kokomi/"
               f"miao-plugin/master/resources/{meta}/character/alias.js")
        r = subprocess.run(["curl", "-fsSL", "--max-time", "30", url],
                           capture_output=True, timeout=35, check=True)
        text = r.stdout.decode("utf-8")
        chars = load_dataset(game)["characters"]
        pairs = re.findall(r"^\s*'?([^':\n]+?)'?\s*:\s*'([^']*)',?\s*$",
                           text, re.M)
        amap, ambiguous = {}, set()
        for target, aliases in pairs:
            target = target.strip()
            if target not in chars:
                continue
            for a in aliases.split(","):
                a = a.strip().strip("|")
                if not a or a in chars:
                    continue
                if a in amap and amap[a] != target:
                    ambiguous.add(a)
                else:
                    amap[a] = target
        for a in ambiguous:
            amap.pop(a, None)
        if len(amap) < 100:
            raise ValueError(f"{game} alias sync abnormal: {len(amap)}")
        out[game] = amap
    path = os.path.join(PLUGIN_DIR, "aliases.json")
    try:
        old = json.load(open(path, encoding="utf-8"))
        if old.get("learned"):
            out["learned"] = old["learned"]  # locally learned aliases survive sync
    except Exception:
        pass
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return {g: len(out[g]) for g in ("genshin", "starrail")}


def sync(game):
    site = SITES[game]
    d = api(site, {"action": "query", "list": "categorymembers",
                   "cmtitle": "Category:角色", "cmlimit": "500",
                   "cmtype": "page"})
    titles = [m["title"] for m in d["query"]["categorymembers"]
              if ":" not in m["title"] and "/" not in m["title"]]
    characters = {}
    failed = []
    for i in range(0, len(titles), 40):
        batch = titles[i:i + 40]
        d = api(site, {"action": "query", "prop": "revisions",
                       "rvprop": "content", "rvslots": "main",
                       "titles": "|".join(batch), "formatversion": "2"})
        for page in d["query"]["pages"]:
            title = page["title"]
            try:
                wikitext = page["revisions"][0]["slots"]["main"]["content"]
            except Exception:
                failed.append(title)
                continue
            record = parse_character(game, title, wikitext)
            if record:
                characters[title] = record
            else:
                failed.append(title)
    old_count = len(load_dataset(game).get("characters", {}))
    if len(characters) < 50 or (old_count and len(characters) < old_count * 0.8):
        return {"ok": False, "game": game,
                "error": (f"同步结果异常：只解析到{len(characters)}个角色"
                          f"（旧数据{old_count}个），未覆盖旧数据"),
                "failed": failed[:20]}
    dataset = {
        "game": game,
        "source": "哔哩哔哩游戏Wiki Category:角色",
        "updated_at": datetime.datetime.now(
            datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
        "characters": characters,
    }
    save_dataset(game, dataset)
    return {"ok": True, "game": game, "count": len(characters),
            "skipped": len(failed), "skipped_names": failed[:20],
            "path": dataset_path(game), "updated_at": dataset["updated_at"]}


DAILY_TALENT = {
    0: ["自由", "繁荣", "浮世", "诤言", "公平", "角逐", "月光", "慈爱"],
    1: ["抗争", "勤劳", "风雅", "巧思", "正义", "焚燔", "乐园", "坚忍"],
    2: ["诗文", "黄金", "天光", "笃行", "秩序", "纷争", "浪迹", "荣光"],
}


def daily_materials():
    """Today's farmable talent-book series (local rotation table)."""
    now = datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8)))
    day = now - datetime.timedelta(hours=4)  # 04:00 daily reset
    weekday = day.weekday()
    names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    chars = load_dataset("genshin")["characters"]
    by_series = {}
    for name, rec in chars.items():
        for line in rec.get("materials", {}).get("天赋材料", []):
            if "天赋材料序列" in line:
                series = line.split("：")[-1].strip()
                by_series.setdefault(series, []).append(name)
    if weekday == 6:
        lines = [f"今天{names[weekday]}，天赋材料秘境全部开放，三种都能选。"]
        series_list = DAILY_TALENT[0] + DAILY_TALENT[1] + DAILY_TALENT[2]
    else:
        series_list = DAILY_TALENT[weekday % 3]
        lines = [f"今天{names[weekday]}能刷的天赋材料："]
    for series in series_list:
        users = "、".join(by_series.get(series, [])[:8])
        lines.append(f"· {series}" + (f"（{users}）" if users else ""))
    lines.append("武器突破材料秘境同轮换。查某个角色的材料发 /材料 角色名，比如 /材料 芙宁娜")
    return {"ok": True, "text": "\n".join(lines),
            "source": "local-plugin-data"}


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "daily":
        print(json.dumps(daily_materials(), ensure_ascii=False))
        sys.exit(0)
    if args and args[0] == "sync":
        which = args[1] if len(args) > 1 else "all"
        games = list(SITES) if which == "all" else [which]
        if any(g not in SITES for g in games):
            print(json.dumps({"ok": False,
                              "error": "usage: guide.py sync [genshin|starrail|all]"},
                             ensure_ascii=False))
            sys.exit(0)
        results = []
        for g in games:
            try:
                results.append(sync(g))
            except Exception as e:
                results.append({"ok": False, "game": g,
                                "error": f"同步失败：{type(e).__name__}"})
        alias_counts = None
        try:
            alias_counts = sync_aliases()
        except Exception as e:
            results.append({"ok": False, "game": "aliases",
                            "error": f"别名同步失败：{type(e).__name__}，保留旧别名表"})
        print(json.dumps({"ok": all(r["ok"] for r in results),
                          "results": results, "aliases": alias_counts},
                         ensure_ascii=False))
        sys.exit(0)
    if len(args) < 2 or args[0] not in SITES:
        print(json.dumps({"ok": False,
                          "error": "usage: guide.py genshin|starrail <角色名> [--materials] | guide.py sync [all]"},
                         ensure_ascii=False))
        sys.exit(0)
    print(json.dumps(fetch(args[0], args[1], "--materials" in args),
                     ensure_ascii=False))
