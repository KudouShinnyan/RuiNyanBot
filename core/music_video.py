#!/usr/bin/env python3
"""音乐视频本地渲染 (2026-12-27 锐锐定能做的都做上): 跟着音乐渲染画面,
本地 ffmpeg + 频谱分析, 不走 AI 生视频, 基本不翻车可直接发。

形态 (form):
  combo     律动+歌词组合版 (默认推荐): 纯视觉频谱律动 + 逐句歌词高亮
  visualizer 律动可视化: 纯视觉环形频谱/柱状频谱/波形/粒子/光效随节拍
  角色/背景不默认叠 (2026-12-27 锐锐定): overlay 显式含 character/background
  才叠角色立绘/背景图; 立绘版保留角色, 节拍版图片即形态本身。
  lyrics    歌词 MV: 逐句高亮 (逐字变色) + 前后句预览
  beatcut   节拍剪辑: 图片按鼓点切换 + 节拍缩放冲击
  sprite    立绘律动: 立绘随节拍轻晃/缩放, 表情差分按段切换
  character 角色律动: 立绘大画面整图律动, 表情/姿势差分按句轮换 +
            轻晃/点头/弹跳/反向倾动作四式轮换 + 歌词高亮 (不贴嘴,
            2026-12-27 锐锐定口型贴嘴移除改此名)
  pv        经典 PV (关键图镜头版, 在 pv.py 里, 不走本模块)

唱歌存档经 pv.render_pv(form=...) 转发; 编曲/任意音频成品可直接:
  music_video.py render <audio> <out.mp4> [form] [portrait|landscape] [标题]
歌词时间轴格式同 pv.timeline: [{text,start,end,chars:[(ch,s,e)],chorus}]。
纯本地: PIL 逐帧 + ffmpeg 合音频; 频谱/鼓点由音频本身分析, 无歌词时
歌词类形态自动只剩律动与歌名卡, 不冒充有歌词。
"""
import math, os, random, re, subprocess, sys

FPS = 24
ASPECTS = {"portrait": (720, 1280), "landscape": (1280, 720)}
FORMS = {"combo": "律动+歌词组合", "visualizer": "律动可视化",
         "lyrics": "歌词MV", "beatcut": "节拍剪辑",
         "sprite": "立绘律动", "character": "角色律动",
         "pv": "经典PV"}
_FORM_WORDS = [
    ("character", r"角色律[动動]版?|キャラ律動|character\s*(?:groove|dance)"),
    ("combo", r"律动\s*\+\s*歌词|组合版?|律动歌词|combo"),
    ("visualizer", r"律动版?|可视化|频谱版?|visualizer|spectrum"),
    ("beatcut", r"节拍剪辑|节拍版?|鼓点剪辑|beat\s*cut"),
    ("sprite", r"立绘律动|立绘版?|sprite"),
    ("lyrics", r"歌词\s*MV|歌词版|lyrics?\s*mv"),
    ("pv", r"经典\s*PV|经典版|镜头版"),
]
FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def parse_form(text):
    """从参数里摘形态词, 返回 (form或None, 剩余文本)。"""
    a = text or ""
    for name, pat in _FORM_WORDS:
        m = re.search(pat, a, re.I)
        if m:
            return name, (a[:m.start()] + " " + a[m.end():]).strip(" ，,、:：")
    return None, a


def _font(size):
    from PIL import ImageFont
    for fp in FONT_CANDIDATES:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


# ---------------- 音频分析: 频谱 / 能量 / 鼓点 ----------------

def analyze(audio, fps=FPS, bands=48):
    """返回 dict(bands=[每帧48段0..1], rms=[每帧], beats=[秒], dur)。
    ffmpeg 解码单声道, numpy FFT 分段; 无 numpy 时退化为能量律动。"""
    sr = 22050
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", audio, "-ac", "1", "-ar", str(sr),
         "-f", "s16le", "-"], capture_output=True, timeout=300).stdout
    try:
        import numpy as np
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        x = None
    if x is None or len(x) < sr // 2:
        raise RuntimeError("音频解码失败")
    dur = len(x) / sr
    hop = max(1, int(sr / fps))
    win = 2048
    n_frames = max(1, int(dur * fps))
    # 对数频段边界 50Hz..8kHz
    edges = [50 * (8000 / 50) ** (i / bands) for i in range(bands + 1)]
    bin_hz = sr / win
    spans = [(max(1, int(edges[i] / bin_hz)),
              max(2, int(edges[i + 1] / bin_hz))) for i in range(bands)]
    window = np.hanning(win).astype(np.float32)
    spec = np.zeros((n_frames, bands), dtype=np.float32)
    rms = np.zeros(n_frames, dtype=np.float32)
    for f in range(n_frames):
        c = f * hop
        seg = x[max(0, c - win // 2):c + win // 2]
        if len(seg) < win:
            seg = np.pad(seg, (0, win - len(seg)))
        rms[f] = float(np.sqrt(np.mean(seg ** 2)) + 1e-9)
        mag = np.abs(np.fft.rfft(seg * window))
        for i, (a, b) in enumerate(spans):
            spec[f, i] = float(np.mean(mag[a:b])) if b > a else float(mag[a])
    # 归一化: 按全曲 95 分位压, 快攻慢放平滑
    scale = float(np.percentile(spec, 95)) or 1.0
    spec = np.clip(spec / scale, 0, 1) ** 0.65
    smooth = np.zeros_like(spec)
    prev = np.zeros(bands, dtype=np.float32)
    for f in range(n_frames):
        prev = np.maximum(spec[f], prev * 0.72)
        smooth[f] = prev
    rscale = float(np.percentile(rms, 95)) or 1.0
    rms_n = np.clip(rms / rscale, 0, 1)
    # 鼓点: 低频能量谱通量峰值, 间隔 >=0.22s
    low = smooth[:, :8].mean(axis=1)
    flux = np.maximum(0, np.diff(low, prepend=low[:1]))
    thr = float(np.percentile(flux, 82)) if len(flux) else 0
    beats, last = [], -9.0
    for f in range(1, n_frames - 1):
        if flux[f] > thr and flux[f] >= flux[f - 1] and flux[f] >= flux[f + 1]:
            t = f / fps
            if t - last >= 0.22:
                beats.append(t); last = t
    return {"bands": smooth, "rms": rms_n, "beats": beats, "dur": dur,
            "fps": fps}


def beat_pulse(beats, t):
    """距最近鼓点的衰减脉冲 0..1 (节拍缩放/闪光用)。"""
    import bisect
    i = bisect.bisect_right(beats, t) - 1
    if i < 0:
        return 0.0
    return math.exp(-(t - beats[i]) * 7.0)


# ---------------- 画面零件 ----------------

def _cover(img, w, h):
    from PIL import Image
    s = max(w / img.width, h / img.height)
    img = img.resize((int(img.width * s) + 1, int(img.height * s) + 1),
                     Image.LANCZOS)
    x, y = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def _gradient(w, h, top=(16, 22, 52), bottom=(70, 36, 84)):
    from PIL import Image
    img = Image.new("RGB", (1, h))
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t)
                         for i in range(3))
    return img.resize((w, h))


def _bg_frame(base, w, h, pulse, zoom=1.0):
    """背景: 轻微呼吸缩放 + 鼓点微推。base 已 cover 到略大尺寸。"""
    z = zoom * (1.0 + 0.035 * pulse)
    cw, ch = int(w / z), int(h / z)
    x, y = (base.width - cw) // 2, (base.height - ch) // 2
    from PIL import Image
    return base.crop((x, y, x + cw, y + ch)).resize((w, h), Image.LANCZOS)


def _darken(frame, alpha=110):
    from PIL import Image
    frame.alpha_composite(Image.new("RGBA", frame.size, (8, 10, 24, alpha)))


def _text_center(draw, w, text, y, font, fill, stroke=3):
    bbox = draw.textbbox((0, 0), text, font=font, stroke_width=stroke)
    x = (w - (bbox[2] - bbox[0])) // 2 - bbox[0]
    draw.text((x, y), text, font=font, fill=fill, stroke_width=stroke,
              stroke_fill=(10, 10, 18, 220))


def _fit_font(draw, text, w, size, frac=0.92):
    font = _font(size)
    while size > 24 and draw.textlength(text, font=font) > w * frac:
        size -= 4; font = _font(size)
    return font


def _draw_bars(d, bands, w, h, base_y, max_h, color=(255, 205, 120)):
    n = len(bands)
    bw = w / n
    for i, v in enumerate(bands):
        bh = max(3, float(v) * max_h)
        x0 = i * bw + bw * 0.18
        x1 = (i + 1) * bw - bw * 0.18
        c = (int(color[0]), int(color[1] * (0.55 + 0.45 * float(v))),
             int(color[2] * (0.5 + 0.5 * float(v))), 225)
        d.rounded_rectangle([x0, base_y - bh, x1, base_y],
                            radius=min(6, bw * 0.3), fill=c)


def _draw_ring(d, bands, cx, cy, radius, pulse):
    n = len(bands)
    for i, v in enumerate(bands):
        ang = 2 * math.pi * i / n - math.pi / 2
        r0 = radius * (1 + 0.05 * pulse)
        r1 = r0 + 14 + float(v) * radius * 0.55
        x0, y0 = cx + r0 * math.cos(ang), cy + r0 * math.sin(ang)
        x1, y1 = cx + r1 * math.cos(ang), cy + r1 * math.sin(ang)
        hue = i / n
        c = (int(255 * (0.65 + 0.35 * math.sin(hue * 6.28))),
             int(180 + 60 * math.cos(hue * 6.28)), 255, 235)
        d.line([x0, y0, x1, y1], fill=c, width=5)


def _draw_wave(d, bands, w, cy, amp):
    pts = []
    n = len(bands)
    for i, v in enumerate(bands):
        x = w * i / max(1, n - 1)
        y = cy + math.sin(i * 0.9) * float(v) * amp
        pts.append((x, y))
    if len(pts) > 1:
        d.line(pts, fill=(160, 220, 255, 200), width=3)


def _particles(d, w, h, t, energy, points):
    for i, (px, py, sp, sz) in enumerate(points):
        y = (py - t * sp * (0.6 + energy)) % 1.0
        x = (px + 0.02 * math.sin(t * 1.4 + i)) % 1.0
        a = int(60 + 150 * energy * abs(math.sin(t * 2 + i * 1.7)))
        r = sz * (1.2 + 1.6 * energy)
        d.ellipse([x * w - r, y * h - r, x * w + r, y * h + r],
                  fill=(255, 200, 130, a))


def _glow_disc(frame, cx, cy, radius, energy, pulse):
    """中心光晕: 多层同心圆随能量呼吸 (纯视觉层次, 独立层真透明)。"""
    from PIL import Image, ImageDraw
    layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer, "RGBA")
    for i in range(6, 0, -1):
        r = radius * (0.30 + 0.11 * i) * (1 + 0.10 * pulse + 0.08 * energy)
        a = int((8 + 20 * energy + 14 * pulse) * (7 - i) / 6)
        d.ellipse([cx - r, cy - r, cx + r, cy + r],
                  fill=(120, 90, 255, a))
    frame.alpha_composite(layer)


def _draw_ring2(d, bands, cx, cy, radius, pulse, t):
    """第二层反向旋转细环 + 鼓点射线。"""
    n = len(bands)
    for i, v in enumerate(bands):
        ang = -2 * math.pi * i / n - math.pi / 2 + t * 0.25
        r0 = radius * 1.18
        r1 = r0 + 6 + float(v) * radius * 0.30
        d.line([cx + r0 * math.cos(ang), cy + r0 * math.sin(ang),
                cx + r1 * math.cos(ang), cy + r1 * math.sin(ang)],
               fill=(255, 190, 120, 170), width=3)
    if pulse > 0.35:
        for k in range(12):
            ang = 2 * math.pi * k / 12 + t * 0.6
            r0, r1 = radius * 1.45, radius * (1.55 + 0.35 * pulse)
            d.line([cx + r0 * math.cos(ang), cy + r0 * math.sin(ang),
                    cx + r1 * math.cos(ang), cy + r1 * math.sin(ang)],
                   fill=(255, 230, 170, int(150 * pulse)), width=3)


def _draw_bars_mirror(d, bands, w, top_y, max_h):
    n = len(bands); bw = w / n
    for i, v in enumerate(bands):
        bh = max(9, float(v) * max_h)
        d.rounded_rectangle([i * bw + bw * 0.22, top_y,
                             (i + 1) * bw - bw * 0.22, top_y + bh],
                            radius=2, fill=(150, 200, 255, 130))


def _draw_lyrics(d, lines, t, w, h, big=True):
    """逐句高亮: 当前句逐字变色, 前后句小字预览。无当前句画歌名卡由调用方。"""
    cur = next((i for i, ln in enumerate(lines)
                if ln["start"] <= t < ln["end"] + 0.4), None)
    if cur is None:
        return False
    ln = lines[cur]
    size = 58 if big else 46
    font = _fit_font(d, ln["text"], w, size)
    y = int(h * (0.74 if big else 0.80))
    d.rectangle([0, y - 26, w, y + size + 34], fill=(10, 12, 22, 150))
    total = d.textlength(ln["text"], font=font)
    x = (w - total) / 2
    chars = ln.get("chars") or []
    if len(chars) == len(ln["text"]):
        for ch, s, e in chars:
            fill = (255, 205, 90, 255) if t >= s else (245, 245, 245, 255)
            d.text((x, y), ch, font=font, fill=fill, stroke_width=3,
                   stroke_fill=(10, 10, 18, 220))
            x += d.textlength(ch, font=font)
    else:
        _text_center(d, w, ln["text"], y, font, (255, 230, 170, 255), 3)
    small = _font(30)
    if cur > 0:
        _text_center(d, w, lines[cur - 1]["text"], y - 78, small,
                     (220, 220, 230, 150), 2)
    if cur + 1 < len(lines):
        _text_center(d, w, lines[cur + 1]["text"], y + size + 44, small,
                     (220, 220, 230, 170), 2)
    return True


def _title_card(d, title, w, h, form_label):
    _text_center(d, w, f"《{title}》", int(h * 0.40),
                 _fit_font(d, f"《{title}》", w, 56), (255, 240, 210, 255), 4)
    _text_center(d, w, form_label, int(h * 0.40) + 88, _font(32),
                 (255, 205, 120, 235), 3)


# ---------------- 主渲染 ----------------

def render(audio, out_path, form="combo", aspect="portrait", title="无题",
           lines=None, images=None, sprites=None, credit="", overlay="",
           mouth=None):
    """渲染音乐视频 mp4, 返回 (out_path, notes)。images=背景/节拍图路径,
    sprites=透明立绘差分路径, lines=歌词时间轴 (可空)。
    overlay: 逗号分隔 character/background, 显式才叠角色/背景;
    组合/律动/歌词MV 默认纯视觉 (+歌词), 立绘/角色律动保留角色,
    节拍版图片即形态本身。mouth 参数保留兼容 (角色律动不贴嘴不用)。"""
    from PIL import Image, ImageDraw
    if form not in FORMS or form == "pv":
        form = "combo"
    w, h = ASPECTS.get(aspect, ASPECTS["portrait"])
    ana = analyze(audio)
    dur, beats = ana["dur"], ana["beats"]
    lines = lines or []
    notes = [f"形态{FORMS[form]}，{'横屏16:9' if aspect == 'landscape' else '竖屏9:16'}，"
             f"鼓点{len(beats)}个"]
    if form in ("combo", "lyrics") and not lines:
        notes.append("没有歌词时间轴，歌词层为空，只剩律动与歌名卡")
    ov = {x.strip() for x in str(overlay or "").split(",") if x.strip()}
    want_bg = form == "beatcut" or "background" in ov
    want_char = form in ("sprite", "character") or "character" in ov
    if form in ("combo", "visualizer", "lyrics"):
        notes.append("纯视觉" + ("+歌词" if form != "visualizer" else "")
                     + ("" if ov else "，不叠角色/背景"))
        if ov:
            notes.append("按需叠加：" + "、".join(
                "角色" if x == "character" else "背景" for x in sorted(ov)))
    # 背景图池 (节拍剪辑轮换; 其余显式背景才用图, 默认渐变纯视觉)
    bgs = []
    for p in (images or []) if want_bg else []:
        try:
            bgs.append(_cover(Image.open(p).convert("RGB"),
                              int(w * 1.18), int(h * 1.18)))
        except Exception:
            pass
    if not bgs:
        bgs = [_gradient(int(w * 1.18), int(h * 1.18))]
        if want_bg:
            notes.append("没有背景图，程序化渐变背景")
    spr, spr_names = [], []
    for p in (sprites or []) if want_char else []:
        try:
            im = Image.open(p).convert("RGBA")
            bbox = im.getchannel("A").getbbox()
            if bbox and bbox != (0, 0, im.width, im.height):
                im = im.crop(bbox)
            spr.append(im)
            spr_names.append(os.path.basename(p))
        except Exception:
            pass
    if want_char and not spr:
        notes.append("没有立绘素材，只做频谱律动")
    if form == "character" and spr:
        notes.append("差分按句轮换+动作四式轮换"
                     + ("+歌词高亮" if lines else "，无歌词时间轴只律动"))
    rng = random.Random(20261227)
    points = [(rng.random(), rng.random(), rng.uniform(0.02, 0.06),
               rng.uniform(0.8, 2.0)) for _ in range(160)]
    # 节拍剪辑切图点: 鼓点隔一个切一张, 没鼓点按 0.8s 均切
    cuts = beats[::2] if len(beats) >= 4 else \
        [i * 0.8 for i in range(int(dur / 0.8) + 1)]

    def sprite_frame(idx, scale_h):
        im = spr[idx % len(spr)]
        s = scale_h / max(1, im.height)
        return im.resize((max(1, int(im.width * s)),
                          max(1, int(im.height * s))), Image.LANCZOS)

    _spr_cache = {}
    def character_sprite(idx, scale_h):
        """角色律动整图 (不贴嘴), 按 (差分,高度) 缓存缩放。"""
        key = (idx % len(spr), int(scale_h))
        if key not in _spr_cache:
            _spr_cache[key] = sprite_frame(idx, scale_h)
        return _spr_cache[key]

    cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-",
           "-i", audio, "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23",
           "-preset", "medium", "-c:a", "aac", "-b:a", "160k",
           "-shortest", "-movflags", "+faststart", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    total = int(dur * FPS)
    try:
        for f in range(total):
            t = f / FPS
            bands = ana["bands"][min(f, len(ana["bands"]) - 1)]
            energy = float(ana["rms"][min(f, len(ana["rms"]) - 1)])
            pulse = beat_pulse(beats, t)
            if form == "beatcut":
                ci = sum(1 for c in cuts if c <= t)
                base = bgs[ci % len(bgs)]
                frame = _bg_frame(base, w, h, pulse,
                                  zoom=1.0 + 0.05 * ((t * 0.5) % 1))
                frame = frame.convert("RGBA")
                if pulse > 0.55:  # 鼓点闪光
                    frame.alpha_composite(Image.new(
                        "RGBA", (w, h), (255, 230, 190, int(46 * pulse))))
                d = ImageDraw.Draw(frame, "RGBA")
                _draw_bars(d, bands, w, h, h - 18, h * 0.16)
                if not _draw_lyrics(d, lines, t, w, h, big=False):
                    _title_card(d, title, w, h, FORMS[form])
            elif form == "lyrics":
                ci = next((i for i, ln in enumerate(lines)
                           if ln["start"] <= t < ln["end"] + 0.4), 0)
                frame = _bg_frame(bgs[ci % len(bgs)], w, h, pulse * 0.5,
                                  zoom=1.0 + 0.04 * ((t * 0.12) % 1))
                frame = frame.convert("RGBA")
                _darken(frame, 120)
                d = ImageDraw.Draw(frame, "RGBA")
                _glow_disc(frame, w // 2, int(h * 0.34), min(w, h) * 0.30,
                           energy, pulse)
                _draw_ring(d, bands, w // 2, int(h * 0.34),
                           min(w, h) * 0.24, pulse)
                _draw_ring2(d, bands, w // 2, int(h * 0.34),
                            min(w, h) * 0.24, pulse, t)
                _particles(d, w, h, t, energy, points)
                _draw_wave(d, bands, w, int(h * 0.60), h * 0.04)
                _draw_bars_mirror(d, bands, w, 0, h * 0.07)
                _draw_bars(d, bands, w, h, h - 14, h * 0.10)
                if not _draw_lyrics(d, lines, t, w, h, big=True):
                    _title_card(d, title, w, h, FORMS[form])
            elif form == "character":
                frame = _bg_frame(bgs[0], w, h, pulse * 0.6).convert("RGBA")
                _darken(frame, 80)
                d = ImageDraw.Draw(frame, "RGBA")
                cx, cy = w // 2, int(h * 0.44)
                _glow_disc(frame, cx, cy, min(w, h) * 0.40, energy, pulse)
                _draw_ring(d, bands, cx, cy, min(w, h) * 0.34, pulse)
                _particles(d, w, h, t, energy, points)
                if spr:
                    # 差分/姿势按歌词句轮换 (举手/思考/害羞…), 动作四式轮换:
                    # 轻晃 / 点头 / 弹跳 / 反向倾, 幅度随节拍
                    seg = next((i for i, ln in enumerate(lines)
                                if ln["start"] <= t < ln["end"] + 0.4),
                               int(t // 4))
                    move = seg % 4
                    sh = int(h * 0.74)
                    if move == 1:      # 点头: 上下 bob 快
                        bob = int(14 * abs(math.sin(t * 6.0)) * (0.4 + pulse))
                        ang = 1.2 * math.sin(t * 3.0)
                    elif move == 2:    # 弹跳: 鼓点起跳
                        bob = -int(22 * pulse)
                        ang = 2.6 * math.sin(t * 2.4) * (0.4 + pulse)
                    elif move == 3:    # 反向倾
                        bob = int(8 * math.sin(t * 4.8) * (0.3 + pulse))
                        ang = -2.4 * math.sin(t * 2.0) * (0.4 + pulse)
                    else:              # 轻晃
                        bob = int(10 * math.sin(t * 4.8) * (0.3 + pulse))
                        ang = 2.2 * math.sin(t * 2.4) * (0.4 + pulse)
                    im = character_sprite(seg, sh)
                    im = im.rotate(ang, expand=True,
                                   resample=Image.BICUBIC)
                    frame.alpha_composite(
                        im, (cx - im.width // 2, cy - im.height // 2 + bob))
                    d = ImageDraw.Draw(frame, "RGBA")
                _draw_bars(d, bands, w, h, h - 18, h * 0.10)
                _text_center(d, w, f"《{title}》", int(h * 0.05),
                             _fit_font(d, f"《{title}》", w, 44),
                             (255, 240, 210, 255), 3)
                _draw_lyrics(d, lines, t, w, h, big=False)
            elif form == "sprite":
                frame = _bg_frame(bgs[0], w, h, pulse * 0.6).convert("RGBA")
                _darken(frame, 90)
                d = ImageDraw.Draw(frame, "RGBA")
                cx, cy = w // 2, int(h * 0.46)
                _draw_ring(d, bands, cx, cy, min(w, h) * 0.30, pulse)
                _particles(d, w, h, t, energy, points)
                if spr:
                    # 表情按歌词行/4秒段切换, 随节拍轻晃+缩放
                    seg = next((i for i, ln in enumerate(lines)
                                if ln["start"] <= t < ln["end"] + 0.4),
                               int(t // 4))
                    sh = int(h * (0.62 + 0.03 * pulse))
                    im = sprite_frame(seg, sh)
                    ang = 2.2 * math.sin(t * 2.4) * (0.4 + pulse)
                    im = im.rotate(ang, expand=True, resample=Image.BICUBIC)
                    bob = int(10 * math.sin(t * 4.8) * (0.3 + pulse))
                    frame.alpha_composite(
                        im, (cx - im.width // 2, cy - im.height // 2 + bob))
                _draw_bars(d, bands, w, h, h - 18, h * 0.14)
                _text_center(d, w, f"《{title}》", int(h * 0.06),
                             _fit_font(d, f"《{title}》", w, 44),
                             (255, 240, 210, 255), 3)
            else:  # visualizer / combo
                frame = _bg_frame(bgs[0], w, h, pulse).convert("RGBA")
                _darken(frame, 105)
                d = ImageDraw.Draw(frame, "RGBA")
                cx, cy = w // 2, int(h * (0.38 if form == "combo" else 0.44))
                _glow_disc(frame, cx, cy, min(w, h) * 0.34, energy, pulse)
                _draw_ring(d, bands, cx, cy, min(w, h) * 0.27, pulse)
                _draw_ring2(d, bands, cx, cy, min(w, h) * 0.27, pulse, t)
                _particles(d, w, h, t, energy, points)
                _draw_bars_mirror(d, bands, w, 0, h * 0.08)
                if spr:  # 立绘背景: 环内半身, 随节拍呼吸
                    sh = int(min(w, h) * (0.52 + 0.02 * pulse))
                    im = sprite_frame(int(t // 6), sh)
                    frame.alpha_composite(
                        im, (cx - im.width // 2, cy - im.height // 2))
                    d = ImageDraw.Draw(frame, "RGBA")
                _draw_wave(d, bands, w, int(h * 0.64), h * 0.05)
                _draw_wave(d, bands[::-1], w, int(h * 0.68), h * 0.035)
                _draw_bars(d, bands, w, h, h - 16,
                           h * (0.13 if form == "combo" else 0.20))
                _text_center(d, w, f"《{title}》", int(h * 0.05),
                             _fit_font(d, f"《{title}》", w, 44),
                             (255, 240, 210, 255), 3)
                if form == "combo":
                    _draw_lyrics(d, lines, t, w, h, big=False)
                else:
                    _text_center(d, w, FORMS[form], int(h * 0.05) + 64,
                                 _font(28), (255, 205, 120, 220), 2)
            if credit:
                d = ImageDraw.Draw(frame, "RGBA")
                _text_center(d, w, credit, h - 44, _font(24),
                             (235, 235, 245, 190), 2)
            proc.stdin.write(frame.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
        proc.wait(timeout=600)
    if proc.returncode != 0 or not os.path.isfile(out_path):
        raise RuntimeError("ffmpeg 合成失败")
    return out_path, notes


def selftest():
    assert parse_form("PV 律动")[0] == "visualizer"
    assert parse_form("PV 组合")[0] == "combo"
    assert parse_form("PV 律动+歌词")[0] == "combo"
    assert parse_form("PV 歌词MV")[0] == "lyrics"
    assert parse_form("PV 节拍")[0] == "beatcut"
    assert parse_form("PV 立绘")[0] == "sprite"
    assert parse_form("PV 角色律动")[0] == "character"
    assert parse_form("PV 角色律動")[0] == "character"
    assert parse_form("PV キャラ律動")[0] == "character"
    assert parse_form("PV character groove")[0] == "character"
    assert "lipsync" not in FORMS  # 口型贴嘴已移除
    assert parse_form("PV 口型")[0] is None
    assert "stage" not in FORMS  # 舞台版已移除, 只留角色律动
    assert parse_form("PV 舞台")[0] is None
    assert parse_form("PV ステージ")[0] is None
    assert parse_form("PV 经典PV")[0] == "pv"
    assert parse_form("PV 江南")[0] is None
    assert beat_pulse([1.0], 1.0) == 1.0 and beat_pulse([1.0], 0.5) == 0.0
    print("music_video selftest ok, forms:", "、".join(FORMS.values()))
    return True


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        selftest()
    elif len(sys.argv) > 3 and sys.argv[1] == "render":
        audio, out = sys.argv[2], sys.argv[3]
        form = sys.argv[4] if len(sys.argv) > 4 else "combo"
        aspect = sys.argv[5] if len(sys.argv) > 5 else "portrait"
        title = sys.argv[6] if len(sys.argv) > 6 else \
            os.path.splitext(os.path.basename(audio))[0]
        overlay = sys.argv[7] if len(sys.argv) > 7 else ""
        sprites = sys.argv[8].split(",") if len(sys.argv) > 8 else None
        path, notes = render(audio, out, form, aspect, title,
                             overlay=overlay, sprites=sprites)
        print(path, "; ".join(notes))
    else:
        print(__doc__)
