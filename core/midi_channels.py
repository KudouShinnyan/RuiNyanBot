#!/usr/bin/env python3
"""MIDI 渠道 + 本地缓存索引 (2026-12-26 锐锐定: 能接的渠道尽量接上,
本地逻辑自洽)。点唱翻唱找谱: 本地 midi_cache -> 多渠道按需单首
查询轮询(限频, 不批量爬) -> 查不到明说, 不拿模板旋律冒充。
版权档: public_domain(公有领域/CC) / personal(流行歌渠道无逐文件
许可, 只个人群内翻唱学习, 不上仓不投稿变现) / user(群友自发) /
unknown。缓存与索引只存本地 data/midi_cache/, 不上仓; 仓库只带
本模块与渠道说明。渠道查询是点唱按需只读, 无凭证无巡检, 默认开,
可经 data/midi_channels.json 关或改 search_url/限频。"""
import fcntl, hashlib, html, io, json, os, re, time, urllib.parse, urllib.request, zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
if os.path.basename(BASE) == "core":
    DATA = os.environ.get("QQ_DATA_DIR") or os.path.join(os.path.dirname(BASE), "data")
else:
    DATA = os.environ.get("QQ_DATA_DIR") or os.path.join(BASE, "data")
CACHE_DIR = os.environ.get("MIDI_CACHE_DIR") or os.path.join(DATA, "midi_cache")
INDEX_PATH = os.path.join(CACHE_DIR, "index.json")
CONFIG_PATH = os.path.join(DATA, "midi_channels.json")
UA = "RuiNyanBot midi-cover lookup (personal use, on-demand single file)"
MAX_MIDI_BYTES = 2000000
MAX_PROJECT_BYTES = 10000000
NEGATIVE_TTL = 7 * 86400

DEFAULT_CHANNELS = [
    {"name": "BitMidi", "license": "personal", "min_interval": 20,
     "search_url": "https://bitmidi.com/search?q={q}", "detail": True},
    {"name": "FreeMidi", "license": "personal", "min_interval": 20,
     "search_url": "https://www.freemidi.org/search?q={q}", "detail": True},
    {"name": "MIDIWorld", "license": "personal", "min_interval": 20,
     "search_url": "https://www.midiworld.com/search/?q={q}", "detail": True},
    {"name": "VGMusic", "license": "personal", "min_interval": 20,
     "search_url": "https://www.vgmusic.com/search.php?q={q}", "detail": True},
    {"name": "Mutopia", "license": "public_domain", "min_interval": 20,
     "search_url": "https://www.mutopiaproject.org/cgibin/make-table.cgi?searchingfor={q}",
     "detail": True},
]
# 中文/日文歌名 -> 渠道英文 slug 名(2026-12-26 千本樱: 缓存里是
# Senbonzakura, 用中文名查对不上还吃了负缓存)
TITLE_ALIASES = {"千本樱": "Senbonzakura", "千本桜": "Senbonzakura",
                 "senbonzakura": "Senbonzakura"}


def alias_title(title):
    return TITLE_ALIASES.get((title or "").strip().lower(),
                             TITLE_ALIASES.get((title or "").strip(), title))


# 工程文件渠道 (2026-12-27 锐锐定: 能接入的都接入, 工程 > MIDI,
# 工程逐音符歌词+延音更准)。按需单首查询限频不批量爬, 只读音符
# 歌词自己渲染, 署名来源, 不套参/不上仓/不投稿变现。无参优先。
# 搜索入口: Vocaloader /search?query=&type=sequence 已核; UTAU.forum
# XenForo 资源搜索; VSQX.TOP 站内搜索形状未实测, search_url 可经
# data/midi_channels.json 的 project_channels 覆盖修正。
DEFAULT_PROJECT_CHANNELS = [
    {"name": "VSQX.TOP", "license": "personal", "min_interval": 20,
     "search_url": "https://www.vsqx.top/search?keyword={q}", "detail": True},
    {"name": "Vocaloader", "license": "personal", "min_interval": 20,
     "search_url": "https://vocaloader.app/search?query={q}&type=sequence",
     "detail": True},
    {"name": "UTAU.forum", "license": "personal", "min_interval": 20,
     "search_url": "https://www.utau.forum/search/?keywords={q}&t=resource",
     "detail": True},
]


def project_channels():
    cfg = _load_json(CONFIG_PATH, {})
    if cfg.get("enabled") is False or cfg.get("project_enabled") is False:
        return []
    chans = [dict(c) for c in DEFAULT_PROJECT_CHANNELS]
    for name, over in (cfg.get("project_channels") or {}).items():
        hit = [c for c in chans if c["name"].lower() == str(name).lower()]
        if hit:
            hit[0].update(over or {})
        elif (over or {}).get("search_url"):
            chans.append(dict({"name": name, "license": "personal",
                               "min_interval": 20, "detail": True}, **over))
    return [c for c in chans if c.get("enabled") is not False]


LICENSE_LABEL = {"public_domain": "公有领域/CC",
                 "personal": "版权未清·仅个人翻唱学习",
                 "user": "群友自发", "unknown": "许可不明"}


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def channels():
    cfg = _load_json(CONFIG_PATH, {})
    if cfg.get("enabled") is False:
        return []
    chans = [dict(c) for c in DEFAULT_CHANNELS]
    for name, over in (cfg.get("channels") or {}).items():
        hit = [c for c in chans if c["name"].lower() == str(name).lower()]
        if hit:
            hit[0].update(over or {})
        elif (over or {}).get("search_url"):
            chans.append(dict({"name": name, "license": "unknown",
                               "min_interval": 20, "detail": True}, **over))
    return [c for c in chans if c.get("enabled") is not False]


def norm_key(title, artist=""):
    s = (artist + " " + title).lower()
    return re.sub(r"[\s\-_·・,，。:：;；!！?？'\"“”‘’()（）\[\]【】《》<>]+", "", s)


def _index():
    idx = _load_json(INDEX_PATH, {})
    idx.setdefault("entries", {})
    idx.setdefault("negative", {})
    idx.setdefault("channel_last", {})
    return idx


def _save_index(idx):
    os.makedirs(os.path.join(CACHE_DIR, "files"), exist_ok=True)
    tmp = INDEX_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, INDEX_PATH)


def _locked(fn):
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(INDEX_PATH + ".lock", "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        idx = _index()
        out = fn(idx)
        _save_index(idx)
        return out


PROJECT_EXTS = (".vsqx", ".vpr", ".vprx", ".ustx", ".ust", ".svp", ".s5p",
                ".ccs", ".ccst", ".ds", ".musicxml", ".mxl", ".xml", ".acep")

def _kind_of(e):
    return e.get("kind") or ("project" if (e.get("ext") or "") in PROJECT_EXTS else "midi")

def cache_lookup(title, artist="", kind=None):
    idx = _index()
    at = alias_title(title)
    bases = [norm_key(title, artist), norm_key(title),
             norm_key(at, artist), norm_key(at)]
    keys = []
    for b in bases:
        if kind:
            keys.append(b + "|" + kind)
        keys.append(b)  # 旧条目无 kind 后缀
    for key in keys:
        e = idx["entries"].get(key)
        if e and (not kind or _kind_of(e) == kind) and os.path.exists(
                os.path.join(CACHE_DIR, e.get("file") or "")):
            return dict(e, cache_key=key)
    nt = norm_key(alias_title(title))
    if len(nt) >= 2:
        for key, e in idx["entries"].items():
            base = key.split("|")[0]
            if (not kind or _kind_of(e) == kind) and (nt in base or base in nt) \
                    and os.path.exists(os.path.join(CACHE_DIR, e.get("file") or "")):
                return dict(e, cache_key=key)
    return None

def find_project(title, artist=""):
    """本地工程文件缓存(群友发过/登记的), 翻唱优先于 MIDI:
    工程带逐音符歌词+延音转音, 唱得更准。无工程渠道在线查,
    只查本地; 没有返回 None, 调用方再找 MIDI。"""
    hit = cache_lookup(title, artist, kind="project")
    if not hit:
        return None
    return {"ok": True, "entry": hit, "from_cache": True, "tried": [],
            "path": os.path.join(CACHE_DIR, hit["file"])}


def cache_store(title, artist, data, source, license_tier, track_idx=None,
                track_name="", lyrics_aligned=False, source_url="",
                kind="midi", ext=".mid", has_lyrics=None):
    if not data or len(data) > (MAX_PROJECT_BYTES if kind == "project"
                                 else MAX_MIDI_BYTES):
        return None
    if kind == "midi" and data[:4] != b"MThd":
        return None
    if kind == "project" and ext not in PROJECT_EXTS:
        return None
    digest = hashlib.sha256(data).hexdigest()[:16]
    rel = os.path.join("files", digest + (ext if kind == "project" else ".mid"))
    path = os.path.join(CACHE_DIR, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o600)
    entry = {"title": title, "artist": artist or "", "file": rel,
             "source": source, "license": license_tier,
             "track_idx": track_idx, "track_name": track_name or "",
             "lyrics_aligned": bool(lyrics_aligned), "kind": kind,
             "ext": ext if kind == "project" else ".mid",
             "has_lyrics": bool(has_lyrics) if has_lyrics is not None else bool(lyrics_aligned),
             "source_url": source_url or "", "added_at": int(time.time())}

    def put(idx):
        idx["entries"][norm_key(title, artist) + "|" + kind] = entry
        idx["negative"].pop(norm_key(title, artist), None)
        return entry
    return _locked(put)


def register_user_file(title, path, track_idx=None, track_name="",
                       lyrics_aligned=False):
    """群友发来的 MIDI 唱完登记索引, 下次点唱秒回。
    对方明确说用完删除的, 调用方不要登记。"""
    try:
        data = open(path, "rb").read()
    except Exception:
        return None
    return cache_store(title, "", data, "user", "user",
                       track_idx, track_name, lyrics_aligned)

def register_user_project(title, path, has_lyrics=False):
    """群友发来的工程文件唱完登记索引, 下次翻唱优先于 MIDI 秒回。
    对方明确说用完删除的, 调用方不要登记。"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in PROJECT_EXTS:
        return None
    try:
        data = open(path, "rb").read()
    except Exception:
        return None
    return cache_store(title, "", data, "user", "user",
                       lyrics_aligned=has_lyrics, kind="project",
                       ext=ext, has_lyrics=has_lyrics)


def _fetch(url, timeout=15, binary=False, limit=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read((limit or MAX_MIDI_BYTES) + 1)
    return data if binary else data.decode("utf-8", "ignore")


def _hrefs(page, base_url):
    out = []
    for m in re.finditer(r'href\s*=\s*["\']([^"\']+)["\']', page or "", re.I):
        u = html.unescape(m.group(1)).strip()
        if u and not u.startswith(("#", "javascript:", "mailto:")):
            out.append(urllib.parse.urljoin(base_url, u))
    return out


def _title_match(url, title, artist=""):
    slug = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "",
                   urllib.parse.unquote(url).lower())
    score = 0
    for word in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}",
                           (title + " " + artist).lower()):
        if len(word) >= 2 and word in slug:
            score += len(word)
    return score


def search_channel(chan, title, artist="", fetcher=None):
    """单渠道按需查询: 搜一页 -> 最相关结果 -> detail 再进一层 ->
    下载校验 MThd。返回 (data, url) 或 (None, 原因)。"""
    fetch = fetcher or _fetch
    q = urllib.parse.quote_plus((artist + " " + title).strip())
    url = chan["search_url"].format(q=q)
    try:
        page = fetch(url)
    except Exception as e:
        return None, chan["name"] + " 查询失败(" + type(e).__name__ + ")"
    links = _hrefs(page, url)
    direct = [u for u in links if re.search(r"\.(mid|midi)(\?|$)", u, re.I)]
    cand = [u for u in sorted(direct, key=lambda u: -_title_match(u, title, artist))
            if _title_match(u, title, artist) > 0]
    if not cand and chan.get("detail"):
        detail = [u for u in links
                  if not re.search(r"\.(mid|midi|mp3|pdf|zip)(\?|$)", u, re.I)]
        detail = [u for u in sorted(detail, key=lambda u: -_title_match(u, title, artist))
                  if _title_match(u, title, artist) > 0][:3]
        for durl in detail:
            try:
                dpage = fetch(durl)
            except Exception:
                continue
            dl = [u for u in _hrefs(dpage, durl)
                  if re.search(r"\.(mid|midi)(\?|$)", u, re.I)]
            if dl:
                cand = dl[:1]
                break
    if not cand:
        return None, chan["name"] + " 没搜到匹配结果"
    try:
        data = fetch(cand[0], binary=True)
    except Exception as e:
        return None, chan["name"] + " 下载失败(" + type(e).__name__ + ")"
    if not data or data[:4] != b"MThd" or len(data) > MAX_MIDI_BYTES:
        return None, chan["name"] + " 下到的不是有效 MIDI"
    return data, cand[0]


def _project_ext_of(url):
    path = urllib.parse.unquote(urllib.parse.urlparse(url).path).lower()
    for ext in PROJECT_EXTS + (".zip",):
        if path.endswith(ext):
            return ext
    return ""


def _extract_project(data, ext):
    """下载结果 -> (工程bytes, ext)。zip 里挑工程文件, 无参/base/
    untuned 优先(避套参), 其次歌词向格式 vsqx/ustx/svp 优先。"""
    if ext != ".zip":
        if not data or len(data) > MAX_PROJECT_BYTES:
            return None, ""
        head = data[:64].lstrip().lower()
        if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
            return None, ""
        return data, ext
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        return None, ""
    cands = []
    for info in zf.infolist():
        e = os.path.splitext(info.filename)[1].lower()
        if e in PROJECT_EXTS and info.file_size <= MAX_PROJECT_BYTES:
            name = info.filename.lower()
            score = (0 if re.search(r"无参|base|untuned|untune", name) else 2)
            score += {".vsqx": 0, ".ustx": 0, ".svp": 1, ".ust": 1}.get(e, 2)
            cands.append((score, info, e))
    if not cands:
        return None, ""
    cands.sort(key=lambda x: x[0])
    try:
        return zf.read(cands[0][1]), cands[0][2]
    except Exception:
        return None, ""


def search_project_channel(chan, title, artist="", fetcher=None):
    """单工程渠道: 搜一页 -> 歌名匹配的详情页(<=3) -> 工程/zip
    下载链接 -> 解包校验。返回 (data, ext, url) 或 (None,"",原因)。"""
    fetch = fetcher or _fetch
    q = urllib.parse.quote_plus((artist + " " + title).strip())
    url = chan["search_url"].format(q=q)
    try:
        page = fetch(url)
    except Exception as e:
        return None, "", chan["name"] + " 查询失败(" + type(e).__name__ + ")"
    if isinstance(page, bytes):
        page = page.decode("utf-8", "ignore")
    links = _hrefs(page, url)
    direct = [u for u in links if _project_ext_of(u)]
    cand = [u for u in sorted(direct, key=lambda u: -_title_match(u, title, artist))
            if _title_match(u, title, artist) > 0]
    if not cand and chan.get("detail"):
        detail = [u for u in links if not _project_ext_of(u)
                  and not re.search(r"\.(mp3|pdf|png|jpg|jpeg|gif)(\?|$)", u, re.I)]
        detail = [u for u in sorted(detail, key=lambda u: -_title_match(u, title, artist))
                  if _title_match(u, title, artist) > 0][:3]
        # 详情页链接本身常不带歌名(vn编号/sequences/id): 搜索页
        # 文本含歌名时, 取站内详情形链接兜底
        if not detail and _title_match(page, title, artist) > 0:
            detail = [u for u in links if re.search(
                r"/(project|sequences|songs|resources)/", u)][:3]
        for durl in detail:
            try:
                dpage = fetch(durl)
            except Exception:
                continue
            if isinstance(dpage, bytes):
                dpage = dpage.decode("utf-8", "ignore")
            dl = [u for u in _hrefs(dpage, durl) if _project_ext_of(u)]
            if dl:
                cand = sorted(dl, key=lambda u: (
                    0 if re.search(r"无参|base|untuned", urllib.parse.unquote(u), re.I)
                    else 1))[:1]
                break
    if not cand:
        return None, "", chan["name"] + " 没搜到匹配工程"
    try:
        data = fetch(cand[0], binary=True, limit=MAX_PROJECT_BYTES)
    except TypeError:
        data = fetch(cand[0], binary=True)
    except Exception as e:
        return None, "", chan["name"] + " 下载失败(" + type(e).__name__ + ")"
    data, ext = _extract_project(data, _project_ext_of(cand[0]))
    if not data:
        return None, "", chan["name"] + " 下到的不是有效工程文件"
    return data, ext, cand[0]


def find_project_online(title, artist="", fetcher=None, now=None, force=False):
    """工程渠道轮询(本地没有/本地没歌词另找时用)。查到存缓存
    kind=project; 歌词有无由调用方解析判断, 这里不唱无词版。"""
    now = now or time.time()
    idx = _index()
    neg_key = norm_key(title, artist) + "|project-online"
    neg = idx["negative"].get(neg_key)
    if neg and not force and now - neg.get("at", 0) < NEGATIVE_TTL:
        return {"ok": False, "entry": None, "from_cache": False,
                "tried": neg.get("tried") or [], "negative": True, "path": ""}
    tried = []
    for chan in project_channels():
        last = float(idx["channel_last"].get("proj:" + chan["name"]) or 0)
        if now - last < float(chan.get("min_interval") or 20):
            tried.append(chan["name"] + " 限频跳过")
            continue
        _locked(lambda i, n=chan["name"]:
                i["channel_last"].__setitem__("proj:" + n, now))
        data, ext, info = search_project_channel(
            chan, alias_title(title), artist, fetcher=fetcher)
        if data:
            entry = cache_store(title, artist, data, chan["name"],
                                chan.get("license") or "personal",
                                source_url=info, kind="project", ext=ext,
                                has_lyrics=False)
            if entry:
                return {"ok": True, "entry": entry, "from_cache": False,
                        "tried": tried,
                        "path": os.path.join(CACHE_DIR, entry["file"])}
            tried.append(chan["name"] + " 存缓存失败")
        else:
            tried.append(info)
    if tried and not any("限频" in t for t in tried):
        _locked(lambda i: i["negative"].__setitem__(
            neg_key, {"at": now, "tried": tried}))
    return {"ok": False, "entry": None, "from_cache": False,
            "tried": tried, "negative": False, "path": ""}



def find_midi(title, artist="", fetcher=None, now=None, force=False):
    """先本地后渠道。{ok, entry, path, from_cache, tried, negative}"""
    now = now or time.time()
    hit = cache_lookup(title, artist, kind="midi")
    if hit:
        return {"ok": True, "entry": hit, "from_cache": True, "tried": [],
                "path": os.path.join(CACHE_DIR, hit["file"])}
    idx = _index()
    neg = idx["negative"].get(norm_key(title, artist)) or \
        idx["negative"].get(norm_key(title))
    if neg and not force and now - neg.get("at", 0) < NEGATIVE_TTL:
        return {"ok": False, "entry": None, "from_cache": False,
                "tried": neg.get("tried") or [], "negative": True, "path": ""}
    tried = []
    for chan in channels():
        last = float(idx["channel_last"].get(chan["name"]) or 0)
        if now - last < float(chan.get("min_interval") or 20):
            tried.append(chan["name"] + " 限频跳过")
            continue
        _locked(lambda i, n=chan["name"]: i["channel_last"].__setitem__(n, now))
        data, info = search_channel(chan, alias_title(title), artist, fetcher=fetcher)
        if data:
            entry = cache_store(title, artist, data, chan["name"],
                                chan.get("license") or "unknown",
                                source_url=info)
            if entry:
                return {"ok": True, "entry": entry, "from_cache": False,
                        "tried": tried,
                        "path": os.path.join(CACHE_DIR, entry["file"])}
            tried.append(chan["name"] + " 存缓存失败")
        else:
            tried.append(info)
    if tried and not any("限频" in t for t in tried):
        _locked(lambda i: i["negative"].__setitem__(
            norm_key(title, artist), {"at": now, "tried": tried}))
    return {"ok": False, "entry": None, "from_cache": False,
            "tried": tried, "negative": False, "path": ""}


def selftest():
    import tempfile
    global CACHE_DIR, INDEX_PATH, CONFIG_PATH
    td = tempfile.mkdtemp()
    CACHE_DIR = os.path.join(td, "midi_cache")
    INDEX_PATH = os.path.join(CACHE_DIR, "index.json")
    CONFIG_PATH = os.path.join(td, "midi_channels.json")
    fake = b"MThd" + b"\x00" * 40
    e = cache_store("东风破", "周杰伦", fake, "user", "user",
                    track_idx=1, track_name="mainline", lyrics_aligned=True)
    assert e and e["license"] == "user"

    def boom(*a, **k):
        raise AssertionError("本地命中不该查渠道")
    r = find_midi("东风破", fetcher=boom)
    assert r["ok"] and r["from_cache"], r

    def fake_fetch(url, binary=False):
        if binary:
            return fake
        if "bitmidi" in url:
            return "<html>no results</html>"
        if "download3" in url:
            return '<a href="/files/hello.mid">Download MIDI</a>'
        return '<a href="/download3-1-hello-world">Hello World</a>'
    r = find_midi("Hello World", fetcher=fake_fetch, now=100000.0)
    assert r["ok"] and not r["from_cache"], r
    assert r["entry"]["source"] == "FreeMidi", r
    assert r["entry"]["license"] == "personal", r
    assert r["tried"] and "BitMidi" in r["tried"][0], r
    r2 = find_midi("Another Song", fetcher=fake_fetch, now=100005.0)
    assert any("限频" in t for t in r2["tried"]), r2
    r3 = find_midi("不存在的歌xyz", fetcher=lambda u, binary=False: "<html></html>",
                   now=200000.0)
    assert not r3["ok"] and len(r3["tried"]) >= 4, r3
    r4 = find_midi("不存在的歌xyz", fetcher=fake_fetch, now=200100.0)
    assert not r4["ok"] and r4.get("negative"), r4
    assert cache_store("x", "", b"not midi", "user", "user") is None
    # 工程优先于 MIDI: 同名两份并存, find_project 命中工程, find_midi 命中 MIDI
    pf = os.path.join(td, "song.vsqx")
    open(pf, "wb").write(b"<vsq4/>fake-project")
    assert register_user_project("东风破", pf, has_lyrics=True)
    fp = find_project("东风破")
    assert fp and fp["entry"]["kind"] == "project" and fp["entry"]["has_lyrics"], fp
    assert find_midi("东风破", fetcher=boom)["entry"].get("kind", "midi") == "midi"
    assert find_project("没这首歌") is None
    # 工程渠道: 搜索页详情->zip解包无参优先, 存 kind=project
    import io as _io, zipfile as _zf
    _buf = _io.BytesIO()
    with _zf.ZipFile(_buf, "w") as _z:
        _z.writestr("senbonzakura tuned.vsqx", b"<vsq4>tuned</vsq4>")
        _z.writestr("senbonzakura base.vsqx", b"<vsq4>base</vsq4>")
    _zip = _buf.getvalue()
    def proj_fetch(url, binary=False, limit=None):
        if binary:
            return _zip
        if "vocaloader" in url and "search" in url:
            return '<a href="/sequences/2332">Senbonzakura</a>'
        if "sequences/2332" in url:
            return '<a href="/files/senbonzakura.zip">Download</a>'
        return "<html>none</html>"
    rp = find_project_online("Senbonzakura", fetcher=proj_fetch, now=300000.0)
    assert rp["ok"] and rp["entry"]["kind"] == "project", rp
    assert rp["entry"]["source"] == "Vocaloader", rp
    assert b"base" in open(rp["path"], "rb").read(), rp
    assert find_project("Senbonzakura")["entry"]["ext"] == ".vsqx"
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump({"enabled": False}, f)
    assert channels() == [] and project_channels() == []
    print("midi_channels selftest ok")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        selftest()
    elif len(sys.argv) > 2 and sys.argv[1] == "find":
        print(json.dumps(find_midi(sys.argv[2],
                                   sys.argv[3] if len(sys.argv) > 3 else ""),
                         ensure_ascii=False, indent=1))
    else:
        print("usage: midi_channels.py selftest | find <歌名> [歌手]")
