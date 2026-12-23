#!/usr/bin/env python3
"""cookie 网页版档对话 provider：通用框架 + 一站示例适配器规格。

不限于某一家：每站一个适配器（豆包 / 元宝 / Kimi / DeepSeek 网页 /
千问等按需加），使用者自己填 cookie 存本地私有配置，统一
messages 进、回复出。没有 function calling，靠 prompts/ 的催眠词
（身份标签协议 + [[action:...]] 动作标记）模拟指令解析，
本地 action_parse.py 解析校验兜底。

红线（写死在框架里，不要绕）：
- 默认关。配置里 enabled 不打开，任何调用直接报错。
- 实验性质：网页版接口随时会变，cookie 会过期，账号有被风控/
  封号风险；用可牺牲的小号、低频使用，别拿主力号试。
- 限频防刷：两次调用至少间隔 min_interval_seconds（默认 8 秒）。
- 遇验证码/风控/登录失效：立刻停下如实报错（kind=risk/expired），
  不绕过、不换号硬冲、不自动重试。
- cookie 只存本地私有配置（见 docs/private-overlay.md），不进仓、
  不进日志、不回显。

上下文本地拼接：身份标签（base.format_tagged_message）+ 历史窗口；
会话可复用（同一群复用同一网页会话 id），历史太长时本地摘要重置：
把旧历史压成一段本地摘录、开新会话，避免上下文无限膨胀。

本文件只给框架骨架与一站示例适配器的规格/请求组装骨架，
示例站未真机验证（端点、字段名都是占位符），不要拿它直接登录任何站；
真接哪站，由使用者按该站当前网页请求自己填并验证。

离线自测（假 transport，不联网、不登录）：
  python3 providers/cookie_web.py --selftest
"""
import json
import sys
import time
import urllib.parse
import urllib.request
import uuid

try:
    from .base import ChatProvider, ProviderError, RateLimiter
except ImportError:
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from base import ChatProvider, ProviderError, RateLimiter

# 响应里出现这些词，大概率是验证码/风控/登录墙：停下报错，不绕过。
RISK_MARKERS = ("验证码", "captcha", "人机验证", "安全验证",
                "访问过于频繁", "操作太频繁", "账号异常", "风险")
EXPIRED_MARKERS = ("请先登录", "登录已过期", "未登录", "login required")


def check_response_text(text):
    """扫一遍响应文本，命中风控/过期标记就抛对应 kind 的错误。"""
    low = (text or "").lower()
    for m in RISK_MARKERS:
        if m.lower() in low:
            raise ProviderError(
                f"网页版返回疑似风控/验证码（命中「{m}」），已停下。"
                "请人工打开网页确认账号状态，不要自动重试或绕过。",
                kind="risk")
    for m in EXPIRED_MARKERS:
        if m.lower() in low:
            raise ProviderError(
                f"网页版 cookie 可能已过期（命中「{m}」），"
                "请人工重新登录后更新本地私有配置里的 cookie。",
                kind="expired")


class SessionStore:
    """会话复用 + 本地摘要重置。

    同一群复用同一会话（省得每条都重喂全部上下文）；
    本地记的历史超过 max_chars 时，把旧历史压成本地摘录摘要、
    清空会话 id 下次开新会话，摘要作为一条 system 备注带上。
    摘要是本地摘录（每条截断拼接），不是模型生成的，不要冒充模型记忆。
    """

    def __init__(self, max_chars=6000, keep_recent=6):
        self.max_chars = max_chars
        self.keep_recent = keep_recent
        self._sessions = {}  # group_key -> {"session_id":..., "history":[...]}

    def get(self, group_key):
        return self._sessions.setdefault(
            group_key, {"session_id": None, "history": [], "summary": ""})

    def record(self, group_key, tagged_line, session_id=None):
        s = self.get(group_key)
        if session_id:
            s["session_id"] = session_id
        s["history"].append(tagged_line)
        total = sum(len(h) for h in s["history"])
        if total > self.max_chars and len(s["history"]) > self.keep_recent:
            old, recent = s["history"][:-self.keep_recent], \
                s["history"][-self.keep_recent:]
            digest = "；".join(h[:40] for h in old)
            s["summary"] = (s["summary"] + "；" + digest)[-800:]
            s["history"] = recent
            s["session_id"] = None  # 开新会话，靠摘要+近期历史接上
            return True  # 发生了摘要重置
        return False

    def context_lines(self, group_key):
        s = self.get(group_key)
        lines = []
        if s["summary"]:
            lines.append(f"[本地摘要，旧对话摘录] {s['summary']}")
        lines.extend(s["history"])
        return lines


class CookieSiteAdapter:
    """一站一个适配器。子类只需实现 build_request / extract_reply，
    其余（开关、限频、风控扫描、会话）由框架统一处理。

    transport(method, url, headers, body_bytes) -> (status, text)
    由使用者注入（urllib / requests / 浏览器导出请求均可），
    框架本身不发网络请求，方便离线测试与替换。
    """

    site = "example"
    # 子类按该站当前网页请求填写；以下均为占位符，未真机验证。
    endpoint = "https://YOUR_SITE.example/YOUR_CHAT_ENDPOINT"

    def __init__(self, cookie="", enabled=False, min_interval_seconds=8,
                 transport=None):
        self.cookie = cookie or ""
        self.enabled = bool(enabled)
        self.transport = transport
        self._limiter = RateLimiter(min_interval_seconds)
        self.sessions = SessionStore()

    def build_request(self, prompt_text, session_id=None):
        """组装请求，返回 (method, url, headers, body_bytes)。子类覆写。"""
        raise NotImplementedError

    def extract_reply(self, status, text):
        """从响应里抽回复文本，返回 (reply, session_id_or_None)。子类覆写。"""
        raise NotImplementedError

    def chat_text(self, prompt_text, group_key="default"):
        """喂一整段拼好的提示词文本（系统催眠词+标签历史+当前消息），
        返回回复文本。messages 形式的入口见 CookieChatProvider。"""
        if not self.enabled:
            raise ProviderError(
                f"cookie 网页版 provider（{self.site}）默认关：确认风险后"
                "在本地私有配置里把 enabled 打开再用。实验性质，"
                "cookie 会过期、账号有风控风险，建议小号低频。",
                kind="not_configured")
        if not self.cookie or self.cookie.startswith("YOUR_"):
            raise ProviderError(
                f"cookie 网页版 provider（{self.site}）还没填 cookie："
                "人工登录网页版后，把 cookie 填进本地私有配置，不要进仓。",
                kind="not_configured")
        if self.transport is None:
            raise ProviderError(
                f"cookie 网页版 provider（{self.site}）还没接 transport："
                "按该站当前网页请求实现发送层并注入，框架不自带登录。",
                kind="not_configured")
        self._limiter.wait()
        session_id = self.sessions.get(group_key)["session_id"]
        method, url, headers, body = self.build_request(prompt_text, session_id)
        headers = dict(headers)
        headers.setdefault("Cookie", self.cookie)
        status, text = self.transport(method, url, headers, body)
        check_response_text(text)
        if status >= 400:
            kind = "rate_limited" if status == 429 else \
                "expired" if status in (401, 403) else "upstream"
            raise ProviderError(
                f"网页版（{self.site}）返回 HTTP {status}，已停下不重试。",
                kind=kind)
        reply, new_session = self.extract_reply(status, text)
        self.sessions.record(group_key, prompt_text[-200:],
                             session_id=new_session or session_id)
        return reply.strip()


class ExampleSiteAdapter(CookieSiteAdapter):
    """示例站适配器规格（未真机验证）。

    展示一站适配器要填什么：端点、请求体字段、回复抽取路径。
    字段名全是占位符；真接豆包/元宝/Kimi/DeepSeek 网页/千问等任何一站时，
    照该站当前网页版请求改这三处，并自己验证后再打开 enabled。
    生图站同理：参考图上传字段、任务轮询见 media.py 的抓取闭环骨架。
    """

    site = "example"
    endpoint = "https://YOUR_SITE.example/YOUR_CHAT_ENDPOINT"

    def build_request(self, prompt_text, session_id=None):
        payload = {
            "YOUR_PROMPT_FIELD": prompt_text,
            "YOUR_SESSION_FIELD": session_id or "",
            "YOUR_STREAM_FIELD": False,
        }
        return ("POST", self.endpoint,
                {"Content-Type": "application/json"},
                json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def extract_reply(self, status, text):
        try:
            data = json.loads(text)
            return (data["YOUR_REPLY_FIELD"],
                    data.get("YOUR_SESSION_FIELD"))
        except (ValueError, KeyError, TypeError):
            raise ProviderError(
                "示例站响应抽不到回复字段：端点/字段名还是占位符，"
                "按目标站当前网页请求改 ExampleSiteAdapter 后再验证。",
                kind="bad_response")



class DoubaoAdapter(CookieSiteAdapter):
    """豆包网页版主聊天适配器（实验，默认关，未永久启用）。

    按主聊天形状：POST https://www.doubao.com/chat/completion
    （不是旧 /samantha/chat/completion），query 带 aid/device 等
    设备参数，body 为 client_meta + messages[].content_block[]
    （block_type=10000，content.text_block.text）+ option，响应 SSE。
    cookie 由使用者填本地私有配置（至少 sessionid，建议完整 cookie 链），
    本类不提取、不回显、不落日志。device_id/web_id/msToken/a_bogus
    等设备/签名参数无法纯本地可靠生成：如站点要求，只能由使用者在
    私有配置 extra_query 里临时填当前值；bot_id 同理填私有配置。
    命中风控/限流立刻停，不绕过、不重试。临时测试：enabled 临时
    打开、低频发一条，试完关掉并删私有配置。未联网真 cookie 验证。
    """
    site = "doubao"
    endpoint = "https://www.doubao.com/chat/completion"

    def __init__(self, *a, extra_query=None, bot_id="", **kw):
        super().__init__(*a, **kw)
        self.extra_query = dict(extra_query or {})
        self.bot_id = bot_id or ""

    def build_request(self, prompt_text, session_id=None):
        q = {"aid": "497858", "device_platform": "web",
             "language": "zh", "pc_version": "3.13.0",
             "real_aid": "497858", "samantha_web": "1",
             "version_code": "20800", "use-olympus-account": "1"}
        q.update({k: str(v) for k, v in self.extra_query.items()
                  if v not in (None, "")})
        url = self.endpoint + "?" + urllib.parse.urlencode(q)
        local_id = "local_" + str(int(time.time() * 1000))
        payload = {
            "client_meta": {
                "local_conversation_id": local_id,
                "conversation_id": session_id or "",
                "bot_id": self.bot_id,
                "last_section_id": "",
                "last_message_index": None,
            },
            "messages": [{
                "local_message_id": local_id,
                "content_block": [{
                    "block_type": 10000,
                    "content": {
                        "text_block": {"text": prompt_text},
                        "pc_event_block": "",
                    },
                    "block_id": str(uuid.uuid4()),
                }],
                "message_status": 0,
            }],
            "option": {
                "send_message_scene": "",
                "create_time_ms": int(time.time() * 1000),
                "collect_id": "",
                "is_audio": False,
                "answer_with_suggest": False,
                "tts_switch": False,
                "need_deep_think": 0,
                "click_clear_context": False,
                "from_suggest": False,
                "is_regen": False,
                "is_replace": False,
                "disable_sse_cache": False,
                "select_text_action": "",
                "is_select_text": False,
                "resend_for_regen": False,
                "scene_type": 0,
                "unique_key": str(uuid.uuid4()),
                "start_seq": 0,
                "need_create_conversation": not bool(session_id),
                "conversation_init_option": {
                    "need_ack_conversation": True},
                "regen_query_id": [],
                "edit_query_id": [],
                "regen_instruction": "",
            },
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Origin": "https://www.doubao.com",
            "Referer": "https://www.doubao.com/chat/",
            "Agw-Js-Conv": "str",
        }
        return ("POST", url, headers,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    @staticmethod
    def _texts(obj, out, key=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                DoubaoAdapter._texts(v, out, k)
        elif isinstance(obj, list):
            for v in obj:
                DoubaoAdapter._texts(v, out, key)
        elif isinstance(obj, str) and key in (
                "delta", "text_delta", "content_delta"):
            out.append(obj)

    def extract_reply(self, status, text):
        deltas, snapshots, session_id = [], [], None

        def walk(o):
            nonlocal session_id
            if isinstance(o, dict):
                for k in ("conversation_id", "thread_id"):
                    if o.get(k) and str(o[k]) not in ("0", ""):
                        session_id = str(o[k])
                tb = o.get("text_block")
                if isinstance(tb, dict) and isinstance(tb.get("text"), str):
                    snapshots.append(tb["text"])
                # event_data 有时是 JSON 字符串，展开再走
                ed = o.get("event_data")
                if isinstance(ed, str) and ed.strip().startswith("{"):
                    try:
                        walk(json.loads(ed))
                    except ValueError:
                        pass
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)

        for line in (text or "").splitlines():
            line = line.strip()
            if line.startswith("data:"):
                line = line[5:].strip()
            if not line or line == "[DONE]" or line.startswith("event:"):
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue
            self._texts(data, deltas)
            walk(data)
        reply = "".join(deltas).strip()
        if not reply and snapshots:
            reply = max(snapshots, key=len).strip()
        if not reply:
            raise ProviderError(
                "豆包响应抽不到回复：可能签名参数缺失/接口已变/被限流，"
                "已停下不重试；人工打开网页确认后再决定是否更新适配器。",
                kind="bad_response")
        return reply, session_id


def urllib_transport(timeout=60):
    """标准库 transport 工厂。cookie 只进请求头，不进日志/异常。"""
    def send(method, url, headers, body):
        req = urllib.request.Request(url, data=body, method=method,
                                     headers=dict(headers))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
    return send


def make_doubao_adapter(cfg):
    """从本地私有配置 dict 建豆包适配器。默认关；临时测试才 enabled。"""
    cfg = cfg or {}
    return DoubaoAdapter(
        cookie=cfg.get("cookie", ""), enabled=bool(cfg.get("enabled")),
        min_interval_seconds=cfg.get("min_interval_seconds", 8),
        transport=urllib_transport(cfg.get("timeout_seconds", 60)),
        extra_query=cfg.get("extra_query") or {},
        bot_id=cfg.get("bot_id", ""))

class YuanbaoAdapter(CookieSiteAdapter):
    """腾讯元宝网页版适配器（实验，默认关，未真 cookie 验证）。

    公开逆向形状：先 POST /api/user/agent/conversation/create
    {agentId} 建会话，再 POST /api/chat/{conversation_id}，body 含
    model/prompt/displayPrompt/agentId/chatModelId/version=v2 等，
    响应 SSE：type=text 的 msg 拼接，type=think 不进正文。
    cookie 由使用者填本地私有配置（hy_source=web; hy_user=...;
    hy_token=...），本类不提取、不回显、不落日志。元宝新版对
    /chat/ 与 conversation/create 强制 QIMEI 签名（X-Uskey /
    X-Bus-Params-Md5 / X-Timestamp 等）：签名无法纯本地可靠生成，
    只能由使用者在私有配置 extra_headers 里临时填当前值；缺签名
    被拒时如实停下，不绕过、不重试。agent_id 默认公开常用值，
    可在私有配置覆盖。临时测试后关 enabled 并删私有配置。
    """
    site = "yuanbao"
    endpoint = "https://yuanbao.tencent.com/api/chat"
    create_endpoint = ("https://yuanbao.tencent.com"
                       "/api/user/agent/conversation/create")
    MODEL_MAP = {"hunyuan": "hunyuan", "deepseek-v3": "deep_seek_v3",
                 "deepseek-r1": "deep_seek", "deep_seek_v3": "deep_seek_v3",
                 "deep_seek": "deep_seek"}

    def __init__(self, *a, agent_id="naQivTmsDa", model="deepseek-v3",
                 extra_headers=None, **kw):
        super().__init__(*a, **kw)
        self.agent_id = agent_id or "naQivTmsDa"
        self.model = model or "deepseek-v3"
        self.extra_headers = {str(k): str(v) for k, v in
                              (extra_headers or {}).items()
                              if v not in (None, "")}

    def _headers(self):
        h = {"Content-Type": "application/json",
             "Accept": "text/event-stream",
             "Origin": "https://yuanbao.tencent.com",
             "Referer": f"https://yuanbao.tencent.com/chat/{self.agent_id}",
             "X-Agentid": self.agent_id}
        h.update(self.extra_headers)
        return h

    def build_create_request(self):
        return ("POST", self.create_endpoint, self._headers(),
                json.dumps({"agentId": self.agent_id},
                           ensure_ascii=False).encode("utf-8"))

    def build_request(self, prompt_text, session_id=None):
        if not session_id:
            raise ProviderError(
                "元宝还没建会话：先走 conversation/create 拿会话 id。",
                kind="not_configured")
        payload = {
            "model": "gpt_175B_0404",
            "prompt": prompt_text,
            "plugin": "Adaptive",
            "displayPrompt": prompt_text,
            "displayPromptType": 1,
            "options": {"imageIntention": {"needIntentionModel": True,
                                           "backendUpdateFlag": 2,
                                           "intentionModel": True}},
            "multimedia": [],
            "agentId": self.agent_id,
            "supportHint": 1,
            "version": "v2",
            "chatModelId": self.MODEL_MAP.get(
                str(self.model).lower(), str(self.model)),
        }
        return ("POST", f"{self.endpoint}/{session_id}", self._headers(),
                json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    @staticmethod
    def _find_id(obj):
        if isinstance(obj, dict):
            for k in ("id", "conversationId", "conversation_id"):
                if obj.get(k):
                    return str(obj[k])
            for v in obj.values():
                r = YuanbaoAdapter._find_id(v)
                if r:
                    return r
        elif isinstance(obj, list):
            for v in obj:
                r = YuanbaoAdapter._find_id(v)
                if r:
                    return r
        return None

    def extract_reply(self, status, text):
        parts, session_id = [], None
        for line in (text or "").splitlines():
            line = line.strip()
            if line.startswith("data:"):
                line = line[5:].strip()
            if not line or line == "[DONE]" or line.startswith("event:"):
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict):
                session_id = session_id or self._find_id(
                    {k: data[k] for k in ("conversationId",
                     "conversation_id") if k in data})
                if data.get("type") == "text" and isinstance(
                        data.get("msg"), str):
                    parts.append(data["msg"])
                elif data.get("type") not in ("think",) and isinstance(
                        data.get("msg"), str) and "type" not in data:
                    parts.append(data["msg"])
        reply = "".join(parts).strip()
        if not reply:
            raise ProviderError(
                "元宝响应抽不到回复：可能 QIMEI 签名缺失/接口已变/"
                "被限流，已停下不重试；人工打开网页确认后再决定"
                "是否更新适配器。", kind="bad_response")
        return reply, session_id

    def chat_text(self, prompt_text, group_key="default"):
        # 无会话时先建会话（同一套开关/cookie/transport 校验复用父类
        # 前置检查：先用假校验触发 not_configured，再真发 create）。
        if not self.enabled or not self.cookie or \
                self.cookie.startswith("YOUR_") or self.transport is None:
            return super().chat_text(prompt_text, group_key=group_key)
        if not self.sessions.get(group_key)["session_id"]:
            self._limiter.wait()
            method, url, headers, body = self.build_create_request()
            headers = dict(headers); headers.setdefault("Cookie", self.cookie)
            status, text = self.transport(method, url, headers, body)
            check_response_text(text)
            if status >= 400:
                kind = "rate_limited" if status == 429 else \
                    "expired" if status in (401, 403) else "upstream"
                raise ProviderError(
                    f"元宝建会话返回 HTTP {status}，已停下不重试"
                    "（新版可能缺 QIMEI 签名头）。", kind=kind)
            try:
                sid = self._find_id(json.loads(text))
            except ValueError:
                sid = None
            if not sid:
                raise ProviderError(
                    "元宝建会话抽不到会话 id：接口可能已变，已停下。",
                    kind="bad_response")
            self.sessions.get(group_key)["session_id"] = sid
        return super().chat_text(prompt_text, group_key=group_key)


def make_yuanbao_adapter(cfg):
    """从本地私有配置 dict 建元宝适配器。默认关；临时测试才 enabled。"""
    cfg = cfg or {}
    return YuanbaoAdapter(
        cookie=cfg.get("cookie", ""), enabled=cfg.get("enabled", False),
        min_interval_seconds=cfg.get("min_interval_seconds", 8),
        transport=urllib_transport(cfg.get("timeout_seconds", 60)),
        agent_id=cfg.get("agent_id", "naQivTmsDa"),
        model=cfg.get("model", "deepseek-v3"),
        extra_headers=cfg.get("extra_headers") or {})

# 已知可按需加的站（都未在本仓真机验证，逐站填适配器后自行验证）：
KNOWN_SITES_TODO = ("Kimi", "DeepSeek 网页", "千问")  # 豆包/元宝已加适配器（实验/默认关）


class CookieChatProvider(ChatProvider):
    """把 CookieSiteAdapter 包成统一 ChatProvider：messages 进、回复出。

    网页版通常只有一个输入框，所以本地把 system + 历史 + 当前消息
    拼成一整段文本喂进去（催眠词在最前面，见 prompts/）。
    """

    name = "cookie_web"

    def __init__(self, adapter, group_key="default"):
        self.adapter = adapter
        self.group_key = group_key

    @staticmethod
    def flatten_messages(messages):
        parts = []
        for m in messages:
            if m["role"] == "system":
                parts.append(m["content"])
            elif m["role"] == "assistant":
                parts.append(f"[你刚才说] {m['content']}")
            else:
                parts.append(m["content"])
        return "\n\n".join(parts)

    def chat(self, messages, **kw):
        group_key = kw.get("group_key", self.group_key)
        return self.adapter.chat_text(
            self.flatten_messages(messages), group_key=group_key)


def _selftest():
    # 默认关 / 没填 cookie：如实报错，不发请求
    a = ExampleSiteAdapter()
    try:
        a.chat_text("hi")
        raise AssertionError("默认关应报错")
    except ProviderError as e:
        assert e.kind == "not_configured"
    a = ExampleSiteAdapter(enabled=True)
    try:
        a.chat_text("hi")
        raise AssertionError("没填 cookie 应报错")
    except ProviderError as e:
        assert "cookie" in str(e)

    # 假 transport 全链路：组装、带 cookie 头、抽回复、会话复用
    seen = []
    def fake_transport(method, url, headers, body):
        seen.append((method, url, headers.get("Cookie"),
                     json.loads(body.decode("utf-8"))))
        return 200, json.dumps({"YOUR_REPLY_FIELD": "好呀～",
                                "YOUR_SESSION_FIELD": "sess-1"})
    test_ck = "test-" + "cookie-value"
    a = ExampleSiteAdapter(cookie=test_ck, enabled=True,
                           min_interval_seconds=0, transport=fake_transport)
    p = CookieChatProvider(a)
    out = p.chat([{"role": "system", "content": "催眠词"},
                  {"role": "user", "content": "[小明|id后4:1234|群友] 在吗"}],
                 group_key="示例群")
    assert out == "好呀～"
    assert seen[0][2] == test_ck
    assert "催眠词" in seen[0][3]["YOUR_PROMPT_FIELD"]
    assert a.sessions.get("示例群")["session_id"] == "sess-1"
    p.chat([{"role": "user", "content": "然后呢"}], group_key="示例群")
    assert seen[1][3]["YOUR_SESSION_FIELD"] == "sess-1", "应复用会话"

    # 风控/过期命中：停下报错，kind 正确
    for text, kind in (("请完成验证码验证", "risk"),
                       ("登录已过期，请先登录", "expired")):
        a2 = ExampleSiteAdapter(
            cookie="x", enabled=True, min_interval_seconds=0,
            transport=lambda m, u, h, b, t=text: (200, t))
        try:
            a2.chat_text("hi")
            raise AssertionError("应命中风控/过期")
        except ProviderError as e:
            assert e.kind == kind, (text, e.kind)

    # 本地摘要重置：历史超长后压摘要、清会话、保留近期
    s = SessionStore(max_chars=100, keep_recent=2)
    reset = False
    for i in range(10):
        reset = s.record("g", f"[群友] 第{i}条消息内容填充填充填充",
                         session_id="sess-x") or reset
    assert reset and s.get("g")["session_id"] is None
    lines = s.context_lines("g")
    assert lines[0].startswith("[本地摘要") and len(lines) == 3


    # 豆包适配器：默认关拦截 + 假 SSE 全链路（不联网、不碰真 cookie）
    d = DoubaoAdapter()
    try:
        d.chat_text("hi"); raise AssertionError("豆包默认关应报错")
    except ProviderError as e:
        assert e.kind == "not_configured"
    # 主聊天 SSE：content_block 累计快照 + event_data JSON 字符串
    snap = lambda t: {"conversation_id": "c1", "message": {
        "content_block": [{"block_type": 10000, "content": {
            "text_block": {"text": t}}}]}}
    sse = ("event: message\ndata: " + json.dumps(snap("好")) +
           "\ndata: " + json.dumps(
               {"event_data": json.dumps(snap("好呀～"))}) +
           "\ndata: [DONE]\n")
    seen2 = []
    def fake2(m, u, h, b):
        seen2.append((m, u, h.get("Cookie"), json.loads(b.decode())))
        return 200, sse
    d = DoubaoAdapter(cookie=test_ck, enabled=True,
                      min_interval_seconds=0, transport=fake2)
    assert d.chat_text("唱一句") == "好呀～"
    assert "/chat/completion?" in seen2[0][1] and "/samantha/" not in seen2[0][1]
    assert seen2[0][3]["client_meta"]["conversation_id"] == ""
    _cb = seen2[0][3]["messages"][0]["content_block"][0]
    assert _cb["block_type"] == 10000
    assert _cb["content"]["text_block"]["text"] == "唱一句"
    assert seen2[0][3]["option"]["need_create_conversation"] is True
    assert d.sessions.get("default")["session_id"] == "c1"


    # 元宝适配器：默认关 + 假 transport 建会话→SSE 全链路（不联网）
    y = YuanbaoAdapter()
    try:
        y.chat_text("hi"); raise AssertionError("元宝默认关应报错")
    except ProviderError as e:
        assert e.kind == "not_configured"
    seen3 = []
    def fake3(m, u, h, b):
        seen3.append((m, u, h.get("Cookie"), h.get("X-Agentid"),
                      json.loads(b.decode())))
        if u.endswith("/conversation/create"):
            return 200, json.dumps({"id": "conv-1"})
        sse3 = ('data: {"type":"think","msg":"想"}\n'
                'data: {"type":"text","msg":"好"}\n'
                'data: {"type":"text","msg":"呀～"}\n'
                'data: {"stopReason":"stop"}\n')
        return 200, sse3
    y = YuanbaoAdapter(cookie=test_ck, enabled=True,
                       min_interval_seconds=0, transport=fake3)
    assert y.chat_text("唱一句") == "好呀～"
    assert seen3[0][1].endswith("/api/user/agent/conversation/create")
    assert seen3[0][4] == {"agentId": "naQivTmsDa"}
    assert seen3[1][1].endswith("/api/chat/conv-1")
    assert seen3[1][4]["prompt"] == "唱一句"
    assert seen3[1][4]["chatModelId"] == "deep_seek_v3"
    assert seen3[1][4]["version"] == "v2"
    assert y.sessions.get("default")["session_id"] == "conv-1"
    y.chat_text("然后呢")
    assert len(seen3) == 3, "应复用会话不再建"

    print("cookie_web selftest OK：默认关/没填 cookie 拦截、假 transport 全链路、"
          "会话复用、风控/过期停下、本地摘要重置（未联网、未登录任何站）")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print(__doc__)
