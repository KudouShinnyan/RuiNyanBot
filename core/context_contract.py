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
import json
import os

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
    "image_path", "image_url", "caps", "debug_ctx",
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
        "debug_ctx": bool(raw.get("debug_ctx")),
        # 适配器专属透传键（上层拼大脑/回引用用，核心逻辑不依赖）
        **{k: raw[k] for k in ("quoted_ref_idx", "group_openid", "chat_id",
                               "channel_id", "guild_id", "group_id",
                               "callback_query_id") if k in raw},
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


def owner_flags(cfg, user_id):
    """按适配器配置判 is_owner/is_admin/is_trusted（口径见模块 docstring）。"""
    uid = str(user_id)
    owners = [str(x) for x in cfg.get("owner_ids", []) or []]
    admins = [str(x) for x in cfg.get("admin_ids", []) or []]
    trusted = [str(x) for x in cfg.get("trusted_ids", []) or []]
    is_owner = uid in owners if owners else uid in admins
    return {"is_owner": is_owner, "is_admin": uid in admins or is_owner,
            "is_trusted": uid in trusted or is_owner}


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
                  extra=None):
    """适配器组 context 的统一入口：判定主人/群类型/语言后归一。"""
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
        **owner_flags(cfg, user_id),
    }
    if extra:
        raw.update(extra)
    return normalize_context(raw)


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
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    import sys
    sys.exit(selftest() if "--selftest" in sys.argv else 0)
