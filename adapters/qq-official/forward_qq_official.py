#!/usr/bin/env python3
"""QQ 官方机器人适配器（完整版：webhook / WebSocket 网关双收事件）。

流程：收事件 -> 批准群白名单过滤 -> @ 占位符改昵称显示 -> 只转发
/、# 指令或关键词 -> 调核心 core/ruimiao_plugin.py -> 被动回复
（msg_id + msg_seq 去重）/ 主动发言 / 发图回复。

两种收事件方式（config.json 的 mode 选）：
  webhook    纯标准库起 HTTP 服务，等开放平台回调（需公网 HTTPS）。
             回调地址校验（op=13）与事件签名都按官方口径做 Ed25519
             （种子 = app_secret 重复填充/截断到 32 字节），本文件
             内置纯 Python 实现，不装包。
  websocket  连官方网关（GET /gateway/bot 拿地址，Identify/心跳/
             Resume 都处理），不需要公网地址；依赖 websockets 库，
             缺失时如实报错并提示安装，不假装能跑。

发送能力：
  - 群被动回复：POST /v2/groups/{group_openid}/messages，带 msg_id
    与递增 msg_seq（同 msg_id+msg_seq 重复会被平台拒，正好去重）。
  - 群发图回复（send-group-image-reply 等价）：先 POST .../files
    上传媒体拿 file_info，再 msg_type=7 带 media 发出，仍带
    msg_id+msg_seq；等待提示先发掉队列条目后也能这样发图。
  - 私聊（C2C）回复：/v2/users/{openid}/messages、.../files。
  - 主动发言：同群消息接口不带 msg_id（需群主在机器人资料卡开启
    主动发言权限且受频次限制；被拒时如实报错，不反复试）。
  - 撤回自己发的消息：DELETE 同路径 /messages/{message_id}
    （官方限约 2 分钟内；投递日志里记了 message_id 可查）。

投递不重不丢：每次发送结果记 delivery_log（JSONL，含 message_id）；
发送异常分两类——平台明确回了错误（确认没送达）才可重试；网络超时
等结果不明的不盲目重发，先查日志/停泊记录，确认没送达再发。

慢任务等待提示：异步指令（ASYNC_COMMANDS）先发等待提示再做；
不能/不确定能主动发言的群，提示多一句回复窗口说明（见
wait_hint_text），不写夸张时长。

B站链接：自动解析默认关闭（bilibili_auto_parse=false），只有显式
/B站解析 链接 才解析；解析失败必须回失败说明，不许只发等待提示
没下文；按群开关由主人/管理员用 /B站解析 开/关/状态 控制
（开关状态存 bilibili_switch_file）。本适配器只做开关与触发判断，
真正的解析由核心/上层实现，未接时回明确说明而不是装成功。

引用/附件：QQ 官方群事件的引用正文在 msg_elements 的
message_type=103 元素里、ref_msg_idx 在 message_scene.ext（没有
message_reference.content 这种字段）。适配器解析出
quoted_text/quoted_name/has_quote/quoted_ref_idx 连同 attachments
透传给核心（RUIMIAO_CONTEXT）；上层拼给大脑时把
「[引用 某人：原文]」放在本条问题前面先认引用再答，has_quote
为真但 quoted_text 为空时明说看不到被引原文、不装懂。秒回指令
不依赖它。

用法：cp config.example.json config.json 填好后
  python3 forward_qq_official.py            # 按 mode 启动
  python3 forward_qq_official.py --selftest # 离线自测（不连平台）
官方文档：https://bot.q.qq.com/wiki/ 字段以最新文档为准。
"""
import argparse
import base64
import hashlib
import random
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, HERE := os.path.dirname(os.path.abspath(__file__)))
import qq_age_profile  # noqa: E402  新机器人三天慢档：一套机制按年龄选参数
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "core")))
import context_contract as _contract  # noqa: E402  上下文契约单一定义
import prompt_state as _prompt  # noqa: E402  秒回追问共享实现
import inbound_seen as _seen  # noqa: E402  入站去重共享实现

CORE = os.path.normpath(os.path.join(HERE, "..", "..", "core", "ruimiao_plugin.py"))
API_BASE = "https://api.sgroup.qq.com"
SANDBOX_API_BASE = "https://sandbox.api.sgroup.qq.com"
TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"

# 异步指令：受理后在后台慢慢做（唱歌/生图/朗读等），桥接层已处理，
# 不触发「这个功能刚才没响应」类超时误报；等待/超时逻辑查这张表。
ASYNC_COMMANDS = ("说", "说话", "语音回", "唱歌", "编曲", "唱歌编曲", "音效", "环境音", "转文字", "字幕", "压缩视频",
                  "生图", "生视频", "画图", "改图", "面板", "深渊",
                  "speak", "sing", "arrange", "sfx", "ambience", "transcribe", "subtitle", "compress-video", "歌う", "編曲", "効果音", "環境音", "文字起こし", "字幕作成", "動画圧縮")
BILIBILI_LINK_RE = re.compile(r"(bilibili\.com|b23\.tv|BV[0-9A-Za-z]{10})", re.I)

DEFAULTS = {
    "app_id": "", "app_secret": "",
    "mode": "webhook",               # webhook | websocket
    "listen_host": "127.0.0.1", "listen_port": 5703,
    "core_path": "",
    "keywords": ["运势", "签到", "菜单", "海龟汤", "抽卡"],
    "group_whitelist": [],           # 批准群 group_openid；空=没有批准群、群消息全部无视（默认关）
    "private_whitelist": [],         # 显式批准私聊 openid；私聊只主人+信任+此名单，空不全放行
    "owner_ids": [],                 # 主人 openid（is_owner；空则退 admin_ids）
    "trusted_ids": [],               # 信任名单 openid
    "group_kinds": {},               # group_openid -> acg|wos（寒霜群填 wos）
    "default_group_kind": "acg",
    "default_language": "zh",
    "prompt_state_file": "prompt_state.json",  # 追问状态（运行时，不入仓）
    "bot_openid": "",                # 机器人自己的 openid（@ 替换时删掉自己）
    "nickname_map": {},              # openid -> 昵称（@ 占位符改昵称显示）
    "proactive_groups": [],          # 已确认能主动发言的群 group_openid
    "admin_ids": [],                 # 主人/管理员 openid（/B站解析 开关等）
    "bilibili_auto_parse": False,    # B站链接自动解析，默认关闭
    "bilibili_switch_file": "bilibili_switches.json",
    "delivery_log": "delivery_log.jsonl",
    "intents": 1 << 25,              # GROUP_AND_C2C_EVENT
    "qq_age_mode": "auto",           # 新机器人三天慢档：auto|new|mature
    "qq_age_state_file": "qq_age_state.json",  # 首次 READY 记录，0600 不入仓
    "owner_union_ids": [],           # 主人 union_openid（与 member_openid 任一命中）
    "trusted_union_ids": [],         # 信任名单 union_openid
    "identity_state_file": "identity_state.json",  # member<->union 学习回填，0600
    "health_file": "health_state.json",  # --health 状态，0600 不入仓
    "sandbox_state_file": "sandbox_state.json",  # 沙箱回落状态，0600
    "api_base": "",                  # 留空=正式环境；沙箱回落时动态切换
    "proactive_state_file": "proactive_state.json",  # 主动发言学习 ok/no/unknown
    "seen_file": "seen.json",        # 入站去重（只存哈希）
    "group_approvals_file": "",      # 批准账本；空=core/data/group_approvals.json
    "owner_notify_file": "",         # 通知出口配置；空=core/data/owner_notify.json
}


def load_cfg(path=None):
    cfg = dict(DEFAULTS)
    p = path or os.path.join(HERE, "config.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            cfg.update(json.load(f))
    cfg["app_id"] = os.environ.get("QQ_BOT_APP_ID") or cfg["app_id"]
    cfg["app_secret"] = os.environ.get("QQ_BOT_APP_SECRET") or cfg["app_secret"]
    # 扫码绑定（qq_bind.mjs）落的 credentials.json 兜底：config 没填
    # 或还是占位时用它，owner_openid 自动进 admin_ids。
    if not cfg["app_id"] or str(cfg["app_id"]).startswith("YOUR_"):
        cred_p = os.path.join(os.environ.get("QQ_DATA_DIR") or HERE,
                              "credentials.json")
        if os.path.exists(cred_p):
            with open(cred_p, encoding="utf-8") as f:
                cred = json.load(f)
            cfg["app_id"] = cred.get("app_id") or cfg["app_id"]
            cfg["app_secret"] = cred.get("app_secret") or cfg["app_secret"]
            owner = cred.get("owner_openid")
            if owner:
                # qq_bind 扫码绑定的 owner 作种子进 owner 名单（不只 admin）
                if owner not in cfg["admin_ids"]:
                    cfg["admin_ids"] = list(cfg["admin_ids"]) + [owner]
                if owner not in cfg.get("owner_ids", []):
                    cfg["owner_ids"] = list(cfg.get("owner_ids", [])) + [owner]
            union = cred.get("owner_union_openid")
            if union and union not in cfg.get("owner_union_ids", []):
                cfg["owner_union_ids"] = \
                    list(cfg.get("owner_union_ids", [])) + [union]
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


# 明显要机器人做事没@也要接：发 MIDI/mp3 等音乐文件+唱歌相关话、或
# 「发工程/伴奏也发/唱这个/帮我找歌」入队转发；普通闲聊/分享歌曲/
# 自述「我来找一个」/@别人做事不接。完整版桥另有 45 秒 ambient
# 冷却攒批与「刚聊过唱歌才接单独文件」的上下文判定，这里是精简版。
_MUSIC_FILE_RE = re.compile(
    r"\.(mid|midi|mp3|wav|flac|m4a|ogg|opus|aac|ustx|ust|vsq|vsqx|vpr|vprx|svp|s5p|ccs|ccst|ds|musicxml|mxl|xml|acep)$", re.I)


def task_trigger(text, attachments=None):
    t = (text or "").strip()
    if re.match(r"@[^\s@]{1,20}\s", t):
        return None
    atts = attachments or []
    music = any(_MUSIC_FILE_RE.search(a.get("filename") or "")
                or str(a.get("content_type") or "").lower().startswith("audio/")
                or "midi" in str(a.get("content_type") or "").lower()
                for a in atts if isinstance(a, dict))
    if music:
        if re.search(r"(照着|唱|扒谱|扒一下|原曲|伴奏|工程|精准|识别|轨道"
                     r"|mainline|主旋律|试试|能唱|会唱|不会|没救|来一首|处理)", t, re.I):
            return "task-sing-file"
        return None
    if not t or len(t) > 80 or re.match(r"我(来|去|要|想|自己)", t):
        return None
    if re.match(r"(把)?(工程文件|工程|伴奏|音频文件|音频|干声|混音|MIDI|mid)"
                r"(也)?(发|发一下|发来|发出来|给我|出来)?[。！!~～]*$", t, re.I) \
            or re.match(r"(发|发下|发一下)(工程文件|工程|伴奏|音频文件|音频|干声|混音)"
                        r"[。！!~～]*$", t):
        return "task-file-request"
    if re.search(r"(照着(这个|它|原曲|上面)?唱|唱(这个|这首|一下这个|出来)"
                 r"|把这个唱|扒谱|扒(一下|个)谱|^(来一首|唱一首|唱首))", t):
        return "task-sing"
    if re.match(r"(帮我|帮忙|能不能|能帮|你|找(一首|个)?歌|搜(一首|个)?歌)", t) \
            and re.match(r"(帮我|帮忙|能不能|能帮|你)?(找|搜)(一首|个|一下|下)?"
                         r"[^，。]{0,16}(歌|MIDI|mid|谱子|伴奏)", t, re.I):
        return "task-sing"
    return None


def should_forward(text, cfg, attachments=None):
    t = (text or "").strip()
    if t[:1] in ("/", "#"):
        return True
    if task_trigger(t, attachments):
        return True
    if not t:
        return False
    return command_head(t) in cfg.get("keywords", [])


def replace_mentions(content, self_openid="", nickname_map=None, mentions=None):
    """<@openid> 改昵称显示：自己的删掉，已知换 @昵称，未知 @某人。"""
    nickname_map = dict(nickname_map or {})
    for m in mentions or []:
        oid = str(m.get("member_openid") or m.get("id") or "")
        nick = m.get("username") or m.get("nickname") or m.get("nick")
        if oid and nick:
            nickname_map.setdefault(oid, nick)

    def sub(mo):
        oid = mo.group(1)
        if self_openid and oid == str(self_openid):
            return ""
        nick = nickname_map.get(oid)
        return f"@{nick} " if nick else "@某人 "

    out = re.sub(r"<@!?([A-Za-z0-9_-]+)>", sub, content or "")
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def at_tag(openid):
    """发送时 @ 某人用的 markdown 标签（msg_type=2 时可用）。"""
    return f'<qqbot-at-user id="{openid}" />'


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


# 出站确定性拦截: 上层/AI 手写等待提示可能照模板误带窗口句进能主动
# 发言的群 (只靠提示词口径拦不住)。send_group_text 发送前统一剥掉
# 模板句; 不能/不确定能主动发言的群保留。只命中模板句式 (等太久/
# 超时 + 回复窗口 + 再@), 讨论机制本身的正常句子不动。
WAIT_WINDOW_NOTE_RE = re.compile(
    r"[^。！？\n]*(?:等太久|超過一小時|超过一小时|1時間たっても|"
    r"after an hour)[^。！？\n]*(?:回复窗口|回覆窗口|返信期限|"
    r"reply window)[^。！？\n]*(?:再\s*@|もう一度@|@ me again)"
    r"[^。！？\n]*[。！？]?", re.I)


def strip_wait_window_note(text, can_proactive):
    """已确认能主动发言的群剥掉回复窗口模板句, 其余原样。"""
    t = str(text or "")
    if not t or not can_proactive:
        return t
    out = WAIT_WINDOW_NOTE_RE.sub("", t)
    out = re.sub(r"[ \t]+\n", "\n", out)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def contains_bilibili_link(text):
    return bool(BILIBILI_LINK_RE.search(text or ""))


def bilibili_action(text, group_id, cfg, switches, user_id):
    """返回 (action, reply)：None 不相关 / parse 显式解析 / auto 自动
    解析 / switch_on|switch_off|status / denied 无权限。"""
    if command_head(text) == "B站解析":
        arg = (text or "").strip().lstrip("/#").strip()[len("B站解析"):].strip()
        if arg in ("开", "关", "状态"):
            if str(user_id) not in [str(a) for a in cfg.get("admin_ids", [])]:
                return "denied", "这个开关只有主人/管理员能改哦。"
            if arg == "状态":
                on = switches.get(str(group_id), bool(cfg.get("bilibili_auto_parse")))
                return "status", f"本群 B站链接自动解析：{'开' if on else '关'}（默认关）。"
            switches[str(group_id)] = arg == "开"
            return ("switch_on" if arg == "开" else "switch_off"), \
                f"本群 B站链接自动解析已{'开启' if arg == '开' else '关闭'}。"
        return "parse", None
    if contains_bilibili_link(text):
        on = switches.get(str(group_id), bool(cfg.get("bilibili_auto_parse")))
        if on:
            return "auto", None
    return None, None


class MsgSeqAllocator:
    """被动回复 msg_seq：同一 msg_id 多次回复递增，防去重误杀。"""

    def __init__(self):
        self._seq = {}
        self._lock = threading.Lock()

    def next(self, msg_id):
        with self._lock:
            n = self._seq.get(str(msg_id), 0) + 1
            self._seq[str(msg_id)] = n
            if len(self._seq) > 5000:
                for k in list(self._seq)[:-1000]:
                    del self._seq[k]
            return n


class DeliveryLog(_contract.DeliveryLog):
    """投递记录（共享实现：索引封顶5000、坏行跳过），相对路径按本目录。"""
    def __init__(self, path):
        super().__init__(path, base_dir=HERE)


def classify_send_error(exc):
    """'not_delivered' 平台明确拒绝可重试；'unknown' 结果不明不盲发。"""
    return "not_delivered" if isinstance(
        exc, (urllib.error.HTTPError, ApiError)) else "unknown"


# ------------------------------------------------- Ed25519（纯 Python）
_P = 2 ** 255 - 19
_Q = 2 ** 252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _ed_xrecover(y):
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = x * _I % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = 4 * pow(5, _P - 2, _P) % _P
_B = (_ed_xrecover(_BY), _BY)


def _ed_add(Pt, Qt):
    x1, y1 = Pt
    x2, y2 = Qt
    t = _D * x1 * x2 * y1 * y2 % _P
    return ((x1 * y2 + x2 * y1) * pow(1 + t, _P - 2, _P) % _P,
            (y1 * y2 + x1 * x2) * pow(1 - t, _P - 2, _P) % _P)


def _ed_mul(Pt, e):
    if e == 0:
        return (0, 1)
    Qt = _ed_mul(Pt, e // 2)
    Qt = _ed_add(Qt, Qt)
    return _ed_add(Qt, Pt) if e & 1 else Qt


def _ed_encode_point(Pt):
    x, y = Pt
    bits = [(y >> i) & 1 for i in range(255)] + [x & 1]
    return bytes(sum(bits[i * 8 + j] << j for j in range(8)) for i in range(32))


def _ed_decode_point(s):
    y = int.from_bytes(s, "little") & ((1 << 255) - 1)
    sign = (s[31] >> 7) & 1
    x = _ed_xrecover(y)
    if x & 1 != sign:
        x = _P - x
    return (x, y)


def _ed_hint(m):
    return int.from_bytes(hashlib.sha512(m).digest(), "little")


def ed25519_sign(seed32, msg):
    h = hashlib.sha512(seed32).digest()
    a = 2 ** 254 + sum(2 ** i * ((h[i // 8] >> (i % 8)) & 1)
                       for i in range(3, 254))
    pub = _ed_encode_point(_ed_mul(_B, a))
    r = _ed_hint(h[32:] + msg) % _Q
    R = _ed_encode_point(_ed_mul(_B, r))
    S = (r + _ed_hint(R + pub + msg) * a) % _Q
    return R + S.to_bytes(32, "little"), pub


def ed25519_verify(pub, msg, sig):
    if len(sig) != 64 or len(pub) != 32:
        return False
    try:
        R = _ed_decode_point(sig[:32])
        A = _ed_decode_point(pub)
        S = int.from_bytes(sig[32:], "little")
        if S >= _Q:
            return False
        h = _ed_hint(sig[:32] + pub + msg) % _Q
        return _ed_mul(_B, S) == _ed_add(R, _ed_mul(A, h))
    except Exception:
        return False


def bot_seed(app_secret):
    s = (app_secret or "").encode()
    if not s:
        return b"\0" * 32
    while len(s) < 32:
        s += s
    return s[:32]


def webhook_validation_reply(app_secret, event_ts, plain_token):
    sig, _ = ed25519_sign(bot_seed(app_secret),
                          (str(event_ts) + str(plain_token)).encode())
    return {"plain_token": plain_token, "signature": sig.hex()}


def verify_webhook_signature(app_secret, timestamp, body_bytes, sig_hex):
    _, pub = ed25519_sign(bot_seed(app_secret), b"")
    try:
        sig = bytes.fromhex(sig_hex or "")
    except ValueError:
        return False
    return ed25519_verify(pub, str(timestamp).encode() + body_bytes, sig)


# ---------------------------------------------------------------- 平台 API
# 防封/防限频（教训：新机器人频繁重启 + 每 5 秒重连取 token，
# 第二天被平台封禁；封禁原因未实锤，慢档只是保守保险不保证不封）：
# token 必须落盘缓存跨重启复用，取 token 失败
# 必须退避且失败状态也落盘——只在内存里退避，看门狗一重启进程
# 就又从零开始撞接口。凭证换了（指纹变）缓存与冷却自动作废。
_token_cache = {"value": "", "expires_at": 0, "fingerprint": "",
                "fail_count": 0, "next_try_at": 0, "last_fetch_at": 0,
                "loaded": False}
_token_lock = threading.Lock()
_seq = MsgSeqAllocator()
TOKEN_CACHE_FILE = os.path.join(HERE, "token_cache.json")  # 0600，不入仓
# 取 token 失败退避（秒）：普通失败 30→60→…→600 封顶；
# 凭证/封禁类致命错误直接长冷却，别拿接口试探平台。
TOKEN_BACKOFF = (30, 60, 120, 300, 600)
TOKEN_FATAL_COOLDOWN = 3600
TOKEN_FORCE_MIN_INTERVAL = 60  # 成熟档 401 强刷最小间隔；新号档 300，见 qq_age_profile


class TokenError(RuntimeError):
    """取 access_token 失败。fatal=凭证无效/机器人被封这类重试
    也没用的错误（先去开放平台后台看状态），retry_after=距下次
    可重试的秒数（冷却期内不发网络请求）。"""
    def __init__(self, message, code=None, fatal=False, retry_after=0):
        super().__init__(message)
        self.code = code
        self.fatal = fatal
        self.retry_after = retry_after


def _cred_fingerprint(cfg):
    raw = f"{cfg.get('app_id', '')}:{cfg.get('app_secret', '')}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _token_cache_path(cfg):
    p = cfg.get("token_cache_file") or TOKEN_CACHE_FILE
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def _load_token_cache(cfg):
    if _token_cache["loaded"]:
        return
    _token_cache["loaded"] = True
    try:
        with open(_token_cache_path(cfg), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return
    if d.get("fingerprint") == _cred_fingerprint(cfg):
        for k in ("value", "expires_at", "fingerprint", "fail_count",
                  "next_try_at", "last_fetch_at"):
            if k in d:
                _token_cache[k] = d[k]


def _save_token_cache(cfg):
    path = _token_cache_path(cfg)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: _token_cache[k] for k in
                       ("value", "expires_at", "fingerprint", "fail_count",
                        "next_try_at", "last_fetch_at")}, f)
        os.chmod(path, 0o600)
    except Exception:
        pass  # 落盘失败不挡发送，内存缓存仍在


def _is_fatal_token_error(code, message):
    if code in (100007,):  # appid invalid（机器人被封时也回这个）
        return True
    text = str(message or "").lower()
    return any(w in text for w in
               ("invalid appid", "appid invalid", "封禁", "banned",
                "invalid secret", "clientsecret"))


def token_backoff_secs(fail_count, fatal=False):
    if fatal:
        return TOKEN_FATAL_COOLDOWN
    return TOKEN_BACKOFF[min(max(fail_count, 1), len(TOKEN_BACKOFF)) - 1]


def _age_state_path(cfg):
    p = cfg.get("qq_age_state_file") or "qq_age_state.json"
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def age_info(cfg, healthy_since=None, now=None):
    """当前档位（与看门狗共用 qq_age_profile 同一个判断/同一状态文件）。"""
    state = qq_age_profile.load_state(_age_state_path(cfg))
    info = qq_age_profile.resolve_profile(
        state, mode=cfg.get("qq_age_mode", "auto"), now=now,
        healthy_since=healthy_since, app_id=cfg.get("app_id"))
    return qq_age_profile.graduate_if_stable(
        _age_state_path(cfg), state, info, now=now)


def ensure_age_state(cfg):
    """启动登记：无 token 缓存=新装 pending；已有缓存=老号成熟档。"""
    return qq_age_profile.ensure_state(
        _age_state_path(cfg), cfg.get("app_id"),
        had_token_cache=os.path.exists(_token_cache_path(cfg)))


def reconnect_backoff_secs(fail_count, fatal=False, profile="mature"):
    """网关重连退避：成熟档 5→10→20→…→300，新号档（首次 READY
    起 72 小时）30→60→120→300，都带抖动；致命错误（封禁/凭证
    无效）至少等 TOKEN_FATAL_COOLDOWN，不要短间隔死循环撞平台。"""
    return qq_age_profile.reconnect_backoff_secs(
        fail_count, profile=profile, fatal=fatal,
        fatal_cooldown=TOKEN_FATAL_COOLDOWN,
        jitter=random.uniform(0, 0.2))


def access_token(cfg, force=False):
    with _token_lock:
        _load_token_cache(cfg)
        fp = _cred_fingerprint(cfg)
        if _token_cache["fingerprint"] != fp:  # 换了凭证，旧缓存/冷却作废
            _token_cache.update(value="", expires_at=0, fingerprint=fp,
                                fail_count=0, next_try_at=0, last_fetch_at=0)
        now = time.time()
        if not force and _token_cache["value"] and \
                now < _token_cache["expires_at"] - 60:
            return _token_cache["value"]
        if now < _token_cache["next_try_at"]:
            wait = int(_token_cache["next_try_at"] - now) + 1
            raise TokenError(
                f"取 token 冷却中，{wait} 秒后再试（防频繁撞接口被限频/封禁；"
                "若刚在后台处理过封禁/换了凭证，删 token_cache.json 再启动）",
                retry_after=wait)
        force_min = age_info(cfg)["params"]["token_force_min_interval_secs"]
        if force and now - _token_cache["last_fetch_at"] < force_min:
            wait = int(force_min - (now - _token_cache["last_fetch_at"])) + 1
            raise TokenError(f"token 强刷太频繁，{wait} 秒后再试",
                             retry_after=wait)
        _token_cache["last_fetch_at"] = now
        body = json.dumps({"appId": cfg["app_id"],
                           "clientSecret": cfg["app_secret"]}).encode()
        req = urllib.request.Request(
            TOKEN_URL, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.load(r)
        except urllib.error.HTTPError as e:
            try:
                d = json.loads(e.read() or b"{}")
            except Exception:
                d = {}
            code = d.get("code")
            msg = d.get("message") or d.get("msg") or f"HTTP {e.code}"
            fatal = _is_fatal_token_error(code, msg) or e.code in (401, 403)
            _note_token_failure(cfg, fatal)
            raise TokenError(f"取 token 失败 code={code} {msg}",
                             code=code, fatal=fatal,
                             retry_after=token_backoff_secs(
                                 _token_cache["fail_count"], fatal))
        except Exception as e:  # 网络错误同样退避，别 5 秒一轮
            _note_token_failure(cfg, False)
            raise TokenError(f"取 token 网络失败：{e}",
                             retry_after=token_backoff_secs(
                                 _token_cache["fail_count"]))
        if not d.get("access_token"):
            code = d.get("code")
            msg = d.get("message") or d.get("msg") or str(d)[:200]
            fatal = _is_fatal_token_error(code, msg)
            _note_token_failure(cfg, fatal)
            hint = ("；这通常是机器人被封/凭证无效，先去 q.qq.com 后台"
                    "看机器人状态，不要反复重启试探" if fatal else "")
            raise TokenError(f"取 token 失败 code={code} {msg}{hint}",
                             code=code, fatal=fatal,
                             retry_after=token_backoff_secs(
                                 _token_cache["fail_count"], fatal))
        _token_cache["value"] = d["access_token"]
        _token_cache["expires_at"] = now + int(d.get("expires_in", 7200))
        _token_cache["fail_count"] = 0
        _token_cache["next_try_at"] = 0
        _save_token_cache(cfg)
        if cfg.get("mode") == "webhook":
            # webhook 没有 READY 事件：首次成功取 token 视为接通，
            # 三天慢档从这一刻算（WS 模式在网关 READY 时记）。
            qq_age_profile.record_ready(_age_state_path(cfg),
                                        cfg.get("app_id"))
        return _token_cache["value"]


def _note_token_failure(cfg, fatal):
    _token_cache["fail_count"] += 1
    _token_cache["next_try_at"] = time.time() + token_backoff_secs(
        _token_cache["fail_count"], fatal)
    _save_token_cache(cfg)


class ApiError(RuntimeError):
    """平台 API 明确拒绝：带错误体 code（如 40034105 主动发言无权限）。"""
    def __init__(self, code, message, status=None):
        super().__init__(f"QQ API 失败 code={code} {message}")
        self.code = code
        self.status = status


def _state_path(cfg, key, default):
    p = cfg.get(key) or default
    return p if os.path.isabs(p) else os.path.join(HERE, p)


# ---- 健康状态 / 沙箱回落 / 主动发言学习 / 身份学习（状态文件 0600）
def health_path(cfg):
    return _state_path(cfg, "health_file", "health_state.json")


def update_health(cfg, **fields):
    return _contract.update_health_state(health_path(cfg), **fields)


def _sandbox_path(cfg):
    return _state_path(cfg, "sandbox_state_file", "sandbox_state.json")


def choose_api_base(cfg, state=None, now=None):
    """当前 api_base：配置显式 api_base 优先；沙箱状态未满1小时用沙箱，
    满1小时先切正式重试（失败由 note_gateway_failure 再回落）。"""
    if cfg.get("api_base"):
        return cfg["api_base"]
    state = _contract.read_json_state(_sandbox_path(cfg), {}) \
        if state is None else state
    if state.get("api_base") and "sandbox" in str(state["api_base"]):
        now = time.time() if now is None else now
        if now - float(state.get("since") or 0) < 3600:
            return SANDBOX_API_BASE
        return API_BASE  # 超1小时先重试正式
    return API_BASE


def current_api_base(cfg):
    return choose_api_base(cfg)


def note_gateway_failure(cfg, exc):
    """正式拿 gateway 失败回落沙箱；致命 token 错误（100007 等）
    不回落（回落也救不了封禁/凭证问题）。返回是否已回落。"""
    if isinstance(exc, TokenError) and (exc.fatal or exc.code == 100007):
        return False
    if cfg.get("api_base"):
        return False
    _contract.atomic_write_json(_sandbox_path(cfg), {
        "api_base": SANDBOX_API_BASE, "since": int(time.time()),
        "formal_retry_at": int(time.time()) + 3600})
    return True


def note_gateway_success(cfg):
    if cfg.get("api_base"):
        return
    state = _contract.read_json_state(_sandbox_path(cfg), {})
    if state.get("api_base") and "sandbox" not in current_api_base(cfg):
        _contract.atomic_write_json(_sandbox_path(cfg), {
            "api_base": API_BASE, "since": int(time.time())})


def health_payload(cfg, now=None):
    bound = bool(cfg.get("app_id") and cfg.get("app_secret")
                 and not str(cfg["app_id"]).startswith("YOUR_"))
    return _contract.read_health_payload(
        health_path(cfg), bound=bound, mode=cfg.get("mode") or "webhook",
        api_base=current_api_base(cfg), now=now)


def _proactive_path(cfg):
    return _state_path(cfg, "proactive_state_file",
                       "proactive_state.json")


def proactive_state(cfg, group_openid):
    """ok/no/unknown：学习记录优先，手填 proactive_groups 作种子 ok。"""
    data = _contract.read_json_state(_proactive_path(cfg), {})
    ent = (data.get(str(group_openid)) or {}) if isinstance(data, dict) \
        else {}
    if ent.get("state") in ("ok", "no", "unknown"):
        return ent["state"]
    if str(group_openid) in [str(g) for g in
                              cfg.get("proactive_groups", [])]:
        return "ok"
    return "unknown"


def can_proactive(cfg, group_openid):
    return proactive_state(cfg, group_openid) == "ok"


def learn_proactive(cfg, group_openid, success, code=None):
    """只学真主动发送结果：成功记 ok，40034105 记 no，
    其他失败保持 unknown（不误判成没权限）。"""
    if success:
        state = "ok"
    elif code == 40034105:
        state = "no"
    else:
        state = "unknown"
    data = _contract.read_json_state(_proactive_path(cfg), {})
    if not isinstance(data, dict):
        data = {}
    if state == "unknown" and \
            (data.get(str(group_openid)) or {}).get("state") in ("ok", "no"):
        return  # 已有确定结论不被不明失败冲掉
    data[str(group_openid)] = {"state": state,
                               "updated_at": int(time.time()),
                               "code": code}
    try:
        _contract.atomic_write_json(_proactive_path(cfg), data)
    except OSError:
        pass


def _identity_path(cfg):
    return _state_path(cfg, "identity_state_file", "identity_state.json")


def _identity_pairs(cfg):
    data = _contract.read_json_state(_identity_path(cfg), {})
    return data.get("pairs") or [] if isinstance(data, dict) else []


def identity_cfg(cfg):
    """学习回填后的有效配置：已验证 pair 把 member/union 互相补进
    owner/trusted 名单（pair 只在 learn_identity 验证通过时写入）。"""
    pairs = _identity_pairs(cfg)
    if not pairs:
        return cfg
    out = dict(cfg)
    for key in ("owner_ids", "trusted_ids", "owner_union_ids",
                "trusted_union_ids"):
        out[key] = list(cfg.get(key, []) or [])
    for pair in pairs:
        member, union = str(pair.get("member") or ""), \
            str(pair.get("union") or "")
        if not member or not union:
            continue
        if union in out["owner_union_ids"] and \
                member not in out["owner_ids"]:
            out["owner_ids"].append(member)
        if member in out["owner_ids"] and \
                union not in out["owner_union_ids"]:
            out["owner_union_ids"].append(union)
        if union in out["trusted_union_ids"] and \
                member not in out["trusted_ids"]:
            out["trusted_ids"].append(member)
        if member in out["trusted_ids"] and \
                union not in out["trusted_union_ids"]:
            out["trusted_union_ids"].append(union)
    return out


def learn_identity(cfg, member_openid, union_openid):
    """member<->union 学习：只在已有一项验证通过（在 owner/trusted
    名单或已学 pair 里）时学另一项；绝不凭昵称/首个私聊者认主人。"""
    member, union = str(member_openid or ""), str(union_openid or "")
    if not member or not union:
        return False
    eff = identity_cfg(cfg)
    known = set()
    for key in ("owner_ids", "trusted_ids", "owner_union_ids",
                "trusted_union_ids"):
        known |= {str(x) for x in eff.get(key, []) or []}
    if member not in known and union not in known:
        return False
    pairs = _identity_pairs(cfg)
    if any(str(p.get("member")) == member
           and str(p.get("union")) == union for p in pairs):
        return True
    pairs.append({"member": member, "union": union,
                  "learned_at": int(time.time())})
    try:
        _contract.atomic_write_json(_identity_path(cfg),
                                    {"pairs": pairs[-500:]})
    except OSError:
        return False
    return True


def api(cfg, method, path, body=None, timeout=20):
    base = current_api_base(cfg)

    def do(token):
        req = urllib.request.Request(
            base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json",
                     "Authorization": f"QQBot {token}"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    try:
        return do(access_token(cfg))
    except urllib.error.HTTPError as e:
        # 解析错误体 code（如 40034105 主动发言无权限）再抛 ApiError
        try:
            d = json.loads(e.read() or b"{}")
        except Exception:
            d = {}
        code = d.get("code")
        msg = d.get("message") or d.get("msg") or f"HTTP {e.code}"
        if e.code == 401 and code is None:  # token 失效刷新重试一次
            return do(access_token(cfg, force=True))
        raise ApiError(code, msg, status=e.code) from None


def _send(cfg, log, path, body, dedup_key):
    if log and log.seen(dedup_key):
        return {"skipped": "duplicate", "dedup_key": dedup_key}
    try:
        resp = api(cfg, "POST", path, body)
    except Exception as e:
        kind = classify_send_error(e)
        if log:
            log.record(dedup_key=dedup_key, status=kind,
                       error=str(e)[:300],
                       code=getattr(e, "code", None))
        if kind == "not_delivered":
            resp = api(cfg, "POST", path, body)
        else:
            raise
    if log:
        log.record(dedup_key=dedup_key, status="sent",
                   message_id=resp.get("id", ""), path=path)
    return resp


def _alloc_seq(body, msg_id, log, key):
    """dedup 判定通过后才分配 msg_seq（key 不含 msg_seq）。
    已发送过返回 True 表示跳过。"""
    if log and log.seen(key):
        return True
    if msg_id:
        body["msg_id"] = msg_id
        body["msg_seq"] = _seq.next(msg_id)
    return False


def send_group_text(cfg, group_openid, content, msg_id=None, log=None,
                    chunk=0, inbound_id=None):
    """带 msg_id=被动回复（msg_seq 递增）；不带=真主动发言并学习
    proactive 状态。能主动发言（学习/种子 ok）的群剥窗口模板句。"""
    content = strip_wait_window_note(
        content, can_proactive(cfg, group_openid))
    body = {"content": content[:4000], "msg_type": 0}
    key = _contract.dedup_key("qq-official", "text", group_openid,
                              inbound_id or msg_id, chunk, content)
    if _alloc_seq(body, msg_id, log, key):
        return {"skipped": "duplicate", "dedup_key": key}
    try:
        resp = _send(cfg, log, f"/v2/groups/{group_openid}/messages",
                     body, key)
    except Exception as e:
        if msg_id is None:
            learn_proactive(cfg, group_openid, False,
                            getattr(e, "code", None))
        raise
    if msg_id is None and not resp.get("skipped"):
        learn_proactive(cfg, group_openid, True)
    return resp


def send_private_text(cfg, user_openid, content, msg_id=None, log=None,
                      chunk=0, inbound_id=None):
    body = {"content": content[:4000], "msg_type": 0}
    key = _contract.dedup_key("qq-official", "text", f"c2c:{user_openid}",
                              inbound_id or msg_id, chunk, content)
    if _alloc_seq(body, msg_id, log, key):
        return {"skipped": "duplicate", "dedup_key": key}
    return _send(cfg, log, f"/v2/users/{user_openid}/messages", body, key)


_FILE_TYPES = {"image": 1, "video": 2, "voice": 3, "file": 4}


def upload_media(cfg, scope, target_openid, file_path=None, url=None,
                 kind="image"):
    """上传媒体拿 file_info。scope: groups|users。本地文件 base64
    file_data，公网直链 url；srv_send_msg=false 只上传不直发。"""
    body = {"file_type": _FILE_TYPES[kind], "srv_send_msg": False}
    if url:
        body["url"] = url
    else:
        with open(file_path, "rb") as f:
            body["file_data"] = base64.b64encode(f.read()).decode()
        if kind == "file":
            # 不带 file_name 群文件列表里显示未命名
            body["file_name"] = os.path.basename(file_path)
    resp = api(cfg, "POST", f"/v2/{scope}/{target_openid}/files", body,
               timeout=60)
    if not resp.get("file_info"):
        raise RuntimeError(f"媒体上传没拿到 file_info：{resp}")
    return resp["file_info"]


def send_group_image_reply(cfg, group_openid, image_path=None, image_url=None,
                           msg_id=None, log=None, chunk=0,
                           inbound_id=None):
    """send-group-image-reply 等价：先上传拿 file_info 再 msg_type=7
    发；dedup key 带入站 id，判定后才分配 msg_seq。"""
    key = _contract.dedup_key("qq-official", "image", group_openid,
                              inbound_id or msg_id, chunk,
                              image_path or image_url or "")
    if log and log.seen(key):
        return {"skipped": "duplicate", "dedup_key": key}
    file_info = upload_media(cfg, "groups", group_openid,
                             file_path=image_path, url=image_url)
    body = {"msg_type": 7, "media": {"file_info": file_info}, "content": ""}
    if _alloc_seq(body, msg_id, log, key):
        return {"skipped": "duplicate", "dedup_key": key}
    try:
        resp = _send(cfg, log, f"/v2/groups/{group_openid}/messages",
                     body, key)
    except Exception as e:
        if msg_id is None:
            learn_proactive(cfg, group_openid, False,
                            getattr(e, "code", None))
        raise
    if msg_id is None and not resp.get("skipped"):
        learn_proactive(cfg, group_openid, True)
    return resp


def send_private_image_reply(cfg, user_openid, image_path=None, image_url=None,
                             msg_id=None, log=None, chunk=0,
                             inbound_id=None):
    key = _contract.dedup_key("qq-official", "image", f"c2c:{user_openid}",
                              inbound_id or msg_id, chunk,
                              image_path or image_url or "")
    if log and log.seen(key):
        return {"skipped": "duplicate", "dedup_key": key}
    file_info = upload_media(cfg, "users", user_openid,
                             file_path=image_path, url=image_url)
    body = {"msg_type": 7, "media": {"file_info": file_info}, "content": ""}
    if _alloc_seq(body, msg_id, log, key):
        return {"skipped": "duplicate", "dedup_key": key}
    return _send(cfg, log, f"/v2/users/{user_openid}/messages", body, key)


def recall_group_message(cfg, group_openid, message_id):
    """撤回自己发的群消息（官方限约 2 分钟内）。"""
    return api(cfg, "DELETE", f"/v2/groups/{group_openid}/messages/{message_id}")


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


def extract_quote(d):
    """QQ官方引用解析: 103元素带被引正文, message_scene.ext 带
    ref_msg_idx; 旧 message_reference/quote 形状兼容。普通聊天
    记录(102)/并行消息(101)无 ref 时不误当引用。"""
    d = d or {}
    ext = {}
    for kv in (d.get("message_scene") or {}).get("ext") or []:
        if "=" in str(kv):
            k, v = str(kv).split("=", 1)
            ext[k] = v
    def flat(els):
        out = []
        for e in els or []:
            if isinstance(e, dict):
                out.append(e)
                out += flat(e.get("msg_elements"))
        return out
    els = flat(d.get("msg_elements"))
    qels = [e for e in els if e.get("message_type") == 103]
    ref = d.get("message_reference") or d.get("quote") or {}
    ref_idx = ext.get("ref_msg_idx") or next(
        (e.get("msg_idx") for e in qels if e.get("msg_idx")), None)
    text = "\n".join(
        re.sub(r"\[消息内容\]\s*", "",
               re.sub(r"===\s*消息\s*\d+\s*===", "\n",
                      str(e.get("content") or ""))).strip()
        for e in qels if str(e.get("content") or "").strip())
    if not text and isinstance(ref, dict):
        text = str(ref.get("content") or "").strip()
    author = ref.get("author") or {} if isinstance(ref, dict) else {}
    return {"has_quote": bool(ref_idx or qels or ref),
            "quoted_text": text[:500],
            "quoted_name": (author.get("member_nickname")
                            or author.get("nickname")
                            or author.get("username")),
            "quoted_ref_idx": ref_idx}


def parse_event(cfg, event_type, d):
    """整理事件；未批准群/陌生人私聊直接丢弃返回 None。
    群批准=group_whitelist∪账本 approved；私聊只主人+信任+显式
    private_whitelist（member/union 任一命中）。"""
    d = d or {}
    author = d.get("author") or {}
    user_id = author.get("member_openid") or author.get("user_openid") \
        or author.get("id") or ""
    union_id = author.get("union_openid") or ""
    identity_ids = [x for x in (user_id, union_id) if x]
    learn_identity(cfg, user_id, union_id)
    cfg = identity_cfg(cfg)
    group_openid = d.get("group_openid") or ""
    is_group = bool(group_openid)
    if is_group:
        if not _contract.is_approved_group(
                cfg, HERE, "qq", "qq-official",
                cfg.get("group_whitelist", []), group_openid):
            return None  # 未批准群无视（登记在 handle_event 做）
    else:
        if not _contract.private_allowed(cfg, identity_ids):
            return None  # 陌生人私聊全丢弃，空名单不全放行
    text = replace_mentions(d.get("content") or "", cfg.get("bot_openid", ""),
                            cfg.get("nickname_map"), d.get("mentions"))
    q = extract_quote(d)
    context = _contract.build_context(
        cfg, adapter="qq-official", platform="qq",
        user_id=user_id, name=author.get("username") or "群友",
        group_key=group_openid or f"c2c:{user_id}", is_group=is_group,
        message_id=d.get("id", ""), event_type=event_type,
        quoted=d.get("message_reference") or d.get("quoted_message"),
        quoted_text=q["quoted_text"], quoted_name=q["quoted_name"],
        has_quote=q["has_quote"],
        attachments=d.get("attachments") or [],
        mentions=d.get("mentions") or [],
        identity_ids=identity_ids,
        extra={"group_openid": group_openid,
               "quoted_ref_idx": q["quoted_ref_idx"]})
    return {"text": text, "user_id": user_id, "union_id": union_id,
            "identity_ids": identity_ids,
            "group_openid": group_openid,
            "is_group": is_group, "msg_id": d.get("id", ""),
            "name": author.get("username") or "群友", "context": context}


def prompt_step(cfg, ev, mentioned_bot=False):
    """追问判定：answer 拼回指令 / cancel / ai（带@走思考不吞）。"""
    return _prompt.store_for(cfg, HERE).resolve(
        ev["context"]["group_key"], ev["user_id"], ev["text"],
        mentioned_bot=mentioned_bot,
        has_attachments=bool(ev["context"].get("attachments")))


def note_prompt(cfg, ev, result):
    _prompt.store_for(cfg, HERE).note_result(
        ev["context"]["group_key"], ev["user_id"], result)


def _handle_event_inner(cfg, log, event_type, d, ev=None):
    ev = ev if ev is not None else parse_event(cfg, event_type, d)
    if not ev:
        return None
    if not ev["text"]:
        # 单独发音乐文件带做事话才有文本；纯文件精简版不接（完整版
        # 靠近10分钟唱歌上下文判定），避免分享歌曲被误接
        return None
    mentioned_bot = event_type == "GROUP_AT_MESSAGE_CREATE" or any(
        str((m or {}).get("member_openid") or (m or {}).get("id") or "")
        == str(cfg.get("bot_openid") or "")
        for m in ev["context"].get("mentions") or [])
    pr = prompt_step(cfg, ev, mentioned_bot=mentioned_bot)
    if pr["action"] == "cancel":
        return _reply_text(cfg, log, ev, "好，取消了。")
    if pr["action"] == "answer":
        ev = dict(ev, text=pr["text"])
    switches = load_switches(cfg)
    action, reply = bilibili_action(
        ev["text"], ev["group_openid"] or ev["user_id"], cfg, switches,
        ev["user_id"])
    if action in ("switch_on", "switch_off"):
        save_switches(cfg, switches)
    if reply:
        return _reply_text(cfg, log, ev, reply)
    if action in ("parse", "auto"):
        try:
            r = call_core(cfg, ev["text"], ev["name"], ev["user_id"],
                          ev["group_openid"], ev["context"])
        except Exception as e:
            r = {"ok": False, "error": str(e)}
        note_prompt(cfg, ev, r)
        if not r.get("text"):  # 失败必须回说明，不许没下文
            r = {"text": "B站链接解析失败了：这边还没接上解析功能，"
                         "链接先存着，接上后就能看了。"}
        return _reply_result(cfg, log, ev, r)
    if pr["action"] != "answer" and not should_forward(
            ev["text"], cfg, ev["context"].get("attachments")):
        return None
    _sk = slow_task_kind(ev["text"])
    if is_async_command(ev["text"]) or _sk:
        can = can_proactive(cfg, ev["group_openid"]) \
            if ev["is_group"] else True
        try:
            _reply_text(cfg, log, ev, wait_hint_text(can, _sk))
        except Exception as e:
            print("等待提示发送失败（继续做）：", e, file=sys.stderr)
    try:
        r = call_core(cfg, ev["text"], ev["name"], ev["user_id"],
                      ev["group_openid"], ev["context"])
    except Exception as e:
        r = {"ok": False, "text": f"这条没处理成功：{e}"}
    note_prompt(cfg, ev, r)
    return _reply_result(cfg, log, ev, r)


def handle_event(cfg, log, event_type, d):
    """入群登记/未批准登记/入站去重都在这里：GROUP_ADD_ROBOT 登记
    新群（不处理 GROUP_DEL_ROBOT）；未批准群首条登记后安静；
    过门卫后 check_and_mark，处理抛错 unmark 可重放。"""
    d = d or {}
    if event_type == "GROUP_ADD_ROBOT":
        _contract.register_unapproved(
            cfg, HERE, "qq", "qq-official",
            d.get("group_openid") or "",
            d.get("group_name") or d.get("name") or "")
        return None
    if event_type == "GROUP_DEL_ROBOT":
        return None
    ev = parse_event(cfg, event_type, d)
    if ev is None:
        group_openid = d.get("group_openid") or ""
        if group_openid:
            _contract.register_unapproved(
                cfg, HERE, "qq", "qq-official", group_openid,
                d.get("group_name") or "")
        return None
    if not ev["text"]:
        return None
    store = _seen.store_for(cfg, HERE)
    if store.check_and_mark("qq-official", event_type,
                            ev["context"]["group_key"], ev["msg_id"]):
        return None  # 平台重放，丢弃防双回
    update_health(cfg, last_event_at=int(time.time()))
    try:
        return _handle_event_inner(cfg, log, event_type, d, ev=ev)
    except Exception:
        store.unmark("qq-official", event_type,
                     ev["context"]["group_key"], ev["msg_id"])
        raise


def _reply_text(cfg, log, ev, text):
    if ev["is_group"]:
        return send_group_text(cfg, ev["group_openid"], text,
                               msg_id=ev["msg_id"] or None, log=log)
    return send_private_text(cfg, ev["user_id"], text,
                             msg_id=ev["msg_id"] or None, log=log)


def _reply_result(cfg, log, ev, r):
    out = []
    images = r.get("image_paths") or \
        ([r["image_path"]] if r.get("image_path") else [])
    if r.get("text"):
        out.append(_reply_text(cfg, log, ev, r["text"]))
    for i, img in enumerate(images):
        if ev["is_group"]:
            out.append(send_group_image_reply(
                cfg, ev["group_openid"], image_path=img,
                msg_id=ev["msg_id"] or None, log=log, chunk=i,
                inbound_id=ev["msg_id"]))
        else:
            out.append(send_private_image_reply(
                cfg, ev["user_id"], image_path=img,
                msg_id=ev["msg_id"] or None, log=log, chunk=i,
                inbound_id=ev["msg_id"]))
    # 核心回 file_path（文档转换/OCR 表格/背单词卡包等）：file_type=4
    for key in ("file_path", "document_path"):
        fp = r.get(key)
        if fp and os.path.exists(fp):
            scope = "groups" if ev["is_group"] else "users"
            target = ev["group_openid"] if ev["is_group"] else ev["user_id"]
            file_info = upload_media(cfg, scope, target, file_path=fp,
                                     kind="file")
            body = {"msg_type": 7, "media": {"file_info": file_info},
                    "content": ""}
            key = _contract.dedup_key("qq-official", "file", target,
                                      ev["msg_id"], 0, fp)
            if _alloc_seq(body, ev["msg_id"] or None, log, key):
                continue
            out.append(_send(cfg, log, f"/v2/{scope}/{target}/messages",
                             body, key))
    return out


# ---------------------------------------------------------------- webhook
def make_handler(cfg, log):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            try:
                payload = json.loads(raw or b"{}")
            except Exception:
                payload = {}
            if payload.get("op") == 13:  # 回调地址校验
                d = payload.get("d") or {}
                return self._reply(webhook_validation_reply(
                    cfg["app_secret"], d.get("event_ts", ""),
                    d.get("plain_token", "")))
            sig = self.headers.get("X-Signature-Ed25519", "")
            ts = self.headers.get("X-Signature-Timestamp", "")
            if sig and not verify_webhook_signature(
                    cfg["app_secret"], ts, raw, sig):
                return self._reply({"op": 12, "error": "bad signature"}, 401)
            try:
                handle_event(cfg, log, payload.get("t", ""), payload.get("d"))
            except Exception as e:
                print("处理失败：", e, file=sys.stderr)
            self._reply({"op": 12})

        def _reply(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


def serve_webhook(cfg, log):
    srv = ThreadingHTTPServer((cfg["listen_host"], int(cfg["listen_port"])),
                              make_handler(cfg, log))
    update_health(cfg, gateway_connected=True, connected=True,
                  disconnected_since=None)
    def _beat():
        while True:
            time.sleep(30)
            update_health(cfg, gateway_connected=True, connected=True)
    threading.Thread(target=_beat, daemon=True).start()
    print(f"QQ 官方机器人 webhook 监听 {cfg['listen_host']}:{cfg['listen_port']}")
    srv.serve_forever()


# ------------------------------------------------------------- WS 网关
def serve_websocket(cfg, log):
    try:
        import websockets  # noqa: F401
    except ImportError:
        print("WebSocket 网关模式需要 websockets 库：pip install websockets\n"
              "（不想装包就把 config.json 的 mode 改回 webhook）",
              file=sys.stderr)
        return 1
    import asyncio
    import websockets

    async def run():
        session_id, last_seq = None, None
        fail_count = 0
        ready_since = None  # 本次连续 READY 起始，满72h稳定30m才切成熟档
        while True:
            heartbeat = None
            try:
                try:
                    url = api(cfg, "GET", "/gateway/bot")["url"]
                    note_gateway_success(cfg)
                except Exception as gw_e:
                    # 正式拿 gateway 失败回落沙箱（致命 token 不回落）；
                    # 已在沙箱时 note 后重试一次沙箱 gateway
                    if not note_gateway_failure(cfg, gw_e):
                        raise
                    print("正式 gateway 失败，回落沙箱环境重试",
                          file=sys.stderr)
                    url = api(cfg, "GET", "/gateway/bot")["url"]
                async with websockets.connect(url) as ws:
                    async for raw in ws:
                        p = json.loads(raw)
                        op, d, s, t = p.get("op"), p.get("d"), p.get("s"), p.get("t")
                        if s is not None:
                            last_seq = s
                        if op == 10:  # Hello
                            interval = (d or {}).get(
                                "heartbeat_interval", 45000) / 1000
                            if session_id:
                                await ws.send(json.dumps({"op": 6, "d": {
                                    "token": f"QQBot {access_token(cfg)}",
                                    "session_id": session_id, "seq": last_seq}}))
                            else:
                                await ws.send(json.dumps({"op": 2, "d": {
                                    "token": f"QQBot {access_token(cfg)}",
                                    "intents": int(cfg.get("intents", 1 << 25)),
                                    "shard": [0, 1],
                                    "properties": {"$os": "linux",
                                                   "$browser": "ruinyanbot",
                                                   "$device": "ruinyanbot"}}}))

                            async def beat():
                                while True:
                                    await asyncio.sleep(interval)
                                    await ws.send(json.dumps(
                                        {"op": 1, "d": last_seq}))
                                    update_health(
                                        cfg, gateway_connected=True,
                                        connected=True)
                            heartbeat = asyncio.ensure_future(beat())
                        elif op == 0:
                            if t in ("READY", "RESUMED"):
                                if t == "READY":
                                    session_id = (d or {}).get("session_id")
                                    qq_age_profile.record_ready(
                                        _age_state_path(cfg),
                                        cfg.get("app_id"))
                                fail_count = 0
                                update_health(
                                    cfg, gateway_connected=True,
                                    connected=True,
                                    disconnected_since=None,
                                    last_event_at=int(time.time()))
                                if ready_since is None:
                                    ready_since = time.time()
                                print(f"QQ 网关 {t}（档位 "
                                      f"{age_info(cfg, ready_since)['profile']}）")
                            elif t in ("GROUP_AT_MESSAGE_CREATE",
                                       "GROUP_MESSAGE_CREATE",
                                       "C2C_MESSAGE_CREATE",
                                       "AT_MESSAGE_CREATE",
                                       "DIRECT_MESSAGE_CREATE",
                                       "GROUP_ADD_ROBOT"):
                                await asyncio.to_thread(
                                    handle_event, cfg, log, t, d)
                        elif op in (7, 9):
                            if op == 9:
                                session_id = None
                            break
            except Exception as e:
                update_health(cfg, gateway_connected=False,
                              connected=False,
                              disconnected_since=int(time.time()))
                fail_count += 1
                fatal = isinstance(e, TokenError) and e.fatal
                wait = reconnect_backoff_secs(
                    fail_count, fatal,
                    profile=age_info(cfg, ready_since)["profile"])
                ready_since = None
                if isinstance(e, TokenError) and e.retry_after:
                    wait = max(wait, e.retry_after)
                print(f"网关断开，{int(wait)} 秒后重连"
                      f"（连续失败 {fail_count} 次，退避防限频/封禁）：{e}",
                      file=sys.stderr)
                await asyncio.sleep(wait)
            finally:
                if heartbeat:
                    heartbeat.cancel()
                ready_since = None

    asyncio.run(run())
    return 0


# ---------------------------------------------------------------- 自测
def selftest():
    ok = []

    def check(name, cond):
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name)

    cfg = dict(DEFAULTS, bot_openid="BOTID",
               nickname_map={"U1": "阿明"}, group_whitelist=["G1"],
               admin_ids=["ADMIN"])
    check("@自己删掉+已知昵称+未知某人",
          replace_mentions("<@BOTID> /敲 <@U1> 和 <@U2>", "BOTID",
                           {"U1": "阿明"}) == "/敲 @阿明 和 @某人")
    check("mentions 字段昵称优先",
          replace_mentions("<@U9> hi", "", {},
                           [{"member_openid": "U9", "username": "阿珍"}])
          == "@阿珍 hi")
    check("指令识别 / 与关键词与闲聊",
          should_forward("/菜单", cfg) and should_forward("运势", cfg)
          and not should_forward("今天天气不错", cfg))
    check("明显做事没@也接、闲聊不接",
          task_trigger("照着唱都不会", [{"filename": "x.mp3"}]) == "task-sing-file"
          and task_trigger("发工程文件") == "task-file-request"
          and task_trigger("伴奏也发") == "task-file-request"
          and task_trigger("唱这个") == "task-sing"
          and task_trigger("帮我找一首歌的MIDI") == "task-sing"
          and task_trigger("我来找一个") is None
          and task_trigger("这首歌真好听", [{"filename": "x.mp3"}]) is None
          and task_trigger("有mainline", [{"filename": "song_mainline.mid"}]) == "task-sing-file"
          and task_trigger("今天天气不错") is None
          and should_forward("唱这个", cfg))
    check("异步指令名单（唱歌/说/编曲）",
          is_async_command("/唱歌 主题") and is_async_command("/ 唱歌") and is_async_command("/ 唱歌 江南") and is_async_command("/说 你好")
          and is_async_command("/编曲") and not is_async_command("/菜单"))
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
    check("等待提示：不确定主动发言多一句窗口说明、不写一小时",
          "再 @ 我一下" in wait_hint_text(None)
          and "一小时" not in wait_hint_text(False)
          and "回复窗口" not in wait_hint_text(True))
    _shot = ("在唱了，稍等一下，好了发语音条~\n"
             "要是等太久还没发出来，就是回复窗口过了，再 @ 我一下就行。")
    check("出站剥窗口句：能主动发言剥掉、不能/不确定保留、讨论句不动",
          "回复窗口" not in strip_wait_window_note(_shot, True)
          and strip_wait_window_note(_shot, False) == _shot
          and strip_wait_window_note(_shot, None) == _shot
          and strip_wait_window_note("回复窗口是60分钟。", True)
          == "回复窗口是60分钟。")
    alloc = MsgSeqAllocator()
    check("msg_seq 同 msg_id 递增、不同 msg_id 独立",
          [alloc.next("m1"), alloc.next("m1"), alloc.next("m2")] == [1, 2, 1])
    ev = parse_event(cfg, "GROUP_AT_MESSAGE_CREATE",
                     {"id": "m1", "group_openid": "G1",
                      "content": "<@BOTID> /菜单",
                      "author": {"member_openid": "U1"},
                      "attachments": [{"url": "https://example.invalid/a.png"}]})
    check("批准群事件解析+附件透传",
          ev and ev["text"] == "/菜单"
          and ev["context"]["attachments"][0]["url"].endswith("a.png"))
    qev = parse_event(cfg, "GROUP_MESSAGE_CREATE",
                      {"id": "m3", "group_openid": "G1",
                       "content": "<@BOTID> 能用吗？",
                       "author": {"member_openid": "U1"},
                       "msg_elements": [{"message_type": 103,
                                         "msg_idx": "REFIDX_aaa==",
                                         "content": "如果能用微调就好了。"}],
                       "message_scene": {"ext": [
                           "msg_idx=REFIDX_bbb==",
                           "ref_msg_idx=REFIDX_aaa=="]}})
    check("引用103元素解析出被引原文",
          qev and qev["context"]["has_quote"]
          and "微调" in qev["context"]["quoted_text"]
          and qev["context"]["quoted_ref_idx"] == "REFIDX_aaa==")
    check("聊天记录102不误当引用",
          not extract_quote({"msg_elements": [
              {"message_type": 102, "content": "聊天记录"}]})["has_quote"])
    check("未批准群直接丢弃",
          parse_event(cfg, "GROUP_AT_MESSAGE_CREATE",
                      {"id": "m2", "group_openid": "G_OTHER",
                       "content": "/菜单",
                       "author": {"member_openid": "U1"}}) is None)
    # 任意 32 字节种子（实现已与 openssl Ed25519 逐字节对过）
    seed = bytes(range(32))
    sig, pub = ed25519_sign(seed, b"")
    check("Ed25519 签名可验、改消息不可验",
          ed25519_verify(pub, b"", sig)
          and not ed25519_verify(pub, b"x", sig))
    vr = webhook_validation_reply("YOUR_APP_SECRET", "1700000000", "tok")
    check("op=13 校验回复结构",
          vr["plain_token"] == "tok" and len(vr["signature"]) == 128)
    body = b'{"op":0}'
    s2, _ = ed25519_sign(bot_seed("YOUR_APP_SECRET"), b"1700000000" + body)
    check("webhook 事件签名校验",
          verify_webhook_signature("YOUR_APP_SECRET", "1700000000", body,
                                   s2.hex())
          and not verify_webhook_signature("YOUR_APP_SECRET", "1700000000",
                                           b"{}", s2.hex()))
    sw = {}
    check("B站默认不自动解析、显式才解析",
          bilibili_action("看 https://b23.tv/xxxx", "G1", cfg, sw, "U1")[0] is None
          and bilibili_action("/B站解析 https://b23.tv/xxxx", "G1", cfg, sw,
                              "U1")[0] == "parse")
    a, _ = bilibili_action("/B站解析 开", "G1", cfg, sw, "U1")
    check("B站开关非管理员拒绝", a == "denied")
    a, _ = bilibili_action("/B站解析 开", "G1", cfg, sw, "ADMIN")
    check("B站开关管理员可开、开后自动解析",
          a == "switch_on" and bilibili_action(
              "https://www.bilibili.com/video/BV1xx411c7mD", "G1", cfg, sw,
              "U1")[0] == "auto")
    check("发送异常分类：HTTP 错误=没送达、超时=不明",
          classify_send_error(urllib.error.HTTPError(
              "u", 500, "e", None, None)) == "not_delivered"
          and classify_send_error(TimeoutError()) == "unknown")
    check("token 退避递增封顶、致命错误长冷却",
          [token_backoff_secs(i) for i in (1, 2, 3, 9)] == [30, 60, 120, 600]
          and token_backoff_secs(1, fatal=True) == TOKEN_FATAL_COOLDOWN
          and _is_fatal_token_error(100007, "appid invalid")
          and not _is_fatal_token_error(123, "rate limited"))
    check("重连退避不是固定5秒、致命错误长等",
          reconnect_backoff_secs(1) >= 5
          and reconnect_backoff_secs(10) <= 360
          and reconnect_backoff_secs(1, fatal=True)
          == TOKEN_FATAL_COOLDOWN)
    # token 落盘缓存+失败冷却跨重启（临时目录，不连平台）
    import tempfile
    _saved = dict(_token_cache)
    try:
        with tempfile.TemporaryDirectory() as td:
            tcfg = dict(cfg, app_id="APP", app_secret="SECRET",
                        token_cache_file=os.path.join(td, "token_cache.json"))
            _token_cache.update(value="TOK", expires_at=time.time() + 3600,
                                fingerprint=_cred_fingerprint(tcfg),
                                fail_count=0, next_try_at=0,
                                last_fetch_at=0, loaded=True)
            _save_token_cache(tcfg)
            _token_cache.update(value="", expires_at=0, loaded=False)
            check("token 落盘缓存跨重启复用、不重新取",
                  access_token(tcfg) == "TOK"
                  and oct(os.stat(tcfg["token_cache_file"]).st_mode)[-3:]
                  == "600")
            _note_token_failure(tcfg, fatal=True)
            _token_cache.update(loaded=False)  # 模拟进程重启
            try:
                access_token(tcfg, force=True)
                _cool = False
            except TokenError as e:
                _cool = e.retry_after > 0
            check("取token失败冷却落盘、重启也不撞接口", _cool)
            tcfg2 = dict(tcfg, app_secret="OTHER")
            _token_cache.update(loaded=False)
            _load_token_cache(tcfg2)
            check("换凭证后旧缓存不串用",
                  _token_cache["value"] in ("", "TOK")
                  and _cred_fingerprint(tcfg2) != _cred_fingerprint(tcfg))
    finally:
        _token_cache.clear()
        _token_cache.update(_saved)
    # 新机器人三天慢档：一套机制按年龄选参数（临时目录，不连平台）
    import tempfile as _tf
    with _tf.TemporaryDirectory() as td:
        sp = os.path.join(td, "qq_age_state.json")
        t0 = 1_700_000_000
        st = qq_age_profile.ensure_state(sp, "APP_A", had_token_cache=False,
                                         now=t0)
        check("新装无token缓存记pending、READY前新号档",
              st["kind"] == "pending"
              and qq_age_profile.resolve_profile(st, now=t0)["profile"] == "new"
              and oct(os.stat(sp).st_mode)[-3:] == "600")
        st = qq_age_profile.record_ready(sp, "APP_A", now=t0 + 3600)
        info = qq_age_profile.resolve_profile(st, now=t0 + 3600)
        check("首次READY起72小时新号档参数",
              st["first_ready_at"] == t0 + 3600
              and info["profile"] == "new"
              and info["remaining_secs"] == 72 * 3600
              and info["params"]["restart_min_interval_secs"] == 600
              and info["params"]["restart_window_secs"] == 6 * 3600
              and info["params"]["unhealthy_confirm_secs"] == 300
              and info["params"]["token_force_min_interval_secs"] == 300
              and qq_age_profile.reconnect_backoff_secs(1, profile="new") == 30
              and qq_age_profile.reconnect_backoff_secs(4, profile="new") == 240
              and qq_age_profile.reconnect_backoff_secs(9, profile="new") == 300)
        check("重复READY不重置首次时间、更新不重置记录",
              qq_age_profile.record_ready(sp, "APP_A", now=t0 + 7200)
              ["first_ready_at"] == t0 + 3600
              and qq_age_profile.ensure_state(sp, "APP_A", True, now=t0 + 7200)
              ["first_ready_at"] == t0 + 3600)
        past = t0 + 3600 + 72 * 3600
        check("满72小时正掉线不立刻切快、稳定30分钟才成熟",
              qq_age_profile.resolve_profile(st, now=past + 60)["profile"]
              == "new"
              and qq_age_profile.resolve_profile(
                  st, now=past + 60, healthy_since=past + 60)["profile"]
              == "new"
              and qq_age_profile.resolve_profile(
                  st, now=past + 1800, healthy_since=past)["profile"]
              == "mature")
        info = qq_age_profile.resolve_profile(st, now=past + 1800,
                                              healthy_since=past)
        qq_age_profile.graduate_if_stable(sp, st, info, now=past + 1800)
        check("毕业落盘后断线不退回新号档、成熟参数即原有套",
              qq_age_profile.resolve_profile(
                  qq_age_profile.load_state(sp), now=past + 9999)["profile"]
              == "mature"
              and info["params"]["restart_min_interval_secs"] == 180
              and info["params"]["restart_window_secs"] == 1800
              and info["params"]["token_force_min_interval_secs"] == 60
              and qq_age_profile.reconnect_backoff_secs(1) == 5)
        sp2 = os.path.join(td, "old.json")
        st_old = qq_age_profile.ensure_state(sp2, "APP_OLD", True, now=t0)
        check("老号升级有token缓存默认成熟档、无记录也成熟",
              st_old["kind"] == "mature"
              and qq_age_profile.resolve_profile(st_old, now=t0)["profile"]
              == "mature"
              and qq_age_profile.resolve_profile({}, now=t0)["profile"]
              == "mature")
        st_new_app = qq_age_profile.ensure_state(sp, "APP_B", False, now=past)
        check("换appid重新新号档",
              st_new_app["kind"] == "pending"
              and qq_age_profile.resolve_profile(
                  st_new_app, now=past)["profile"] == "new")
        check("手动档位覆盖年龄判断",
              qq_age_profile.resolve_profile(st_old, mode="new", now=t0)
              ["profile"] == "new"
              and qq_age_profile.resolve_profile(st_new_app, mode="mature",
                                                 now=past)["profile"]
              == "mature")
    check("空白名单群消息无视、私聊陌生人丢弃主人放行",
          parse_event(dict(DEFAULTS), "GROUP_AT_MESSAGE_CREATE",
                      {"id": "m9", "group_openid": "G1", "content": "/菜单",
                       "author": {"member_openid": "U1"}}) is None
          and parse_event(dict(DEFAULTS), "C2C_MESSAGE_CREATE",
                          {"id": "m10", "content": "/菜单",
                           "author": {"user_openid": "U1"}}) is None
          and parse_event(dict(DEFAULTS, owner_ids=["U1"]),
                          "C2C_MESSAGE_CREATE",
                          {"id": "m10", "content": "/菜单",
                           "author": {"user_openid": "U1"}}) is not None)
    ocfg = dict(cfg, owner_ids=["U1"], group_kinds={"G1": "wos"})
    oev = parse_event(ocfg, "GROUP_AT_MESSAGE_CREATE",
                      {"id": "m11", "group_openid": "G1",
                       "content": "<@BOTID> /菜单",
                       "author": {"member_openid": "U1", "username": "阿明"},
                       "attachments": [{"url": "https://example.invalid/a.png",
                                        "content_type": "image/png"}]})
    check("契约 ctx：platform=qq/adapter/主人/寒霜路由/附件",
          oev["context"]["platform"] == "qq"
          and oev["context"]["adapter"] == "qq-official"
          and oev["context"]["is_owner"]
          and oev["context"]["group_kind"] == "wos"
          and oev["context"]["menu_lang"] == "zh"
          and oev["context"]["image_url"].endswith("a.png"))
    import tempfile as _tf2
    with _tf2.TemporaryDirectory() as _td:
        pcfg = dict(cfg, prompt_state_file=os.path.join(_td, "p.json"))
        pev = parse_event(pcfg, "GROUP_MESSAGE_CREATE",
                          {"id": "m12", "group_openid": "G1",
                           "content": "/面板",
                           "author": {"member_openid": "U1"}})
        note_prompt(pcfg, pev, {"prompt_cmd": "面板", "text": "发UID"})
        pev2 = dict(pev, text="100000001")
        check("追问：/面板后回UID命中",
              prompt_step(pcfg, pev2)["text"] == "/面板 100000001")
        note_prompt(pcfg, pev, {"prompt_cmd": "面板"})
        check("追问后@走AI不被吞",
              prompt_step(pcfg, dict(pev, text="@锐喵 看看"),
                          mentioned_bot=True)["action"] == "ai")
    # 批次6-9: 健康/沙箱/主动学习/union/去重/登记（临时目录）
    import tempfile as _tf3
    with _tf3.TemporaryDirectory() as _td:
        _cfg = dict(cfg, app_id="APP", app_secret="YOUR_APP_SECRET",
                    health_file=os.path.join(_td, "health.json"),
                    sandbox_state_file=os.path.join(_td, "sandbox.json"),
                    proactive_state_file=os.path.join(_td, "pro.json"),
                    identity_state_file=os.path.join(_td, "id.json"),
                    seen_file=os.path.join(_td, "seen.json"),
                    group_approvals_file=os.path.join(_td, "appr.json"),
                    owner_notify_file=os.path.join(_td, "notify.json"),
                    prompt_state_file=os.path.join(_td, "p.json"),
                    owner_union_ids=["UN_OWNER"])
        _h = health_payload(_cfg)
        check("--health 契约字段/占位 bound/正式 api_base",
              set(_contract.HEALTH_FIELDS) <= set(_h) and _h["bound"]
              and "sandbox" not in _h["api_base"]
              and not health_payload(dict(_cfg, app_id="YOUR_X"))["bound"])
        update_health(_cfg, gateway_connected=True, connected=True)
        check("健康状态原子写0600、心跳年龄0合法",
              health_payload(_cfg)["daemon_heartbeat_age_secs"] == 0
              and oct(os.stat(_cfg["health_file"]).st_mode)[-3:] == "600")
        check("正式gateway失败回落沙箱、致命100007不回落",
              note_gateway_failure(_cfg, RuntimeError("gw down"))
              and "sandbox" in current_api_base(_cfg)
              and choose_api_base(_cfg, {"api_base": SANDBOX_API_BASE,
                                         "since": 0}, now=7200)
              == API_BASE)
        _cfg2 = dict(_cfg, sandbox_state_file=os.path.join(_td, "s2.json"))
        check("致命token错误不回落沙箱",
              not note_gateway_failure(
                  _cfg2, TokenError("banned", code=100007, fatal=True))
              and "sandbox" not in current_api_base(_cfg2))
        check("主动发言学习: 种子ok/40034105记no/被动不学",
              proactive_state(dict(_cfg, proactive_groups=["G1"]),
                              "G1") == "ok"
              and proactive_state(_cfg, "G1") == "unknown")
        learn_proactive(_cfg, "G1", False, 40034105)
        check("40034105记no后等待提示带窗口句",
              proactive_state(_cfg, "G1") == "no"
              and not can_proactive(_cfg, "G1"))
        learn_proactive(_cfg, "G2", True)
        check("主动成功记ok", can_proactive(_cfg, "G2"))
        _orig_tok, _orig_open = access_token, urllib.request.urlopen
        globals()["access_token"] = lambda cfg, force=False: "TOK"
        def _raise_http(req, timeout=20):
            import io
            raise urllib.error.HTTPError(
                req.full_url, 403, "forbidden", None,
                io.BytesIO(json.dumps(
                    {"code": 40034105,
                     "message": "no proactive permission"}).encode()))
        urllib.request.urlopen = _raise_http
        try:
            try:
                api(_cfg, "POST", "/v2/groups/G1/messages", {})
                _code = None
            except ApiError as _e:
                _code = _e.code
        finally:
            globals()["access_token"] = _orig_tok
            urllib.request.urlopen = _orig_open
        check("api()解析错误体code=40034105", _code == 40034105)
        _uev = parse_event(_cfg, "GROUP_AT_MESSAGE_CREATE",
                           {"id": "mu1", "group_openid": "G1",
                            "content": "/菜单",
                            "author": {"member_openid": "M_OWNER",
                                       "union_openid": "UN_OWNER"}})
        check("union命中主人+学习回填member",
              _uev["context"]["is_owner"]
              and "M_OWNER" in identity_cfg(_cfg)["owner_ids"]
              and _uev["identity_ids"] == ["M_OWNER", "UN_OWNER"])
        check("陌生人member+union不学不认主人",
              not learn_identity(_cfg, "M_X", "UN_X")
              and not parse_event(
                  _cfg, "C2C_MESSAGE_CREATE",
                  {"id": "mu2", "content": "/菜单",
                   "author": {"user_openid": "M_X",
                              "union_openid": "UN_X"}}))
        # 入站去重 + 未批准登记 + 入群登记（桩核心/发送）
        _sent = []
        _orig_core, _orig_send = call_core, send_group_text
        globals()["call_core"] = lambda *a, **k: {"ok": True,
                                                  "text": "好"}
        globals()["send_group_text"] = \
            lambda cfg_, g, t, msg_id=None, log=None, **k: \
            _sent.append(t) or {"id": "x"}
        try:
            _d = {"id": "dup1", "group_openid": "G1", "content": "/菜单",
                  "author": {"member_openid": "U1"}}
            handle_event(_cfg, None, "GROUP_AT_MESSAGE_CREATE", _d)
            handle_event(_cfg, None, "GROUP_AT_MESSAGE_CREATE", _d)
            check("入站重放去重只回一次", len(_sent) == 1)
            handle_event(_cfg, None, "GROUP_AT_MESSAGE_CREATE",
                         dict(_d, id="u1", group_openid="G_NEW",
                              group_name="新群"))
            handle_event(_cfg, None, "GROUP_ADD_ROBOT",
                         {"group_openid": "G_ADD", "group_name": "拉入群"})
            _store = _contract.read_json_state(
                _cfg["group_approvals_file"], {})
            check("未批准首条+GROUP_ADD登记、群里安静",
                  {e["key"] for e in _store["pending"]}
                  == {"G_NEW", "G_ADD"} and len(_sent) == 1)
        finally:
            globals()["call_core"] = _orig_core
            globals()["send_group_text"] = _orig_send
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--selftest", action="store_true", help="离线自测")
    ap.add_argument("--health", action="store_true",
                    help="只读健康契约 JSON（不联网不取 token）")
    ap.add_argument("--notify-owner", action="store_true",
                    help="stdin 读正文发主人私信（通知出口）")
    ap.add_argument("--qq-age-status", action="store_true",
                    help="看新机器人三天慢档当前档位/剩余时间")
    ap.add_argument("--qq-age-init-new", action="store_true",
                    help="首次启动前显式登记新号（手动填凭证时用）")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    cfg = load_cfg(args.config)
    if args.health:
        print(json.dumps(health_payload(cfg), ensure_ascii=False))
        return 0
    if args.notify_owner:
        text = sys.stdin.read().strip()
        owners = list(cfg.get("owner_ids", []) or cfg.get("admin_ids", []))
        if not owners or not text:
            print(json.dumps({"status": "not_configured"},
                             ensure_ascii=False))
            return 0
        try:
            send_private_text(cfg, owners[0], text)
            print(json.dumps({"status": "sent"}, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"status": "failed",
                              "error": type(e).__name__},
                             ensure_ascii=False))
        return 0
    if not cfg["app_id"] or cfg["app_id"].startswith("YOUR_"):
        print("先在 config.json 填 app_id / app_secret"
              "（或设环境变量 QQ_BOT_APP_ID / QQ_BOT_APP_SECRET）")
        return 1
    if args.qq_age_init_new:
        print(json.dumps(qq_age_profile.init_new(
            _age_state_path(cfg), cfg["app_id"]), ensure_ascii=False))
        return 0
    if args.qq_age_status:
        print(json.dumps({"state": qq_age_profile.load_state(
            _age_state_path(cfg)), **age_info(cfg)}, ensure_ascii=False))
        return 0
    ensure_age_state(cfg)  # 新装记 pending / 老号记 mature，不重置已有记录
    log = DeliveryLog(cfg.get("delivery_log") or "delivery_log.jsonl")
    if cfg.get("mode") == "websocket":
        return serve_websocket(cfg, log)
    serve_webhook(cfg, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
