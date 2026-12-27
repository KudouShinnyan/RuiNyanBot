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
  lipsync   口型律动: 立绘大画面整图轻晃, 嘴部开合对歌词逐字时间轴
            (无歌词退音量包络), 表情/姿势差分按句轮换 + 动作四式轮换;
            已知差分嘴位标定, 用户给图肤色连通域检测嘴位, 可手动框覆盖
  stage     舞台拆件 (Halfne Miku Studio 形态锐喵版, 2026-12-27):
            真小组件: 立绘按解剖多边形切成独立透明件 (头/马尾/双臂/
            躯干/裙/双腿), 隐藏部扩边扩散补绘, 关节层级大摆幅舞蹈
            (臂±30°/马尾±24°/裙±14°/腿±11°) + 弹簧滞后过冲, 不垫
            淡底; aiueo 五元音嘴形对歌词, 眨眼, 差分按句轮换; 已知
            差分逐张标定臂形/关节, 用户给图走通用多边形。形态思路
            参考 Halfne, 素材全是锐喵母版差分拆件, 不用 SWF 素材。
            music_video.py components <立绘> <目录> 可导出组件 PNG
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
         "sprite": "立绘律动", "lipsync": "口型律动",
         "stage": "舞台拆件", "pv": "经典PV"}
_FORM_WORDS = [
    ("combo", r"律动\s*\+\s*歌词|组合版?|律动歌词|combo"),
    ("visualizer", r"律动版?|可视化|频谱版?|visualizer|spectrum"),
    ("beatcut", r"节拍剪辑|节拍版?|鼓点剪辑|beat\s*cut"),
    ("stage", r"舞台版?|拆件版?|ステージ|stage"),
    ("lipsync", r"口型版?|对口型|嘴型版?|口パク|lip\s*sync|lipsync"),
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


# ---------------- 口型: 嘴位检测 / 开合包络 / 嘴型绘制 ----------------
# 已知差分嘴位标定 (相对坐标 cx, cy, 嘴宽/图宽, 倾角°), 2026-12-27
# 逐张核对。倾角按眼线/嘴线方向: 正=右侧低 (顺时针), 差分脸朝向不同
# 嘴必须跟着转, 水平嘴贴斜脸会诡异。嘴宽按各差分脸宽比例定
# (约脸宽 1/6), 不按图宽一刀切。
MOUTH_CALIB = {
    "expr_happy.png": (0.565, 0.215, 0.082, -4.0),
    "expr_proud.png": (0.450, 0.161, 0.068, -11.0),
    "expr_thinking.png": (0.370, 0.163, 0.052, 9.0),
    "expr_surprised.png": (0.480, 0.193, 0.078, 0.0),
    "expr_shy.png": (0.488, 0.205, 0.072, -7.0),
}


def detect_mouth(im, name=None):
    """嘴位 (cx, cy, 嘴宽/图宽) 相对坐标; 已知差分走标定, 其余肤色
    连通域启发式 (脸部肤色块: 上部/居中/面积大, 米色衣服靠 r-b 阈值
    排除), 检测不到返回 None。纯 numpy + 下采样 BFS, 不依赖 cv2。"""
    base = os.path.basename(name or "")
    if base in MOUTH_CALIB:
        return MOUTH_CALIB[base]
    try:
        import numpy as np
        small = im.copy()
        small.thumbnail((220, 440))
        arr = np.array(small.convert("RGBA")).astype(int)
        r, g, b, a = arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3]
        skin = ((a > 200) & (r > 228) & (g > 180) & (b > 145) & (r >= g)
                & (g >= b - 5) & (r - b > 10) & (r - b < 62))
        hh, ww = a.shape
        skin[int(hh * 0.40):] = False
        seen = np.zeros_like(skin)
        best = None
        for sy in range(hh):
            for sx in range(ww):
                if not skin[sy, sx] or seen[sy, sx]:
                    continue
                stack, pts = [(sy, sx)], []
                seen[sy, sx] = True
                while stack:
                    y, x = stack.pop()
                    pts.append((y, x))
                    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        ny, nx = y + dy, x + dx
                        if (0 <= ny < hh and 0 <= nx < ww
                                and skin[ny, nx] and not seen[ny, nx]):
                            seen[ny, nx] = True
                            stack.append((ny, nx))
                ys = [p[0] for p in pts]; xs = [p[1] for p in pts]
                x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
                cx, cy = (x0 + x1) / 2 / ww, (y0 + y1) / 2 / hh
                if not (0.22 < cx < 0.78) or cy > 0.32 or len(pts) < 60:
                    continue
                score = len(pts) / (1 + (cy / 0.2) ** 2)
                if best is None or score > best[0]:
                    best = (score, x0, x1, y0, y1)
        if best is None:
            return None
        _, x0, x1, y0, y1 = best
        return ((x0 + x1) / 2 / ww, (y0 + (y1 - y0) * 0.72) / hh,
                max(0.05, (x1 - x0) / ww * 0.34))
    except Exception:
        return None


# 元音口型 (参考 Halfne Miku Studio 的 aiueo vowel_set 思路, 自行实现):
# a 大张 / i 扁宽 / u 小圆 / e 中张 / o 圆。值=(嘴宽系数, 嘴高系数)。
_VOWEL_SHAPES = {"a": (1.05, 1.0), "i": (1.25, 0.45), "u": (0.55, 0.70),
                 "e": (1.10, 0.65), "o": (0.70, 0.90)}
_KANA_VOWEL = {}
for _v, _row in (("a", "あかさたなはまやらわがざだばぱぁゃ"),
                 ("i", "いきしちにひみりゐぎじぢびぴぃ"),
                 ("u", "うくすつぬふむゆるぐずづぶぷぅゅっ"),
                 ("e", "えけせてねへめれゑげぜでべぺぇ"),
                 ("o", "おこそとのほもよろをごぞどぼぽぉょ")):
    for _c in _row:
        _KANA_VOWEL[_c] = _v
        _KANA_VOWEL[chr(ord(_c) + 0x60)] = _v  # 片假名


def _char_vowel(ch):
    """单字元音 aiueo: 假名/拉丁按元音, 汉字无拼音字典不硬猜韵母,
    按字种子在五元音里选形 (嘴形有变化不冒充对韵母)。"""
    v = _KANA_VOWEL.get(ch)
    if v:
        return v
    if ch.isascii() and ch.lower() in _VOWEL_SHAPES:
        return ch.lower()
    if "一" <= ch <= "鿿":
        return "aiueo"[ord(ch) * 37 % 5]
    return "a"


def _char_shape(ch):
    return _VOWEL_SHAPES[_char_vowel(ch)]


def mouth_envelope(lines, rms, fps=FPS):
    """每帧 (嘴开合 0..1, 口型宽系数, 口型高系数, 元音串): 有逐字
    时间轴按字开合 (字内张-合, 字间闭) 叠音量微调; 无歌词退音量
    包络门控, 元音按能量轮换 a/o/e。"""
    import numpy as np
    n = len(rms)
    env = np.zeros(n, dtype=np.float32)
    wid = np.ones(n, dtype=np.float32)
    hei = np.full(n, 0.85, dtype=np.float32)
    vow = ["a"] * n
    chars = [(c, s, e) for ln in (lines or [])
             for c, s, e in ln.get("chars") or []]
    if chars:
        for c, s, e in chars:
            f0, f1 = int(s * fps), max(int(s * fps) + 1, int(e * fps))
            sw, sh = _char_shape(c)
            cv = _char_vowel(c)
            for f in range(max(0, f0), min(n, f1)):
                prog = (f - f0) / max(1, f1 - f0)
                v = 0.35 + 0.65 * math.sin(math.pi * prog) ** 0.7
                if v >= env[f]:
                    env[f], wid[f], hei[f], vow[f] = v, sw, sh, cv
        env = env * (0.75 + 0.25 * np.clip(rms, 0, 1))
    else:
        env = np.clip((rms - 0.22) / 0.55, 0, 1)
        for f in range(n):  # 无歌词: 元音形随能量档轮换, 不一张嘴到底
            vow[f] = "a" if rms[f] > 0.62 else "o" if rms[f] > 0.38 else "e"
            wid[f], hei[f] = _VOWEL_SHAPES[vow[f]]
    # 快攻慢放平滑, 防抖; 口型系数同步平滑过渡 (phase 插值)
    out = np.zeros_like(env)
    prev = 0.0
    for f in range(n):
        prev = env[f] if env[f] > prev else max(env[f], prev * 0.62)
        out[f] = prev
        if f:
            wid[f] = wid[f - 1] + (wid[f] - wid[f - 1]) * 0.45
            hei[f] = hei[f - 1] + (hei[f] - hei[f - 1]) * 0.45
    return out, wid, hei, vow


_ERASE_CACHE = {}


def _erased_base(im, cx, cy, mw, angle):
    """原嘴+嘴角残影皱纹抹净的底图 (缓存, 每帧只画新嘴)。
    抹除区比新嘴大一圈的旋转椭圆, 只动肤色/嘴唇像素 (发丝不动),
    内部用边界扩散 (Laplace) 平滑填充: 腮红渐变保留, 原嘴线/酒窝
    皱纹线被平滑掉, 羽化融合。"""
    from PIL import Image, ImageDraw, ImageFilter
    import numpy as np
    w, h = im.size
    hw, hh = mw * 0.95, mw * 0.72
    x0, y0 = max(0, int(cx - hw - 6)), max(0, int(cy - hh - 6))
    x1, y1 = min(w, int(cx + hw + 6)), min(h, int(cy + hh + 6))
    crop = im.crop((x0, y0, x1, y1))
    key = (w, h, round(cx), round(cy), round(mw), round(angle, 1),
           hash(crop.tobytes()))
    if key in _ERASE_CACHE:
        return _ERASE_CACHE[key]
    cw, ch = crop.size
    mask_im = Image.new("L", (cw, ch), 0)
    ImageDraw.Draw(mask_im).ellipse(
        [cw / 2 - hw, ch / 2 - hh, cw / 2 + hw, ch / 2 + hh], fill=255)
    if angle:
        mask_im = mask_im.rotate(-angle, resample=Image.BILINEAR,
                                 center=(cw / 2, ch / 2))
    arr = np.array(crop).astype(np.float32)
    r, g, b, a = arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3]
    skinish = (a > 200) & (r > 145) & (g > 85) & (r >= g - 12)
    ellipse = np.array(mask_im) > 10
    inner = Image.new("L", (cw, ch), 0)
    ImageDraw.Draw(inner).ellipse(
        [cw / 2 - hw * 0.88, ch / 2 - hh * 0.92,
         cw / 2 + hw * 0.88, ch / 2 + hh * 0.92], fill=255)
    if angle:
        inner = inner.rotate(-angle, resample=Image.BILINEAR,
                             center=(cw / 2, ch / 2))
    mouth_dark = (a > 200) & (r > 80) & (r > g + 18)
    mask = ellipse & (skinish | ((np.array(inner) > 10) & mouth_dark))
    # 扩散填充: 掩膜内反复取四邻均值, 边界肤色/腮红自然渗入
    fill = arr.copy()
    skin_ref = np.median(arr[skinish & ~mask], axis=0) \
        if (skinish & ~mask).any() else np.array([255, 225, 205, 255.])
    fill[mask] = skin_ref
    bright_skin = (a > 200) & (r > 195) & (g > 135) & (r - g < 55)
    valid = (bright_skin | mask).astype(np.float32)
    for _ in range(240):
        num = np.zeros_like(fill); den = np.zeros(mask.shape, np.float32)
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            v = np.roll(valid, (dy, dx), (0, 1))
            num += np.roll(fill, (dy, dx), (0, 1)) * v[..., None]
            den += v
        avg = num / np.maximum(den, 1)[..., None]
        fill[mask] = avg[mask]
    patch = Image.fromarray(fill.astype("uint8"), "RGBA").filter(
        ImageFilter.GaussianBlur(max(1.5, mw * 0.05)))
    alpha = Image.fromarray((mask * 255).astype("uint8")).filter(
        ImageFilter.GaussianBlur(max(1.2, mw * 0.05)))
    out = im.copy()
    out.paste(patch, (x0, y0), alpha)
    if len(_ERASE_CACHE) > 24:
        _ERASE_CACHE.clear()
    _ERASE_CACHE[key] = out
    return out


def draw_mouth(im, mouth, openness, shape=(1.0, 0.85), vowel="a"):
    """在立绘副本上画嘴: 抹净原嘴残影 + aiueo 五元音嘴形差分
    (a 高椭圆露舌 / i 扁宽露齿 / u 小圆唇环 / e 宽中张露齿 /
    o 圆口), 整嘴按差分脸倾角旋转。mouth=(cx,cy,嘴宽/图宽[,倾角°])。"""
    from PIL import Image, ImageDraw
    w, h = im.size
    cx, cy = mouth[0] * w, mouth[1] * h
    angle = float(mouth[3]) if len(mouth) > 3 else 0.0
    base_mw = max(8.0, mouth[2] * w)
    mw = base_mw * min(shape[0], 1.12)
    out = _erased_base(im, cx, cy, base_mw * 1.30, angle).copy()  # 抹除比嘴大, 嘴收小残影不回来
    # 嘴画在透明层上再旋转贴回, 闭嘴弧/口腔/舌/牙一起转
    S = int(base_mw * 3.2) | 1
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer, "RGBA")
    lx = ly = S / 2
    o = max(0.0, min(1.0, openness))
    if o < 0.07:  # 闭嘴: 一条微笑弧
        d.arc([lx - mw * 0.42, ly - mw * 0.30, lx + mw * 0.42,
               ly + mw * 0.22], start=15, end=165,
              fill=(150, 80, 80, 255), width=max(2, int(mw * 0.07)))
    else:
        # 五元音嘴形差分: 宽高比/齿舌显隐各不同, 开合只缩放高度
        mh = mw / max(0.3, shape[0]) * (0.08 + 0.34 * o ** 1.15) * shape[1] / 0.85
        if vowel == "u":      # 小圆: 唇环 + 深色小口
            mh = max(mh, mw * 0.30 * o)
            box = [lx - mw * 0.30, ly - mh / 2, lx + mw * 0.30, ly + mh / 2]
            d.ellipse(box, fill=(198, 110, 112, 255))
            d.ellipse([lx - mw * 0.17, ly - mh * 0.30,
                       lx + mw * 0.17, ly + mh * 0.30],
                      fill=(122, 42, 52, 255))
        elif vowel == "o":    # 圆口: 正圆口腔, 不露齿
            mh = max(mh, mw * 0.52 * o)
            box = [lx - mw * 0.36, ly - mh / 2, lx + mw * 0.36, ly + mh / 2]
            d.ellipse(box, fill=(122, 42, 52, 255))
            d.ellipse(box, outline=(160, 88, 88, 220),
                      width=max(1, int(mw * 0.05)))
        elif vowel in ("i", "e"):  # 扁宽/宽中张: 齿带占上半
            box = [lx - mw / 2, ly - mh / 2, lx + mw / 2, ly + mh / 2]
            d.ellipse(box, fill=(122, 42, 52, 255))
            d.pieslice(box, start=180, end=360, fill=(255, 252, 245, 255))
            d.rectangle([lx - mw / 2, ly - mh * 0.06,
                         lx + mw / 2, ly + mh * 0.10],
                        fill=(122, 42, 52, 255))
            if vowel == "e" and o > 0.4:  # e 露一点舌尖
                d.ellipse([lx - mw * 0.26, ly + mh * 0.16,
                           lx + mw * 0.26, ly + mh * 0.50],
                          fill=(232, 120, 130, 255))
            d.ellipse(box, outline=(150, 80, 80, 200),
                      width=max(1, int(mw * 0.04)))
        else:                 # a: 高椭圆, 舌占下半, 上齿一条
            box = [lx - mw * 0.44, ly - mh / 2, lx + mw * 0.44, ly + mh / 2]
            d.ellipse(box, fill=(122, 42, 52, 255))
            if o > 0.25:
                d.ellipse([lx - mw * 0.30, ly + mh * 0.02,
                           lx + mw * 0.30, ly + mh * 0.52],
                          fill=(232, 120, 130, 255))
            if o > 0.45:
                d.pieslice(box, start=180, end=360,
                           fill=(255, 252, 245, 255))
                d.ellipse([lx - mw * 0.44, ly - mh * 0.16,
                           lx + mw * 0.44, ly + mh * 0.16],
                          fill=(122, 42, 52, 255))
                d.ellipse([lx - mw * 0.30, ly + mh * 0.05,
                           lx + mw * 0.30, ly + mh * 0.52],
                          fill=(232, 120, 130, 255))
            d.ellipse(box, outline=(150, 80, 80, 200),
                      width=max(1, int(mw * 0.04)))
    if angle:
        layer = layer.rotate(-angle, resample=Image.BICUBIC,
                             center=(lx, ly))
    out.alpha_composite(layer, (int(cx - lx), int(cy - ly)))
    return out


# ---------------- 拆件 + 弹簧次级摆动 + 眨眼 (Halfne 形态锐喵版) ----------------
# 形态参考 Halfne Miku Studio: 身体拆件 + Swinger 弹簧 (速度/加速度/
# 阻尼) 次级摆动 + aiueo vowel_set + Blink。素材是锐喵母版差分本身
# 按区域拆层 (羽化掩膜), 不用 SWF 原素材。每件绕枢轴小角度旋转+
# 平移, 弹簧滞后于身体律动并过冲, 马尾/裙摆最松, 头最紧。
# 眼位标定 (左眼 cx,cy, 右眼 cx,cy, 眼宽/图宽), 2026-12-27 虹膜
# 像素定位+逐张核对; 马尾枢轴 (发圈处 cx,cy)。
EYE_CALIB = {
    "expr_happy.png": (0.494, 0.180, 0.645, 0.172, 0.085),
    "expr_proud.png": (0.362, 0.108, 0.531, 0.102, 0.080),
    "expr_thinking.png": (0.354, 0.116, 0.472, 0.108, 0.075),
    "expr_surprised.png": (0.354, 0.144, 0.571, 0.144, 0.095),
    "expr_shy.png": (0.360, 0.152, 0.585, 0.140, 0.085),
}
TAIL_PIVOT = {
    "expr_happy.png": (0.74, 0.075), "expr_proud.png": (0.72, 0.065),
    "expr_thinking.png": (0.70, 0.070), "expr_surprised.png": (0.74, 0.060),
    "expr_shy.png": (0.72, 0.055),
}
class _Spring:
    """一维弹簧 (Halfne Swinger 同理): 目标驱动, 滞后+过冲。"""
    __slots__ = ("x", "v", "k", "c")

    def __init__(self, k, c):
        self.x = self.v = 0.0
        self.k, self.c = k, c

    def step(self, target, dt):
        self.v += (self.k * (target - self.x) - self.c * self.v) * dt
        self.x += self.v * dt
        return self.x


def blink_amount(t):
    """眨眼量 0..1: 约 3.7 秒一次, 闭眼约 0.13 秒平滑开合,
    间隔带伪随机抖动 (确定性, 同 t 同结果)。"""
    cyc = 3.7
    k = int(t // cyc)
    jitter = ((k * 2654435761) % 1000) / 1000.0 * 1.1 - 0.55
    ph = (t - k * cyc) - (2.6 + jitter)
    if ph < 0 or ph > 0.26:
        return 0.0
    return math.sin(math.pi * ph / 0.26) ** 1.5


def draw_blink(im, eyes, amount, angle=0.0):
    """在立绘副本上画闭眼: 肤色盖眼 + 睫毛弧, 随脸倾角旋转。
    eyes=(左cx,左cy,右cx,右cy,眼宽/图宽)。amount<0.15 不画。"""
    if amount < 0.15 or not eyes:
        return im
    from PIL import Image, ImageDraw
    out = im.copy()
    w, h = out.size
    ew = max(6.0, eyes[4] * w)
    for cxr, cyr in ((eyes[0], eyes[1]), (eyes[2], eyes[3])):
        cx, cy = cxr * w, cyr * h
        # 脸颊克隆翻贴盖眼 (纯色/模糊会把虹膜色晕成灰团)
        bw, bh = int(ew * 1.35), int(ew * 1.15)
        sx0 = min(max(0, int(cx - bw / 2)), max(0, w - bw))
        sy0 = min(max(0, int(cy + ew * 0.55)), max(0, h - bh))
        patch = out.crop((sx0, sy0, sx0 + bw, sy0 + bh)).transpose(
            Image.FLIP_TOP_BOTTOM)
        mask = Image.new("L", (bw, bh), 0)
        ImageDraw.Draw(mask).ellipse(
            [bw * 0.06, bh * 0.04, bw * 0.94, bh * 0.96],
            fill=int(255 * amount))
        from PIL import ImageFilter
        mask = mask.filter(ImageFilter.GaussianBlur(max(1.5, ew * 0.10)))
        if angle:
            patch = patch.rotate(-angle, resample=Image.BICUBIC)
            mask = mask.rotate(-angle, resample=Image.BICUBIC)
        out.paste(patch, (int(cx - bw / 2), int(cy - bh / 2)), mask)
        # 睫毛弧 (闭眼线)
        S = int(ew * 2.6) | 1
        layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer, "RGBA")
        lx = ly = S / 2
        d.arc([lx - ew * 0.50, ly - ew * 0.36, lx + ew * 0.50,
               ly + ew * 0.32], start=12, end=168,
              fill=(90, 55, 45, int(255 * amount)),
              width=max(2, int(ew * 0.09)))
        if angle:
            layer = layer.rotate(-angle, resample=Image.BICUBIC,
                                 center=(lx, ly))
        out.alpha_composite(layer, (int(cx - lx), int(cy - ly)))
    return out


# 真小组件拆件 (2026-12-27 锐锐定: 不能真做成一个个小组件吗):
# 不再羽化矩形整图叠淡底, 而是按解剖多边形把立绘切成独立透明件
# (头/马尾/双臂/躯干/裙/双腿), 每件向相邻身体部位扩边并扩散补绘
# 隐藏部 (肩球/脖颈/髋部/被臂遮住的躯干/被裙遮住的大腿/被马尾
# 遮住的后脑), 大角度关节旋转时接缝不露空、不重影。关节层级:
# 髋部律动 -> 躯干 -> 头/双臂, 马尾跟头, 裙/双腿跟髋; 弹簧只管
# 马尾/裙摆/手臂的滞后过冲, 舞蹈编排给大摆幅 (臂±30°/裙±14°/
# 马尾±24°/腿±11°/躯干±7°/头±10°)。已知差分逐张标定臂形多边形
# 与肩关节, 用户给图走通用多边形 (身体中心由躯干段 alpha 重心估)。
_COMPONENT_BX = {  # 身体中心 x/图宽 (嘴位是脸中心, 躯干中心另标)
    "expr_happy.png": 0.48, "expr_proud.png": 0.47,
    "expr_thinking.png": 0.45, "expr_surprised.png": 0.50,
    "expr_shy.png": 0.50,
}
# 双臂多边形 (相对坐标, 逐姿势标定) + 肩关节 (左, 右)
_ARM_POLYS = {
    "expr_happy.png": (  # 左臂高举挥手, 右臂下垂
        [(0.00, 0.00), (0.16, 0.015), (0.35, 0.27), (0.40, 0.315),
         (0.335, 0.345), (0.16, 0.16), (0.05, 0.10), (0.01, 0.07)],
        [(0.70, 0.29), (0.87, 0.31), (0.97, 0.54), (1.00, 0.63),
         (0.87, 0.64), (0.74, 0.44)],
        (0.33, 0.31), (0.72, 0.31)),
    "expr_proud.png": (  # 双手叉腰
        [(0.01, 0.29), (0.19, 0.27), (0.29, 0.42), (0.31, 0.51),
         (0.15, 0.53), (0.01, 0.44)],
        [(0.99, 0.29), (0.81, 0.27), (0.71, 0.42), (0.69, 0.51),
         (0.85, 0.53), (0.99, 0.44)],
        (0.24, 0.30), (0.76, 0.30)),
    "expr_shy.png": (  # 双臂垂在身前交叠
        [(0.13, 0.28), (0.31, 0.27), (0.37, 0.57), (0.51, 0.64),
         (0.42, 0.69), (0.23, 0.56), (0.15, 0.39)],
        [(0.87, 0.28), (0.69, 0.27), (0.63, 0.57), (0.53, 0.64),
         (0.62, 0.69), (0.77, 0.56), (0.85, 0.39)],
        (0.28, 0.30), (0.72, 0.30)),
    "expr_surprised.png": (  # 双手捧脸
        [(0.09, 0.49), (0.20, 0.31), (0.33, 0.20), (0.44, 0.24),
         (0.34, 0.35), (0.29, 0.51), (0.17, 0.52)],
        [(0.91, 0.49), (0.80, 0.31), (0.67, 0.20), (0.56, 0.24),
         (0.66, 0.35), (0.71, 0.51), (0.83, 0.52)],
        (0.24, 0.32), (0.76, 0.32)),
    "expr_thinking.png": (  # 左臂下垂, 右手托腮
        [(0.09, 0.29), (0.27, 0.27), (0.31, 0.52), (0.23, 0.57),
         (0.11, 0.48)],
        [(0.91, 0.29), (0.75, 0.27), (0.59, 0.21), (0.51, 0.25),
         (0.65, 0.37), (0.71, 0.53), (0.87, 0.53)],
        (0.26, 0.30), (0.74, 0.30)),
}
# 手在脸前面的姿势: 臂件画在头件之后
_ARMS_FRONT = {"expr_surprised.png", "expr_thinking.png"}


def _poly_mask(size, poly):
    from PIL import Image, ImageDraw
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).polygon(
        [(x * size[0], y * size[1]) for x, y in poly], fill=255)
    return m


def _diffuse_fill(rgb, known, fill, iters=90):
    """扩散补绘: fill 区颜色由 known 区边界逐轮邻域平均渗入
    (隐藏部补绘, 不用外部模型)。rgb float32 HxWx3, 返回同形。"""
    import numpy as np
    out = rgb.copy()
    unknown = fill & ~known
    if not unknown.any():
        return out
    out[unknown] = 0.0
    wgt = known.astype(np.float32)
    for _ in range(iters):
        if not unknown.any():
            break
        acc = np.zeros_like(out)
        cnt = np.zeros(wgt.shape, np.float32)
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            acc += np.roll(out * wgt[..., None], (dy, dx), (0, 1))
            cnt += np.roll(wgt, (dy, dx), (0, 1))
        frontier = unknown & (cnt > 0)
        if not frontier.any():
            break
        out[frontier] = acc[frontier] / cnt[frontier][:, None]
        wgt[frontier] = 1.0
        unknown &= ~frontier
    # 剩余孤岛用已知均值兜底
    if unknown.any() and known.any():
        out[unknown] = rgb[known].mean(axis=0)
    return out


def _component_specs(im, mouth, name=None):
    """组件多边形+关节 (相对坐标): 返回 (specs, joints)。
    specs: {件名: 多边形}; joints: {关节名: (x,y)}。"""
    import numpy as np
    base = os.path.basename(name or "")
    w, h = im.size
    if base in _COMPONENT_BX:
        bx = _COMPONENT_BX[base]
    else:  # 通用图: 躯干段 alpha 重心估身体中心
        a = np.array(im.getchannel("A"), np.float32)
        band = a[int(h * 0.34):int(h * 0.50)]
        xs = np.arange(w, dtype=np.float32)
        bx = float((band.sum(axis=0) * xs).sum()
                   / max(1.0, band.sum())) / w if band.sum() else 0.5
        bx = min(0.65, max(0.35, bx))
    my = mouth[1] if mouth else 0.19
    neck = min(0.30, my + 0.055)
    shoulder = neck + 0.035
    waist, hip, hem = 0.50, 0.545, 0.645
    tail = TAIL_PIVOT.get(base, (bx + 0.26, 0.07))
    tx = tail[0]
    if base in _ARM_POLYS:
        arm_l, arm_r, sh_l, sh_r = _ARM_POLYS[base]
    else:
        arm_l = [(bx - 0.36, shoulder), (bx - 0.17, shoulder - 0.02),
                 (bx - 0.15, 0.57), (bx - 0.31, 0.59)]
        arm_r = [(bx + 0.36, shoulder), (bx + 0.17, shoulder - 0.02),
                 (bx + 0.15, 0.57), (bx + 0.31, 0.59)]
        sh_l, sh_r = (bx - 0.21, shoulder), (bx + 0.21, shoulder)
    specs = {
        "tail": [(tx - 0.03, -0.02), (1.02, -0.02), (1.02, 0.28),
                 (tx + 0.04, 0.255), (tx - 0.01, 0.14)],
        # 双腿共用一条斜切分界, 不互相带走对方内侧条
        "leg_l": [(bx - 0.19, hip - 0.05), (bx + 0.005, hip - 0.05),
                  (bx + 0.02, 1.01), (bx - 0.34, 1.01)],
        "leg_r": [(bx + 0.005, hip - 0.05), (bx + 0.19, hip - 0.05),
                  (bx + 0.34, 1.01), (bx + 0.02, 1.01)],
        # 躯干向下延伸到裙内 (裙摆动时不露空), 延伸部补绘背心色
        "torso": [(bx - 0.21, shoulder - 0.03), (bx + 0.21, shoulder - 0.03),
                  (bx + 0.19, hip + 0.01), (bx - 0.19, hip + 0.01)],
        "skirt": [(bx - 0.24, waist - 0.02), (bx + 0.24, waist - 0.02),
                  (bx + 0.37, hem - 0.015), (bx - 0.37, hem - 0.015)],
        "arm_l": arm_l, "arm_r": arm_r,
        "head": [(bx - 0.30, 0.06), (tx + 0.02, -0.02), (tx - 0.02, 0.17),
                 (bx + 0.17, neck - 0.01), (bx + 0.08, neck + 0.015),
                 (bx - 0.08, neck + 0.015), (bx - 0.21, neck - 0.01),
                 (bx - 0.32, 0.20)],
    }
    joints = {"waist": (bx, waist), "hip": (bx, hip), "neck": (bx, neck),
              "sh_l": sh_l, "sh_r": sh_r, "tail": tail,
              "hip_l": (bx - 0.10, hip), "hip_r": (bx + 0.10, hip),
              "skirt": (bx, waist)}
    return specs, joints


def split_parts(im, mouth, name=None):
    """真拆件: 返回 [(件名, 件图RGBA带旋转留白, 偏移x, 偏移y,
    枢轴x, 枢轴y, meta)] 坐标为原图尺度。件图是独立透明小组件:
    多边形切件 + 向相邻部位扩边扩散补绘隐藏部, 偏移/枢轴供组装
    时关节旋转对齐。meta 含关节表/绘制顺序/旋转缓存。"""
    import numpy as np
    from PIL import Image, ImageFilter
    base = os.path.basename(name or "")
    w, h = im.size
    specs, joints = _component_specs(im, mouth, name)
    arr = np.array(im).astype(np.float32)
    solid = arr[..., 3] > 10
    masks = {k: np.array(_poly_mask((w, h), p)) > 0
             for k, p in specs.items()}
    # 被遮挡区: 下层件在上层件底下的部分要补绘成自己的颜色,
    # 上层件摆开后露出来的是躯干/大腿/后脑, 不是原图的臂/裙/马尾
    yy = np.linspace(0, 1, h)[:, None] * np.ones((1, w))
    occluded = {
        "torso": masks["arm_l"] | masks["arm_r"] | masks["skirt"]
        | masks["head"],
        "skirt": masks["arm_l"] | masks["arm_r"],
        "leg_l": yy < 0.63, "leg_r": yy < 0.63,
        "head": masks["tail"] & (yy < 0.13),
        "arm_l": masks["head"] if base not in _ARMS_FRONT else None,
        "arm_r": masks["head"] if base not in _ARMS_FRONT else None,
    }
    pivot_of = {"tail": "tail", "leg_l": "hip_l", "leg_r": "hip_r",
                "torso": "waist", "skirt": "skirt", "arm_l": "sh_l",
                "arm_r": "sh_r", "head": "neck"}
    order = ["tail", "leg_l", "leg_r", "torso", "skirt"]
    order += (["head", "arm_l", "arm_r"] if base in _ARMS_FRONT
              else ["arm_l", "arm_r", "head"])
    grow = max(3, int(h * 0.014)) | 1
    trim = {}
    if base == "expr_happy.png":
        trim = {"arm_l": masks["torso"] | masks["skirt"],
                "arm_r": masks["skirt"]}
    elif base in ("expr_proud.png", "expr_surprised.png",
                  "expr_thinking.png"):
        trim = {"arm_l": masks["skirt"], "arm_r": masks["skirt"]}
    if base not in _ARMS_FRONT:
        trim["head"] = masks["arm_l"] | masks["arm_r"]
    parts = []
    for pname in order:
        own = masks[pname] & solid
        if not own.any():
            continue
        # 扩边: 只扩进相邻身体部位 (不扩进透明背景, 轮廓不发胖)
        grown = np.array(Image.fromarray(
            (own * 255).astype("uint8")).filter(
                ImageFilter.MaxFilter(grow))) > 0
        region = grown & solid
        if pname in trim:
            region &= ~trim[pname]
            own &= region
        hole = region & ~own
        occ = occluded.get(pname)
        if occ is not None:
            hole |= own & occ  # 被遮挡的自有像素也重绘
        known = own & ~hole
        if pname.startswith("leg"):
            # 裙摆深蓝像素不作补绘源, 免大腿顶染成裙色
            known &= ~((arr[..., 2] > arr[..., 0] + 18)
                       & (arr[..., 0] < 95))
        ys, xs = np.where(region)
        x0, x1 = max(0, xs.min() - 2), min(w, xs.max() + 3)
        y0, y1 = max(0, ys.min() - 2), min(h, ys.max() + 3)
        rgb = _diffuse_fill(arr[y0:y1, x0:x1, :3],
                            known[y0:y1, x0:x1],
                            ~known[y0:y1, x0:x1])
        piece = np.zeros((y1 - y0, x1 - x0, 4), np.uint8)
        piece[..., :3] = np.clip(rgb, 0, 255).astype("uint8")
        alpha = Image.fromarray(
            (region[y0:y1, x0:x1] * 255).astype("uint8")).filter(
                ImageFilter.GaussianBlur(1.1))
        piece[..., 3] = np.array(alpha)
        img = Image.fromarray(piece, "RGBA")
        # 旋转留白: 枢轴为中心扩画布, 大角度旋转不裁边
        px, py = joints[pivot_of[pname]]
        px, py = px * w, py * h
        pad = int(0.42 * math.hypot(img.width, img.height)) + 4
        canvas = Image.new("RGBA", (img.width + 2 * pad,
                                    img.height + 2 * pad), (0, 0, 0, 0))
        canvas.alpha_composite(img, (pad, pad))
        meta = {"joints": joints, "order": order, "rot": {},
                "scale": h / 950.0}
        parts.append((pname, canvas, x0 - pad, y0 - pad, px, py, meta))
    return parts


def export_components(im, mouth, name, outdir):
    """把拆件导出成独立透明 PNG + 拆件总览图 (核查/复用素材)。
    返回 (件文件列表, 总览图路径)。"""
    from PIL import Image, ImageDraw
    os.makedirs(outdir, exist_ok=True)
    parts = split_parts(im, mouth, name)
    labels = {"head": "头", "tail": "马尾", "arm_l": "左臂",
              "arm_r": "右臂", "torso": "躯干", "skirt": "裙",
              "leg_l": "左腿", "leg_r": "右腿"}
    files = []
    for pname, img, ox, oy, px, py, meta in parts:
        bbox = img.getchannel("A").getbbox()
        piece = img.crop(bbox) if bbox else img
        path = os.path.join(outdir, f"component-{pname}.png")
        piece.save(path)
        files.append(path)
    cols, cw, chh = 4, 300, 430
    rows = (len(parts) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cw, rows * chh), (38, 38, 56))
    d = ImageDraw.Draw(sheet)
    for i, (pname, img, ox, oy, px, py, meta) in enumerate(parts):
        bbox = img.getchannel("A").getbbox()
        piece = img.crop(bbox) if bbox else img
        piece.thumbnail((cw - 24, chh - 56))
        cx, cy = (i % cols) * cw, (i // cols) * chh
        sheet.paste(piece, (cx + (cw - piece.width) // 2,
                            cy + 40 + (chh - 56 - piece.height) // 2),
                    piece)
        d.text((cx + 14, cy + 10),
               f"{labels.get(pname, pname)} {pname}", fill=(255, 240, 210))
    sheet_path = os.path.join(outdir, "components-sheet.jpg")
    sheet.save(sheet_path, quality=90)
    return files, sheet_path


def _rot_point(pt, center, ang_deg):
    """点绕中心旋转 (PIL 角度: 正=逆时针, y 向下)。"""
    a = math.radians(-ang_deg)
    dx, dy = pt[0] - center[0], pt[1] - center[1]
    return (center[0] + dx * math.cos(a) - dy * math.sin(a),
            center[1] + dx * math.sin(a) + dy * math.cos(a))


def _dance_pose(t, drive, pulse, seg, springs, dt, scale):
    """舞蹈编排: 返回 {件名: (角度°, dx, dy)} 大摆幅, 四式按段轮换。
    弹簧件 (马尾/裙/臂) 滞后过冲; 其余关节直接跟编排走。"""
    move = seg % 4
    s1 = math.sin(t * 4.8)          # 主律动 ~0.76Hz
    s2 = math.sin(t * 2.4)          # 半速摆
    c1 = math.cos(t * 4.8)
    amp = 0.55 + 0.45 * pulse
    hip_x = 17 * s2 * amp * scale
    bounce = (-11 * pulse - 5 * abs(s1)) * scale
    torso = 7.0 * s2 * amp
    head = -9.0 * s2 * amp + 3.5 * s1
    if move == 0:      # 双臂平行大摆 + 扭腰
        arm_l = arm_r = 30 * s1 * amp
        leg_l, leg_r = 9 * s1, -9 * s1
    elif move == 1:    # 双臂对称开合 (像扑翼) + 弹跳
        arm_l, arm_r = 30 * s1 * amp, -30 * s1 * amp
        leg_l = leg_r = 5 * s2
        bounce -= 9 * pulse * scale
    elif move == 2:    # 踏步: 双腿交替抬, 臂反向摆
        arm_l, arm_r = -26 * s1 * amp, 26 * s1 * amp
        leg_l, leg_r = 12 * s1, -12 * s1
    else:              # 大扭胯: 裙马尾甩起来
        arm_l = arm_r = 22 * c1 * amp
        leg_l, leg_r = 7 * s2, -7 * s2
        hip_x *= 1.5
        torso *= 1.4
    def spr(key, target, k, c):
        sp = springs.get(key)
        if sp is None:
            sp = springs[key] = _Spring(k, c)
        return sp.step(target, dt)
    tail = 24 * spr("tail", -s2 * amp, 16.0, 2.8)
    skirt = 14 * spr("skirt", s2 * amp, 24.0, 3.6)
    arm_l = 0.72 * arm_l + 0.28 * 30 * spr("arm_l", arm_l / 30, 34.0, 5.0)
    arm_r = 0.72 * arm_r + 0.28 * 30 * spr("arm_r", arm_r / 30, 34.0, 5.0)
    lift_l = -9 * max(0.0, s1) * scale if move == 2 else 0.0
    lift_r = -9 * max(0.0, -s1) * scale if move == 2 else 0.0
    return {"hip": (hip_x, bounce), "torso": torso, "head": head,
            "arm_l": arm_l, "arm_r": arm_r, "skirt": skirt,
            "tail": tail, "leg_l": (leg_l, lift_l),
            "leg_r": (leg_r, lift_r), "flare": 1.0 + 0.07 * pulse}


def compose_parts(base_im, parts, springs, drive, dt, mouth=None,
                  openness=0.0, shape=(1.0, 0.85), vowel="a",
                  eyes=None, blink=0.0, t=0.0, seg=0, pulse=0.0):
    """真组件组装一帧: 关节层级变换 (髋->躯干->头/臂, 马尾跟头,
    裙/腿跟髋), 每件绕自己关节大角度旋转; 不垫淡底, 接缝靠拆件
    时补绘的隐藏部。base_im 是同尺度透明画布。"""
    from PIL import Image
    out = base_im.copy()
    if not parts:
        return out
    w0, h0 = base_im.size
    meta0 = parts[0][6]
    joints = {k: (v[0] * w0, v[1] * h0)
              for k, v in meta0["joints"].items()}
    pose = _dance_pose(t, drive, pulse, seg, springs, dt,
                       meta0["scale"])
    hip_dx, hip_dy = pose["hip"]
    # 关节位移: 躯干绕腰转 -> 脖/肩跟着走; 头绕颈转 -> 马尾根跟着走
    def joint_shift(jname, center, ang, base=(hip_dx, hip_dy)):
        rx, ry = _rot_point(joints[jname], joints[center], ang)
        return (rx - joints[jname][0] + base[0],
                ry - joints[jname][1] + base[1])
    neck_shift = joint_shift("neck", "waist", pose["torso"])
    shifts = {
        "leg_l": (hip_dx, hip_dy), "leg_r": (hip_dx, hip_dy),
        "skirt": (hip_dx, hip_dy), "torso": (hip_dx, hip_dy),
        "head": neck_shift,
        "arm_l": joint_shift("sh_l", "waist", pose["torso"]),
        "arm_r": joint_shift("sh_r", "waist", pose["torso"]),
        "tail": joint_shift("tail", "neck", pose["head"], neck_shift),
    }
    angles = {"leg_l": pose["leg_l"][0], "leg_r": pose["leg_r"][0],
              "skirt": pose["skirt"], "torso": pose["torso"],
              "head": pose["torso"] + pose["head"],
              "arm_l": pose["torso"] + pose["arm_l"],
              "arm_r": pose["torso"] + pose["arm_r"],
              "tail": pose["torso"] + pose["head"] + pose["tail"]}
    extra_dy = {"leg_l": pose["leg_l"][1], "leg_r": pose["leg_r"][1]}
    for pname, piece, ox, oy, px, py, meta in parts:
        im = piece
        if pname == "head" and mouth and (openness > 0.25 or blink >= 0.15):
            m = ((mouth[0] * w0 - ox) / piece.width,
                 (mouth[1] * h0 - oy) / piece.height,
                 mouth[2] * w0 / piece.width) + tuple(mouth[3:])
            if openness > 0.25:
                im = draw_mouth(im, m, openness, shape, vowel)
            if eyes and blink >= 0.15:
                e = ((eyes[0] * w0 - ox) / piece.width,
                     (eyes[1] * h0 - oy) / piece.height,
                     (eyes[2] * w0 - ox) / piece.width,
                     (eyes[3] * h0 - oy) / piece.height,
                     eyes[4] * w0 / piece.width)
                im = draw_blink(im, e, blink,
                                mouth[3] if len(mouth) > 3 else 0.0)
        ang = angles.get(pname, 0.0)
        dx, dy = shifts.get(pname, (hip_dx, hip_dy))
        dy += extra_dy.get(pname, 0.0)
        # 裙摆鼓点外扩 (flare) 与旋转一起走量化缓存, 逐帧只贴图
        flare = pose["flare"] if pname == "skirt" else 1.0
        if pname == "head" and mouth and (openness > 0.25 or blink >= 0.15):
            rot = im.rotate(ang, resample=Image.BILINEAR,
                            center=(px - ox, py - oy))
            bbox = rot.getchannel("A").getbbox()
            if bbox:
                out.alpha_composite(rot.crop(bbox),
                                    (int(ox + bbox[0] + dx),
                                     int(oy + bbox[1] + dy)))
            continue
        key = (round(ang * 1.5), round(flare, 2))
        cache = meta["rot"]
        if key not in cache:
            src = piece
            if flare != 1.0:
                src = piece.resize(
                    (int(piece.width * flare), piece.height),
                    Image.BILINEAR)
                # 横向缩放后枢轴 x 同比, 贴回时偏移补偿
                cxp = (px - ox) * flare
            else:
                cxp = px - ox
            rot = src.rotate(ang, resample=Image.BILINEAR,
                             center=(cxp, py - oy))
            bbox = rot.getchannel("A").getbbox()
            cache[key] = (rot.crop(bbox), bbox[0] - (cxp - (px - ox)),
                          bbox[1]) if bbox else (rot, 0, 0)
            if len(cache) > 240:  # 防长歌缓存膨胀
                cache.clear()
                cache[key] = (rot.crop(bbox), bbox[0], bbox[1]) \
                    if bbox else (rot, 0, 0)
        rot, bx0, by0 = cache[key]
        out.alpha_composite(rot, (int(ox + bx0 + dx), int(oy + by0 + dy)))
    return out


# ---------------- 主渲染 ----------------

def render(audio, out_path, form="combo", aspect="portrait", title="无题",
           lines=None, images=None, sprites=None, credit="", overlay="",
           mouth=None):
    """渲染音乐视频 mp4, 返回 (out_path, notes)。images=背景/节拍图路径,
    sprites=透明立绘差分路径, lines=歌词时间轴 (可空)。
    overlay: 逗号分隔 character/background, 显式才叠角色/背景;
    组合/律动/歌词MV 默认纯视觉 (+歌词), 立绘/口型版保留角色,
    节拍版图片即形态本身。mouth=(cx,cy,嘴宽/图宽) 手动框嘴位
    (用户给图检测不准时覆盖, 相对坐标)。"""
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
    want_char = form in ("sprite", "lipsync", "stage") or "character" in ov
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
    spr, mouths, spr_names = [], [], []
    for p in (sprites or []) if want_char else []:
        try:
            im = Image.open(p).convert("RGBA")
            bbox = im.getchannel("A").getbbox()
            if bbox and bbox != (0, 0, im.width, im.height):
                # 裁剪后嘴位相对坐标同步换算
                m = mouth or detect_mouth(im, p)
                if m:
                    m = ((m[0] * im.width - bbox[0]) / (bbox[2] - bbox[0]),
                         (m[1] * im.height - bbox[1]) / (bbox[3] - bbox[1]),
                         m[2] * im.width / (bbox[2] - bbox[0])) \
                        + tuple(m[3:])
                im = im.crop(bbox)
            else:
                m = mouth or detect_mouth(im, p)
            spr.append(im)
            mouths.append(m)
            spr_names.append(os.path.basename(p))
        except Exception:
            pass
    if want_char and not spr:
        notes.append("没有立绘素材，只做频谱律动")
    if form in ("lipsync", "stage"):
        if spr and all(mouths):
            notes.append(("口型对歌词逐字开合" if lines
                          else "无歌词时间轴，口型按音量包络开合")
                         + ("，真组件拆件大摆幅舞蹈+五元音嘴形+眨眼"
                            if form == "stage" else ""))
        elif spr:
            notes.append("有立绘没检测到嘴位，该张只律动不张嘴"
                         "（可手动框嘴位）")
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

    menv = mouth_envelope(lines, ana["rms"]) if form in ("lipsync", "stage") else None
    _spr_cache = {}
    _parts_cache = {}
    _springs = {}

    def lipsync_sprite(idx, scale_h, openness, shape=(1.0, 0.85),
                       vowel="a", drive=0.0, t=0.0, seg=0, pulse=0.0):
        """口型版整图画嘴 (原形态保留); 舞台版真组件组装, 件按
        (差分,高度) 缓存, 弹簧跨帧跨差分持续。"""
        key = (idx % len(spr), int(scale_h))
        if key not in _spr_cache:
            _spr_cache[key] = sprite_frame(idx, scale_h)
        im = _spr_cache[key]
        m = mouths[idx % len(spr)] if mouths else None
        if not m:
            return im
        if form == "lipsync":
            return draw_mouth(im, m, openness, shape, vowel)
        if key not in _parts_cache:
            _parts_cache[key] = split_parts(
                im, m, spr_names[idx % len(spr)] if spr_names else None)
        from PIL import Image as _Im
        # 真组件组装不垫淡底: 接缝靠拆件补绘的隐藏部
        base = _Im.new("RGBA", im.size, (0, 0, 0, 0))
        eyes = EYE_CALIB.get(spr_names[idx % len(spr)]) if spr_names else None
        return compose_parts(base, _parts_cache[key], _springs, drive,
                             1.0 / FPS, mouth=m, openness=openness,
                             shape=shape, vowel=vowel, eyes=eyes,
                             blink=blink_amount(t), t=t, seg=seg,
                             pulse=pulse)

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
            elif form in ("lipsync", "stage"):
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
                    openness, shape, vowel = 0.0, (1.0, 0.85), "a"
                    if menv is not None:
                        fi = min(f, len(menv[0]) - 1)
                        openness = float(menv[0][fi])
                        shape = (float(menv[1][fi]), float(menv[2][fi]))
                        vowel = menv[3][fi]
                    # 弹簧驱动: 身体晃动+鼓点冲击, 各件滞后过冲
                    drive = max(-1.0, min(1.0,
                                math.sin(t * 2.4) * (0.35 + 0.65 * pulse)
                                + (pulse - 0.45) * 0.7))
                    im = lipsync_sprite(seg, sh, openness, shape, vowel,
                                        drive, t, seg, pulse)
                    if form == "lipsync":  # 口型版整图动作轮换 (原形态)
                        im = im.rotate(ang, expand=True,
                                       resample=Image.BICUBIC)
                    else:  # 舞台版弹跳/摆幅在组件编排里, 外层不再 bob
                        bob = 0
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
    assert parse_form("PV 口型")[0] == "lipsync"
    assert parse_form("PV 舞台")[0] == "stage"
    assert parse_form("PV 拆件版")[0] == "stage"
    assert parse_form("PV ステージ")[0] == "stage"
    assert parse_form("PV stage")[0] == "stage"
    assert parse_form("PV 对口型版")[0] == "lipsync"
    assert parse_form("PV 经典PV")[0] == "pv"
    assert parse_form("PV 江南")[0] is None
    assert beat_pulse([1.0], 1.0) == 1.0 and beat_pulse([1.0], 0.5) == 0.0
    # 口型: 标定嘴位 / 包络字内开字间闭 / 画嘴不崩
    from PIL import Image
    assert detect_mouth(Image.new("RGBA", (100, 200)),
                       "expr_happy.png") == MOUTH_CALIB["expr_happy.png"]
    import numpy as np
    lines = [{"text": "你好", "start": 0.0, "end": 1.0,
              "chars": [("你", 0.0, 0.4), ("好", 0.6, 1.0)]}]
    env, wid, hei, vow = mouth_envelope(lines, np.ones(48, dtype=np.float32))
    assert env[5] > 0.5 and env[12] < env[5] and env[20] > 0.5, env
    assert _char_shape("あ")[1] > _char_shape("い")[1]  # a 张 i 扁
    assert _char_shape("う")[0] < _char_shape("い")[0]  # u 小圆 i 扁宽
    base = Image.new("RGBA", (200, 400), (252, 223, 204, 255))
    for o in (0.0, 0.5, 1.0):
        assert draw_mouth(base, (0.5, 0.2, 0.12), o).size == (200, 400)
    # 五元音嘴形互不相同 / 眨眼周期 / 弹簧滞后过冲 / 拆件合成
    shapes = {draw_mouth(base, (0.5, 0.2, 0.12), 0.9,
                         _VOWEL_SHAPES[v], v).tobytes() for v in "aiueo"}
    assert len(shapes) == 5
    assert _char_vowel("あ") == "a" and _char_vowel("う") == "u"
    assert max(blink_amount(t / 24) for t in range(24 * 8)) > 0.9
    assert blink_amount(0.5) == 0.0
    sp = _Spring(15.0, 2.6)
    vals = [sp.step(1.0, 1 / 24) for _ in range(48)]
    assert vals[2] < 0.3 and max(vals) > 1.05  # 滞后且过冲
    parts = split_parts(base, (0.5, 0.2, 0.12), "expr_happy.png")
    assert {p[0] for p in parts} == {"head", "tail", "arm_l", "arm_r",
                                     "torso", "skirt", "leg_l", "leg_r"}
    # 真组件: 每件是独立透明件 (有透明区, 不是整图复制)
    for pname, img, ox, oy, px, py, meta in parts:
        a = img.getchannel("A")
        assert a.getextrema()[0] == 0 and a.getbbox() != (0, 0) + img.size
    springs = {}
    outs = []
    for i in range(48):  # 大摆幅舞蹈两秒: 帧间必须明显不同
        outs.append(compose_parts(
            Image.new("RGBA", (200, 400), (0, 0, 0, 0)), parts, springs,
            0.8, 1 / 24, mouth=(0.5, 0.2, 0.12), openness=0.9, vowel="o",
            eyes=EYE_CALIB["expr_happy.png"], blink=1.0,
            t=i / 24, seg=i // 12, pulse=1.0))
    assert outs[0].size == (200, 400)
    assert len({o.tobytes() for o in outs[::6]}) >= 6
    pose = _dance_pose(0.33, 0.8, 1.0, 0, {}, 1 / 24, 1.0)
    assert abs(pose["arm_l"]) > 15  # 大摆幅, 不是小晃
    print("music_video selftest ok, forms:", "、".join(FORMS.values()))
    return True


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        selftest()
    elif len(sys.argv) > 3 and sys.argv[1] == "components":
        from PIL import Image as _Im
        _im = _Im.open(sys.argv[2]).convert("RGBA")
        _files, _sheet = export_components(
            _im, detect_mouth(_im, sys.argv[2]),
            os.path.basename(sys.argv[2]), sys.argv[3])
        print("\n".join(_files + [_sheet]))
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
