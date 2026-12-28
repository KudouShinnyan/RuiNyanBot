#!/usr/bin/env python3
"""生成产出清理(2026-12-28): 主人专属, 按期限/数量/体积清生成产出本体。

产出越积越多(生图/生视频/动态漫/PV/MV/唱歌/编曲音频), 给主人一个
可配的清理选项, 放专属功能菜单。口径:
- 默认关; 开启后默认手动确认: 先 /产出清理 预览 看清单, 主人
  /产出清理 执行 才真删。可选自动(/产出清理 自动 开): 每次新产出
  登记后顺手按规则清, 默认关。
- 三档可配, 0=该档不启用, 命中任一档即进待清清单:
  期限 超N天; 数量 每人每类只保留最近N条; 体积 产出总占用超N MB
  从最旧开始清到不超为止。
- 清理范围只限产出记录对应的文件(生图记录/统一产出记录/唱歌存档
  音频), 不动图库素材、参考图、声库采样; 已投稿成功的产出默认
  保留(/产出清理 已投稿 包含 才一并清)。同一文件被多条记录引用时
  只要还有一条不在待清清单里就不删本体。
- 删后对应记录标 cleaned 时间, 列表/投稿默认最近产出自然跳过失效。
配置存 data/output_cleanup.json(0600 不入仓), 抄作业默认关空配置。
调用: output_cleanup.py cmd --ctx '<json>' --arg '<参数>'
      output_cleanup.py auto            (登记后自动清, 没开自动直接返回)
      output_cleanup.py selftest
输出一行 JSON {ok, text}。
"""
import argparse
import hashlib
import json
import os
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE) if os.path.basename(_HERE) == "core" else _HERE
CONFIG_PATH = os.environ.get("OUTPUT_CLEANUP_CONFIG") or os.path.join(
    _ROOT, "data", "output_cleanup.json")
IMAGE_RECORDS_DIR = os.environ.get("IMAGE_RECORDS_DIR") or os.path.join(
    _ROOT, "data", "image_records")
OUTPUT_RECORDS_DIR = os.environ.get("OUTPUT_RECORDS_DIR") or os.path.join(
    _ROOT, "data", "output_records")
SING_ARCHIVE_DIR = os.environ.get("SING_ARCHIVE_DIR") or os.path.join(
    _ROOT, "data", "sing_archive")
PUBLISH_DIR = os.environ.get("PUBLISH_DATA_DIR") or os.path.join(
    _ROOT, "data", "publish")

MEDIA_LABEL = {"image": "图", "video": "视频", "audio": "音频"}
DEFAULTS = {"enabled": False, "auto": False, "days": 0, "keep_per_kind": 0,
            "max_mb": 0, "include_published": False}


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else default
    except Exception:
        return default


def _save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_config():
    cfg = dict(DEFAULTS)
    cfg.update(_load_json(CONFIG_PATH, {}))
    return cfg


def save_config(cfg):
    _save_json(CONFIG_PATH, cfg)


def _user_key(uid, platform="qq"):
    if not uid:
        return ""
    return hashlib.sha256(f"{platform}:{uid}".encode()).hexdigest()[:16]


def _fmt_size(n):
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f}GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f}MB"
    if n >= 1024:
        return f"{n / 1024:.0f}KB"
    return f"{n}B"


def collect():
    """全部产出记录条目: {user,kind,media,ts,path,title,size,src,idx,cleaned}。
    src: image/output/sing; idx: 记录文件内下标(sing 为 index 行号)。"""
    entries = []
    for src, d, media_default in (("image", IMAGE_RECORDS_DIR, "image"),
                                  ("output", OUTPUT_RECORDS_DIR, None)):
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.endswith(".json"):
                continue
            data = _load_json(os.path.join(d, name), {"items": []})
            for i, r in enumerate(data.get("items") or []):
                path = r.get("path") or ""
                entries.append({
                    "user": name[:-5], "kind": r.get("kind") or "生图",
                    "media": r.get("media") or media_default or "",
                    "ts": r.get("ts") or 0, "path": path,
                    "title": (r.get("title") or r.get("prompt") or "")[:40],
                    "src": src, "idx": i,
                    "cleaned": bool(r.get("cleaned")),
                    "size": os.path.getsize(path) if path and
                    os.path.exists(path) else 0,
                    "exists": bool(path and os.path.exists(path))})
    idx_path = os.path.join(SING_ARCHIVE_DIR, "index.jsonl")
    if os.path.exists(idx_path):
        try:
            rows = [json.loads(l) for l in open(idx_path, encoding="utf-8")
                    if l.strip()]
        except Exception:
            rows = []
        for i, r in enumerate(rows):
            mp3 = (r.get("files") or {}).get("mp3") or ""
            adir = os.path.join(SING_ARCHIVE_DIR, str(r.get("id") or ""))
            if not mp3 and r.get("id") and os.path.isdir(adir):
                # 真实存档布局 data/sing_archive/<id>/song.mp3, 目录里
                # 还有 wav/工程/MIDI, 占用大头在 wav: 整目录计/清。
                size = sum(os.path.getsize(os.path.join(adir, f))
                           for f in os.listdir(adir)
                           if os.path.isfile(os.path.join(adir, f)))
                entries.append({
                    "user": _user_key(str(r.get("uid") or ""),
                                       r.get("platform") or "qq"),
                    "kind": "唱歌", "media": "audio", "ts": r.get("at") or 0,
                    "path": adir, "title": (r.get("title") or "")[:40],
                    "src": "sing", "idx": i,
                    "cleaned": bool(r.get("cleaned")), "size": size,
                    "exists": True, "is_dir": True})
                continue
            if not mp3:
                continue
            entries.append({
                "user": _user_key(str(r.get("uid") or ""),
                                   r.get("platform") or "qq"),
                "kind": "唱歌", "media": "audio", "ts": r.get("at") or 0,
                "path": mp3, "title": (r.get("title") or "")[:40],
                "src": "sing", "idx": i, "cleaned": bool(r.get("cleaned")),
                "size": os.path.getsize(mp3) if os.path.exists(mp3) else 0,
                "exists": os.path.exists(mp3)})
    return entries


def published_paths():
    """已投稿成功记录对应的文件路径集合(默认保留不删)。"""
    out = set()
    users = os.path.join(PUBLISH_DIR, "users")
    if os.path.isdir(users):
        for key in os.listdir(users):
            rec = _load_json(os.path.join(users, key, "records.json"),
                             {"items": []})
            for r in rec.get("items") or []:
                if r.get("status") == "ok" and r.get("video"):
                    out.add(os.path.abspath(r["video"]))
    return out


def plan(cfg=None, now=None):
    """按三档规则算待清清单。返回 (待清条目, 全部条目, 说明)。"""
    cfg = cfg or load_config()
    now = now or time.time()
    entries = [e for e in collect() if not e["cleaned"] and e["exists"]]
    if not cfg["enabled"]:
        return [], entries, "清理未开启"
    if not (cfg["days"] or cfg["keep_per_kind"] or cfg["max_mb"]):
        return [], entries, "三档都没设数值(0=不启用)"
    keep_paths = set() if cfg["include_published"] else published_paths()

    def _kept(e):
        p = os.path.abspath(e["path"])
        return p in keep_paths or any(
            kp.startswith(p + os.sep) for kp in keep_paths)
    cand = [e for e in entries if not _kept(e)]
    hit = {}  # (src,user,idx) -> 命中原因
    if cfg["days"]:
        limit = now - cfg["days"] * 86400
        for e in cand:
            if e["ts"] and e["ts"] < limit:
                hit[(e["src"], e["user"], e["idx"])] = f"超{cfg['days']}天"
    if cfg["keep_per_kind"]:
        groups = {}
        for e in cand:
            groups.setdefault((e["user"], e["kind"]), []).append(e)
        for g in groups.values():
            g.sort(key=lambda e: e["ts"], reverse=True)
            for e in g[cfg["keep_per_kind"]:]:
                hit.setdefault((e["src"], e["user"], e["idx"]),
                               f"每类保留{cfg['keep_per_kind']}条")
    if cfg["max_mb"]:
        total = sum(e["size"] for e in entries)
        over = total - cfg["max_mb"] * 1024 * 1024
        if over > 0:
            freed = sum(e["size"] for e in cand
                        if (e["src"], e["user"], e["idx"]) in hit)
            for e in sorted(cand, key=lambda e: e["ts"]):
                if freed >= over:
                    break
                k = (e["src"], e["user"], e["idx"])
                if k not in hit:
                    hit[k] = f"总占用超{cfg['max_mb']}MB"
                    freed += e["size"]
    # 同一文件多条记录引用: 还有记录不在清单里就不删本体, 整组移出
    by_path = {}
    for e in entries:
        by_path.setdefault(os.path.abspath(e["path"]), []).append(e)
    todo = []
    for e in cand:
        k = (e["src"], e["user"], e["idx"])
        if k not in hit:
            continue
        refs = by_path[os.path.abspath(e["path"])]
        if any((r["src"], r["user"], r["idx"]) not in hit for r in refs):
            continue
        e = dict(e, reason=hit[k])
        todo.append(e)
    todo.sort(key=lambda e: e["ts"])
    return todo, entries, ""


def _mark_cleaned(todo):
    """删后给对应记录标 cleaned; sing 存档 index 原子重写。"""
    now = int(time.time())
    by_file = {}
    for e in todo:
        if e["src"] in ("image", "output"):
            d = IMAGE_RECORDS_DIR if e["src"] == "image" \
                else OUTPUT_RECORDS_DIR
            by_file.setdefault(os.path.join(d, e["user"] + ".json"),
                               []).append(e["idx"])
    for path, idxs in by_file.items():
        data = _load_json(path, {"items": []})
        for i in idxs:
            if 0 <= i < len(data.get("items") or []):
                data["items"][i]["cleaned"] = now
        _save_json(path, data)
    sing_idxs = [e["idx"] for e in todo if e["src"] == "sing"]
    if sing_idxs:
        idx_path = os.path.join(SING_ARCHIVE_DIR, "index.jsonl")
        try:
            rows = [json.loads(l) for l in open(idx_path, encoding="utf-8")
                    if l.strip()]
        except Exception:
            rows = []
        for i in sing_idxs:
            if 0 <= i < len(rows):
                rows[i]["cleaned"] = now
        tmp = idx_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, idx_path)


def execute(cfg=None):
    """真删待清清单本体并标记录。调用前须已预览确认(或自动模式)。"""
    todo, _entries, why = plan(cfg)
    if why:
        return {"ok": True, "text": f"没清: {why}。", "deleted": 0}
    if not todo:
        return {"ok": True, "text": "按当前规则没有要清的产出。", "deleted": 0}
    freed, done = 0, []
    seen = set()
    for e in todo:
        p = os.path.abspath(e["path"])
        if p in seen:
            done.append(e)
            continue
        seen.add(p)
        try:
            if e.get("is_dir"):
                import shutil
                shutil.rmtree(p)
            else:
                os.remove(p)
            freed += e["size"]
            done.append(e)
        except OSError:
            pass
    _mark_cleaned(done)
    return {"ok": True, "deleted": len(done), "freed": freed,
            "text": f"清完了: {len(done)} 条产出, 释放 {_fmt_size(freed)}。"
                    "记录已标已清理, 图库素材/参考图/声库没动。"}


def usage_text(entries):
    by_media = {}
    for e in entries:
        m = by_media.setdefault(e["media"], [0, 0])
        m[0] += 1
        m[1] += e["size"]
    parts = [f"{MEDIA_LABEL.get(m, m or '其他')} {v[0]} 条/{_fmt_size(v[1])}"
             for m, v in sorted(by_media.items())]
    total = sum(e["size"] for e in entries)
    return (f"产出占用: 共 {len(entries)} 条/{_fmt_size(total)}"
            + (f"({' · '.join(parts)})" if parts else ""))


def status_text(cfg=None):
    cfg = cfg or load_config()
    _todo, entries, _why = plan(cfg)
    lines = ["【产出清理】",
             "生成产出(生图/视频/动态漫/PV/音频)按期限/数量/体积清理, "
             "不动图库素材/参考图/声库采样。",
             usage_text(entries),
             f"开关: {'已开启' if cfg['enabled'] else '关(默认, 不删任何产出)'}"
             f" · 模式: {'自动(登记新产出后顺手清)' if cfg['auto'] else '手动确认(预览后执行才删)'}",
             f"期限: {'超' + str(cfg['days']) + '天清' if cfg['days'] else '不启用'}"
             f" · 数量: {'每人每类保留最近' + str(cfg['keep_per_kind']) + '条' if cfg['keep_per_kind'] else '不启用'}"
             f" · 体积: {'总占用超' + str(cfg['max_mb']) + 'MB从最旧清' if cfg['max_mb'] else '不启用'}",
             f"已投稿产出: {'一并清' if cfg['include_published'] else '默认保留'}",
             "可复制指令单独成行, 文字版 /产出清理 文字:",
             "/产出清理 状态",
             "/产出清理 开",
             "/产出清理 关",
             "/产出清理 期限 90",
             "/产出清理 数量 50",
             "/产出清理 体积 2048",
             "/产出清理 预览",
             "/产出清理 执行",
             "/产出清理 自动 开",
             "/产出清理 已投稿 包含",
             "数值填 0 = 该档不启用。"]
    return "\n".join(lines)


def preview_text(cfg=None):
    cfg = cfg or load_config()
    todo, entries, why = plan(cfg)
    if why:
        return f"【产出清理预览】\n{usage_text(entries)}\n没法预览: {why}。"
    if not todo:
        return (f"【产出清理预览】\n{usage_text(entries)}\n"
                "按当前规则没有要清的产出。")
    freed = sum({os.path.abspath(e['path']): e['size'] for e in todo}.values())
    oldest = time.strftime("%Y-%m-%d", time.localtime(todo[0]["ts"])) \
        if todo[0]["ts"] else "未知"
    lines = ["【产出清理预览】(还没删)",
             usage_text(entries),
             f"待清 {len(todo)} 条, 释放 {_fmt_size(freed)}, 最旧 {oldest}:"]
    for e in todo[:15]:
        when = time.strftime("%m-%d", time.localtime(e["ts"])) if e["ts"] \
            else "??"
        lines.append(f"- {when} {e['kind']} {e['title'] or '(无标题)'} "
                     f"{_fmt_size(e['size'])} [{e['reason']}]")
    if len(todo) > 15:
        lines.append(f"…还有 {len(todo) - 15} 条")
    if any(e.get("is_dir") for e in todo):
        lines.append("唱歌存档按整目录清(含 wav/工程/MIDI), 不是只删 mp3。")
    if not cfg["include_published"]:
        lines.append("已投稿成功的产出默认保留, 不在清单里。")
    lines.append("确认删发: /产出清理 执行")
    return "\n".join(lines)


def is_owner_private(ctx):
    if not ctx or ctx.get("group_kind") not in (None, "c2c"):
        return False
    return bool(ctx.get("is_owner") or ctx.get("from_owner"))


def cmd(ctx, arg):
    arg = (arg or "").strip()
    if not is_owner_private(ctx):
        return {"ok": True, "text": ""}  # 群里/普通人不露不生效
    cfg = load_config()
    parts = arg.split()
    head = parts[0] if parts else ""
    if not arg or head in ("状态", "status"):
        return {"ok": True, "text": status_text(cfg)}
    if head in ("开", "关") and len(parts) == 1:
        cfg["enabled"] = head == "开"
        save_config(cfg)
        return {"ok": True, "text":
                f"产出清理{'已开启' if cfg['enabled'] else '已关闭'}。"
                + ("先 /产出清理 预览 看清单, 确认再 /产出清理 执行。"
                   if cfg["enabled"] else "不会删任何产出。")}
    if head in ("期限", "数量", "体积"):
        key = {"期限": "days", "数量": "keep_per_kind", "体积": "max_mb"}[head]
        unit = {"期限": "天", "数量": "条", "体积": "MB"}[head]
        if len(parts) < 2 or not parts[1].isdigit():
            return {"ok": True, "text":
                    f"用法: /产出清理 {head} 数值({unit}, 0=该档不启用)"}
        cfg[key] = int(parts[1])
        save_config(cfg)
        return {"ok": True, "text":
                f"{head}档已设为 {cfg[key]}{unit}"
                + ("(不启用)。" if not cfg[key] else "。")
                + ("" if cfg["enabled"] else "清理总开关还关着, "
                   "/产出清理 开 后预览确认才删。")}
    if head == "自动":
        if len(parts) < 2 or parts[1] not in ("开", "关"):
            return {"ok": True, "text": "用法: /产出清理 自动 开|关(默认关, "
                    "手动预览确认; 开后登记新产出时顺手按规则清)"}
        cfg["auto"] = parts[1] == "开"
        save_config(cfg)
        return {"ok": True, "text":
                f"自动清理已{'开启: 登记新产出后顺手按规则清' if cfg['auto'] else '关闭: 回到手动预览确认'}。"
                + ("" if cfg["enabled"] else "(总开关还关着, 不会删)")}
    if head == "已投稿":
        if len(parts) < 2 or parts[1] not in ("包含", "保留"):
            return {"ok": True, "text":
                    "用法: /产出清理 已投稿 包含|保留(默认保留)"}
        cfg["include_published"] = parts[1] == "包含"
        save_config(cfg)
        return {"ok": True, "text":
                f"已投稿产出{'一并清' if cfg['include_published'] else '默认保留'}。"}
    if head in ("预览", "preview"):
        return {"ok": True, "text": preview_text(cfg)}
    if head in ("执行", "确认", "execute"):
        if not cfg["enabled"]:
            return {"ok": True, "text": "产出清理还关着, 没删。"
                    "先 /产出清理 开, 再预览确认。"}
        return execute(cfg)
    return {"ok": True, "text": status_text(cfg)}


def auto_clean():
    """登记新产出后调用: 总开关+自动都开才清, 否则直接返回不删。"""
    cfg = load_config()
    if not (cfg["enabled"] and cfg["auto"]):
        return {"ok": True, "text": "自动清理未开启, 没删。", "deleted": 0}
    return execute(cfg)


def maybe_auto_after_register(records_dir, default_dir):
    """产出登记后钩子: 只在真实记录目录时触发, 自测把目录重定向到
    临时目录时绝不碰真实产出。失败静默, 不影响登记本身。"""
    try:
        if os.path.abspath(records_dir) != os.path.abspath(default_dir):
            return
        auto_clean()
    except Exception:
        pass


def selftest():
    import tempfile
    global CONFIG_PATH, IMAGE_RECORDS_DIR, OUTPUT_RECORDS_DIR
    global SING_ARCHIVE_DIR, PUBLISH_DIR
    tmp = tempfile.mkdtemp(prefix="output-cleanup-selftest-")
    CONFIG_PATH = os.path.join(tmp, "cfg.json")
    IMAGE_RECORDS_DIR = os.path.join(tmp, "img")
    OUTPUT_RECORDS_DIR = os.path.join(tmp, "out")
    SING_ARCHIVE_DIR = os.path.join(tmp, "sing")
    PUBLISH_DIR = os.path.join(tmp, "publish")
    for d in (IMAGE_RECORDS_DIR, OUTPUT_RECORDS_DIR, SING_ARCHIVE_DIR):
        os.makedirs(d)
    import image_records
    import output_records
    image_records.DATA_DIR = IMAGE_RECORDS_DIR
    output_records.DATA_DIR = OUTPUT_RECORDS_DIR
    output_records.SING_ARCHIVE_DIR = SING_ARCHIVE_DIR
    now = time.time()
    files = {}
    def mk(name, size):
        p = os.path.join(tmp, name)
        with open(p, "wb") as f:
            f.write(b"x" * size)
        files[name] = p
        return p
    # alice: 旧图(100天前, 已投稿)/新图; 3个动态漫; 唱歌存档旧歌
    old_img = mk("old.png", 100)
    new_img = mk("new.png", 100)
    image_records.register("alice", "qq", "旧图", old_img, "群")
    image_records.register("alice", "qq", "新图", new_img, "群")
    img_data = image_records._load(image_records.user_key("alice"))
    img_data["items"][0]["ts"] = int(now - 100 * 86400)
    image_records._save(image_records.user_key("alice"), img_data)
    vids = [mk(f"v{i}.mp4", 1000) for i in range(3)]
    for i, v in enumerate(vids):
        output_records.register("alice", "qq", "动态漫", v, f"漫{i}", "群")
    out_data = output_records._load(output_records.user_key("alice"))
    for i, r in enumerate(out_data["items"]):
        r["ts"] = now - (3 - i) * 3600
    output_records._save(output_records.user_key("alice"), out_data)
    song = mk("song.mp3", 500)
    with open(os.path.join(SING_ARCHIVE_DIR, "index.jsonl"), "w",
              encoding="utf-8") as fh:
        fh.write(json.dumps({"uid": "alice", "platform": "qq",
                             "at": int(now - 100 * 86400), "title": "旧歌",
                             "files": {"mp3": song}},
                            ensure_ascii=False) + "\n")
    # 已投稿记录: old_img 投过 Pixiv 成功
    pub_user = os.path.join(PUBLISH_DIR, "users", "abc123")
    os.makedirs(pub_user)
    _save_json(os.path.join(pub_user, "records.json"),
               {"items": [{"status": "ok", "platform": "pixiv",
                           "video": old_img, "hash": "x", "ts": int(now)}]})
    owner = {"uid": "o", "platform": "qq", "is_owner": True,
             "group_kind": "c2c"}
    group = {"uid": "o", "platform": "qq", "is_owner": True,
             "group_kind": "group"}
    # 群里/普通人不露
    assert cmd(group, "状态")["text"] == ""
    assert cmd({"uid": "x", "group_kind": "c2c"}, "状态")["text"] == ""
    # 默认关: 状态显示占用, 执行不删, 预览不删
    st = cmd(owner, "状态")["text"]
    assert "关(默认" in st and "共 6 条" in st, st
    assert "没删" in cmd(owner, "执行")["text"]
    assert all(os.path.exists(p) for p in files.values())
    # 开+期限90: 预览只含旧歌(旧图已投稿保留), 预览不删
    cmd(owner, "开")
    cmd(owner, "期限 90")
    pv = cmd(owner, "预览")["text"]
    assert "待清 1 条" in pv and "旧歌" in pv and "旧图" not in pv, pv
    assert os.path.exists(song)
    # 已投稿包含后旧图进清单; 执行真删并标记录
    cmd(owner, "已投稿 包含")
    pv = cmd(owner, "预览")["text"]
    assert "待清 2 条" in pv, pv
    r = cmd(owner, "执行")
    assert r["deleted"] == 2 and not os.path.exists(song) \
        and not os.path.exists(old_img), r
    assert image_records._load(image_records.user_key("alice")) \
        ["items"][0].get("cleaned")
    rows = [json.loads(l) for l in
            open(os.path.join(SING_ARCHIVE_DIR, "index.jsonl"),
                 encoding="utf-8")]
    assert rows[0].get("cleaned")
    assert os.path.exists(new_img) and all(os.path.exists(v) for v in vids)
    # 数量档: 每类保留1条 -> 动态漫清2个最旧
    cmd(owner, "期限 0")
    cmd(owner, "数量 1")
    pv = cmd(owner, "预览")["text"]
    assert "待清 2 条" in pv, pv
    # 体积档: 关数量, 总占用约3.1KB, 上限0MB不启用; 设1MB不超不清
    cmd(owner, "数量 0")
    cmd(owner, "体积 1")
    assert "没有要清" in cmd(owner, "预览")["text"]
    # 体积真触发: 造一个2MB视频, 上限1MB从最旧清
    big = mk("big.mp4", 2 * 1024 * 1024)
    output_records.register("alice", "qq", "PV", big, "大PV", "群")
    pv = cmd(owner, "预览")["text"]
    assert "待清" in pv and "总占用超1MB" in pv, pv
    # 自动默认关不删; 开自动+总开关开才清
    assert auto_clean()["deleted"] == 0
    cmd(owner, "自动 开")
    r = auto_clean()
    assert r["deleted"] >= 1, r
    # 唱歌存档真实布局 <id>/song.mp3: 整目录计占用/清理
    adir = os.path.join(SING_ARCHIVE_DIR, "job123")
    os.makedirs(adir)
    open(os.path.join(adir, "song.mp3"), "wb").write(b"x" * 100)
    open(os.path.join(adir, "vocal.wav"), "wb").write(b"x" * 900)
    with open(os.path.join(SING_ARCHIVE_DIR, "index.jsonl"), "a",
              encoding="utf-8") as fh:
        fh.write(json.dumps({"uid": "alice", "platform": "qq", "id": "job123",
                             "at": int(now - 100 * 86400), "title": "目录歌"},
                            ensure_ascii=False) + "\n")
    cmd(owner, "开")
    cmd(owner, "体积 0")
    cmd(owner, "期限 90")
    pv = cmd(owner, "预览")["text"]
    assert "目录歌" in pv and "整目录清" in pv, pv
    r = cmd(owner, "执行")
    assert r["deleted"] >= 1 and not os.path.isdir(adir), r
    # 关总开关后执行不删
    cmd(owner, "关")
    assert "没删" in cmd(owner, "执行")["text"]
    assert oct(os.stat(CONFIG_PATH).st_mode)[-3:] == "600"
    print("output_cleanup selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--ctx", default="{}")
    ap.add_argument("--arg", default="")
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
        return
    if a.cmd == "auto":
        print(json.dumps(auto_clean(), ensure_ascii=False))
        return
    if a.cmd == "cmd":
        print(json.dumps(cmd(json.loads(a.ctx or "{}"), a.arg),
                         ensure_ascii=False))
        return
    print(json.dumps({"ok": False, "error": f"unknown cmd {a.cmd}"},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
