#!/usr/bin/env python3
"""Telegram 适配器（完整版，纯标准库长轮询，不用公网地址）。

流程：getUpdates 长轮询 -> 批准群白名单过滤 -> 剥指令 @BotName ->
只转发 /、# 指令或关键词 -> 调核心 core/ruimiao_plugin.py ->
sendMessage / sendPhoto / sendMediaGroup / sendVoice / sendDocument
发回（multipart 上传纯标准库实现）。

能力：
  - 指令 @BotName 剥离：/菜单@YourBot -> /菜单；@ 的是别的机器人
    时直接忽略（bot_username 配置或启动时 getMe 自动学）。
  - 引用消息：reply_to_message 的文本/图片 file_id/文件 file_id
    透传给核心（环境变量 RUIMIAO_CONTEXT JSON 的 quoted 字段），
    秒回搜图/搜番/改图等上层逻辑可认引用图。
  - 多图 album：核心回 image_paths（2-10 张）走 sendMediaGroup
    同一条 album 发，不拼图；超过 10 张分批；单图 sendPhoto。
  - 语音条 sendVoice（ogg/opus）、文件 sendDocument（工程文件等）。
  - 按钮回调 callback_query：data 当指令文本转发核心，先
    answerCallbackQuery 消转圈。
  - 话题区（Topics）：入站原样存 message_thread_id（General
    为 None、不是 1），出站非空透传、空值省略，服务消息
    九字段过滤，claim_key 按 chat+thread 隔离。经验来源与
    全文见 TOPICS.md（作者暮色小狼，Apache-2.0）。
  - 批准群白名单：未批准群直接丢弃，chat_whitelist 为空=没有批准群
    （默认关）；私聊门卫口径不变（主人+信任自由、普通人只秒回指令）。
  - 慢任务等待提示：异步指令（ASYNC_COMMANDS）先发等待提示；
    Telegram 能主动发言，提示不带回复窗口说明。
  - 投递不重不丢：发送结果记 delivery_log（JSONL，含 message_id）；
    平台明确拒绝（HTTP 错误/ok=false，含 429 带 retry_after）才
    重试；网络超时结果不明不盲目重发，先查日志确认。
  - B站链接自动解析默认关闭，显式 /B站解析 链接 才解析，失败必须
    回失败说明；按群开关主人/管理员 /B站解析 开/关/状态。
  - offset 落盘（offset_file），重启不重复处理旧消息。offset 只在
    消息处理完并记入 processed 去重表后推进（原子写）；崩溃重放
    靠 update_id/message_id 去重，至少一次不丢、不重复回复。
  - 未批准群只记 pending（群 id/时间/触发类型，不存正文，过期
    清理）不回复；私聊主人+信任名单可自由对话，普通人只走秒回
    指令。精确指令本地直回，异步指令先秒回等待提示，自然语言
    @/自由对话才进上层队列（智能体模式口径见 COMMON.md）。
  - 发送按群限速（每群最小间隔，等待提示优先），429 只暂停出事
    的群；错误码分类：401 停机、429 按 retry_after、409 双实例/
    webhook 未删退避+报警、403 被踢/拉黑标记失效不重试、400
    migrate_to_chat_id 更新白名单 id。重试只限平台明确拒绝。
  - 健康文件 health_file：心跳、连接状态、最后成功轮询、断联
    起始，供看门狗 1 分钟级巡检（见 tools/watchdog）。

用法：cp config.example.json config.json 填 bot_token 后
  python3 forward_telegram.py
  python3 forward_telegram.py --selftest   # 离线自测
"""
import argparse
import hashlib
import json
import mimetypes
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "..", "core", "ruimiao_plugin.py"))
sys.path.insert(0, os.path.dirname(CORE))
import context_contract as _contract  # noqa: E402  上下文契约单一定义
import prompt_state as _prompt  # noqa: E402  秒回追问共享实现
import inbound_seen as _seen  # noqa: E402  入站去重共享实现

# 异步指令：后台慢慢做，桥接层已处理，不触发「刚才没响应」误报。
ASYNC_COMMANDS = ("说", "说话", "语音回", "唱歌", "编曲", "唱歌编曲", "音效", "环境音", "转文字", "字幕", "压缩视频",
                  "生图", "生视频", "画图", "改图", "面板", "深渊",
                  "speak", "sing", "arrange", "sfx", "ambience", "transcribe", "subtitle", "compress-video", "歌う", "編曲", "効果音", "環境音", "文字起こし", "字幕作成", "動画圧縮")
BILIBILI_LINK_RE = re.compile(r"(bilibili\.com|b23\.tv|BV[0-9A-Za-z]{10})", re.I)

# 话题区服务消息字段（键存在即过滤，不看值；见 TOPICS.md 第 3 节，
# 作者暮色小狼，Apache-2.0）
SERVICE_MESSAGE_FIELDS = (
    "forum_topic_created", "forum_topic_closed", "forum_topic_edited",
    "forum_topic_reopened", "general_forum_topic_hidden",
    "general_forum_topic_unhidden", "new_chat_members",
    "left_chat_member", "pinned_message")


def is_service_message(msg):
    """服务消息（建/关/改名话题、进退群、置顶）不是提问，不入队。"""
    return any(k in (msg or {}) for k in SERVICE_MESSAGE_FIELDS)


def claim_key(chat_id, thread_id=None):
    """claim/追问隔离键：General（thread=None）与子话题天然分开，
    私聊/无话题群退化为每会话一键（见 TOPICS.md 第 2 节）。"""
    return f"{chat_id}:{thread_id}" if thread_id else str(chat_id)

DEFAULTS = {
    "bot_token": "", "bot_username": "",   # 留空启动时 getMe 学
    "core_path": "",
    "keywords": ["运势", "签到", "菜单", "海龟汤", "抽卡"],
    "chat_whitelist": [],          # 批准群 chat id；空=没有批准群、群消息全部无视（默认关）
    "admin_ids": [],               # 主人/管理员 user id（/B站解析 开关等）
    "owner_ids": [],               # 主人 user id（is_owner；空则退 admin_ids）
    "group_kinds": {},             # chat id -> acg|wos
    "default_group_kind": "acg",
    "default_language": "zh",
    "prompt_state_file": "prompt_state.json",  # 追问状态（运行时，不入仓）
    "bilibili_auto_parse": False,
    "bilibili_switch_file": "bilibili_switches.json",
    "delivery_log": "delivery_log.jsonl",
    "offset_file": "offset.json",
    "trusted_ids": [],             # 信任名单 user id（私聊自由对话）
    "pending_file": "pending_groups.json",
    "pending_ttl_days": 7,         # 未批准群 pending 过期清理
    "processed_file": "processed_updates.json",
    "health_file": "health.json",
    "dead_chats_file": "dead_chats.json",
    "migrations_file": "chat_migrations.json",
    "proxy_url": "",               # 出口代理（与 bot token 分开管理，
                                   # 也可环境变量 TELEGRAM_PROXY_URL）
    "send_min_interval_secs": 1.0, # 按群发送最小间隔
    "seen_file": "seen.json",        # 入站去重（只存哈希）
    "group_approvals_file": "",      # 批准账本；空=core/data/group_approvals.json
    "owner_notify_file": "",
    "callback_data_prefixes": ["/", "#"],  # 私聊普通人 callback data 前缀白名单
}


def load_cfg(path=None):
    cfg = dict(DEFAULTS)
    p = path or os.path.join(HERE, "config.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            cfg.update(json.load(f))
    cfg["bot_token"] = os.environ.get("TELEGRAM_BOT_TOKEN") or cfg["bot_token"]
    cfg["proxy_url"] = os.environ.get("TELEGRAM_PROXY_URL") or cfg.get("proxy_url", "")
    return cfg


def poll_backoff_secs(fail_count, retry_after=None):
    """getUpdates 失败退避：1→2→4→8→16→30 秒封顶带抖动，成功清零；
    平台给了 retry_after（429）就按它等。长轮询恢复要快（封顶 30），
    网关类重连封顶更长，见 COMMON.md。不要固定间隔死循环撞接口。"""
    if retry_after:
        return max(float(retry_after), 1)
    base = min(2 ** max(fail_count - 1, 0), 30)
    return base + random.uniform(0, base * 0.2)


class ApiError(RuntimeError):
    """Telegram API 明确拒绝：带 error_code / retry_after /
    migrate_to_chat_id，供分类处置（不是网络不明错误）。"""
    def __init__(self, method, payload):
        self.method = method
        self.code = (payload or {}).get("error_code")
        params = (payload or {}).get("parameters") or {}
        self.retry_after = params.get("retry_after")
        self.migrate_to_chat_id = params.get("migrate_to_chat_id")
        super().__init__(
            f"ok=false {method}: code={self.code} "
            f"{(payload or {}).get('description', '')}")


def classify_api_error(exc):
    """错误码 -> 处置动作。401 停机查 token；429 按 retry_after
    只暂停出事的群；409 多半双实例或 webhook 没删，退避+报警排查；
    403 被踢/拉黑标记失效不重试；400 带 migrate_to_chat_id 是群
    升级超级群，更新白名单 id 后重发；其余明确拒绝可重试一次；
    网络超时等结果不明不重试。"""
    if isinstance(exc, ApiError):
        if exc.code == 401:
            return "stop"
        if exc.code == 429:
            return "pause_chat"
        if exc.code == 409:
            return "conflict"
        if exc.code == 403:
            return "mark_dead"
        if exc.migrate_to_chat_id:
            return "migrate"
        return "not_delivered"
    if isinstance(exc, urllib.error.HTTPError):
        return "not_delivered"
    return "unknown"


def _state_path(cfg, key, default):
    p = cfg.get(key) or default
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def atomic_write_json(path, data):
    """原子写 JSON（临时文件+rename），进程被杀不写坏状态文件。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


class PendingGroups:
    """未批准群 pending：只记群 id/时间/触发类型，不存正文，
    过期清理。主人批准后把群 id 加进 chat_whitelist 即可。"""
    def __init__(self, cfg):
        self.path = _state_path(cfg, "pending_file", "pending_groups.json")
        self.ttl = float(cfg.get("pending_ttl_days", 7)) * 86400

    def record(self, chat_id, trigger, now=None, name=""):
        now = time.time() if now is None else now
        data = _read_json(self.path, {})
        data = {k: v for k, v in data.items()
                if now - float(v.get("last_seen", 0)) <= self.ttl}
        ent = data.get(str(chat_id), {"first_seen": now})
        ent.update(last_seen=now, trigger=trigger, name=name or ent.get("name", ""))
        data[str(chat_id)] = ent
        atomic_write_json(self.path, data)
        return data


class ProcessedUpdates:
    """已处理 update 去重表：offset 推进前先落这里，崩溃重放
    靠 update_id（无则 message_id）跳过，不重复回复。封顶裁剪。"""
    def __init__(self, cfg, cap=2000):
        self.path = _state_path(cfg, "processed_file",
                                "processed_updates.json")
        self.cap = cap
        self.keys = list(_read_json(self.path, []))

    def seen(self, key):
        return key in self.keys

    def mark(self, key):
        if key not in self.keys:
            self.keys.append(key)
            self.keys = self.keys[-self.cap:]
            atomic_write_json(self.path, self.keys)


class ChatState:
    """失效群（403）与群升级迁移（migrate_to_chat_id）落盘。"""
    def __init__(self, cfg):
        self.dead_path = _state_path(cfg, "dead_chats_file",
                                     "dead_chats.json")
        self.mig_path = _state_path(cfg, "migrations_file",
                                    "chat_migrations.json")
        self.dead = set(str(x) for x in _read_json(self.dead_path, []))
        self.migrations = {str(k): v for k, v in
                           _read_json(self.mig_path, {}).items()}

    def resolve(self, chat_id):
        return self.migrations.get(str(chat_id), chat_id)

    def is_dead(self, chat_id):
        return str(self.resolve(chat_id)) in self.dead

    def mark_dead(self, chat_id):
        self.dead.add(str(self.resolve(chat_id)))
        atomic_write_json(self.dead_path, sorted(self.dead))

    def migrate(self, old_id, new_id):
        self.migrations[str(old_id)] = new_id
        atomic_write_json(self.mig_path, self.migrations)
        return new_id


class RateLimiter:
    """按群限速：每群最小发送间隔，一个群被 429 暂停不堵其他群；
    等待提示 priority=True 跳过间隔排队（仍受 429 暂停约束）。"""
    def __init__(self, min_interval=1.0):
        self.min_interval = float(min_interval)
        self.next_at = {}
        self.paused_until = {}
        self._lock = threading.Lock()

    def pause(self, chat_id, secs, now=None):
        now = time.time() if now is None else now
        with self._lock:
            self.paused_until[str(chat_id)] = max(
                self.paused_until.get(str(chat_id), 0), now + float(secs))

    def wait_secs(self, chat_id, priority=False, now=None):
        now = time.time() if now is None else now
        with self._lock:
            wait = self.paused_until.get(str(chat_id), 0) - now
            if not priority:
                wait = max(wait, self.next_at.get(str(chat_id), 0) - now)
            return max(wait, 0)

    def acquire(self, chat_id, priority=False, sleep_fn=time.sleep):
        wait = self.wait_secs(chat_id, priority)
        if wait > 0:
            sleep_fn(wait)
        with self._lock:
            self.next_at[str(chat_id)] = time.time() + self.min_interval


# 进程内单例（main 初始化；自测可替换）
RATE_LIMITER = RateLimiter()
CHAT_STATE = None


# ---------------------------------------------------------------- 纯逻辑
def command_head(text):
    t = (text or "").strip().replace("／", "/")
    if t[:1] in ("/", "#"):
        t = t[1:].strip()
    return t.split()[0].split("@")[0] if t.split() else ""


def is_async_command(text):
    head = command_head(text)
    return any(head == c or head.startswith(c) for c in ASYNC_COMMANDS)


def strip_bot_suffix(text, bot_username=""):
    """剥指令 @BotName。返回清洗后文本；@ 的是别的机器人返回 None。"""
    t = (text or "").strip()
    if not t:
        return t
    t = re.sub(r"^/\s+", "/", t)  # / 唱歌 斜杠后带空格也认
    first, _, rest = t.partition(" ")
    if "@" in first:
        cmd, _, who = first.partition("@")
        if bot_username and who.lower() != bot_username.lower().lstrip("@"):
            return None  # 喊的是别的机器人
        first = cmd
    return (first + (" " + rest if rest else "")).strip()


def should_forward(text, cfg):
    t = (text or "").strip()
    if not t:
        return False
    if t[:1] in ("/", "#"):
        return True
    return command_head(t) in cfg.get("keywords", [])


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


def extract_quoted(msg):
    """引用消息（reply_to_message）整理：文本 + 图片/文件 file_id。"""
    q = (msg or {}).get("reply_to_message")
    if not q:
        return None
    out = {"message_id": q.get("message_id"),
           "text": q.get("text") or q.get("caption") or "",
           "from_id": (q.get("from") or {}).get("id")}
    photos = q.get("photo") or []
    if photos:  # photo 是多尺寸数组，取最大那张
        out["photo_file_id"] = max(photos, key=lambda p: p.get("file_size", 0)) \
            .get("file_id")
    for kind in ("document", "voice", "audio", "video", "sticker"):
        if q.get(kind):
            out[f"{kind}_file_id"] = q[kind].get("file_id")
    return out


def extract_attachments(msg):
    """本条消息自带附件 file_id（图片取最大尺寸）。"""
    out = []
    photos = (msg or {}).get("photo") or []
    if photos:
        out.append({"type": "photo", "file_id": max(
            photos, key=lambda p: p.get("file_size", 0)).get("file_id")})
    for kind in ("document", "voice", "audio", "video"):
        if (msg or {}).get(kind):
            out.append({"type": kind,
                        "file_id": msg[kind].get("file_id"),
                        "file_name": msg[kind].get("file_name", "")})
    return out


def plan_album(image_paths):
    """多图发送计划：1 张 sendPhoto，2-10 张一条 album，>10 分批。
    返回 [(method, [paths...]), ...]，不拼图。"""
    paths = list(image_paths or [])
    if not paths:
        return []
    if len(paths) == 1:
        return [("sendPhoto", paths)]
    return [("sendMediaGroup", paths[i:i + 10])
            for i in range(0, len(paths), 10)]


def build_multipart(fields, files):
    """纯标准库 multipart/form-data。fields: {name: str}；
    files: {name: (filename, bytes, content_type)}。
    返回 (body_bytes, content_type_header)。"""
    boundary = "----ruinyanbot" + uuid.uuid4().hex
    chunks = []
    for name, value in (fields or {}).items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f'name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, (filename, data, ctype) in (files or {}).items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f'name="{name}"; filename="{filename}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n".encode() + data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class DeliveryLog(_contract.DeliveryLog):
    """投递记录（共享实现：索引封顶5000、坏行跳过）。"""
    def __init__(self, path):
        super().__init__(path, base_dir=HERE)


def classify_send_error(exc):
    """兼容旧名：处置分类见 classify_api_error。"""
    return classify_api_error(exc)


# ---------------------------------------------------------------- 平台 API
def _open(cfg, req, timeout):
    """出口代理与 bot token 分开管理：proxy_url/TELEGRAM_PROXY_URL
    单独配置，代理凭证过期单独分类报警，不当 token 失效。"""
    proxy = cfg.get("proxy_url") or ""
    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _api_result(method, resp):
    try:
        d = json.load(resp)
    except Exception:
        d = {}
    if not d.get("ok"):
        raise ApiError(method, d)
    return d.get("result")


def api(cfg, method, params=None, timeout=35):
    url = f"https://api.telegram.org/bot{cfg['bot_token']}/{method}"
    body = json.dumps(params or {}).encode()
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"})
    try:
        with _open(cfg, req, timeout) as r:
            return _api_result(method, r)
    except urllib.error.HTTPError as e:
        return _api_result(method, e)  # 错误体里有 error_code/parameters


def api_multipart(cfg, method, fields, files, timeout=120):
    url = f"https://api.telegram.org/bot{cfg['bot_token']}/{method}"
    body, ctype = build_multipart(fields, files)
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": ctype})
    try:
        with _open(cfg, req, timeout) as r:
            return _api_result(method, r)
    except urllib.error.HTTPError as e:
        return _api_result(method, e)



# TG 长图降分辨率 (2026-12-27): 菜单图等长图原图直发会被 TG 按长边
# 强行压小、字糊; 发 photo 前先等比压到 720 宽 JPEG (约气泡显示宽
# 2 倍), 不分段。只动 photo 项; document 原文件、普通比例图、GIF
# 不动。Pillow 可选依赖, 缺失/失败退原图 (纯标准库也能跑)。
TG_PHOTO_MAX_WIDTH = 720
TG_PHOTO_LONG_RATIO = 1.6


def tg_photo_path(path):
    """长图返回 720 宽缓存 JPEG 路径, 其余原样返回。"""
    try:
        if os.path.splitext(path)[1].lower() not in \
                {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
            return path
        from PIL import Image
        with Image.open(path) as im:
            w, h = im.size
            if w <= TG_PHOTO_MAX_WIDTH or h < w * TG_PHOTO_LONG_RATIO:
                return path
            st = os.stat(path)
            key = hashlib.sha256(
                f"{os.path.abspath(path)}:{st.st_mtime_ns}:{st.st_size}:"
                f"{TG_PHOTO_MAX_WIDTH}".encode()).hexdigest()[:16]
            cache = os.path.join(HERE, "data", "tg_photo_cache")
            os.makedirs(cache, exist_ok=True)
            stem = os.path.splitext(os.path.basename(path))[0]
            out = os.path.join(cache, f"{stem}-{key}.jpg")
            if os.path.isfile(out) and os.path.getsize(out) > 0:
                return out
            nh = max(1, round(h * TG_PHOTO_MAX_WIDTH / w))
            img = im.convert("RGB").resize(
                (TG_PHOTO_MAX_WIDTH, nh), Image.LANCZOS)
            tmp = out + ".tmp.jpg"
            img.save(tmp, "JPEG", quality=88, optimize=True)
            os.replace(tmp, out)
            files = sorted((os.path.join(cache, f) for f in os.listdir(cache)
                            if f.endswith(".jpg")),
                           key=os.path.getmtime)
            for old in files[:-200]:
                try:
                    os.unlink(old)
                except OSError:
                    pass
            return out
    except Exception:
        return path


def _file_tuple(path):
    with open(path, "rb") as f:
        data = f.read()
    ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return os.path.basename(path), data, ctype


def _send(cfg, log, dedup_key, fn, chat_id=None, priority=False):
    """发送 + 按群限速 + 投递记录 + 不重不丢重试口径。
    429 只暂停出事的群并按 retry_after 重试一次；403 标记失效
    不重试；migrate 更新群 id 后由调用方用新 id 重发（fn 闭包
    里的 chat_id 已旧，这里只登记迁移并抛出让上层换 id）。
    结果不明（超时等）不盲目重发。"""
    if log and log.seen(dedup_key):
        return {"skipped": "duplicate"}
    if chat_id is not None and CHAT_STATE is not None \
            and CHAT_STATE.is_dead(chat_id):
        return {"skipped": "dead_chat"}
    if chat_id is not None:
        RATE_LIMITER.acquire(chat_id, priority=priority)
    try:
        resp = fn()
    except Exception as e:
        kind = classify_api_error(e)
        if log:
            log.record(dedup_key=dedup_key, status=kind, error=str(e)[:300])
        if kind == "pause_chat" and chat_id is not None:
            wait = max(float(getattr(e, "retry_after", None) or 1), 1)
            RATE_LIMITER.pause(chat_id, wait)
            time.sleep(wait)
            resp = fn()
        elif kind == "mark_dead" and chat_id is not None \
                and CHAT_STATE is not None:
            CHAT_STATE.mark_dead(chat_id)
            raise
        elif kind == "migrate" and chat_id is not None \
                and CHAT_STATE is not None:
            CHAT_STATE.migrate(chat_id, e.migrate_to_chat_id)
            raise
        elif kind == "not_delivered":
            resp = fn()  # 确认没送达，重试一次
        else:
            raise
    mid = resp.get("message_id") if isinstance(resp, dict) else None
    if isinstance(resp, list) and resp:
        mid = resp[0].get("message_id")
    if log:
        log.record(dedup_key=dedup_key, status="sent", message_id=mid)
    return resp


def send_text(cfg, log, chat_id, text, reply_to=None, priority=False,
              inbound_id=None, chunk=0, thread_id=None):
    if CHAT_STATE is not None:
        chat_id = CHAT_STATE.resolve(chat_id)
    params = {"chat_id": chat_id, "text": text[:4000]}
    if thread_id:  # General 为 None 靠省略落主区，不填 1
        params["message_thread_id"] = thread_id
    if reply_to:
        params["reply_parameters"] = {"message_id": reply_to}
    key = _contract.dedup_key("telegram", "text", chat_id,
                              inbound_id or reply_to, chunk, text)
    try:
        return _send(cfg, log, key, lambda: api(cfg, "sendMessage", params),
                     chat_id=chat_id, priority=priority)
    except ApiError as e:
        if classify_api_error(e) == "migrate":
            return send_text(cfg, log, e.migrate_to_chat_id, text,
                             reply_to, priority, inbound_id=inbound_id,
                             chunk=chunk, thread_id=thread_id)
        raise


def send_images(cfg, log, chat_id, image_paths, caption="",
                inbound_id=None, thread_id=None):
    """单图 sendPhoto，多图 album（2-10/批），不拼图。"""
    out = []
    for chunk, (method, batch) in enumerate(plan_album(image_paths)):
        if method == "sendPhoto":
            fields = {"chat_id": str(chat_id)}
            if thread_id:
                fields["message_thread_id"] = str(thread_id)
            if caption:
                fields["caption"] = caption[:1024]
            files = {"photo": _file_tuple(tg_photo_path(batch[0]))}
            key = _contract.dedup_key("telegram", "image", chat_id,
                                      inbound_id, chunk, batch[0])
            out.append(_send(cfg, log, key, lambda f=fields, fl=files:
                             api_multipart(cfg, "sendPhoto", f, fl),
                             chat_id=chat_id))
        else:
            media, files = [], {}
            for i, p in enumerate(batch):
                item = {"type": "photo", "media": f"attach://file{i}"}
                if i == 0 and caption:
                    item["caption"] = caption[:1024]
                media.append(item)
                files[f"file{i}"] = _file_tuple(tg_photo_path(p))
            fields = {"chat_id": str(chat_id),
                      "media": json.dumps(media, ensure_ascii=False)}
            if thread_id:
                fields["message_thread_id"] = str(thread_id)
            key = _contract.dedup_key("telegram", "album", chat_id,
                                      inbound_id, chunk, "|".join(batch))
            out.append(_send(cfg, log, key, lambda f=fields, fl=files:
                             api_multipart(cfg, "sendMediaGroup", f, fl),
                             chat_id=chat_id))
        caption = ""  # 说明只带第一批
    return out


def send_voice(cfg, log, chat_id, voice_path, caption="",
               inbound_id=None, thread_id=None):
    fields = {"chat_id": str(chat_id)}
    if thread_id:
        fields["message_thread_id"] = str(thread_id)
    if caption:
        fields["caption"] = caption[:1024]
    files = {"voice": _file_tuple(voice_path)}  # ogg/opus 才是真语音条
    key = _contract.dedup_key("telegram", "voice", chat_id, inbound_id,
                              0, voice_path)
    return _send(cfg, log, key, lambda: api_multipart(
        cfg, "sendVoice", fields, files), chat_id=chat_id)


def send_document(cfg, log, chat_id, file_path, caption="",
                  inbound_id=None, thread_id=None):
    fields = {"chat_id": str(chat_id)}
    if thread_id:
        fields["message_thread_id"] = str(thread_id)
    if caption:
        fields["caption"] = caption[:1024]
    files = {"document": _file_tuple(file_path)}
    key = _contract.dedup_key("telegram", "file", chat_id, inbound_id,
                              0, file_path)
    return _send(cfg, log, key, lambda: api_multipart(
        cfg, "sendDocument", fields, files), chat_id=chat_id)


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


def parse_message(cfg, msg):
    """整理消息；未批准群丢弃、喊别的机器人丢弃，返回 None。"""
    msg = msg or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id is None:
        return None
    if is_service_message(msg):
        return None  # 服务消息不回复/不入队/不记 pending
    if CHAT_STATE is not None:
        chat_id = CHAT_STATE.resolve(chat_id)
        if CHAT_STATE.is_dead(chat_id):
            return None
    wl = _contract.approved_keys(cfg, HERE, "tg", "telegram",
                                 cfg.get("chat_whitelist", []))
    if CHAT_STATE is not None:
        wl = {str(CHAT_STATE.resolve(c)) for c in wl}
    is_group = (msg.get("chat") or {}).get("type") in ("group", "supergroup")
    if is_group and str(chat_id) not in wl:
        return None  # 未批准群无视；批准=白名单∪账本 approved
    raw = (msg.get("text") or msg.get("caption") or "").strip()
    text = strip_bot_suffix(raw, cfg.get("bot_username", ""))
    if text is None:
        return None
    sender = msg.get("from") or {}
    thread_id = msg.get("message_thread_id")  # General 为 None，原样存
    quoted = extract_quoted(msg)
    context = _contract.build_context(
        cfg, adapter="telegram", platform="tg",
        user_id=sender.get("id"),
        name=sender.get("first_name") or "群友",
        group_key=chat_id if is_group else f"c2c:{sender.get('id')}",
        is_group=is_group, message_id=msg.get("message_id"),
        quoted=quoted,
        quoted_text=(quoted or {}).get("text", ""),
        has_quote=bool(quoted),
        attachments=extract_attachments(msg),
        extra={"chat_id": chat_id, "message_thread_id": thread_id,
               "claim_key": claim_key(chat_id, thread_id)
               if is_group else f"c2c:{sender.get('id')}"})
    return {"text": text, "chat_id": chat_id, "is_group": is_group,
            "message_thread_id": thread_id,
            "claim_key": claim_key(chat_id, thread_id)
            if is_group else f"c2c:{sender.get('id')}",
            "user_id": sender.get("id"),
            "name": sender.get("first_name") or "群友",
            "message_id": msg.get("message_id"),
            "inbound_id": msg.get("message_id"), "context": context}


def _reply_result(cfg, log, ev, r):
    images = r.get("image_paths") or \
        ([r["image_path"]] if r.get("image_path") else [])
    text = r.get("text") or ""
    inbound = ev.get("inbound_id") or ev.get("message_id")
    try:
        if images and text and len(text) <= 1024:
            send_images(cfg, log, ev["chat_id"], images, caption=text,
                        inbound_id=inbound,
                        thread_id=ev.get("message_thread_id"))
        else:
            if text:
                send_text(cfg, log, ev["chat_id"], text,
                          inbound_id=inbound,
                          thread_id=ev.get("message_thread_id"))
            if images:
                send_images(cfg, log, ev["chat_id"], images,
                            inbound_id=inbound,
                            thread_id=ev.get("message_thread_id"))
    except Exception as e:
        # 图片发失败退文字版并说明, 不静默无回复(2026-12-25)
        print(f"telegram image send fallback: {type(e).__name__}: {e}",
              file=sys.stderr)
        fb = (r.get("text_fallback") or text or "").strip()
        send_text(cfg, log, ev["chat_id"],
                  "图片没发出去，先发文字版：\n" + fb if fb
                  else "刚才图片没发出去，再发一次试试。",
                  inbound_id=inbound, chunk=99,
                  thread_id=ev.get("message_thread_id"))
    if r.get("voice_path"):
        send_voice(cfg, log, ev["chat_id"], r["voice_path"],
                   inbound_id=inbound,
                   thread_id=ev.get("message_thread_id"))
    for key in ("file_path", "document_path"):
        if r.get(key):
            send_document(cfg, log, ev["chat_id"], r[key],
                          inbound_id=inbound,
                          thread_id=ev.get("message_thread_id"))


def prompt_step(cfg, ev, mentioned_bot=False):
    return _prompt.store_for(cfg, HERE).resolve(
        ev.get("claim_key") or ev["context"]["group_key"],
        ev["user_id"], ev["text"],
        mentioned_bot=mentioned_bot,
        has_attachments=bool(ev["context"].get("attachments")))


def note_prompt(cfg, ev, result):
    _prompt.store_for(cfg, HERE).note_result(
        ev.get("claim_key") or ev["context"]["group_key"],
        ev["user_id"], result)


def _privileged(cfg, user_id):
    """私聊特权：主人(owner_ids，空退 admin)+管理员+信任，
    用 context_contract.owner_flags 统一判定。"""
    flags = _contract.owner_flags(cfg, user_id)
    return flags["is_owner"] or flags["is_admin"] or flags["is_trusted"]


def _register_unapproved(cfg, chat, trigger):
    """未批准群登记+pending（带群名）；dead 群/@别人不记。"""
    chat_id = chat.get("id")
    if CHAT_STATE is not None:
        chat_id = CHAT_STATE.resolve(chat_id)
        if CHAT_STATE.is_dead(chat_id):
            return
    try:
        PendingGroups(cfg).record(chat_id, trigger,
                                  name=chat.get("title") or "")
    except Exception as e:
        print("pending 记录失败：", e, file=sys.stderr)
    _contract.register_unapproved(cfg, HERE, "tg", "telegram", chat_id,
                                  chat.get("title") or "")


def handle_message(cfg, log, msg):
    if is_service_message(msg):
        return None  # 路由最前面过滤，连 pending 都不记
    ev = parse_message(cfg, msg)
    if ev is None:
        chat = (msg or {}).get("chat") or {}
        if chat.get("type") in ("group", "supergroup") and chat.get("id"):
            raw = (msg.get("text") or msg.get("caption") or "").strip()
            # @别的机器人不记 pending（不是喊我们的）
            if strip_bot_suffix(raw, cfg.get("bot_username", "")) is not None:
                trigger = "command" if raw[:1] in ("/", "#") else "message"
                _register_unapproved(cfg, chat, trigger)
        return None
    if not ev["text"] and not ev["context"].get("attachments"):
        return None
    _bu = str(cfg.get("bot_username") or "").lstrip("@")
    pr = prompt_step(cfg, ev, mentioned_bot=bool(
        _bu and f"@{_bu}" in ev["text"]))
    # 私聊门卫：主人+信任自由对话，普通人只走秒回指令防刷
    if not ev["is_group"] and not _privileged(cfg, ev["user_id"]) \
            and pr["action"] != "answer" \
            and not should_forward(ev["text"], cfg):
        return None
    store = _seen.store_for(cfg, HERE)
    if store.check_and_mark("telegram", "message", ev["chat_id"],
                            ev["message_id"]):
        return None  # 重放去重
    try:
        return _handle_message_inner(cfg, log, ev, pr)
    except Exception:
        store.unmark("telegram", "message", ev["chat_id"],
                     ev["message_id"])
        raise


def _handle_message_inner(cfg, log, ev, pr):
    if pr["action"] == "cancel":
        return send_text(cfg, log, ev["chat_id"], "好，取消了。",
                         inbound_id=ev["message_id"],
                         thread_id=ev.get("message_thread_id"))
    if pr["action"] == "answer":
        ev = dict(ev, text=pr["text"])
    switches = load_switches(cfg)
    action, reply = bilibili_action(ev["text"], ev["chat_id"], cfg, switches,
                                    ev["user_id"])
    if action in ("switch_on", "switch_off"):
        save_switches(cfg, switches)
    if reply:
        return send_text(cfg, log, ev["chat_id"], reply,
                         inbound_id=ev["message_id"],
                         thread_id=ev.get("message_thread_id"))
    if action in ("parse", "auto"):
        try:
            r = call_core(cfg, ev["text"], ev["name"], ev["user_id"],
                          ev["chat_id"], ev["context"])
        except Exception as e:
            r = {"ok": False, "error": str(e)}
        note_prompt(cfg, ev, r)
        if not r.get("text"):
            r = {"text": "B站链接解析失败了：这边还没接上解析功能，"
                         "链接先存着，接上后就能看了。"}
        return _reply_result(cfg, log, ev, r)
    if pr["action"] != "answer" and not should_forward(ev["text"], cfg):
        return None
    _sk = slow_task_kind(ev["text"])
    if is_async_command(ev["text"]) or _sk:
        try:
            send_text(cfg, log, ev["chat_id"], wait_hint_text(True, _sk),
                      priority=True, inbound_id=ev["message_id"],
                      chunk=-1, thread_id=ev.get("message_thread_id"))
        except Exception as e:
            print("等待提示发送失败（继续做）：", e, file=sys.stderr)
    try:
        r = call_core(cfg, ev["text"], ev["name"], ev["user_id"],
                      ev["chat_id"], ev["context"])
    except Exception as e:
        r = {"ok": False, "text": f"这条没处理成功：{e}"}
    note_prompt(cfg, ev, r)
    return _reply_result(cfg, log, ev, r)


def handle_callback(cfg, log, cq):
    """按钮回调：data 当指令文本。群 callback 走 resolve/dead/批准
    检查；私聊普通人只认 data 前缀白名单（秒回指令），特权不限。"""
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return None
    if CHAT_STATE is not None:
        chat_id = CHAT_STATE.resolve(chat_id)
        if CHAT_STATE.is_dead(chat_id):
            return None
    _is_group = chat.get("type") in ("group", "supergroup")
    if _is_group:
        wl = _contract.approved_keys(cfg, HERE, "tg", "telegram",
                                     cfg.get("chat_whitelist", []))
        if CHAT_STATE is not None:
            wl = {str(CHAT_STATE.resolve(c)) for c in wl}
        if str(chat_id) not in wl:
            _register_unapproved(cfg, dict(chat, id=chat_id), "callback")
            return None
    sender = cq.get("from") or {}
    text = (cq.get("data") or "").strip()
    if not text:
        return None
    if not _is_group and not _privileged(cfg, sender.get("id")):
        prefixes = cfg.get("callback_data_prefixes") or ["/", "#"]
        if not any(text.startswith(p) for p in prefixes) \
                and command_head(text) not in cfg.get("keywords", []):
            return None  # 私聊普通人 callback 门卫
    store = _seen.store_for(cfg, HERE)
    if store.check_and_mark("telegram", "callback_query", chat_id,
                            cq.get("id")):
        return None
    try:
        api(cfg, "answerCallbackQuery", {"callback_query_id": cq.get("id")})
    except Exception:
        pass
    quoted = extract_quoted(msg)
    # 回调本身没 thread 字段，从按钮所在消息取（见 TOPICS.md 第 4 节）
    thread_id = msg.get("message_thread_id")
    context = _contract.build_context(
        cfg, adapter="telegram", platform="tg",
        user_id=sender.get("id"),
        name=sender.get("first_name") or "群友",
        group_key=chat_id if _is_group else f"c2c:{sender.get('id')}",
        is_group=_is_group, message_id=msg.get("message_id"),
        quoted=quoted, quoted_text=(quoted or {}).get("text", ""),
        has_quote=bool(quoted),
        attachments=extract_attachments(msg),
        extra={"chat_id": chat_id, "callback_query_id": cq.get("id"),
               "message_thread_id": thread_id,
               "claim_key": claim_key(chat_id, thread_id)
               if _is_group else f"c2c:{sender.get('id')}"})
    ev = {"chat_id": chat_id, "user_id": sender.get("id"),
          "message_thread_id": thread_id,
          "claim_key": claim_key(chat_id, thread_id)
          if _is_group else f"c2c:{sender.get('id')}",
          "name": sender.get("first_name") or "群友", "context": context,
          "message_id": msg.get("message_id"),
          "inbound_id": cq.get("id")}
    try:
        r = call_core(cfg, text, ev["name"], ev["user_id"], chat_id, context)
    except Exception as e:
        r = {"ok": False, "text": f"这条没处理成功：{e}"}
    note_prompt(cfg, ev, r)
    return _reply_result(cfg, log, ev, r)


def handle_my_chat_member(cfg, upd):
    """机器人被拉进群（my_chat_member）：未批准登记，群里安静。"""
    chat = upd.get("chat") or {}
    new = upd.get("new_chat_member") or {}
    if chat.get("type") not in ("group", "supergroup"):
        return None
    if new.get("status") not in ("member", "administrator"):
        return None
    chat_id = chat.get("id")
    if CHAT_STATE is not None:
        chat_id = CHAT_STATE.resolve(chat_id)
        if CHAT_STATE.is_dead(chat_id):
            return None
    wl = _contract.approved_keys(cfg, HERE, "tg", "telegram",
                                 cfg.get("chat_whitelist", []))
    if str(chat_id) in wl:
        return None
    _register_unapproved(cfg, dict(chat, id=chat_id), "my_chat_member")
    return None


def update_key(upd):
    """processed 去重 key：update_id 优先；fallback 带 chat_id 防
    不同群同 message_id 互杀，callback 带 cq.id。"""
    if upd.get("update_id") is not None:
        return f"u:{upd['update_id']}"
    if upd.get("callback_query"):
        cq = upd["callback_query"]
        chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id")
        return f"cq:{chat_id}:{cq.get('id')}"
    if upd.get("my_chat_member"):
        m = upd["my_chat_member"]
        return f"mcm:{(m.get('chat') or {}).get('id')}:{m.get('date')}"
    msg = upd.get("message") or {}
    return f"m:{(msg.get('chat') or {}).get('id')}:{msg.get('message_id')}"


def load_offset(cfg):
    p = cfg.get("offset_file") or "offset.json"
    p = p if os.path.isabs(p) else os.path.join(HERE, p)
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f).get("offset")
    except Exception:
        return None


def save_offset(cfg, offset):
    atomic_write_json(_state_path(cfg, "offset_file", "offset.json"),
                      {"offset": offset})


def write_health(cfg, connected, last_poll_at=None,
                 disconnected_since=None, last_error=""):
    """健康文件供看门狗巡检：心跳/连接/最后成功轮询/断联起始。
    只看进程活着不够，轮询失败时心跳照样刷新会盖住掉线。"""
    atomic_write_json(_state_path(cfg, "health_file", "health.json"), {
        "heartbeat_at": int(time.time()), "connected": bool(connected),
        "gateway_connected": bool(connected),
        "last_poll_at": last_poll_at, "last_event_at": last_poll_at,
        "disconnected_since": disconnected_since,
        "last_error": str(last_error)[:200]})


def health_payload(cfg, now=None):
    """--health：把 health.json 翻译成健康契约字段（只读不联网）。"""
    bound = bool(cfg.get("bot_token")
                 and not str(cfg["bot_token"]).startswith("YOUR_"))
    return _contract.read_health_payload(
        _state_path(cfg, "health_file", "health.json"), bound=bound,
        mode="polling", api_base="https://api.telegram.org", now=now)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--health", action="store_true",
                    help="只读健康契约 JSON（不联网）")
    ap.add_argument("--notify-owner", action="store_true",
                    help="stdin 读正文发主人私信（通知出口）")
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
            send_text(cfg, DeliveryLog(cfg.get("delivery_log")
                                       or "delivery_log.jsonl"),
                      owners[0], text)
            print(json.dumps({"status": "sent"}, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"status": "failed",
                              "error": type(e).__name__},
                             ensure_ascii=False))
        return 0
    if not cfg["bot_token"] or cfg["bot_token"].startswith("YOUR_"):
        print("先在 config.json 填 bot_token（或设环境变量 TELEGRAM_BOT_TOKEN）")
        return 1
    if not cfg.get("bot_username"):
        try:
            cfg["bot_username"] = (api(cfg, "getMe") or {}).get("username", "")
        except Exception as e:
            print("getMe 失败（@BotName 剥离退化为全剥）：", e, file=sys.stderr)
    global CHAT_STATE, RATE_LIMITER
    CHAT_STATE = ChatState(cfg)
    RATE_LIMITER = RateLimiter(cfg.get("send_min_interval_secs", 1.0))
    log = DeliveryLog(cfg.get("delivery_log") or "delivery_log.jsonl")
    processed = ProcessedUpdates(cfg)
    offset = load_offset(cfg)
    fail_count = 0
    last_poll_at = None
    disconnected_since = int(time.time())
    print("Telegram 适配器长轮询中，Ctrl-C 退出")
    while True:
        try:
            params = {"timeout": 25,
                      "allowed_updates": ["message", "callback_query",
                                          "my_chat_member"]}
            if offset:
                params["offset"] = offset
            updates = api(cfg, "getUpdates", params, timeout=40) or []
        except Exception as e:
            kind = classify_api_error(e)
            if kind == "stop":
                write_health(cfg, False, last_poll_at,
                             disconnected_since, "401 token rejected")
                print("token 被拒（401），停机查 BotFather，不要反复重试",
                      file=sys.stderr)
                return 1
            fail_count += 1
            if kind == "conflict":
                print("409 冲突：多半双实例在跑或 webhook 没删，"
                      "退避并报警排查，不要无限退避装没事",
                      file=sys.stderr)
            wait = poll_backoff_secs(
                fail_count, getattr(e, "retry_after", None))
            write_health(cfg, False, last_poll_at, disconnected_since, e)
            print(f"getUpdates 失败，{int(wait)} 秒后重试"
                  f"（连续失败 {fail_count} 次，退避防限频）：{e}",
                  file=sys.stderr)
            time.sleep(wait)
            continue
        if disconnected_since and last_poll_at and \
                time.time() - disconnected_since > 300:
            # 恢复汇报设门槛：断联超 5 分钟才报，短闪断不刷屏；
            # 汇报走 stderr/看门狗唤醒发主人私聊，不发群里刷运维信息
            print(f"Telegram 恢复连接（断联约 "
                  f"{int(time.time() - disconnected_since)} 秒）",
                  file=sys.stderr)
        fail_count = 0
        last_poll_at = int(time.time())
        disconnected_since = None
        write_health(cfg, True, last_poll_at)
        for upd in updates:
            key = update_key(upd)
            if not processed.seen(key):
                try:
                    if upd.get("callback_query"):
                        handle_callback(cfg, log, upd["callback_query"])
                    elif upd.get("my_chat_member"):
                        handle_my_chat_member(cfg, upd["my_chat_member"])
                    elif upd.get("message"):
                        handle_message(cfg, log, upd["message"])
                except Exception as e:
                    print("处理失败：", e, file=sys.stderr)
                processed.mark(key)  # 先落去重表，再推进 offset
            offset = upd["update_id"] + 1
            save_offset(cfg, offset)


# ---------------------------------------------------------------- 自测
def selftest():
    ok = []

    def check(name, cond):
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name)

    cfg = dict(DEFAULTS, bot_username="YourBot", chat_whitelist=[-1001],
               admin_ids=[42])
    check("@BotName 剥离", strip_bot_suffix("/菜单@YourBot", "YourBot") == "/菜单"
          and strip_bot_suffix("/sing@YourBot 主题", "yourbot") == "/sing 主题")
    check("@别的机器人忽略",
          strip_bot_suffix("/菜单@OtherBot", "YourBot") is None)
    check("指令识别", should_forward("/菜单", cfg)
          and should_forward("运势", cfg)
          and not should_forward("闲聊一句", cfg))
    check("异步指令名单", is_async_command("/唱歌 主题") and is_async_command("/ 唱歌 江南") and strip_bot_suffix("/ 唱歌@YourBot 江南", "YourBot") == "/唱歌 江南"
          and is_async_command("/语音回 你好")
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
    check("等待提示无回复窗口句（TG 能主动发言）",
          "回复窗口" not in wait_hint_text(True))
    msg = {"message_id": 7, "chat": {"id": -1001, "type": "supergroup"},
           "from": {"id": 9, "first_name": "阿明"}, "text": "/菜单@YourBot",
           "reply_to_message": {"message_id": 5, "text": "引用文字",
                                "photo": [{"file_id": "small", "file_size": 10},
                                          {"file_id": "big", "file_size": 99}]}}
    ev = parse_message(cfg, msg)
    check("引用消息透传（最大图 file_id）",
          ev and ev["text"] == "/菜单"
          and ev["context"]["quoted"]["photo_file_id"] == "big"
          and ev["context"]["quoted"]["text"] == "引用文字")
    check("未批准群丢弃", parse_message(
        cfg, dict(msg, chat={"id": -2002, "type": "group"})) is None)
    check("album 计划 1/5/12 张",
          plan_album(["a"]) == [("sendPhoto", ["a"])]
          and plan_album(list("abcde"))[0][0] == "sendMediaGroup"
          and [len(b) for _, b in plan_album([str(i) for i in range(12)])]
          == [10, 2])
    body, ctype = build_multipart({"chat_id": "-1001"},
                                  {"photo": ("a.png", b"\x89PNG", "image/png")})
    check("multipart 构建", b'name="chat_id"' in body
          and b'filename="a.png"' in body and b"\x89PNG" in body
          and ctype.startswith("multipart/form-data; boundary="))
    sw = {}
    check("B站默认不自动解析、显式才解析",
          bilibili_action("https://b23.tv/xxxx", -1001, cfg, sw, 9)[0] is None
          and bilibili_action("/B站解析 https://b23.tv/xxxx", -1001, cfg, sw,
                              9)[0] == "parse")
    check("B站开关权限",
          bilibili_action("/B站解析 开", -1001, cfg, sw, 9)[0] == "denied"
          and bilibili_action("/B站解析 开", -1001, cfg, sw, 42)[0]
          == "switch_on")
    check("发送异常分类",
          classify_api_error(ApiError("sendMessage",
              {"error_code": 400, "description": "bad"})) == "not_delivered"
          and classify_api_error(TimeoutError()) == "unknown")
    check("错误码分类 401/429/409/403/migrate",
          classify_api_error(ApiError("getUpdates",
              {"error_code": 401})) == "stop"
          and classify_api_error(ApiError("sendMessage",
              {"error_code": 429,
               "parameters": {"retry_after": 7}})) == "pause_chat"
          and classify_api_error(ApiError("getUpdates",
              {"error_code": 409})) == "conflict"
          and classify_api_error(ApiError("sendMessage",
              {"error_code": 403})) == "mark_dead"
          and classify_api_error(ApiError("sendMessage",
              {"error_code": 400, "parameters":
               {"migrate_to_chat_id": -100999}})) == "migrate")
    # TG 长图降分辨率: 无 Pillow 时退原图也算过 (可选依赖)
    try:
        from PIL import Image as _Im
        import tempfile as _tf
        with _tf.TemporaryDirectory() as _d:
            _long = os.path.join(_d, "menu.png")
            _Im.new("RGB", (1080, 3168), (38, 32, 84)).save(_long)
            _out = tg_photo_path(_long)
            _sq = os.path.join(_d, "sq.png")
            _Im.new("RGB", (1200, 1200)).save(_sq)
            check("TG长图压720宽/普通图不动",
                  _Im.open(_out).size == (720, 2112)
                  and tg_photo_path(_sq) == _sq)
    except ImportError:
        check("TG长图压720宽/普通图不动（无Pillow退原图）",
              tg_photo_path("menu.png") == "menu.png")
    check("getUpdates 退避 1→30 封顶、retry_after 优先",
          1 <= poll_backoff_secs(1) <= 1.2
          and poll_backoff_secs(10) <= 36
          and poll_backoff_secs(3, retry_after=42) == 42)
    # offset 顺序/去重、pending 过期、按群限速/429 隔离（隔离目录）
    import tempfile as _tf2
    with _tf2.TemporaryDirectory() as _d:
        _cfg = dict(cfg, offset_file=os.path.join(_d, "offset.json"),
                    processed_file=os.path.join(_d, "processed.json"),
                    pending_file=os.path.join(_d, "pending.json"),
                    pending_ttl_days=7,
                    dead_chats_file=os.path.join(_d, "dead.json"),
                    migrations_file=os.path.join(_d, "mig.json"),
                    health_file=os.path.join(_d, "health.json"))
        _proc = ProcessedUpdates(_cfg)
        _proc.mark("u:1")
        save_offset(_cfg, 2)
        check("offset 原子写+去重表落盘重放跳过",
              load_offset(_cfg) == 2
              and ProcessedUpdates(_cfg).seen("u:1")
              and not ProcessedUpdates(_cfg).seen("u:2"))
        _pend = PendingGroups(_cfg)
        _pend.record(-2002, "command", now=1000)
        _data = _pend.record(-3003, "message", now=1000 + 8 * 86400)
        check("pending 只记群/时间/触发、过期清理不存正文",
              "-2002" not in _data and "-3003" in _data
              and "text" not in _data["-3003"])
        _rl = RateLimiter(1.0)
        _rl.pause(-1001, 30, now=1000)
        check("429 只暂停出事群、等待提示优先跳间隔",
              _rl.wait_secs(-1001, now=1000) == 30
              and _rl.wait_secs(-1002, now=1000) == 0)
        _rl.next_at["-1002"] = 1005
        check("等待提示 priority 跳过发送间隔",
              _rl.wait_secs(-1002, priority=True, now=1000) == 0
              and _rl.wait_secs(-1002, now=1000) == 5)
        _cs = ChatState(_cfg)
        _cs.migrate(-1001, -100999)
        _cs.mark_dead(-4004)
        check("migrate 更新 id、403 标记失效落盘",
              ChatState(_cfg).resolve(-1001) == -100999
              and ChatState(_cfg).is_dead(-4004))
        write_health(_cfg, True, last_poll_at=123)
        _h = _read_json(_cfg["health_file"], {})
        check("健康文件字段齐", _h.get("connected") is True
              and _h.get("last_poll_at") == 123
              and "heartbeat_at" in _h
              and "disconnected_since" in _h)
    check("空白名单群消息无视（默认关）、私聊解析不变",
          parse_message(dict(DEFAULTS, bot_username="YourBot"), msg) is None
          and parse_message(dict(DEFAULTS, bot_username="YourBot"),
                            dict(msg, chat={"id": 9, "type": "private"},
                                 text="/菜单")) is not None)
    check("契约 ctx：platform=tg/引用文本/群类型",
          ev["context"]["platform"] == "tg"
          and ev["context"]["adapter"] == "telegram"
          and ev["context"]["has_quote"]
          and ev["context"]["quoted_text"] == "引用文字"
          and ev["context"]["group_kind"] == "acg"
          and ev["context"]["is_owner"] is False)
    import tempfile as _tf3
    with _tf3.TemporaryDirectory() as _d:
        pcfg = dict(cfg, prompt_state_file=os.path.join(_d, "p.json"))
        pev = parse_message(pcfg, dict(msg, text="/面板",
                                       reply_to_message=None))
        note_prompt(pcfg, pev, {"prompt_cmd": "面板", "text": "发UID"})
        check("追问：/面板后回UID命中",
              prompt_step(pcfg, dict(pev, text="100000001"))["text"]
              == "/面板 100000001")
        note_prompt(pcfg, pev, {"prompt_cmd": "面板"})
        check("追问后@走AI不被吞",
              prompt_step(pcfg, dict(pev, text="@YourBot 看看"),
                          mentioned_bot=True)["action"] == "ai")
    # 批次6-9
    check("privileged补owner_ids",
          _privileged(dict(DEFAULTS, owner_ids=[7]), 7)
          and not _privileged(dict(DEFAULTS, owner_ids=[7]), 8))
    check("update_key fallback带chat/callback带cq.id",
          update_key({"message": {"chat": {"id": -1},
                                  "message_id": 5}}) == "m:-1:5"
          and update_key({"callback_query": {"id": "cq1", "message":
                          {"chat": {"id": -1}}}}) == "cq:-1:cq1")
    import tempfile as _tf4
    with _tf4.TemporaryDirectory() as _d:
        _cfg = dict(cfg, seen_file=os.path.join(_d, "seen.json"),
                    pending_file=os.path.join(_d, "pending.json"),
                    group_approvals_file=os.path.join(_d, "appr.json"),
                    owner_notify_file=os.path.join(_d, "notify.json"),
                    health_file=os.path.join(_d, "health.json"),
                    prompt_state_file=os.path.join(_d, "p.json"),
                    bot_token="test" + "-token")
        write_health(_cfg, True, last_poll_at=int(time.time()))
        _h = health_payload(_cfg)
        check("--health翻译契约字段",
              set(_contract.HEALTH_FIELDS) <= set(_h) and _h["bound"]
              and _h["gateway_connected"] and _h["mode"] == "polling"
              and _h["daemon_heartbeat_age_secs"] == 0)
        _calls = []
        _orig_core = call_core
        globals()["call_core"] = lambda *a, **k: \
            _calls.append(a) or {"ok": True, "text": "好"}
        _orig_api = api
        globals()["api"] = lambda *a, **k: {}
        _orig_send = send_text
        globals()["send_text"] = lambda *a, **k: {"message_id": 1}
        try:
            _pm = {"message_id": 11, "chat": {"id": 9, "type": "private"},
                   "from": {"id": 9, "first_name": "阿明"},
                   "text": "闲聊一句"}
            _n0 = len(_calls)
            handle_message(_cfg, None, _pm)
            handle_message(_cfg, None, dict(_pm, message_id=12,
                                            text="/菜单"))
            check("私聊普通人非指令丢弃、指令放行",
                  len(_calls) == _n0 + 1)
            _cq = {"id": "cq9", "from": {"id": 9, "first_name": "阿明"},
                   "data": "evil:payload",
                   "message": {"message_id": 3,
                               "chat": {"id": 9, "type": "private"}}}
            _n0 = len(_calls)
            handle_callback(_cfg, None, _cq)
            handle_callback(_cfg, None, dict(_cq, id="cq10",
                                             data="/菜单"))
            handle_callback(_cfg, None, dict(_cq, id="cq10",
                                             data="/菜单"))
            check("callback私聊门卫+前缀白名单+重放去重",
                  len(_calls) == _n0 + 1)
            handle_message(_cfg, None,
                           {"message_id": 21,
                            "chat": {"id": -777, "type": "supergroup",
                                     "title": "新群"},
                            "from": {"id": 9}, "text": "/菜单"})
            handle_message(_cfg, None,
                           {"message_id": 22,
                            "chat": {"id": -888, "type": "supergroup",
                                     "title": "别人群"},
                            "from": {"id": 9},
                            "text": "/菜单@OtherBot"})
            handle_my_chat_member(_cfg, {
                "chat": {"id": -999, "type": "group", "title": "拉入群"},
                "new_chat_member": {"status": "member"}})
            _pend = _read_json(_cfg["pending_file"], {})
            _store = _contract.read_json_state(
                _cfg["group_approvals_file"], {})
            check("未批准登记带群名、@别人不记、my_chat_member登记",
                  _pend["-777"]["name"] == "新群"
                  and "-888" not in _pend
                  and {e["key"] for e in _store["pending"]}
                  == {"-777", "-999"})
        finally:
            globals()["call_core"] = _orig_core
            globals()["api"] = _orig_api
            globals()["send_text"] = _orig_send
    # 话题区（TOPICS.md，暮色小狼经验）：General=None 不填 1、
    # 子话题透传、服务消息九字段过滤、claim 按 chat+thread 隔离
    _tev = parse_message(cfg, dict(msg, message_thread_id=77,
                                   reply_to_message=None))
    _gev = parse_message(cfg, dict(msg, reply_to_message=None))
    check("话题区入站原样存 thread/General 为 None",
          _tev["message_thread_id"] == 77
          and _gev["message_thread_id"] is None
          and _tev["context"]["message_thread_id"] == 77
          and _gev["context"]["message_thread_id"] is None)
    check("话题区 claim_key 按 chat+thread 隔离",
          _tev["claim_key"] == "-1001:77"
          and _gev["claim_key"] == "-1001"
          and _tev["context"]["claim_key"] == "-1001:77"
          and claim_key(-1001, None) == "-1001")
    check("服务消息九字段过滤不入队",
          all(is_service_message({k: {}})
              for k in SERVICE_MESSAGE_FIELDS)
          and len(SERVICE_MESSAGE_FIELDS) == 9
          and parse_message(cfg, dict(msg, forum_topic_created={}))
          is None
          and handle_message(cfg, None,
                             dict(msg, pinned_message={})) is None)
    _sent = []
    _orig_api2 = api
    globals()["api"] = lambda c, m, params=None, **k: \
        _sent.append((m, params)) or {"message_id": 1}
    try:
        send_text(cfg, None, -1001, "子话题回复", thread_id=77)
        send_text(cfg, None, -1001, "主区回复")
    finally:
        globals()["api"] = _orig_api2
    check("出站 thread 非空透传/General 省略不填 1",
          _sent[0][1].get("message_thread_id") == 77
          and "message_thread_id" not in _sent[1][1])
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
