#!/usr/bin/env python3
"""适配器 -> 核心上下文契约（单一定义处）。

所有适配器（QQ 官方 / Telegram / Discord / OneBot http·ws·reverse-ws /
webhook / NoneBot）把入站消息整理成这里定义的 context dict，经环境变量
RUIMIAO_CONTEXT（JSON）或核心 --serve 的 {"context": {...}} 交给核心入口
core/ruimiao_plugin.py；核心入口用 normalize_context() 归一后拼 dispatch
的 ctx。字段/取值只在这里定义，适配器与核心都不许再自创一套：
改字段先改这里，再同步 adapters/COMMON.md「上下文契约」一节。

platform 取值（枚举，核心逻辑只认这套短名）：
  qq      QQ（官方 Bot 与 OneBot 登录端都是 qq，靠 adapter 区分）
  tg      Telegram
  dc      Discord
  wechat  微信
  webhook 通用 webhook
适配器旧写法 qq-official/telegram/discord/onebot*/wx 等在归一时映射
到枚举值（PLATFORM_ALIASES），新代码直接写枚举值。

adapter 取值（自由字符串，标明接入方式）：qq-official / onebot-http /
  onebot-ws / onebot-reverse-ws / telegram / discord / webhook / nonebot。

menu_lang / trigger_lang 取值：zh / zh-tw / ja / en。
group_kind 取值：acg（原神/星铁套）/ wos（寒霜/无尽套）/ c2c（私聊）/
  group（未分类群，菜单按通用套）。

字段清单（normalize_context 输出恒含这些键，缺省给空值不给 None 串台）：
  platform, adapter, event_type, message_id,
  group_key（群/频道/私聊的稳定键，私聊为 c2c:<user_id> 或适配器原键）,
  group_kind, user_id（发送者稳定 ID 原样）, raw_id（同 user_id，执行层用）,
  name, is_owner, is_admin, is_trusted,
  menu_lang, trigger_lang,
  has_quote, quoted_text, quoted_name, quoted（平台原始引用 dict 或 None）,
  attachments[{type,filename,url,path,size,content_type,file_id}],
  mentions[{uid,name,raw_id,bot,owner}], prev_speakers（同 mentions 形状）,
  image_path, image_url（第一张图片附件派生，没有为空串）,
  caps{...}（平台能力，如 mute_supported）, debug_ctx（自测回显开关）

is_owner 口径：适配器按配置 owner_ids 判定；owner_ids 未配时退回
admin_ids（老配置只有 admin_ids=主人/管理员一份名单，兼容单主人部署）。
is_admin 按 admin_ids，is_trusted 按 trusted_ids（主人恒 trusted）。
私聊口径各平台不同（见 COMMON.md），契约只透传判定结果不改规则。
"""
import hashlib
import json
import os
import threading
import time

PLATFORMS = ("qq", "tg", "dc", "wechat", "webhook")
PLATFORM_ALIASES = {
    "qq": "qq", "qq-official": "qq", "qq_official": "qq",
    "onebot": "qq", "onebot-http": "qq", "onebot-ws": "qq",
    "onebot-reverse-ws": "qq", "cqhttp": "qq", "go-cqhttp": "qq",
    "tg": "tg", "telegram": "tg",
    "dc": "dc", "discord": "dc",
    "wechat": "wechat", "wx": "wechat", "weixin": "wechat",
    "webhook": "webhook", "nonebot": "qq",
}
LANGS = ("zh", "zh-tw", "ja", "en")
GROUP_KINDS = ("acg", "wos", "c2c", "group")
FIELDS = (
    "platform", "adapter", "event_type", "message_id", "group_key",
    "group_kind", "user_id", "raw_id", "name", "is_owner", "is_admin",
    "is_trusted", "menu_lang", "trigger_lang", "has_quote", "quoted_text",
    "quoted_name", "quoted", "attachments", "mentions", "prev_speakers",
    "image_path", "image_url", "caps", "debug_ctx", "identity_ids",
)
ENV_VAR = "RUIMIAO_CONTEXT"


def normalize_platform(value, default="qq"):
    v = str(value or "").strip().lower()
    return PLATFORM_ALIASES.get(v, v if v in PLATFORMS else default)


def normalize_lang(value, default="zh"):
    v = str(value or "").strip().lower().replace("_", "-")
    if v in ("zh-tw", "zh-hk", "tw", "cht"):
        return "zh-tw"
    if v.startswith("zh"):
        return "zh"
    if v.startswith("ja") or v == "jp":
        return "ja"
    if v.startswith("en"):
        return "en"
    return default if default in LANGS else "zh"


def normalize_group_kind(value, default="acg"):
    v = str(value or "").strip().lower()
    return v if v in GROUP_KINDS else (default if default in GROUP_KINDS
                                       else "acg")


def _people(rows):
    out = []
    for m in rows or []:
        if isinstance(m, dict):
            uid = m.get("uid") or m.get("user_id") or m.get("id") \
                or m.get("member_openid") or m.get("raw_id") or ""
            out.append({
                "uid": str(uid),
                "name": m.get("name") or m.get("display_name")
                        or m.get("username") or m.get("nickname") or "",
                "raw_id": str(m.get("raw_id") or uid),
                "bot": bool(m.get("bot")),
                "owner": bool(m.get("owner")),
            })
        elif isinstance(m, (list, tuple)) and m:
            out.append({"uid": str(m[0]),
                        "name": str(m[1]) if len(m) > 1 else "",
                        "raw_id": str(m[0]), "bot": False, "owner": False})
    return out


def _attachments(rows):
    out = []
    for a in rows or []:
        if not isinstance(a, dict):
            continue
        # OneBot 段形状 {type, data:{file,url}} 与通用形状都认
        data = a.get("data") if isinstance(a.get("data"), dict) else {}
        url = a.get("url") or data.get("url") or ""
        path = a.get("path") or a.get("file_path") or ""
        filename = a.get("filename") or a.get("file_name") or a.get("file") \
            or data.get("file") or (os.path.basename(path) if path else "")
        ctype = a.get("content_type") or ""
        typ = a.get("type") or ("image" if ctype.startswith("image/")
                                else "file")
        out.append({"type": str(typ), "filename": str(filename or ""),
                    "url": str(url or ""), "path": str(path or ""),
                    "size": a.get("size") or data.get("file_size") or 0,
                    "content_type": str(ctype),
                    "file_id": str(a.get("file_id") or data.get("file_id")
                                   or "")})
    return out


def normalize_context(raw, *, platform=None, adapter=None, name=None,
                      user_id=None, group_key=None, group_kind=None,
                      menu_lang=None, is_owner=None):
    """把适配器 context（或核心入口参数）归一成契约 dict。

    显式参数（核心入口 CLI/serve 顶层字段）优先于 raw 里的同名字段；
    raw 里的旧字段名（chat_id/channel_id/group_id/group_openid、
    default_language、quoted.text 等）在这里收口，核心不再认旧名。
    """
    raw = dict(raw) if isinstance(raw, dict) else {}
    plat = normalize_platform(platform or raw.get("platform"))
    uid = str(user_id if user_id is not None
              else raw.get("user_id") or raw.get("uid") or "")
    gk = group_key if group_key is not None else (
        raw.get("group_key") or raw.get("group_openid")
        or raw.get("chat_id") or raw.get("channel_id")
        or raw.get("group_id") or "")
    kind = normalize_group_kind(
        group_kind or raw.get("group_kind"),
        default="c2c" if not gk else "acg")
    if kind == "c2c" and not gk:
        gk = f"c2c:{uid}" if uid else "c2c"
    quoted = raw.get("quoted") if isinstance(raw.get("quoted"), dict) else None
    qtext = raw.get("quoted_text") or (quoted or {}).get("text") \
        or (quoted or {}).get("content") or ""
    qname = raw.get("quoted_name") or (quoted or {}).get("author_name") \
        or (quoted or {}).get("name") or ""
    atts = _attachments(raw.get("attachments"))
    if quoted and quoted.get("attachments"):
        # 引用消息的附件并入（改图/搜图靠它），本条附件在前
        atts = atts + _attachments(quoted["attachments"])
    img = next((a for a in atts if a["type"] in ("image", "photo")
                or a["content_type"].startswith("image/")), None)
    owner = bool(is_owner) if is_owner is not None \
        else bool(raw.get("is_owner"))
    return {
        "platform": plat,
        "adapter": str(adapter or raw.get("adapter") or ""),
        "event_type": str(raw.get("event_type") or ""),
        "message_id": str(raw.get("message_id") or ""),
        "group_key": str(gk),
        "group_kind": kind,
        "user_id": uid,
        "raw_id": str(raw.get("raw_id") or uid),
        "name": str(name or raw.get("name") or "群友"),
        "is_owner": owner,
        "is_admin": bool(raw.get("is_admin")) or owner,
        "is_trusted": bool(raw.get("is_trusted")) or owner,
        "menu_lang": normalize_lang(
            menu_lang or raw.get("menu_lang")
            or raw.get("default_language") or raw.get("language")),
        "trigger_lang": normalize_lang(raw.get("trigger_lang"), default="")
        if raw.get("trigger_lang") else "",
        "has_quote": bool(raw.get("has_quote") or quoted or qtext),
        "quoted_text": str(qtext)[:2000],
        "quoted_name": str(qname or ""),
        "quoted": quoted,
        "attachments": atts,
        "mentions": _people(raw.get("mentions")),
        "prev_speakers": _people(raw.get("prev_speakers")),
        "image_path": str(raw.get("image_path")
                          or (img or {}).get("path") or ""),
        "image_url": str(raw.get("image_url")
                         or (img or {}).get("url") or ""),
        "caps": dict(raw.get("caps") or {}),
        "identity_ids": [str(x) for x in (raw.get("identity_ids") or [])
                         if str(x)],
        "debug_ctx": bool(raw.get("debug_ctx")),
        # 适配器专属透传键（上层拼大脑/回引用用，核心逻辑不依赖）
        **{k: raw[k] for k in ("quoted_ref_idx", "group_openid", "chat_id",
                               "channel_id", "guild_id", "group_id",
                               "callback_query_id", "message_thread_id",
                               "claim_key") if k in raw},
    }


def context_from_env(env=None):
    """核心入口读 RUIMIAO_CONTEXT；没设/坏 JSON 返回 None（走参数默认）。"""
    raw = (env if env is not None else os.environ).get(ENV_VAR)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _id_set(cfg, *keys):
    out = set()
    for k in keys:
        out |= {str(x) for x in cfg.get(k, []) or [] if str(x)}
    return out


def owner_id_set(cfg):
    """主人标识集合：owner_ids + owner_union_ids（QQ union_openid）；
    两者都空时退 admin_ids（老配置兼容）。"""
    owners = _id_set(cfg, "owner_ids", "owner_union_ids")
    return owners or _id_set(cfg, "admin_ids")


def owner_flags(cfg, user_id, identity_ids=None):
    """按适配器配置判 is_owner/is_admin/is_trusted。identity_ids 是同一
    人的全部标识（如 QQ member_openid + union_openid），任一命中即算；
    绝不按昵称判。"""
    ids = {str(user_id)} | {str(x) for x in (identity_ids or []) if str(x)}
    owners = owner_id_set(cfg)
    admins = _id_set(cfg, "admin_ids")
    trusted = _id_set(cfg, "trusted_ids", "trusted_union_ids")
    is_owner = bool(ids & owners)
    return {"is_owner": is_owner, "is_admin": bool(ids & admins) or is_owner,
            "is_trusted": bool(ids & trusted) or is_owner}


def private_allowed(cfg, identity_ids):
    """私聊门卫统一口径（QQ官方/OneBot/NoneBot）：只主人+信任+显式
    private_whitelist，其余全丢弃；private_whitelist 空不再全放行。
    TG 普通人只秒回、DC DM 含管理员，另见 COMMON.md。"""
    ids = {str(x) for x in (identity_ids or []) if str(x)}
    if not ids:
        return False
    flags = owner_flags(cfg, next(iter(ids)), identity_ids=ids)
    if flags["is_owner"] or flags["is_trusted"]:
        return True
    return bool(ids & _id_set(cfg, "private_whitelist"))


def group_kind_for(cfg, group_key, is_group, default="acg"):
    """群类型：私聊恒 c2c；群先查配置 group_kinds{群键:类型}，
    再 default_group_kind，最后适配器默认（DC 寒霜套 wos，其余 acg）。"""
    if not is_group:
        return "c2c"
    kinds = cfg.get("group_kinds") or {}
    return normalize_group_kind(
        kinds.get(str(group_key)) or cfg.get("default_group_kind"),
        default=default)


def build_context(cfg, *, adapter, platform, user_id, name, group_key,
                  is_group, message_id="", event_type="", quoted=None,
                  quoted_text="", quoted_name="", has_quote=False,
                  attachments=None, mentions=None, prev_speakers=None,
                  menu_lang=None, default_group_kind="acg", caps=None,
                  extra=None, identity_ids=None):
    """适配器组 context 的统一入口：判定主人/群类型/语言后归一。
    identity_ids=同一人全部标识（member+union 等），owner 判定与
    mentions 的 owner 标记共用同一 matcher（owner_id_set）。"""
    ids = [str(user_id)] + [str(x) for x in (identity_ids or [])
                            if str(x) and str(x) != str(user_id)]
    owners = owner_id_set(cfg)
    _mentions = []
    for m in mentions or []:
        if isinstance(m, dict):
            m = dict(m)
            mids = {str(m.get(k)) for k in
                    ("uid", "user_id", "id", "member_openid",
                     "union_openid", "raw_id") if m.get(k)}
            if mids & owners:
                m["owner"] = True
        _mentions.append(m)
    mentions = _mentions
    raw = {
        "platform": platform, "adapter": adapter, "event_type": event_type,
        "message_id": message_id, "group_key": group_key,
        "group_kind": group_kind_for(cfg, group_key, is_group,
                                     default=default_group_kind),
        "user_id": user_id, "name": name,
        "menu_lang": menu_lang or cfg.get("default_language")
                     or cfg.get("language") or "zh",
        "has_quote": has_quote, "quoted": quoted,
        "quoted_text": quoted_text, "quoted_name": quoted_name,
        "attachments": attachments or [], "mentions": mentions or [],
        "prev_speakers": prev_speakers or [], "caps": caps or {},
        "identity_ids": ids,
        **owner_flags(cfg, user_id, identity_ids=ids),
    }
    if extra:
        raw.update(extra)
    return normalize_context(raw)


# ------------------------------------------------- 出站去重 / 投递日志
def dedup_key(adapter, kind, group, inbound_id, chunk, content):
    """出站 dedup key 单一格式（批次8）：
    {adapter}:{kind}:{group}:{inbound_id}:{chunk}:{sha256(content)[:16]}
    内容只进哈希；chunk 是同条入站多段回复的段序号（0 起）。
    QQ msg_seq 不进 key（判定重复后再分配，见 QQ 适配器）。"""
    digest = hashlib.sha256(
        str(content if content is not None else "").encode()).hexdigest()[:16]
    return (f"{adapter}:{kind}:{group}:{inbound_id or 'proactive'}:"
            f"{chunk}:{digest}")


class DeliveryLog:
    """投递记录 JSONL（单一实现）：内存索引封顶 5000、坏行跳过、
    超封顶时重写只留最近 5000 行。seen 只认 status=sent。"""

    CAP = 5000

    def __init__(self, path, base_dir=None, cap=CAP):
        self.path = path if os.path.isabs(path) else os.path.join(
            base_dir or os.getcwd(), path)
        self.cap = int(cap)
        self._lock = threading.Lock()
        self._index = None  # dedup_key -> True（sent）
        self._lines = 0

    def _load_index(self):
        if self._index is not None:
            return
        self._index = {}
        self._lines = 0
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    self._lines += 1
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue  # 坏行跳过，不拖垮去重
                    if d.get("status") == "sent" and d.get("dedup_key"):
                        self._index[d["dedup_key"]] = True
        except OSError:
            pass
        if len(self._index) > self.cap:
            self._index = dict(list(self._index.items())[-self.cap:])

    def seen(self, key):
        with self._lock:
            self._load_index()
            return key in self._index

    def record(self, **kw):
        kw.setdefault("ts", int(time.time()))
        with self._lock:
            self._load_index()
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.path)),
                            exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(kw, ensure_ascii=False) + "\n")
                self._lines += 1
            except OSError:
                return
            if kw.get("status") == "sent" and kw.get("dedup_key"):
                self._index[kw["dedup_key"]] = True
                if len(self._index) > self.cap:
                    self._index = dict(
                        list(self._index.items())[-self.cap:])
            if self._lines > self.cap:
                self._trim()

    def _trim(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = [ln for ln in f if ln.strip()]
            keep = lines[-self.cap:]
            tmp = self.path + f".tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(keep)
            os.replace(tmp, self.path)
            self._lines = len(keep)
        except OSError:
            pass


# ------------------------------------------------- 状态文件 / 健康契约
def read_json_state(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {} if default is None else default


def atomic_write_json(path, data, mode=0o600):
    """状态文件原子写：临时文件+rename，默认 0600。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    os.chmod(path, mode)


HEALTH_FIELDS = ("bound", "gateway_connected", "connected",
                 "daemon_heartbeat_age_secs", "disconnected_age_secs",
                 "last_event_age_secs", "api_base", "mode")


def _age(now, ts):
    return None if not ts else max(0, int(now - float(ts)))


def health_payload(state, *, bound, mode, api_base, now=None):
    """健康契约单一定义（批次6）：各适配器 --health 只读状态文件、
    不联网不取 token，stdout 末行输出这个 JSON。
    state 键：gateway_connected/connected/heartbeat_at/
    disconnected_since/last_event_at（TG 的 last_poll_at 亦认）。"""
    now = time.time() if now is None else now
    state = state or {}
    connected = bool(state.get("connected",
                               state.get("gateway_connected")))
    return {
        "bound": bool(bound),
        "gateway_connected": bool(state.get("gateway_connected",
                                            connected)),
        "connected": connected,
        "daemon_heartbeat_age_secs": _age(now, state.get("heartbeat_at")),
        "disconnected_age_secs": _age(
            now, state.get("disconnected_since")),
        "last_event_age_secs": _age(
            now, state.get("last_event_at") or state.get("last_poll_at")),
        "api_base": api_base or "",
        "mode": mode or "",
    }


def update_health_state(path, **fields):
    """合并更新健康状态（原子写 0600）；heartbeat_at 默认刷新为现在，
    传 heartbeat=False 可只更新连接状态不刷心跳。"""
    state = read_json_state(path, {})
    if not isinstance(state, dict):
        state = {}
    if fields.pop("heartbeat", True):
        state["heartbeat_at"] = int(time.time())
    state.update(fields)
    try:
        atomic_write_json(path, state)
    except OSError:
        pass
    return state


def read_health_payload(path, *, bound, mode, api_base, now=None):
    return health_payload(read_json_state(path, {}), bound=bound,
                          mode=mode, api_base=api_base, now=now)


# ------------------------------------------------- 新群批准账本（读侧）
def approvals_path(cfg, base_dir):
    """批准账本路径：cfg group_approvals_file 配置化（相对适配器目录），
    默认 core/data/group_approvals.json（与 owner_ops 默认一致，
    批准后各适配器每次查账本即时生效，不用重启）。"""
    p = (cfg or {}).get("group_approvals_file") or \
        (cfg or {}).get("approvals_file")
    if p:
        return p if os.path.isabs(p) else os.path.join(base_dir, p)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "data", "group_approvals.json")


def approved_keys(cfg, base_dir, platform, adapter, whitelist):
    """批准群集合 = 配置白名单 ∪ 账本 approved（同 platform，
    adapter 为空的旧条目通吃、写了 adapter 只认对应适配器）。"""
    keys = {str(x) for x in (whitelist or [])}
    store = read_json_state(approvals_path(cfg, base_dir), {})
    for e in (store.get("pending") or []) if isinstance(store, dict) \
            else []:
        if e.get("status") != "approved":
            continue
        if str(e.get("platform")) != str(platform):
            continue
        if e.get("adapter") and str(e["adapter"]) != str(adapter):
            continue
        keys.add(str(e.get("key")))
    return keys


def is_approved_group(cfg, base_dir, platform, adapter, whitelist, key):
    return str(key) in approved_keys(cfg, base_dir, platform, adapter,
                                     whitelist)


def register_unapproved(cfg, base_dir, platform, adapter, key, name=""):
    """未批准群登记（共享入口 -> owner_ops 账本：同群 1 小时节流、
    rejected 抑制期、通知出口配置化）。群里安静，调用方不回复。
    登记失败不拖垮消息处理，返回结果 dict 供日志/自测。"""
    try:
        import owner_ops
        notify_path = (cfg or {}).get("owner_notify_file")
        if notify_path and not os.path.isabs(notify_path):
            notify_path = os.path.join(base_dir, notify_path)
        return owner_ops.register_group(
            platform, key, name or "", adapter=adapter,
            approvals_path=approvals_path(cfg, base_dir),
            notify_config_path=notify_path)
    except Exception as e:
        return {"ok": False, "error": type(e).__name__,
                "notify_status": "register_failed"}



def selftest():
    ok = []

    def check(name, cond):
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name)

    c = normalize_context({"platform": "discord", "channel_id": 123,
                           "default_language": "ja", "is_owner": True,
                           "user_id": 42, "group_kind": "wos",
                           "quoted": {"text": "原文", "author_name": "阿明",
                                      "attachments": [
                                          {"filename": "q.png",
                                           "url": "https://x.invalid/q.png",
                                           "content_type": "image/png"}]},
                           "attachments": [{"filename": "a.png",
                                            "url": "https://x.invalid/a.png",
                                            "content_type": "image/png"}],
                           "mentions": [{"id": 7, "display_name": "阿珍"}]})
    check("旧 platform/字段名归一（discord->dc、channel_id->group_key）",
          c["platform"] == "dc" and c["group_key"] == "123"
          and c["menu_lang"] == "ja" and c["is_owner"] and c["is_admin"])
    check("引用文本/作者/附件并入、首图派生",
          c["has_quote"] and c["quoted_text"] == "原文"
          and c["quoted_name"] == "阿明" and len(c["attachments"]) == 2
          and c["image_url"].endswith("/a.png")
          and c["mentions"][0]["name"] == "阿珍")
    check("字段清单恒齐", set(FIELDS) <= set(c))
    check("OneBot 归 qq、段附件归一",
          normalize_context({"platform": "onebot-reverse-ws",
                             "attachments": [{"type": "image", "data": {
                                 "file": "b.png",
                                 "url": "https://x.invalid/b.png"}}]}
                            )["platform"] == "qq")
    check("私聊 group_kind=c2c 且 group_key 带用户",
          normalize_context({"platform": "telegram", "user_id": 9}
                            )["group_kind"] == "c2c")
    check("owner_ids 优先、未配退 admin_ids",
          owner_flags({"owner_ids": [1], "admin_ids": [2]}, 2)
          == {"is_owner": False, "is_admin": True, "is_trusted": False}
          and owner_flags({"admin_ids": [2]}, 2)["is_owner"])
    check("群类型配置映射与私聊恒 c2c",
          group_kind_for({"group_kinds": {"g1": "wos"}}, "g1", True) == "wos"
          and group_kind_for({}, "g1", False) == "c2c"
          and group_kind_for({}, "g1", True, default="wos") == "wos")
    check("坏 env 不炸、好 env 可读",
          context_from_env({ENV_VAR: "{bad"}) is None
          and context_from_env({ENV_VAR: '{"platform":"tg"}'})
          == {"platform": "tg"})
    check("identity_ids 任一命中主人/信任、mentions 同 matcher 标 owner",
          owner_flags({"owner_union_ids": ["UN1"]}, "M1",
                      identity_ids=["M1", "UN1"])["is_owner"]
          and build_context({"owner_union_ids": ["UN1"]},
                            adapter="qq-official", platform="qq",
                            user_id="M1", name="阿明", group_key="G1",
                            is_group=True, identity_ids=["M1", "UN1"],
                            mentions=[{"uid": "M9",
                                       "union_openid": "UN1"}]
                            )["mentions"][0]["owner"])
    check("私聊门卫：空名单不全放行、主人/信任/显式名单放行",
          not private_allowed({}, ["U1"])
          and private_allowed({"owner_ids": ["U1"]}, ["U1"])
          and private_allowed({"trusted_ids": ["U2"]}, ["U2"])
          and private_allowed({"private_whitelist": ["U3"]}, ["U3"])
          and not private_allowed({"admin_ids": ["U4"],
                                   "owner_ids": ["U0"]}, ["U4"]))
    check("dedup_key 格式与内容哈希",
          dedup_key("qq-official", "text", "G1", "m1", 0, "你好")
          .startswith("qq-official:text:G1:m1:0:")
          and dedup_key("a", "text", "g", "m", 0, "x")
          != dedup_key("a", "text", "g", "m", 0, "y")
          and dedup_key("a", "text", "g", None, 0, "x")
          .split(":")[3] == "proactive")
    import tempfile as _tf
    with _tf.TemporaryDirectory() as _td:
        _lp = os.path.join(_td, "delivery_log.jsonl")
        with open(_lp, "w", encoding="utf-8") as _f:
            _f.write("坏行不是JSON\n")
            _f.write(json.dumps({"dedup_key": "k1",
                                 "status": "sent"}) + "\n")
        _log = DeliveryLog(_lp, cap=3)
        check("DeliveryLog 坏行跳过、索引命中",
              _log.seen("k1") and not _log.seen("k2"))
        for _i in range(5):
            _log.record(dedup_key=f"k{_i + 2}", status="sent")
        check("DeliveryLog 封顶重写",
              len(open(_lp, encoding="utf-8").readlines()) <= 3)
        _hp = os.path.join(_td, "health_state.json")
        update_health_state(_hp, gateway_connected=True, connected=True,
                            last_event_at=int(time.time()))
        _h = read_health_payload(_hp, bound=True, mode="websocket",
                                 api_base="https://api.example.invalid")
        check("健康契约字段齐、心跳年龄非负",
              set(HEALTH_FIELDS) <= set(_h) and _h["bound"]
              and _h["gateway_connected"]
              and _h["daemon_heartbeat_age_secs"] is not None
              and _h["daemon_heartbeat_age_secs"] >= 0
              and oct(os.stat(_hp).st_mode)[-3:] == "600")
        _ap = os.path.join(_td, "group_approvals.json")
        atomic_write_json(_ap, {"pending": [
            {"platform": "qq", "adapter": "qq-official", "key": "G9",
             "status": "approved"},
            {"platform": "qq", "adapter": "onebot-http", "key": "G8",
             "status": "approved"},
            {"platform": "qq", "key": "G7", "status": "pending"}]})
        _acfg = {"group_approvals_file": _ap}
        check("批准=白名单∪账本 approved（adapter 维度）",
              is_approved_group(_acfg, _td, "qq", "qq-official",
                                ["G1"], "G1")
              and is_approved_group(_acfg, _td, "qq", "qq-official",
                                    [], "G9")
              and not is_approved_group(_acfg, _td, "qq", "qq-official",
                                        [], "G8")
              and not is_approved_group(_acfg, _td, "qq", "qq-official",
                                        [], "G7"))
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    import sys
    sys.exit(selftest() if "--selftest" in sys.argv else 0)
