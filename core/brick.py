#!/usr/bin/env python3
"""闷砖（萌砖）完整玩法：抽 / 敲 / 送 / 偷 / 抢 / 合成 / 埋 / 我的闷砖。

纯本地状态、纯标准库。规则与文案口径见同目录 brick.md，数值与
线上版一致：7 档砖、每日次数与冷却、偷抢成功率与四种反噬、
合成 70%、护砖符 200 金币挡一次、埋砖踩中减半。

单次调用（输出一行 JSON {ok, text, action?}）:
  python3 core/brick.py 抽闷砖 --name 阿明 --uid u1 --group g1
  python3 core/brick.py 我的闷砖 --name 阿明 --uid u1 --group g1
  python3 core/brick.py 敲闷砖 --name 阿明 --uid u1 --group g1 \
      --mentions-json '[{"uid":"u2","name":"阿珍"}]'
  # 不 @ 敲楼上：把上一位发言者放进 --prev-json
  python3 core/brick.py 敲闷砖 --name 阿明 --uid u1 --group g1 \
      --prev-json '[{"uid":"u2","name":"阿珍"}]'

--uid / mentions 里的 uid 请传稳定身份（QQ 号、openid、平台用户
id 等），状态里只存哈希，改昵称不串号、冒充昵称拿不到别人的砖。
--group 传群标识（群号 / group_openid 等），砖按群分开记；
不带 --group 视为私聊，只能看自己的砖和帮助。

敲晕 / 踩中 / 反噬被敲时返回 action:
  {"type":"mute","target_uid":...,"target_raw_id":...,
   "target_name":...,"secs":...}
桥接层能真禁言就执行 action 并传 --mute-supported，文案才会写
「禁言X」；不能真禁言（平台无接口 / 机器人没权限 / 目标免疫）
就不要传，文案自动写「本来要禁言X」并说明原因，不冒充已执行。

埋砖踩中检查（上层在群里每条普通发言时调用，内部接口）:
  python3 core/brick.py step --name 阿珍 --uid u2 --group g1
没踩中返回空 text，不要发消息；踩中返回文案 + mute action。

护砖符与偷抢索赔走同目录 economy.py 的金币账（--uid 须与经济
系统一致；经 ruimiao_plugin.py 调用时自动一致）:
  python3 core/brick.py 护砖符 --name 阿明 --uid u1 --group g1

状态文件默认 data/brick_state.json（BRICK_STATE_PATH 可改），
0600 原子写。BRICK_SEED / BRICK_NOW 仅供测试注入。
--rule-break 是给上层桥接的内部接口（指定用户可打破次数/冷却），
只能本地命令行调用，不要把群消息文本透传成这个参数。
"""
import argparse
import fcntl
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.environ.get("BRICK_STATE_PATH") or os.path.join(
    BASE_DIR, "data", "brick_state.json")

# (档位, 图标, 抽取权重, 命中率%, 反弹率%, 禁言下限秒, 禁言上限秒)
# 权重合计 100，即权重就是抽中百分比。命中判定后，剩余概率里
# 先扣反弹率（敲自己），再剩下的是敲碎无伤。暴击 8% 时长翻倍，
# 单次禁言封顶 300 秒。
BRICK_TYPES = [("豆腐砖", "⬜", 5, 95, 2, 3, 8), ("泡沫砖", "🫧", 25, 90, 3, 5, 15),
               ("红砖", "🧱", 30, 80, 6, 20, 60), ("青砖", "🟦", 18, 75, 8, 60, 120),
               ("金砖", "🟨", 12, 70, 10, 120, 180), ("板砖王", "👑", 7, 65, 12, 180, 240),
               ("陨石砖", "☄️", 3, 60, 15, 240, 300)]
# 偷/抢成功率按对方最强砖档位，自己手里有砖再 +10 个百分点
BRICK_STEAL_PCT = {"豆腐砖": 80, "泡沫砖": 75, "红砖": 65, "青砖": 58,
                   "金砖": 50, "板砖王": 42, "陨石砖": 35}
# 失败反噬「索赔」金额，同样按对方最强砖档位
BRICK_CLAIM = {"豆腐砖": 20, "泡沫砖": 50, "红砖": 80, "青砖": 120,
               "金砖": 180, "板砖王": 240, "陨石砖": 300}
BRICK_CMDS = ("闷砖", "抽闷砖", "敲闷砖", "送闷砖", "偷闷砖", "抢闷砖",
              "合成闷砖", "埋闷砖", "我的闷砖", "护砖符", "买护砖符")
BRICK_JA = {"豆腐砖": "豆腐レンガ", "泡沫砖": "スポンジレンガ", "红砖": "赤レンガ",
            "青砖": "青レンガ", "金砖": "金レンガ", "板砖王": "板レンガ王",
            "陨石砖": "隕石レンガ"}

DRAW_DAILY, DRAW_COOLDOWN = 3, 30
KNOCK_DAILY, KNOCK_COOLDOWN = 5, 60
STEAL_DAILY, STEAL_COOLDOWN = 3, 600
STEAL_IMMUNE = 3600
SYNTH_RATE = 0.7
BURY_SECONDS, BURY_STEP_RATE = 600, 0.35
GUARD_PRICE, GUARD_SECONDS = 200, 86400
CRIT_RATE, MUTE_CAP = 8, 300



def _bidi_close(text):
    """昵称含未闭合方向隔离符时在整句末尾补闭合符(U+2069)。"""
    if not isinstance(text, str):
        return text
    opens = sum(text.count(c) for c in "\u2066\u2067\u2068")
    closes = text.count("\u2069")
    return text + "\u2069" * max(0, opens - closes)


def append_sentence(text, hint):
    """追加提示句: 插到隔离符闭合符(U+2069)之前并保证句末标点。
    提示直接拼在闭合符后, 前一句的句号会被渲染吞掉
    (如「禁言38秒对方多半是管理员…」少句号)。桥接层执行
    mute action 失败后往 text 后追加提示时也应这样拼。"""
    if not text:
        return hint
    if not hint:
        return text
    m = re.match(r"^(.*?)([\u2069\s]*)$", str(text), re.S)
    base, tail = m.group(1), m.group(2)
    tail = "".join(c for c in tail if c == "\u2069") if "\u2069" in tail else ""
    if not re.search(r"[。！？.!?）)】」』]$", base):
        base += "。"
    return base + hint + tail

def emit(obj):
    if isinstance(obj, dict):
        obj = dict(obj)
        for k in ("text", "error"):
            if isinstance(obj.get(k), str):
                obj[k] = _bidi_close(obj[k])
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        emit({"ok": False, "error": f"参数错误：{message}"})


def now_ts():
    raw = os.environ.get("BRICK_NOW")
    if raw:
        try:
            return float(raw)
        except ValueError:
            pass
    return time.time()


def game_day():
    """游戏日界凌晨 4 点（Asia/Shanghai），与签到/经济统一。"""
    dt = datetime.fromtimestamp(now_ts(), ZoneInfo("Asia/Shanghai"))
    return (dt - timedelta(hours=4)).strftime("%Y-%m-%d")


def rng():
    seed = os.environ.get("BRICK_SEED")
    return random.Random(seed) if seed else random


def h16(raw):
    return hashlib.sha256(str(raw).encode()).hexdigest()[:16]


def fmt_dur(sec):
    return f"{sec}秒" if sec < 60 else (
        f"{sec // 60}分{sec % 60}秒" if sec % 60 else f"{sec // 60}分钟")


def load_state():
    if not os.path.exists(STATE_PATH):
        return {"users": {}, "buried": {}, "guards": {}}
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, json.JSONDecodeError):
        emit({"ok": False, "error": "闷砖状态文件损坏，暂时玩不了，请联系主人处理。"})
    state.setdefault("users", {})
    state.setdefault("buried", {})
    state.setdefault("guards", {})
    return state


def save_state(state):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = f"{STATE_PATH}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE_PATH)


def get_user(state, gkey, uid, name=None):
    u = state["users"].setdefault(f"{gkey}:{h16(uid)}", {})
    u.setdefault("inv", [])
    if name:
        u["name"] = name
    if u.get("day") != game_day():
        u["day"] = game_day()
        u["draws"] = u["knocks"] = u["steals"] = 0
    return u


def guard_left(state, uid, t):
    charges = [c for c in state["guards"].get(h16(uid), []) if c > t]
    state["guards"][h16(uid)] = charges
    return len(charges)


def guard_consume(state, uid, t):
    if not guard_left(state, uid, t):
        return False
    state["guards"][h16(uid)].pop(0)
    return True


def pick_brick(u, arg, r):
    """指定档位或随机一块；返回 (brick_tuple, err_text)。不消耗。"""
    tier = next((b[0] for b in BRICK_TYPES
                 if b[0] in (arg or "") or BRICK_JA[b[0]] in (arg or "")), None)
    if tier:
        if tier not in u["inv"]:
            return None, f"你没有【{tier}】，/我的闷砖 看看有什么。"
        return next(b for b in BRICK_TYPES if b[0] == tier), None
    if not u["inv"]:
        return None, None
    name = r.choice(u["inv"])
    return next(b for b in BRICK_TYPES if b[0] == name), None


def run_economy(args):
    try:
        p = subprocess.run(
            [sys.executable, os.path.join(BASE_DIR, "core", "economy.py"), *args],
            capture_output=True, text=True, timeout=30, cwd=BASE_DIR)
        lines = (p.stdout or "").strip().splitlines()
        if lines:
            return json.loads(lines[-1])
    except Exception:
        pass
    return {"ok": False}


def settle_claim(name, uid, tname, tuid, amount):
    """索赔：赔付方余额不足赔到 0 不欠债。返回实际赔付额。"""
    bal = run_economy(["balance", "--name", name, "--uid", str(uid)])
    have = bal.get("balance") if bal.get("ok") else None
    pay = amount if have is None else max(0, min(amount, have))
    if pay <= 0:
        return 0
    debit = run_economy(["adjust", "--name", name, "--uid", str(uid),
                         "--delta", str(-pay)])
    if not debit.get("ok"):
        return 0
    run_economy(["adjust", "--name", tname, "--uid", str(tuid),
                 "--delta", str(pay)])
    return pay


def brick_cmd(cmd, ctx, arg):
    cmd = cmd.replace("萌砖", "闷砖")
    name, uid = ctx["name"], ctx["uid"]
    rb = ctx["rule_break"]
    r = rng()
    t = now_ts()
    mute_ok = ctx["mute_supported"]
    hint = "" if mute_ok else "（当前平台/权限不支持真禁言，只记时长）"

    def mute_text(secs):
        return f"禁言{fmt_dur(secs)}" if mute_ok else f"本来要禁言{fmt_dur(secs)}"

    def mute_action(target, secs):
        return {"type": "mute", "target_uid": target.get("uid"),
                "target_raw_id": target.get("raw_id") or target.get("uid"),
                "target_name": target.get("name"), "secs": secs}

    def target_of():
        mentions = [m for m in ctx["mentions"] if m.get("uid")]
        target = next((m for m in mentions if not m.get("bot")), None)
        return target, bool(mentions and target is None)

    def help_text(state, inv, private=False):
        c = Counter(inv)
        if inv:
            parts = "、".join(f"{b[1]}{b[0]}×{c[b[0]]}"
                              for b in BRICK_TYPES if c.get(b[0]))
            line = f"🧱 {name}的闷砖（{len(inv)}块）：{parts}"
        else:
            line = f"🧱 {name}还没有砖，先 /抽闷砖 抽一块。"
        guard = guard_left(state, uid, t)
        if guard:
            line += f"（护砖符×{guard}生效中）"
        tiers = "｜".join(
            f"{b[1]}{b[0]} 命中{b[3]}% {fmt_dur(b[5])}~{fmt_dur(b[6])}"
            for b in BRICK_TYPES)
        txt = (line + "\n"
               "・/抽闷砖 抽砖（每日3次，冷却30秒）\n"
               "・/敲闷砖 @群友\n"
               "・/送闷砖 @群友\n"
               "・/偷闷砖、/抢闷砖 @群友 偷/抢砖（共享冷却10分钟，每日3次，失败有反噬）\n"
               "・/合成闷砖 两块同档升一档（70%成功）\n"
               "・/埋闷砖 埋砖（每群同时1块，10分钟内发言群友可能踩中被敲减半）\n"
               "・/我的闷砖 看看自己的砖\n"
               "档位：" + tiers + "\n"
               "带不带斜杠都行，萌砖等效。护砖符商店200金币，挡一次偷抢。")
        if private:
            txt += "\n敲/偷/抢/埋要在群里玩，私聊只能看自己的砖和帮助。"
        return txt

    state = load_state()

    if cmd in ("护砖符", "买护砖符"):
        debit = run_economy(["adjust", "--name", name, "--uid", str(uid),
                             "--delta", str(-GUARD_PRICE)])
        if not debit.get("ok"):
            bal = run_economy(["balance", "--name", name, "--uid", str(uid)])
            have = bal.get("balance", 0) if bal.get("ok") else 0
            return {"ok": True, "text": f"护砖符要{GUARD_PRICE}金币，你有{have}金币，"
                                        "先 /签到 或 /打工 攒一点吧。"}
        guard_left(state, uid, t)
        state["guards"].setdefault(h16(uid), []).append(t + GUARD_SECONDS)
        save_state(state)
        return {"ok": True, "text": f"🛒 买下「护砖符」×1（{GUARD_PRICE}金币），"
                                    f"24小时内挡一次偷/抢闷砖，现有"
                                    f"{len(state['guards'][h16(uid)])}枚生效中。"
                                    "/我的闷砖 可看。"}

    if ctx["private"]:
        inv = []
        for key, rec in state["users"].items():
            if key.rsplit(":", 1)[-1] == h16(uid) and isinstance(rec, dict):
                inv += [x for x in rec.get("inv", []) if x in BRICK_CLAIM]
        if cmd in ("闷砖", "我的闷砖"):
            return {"ok": True, "text": help_text(state, inv, private=True)}
        expl = {
            "抽闷砖": "抽闷砖：随机抽一块砖，每日3次、冷却30秒。7档从豆腐砖到陨石砖，档位越高禁言越久命中率越低。",
            "敲闷砖": "敲闷砖：/敲闷砖 @群友。",
            "送闷砖": "送闷砖：/送闷砖 @群友。",
            "偷闷砖": "偷闷砖：/偷闷砖 @群友 悄悄摸走对方随机一块，成功率按对方最强砖80%~35%，失败有反噬（反拿/索赔/被敲/砸脚），共享冷却10分钟、每日3次。",
            "抢闷砖": "抢闷砖：/抢闷砖 @群友 明着夺走对方随机一块，成功率按对方最强砖80%~35%，失败有反噬（反拿/索赔/被敲/砸脚），与偷闷砖共享冷却10分钟、每日3次。",
            "合成闷砖": "合成闷砖：两块同档砖合成升一档，70%成功、失败碎一块，陨石砖是顶档不能合成。",
            "埋闷砖": "埋闷砖：在群里埋一块砖，每群同时1块，10分钟内发言群友可能踩中被敲（时长减半），没人踩到期回来。",
        }.get(cmd, "")
        return {"ok": True, "text": (expl + "\n" if expl else "")
                + help_text(state, inv, private=True)}

    gkey = h16(ctx["group"])
    u = get_user(state, gkey, uid, name)

    brec = state["buried"].get(gkey)
    if brec and brec.get("until", 0) <= t:
        owner = state["users"].setdefault(f"{gkey}:{brec['by_uid_hash']}", {})
        owner.setdefault("inv", []).append(brec["brick"])
        state["buried"].pop(gkey, None)
        brec = None

    def done(result):
        save_state(state)
        return result

    if cmd == "闷砖":
        return done({"ok": True, "text": help_text(state, u["inv"])})

    if cmd == "抽闷砖":
        if not rb and u.get("last_draw") and t - u["last_draw"] < DRAW_COOLDOWN:
            return done({"ok": True, "text":
                         f"砖还在路上，{int(DRAW_COOLDOWN - (t - u['last_draw']))}秒后再抽。"})
        if not rb and u.get("draws", 0) >= DRAW_DAILY:
            return done({"ok": True, "text":
                         "今天抽满3次了，砖厂下班，明天凌晨4点刷新。"})
        total = sum(b[2] for b in BRICK_TYPES)
        roll, brick = r.random() * total, BRICK_TYPES[0]
        for b in BRICK_TYPES:
            roll -= b[2]
            if roll <= 0:
                brick = b
                break
        u["inv"].append(brick[0])
        u["last_draw"] = t
        u["draws"] = u.get("draws", 0) + 1
        return done({"ok": True, "text":
                     f"{name}抽到了{brick[1]}【{brick[0]}】！命中率{brick[3]}%，"
                     f"敲晕禁言{fmt_dur(brick[5])}~{fmt_dur(brick[6])}"
                     f"（现有{len(u['inv'])}块，今天还能抽"
                     f"{max(0, DRAW_DAILY - u['draws'])}次）。/敲闷砖 @某人。"})

    if cmd == "我的闷砖":
        if not u["inv"]:
            txt = f"{name}还没有砖，/抽闷砖 抽一块（每日3次）。"
        else:
            c = Counter(u["inv"])
            parts = "、".join(f"{b[1]}{b[0]}×{c[b[0]]}"
                              for b in BRICK_TYPES if c.get(b[0]))
            txt = (f"🧱 {name}的闷砖（{len(u['inv'])}块）：{parts}。"
                   "/敲闷砖 默认随机一块，可指定档位；/送闷砖 @群友 送人；"
                   "/合成闷砖 两块同档升一档。")
        guard = guard_left(state, uid, t)
        if guard:
            txt += f" 护砖符×{guard}生效中（挡偷抢）。"
        if brec:
            txt += (f" 本群埋着一块砖（{brec['by_name']}埋的，"
                    f"{max(0, int(brec['until'] - t))}秒后没人踩就回来）。")
        return done({"ok": True, "text": txt})

    if cmd == "合成闷砖":
        if "陨石砖" in (arg or "") or BRICK_JA["陨石砖"] in (arg or ""):
            return done({"ok": True, "text": "陨石砖已经是顶档，合成不了。"})
        tier = next((b[0] for b in BRICK_TYPES[:-1]
                     if b[0] in (arg or "") or BRICK_JA[b[0]] in (arg or "")), None)
        if tier is None:
            tier = next((b[0] for b in BRICK_TYPES[:-1]
                         if u["inv"].count(b[0]) >= 2), None)
        if tier is None or u["inv"].count(tier) < 2:
            return done({"ok": True, "text":
                         "合成要两块同档砖，你凑不齐一对。/我的闷砖 看看。"})
        up = BRICK_TYPES[[b[0] for b in BRICK_TYPES].index(tier) + 1]
        u["inv"].remove(tier)
        u["inv"].remove(tier)
        if r.random() < SYNTH_RATE:
            u["inv"].append(up[0])
            return done({"ok": True, "text":
                         f"🔨 合成成功！两块【{tier}】合成{up[1]}【{up[0]}】，"
                         f"现有{len(u['inv'])}块。"})
        u["inv"].append(tier)
        return done({"ok": True, "text":
                     f"💔 合成失败，一块【{tier}】碎了，只剩一块。"
                     f"现有{len(u['inv'])}块。"})

    if cmd == "埋闷砖":
        if brec:
            return done({"ok": True, "text":
                         f"本群已经埋着一块砖了（{brec['by_name']}埋的），"
                         "等它被踩或到期回来再埋。"})
        brick, err = pick_brick(u, arg, r)
        if err:
            return done({"ok": True, "text": err})
        if not brick:
            return done({"ok": True, "text": f"{name}手里没砖，先 /抽闷砖。"})
        u["inv"].remove(brick[0])
        state["buried"][gkey] = {"brick": brick[0], "by_uid_hash": h16(uid),
                                 "by_name": name, "until": t + BURY_SECONDS}
        return done({"ok": True, "text":
                     f"🕳️ {name}在群里埋了一块砖，10分钟内随机一位发言群友"
                     "可能踩中被敲（时长减半）。没人踩到期回来，不吞砖。"})

    if cmd == "送闷砖":
        target, only_bot = target_of()
        if only_bot:
            return done({"ok": True, "text": "砖送我干嘛，我又不敲人😏 送群友吧。"})
        if not target:
            return done({"ok": True, "text":
                         "送给谁？/送闷砖 @群友（可指定档位：/送闷砖 金砖 @群友，"
                         "默认随机一块）。"})
        if h16(target["uid"]) == h16(uid):
            return done({"ok": True, "text": "自己送自己没意思，砖还在你手里。"})
        brick, err = pick_brick(u, arg, r)
        if err:
            return done({"ok": True, "text": err})
        if not brick:
            return done({"ok": True, "text": f"{name}手里没砖，先 /抽闷砖。"})
        u["inv"].remove(brick[0])
        tu = get_user(state, gkey, target["uid"], target.get("name"))
        tu["inv"].append(brick[0])
        return done({"ok": True, "text":
                     f"🎁 {name}送给{target.get('name', '群友')}一块"
                     f"{brick[1]}【{brick[0]}】，对方现有{len(tu['inv'])}块。"})

    if cmd in ("偷闷砖", "抢闷砖"):
        verb = "偷" if cmd == "偷闷砖" else "抢"
        target, only_bot = target_of()
        if only_bot:
            return done({"ok": True, "text": f"想{verb}我的砖？我没砖，只有菜单😏"})
        if not target:
            return done({"ok": True, "text": f"{verb}谁的？/{verb}闷砖 @群友。"})
        if h16(target["uid"]) == h16(uid):
            return done({"ok": True, "text":
                         f"自己{verb}自己，左手倒右手，没意思。"})
        if not rb and u.get("last_steal") and t - u["last_steal"] < STEAL_COOLDOWN:
            wait = int(STEAL_COOLDOWN - (t - u["last_steal"]))
            flavour = "风紧，" if verb == "偷" else "先歇口气，"
            return done({"ok": True, "text":
                         f"刚{verb}过，{flavour}{wait}秒后再动手"
                         "（偷抢共享冷却10分钟）。"})
        if not rb and u.get("steals", 0) >= STEAL_DAILY:
            return done({"ok": True, "text":
                         "今天偷抢满3次了，收手吧，明天凌晨4点刷新。"})
        tu = get_user(state, gkey, target["uid"], target.get("name"))
        tname = target.get("name", "群友")
        if not tu["inv"]:
            return done({"ok": True, "text":
                         f"{tname}还没有砖，{verb}了个寂寞，冷却不算。"})
        if not rb and tu.get("immune_until", 0) > t:
            return done({"ok": True, "text":
                         f"{tname}刚被下过手，1小时免疫中，换个人吧。冷却不算。"})
        u["last_steal"] = t
        u["steals"] = u.get("steals", 0) + 1
        if guard_consume(state, target["uid"], t):
            return done({"ok": True, "text":
                         f"🛡️ {name}想{verb}{tname}的砖，被护砖符挡下了！"
                         f"符失效，{name}无功而返（不触发反噬，冷却照算）。"})
        strongest = max(tu["inv"],
                        key=lambda n: [b[0] for b in BRICK_TYPES].index(n))
        pct = BRICK_STEAL_PCT[strongest] + (10 if u["inv"] else 0)
        if r.random() * 100 < pct:
            got = r.choice(tu["inv"])
            tu["inv"].remove(got)
            u["inv"].append(got)
            tu["immune_until"] = t + STEAL_IMMUNE
            gb = next(b for b in BRICK_TYPES if b[0] == got)
            head = "🤫" if verb == "偷" else "💪"
            how = "悄悄摸走" if verb == "偷" else "明着夺走"
            return done({"ok": True, "text":
                         f"{head} {name}{how}了{tname}一块{gb[1]}【{got}】！"
                         f"{tname}1小时免疫，{name}现有{len(u['inv'])}块。"})
        options = ["claim", "knock"] + (["reverse", "smash"] if u["inv"] else [])
        kind = r.choice(options)
        if kind == "reverse":
            lost = r.choice(u["inv"])
            u["inv"].remove(lost)
            tu["inv"].append(lost)
            how = "摸走" if verb == "偷" else "夺走"
            return done({"ok": True, "text":
                         f"😱 {verb}砖不成反被{verb}！{tname}反手{how}了"
                         f"{name}一块【{lost}】。"})
        if kind == "smash":
            lost = r.choice(u["inv"])
            u["inv"].remove(lost)
            return done({"ok": True, "text":
                         f"🦶 {name}{verb}砖失手，一块【{lost}】砸在自己脚上碎了。"})
        if kind == "claim":
            amount = BRICK_CLAIM[strongest]
            save_state(state)
            pay = settle_claim(name, uid, tname, target["uid"], amount)
            caught = "偷砖被抓现行" if verb == "偷" else "抢砖不成"
            tail = "（余额不足，赔到0不欠债）。" if pay < amount else "。"
            return {"ok": True, "text":
                    f"💸 {name}{caught}，{tname}索赔{amount}金币，"
                    f"{name}赔了{pay}金币{tail}"}
        sb = next(b for b in BRICK_TYPES if b[0] == strongest)
        secs = max(3, r.randint(sb[5], sb[6]) // 2)
        caught = (f"偷砖被发现，{tname}顺手" if verb == "偷"
                  else f"抢砖没抢过，{tname}反手")
        return done({"ok": True,
                     "text": append_sentence(f"🧱 {name}{caught}一记【{strongest}】敲回来，"
                             f"{name}{mute_text(secs)}。", hint),
                     "action": mute_action(
                         {"uid": uid, "raw_id": ctx.get("raw_id"), "name": name},
                         secs)})

    brick, err = pick_brick(u, arg, r)
    if err:
        return done({"ok": True, "text": err})
    if not brick:
        return done({"ok": True, "text": f"{name}手里没砖，先 /抽闷砖 再敲。"})
    if not rb and u.get("last_knock") and t - u["last_knock"] < KNOCK_COOLDOWN:
        return done({"ok": True, "text":
                     f"刚敲完，手还麻着，"
                     f"{int(KNOCK_COOLDOWN - (t - u['last_knock']))}秒后再敲。"})
    if not rb and u.get("knocks", 0) >= KNOCK_DAILY:
        return done({"ok": True, "text":
                     "今天敲满5次了，砖厂下班，明天凌晨4点刷新。"})
    target, only_bot = target_of()
    if target is None and only_bot:
        return done({"ok": True, "text":
                     "想敲我？砖我先没收了😏 机器人敲不晕，换个人敲。"})
    if target is None:
        target = next((p for p in ctx["prev_speakers"]
                       if p.get("uid") and h16(p["uid"]) != h16(uid)
                       and not p.get("bot")), None)
    if not target:
        return done({"ok": True, "text": "楼上没人可敲，@一个人再敲吧。"})
    if h16(target["uid"]) == h16(uid):
        return done({"ok": True, "text": "敲自己算什么本事，砖留着敲别人。"})
    if target.get("owner"):
        return done({"ok": True, "text":
                     f"【{brick[0]}】飞到一半拐弯了——群主有护体，敲不晕。"
                     "砖还在，换个人吧。"})
    u["inv"].remove(brick[0])
    u["last_knock"] = t
    u["knocks"] = u.get("knocks", 0) + 1
    roll = r.random() * 100
    dur = brick[5] + r.randint(0, brick[6] - brick[5])
    tname = target.get("name", "群友")
    if roll < brick[3]:
        crit = r.random() * 100 < CRIT_RATE
        secs = min(dur * 2 if crit else dur, MUTE_CAP)
        return done({"ok": True,
                     "text": append_sentence(f"{'💥暴击！' if crit else ''}{name}的{brick[1]}"
                             f"【{brick[0]}】敲晕了{tname}，{mute_text(secs)}。", hint),
                     "action": mute_action(target, secs)})
    if roll < brick[3] + brick[4]:
        secs = max(5, dur // 2)
        return done({"ok": True,
                     "text": append_sentence(f"😵失手了！{brick[0]}反弹回来，{name}自己被敲晕，"
                             f"{mute_text(secs)}。", hint),
                     "action": mute_action(
                         {"uid": uid, "raw_id": ctx.get("raw_id"), "name": name},
                         secs)})
    return done({"ok": True, "text":
                 f"啪！{name}的【{brick[0]}】敲在{tname}头上碎成了渣，"
                 "对方摸了摸头，毫发无伤。"})


def brick_step(ctx):
    """埋砖踩中检查：群里普通发言时由上层调用。埋砖者/机器人不踩，
    每条发言 35% 踩中，时长按砖档位减半；到期自动回埋砖者手里。"""
    if ctx["private"]:
        return {"ok": True, "text": ""}
    state = load_state()
    gkey, t = h16(ctx["group"]), now_ts()
    brec = state["buried"].get(gkey)
    if not brec:
        return {"ok": True, "text": ""}
    if brec.get("until", 0) <= t:
        owner = state["users"].setdefault(f"{gkey}:{brec['by_uid_hash']}", {})
        owner.setdefault("inv", []).append(brec["brick"])
        state["buried"].pop(gkey, None)
        save_state(state)
        return {"ok": True, "text": ""}
    if h16(ctx["uid"]) == brec["by_uid_hash"] or ctx.get("is_bot"):
        return {"ok": True, "text": ""}
    r = rng()
    if r.random() >= BURY_STEP_RATE:
        return {"ok": True, "text": ""}
    state["buried"].pop(gkey, None)
    brick = next(b for b in BRICK_TYPES if b[0] == brec["brick"])
    secs = max(3, r.randint(brick[5], brick[6]) // 2)
    save_state(state)
    mute_ok = ctx["mute_supported"]
    verb = f"禁言{fmt_dur(secs)}" if mute_ok else f"本来要禁言{fmt_dur(secs)}"
    hint = "" if mute_ok else "（当前平台/权限不支持真禁言，只记时长）"
    return {"ok": True,
            "text": append_sentence(f"🕳️ {ctx['name']}踩中了{brec['by_name']}埋的"
                    f"{brick[1]}【{brick[0]}】，被敲晕{verb}。", hint),
            "action": {"type": "mute", "target_uid": ctx["uid"],
                       "target_raw_id": ctx.get("raw_id") or ctx["uid"],
                       "target_name": ctx["name"], "secs": secs}}


def parse_people(raw, field):
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        emit({"ok": False, "error": f"{field} 不是合法 JSON。"})
    return data if isinstance(data, list) else []


def main():
    ap = JsonArgumentParser(description="闷砖玩法")
    ap.add_argument("cmd", help="闷砖/抽闷砖/敲闷砖/送闷砖/偷闷砖/抢闷砖/"
                                "合成闷砖/埋闷砖/我的闷砖/护砖符/step")
    ap.add_argument("--name", default="群友")
    ap.add_argument("--uid", required=True, help="稳定身份")
    ap.add_argument("--group", default=None, help="群标识，不带=私聊")
    ap.add_argument("--arg", default="", help="指定档位，如 金砖")
    ap.add_argument("--mentions-json", default="",
                    help='[{"uid":"u2","name":"阿珍","raw_id":"...","bot":false,"owner":false}]')
    ap.add_argument("--prev-json", default="",
                    help="上一位发言者列表（不 @ 敲楼上用），格式同 mentions")
    ap.add_argument("--raw-id", default=None, help="发言者平台原始 id（禁言 action 用）")
    ap.add_argument("--mute-supported", action="store_true",
                    help="桥接层能执行 mute action 时才传")
    ap.add_argument("--rule-break", action="store_true",
                    help="内部接口：指定用户打破次数/冷却，不要透传群文本")
    a = ap.parse_args()

    ctx = {"name": a.name, "uid": a.uid, "group": a.group,
           "private": not a.group, "rule_break": a.rule_break,
           "mute_supported": a.mute_supported, "raw_id": a.raw_id,
           "mentions": parse_people(a.mentions_json, "--mentions-json"),
           "prev_speakers": parse_people(a.prev_json, "--prev-json")}

    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    lock_f = open(STATE_PATH + ".lock", "a+")
    fcntl.flock(lock_f, fcntl.LOCK_EX)
    cmd = a.cmd.replace("萌砖", "闷砖").lstrip("/#")
    if cmd == "step":
        emit(brick_step(ctx))
    if cmd not in BRICK_CMDS:
        emit({"ok": False, "error": f"没这个闷砖指令「{cmd}」，发 /闷砖 看帮助"})
    emit(brick_cmd(cmd, ctx, a.arg))


if __name__ == "__main__":
    main()
