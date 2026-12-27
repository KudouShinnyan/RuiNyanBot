#!/usr/bin/env python3
"""真古筝采样渲染 (Osaka-Sunset 免费古筝, 2026-12-27 接入)。

GM 音色表没有古筝, 中国风主旋律在 MIDI 里只能写 program 107
(日本筝编号) 保证传站兼容; 本地渲染音频时把这一轨换成本模块的
真古筝采样。采样本体不入仓 (授权: 可私用可商用成品, 不得出售
采样本身或打包进音色库卖), 获取方式见 core/music.md。
放置: <ARRANGE_ENGINE_DIR>/soundfonts/guzheng-osaka-sunset/*.nki
(或环境变量 GUZHENG_NKI 直指 .nki 文件)。采样缺失/依赖缺失时
available() 返回 False, 调用方回退 GM 日本筝渲染, 不中断。

作者自录 21 弦逐弦采样 (实测 .nki 内 84 个 WAV = 20 根发音弦
x 4 力度层 + 4 个刮奏采样 gu_up/gu_down/gu_gliss/gu_gliss_slow)。
1-3 层常规力度按 velocity 选层; 第 4 层官方映射 vel 121-127
带弯音揉弦, 本地渲染另在长音/乐句尾音 (时值>=1.25 拍且 vel>=88)
时启用它, 让尾音有按滑揉弦感。乐句头 (首音、间隔>=1.0 拍或
16 拍乐句边界、vel>=70、两次刮奏间隔>=8 拍) 叠真刮奏采样 gu_up (音高大跌时
gu_down), 刮奏峰值对齐乐句头音, 不乱刮。谱里已有的合成刮奏音型
(>=6 个快速单调上行/下行音符) 识别后抑制原音、换真刮奏采样。长刮奏 gu_gliss/
gu_gliss_slow 有效段 4-5 秒太长, 日常乐句不用。非五声音阶音用
最近弦移调 ±1 半音; 同音重复触发截断前音 (摇指止音)。
单声道、无轮替采样, 摇指密集段可能略机械。
"""
import os
import re
import struct
import wave

SR = 44100
# .nki 内嵌采样文件名音高组 -> 该弦 MIDI 音高 (FFT 基频核对过)
STRING_PITCH = {
    "d1": 38, "d2": 50, "d3": 62, "d4": 74, "d5": 86,
    "e2": 52, "e3": 64, "e4": 76,
    "fis1": 42, "fis2": 54, "fis3": 66, "fis4": 78,
    "a1": 45, "a2": 57, "a3": 69, "a4": 81,
    "b1": 47, "b2": 59, "b3": 71, "b4": 83,
}
_BANK_CACHE = {}


def find_nki(engine_dir):
    """找古筝 .nki 采样包, 找不到返回 None。"""
    env = os.environ.get("GUZHENG_NKI")
    if env and os.path.exists(env):
        return env
    for sub in (os.path.join("soundfonts", "guzheng-osaka-sunset"),
                "soundfonts"):
        d = os.path.join(engine_dir, sub)
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.lower().endswith(".nki"):
                    return os.path.join(d, name)
    return None


def available(engine_dir):
    """采样在位且 numpy/scipy 可用才 True (纯本地, 不联网)。"""
    if not find_nki(engine_dir):
        return False
    try:
        import numpy  # noqa: F401
        from scipy.signal import resample  # noqa: F401
    except Exception:
        return False
    return True


def _load_bank(nki_path):
    """解析 .nki 内嵌 WAV -> (bank, gliss)。

    bank={(弦音高, 力度层1-4): float32 单声道 @SR};
    gliss={up/down/gliss/gliss_slow: float32 单声道 @SR}。"""
    import numpy as np
    from scipy.signal import resample as fft_resample
    key = (nki_path, os.path.getmtime(nki_path))
    if key in _BANK_CACHE:
        return _BANK_CACHE[key]
    with open(nki_path, "rb") as fh:
        data = fh.read()
    names = [m.group().decode("utf-16le")
             for m in re.finditer(rb"(?:[ -~]\x00){4,}", data[:4000])
             if m.group().decode("utf-16le").endswith(".wav")]
    chunks, pos = [], 0
    while True:
        i = data.find(b"RIFF", pos)
        if i < 0:
            break
        if data[i + 8:i + 12] != b"WAVE":
            pos = i + 4
            continue
        size = struct.unpack("<I", data[i + 4:i + 8])[0] + 8
        chunks.append(data[i:i + size])
        pos = i + size
    if len(names) != len(chunks) or not names:
        raise RuntimeError(f"古筝采样包解析对不上: {len(names)} 名/{len(chunks)} 块")
    bank, gliss = {}, {}
    for name, chunk in zip(names, chunks):
        m = re.match(r"gu([a-z]+\d)_([1234])\.wav$", name)
        gm = re.match(r"gu_(up|down|gliss|gliss_slow)\.wav$", name)
        if gm:
            root, layer = None, gm.group(1)
        elif m and m.group(1) in STRING_PITCH:
            root, layer = STRING_PITCH[m.group(1)], int(m.group(2))
        else:
            continue
        dpos, pcm = 12, None
        while dpos + 8 <= len(chunk):
            cid = chunk[dpos:dpos + 4]
            csz = struct.unpack("<I", chunk[dpos + 4:dpos + 8])[0]
            if cid == b"data":
                pcm = chunk[dpos + 8:dpos + 8 + csz]
                break
            dpos += 8 + csz + (csz & 1)
        if not pcm:
            continue
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        onset = int(np.argmax(np.abs(x) > 0.05 * np.max(np.abs(x))))
        x = x[max(0, onset - int(0.005 * 44100)):][:(6 if root else 8) * 44100]
        if SR != 44100:
            x = fft_resample(x, int(round(len(x) * SR / 44100))).astype(np.float32)
        if root:
            bank[(root, layer)] = x
        else:
            gliss[layer] = x
    if not bank:
        raise RuntimeError("古筝采样包里没解析到可用采样")
    _BANK_CACHE.clear()
    _BANK_CACHE[key] = (bank, gliss)
    return bank, gliss


def render_notes_wav(notes, bpm, total_sec, out_wav, engine_dir, gain=1.0):
    """notes=[(start_beat, dur_beat, pitch, vel)] -> 古筝轨 wav(双声道)。

    成功返回 {"notes": n, "peak": float}; 采样/依赖缺失抛 RuntimeError,
    调用方据此回退 GM 渲染。"""
    nki = find_nki(engine_dir)
    if not nki:
        raise RuntimeError("古筝采样没找到")
    import numpy as np
    from scipy.signal import resample as fft_resample
    bank, gliss = _load_bank(nki)
    roots = sorted({r for r, _ in bank})
    layer_rms = {k: float(np.sqrt(np.mean(v[:SR // 2] ** 2)))
                 for k, v in bank.items()}
    sec_per_beat = 60.0 / bpm
    events = sorted((s * sec_per_beat, (s + d) * sec_per_beat, int(p), int(v))
                    for s, d, p, v in notes)
    out = np.zeros(max(1, int(total_sec * SR)), dtype=np.float32)
    next_same = {}
    for idx in range(len(events) - 1, -1, -1):
        next_same[idx] = next_same.get(events[idx][2])
        next_same[events[idx][2]] = events[idx][0]
    gliss_used = 0
    last_gliss_beat = -99.0
    # 合成刮奏音型检测: >=6 个步进<=0.25拍的单调音符串
    suppressed = set()
    gliss_runs = []  # (start_sec, kind, max_vel)
    i = 0
    while i < len(events):
        j = i
        direction = 0
        while j + 1 < len(events):
            step = (events[j + 1][0] - events[j][0]) / sec_per_beat
            dp = events[j + 1][2] - events[j][2]
            if not (0.03 <= step <= 0.25) or dp == 0:
                break
            d = 1 if dp > 0 else -1
            if direction and d != direction:
                break
            direction = d
            j += 1
        if j - i + 1 >= 6 and direction:
            gliss_runs.append((events[i][0], "up" if direction > 0 else "down",
                               max(e[3] for e in events[i:j + 1]),
                               events[j][0]))
            suppressed.update(range(i, j + 1))
            i = j + 1
        else:
            i += 1
    shifted = {}
    bend_notes = 0
    prev_end_beat = None
    prev_pitch = None
    prev_dur_beat = 0.0
    for run_start, kind, run_vel, run_end in gliss_runs:
        gx = gliss.get(kind)
        if gx is None:
            continue
        peak_at = 1.1 if kind == "up" else 0.9
        seg = gx[:int(2.6 * SR)].astype(np.float32).copy()
        fade_at = int((peak_at + 0.9) * SR)
        if fade_at < len(seg):
            t = np.arange(len(seg) - fade_at) / SR
            seg[fade_at:] *= np.exp(-t / 0.25).astype(np.float32)
        seg *= gain * 0.55 * max(run_vel, 60) / 90.0
        gs = int((run_end - peak_at) * SR)
        if gs < 0:
            seg = seg[-gs:]
            gs = 0
        ge = min(len(out), gs + len(seg))
        if ge > gs:
            out[gs:ge] += seg[:ge - gs]
            gliss_used += 1
            last_gliss_beat = run_start / sec_per_beat
    for idx, (start, end, note, vel) in enumerate(events):
        if idx in suppressed:
            continue
        start_beat = start / sec_per_beat
        dur_beat = (end - start) / sec_per_beat
        root = min(roots, key=lambda r: (abs(r - note), -r))
        # 第4层=弯音揉弦: 官方 vel>=121; 长音/乐句尾音也启用
        if vel >= 121 or (dur_beat >= 1.25 and vel >= 88):
            layer = 4
        else:
            layer = 1 if vel < 55 else (2 if vel <= 82 else 3)
        if (root, layer) not in bank:
            layer = 2
        if layer == 4:
            bend_notes += 1
        # 乐句头真刮奏: 首音/间隔>=1.0拍/16拍边界, vel>=70, 间隔>=8拍才刮
        gap_beat = 99.0 if prev_end_beat is None else start_beat - prev_end_beat
        phrase_head = gap_beat >= 1.0 or (
            start_beat > 0 and abs(start_beat % 16) < 1e-6
            and prev_dur_beat >= 0.9)
        if (phrase_head and vel >= 70
                and start_beat - last_gliss_beat >= 8.0 and gliss):
            kind = ("down" if prev_pitch is not None
                    and note <= prev_pitch - 7 else "up")
            gx = gliss.get(kind)
            if gx is not None:
                # 刮奏峰值 (up 约1.1s/down 约0.9s) 对齐乐句头音
                peak_at = 1.1 if kind == "up" else 0.9
                seg = gx[:int(2.6 * SR)].astype(np.float32).copy()
                fade_at = int((peak_at + 0.9) * SR)
                if fade_at < len(seg):
                    t = np.arange(len(seg) - fade_at) / SR
                    seg[fade_at:] *= np.exp(-t / 0.25).astype(np.float32)
                seg *= gain * 0.55
                gs = int((start - peak_at) * SR)
                if gs < 0:
                    seg = seg[-gs:]
                    gs = 0
                ge = min(len(out), gs + len(seg))
                if ge > gs:
                    out[gs:ge] += seg[:ge - gs]
                    gliss_used += 1
                    last_gliss_beat = start_beat
        prev_end_beat = end / sec_per_beat
        prev_pitch = note
        prev_dur_beat = dur_beat
        skey = (root, layer, note - root)
        if skey not in shifted:
            x0 = bank[(root, layer)]
            semis = note - root
            if semis:
                factor = 2 ** (semis / 12.0)
                x0 = fft_resample(x0, int(round(len(x0) / factor))).astype(np.float32)
            shifted[skey] = x0
        x = shifted[skey].copy()
        ref = layer_rms.get((root, 2), layer_rms[(root, layer)])
        x *= gain * (vel / 90.0) ** 1.1 * np.sqrt(
            ref / max(layer_rms[(root, layer)], 1e-6))
        ring = max(end - start, 1.4)
        damp = next_same[idx]
        if damp is not None:
            ring = min(ring, max(damp - start, 0.05))
        n = min(len(x), int((ring + 0.6) * SR))
        x = x[:n]
        fade_start = int(ring * SR)
        if fade_start < n:
            t = np.arange(n - fade_start) / SR
            x[fade_start:] *= np.exp(-t / 0.18).astype(np.float32)
        s0 = int(start * SR)
        s1 = min(len(out), s0 + n)
        if s1 > s0:
            out[s0:s1] += x[:s1 - s0]
    stereo = np.stack([out, out], axis=1)
    pcm = np.clip(stereo, -1, 1)
    with wave.open(out_wav, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((pcm * 32767).astype(np.int16).tobytes())
    return {"notes": len(events), "bend_notes": bend_notes,
            "gliss": gliss_used,
            "peak": float(np.max(np.abs(out))) if len(out) else 0.0}
