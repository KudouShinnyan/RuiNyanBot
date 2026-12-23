#!/usr/bin/env python3
"""自动兑换通知跟随(2026-12-24 锐锐定): 结果与验证码提醒发到本人
最后查状态的地方, 不再永远回登记来源。

口径:
- 按人+游戏系分别记: 米哈游系(mys)/寒霜(hanshuang)/无尽(wujin),
  在寒霜群查状态不会把原神通知拽过去。
- 两种模式: follow(跟随最后一次查自己状态的地方) /
  fixed(钉在某私信/群/频道, 查状态不拽走)。
- 默认: 群/频道登记=follow 且通知地=登记来源;
  私聊登记=fixed 私信, 群里随手查状态不自动公开转群。
  明确开启跟随或在群里发「通知到这里」才算本人同意公开通知。
- 跨平台已绑定同一人共用(identities 任一命中即同一人, 新平台身份
  并入记录); 未绑定各算各的。
- 纯本地状态文件 data/redeem_notify.json(0600), 环境变量
  REDEEM_NOTIFY_PATH 可覆盖(测试用临时表)。公开仓默认空配置不误跑:
  没登记的人不建记录、没记录按登记来源走原逻辑。
"""
import fcntl
import json
import os
import time

FAMILIES = ("mys", "hanshuang", "wujin")
FAMILY_NAMES = {"mys": "米哈游", "hanshuang": "寒霜", "wujin": "无尽"}
GAME_FAMILY = {"genshin": "mys", "starrail": "mys", "zzz": "mys",
               "bh3": "mys", "mys": "mys",
               "hanshuang": "hanshuang", "wujin": "wujin"}


def family_of(game):
    return GAME_FAMILY.get(str(game or ""), str(game or ""))


def state_path():
    p = os.environ.get("REDEEM_NOTIFY_PATH")
    if p:
        return p
    here = os.path.dirname(os.path.abspath(__file__))
    # 本地 qq-bridge/data 与公开仓 repo/data 都认: 模块在 core/ 时
    # 优先仓库根 data/(与 codes_watch 的 DATA 一致), 否则模块旁 data/
    root_data = os.path.join(os.path.dirname(here), "data")
    if os.path.basename(here) == "core" and os.path.isdir(root_data):
        return os.path.join(root_data, "redeem_notify.json")
    return os.path.join(here, "data", "redeem_notify.json")


def is_private_dest(dest):
    d = str(dest or "")
    return d.endswith(":c2c") or d == "c2c" or d.startswith("c2c:")


def _load(path):
    try:
        d = json.load(open(path, encoding="utf-8"))
        return d if isinstance(d, dict) else {"people": []}
    except FileNotFoundError:
        return {"people": []}
    except Exception:
        return None  # 坏了不乱改, 调用方退回登记来源


def _save(path, state):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _ident_match(a, b):
    """两个身份是不是同一人: uid(跨平台绑定主账号哈希)相等,
    或同平台 raw_hash 相等。空值不算。"""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    au, bu = str(a.get("uid") or ""), str(b.get("uid") or "")
    if au and bu and au == bu:
        return True
    ar, br = str(a.get("raw_hash") or ""), str(b.get("raw_hash") or "")
    ap = str(a.get("platform") or "").lower()
    bp = str(b.get("platform") or "").lower()
    return bool(ar and br and ar == br and ap and ap == bp)


def _find_person(state, identities):
    for person in state.get("people") or []:
        for mine in person.get("identities") or []:
            if any(_ident_match(mine, i) for i in identities or []):
                return person
    return None


def _merge_identities(person, identities):
    cur = person.setdefault("identities", [])
    for ident in identities or []:
        if not isinstance(ident, dict):
            continue
        if not (ident.get("uid") or ident.get("raw_hash")):
            continue
        same = next((c for c in cur if _ident_match(c, ident)), None)
        if same is None:
            cur.append({k: ident[k] for k in
                        ("platform", "uid", "raw_hash", "mention_id")
                        if ident.get(k)})
        else:
            for k in ("platform", "uid", "raw_hash", "mention_id"):
                if ident.get(k) and not same.get(k):
                    same[k] = ident[k]


def _default_pref(source_dest):
    """登记来源 -> 默认通知偏好。私聊登记固定私信(不自动公开),
    群/频道登记跟随、初始地=登记来源。来源不明也跟随但无初始地,
    结果分组退回原兜底。"""
    src = str(source_dest or "")
    if is_private_dest(src):
        return {"mode": "fixed", "dest": src, "prev_dest": "",
                "source_dest": src, "updated_at": int(time.time())}
    return {"mode": "follow", "dest": src, "prev_dest": "",
            "source_dest": src, "updated_at": int(time.time())}


def _with_state(fn):
    path = state_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    lock_f = open(path + ".lock", "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        state = _load(path)
        if state is None:
            return None
        out, dirty = fn(state)
        if dirty:
            _save(path, state)
        return out
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN)
        lock_f.close()


def _ensure(state, identities, family, source_dest=""):
    """找/建本人该系偏好(调用方保证本人确有登记才建, 没登记不建)。"""
    person = _find_person(state, identities)
    if person is None:
        person = {"identities": [], "families": {}}
        state.setdefault("people", []).append(person)
    _merge_identities(person, identities)
    fams = person.setdefault("families", {})
    if family not in fams:
        fams[family] = _default_pref(source_dest)
    elif source_dest and not fams[family].get("source_dest"):
        fams[family]["source_dest"] = source_dest
    return person, fams[family]


def peek(identities, family, source_dest=""):
    """只读看偏好; 没记录按登记来源给默认(不落盘)。"""
    state = _load(state_path())
    if state is not None:
        person = _find_person(state, identities)
        if person is not None:
            pref = (person.get("families") or {}).get(family)
            if pref:
                return dict(pref)
    return _default_pref(source_dest)


def touch_check(identities, family, current_dest, source_dest=""):
    """本人查自己状态: follow 模式把通知地更新到当前地;
    fixed 不动。返回最新偏好 dict(状态文件坏了返回默认)。"""
    def work(state):
        _, pref = _ensure(state, identities, family, source_dest)
        if pref.get("mode") == "follow" and current_dest and \
                pref.get("dest") != current_dest:
            pref["prev_dest"] = pref.get("dest") or ""
            pref["dest"] = current_dest
            pref["updated_at"] = int(time.time())
        return dict(pref), True
    return _with_state(work) or _default_pref(source_dest)


def set_pref(identities, family, mode, dest, source_dest=""):
    """明确改模式: follow(开启跟随, dest=当前地, 之后查到哪跟到哪) /
    fixed(钉在 dest)。返回最新偏好。"""
    def work(state):
        _, pref = _ensure(state, identities, family, source_dest)
        if pref.get("dest") and pref.get("dest") != dest:
            pref["prev_dest"] = pref["dest"]
        pref["mode"] = mode
        if dest:
            pref["dest"] = dest
        pref["updated_at"] = int(time.time())
        return dict(pref), True
    return _with_state(work) or _default_pref(source_dest)


def dest_chain(identities, family, source_dest=""):
    """结果发送兜底链: [通知地, 上一个地, 登记来源] 去重保序。
    发不出去依次退, 不丢通知。"""
    pref = peek(identities, family, source_dest)
    chain = []
    for d in (pref.get("dest"), pref.get("prev_dest"),
              pref.get("source_dest"), source_dest):
        d = str(d or "")
        if d and d not in chain:
            chain.append(d)
    return chain


def dest_label(dest, current_dest="", ja=False):
    """通知地展示名: 私信/本群/本频道/群聊/频道/微信群。"""
    d = str(dest or "")
    if not d:
        return "未定" if not ja else "未定"
    if is_private_dest(d):
        return "DM" if ja else "私信"
    if current_dest and d == current_dest:
        if d.startswith("dc:"):
            return "このチャンネル" if ja else "本频道"
        return "このグループ" if ja else "本群"
    if d.startswith("dc:"):
        return "チャンネル" if ja else "频道"
    if d.startswith("wechat:"):
        return "微信群"
    if d.startswith("tg:"):
        return "Telegramグループ" if ja else "TG群"
    return "グループ" if ja else "群聊"


def pref_label(pref, current_dest="", ja=False):
    mode = pref.get("mode") if isinstance(pref, dict) else ""
    where = dest_label((pref or {}).get("dest"), current_dest, ja)
    if ja:
        return f"{where}（{'追従' if mode == 'follow' else '固定'}）"
    return f"{where}（{'跟随' if mode == 'follow' else '固定'}）"
