#!/usr/bin/env python3
"""Discord 适配器（完整版，依赖 discord.py）。

流程：监听频道消息 -> 批准频道白名单过滤 -> @ 改昵称显示 ->
只转发 /、# 指令或关键词（或 @ 机器人）-> 调核心
core/ruimiao_plugin.py -> 回复文本/多图/语音条/文件。

能力：
  - @ 改昵称显示：<@id>/<@!id> 按 mentions 换成 @昵称，机器人
    自己的删掉，未知保留 @某人（正文不再留原始 ID）。
  - 引用消息附件并入：message.reference 拉取引用消息（resolved
    优先，没有就 fetch），引用图附件与本条附件一起透传核心
    （RUIMIAO_CONTEXT JSON 的 quoted/attachments）；同条多附件
    回复时多图同条发、上限 10 张，不拼图。
  - 原生斜杠命令注册示例：SLASH_COMMAND_SPECS（/歌う /編曲 等
    四语别名口径见 README），enable_slash_commands 打开后注册
    并 sync；注册失败只记日志不拖垮消息监听。
  - 语音条：ogg/opus + flags=8192（IS_VOICE_MESSAGE）+ waveform/
    duration 走原始 API 发送（build_voice_payload）；普通音频
    文件走附件发送，两者分清。
  - 批准频道白名单：未批准频道直接丢弃，channel_whitelist 为空
    =没有批准频道（默认关）；DM 只主人/管理员/信任名单。
  - 慢任务等待提示：异步指令（ASYNC_COMMANDS）先 typing + 等待
    提示文案；Discord 能主动发言，不带回复窗口说明。
  - 投递不重不丢：发送结果记 delivery_log（JSONL，含 message_id，
    可撤重复）；平台明确拒绝才重试，超时结果不明不盲目重发。
  - B站链接自动解析默认关闭，显式 /B站解析 链接 才解析，失败
    必须回失败说明；按频道开关主人/管理员 /B站解析 开/关/状态。
  - 语言口径（上层逻辑，本适配器只透传）：能确定对方语言按对方
    语言回复，不确定用频道默认语言（default_language 配置）；
    指令别名语言不能冒充对方语言。透传在 RUIMIAO_CONTEXT 里。

用法：pip install discord.py
  cp config.example.json config.json 填 bot_token 后
  python3 forward_discord.py
  python3 forward_discord.py --selftest   # 离线自测（不需 discord.py）
并在 Discord 开发者后台打开 Message Content Intent。
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "core", "ruimiao_plugin.py"))
sys.path.insert(0, os.path.dirname(CORE))
import context_contract as _contract  # noqa: E402  上下文契约单一定义
import prompt_state as _prompt  # noqa: E402  秒回追问共享实现
import inbound_seen as _seen  # noqa: E402  入站去重共享实现

# 异步指令：后台慢慢做，桥接层已处理，不触发「刚才没响应」误报。
ASYNC_COMMANDS = ("说", "说话", "语音回", "唱歌", "编曲", "唱歌编曲", "音效", "环境音", "转文字", "字幕", "压缩视频",
                  "生图", "生视频", "画图", "改图", "面板", "深渊",
                  "speak", "sing", "arrange", "sfx", "ambience", "transcribe", "subtitle", "compress-video", "歌う", "編曲", "効果音", "環境音", "文字起こし", "字幕作成", "動画圧縮", "レンガ投げ")
BILIBILI_LINK_RE = re.compile(r"(bilibili\.com|b23\.tv|BV[0-9A-Za-z]{10})", re.I)
VOICE_MESSAGE_FLAG = 1 << 13  # 8192 IS_VOICE_MESSAGE

# 原生斜杠命令示例（四语别名等价，注册名按频道语言选一套即可；
# Discord 斜杠名须小写、无空格，中文/日文假名汉字可作名）。
SLASH_COMMAND_SPECS = [
    {"name": "歌う", "aliases": ["唱歌", "sing", "唱歌編曲"],
     "description": "歌う（テーマ指定・伴奏付き可）", "arg": "theme"},
    {"name": "編曲", "aliases": ["编曲", "arrange"],
     "description": "編曲（スタイル指定可）", "arg": "theme"},
    {"name": "効果音", "aliases": ["音效", "sfx"],
     "description": "効果音（8bit/警報/ホラー等）", "arg": "name"},
    {"name": "環境音", "aliases": ["环境音", "ambience"],
     "description": "環境音（雨/波/焚き火等）", "arg": "name"},
    {"name": "メニュー", "aliases": ["菜单", "menu"],
     "description": "機能メニュー", "arg": None},
    {"name": "運勢", "aliases": ["运势", "fortune"],
     "description": "今日の運勢", "arg": None},
]

DEFAULTS = {
    "bot_token": "", "core_path": "",
    "keywords": ["运势", "签到", "菜单", "海龟汤", "抽卡"],
    "channel_whitelist": [],       # 批准频道 id；空=没有批准频道、服务器消息全部无视（默认关）
    "guild_whitelist": [],         # 批准服务器 id；非空时再叠一层过滤
    "admin_ids": [],               # 主人/管理员 user id（/B站解析 开关等）
    "owner_ids": [],               # 主人 user id（is_owner；空则退 admin_ids）
    "trusted_ids": [],             # 信任名单 user id（DM 放行）
    "group_kinds": {},             # 频道 id -> acg|wos
    "default_group_kind": "wos",   # DC 默认寒霜套（原神群频道在 group_kinds 改 acg）
    "default_language": "ja",      # 频道默认语言（判不出对方语言时）
    "prompt_state_file": "prompt_state.json",  # 追问状态（运行时，不入仓）
    "enable_slash_commands": False,
    "bilibili_auto_parse": False,
    "bilibili_switch_file": "bilibili_switches.json",
    "delivery_log": "delivery_log.jsonl",
    "seen_file": "seen.json",
    "health_file": "health_state.json",
    "group_approvals_file": "",
    "owner_notify_file": "",
    # 语音频道互动（默认关）：{"guilds": {"<guild_id>": {"enabled": true,
    #   "text_channel_id": "...", "channels": [{"id": "...", "name": "雑談",
    #   "lang": "ja"}]}}, "tts_cmd": [...]}，见 voice_channel.py
    "voice_channel": {},
}
# 原生斜杠显式 contexts=[0,1]（服务器+私信 DM），guild 命令私信不出现
SLASH_CONTEXTS = [0, 1]


def load_cfg(path=None):
    cfg = dict(DEFAULTS)
    p = path or os.path.join(HERE, "config.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            cfg.update(json.load(f))
    cfg["bot_token"] = os.environ.get("DISCORD_BOT_TOKEN") or cfg["bot_token"]
    return cfg


# ---------------------------------------------------------------- 纯逻辑
def command_head(text):
    t = (text or "").strip().replace("／", "/")
    if t[:1] in ("/", "#"):
        t = t[1:].strip()
    return t.split()[0] if t.split() else ""


def is_async_command(text):
    head = command_head(text)
    return any(head == c or head.startswith(c) for c in ASYNC_COMMANDS)


def should_forward(text, cfg, mentioned_bot=False):
    t = (text or "").strip()
    if not t:
        return False
    if t[:1] in ("/", "#"):
        return True
    if command_head(t) in cfg.get("keywords", []):
        return True
    return mentioned_bot  # @ 机器人自由提问交给核心/上层


def replace_mentions(content, self_id="", mentions=None):
    """<@id>/<@!id> 改昵称：自己的删掉，已知 @昵称，未知 @某人。
    mentions: [(id, display_name), ...] 或 [{id, display_name}]。"""
    nick = {}
    for m in mentions or []:
        if isinstance(m, dict):
            nick[str(m.get("id"))] = m.get("display_name") or m.get("name")
        else:
            nick[str(m[0])] = m[1]

    def sub(mo):
        uid = mo.group(1)
        if self_id and uid == str(self_id):
            return ""
        name = nick.get(uid)
        return f"@{name} " if name else "@某人 "

    out = re.sub(r"<@!?(\d+)>", sub, content or "")
    out = re.sub(r"<#(\d+)>", "#频道 ", out)      # 频道提及不留原始 ID
    out = re.sub(r"<@&(\d+)>", "@身份组 ", out)   # 身份组提及同理
    return re.sub(r"[ \t]{2,}", " ", out).strip()


_SLOW_PATTERNS = [
    ("video", r"生视频|做个?视频|做一段视频|动态漫|漫剧|让.{0,12}动起来|make (a |me a )?video|動画を作|ビデオを作"),
    ("image", r"【生图】|生图|改图|画(一|个|张|幅|一下)|帮.{0,8}画|给.{0,12}画|生成.{0,8}(图|图片|插画|壁纸|头像)|draw (me|a|an|us)|generate.{0,12}image|絵を描|描いて"),
    ("arrange", r"编曲|作曲|配乐|编一首|编个曲|arrange|compose|作曲して|編曲して"),
    ("sing", r"唱首歌|唱一首|来一首|点唱|翻唱|照着唱|唱给|给.{0,16}唱|帮.{0,10}唱|唱《|唱一下|唱出来|想听.{0,10}唱|要听.{0,10}唱|(帮我|给我|请|来|要|想听).{0,10}唱歌|歌って|歌を歌|sing (a|me|us|for)|sing a song"),
    ("media", r"转文字|出字幕|加字幕|压缩视频|合成音效|做个音效|transcribe|subtitle"),
    ("generic", r"查资料|搜资料|找资料|写代码|帮我写.{0,10}(文章|代码|脚本|程序|文档|表格)|做个(表格|PPT|文档|海龟汤)|research (this|that)"),
]
def slow_task_kind(text):
    """自由说法慢任务判定(入队/转发核心前秒回等待提示, 避免干等像
    掉线): 只认明确祈使说法, 提问/吐槽/否定不发, 普通闲聊不发。"""
    # 只判用户原话: 桥接拼的内部标注(头像参考/引用/语音回等)不算点单。
    # 2027-01-01 JRX「有没这个可能性?」引用闲聊, 【头像参考】里的
    # 「乱生成形象。发送者本人头像」命中生图正则误发等待提示。整段剥掉。
    t = re.sub(r"\n?【(?:头像参考|引用附件|引用图片推测关联[^】]*|引用图片无候选|引用|语音回|语言要求|等待提示已发)】.*?(?=\n【(?:头像参考|引用附件|引用图片推测关联[^】]*|引用图片无候选|引用|语音回|语言要求|等待提示已发)】|$)", "",
               text or "", flags=re.S).strip()
    if not t:
        return None
    if re.search(r"不会唱|别唱|不要唱|不用唱|别画|不要画|不用画|别生成|不要生成|不用生成", t):
        return None
    if re.search(r"(会不会|能不能|可以吗|会唱歌吗|会画画吗|能唱吗|能画吗)[?？]?\s*$", t) \
            and not re.search(r"帮我|给我|来一|唱一|画一|唱首|画张", t):
        return None
    # 讨论故障/能力不是点单: 提到不能/失败/连带/为什么等是在聊这件事
    # 本身, 没有明确点单说法就不发等待提示, 不无脑触发(2026-12-30)。
    discussing = re.search(
        r"不能|没法|无法|不行|不了|失败|出错|报错|连带|大概率|是不是|可能性|有没有可能|可能吗|"
        r"为什么|为啥|怎么回事|触发|秒回|孤儿|是什么|好用吗|能用吗|"
        r"好了吗|恢复了?吗|什么模型|原理", t)
    explicit_order = re.search(
        r"帮我|给我|请你|麻烦你|再来一|重新(画|生|唱|做|生成|整)|"
        r"再(画|唱|生|做|整)一?(张|首|个|下|幅)?|画一张|唱一首|来一首|来一张", t)
    if discussing and not explicit_order:
        return None
    # 「不能生图就帮我唱首歌」这类: 抹掉被否定的那半句再判类型, 别判反
    s = t
    if discussing:
        s = re.sub(r"(不能|没法|无法|别|不要|不用|没能)"
                   r"(生图|画图|改图|生成图片|唱歌|生视频|做视频|编曲)?", "", t)
        s = re.sub(r"(生图|画图|唱歌|生视频)(失败|出错|不行|不了)", "", s)
    for kind, pat in _SLOW_PATTERNS:
        if re.search(pat, s, re.I):
            return kind
    return None

def wait_hint_text(can_proactive=True, kind=None, lang="zh"):
    """慢任务等待提示。can_proactive True=已确认能主动发言；
    False/None=不能或不确定，多一句回复窗口说明。kind 为自由说法
    慢任务类别时按实际任务说(在唱/在画…), 语言跟随对方。"""
    L = lang if lang in ("ja", "en") else "zh"
    M = {
        "sing": {"zh": "🎤 收到，在准备唱了，稍等一下，好了发语音条~",
                 "ja": "🎤 受け取ったよ、歌の準備中。少し待ってね、できたらボイスで送るね~",
                 "en": "🎤 Got it, getting the song ready — hang tight, I'll send the voice note when it's done~"},
        "arrange": {"zh": "🎹 收到，在编了，稍等一下，好了发语音条~",
                    "ja": "🎹 受け取ったよ、編曲中。少し待ってね、できたらボイスで送るね~",
                    "en": "🎹 Got it, arranging now — hang tight, I'll send it when it's done~"},
        "image": {"zh": "🎨 收到，在画啦，可能有点慢，好了马上发~",
                  "ja": "🎨 受け取ったよ、描いてる最中。少し時間がかかるかも、できたらすぐ送るね~",
                  "en": "🎨 Got it, drawing now — it may take a bit, I'll send it as soon as it's ready~"},
        "video": {"zh": "🎬 收到，在做视频啦，可能有点慢，好了马上发~",
                  "ja": "🎬 受け取ったよ、動画を作ってる最中。少し時間がかかるかも、できたらすぐ送るね~",
                  "en": "🎬 Got it, making the video now — it may take a bit, I'll send it when it's ready~"},
        "media": {"zh": "🎧 收到，处理中，稍等一下，好了发你~",
                  "ja": "🎧 受け取ったよ、処理中。少し待ってね、できたら送るね~",
                  "en": "🎧 Got it, processing now — hang tight, I'll send it when it's done~"},
    }
    base = M.get(kind, {}).get(L) or "收到啦，这个要花一点时间，做好了马上发出来，稍等一下哦。"
    if can_proactive:
        return base
    return base + "要是等太久还没发出来就是回复窗口过了，再 @ 我一下就行。"


def contains_bilibili_link(text):
    return bool(BILIBILI_LINK_RE.search(text or ""))


def bilibili_action(text, group_id, cfg, switches, user_id):
    if command_head(text) == "B站解析":
        arg = (text or "").strip().lstrip("/#").strip()[len("B站解析"):].strip()
        if arg in ("开", "关", "状态"):
            if str(user_id) not in [str(a) for a in cfg.get("admin_ids", [])]:
                return "denied", "这个开关只有主人/管理员能改哦。"
            if arg == "状态":
                on = switches.get(str(group_id), bool(cfg.get("bilibili_auto_parse")))
                return "status", f"本频道 B站链接自动解析：{'开' if on else '关'}（默认关）。"
            switches[str(group_id)] = arg == "开"
            return ("switch_on" if arg == "开" else "switch_off"), \
                f"本频道 B站链接自动解析已{'开启' if arg == '开' else '关闭'}。"
        return "parse", None
    if contains_bilibili_link(text):
        on = switches.get(str(group_id), bool(cfg.get("bilibili_auto_parse")))
        if on:
            return "auto", None
    return None, None


def plan_attachments(paths, limit=10):
    """多图同条发、上限 10 张分批，不拼图。"""
    paths = list(paths or [])
    return [paths[i:i + limit] for i in range(0, len(paths), limit)]


def chunk_text(text, limit=2000):
    """Discord 单条 2000 字上限，按行优先切分。"""
    text = text or ""
    if len(text) <= limit:
        return [text] if text else []
    chunks, cur = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) > limit:
            chunks.append(cur)
            cur = line
        else:
            cur += line
    if cur:
        chunks.append(cur)
    return chunks


def build_voice_payload(duration_secs, waveform_bytes=b"", filename="voice.ogg"):
    """真语音条 payload：flags=8192 + waveform(base64) + duration。
    配合 multipart 上传 ogg/opus 文件（attachments[0]）。"""
    return {
        "flags": VOICE_MESSAGE_FLAG,
        "attachments": [{
            "id": "0", "filename": filename,
            "duration_secs": float(duration_secs),
            "waveform": base64.b64encode(waveform_bytes or b"\x00" * 32).decode(),
        }],
    }


def classify_send_error(exc):
    """discord.HTTPException 等平台明确拒绝=没送达；超时=不明。"""
    name = type(exc).__name__
    if name in ("HTTPException", "Forbidden", "NotFound", "RateLimited"):
        return "not_delivered"
    return "unknown"


class DeliveryLog(_contract.DeliveryLog):
    """投递记录（共享实现：索引封顶5000、坏行跳过）。"""
    def __init__(self, path):
        super().__init__(path, base_dir=HERE)


def health_path(cfg):
    p = cfg.get("health_file") or "health_state.json"
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def update_health(cfg, **fields):
    return _contract.update_health_state(health_path(cfg), **fields)


def health_payload(cfg, now=None):
    bound = bool(cfg.get("bot_token")
                 and not str(cfg["bot_token"]).startswith("YOUR_"))
    return _contract.read_health_payload(
        health_path(cfg), bound=bound, mode="gateway",
        api_base="https://discord.com/api", now=now)


# ---------------------------------------------------------------- 核心调用
def call_core(cfg, text, name, user_id, group, context=None):
    core = cfg.get("core_path") or CORE
    env = dict(os.environ)
    if context is not None:
        env["RUIMIAO_CONTEXT"] = json.dumps(context, ensure_ascii=False)
    p = subprocess.run([sys.executable, core, text, "--name", str(name),
                        "--user-id", str(user_id), "--group", str(group or "")],
                       capture_output=True, text=True, timeout=120, env=env)
    lines = (p.stdout or "").strip().splitlines()
    return json.loads(lines[-1]) if lines else {"ok": False, "error": "核心无输出"}


def _switch_path(cfg):
    p = cfg.get("bilibili_switch_file") or "bilibili_switches.json"
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def load_switches(cfg):
    try:
        with open(_switch_path(cfg), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_switches(cfg, switches):
    with open(_switch_path(cfg), "w", encoding="utf-8") as f:
        json.dump(switches, f, ensure_ascii=False)


def attachment_dicts(attachments):
    return [{"filename": getattr(a, "filename", ""),
             "url": getattr(a, "url", ""),
             "content_type": getattr(a, "content_type", "") or "",
             "size": getattr(a, "size", 0)} for a in attachments or []]


def channel_allowed(cfg, channel_id, guild_id, user_id):
    """批准判定：服务器频道须在 channel_whitelist（空白名单=无批准
    频道、全部无视，默认关），guild_whitelist 非空再叠过滤；
    DM（无 guild）只主人/管理员/信任名单放行（COMMON 私信口径）。"""
    if guild_id is None:
        flags = _contract.owner_flags(cfg, user_id)
        return flags["is_owner"] or flags["is_admin"] or flags["is_trusted"]
    wl = _contract.approved_keys(cfg, HERE, "dc", "discord",
                                 cfg.get("channel_whitelist", []))
    if str(channel_id) not in wl:
        return False
    gwl = [str(g) for g in cfg.get("guild_whitelist", [])]
    if gwl and str(guild_id) not in gwl:
        return False
    return True


def should_register_unapproved(cfg, *, guild_id, channel_id,
                               mentioned_bot=False, explicit=False,
                               guild_channel_ids=None):
    """未批准登记判定：已批准服务器的其他频道普通说话不登记
    （如介绍频道有人打招呼），只有 @机器人/显式调用（斜杠），
    或整个服务器还没有批准频道（新服务器）才登记待批准。
    guild_channel_ids 传该服务器全部频道 id 用于认已批准服务器；
    拿不到时退 guild_whitelist 判定，都没有按新服务器处理。"""
    if guild_id is None:
        return False
    approved = _contract.approved_keys(cfg, HERE, "dc", "discord",
                                       cfg.get("channel_whitelist", []))
    if str(channel_id) in approved:
        return False
    if mentioned_bot or explicit:
        return True
    if str(guild_id) in [str(g) for g in cfg.get("guild_whitelist", [])]:
        return False
    if guild_channel_ids is not None and approved.intersection(
            str(c) for c in guild_channel_ids):
        return False
    return True


def build_dc_context(cfg, *, user_id, name, channel_id, guild_id,
                     message_id="", quoted=None, attachments=None,
                     mentions=None):
    return _contract.build_context(
        cfg, adapter="discord", platform="dc", user_id=user_id, name=name,
        group_key=channel_id if guild_id is not None
        else f"c2c:{user_id}",
        is_group=guild_id is not None, message_id=message_id,
        quoted=quoted,
        quoted_text=(quoted or {}).get("text", ""),
        quoted_name=(quoted or {}).get("author_name", ""),
        has_quote=bool(quoted), attachments=attachments or [],
        mentions=mentions or [], default_group_kind="wos",
        extra={"channel_id": channel_id, "guild_id": guild_id})


def prompt_step(cfg, context, user_id, text, mentioned_bot=False):
    return _prompt.store_for(cfg, HERE).resolve(
        context["group_key"], user_id, text,
        mentioned_bot=mentioned_bot,
        has_attachments=bool(context.get("attachments")))


def note_prompt(cfg, context, user_id, result):
    _prompt.store_for(cfg, HERE).note_result(
        context["group_key"], user_id, result)


# ---------------------------------------------------------------- 主程序

# ---------------------------------------------------------------- 语音频道
# 语音本体在 voice_channel.py 侧车（DAVE 强制加密）；本适配器管
# 开关/指令/事件回路，IPC 走 voice_data/ 下 jsonl。默认关：
# config voice_channel.guilds.<id>.enabled 没开不启动侧车，
# 只进白名单语音频道。回复语言按说话人定（日文频道说中文
# 接中文、中文频道说日文接日文），频道语言只作兜底；
# 喊锐喵/问锐喵才接，闲聊不接（判定在侧车）。
VC_CMDS = {"语音频道", "語音頻道", "ボイスチャンネル", "ボイス",
           "voice-channel", "voicechannel", "vc"}
VC_DATA = os.path.join(HERE, "voice_data")


def vc_channel_lang(name, configured=None):
    if configured:
        return configured
    return "zh" if re.search(r"中文|汉语|漢語|chinese", str(name or ""),
                             re.I) else "ja"


def vc_reply_lang(ev):
    """说话人语言优先于频道语言；明确要求某种语言再优先一层。"""
    text = str((ev or {}).get("transcript") or "")
    for code, names in (
            ("zh", r"中文|汉语|漢語|普通话|中国語|chinese"),
            ("ja", r"日语|日文|日本语|日本語|japanese"),
            ("en", r"英语|英文|英語|english")):
        if re.search(rf"(用|以|改用|换成|說|说|讲|講).{{0,4}}(?:{names})"
                     rf"|(?:{names})(说|講|讲|回|回复|回答|で話|で答|で言)",
                     text, re.I):
            return code
    return (ev or {}).get("lang") or (ev or {}).get("channel_lang") or "ja"


def vc_text_plan(voice_approved, voice_channel_id, fallback_id):
    """语音频道自带文字优先, 发失败回退普通批准频道。"""
    voice = str(voice_channel_id) if voice_approved and voice_channel_id else ""
    fallback = str(fallback_id) if fallback_id and str(fallback_id) != voice else ""
    return {"primary": voice or fallback,
            "fallback": fallback if voice else ""}


def vc_sing_announce(title, lang):
    """上麦唱歌/放歌: TTS 只报歌名应一声, 不念歌词。"""
    t = re.sub(r"\.(mp3|wav|ogg|opus|m4a|flac)$", "",
               str(title or ""), flags=re.I).strip()[:80]
    if not t:
        return "歌うね。" if lang == "ja" else "好，开唱。"
    if lang == "ja":
        return f"「{t}」歌うね。"
    if lang == "en":
        return f'Singing "{t}".'
    return f"好，唱《{t}》。"


def vc_spoken_text(text):
    clean = re.sub(r"[*_`#>\[\]]", "", str(text or "")).strip()
    if re.search(r"(唱|歌|歌う|sing)", clean, re.I) and \
            re.search(r"《[^》]+》|「[^」]+」", clean):
        first = re.split(r"(?<=[。！？!?])|\n", clean)[0].strip()
        if first:
            return first[:80]
    return clean[:300]

def vc_parse_command(text):
    """'/语音频道 进 雑談' -> ('进', '雑談')；不是语音指令回 None。"""
    t = (text or "").strip().replace("／", "/")
    if t[:1] in ("/", "#"):
        t = t[1:].strip()
    parts = t.split(None, 1)
    if not parts or parts[0] not in VC_CMDS:
        return None
    arg = parts[1].strip() if len(parts) > 1 else ""
    sub = arg.split(None, 1)
    return ((sub[0].lower() if sub else "状态"),
            sub[1].strip() if len(sub) > 1 else "")


def vc_write_config(cfg):
    os.makedirs(VC_DATA, exist_ok=True)
    vc = dict(cfg.get("voice_channel") or {})
    owners = cfg.get("owner_ids") or cfg.get("admin_ids") or []
    if owners:
        vc["owner_id"] = str(owners[0])
    path = os.path.join(VC_DATA, "voice_channel.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(vc, fh, ensure_ascii=False)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return vc


def vc_any_enabled(cfg):
    guilds = (cfg.get("voice_channel") or {}).get("guilds") or {}
    return any(isinstance(g, dict) and g.get("enabled")
               for g in guilds.values())


def vc_control(ctrl):
    d = os.path.join(VC_DATA, "voice_channel")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "control.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({**ctrl, "at": int(time.time())},
                            ensure_ascii=False) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--health", action="store_true",
                    help="只读健康契约 JSON（不联网）")
    ap.add_argument("--notify-owner", action="store_true",
                    help="stdin 读正文发主人 DM（通知出口）")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    cfg = load_cfg(args.config)
    if args.health:
        print(json.dumps(health_payload(cfg), ensure_ascii=False))
        return 0
    if not cfg["bot_token"] or cfg["bot_token"].startswith("YOUR_"):
        print("先在 config.json 填 bot_token（或设环境变量 DISCORD_BOT_TOKEN）")
        return 1
    try:
        import discord
        from discord import app_commands
    except ImportError:
        print("需要先 pip install discord.py", file=sys.stderr)
        return 1
    import asyncio

    if args.notify_owner:
        text = sys.stdin.read().strip()
        owners = list(cfg.get("owner_ids", []) or cfg.get("admin_ids", []))
        if not owners or not text:
            print(json.dumps({"status": "not_configured"},
                             ensure_ascii=False))
            return 0
        async def _notify():
            intents = discord.Intents.default()
            c = discord.Client(intents=intents)
            try:
                await c.login(cfg["bot_token"])
                user = await c.fetch_user(int(owners[0]))
                await user.send(text[:2000])
                print(json.dumps({"status": "sent"}, ensure_ascii=False))
            except Exception as e:
                print(json.dumps({"status": "failed",
                                  "error": type(e).__name__},
                                 ensure_ascii=False))
            finally:
                await c.close()
        asyncio.run(_notify())
        return 0

    log = DeliveryLog(cfg.get("delivery_log") or "delivery_log.jsonl")
    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)
    tree = app_commands.CommandTree(client)

    async def send_result(channel, r, inbound_id, sender=None):
        """文本按 2000 切分逐段 dedup（chunk 序号进 key）；sender
        可传 interaction.followup.send，斜杠 followup 同样切分记日志。"""
        async def _send(content=None, files=None, file=None):
            if sender is not None:
                return await sender(content, files=files or
                                    ([file] if file else None))
            return await channel.send(content, files=files,
                                      file=file)
        group_key = getattr(channel, "id", "")
        images = r.get("image_paths") or \
            ([r["image_path"]] if r.get("image_path") else [])
        images = [p for p in images if os.path.exists(p)]
        text = r.get("text") or ""
        batches = plan_attachments(images, 10)
        first = True
        for idx, chunk in enumerate(chunk_text(text) or [""]):
            key = _contract.dedup_key("discord", "text", group_key,
                                      inbound_id, idx, chunk)
            if log.seen(key):
                first = False
                continue
            files = []
            if first and batches:
                files = [discord.File(p) for p in batches.pop(0)]
            try:
                sent = await _send(chunk or None, files=files or None)
                log.record(dedup_key=key, status="sent",
                           message_id=getattr(sent, "id", None))
            except Exception as e:
                log.record(dedup_key=key, status=classify_send_error(e),
                           error=str(e)[:300])
                raise
            first = False
        for idx, batch in enumerate(batches):
            key = _contract.dedup_key("discord", "image", group_key,
                                      inbound_id, idx, "|".join(batch))
            if log.seen(key):
                continue
            sent = await _send(
                files=[discord.File(p) for p in batch])
            log.record(dedup_key=key, status="sent",
                       message_id=getattr(sent, "id", None))
        if r.get("voice_path") and os.path.exists(r["voice_path"]) \
                and sender is None:
            await send_voice_message(channel, r["voice_path"],
                                     r.get("voice_duration", 0),
                                     r.get("voice_waveform", b""),
                                     inbound_id=inbound_id)
        for k in ("file_path", "document_path"):
            if r.get(k) and os.path.exists(r[k]):
                key = _contract.dedup_key("discord", "file", group_key,
                                          inbound_id, 0, r[k])
                if log.seen(key):
                    continue
                sent = await _send(file=discord.File(r[k]))
                log.record(dedup_key=key, status="sent",
                           message_id=getattr(sent, "id", None))

    async def send_voice_message(channel, path, duration, waveform,
                                 inbound_id=None):
        """真语音条：原始 API multipart + flags=8192。失败如实报错，
        不冒充语音条发普通附件（上层可决定是否降级）。"""
        import aiohttp
        payload = build_voice_payload(duration or 1, waveform,
                                      os.path.basename(path))
        form = aiohttp.FormData()
        form.add_field("payload_json", json.dumps(payload))
        with open(path, "rb") as f:
            data = f.read()
        form.add_field("files[0]", data, filename=os.path.basename(path),
                       content_type="audio/ogg")
        route = discord.http.Route(
            "POST", "/channels/{channel_id}/messages",
            channel_id=channel.id)
        resp = await client.http.request(route, form=form)
        log.record(dedup_key=_contract.dedup_key(
            "discord", "voice", channel.id, inbound_id, 0, path),
            status="sent",
                   message_id=(resp or {}).get("id"))
        return resp

    if cfg.get("enable_slash_commands"):
        for spec in SLASH_COMMAND_SPECS:
            def make_callback(spec=spec):
                async def callback(interaction, theme: str = ""):
                    if not channel_allowed(cfg, interaction.channel_id,
                                           interaction.guild_id,
                                           interaction.user.id):
                        # 斜杠是显式调用, 等同 @: 登记待批准
                        if should_register_unapproved(
                                cfg, guild_id=interaction.guild_id,
                                channel_id=interaction.channel_id,
                                explicit=True):
                            _contract.register_unapproved(
                                cfg, HERE, "dc", "discord",
                                interaction.channel_id,
                                getattr(interaction.channel, "name", ""))
                        await interaction.response.send_message(
                            "このチャンネルはまだ承認されていません。",
                            ephemeral=True)
                        return
                    store = _seen.store_for(cfg, HERE)
                    if store.check_and_mark(
                            "discord", "interaction",
                            interaction.channel_id, interaction.id):
                        return
                    await interaction.response.defer()
                    text = f"/{spec['aliases'][0]} {theme}".strip()
                    context = build_dc_context(
                        cfg, user_id=interaction.user.id,
                        name=interaction.user.display_name,
                        channel_id=interaction.channel_id,
                        guild_id=interaction.guild_id,
                        message_id=interaction.id)
                    try:
                        r = await asyncio.to_thread(
                            call_core, cfg, text,
                            interaction.user.display_name,
                            interaction.user.id, interaction.channel_id,
                            context)
                    except Exception as e:
                        r = {"text": f"这条没处理成功：{e}"}
                    note_prompt(cfg, context, interaction.user.id, r)
                    if not r.get("text"):
                        r = dict(r, text="（无回复）")
                    await send_result(
                        interaction.channel, r, interaction.id,
                        sender=interaction.followup.send)
                return callback
            try:
                cmd = app_commands.Command(
                    name=spec["name"], description=spec["description"],
                    callback=make_callback())
                # contexts=[0,1] 显式注册（服务器+DM）；discord.py
                # 版本差异下尽力设置，不让注册失败拖垮监听
                try:
                    cmd.contexts = [
                        discord.InteractionContextType.guild,
                        discord.InteractionContextType.bot_dm]
                except Exception:
                    try:
                        app_commands.allowed_contexts(
                            guilds=True, dms=True,
                            private_channels=False)(cmd)
                    except Exception:
                        pass
                tree.add_command(cmd)
            except Exception as e:
                print(f"斜杠命令 /{spec['name']} 注册失败：{e}", file=sys.stderr)

    _heartbeat_task = None

    async def _heartbeat():
        while True:
            await asyncio.sleep(30)
            update_health(cfg, gateway_connected=True, connected=True)

    _vc = {"child": None, "offset": None, "hold": set(),
           "bot_channel": {}, "tasks": {}}

    def _vc_supervise():
        want = vc_any_enabled(cfg)
        child = _vc["child"]
        if want and (child is None or child.poll() is not None):
            vc_write_config(cfg)
            env = dict(os.environ, DISCORD_DATA_DIR=VC_DATA,
                       DISCORD_BOT_TOKEN=cfg["bot_token"])
            logf = open(os.path.join(VC_DATA, "voice_channel",
                                     "sidecar.log"), "a")
            _vc["child"] = subprocess.Popen(
                [sys.executable, os.path.join(HERE, "voice_channel.py")],
                cwd=HERE, env=env, stdout=logf, stderr=logf)
        elif not want and child is not None and child.poll() is None:
            child.terminate()
            _vc["child"] = None

    async def _vc_events():
        events = os.path.join(VC_DATA, "voice_channel", "events.jsonl")
        while True:
            await asyncio.sleep(1)
            _vc_supervise()
            try:
                if not os.path.exists(events):
                    continue
                size = os.path.getsize(events)
                if _vc["offset"] is None:
                    _vc["offset"] = size
                    continue
                if size < _vc["offset"]:
                    _vc["offset"] = 0
                if size == _vc["offset"]:
                    continue
                with open(events, "rb") as fh:
                    fh.seek(_vc["offset"])
                    chunk = fh.read()
                _vc["offset"] = size
                for line in chunk.decode("utf-8", "ignore").splitlines():
                    if not line.strip():
                        continue
                    ev = json.loads(line)
                    if ev.get("type") != "utterance":
                        continue
                    # 转写/回复/歌词发语音频道自带文字, 失败回退
                    # 普通批准频道并记日志; 进出/错误不发文字。
                    gid = str(ev.get("guild_id") or "")
                    g = ((cfg.get("voice_channel") or {})
                         .get("guilds") or {}).get(gid) or {}
                    voice_id = str(ev.get("voice_channel_id") or "")
                    approved = bool(g.get("enabled")) and any(
                        str(c.get("id")) == voice_id
                        for c in g.get("channels") or [])
                    plan = vc_text_plan(
                        approved, voice_id,
                        ev.get("text_channel_id")
                        or g.get("text_channel_id"))
                    ch = client.get_channel(int(plan["primary"] or 0))
                    fb = client.get_channel(int(plan["fallback"] or 0)) \
                        if plan["fallback"] else None
                    if ch is None and fb is None:
                        continue
                    if ch is None:
                        ch, fb = fb, None
                    lang = vc_reply_lang(ev)

                    async def _vc_send(content=None, result=None):
                        for target in (ch, fb):
                            if target is None:
                                continue
                            try:
                                if result is not None:
                                    await send_result(
                                        target, result,
                                        f"vc-{int(time.time())}")
                                else:
                                    await target.send(content)
                                return target
                            except Exception as e:
                                print("vc text post failed:",
                                      getattr(target, "id", ""),
                                      type(e).__name__,
                                      "-> fallback" if target is ch
                                      and fb is not None else "",
                                      file=sys.stderr)
                        return None

                    await _vc_send(
                        f"🎙️ {ev.get('user_name')}："
                        f"{str(ev.get('transcript'))[:500]}")
                    ctx = build_dc_context(
                        cfg, user_id=ev.get("user_id"),
                        name=ev.get("user_name"),
                        channel_id=ch.id, guild_id=ev.get("guild_id"))
                    text = (f"【语音频道】{ev.get('user_name')} 在语音频道"
                            f"「{ev.get('voice_channel_name')}」对你说："
                            f"{ev.get('transcript')}\n【语音回复】回复会用 "
                            f"TTS 在语音频道念出来并同步发该语音频道自带文字区："
                            f"口语化简短（150字内）、"
                            f"不要 markdown，按说话人语言（{lang}）回答，"
                            f"不要因为频道默认语言改口。"
                            f"【上麦唱歌】唱歌/放歌请求走现有唱歌渲染，"
                            f"回复只应一声报歌名，不要念歌词、不要把歌词"
                            f"贴进回复；歌词发语音频道文字区，渲染好"
                            f"直接在语音频道播。")
                    r = await asyncio.to_thread(
                        call_core, cfg, text, ev.get("user_name"),
                        ev.get("user_id"), ch.id, ctx)
                    reply = (r or {}).get("text") or ""
                    # 唱歌成品上麦播: 歌词发语音文字, TTS 只报歌名
                    audio = (r or {}).get("voice_path") or \
                        (r or {}).get("audio_path")
                    if audio and os.path.exists(audio) and approved:
                        if reply:
                            await _vc_send(reply[:2000])
                        m = re.search(r"《([^》]+)》|「([^」]+)」", reply)
                        title = (m.group(1) or m.group(2)) if m else ""
                        vc_control({"action": "say", "guild_id": gid,
                                    "text": vc_sing_announce(title, lang),
                                    "lang": lang})
                        vc_control({"action": "play_file",
                                    "guild_id": gid, "path": audio,
                                    "title": title or os.path.basename(audio)})
                    elif reply:
                        await _vc_send(result=r)
                        vc_control({"action": "say",
                                    "guild_id": gid,
                                    "text": vc_spoken_text(reply),
                                    "lang": lang})
            except Exception as e:
                print("语音事件回路错误：", e, file=sys.stderr)


    def _vc_follow_eval(guild):
        """跟人上麦：有人进批准频道自动跟、没人自动退、多人优先
        跟主人所在频道；手动退后本轮不跟回（全空恢复）。"""
        gid = str(guild.id)
        g = ((cfg.get("voice_channel") or {}).get("guilds") or {}).get(gid)
        if not g or not g.get("enabled") or g.get("follow") is False:
            return
        approved = {str(c["id"]) for c in g.get("channels") or []}
        occ = {}
        for ch in guild.voice_channels:
            if str(ch.id) not in approved:
                continue
            humans = [m for m in ch.members if not m.bot]
            if humans:
                occ[str(ch.id)] = humans
        bot_ch = _vc["bot_channel"].get(gid)
        if not occ:
            _vc["hold"].discard(gid)
            if bot_ch:
                _vc["bot_channel"].pop(gid, None)
                vc_control({"action": "leave", "guild_id": gid})
            return
        if gid in _vc["hold"]:
            return
        owners = {str(x) for x in (cfg.get("owner_ids")
                                   or cfg.get("admin_ids") or [])}
        preferred = next((ch for ch, ms in occ.items()
                          if any(str(m.id) in owners for m in ms)), None)
        if not preferred:
            if bot_ch in occ:
                return
            preferred = max(occ, key=lambda c: len(occ[c]))
        if bot_ch == preferred:
            return
        _vc_supervise()
        _vc["bot_channel"][gid] = preferred
        vc_control({"action": "join", "guild_id": gid,
                    "voice_channel_id": preferred,
                    "text_channel_id": g.get("text_channel_id")})

    def _vc_follow_schedule(guild):
        gid = str(guild.id)
        g = ((cfg.get("voice_channel") or {}).get("guilds") or {}).get(gid)
        if not g or not g.get("enabled") or g.get("follow") is False:
            return
        old = _vc["tasks"].get(gid)
        if old and not old.done():
            old.cancel()
        approved = {str(c["id"]) for c in g.get("channels") or []}
        occupied = any(str(ch.id) in approved
                       and any(not m.bot for m in ch.members)
                       for ch in guild.voice_channels)

        async def _later():
            await asyncio.sleep(3 if occupied else 10)
            _vc_follow_eval(guild)
        _vc["tasks"][gid] = asyncio.ensure_future(_later())

    @client.event
    async def on_voice_state_update(member, before, after):
        if member.bot or member.guild is None:
            return
        if before.channel is not after.channel:
            _vc_follow_schedule(member.guild)

    @client.event
    async def on_ready():
        nonlocal _heartbeat_task
        update_health(cfg, gateway_connected=True, connected=True,
                      disconnected_since=None,
                      last_event_at=int(time.time()))
        if _heartbeat_task is None or _heartbeat_task.done():
            _heartbeat_task = asyncio.ensure_future(_heartbeat())
        if not _vc.get("task") or _vc["task"].done():
            _vc["task"] = asyncio.ensure_future(_vc_events())
        for _guild in client.guilds:
            _vc_follow_schedule(_guild)
        print(f"Discord 已登录：{client.user}")
        if cfg.get("enable_slash_commands"):
            try:
                await tree.sync()
            except Exception as e:
                print("斜杠命令 sync 失败（消息监听不受影响）：", e,
                      file=sys.stderr)

    @client.event
    async def on_resumed():
        update_health(cfg, gateway_connected=True, connected=True,
                      disconnected_since=None)

    @client.event
    async def on_disconnect():
        update_health(cfg, gateway_connected=False, connected=False,
                      disconnected_since=int(time.time()))

    @client.event
    async def on_guild_channel_create(channel):
        # 新频道只在新服务器才登记；已批准服务器新建频道不登记，
        # 等有人 @ 再说，频道里安静
        guild = channel.guild
        if guild is not None and should_register_unapproved(
                cfg, guild_id=guild.id, channel_id=channel.id,
                guild_channel_ids=[c.id for c in guild.channels]):
            _contract.register_unapproved(
                cfg, HERE, "dc", "discord", channel.id,
                getattr(channel, "name", ""))

    @client.event
    async def on_message(message):
        if message.author.bot:
            return
        if not channel_allowed(cfg, message.channel.id,
                               message.guild.id if message.guild else None,
                               message.author.id):
            if message.guild is not None:
                _self_id = client.user.id if client.user else ""
                _mentioned = bool(_self_id) and any(
                    str(m.id) == str(_self_id) for m in message.mentions)
                # 已批准服务器其他频道普通说话不登记；@ 或新服务器才登记
                if should_register_unapproved(
                        cfg, guild_id=message.guild.id,
                        channel_id=message.channel.id,
                        mentioned_bot=_mentioned,
                        guild_channel_ids=[c.id for c in
                                           message.guild.channels]):
                    _contract.register_unapproved(
                        cfg, HERE, "dc", "discord", message.channel.id,
                        getattr(message.channel, "name", ""))
            return  # 未批准频道/陌生人 DM 直接丢弃，安静
        store = _seen.store_for(cfg, HERE)
        if store.check_and_mark("discord", "message",
                                message.channel.id, message.id):
            return  # 重放去重
        update_health(cfg, last_event_at=int(time.time()))
        self_id = client.user.id if client.user else ""
        mentioned_bot = bool(self_id) and f"<@{self_id}>" in message.content \
            or bool(self_id) and f"<@!{self_id}>" in message.content
        mentions = [(m.id, m.display_name) for m in message.mentions]
        text = replace_mentions(message.content, self_id, mentions)
        if not text:
            return
        # 引用消息附件并入
        quoted = None
        if message.reference is not None:
            ref = message.reference.resolved
            if ref is None and message.reference.message_id:
                try:
                    ref = await message.channel.fetch_message(
                        message.reference.message_id)
                except Exception:
                    ref = None
            if ref is not None and hasattr(ref, "content"):
                quoted = {
                    "message_id": ref.id,
                    "author_id": ref.author.id,
                    "author_name": ref.author.display_name,
                    "text": replace_mentions(
                        ref.content, self_id,
                        [(m.id, m.display_name) for m in ref.mentions]),
                    "attachments": attachment_dicts(ref.attachments),
                }
        context = build_dc_context(
            cfg, user_id=message.author.id,
            name=message.author.display_name,
            channel_id=message.channel.id,
            guild_id=message.guild.id if message.guild else None,
            message_id=message.id, quoted=quoted,
            attachments=attachment_dicts(message.attachments),
            mentions=[{"uid": m.id, "name": m.display_name}
                      for m in message.mentions])
        pr = prompt_step(cfg, context, message.author.id, text,
                         mentioned_bot=mentioned_bot)
        if pr["action"] == "cancel":
            await message.channel.send("好，取消了。")
            return
        if pr["action"] == "answer":
            text = pr["text"]
        _vc_cmd = vc_parse_command(text) if message.guild else None
        if _vc_cmd:
            sub, rest = _vc_cmd
            gid = str(message.guild.id)
            vc = dict(cfg.get("voice_channel") or {})
            guilds = dict(vc.get("guilds") or {})
            g = dict(guilds.get(gid) or {"enabled": False, "channels": []})
            is_admin = message.author.id in (
                list(cfg.get("owner_ids") or [])
                + list(cfg.get("admin_ids") or []))
            ja = (cfg.get("default_language") or "ja") == "ja"
            if sub in ("开", "開啟", "开启", "オン", "on", "enable"):
                if not is_admin:
                    await message.channel.send(
                        "オン/オフは管理人だけだよ。" if ja
                        else "开关只有主人/管理员能改。")
                    return
                voice = [c for c in message.guild.channels
                         if str(getattr(c, "type", "")) == "voice"]
                g.update(enabled=True, follow=True,
                         text_channel_id=str(message.channel.id),
                         channels=[{"id": str(c.id), "name": c.name,
                                    "lang": vc_channel_lang(c.name)}
                                   for c in voice])
                guilds[gid] = g
                vc["guilds"] = guilds
                cfg["voice_channel"] = vc
                vc_write_config(cfg)
                _vc_supervise()
                lst = "、".join(f"{c['name']}({c['lang']})"
                                 for c in g["channels"])
                await message.channel.send(
                    f"ボイス機能オン。承認：{lst}。/ボイスチャンネル 入る で入るよ。"
                    if ja else
                    f"语音频道功能开了。批准频道：{lst}。发 /语音频道 进 让我进你所在的频道。")
                return
            if sub in ("关", "關閉", "关闭", "オフ", "off", "disable"):
                if not is_admin:
                    await message.channel.send(
                        "オン/オフは管理人だけだよ。" if ja
                        else "开关只有主人/管理员能改。")
                    return
                vc_control({"action": "leave", "guild_id": gid})
                g["enabled"] = False
                guilds[gid] = g
                vc["guilds"] = guilds
                cfg["voice_channel"] = vc
                vc_write_config(cfg)
                await message.channel.send(
                    "ボイス機能オフにしたよ。" if ja else "语音频道功能关了。")
                return
            if not g.get("enabled"):
                await message.channel.send(
                    "ボイス機能はまだオフ（既定オフ）。管理人が /ボイスチャンネル オン で有効化してね。"
                    if ja else
                    "语音频道功能还没开（默认关），主人/管理员发 /语音频道 开 启用。")
                return
            if sub in ("进", "進", "入る", "join", "来", "来て"):
                target = None
                if rest:
                    # 精准匹配: 白名单内按 id 定位, 名字只认全等
                    target = next((c for c in g.get("channels") or []
                                   if c["name"] == rest), None)
                elif getattr(message.author, "voice", None) \
                        and message.author.voice.channel:
                    cur = str(message.author.voice.channel.id)
                    target = next((c for c in g.get("channels") or []
                                   if str(c["id"]) == cur), None)
                if not target:
                    await message.channel.send(
                        "先に承認済みボイスに入るか名前を指定してね。" if ja
                        else "你先进一个批准的语音频道，或者带频道名。")
                    return
                _vc["hold"].discard(gid)
                _vc_supervise()
                vc_control({"action": "join", "guild_id": gid,
                            "voice_channel_id": str(target["id"]),
                            "text_channel_id": str(message.channel.id)})
                await message.channel.send(
                    f"「{target['name']}」に入るね…" if ja
                    else f"好，进「{target['name']}」…")
                return
            if sub in ("退", "出る", "leave", "出去", "离开"):
                _vc["hold"].add(gid)
                _vc["bot_channel"].pop(gid, None)
                vc_control({"action": "leave", "guild_id": gid})
                await message.channel.send(
                    "ボイスから出るね。" if ja else "好，退出语音频道。")
                return
            if sub in ("停", "止める", "stop", "停止"):
                vc_control({"action": "stop", "guild_id": gid})
                await message.channel.send("止めたよ。" if ja else "停了。")
                return
            if sub in ("说", "說", "言う", "say", "读", "読む"):
                if rest:
                    vc_control({"action": "say", "guild_id": gid,
                                "text": rest[:300]})
                await message.channel.send(
                    "ボイスで言うね。" if ja and rest else
                    "何て言ってほしい？" if ja else
                    "好，在语音频道说。" if rest else "想让我说什么？")
                return
            if sub in ("放歌", "歌を流す", "流す", "play", "播放"):
                att = next((a for a in message.attachments
                            if re.search(r"\.(mp3|wav|ogg|opus|m4a|flac)$",
                                         a.filename or "", re.I)), None)
                if att is None:
                    await message.channel.send(
                        "音声ファイルを添付してね。" if ja
                        else "带音频附件发我就能放。")
                    return
                os.makedirs(os.path.join(VC_DATA, "voice_channel"),
                            exist_ok=True)
                dest = os.path.join(VC_DATA, "voice_channel",
                                    f"play-{message.id}-"
                                    + os.path.basename(att.filename))
                await att.save(dest)
                vc_control({"action": "say", "guild_id": gid,
                            "text": vc_sing_announce(
                                att.filename, "ja" if ja else "zh"),
                            "lang": "ja" if ja else "zh"})
                vc_control({"action": "play_file", "guild_id": gid,
                            "path": dest, "title": att.filename})
                await message.channel.send(
                    f"「{att.filename}」を流すね。" if ja
                    else f"好，放「{att.filename}」。")
                return
            lst = "、".join(f"{c['name']}({c['lang']})"
                             for c in g.get("channels") or [])
            await message.channel.send(
                f"ボイス：オン、承認：{lst}。使い方：/ボイスチャンネル 入る/出る/止める/言う 文章/歌を流す"
                if ja else
                f"语音频道：开，批准：{lst}。有人进自动跟上、没人自动退，多人优先跟主人，喊我才接。用法：/语音频道 进/退/停/说 文字/放歌")
            return
        switches = load_switches(cfg)
        action, reply = bilibili_action(text, message.channel.id, cfg,
                                        switches, message.author.id)
        if action in ("switch_on", "switch_off"):
            save_switches(cfg, switches)
        if reply:
            await message.channel.send(reply)
            return
        if action in ("parse", "auto"):
            try:
                r = await asyncio.to_thread(
                    call_core, cfg, text, message.author.display_name,
                    message.author.id, message.channel.id, context)
            except Exception as e:
                r = {"ok": False, "error": str(e)}
            note_prompt(cfg, context, message.author.id, r)
            if not r.get("text"):
                r = {"text": "B站链接解析失败了：这边还没接上解析功能，"
                             "链接先存着，接上后就能看了。"}
            await send_result(message.channel, r, message.id)
            return
        if pr["action"] != "answer" and not should_forward(
                text, cfg, mentioned_bot):
            return
        _sk = slow_task_kind(text)
        if is_async_command(text) or _sk:
            try:
                async with message.channel.typing():
                    await message.channel.send(wait_hint_text(True, _sk))
            except Exception as e:
                print("等待提示发送失败（继续做）：", e, file=sys.stderr)
        try:
            r = await asyncio.to_thread(
                call_core, cfg, text, message.author.display_name,
                message.author.id, message.channel.id, context)
        except Exception as e:
            r = {"ok": False, "text": f"这条没处理成功：{e}"}
        note_prompt(cfg, context, message.author.id, r)
        await send_result(message.channel, r, message.id)

    client.run(cfg["bot_token"])
    return 0


# ---------------------------------------------------------------- 自测
def selftest():
    ok = []

    def check(name, cond):
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name)

    cfg = dict(DEFAULTS, admin_ids=[42])
    check("@改昵称：自己删掉/已知昵称/未知某人",
          replace_mentions("<@111> /敲 <@222> 和 <@333>", "111",
                           [(222, "阿明")]) == "/敲 @阿明 和 @某人")
    check("频道/身份组提及不留原始 ID",
          "123" not in replace_mentions("去 <#123> 看 <@&456>", "111", []))
    check("指令识别与 @ 触发",
          should_forward("/菜单", cfg) and should_forward("运势", cfg)
          and not should_forward("闲聊", cfg)
          and should_forward("你好呀", cfg, mentioned_bot=True))
    check("异步指令名单（含日文别名）",
          is_async_command("/歌う テーマ") and is_async_command("/唱歌") and is_async_command("/ 唱歌 江南")
          and not is_async_command("/菜单"))
    check("自由说法慢任务秒回判定（唱歌命中、提问闲聊不误发）",
          slow_task_kind("给某人也唱一首，用中文，要带伴奏") == "sing"
          and slow_task_kind("帮我画一张猫") == "image"
          and slow_task_kind("你会唱歌吗") is None
          and slow_task_kind("他唱歌很好听") is None
          and slow_task_kind("今天天气怎么样") is None
          and slow_task_kind("刚刚不能生图大概率是连带的吧") is None
          and slow_task_kind("不能生图就帮我唱首歌") == "sing"
          and slow_task_kind("生图失败了，再画一张") == "image"
          and slow_task_kind("有没这个可能性?\n【头像参考】被@人的头像已下载到本地（某人: /tmp/a.png），画他们直接用这张当参考，不要索取头像、不要凭印象乱生成形象。发送者本人头像: /tmp/b.png。\n【引用】引用了某人的消息：「我怀疑哪天她会偷偷在你电脑里下片看」") is None
          and slow_task_kind("有没这个可能性?\n【引用】引用了某人的消息：「帮我画一张猫」") is None
          and slow_task_kind("帮我画一张猫\n【头像参考】被@人的头像已下载到本地（某人: /tmp/a.png），不要凭印象乱生成形象。发送者本人头像: /tmp/b.png。") == "image"
          and "在准备唱了" in wait_hint_text(True, "sing"))
    check("多图计划上限 10 不拼图",
          [len(b) for b in plan_attachments([str(i) for i in range(23)])]
          == [10, 10, 3])
    check("长文切分 2000",
          all(len(c) <= 2000 for c in chunk_text("行\n" * 3000))
          and chunk_text("短") == ["短"])
    vp = build_voice_payload(3.5, b"\x01\x02")
    check("语音条 payload flags=8192",
          vp["flags"] == 8192
          and vp["attachments"][0]["duration_secs"] == 3.5
          and vp["attachments"][0]["waveform"])
    check("斜杠命令规格含 /歌う /編曲",
          {s["name"] for s in SLASH_COMMAND_SPECS} >= {"歌う", "編曲"})
    sw = {}
    check("B站默认不自动解析、显式才解析、开关权限",
          bilibili_action("https://b23.tv/xxxx", 1, cfg, sw, 9)[0] is None
          and bilibili_action("/B站解析 https://b23.tv/xxxx", 1, cfg, sw,
                              9)[0] == "parse"
          and bilibili_action("/B站解析 开", 1, cfg, sw, 9)[0] == "denied"
          and bilibili_action("/B站解析 开", 1, cfg, sw, 42)[0]
          == "switch_on")
    check("发送异常分类",
          classify_send_error(type("HTTPException", (Exception,), {})())
          == "not_delivered"
          and classify_send_error(TimeoutError()) == "unknown")
    check("空白名单服务器频道无视、批准频道放行、DM只主人/信任",
          not channel_allowed(dict(DEFAULTS), 1, 10, 9)
          and channel_allowed(dict(DEFAULTS, channel_whitelist=[1]),
                              1, 10, 9)
          and not channel_allowed(dict(DEFAULTS), 1, None, 9)
          and channel_allowed(dict(DEFAULTS, owner_ids=[9]), 1, None, 9))
    dctx = build_dc_context(
        dict(DEFAULTS, owner_ids=[42]), user_id=42, name="阿明",
        channel_id=1, guild_id=10, message_id=5,
        quoted={"text": "原文", "author_name": "阿珍"},
        attachments=[{"filename": "a.png",
                      "url": "https://example.invalid/a.png",
                      "content_type": "image/png"}])
    check("契约 ctx：platform=dc/日文/寒霜路由/主人/引用附件",
          dctx["platform"] == "dc" and dctx["adapter"] == "discord"
          and dctx["menu_lang"] == "ja" and dctx["group_kind"] == "wos"
          and dctx["is_owner"] and dctx["quoted_text"] == "原文"
          and dctx["image_url"].endswith("a.png"))
    import tempfile
    with tempfile.TemporaryDirectory() as _td:
        pcfg = dict(DEFAULTS, channel_whitelist=[1],
                    prompt_state_file=os.path.join(_td, "p.json"))
        pctx = build_dc_context(pcfg, user_id=9, name="阿明",
                                channel_id=1, guild_id=10)
        note_prompt(pcfg, pctx, 9, {"prompt_cmd": "面板", "text": "发UID"})
        check("追问：/面板后回UID命中",
              prompt_step(pcfg, pctx, 9, "100000001")["text"]
              == "/面板 100000001")
        note_prompt(pcfg, pctx, 9, {"prompt_cmd": "面板"})
        check("追问后@走AI不被吞",
              prompt_step(pcfg, pctx, 9, "@锐喵 看看",
                          mentioned_bot=True)["action"] == "ai")
    _rcfg = dict(DEFAULTS, channel_whitelist=[1])
    check("未批准登记只认@/显式/新服务器，已批准服务器普通说话不登记",
          not should_register_unapproved(_rcfg, guild_id=10, channel_id=2,
                                         guild_channel_ids=[1, 2])
          and should_register_unapproved(_rcfg, guild_id=10, channel_id=2,
                                         mentioned_bot=True,
                                         guild_channel_ids=[1, 2])
          and should_register_unapproved(_rcfg, guild_id=10, channel_id=2,
                                         explicit=True,
                                         guild_channel_ids=[1, 2])
          and should_register_unapproved(_rcfg, guild_id=99, channel_id=2,
                                         guild_channel_ids=[2, 3])
          and not should_register_unapproved(
              dict(_rcfg, guild_whitelist=[10]), guild_id=10, channel_id=2)
          and not should_register_unapproved(_rcfg, guild_id=10,
                                             channel_id=1,
                                             mentioned_bot=True)
          and not should_register_unapproved(_rcfg, guild_id=None,
                                             channel_id=2,
                                             mentioned_bot=True))
    check("斜杠 contexts=[0,1] 显式", SLASH_CONTEXTS == [0, 1])
    check("语音频道指令解析/说话人语言/默认关",
          vc_parse_command("/语音频道 进 雑談") == ("进", "雑談")
          and vc_parse_command("/ボイスチャンネル 入る") == ("入る", "")
          and vc_parse_command("/菜单") is None
          and vc_channel_lang("雑談") == "ja"
          and vc_channel_lang("イベント") == "ja"
          and vc_channel_lang("VC中文聊天频") == "zh"
          and vc_reply_lang({"transcript": "锐喵，今天天气怎么样",
                             "lang": "zh",
                             "channel_lang": "ja"}) == "zh"
          and vc_reply_lang({"transcript": "鋭にゃん、今日の天気はどう",
                             "lang": "ja",
                             "channel_lang": "zh"}) == "ja"
          and vc_reply_lang({"transcript": "鋭にゃん、中国語で答えて",
                             "lang": "ja",
                             "channel_lang": "ja"}) == "zh"
          and not vc_any_enabled(dict(DEFAULTS))
          and vc_text_plan(True, "111", "222")
          == {"primary": "111", "fallback": "222"}
          and vc_text_plan(False, "111", "222")
          == {"primary": "222", "fallback": ""}
          and vc_sing_announce("千本桜.mp3", "ja") == "「千本桜」歌うね。"
          and vc_spoken_text("好，唱《摆烂才是王道》。\n歌词第一行")
          == "好，唱《摆烂才是王道》。")
    import tempfile as _tf2
    with _tf2.TemporaryDirectory() as _td:
        _ap = os.path.join(_td, "appr.json")
        _contract.atomic_write_json(_ap, {"pending": [
            {"platform": "dc", "adapter": "discord", "key": "55",
             "status": "approved"}]})
        _hcfg = dict(DEFAULTS, bot_token="test" + "-token",
                     health_file=os.path.join(_td, "health.json"),
                     group_approvals_file=_ap)
        update_health(_hcfg, gateway_connected=True, connected=True)
        _h = health_payload(_hcfg)
        check("--health契约+账本批准频道即时生效",
              set(_contract.HEALTH_FIELDS) <= set(_h) and _h["bound"]
              and _h["gateway_connected"]
              and channel_allowed(_hcfg, 55, 10, 9)
              and not channel_allowed(_hcfg, 56, 10, 9))
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
