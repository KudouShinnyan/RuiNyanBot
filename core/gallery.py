#!/usr/bin/env python3
"""角色随机图库: Yunzai 生态图库(Axiu/咕咕牛净化图) + Lolicon 补齐。
本地秒回: pick 只读本地; 本地没有先 fetch 补齐再回。普通好看图, 非18x。
只带索引/同步逻辑，不带图库数据：data/gallery/<角色名>/*.jpg 与
index.json（hashes: 内容哈希->{char,path,source}）由 sync 或自备生成，
按角色名随机、通用池（涩图）跨角色随机；结果只回调用方所在群，
不串群（本脚本无群概念，桥接层按来源群发送）。
目录可由环境变量 GALLERY_DIR / GALLERY_INDEX_PATH 覆盖（自测指临时目录）。
用法:
  gallery.py pick <角色名|涩图>     -> JSON {ok,image_path,text} / {ok:false,error}
  gallery.py sync [--quick]        -> 同步 Yunzai 图库 + Lolicon 补图
  gallery.py stats
"""
import hashlib, io, json, os, random, re, sys, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root
GALLERY = os.environ.get("GALLERY_DIR") or os.path.join(ROOT, "data", "gallery")
INDEX_F = os.environ.get("GALLERY_INDEX_PATH") or os.path.join(GALLERY, "index.json")
ALIASES_F = os.environ.get("GALLERY_ALIASES_PATH") or os.path.join(
    ROOT, "data", "plugin", "aliases.json")
UA = {"User-Agent": "Mozilla/5.0"}
BLOCK_TAGS = ["r-18", "r18", "泳装", "水着", "比基尼", "bikini", "胖次", "ぱんつ",
              "萝莉", "ロリ", "loli", "内衣", "下着", "裸", "nude", "乳", "尻",
              "足", "脚", "丝袜", "黑丝", "白丝", "兔女郎", "女仆", "情趣"]
POPULAR = ["芙宁娜", "胡桃", "雷电将军", "神里绫华", "甘雨", "刻晴", "纳西妲",
           "流萤", "黄泉", "卡芙卡", "三月七", "银狼"]


def fetch(url, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def load_index():
    try:
        idx = json.load(open(INDEX_F, encoding="utf-8"))
    except Exception:
        idx = {"hashes": {}, "sources": {}}
    # 文件名即内容哈希前缀: 索引丢失时从本地文件重建去重表
    if os.path.isdir(GALLERY):
        known = {v.get("path") for v in idx["hashes"].values()}
        for d in os.listdir(GALLERY):
            dd = os.path.join(GALLERY, d)
            if os.path.isdir(dd):
                for f in os.listdir(dd):
                    rel = os.path.join(d, f)
                    if rel not in known and f.endswith(".jpg"):
                        idx["hashes"]["file:" + rel] = {"char": d, "path": rel, "source": "local"}
    return idx


def save_index(idx):
    import fcntl
    os.makedirs(GALLERY, exist_ok=True)
    fd = os.open(INDEX_F + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        tmp = f"{INDEX_F}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, INDEX_F)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|]', "_", s).strip()[:40] or "_"


def store(idx, char, data, source):
    """去重后转 jpg 存本地, 返回路径或 None。"""
    h = hashlib.sha256(data).hexdigest()
    if h in idx["hashes"]:
        return None
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("RGB")
        if source == "guguniu-yunzai" and im.width > im.height:
            im = im.crop((int(im.width * 0.24), 0, im.width, im.height))  # 裁掉图库水印栏
        if min(im.size) < 200:
            return None
        if max(im.size) > 1600:
            im.thumbnail((1600, 1600))
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=88)
        data = buf.getvalue()
    except Exception:
        return None
    if len(data) > 8 * 1024 * 1024:
        return None
    d = os.path.join(GALLERY, safe_name(char))
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, h[:16] + ".jpg")
    if os.path.exists(p):
        return None
    if not os.path.exists(p):
        open(p, "wb").write(data)
    idx["hashes"][h] = {"char": char, "path": os.path.relpath(p, GALLERY), "source": source}
    return p


def local_images(char):
    d = os.path.join(GALLERY, safe_name(char))
    if not os.path.isdir(d):
        return []
    return [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith((".jpg", ".png", ".webp"))]


def resolve(name):
    name = name.strip()
    if name in ("涩图", "色图", "美图", "随机图", "二次元", ""):
        return "涩图"
    if local_images(name):
        return name
    try:
        a = json.load(open(ALIASES_F, encoding="utf-8"))
        for game in ("genshin", "starrail"):
            if name in a.get(game, {}):
                return a[game][name]
        learned = a.get("learned", {})
        if name in learned:
            return learned[name]
    except Exception:
        pass
    # 模糊: 图库目录名包含/被包含
    if os.path.isdir(GALLERY):
        dirs = [d for d in os.listdir(GALLERY) if os.path.isdir(os.path.join(GALLERY, d))]
        for d in dirs:
            if name in d or d in name:
                return d
    return name


def lolicon(char, num=10):
    tag = "原神" if char == "涩图" else char
    u = "https://api.lolicon.app/setu/v2?" + urllib.parse.urlencode(
        {"r18": 0, "num": num, "tag": tag, "size": "regular"})
    d = json.loads(fetch(u, 20))
    out = []
    for x in d.get("data", []):
        tags = [t.lower() for t in x.get("tags", [])]
        if any(b in t for t in tags for b in BLOCK_TAGS):
            continue
        if char != "涩图" and not any(char in t for t in x.get("tags", [])):
            continue
        url = (x.get("urls") or {}).get("regular")
        if url:
            out.append(url)
    return out


def supplement(char, want=5):
    """本地缺失补齐: Lolicon 拉图存本地。返回新增数。"""
    idx = load_index(); added = 0
    try:
        urls = lolicon(char, 20)
    except Exception:
        return 0
    def one(url):
        try: return fetch(url, 10)
        except Exception: return None
    ex = ThreadPoolExecutor(max_workers=6)
    futs = [ex.submit(one, u) for u in urls[:want * 3]]
    try:
        for fut in as_completed(futs, timeout=45):
            if added >= want: break
            data = fut.result()
            if data and store(idx, char, data, "lolicon"):
                added += 1
    except Exception:
        pass
    ex.shutdown(wait=False, cancel_futures=True)
    if added:
        save_index(idx)
    return added


def pick(name):
    char = resolve(name)
    imgs = local_images(char)
    if char == "涩图" and not imgs:  # 通用池空则从全图库随机
        all_imgs = []
        if os.path.isdir(GALLERY):
            for d in os.listdir(GALLERY):
                all_imgs += local_images(d)
        imgs = all_imgs
    supplemented = False
    if not imgs:
        supplemented = supplement(char) > 0
        imgs = local_images(char)
    if not imgs:
        return {"ok": False, "char": char,
                "error": f"查过了，本地图库和图源都没找到「{name}」的图，换个角色名试试，比如 /图片 芙宁娜"}
    p = random.choice(imgs)
    return {"ok": True, "char": char, "image_path": p,
            "text": f"{char}图片来啦" + ("（刚从图源补齐的）" if supplemented else "")}


def gh_tree(repo, branch):
    d = json.loads(fetch(f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1", 60))
    return d["tree"]


def download_many(jobs):
    """jobs: (char,url,source) 并发下载存本地。"""
    idx = load_index(); added = 0; failed = 0
    def one(job):
        char, url, source = job
        try:
            return char, fetch(url, 60), source
        except Exception:
            return char, None, source
    with ThreadPoolExecutor(max_workers=8) as ex:
        for char, data, source in ex.map(one, jobs):
            if data and store(idx, char, data, source):
                added += 1
            elif not data:
                failed += 1
            if (added + failed) % 50 == 0:
                save_index(idx)
    save_index(idx)
    return added, failed


def sync(quick=False):
    report = {}
    jobs = []
    # 1) AxiuCN miao-plugin 面板图库: normal-character 每角色至多3张
    try:
        tree = gh_tree("AxiuCN/miao-plugin-ProfileImg", "main")
        by_char = {}
        for x in tree:
            parts = x["path"].split("/")
            if len(parts) == 3 and parts[0] == "normal-character" and x["path"].lower().endswith(".webp"):
                by_char.setdefault(parts[1], []).append(x["path"])
        cap = 1 if quick else 3
        for char, paths in by_char.items():
            have = len(local_images(char))
            for p in sorted(paths)[:cap] if have == 0 else []:  # 已有图不重复下, 每周只补新角色
                jobs.append((char, "https://raw.githubusercontent.com/AxiuCN/miao-plugin-ProfileImg/main/"
                             + urllib.parse.quote(p), "axiu-yunzai"))
        report["axiu_chars"] = len(by_char)
    except Exception as e:
        report["axiu_error"] = str(e)[:120]
    # 2) 咕咕牛图库: 只取净化元数据 rated=none、无敏感标签、未封禁, 且文件真实存在
    try:
        assets = json.loads(fetch(
            "https://raw.githubusercontent.com/GuGuNiu/Miao-Plugin-MBT/main/CowCoo/data/AssetData.json", 30))
        tree_paths = {x["path"] for x in gh_tree("GuGuNiu/Miao-Plugin-MBT", "main")}
        by_char = {}
        for a in assets:
            at = a.get("attributes", {})
            if (a.get("storagebox_type") in ("gs-character", "sr-character")
                    and at.get("rated") == "none" and not at.get("secTags")
                    and not at.get("isBan") and a["path"] in tree_paths):
                by_char.setdefault(a["characterName"], []).append(a["path"])
        cap = 2 if quick else 6
        for char, paths in by_char.items():
            have = len(local_images(char))
            for p in sorted(paths)[:cap] if have == 0 else []:  # 每周只补新角色, 不重复下载
                jobs.append((char, "https://raw.githubusercontent.com/GuGuNiu/Miao-Plugin-MBT/main/"
                             + urllib.parse.quote(p), "guguniu-yunzai"))
        report["guguniu_safe_chars"] = len(by_char)
        report["guguniu_safe_imgs"] = sum(len(v) for v in by_char.values())
    except Exception as e:
        report["guguniu_error"] = str(e)[:120]
    added, failed = download_many(jobs)
    report["yunzai_downloaded_new"] = added
    report["yunzai_failed"] = failed
    # 3) Lolicon 补齐: 通用涩图池 + 热门角色
    lol_added = supplement("涩图", max(0, (15 if quick else 30) - len(local_images("涩图"))))
    for char in POPULAR:
        if len(local_images(char)) < 5:
            lol_added += supplement(char, 2)
    report["lolicon_new"] = lol_added
    # 仓库更新时间
    for repo in ("GuGuNiu/Miao-Plugin-MBT", "AxiuCN/miao-plugin-ProfileImg",
                 "yhArcadia/Yunzai-Bot-plugins-index"):
        try:
            d = json.loads(fetch(f"https://api.github.com/repos/{repo}", 20))
            report.setdefault("repos", {})[repo] = d.get("pushed_at")
        except Exception:
            pass
    idx = load_index(); idx["sources"] = report; save_index(idx)
    report.update(stats())
    return report


def stats():
    chars = {}; total = 0; size = 0
    if os.path.isdir(GALLERY):
        for d in sorted(os.listdir(GALLERY)):
            imgs = local_images(d)
            if imgs:
                chars[d] = len(imgs); total += len(imgs)
                size += sum(os.path.getsize(p) for p in imgs)
    return {"chars": len(chars), "images": total, "size_mb": round(size / 1e6, 1),
            "top": dict(sorted(chars.items(), key=lambda kv: -kv[1])[:10])}


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "pick":
        print(json.dumps(pick(" ".join(args[1:]) or "涩图"), ensure_ascii=False))
    elif args and args[0] == "sync":
        print(json.dumps(sync("--quick" in args), ensure_ascii=False))
    elif args and args[0] == "stats":
        print(json.dumps(stats(), ensure_ascii=False))
    else:
        print(json.dumps({"ok": False, "error": "usage: gallery.py pick <角色>|sync|stats"}, ensure_ascii=False))
    sys.stdout.flush(); os._exit(0)  # 不等慢下载线程拖住秒回
