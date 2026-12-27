#!/usr/bin/env python3
"""额外真采样乐器渲染 (2026-12-27 项目口径)。

像古筝 (guzheng.py) 一样单独映射: 编曲对应乐器轨本地换真采样,
其余轨走默认 GM 音源, MIDI 本体仍写 GM program 兼容传站;
回退链 (2026-12-27 定): Pianobook 目录 pianobook-<key>/ 优先,
缺失回退旧采样目录, 再缺回退 GM, 不中断; 文档保留旧来源作备选,
没 Pianobook 账号也能抄旧的。采样只存本地
<ARRANGE_ENGINE_DIR>/soundfonts/<乐器目录>/, 不入仓, 获取方式与
授权见 core/music.md。格式认 SFZ (region 映射) 与逐音 WAV/MP3
目录 (文件名带 MIDI 音高)。SF2 整库 (如 Salamander SF2) 由
arrange.py 用 FluidSynth 单独渲该轨, 不走本模块。

乐器注册表 INSTRUMENTS: key -> 目录名候选 + SFZ 偏好 + 形态。
形态 sustain=长音循环/淡出 (二胡/笛子/弦乐), decay=自然衰减
(吉他/贝斯/琵琶), drums=GM 鼓音 one-shot。
"""
import os
import re
import subprocess
import wave

SR = 44100

# key: (中文名, 目录候选, sfz 文件名偏好关键词, 形态, 默认增益)
INSTRUMENTS = {
    "erhu": ("二胡", ["erhu-aliexpress", "erhu"], ["sustain", "long"],
             "sustain", 0.9),
    "dizi": ("竹笛", ["dizi-freesound", "dizi", "mdm-dizi"], ["dizi"],
             "sustain", 0.8),
    "pipa": ("琵琶", ["pipa"], ["pipa"], "decay", 0.9),
    "violin": ("小提琴", ["vsco2-strings", "strings"],
               ["sviolin vib", "sviolin", "violin"], "sustain", 0.85),
    "cello": ("大提琴", ["vsco2-strings", "strings"],
              ["celloenssusvib", "celloens", "cello"], "sustain", 0.85),
    "strings": ("弦乐组", ["vsco2-strings", "strings"],
                ["violinenssusvib", "violinens", "violin"], "sustain", 0.8),
    "guitar": ("木吉他", ["guitar-acoustic", "guitar"], ["guitar"],
               "decay", 0.9),
    "eguitar": ("电吉他", ["guitar-electric", "eguitar"],
                ["basic", "guitar"],
                "decay", 0.85),
    "bass": ("电贝斯", ["bass-electric", "bass"], ["dirty", "bass"], "decay", 0.95),
    "drums": ("鼓组", ["drums-virtuosity", "drums"], ["drum"],
              "drums", 0.95),
    "shamisen": ("三味线", ["shamisen"], ["shamisen"], "decay", 0.9),
    "shakuhachi": ("尺八", ["shakuhachi"], ["shakuhachi"],
                   "sustain", 0.85),
    # 太鼓: Pianobook Low Explosive Taiko 优先 (find_dir 自动),
    # SCC 版 CC BY-SA 要署名已停用不用, 旧备选 taiko-cc0, 再缺 GM 116
    "taiko": ("太鼓", ["taiko-cc0"], ["taiko"], "drums", 0.95),
    "shinobue": ("篠笛", ["shinobue"], ["shinobue"], "sustain", 0.8),
    "suona": ("唢呐", ["suona"], ["suona"], "sustain", 0.85),
    "guqin": ("古琴", ["guqin-rafaelcaro-freesound", "guqin"],
              ["guqin"], "decay", 0.9),
    "yangqin": ("扬琴", ["yangqin"], ["yangqin"], "decay", 0.9),
    "harp": ("竖琴", ["vsco2-strings", "harp-vcsl-vsco2", "harp"],
             ["harp.sfz", "harp"],
             "decay", 0.85),
    "choir": ("合唱", ["choir-epic-choir", "choir"], ["choir", "ah"],
              "sustain", 0.75),
    "folkperc": ("民族打击乐", ["folkperc-vcsl", "folkperc"],
                 ["gong", "wood"], "drums", 0.9),
}

_CACHE = {}
# 实测映射音高修正 (SFZ 标注与采样实际音高差): 二胡 d5 文件
# FFT/自相关 292Hz=D4(62), SFZ pitch_keycenter 标 50, 差 +12。
PITCH_CORRECTION = {"erhu": 12}
# 长音颤音 (包里有 vibrato LFO 定义或乐器本身带揉弦的):
# 渲染层保守加 ±12 音分 5Hz 延迟调制, 0.4s 后渐入。
VIBRATO_KEYS = {"erhu", "dizi", "violin", "cello", "strings",
                "shakuhachi", "shinobue", "suona", "choir"}


def find_dir(engine_dir, key):
    spec = INSTRUMENTS.get(key)
    if not spec:
        return None
    env = os.environ.get(f"EXTRA_SAMPLE_{key.upper()}_DIR")
    if env and os.path.isdir(env):
        return env
    sf_root = os.path.join(engine_dir, "soundfonts")
    # Pianobook 包优先于旧采样 (回退链见模块头)
    candidates = [f"pianobook-{key}"] + list(spec[1])
    # 逐候选精确+带后缀一起判, 保证 Pianobook 带后缀目录也优先于旧采样
    for name in candidates:
        d = os.path.join(sf_root, name)
        if os.path.isdir(d):
            return d
        if os.path.isdir(sf_root):
            for cand in sorted(os.listdir(sf_root)):
                if cand.startswith(name + "-") and \
                        "none-found" not in cand and \
                        "disabled" not in cand and \
                        os.path.isdir(os.path.join(sf_root, cand)):
                    return os.path.join(sf_root, cand)
    return None


def _sfz_files(d):
    out = []
    for root, _dirs, files in os.walk(d):
        for f in files:
            if f.lower().endswith(".sfz"):
                out.append(os.path.join(root, f))
    return sorted(out)


def find_sfz(engine_dir, key):
    """按偏好关键词挑 SFZ; sustain 形态避开 short/staccato/pizz。"""
    d = find_dir(engine_dir, key)
    if not d:
        return None
    files = _sfz_files(d)
    if not files:
        return None
    spec = INSTRUMENTS[key]
    def score(p):
        name = os.path.basename(p).lower()
        s = 0
        for i, kw in enumerate(spec[2]):
            if kw.replace(" ", "") in name.replace(" ", "").replace("_", "").replace("-", ""):
                s += 10 - i
        if spec[3] == "sustain":
            for bad in ("short", "staccato", "pizz", "spiccato",
                        "tremolo", "marcato"):
                if bad in name:
                    s -= 8
        if "quiet" in name:
            s -= 5
        if "-ks" in name or "_ks" in name:
            s -= 20  # keyswitch 合集不直接用, 挑单一奏法 SFZ
        return s
    files.sort(key=lambda p: (-score(p), p))
    return files[0]


# 只有原料不够格当音源的 (尺八 CC0 单音/古琴开放弦一遍),
# 目录保留作素材, 渲染回退 GM, 不拿单音移调冒充逐音库。
NOT_USABLE = {"guqin"}  # 尺八 Pianobook 包接入后可用 (2026-12-27)


def available(engine_dir, key):
    if key in NOT_USABLE:
        return False
    if not find_dir(engine_dir, key):
        return False
    try:
        import numpy  # noqa: F401
        from scipy.signal import resample  # noqa: F401
    except Exception:
        return False
    if find_sfz(engine_dir, key) or _note_files(engine_dir, key):
        return True
    if key in ("pipa", "taiko") and _special_regions(engine_dir, key):
        return True
    if key == "folkperc":  # 无 SFZ, 文件名映射
        d = find_dir(engine_dir, key)
        return bool(d and any(f.lower().endswith(".wav")
                              for _r, _d, fs in os.walk(d) for f in fs))
    return False


def _note_files(engine_dir, key):
    """逐音文件目录: 文件名含 _NNN_ MIDI 音高 (笛子包) 或
    奏法前缀+音名 (三味线 ffC4.wav)。返回 pitch->[路径]。"""
    d = find_dir(engine_dir, key)
    if not d:
        return {}
    out = {}
    for root, _dirs, files in os.walk(d):
        for f in files:
            if not f.lower().endswith((".wav", ".mp3", ".flac", ".ogg")):
                continue
            m = re.search(r"[_-](\d{2,3})[_-]", f)
            if m and 20 <= int(m.group(1)) <= 110:
                out.setdefault(int(m.group(1)), []).append(
                    os.path.join(root, f))
                continue
            m = re.fullmatch(
                r"(ff|f|sukui|pizz|p)?([A-G]#?\d)\.(wav|mp3|flac|ogg)",
                f, re.I)
            if m:
                pitch = _keynum(m.group(2), None)
                if pitch:
                    out.setdefault(pitch, []).append(
                        os.path.join(root, f))
    return out


# ---------------- SFZ 解析 ----------------
def _expand_includes(path, depth=0):
    """SFZ #include 内联展开 (相对当前文件目录), 防循环。"""
    if depth > 6:
        return ""
    base = os.path.dirname(path)
    text = open(path, encoding="utf-8", errors="ignore").read()
    text = re.sub(r"//[^\n]*", "", text)
    def repl(m):
        ip = os.path.normpath(os.path.join(
            base, m.group(1).replace("\\", "/")))
        return _expand_includes(ip, depth + 1) if os.path.exists(ip) else ""
    return re.sub(r'#include\s+"([^"]+)"', repl, text)


def _parse_sfz(path):
    """返回 regions 列表, 每 region 是 opcode dict (含 sample 绝对路径)。
    global/master/group 继承, region 覆盖; sample 路径相对 SFZ
    所在目录 + default_path。trigger 非 attack 的 (release/legato
    等) 单独标记 _trigger 留给渲染层按需用。"""
    base = os.path.dirname(path)
    text = _expand_includes(path)
    default_path = ""
    m = re.search(r"default_path\s*=\s*(\S+)", text)
    if m:
        default_path = m.group(1).replace("\\", "/")
    regions = []
    stack = {"global": {}, "master": {}, "group": {}}
    cur, cur_head = None, None
    # 先按 header 切段, 段内 opcode=value (sample 值可含空格)
    parts = re.split(r"<(\w+)>", text)
    for i in range(1, len(parts), 2):
        head = parts[i].lower()
        body = parts[i + 1] if i + 1 < len(parts) else ""
        ops = {}
        # opcode 边界: 空格+词= ; sample 值吞到下一个 opcode 前
        for om in re.finditer(
                r"(\w+)\s*=\s*(.*?)(?=\s+\w+\s*=|$)", body, re.S):
            k = om.group(1).lower()
            v = om.group(2).strip()
            if k != "sample":
                v = v.split()[0] if v.split() else v
            ops[k] = v
        if head == "global":
            stack = {"global": ops, "master": {}, "group": {}}
        elif head == "master":
            stack["master"] = ops
            stack["group"] = {}
        elif head == "group":
            stack["group"] = ops
        elif head == "region":
            r = {}
            for lvl in ("global", "master", "group"):
                r.update(stack[lvl])
            r.update(ops)
            regions.append(r)
    out = []
    for r in regions:
        sample = r.get("sample", "").replace("\\", "/")
        if not sample or sample.startswith("*"):
            continue
        pth = os.path.normpath(os.path.join(base, default_path, sample))
        if not os.path.exists(pth):
            p2 = os.path.normpath(os.path.join(base, sample))
            # 再试: 任意层级同名文件 (包结构不规范时)
            if os.path.exists(p2):
                pth = p2
            else:
                found = None
                for root, _d, files in os.walk(
                        os.path.dirname(base) if os.path.basename(base)
                        == "Programs" else base):
                    if os.path.basename(sample) in files:
                        found = os.path.join(
                            root, os.path.basename(sample))
                        break
                if not found:
                    continue
                pth = found
        r["_path"] = pth
        r["_trigger"] = r.get("trigger", "attack")
        out.append(r)
    return out


def _f(r, k, default):
    try:
        return float(r.get(k, default))
    except (TypeError, ValueError):
        return default


def _keynum(v, default):
    if v is None:
        return default
    v = str(v).strip()
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    m = re.fullmatch(r"([a-gA-G])([#b]?)(-?\d+)", v)
    if not m:
        return default
    base = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
    n = base[m.group(1).lower()] + (1 if m.group(2) == "#" else
                                    -1 if m.group(2) == "b" else 0)
    return n + (int(m.group(3)) + 1) * 12


def _load_audio(path):
    """任意音频 -> float32 立体声 @SR (ffmpeg 解码, 本地)。"""
    import numpy as np
    key = (path, os.path.getmtime(path))
    if key in _CACHE:
        return _CACHE[key]
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-ar", str(SR),
         "-ac", "2", "-f", "f32le", "-"],
        capture_output=True, timeout=120)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError(f"采样解码失败 {path}")
    x = np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, 2).copy()
    # 裁 attack 前静音 (三味线原始 WAV 静音头 10ms-1.34s 不齐,
    # 不裁节奏飘); 阈值峰值 -50dB, 保留 2ms
    mono = np.max(np.abs(x), axis=1)
    peak = float(mono.max()) if len(mono) else 0
    if peak > 0:
        idx = np.nonzero(mono > peak * 0.003)[0]
        if len(idx) and idx[0] > 200:
            x = x[max(0, int(idx[0]) - 88):]
    if len(_CACHE) > 400:
        _CACHE.clear()
    _CACHE[key] = x
    return x


def _regions_for(engine_dir, key, articulation=None):
    if key in ("choir", "folkperc", "pipa", "taiko"):
        regs = _special_regions(engine_dir, key, articulation)
        if regs:
            return regs
    sfz = None
    if articulation:
        d = find_dir(engine_dir, key)
        if d:
            for f in _sfz_files(d):
                if articulation in os.path.basename(f).lower():
                    sfz = f
                    break
    if not sfz:
        sfz = find_sfz(engine_dir, key)
    if sfz:
        regs = _parse_sfz(sfz)
        # 只留 attack/first 触发 (legato/release 不当普通音叠)
        regs = [r for r in regs
                if r.get("_trigger", "attack") in ("attack", "first")]
        corr = PITCH_CORRECTION.get(key, 0)
        if corr:
            for r in regs:
                for k in ("lokey", "hikey", "pitch_keycenter", "key"):
                    if k in r:
                        r[k] = str(_keynum(r[k], 60) + corr)
        if regs:
            return regs
    notes = _note_files(engine_dir, key)
    regs = []
    for pitch, paths in sorted(notes.items()):
        for pth in paths:
            regs.append({"_path": pth, "lokey": pitch, "hikey": pitch,
                         "pitch_keycenter": pitch})
    return regs


def _special_regions(engine_dir, key, articulation=None):
    if key == "choir":
        # 四声部 ah 元音合并 (单 SFZ 只有一个声部音域);
        # p/mf/f 三层靠 CC1 交叉淡化, 渲染层按 vel 选层
        d = find_dir(engine_dir, key)
        regs = []
        for part in ("S", "A", "T", "B"):
            f = os.path.join(d, f"{part}_ah.sfz") if d else ""
            if os.path.exists(f):
                regs += [r for r in _parse_sfz(f)
                         if r.get("_trigger", "attack") == "attack"]
        if regs:
            return regs
    if key == "folkperc":
        # VCSL 无 SFZ: 按文件名映射 锣(低)/木鱼(中)/镲(高)
        d = find_dir(engine_dir, key)
        regs = []
        if d:
            for root, _dd, files in os.walk(d):
                for f in files:
                    low = (root + "/" + f).lower()
                    if not f.lower().endswith((".wav", ".mp3")):
                        continue
                    if "gong 1" in low and "scrape" not in low:
                        lo, hi = 0, 47
                    elif "woodblock" in low:
                        lo, hi = 48, 71
                    elif "clash cymbals" in low:
                        lo, hi = 72, 127
                    else:
                        continue
                    regs.append({"_path": os.path.join(root, f),
                                 "lokey": lo, "hikey": hi,
                                 "pitch_keycenter": (lo + hi) // 2})
        if regs:
            return regs
    if key == "pipa":
        # Pianobook Pipa (Eamon, Kontakt 包自有 WAV): 文件名
        # pipa pluck/tremolo low|med|high velocity NN <音名> RR.wav
        # tremolo=轮指长音奏法, pluck=弹拨; 三力度层
        d = find_dir(engine_dir, key)
        regs = []
        if d:
            vel_rng = {"low": (1, 63), "med": (64, 95),
                       "high": (96, 127)}
            for root, _dd, files in os.walk(d):
                for f in files:
                    m = re.match(r"pipa (pluck|tremolo) (low|med|high)"
                                 r" velocity \d+ ([a-g]#?\d) \d+\.wav$",
                                 f, re.I)
                    if not m:
                        continue
                    if articulation and m.group(1).lower() != articulation:
                        continue
                    pitch = _keynum(m.group(3), None)
                    lo_v, hi_v = vel_rng[m.group(2).lower()]
                    regs.append({"_path": os.path.join(root, f),
                                 "lokey": pitch, "hikey": pitch,
                                 "pitch_keycenter": pitch,
                                 "lovel": lo_v, "hivel": hi_v,
                                 "_articulation": m.group(1).lower()})
        if regs:
            return regs
    if key == "taiko":
        # Pianobook Low Explosive Taiko (Kontakt 包自有 WAV):
        # <鼓>_..._Vel1-5_RR.wav; 音高段分鼓: 低 Odaiko/中 Okedo/
        # 高 Shime, 长音 articulation=buzz 走 Odaiko Buzz 滚奏
        d = find_dir(engine_dir, key)
        regs = []
        if d:
            for root, _dd, files in os.walk(d):
                for f in files:
                    m = re.match(r"(Odaiko|Okedo|Shime)_(.+?)_Vel(\d)"
                                 r"_[A-Z]\.wav$", f)
                    if not m:
                        continue
                    drum, hit, vel = m.group(1), m.group(2), int(m.group(3))
                    if articulation == "buzz":
                        if "Buzz" not in hit:
                            continue
                        lo_k, hi_k = 0, 127
                    else:
                        if "CenterHit" not in hit or "Flam" in hit:
                            continue
                        lo_k, hi_k = {"Odaiko": (0, 54),
                                      "Okedo": (55, 67),
                                      "Shime": (68, 127)}[drum]
                    regs.append({"_path": os.path.join(root, f),
                                 "lokey": lo_k, "hikey": hi_k,
                                 "pitch_keycenter": (lo_k + hi_k) // 2,
                                 "lovel": (vel - 1) * 25 + 1,
                                 "hivel": min(127, vel * 25 + 2),
                                 "pitch_keytrack": "0"})
        if regs:
            return regs
    return []

    regs = []
    for pitch, paths in sorted(notes.items()):
        for pth in paths:
            regs.append({"_path": pth, "lokey": pitch, "hikey": pitch,
                         "pitch_keycenter": pitch})
    return regs


def render_notes_wav(engine_dir, key, notes, bpm, total_sec, out_wav,
                     gain=None):
    """notes=[(start_beat,dur_beat,pitch,vel)] -> wav。失败抛错回退。"""
    spec = INSTRUMENTS[key]
    kind = spec[3]
    if gain is None:
        gain = spec[4]
    regs = _regions_for(engine_dir, key)
    if not regs:
        raise RuntimeError(f"{spec[0]}采样没找到")
    # 短音演奏法: 包里有 short/staccato SFZ 时短音走它 (二胡短弓/
    # 弦乐跳弓), 没有就用主奏法, 不硬凑
    short_regs = None
    long_regs = None
    if key == "pipa":  # 长音轮指 tremolo, 短音弹拨 pluck
        long_regs = _regions_for(engine_dir, key, articulation="tremolo")
        pluck = _regions_for(engine_dir, key, articulation="pluck")
        if pluck:
            regs = pluck
    if key == "taiko":  # 长音滚奏 Buzz
        long_regs = _regions_for(engine_dir, key, articulation="buzz")
    if kind == "sustain":
        for art in ("short", "staccato", "spiccato"):
            cand = _regions_for(engine_dir, key, articulation=art)
            if cand and cand is not regs and len(cand) >= 4:
                # 确认真是另一份文件
                if cand[0]["_path"] != regs[0]["_path"]:
                    short_regs = cand
                    break
    import numpy as np
    from scipy.signal import resample as fft_resample
    sec_per_beat = 60.0 / bpm
    out = np.zeros((max(1, int(total_sec * SR)), 2), dtype=np.float32)
    shifted = {}
    used = 0
    rr_counter = {}
    for start_b, dur_b, pitch, vel in sorted(notes):
        pitch, vel = int(pitch), int(vel)
        if key == "drums":
            # MuldjordKit 键位 48-66 非 GM 鼓音, 按鼓件映射
            pitch = {35: 48, 36: 48, 37: 65, 38: 50, 40: 50,
                     42: 52, 44: 52, 46: 53, 49: 58, 57: 59,
                     51: 54, 53: 55, 59: 56, 52: 60, 48: 61,
                     47: 62, 45: 63, 43: 64, 41: 64}.get(pitch, pitch)
        use_regs = (long_regs if (long_regs and dur_b >= 1.5)
                    else short_regs if (short_regs and dur_b < 0.4)
                    else regs)
        cands = []
        for r in use_regs:
            lo = _keynum(r.get("lokey", r.get("key")), 0)
            hi = _keynum(r.get("hikey", r.get("key")), 127)
            lov = int(_f(r, "lovel", 0))
            hiv = int(_f(r, "hivel", 127))
            if lo <= pitch <= hi and lov <= vel <= hiv:
                center = _keynum(r.get("pitch_keycenter"), (lo + hi) // 2)
                cands.append((abs(pitch - center), r))
        if not cands:
            # 音域外: 取最近 center 的 region 移调顶上 (限 ±12)
            for r in use_regs:
                lo = _keynum(r.get("lokey", r.get("key")), 0)
                hi = _keynum(r.get("hikey", r.get("key")), 127)
                center = _keynum(r.get("pitch_keycenter"), (lo + hi) // 2)
                if abs(pitch - center) <= 12:
                    cands.append((abs(pitch - center) + 100, r))
        if not cands:
            continue
        cands.sort(key=lambda t: t[0])
        # round-robin: 同音同层多份采样轮换, 防机关枪感
        best = cands[0][0]
        pool = [r for d, r in cands if d == best]
        if key == "shamisen" and len(pool) > 1:
            # 奏法分层: ff 叩き強/f 普通/sukui 上挑/pizz ハジキ/p 弱
            pref = ("ff" if vel >= 112 else "f" if vel >= 96
                    else "sukui" if vel >= 80 else "pizz"
                    if vel >= 64 else "p")
            sel = [r for r in pool
                   if re.match(pref + r"[A-G]", os.path.basename(
                       r["_path"]))
                   and not (pref == "f" and os.path.basename(
                       r["_path"]).startswith("ff"))
                   and not (pref == "p" and os.path.basename(
                       r["_path"]).startswith("pizz"))]
            if sel:
                pool = sel
        if any("xfin_locc1" in r or "xfout_locc1" in r for r in pool):
            # CC1 交叉淡化层 (合唱 p/mf/f): vel 当 CC1 选层
            def _layer_ok(r):
                lo = _f(r, "xfin_locc1", 0)
                hi = _f(r, "xfout_hicc1", 127)
                return lo <= vel <= hi
            sel = [r for r in pool if _layer_ok(r)]
            if sel:
                pool = sel
        if len(pool) > 1:
            idx = rr_counter.get(pitch, 0)
            rr_counter[pitch] = idx + 1
            r = pool[idx % len(pool)]
        else:
            r = pool[0]
        center = _keynum(r.get("pitch_keycenter"),
                         (_keynum(r.get("lokey"), pitch) +
                          _keynum(r.get("hikey"), pitch)) // 2)
        semis = (0 if str(r.get("pitch_keytrack", "1")) == "0"
                 and key == "taiko" else
                 pitch - center + int(_f(r, "transpose", 0)))
        skey = (r["_path"], semis)
        if skey not in shifted:
            x = _load_audio(r["_path"])
            offset = int(_f(r, "offset", 0))
            if offset:
                x = x[offset:]
            if semis:
                factor = 2 ** (semis / 12.0)
                x = fft_resample(
                    x, max(1, int(round(len(x) / factor))),
                    axis=0).astype(np.float32)
            shifted[skey] = x
        x = shifted[skey].copy()
        vol_db = _f(r, "volume", 0)
        x *= gain * (vel / 100.0) ** 1.2 * (10 ** (vol_db / 20.0))
        start = start_b * sec_per_beat
        dur = max(dur_b * sec_per_beat, 0.05)
        loop_mode = r.get("loop_mode", "")
        if kind == "sustain" and loop_mode in ("loop_continuous",
                                               "loop_sustain"):
            ls = int(_f(r, "loop_start", 0))
            le = int(_f(r, "loop_end", 0))
            if 0 <= ls < le <= len(x):
                need = int((dur + 0.4) * SR)
                if len(x) < need:
                    loop = x[ls:le]
                    reps = int(np.ceil((need - len(x)) / max(1, len(loop))))
                    x = np.concatenate([x] + [loop] * reps, axis=0)
        if kind == "drums":
            ring = min(len(x), int(2.5 * SR))
            seg = x[:ring]
        elif kind == "sustain":
            ring = int((dur + 0.35) * SR)
            seg = x[:ring]
            if len(seg) < ring:  # 采样不够长: 尾部淡出不硬截
                seg = np.pad(seg, ((0, ring - len(seg)), (0, 0)))
            fade = int(min(0.3, dur * 0.4 + 0.08) * SR)
            if fade > 0 and len(seg) > fade:
                t = np.linspace(1, 0, fade, dtype=np.float32)[:, None]
                seg[-fade:] *= t
            # 起音淡入防咔哒 (采样自带起音时很短)
            atk = int(0.005 * SR)
            seg[:atk] *= np.linspace(0, 1, atk, dtype=np.float32)[:, None]
            if key in VIBRATO_KEYS and dur >= 0.9:
                # 颤音/揉弦: 5Hz 分数延迟调制 ±约12音分, 0.4s 渐入
                n = len(seg)
                t = np.arange(n) / SR
                depth = 12 * np.clip((t - 0.4) / 0.5, 0, 1)
                delay = depth * np.sin(2 * np.pi * 5.0 * t)
                idx = np.arange(n) - delay
                base = np.arange(n)
                seg = np.stack([
                    np.interp(idx, base, seg[:, ch]).astype(np.float32)
                    for ch in range(2)], axis=1)
        else:  # decay: 自然衰减, 长音多留余韵
            ring = int(min(max(dur + 0.8, 1.2), 6.0) * SR)
            seg = x[:ring]
            fade = int(0.25 * SR)
            if len(seg) > fade:
                t = np.linspace(1, 0, fade, dtype=np.float32)[:, None]
                seg[-fade:] *= t ** 2
        s0 = int(start * SR)
        s1 = min(len(out), s0 + len(seg))
        if s1 > s0:
            out[s0:s1] += seg[:s1 - s0]
            used += 1
    if not used:
        raise RuntimeError(f"{spec[0]}采样一个音都没渲上")
    peak = float(np.max(np.abs(out))) if len(out) else 0.0
    if peak > 0.98:
        out *= 0.98 / peak
    pcm = np.clip(out, -1, 1)
    with wave.open(out_wav, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((pcm * 32767).astype(np.int16).tobytes())
    return {"notes": used, "peak": peak, "instrument": key}
