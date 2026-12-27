#!/usr/bin/env python3
"""编曲 (2026-12-22 项目口径): 现编纯音乐, FluidSynth+SoundFont 本地渲染。

/编曲 [伴奏清淡|伴奏丰富] [风格] [主音色] 主题: 9 套风格模板(中国风/古风/儿歌/抒情/摇滚/流行/电子/爵士/8bit,
与唱歌同名同义同一套), 各自和弦进行/节奏型/音轨配置(主旋律/和弦/贝斯/鼓/琶音),
主音色可选古筝/二胡/琵琶/竹笛/钢琴/弦乐/吉他/合成器等(中国风不写主音色时在古筝/二胡/琵琶/竹笛真采样里按主题情绪选或轮换, 显式指定优先, 缺采样顺位回退再回退GM; 古筝MIDI写GM107日本筝编号兼容传站), 伴奏密度清淡(减薄突出旋律, 显式写才用)/丰富(满编, 默认), 按主题情绪自动选风格, 种子=主题+风格
哈希可复现。时长一段完整约30-60秒。所有人可用, 每人冷却3分钟
(指定的人不受限), 独立单渲队列(等待满3首婉拒)不堵唱歌。
产出语音条 + MIDI 存档 data/arrange_archive/<job>/ (0600),
/编曲 MIDI 按需发最近一首。AI 现编: arrange.py ai --ctx --arg
[--style 风格] [--lead 音色] [--notes '[[pitch,beats],...]']。
引擎/音色库在 engines/music-arrange/ (ARRANGE_ENGINE_DIR 可改;
来源与授权见 core/music.md, 音色库不入仓只写获取方式)。
投递复用 sing.py 的 QQ/TG/DC 通道。
"""
import argparse, fcntl, hashlib, json, os, random, re, shutil, subprocess
import sys, time, uuid
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root
_CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)  # 兄弟脚本同在 core/
DATA = os.environ.get("QQ_DATA_DIR") or os.path.join(BASE, "data")
STATE_PATH = os.environ.get("ARRANGE_STATE_PATH") or os.path.join(DATA, "arrange_state.json")
JOBS_DIR = os.path.join(DATA, "arrange_jobs")
ARCHIVE_DIR = os.environ.get("ARRANGE_ARCHIVE_DIR") or os.path.join(DATA, "arrange_archive")
# 引擎目录按仓库位置推导, 不依赖 HOME(桥接 daemon 环境可能无 HOME,
# expanduser 会落错目录)。ARRANGE_ENGINE_DIR 优先。
ENGINE_DIR = os.environ.get("ARRANGE_ENGINE_DIR") or os.path.join(
    BASE, "engines", "music-arrange")
TZ = ZoneInfo("Asia/Shanghai")
COOLDOWN_SECS = 180
QUEUE_MAX_WAITING = 3
TICKS = 480

TEXTS = {
    "zh": {
        "usage": ("想编什么风格的？直接回我就行（10分钟内有效）：\n"
                  "· 回主题或情绪，比如「雨夜」「怼人战歌」「生日」\n"
                  "· 可带风格：中国风/古风/儿歌/抒情/摇滚/流行/电子/爵士/8bit，比如「电子 夜店」\n"
                  "· 可选主音色：古筝/二胡/竹笛/钢琴/小提琴/大提琴/弦乐/木吉他/电吉他/竖琴/合唱/三味线/太鼓/合成器等，不写中国风按主题在古筝/二胡/琵琶/竹笛里选、其他按风格配\n"
                  "· 伴奏密度可选：伴奏清淡（旋律突出）/伴奏丰富（满编），比如「伴奏清淡 8bit 雨夜」；点名原曲和现编都默认丰富，清淡需显式写\n"
                  "· 音源可选：音源 GeneralUser（默认）/音源 FluidR3，比如「音源 FluidR3 中国风 江南」\n"
                  "编完发语音条，想要 MIDI 工程发 /编曲 MIDI\n"
                  "直接 @我喊编曲也行，那我就随意发挥啦"),
        "accepted": "🎹 在编了，稍等一下，好了发语音条~",
        "queued": "🎹 排上了，前面还有{pos}首，编完发语音条~",
        "cooldown": "刚编过一首啦，歇会儿，{mins}分钟后再喊我编。",
        "busy": "前面排了3首啦，编不过来，稍等几分钟再点。",
        "done": "🎵《{title}》编好啦",
        "voice_fail": "🎵《{title}》编好了，但语音条没发出去（多半是群里没开机器人主动发言）。",
        "fail": "这首没编成，生成出错了，稍后再试。",
        "no_archive": "还没有存档的编曲，先 /编曲 点一首，编完再来拿 MIDI。",
    },
    "zh-tw": {
        "usage": ("想編什麼風格的？直接回我就行（10分鐘內有效）：\n"
                  "· 回主題或情緒，比如「雨夜」「生日」\n"
                  "· 可帶風格：中國風/古風/兒歌/抒情/搖滾/流行/電子/爵士/8bit，比如「電子 夜店」\n"
                  "· 可選主音色：古箏/二胡/竹笛/鋼琴/小提琴/大提琴/弦樂/木吉他/電吉他/豎琴/合唱/三味線/太鼓/合成器等，不寫中國風按主題在古箏/二胡/琵琶/竹笛裡選、其他按風格配\n"
                  "· 伴奏密度可選：伴奏清淡（旋律突出）/伴奏豐富（滿編），比如「伴奏清淡 8bit 雨夜」；點名原曲和現編都預設豐富，清淡需顯式寫\n"
                  "· 音源可選：音源 GeneralUser（預設）/音源 FluidR3，比如「音源 FluidR3 中國風 江南」\n"
                  "編完發語音條，想要 MIDI 工程發 /編曲 MIDI\n"
                  "直接 @我喊編曲也行，那我就隨意發揮啦"),
        "accepted": "🎹 在編了，稍等一下，好了發語音條~",
        "queued": "🎹 排上了，前面還有{pos}首，編完發語音條~",
        "cooldown": "剛編過一首啦，歇會兒，{mins}分鐘後再喊我編。",
        "busy": "前面排了3首啦，稍等幾分鐘再點。",
        "done": "🎵《{title}》編好啦",
        "voice_fail": "🎵《{title}》編好了，但語音條沒發出去。",
        "fail": "這首沒編成，生成出錯了，稍後再試。",
        "no_archive": "還沒有存檔的編曲，先 /編曲 點一首，編完再來拿 MIDI。",
    },
    "ja": {
        "usage": ("どんな曲を作ってほしい？そのまま返信してね（10分以内有効）：\n"
                  "· テーマや気分を送ってね、例「雨の夜」「誕生日」\n"
                  "· スタイル指定可：中国風/古風/童謡/バラード/ロック/ポップ/エレクトロ/ジャズ/8bit、例「エレクトロ クラブ」\n"
                  "· 主音色も選べるよ：古箏/二胡/竹笛/ピアノ/バイオリン/チェロ/ストリングス/ギター/ハープ/コーラス/三味線/太鼓/シンセなど、書かなければ中国風はテーマで古箏/二胡/琵琶/竹笛から選ぶよ、他はスタイルに合わせるね\n"
                  "· 伴奏の濃さも選べるよ：伴奏清淡（メロディ重視）/伴奏丰富（フル編成）、例「伴奏清淡 8bit 雨の夜」\n"
                  "· 音源も選べるよ：音源 GeneralUser（デフォルト）/音源 FluidR3、例「音源 FluidR3 中国風 江南」\n"
                  "できたらボイスで送るよ、MIDIがほしいときは /編曲 MIDI\n"
                  "そのまま@して頼んでもOK、そのときは自由に作るよ"),
        "accepted": "🎹 作ってるよ、少し待ってね。できたらボイスで送る~",
        "queued": "🎹 並んだよ、前に{pos}曲。できたらボイスで送る~",
        "cooldown": "さっき作ったばかり、少し休ませて。{mins}分後にまた呼んでね。",
        "busy": "3曲並んでるから少し待ってね。",
        "done": "🎵《{title}》できたよ",
        "voice_fail": "🎵《{title}》できたけどボイスが送れなかった。",
        "fail": "この曲は作れなかった、生成でエラーみたい。後でまた試してね。",
        "no_archive": "まだ保存した曲がないよ、先に /編曲 でリクエストしてね。",
    },
    "en": {
        "usage": ("What style should I compose? Just reply (valid for 10 min):\n"
                  "· A theme or mood, e.g. \"rainy night\", \"birthday\"\n"
                  "· Optional style: chinese/gufeng/kids/ballad/rock/pop/electronic/jazz/8bit, e.g. \"electronic club\"\n"
                  "· Optional lead: guzheng/erhu/dizi/piano/violin/cello/strings/guitar/harp/choir/shamisen/taiko/synth — omit and Chinese style picks guzheng/erhu/pipa/dizi by theme, others match the style\n"
                  "· Optional density: light accompaniment (melody forward) / rich accompaniment (full band), e.g. \"light accompaniment 8bit rainy night\"\n"
                  "· Optional soundfont: soundfont GeneralUser (default) / soundfont FluidR3, e.g. \"soundfont FluidR3 chinese jiangnan\"\n"
                  "I'll send a voice message when done; for the MIDI file send /arrange midi\n"
                  "Or just @ me and ask — then I'll improvise freely"),
        "accepted": "🎹 Composing now, hang on — voice message when ready~",
        "queued": "🎹 Queued, {pos} piece(s) ahead. Voice message when ready~",
        "cooldown": "Just composed one, give me a breather. Try again in {mins} min.",
        "busy": "Three pieces already queued — try again in a few minutes.",
        "done": "🎵 \"{title}\" is ready",
        "voice_fail": "🎵 \"{title}\" is done but the voice message couldn't be sent.",
        "fail": "That one didn't work out — generation error. Try later.",
        "no_archive": "No archived piece yet — request one with /arrange first.",
    },
}

def lang_of(ctx):
    import sing
    return sing.lang_of(ctx)

# 默认曲名/风格名按频道语言(2026-12-24: 日文频道曲名即兴小曲混排修复)
DEFAULT_TITLE = {"zh": "即兴小曲", "zh-tw": "即興小曲",
                 "ja": "即興の小曲", "en": "Impromptu"}
STYLE_NAMES = {
    "zh": {"guofeng": "中国风", "gufeng": "古风", "erge": "儿歌",
           "ballad": "抒情", "rock": "摇滚", "pop": "流行",
           "electronic": "电子", "jazz": "爵士", "chiptune": "8bit"},
    "zh-tw": {"guofeng": "中國風", "gufeng": "古風", "erge": "兒歌",
              "ballad": "抒情", "rock": "搖滾", "pop": "流行",
              "electronic": "電子", "jazz": "爵士", "chiptune": "8bit"},
    "ja": {"guofeng": "中国風", "gufeng": "古風", "erge": "童謡",
           "ballad": "バラード", "rock": "ロック", "pop": "ポップ",
           "electronic": "エレクトロ", "jazz": "ジャズ", "chiptune": "8bit"},
    "en": {"guofeng": "Chinese", "gufeng": "Gufeng", "erge": "Kids",
           "ballad": "Ballad", "rock": "Rock", "pop": "Pop",
           "electronic": "Electronic", "jazz": "Jazz", "chiptune": "8bit"},
}
STYLE_SUFFIX = {"zh": "风格", "zh-tw": "風格", "ja": "スタイル", "en": " style"}

def style_label(style_key, lang):
    name = STYLE_NAMES.get(lang, STYLE_NAMES["zh"]).get(
        style_key, STYLES.get(style_key, {}).get("name", style_key or ""))
    return name + STYLE_SUFFIX.get(lang, "风格")

# ---------------- 风格模板 ----------------
# prog: 每小节一个和弦 (根音midi, 和弦音程表); scale: 主旋律音阶(半音偏移)
# lead/chord/bass/arp: GM program; drums: 鼓型名; rhythm: 主旋律节奏型(拍)
STYLES = {
    "guofeng": {"name": "中国风", "bpm": 84, "root": 62,
                "scale": [0, 2, 4, 7, 9, 12, 14, 16],
                "prog": [(50, [0, 3, 7]), (46, [0, 4, 7]), (53, [0, 4, 7]), (48, [0, 4, 7])],
                "lead": 107, "chord": 46, "bass": 32, "arp": 108, "drums": "soft",
                "rhythm": [[1, 1, 2], [0.5, 0.5, 1, 2], [2, 1, 1], [1, 0.5, 0.5, 2]]},
    "ballad": {"name": "抒情", "bpm": 72, "root": 60,
               "scale": [0, 2, 4, 5, 7, 9, 11, 12],
               "prog": [(48, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7]), (43, [0, 4, 7])],
               "lead": 0, "chord": 48, "bass": 32, "arp": 0, "drums": "soft",
               "rhythm": [[2, 2], [1, 1, 2], [3, 1], [1.5, 0.5, 2]]},
    "rock": {"name": "摇滚", "bpm": 140, "root": 57,
             "scale": [0, 2, 3, 5, 7, 8, 10, 12],
             "prog": [(45, [0, 7, 12]), (41, [0, 7, 12]), (48, [0, 7, 12]), (43, [0, 7, 12])],
             "lead": 30, "chord": 18, "bass": 33, "arp": 27, "drums": "rock",
             "rhythm": [[0.5] * 8, [1, 0.5, 0.5, 1, 1], [0.5, 0.5, 1, 0.5, 0.5, 1], [2, 1, 1]]},
    "electronic": {"name": "电子", "bpm": 128, "root": 57,
                   "scale": [0, 2, 3, 5, 7, 8, 10, 12],
                   "prog": [(45, [0, 3, 7]), (41, [0, 4, 7]), (48, [0, 4, 7]), (43, [0, 4, 7])],
                   "lead": 81, "chord": 88, "bass": 38, "arp": 80, "drums": "dance",
                   "rhythm": [[0.5] * 8, [1, 1, 0.5, 0.5, 1], [0.25] * 8 + [2], [1.5, 0.5, 1, 1]]},
    "jazz": {"name": "爵士", "bpm": 112, "root": 62,
             "scale": [0, 2, 4, 5, 7, 9, 11, 12, 14],
             "prog": [(50, [0, 3, 7, 10]), (43, [0, 4, 7, 10]), (48, [0, 4, 7, 11]), (45, [0, 3, 7, 10])],
             "lead": 65, "chord": 0, "bass": 32, "arp": 11, "drums": "jazz",
             "rhythm": [[1, 1, 1, 1], [0.5, 0.5, 1, 2], [1.5, 0.5, 1, 1], [2, 0.5, 0.5, 1]]},
    "chiptune": {"name": "8bit", "bpm": 150, "root": 72,
                 "scale": [0, 2, 4, 5, 7, 9, 11, 12],
                 "prog": [(48, [0, 4, 7]), (43, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7])],
                 "lead": 80, "chord": 80, "bass": 38, "arp": 80, "drums": "chip",
                 "rhythm": [[0.5] * 8, [0.25] * 16, [1, 0.5, 0.5, 1, 1], [0.5, 0.5, 0.5, 0.5, 2]]},
    # 与唱歌同名同义补齐 (2026-12-27 风格体系对齐): 古风=五声慢
    # 疏朗(区别中国风小调中速), 儿歌=明亮跳跃, 流行=副歌抬升
    "gufeng": {"name": "古风", "bpm": 76, "root": 59,
               "scale": [0, 3, 5, 8, 10, 12, 15, 17],
               "prog": [(52, [0, 3, 7]), (48, [0, 4, 7]), (55, [0, 4, 7]), (50, [0, 4, 7])],
               "lead": 107, "chord": 46, "bass": 43, "arp": 108, "drums": "soft",
               "rhythm": [[2, 1, 1], [1, 1, 2], [3, 1], [1.5, 0.5, 2]]},
    "erge": {"name": "儿歌", "bpm": 132, "root": 60,
             "scale": [0, 2, 4, 5, 7, 9, 11, 12],
             "prog": [(48, [0, 4, 7]), (43, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7])],
             "lead": 73, "chord": 0, "bass": 32, "arp": 8, "drums": "soft",
             "rhythm": [[0.5] * 8, [1, 1, 0.5, 0.5, 1], [0.5, 0.5, 1, 1, 1]]},
    "pop": {"name": "流行", "bpm": 118, "root": 62,
            "scale": [0, 2, 4, 5, 7, 9, 11, 12],
            "prog": [(43, [0, 4, 7]), (50, [0, 4, 7]), (52, [0, 3, 7]), (48, [0, 4, 7])],
            "lead": 0, "chord": 48, "bass": 33, "arp": 0, "drums": "dance",
            "rhythm": [[1, 0.5, 0.5, 1, 1], [0.5] * 8, [1, 1, 2], [1.5, 0.5, 1, 1]]},
}
# 每风格多套和弦进行(种子抽选+段落轮换)与配器组合池(2026-12-22
# 即兴丰富: 同风格不同主题进行/配器都不同, 风格特征保留)。
# prog 元素同 STYLES.prog: (根音midi, 和弦音程表)。
STYLE_PROGS = {
    "guofeng": [
        [(50, [0, 3, 7]), (46, [0, 4, 7]), (53, [0, 4, 7]), (48, [0, 4, 7])],
        [(50, [0, 3, 7]), (53, [0, 4, 7]), (48, [0, 4, 7]), (45, [0, 3, 7])],
        [(45, [0, 3, 7]), (48, [0, 4, 7]), (50, [0, 3, 7]), (43, [0, 4, 7])],
    ],
    "ballad": [
        [(48, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7]), (43, [0, 4, 7])],
        [(48, [0, 4, 7]), (43, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7])],
        [(41, [0, 4, 7]), (43, [0, 4, 7]), (48, [0, 4, 7]), (45, [0, 3, 7])],
    ],
    "rock": [
        [(45, [0, 7, 12]), (41, [0, 7, 12]), (48, [0, 7, 12]), (43, [0, 7, 12])],
        [(45, [0, 7, 12]), (45, [0, 7, 12]), (41, [0, 7, 12]), (43, [0, 7, 12])],
        [(45, [0, 7, 12]), (48, [0, 7, 12]), (50, [0, 7, 12]), (43, [0, 7, 12])],
    ],
    "electronic": [
        [(45, [0, 3, 7]), (41, [0, 4, 7]), (48, [0, 4, 7]), (43, [0, 4, 7])],
        [(45, [0, 3, 7]), (48, [0, 4, 7]), (43, [0, 4, 7]), (41, [0, 4, 7])],
        [(41, [0, 4, 7]), (43, [0, 4, 7]), (45, [0, 3, 7]), (48, [0, 4, 7])],
    ],
    "jazz": [
        [(50, [0, 3, 7, 10]), (43, [0, 4, 7, 10]), (48, [0, 4, 7, 11]), (45, [0, 3, 7, 10])],
        [(45, [0, 3, 7, 10]), (50, [0, 3, 7, 10]), (43, [0, 4, 7, 10]), (48, [0, 4, 7, 11])],
        [(48, [0, 4, 7, 11]), (45, [0, 3, 7, 10]), (50, [0, 3, 7, 10]), (43, [0, 4, 7, 10])],
    ],
    "chiptune": [
        [(48, [0, 4, 7]), (43, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7])],
        [(48, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7]), (43, [0, 4, 7])],
        [(45, [0, 3, 7]), (41, [0, 4, 7]), (48, [0, 4, 7]), (43, [0, 4, 7])],
    ],
    "gufeng": [
        [(52, [0, 3, 7]), (48, [0, 4, 7]), (55, [0, 4, 7]), (50, [0, 4, 7])],
        [(45, [0, 3, 7]), (48, [0, 4, 7]), (50, [0, 3, 7]), (43, [0, 4, 7])],
    ],
    "erge": [
        [(48, [0, 4, 7]), (43, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7])],
        [(41, [0, 4, 7]), (48, [0, 4, 7]), (43, [0, 4, 7]), (48, [0, 4, 7])],
    ],
    "pop": [
        [(43, [0, 4, 7]), (50, [0, 4, 7]), (52, [0, 3, 7]), (48, [0, 4, 7])],
        [(48, [0, 4, 7]), (43, [0, 4, 7]), (45, [0, 3, 7]), (41, [0, 4, 7])],
    ],
}
# 配器池: lead/chord/bass/arp 的 GM program 候选(种子抽组合)
STYLE_PROGRAMS = {
    "guofeng": {"lead": [107, 110, 106, 73], "chord": [46, 48],
                "bass": [32, 43], "arp": [108, 46]},
    "ballad": {"lead": [0, 48, 73], "chord": [48, 0, 89],
               "bass": [32, 33], "arp": [0, 46, 8]},
    "rock": {"lead": [30, 29, 27], "chord": [29, 30, 18, 27],
             "bass": [33, 34], "arp": [27, 29]},
    "electronic": {"lead": [81, 80, 82], "chord": [88, 89, 91],
                   "bass": [38, 39], "arp": [80, 81, 98]},
    "jazz": {"lead": [65, 66, 57], "chord": [0, 4, 5],
             "bass": [32, 43], "arp": [11, 12, 0]},
    "chiptune": {"lead": [80, 81], "chord": [80, 81],
                 "bass": [38, 80], "arp": [80, 81]},
    "gufeng": {"lead": [107, 110, 106, 73], "chord": [46, 48],
               "bass": [43, 32], "arp": [108, 46]},
    "erge": {"lead": [73, 0, 8], "chord": [0, 48],
             "bass": [32, 33], "arp": [8, 0]},
    "pop": {"lead": [0, 48, 73], "chord": [48, 0],
            "bass": [33, 32], "arp": [0, 46]},
}

# 配器池权重 (2026-12-27 摇滚伴奏降吵): 过载/失真吉他
# (GM29/30) 全频段谐波密、整小节长音最压人声中频, 和弦池
# 降权到合计 1/4 (摇滚风琴18/清音吉他27 各 3 份), 琶音池
# 同理; 主旋律 lead 不降 (编曲主奏要这个劲)。抽中 29/30
# 时再降力度 + 渲染层低通/中频挖坑 (见 _tame_rock_chords
# 与 render_tracks_wav 的 track filter), 不压人声中频。
STYLE_PROGRAM_WEIGHTS = {
    "rock": {"chord": {29: 1, 30: 1, 18: 3, 27: 3},
             "arp": {27: 3, 29: 1}},
}
ROCK_DISTORTED = (29, 30)
ROCK_CHORD_FILTER = ("lowpass=f=2800,"
                     "equalizer=f=1200:width_type=o:width=1.5:g=-4")

def _program_weights(style_key, kind, pool, hist=None):
    """配器池抽选权重: 风格降权表 x 参考学习频次 (无表=等权)。"""
    table = (STYLE_PROGRAM_WEIGHTS.get(style_key) or {}).get(kind) or {}
    out = []
    for p in pool:
        w = float(table.get(p, 1))
        if hist:
            w *= 1 + hist.get(p, 0) / 200
        out.append(w)
    return out

def _tame_rock_chords(style_key, program, notes):
    """摇滚和弦抽中过载/失真吉他时降力度 (x0.8), 返回
    (notes, filter_or_None); 非摇滚/非失真原样返回。"""
    if style_key == "rock" and program in ROCK_DISTORTED:
        return ([(s0, d0, p0, max(18, round(v0 * 0.8)))
                 for (s0, d0, p0, v0) in notes], ROCK_CHORD_FILTER)
    return notes, None

STYLE_ALIASES = [
    # 全称(唱歌侧风格名)也在内, 解析时按最长别名优先摘, 避免
    # 「中国风小调」只摘「中国风」剩「小调」污染主题。
    # 与唱歌同一套 9 风格同名同义 (2026-12-27 对齐), 别名两边一致。
    (r"中国风小调|中國風小調|中国风|中國風|国风|國風|chinese|中華風|中国風", "guofeng"),
    (r"古风|古風|古装|古裝|仙侠|仙俠|gufeng", "gufeng"),
    (r"抒情慢歌|抒情|慢歌|ballad|バラード|抒情版", "ballad"),
    (r"摇滚快歌|搖滾快歌|摇滚|搖滾|rock|ロック", "rock"),
    (r"流行副歌|流行|副歌|pop|ポップ|偶像|idol", "pop"),
    (r"电子|電子|electronic|edm|エレクトロ|電音|电音", "electronic"),
    (r"爵士|jazz|ジャズ", "jazz"),
    (r"欢快儿歌|歡快兒歌|儿歌|兒歌|童谣|童謠|kids", "erge"),
    (r"8bit|8-bit|chiptune|芯片|晶片|像素|ピクセル", "chiptune"),
]
LEAD_ALIASES = [
    (r"古筝|古箏|guzheng|中国筝|中國箏", (107, "古筝")),
    (r"二胡|erhu", (110, "二胡")),
    (r"竹笛|笛子|dizi", (73, "竹笛")),
    (r"琵琶|pipa", (106, "琵琶")),
    (r"三味线|三味線|shamisen", (106, "三味线")),
    (r"尺八|shakuhachi", (77, "尺八")),
    (r"篠笛|shinobue", (73, "篠笛")),
    (r"唢呐|嗩吶|suona", (111, "唢呐")),
    (r"古琴|guqin", (107, "古琴")),
    (r"扬琴|揚琴|yangqin", (15, "扬琴")),
    (r"竖琴|豎琴|harp|ハープ", (46, "竖琴")),
    (r"合唱|choir|コーラス", (52, "合唱")),
    (r"钢琴|鋼琴|piano|ピアノ", (0, "钢琴")),
    (r"小提琴|violin|バイオリン", (40, "小提琴")),
    (r"大提琴|cello|チェロ", (42, "大提琴")),
    (r"弦乐|弦樂|strings|ストリングス", (48, "弦乐")),
    (r"电吉他|電吉他|electric guitar|エレキギター", (27, "电吉他")),
    (r"木吉他|acoustic guitar|アコースティックギター", (24, "木吉他")),
    (r"吉他|guitar|ギター", (27, "吉他")),
    (r"太鼓|和太鼓|taiko", (116, "太鼓")),
    (r"合成器|synth|シンセ|合成音", (81, "合成器")),
]
# 主音色名 -> 额外真采样 key (extra_samples.INSTRUMENTS);
# 钢琴走 Salamander SF2 单独渲染, 不在此表。采样缺失回退 GM
# program, 显式指定其他主音色不强换 (2026-12-27)。
LEAD_EXTRA = {"二胡": "erhu", "竹笛": "dizi", "琵琶": "pipa",
              "三味线": "shamisen", "尺八": "shakuhachi",
              "篠笛": "shinobue", "唢呐": "suona", "古琴": "guqin",
              "扬琴": "yangqin", "竖琴": "harp", "合唱": "choir",
              "小提琴": "violin", "大提琴": "cello", "弦乐": "strings",
              "木吉他": "guitar", "电吉他": "eguitar",
              "吉他": "eguitar", "太鼓": "taiko"}

# 中国风主奏池 (2026-12-27 锐锐定): 不限古筝, 不写主音色时在
# 古筝/二胡/琵琶/竹笛真采样里按主题情绪选, 无情绪词按主题种子
# 轮换; 显式指定优先; 选中的采样缺失顺位回退池内其他, 全缺
# 回退 GM program。唱歌中国风伴奏琶音轨共用同一套选择。
GUOFENG_LEADS = [("古筝", 107), ("二胡", 110), ("琵琶", 106),
                 ("竹笛", 73)]
_GUOFENG_MOOD = [
    (r"思念|想念|离别|離別|伤感|傷感|孤独|孤獨|寂寞|眼泪|眼淚|哭|夜雨|雨夜|故乡|故鄉|归乡|歸鄉", "二胡"),
    (r"江湖|侠|俠|剑|劍|战|戰|燃|热血|熱血|冲锋|衝鋒|十面|埋伏|豪情", "琵琶"),
    (r"山水|桃花|春风|春風|清风|清風|竹林|溪|泉|牧|田园|田園|清晨|晨光", "竹笛"),
    (r"江南|烟雨|煙雨|水乡|水鄉|琴|长安|長安|月下|荷塘|乌篷|烏篷", "古筝"),
]

def _guofeng_lead_available(name):
    try:
        if name == "古筝":
            return _import_sibling("guzheng").available(ENGINE_DIR)
        return _import_sibling("extra_samples").available(
            ENGINE_DIR, LEAD_EXTRA[name])
    except Exception:
        return False

def pick_guofeng_lead(theme="", check_available=True):
    """返回 (GM program, 主音色名)。情绪词命中按情绪选, 否则
    主题种子在池内轮换 (同主题可复现、不同主题有变化)。"""
    text = theme or ""
    picked = None
    for pat, name in _GUOFENG_MOOD:
        if re.search(pat, text):
            picked = name
            break
    names = [n for n, _ in GUOFENG_LEADS]
    if picked is None:
        seed = int(hashlib.sha256(
            f"guofeng-lead|{text}".encode()).hexdigest()[:12], 16)
        picked = names[seed % len(names)]
    order = names[names.index(picked):] + names[:names.index(picked)]
    if check_available:
        for name in order:
            if _guofeng_lead_available(name):
                picked = name
                break
    return dict(GUOFENG_LEADS)[picked], picked

def guofeng_arp_sample(seed_text=""):
    """唱歌中国风伴奏琶音轨采样映射: 返回 (guzheng_track,
    sample_tracks, 主音色名), 与编曲主奏同一套选择/回退。"""
    _prog, name = pick_guofeng_lead(seed_text)
    if name == "古筝":
        return "arp", {}, name
    return None, {"arp": LEAD_EXTRA[name]}, name

AUTO_RULES = [
    (r"雨|夜|月|思念|伤感|傷感|离别|離別|温柔|溫柔|安静|安靜|睡|梦|夢|rain|night|雨の", "ballad"),
    (r"战歌|戰歌|怼|戰|燃|热血|熱血|冲|衝|battle|fight", "rock"),
    (r"夜店|派对|派對|蹦迪|club|party|舞|dance|クラブ", "electronic"),
    (r"咖啡|酒吧|爵士|慵懒|慵懶|cafe|coffee|カフェ", "jazz"),
    (r"游戏|遊戲|像素|复古|復古|game|retro|ゲーム", "chiptune"),
    (r"江南|江湖|山水|古|侠|俠|桃花|明月|长安|長安", "guofeng"),
    (r"生日|快乐|快樂|birthday|誕生日", "ballad"),
    (r"江南|水乡|水鄉|烟雨|煙雨|江湖|桃花|长安|長安|琴|箫|簫", "guofeng"),
    (r"仙侠|仙俠|剑客|劍客|古装|古裝|长安|長安|桃花", "gufeng"),
    (r"生日|蛋糕|可爱|可愛|萌|糖果", "erge"),
    (r"青春|夏天|舞台|闪耀|閃耀|偶像|心跳", "pop"),
    (r"怼|骂|罵|嘴硬|战斗|戰鬥|来战|來戰", "rock"),
    (r"思念|想念|离别|離別|孤独|孤獨|寂寞|眼泪|眼淚", "ballad"),
    (r"蹦迪|舞池|派对|派對", "electronic"),
    (r"复古|復古|像素|街机|街機", "chiptune"),
    (r"午后|午後|慵懒|慵懶|咖啡馆|咖啡館", "jazz"),
]
# 强题材加权(自动选风格打分用, 与 AUTO_RULES 弱命中叠加)
AUTO_WEIGHTS = [
    (r"夜店|蹦迪|舞池|club|party", "electronic", 4),
    (r"雨夜|夜雨|思念|离别|離別", "ballad", 4),
    (r"怼|战歌|戰歌|嘴硬|来战|來戰", "rock", 4),
    (r"江南|烟雨|煙雨|江湖", "guofeng", 3),
    (r"咖啡|酒吧|慵懒|慵懶", "jazz", 3),
    (r"游戏|遊戲|像素|街机|街機|复古|復古", "chiptune", 3),
    (r"生日", "ballad", 2),
]

def _longest_first(pat):
    """别名按长度降序拼正则: 全称优先于简称, 否则「抒情慢歌」
    只摘「抒情」剩「慢歌」。四字以上中文别名容忍中间空格
    (「欢快 儿歌」「中国风 小调」)。"""
    expanded = []
    for c in pat.split("|"):
        expanded.append(c)
        if len(c) >= 4 and re.fullmatch(r"[一-鿿぀-ヿ]+", c):
            expanded.append(r"\s*".join(c))
    expanded.sort(key=lambda c: (len(c.replace(r"\s*", "")), len(c)),
                  reverse=True)
    return "|".join(expanded)

def _extract_earliest(arg, aliases, suffix):
    """按出现位置摘第一个别名(同位置取最长), 返回 (value, 剩余)。
    避免表序抢摘: 「抒情古风」先出现的是抒情不是古风。
    同一别名表内最长优先: 全称不被简称截断。"""
    best = None
    for pat, val in aliases:
        m = re.search(f"(?:{_longest_first(pat)})(?:\\s*(?:{suffix}))?", arg, re.I)
        if m and (best is None or m.start() < best[0].start()
                  or (m.start() == best[0].start() and m.end() > best[0].end())):
            best = (m, val)
    if not best:
        return None, arg
    m, val = best
    rest = (arg[:m.start()] + " " + arg[m.end():]).strip(" ，,、")
    return val, re.sub(r"\s+", " ", rest)

# 伴奏密度(2026-12-25 锐锐批准): 清淡=旋律突出/伴奏减薄,
# 丰富=满编。带「伴奏」前缀的写法任何位置都认(含粘连); 裸别名
# (清淡/丰富等)只在参数开头/结尾摘, 主题中间的同名词作意境保留。
_DENSITY_PREFIXED = [
    (r"伴奏\s*(?:很|更|再)?(?:清淡|淡一点|淡一點|淡|light)", "light"),
    (r"伴奏\s*(?:丰富|豐富|饱满|飽滿|满编|滿編|厚实|厚實|满|滿|rich|full)", "rich"),
    # 倒装自然说法(2026-12-27): 饱满点的伴奏/清淡一点的伴奏/厚实的伴奏
    (r"(?:清淡|淡一点|淡一點|轻柔|輕柔|简单|簡單)(?:点|一點|一点)?的?伴奏", "light"),
    (r"(?:饱满|飽滿|丰富|豐富|满编|滿編|厚实|厚實|大气|大氣)(?:点|一點|一点)?的?伴奏", "rich"),
    (r"(?:light|rich|full)\s+accompaniment", None),  # 英文占位, 下方单独判
]
_DENSITY_BARE = [
    (r"清淡|淡一点|淡一點|伴奏淡", "light"),
    (r"丰富|豐富|满编|滿編|伴奏满|伴奏滿", "rich"),
]

def extract_density(arg):
    """摘伴奏密度选项, 返回 (density_or_None, 剩余参数)。
    density: 'light' 清淡 / 'rich' 丰富。"""
    arg = (arg or "").strip()
    # 英文: light/rich/full accompaniment
    m = re.search(r"\b(light|rich|full)\s+accompaniment\b", arg, re.I)
    if m:
        rest = (arg[:m.start()] + " " + arg[m.end():]).strip(" ，,、")
        return ("light" if m.group(1).lower() == "light" else "rich",
                re.sub(r"\s+", " ", rest))
    # 带伴奏前缀: 任何位置, 粘连也认; 同位置取最早出现
    best = None
    for pat, val in _DENSITY_PREFIXED[:4]:
        m = re.search(pat, arg, re.I)
        if m and (best is None or m.start() < best[0].start()):
            best = (m, val)
    if best:
        m, val = best
        rest = (arg[:m.start()] + " " + arg[m.end():]).strip(" ，,、")
        return val, re.sub(r"\s+", " ", rest)
    # 裸别名: 只摘开头/结尾(开头后跟「的」多半是主题修饰, 不摘)
    for pat, val in _DENSITY_BARE:
        m = re.match(rf"(?:{pat})(?![的之])[\s，,、]*", arg)
        if m and arg[m.end():].strip():
            return val, arg[m.end():].strip(" ，,、")
        m = re.search(rf"[\s，,、]*(?:{pat})\s*$", arg)
        if m and arg[:m.start()].strip():
            return val, arg[:m.start()].strip(" ，,、")
        # 整段就是裸别名(/编曲 清淡): 当选项, 主题为空随意发挥
        if re.fullmatch(pat, arg):
            return val, ""
    return None, arg

# 选音源(2026-12-27 锐锐批准): /编曲 认「音源 GeneralUser」
# 「音源 FluidR3」, 大小写/别名宽松(generaluser/fluid 等);
# 不写走默认 GeneralUser。唱歌带伴奏同样认(见 sing.py)。
# 裸 generaluser/fluidr3 也认; 裸 fluid 可能是主题词, 须带
# 「音源/soundfont」前缀才摘。
_SOUNDFONT_ALIASES = [
    (r"general\s*user(?:\s*gs)?|generaluser", "generaluser"),
    (r"fluid\s*r3|fluidr3", "fluidr3"),
    (r"fluid", "fluidr3"),
]

def extract_soundfont(arg):
    """摘选音源选项, 返回 ('generaluser'|'fluidr3'|None, 剩余参数)。"""
    arg = (arg or "").strip()
    # 带前缀: 音源/音色库/soundfont + 别名, 任何位置
    for pat, val in _SOUNDFONT_ALIASES:
        m = re.search(rf"(?:音源|音色库|音色庫|soundfont)\s*[:：]?\s*(?:{pat})\b",
                      arg, re.I)
        if m:
            rest = (arg[:m.start()] + " " + arg[m.end():]).strip(" ，,、")
            return val, re.sub(r"\s+", " ", rest)
    # 裸别名: 只认 distinctive 的 generaluser/fluidr3 整词
    for pat, val in _SOUNDFONT_ALIASES[:2]:
        m = re.search(rf"(?<![A-Za-z])(?:{pat})(?![A-Za-z])", arg, re.I)
        if m:
            rest = (arg[:m.start()] + " " + arg[m.end():]).strip(" ，,、")
            return val, re.sub(r"\s+", " ", rest)
    return None, arg

def parse_arg(arg):
    """返回 (style_key_or_None, lead_(program,name)_or_None, theme)"""
    style, lead, theme, _density, _sf = parse_arg_full(arg)
    return style, lead, theme

def parse_arg_full(arg):
    """返回 (style, lead, theme, density_or_None, soundfont_or_None)"""
    arg = (arg or "").strip()
    soundfont, arg = extract_soundfont(arg)
    density, arg = extract_density(arg)
    style, arg = _extract_earliest(arg, STYLE_ALIASES, "风格|風格|版|风|風")
    lead, arg = _extract_earliest(arg, LEAD_ALIASES, "主音色|版")
    # 风格/音色摘完后主题首尾若还剩裸密度词(如「8bit 清淡 雨夜」
    # 密度在中间靠风格词后), 再摘一次首尾裸词
    if density is None:
        density, arg = extract_density(arg.strip(" ，,、"))
    return style, lead, arg.strip(" ，,、"), density, soundfont

def auto_style(theme):
    # 加权打分: 弱规则每命中+1, 强题材加权, 多线索不被先命中带偏
    # (如「雨夜的夜店」夜店4分 vs 雨夜4+夜1, 仍偏抒情需看全句)。
    scores = {k: 0 for k in STYLES}
    for pat, key in AUTO_RULES:
        if re.search(pat, theme, re.I):
            scores[key] += 1
    for pat, key, w in AUTO_WEIGHTS:
        if re.search(pat, theme, re.I):
            scores[key] += w
    best = max(STYLES, key=lambda k: scores[k])
    if scores[best] > 0:
        return best
    keys = list(STYLES)
    return keys[int(hashlib.sha256(theme.encode()).hexdigest(), 16) % len(keys)]

# 描述情绪 -> 风格倾向(没显式风格、场景规则也没命中时用)
MOOD_STYLE = {"cheerful": "electronic", "lively": "electronic",
              "fast": "electronic", "fiery": "rock", "tense": "rock",
              "sad": "ballad", "lonely": "ballad", "calm": "ballad",
              "lyrical": "ballad", "gentle": "ballad", "relaxed": "jazz",
              "romantic": "ballad", "dreamy": "ballad", "cute": "chiptune",
              "slow": "ballad", "steady": "jazz"}

# ---------------- 编曲参考学习 (2026-12-27) ----------------
# 唱现有歌找的 MIDI 缓存 (data/midi_cache/, 不上仓) 只提取聚合
# 风格特征沉淀成模板参数: 配器组合频次/伴奏密度/切分比例/速度
# 与调式分布/贝斯根音走向间隔/段落密度曲线。只存统计量, 不存
# 任何音符序列/歌名/链接, 生成时借鉴结构参数, 主旋律仍按主题
# 种子现编, 不复制缓存旋律。质量门槛: 先过 sing.accompaniment_
# quality (strikes>=3 跳过), 单轨无伴奏/点缀轨/机械重复也跳过,
# 本身差劲的 MIDI 不进模板特征。无缓存/合格样本<2 时返回 None,
# 编曲走原模板不变 (纯本地抄作业无缓存也能跑)。
def _ref_cache_dir():
    for cand in (os.environ.get("MIDI_CACHE_DIR"),
                 os.path.join(DATA, "midi_cache"),
                 os.path.join(BASE, "data", "midi_cache")):
        if cand and os.path.isdir(os.path.join(cand, "files")):
            return cand
    return None

def _ref_median(vals, default=0):
    vals = sorted(vals)
    if not vals:
        return default
    n = len(vals)
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


def _ref_melody_stats(notes):
    """主旋律聚合特征 (2026-12-27 唱歌现编参考): 音程走向分布/
    节奏型/乐句长度/音域/重复变奏结构。只出统计量, 音符序列
    看完即弃; 重复判定只在内存里比对间隔元组, 不落盘。"""
    notes = sorted([n for n in notes if n.get("ch") != 9],
                   key=lambda n: n["start"])
    if len(notes) < 16:
        return None
    ivs = [b["pitch"] - a["pitch"] for a, b in zip(notes, notes[1:])]
    n_iv = len(ivs) or 1
    iv_hist = {}
    for iv in ivs:
        k = max(-12, min(12, iv))
        iv_hist[k] = iv_hist.get(k, 0) + 1
    pitches = [n["pitch"] for n in notes]
    mean_p = sum(pitches) / len(pitches)
    # 乐句: 间隔>0.75拍断句
    phrases, cur = [], [notes[0]]
    for a, b in zip(notes, notes[1:]):
        if b["start"] - (a["start"] + a["dur"]) > 0.75:
            phrases.append(cur); cur = [b]
        else:
            cur.append(b)
    phrases.append(cur)
    phrases = [p for p in phrases if len(p) >= 3]
    # 重复变奏: 间隔序列与前句全同=重复, 前3间隔同后不同=变奏
    seqs = [tuple(b["pitch"] - a["pitch"] for a, b in zip(p, p[1:]))
            for p in phrases]
    rep = var = 0
    for i, sq in enumerate(seqs):
        if sq in seqs[:i]:
            rep += 1
        elif any(len(sq) >= 3 and len(o) >= 3 and sq[:3] == o[:3]
                 for o in seqs[:i]):
            var += 1
    n_ph = len(seqs) or 1
    dur_buckets = [0.25, 0.5, 0.75, 1.0, 1.5, 2.0]
    dur_hist = [0] * (len(dur_buckets) + 1)
    for n in notes:
        for i, cap in enumerate(dur_buckets):
            if n["dur"] <= cap + 0.06:
                dur_hist[i] += 1; break
        else:
            dur_hist[-1] += 1
    signs = [1 if iv > 0 else -1 for iv in ivs if iv]
    return {
        "interval_hist": iv_hist,
        "step_ratio": round(sum(1 for iv in ivs if 0 < abs(iv) <= 2)
                            / n_iv, 3),
        "leap_ratio": round(sum(1 for iv in ivs if abs(iv) >= 5)
                            / n_iv, 3),
        "repeat_note_ratio": round(sum(1 for iv in ivs if iv == 0)
                                   / n_iv, 3),
        "direction_change_ratio": round(
            sum(1 for a, b in zip(signs, signs[1:]) if a != b)
            / max(1, len(signs) - 1), 3),
        "range_semitones": max(pitches) - min(pitches),
        "pitch_std": round((sum((p - mean_p) ** 2 for p in pitches)
                            / len(pitches)) ** 0.5, 2),
        "dur_hist": [round(c / len(notes), 3) for c in dur_hist],
        "offbeat_ratio": round(sum(
            1 for n in notes if abs(n["start"] % 1 - 0.5) < 0.06)
            / len(notes), 3),
        "phrase_notes_median": _ref_median([len(p) for p in phrases]),
        "phrase_beats_median": round(_ref_median(
            [p[-1]["start"] + p[-1]["dur"] - p[0]["start"]
             for p in phrases]), 2),
        "phrase_repeat_ratio": round(rep / n_ph, 3),
        "phrase_variation_ratio": round(var / n_ph, 3),
    }

def _ref_file_stats(path):
    """单份 MIDI 聚合统计 + 质量门槛。返回 (stats|None, skip_reason)。
    stats 只含计数/中位数/直方图, 音符序列看完即弃不留存。"""
    try:
        import sing as _sing
        parsed = _sing.parse_midi(path)
    except Exception as e:
        return None, f"解析失败({type(e).__name__})"
    tracks = parsed["tracks"]
    got = _sing.pick_melody_track(tracks, os.path.basename(path))
    mel_idx = got[0] if got else -1
    quality = _sing.accompaniment_quality(tracks, mel_idx)
    nonempty = [t for t in tracks if t["notes"]]
    if len(nonempty) <= 1:
        return None, "单轨无伴奏"
    if not quality["ok"]:  # strikes>=3
        return None, "伴奏质量不合格 strikes=%d: %s" % (
            quality["strikes"], "/".join(quality["reasons"]) or "无伴奏")
    m = quality["metrics"]
    if m.get("nondrum_tracks", 0) <= 1 and m.get("density_per_beat", 0) < 2:
        return None, "伴奏只有点缀轨"
    if m.get("top_pitch_share", 0) >= 0.6:
        return None, "机械重复(单音占比过高)"
    if m.get("density_per_beat", 0) < 0.8:
        return None, "伴奏太稀"
    acc = [t for i, t in enumerate(tracks)
           if i != mel_idx and t["notes"]]
    notes = [n for t in acc for n in t["notes"] if n["ch"] != 9]
    drums = [n for t in acc for n in t["notes"] if n["ch"] == 9]
    if not notes:
        return None, "没有非鼓伴奏音符"
    span = max(n["start"] + n["dur"] for n in notes + drums) or 1
    programs = {}
    for t in acc:
        for ch, prog in (t.get("programs") or {}).items():
            if ch != 9:
                programs[prog] = programs.get(prog, 0) + len(t["notes"])
    pc_hist = [0] * 12
    for n in notes:
        pc_hist[n["pitch"] % 12] += 1
    # 贝斯根音走向: 每小节最低音的音级间隔直方图 (只记间隔计数)
    bar_root = {}
    for n in notes:
        bar = int(n["start"] // 4)
        if bar not in bar_root or n["pitch"] < bar_root[bar]:
            bar_root[bar] = n["pitch"]
    roots = [bar_root[b] % 12 for b in sorted(bar_root)]
    transitions = {}
    for a, b in zip(roots, roots[1:]):
        iv = (b - a) % 12
        transitions[iv] = transitions.get(iv, 0) + 1
    # 段落密度曲线: 全曲四等分各段伴奏音符密度 (归一化)
    quarters = [0, 0, 0, 0]
    for n in notes:
        quarters[min(3, int(n["start"] / span * 4))] += 1
    qmax = max(quarters) or 1
    # 调式粗判: 大调/小调音阶音级覆盖占比 (聚合, 不记具体调)
    total_pc = sum(pc_hist) or 1
    def _scale_share(steps):
        return max(sum(pc_hist[(r + s) % 12] for s in steps) / total_pc
                   for r in range(12))
    major_share = _scale_share([0, 2, 4, 5, 7, 9, 11])
    minor_share = _scale_share([0, 2, 3, 5, 7, 8, 10])
    return {
        "bpm": parsed.get("bpm") or 120,
        "density": len(notes) / span,
        "drum_density": len(drums) / span,
        "offbeat": sum(1 for n in notes
                       if abs(n["start"] % 1 - 0.5) < 0.06) / len(notes),
        "dur_median": _ref_median([n["dur"] for n in notes], 0.5),
        "programs": programs,
        "pc_hist": [round(c / total_pc, 4) for c in pc_hist],
        "transitions": transitions,
        "section_curve": [round(q / qmax, 3) for q in quarters],
        "acc_tracks": len(acc),
        "minor_lean": round(minor_share - major_share, 3),
        "strikes": quality["strikes"],
        "melody": _ref_melody_stats(
            tracks[mel_idx]["notes"]
            if 0 <= mel_idx < len(tracks) else []),
    }, None

def extract_reference_profile(cache_dir=None):
    """扫 MIDI 缓存提取聚合特征。合格样本<2 返回 None (防单曲照抄)。
    返回 profile 只含统计量 + 跳过计数/原因汇总, 无歌名无序列。"""
    cache_dir = cache_dir or _ref_cache_dir()
    if not cache_dir:
        return None
    files_dir = os.path.join(cache_dir, "files")
    seen_hash, stats_list, skipped = set(), [], []
    for name in sorted(os.listdir(files_dir)):
        if not name.lower().endswith((".mid", ".midi")):
            continue
        path = os.path.join(files_dir, name)
        try:
            digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
        except Exception:
            continue
        if digest in seen_hash:
            skipped.append("重复文件去重")
            continue
        seen_hash.add(digest)
        stats, reason = _ref_file_stats(path)
        if stats is None:
            skipped.append(reason)
        else:
            stats_list.append(stats)
    if len(stats_list) < 2:
        return None
    prog_hist, trans_hist = {}, {}
    for s in stats_list:
        for p, c in s["programs"].items():
            prog_hist[p] = prog_hist.get(p, 0) + c
        for iv, c in s["transitions"].items():
            trans_hist[iv] = trans_hist.get(iv, 0) + c
    top_progs = sorted(prog_hist.items(), key=lambda kv: -kv[1])[:12]
    skip_reasons = {}
    for r in skipped:
        skip_reasons[r] = skip_reasons.get(r, 0) + 1
    mels = [s["melody"] for s in stats_list if s.get("melody")]
    melody = None
    if len(mels) >= 2:
        iv_hist = {}
        for m in mels:
            for k, c in m["interval_hist"].items():
                iv_hist[k] = iv_hist.get(k, 0) + c
        iv_total = sum(iv_hist.values()) or 1
        melody = {
            "samples": len(mels),
            "interval_hist": {str(k): round(c / iv_total, 4)
                              for k, c in sorted(iv_hist.items())},
            **{key: round(_ref_median([m[key] for m in mels]), 3)
               for key in ("step_ratio", "leap_ratio",
                           "repeat_note_ratio",
                           "direction_change_ratio", "range_semitones",
                           "pitch_std", "offbeat_ratio",
                           "phrase_notes_median", "phrase_beats_median",
                           "phrase_repeat_ratio",
                           "phrase_variation_ratio")},
            "dur_hist": [round(_ref_median(
                [m["dur_hist"][i] for m in mels]), 3) for i in range(7)],
        }
    return {
        "version": 2,
        "samples_used": len(stats_list),
        "samples_skipped": len(skipped),
        "skip_reasons": skip_reasons,
        "bpm_median": round(_ref_median([s["bpm"] for s in stats_list]), 1),
        "density_median": round(_ref_median(
            [s["density"] for s in stats_list]), 2),
        "drum_density_median": round(_ref_median(
            [s["drum_density"] for s in stats_list]), 2),
        "offbeat_ratio": round(_ref_median(
            [s["offbeat"] for s in stats_list]), 3),
        "note_dur_median": round(_ref_median(
            [s["dur_median"] for s in stats_list]), 3),
        "acc_tracks_median": _ref_median(
            [s["acc_tracks"] for s in stats_list]),
        "minor_lean_median": round(_ref_median(
            [s["minor_lean"] for s in stats_list]), 3),
        "program_hist": {str(p): c for p, c in top_progs},
        "root_transition_hist": {str(k): v for k, v in
                                 sorted(trans_hist.items())},
        "section_curve": [round(_ref_median(
            [s["section_curve"][i] for s in stats_list]), 3)
            for i in range(4)],
        "pc_hist": [round(_ref_median(
            [s["pc_hist"][i] for s in stats_list]), 4) for i in range(12)],
        "melody": melody,
    }


def _bundled_template_profile():
    """上仓的聚合统计模板 (data/arrange_reference_template.json):
    只统计量无音符序列/歌名/链接, 抄作业无缓存也能用;
    本地有合格缓存时重提取覆盖它。"""
    for cand in (os.path.join(DATA, "arrange_reference_template.json"),
                 os.path.join(BASE, "data",
                              "arrange_reference_template.json"),
                 os.path.join(os.path.dirname(BASE), "data",
                              "arrange_reference_template.json")):
        try:
            prof = json.load(open(cand, encoding="utf-8"))
            if isinstance(prof, dict) and prof.get("version", 0) >= 2:
                return prof
        except Exception:
            continue
    return None


def refresh_reference_profile():
    """强制重提取参考特征 (每周插件数据更新流程调用, /更新 参考特征):
    新缓存合格自动进特征、差的跳过; 无合格样本回退上仓模板。
    返回版本/样本数摘要可查。"""
    cache_dir = _ref_cache_dir()
    profile = extract_reference_profile(cache_dir) if cache_dir else None
    source = "local-cache" if profile else "bundled-template"
    if profile is None:
        profile = _bundled_template_profile()
    if profile and source == "local-cache":
        try:
            files_dir = os.path.join(cache_dir, "files")
            fingerprint = hashlib.sha256("|".join(
                f"{n}:{os.path.getsize(os.path.join(files_dir, n))}:"
                f"{int(os.path.getmtime(os.path.join(files_dir, n)))}"
                for n in sorted(os.listdir(files_dir))).encode()).hexdigest()
            os.makedirs(DATA, exist_ok=True)
            path = os.path.join(DATA, "arrange_reference.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"fingerprint": fingerprint, "profile": profile},
                          f, ensure_ascii=False)
            os.chmod(path, 0o600)
            _REF_PROFILE_CACHE.update(key=fingerprint, profile=profile)
        except Exception:
            pass
    if not profile:
        return {"ok": False, "error": "无合格缓存且无上仓模板"}
    return {"ok": True, "source": source,
            "version": profile.get("version"),
            "samples_used": profile.get("samples_used"),
            "samples_skipped": profile.get("samples_skipped"),
            "skip_reasons": profile.get("skip_reasons"),
            "melody_samples": (profile.get("melody") or {}).get("samples")}


def export_reference_template(path=None):
    """把当前聚合特征导出为上仓模板 (只统计量, 脱敏自查)。"""
    profile = load_reference_profile()
    if not profile:
        return {"ok": False, "error": "无参考特征可导出"}
    banned = {"title", "titles", "notes", "sequence", "source_url",
              "file", "fingerprint"}
    assert not (banned & set(profile))
    assert not (banned & set(profile.get("melody") or {}))
    path = path or os.path.join(DATA, "arrange_reference_template.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(profile, f, ensure_ascii=False, indent=1)
    return {"ok": True, "path": path, "version": profile.get("version"),
            "samples_used": profile.get("samples_used"),
            "melody_samples": (profile.get("melody") or {}).get("samples")}

_REF_PROFILE_CACHE = {"key": None, "profile": None}
def load_reference_profile():
    """读/生成 data/arrange_reference.json (0600, 只统计量不上仓)。
    缓存文件增减后按指纹自动重提取。无缓存返回 None。"""
    cache_dir = _ref_cache_dir()
    if not cache_dir:
        return _bundled_template_profile()
    files_dir = os.path.join(cache_dir, "files")
    try:
        fingerprint = hashlib.sha256("|".join(
            f"{n}:{os.path.getsize(os.path.join(files_dir, n))}:"
            f"{int(os.path.getmtime(os.path.join(files_dir, n)))}"
            for n in sorted(os.listdir(files_dir))).encode()).hexdigest()
    except Exception:
        return _bundled_template_profile()
    if _REF_PROFILE_CACHE["key"] == fingerprint:
        return _REF_PROFILE_CACHE["profile"]
    profile_path = os.path.join(DATA, "arrange_reference.json")
    profile = None
    try:
        saved = json.load(open(profile_path, encoding="utf-8"))
        if saved.get("fingerprint") == fingerprint and \
                (saved.get("profile") or {}).get("version", 0) >= 2:
            profile = saved.get("profile")
    except Exception:
        pass
    if profile is None:
        profile = extract_reference_profile(cache_dir)
        try:
            os.makedirs(DATA, exist_ok=True)
            with open(profile_path, "w", encoding="utf-8") as f:
                json.dump({"fingerprint": fingerprint, "profile": profile},
                          f, ensure_ascii=False)
            os.chmod(profile_path, 0o600)
        except Exception:
            pass
    if profile is None:
        profile = _bundled_template_profile()
    _REF_PROFILE_CACHE.update(key=fingerprint, profile=profile)
    return profile

def _ref_weighted_choice(rng, items, weights):
    total = sum(weights) or 1
    pick = rng.random() * total
    for item, w in zip(items, weights):
        pick -= w
        if pick <= 0:
            return item
    return items[-1]

# ---------------- 编曲引擎 ----------------
def compose(style_key, theme, lead_program=None, ai_notes=None, bpm_delta=0,
            density=None, reference=True, reference_profile=None):
    """返回 (tracks, bpm, bars)。tracks: [{channel, program, notes:[(start_beat, dur, pitch, vel)]}]
    bpm_delta: 描述修饰词调速(欢快+10/慢一点-12, 见 desc_title)。
    density: 'light' 伴奏清淡(减薄突出旋律, 显式写才用)/
    'rich' 伴奏丰富(满编); None=默认丰富(点名原曲也丰富, 2026-12-25
    实测丰富版优于清淡版, 关键是节奏对齐+旋律突出而非伴奏减薄)。"""
    if density not in ("light", "rich"):
        density = "rich"
    st = STYLES[style_key]
    bpm = max(50, min(180, st["bpm"] + int(bpm_delta or 0)))
    bars = max(12, min(24, round(42 * bpm / 240)))
    bars -= bars % 4
    seed = int(hashlib.sha256(f"{theme}|{style_key}".encode()).hexdigest()[:12], 16)
    rng = random.Random(seed)
    # 参考学习: 聚合特征只调伴奏参数 (配器权重/密度/切分/进行偏好/
    # 段落力度), 独立种子不扰动主旋律生成; 无缓存走原模板。
    ref = reference_profile if reference_profile is not None else (
        load_reference_profile() if reference else None)
    rng_ref = random.Random(seed ^ 0x5EED)
    if ref and not bpm_delta:
        bpm = max(50, min(180, bpm + max(-6, min(6, round(
            (ref.get("bpm_median", bpm) - bpm) * 0.15)))))
        bars = max(12, min(24, round(42 * bpm / 240)))
        bars -= bars % 4
    scale, root = st["scale"], st["root"]
    progs = STYLE_PROGS.get(style_key) or [st["prog"]]
    prog_start = rng.randrange(len(progs))  # 本首起始进行(种子抽选)
    if ref:
        trans = {int(k): v for k, v in
                 (ref.get("root_transition_hist") or {}).items()}
        def _prog_score(p):
            roots = [c[0] % 12 for c in p]
            return 1 + sum(trans.get((b - a) % 12, 0)
                           for a, b in zip(roots, roots[1:] + roots[:1])) / 50
        prog_start = _ref_weighted_choice(
            rng_ref, list(range(len(progs))),
            [_prog_score(p) for p in progs])
    prog = progs[prog_start]
    if ref:
        hist = {int(k): v for k, v in (ref.get("program_hist") or {}).items()}
        programs = {}
        for k, v in (STYLE_PROGRAMS.get(style_key) or {}).items():
            rng.choice(v)  # 保持主种子序列不变, 主旋律不受参考影响
            programs[k] = _ref_weighted_choice(
                rng_ref, v, _program_weights(style_key, k, v, hist))
    else:
        # 降权池走独立种子加权抽, 主种子序列/主旋律不受影响
        rng_w = random.Random(seed ^ 0xACE)
        programs = {}
        for k, v in (STYLE_PROGRAMS.get(style_key) or {}).items():
            rng.choice(v)  # 保持主种子序列不变
            programs[k] = _ref_weighted_choice(
                rng_w, v, _program_weights(style_key, k, v))
    melody, chords, bass, arp, drums = [], [], [], [], []

    def scale_note(idx):
        octv, i = divmod(idx, len(scale))
        return root + scale[i] + 12 * octv

    # 主旋律: 动机(2小节) -> 变奏 -> 副歌抬升(后半段+2度) -> 收尾落主音
    motif = []
    idx = rng.randrange(2, 5)
    # 每风格动机跳进性格: 摇滚/8bit/电子跳, 抒情/中国风稳, 爵士切分跳
    steps_pool = {
        "rock": [-3, -2, -1, 0, 1, 2, 3, 2],
        "chiptune": [-2, -1, 0, 1, 2, 3, -2],
        "electronic": [-2, -1, 0, 1, 2, 2, -1],
        "jazz": [-2, -1, -1, 0, 1, 2, 3],
        "ballad": [-1, -1, 0, 1, 1, 2],
        "guofeng": [-1, -1, 0, 1, 1, 2, -2],
        "gufeng": [-1, -1, 0, 1, 1, -2],
        "erge": [-2, -1, 0, 1, 2, 2, -1],
        "pop": [-2, -1, 0, 1, 1, 2, 2],
    }.get(style_key, [-2, -1, -1, 0, 1, 1, 2])
    for bar in range(2):
        rhythm = rng.choice(st["rhythm"])
        beat = 0.0
        for dur in rhythm:
            idx = max(0, min(len(scale) + 3, idx + rng.choice(steps_pool)))
            motif.append((bar * 4 + beat, dur, idx))
            beat += dur
    if ai_notes:
        beat = 0.0
        for pitch, dur in ai_notes:
            if pitch:
                melody.append((beat, float(dur), int(pitch), 100))
            beat += float(dur)
        bars = max(4, int((beat + 3.99) // 4))
        bars += (4 - bars % 4) % 4
    else:
        # 段落变奏(2026-12-22): 每4小节一段, 段段不同——
        # 主歌原动机/副歌抬升+加密/桥段稀疏降区/尾段变奏收束,
        # 变奏手法种子抽: 移调、倒影、节奏拉伸、音符增删。
        section_kind = {}
        for sec in range((bars + 3) // 4):
            if sec == 0:
                section_kind[sec] = "verse"
            elif sec == 1 and bars >= 12:
                section_kind[sec] = "chorus"
            elif sec == (bars + 3) // 4 - 1:
                section_kind[sec] = "outro"
            else:
                section_kind[sec] = rng.choice(
                    ["verse_var", "chorus", "bridge", "verse_var"])
        for bar in range(bars):
            section = bar // 4
            kind = section_kind[section]
            lift = 2 if kind == "chorus" else (-1 if kind == "bridge" else 0)
            bar_notes = [(s, d, i) for (s, d, i) in motif
                         if bar % 2 * 4 <= s < bar % 2 * 4 + 4]
            for pos, (s, d, i) in enumerate(bar_notes):
                if kind == "bridge" and pos % 2 == 1 and rng.random() < 0.6:
                    continue  # 桥段稀疏: 抽掉一半音
                var = 0
                if kind in ("verse_var", "outro", "chorus"):
                    var = rng.choice([0, 0, 1, -1, 2, -2])
                if kind == "verse_var" and rng.random() < 0.25:
                    var = -var  # 偶尔倒影感
                dur = d * 0.92
                if kind == "bridge":
                    dur = min(3.5, d * rng.choice([1.5, 2.0]))
                elif kind == "chorus" and rng.random() < 0.3:
                    dur = d * 0.5  # 副歌加密感: 短音
                vel = 96 + (10 if kind == "chorus" else
                            -12 if kind == "bridge" else 0) \
                    + rng.randrange(-6, 7)
                melody.append((bar * 4 + (s - bar % 2 * 4), dur,
                               scale_note(max(0, i + lift + var)), vel))
                if kind == "chorus" and rng.random() < 0.25:
                    # 副歌加花: 主音后跟一个邻音
                    melody.append((bar * 4 + (s - bar % 2 * 4) + d * 0.5,
                                   d * 0.4,
                                   scale_note(max(0, i + lift + var + 1)),
                                   vel - 14))
        # 收尾: 最后一音落主音拖长
        if melody:
            s, d, p, v = melody[-1]
            melody[-1] = (s, max(d, 2.0), root, 100)

    # pattern 变体种子: 和弦切分/贝斯走向/琶音方向每首不同
    chord_pat = rng.randrange(3)
    bass_pat = rng.randrange(3)
    arp_dir = rng.choice([1, 1, -1])  # 琶音上行/下行
    ref_density = (ref or {}).get("density_median", 0)
    ref_offbeat = (ref or {}).get("offbeat_ratio", 0)
    ref_curve = (ref or {}).get("section_curve") or [1, 1, 1, 1]
    if ref:
        # 切分多 -> 偏切分型; 密度高 -> 贝斯走向偏活跃型
        chord_pat = _ref_weighted_choice(
            rng_ref, [0, 1, 2], [1, 1 + ref_offbeat * 4, 1 + ref_offbeat * 2])
        bass_pat = _ref_weighted_choice(
            rng_ref, [0, 1, 2], [1, 1 + ref_density / 3, 1 + ref_density / 4])
    for bar in range(bars):
        # 进行按段落轮换: 每4小节换下一套进行(副歌换进行感)
        cur_prog = progs[(prog_start + bar // 4) % len(progs)]
        croot, intervals = cur_prog[bar % len(cur_prog)]
        # 和弦: 整小节垫底(电子/8bit 切分, 爵士 comping)
        if style_key in ("electronic", "chiptune"):
            beats = [(0, 1, 2, 3), (0, 0.5, 2, 2.5), (0, 1.5, 2, 3.5)][chord_pat]
            for beat in beats:
                for iv in intervals:
                    chords.append((bar * 4 + beat, 0.45, croot + 12 + iv, 62))
        elif style_key == "jazz":
            beats = [(0, 1.5, 2.5), (0, 2, 3.5), (0.5, 1.5, 3)][chord_pat]
            for beat in beats:
                for iv in intervals:
                    chords.append((bar * 4 + beat, 0.7, croot + 12 + iv, 66))
        elif style_key == "rock":
            for beat in (0, 2):
                for iv in intervals:
                    chords.append((bar * 4 + beat, 1.8, croot + 12 + iv, 78))
        elif ref and ref_offbeat >= 0.2:
            # 参考切分: 整小节垫底改切分和弦 hits (借鉴节奏密度,
            # 和弦音仍是本首进行, 不复制缓存音符)
            for beat, dur in ((0, 1.4), (1.5, 0.9), (2.5, 1.4)):
                for iv in intervals:
                    chords.append((bar * 4 + beat, dur,
                                   croot + 12 + iv, 60))
        else:
            for iv in intervals:
                chords.append((bar * 4, 3.9, croot + 12 + iv, 58))
        # 贝斯
        if style_key == "jazz":  # walking
            walk = [0, 4, 7, 11]
            for i, beat in enumerate((0, 1, 2, 3)):
                bass.append((bar * 4 + beat, 0.9, croot + walk[i % 4], 88))
        elif style_key in ("electronic", "chiptune"):
            for beat in [x * 0.5 for x in range(8)]:
                extra = [0, 12 if beat in (1.5, 3.5) else 0,
                         7 if beat == 3.5 else 0][bass_pat]
                bass.append((bar * 4 + beat, 0.42, croot + extra, 92))
        elif style_key == "rock":
            for beat in [x * 0.5 for x in range(8)]:
                extra = [12 if beat == 3.5 else 0,
                         7 if beat in (2.5, 3.5) else 0,
                         12 if beat in (0.5, 3.5) else 0][bass_pat]
                bass.append((bar * 4 + beat, 0.45, croot + extra, 90))
        else:
            bass.append((bar * 4, 1.9, croot, 84))
            second = [7, 4, 12][bass_pat]
            bass.append((bar * 4 + 2, 1.9, croot + second, 80))
            if ref and ref_density >= 3:
                # 参考密度高: 贝斯加弱拍经过音 (根音/五度, 本首和弦内)
                bass.append((bar * 4 + 1.5, 0.45, croot + 7, 66))
                bass.append((bar * 4 + 3.5, 0.45, croot + 12, 62))
        # 琶音
        if style_key in ("guofeng", "gufeng", "ballad", "electronic", "chiptune", "pop", "erge"):
            steps = 8 if style_key not in ("ballad", "gufeng") else 4
            if ref and ref_density >= 4:
                steps = 16 if style_key != "ballad" else 8
            elif ref and ref_density >= 2.5 and style_key == "ballad":
                steps = 8
            seq = list(range(steps))
            if arp_dir < 0:
                seq = seq[::-1]
            for pos, i in enumerate(seq):
                iv = intervals[i % len(intervals)] + (12 if i >= len(intervals) else 0)
                arp.append((bar * 4 + pos * (4 / steps), 4 / steps * 0.9,
                            croot + 24 + iv, 52))
        # 鼓 (GM: 36底鼓 38军鼓 42闭镲 46开镲 51叮叮镲)
        dk = st["drums"]
        if dk == "soft":
            drums += [(bar * 4, 0.1, 36, 70), (bar * 4 + 2, 0.1, 38, 60)]
            drums += [(bar * 4 + b, 0.05, 42, 38) for b in (0, 1, 2, 3)]
        elif dk == "rock":
            drums += [(bar * 4 + b, 0.1, 36, 105) for b in (0, 2)]
            drums += [(bar * 4 + b, 0.1, 38, 100) for b in (1, 3)]
            drums += [(bar * 4 + b * 0.5, 0.05, 42, 70) for b in range(8)]
        elif dk == "dance":
            drums += [(bar * 4 + b, 0.1, 36, 110) for b in (0, 1, 2, 3)]
            drums += [(bar * 4 + b, 0.1, 38, 95) for b in (1, 3)]
            drums += [(bar * 4 + b + 0.5, 0.05, 46, 65) for b in (0, 1, 2, 3)]
        elif dk == "jazz":
            drums += [(bar * 4 + b, 0.05, 51, 72) for b in (0, 1, 2, 3)]
            drums += [(bar * 4 + b + 0.67, 0.05, 51, 50) for b in (0, 2)]
            drums += [(bar * 4 + b, 0.1, 36, 55) for b in (0, 2)]
            drums += [(bar * 4 + b, 0.05, 42, 60) for b in (1, 3)]
        elif dk == "chip":
            drums += [(bar * 4 + b, 0.08, 36, 95) for b in (0, 2)]
            drums += [(bar * 4 + b, 0.08, 38, 90) for b in (1, 3)]
            drums += [(bar * 4 + b * 0.5, 0.04, 42, 55) for b in range(8)]
        if bar % 4 == 3 and dk in ("rock", "dance", "chip", "jazz"):
            # 段落末小节鼓 fill: 军鼓滚奏收尾
            drums += [(bar * 4 + 3 + i * 0.25, 0.06, 38, 70 + i * 8)
                      for i in range(4)]

    if ref:
        # 段落密度曲线 -> 伴奏力度起伏 (只调力度, 不动音符)
        def _curve_vel(notes, base=1.0):
            out = []
            for (s0, d0, p0, v0) in notes:
                q = min(3, int(s0 / max(bars * 4, 1) * 4))
                out.append((s0, d0, p0, max(20, min(120, round(
                    v0 * (0.82 + 0.3 * ref_curve[q]) * base)))))
            return out
        chords, bass, arp = _curve_vel(chords), _curve_vel(bass), _curve_vel(arp)
        if (ref.get("drum_density_median") or 0) >= 1:
            drums = _curve_vel(drums, 1.05)
    chords, chord_filter = _tame_rock_chords(
        style_key, programs.get("chord", st["chord"]), chords)
    if density == "light":
        # 伴奏清淡(2026-12-25 定版, 显式写才用; 默认丰富):
        # 通用伴奏太满会盖住主旋律, 减薄突出旋律——和弦只留每2拍
        # 一下并降音量, 琶音只留整拍弱音, 贝斯只留整拍, 鼓整体
        # 压低, 主旋律音量抬升。主旋律音符/时值原样保留不量化。
        # density='rich'(默认)满编不减薄, ai_notes 也照满编,
        # 只靠下方旋律音量抬升保证突出。
        chords = [(s, d, p, 38) for (s, d, p, v) in chords
                  if abs(s % 2) < 1e-6]
        arp = [(s, d, p, 26) for (s, d, p, v) in arp
               if abs(s % 1) < 1e-6]
        bass = [(s, d, p, 72) for (s, d, p, v) in bass
                if abs(s % 1) < 1e-6]
        drums = [(s, d, p, max(20, int(v * 0.65))) for (s, d, p, v) in drums
                 if abs(s % 1) < 1e-6]  # 鼓只留整拍并压低
        melody = [(s, d, p, 112) for (s, d, p, v) in melody]
    elif ai_notes:
        # 点名原曲丰富版(默认): 伴奏满编, 主旋律音量抬升保证认得出
        melody = [(s, d, p, 112) for (s, d, p, v) in melody]

    tracks = [
        {"channel": 0, "program": lead_program if lead_program is not None
         else programs.get("lead", st["lead"]),
         "name": "melody", "notes": melody},
        {"channel": 1, "program": programs.get("chord", st["chord"]),
         "name": "chords", "notes": chords, "filter": chord_filter},
        {"channel": 2, "program": programs.get("bass", st["bass"]),
         "name": "bass", "notes": bass},
        {"channel": 3, "program": programs.get("arp", st["arp"]),
         "name": "arp", "notes": arp},
        {"channel": 9, "program": 0, "name": "drums", "notes": drums},
    ]
    return tracks, bpm, bars

# 唱歌风格 -> 编曲风格(结合模式伴奏用)
# 唱歌风格 -> 编曲风格: 同一套 9 风格同名同义 (2026-12-27 对齐),
# 仅唱歌内部键 shuqing 对应编曲 ballad (显示名同为抒情)
SING_STYLE_MAP = {"guofeng": "guofeng", "gufeng": "gufeng",
                  "erge": "erge", "shuqing": "ballad", "rock": "rock",
                  "pop": "pop", "electronic": "electronic",
                  "jazz": "jazz", "chiptune": "chiptune",
                  "custom": "ballad"}

def compose_accompaniment(sing_style, chords, bpm, total_beats, seed_text="",
                          density=None, reference=True,
                          reference_profile=None):
    """结合模式伴奏轨: 与人声同调(chords=唱歌风格和弦进行)/同速,
    编曲引擎的和弦/贝斯/琶音/鼓型, 无主旋律(人声就是主旋律)。
    chords: [(根音midi, [和弦音midi...]), ...] 每小节轮一个。
    density: 'light' 清淡减薄/'rich' 丰富满编, None=丰富(现状)。
    返回 tracks(不含 melody)。"""
    style_key = SING_STYLE_MAP.get(sing_style, "ballad")
    st = STYLES[style_key]
    bars = max(1, int((total_beats + 3.99) // 4))
    rng = random.Random(int(hashlib.sha256(
        f"acc|{seed_text}|{style_key}".encode()).hexdigest()[:12], 16))
    chord_notes, bass, arp, drums = [], [], [], []
    chord_pat = rng.randrange(3)
    arp_dir = rng.choice([1, 1, -1])
    # 唱歌现编伴奏与编曲共用参考特征 (2026-12-27): 同一套聚合
    # 参数调切分/密度/配器/段落力度, 人声旋律与和弦进行不动。
    ref = reference_profile if reference_profile is not None else (
        load_reference_profile() if reference else None)
    rng_ref = random.Random(rng.randrange(1 << 30) ^ 0xACC)
    ref_density = (ref or {}).get("density_median", 0)
    ref_offbeat = (ref or {}).get("offbeat_ratio", 0)
    ref_curve = (ref or {}).get("section_curve") or [1, 1, 1, 1]
    if ref:
        chord_pat = _ref_weighted_choice(
            rng_ref, [0, 1, 2], [1, 1 + ref_offbeat * 4, 1 + ref_offbeat * 2])
    for bar in range(bars):
        croot, cnotes = chords[bar % len(chords)]
        intervals = [n - cnotes[0] for n in cnotes]
        base = cnotes[0] - 12
        if style_key in ("electronic", "chiptune"):
            beats = [(0, 1, 2, 3), (0, 0.5, 2, 2.5), (0, 1.5, 2, 3.5)][chord_pat]
            for beat in beats:
                for n in cnotes:
                    chord_notes.append((bar * 4 + beat, 0.45, n, 56))
        elif style_key == "rock":
            for beat in (0, 2):
                for n in cnotes:
                    chord_notes.append((bar * 4 + beat, 1.8, n, 70))
        elif style_key == "jazz":
            for beat in (0, 1.5, 2.5):
                for n in cnotes:
                    chord_notes.append((bar * 4 + beat, 0.7, n, 60))
        elif ref and ref_offbeat >= 0.2:
            for beat, dur in ((0, 1.4), (1.5, 0.9), (2.5, 1.4)):
                for n in cnotes:
                    chord_notes.append((bar * 4 + beat, dur, n, 54))
        else:
            for n in cnotes:
                chord_notes.append((bar * 4, 3.9, n, 52))
        if style_key in ("electronic", "chiptune", "rock", "pop", "erge"):
            for beat in [x * 0.5 for x in range(8)]:
                bass.append((bar * 4 + beat, 0.42, croot, 86))
        elif style_key == "jazz":
            for i, beat in enumerate((0, 1, 2, 3)):
                bass.append((bar * 4 + beat, 0.9, croot + [0, 4, 7, 11][i], 82))
        else:
            bass.append((bar * 4, 1.9, croot, 80))
            bass.append((bar * 4 + 2, 1.9, croot + 7, 76))
            if ref and ref_density >= 3:
                bass.append((bar * 4 + 1.5, 0.45, croot + 7, 62))
                bass.append((bar * 4 + 3.5, 0.45, croot + 12, 58))
        if style_key in ("guofeng", "gufeng", "ballad", "electronic", "chiptune", "pop", "erge"):
            steps = 8 if style_key not in ("ballad", "gufeng") else 4
            if ref and ref_density >= 4:
                steps = 16 if style_key != "ballad" else 8
            elif ref and ref_density >= 2.5 and style_key == "ballad":
                steps = 8
            seq = list(range(steps))[::-1] if arp_dir < 0 else list(range(steps))
            for pos, i in enumerate(seq):
                n = cnotes[i % len(cnotes)] + (12 if i >= len(cnotes) else 0)
                arp.append((bar * 4 + pos * (4 / steps), 4 / steps * 0.9, n, 46))
        dk = st["drums"]
        if dk == "soft":
            drums += [(bar * 4, 0.1, 36, 64), (bar * 4 + 2, 0.1, 38, 54)]
            drums += [(bar * 4 + b, 0.05, 42, 34) for b in (0, 1, 2, 3)]
        elif dk == "rock":
            drums += [(bar * 4 + b, 0.1, 36, 98) for b in (0, 2)]
            drums += [(bar * 4 + b, 0.1, 38, 92) for b in (1, 3)]
            drums += [(bar * 4 + b * 0.5, 0.05, 42, 62) for b in range(8)]
        elif dk == "dance":
            drums += [(bar * 4 + b, 0.1, 36, 102) for b in (0, 1, 2, 3)]
            drums += [(bar * 4 + b, 0.1, 38, 88) for b in (1, 3)]
            drums += [(bar * 4 + b + 0.5, 0.05, 46, 58) for b in (0, 1, 2, 3)]
        elif dk == "jazz":
            drums += [(bar * 4 + b, 0.05, 51, 66) for b in (0, 1, 2, 3)]
            drums += [(bar * 4 + b, 0.1, 36, 50) for b in (0, 2)]
            drums += [(bar * 4 + b, 0.05, 42, 54) for b in (1, 3)]
        elif dk == "chip":
            drums += [(bar * 4 + b, 0.08, 36, 88) for b in (0, 2)]
            drums += [(bar * 4 + b, 0.08, 38, 82) for b in (1, 3)]
            drums += [(bar * 4 + b * 0.5, 0.04, 42, 48) for b in range(8)]
    if ref:
        def _curve_vel(notes):
            return [(s0, d0, p0, max(18, min(115, round(
                v0 * (0.82 + 0.3 * ref_curve[min(
                    3, int(s0 / max(bars * 4, 1) * 4))])))))
                for (s0, d0, p0, v0) in notes]
        chord_notes, bass, arp = (_curve_vel(chord_notes),
                                  _curve_vel(bass), _curve_vel(arp))
    if density == "light":
        # 清淡: 同 compose 减薄口径, 人声更突出
        chord_notes = [(s, d, p, 34) for (s, d, p, v) in chord_notes
                       if abs(s % 2) < 1e-6]
        arp = [(s, d, p, 24) for (s, d, p, v) in arp if abs(s % 1) < 1e-6]
        bass = [(s, d, p, 68) for (s, d, p, v) in bass if abs(s % 1) < 1e-6]
        drums = [(s, d, p, max(18, int(v * 0.6))) for (s, d, p, v) in drums
                 if abs(s % 1) < 1e-6]
    programs = {"chord": st["chord"], "bass": st["bass"], "arp": st["arp"]}
    if style_key in ("guofeng", "gufeng"):
        # 伴奏琶音轨主奏不限古筝: 与编曲主奏同一套按主题选
        programs["arp"] = pick_guofeng_lead(seed_text)[0]
    # 配器池加权抽 (无参考特征也抽, 不再默认失真吉他 29;
    # 摇滚和弦 29/30 降权见 STYLE_PROGRAM_WEIGHTS)
    hist = {int(k): v for k, v in
            ((ref or {}).get("program_hist") or {}).items()}
    for k, pool in (STYLE_PROGRAMS.get(style_key) or {}).items():
        if k in programs and pool and not (
                k == "arp" and style_key in ("guofeng", "gufeng")):
            # 中国风琶音主奏已按主题选定, 不被配器池覆盖
            programs[k] = _ref_weighted_choice(
                rng_ref, pool,
                _program_weights(style_key, k, pool, hist or None))
    chord_notes, chord_filter = _tame_rock_chords(
        style_key, programs["chord"], chord_notes)
    return [
        {"channel": 1, "program": programs["chord"], "name": "chords", "notes": chord_notes, "filter": chord_filter},
        {"channel": 2, "program": programs["bass"], "name": "bass", "notes": bass},
        {"channel": 3, "program": programs["arp"], "name": "arp", "notes": arp},
        {"channel": 9, "program": 0, "name": "drums", "notes": drums},
    ], style_key, bars

def render_midi_wav(midi_path, wav_path, soundfont=None):
    """FluidSynth 渲染 MIDI -> wav。默认 GeneralUser GS, 缺失/损坏
    自动回退 FluidR3 等候选库不中断; 真古筝采样时其余轨同样走
    默认候选序, 不搞特殊 (2026-12-27 定版, 见 find_soundfonts)。
    soundfont='generaluser'|'fluidr3' 为用户选的音源, 排候选序
    前面; ARRANGE_SOUNDFONT 显式指定永远优先。
    实际用的库打 stderr 日志并返回路径 (meta 记 soundfont 名)。
    全候选失败才抛 RuntimeError。"""
    candidates = find_soundfonts(soundfont)
    if not candidates:
        raise RuntimeError("音色库没找到")
    # 优先 workspace 持久版 bin/fluidsynth(wrapper+解压的 deb 库):
    # apt 装在 /usr 的随 VM 更换消失, 曾致 /编曲 间歇"fluidsynth 没装"
    # 必然失败(2026-12-23)。系统版只作兜底。
    persist = os.path.join(ENGINE_DIR, "bin", "fluidsynth")
    fluid = persist if os.path.exists(persist) else shutil.which("fluidsynth")
    if not fluid:
        raise RuntimeError("fluidsynth 没装")
    last_err = ""
    for sf in candidates:
        r = subprocess.run([fluid, "-ni", "-F", wav_path, "-r", "44100",
                            "-g", "0.9", sf, midi_path],
                           capture_output=True, text=True, timeout=300)
        if r.returncode == 0 and os.path.exists(wav_path) \
                and os.path.getsize(wav_path) > 1024:
            print(f"[arrange] soundfont={os.path.basename(sf)}",
                  file=sys.stderr)
            return sf
        last_err = (r.stderr or r.stdout or "")[-160:]
        print(f"[arrange] soundfont 渲染失败回退下一候选 "
              f"{os.path.basename(sf)}: {last_err}", file=sys.stderr)
        if os.path.exists(wav_path):
            os.remove(wav_path)
    raise RuntimeError(f"fluidsynth 渲染失败 {last_err}")

def _import_sibling(name):
    if BASE not in sys.path:
        sys.path.insert(0, BASE)
    try:
        return __import__(name)
    except ImportError:
        _core = os.path.join(BASE, "core")
        if _core not in sys.path:
            sys.path.insert(0, _core)
        return __import__(name)


def find_piano_sf2():
    """钢琴 SF2: Pianobook 优先, 回退 Salamander Grand (CC BY 3.0)。"""
    env = os.environ.get("PIANO_SF2")
    if env and os.path.exists(env):
        return env
    # 回退链: Pianobook 钢琴优先, 缺失回退 Salamander, 再缺回退 GM
    for dirname in ("pianobook-piano", "salamander-grand"):
        d = os.path.join(ENGINE_DIR, "soundfonts", dirname)
        if os.path.isdir(d):
            for root, _dirs, files in os.walk(d):
                for f in sorted(files):
                    if f.lower().endswith(".sf2"):
                        return os.path.join(root, f)
    return None


def render_tracks_wav(tracks, bpm, wav_path, guzheng_track=None,
                      total_sec=None, soundfont=None,
                      sample_tracks=None, piano_tracks=None):
    """渲染 tracks -> wav, 返回 (soundfont路径, lead_render档位)。

    guzheng_track: 该轨走真古筝采样 (guzheng.py)。
    sample_tracks: {轨名: extra_samples key} 对应轨走真采样
    (二胡/竹笛/弦乐/吉他/贝斯/鼓组等, 2026-12-27)。
    piano_tracks: 轨名列表, 走 Salamander Grand SF2 单独渲染
    (力度层+踏板共鸣靠 SF2 本体, MIDI 加延音踏板)。
    其余轨 FluidSynth 默认 GM 音源混音。任一采样缺失/失败只
    该轨回退 GM, 不中断整首; MIDI 本体仍写 GM program。
    """
    adir = os.path.dirname(os.path.abspath(wav_path))
    sample_tracks = dict(sample_tracks or {})
    piano_tracks = list(piano_tracks or [])
    if total_sec is None:
        last = max((s0 + d for t in tracks for s0, d, p0, v in t["notes"]),
                   default=0)
        total_sec = last * 60.0 / bpm + 1.5
    extra_wavs = []   # (wav路径, ffmpeg滤镜串或None)
    used = []
    tmp_files = []
    remaining = []
    try:
        for tr in tracks:
            name = tr.get("name")
            done = False
            if guzheng_track and name == guzheng_track:
                try:
                    _gz = _import_sibling("guzheng")
                    if not _gz.available(ENGINE_DIR):
                        raise RuntimeError("古筝采样/依赖缺失")
                    w = os.path.join(adir, ".guzheng_tmp.wav")
                    _gz.render_notes_wav(tr["notes"], bpm, total_sec, w,
                                         ENGINE_DIR, gain=0.85)
                    extra_wavs.append((w, "aecho=0.8:0.7:60:0.22"))
                    tmp_files.append(w)
                    used.append("guzheng-sample")
                    done = True
                except Exception as e:
                    print(f"[arrange] 古筝采样回退GM ({e})",
                          file=sys.stderr)
            elif name in sample_tracks:
                key = sample_tracks[name]
                try:
                    _ex = _import_sibling("extra_samples")
                    if not _ex.available(ENGINE_DIR, key):
                        raise RuntimeError(f"{key}采样缺失")
                    w = os.path.join(adir, f".extra_{name}_tmp.wav")
                    _ex.render_notes_wav(ENGINE_DIR, key, tr["notes"],
                                         bpm, total_sec, w)
                    extra_wavs.append((w, "aecho=0.8:0.7:60:0.22"
                                       if name == "melody" else None))
                    tmp_files.append(w)
                    used.append(f"{key}-sample")
                    done = True
                except Exception as e:
                    print(f"[arrange] {key}采样回退GM ({e})",
                          file=sys.stderr)
            elif name in piano_tracks:
                try:
                    sf2 = find_piano_sf2()
                    if not sf2:
                        raise RuntimeError("Salamander SF2 缺失")
                    pm = os.path.join(adir, f".piano_{name}_tmp.mid")
                    pw = os.path.join(adir, f".piano_{name}_tmp.wav")
                    write_midi([dict(tr, channel=0, program=0)], bpm,
                               pm, title="piano")
                    _add_pedal(pm)
                    persist = os.path.join(ENGINE_DIR, "bin", "fluidsynth")
                    fluid = persist if os.path.exists(persist) \
                        else shutil.which("fluidsynth")
                    r = subprocess.run(
                        [fluid, "-ni", "-F", pw, "-r", "44100",
                         "-g", "0.9", sf2, pm],
                        capture_output=True, text=True, timeout=300)
                    if r.returncode != 0 or not os.path.exists(pw):
                        raise RuntimeError("Salamander 渲染失败")
                    extra_wavs.append((pw, "aecho=0.8:0.7:60:0.22"
                                       if name == "melody" else None))
                    tmp_files += [pm, pw]
                    used.append("salamander-piano")
                    done = True
                except Exception as e:
                    print(f"[arrange] 钢琴采样回退GM ({e})",
                          file=sys.stderr)
            elif tr.get("filter") and tr["notes"]:
                # 带滤镜的 GM 轨单独渲染过 ffmpeg (摇滚失真
                # 和弦低通/中频挖坑降吵, 2026-12-27); 失败
                # 回退整轨混音不丢轨
                try:
                    fm = os.path.join(adir, f".filt_{name}_tmp.mid")
                    fw = os.path.join(adir, f".filt_{name}_tmp.wav")
                    write_midi([tr], bpm, fm, title="filtered")
                    sf_f = render_midi_wav(fm, fw, soundfont=soundfont)
                    extra_wavs.append((fw, tr["filter"]))
                    tmp_files += [fm, fw]
                    used.append(f"{name}-filtered")
                    done = True
                except Exception as e:
                    print(f"[arrange] {name}滤镜轨回退整轨混音 ({e})",
                          file=sys.stderr)
            if not done:
                remaining.append(tr)
        acc_wav = os.path.join(adir, ".acc_tmp.wav")
        acc_midi = os.path.join(adir, ".acc_tmp.mid")
        tmp_files += [acc_wav, acc_midi]
        if remaining:
            write_midi(remaining, bpm, acc_midi, title="accompaniment")
            sf = render_midi_wav(acc_midi, acc_wav, soundfont=soundfont)
            inputs = [(acc_wav, None)] + extra_wavs
        else:
            sf = find_soundfont(soundfont) or ""
            inputs = extra_wavs
        if len(inputs) == 1 and not inputs[0][1]:
            shutil.copyfile(inputs[0][0], wav_path)
        else:
            cmd = ["ffmpeg", "-y", "-v", "error"]
            for w, _e in inputs:
                cmd += ["-i", w]
            filt, labels = [], []
            for i, (_w, afilter) in enumerate(inputs):
                if afilter:
                    filt.append(f"[{i}:a]{afilter}[e{i}]")
                    labels.append(f"[e{i}]")
                else:
                    labels.append(f"[{i}:a]")
            filt.append("".join(labels) +
                        f"amix=inputs={len(inputs)}:normalize=0[out]")
            cmd += ["-filter_complex", ";".join(filt),
                    "-map", "[out]", "-ar", "44100", wav_path]
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=300)
            if r.returncode != 0 or not os.path.exists(wav_path):
                raise RuntimeError(f"混音失败 {(r.stderr or '')[-160:]}")
        lead_render = "+".join(used) if used else "gm"
        if guzheng_track and "guzheng-sample" not in used:
            lead_render = "gm-koto-fallback"
        print(f"[arrange] lead_render={lead_render}", file=sys.stderr)
        return sf, lead_render
    finally:
        for pth in tmp_files:
            if os.path.exists(pth):
                os.remove(pth)


def _add_pedal(midi_path):
    """给钢琴 MIDI 加延音踏板 (每小节踩下/抬起), 激发 SF2
    踏板共鸣层; 无踏板采样时也只是延音, 不有害。"""
    vendor = os.path.join(ENGINE_DIR, "vendor")
    if vendor not in sys.path:
        sys.path.insert(0, vendor)
    import mido
    mid = mido.MidiFile(midi_path)
    for tr in mid.tracks:
        if not any(m.type == "note_on" for m in tr):
            continue
        total = sum(m.time for m in tr)
        bar = TICKS * 4
        events = []
        t = 0
        while t < total:
            events.append((t, 127))
            events.append((min(t + bar - TICKS // 2, total), 0))
            t += bar
        # 展开为绝对 tick 后合并重排
        abs_msgs, cur = [], 0
        for m in tr:
            cur += m.time
            abs_msgs.append((cur, m))
        for tick, val in events:
            abs_msgs.append((tick, mido.Message(
                "control_change", channel=0, control=64, value=val)))
        abs_msgs.sort(key=lambda e: e[0])
        tr.clear()
        last = 0
        for tick, m in abs_msgs:
            m.time = max(0, tick - last)
            last = tick
            tr.append(m)
    mid.save(midi_path)


def write_midi(tracks, bpm, path, title=""):
    vendor = os.path.join(ENGINE_DIR, "vendor")
    if os.path.isdir(vendor) and vendor not in sys.path:
        sys.path.insert(0, vendor)
    import mido
    mid = mido.MidiFile(type=1, ticks_per_beat=TICKS)
    meta = mido.MidiTrack()
    mid.tracks.append(meta)
    safe_title = (title or "RuiMiao arrange").encode("latin-1", "ignore").decode().strip() or "RuiMiao arrange"
    meta.append(mido.MetaMessage("track_name", name=safe_title, time=0))
    meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm), time=0))
    meta.append(mido.MetaMessage("time_signature", numerator=4, denominator=4, time=0))
    for tr in tracks:
        track = mido.MidiTrack()
        mid.tracks.append(track)
        safe_name = (tr.get("name") or "track").encode("latin-1", "ignore").decode().strip() or "track"
        track.append(mido.MetaMessage("track_name", name=safe_name, time=0))
        if tr["channel"] != 9:
            track.append(mido.Message("program_change", channel=tr["channel"],
                                      program=tr["program"], time=0))
        events = []
        for start, dur, pitch, vel in tr["notes"]:
            events.append((round(start * TICKS), 1, pitch, vel))
            events.append((round((start + dur) * TICKS), 0, pitch, 0))
        events.sort(key=lambda e: (e[0], e[1]))
        last = 0
        for tick, on, pitch, vel in events:
            track.append(mido.Message("note_on" if on else "note_off",
                                      channel=tr["channel"], note=int(pitch),
                                      velocity=int(vel), time=max(0, tick - last)))
            last = tick
    mid.save(path)
    return path

def find_soundfonts(choice=None):
    """GM 音色库候选序 (2026-12-27 定版): ARRANGE_SOUNDFONT
    显式指定永远第一。默认 GeneralUser GS (32MB, 做音乐私用
    商用无限制, 部分采样来源作者明说不能100%确定, 见
    core/music.md) > FluidR3_GM > soundfonts/ 下其他
    .sf2/.sf3 > 系统库。真古筝采样时其余轨同样走这套默认
    候选序, 不搞特殊: 弯音/刮奏接上后古筝搭 GeneralUser
    饱满不违和 (同曲对比试听定版)。choice='generaluser'|
    'fluidr3' 是用户选的音源 (/编曲 音源 FluidR3), 排到
    默认序前面, 选的库缺失/损坏自动回退另一库不中断。
    采样不入仓, 缺失回退不中断。"""
    out, seen = [], set()
    def _add(p):
        # 损坏库校验: fluidsynth 对坏 sf2 也可能 exit 0 出静音 wav,
        # 先认 RIFF/sfbk 头, 坏文件不进候选直接回退下一库
        if p and os.path.exists(p) and os.path.getsize(p) > 4096:
            try:
                with open(p, "rb") as _f:
                    _head = _f.read(12)
                if _head[:4] != b"RIFF" or _head[8:12] != b"sfbk":
                    print(f"[arrange] soundfont 头校验失败跳过 {p}",
                          file=sys.stderr)
                    return
            except OSError:
                return
            rp = os.path.realpath(p)
            if rp not in seen:
                seen.add(rp); out.append(p)
    sf_dir = os.path.join(ENGINE_DIR, "soundfonts")
    gu_dir = os.path.join(sf_dir, "generaluser-gs")
    def _add_generaluser():
        _add(os.path.join(gu_dir, "GeneralUser-GS.sf2"))
        if os.path.isdir(gu_dir):
            for name in sorted(os.listdir(gu_dir)):
                if name.lower().endswith((".sf2", ".sf3")):
                    _add(os.path.join(gu_dir, name))
    def _add_fluidr3():
        _add(os.path.join(sf_dir, "FluidR3_GM.sf2"))
        _add("/usr/share/sounds/sf2/FluidR3_GM.sf2")
    _add(os.environ.get("ARRANGE_SOUNDFONT"))
    if choice == "fluidr3":
        _add_fluidr3(); _add_generaluser()
    else:
        _add_generaluser(); _add_fluidr3()
    if os.path.isdir(sf_dir):
        for name in sorted(os.listdir(sf_dir)):
            if name.lower().endswith((".sf2", ".sf3")):
                _add(os.path.join(sf_dir, name))
    _add("/usr/share/sounds/sf2/default-GM.sf2")
    return out

def find_soundfont(choice=None):
    cands = find_soundfonts(choice)
    return cands[0] if cands else None

def _sample_map(tracks, lead_name=None, style_key=None):
    """轨 -> 真采样映射 (2026-12-27): 显式主音色走对应采样;
    伴奏轨按 program 自动。返回 (guzheng_track, sample_tracks,
    piano_tracks); 采样缺失逐轨回退 GM。"""
    gz = None
    sample_tracks, piano_tracks = {}, []
    for tr in tracks:
        nm, prog = tr.get("name"), tr.get("program")
        if nm == "melody" and lead_name == "古筝":
            gz = "melody"
        elif nm == "melody" and lead_name in LEAD_EXTRA:
            sample_tracks["melody"] = LEAD_EXTRA[lead_name]
        elif nm == "melody" and lead_name == "钢琴":
            piano_tracks.append("melody")
        elif prog == 107 and gz is None and lead_name in (None, "古筝"):
            gz = nm
        elif nm == "bass" or prog in (32, 33, 34, 35, 36, 37, 38, 39):
            sample_tracks.setdefault(nm, "bass")
        elif nm == "drums" and style_key not in ("electronic",
                                                  "chiptune"):
            sample_tracks.setdefault(nm, "drums")
        elif prog in (48, 49):
            sample_tracks.setdefault(nm, "strings")
        elif prog == 46:
            sample_tracks.setdefault(nm, "harp")
        elif prog == 0:
            piano_tracks.append(nm)
    return gz, sample_tracks, piano_tracks


def _tracks_from_midi(mid):
    """mido MidiFile -> tracks 结构 (channel/program/notes 拍)。"""
    tpb = mid.ticks_per_beat or TICKS
    by_chan = {}
    prog_all = {}
    for tr in mid.tracks:
        tick = 0
        prog = {}
        on = {}
        for m in tr:
            tick += m.time
            if m.type == "program_change":
                prog[m.channel] = m.program
            elif m.type == "note_on" and m.velocity > 0:
                on.setdefault((m.channel, m.note), []).append(
                    (tick, m.velocity))
            elif m.type in ("note_off", "note_on"):
                lst = on.get((m.channel, m.note))
                if lst:
                    t0, vel = lst.pop(0)
                    by_chan.setdefault(m.channel, []).append(
                        (t0 / tpb, max(0.05, (tick - t0) / tpb),
                         m.note, vel))
        for (chan, note), lst in on.items():
            for t0, vel in lst:
                by_chan.setdefault(chan, []).append(
                    (t0 / tpb, 1.0, note, vel))
        prog_all.update(prog)
    tracks = []
    names = {0: "melody", 1: "chords", 2: "bass", 3: "arp", 9: "drums"}
    for chan in sorted(by_chan):
        if not by_chan[chan]:
            continue
        tracks.append({"name": names.get(chan, f"ch{chan}"),
                       "channel": chan,
                       "program": prog_all.get(chan, 0),
                       "notes": sorted(by_chan[chan])})
    return tracks




def _render_source_midi(job):
    """已有曲子照 MIDI 谱渲染; explicit_style 才换配器风格, 音符/节奏不动。"""
    vendor = os.path.join(ENGINE_DIR, "vendor")
    if os.path.isdir(vendor) and vendor not in sys.path:
        sys.path.insert(0, vendor)
    import mido
    mid = mido.MidiFile(job["source_midi"])
    style_key = job.get("explicit_style")
    if style_key and style_key in STYLES:
        st = STYLES[style_key]
        programs = [st["lead"], st["chord"], st["bass"], st["arp"]]
        chans = sorted({m.channel for tr in mid.tracks for m in tr
                        if hasattr(m, "channel") and m.channel != 9})
        remap = {c: programs[i % len(programs)] for i, c in enumerate(chans)}
        for tr in mid.tracks:
            seen = set()
            for m in tr:
                if m.type == "program_change" and m.channel in remap:
                    m.program = remap[m.channel]; seen.add(m.channel)
            for c in chans:
                if c not in seen and any(getattr(m, "channel", None) == c for m in tr):
                    tr.insert(0, mido.Message("program_change", channel=c,
                                              program=remap[c], time=0))
    adir = os.path.join(ARCHIVE_DIR, job["id"])
    os.makedirs(adir, exist_ok=True); os.chmod(ARCHIVE_DIR, 0o700)
    midi_path = os.path.join(adir, "song.mid"); mid.save(midi_path)
    wav_path = os.path.join(adir, "song.wav")
    bpm0 = 120
    for tr in mid.tracks:
        for m in tr:
            if m.type == "set_tempo":
                bpm0 = round(mido.tempo2bpm(m.tempo)); break
    tracks = _tracks_from_midi(mid)
    gz, sample_tracks, piano_tracks = _sample_map(
        tracks, lead_name=job.get("lead_name"), style_key=style_key)
    sf, lead_render = render_tracks_wav(
        tracks, bpm0, wav_path, guzheng_track=gz,
        total_sec=mid.length + 1.5, soundfont=job.get("soundfont"),
        sample_tracks=sample_tracks, piano_tracks=piano_tracks)
    mp3_path = os.path.join(adir, "song.mp3")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", wav_path,
                        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,volume=2.5dB,alimiter=limit=0.95",
                        "-codec:a", "libmp3lame", "-b:a", "128k", mp3_path],
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not os.path.exists(mp3_path):
        raise RuntimeError(f"ffmpeg 转码失败 {(r.stderr or '')[-160:]}")
    os.remove(wav_path)
    bpm = 120
    for tr in mid.tracks:
        for m in tr:
            if m.type == "set_tempo":
                bpm = round(mido.tempo2bpm(m.tempo)); break
    meta = {"id": job["id"], "title": job["title"], "theme": job["theme"],
            "desc": job.get("desc") or "", "style": style_key or "original",
            "style_name": (STYLES[style_key]["name"] + "版(照谱换风格)" if style_key else "原曲照谱"),
            "source_midi_label": job.get("source_label") or "",
            "lead_name": job.get("lead_name") or "默认", "bpm": bpm,
            "bars": max(1, round(mid.length * bpm / 240)),
            "duration": round(mid.length, 1), "uid": job["uid"],
            "platform": job["platform"], "group_key": job["group_key"],
            "soundfont": os.path.basename(sf),
            "lead_render": lead_render,
            "soundfont_choice": job.get("soundfont") or "generaluser",
            "reference_used": bool(load_reference_profile()),
            "at": time.time(),
            "files": {"midi": midi_path, "mp3": mp3_path}}
    with open(os.path.join(adir, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False)
    for p in (midi_path, mp3_path, os.path.join(adir, "meta.json")):
        os.chmod(p, 0o600)
    return mp3_path, meta

def render(job):
    """编曲+渲染+存档, 返回 (mp3_path, meta)。"""
    style_key = job["style_key"]
    if job.get("source_midi") and os.path.exists(job["source_midi"]):
        return _render_source_midi(job)
    # 中国风不写主音色: 古筝/二胡/琵琶/竹笛按主题情绪选或轮换
    # (2026-12-27 锐锐定, 不限古筝); 显式指定优先不强换
    if style_key in ("guofeng", "gufeng") and job.get("lead_program") is None:
        _prog, _name = pick_guofeng_lead(
            job.get("theme") or job.get("title") or "")
        job = dict(job, lead_program=_prog, lead_name=_name)
    tracks, bpm, bars = compose(style_key, job["theme"],
                                lead_program=job.get("lead_program"),
                                ai_notes=job.get("ai_notes"),
                                bpm_delta=job.get("bpm_delta") or 0,
                                density=job.get("density"))
    adir = os.path.join(ARCHIVE_DIR, job["id"])
    os.makedirs(adir, exist_ok=True)
    os.chmod(ARCHIVE_DIR, 0o700)
    midi_path = os.path.join(adir, "song.mid")
    write_midi(tracks, bpm, midi_path, title=job["title"])
    wav_path = os.path.join(adir, "song.wav")
    duration = bars * 4 * 60 / bpm
    _lead_name = job.get("lead_name")
    _gz_track, sample_tracks, piano_tracks = _sample_map(
        tracks, lead_name=_lead_name, style_key=style_key)
    sf, lead_render = render_tracks_wav(tracks, bpm, wav_path,
                                        guzheng_track=_gz_track,
                                        total_sec=duration + 1.5,
                                        soundfont=job.get("soundfont"),
                                        sample_tracks=sample_tracks,
                                        piano_tracks=piano_tracks)
    mp3_path = os.path.join(adir, "song.mp3")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", wav_path,
                        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,volume=2.5dB,alimiter=limit=0.95",
                        "-codec:a", "libmp3lame", "-b:a", "128k", mp3_path],
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not os.path.exists(mp3_path):
        raise RuntimeError(f"ffmpeg 转码失败 {(r.stderr or '')[-160:]}")
    os.remove(wav_path)
    meta = {"id": job["id"], "title": job["title"], "theme": job["theme"],
            "desc": job.get("desc") or "", "moods": job.get("moods") or [],
            "bpm_delta": job.get("bpm_delta") or 0,
            "density": job.get("density") or "rich",
            "style": style_key, "style_name": STYLES[style_key]["name"],
            "lead_name": job.get("lead_name") or "默认", "bpm": bpm, "bars": bars,
            "duration": round(duration, 1), "uid": job["uid"],
            "platform": job["platform"], "group_key": job["group_key"],
            "soundfont": os.path.basename(sf), "lead_render": lead_render,
            "soundfont_choice": job.get("soundfont") or "generaluser",
            "at": time.time(),
            "files": {"midi": midi_path, "mp3": mp3_path}}
    with open(os.path.join(adir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    for p in (midi_path, mp3_path, os.path.join(adir, "meta.json")):
        os.chmod(p, 0o600)
    idx = os.path.join(ARCHIVE_DIR, "index.jsonl")
    fd = os.open(idx + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with open(idx, "a", encoding="utf-8") as f:
            f.write(json.dumps({k: meta[k] for k in
                                ("id", "title", "uid", "platform", "group_key", "at")},
                               ensure_ascii=False) + "\n")
        os.chmod(idx, 0o600)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    return mp3_path, meta

def latest_archive(uid=None, group_key=None, platform=None, see_all=False):
    idx = os.path.join(ARCHIVE_DIR, "index.jsonl")
    try:
        rows = [json.loads(x) for x in open(idx, encoding="utf-8") if x.strip()]
    except Exception:
        return None
    r = None
    for cand in reversed(rows):
        if see_all or uid is None:
            if uid and cand.get("uid") == uid:
                r = cand; break
            if group_key and cand.get("group_key") == group_key and cand.get("platform") == platform:
                r = cand; break
        elif uid and str(cand.get("uid") or "") == str(uid):
            r = cand; break
    if r is None and (see_all or uid is None):
        r = rows[-1] if rows else None
    if not r:
        return None
    try:
        return json.load(open(os.path.join(ARCHIVE_DIR, r["id"], "meta.json"),
                              encoding="utf-8"))
    except Exception:
        return None

# ---------------- 指令入口(同步秒回) ----------------
def with_state(fn):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    fd = os.open(STATE_PATH + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            state = json.load(open(STATE_PATH, encoding="utf-8"))
        except Exception:
            state = {}
        result = fn(state)
        tmp = f"{STATE_PATH}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, STATE_PATH)
        return result
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

def looks_like_existing_song(desc):
    """点名已有曲子(BGM/主题曲/原曲/《曲名》/弹奏某曲): 秒回模板
    不许拿种子随机旋律顶替, 转 AI 扒原旋律+原节奏型走 ai_notes
    (2026-12-25 超级玛丽复盘: ai_notes 原旋律路径本身是对的,
    错在节奏被压平/伴奏盖旋律, 以及没核对音符就下结论)。
    明确说现编/即兴/原创/整活版的不算点名, 照常模板现编。"""
    d = desc or ""
    if re.search(r"现编|現編|即兴|即興|原创|原創|自创|自創|随便编|隨便編"
                 r"|整活版|模板版|improvise|original", d, re.I):
        return False
    return bool(re.search(
        r"bgm|主题曲|主題曲|主题歌|主題歌|原曲|片头曲|片頭曲|片尾曲"
        r"|插曲|ost|《[^》]+》|弹奏|彈奏|演奏|theme song|soundtrack",
        d, re.I))

def extract_existing_title(desc):
    m = re.search(r"《([^》]+)》", desc or "")
    if m:
        return m.group(1).strip()
    t = re.sub(r"bgm|主题曲|主題曲|主题歌|主題歌|原曲|片头曲|片頭曲|片尾曲|插曲|ost|弹奏|彈奏|演奏|theme song|soundtrack|的|版|编曲|編曲",
               " ", desc or "", flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -·")

def cmd_arrange(ctx, arg, ai_notes=None, style_override=None, lead_override=None,
                density_override=None):
    arg = (arg or "").strip()
    import sing as _sing_exp
    _exp = _sing_exp.explicit_lang(arg)
    if _exp:
        ctx = dict(ctx, explicit_lang=_exp)
    lang = lang_of(ctx)
    T = TEXTS[lang]
    uid = str(ctx.get("uid") or ctx.get("raw_id") or "anon")
    platform = str(ctx.get("platform") or "qq").lower()
    group_key = str(ctx.get("group_key") or "")
    if re.fullmatch(r"(?:发)?(midi|mid|工程|プロジェクト|project)", arg, re.I):
        return send_midi(ctx, lang)
    style_key, lead, desc, density, soundfont = parse_arg_full(arg)
    if style_override:
        style_key = style_override
    if lead_override:
        lead = lead_override
    if density_override in ("light", "rich"):
        density = density_override
    # 只给风格/音色没给主题(/编曲 8bit、追问只回「钢琴」): 按该风格/
    # 音色随意发挥直接编, 不要重发子菜单(2026-12-22 锐锐截图纠正)。
    if not desc and not ai_notes and not (style_key or lead or density or soundfont):
        return {"ok": True, "text": T["usage"], "prompt_cmd": "编曲",
                "page": "arrange_usage", "lang": lang}
    source_midi = source_label = None
    explicit_style = style_key
    if desc and not ai_notes and looks_like_existing_song(desc):
        # 已有曲子先找 MIDI 照谱渲染(2026-12-27锐锐定): 本地缓存->
        # MIDI渠道, 找到直接渲染, 显式带风格才换风格(换配器不换音符),
        # 没说风格照原曲; 找不到才转AI扒谱, 不拿模板顶替。
        _title = extract_existing_title(desc)
        try:
            import midi_channels as _mc
            _found = _mc.find_midi(_title) if _title else {"ok": False}
        except Exception:
            _found = {"ok": False}
        if _found.get("ok"):
            source_midi = _found["path"]
            source_label = ("本地缓存" if _found.get("from_cache")
                            else (_found.get("entry") or {}).get("source") or "渠道")
            desc = _title
        else:
            # 点名已有曲子: 不走种子模板, 转 AI 扒谱。ai_notes 必须带
            # 原旋律音符+原节奏型(休止/切分/附点别压成四分网格, 八度
            # 别写错), 伴奏默认丰富满编但旋律音量抬升保证突出; 扒不到就明说现编版。
            return {"ok": True, "needs_ai": True,
                    "ai_text": (
                        f"【编曲点名已有曲子】{ctx.get('name') or '群友'} 要编：{arg}\n"
                        "这是已有曲子，不要拿编曲模板种子旋律顶替，也不要只发链接。"
                        "先找公开谱面/MIDI/简谱扒原旋律标志段，核对音符与节奏型"
                        "（休止、切分、附点、三连感别量化抹平，八度别写错），"
                        "再走 arrange.py ai --notes '[[pitch,beats],...]'（0=休止）"
                        "传原旋律渲染，ctx 照常填 platform/group_key/group_kind/"
                        "uid/msg_id/proactive，风格按对方要求。"
                        + (f"对方显式要了伴奏{'清淡' if density == 'light' else '丰富'}，"
                           f"加 --density {density}；" if density else
                           "伴奏密度没显式说就默认丰富（满编，旋律音量保证突出）；")
                        + "实在扒不到原谱就明说这是现编整活版、不冒充原调。"
                        "汇报/配文前先解析存档 MIDI 的 melody 轨核对音符再下结论。")}
    # 描述处理(2026-12-22 最优解): 修饰词调速/情绪, 描述凝练标题,
    # 明确主题原样, 描述原文作种子(theme)不上书名号。
    import desc_title
    if desc:
        info = desc_title.analyze(desc, default_title=DEFAULT_TITLE[lang])
        title, theme = info["title"], desc
        # 生成的曲名跟随回复语言: 日/英回复下中文凝练名换默认名,
        # 用户明确给的主题名原样保留
        if lang in ("ja", "en") and not info.get("explicit") and \
                not re.search(r"[\u3040-\u30ffA-Za-z]", title):
            title = DEFAULT_TITLE[lang]
        bpm_delta, moods = info["bpm_delta"], info["moods"]
    else:
        title = theme = DEFAULT_TITLE[lang]
        bpm_delta, moods = 0, []
    if source_midi:
        title = theme = desc
    if not style_key:
        style_key = auto_style(desc)
        # 场景规则没命中(哈希兜底)时, 情绪倾向优先
        if moods and not any(re.search(pat, desc, re.I)
                             for pat, _ in AUTO_RULES):
            style_key = MOOD_STYLE.get(moods[0], style_key)
    import generation_gate as gg
    designated = gg.is_designated(uid, ctx)
    now = time.time()
    group_kind = ctx.get("group_kind") or ("c2c" if not group_key or group_key.startswith("c2c:") else "group")
    job = {"id": uuid.uuid4().hex[:12], "uid": uid, "platform": platform,
           "group_key": group_key, "group_kind": group_kind,
           "is_owner": bool(ctx.get("is_owner")), "msg_id": ctx.get("msg_id") or "",
           "proactive": ctx.get("proactive") or "unknown", "lang": lang,
           "title": title, "theme": theme, "desc": desc,
           "bpm_delta": bpm_delta, "moods": moods, "style_key": style_key,
           "lead_program": lead[0] if lead else None,
           "lead_name": lead[1] if lead else None,
           "density": density, "soundfont": soundfont,
           "ai_notes": ai_notes, "name": ctx.get("name") or "", "at": now,
           "source_midi": source_midi, "source_label": source_label,
           "explicit_style": explicit_style}

    def enqueue(state):
        users = state.setdefault("users", {})
        last = float((users.get(uid) or {}).get("last") or 0)
        if not designated and now - last < COOLDOWN_SECS:
            return ("cooldown", int((COOLDOWN_SECS - (now - last) + 59) // 60))
        q = state.setdefault("queue", [])
        running = state.get("running") or {}
        if running.get("job") and now - float(running.get("at") or 0) > 600:
            state["running"] = {}
            running = {}
        if not designated and len(q) >= QUEUE_MAX_WAITING:
            return ("full", len(q))
        q.append(job)
        state["queue"] = q
        users[uid] = {"last": now}
        ahead = (1 if running.get("job") else 0) + \
            next(i for i, j in enumerate(q) if j["id"] == job["id"])
        return ("ok", ahead)

    verdict, val = with_state(enqueue)
    if verdict == "cooldown":
        return {"ok": True, "text": T["cooldown"].format(mins=val)}
    if verdict == "full":
        return {"ok": True, "text": T["busy"]}
    os.makedirs(JOBS_DIR, exist_ok=True)
    job_path = os.path.join(JOBS_DIR, f"{job['id']}.json")
    with open(job_path, "w", encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False)
    os.chmod(job_path, 0o600)
    accepted = T["queued"].format(pos=val) if val else T["accepted"]
    if source_midi and lang == "zh":
        accepted = (f"🎹 《{title}》找到 MIDI 了（{source_label}），照谱"
                    + (f"换{STYLES[explicit_style]['name']}风格" if explicit_style else "原样")
                    + "渲染，好了发语音条~")
    # 2026-12-22 锐锐改: 不能主动发言的群也发等待提示(被动回复占1次,
    # 结果预留1次), 不再清空 accepted; 同日补超时说明(只 proactive
    # !=ok 的 QQ 群, 与唱歌共用 sing.wait_timeout_note 同一句)。
    import sing as _sing
    accepted = _sing.with_wait_timeout_note(accepted, ctx, lang, group_kind)
    if os.environ.get("ARRANGE_NO_SPAWN"):
        return {"ok": True, "text": accepted, "arrange_job": job["id"], "ahead": val}
    spawn_worker()
    return {"ok": True, "text": accepted, "arrange_job": job["id"], "ahead": val}

def spawn_worker():
    logf = open(os.path.join(DATA, "arrange_worker.log"), "a", encoding="utf-8")
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "queue-worker"],
                     stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
                     start_new_session=True, cwd=BASE)

def send_midi(ctx, lang):
    import sing
    uid = str(ctx.get("uid") or ctx.get("raw_id") or "anon")
    platform = str(ctx.get("platform") or "qq").lower()
    group_key = str(ctx.get("group_key") or "")
    meta = latest_archive(uid, group_key, platform, see_all=bool(
        ctx.get("is_owner") or ctx.get("from_owner")
        or ctx.get("rule_break")))
    if not meta:
        return {"ok": True, "text": TEXTS[lang]["no_archive"]}
    path = (meta.get("files") or {}).get("midi")
    if not path or not os.path.exists(path):
        return {"ok": True, "text": f"《{meta.get('title')}》的 MIDI 没找到，可能被清掉了。"}
    _midi_t = {"zh": "🎼《{t}》的 MIDI 工程，{s} {b}BPM，导入 DAW 就能二创。",
               "zh-tw": "🎼《{t}》的 MIDI 工程，{s} {b}BPM，匯入 DAW 就能二創。",
               "ja": "🎼《{t}》のMIDIプロジェクト、{s} {b}BPM、DAWに読み込んでアレンジしてね。",
               "en": '🎼 MIDI project for "{t}", {s} {b}BPM — import into a DAW to remix.'}
    text = _midi_t.get(lang, _midi_t["zh"]).format(
        t=meta.get("title"), s=style_label(meta.get("style"), lang),
        b=meta.get("bpm"))
    path = sing.export_named(path, meta.get("title") or "")
    if os.environ.get("ARRANGE_NO_SPAWN"):
        return {"ok": True, "text": text, "archive_file": path,
                "archive_file_name": os.path.basename(path)}
    group_kind = ctx.get("group_kind") or "group"
    if platform == "qq":
        if group_kind == "c2c":
            if not ctx.get("is_owner"):
                return {"ok": True, "text": "私聊发文件暂时只支持主人，群里喊我发就行。"}
            ok = sing.qq_cli(["send-owner-file", "--file", path], stdin_text=text)
        elif ctx.get("proactive") == "ok":
            ok = sing.qq_cli(["send-group-file", group_key, "--file", path], stdin_text=text)
        elif ctx.get("msg_id"):
            ok = sing.qq_cli(["send-group-file-reply", group_key, ctx["msg_id"],
                              "--file", path], stdin_text=text)
        else:
            ok = False
        return {"ok": True, "text": "" if ok else "MIDI 没发出去，稍后再喊我一次。"}
    job = {"id": uuid.uuid4().hex[:12], "platform": platform,
           "group_key": group_key, "title": meta.get("title") or ""}
    sing.queue_entry(job, text, None, file_path=path)
    return {"ok": True, "text": ""}

# ---------------- worker ----------------
def log(*a):
    print(datetime.now(TZ).strftime("%m-%d %H:%M:%S"), *a, flush=True)

def run_job(job):
    import sing
    # 复用 sing.deliver: 需要 lang/title/platform/group_kind/is_owner/
    # proactive/msg_id/group_key/credit 字段
    job = dict(job)
    try:
        mp3, meta = render(job)
        job["credit"] = style_label(meta["style"], job.get("lang") or "zh")
        log(job["id"], "rendered", meta["style"], meta["duration"], "s")
        # sing.deliver 的 done 文案是「唱好啦」, 编曲换自己的投递
        return deliver(job, mp3)
    except Exception as e:
        log(job["id"], "worker exception", type(e).__name__, str(e)[:200])
        try:
            deliver_fail(job, str(e)[:80])
        except Exception:
            pass
        return False

def deliver(job, audio_path):
    import sing
    T = TEXTS[job["lang"]]
    done = T["done"].format(title=job["title"]) + f"（{job.get('credit', '')}）"
    if job["platform"] == "qq":
        if job["group_kind"] == "c2c":
            if not job["is_owner"]:
                log(job["id"], "qq c2c non-owner, cannot deliver")
                return False
            sing.qq_cli(["notify-owner"], stdin_text=done)
            return sing.qq_cli(["send-owner-voice", "--file", audio_path])
        if job.get("proactive") != "ok" and job.get("msg_id"):
            if sing.qq_cli(["send-group-voice-reply", job["group_key"], job["msg_id"],
                            "--file", audio_path]):
                return True
            return sing.qq_cli(["send-group-reply", job["group_key"], job["msg_id"]],
                               stdin_text=T["voice_fail"].format(title=job["title"]))
        sing.qq_cli(["send-group", job["group_key"]], stdin_text=done)
        if sing.qq_cli(["send-group-voice", job["group_key"], "--file", audio_path]):
            return True
        if job.get("msg_id") and sing.qq_cli(
                ["send-group-voice-reply", job["group_key"], job["msg_id"],
                 "--file", audio_path]):
            return True
        fail_text = T["voice_fail"].format(title=job["title"])
        if job.get("msg_id"):
            sing.qq_cli(["send-group-reply", job["group_key"], job["msg_id"]],
                        stdin_text=fail_text)
        else:
            sing.qq_cli(["send-group", job["group_key"]], stdin_text=fail_text)
        return False
    sing.queue_entry(job, done, audio_path)
    return True

def deliver_fail(job, reason):
    import sing
    T = TEXTS[job["lang"]]
    text = T["fail"].format(reason=reason or "渲染出错")
    if job["platform"] == "qq":
        if job["group_kind"] == "c2c":
            if job["is_owner"]:
                sing.qq_cli(["notify-owner"], stdin_text=text)
        elif job.get("proactive") != "ok" and job.get("msg_id"):
            sing.qq_cli(["send-group-reply", job["group_key"], job["msg_id"]],
                        stdin_text=text)
        else:
            if not sing.qq_cli(["send-group", job["group_key"]], stdin_text=text) \
                    and job.get("msg_id"):
                sing.qq_cli(["send-group-reply", job["group_key"], job["msg_id"]],
                            stdin_text=text)
    else:
        sing.queue_entry(job, text, None)

def queue_worker():
    while True:
        def claim(state):
            running = state.get("running") or {}
            now = time.time()
            if running.get("job") and now - float(running.get("at") or 0) < 600:
                return None
            q = state.get("queue") or []
            if not q:
                state["running"] = {}
                return None
            job = q.pop(0)
            state["queue"] = q
            state["running"] = {"job": job["id"], "at": now}
            return job
        job = with_state(claim)
        if not job:
            return
        log(job["id"], "start", job.get("style_key"), job.get("theme"))
        delivered = run_job(job)
        with_state(lambda s: s.update({"running": {}}))
        log(job["id"], "done delivered=", delivered)

def reference_selftest():
    """参考学习自测: 特征只有统计量/主旋律不受参考影响/质量门槛。"""
    import tempfile
    profile = {"bpm_median": 84, "density_median": 6.0,
               "drum_density_median": 1.5, "offbeat_ratio": 0.3,
               "program_hist": {"46": 900, "48": 100},
               "root_transition_hist": {"5": 40, "7": 30, "10": 20},
               "section_curve": [0.7, 1.0, 0.85, 0.9]}
    t_ref, bpm_ref, _ = compose("guofeng", "江南烟雨", reference_profile=profile)
    t_old, bpm_old, _ = compose("guofeng", "江南烟雨", reference=False)
    assert bpm_ref == bpm_old
    mel = lambda t: [x for x in t if x["name"] == "melody"][0]["notes"]
    assert mel(t_ref) == mel(t_old), "参考学习不能改主旋律"
    acc = lambda t: sum(len(x["notes"]) for x in t if x["name"] != "melody")
    assert acc(t_ref) > acc(t_old), "参考密度应让伴奏更密"
    # 质量门槛: 单轨 MIDI 跳过
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "single.mid")
        # 手写最小 SMF 单轨 (自测不依赖 mido)
        ev = b""
        for i in range(32):
            ev += bytes([0, 0x90, 60 + i % 5, 90, 0x60, 0x80, 60 + i % 5, 0])
        ev += b"\x00\xff\x2f\x00"
        with open(p, "wb") as f:
            f.write(b"MThd" + (6).to_bytes(4, "big") + (0).to_bytes(2, "big")
                    + (1).to_bytes(2, "big") + (96).to_bytes(2, "big")
                    + b"MTrk" + len(ev).to_bytes(4, "big") + ev)
        stats, reason = _ref_file_stats(p)
        assert stats is None and "单轨" in reason, reason
    # 唱歌现编伴奏共用参考特征: 参考版伴奏更密
    _chords = [(50, [62, 65, 69]), (46, [58, 62, 65]),
               (53, [65, 69, 72]), (48, [60, 64, 67])]
    acc_ref, _, _ = compose_accompaniment(
        "guofeng", _chords, 84, 48, seed_text="江南烟雨",
        reference_profile=profile)
    acc_old, _, _ = compose_accompaniment(
        "guofeng", _chords, 84, 48, seed_text="江南烟雨", reference=False)
    n_ref = sum(len(t["notes"]) for t in acc_ref)
    n_old = sum(len(t["notes"]) for t in acc_old)
    assert n_ref > n_old, (n_ref, n_old)
    # 中国风主奏不限古筝: 情绪选/种子轮换/显式优先在 render 层
    assert pick_guofeng_lead("思念故乡", check_available=False)[1] == "二胡"
    assert pick_guofeng_lead("江湖侠客", check_available=False)[1] == "琵琶"
    assert pick_guofeng_lead("山水桃花", check_available=False)[1] == "竹笛"
    assert pick_guofeng_lead("江南烟雨", check_available=False)[1] == "古筝"
    _rot = {pick_guofeng_lead(f"主题{i}", check_available=False)[1]
            for i in range(24)}
    assert len(_rot) >= 3, _rot  # 无情绪词轮换不只一种
    _gz_t, _st, _nm = guofeng_arp_sample("江湖侠客")
    assert _nm in ("古筝", "二胡", "琵琶", "竹笛")
    assert (_gz_t == "arp") == (_nm == "古筝")
    # 摇滚伴奏降吵 (2026-12-27): 失真吉他 29/30 和弦池
    # 降权 (合计权重 1/4), 抽中降力度+低通滤镜, 非失真不带
    _w = _program_weights("rock", "chord",
                          STYLE_PROGRAMS["rock"]["chord"])
    _pool = STYLE_PROGRAMS["rock"]["chord"]
    assert sum(w for p, w in zip(_pool, _w)
               if p in ROCK_DISTORTED) * 3 == sum(
                   w for p, w in zip(_pool, _w)
                   if p not in ROCK_DISTORTED), (_pool, _w)
    assert "lowpass" in ROCK_CHORD_FILTER
    _rc = [(45, [57, 64, 69]), (41, [53, 60, 65])]
    _dist = 0
    for _i in range(200):
        _t, _s, _b = compose_accompaniment(
            "rock", _rc, 140, 32, seed_text=f"主题{_i}",
            reference=False)
        _tr = [x for x in _t if x["name"] == "chords"][0]
        if _tr["program"] in ROCK_DISTORTED:
            _dist += 1
            assert _tr["filter"] == ROCK_CHORD_FILTER
            assert max(n[3] for n in _tr["notes"]) <= 56
        else:
            assert _tr["filter"] is None
    assert _dist < 70, _dist  # 期望约 50/200, 旧等权约 133
    if shutil.which("ffmpeg"):
        _r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
             "-i", "sine=frequency=440:duration=0.2",
             "-af", ROCK_CHORD_FILTER, "-f", "null", "-"],
            capture_output=True, text=True, timeout=60)
        assert _r.returncode == 0, _r.stderr[-200:]
    real = load_reference_profile()
    if real:
        banned = {"title", "titles", "notes", "sequence", "source_url", "file"}
        assert not (banned & set(real)), real.keys()
        assert real["samples_used"] >= 2
        if real.get("melody"):
            assert not (banned & set(real["melody"]))
    # 唱歌现编旋律参考: 借参数不照抄 (防长片段重合断言在
    # local_sing.melody_reference_selftest)
    import local_sing as _ls
    mel_test = _ls.melody_reference_selftest()
    return {"ok": True, "acc_ref": acc(t_ref), "acc_old": acc(t_old),
            "sing_acc_ref": n_ref, "sing_acc_old": n_old,
            "melody_reference": mel_test,
            "real_profile": real}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("sub")
    p.add_argument("--ctx", default="{}")
    p.add_argument("--arg", default="")
    p.add_argument("--style", default="")
    p.add_argument("--lead", default="")
    p.add_argument("--notes", default="")
    p.add_argument("--density", default="", choices=["", "light", "rich"])
    a = p.parse_args()
    if a.sub == "reference-profile":
        print(json.dumps(load_reference_profile(), ensure_ascii=False))
        return
    if a.sub == "reference-refresh":
        print(json.dumps(refresh_reference_profile(),
                         ensure_ascii=False))
        return
    if a.sub == "reference-export-template":
        print(json.dumps(export_reference_template(a.arg or None),
                         ensure_ascii=False))
        return
    if a.sub == "reference-selftest":
        print(json.dumps(reference_selftest(), ensure_ascii=False))
        return
    if a.sub == "queue-worker":
        queue_worker()
        return
    if a.sub in ("cmd", "ai"):
        ctx = json.loads(a.ctx)
        notes = json.loads(a.notes) if a.notes else None
        style = None
        if a.style:
            style, _, _ = parse_arg(a.style)
            style = style or (a.style if a.style in STYLES else None)
        lead = None
        if a.lead:
            _, lead, _ = parse_arg(a.lead)
        print(json.dumps(cmd_arrange(ctx, a.arg, ai_notes=notes,
                                     style_override=style, lead_override=lead,
                                     density_override=a.density or None),
                         ensure_ascii=False))
        return
    print(json.dumps({"ok": False, "error": "unknown sub"}, ensure_ascii=False))

if __name__ == "__main__":
    main()
