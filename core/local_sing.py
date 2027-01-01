#!/usr/bin/env python3
"""本地唱歌渲染 (2026-12-22 项目口径对所有人开放; 同日旋律多样化改造)。

OpenUtau CLI + 本地音源: 默认绮萱 Qixuan(2026-12-27 主人定回绮萱,
DiffSinger 中/日/英少女音中文稳, 须署名「绮萱」+「DiffSinger」并标注AI合成;
Awata Weak/笔音クミ/CHiAKi稚嫩保留候选, 均可商用、授权不要求标AI(CHiAKi须标credit);
官方社区声码器非商用, 改用 CHiAKi Apache-2.0 声码器走干净链;
未装时自动退 CHiAKi; 原默认浅律非商用已移除), 可切换 CHiAKi
(DiffSinger 免费可商用须标 Vocal: CHiAKi (DiffSinger))/三色零歌/
三色彩歌(UTAU 中文,
免费非商用, 标音源名)。引擎与音源在 engines/singing-prototype/
(SINGING_ENGINE_DIR 可改; 获取方式与授权见 core/music.md,
不打包音源本体)。

编曲: 9 套风格模板与编曲同名同义(中国风/古风/儿歌/抒情/摇滚/流行/电子/爵士/8bit;
流行副歌), 各自音阶/BPM/节奏型/乐句走向/段落起伏(后半段副歌抬升、
句间休止 R、句尾拖腔), 按主题情绪自动选或指定风格; 每句再由种子
组合弧线类型(爬升/下落/波浪/跳进回旋/平台/锯齿等)、节奏变体
(轮转/附点化/长短互换)、句内休止与拖腔位置、音区与副歌抬升幅度,
避免同风格套同一条旋律; 每风格弧线偏好/音区/拖腔性格不同, 长句多处换气、短句拖腔, 自动选风格按题材加权。种子=歌词+风格哈希, 同词同风格可复现、
不同歌词听感明显不同。短歌词自动主歌+副歌
复唱一遍变奏, 随意发挥也有一段完整结构(约20-40秒)。
默认纯干声(项目口径 2026-12-22: 唱歌不用伴奏); 伴奏合成代码保留为
可选开关 job["accompaniment"]=True 才混, 默认关。
AI 路径可传现编 notes(点唱已有歌曲走原旋律还原, 口径见 core/music.md)。
每首存档 data/sing_archive/<job_id>/ (score.json/song.ustx/song.mid/
song.mp3/meta.json, 0600) + index.jsonl, 工程/MIDI 按需发送。
"""
import hashlib, json, unicodedata, math, os, random, re, shutil, struct, subprocess, sys, time, wave
from fractions import Fraction

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root
_CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)  # 兄弟脚本同在 core/
DATA = os.environ.get("QQ_DATA_DIR") or os.path.join(BASE, "data")
# 引擎/音源目录按仓库位置推导, 不依赖 HOME。SINGING_ENGINE_DIR 优先
# (旧名 SING_ENGINE_DIR 兼容), 默认 engines/singing-prototype/。
ENGINE_DIR = (os.environ.get("SINGING_ENGINE_DIR")
              or os.environ.get("SING_ENGINE_DIR")
              or os.path.join(BASE, "engines", "singing-prototype"))
ARCHIVE_DIR = os.environ.get("SING_ARCHIVE_DIR") or os.path.join(
    DATA, "sing_archive")
BPM = 132  # AI notes 未带 bpm 时的兜底

VOICES = {
    "qixuan": {
        "name": "绮萱 Qixuan", "commercial": True,
        "credit": "音源：绮萱 (DiffSinger)，AI合成",
        "singer": os.path.join(ENGINE_DIR, "singers", "qixuan"),
        "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
        "phonemizers": {  # 绮萱中/日/英原生, 按歌词语言选
            "zh": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
            "ja": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer",
            "en": "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer",
        },
        "extra": ["--load-pitch", "untuned", "--steps", "20",
                  "--steps-variance", "40", "--steps-pitch", "10",
                  "--seed", "1"],
        "aliases": r"绮萱|綺萱|qixuan",
        "langs": ["zh", "ja", "en"], "kind": "DiffSinger",
        "note": {"zh": "DiffSinger 中/日/英 · 可商用，须署名+标AI合成",
                 "zh-tw": "DiffSinger 中/日/英 · 可商用，須署名+標AI合成",
                 "ja": "DiffSinger 中/日/英 · 商用可・クレジット+AI表記要",
                 "en": "DiffSinger zh/ja/en · commercial, credit + AI label required"},
        "rest_lyric": "SP",  # DiffSinger 全局休止 SP, 引擎乐谱里换 SP
    },
    # CHiAKi 稚嫩版 (2026-12-27 主人定保留候选): 同 CHiAKi 声库,
    # GENC 曲线 -40 调稚嫩少女向(原版偏御姐); 授权同 CHiAKi。
    # 必须排在 chiaki 前面, 否则「CHiAKi稚嫩」先被 chiaki 别名吃掉。
    "chiaki_young": {
        "name": "CHiAKi稚嫩", "commercial": True, "credit": "Vocal: CHiAKi (DiffSinger)",
        "singer": os.path.join(ENGINE_DIR, "ou", "Singers", "Chiaki"),
        "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
        "phonemizers": {
            "zh": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
            "ja": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer",
            "en": "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer",
        },
        "extra": ["--load-pitch", "untuned", "--steps", "20",
                  "--steps-variance", "40", "--steps-pitch", "10",
                  "--seed", "1", "--curve", "genc=-40"],
        "aliases": r"chiaki\s*(?:稚嫩|幼|少女)|稚嫩\s*chiaki|千[亚亞][纪紀]稚嫩",
        "langs": ["zh", "ja", "en"], "kind": "DiffSinger",
        "note": {"zh": "DiffSinger 中/日/英 · 可商用，须标 credit · 稚嫩少女向",
                 "zh-tw": "DiffSinger 中/日/英 · 可商用，須標 credit · 稚嫩少女向",
                 "ja": "DiffSinger 中/日/英 · 商用可・クレジット要 · 幼い少女寄り",
                 "en": "DiffSinger zh/ja/en · commercial, credit required · younger girlish tone"},
    },
    "chiaki": {
        "name": "CHiAKi", "commercial": True, "credit": "Vocal: CHiAKi (DiffSinger)",
        "singer": os.path.join(ENGINE_DIR, "ou", "Singers", "Chiaki"),
        "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
        "phonemizers": {  # CHiAKi 多语言, 按歌词语言选
            "zh": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
            "ja": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer",
            "en": "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer",
        },
        "extra": ["--load-pitch", "untuned", "--steps", "20",
                  "--steps-variance", "40", "--steps-pitch", "10",
                  "--seed", "1"],
        "aliases": r"chiaki|千[亚亞]纪|千[亚亞]紀",
        "langs": ["zh", "ja", "en"], "kind": "DiffSinger",
        "note": {"zh": "DiffSinger 中/日/英 · 可商用，须标 credit",
                 "zh-tw": "DiffSinger 中/日/英 · 可商用，須標 credit",
                 "ja": "DiffSinger 中/日/英 · 商用可・クレジット要",
                 "en": "DiffSinger zh/ja/en · commercial, credit required"},
    },
    "reika": {
        "name": "三色零歌", "commercial": False, "credit": "音源：三色零歌",
        "singer": os.path.join(ENGINE_DIR, "singers", "reika"),
        "phonemizer": "OpenUtau.Plugin.Builtin.ChineseCVVCPhonemizer",
        "extra": [],
        "aliases": r"三色零歌|零歌|reika|れいか",
        "langs": ["zh"], "kind": "UTAU",
        "note": {"zh": "UTAU 中文 · 非商用 · 非AI快档",
                 "zh-tw": "UTAU 中文 · 非商用 · 非AI快檔",
                 "ja": "UTAU 中国語 · 非商用 · 非AI高速",
                 "en": "UTAU Chinese · non-commercial · non-AI fast"},
    },
    "ayaka": {
        "name": "三色彩歌", "commercial": False, "credit": "音源：三色彩歌",
        "singer": os.path.join(ENGINE_DIR, "singers", "ayaka"),
        "phonemizer": "OpenUtau.Plugin.Builtin.ChineseCVVCPhonemizer",
        "extra": [],
        "aliases": r"三色彩歌|彩歌|ayaka|あやか",
        "langs": ["zh"], "kind": "UTAU",
        "note": {"zh": "UTAU 中文 · 非商用 · 非AI快档",
                 "zh-tw": "UTAU 中文 · 非商用 · 非AI快檔",
                 "ja": "UTAU 中国語 · 非商用 · 非AI高速",
                 "en": "UTAU Chinese · non-commercial · non-AI fast"},
    },
    # 候选声源 (2026-12-27 主人定): UTAU 听感差一截不设默认; 可商用 DiffSinger(波音リツ/CHiAKi)与 UTAU
    # 三款(波音リツ/重音テト/つくよみちゃん)保留候选可切换, UTAU
    # 标非AI快档(拼接合成约5秒出歌)。日文专用音源唱中/英歌词时
    # 自动近音映射到日语演唱(见 render langs 处理)。
    "ritsu_utau": {
        "name": "波音リツ UTAU", "commercial": True,
        "credit": "音源：波音リツ (UTAU)",
        "singer": os.path.join(ENGINE_DIR, "singers", "ritsu-utau"),
        "phonemizer": "OpenUtau.Plugin.Builtin.JapaneseVCVPhonemizer",
        "phonemizers": {"ja": "OpenUtau.Plugin.Builtin.JapaneseVCVPhonemizer"},
        "langs": ["ja"], "kind": "UTAU",
        "extra": [],
        "aliases": r"(?:波音)?リツ\s*utau|ritsu\s*utau|波音律\s*utau",
        "rest_lyric": "",  # 库里没有 R 的 oto, 用真休止音符
        "note": {"zh": "UTAU 日文 · 可商用免署名 · 非AI快档",
                 "zh-tw": "UTAU 日文 · 可商用免署名 · 非AI快檔",
                 "ja": "UTAU 日本語 · 商用可・クレジット不要 · 非AI高速",
                 "en": "UTAU Japanese · commercial, no credit · non-AI fast"},
    },
    "ritsu_ds": {
        "name": "波音リツ DiffSinger", "commercial": True,
        "credit": "音源：波音リツ (DiffSinger)",
        "singer": os.path.join(ENGINE_DIR, "singers", "ritsu-ds"),
        "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer",
        "phonemizers": {"ja": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer"},
        "langs": ["ja"], "kind": "DiffSinger",
        "extra": ["--load-pitch", "untuned", "--steps", "20",
                  "--steps-variance", "40", "--steps-pitch", "10",
                  "--seed", "1"],
        "aliases": r"波音リツ|リツ|ritsu|波音律",
        "rest_lyric": "br",  # 波音リツ DiffSinger 休止 br(SP/R 都不认)
        "note": {"zh": "DiffSinger 日文 · 可商用免署名",
                 "zh-tw": "DiffSinger 日文 · 可商用免署名",
                 "ja": "DiffSinger 日本語 · 商用可・クレジット不要",
                 "en": "DiffSinger Japanese · commercial, no credit"},
    },
    "teto": {
        "name": "重音テト UTAU", "commercial": True,
        "credit": "音源：重音テト (UTAU)",
        "singer": os.path.join(ENGINE_DIR, "singers", "teto"),
        "phonemizer": "OpenUtau.Plugin.Builtin.JapanesePresampPhonemizer",
        "phonemizers": {"ja": "OpenUtau.Plugin.Builtin.JapanesePresampPhonemizer"},
        "langs": ["ja"], "kind": "UTAU",
        "extra": [],
        "aliases": r"重音テト|テト|teto|重音",
        "note": {"zh": "UTAU 日文 · 个人收益可（企业商用需许可）· 非AI快档",
                 "zh-tw": "UTAU 日文 · 個人收益可（企業商用需許可）· 非AI快檔",
                 "ja": "UTAU 日本語 · 個人の収益可（企業商用は要許可）· 非AI高速",
                 "en": "UTAU Japanese · personal revenue OK (company use needs permission) · non-AI fast"},
    },
    "tsukuyomi": {
        "name": "つくよみちゃん UTAU", "commercial": True,
        "credit": "つくよみちゃんUTAU音源",
        "singer": os.path.join(ENGINE_DIR, "singers", "tsukuyomi"),
        "phonemizer": "OpenUtau.Plugin.Builtin.JapaneseVCVPhonemizer",
        "phonemizers": {"ja": "OpenUtau.Plugin.Builtin.JapaneseVCVPhonemizer"},
        "langs": ["ja"], "kind": "UTAU",
        "extra": [],
        "aliases": r"つくよみちゃん|つくよみ|tsukuyomi|筑读|筑讀",
        "note": {"zh": "UTAU 日文 · 可商用须署名 · 非AI快档",
                 "zh-tw": "UTAU 日文 · 可商用須署名 · 非AI快檔",
                 "ja": "UTAU 日本語 · 商用可・クレジット要 · 非AI高速",
                 "en": "UTAU Japanese · commercial, credit required · non-AI fast"},
    },
    # 少女音候选 (2026-12-27 主人定保留备用): Awata Weak/Hoshino
    # Hanami 均 DiffSinger 可商用、授权不要求标 AI (本身是 AI,
    # 平台口径另算); 2026-12-27 主人定默认回绮萱、Awata 保留候选。Awata 中文词典上游整音节与
    # 主模型拆分音素对不上, 本地副本 dsdict(-zh).yaml 已改拆分
    # (601 拼音条目声母+韵母, 见 core/music.md), 中/日/英可唱。
    "awata": {
        "name": "Awata Weak", "commercial": True,
        "credit": "音源：Awata Weak (DiffSinger)",
        "singer": os.path.join(ENGINE_DIR, "singers", "awata-weak"),
        "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
        "phonemizers": {
            "zh": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
            "ja": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer",
            "en": "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer",
        },
        "langs": ["zh", "ja", "en"], "kind": "DiffSinger",
        "extra": ["--load-pitch", "untuned", "--steps", "20",
                  "--steps-variance", "40", "--steps-pitch", "10",
                  "--seed", "1"],
        "aliases": r"awata\s*weak|awata|アワタ",
        "rest_lyric": "SP",
        "note": {"zh": "DiffSinger 中/日/英 · 可商用免许可，授权不要求标AI",
                 "zh-tw": "DiffSinger 中/日/英 · 可商用免許可，授權不要求標AI",
                 "ja": "DiffSinger 中/日/英 · 商用可・許可不要、AI表記要求なし",
                 "en": "DiffSinger zh/ja/en · commercial, no permission or AI label required by license"},
    },
    "hanami": {
        "name": "Hoshino Hanami", "commercial": True,
        "credit": "Vocal: Hoshino Hanami (DiffSinger) / Lotte V",
        "singer": os.path.join(ENGINE_DIR, "singers", "hanami"),
        "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
        "phonemizers": {
            "zh": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
            "ja": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer",
            "en": "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer",
        },
        "langs": ["zh", "ja", "en"], "kind": "DiffSinger",
        "extra": ["--load-pitch", "untuned", "--steps", "20",
                  "--steps-variance", "40", "--steps-pitch", "10",
                  "--seed", "1"],
        "aliases": r"hoshino\s*hanami|hanami|星野はなみ|はなみ",
        "rest_lyric": "SP",
        "note": {"zh": "DiffSinger 中/日/英 · 可商用须署名，授权不要求标AI",
                 "zh-tw": "DiffSinger 中/日/英 · 可商用須署名，授權不要求標AI",
                 "ja": "DiffSinger 中/日/英 · 商用可・クレジット要、AI表記要求なし",
                 "en": "DiffSinger zh/ja/en · commercial, credit required, no AI label required by license"},
    },
    # 笔音クミ Hitsune Kumi (2026-12-27 主人定保留候选): DiffSinger
    # 少女音多语含普通话, 官方规约商用免许可、未要求署名/标 AI
    # (本身是 AI, 平台口径另算)。声库结构 singers/kumi/Hitsune_Kumi
    # + 同级 0_CORE(dsconfig 相对路径 ../0_CORE), 中文词典本地副本
    # 已补 an/en 独立条目(zh/a+zh/N、zh/e+zh/N)。
    "kumi": {
        "name": "笔音クミ", "commercial": True,
        "credit": "音源：笔音クミ Hitsune Kumi (DiffSinger)",
        "singer": os.path.join(ENGINE_DIR, "singers", "kumi", "Hitsune_Kumi"),
        "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
        "phonemizers": {
            "zh": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
            "ja": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer",
            "en": "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer",
        },
        "langs": ["zh", "ja", "en"], "kind": "DiffSinger",
        "extra": ["--load-pitch", "untuned", "--steps", "20",
                  "--steps-variance", "40", "--steps-pitch", "10",
                  "--seed", "1"],
        "aliases": r"笔音クミ|筆音クミ|クミ|hitsune\s*kumi|kumi",
        "rest_lyric": "SP",
        "note": {"zh": "DiffSinger 中/日/英 · 可商用免许可，授权不要求标AI",
                 "zh-tw": "DiffSinger 中/日/英 · 可商用免許可，授權不要求標AI",
                 "ja": "DiffSinger 中/日/英 · 商用可・許可不要、AI表記要求なし",
                 "en": "DiffSinger zh/ja/en · commercial, no permission or AI label required by license"},
    },
}
DEFAULT_VOICE = "qixuan"  # 出厂默认(2026-12-27 主人定回绮萱, 少女音中文稳; Awata/笔音クミ/CHiAKi稚嫩保留候选); 主人可在专属 /音源设置 改
FALLBACK_VOICE = "chiaki"  # 出厂默认回退(可商用); 主人可在专属 /音源设置 改
SING_CONFIG_PATH = os.environ.get("SING_CONFIG_PATH") or os.path.join(
    DATA, "sing_config.json")


def sing_config():
    cfg = {}
    try:
        with open(SING_CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f) or {}
    except Exception:
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    if os.environ.get("SING_DEFAULT_VOICE"):
        cfg["default_voice"] = os.environ["SING_DEFAULT_VOICE"]
    if os.environ.get("SING_FALLBACK_VOICE"):
        cfg["fallback_voice"] = os.environ["SING_FALLBACK_VOICE"]
    return cfg


def save_sing_config(cfg):
    os.makedirs(os.path.dirname(SING_CONFIG_PATH), exist_ok=True)
    tmp = f"{SING_CONFIG_PATH}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, SING_CONFIG_PATH)
    os.chmod(SING_CONFIG_PATH, 0o600)


def normalize_voice(value):
    """音源 key/显示名/别名 -> key; 认不出返回 None。"""
    want = str(value or "").strip().lower()
    if want in VOICES:
        return want
    for key, v in VOICES.items():
        if want == v["name"].lower() or re.fullmatch(v["aliases"], want, re.I):
            return key
    return None


def default_voice():
    """当前默认音源: 配置 default_voice 优先, 无效/没设用出厂绮萱。
    默认允许设非商用(主人拍板); 那样没点名唱的歌索取音频/工程会走回退。"""
    return normalize_voice(sing_config().get("default_voice")) or DEFAULT_VOICE


def commercial_voices():
    return [k for k, v in VOICES.items() if v.get("commercial")]


def resolve_fallback_voice(requested=None):
    """回退音源解析: requested(索取时挑的) > 配置 > 出厂默认。
    返回 (voice_key, invalid) invalid=填的那个不可用被纠正了。
    校验可商用, 不合格改用第一个可商用音源(确定性, 不随机)。"""
    cfg = sing_config()
    raw = requested if requested is not None else cfg.get("fallback_voice")
    if raw is None or str(raw).strip() == "":
        return FALLBACK_VOICE, False
    want = normalize_voice(raw)
    if want and VOICES[want].get("commercial"):
        return want, False
    pool = commercial_voices()
    return (pool[0] if pool else FALLBACK_VOICE), True


def fallback_pick_seconds():
    try:
        n = int(os.environ.get("SING_FALLBACK_PICK_SECONDS")
                or sing_config().get("fallback_pick_seconds", 30))
    except Exception:
        n = 30
    return max(10, min(300, n))


def voice_settings():
    """专属 /音源设置 展示与校验共用口径。"""
    cfg = sing_config()
    default = default_voice()
    fallback, fallback_invalid = resolve_fallback_voice()
    return {
        "default_voice": default,
        "default_name": VOICES[default]["name"],
        "default_commercial": bool(VOICES[default].get("commercial")),
        "fallback_voice": fallback,
        "fallback_name": VOICES[fallback]["name"],
        "fallback_configured": cfg.get("fallback_voice"),
        "fallback_invalid": fallback_invalid,
        "fallback_pick_seconds": fallback_pick_seconds(),
        "voices": [{"key": k, "name": v["name"],
                    "commercial": bool(v.get("commercial"))}
                   for k, v in VOICES.items()],
        "commercial_voices": commercial_voices(),
    }


def update_voice_settings(default=None, fallback=None):
    """主人改默认/回退音源。默认可非商用; 回退必须可商用, 不合格拒绝不落盘。"""
    cfg = sing_config()
    # 环境变量覆盖只供测试/部署, 落盘时不把覆盖值写回真实配置
    for env_key, cfg_key in (("SING_DEFAULT_VOICE", "default_voice"),
                             ("SING_FALLBACK_VOICE", "fallback_voice")):
        if os.environ.get(env_key):
            cfg.pop(cfg_key, None)
    if default is not None:
        key = normalize_voice(default)
        if not key:
            return {"ok": False, "error": "没认出这个默认音源。"}
        cfg["default_voice"] = key
    if fallback is not None:
        key = normalize_voice(fallback)
        if not key:
            return {"ok": False, "error": "没认出这个回退音源。"}
        if not VOICES[key].get("commercial"):
            return {"ok": False,
                    "error": f"{VOICES[key]['name']} 是非商用音源，不能当回退音源。"}
        cfg["fallback_voice"] = key
    cfg.setdefault("default_voice", default_voice())
    cfg.setdefault("fallback_voice", resolve_fallback_voice()[0])
    cfg["fallback_pick_seconds"] = fallback_pick_seconds()
    save_sing_config(cfg)
    return {"ok": True, "settings": voice_settings()}


def parse_voice(arg):
    """从参数里摘音源名, 返回 (voice_key, 剩余参数)。没点名走当前默认音源。"""
    arg = arg or ""
    # 浅律已移除(非商用): 点名浅律直接用当前默认音源, 不报错
    m_old = re.search(r"(?:用|换)?\s*(?:浅律|淺律|asaritsu)\s*(?:音源|唱|版)?", arg, re.I)
    if m_old:
        rest = (arg[:m_old.start()] + " " + arg[m_old.end():]).strip(" ，,、")
        return default_voice(), re.sub(r"\s+", " ", rest)
    for key, v in VOICES.items():
        m = re.search(r"(?:用|换)?\s*(?:" + v["aliases"] + r")\s*(?:音源|唱|版)?",
                      arg, re.I)
        if m:
            rest = (arg[:m.start()] + " " + arg[m.end():]).strip(" ，,、")
            return key, re.sub(r"\s+", " ", rest)
    return default_voice(), arg


# ---------------- 风格模板 ----------------
# scale: 一个八度内的音阶(MIDI, 首音为该调主音附近); base: 乐句基准下标;
# contours: 乐句走向(相对 base 的音阶步偏移); rhythms: 节奏型(时值循环);
# lift: 后半段(副歌)整体抬升的音阶步; rest: 句间休止时值;
# end_dur: 句尾拖腔时值; chords 仅可选伴奏用。
STYLES = {
    "guofeng": {  # 中国风小调: D 羽调式五声, 中速, 句尾拖腔
        "name": "中国风小调", "aliases": r"中国风小调|中國風小調|中国风|中國風|国风|國風|小调|小調|民谣|民謠",
        "bpm": 96, "scale": [62, 64, 67, 69, 72], "base": 0, "lift": 1,
        "rest": "1/4", "end_dur": "3/4",
        "contours": [[0, 1, 2, 1, 0, -1, 0], [2, 1, 0, 1, 2, 3, 2],
                     [0, 0, 1, 2, 1, 0, -1], [3, 2, 1, 2, 1, 0, 0],
                     [-1, 0, 1, 0, 1, 2, 1], [1, 2, 3, 2, 1, 0, 1],
                     [0, 1, 0, -1, 0, 1, 2], [2, 3, 2, 1, 0, 1, 0]],
        "rhythms": [["1/4", "1/4", "1/2", "1/4", "1/4"],
                    ["3/8", "1/8", "1/4", "1/4", "1/2"],
                    ["1/4", "1/8", "1/8", "1/4", "1/4"],
                    ["1/2", "1/4", "1/8", "1/8", "1/4"],
                    ["3/8", "1/8", "3/8", "1/8", "1/4"]],
        "chords": [(50, [62, 65, 69]), (46, [58, 62, 65]),
                   (53, [53, 57, 60]), (48, [60, 64, 67])],
        "acc": "arpeggio",
        "auto": r"故乡|故鄉|江湖|月亮|月光|江南|小巷|茶|酒|风|風|雨|雪|花|梦|夢|乡|鄉|桥|橋|船|灯|燈",
    },
    "erge": {  # 欢快儿歌: C 大调, 快, 跳跃八分音符
        "name": "欢快儿歌", "aliases": r"欢快儿歌|歡快兒歌|儿歌|兒歌|童谣|童謠|可爱版|可愛版|欢快|歡快",
        "bpm": 146, "scale": [60, 62, 64, 65, 67, 69, 71], "base": 2, "lift": 1,
        "rest": "1/8", "end_dur": "1/2",
        "contours": [[0, 2, 4, 2, 0, 2, 0], [4, 2, 0, 2, 4, 4, 2],
                     [0, 0, 2, 2, 4, 2, 0], [2, 4, 5, 4, 2, 0, 2],
                     [0, 2, 1, 2, 0, -1, 0], [4, 4, 2, 0, 2, 4, 2],
                     [0, 4, 2, 4, 0, 2, 0], [2, 2, 4, 5, 4, 2, 0]],
        "rhythms": [["1/8", "1/8", "1/4", "1/8", "1/8", "1/4"],
                    ["1/4", "1/8", "1/8", "1/4", "1/4"],
                    ["1/8", "1/8", "1/8", "1/8", "1/4", "1/4"],
                    ["1/4", "1/4", "1/8", "1/8", "1/8", "1/8"],
                    ["3/8", "1/8", "1/4", "1/8", "1/8"]],
        "chords": [(48, [60, 64, 67]), (43, [55, 59, 62]),
                   (45, [57, 60, 64]), (41, [53, 57, 60])],
        "acc": "oompah",
        "auto": r"生日|快乐|快樂|开心|開心|笑|喵|萌|可爱|可愛|糖|蛋糕|游戏|遊戲|蹦|跳|啦啦",
    },
    "shuqing": {  # 抒情慢歌: F 大调, 慢, 长音多
        "name": "抒情慢歌", "aliases": r"抒情慢歌|抒情|慢歌|情歌|ballad|バラード",
        "bpm": 86, "scale": [65, 67, 69, 70, 72, 74, 76], "base": 0, "lift": 1,
        "rest": "1/4", "end_dur": "1/1",
        "contours": [[0, 1, 2, 3, 2, 1, 0], [2, 3, 4, 3, 2, 1, 2],
                     [0, -1, 0, 1, 2, 1, 0], [4, 3, 2, 1, 2, 3, 2],
                     [1, 2, 1, 0, -1, 0, 1], [0, 2, 3, 4, 3, 2, 1],
                     [3, 2, 1, 0, 1, 2, 3], [-1, 1, 2, 3, 2, 1, 0]],
        "rhythms": [["1/2", "1/4", "1/4", "1/2"],
                    ["1/4", "1/4", "3/4", "1/4"],
                    ["3/8", "1/8", "1/2", "1/4", "1/4"],
                    ["3/4", "1/4", "1/2", "1/2"],
                    ["1/4", "1/2", "1/4", "3/4"]],
        "chords": [(41, [53, 57, 60]), (48, [60, 64, 67]),
                   (50, [62, 65, 69]), (46, [58, 62, 65])],
        "acc": "pad",
        "auto": r"爱|愛|想你|想念|思念|眼泪|眼淚|哭|心|温柔|溫柔|晚安|星星|月亮|陪|等你|喜欢|喜歡",
    },
    "rock": {  # 摇滚快歌: A 小调, 很快, 密集八分+重音跳跃
        "name": "摇滚快歌", "aliases": r"摇滚快歌|搖滾快歌|摇滚|搖滾|rock|ロック|燃|热血|熱血",
        "bpm": 168, "scale": [57, 60, 62, 64, 67, 69, 72], "base": 2, "lift": 2,
        "rest": "1/8", "end_dur": "1/2",
        "contours": [[0, 0, 3, 0, 2, 0, -1], [3, 2, 0, 2, 3, 4, 3],
                     [0, 3, 4, 3, 0, 2, 0], [4, 4, 3, 2, 0, 2, 3],
                     [-1, 0, 2, 0, 3, 2, 0], [0, 4, 3, 0, 4, 3, 2],
                     [2, 0, 2, 4, 2, 0, -1], [4, 3, 4, 2, 0, 0, 2]],
        "rhythms": [["1/8", "1/8", "1/8", "1/8", "1/4", "1/8", "1/8"],
                    ["1/4", "1/8", "1/8", "1/8", "1/8", "1/4"],
                    ["3/8", "1/8", "1/8", "1/8", "1/4"],
                    ["1/8", "1/8", "1/4", "1/8", "1/8", "1/8", "1/8"],
                    ["1/4", "1/4", "1/8", "1/8", "1/4"]],
        "chords": [(45, [57, 60, 64]), (41, [53, 57, 60]),
                   (48, [60, 64, 67]), (43, [55, 59, 62])],
        "acc": "driving",
        "auto": r"怼|罵|骂|打|冲|衝|战斗|戰鬥|怒|火|雷|嘴硬|不服|来战|來戰",
    },
    "gufeng": {  # 古风: G 宫调式五声, 慢, 疏朗长句
        "name": "古风", "aliases": r"古风|古風|古装|古裝|仙侠|仙俠",
        "bpm": 92, "scale": [59, 62, 64, 67, 69], "base": 1, "lift": 1,
        "rest": "1/4", "end_dur": "1/1",
        "contours": [[0, 1, 2, 1, 0, -1, -2], [2, 3, 2, 1, 2, 1, 0],
                     [-1, 0, 1, 2, 3, 2, 1], [3, 2, 1, 0, 1, 2, 3],
                     [0, 2, 1, 0, -1, 0, 1], [1, 0, -1, 0, 1, 2, 1],
                     [2, 1, 0, -1, 0, 1, 2], [0, 3, 2, 1, 2, 3, 2]],
        "rhythms": [["1/2", "1/4", "1/4", "3/4"],
                    ["1/4", "3/8", "1/8", "1/2"],
                    ["3/4", "1/4", "1/2", "1/4"],
                    ["1/2", "1/2", "1/4", "3/4"],
                    ["1/4", "1/4", "3/4", "1/2"]],
        "chords": [(52, [64, 67, 71]), (48, [60, 64, 67]),
                   (55, [59, 62, 67]), (50, [62, 66, 69])],
        "acc": "arpeggio",
        "auto": r"江湖|剑|劍|侠|俠|仙|古|长安|長安|桃花|梅|兰|蘭|竹|菊|琴|箫|簫|笛|衣|袖|山水|云|雲",
    },
    "pop": {  # 流行副歌: D 大调, 中快, 后半段抬升(音域钳 C5 内)
        "name": "流行副歌", "aliases": r"流行副歌|流行|副歌|pop|ポップ|偶像|idol",
        "bpm": 134, "scale": [62, 64, 66, 67, 69, 71, 73], "base": 0, "lift": 1,
        "rest": "1/8", "end_dur": "3/4",
        "contours": [[0, 1, 2, 2, 3, 2, 1], [3, 2, 1, 2, 3, 4, 3],
                     [0, 2, 3, 2, 1, 2, 0], [2, 3, 4, 4, 3, 2, 3],
                     [1, 1, 2, 3, 2, 1, 0], [0, 3, 2, 3, 4, 3, 2],
                     [4, 3, 2, 3, 2, 1, 2], [2, 2, 3, 3, 4, 3, 2]],
        "rhythms": [["1/4", "1/8", "1/8", "1/4", "1/4"],
                    ["3/8", "1/8", "1/4", "1/8", "1/8", "1/4"],
                    ["1/8", "1/8", "1/4", "1/4", "1/2"],
                    ["1/4", "1/4", "1/8", "1/8", "1/4"],
                    ["3/8", "1/8", "3/8", "1/8", "1/4"]],
        "chords": [(43, [55, 59, 62]), (50, [62, 66, 69]),
                   (52, [64, 67, 71]), (45, [57, 61, 64])],
        "acc": "popbeat",
        "auto": r"青春|夏天|梦想|夢想|舞台|闪耀|閃耀|心跳|恋|戀|少女|偶像|唱歌|歌声|歌聲",
    },
    # 与编曲同名同义补齐 (2026-12-27 风格体系对齐 9 套)
    "electronic": {  # 电子: A 小调, 中快, 密集切分
        "name": "电子", "aliases": r"电子|電子|electronic|edm|エレクトロ|電音|电音",
        "bpm": 128, "scale": [57, 60, 62, 64, 67, 69, 72], "base": 2, "lift": 2,
        "rest": "1/8", "end_dur": "1/2",
        "contours": [[0, 0, 2, 0, 3, 2, 0], [3, 2, 0, 2, 3, 4, 3],
                     [0, 2, 3, 2, 0, 2, 0], [4, 3, 2, 3, 4, 3, 2]],
        "rhythms": [["1/8", "1/8", "1/4", "1/8", "1/8", "1/4"],
                    ["1/4", "1/8", "1/8", "1/4", "1/4"],
                    ["3/8", "1/8", "1/4", "1/8", "1/8"]],
        "chords": [(45, [57, 60, 64]), (41, [53, 57, 60]),
                   (48, [60, 64, 67]), (43, [55, 59, 62])],
        "acc": "popbeat",
        "auto": r"夜店|派对|派對|蹦迪|舞池|club|party|电音|電音",
    },
    "jazz": {  # 爵士: D 大调, 切分摇摆
        "name": "爵士", "aliases": r"爵士|jazz|ジャズ",
        "bpm": 112, "scale": [62, 64, 66, 67, 69, 71, 73], "base": 0, "lift": 1,
        "rest": "1/8", "end_dur": "3/4",
        "contours": [[0, 2, 1, 3, 2, 1, 0], [3, 2, 4, 3, 2, 1, 2],
                     [0, 1, 3, 2, 1, 0, -1], [2, 3, 2, 4, 3, 2, 1]],
        "rhythms": [["3/8", "1/8", "1/4", "3/8", "1/8"],
                    ["1/4", "3/8", "1/8", "1/2"],
                    ["3/8", "1/8", "3/8", "1/8", "1/4"]],
        "chords": [(50, [62, 66, 69, 73]), (43, [55, 59, 62, 66]),
                   (52, [64, 67, 71, 74]), (45, [57, 61, 64, 67])],
        "acc": "pad",
        "auto": r"咖啡|酒吧|慵懒|慵懶|爵士|cafe|coffee|カフェ",
    },
    "chiptune": {  # 8bit: C 大调, 快, 跳跃琶音感
        "name": "8bit", "aliases": r"8bit|8-bit|chiptune|芯片|晶片|像素|ピクセル",
        "bpm": 150, "scale": [60, 62, 64, 65, 67, 69, 71], "base": 1, "lift": 1,
        "rest": "1/8", "end_dur": "3/8",
        "contours": [[0, 2, 4, 2, 0, 2, 4], [4, 2, 0, 2, 4, 5, 4],
                     [0, 4, 2, 4, 0, 2, 0], [2, 4, 5, 4, 2, 0, 2]],
        "rhythms": [["1/8"] * 6, ["1/8", "1/8", "1/4", "1/8", "1/8", "1/4"],
                    ["1/4", "1/8", "1/8", "1/4", "1/4"]],
        "chords": [(48, [60, 64, 67]), (43, [55, 59, 62]),
                   (45, [57, 60, 64]), (41, [53, 57, 60])],
        "acc": "oompah",
        "auto": r"游戏|遊戲|像素|街机|街機|复古|復古|game|retro|ゲーム",
    },
}
STYLE_KEYS = list(STYLES)
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def midi_name(m):
    return f"{NOTE_NAMES[m % 12]}{m // 12 - 1}"


# 强题材/情绪词 -> 风格加权(自动选风格用, 与各风格 auto 弱词叠加)
AUTO_WEIGHTS = [
    (r"怼|骂|罵|嘴硬|战歌|戰歌|战斗|戰鬥|来战|來戰|不服|怒吼|冲锋|衝鋒", "rock", 4),
    (r"生日|蛋糕|吹蜡烛|吹蠟燭", "erge", 4),
    (r"江南|水乡|水鄉|烟雨|煙雨|乌篷|烏篷", "gufeng", 3),
    (r"江南|水乡|水鄉|烟雨|煙雨", "guofeng", 2),
    (r"雨夜|夜雨|思念|想念|离别|離別|眼泪|眼淚|孤独|孤獨|寂寞", "shuqing", 4),
    (r"夜店|派对|派對|蹦迪|舞池|club|party", "pop", 4),
    (r"江湖|剑客|劍客|侠客|俠客|长安|長安|桃花|琴箫|琴簫", "gufeng", 3),
    (r"故乡|故鄉|小巷|老街|茶馆|茶館|酒馆|酒館|民谣|民謠", "guofeng", 3),
    (r"青春|夏天|舞台|闪耀|閃耀|心跳|少女|偶像", "pop", 3),
    (r"可爱|可愛|萌|糖果|蹦蹦跳跳|啦啦啦", "erge", 3),
    (r"爱你|愛你|喜欢你|喜歡你|温柔|溫柔|晚安|陪你", "shuqing", 3),
    (r"热血|熱血|燃|雷电|雷電|火焰|飞翔|飛翔", "rock", 3),
]

def _aliases_longest_first(key):
    """风格别名按长度降序拼正则: 全称优先于简称。
    否则「欢快儿歌」只摘掉「欢快」剩「儿歌」, 后面的
    「歌词:…」不在开头就识别不到(2026-12-22 实测坑)。
    风格全名(name)本身也算别名, 四字以上全称容忍中间空格
    (「欢快 儿歌」「中国风 小调」)。"""
    st = STYLES[key]
    cands = [re.escape(st["name"])] + st["aliases"].split("|")
    expanded = []
    for c in cands:
        expanded.append(c)
        if len(c) >= 4 and re.fullmatch(r"[一-鿿぀-ヿ]+", c):
            expanded.append(r"\s*".join(c))
    # 按实际匹配字数降序(空格容忍变体不靠正则串长取胜)
    expanded.sort(key=lambda c: (len(c.replace(r"\s*", "")), len(c)),
                  reverse=True)
    return "|".join(expanded)


def parse_style(arg, hint=""):
    """从参数摘指定风格, 没有就按主题/歌词情绪自动选。
    返回 (style_key, 剩余参数)。"""
    arg = arg or ""
    # 按出现位置摘第一个风格(同位置取最长), 避免表序抢摘:
    # 「古风 慢一点抒情」风格是古风, 抒情留作修饰词调速。
    best = None
    for key in STYLE_KEYS:
        m = re.search(r"(?:用|换|来)?\s*(?:" + _aliases_longest_first(key) +
                      r")\s*(?:风格|風格|版|风|風)?", arg, re.I)
        if m and (best is None or m.start() < best[0].start()
                  or (m.start() == best[0].start()
                      and m.end() > best[0].end())):
            best = (m, key)
    if best:
        m, key = best
        rest = (arg[:m.start()] + " " + arg[m.end():]).strip(" ，,、")
        return key, re.sub(r"\s+", " ", rest)
    blob = f"{arg} {hint}"
    # 加权打分选风格(2026-12-22 按歌词适配扩充): 强题材词权重高,
    # 避免「雨夜江南」这类多线索被先命中的弱词带偏。
    scores = {k: len(re.findall(STYLES[k]["auto"], blob, re.I))
              for k in STYLE_KEYS}
    for pat, key, w in AUTO_WEIGHTS:
        if re.search(pat, blob, re.I):
            scores[key] += w
    best = max(STYLE_KEYS, key=lambda k: scores[k])
    if scores[best] > 0:
        return best, arg
    # 没情绪线索: 按主题哈希在常用三套里轮, 不同主题不同味
    pool = ["pop", "guofeng", "erge"]
    idx = int(hashlib.sha256(blob.encode()).hexdigest(), 16) % len(pool)
    return pool[idx], arg


_JA_PARTICLES = set("はがをにへとでもやか")
_JA_CLAUSE_ENDS = ("けれど", "けど", "から", "ので", "のに", "たら",
                   "れば", "ながら", "ても", "でも", "ます", "ました",
                   "です", "でした", "だった", "ない", "たい", "よう")


def _is_japanese_tokens(tokens):
    kana = sum(1 for t in tokens if re.search(r"[ぁ-んァ-ヶー]", t))
    return kana >= 2


def _ja_boundary_score(tokens, i, space_before):
    """在 tokens[:i]|tokens[i:] 处断句的自然度 (i 为断点下标)。
    助词/接续/句末后是文节・句节边界; 助词・ん・促音前断开
    会把词劈开, 重罚。空格是歌词作者给的断句线索, 最强。"""
    if i <= 0 or i >= len(tokens):
        return -999
    prev, nxt = tokens[i - 1], tokens[i]
    if prev == "R" or nxt == "R":
        return -50  # 促音前后不断 (いっ|しょ 劈词)
    if nxt in ("ん", "ン"):
        return -50  # ん 是前一拍的尾巴
    if nxt in _JA_PARTICLES or nxt == "の":
        # 但空格/助词/接续后のは・へ・と是下个词的头
        # (から はじまった/でも へいちゃら/も とどかない),
        # 不是助词打头, 不能罚
        tail0 = "".join(tokens[max(0, i - 4):i])
        if not (i in space_before or prev in _JA_PARTICLES
                or any(tail0.endswith(e) for e in _JA_CLAUSE_ENDS)
                or (nxt in ("は", "へ", "と") and i + 1 < len(tokens)
                    and tokens[i + 1] in ("が", "を", "に"))):
            return -50  # 助词黏前词, 不能让它打头
    if prev in ("お", "ご", "御"):
        return -30  # 接头词
    score = 0
    if i in space_before:
        score += 12
    tail = "".join(tokens[max(0, i - 4):i])
    if any(tail.endswith(e) for e in _JA_CLAUSE_ENDS):
        score += 7
        if tail.endswith("ない") and nxt in ("で", "と", "に"):
            score -= 12  # ないで/ないと 是接续, 不断
    elif prev in _JA_PARTICLES:
        score += 6
        # もと/でもへ 这类: 前一拍也是助词时, 这个は/へ/と多半
        # 是下个词的头 (とどかない/へいちゃら), 不是助词
        if i >= 2 and tokens[i - 2] in _JA_PARTICLES | {"の"}:
            score -= 9
        if prev in ("は", "へ", "と") and nxt in ("が", "を", "に"):
            score -= 9  # はがね 这类词内は, 不是助词
    elif prev in ("ね", "よ", "な", "だ", "て", "で", "し"):
        score += 4
    elif prev == "の":
        score -= 6  # の 后面跟名词, 断开劈开修饰关系
    if prev in ("ん", "ン"):
        score += 1
    # 常见词头打头处多半是新文节 (わたしたち/きみの/あした...)
    nxt_text = "".join(tokens[i:i + 3])
    if any(nxt_text.startswith(w) for w in
           ("わたし", "きみ", "ぼく", "あした", "きょう", "みんな",
            "こころ", "あさの", "よるに", "そらに", "ひかり")):
        score += 3
    # 字种转换: 平假名(助词/活用尾)后接汉字/片假名多为新文节
    if re.fullmatch(r"[ぁ-んー]+", prev) and re.match(r"[一-鿿ァ-ヶ]", nxt):
        score += 2
    return score


def _ja_segment(tokens, space_before):
    """日语长句切成 4-10 拍的乐句: DP 选断点, 目标句长 7 拍,
    断点自然度优先。短句 (<=9 拍) 原样一句, 不硬切。"""
    n = len(tokens)
    if n <= 9:
        return [tokens]
    # dp[i] = 前 i 个 token 的最优 (分数, 断点表)
    dp = {0: (0.0, [])}
    for i in range(1, n + 1):
        best = None
        for j in range(max(0, i - 11), i):
            if j not in dp:
                continue
            seg = i - j
            if seg < 4 and i != n:
                continue
            if seg < 3:
                continue
            # 每多切一段付成本: 不然空格/助词奖励会把每文节都切开,
            # 句尾拖腔+休止太密反而碎; 目标句长 7 拍
            score = dp[j][0] - 9 - 0.35 * (seg - 7) ** 2
            if i != n:
                # 正奖励封顶: 空格+助词叠满不该压过句长, 不然
                # 每文节都切; 负分 (劈词) 全额保留
                score += min(10, _ja_boundary_score(
                    tokens, i, space_before))
            if best is None or score > best[0]:
                best = (score, dp[j][1] + [i])
        if best:
            dp[i] = best
    if n not in dp:
        return [tokens]
    out, start = [], 0
    for end in dp[n][1]:
        out.append(tokens[start:end])
        start = end
    return [p for p in out if p]


def split_lyrics(lyrics):
    """歌词拆成乐句: 标点断句, 每句拆字(CJK/假名一字一音, 英文一词一音)。
    日语长句再按助词/接续/空格切成 4-10 拍乐句, 换气点落在
    文节边界而不是词中间 (2026-12-27 日语断句修复)。"""
    phrases = []
    for part in re.split(r"[，。！？、；：,.!?;:\n]+", lyrics or ""):
        # 保留空格位置: 日语歌词的空格多是作者标的文节/断句
        raw, space_before, pending_space = [], set(), False
        for m in re.finditer(r"[A-Za-z]+(?:'[A-Za-z]+)?|\s+|.", part):
            t = m.group(0)
            if t.isspace():
                pending_space = bool(raw)
                continue
            # 昵称/歌词里的装饰符号不占拍 (2026-12-27 带【】的昵称
            # 断句错位): 【】「」《》☆♡★() 等标点/符号/格式字符
            # (含昵称里的不可见隔离符) 一律不进乐句, 否则每个符号
            # 被当一个音符 token 占一拍、还可能 phoneme_errors 整首
            # 失败。展示歌词不动, 只影响演唱拆句。英文词 token
            # (含词内撇号) 与数字保留。
            if len(t) == 1 and unicodedata.category(t)[0] in "PSC":
                continue
            if pending_space:
                space_before.add(len(raw))
                pending_space = False
            raw.append(t)
        # 日语拗音/长音并入前一音符(きょ/にゃ/ー 不能单独成音);
        # 促音っ/ッ日语 phonemizer 不认, 转休止保节奏 (占一拍)。
        merged, merged_space = [], set()
        for idx, t in enumerate(raw):
            if t in ("っ", "ッ"):
                if idx in space_before:
                    merged_space.add(len(merged))
                merged.append("R")
            elif merged and merged[-1] != "R" and re.fullmatch(
                    r"[ゃゅょぁぃぅぇぉャュョァィゥェォー]", t):
                merged[-1] += t
            else:
                if idx in space_before:
                    merged_space.add(len(merged))
                merged.append(t)
        if not merged:
            continue
        if _is_japanese_tokens(merged):
            phrases.extend(_ja_segment(merged, merged_space))
        else:
            phrases.append(merged)
    return phrases


def _scale_note(scale, idx):
    n = len(scale)
    return scale[idx % n] + 12 * (idx // n)


# 每风格的变化性格: leap=跳进概率, repeat=同音/回旋概率,
# span=乐句音区跨度(音阶步), rest_in=长句句内换气概率。
VAR_PROFILES = {
    # arcs: 该风格偏好的弧线(权重抽选); register: 主歌音区漂移池;
    # ends: 句尾拖腔池; drag: 长句中段拖腔概率
    "guofeng": {"leap": 0.14, "repeat": 0.16, "span": 4, "rest_in": 0.45,
                "arcs": ["arch", "wave", "call_response", "climb", "fall"],
                "register": [-1, 0, 0, 1], "ends": ["3/4", "3/4", "1/2", "1/1"],
                "drag": 0.65},
    "erge":    {"leap": 0.30, "repeat": 0.22, "span": 5, "rest_in": 0.25,
                "arcs": ["zigzag", "leap_return", "arch", "wave", "plateau"],
                "register": [0, 0, 1, 1], "ends": ["3/8", "1/2", "1/2"],
                "drag": 0.20},
    "shuqing": {"leap": 0.10, "repeat": 0.12, "span": 4, "rest_in": 0.55,
                "arcs": ["arch", "climb", "call_response", "valley", "wave"],
                "register": [-1, 0, 0, 0], "ends": ["1/1", "1/1", "3/4"],
                "drag": 0.75},
    "rock":    {"leap": 0.34, "repeat": 0.30, "span": 5, "rest_in": 0.20,
                "arcs": ["zigzag", "leap_return", "plateau", "climb", "wave"],
                "register": [0, 1, 1, 2], "ends": ["3/8", "1/2", "1/2"],
                "drag": 0.15},
    "gufeng":  {"leap": 0.12, "repeat": 0.10, "span": 4, "rest_in": 0.60,
                "arcs": ["fall", "arch", "wave", "call_response", "valley"],
                "register": [-1, -1, 0, 0], "ends": ["1/1", "1/1", "3/4"],
                "drag": 0.80},
    "pop":     {"leap": 0.30, "repeat": 0.10, "span": 5, "rest_in": 0.35,
                "arcs": ["climb", "arch", "plateau", "wave", "call_response"],
                "register": [0, 0, 1, 1], "ends": ["1/2", "3/4", "1/2"],
                "drag": 0.35},
    "electronic": {"leap": 0.32, "repeat": 0.28, "span": 5, "rest_in": 0.20,
                "arcs": ["zigzag", "plateau", "climb", "wave"],
                "register": [0, 0, 1, 1], "ends": ["1/2", "1/2", "3/4"],
                "drag": 0.20},
    "jazz":    {"leap": 0.22, "repeat": 0.10, "span": 5, "rest_in": 0.40,
                "arcs": ["wave", "call_response", "arch", "valley"],
                "register": [-1, 0, 0, 1], "ends": ["3/4", "1/2", "1/1"],
                "drag": 0.55},
    "chiptune": {"leap": 0.34, "repeat": 0.20, "span": 5, "rest_in": 0.15,
                "arcs": ["zigzag", "leap_return", "plateau", "climb"],
                "register": [0, 1, 1, 2], "ends": ["3/8", "1/2"],
                "drag": 0.15},
}
ARC_TYPES = ["climb", "fall", "arch", "valley", "wave", "zigzag",
             "leap_return", "plateau", "call_response"]


def _arc_offset(arc, t, span):
    """t=0..1 的乐句弧线偏移(音阶步), 与风格走向曲线叠加。"""
    if arc == "climb":
        return (t - 0.35) * span * 0.55
    if arc == "fall":
        return (0.65 - t) * span * 0.55
    if arc == "arch":
        return math.sin(math.pi * t) * span * 0.5 - span * 0.12
    if arc == "valley":
        return -math.sin(math.pi * t) * span * 0.45 + span * 0.15
    if arc == "wave":
        return math.sin(2 * math.pi * t) * span * 0.32
    if arc == "zigzag":
        return (span * 0.28 if int(t * 6) % 2 else -span * 0.18)
    if arc == "leap_return":
        return span * 0.55 if 0.3 <= t <= 0.55 else 0.0
    if arc == "plateau":
        return span * 0.3 if t >= 0.35 else -span * 0.1
    # call_response: 前半问句上扬, 后半答句回落
    return (t * span * 0.6 if t < 0.5 else (1 - t) * span * 0.6
            - span * 0.1)


def _vary_rhythm(rhythm, rng):
    """节奏型变体: 轮转起拍 + 附点化/长短互换/切分, 总量大致守恒。"""
    vals = [Fraction(r) for r in rhythm]
    if len(vals) > 2 and rng.random() < 0.7:  # 轮转: 不同起拍感
        k = rng.randrange(len(vals))
        vals = vals[k:] + vals[:k]
    for _ in range(rng.choice([0, 1, 1, 2])):
        if len(vals) < 2:
            break
        i = rng.randrange(len(vals) - 1)
        kind = rng.choice(["dot", "swap", "stretch"])
        if kind == "dot" and vals[i] >= Fraction(1, 8) \
                and vals[i + 1] >= Fraction(1, 8):
            # 附点化: 前音拉长 1.5 倍, 后音缩到一半(切分感)
            total = vals[i] + vals[i + 1]
            vals[i] = total * Fraction(3, 4)
            vals[i + 1] = total * Fraction(1, 4)
        elif kind == "swap":
            vals[i], vals[i + 1] = vals[i + 1], vals[i]
        elif kind == "stretch" and vals[i + 1] > Fraction(1, 8):
            vals[i] += Fraction(1, 8)
            vals[i + 1] -= Fraction(1, 8)
    vals = [max(Fraction(1, 16),
                min(Fraction(1, 1),
                    Fraction(round(v * 16), 16))) for v in vals]
    return [f"{v.numerator}/{v.denominator}" for v in vals]


def _phrase_offsets(tokens, contour, arc, var, rng):
    """生成一句的音高偏移序列: 走向曲线+弧线为引力中心, 实际音高
    以级进为主、种子驱动跳进/回旋/同音重复, 不逐字套曲线。"""
    n = len(tokens)
    offsets, prev = [], None
    for i in range(n):
        t = i / max(1, n - 1) if n > 1 else 0.0
        pos = t * (len(contour) - 1)
        lo = int(math.floor(pos))
        hi = min(len(contour) - 1, lo + 1)
        target = contour[lo] + (contour[hi] - contour[lo]) * (pos - lo)
        target += _arc_offset(arc, t, var["span"]) * 0.7
        if prev is None:
            off = round(target) + rng.choice([-1, 0, 0, 1])
        else:
            r = rng.random()
            if r < var["repeat"] and i < n - 1:
                # 回旋/同音: 回到前前音或原地重复, 制造记忆点
                off = offsets[-2] if (len(offsets) >= 2
                                      and rng.random() < 0.6) else prev
            elif r < var["repeat"] + var["leap"] and i < n - 1:
                # 跳进: 朝目标方向或反向跳 2-3 个音阶步
                direction = 1 if target >= prev else -1
                if rng.random() < 0.3:
                    direction = -direction
                off = prev + direction * rng.choice([2, 2, 3])
            else:
                # 级进靠拢目标, 偶尔停留/反向一格
                step = max(-1, min(1, round(target) - prev))
                if step == 0 and rng.random() < 0.35:
                    step = rng.choice([-1, 1])
                off = prev + step
        # 音区钳制: 相对 base 不出 -3..+span+2, 防唱飞
        off = max(-3, min(var["span"] + 2, off))
        offsets.append(off)
        prev = off
    return offsets


def _melody_reference(profile=None):
    """合格 MIDI 缓存的旋律聚合特征 (arrange 参考 profile 的
    melody 段); 无缓存/样本不足返回 None, 现编走原模板。
    只借参数 (跳进/同音/音区/换气/切分/重复变奏), 不借音符。"""
    if profile is not None:
        return profile.get("melody") if isinstance(profile, dict) else profile
    try:
        import arrange as _arr
        prof = _arr.load_reference_profile()
    except Exception:
        return None
    return (prof or {}).get("melody")


def _apply_melody_reference(var, mel):
    """风格性格向参考特征靠拢一半 (钳制防唱飞/防失风格)。"""
    if not mel:
        return var
    var = dict(var)
    def blend(cur, target, lo, hi):
        return max(lo, min(hi, cur + (target - cur) * 0.5))
    var["leap"] = blend(var["leap"], mel.get("leap_ratio", 0.15) * 1.6,
                        0.05, 0.45)
    var["repeat"] = blend(
        var["repeat"],
        mel.get("repeat_note_ratio", 0.1)
        + mel.get("phrase_repeat_ratio", 0) * 0.3, 0.05, 0.35)
    var["span"] = int(round(blend(
        var["span"], mel.get("range_semitones", 16) / 4, 3, 5)))
    var["rest_in"] = blend(
        var["rest_in"],
        (min(mel.get("phrase_notes_median", 8), 14) - 6) / 12, 0.1, 0.7)
    return var


def _compose_once(phrases, st, rng, lift_from=None, style_key="pop",
                  mel_ref=None):
    """一遍乐句 -> notes。lift_from 之后的乐句整体抬升(副歌感),
    抬升幅度逐句种子变化; 每句组合弧线/节奏变体/音区/休止/拖腔。"""
    var = _apply_melody_reference(
        VAR_PROFILES.get(style_key, VAR_PROFILES["pop"]), mel_ref)
    # 日语现编: 乐句已按文节切好, 句内不再随机换气/拖腔;
    # 假名按拍 (モーラ) 等时八分, 不套中文节奏型 (2026-12-27)
    ja = any(_is_japanese_tokens(t) for t in phrases)
    notes = []
    # 本遍的弧线排布先抽好: 相邻句尽量不同弧线, 段落有起伏
    arcs, last_arc = [], None
    for _ in phrases:
        # 弧线按风格偏好加权(偏好弧线权重3, 其余1), 相邻不重复
        pool = [a for a in ARC_TYPES if a != last_arc]
        weights = [3 if a in var.get("arcs", []) else 1 for a in pool]
        last_arc = rng.choices(pool, weights=weights)[0]
        arcs.append(last_arc)
    prev_contour = None
    for pi, tokens in enumerate(phrases):
        contour = st["contours"][rng.randrange(len(st["contours"]))]
        # 重复变奏结构参考: 参考里乐句重复/变奏多时, 本句沿用
        # 上句走向曲线再变奏 (弧线/节奏/种子音仍不同, 不复制音符)
        if mel_ref and prev_contour is not None and rng.random() < min(
                0.45, (mel_ref.get("phrase_repeat_ratio", 0)
                       + mel_ref.get("phrase_variation_ratio", 0)) * 0.6):
            contour = prev_contour
        prev_contour = contour
        rhythm = _vary_rhythm(
            st["rhythms"][rng.randrange(len(st["rhythms"]))], rng)
        if mel_ref and rng.random() < mel_ref.get("offbeat_ratio", 0):
            rhythm = _vary_rhythm(rhythm, rng)  # 切分感再变一层
        # 音区: 主歌句间 -1/0/+1 漂移; 副歌抬升幅度 lift-1..lift+1 变化
        register = rng.choice(var.get("register", [-1, 0, 0, 1]))
        if lift_from is not None and pi >= lift_from:
            lift = max(0, st["lift"] + rng.choice([-1, 0, 0, 1]))
        else:
            lift = 0
        last_phrase = pi == len(phrases) - 1
        offsets = _phrase_offsets(tokens, contour, arcs[pi], var, rng)
        # 拖腔位置: 不只句尾, 长句中段也随机一处拉长
        # 长短句适配(2026-12-22): 长句多处换气+中段拖腔,
        # 短句(<=3字)句尾拖腔拉长、节奏放慢, 不赶拍。
        drag_at = None
        breaths = set()
        if ja:
            # 断句已在 split_lyrics 对齐文节, 句内不插随机休止
            rhythm = ["1/8"] * len(tokens)
            end_dur = (rng.choice(["1/2", "3/4"]) if last_phrase
                       else rng.choice(["3/8", "1/2", "1/2"]))
        else:
            if len(tokens) >= 6 and rng.random() < var.get("drag", 0.65):
                drag_at = rng.randrange(2, len(tokens) - 2)
            if len(tokens) >= 12:
                # 超长句: 两处换气, 大致三等分
                third = len(tokens) // 3
                breaths = {third + rng.choice([-1, 0, 1]),
                           2 * third + rng.choice([-1, 0, 1])}
            elif len(tokens) >= 8 and rng.random() < var["rest_in"]:
                breaths = {rng.randrange(3, len(tokens) - 3)}
            if len(tokens) <= 3:
                end_dur = rng.choice(["1/1", "1/1", "3/4"])
                rhythm = [rng.choice(["1/2", "3/4", "1/2"])] * len(tokens)
            else:
                end_dur = rng.choice(var.get("ends", [st["end_dur"]]))
        for i, tok in enumerate(tokens):
            if ja and tok in ("ん", "ン") and i > 0:
                offsets[i] = offsets[i - 1]  # ん 同音延续, 不跳音
            off = max(-3, min(var["span"] - lift,
                              offsets[i] + register))
            if i == len(tokens) - 1:
                # 句尾落点: 中间句半终止(属音附近), 末句回主音
                off = ((-st["base"] - lift) if last_phrase
                       else rng.choice([1, 2, 2, 3]) - lift)
                dur = end_dur
            else:
                dur = rhythm[i % len(rhythm)]
                if ja and tok.endswith("ー"):
                    dur = "1/4"  # 长音占两拍
                if i == drag_at:  # 中段拖腔: 时值拉长 1.5-2 倍
                    f = Fraction(dur) * rng.choice(
                        [Fraction(3, 2), Fraction(2, 1)])
                    f = min(Fraction(1, 1), Fraction(round(f * 16), 16))
                    dur = f"{f.numerator}/{f.denominator}"
            idx = st["base"] + lift + off
            _midi = _scale_note(st["scale"], idx)
            # 现编音域硬钳 F3..C5: 童声声库高音区易尖/像跑调,
            # 超界折八度保音级与调性 (翻唱原旋律不走这里)
            while _midi > 72:
                _midi -= 12
            while _midi < 53:
                _midi += 12
            notes.append([tok, midi_name(_midi), dur])
            if i in breaths:
                notes.append(["R", notes[-1][1],
                              rng.choice([st["rest"], "1/8", "1/4"])])
        if not last_phrase:
            rest = ("1/8" if ja else
                    rng.choice([st["rest"], st["rest"], "1/8", "1/4", "3/8"]))
            notes.append(["R", notes[-1][1], rest])  # 句间休止/换气
    return notes


def compose(lyrics, style_key=None, reference=True,
            reference_profile=None):
    """歌词 -> (notes, style_key, bpm)。同词同风格可复现。
    短歌词自动主歌+副歌复唱变奏, 保证一段完整结构约20-40秒;
    长歌词照唱不截断。"""
    if style_key not in STYLES:
        style_key, _ = parse_style("", hint=lyrics or "")
    st = STYLES[style_key]
    phrases = split_lyrics(lyrics)
    if not phrases:
        phrases = [["啦", "啦", "啦", "啦"], ["啦", "啦", "啦", "啦"]]
    seed = int(hashlib.sha256(
        f"{style_key}|{lyrics}".encode()).hexdigest(), 16)
    rng = random.Random(seed)
    # 段落结构: 乐句后半段抬升当副歌; 只有一两句时复唱一遍当副歌
    mel_ref = (_melody_reference(reference_profile)
               if reference else None)
    notes = _compose_once(phrases, st, rng,
                          lift_from=max(1, len(phrases) // 2)
                          if len(phrases) >= 4 else None,
                          style_key=style_key, mel_ref=mel_ref)
    # 时长不够一段完整结构就复唱变奏(最多3遍), 长歌不重复
    passes = 1
    while notes_duration(notes, st["bpm"]) < 20 and passes < 6:
        notes.append(["R", notes[-1][1], "1/4"])
        notes += _compose_once(phrases, st, rng, lift_from=0,
                               style_key=style_key, mel_ref=mel_ref)
        passes += 1
    return notes, style_key, st["bpm"]


def dur_beats(dur):
    try:
        return float(Fraction(str(dur))) * 4
    except Exception:
        return 1.0


def notes_duration(notes, bpm=BPM):
    return sum(dur_beats(d) for _, _, d in notes) * 60.0 / bpm


# ---------------- MIDI ----------------
def write_midi(notes, path, bpm=BPM):
    """Format-0 MIDI, 480 ticks/四分, 歌词作 lyric meta。VOCALOID 可导入。
    R/- 为休止, 只推进时间不发音。"""
    def vlq(n):
        out = [n & 0x7f]
        n >>= 7
        while n:
            out.append(0x80 | (n & 0x7f))
            n >>= 7
        return bytes(reversed(out))

    name2midi = {midi_name(m): m for m in range(24, 97)}
    events = b""
    tempo = int(60_000_000 / bpm)
    events += vlq(0) + b"\xff\x51\x03" + tempo.to_bytes(3, "big")
    pending = 0  # 休止累积的 delta
    for lyric, pitch, dur in notes:
        ticks = int(round(dur_beats(dur) * 480))
        if lyric in ("R", "-", "+"):
            pending += ticks
            continue
        m = name2midi.get(pitch, 64)
        lb = lyric.encode("utf-8")
        events += vlq(pending) + b"\xff\x05" + vlq(len(lb)) + lb
        events += vlq(0) + bytes([0x90, m, 96])
        events += vlq(ticks) + bytes([0x80, m, 0])
        pending = 0
    events += vlq(pending) + b"\xff\x2f\x00"
    data = (b"MThd" + struct.pack(">IHHH", 6, 0, 1, 480) +
            b"MTrk" + struct.pack(">I", len(events)) + events)
    with open(path, "wb") as f:
        f.write(data)
    os.chmod(path, 0o600)


# ---------------- 可选伴奏(默认关, 项目口径: 纯干声) ----------------
def synth_accompaniment(duration, path, bpm=BPM, style_key="pop", sr=44100):
    """按风格和弦进行+节奏型合成伴奏 wav。仅 job accompaniment=True 时用。"""
    st = STYLES.get(style_key) or STYLES["pop"]
    chords, pattern = st["chords"], st["acc"]
    beat = 60.0 / bpm
    bar = 4 * beat
    total = int(duration * sr)
    try:
        import numpy as np
        buf = np.zeros(total, dtype=np.float64)

        def tone(start, dur, midi, amp, decay=0.0):
            i0, i1 = int(start * sr), min(total, int((start + dur) * sr))
            if i1 <= i0:
                return
            t = np.arange(i1 - i0) / sr
            f = 440.0 * 2 ** ((midi - 69) / 12)
            env = np.minimum(1.0, t / 0.01)
            if decay:
                env = env * np.exp(-t * decay)
            else:
                env = env * np.maximum(0.0, 1.0 - t / max(dur, 0.01) * 0.5)
            buf[i0:i1] += amp * (np.sin(2 * np.pi * f * t) +
                                 0.3 * np.sin(4 * np.pi * f * t)) * env

        nbars = int(math.ceil(duration / bar))
        for b in range(nbars):
            root, chord = chords[b % len(chords)]
            t0 = b * bar
            if pattern == "pad":
                for m in chord:
                    tone(t0, bar, m, 0.04)
                tone(t0, bar, root, 0.09)
            elif pattern == "arpeggio":
                seq = chord + [chord[1], chord[2] + 12, chord[1]]
                for i in range(8):
                    tone(t0 + i * beat / 2, beat / 2,
                         seq[i % len(seq)], 0.055, decay=4)
                tone(t0, beat * 2, root, 0.09, decay=1.5)
                tone(t0 + beat * 2, beat * 2, root + 7, 0.07, decay=1.5)
            elif pattern == "oompah":
                for i in range(4):
                    if i % 2 == 0:
                        tone(t0 + i * beat, beat, root if i == 0 else root + 7,
                             0.11, decay=5)
                    else:
                        for m in chord:
                            tone(t0 + i * beat, beat / 2, m, 0.045, decay=6)
            elif pattern == "driving":
                for i in range(8):
                    tone(t0 + i * beat / 2, beat / 2, root, 0.1, decay=7)
                    if i % 2 == 1:
                        for m in chord:
                            tone(t0 + i * beat / 2, beat / 2, m, 0.04, decay=8)
            else:  # popbeat
                for i in range(8):
                    for m in chord:
                        tone(t0 + i * beat / 2, beat / 2, m, 0.032, decay=5)
                tone(t0, beat, root, 0.11, decay=4)
                tone(t0 + beat * 2.5, beat, root, 0.09, decay=4)
        frames = (np.clip(buf, -1, 1) * 32767).astype("<i2")
        raw = frames.tobytes()
    except ImportError:
        raw = bytes(2 * total)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(raw)
    os.chmod(path, 0o600)


# ---------------- 渲染+存档 ----------------
def _run(cmd, timeout=900):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"{os.path.basename(cmd[0])} 失败 rc={r.returncode}: "
                           f"{(r.stderr or r.stdout or '')[-300:]}")
    return r


def _engine_notes(notes, voice):
    """给引擎的乐谱音符: 个别音源休止符号不同(绮萱 SP, 其余 R)。"""
    rest = (voice or {}).get("rest_lyric")
    # 时值整拍"1"/整数统一成分数, OpenUtau 只认 "1/8" 形(2026-12-27)
    def _d(d):
        s = str(d)
        return s if "/" in s else s + "/1"
    def _lyr(t):
        t = str(t)
        if t in ("っ", "ッ"):
            return rest or "R"
        # 一音多假名(だん/とう/だい)日语 phonemizer 直接报
        # phoneme_errors 整首失败(2026-12-27 小号群千本樱):
        # 只留首假名+拗音/长音尾, 其余省读, 节奏音高不变。
        if len(t) > 1 and all("\u3040" <= c <= "\u30ff" for c in t):
            keep = t[0]
            for c in t[1:]:
                if c in "ゃゅょぁぃぅぇぉャュョァィゥェォー":
                    keep += c
                else:
                    break
            return keep
        return t
    out = []
    for n in notes:
        if n[0] in ("R", "っ", "ッ") and rest == "":
            out.append({"rest": _d(n[2])})  # 真休止音符(库无 R oto)
        elif rest and n[0] == "R":
            out.append([rest, n[1], _d(n[2])])
        else:
            out.append([_lyr(n[0]), n[1], _d(n[2])])
    return out


def export_mapped(notes, bpm, adir, src_lang, dst_lang, voice=None,
                  cli=None):
    """跨音源语种工程导出 (2026-12-22项目口径): 歌词逐音节映射到目标
    音源语种近音, 生成 song-<dst>.mid + score-<dst>.json, 引擎在位时
    再生成 song-<dst>.ustx (目标语种 phonemizer)。音节数对齐不变。
    返回 {dst: {midi, ustx?, coverage}}。"""
    import phoneme_map
    mapped = phoneme_map.map_notes(notes, src_lang, dst_lang)
    midi = os.path.join(adir, f"song-{dst_lang}.mid")
    write_midi(mapped, midi, bpm=bpm)
    phonemizers = {
        "zh": "OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer",
        "ja": "OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer",
        "en": "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer",
    }
    score = {"bpm": bpm,
             "singer": (voice or {}).get("singer", ""),
             "phonemizer": ((voice or {}).get("phonemizers") or {}).get(dst_lang)
             or phonemizers.get(dst_lang, phonemizers["zh"]),
             "notes": _engine_notes(mapped, voice)}
    score_path = os.path.join(adir, f"score-{dst_lang}.json")
    with open(score_path, "w", encoding="utf-8") as f:
        json.dump(score, f, ensure_ascii=False)
    os.chmod(score_path, 0o600)
    out = {"midi": midi}
    if cli and os.path.exists(cli):
        ustx = os.path.join(adir, f"song-{dst_lang}.ustx")
        try:
            _run([cli, "ustx", score_path, "--out", ustx], timeout=120)
            os.chmod(ustx, 0o600)
            out["ustx"] = ustx
        except Exception:
            pass  # USTX 生成失败不拖垮主渲染, MIDI 已可用
    cov, hit, total = phoneme_map.coverage(
        "".join(n[0] for n in notes if n[0] not in ("R", "-", "+")),
        src_lang, dst_lang)
    out["coverage"] = round(cov, 3)
    return out


def _wav_duration(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "quiet", "-show_entries",
                            "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip())
    except Exception:
        return None

def _chunk_wav_ok(path, expected_sec):
    """已渲 chunk 是否完整可复用: worker 被杀留下的半截 wav
    时长明显短于乐段预期, 判未完成重渲这一段。"""
    try:
        if os.path.getsize(path) < 4096:
            return False
    except Exception:
        return False
    dur = _wav_duration(path)
    return bool(dur and dur >= max(0.5, expected_sec * 0.75))

# Awata 中文 -n 韵尾上下文收尾 (2026-12-27 主人听感: 「晚风晚安
# 温暖」修复后后三字变怪)。词典给 -n 韵尾加显式 zh/n 段救了
# 「晚风」像 wa 风, 但 dur 模型在句尾长音符把 n 拉到 526ms
# (暖字一半在哼鼻音)、温->暖 n 韵尾+n 声母连哼 269ms、
# 晚安/安温连读也重。按上下文用 ustx phoneme_overrides offset
# (单位 tick) 把尾 n 收短, 歌词保持汉字: 句尾/长音符收 90ms,
# 下字鼻音声母收 25ms, 下字元音起头收 35ms 防串字 (晚 nan),
# 下字阻塞音声母的短音符 (晚风) 不动, 别把晚修回去。
def _nasal_split_targets(phon, bpm):
    """拆韵主元音目标时长 {note序号: (段位置, ms)}。段位置 -1=
    末段 (un/uan 拆出的 en/an), -2=倒数第二段 (uang/iang/iong
    拆出的 ang/ong, 末段是 en/ng 鼻尾)。

    温像们/暖像满 (2026-12-27 主人听感): un 元音弱、uan 滑音弱,
    显式 zh/n 段又让鼻音占主导。拆成 u 滑音 + en/an 主元音
    (温 w+u+en、暖 n+u+an), 主元音给足音符四到五成, u 只作
    过渡。窗像 chua 同理: 词典把 uang 拆 ua+ang+en/ng,
    ang 给足四成半。dur 模型对 offset 响应非线性 (长短音符
    差很多), 初值只是猜, _apply_nasal_cap 再迭代校准。
    """
    part = (phon.get("parts") or [{}])[0]
    notes, phs = part.get("notes") or [], part.get("phonemes") or []
    out = {}
    for i, n in enumerate(notes):
        idxs = n.get("phonemes") or []
        names = [phs[j].get("phoneme") or "" for j in idxs]
        note_ms = (n.get("end_ms") or 0) - (n.get("ms") or 0)
        if len(names) >= 3 and names[-2:] == ["zh/un", "zh/n"]:
            out[i] = (-1, min(340, max(120, 0.32 * note_ms)))
        elif len(names) >= 3 and names[-2:] == ["zh/uan", "zh/n"]:
            out[i] = (-1, min(700, max(160, 0.5 * note_ms)))
        elif len(names) >= 4 and names[-1] == "en/ng" and \
                names[-3:-1] in (["zh/ua", "zh/ang"],
                                 ["zh/ia", "zh/ang"],
                                 ["zh/i", "zh/ong"]):
            out[i] = (-2, min(700, max(160, 0.45 * note_ms)))
    return out


def _nasal_overrides(phon, bpm):
    """phonemize 结果 -> {note序号: [(音素序号, 音素, offset tick)]}。

    串字修复 (2026-12-27 主人听感「晚风晚 nan 嗯 nan」+
    「窗 chua」): 安是元音起头无声母, 前字尾 n 收短到 35ms
    仍被听成安的声母 (wan.nan), 改尾 n 换 cl 喉塞间隔段
    (45ms) 把两字切开; 温 w 弱+un 鼻化听成嗯, 拆 u+en 外
    再拉长 w 段、en 收短; 后鼻音词典追加 en/ng 段 (uang
    拆 ua+ang), 尾 en/ng 按上下文收短防哼, 下字元音起头
    同样换 cl 防串 ng 声母。
    """
    part = (phon.get("parts") or [{}])[0]
    notes, phs = part.get("notes") or [], part.get("phonemes") or []
    res = (phon.get("project") or {}).get("resolution") or 480
    ms_tick = 60000.0 / max(1, bpm) / res
    cons = ("b", "p", "m", "f", "d", "t", "n", "l", "g", "k", "h",
            "j", "q", "x", "zh", "ch", "sh", "r", "z", "c", "s")
    targets = _nasal_split_targets(phon, bpm)
    out = {}
    for i, n in enumerate(notes):
        idxs = n.get("phonemes") or []
        if len(idxs) < 2:
            continue
        names = [phs[j].get("phoneme") or "" for j in idxs]
        ov = []
        if names[0] == "zh/an" and names[-1] == "zh/n":
            ov.append((0, "zh/a", 0))  # 安类: 元音起头拆口腔元音
        nxt = None
        for m in notes[i + 1:]:
            if m.get("lyric") in ("R", "SP", "AP"):
                break
            if m.get("phonemes"):
                nxt = phs[m["phonemes"][0]].get("phoneme") or ""
                break
        note_ms = (n.get("end_ms") or 0) - (n.get("ms") or 0)
        vowel_next = nxt is not None and \
            (not nxt.startswith("zh/") or nxt[3:] not in cons) and \
            nxt not in ("zh/y", "zh/w")
        if i in targets and targets[i][0] == -1:
            tail = phs[idxs[-1]].get("duration_ms") or 0
            main = "zh/en" if names[-2] == "zh/un" else "zh/an"
            u_off = int(round(70 / ms_tick)) if \
                names[0] == "zh/w" and main == "zh/en" else 0
            ov.append((len(names) - 2, "zh/u", u_off))
            ov.append((len(names) - 1, main,
                       int(round((tail - targets[i][1]) / ms_tick))))
            out[i] = ov
            continue
        last = phs[idxs[-1]]
        if last.get("phoneme") not in ("zh/n", "en/ng") or \
                not last.get("duration_ms"):
            if ov:
                out[i] = ov
            continue
        velar = last["phoneme"] == "en/ng"
        if i in targets:  # uang 类: ang 段 offset 初值 0, 迭代校准
            ov.append((len(names) - 2, names[-2], 0))
        if vowel_next:
            # 晚安型: 尾鼻音换 cl 间隔, 切开防串成下字声母
            target = 45
            ov.append((len(idxs) - 1, "cl",
                       int(round((last["duration_ms"] - target)
                                 / ms_tick))))
            out[i] = ov
            continue
        if nxt is None or note_ms >= 900:
            target = 90 if velar else 70
        elif nxt in ("zh/n", "zh/m"):
            target = 40 if velar else 25
        elif nxt in ("zh/y", "zh/w"):
            target = 70 if velar else 60
        elif velar:
            target = 90  # 后鼻音接阻塞音也收, 防哼过头
        else:
            if ov:
                out[i] = ov
            continue  # 晚风型: 短音符+阻塞音声母, 尾 n 本来就对
        if last["duration_ms"] > target + 15:
            ov.append((len(idxs) - 1, last["phoneme"],
                       int(round((last["duration_ms"] - target)
                                 / ms_tick))))
        if ov:
            out[i] = ov
    return out


def _nasal_cap_offsets(phon, bpm):
    """兼容旧调用: 只取尾鼻音收短项 {note序号: (音素序号, offset)}。"""
    return {i: (a, c) for i, ov in _nasal_overrides(phon, bpm).items()
            for a, b, c in ov if b in ("zh/n", "en/ng", "cl")}


def _apply_nasal_cap(cli, voice, bpm, phonemizer, ustx):
    """Awata 中文渲染前收尾 n / 拆 un·uan; 失败静默不挡唱歌。

    拆韵主元音 (en/an) 时长迭代校准: dur 模型对 offset 响应
    非线性, 写完 overrides 再 phonemize 实测, 误差 >40ms 就
    按误差平移 offset 重写, 最多 3 轮。"""
    try:
        if os.path.basename(voice.get("singer") or "") != "awata-weak" \
                or "Chinese" not in (phonemizer or ""):
            return False

        def phonemize():
            r = subprocess.run(
                [cli, "phonemize", ustx, "--singer", voice["singer"],
                 "--phonemizer", phonemizer],
                capture_output=True, text=True, timeout=180)
            return json.loads(r.stdout)

        phon = phonemize()
        offsets = {i: list(v) for i, v in
                   _nasal_overrides(phon, bpm).items()}
        if not offsets:
            return False
        targets = _nasal_split_targets(phon, bpm)
        with open(ustx, encoding="utf-8-sig") as f:
            template = f.read()
        parts = template.split("phoneme_overrides: []")
        n_notes = len((phon.get("parts") or [{}])[0].get("notes") or [])
        if len(parts) - 1 != n_notes:
            return False  # 音符数对不上就不乱改
        res = (phon.get("project") or {}).get("resolution") or 480
        ms_tick = 60000.0 / max(1, bpm) / res

        def write():
            out = parts[0]
            for i in range(n_notes):
                if i in offsets:
                    out += "phoneme_overrides:\n" + "\n".join(
                        f"    - {{index: {a}, phoneme: {b}, offset: {c}}}"
                        for a, b, c in offsets[i])
                else:
                    out += "phoneme_overrides: []"
                out += parts[i + 1]
            tmp = ustx + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(out)
            os.chmod(tmp, 0o600)
            os.replace(tmp, ustx)

        write()
        for _ in range(3):
            if not targets:
                break
            part = (phonemize().get("parts") or [{}])[0]
            notes, phs = part.get("notes") or [], part.get("phonemes") or []
            changed = False
            for i, (pos, target) in targets.items():
                if i >= len(notes) or not notes[i].get("phonemes"):
                    continue
                actual = phs[notes[i]["phonemes"][pos]].get(
                    "duration_ms") or 0
                if abs(actual - target) > 40:
                    k = -1 if pos == -1 else 0
                    a, b, c = offsets[i][k]
                    offsets[i][k] = (a, b, c + int(round(
                        (actual - target) / ms_tick)))
                    changed = True
            if not changed:
                break
            write()
        return True
    except Exception:
        return False


def nasal_cap_selftest():
    """上下文收鼻音自测: 晚风不动, 晚安 cl 间隔, 安温/温暖收,
    窗 uang 拆韵+en/ng 收尾, 风 eng+en/ng 接滑音收。"""
    def note(lyric, ms, end, phs):
        return {"lyric": lyric, "ms": ms, "end_ms": end,
                "phonemes": phs}
    phs = []
    def add(name, dur):
        phs.append({"phoneme": name, "duration_ms": dur})
        return len(phs) - 1
    notes = [
        note("晚", 2400, 3000, [add("zh/w", 134), add("zh/an", 276),
                                add("zh/n", 110)]),
        note("风", 3000, 3600, [add("zh/f", 214), add("zh/eng", 410),
                                add("en/ng", 200)]),
        note("晚", 3600, 4200, [add("zh/w", 190), add("zh/an", 434),
                                add("zh/n", 166)]),
        note("安", 4200, 4800, [add("zh/an", 319), add("zh/n", 129)]),
        note("温", 4800, 5400, [add("zh/w", 152), add("zh/un", 331),
                                add("zh/n", 150)]),
        note("暖", 5400, 6600, [add("zh/n", 119), add("zh/uan", 674),
                                add("zh/n", 526)]),
        note("窗", 6600, 7800, [add("zh/ch", 280), add("zh/ua", 500),
                                add("zh/ang", 300), add("en/ng", 400)]),
    ]
    phon = {"project": {"resolution": 480},
            "parts": [{"notes": notes, "phonemes": phs}]}
    got = _nasal_cap_offsets(phon, 100)
    assert 0 not in got, f"晚风不该动: {got}"
    assert set(got) == {1, 2, 3, 6}, got  # 温/暖走拆韵不走收 n
    # 风接晚(w 滑音): en/ng 收 70, (200-70)/1.25=104
    assert got[1][1] == 104, got
    # 晚安 cl 间隔 45: (166-45)/1.25=97; 安温中收60: (129-60)/1.25=55
    assert got[2][1] == 97 and got[3][1] == 55, got
    ov = _nasal_overrides(phon, 100)
    assert (2, "cl", 97) in ov[2], ov  # 尾 n 换 cl 切开晚安
    assert (0, "zh/a", 0) in ov[3], ov  # 安拆 a+n
    # 温拆 u+en: w 拉长 u offset 70/1.25=56, en 目标 0.32*600=192,
    # offset (150-192)/1.25=-34
    assert ov[4] == [(1, "zh/u", 56), (2, "zh/en", -34)], ov
    # 暖拆 u+an: an 目标 0.5*1200=600, offset (526-600)/1.25=-59
    assert ov[5] == [(1, "zh/u", 0), (2, "zh/an", -59)], ov
    # 窗: ang 段校准初值 0 + en/ng 句尾收 90: (400-90)/1.25=248
    assert ov[6] == [(2, "zh/ang", 0), (3, "en/ng", 248)], ov
    assert _nasal_split_targets(phon, 100)[6] == (-2, 540)
    return {"ok": True, "offsets": {str(k): v for k, v in got.items()}}


def _render_vocal(cli, voice, notes, bpm, phonemizer, adir, ustx, vocal):
    """渲染人声 wav。整首 >45 秒时按休止分段渲染再拼接:
    DiffSinger 整首推理内存随长度涨, 长歌整首推理会被 OOM 杀。
    分段每段约30秒, 内存封顶。worker 被杀后恢复重渲 (2026-12-27):
    每段先渲 tmp 再原子替换, 已完整的 chunk 直接复用, 只重渲
    未完成的那段, 不整首重来也不拼半截 wav。"""
    if notes_duration(notes, bpm) <= 45:
        tmp = vocal + ".tmp.wav"
        _run([cli, "render", ustx, "--singer", voice["singer"],
              *voice["extra"], "--out", tmp])
        os.replace(tmp, vocal)
        return
    chunks, cur, cur_dur = [], [], 0.0
    for n in notes:
        cur.append(n)
        cur_dur += dur_beats(n[2]) * 60.0 / bpm
        if n[0] in ("R", "SP") and cur_dur >= 30:  # 不在延音-处切段
            chunks.append(cur); cur, cur_dur = [], 0.0
    if cur:
        chunks.append(cur)
    wavs = []
    for i, chunk in enumerate(chunks):
        cwav = os.path.join(adir, f"vocal-chunk{i}.wav")
        if _chunk_wav_ok(cwav, notes_duration(chunk, bpm)):
            wavs.append(cwav)  # 上次已渲完的段复用
            continue
        cscore = os.path.join(adir, f"score-chunk{i}.json")
        with open(cscore, "w", encoding="utf-8") as f:
            json.dump({"bpm": bpm, "singer": voice["singer"],
                       "phonemizer": phonemizer,
                       "notes": _engine_notes(chunk, voice)}, f,
                      ensure_ascii=False)
        os.chmod(cscore, 0o600)
        custx = os.path.join(adir, f"song-chunk{i}.ustx")
        _run([cli, "ustx", cscore, "--out", custx + ".tmp"], timeout=120)
        os.replace(custx + ".tmp", custx)
        os.chmod(custx, 0o600)
        _apply_nasal_cap(cli, voice, bpm, phonemizer, custx)
        tmp = cwav + ".tmp.wav"
        _run([cli, "render", custx, "--singer", voice["singer"],
              *voice["extra"], "--out", tmp])
        os.replace(tmp, cwav)
        os.chmod(cwav, 0o600)
        wavs.append(cwav)
    # 清掉上次 attempt 多出来的旧 chunk, 免得下次误复用错位段
    for name in os.listdir(adir):
        m = re.fullmatch(r"vocal-chunk(\d+)\.wav", name)
        if m and int(m.group(1)) >= len(chunks):
            try:
                os.unlink(os.path.join(adir, name))
            except Exception:
                pass
    lst = os.path.join(adir, "chunks.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for w in wavs:
            f.write(f"file '{w}'\n")
    os.chmod(lst, 0o600)
    _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst,
          "-c", "copy", vocal + ".tmp.wav"], timeout=120)
    os.replace(vocal + ".tmp.wav", vocal)



# ---------------- 混音优化 (2026-12-26 伴奏覆盖人声教训) ----------------
# 旧混音伴奏固定 volume=0.5 硬叠: 外部伴奏 mp3 平均 -10dB、人声
# -24dB 时伴奏比人声响 13dB 直接盖住。现按实际情况优化:
# 1) 先量人声/伴奏门控响度, 人声自然响度只微调(增益封顶 +3dB
#    不硬拉防失真), 伴奏基准只压到人声下方约 2dB 保留存在感;
# 2) sidechain ducking 温和档: 人声段伴奏自动小压, 间奏/前奏
#    无人声时伴奏自动恢复基准音量, 不用人工切段;
# (二修: 首版人声硬拉 +9dB、伴奏压太小, 改平衡档。)
# 3) 最后整体 loudnorm + limiter 防爆音。量不到响度时退回保守增益。

def _integrated_loudness(path):
    """门控综合响度 LUFS(loudnorm input_i, 静音段不稀释); 量不到 None。"""
    try:
        r = subprocess.run(["ffmpeg", "-i", path, "-af",
                            "loudnorm=print_format=json", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=300)
        m = re.search(r'"input_i"\s*:\s*"(-?[\d.]+)"', r.stderr)
        return float(m.group(1)) if m else None
    except Exception:
        return None

def mix_gains(vocal_mean, acc_mean):
    """由门控响度算 (人声增益dB, 伴奏增益dB)。纯函数可自测。
    人声自然响度微调封顶 +3dB; 伴奏基准人声下方 2dB。"""
    if vocal_mean is None:
        vocal_mean = -23.0
    if acc_mean is None:
        acc_mean = -16.0
    vocal_gain = max(-2.0, min(3.0, -20.0 - vocal_mean))
    vocal_level = vocal_mean + vocal_gain
    acc_gain = max(-20.0, min(3.0, (vocal_level - 2.0) - acc_mean))
    return round(vocal_gain, 1), round(acc_gain, 1)

def mix_vocal_accompaniment(vocal, acc, out, delay_ms=0):
    """人声+伴奏混音: 人声自然响度、伴奏保留存在感、人声段温和
    ducking、间奏恢复。delay_ms 为人声延迟进(前奏)。"""
    vg, ag = mix_gains(_integrated_loudness(vocal),
                       _integrated_loudness(acc))
    _run(["ffmpeg", "-y", "-i", vocal, "-i", acc, "-filter_complex",
          f"[0:a]aresample=48000,adelay={int(delay_ms)}|{int(delay_ms)},"
          "highpass=f=70,"
          f"volume={vg}dB,asplit=2[v][sc];"
          f"[1:a]aresample=48000,volume={ag}dB[acc];"
          "[acc][sc]sidechaincompress=threshold=0.04:ratio=3.5:"
          "attack=25:release=450:makeup=1[duck];"
          "[v][duck]amix=inputs=2:duration=longest:"
          "dropout_transition=0:normalize=0,"
          "loudnorm=I=-15:TP=-1.5:LRA=11,alimiter=limit=0.95[out]",
          "-map", "[out]", "-codec:a", "libmp3lame", "-b:a", "192k", out],
         timeout=300)
    return vg, ag

def _make_accompaniment(job, adir, notes, bpm, style_key, dur):
    """伴奏自洽优先级: 伴奏文件 > 多轨MIDI抽轨(质量判定合格才
    复用, 见 sing.accompaniment_quality) > 现编 (2026-12-26/27)。
    返回 (acc_wav, acc_midi|None, vocal_delay_ms, source, soundfont名)。
    GM 渲染默认 GeneralUser GS 缺失回退 FluidR3; 中国风伴奏
    琶音主奏不限古筝 (古筝/二胡/琵琶/竹笛按主题选, 见
    arrange.pick_guofeng_lead), 其余轨走默认候选序不搞特殊。
    混音平衡走 mix_vocal_accompaniment (量响度/温和ducking)。
    任一档失败自动降下一档, 不让整首没伴奏。"""
    acc = os.path.join(adir, "accompaniment.wav")
    bar_ms = int(4 * 60 * 1000 / bpm)
    acc_file = job.get("accompaniment_file") or ""
    if acc_file and os.path.exists(acc_file):
        try:
            tmp = acc + ".src.wav"
            _run(["ffmpeg", "-y", "-i", acc_file, "-ar", "44100", tmp],
                 timeout=180)
            os.replace(tmp, acc)
            return acc, None, 0, "file", ""
        except Exception:
            pass
    tracks = job.get("accompaniment_tracks") or []
    if tracks:
        try:
            import arrange as _arr
            acc_midi = os.path.join(adir, "accompaniment.mid")
            _arr.write_midi(tracks, bpm, acc_midi,
                            title=f"{job.get('title') or ''} 伴奏")
            os.chmod(acc_midi, 0o600)
            _sf = _arr.render_midi_wav(
                acc_midi, acc,
                soundfont=job.get("accompaniment_soundfont"))
            return acc, acc_midi, bar_ms, "midi_tracks", os.path.basename(_sf)
        except Exception:
            pass
    total_beats = sum(dur_beats(d) for _, _, d in notes)
    try:
        import arrange as _arr
        st = STYLES.get(style_key) or STYLES["pop"]
        tracks2, _s, _b = _arr.compose_accompaniment(
            style_key, st["chords"], bpm, total_beats + 4,
            seed_text=job.get("lyrics") or "",
            density=job.get("accompaniment_density"))
        acc_midi = os.path.join(adir, "accompaniment.mid")
        _arr.write_midi(tracks2, bpm, acc_midi,
                        title=f"{job.get('title') or ''} 伴奏")
        os.chmod(acc_midi, 0o600)
        # 中国风伴奏琶音轨主奏不限古筝: 古筝/二胡/琵琶/竹笛
        # 按主题选真采样, 缺采样顺位回退再回退 GM (见 arrange)
        _gz, _sample_tracks = None, None
        if style_key in ("guofeng", "gufeng"):
            _gz, _sample_tracks, _arp_lead = _arr.guofeng_arp_sample(
                job.get("lyrics") or job.get("title") or "")
        _sf, _lead = _arr.render_tracks_wav(
            tracks2, bpm, acc, guzheng_track=_gz,
            sample_tracks=_sample_tracks,
            total_sec=(total_beats + 4) * 60.0 / bpm + 1.5,
            soundfont=job.get("accompaniment_soundfont"))
        return acc, acc_midi, bar_ms, "compose", os.path.basename(_sf)
    except Exception:
        synth_accompaniment(dur + 4 * 60 / bpm + 0.4, acc, bpm=bpm,
                            style_key=style_key)
        return acc, None, bar_ms, "synth", ""


def render(job, notes=None):
    """渲染一首并存档, 返回 (mp3_path, meta)。job 含 id/title/lyrics/voice,
    可选 style(风格 key)/bpm/accompaniment(默认 False 纯干声)。"""
    voice_key = job.get("voice") or default_voice()
    if voice_key not in VOICES:  # 旧队列点名已移除音源(浅律) -> 当前默认
        voice_key = default_voice()
    voice = VOICES[voice_key]
    if not os.path.isdir(voice["singer"]) and not job.get("voice_explicit"):
        # 默认音源未装时退第一个已装可商用音源, 不让整首唱不成
        for cand in commercial_voices() + list(VOICES):
            if os.path.isdir(VOICES[cand]["singer"]):
                voice_key, voice = cand, VOICES[cand]
                break
    cli = os.path.join(ENGINE_DIR, "ou", "OpenUtau.Cli")
    if not os.path.exists(cli) or not os.path.isdir(voice["singer"]):
        raise RuntimeError("本地音源引擎不在位: 配 SINGING_ENGINE_DIR 或把引擎/音源放到 engines/singing-prototype/ (见 core/music.md)")
    style_key = job.get("local_style") if job.get("local_style") in STYLES else (job.get("style") if job.get("style") in STYLES else None)
    if notes or job.get("notes"):
        notes = notes or job["notes"]
        bpm = int(job.get("bpm") or
                  (STYLES[style_key]["bpm"] if style_key else BPM))
        style_key = style_key or "custom"
    else:
        # 演唱用发音版歌词(人名映射近音), 展示/存档 lyrics 人名原样
        notes, style_key, bpm = compose(
            job.get("render_lyrics") or job["lyrics"], style_key)
        # 描述修饰词调速(欢快+10/慢一点-12); 点唱原旋律(notes)不调
        bpm = max(50, min(180, bpm + int(job.get("bpm_delta") or 0)))
    adir = os.path.join(ARCHIVE_DIR, job["id"])
    os.makedirs(adir, exist_ok=True)
    os.chmod(ARCHIVE_DIR, 0o700)
    os.chmod(adir, 0o700)
    # 按语言选 phonemizer: 歌词有假名=日文, 纯英文为主=英文,
    # 否则用 job lang(Discord 日文频道现编日语歌词走 ja), 默认中文。
    # 三色家只有中文 phonemizer, 日英歌词用默认绮萱/Awata/笔音クミ/CHiAKi(均多语言)。
    lyric_text = "".join(n[0] for n in notes)
    if re.search(r"[\u3040-\u30ff]", lyric_text):
        lang = "ja"
    elif lyric_text and len(re.findall(r"[A-Za-z]", lyric_text)) > \
            len(re.findall(r"[\u4e00-\u9fff]", lyric_text)) * 2:
        lang = "en"
    elif job.get("lang") in ("ja", "en"):
        lang = job["lang"]
    else:
        lang = "zh"
    # 跨语种明确参数 (2026-12-22): job target_lang 指定目标音源语种且
    # 与歌词语种不同时, 歌词逐音节近音映射后用目标语种 phonemizer
    # 演唱 (如中文词日语音源唱), 并导出映射版工程; score.json 仍存
    # 原歌词 notes, 之后 /唱歌 工程 日语|中文 可再导出任意语种。
    # 音源不支持目标语种 (三色家只有中文) 时切默认多语言音源。
    target_lang = job.get("target_lang")
    if target_lang not in ("zh", "ja", "en") or target_lang == lang:
        target_lang = None
    if not target_lang and voice.get("langs") and lang not in voice["langs"]:
        # 日文专用候选音源(波音リツ/重音テト/つくよみちゃん)点名唱
        # 中/英歌词: 自动近音映射到日语演唱, 不换音源不失败
        target_lang = voice["langs"][0]
    if target_lang and not (voice.get("phonemizers") or {}).get(target_lang):
        cands = [default_voice()] + commercial_voices() + list(VOICES)
        voice_key = next((k for k in cands
                          if (VOICES[k].get("phonemizers") or {}).get(target_lang)),
                         default_voice())
        voice = VOICES[voice_key]
    # score.json 存原歌词+原语种 phonemizer; 映射版 score-<dst>.json
    # 由 export_mapped 生成并带目标语种 phonemizer
    phonemizer = (voice.get("phonemizers") or {}).get(lang) \
        or voice["phonemizer"]
    score = {"bpm": bpm, "singer": voice["singer"],
             "phonemizer": phonemizer, "notes": _engine_notes(notes, voice)}
    score_path = os.path.join(adir, "score.json")
    with open(score_path, "w", encoding="utf-8") as f:
        json.dump(score, f, ensure_ascii=False)
    os.chmod(score_path, 0o600)
    write_midi(notes, os.path.join(adir, "song.mid"), bpm=bpm)
    # 跨语种工程导出: target_lang/export_langs 额外生成映射版
    # MIDI/USTX (如中文歌词->日语假名工程)
    mapped_files = {}
    targets = job.get("export_langs") or (
        [target_lang] if target_lang else [])
    for dst in targets:
        if dst in ("zh", "ja", "en") and dst != lang:
            try:
                mapped_files[dst] = export_mapped(
                    notes, bpm, adir, lang, dst, voice=voice, cli=cli)
            except Exception:
                pass
    ustx = os.path.join(adir, "song.ustx")
    mapped_ustx = (mapped_files.get(target_lang) or {}).get("ustx") \
        if target_lang else None
    if mapped_ustx and os.path.exists(mapped_ustx):
        ustx = mapped_ustx  # 用映射版工程演唱
    else:
        _run([cli, "ustx", score_path, "--out", ustx], timeout=120)
        os.chmod(ustx, 0o600)
    if not (mapped_ustx and os.path.exists(mapped_ustx)):
        _apply_nasal_cap(cli, voice, bpm, phonemizer, ustx)
    vocal = os.path.join(adir, "vocal.wav")
    if mapped_ustx and os.path.exists(mapped_ustx):
        _run([cli, "render", ustx, "--singer", voice["singer"],
              *voice["extra"], "--out", vocal])
    else:
        _render_vocal(cli, voice, notes, bpm, phonemizer, adir, ustx, vocal)
    trimmed = os.path.join(adir, "vocal-trim.wav")
    _run(["ffmpeg", "-y", "-i", vocal, "-af",
          "silenceremove=start_periods=1:start_threshold=-45dB,"
          "areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse",
          trimmed], timeout=120)
    dur = notes_duration(notes, bpm)
    try:
        r = subprocess.run(["ffprobe", "-v", "quiet", "-show_entries",
                            "format=duration", "-of", "csv=p=0", trimmed],
                           capture_output=True, text=True, timeout=30)
        dur = float(r.stdout.strip()) or dur
    except Exception:
        pass
    mp3 = os.path.join(adir, "song.mp3")
    acc_midi = None
    if job.get("accompaniment"):
        # 结合模式(2026-12-22项目口径): 编曲引擎按同风格/同调/同速出
        # 伴奏轨(和弦进行用唱歌风格的 chords), FluidSynth 渲染后混音:
        # 1小节前奏, 人声延迟一小节进, 人声响度压过伴奏。
        # 引擎/音色库缺失时退回旧正弦合成伴奏, 不让整首失败。
        acc, acc_midi, bar_ms, acc_source, acc_sf = _make_accompaniment(
            job, adir, notes, bpm, style_key, dur)
        acc_source_actual = acc_source  # meta 记实际来源, 不记计划
        acc_soundfont = acc_sf
        mix_vocal_accompaniment(trimmed, acc, mp3, delay_ms=bar_ms)
        os.chmod(acc, 0o600)
        dur = dur + 4 * 60 / bpm
    else:  # 默认纯干声
        _run(["ffmpeg", "-y", "-i", trimmed, "-af", "alimiter=limit=0.95",
              "-codec:a", "libmp3lame", "-b:a", "192k", mp3], timeout=180)
    for p in (vocal, trimmed, mp3):
        if os.path.exists(p):
            os.chmod(p, 0o600)
    meta = {"id": job["id"], "title": job.get("title") or "",
            "lyrics": job.get("lyrics") or "",
            "render_lyrics": job.get("render_lyrics") or "",
            "pron_map": job.get("pron_map") or {}, "voice": voice_key,
            "voice_name": voice["name"], "credit": voice["credit"],
            "commercial": bool(voice.get("commercial")),
            "voice_explicit": bool(job.get("voice_explicit")),
            "style": style_key,
            "style_name": (STYLES.get(style_key) or {}).get("name", "原旋律还原"),
            "bpm": bpm, "lang": lang, "target_lang": target_lang,
            "accompaniment": bool(job.get("accompaniment")),
            "form": ("cover" if (notes and job.get("notes")) or str(job.get("wait_kind") or "").startswith(("cover", "file_")) else "compose"),
            "accompaniment_source": (locals().get("acc_source_actual") or job.get("accompaniment_source") or ""),
            "soundfont": locals().get("acc_soundfont") or "",
            "uid": job.get("uid") or "", "platform": job.get("platform") or "",
            "group_key": job.get("group_key") or "",
            "duration": round(dur, 1), "at": time.time(),
            "files": {"mp3": mp3,
                      "ustx": ustx if os.path.exists(
                          os.path.join(adir, "song.ustx")) is False
                      else os.path.join(adir, "song.ustx"),
                      "midi": os.path.join(adir, "song.mid"),
                      **({"accompaniment_midi": acc_midi} if acc_midi else {}),
                      **({"mapped": mapped_files} if mapped_files else {})}}
    meta_path = os.path.join(adir, "meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    os.chmod(meta_path, 0o600)
    idx = os.path.join(ARCHIVE_DIR, "index.jsonl")
    _seen = False
    try:
        _seen = any(json.loads(l).get("id") == meta["id"]
                    for l in open(idx, encoding="utf-8") if l.strip())
    except Exception:
        pass
    if not _seen:  # 恢复重渲不重复登记存档
        with open(idx, "a", encoding="utf-8") as f:
            f.write(json.dumps({k: meta[k] for k in
                                ("id", "title", "voice", "uid", "platform",
                                 "group_key", "at")}, ensure_ascii=False) + "\n")
        os.chmod(idx, 0o600)
    return mp3, meta


def _archive_visible(row, uid=None, see_all=False):
    """存档归属 (2026-12-27): 各拿各的, 只看自己点唱的;
    主人/指定的人 see_all 看全部; uid=None=本地 CLI 自己跑看全部。"""
    if see_all or uid is None:
        return True
    return bool(uid) and str(row.get("uid") or "") == str(uid)

def latest_archive(uid=None, group_key=None, platform=None, see_all=False):
    """找最近一首存档: 普通人只找自己点唱的(同群优先);
    see_all(主人/指定的人)优先同人同群, 其次同群, 再次同人。"""
    idx = os.path.join(ARCHIVE_DIR, "index.jsonl")
    try:
        rows = [json.loads(l) for l in open(idx, encoding="utf-8") if l.strip()]
    except Exception:
        return None
    if see_all or uid is None:
        preds = (
            lambda r: uid and r.get("uid") == uid and
            r.get("group_key") == group_key,
            lambda r: group_key and r.get("group_key") == group_key and
            r.get("platform") == platform,
            lambda r: uid and r.get("uid") == uid,
            lambda r: True)
    else:
        preds = (
            lambda r: _archive_visible(r, uid) and
            r.get("group_key") == group_key,
            lambda r: _archive_visible(r, uid))
    for pred in preds:
        for r in reversed(rows):
            if pred(r):
                try:
                    return json.load(open(os.path.join(
                        ARCHIVE_DIR, r["id"], "meta.json"), encoding="utf-8"))
                except Exception:
                    continue
    return None



def _archive_rows():
    idx = os.path.join(ARCHIVE_DIR, "index.jsonl")
    try:
        rows = [json.loads(l) for l in open(idx, encoding="utf-8") if l.strip()]
    except Exception:
        return []
    out = []
    for r in rows:
        try:
            meta = json.load(open(os.path.join(
                ARCHIVE_DIR, r["id"], "meta.json"), encoding="utf-8"))
        except Exception:
            continue
        out.append(meta)
    return out

def list_archives(limit=20, uid=None, see_all=False):
    """存档列表(最近在前): 只列自己点唱的, see_all 列全部。"""
    rows = [m for m in reversed(_archive_rows())
            if _archive_visible(m, uid, see_all)]
    return rows[:limit]

def _norm_title(t):
    return re.sub(r'[\s《》「」『』"\'·・_-]+', '', str(t or '')).lower()

def find_archive_by_title(query, pick=None, uid=None, see_all=False):
    """按歌名找存档: 精确>包含, 模糊匹配。
    返回 (meta|None, candidates): 唯一命中 meta; 多个撞名 candidates
    为 meta 列表(最近在前), pick=序号(1起)选定; 没找到 (None, [])。"""
    rows = [m for m in reversed(_archive_rows())
            if _archive_visible(m, uid, see_all)]
    q = _norm_title(query)
    if not q:
        return None, []
    exact = [m for m in rows if _norm_title(m.get("title")) == q]
    hits = exact or [m for m in rows if q in _norm_title(m.get("title"))]
    if not hits:
        # 反向包含: 查询比歌名长(带了多余词)时歌名在查询里也算
        hits = [m for m in rows if _norm_title(m.get("title"))
                and _norm_title(m.get("title")) in q]
    if not hits:
        return None, []
    if pick and 1 <= pick <= len(hits):
        return hits[pick - 1], hits
    if len(hits) == 1:
        return hits[0], hits
    return None, hits

def render_reuse(job, src_meta):
    """复用上一首人声做伴奏加减法 (2026-12-22 项目口径): 追加带伴奏版
    直接叠伴奏、追加纯干声版直接发人声轨, 不重编词曲不重渲人声。
    同配置重唱不走这里 (那是新歌)。返回 (mp3_path, meta)。"""
    src_dir = os.path.join(ARCHIVE_DIR, src_meta["id"])
    trimmed = os.path.join(src_dir, "vocal-trim.wav")
    if not os.path.exists(trimmed):
        raise RuntimeError("上一首人声轨不在了")
    score = json.load(open(os.path.join(src_dir, "score.json"),
                           encoding="utf-8"))
    notes = score["notes"]
    bpm = int(src_meta.get("bpm") or score.get("bpm") or BPM)
    style_key = src_meta.get("style") or "pop"
    adir = os.path.join(ARCHIVE_DIR, job["id"])
    os.makedirs(adir, exist_ok=True)
    os.chmod(adir, 0o700)
    for name in ("score.json", "song.ustx", "song.mid",
                 "vocal.wav", "vocal-trim.wav"):
        p = os.path.join(src_dir, name)
        if os.path.exists(p):
            shutil.copyfile(p, os.path.join(adir, name))
            os.chmod(os.path.join(adir, name), 0o600)
    trimmed = os.path.join(adir, "vocal-trim.wav")
    dur = notes_duration(notes, bpm)
    mp3 = os.path.join(adir, "song.mp3")
    acc_midi = None
    if job.get("accompaniment"):
        acc, acc_midi, bar_ms, acc_source, acc_sf = _make_accompaniment(
            job, adir, notes, bpm, style_key, dur)
        acc_source_actual = acc_source  # meta 记实际来源, 不记计划
        acc_soundfont = acc_sf
        mix_vocal_accompaniment(trimmed, acc, mp3, delay_ms=bar_ms)
        os.chmod(acc, 0o600)
        dur = dur + 4 * 60 / bpm
    else:
        _run(["ffmpeg", "-y", "-i", trimmed, "-af", "alimiter=limit=0.95",
              "-codec:a", "libmp3lame", "-b:a", "192k", mp3], timeout=180)
    os.chmod(mp3, 0o600)
    meta = dict(src_meta)
    meta.update({"id": job["id"], "accompaniment": bool(job.get("accompaniment")),
                 "uid": job.get("uid") or src_meta.get("uid") or "",
                 "platform": job.get("platform") or src_meta.get("platform") or "",
                 "group_key": job.get("group_key") or src_meta.get("group_key") or "",
                 "duration": round(dur, 1), "at": time.time(),
                 "reuse_from": src_meta["id"],
                 "accompaniment_source": locals().get("acc_source_actual") or src_meta.get("accompaniment_source") or "",
                 "soundfont": locals().get("acc_soundfont") or src_meta.get("soundfont") or "",
                 "files": {"mp3": mp3,
                           "ustx": os.path.join(adir, "song.ustx"),
                           "midi": os.path.join(adir, "song.mid"),
                           **({"accompaniment_midi": acc_midi} if acc_midi else {})}})
    with open(os.path.join(adir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    os.chmod(os.path.join(adir, "meta.json"), 0o600)
    idx = os.path.join(ARCHIVE_DIR, "index.jsonl")
    _seen = False
    try:
        _seen = any(json.loads(l).get("id") == meta["id"]
                    for l in open(idx, encoding="utf-8") if l.strip())
    except Exception:
        pass
    if not _seen:  # 恢复重渲不重复登记存档
        with open(idx, "a", encoding="utf-8") as f:
            f.write(json.dumps({k: meta[k] for k in
                                ("id", "title", "voice", "uid", "platform",
                                 "group_key", "at")}, ensure_ascii=False) + "\n")
        os.chmod(idx, 0o600)
    return mp3, meta


# ---------------- 非商用回退 (2026-12-23 主人定) ----------------
# 默认音源可商用时索取直接发原文件、不回退; 默认是非商用且没点名音源
# 唱的歌(或浅律旧存档)索取音频/工程才回退。显式点名的非商用音源
# 保留原样标 credit, 不擅自换。默认/回退音源在 data/sing_config.json
# (专属 /音源设置 维护, 主人改、指定的人看; 示例
# examples/sing_config.example.json): 回退校验必须可商用, 手填
# 非商用/不存在的自动改用第一个可商用并提示, 不随机。索取音频时
# 给 30 秒(fallback_pick_seconds)挑选可商用音源, 超时按配置走
# (sing.py 实现)。工程只改音源名不重渲; 音频才重渲人声, 伴奏轨
# 无音源问题直接复用。产物按音源分文件缓存。

def needs_fallback(meta):
    meta = meta or {}
    if meta.get("voice") == "asaritsu":
        return True
    # 新存档带 commercial/voice_explicit: 非商用且没点名(走的默认)才回退
    return meta.get("commercial") is False and not meta.get("voice_explicit")

def _archive_dir(meta):
    return os.path.join(ARCHIVE_DIR, meta["id"])

def fallback_project(meta, src_path, voice_key=None):
    """工程文件回退: 复制 .ustx 改 singer 为回退音源、休止符按音源换。"""
    voice_key, _ = resolve_fallback_voice(voice_key)
    voice = VOICES[voice_key]
    adir = _archive_dir(meta)
    base = os.path.splitext(os.path.basename(src_path))[0]
    out = os.path.join(adir, f"{base}-{voice_key}.ustx")
    if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(src_path):
        return out
    text = open(src_path, encoding="utf-8-sig").read()
    singer_name = os.path.basename(voice["singer"].rstrip("/"))
    text = re.sub(r"(?m)^(-\s*singer:\s*)\S+", r"\g<1>" + singer_name, text)
    rest = voice.get("rest_lyric") or "R"
    text = re.sub(r"(?m)^(\s*lyric:\s*)(?:SP|R)\s*$", r"\g<1>" + rest, text)
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(out, 0o600)
    return out

def fallback_audio_path(meta, form, voice_key=None):
    voice_key, _ = resolve_fallback_voice(voice_key)
    name = {"vocal": f"vocal-{voice_key}.mp3",
            "mix": f"mix-{voice_key}.mp3"}.get(form)
    if not name:
        return None
    p = os.path.join(_archive_dir(meta), name)
    return p if os.path.exists(p) else None

def render_fallback_audio(meta, form):
    """CHiAKi 重渲人声 -> 干声 mp3 或与原伴奏混音 mp3, 缓存复用。"""
    cached = fallback_audio_path(meta, form)
    if cached:
        return cached
    adir = _archive_dir(meta)
    voice = VOICES[FALLBACK_VOICE]
    cli = os.path.join(ENGINE_DIR, "ou", "OpenUtau.Cli")
    if not os.path.exists(cli) or not os.path.isdir(voice["singer"]):
        raise RuntimeError("本地音源引擎不在位")
    target = meta.get("target_lang")
    score_name = f"score-{target}.json" if target and os.path.exists(
        os.path.join(adir, f"score-{target}.json")) else "score.json"
    score = json.load(open(os.path.join(adir, score_name), encoding="utf-8"))
    rest = voice.get("rest_lyric") or "R"
    notes = [[rest if n[0] in ("SP", "R") else n[0], n[1], n[2]]
             for n in score["notes"]]
    bpm = int(meta.get("bpm") or score.get("bpm") or BPM)
    lang = target or meta.get("lang") or "zh"
    phonemizer = (voice.get("phonemizers") or {}).get(lang) or voice["phonemizer"]
    fb_score = os.path.join(adir, f"score-{voice_key}.json")
    with open(fb_score, "w", encoding="utf-8") as f:
        json.dump({"bpm": bpm, "singer": voice["singer"],
                   "phonemizer": phonemizer, "notes": notes}, f,
                  ensure_ascii=False)
    os.chmod(fb_score, 0o600)
    ustx = os.path.join(adir, f"song-{voice_key}.ustx")
    _run([cli, "ustx", fb_score, "--out", ustx], timeout=120)
    os.chmod(ustx, 0o600)
    _apply_nasal_cap(cli, voice, bpm, phonemizer, ustx)
    vocal = os.path.join(adir, f"vocal-{voice_key}.wav")
    trimmed = os.path.join(adir, f"vocal-{voice_key}-trim.wav")
    if not (os.path.exists(trimmed) and os.path.exists(
            os.path.join(adir, f"vocal-{voice_key}.mp3"))):
        # 干声没回退渲过才重渲; 渲过混音直接复用 trimmed
        _render_vocal(cli, voice, notes, bpm, phonemizer, adir, ustx, vocal)
        _run(["ffmpeg", "-y", "-i", vocal, "-af",
              "silenceremove=start_periods=1:start_threshold=-45dB,"
              "areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse",
              trimmed], timeout=120)
    vocal_mp3 = os.path.join(adir, f"vocal-{voice_key}.mp3")
    _run(["ffmpeg", "-y", "-i", trimmed, "-af", "alimiter=limit=0.95",
          "-codec:a", "libmp3lame", "-b:a", "192k", vocal_mp3], timeout=180)
    for p in (vocal, trimmed, vocal_mp3):
        if os.path.exists(p):
            os.chmod(p, 0o600)
    if form == "vocal":
        return vocal_mp3
    acc = os.path.join(adir, "accompaniment.wav")
    mix = os.path.join(adir, f"mix-{voice_key}.mp3")
    if not os.path.exists(acc):
        return vocal_mp3
    bar_ms = int(4 * 60 * 1000 / bpm)
    mix_vocal_accompaniment(trimmed, acc, mp3, delay_ms=bar_ms)
    os.chmod(mix, 0o600)
    return mix


def _note_midi(name):
    base = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    m = re.fullmatch(r"([A-G])([#b]?)(-?\d+)", name or "")
    if not m:
        return None
    return (base[m.group(1)] + (1 if m.group(2) == "#" else
            -1 if m.group(2) == "b" else 0)
            + (int(m.group(3)) + 1) * 12)


def _longest_common_run(a, b):
    best, prev = 0, [0] * (len(b) + 1)
    for x in a:
        cur = [0] * (len(b) + 1)
        for j, y in enumerate(b):
            if x == y:
                cur[j + 1] = prev[j] + 1
                best = max(best, cur[j + 1])
        prev = cur
    return best



def japanese_phrasing_selftest():
    """日语现编断句自测 (2026-12-27): 乐句边界对齐文节,
    句内无随机休止, 假名等时八分, ん同音延续, ー占两拍。"""
    lyrics = ("たぴおか たぴおか あさのひかり\n"
              "なかまのこえが そらにひびく\n"
              "さむいかぜでも へいちゃらだよ\n"
              "きみのえがおで みんなわらう")
    phrases = ["".join(t) for t in split_lyrics(lyrics)]
    assert phrases == ["たぴおかたぴおか", "あさのひかり",
                       "なかまのこえが", "そらにひびく",
                       "さむいかぜでも", "へいちゃらだよ",
                       "きみのえがおで", "みんなわらう"], phrases
    # 无空格也按助词断, 不劈词 (はがね/とどかない/ないで)
    assert ["".join(t) for t in split_lyrics(
        "ここはうたげはがねのおり、きみのこえもとどかないよ")] == \
        ["ここはうたげ", "はがねのおり", "きみのこえも", "とどかないよ"]
    assert ["".join(t) for t in split_lyrics(
        "わすれないでこのうたを")] == ["わすれないで", "このうたを"]
    notes, _, _ = compose(lyrics, "pop", reference=False)
    # 句内休止只出现在乐句边界: 休止前一音必是某乐句末字
    ends = {p[-1] for p in phrases}
    for a, b in zip(notes, notes[1:]):
        if b[0] == "R":
            assert a[0] in ends, f"句内随机休止劈词: {a} -> R"
    # 假名等时: 非句尾音全八分 (长音ー两拍除外)
    for tok, _pitch, dur in notes:
        if tok not in ("R",) and dur not in ("1/8", "3/8", "1/2", "3/4"):
            raise AssertionError(f"日语时值非等时: {tok} {dur}")
    # ん同音延续
    for a, b in zip(notes, notes[1:]):
        if b[0] in ("ん", "ン"):
            assert a[1] == b[1], f"ん跳音: {a} -> {b}"
    long_notes, _, _ = compose("ずっとずっとそばにいてね", "pop",
                               reference=False)
    assert all(b[2] == "1/8" for a, b in zip(long_notes, long_notes[1:])
               if b[0] == "R" and a[0] != "ね"), "促音休止应占一拍"
    # 装饰符号不占拍: 带符号昵称与纯文字版拆句完全一致
    for _decorated, _plain in (
            ("【示例角色】别逞强，嘴巴辣辣像辣椒", "示例角色别逞强，嘴巴辣辣像辣椒"),
            ("♡萌のACG♡一起唱", "萌のACG一起唱"),
            ("☆BGMの和弦★响起来", "BGMの和弦响起来"),
            ("「若溪」你好（笑）", "若溪你好笑"),
            ("《江南》烟雨~·…", "江南烟雨"),
            ("断绝爱☆鹏来了", "断绝爱鹏来了")):
        assert split_lyrics(_decorated) == split_lyrics(_plain), _decorated
    return {"ok": True, "phrases": phrases}


def style_key_range_selftest():
    """9 套风格调性/音域审计 (2027-01-01 跑调修复):
    每套和弦音级须落在该调音级集内 (五声旋律配同调七声和弦),
    现编旋律音高须在 F3..C5。"""
    # 各调音级集 (pitch class): 五声风格按母调七声集判和弦
    key_pcs = {
        "guofeng": {2, 4, 5, 7, 9, 10, 0},      # D 小调
        "erge": {0, 2, 4, 5, 7, 9, 11},          # C 大调
        "shuqing": {5, 7, 9, 10, 0, 2, 4},       # F 大调
        "rock": {9, 11, 0, 2, 4, 5, 7},          # A 小调
        "gufeng": {7, 9, 11, 0, 2, 4, 6},        # G 大调
        "pop": {2, 4, 6, 7, 9, 11, 1},           # D 大调
        "electronic": {9, 11, 0, 2, 4, 5, 7},    # A 小调
        "jazz": {2, 4, 6, 7, 9, 11, 1},          # D 大调
        "chiptune": {0, 2, 4, 5, 7, 9, 11},      # C 大调
    }
    assert set(key_pcs) == set(STYLES), "风格审计表须覆盖全部风格"
    ranges = {}
    for key, st in STYLES.items():
        for root, chord in st["chords"]:
            bad = [n for n in [root] + list(chord)
                   if n % 12 not in key_pcs[key]]
            assert not bad, f"{key} 和弦出调: {bad}"
        notes, _, _ = compose(
            "刚聊的话题别翻啦，嘴硬也别躲啦。嘴上说着随便，心里早就等着这一首。",
            key, reference=False)
        pitches = [_note_midi(n[1]) for n in notes if n[0] != "R"]
        assert pitches and 53 <= min(pitches) and max(pitches) <= 72, \
            f"{key} 音域越界: {min(pitches)}..{max(pitches)}"
        ranges[key] = [midi_name(min(pitches)), midi_name(max(pitches))]
    return {"ok": True, "ranges": ranges}

def melody_reference_selftest():
    """旋律参考自测: 参考版与原版不同; 生成旋律与缓存旋律
    无长片段重合 (间隔序列最长公共连续段 <8); 特征无序列字段。"""
    lyrics = "若溪是太监，阪本先生笑开颜。群里整活天天有，唱完这首再来一遍。"
    fake = {"melody": {"leap_ratio": 0.3, "repeat_note_ratio": 0.2,
                       "range_semitones": 24, "phrase_notes_median": 12,
                       "offbeat_ratio": 0.4, "phrase_repeat_ratio": 0.3,
                       "phrase_variation_ratio": 0.2}}
    ref_notes, _, _ = compose(lyrics, "pop", reference_profile=fake)
    old_notes, _, _ = compose(lyrics, "pop", reference=False)
    assert ref_notes != old_notes, "旋律参考应改变现编参数"
    # 防照抄: 真缓存旋律间隔序列 vs 生成间隔序列
    gen = [_note_midi(n[1]) for n in ref_notes if n[0] != "R"]
    gen_iv = [b - a for a, b in zip(gen, gen[1:])]
    worst, checked = 0, 0
    try:
        import arrange as _arr
        import sing as _sing
        cache = _arr._ref_cache_dir()
        files = os.path.join(cache, "files") if cache else ""
        for name in sorted(os.listdir(files)) if files else []:
            if not name.lower().endswith((".mid", ".midi")):
                continue
            parsed = _sing.parse_midi(os.path.join(files, name))
            got = _sing.pick_melody_track(parsed["tracks"], name)
            if not got:
                continue
            mel = sorted(parsed["tracks"][got[0]]["notes"],
                         key=lambda n: n["start"])
            iv = [b["pitch"] - a["pitch"]
                  for a, b in zip(mel, mel[1:])]
            worst = max(worst, _longest_common_run(gen_iv, iv))
            checked += 1
    except Exception:
        pass
    assert worst < 8, f"生成旋律与缓存重合过长: {worst}"
    real = _melody_reference()
    if real:
        banned = {"title", "notes", "sequence", "source_url", "file"}
        assert not (banned & set(real))
    # MIDI 默认带歌词: lyric meta (FF 05) 逐字与音符同 tick 对齐
    import tempfile
    _notes = [("若", "C5", "1/2"), ("溪", "D5", "1/2"), ("R", "C5", "1/2"),
              ("是", "E5", "1"), ("太", "G5", "1/2"), ("监", "A5", "1/2")]
    with tempfile.NamedTemporaryFile(suffix=".mid", delete=False) as _tf:
        _mp = _tf.name
    try:
        write_midi(_notes, _mp, bpm=120)
        _raw = open(_mp, "rb").read()
        for _ch in "若溪是太监":
            assert b"\xff\x05" + bytes([len(_ch.encode())]) + _ch.encode() in _raw, f"MIDI 缺歌词 {_ch}"
        assert _raw.count(b"\xff\x05") == 5, "lyric meta 应与发声音符逐字对应(休止不写)"
    finally:
        os.unlink(_mp)
    ja = japanese_phrasing_selftest()
    nasal = nasal_cap_selftest()
    return {"ok": True, "style_key_range": style_key_range_selftest(),
            "japanese_phrasing": ja, "nasal_cap": nasal,
            "cache_checked": checked,
            "longest_common_interval_run": worst,
            "real_melody_reference": real}
