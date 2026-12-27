#!/usr/bin/env python3
"""Awata Weak 中文词典修复: 上游 dsdict(-zh).yaml 的中文条目是
整音节 (yue -> zh/yue), 但主/dur/pitch 模型音素集只有拆分的
声母+韵母 (zh/y, zh/ve), 中文 phonemizer 直接报 Unrecognized
phoneme。把四份词典 (dsdur/dspitch 的 dsdict.yaml 与
dsdict-zh.yaml) 的中文符号/条目改成拆分版即可唱中文, 日/英
条目原样保留。用法: python3 tools/awata_zh_dict_fix.py <声库目录>
(即 singers/awata-weak)。改前自动备份 .orig (已有则不覆盖)。
"""
import json, os, re, shutil, sys

MANUAL = {"yu": ["zh/y", "zh/v"], "yuan": ["zh/y", "zh/van"],
          "yue": ["zh/y", "zh/ve"], "yun": ["zh/y", "zh/vn"],
          "weng": ["zh/w", "zh/eng"],
          # wan: w+uan 双滑音吃时长, 改 w+an; -n 韵尾另加显式
          # zh/n 段(见 NASAL_FINALS, 晚风像 wa 风的根因)
          "wan": ["zh/w", "zh/an"], "yo": ["zh/y", "zh/o"],
          "ywu": ["zh/y", "zh/u"]}
Y = {"i": "i", "a": "ia", "e": "ie", "ao": "iao", "ou": "iu",
     "an": "ian", "in": "in", "ang": "iang", "ing": "ing",
     "ong": "iong", "u": "v", "uan": "van", "ue": "ve", "un": "vn"}
W = {"u": "u", "a": "ua", "o": "uo", "ai": "uai", "ei": "ui",
     "an": "uan", "en": "un", "ang": "uang"}
# 声母/韵母符号类型 (与常见中文 DiffSinger 词典一致)
INITIALS = {"b", "p", "m", "f", "d", "t", "n", "l", "g", "k", "h",
            "j", "q", "x", "zh", "ch", "sh", "r", "z", "c", "s",
            "y", "w"}


# -n 韵尾(an/ian/uan/van/en/in/un/vn)模型内部鼻化弱, 短音符
# 又被下字声母吃掉尾巴, 晚风听着像 wa 风(2026-12-27 锐锐
# 听感, 频谱尾部低频占比 0.22); 显式追加 zh/n 段后 dur
# 模型给 80-150ms 鼻音段, 尾部低频占比升到 0.5-0.75。
# -ng 韵尾 (ang/eng/ing/ong) 同样鼻化弱: 「窗」uang 滑音+ng
# 双弱听成 chua (2026-12-27 锐锐听感)。声库无 zh/ng, 但有
# en/ng (符号表自带), 追加显式 en/ng 段; uang/iang/iong 再
# 拆 ua+ang / ia+ang / i+ong 让主元音和鼻尾都站得住。尾
# en/ng 时长渲染层按上下文收 (local_sing._apply_nasal_cap)。
NASAL_FINALS = {"zh/an", "zh/ian", "zh/uan", "zh/van",
                "zh/en", "zh/in", "zh/un", "zh/vn"}
VELAR_FINALS = {"zh/ang", "zh/eng", "zh/ing", "zh/ong"}
VELAR_SPLIT = {"zh/uang": ["zh/ua", "zh/ang"],
               "zh/iang": ["zh/ia", "zh/ang"],
               "zh/iong": ["zh/i", "zh/ong"]}


def split_pinyin(g):
    """拼音音节 -> [zh/声母, zh/韵母] (无声母只有韵母),
    -n 韵尾再加显式 zh/n 段。"""
    phs = _split_pinyin(g)
    if phs[-1] in NASAL_FINALS:
        phs = phs + ["zh/n"]
    elif phs[-1] in VELAR_SPLIT:
        phs = phs[:-1] + VELAR_SPLIT[phs[-1]] + ["en/ng"]
    elif phs[-1] in VELAR_FINALS:
        phs = phs + ["en/ng"]
    return phs


def _split_pinyin(g):
    if g in MANUAL:
        return list(MANUAL[g])
    if g[0] in "aoe":
        return ["zh/" + g]
    if g[0] == "y":
        return ["zh/y", "zh/" + Y.get(g[1:], g[1:])]
    if g[0] == "w":
        return ["zh/w", "zh/" + W.get(g[1:], g[1:])]
    for ini in ("zh", "ch", "sh"):
        if g.startswith(ini):
            fin = g[2:]
            if fin == "i":
                fin = "ir"
            elif fin == "yi":
                fin = "i"
            return ["zh/" + ini, "zh/" + fin]
    ini, fin = g[0], g[1:]
    if fin == "yi":
        fin = "i"
    elif ini in "zcs" and fin == "i":
        fin = "i0"
    elif ini == "r" and fin == "i":
        fin = "ir"
    elif ini in "jqx":
        fin = {"u": "v", "ue": "ve", "uan": "van", "un": "vn"}.get(fin, fin)
    elif ini in "bpmf" and fin == "o":
        fin = "uo"
    return ["zh/" + ini, "zh/" + fin]


def fix_dict(path, zh_phonemes):
    text = open(path, encoding="utf-8").read()
    sym_part, ent_part = text.split("entries:", 1)
    keep_syms = [l for l in sym_part.splitlines()
                 if l.startswith("- {symbol:") and "symbol: zh/" not in l]
    keep_ents = [l for l in ent_part.splitlines()
                 if l.startswith("- {grapheme:") and '"zh/' not in l]
    graphemes = sorted(set(re.findall(
        r'grapheme: "([a-z]+)", phonemes: \["zh/', ent_part)))
    out = ["symbols:"] + keep_syms
    for ph in sorted(zh_phonemes):
        typ = "fricative" if ph[3:] in INITIALS else "vowel"
        out.append("- {symbol: %s, type: %s}" % (ph, typ))
    out.append("entries:")
    out += keep_ents
    for g in graphemes:
        phs = split_pinyin(g)
        assert all(p in zh_phonemes or p == "en/ng" for p in phs), (g, phs)
        out.append('- {grapheme: "%s", phonemes: [%s]}'
                   % (g, ", ".join('"' + p + '"' for p in phs)))
    if not os.path.exists(path + ".orig"):
        shutil.copy2(path, path + ".orig")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    return len(graphemes)


def main():
    singer = sys.argv[1]
    phonemes = json.load(open(os.path.join(
        singer, "dsmain", "phonemes.json"), encoding="utf-8"))
    zh_phonemes = {k for k in phonemes if k.startswith("zh/")}
    for sub in ("dsdur", "dspitch"):
        for name in ("dsdict.yaml", "dsdict-zh.yaml"):
            path = os.path.join(singer, sub, name)
            n = fix_dict(path, zh_phonemes)
            print(path, "中文条目", n)


if __name__ == "__main__":
    main()
