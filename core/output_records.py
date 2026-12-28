#!/usr/bin/env python3
"""统一产出记录(2026-12-28): 视频/动态漫/PV/MV/唱歌/编曲音频按人登记,
供 /投稿 按平台类型默认投最近产出(Pixiv/小红书图文->最近图,
B站/抖音/快手/YouTube->最近视频, 音乐平台->最近音频)。

生图记录仍在 image_records.py(同 key 公式), 本模块管视频/音频并能
合并读生图。唱歌存档 sing_archive 已有按人存档, 音频最近产出直接
复用扫描 index, 不重复登记。按账号哈希隔离存
data/output_records/<hash>.json(0600 不入仓), 每人最近 200 条,
只删旧记录不删文件; 文件已不存在标失效。
调用: output_records.py register --uid <账号哈希> --platform qq
        --kind 动态漫|PV|MV|生视频|唱歌|编曲 --path <成品路径>
        --title <标题摘要> --source <群/私信>
      output_records.py selftest
输出一行 JSON。
"""
import argparse
import hashlib
import json
import os
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE) if os.path.basename(_HERE) == "core" else _HERE
DATA_DIR = os.environ.get("OUTPUT_RECORDS_DIR") or os.path.join(
    _ROOT, "data", "output_records")
SING_ARCHIVE_DIR = os.environ.get("SING_ARCHIVE_DIR") or os.path.join(
    _ROOT, "data", "sing_archive")
MAX_PER_USER = 200

# kind -> 媒体类型; 别名归一到标准 kind
KIND_MEDIA = {
    "生图": "image", "改图": "image", "图": "image",
    "生视频": "video", "动态漫": "video", "PV": "video", "MV": "video",
    "视频": "video",
    "唱歌": "audio", "编曲": "audio", "音频": "audio", "音乐": "audio",
}
KIND_ALIAS = {"pv": "PV", "mv": "MV", "音乐视频": "PV", "歌": "唱歌"}


def norm_kind(kind):
    k = (kind or "").strip()
    return KIND_ALIAS.get(k.lower(), k)


def media_of(kind):
    return KIND_MEDIA.get(norm_kind(kind), "")


def user_key(uid, platform="qq"):
    if not uid:
        return ""
    return hashlib.sha256(f"{platform}:{uid}".encode()).hexdigest()[:16]


def _path(key):
    return os.path.join(DATA_DIR, key + ".json")


def _load(key):
    try:
        with open(_path(key), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {"items": []}
    except Exception:
        return {"items": []}


def _save(key, data):
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        os.chmod(DATA_DIR, 0o700)
    except OSError:
        pass
    tmp = _path(key) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, _path(key))


def register(uid, platform, kind, path, title="", source=""):
    key = user_key(uid, platform)
    kind = norm_kind(kind)
    if not key or not path or kind not in KIND_MEDIA:
        return {"ok": False, "text": "登记失败: 缺账号/路径或类型不对。"}
    if KIND_MEDIA[kind] == "image":
        return {"ok": False, "text": "生图登记走 image_records.py。"}
    data = _load(key)
    rec = {"ts": time.time(), "kind": kind, "media": KIND_MEDIA[kind],
           "path": path, "title": (title or "")[:80], "source": source or ""}
    data["items"].append(rec)
    data["items"] = data["items"][-MAX_PER_USER:]
    _save(key, data)
    try:  # 产出清理自动模式钩子(默认关, 开了才顺手清)
        import output_cleanup
        output_cleanup.maybe_auto_after_register(
            DATA_DIR, os.path.join(_ROOT, "data", "output_records"))
    except Exception:
        pass
    return {"ok": True, "text": f"已登记{kind}产出(共{len(data['items'])}条)。",
            "count": len(data["items"])}


def _sing_archive_audio(key):
    """复用唱歌存档: index 里 uid/platform 算出同 key 的音频产出。"""
    out = []
    idx = os.path.join(SING_ARCHIVE_DIR, "index.jsonl")
    try:
        rows = [json.loads(l) for l in open(idx, encoding="utf-8") if l.strip()]
    except Exception:
        return out
    for r in rows:
        if user_key(str(r.get("uid") or ""), r.get("platform") or "qq") != key:
            continue
        mp3 = (r.get("files") or {}).get("mp3") or ""
        if not mp3 and r.get("id"):
            # 真实存档布局 data/sing_archive/<id>/song.mp3
            cand = os.path.join(SING_ARCHIVE_DIR, str(r["id"]), "song.mp3")
            mp3 = cand if os.path.exists(cand) else ""
        if mp3 and not r.get("cleaned"):
            out.append({"ts": int(r.get("at") or 0), "kind": "唱歌",
                        "media": "audio", "path": mp3,
                        "title": (r.get("title") or "")[:80],
                        "source": "唱歌存档"})
    return out


def items_newest_first(key, media=None, kind=None):
    """本人产出最近在前; media=image 时合并生图记录。"""
    items = list(_load(key)["items"])
    if media in (None, "audio") and kind in (None, "唱歌"):
        have = {i["path"] for i in items}
        items += [i for i in _sing_archive_audio(key)
                  if i["path"] not in have]
    if media in (None, "image") and kind in (None, "生图", "改图", "图"):
        try:
            import image_records
            for r in image_records.items_newest_first(key):
                items.append({"ts": r.get("ts", 0),
                              "kind": r.get("kind") or "生图",
                              "media": "image", "path": r.get("path", ""),
                              "title": (r.get("prompt") or "")[:80],
                              "source": r.get("source", "")})
        except ImportError:
            pass
    if kind:
        items = [i for i in items if i.get("kind") == norm_kind(kind)]
    elif media:
        items = [i for i in items if i.get("media") == media]
    return sorted(items, key=lambda i: i.get("ts", 0), reverse=True)


def get_nth(key, n, media=None, kind=None):
    items = items_newest_first(key, media, kind)
    return items[n - 1] if 1 <= n <= len(items) else None


def latest(key, media=None, kind=None):
    return get_nth(key, 1, media, kind)


def selftest():
    import tempfile
    global DATA_DIR, SING_ARCHIVE_DIR
    tmp = tempfile.mkdtemp(prefix="output-records-selftest-")
    DATA_DIR = os.path.join(tmp, "out")
    SING_ARCHIVE_DIR = os.path.join(tmp, "sing")
    os.makedirs(SING_ARCHIVE_DIR)
    import image_records
    image_records.DATA_DIR = os.path.join(tmp, "img")
    f = {}
    for name in ("a.mp4", "b.mp4", "c.mp3", "d.png", "e.mp3"):
        f[name] = os.path.join(tmp, name)
        open(f[name], "wb").write(b"x")
    assert register("alice", "qq", "动态漫", f["a.mp4"], "雨天借伞", "群")["ok"]
    assert register("alice", "qq", "PV", f["b.mp4"], "某首歌PV", "私信")["ok"]
    assert register("alice", "qq", "编曲", f["c.mp3"], "现编一首", "群")["ok"]
    assert register("bob", "qq", "动态漫", f["a.mp4"], "别人的", "群")["ok"]
    assert not register("alice", "qq", "生图", f["d.png"])["ok"]  # 图走生图记录
    image_records.register("alice", "qq", "戴墨镜的猫", f["d.png"], "群", "生图")
    # 唱歌存档复用: index 一条 alice 的歌
    with open(os.path.join(SING_ARCHIVE_DIR, "index.jsonl"), "w",
              encoding="utf-8") as fh:
        fh.write(json.dumps({"uid": "alice", "platform": "qq",
                             "at": int(time.time()) + 10, "title": "存档歌",
                             "files": {"mp3": f["e.mp3"]}},
                            ensure_ascii=False) + "\n")
        fh.write(json.dumps({"uid": "bob", "platform": "qq",
                             "at": int(time.time()) + 20, "title": "别人的歌",
                             "files": {"mp3": f["c.mp3"]}},
                            ensure_ascii=False) + "\n")
    ak, bk = user_key("alice"), user_key("bob")
    assert latest(ak, "video")["kind"] == "PV"          # 最近视频谁最新投谁
    assert latest(ak, kind="动态漫")["title"] == "雨天借伞"  # 类型指定
    assert latest(ak, "image")["title"] == "戴墨镜的猫"  # 合并生图记录
    assert latest(ak, "audio")["title"] == "存档歌"     # 复用唱歌存档
    assert latest(bk, "video")["title"] == "别人的"      # 按人隔离
    assert get_nth(ak, 2, "video")["kind"] == "动态漫"
    assert latest(user_key("carol"), "video") is None
    assert oct(os.stat(_path(ak)).st_mode)[-3:] == "600"
    print("output_records selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--uid", default="")
    ap.add_argument("--platform", default="qq")
    ap.add_argument("--kind", default="")
    ap.add_argument("--path", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--source", default="")
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
        return
    if a.cmd == "register":
        print(json.dumps(register(a.uid, a.platform, a.kind, a.path,
                                  a.title, a.source), ensure_ascii=False))
        return
    print(json.dumps({"ok": False, "error": f"unknown cmd {a.cmd}"},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
