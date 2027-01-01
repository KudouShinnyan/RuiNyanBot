#!/usr/bin/env python3
"""Zenless Zone Zero showcase panel lookup by UID for QQ bot 锐喵.

Data: Enka.Network public ZZZ API (https://enka.network/api/zzz/uid/<uid>).
Only the public in-game showcase is read; no login/cookie involved.
Reference data: EnkaNetwork/API-docs store/zzz (avatars/weapons/equipments/
property/locs), cached locally for a week. Agent stats are computed locally
from base props + growth/promotion/core-enhancement (store formulas) plus
W-Engine and drive-disc props (approximate formulas from the same docs);
conditional set/weapon effects are not included, so numbers can differ
slightly from in-game. Local cache first: a fresh cached showcase is served
without network; a stale one is served when the API is unreachable.

Usage:
  zzz_panel.py <uid>              overview of showcase agents (text)
  zzz_panel.py <uid> <代理人名>    one agent: level/mindscape/core/skills,
                                  W-Engine and drive-disc stats (text)
Output: one JSON object {ok, text, characters?, source} or {ok:false, error}
"""
import json, math, os, sys, time, urllib.request, urllib.error
from collections import Counter, defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))
BASE = _HERE if os.path.isdir(os.path.join(_HERE, "data", "plugin")) else os.path.dirname(_HERE)  # 平铺(qq-bridge)/仓布局(core/)都认
CACHE = os.environ.get("ZZZ_PANEL_CACHE_DIR") or os.path.join(BASE, "data", "zzz")
os.makedirs(CACHE, exist_ok=True)
UA = {"User-Agent": "RuiMiaoQQBot/1.0 (personal QQ bot; zzz panel lookup)"}
ENKA_STORE = "https://raw.githubusercontent.com/EnkaNetwork/API-docs/master/store/zzz"

ELEM_ZH = {"Elec": "电", "Fire": "火", "Ice": "冰", "Physics": "物理",
           "Physical": "物理", "Ether": "以太", "Wind": "风",
           "FireFrost": "烈霜", "Aurora": "极光"}
PROF_ZH = {"Attack": "强攻", "Stun": "击破", "Anomaly": "异常",
           "Support": "支援", "Defense": "防护", "Rupture": "命破"}
CORE_ZH = ["未强化", "A", "B", "C", "D", "E", "F"]
SKILL_ZH = {0: "普攻", 1: "特殊技", 2: "闪避", 3: "终结技", 5: "核心技", 6: "支援技"}
# property id -> (中文名, 是否百分比)；百分比数值以万分比存（240 = 2.4%）
PROP_ZH = {
    11101: ("基础生命值", False), 11102: ("生命值%", True), 11103: ("生命值", False),
    12101: ("基础攻击力", False), 12102: ("攻击力%", True), 12103: ("攻击力", False),
    12201: ("冲击力", False), 12202: ("冲击力%", True),
    13101: ("基础防御力", False), 13102: ("防御力%", True), 13103: ("防御力", False),
    20101: ("暴击率", True), 20103: ("暴击率", True),
    21101: ("暴击伤害", True), 21103: ("暴击伤害", True),
    23101: ("穿透率", True), 23103: ("穿透率", True),
    23201: ("穿透值", False), 23203: ("穿透值", False),
    30501: ("能量自动回复", False), 30502: ("能量自动回复%", True),
    30503: ("能量自动回复", False),
    31201: ("异常精通", False), 31203: ("异常精通", False),
    31401: ("异常掌控", False), 31402: ("异常掌控%", True), 31403: ("异常掌控", False),
    31501: ("物理伤害加成", True), 31503: ("物理伤害加成", True),
    31601: ("火属性伤害加成", True), 31603: ("火属性伤害加成", True),
    31701: ("冰属性伤害加成", True), 31703: ("冰属性伤害加成", True),
    31801: ("电属性伤害加成", True), 31803: ("电属性伤害加成", True),
    31901: ("以太伤害加成", True), 31903: ("以太伤害加成", True),
    32303: ("风属性伤害加成", True),
}


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def cached_json(name, url, max_age=7 * 86400):
    path = os.path.join(CACHE, name)
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    try:
        data = json.loads(fetch(url))
    except Exception:
        if os.path.exists(path):  # 旧表也比没有强
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        raise
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)
    return data


def ref_data():
    avatars = cached_json("enka-avatars.json", f"{ENKA_STORE}/avatars.json")
    weapons = cached_json("enka-weapons.json", f"{ENKA_STORE}/weapons.json")
    equipments = cached_json("enka-equipments.json", f"{ENKA_STORE}/equipments.json")
    locs = {}
    try:
        locs = (cached_json("enka-locs.json", f"{ENKA_STORE}/locs.json")
                .get("zh-cn") or {})
    except Exception:
        locs = {}
    return avatars, weapons, equipments, locs


def fetch_panel(uid):
    """本地缓存秒回：ttl 内直接发缓存；过期查 Enka 并补本地；查不到退旧缓存。"""
    cache_path = os.path.join(CACHE, f"uid-{uid}.json")
    cached = None
    if os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                cached = json.load(f)
        except Exception:
            cached = None
    if cached and time.time() - cached.get("_fetched_at", 0) < max(60, cached.get("ttl", 60)):
        return cached, "enka(本地缓存)"
    try:
        data = json.loads(fetch(f"https://enka.network/api/zzz/uid/{uid}"))
    except Exception:
        if cached:
            when = time.strftime("%m-%d %H:%M", time.localtime(cached.get("_fetched_at", 0)))
            return cached, f"enka(旧缓存，{when}的数据)"
        raise
    if "PlayerInfo" not in data:
        raise RuntimeError(data.get("message") or "no PlayerInfo in response")
    data["_fetched_at"] = time.time()
    tmp = f"{cache_path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, cache_path)
    return data, "enka"


def fmt_prop(pid, value):
    name, is_pct = PROP_ZH.get(int(pid), (f"属性{pid}", False))
    if is_pct:
        return name, f"{value / 100:.1f}%"
    return name, f"{value:.0f}"


def disc_main_value(eq, equipments):
    """驱动盘主词条实际值（近似公式：基础值 × (1 + 等级 × 稀有度系数)）。"""
    main = (eq.get("MainPropertyList") or eq.get("MainStatList") or [None])[0]
    if not main:
        return None
    rarity = ((equipments.get("Items") or {}).get(str(eq.get("Id"))) or {}).get("Rarity", 4)
    scale = {4: 0.2, 3: 0.25, 2: 0.3}.get(rarity, 0.2)
    value = float(main.get("PropertyValue") or 0) * (1 + int(eq.get("Level") or 0) * scale)
    return int(main["PropertyId"]), value


def parse_agent(av, avatars, weapons, equipments, locs):
    cid = str(av.get("Id"))
    meta = avatars.get(cid) or {}
    name = locs.get(meta.get("Name") or "") or f"代理人{cid}"
    level = int(av.get("Level") or 0)
    promotion = int(av.get("PromotionLevel") or 0)
    mindscape = int(av.get("TalentLevel") or 0)  # 影画
    core = int(av.get("CoreSkillEnhancement") or 0)

    skills = {}
    for s in av.get("SkillLevelList") or []:
        idx = int(s.get("Index", -1))
        lv = int(s.get("Level") or 0)
        if mindscape >= 3:
            lv += 2
        if mindscape >= 5:
            lv += 2
        skills[idx] = lv

    # ---- 基础属性：BaseProps + 成长 + 晋升 + 核心强化（store 公式） ----
    props = defaultdict(float)
    for pid, val in (meta.get("BaseProps") or {}).items():
        props[int(pid)] += float(val or 0)
    for pid, val in (meta.get("GrowthProps") or {}).items():
        props[int(pid)] += math.floor(float(val or 0) * max(level - 1, 0) / 10000)
    prom_list = meta.get("PromotionProps") or []
    if 1 <= promotion <= len(prom_list):
        for pid, val in (prom_list[promotion - 1] or {}).items():
            props[int(pid)] += float(val or 0)
    core_list = meta.get("CoreEnhancementProps") or []
    if 0 <= core < len(core_list):
        for pid, val in (core_list[core] or {}).items():
            props[int(pid)] += float(val or 0)

    # ---- 音擎（近似公式） ----
    weapon = None
    w = av.get("Weapon") or {}
    if w.get("Id"):
        wmeta = weapons.get(str(w["Id"])) or {}
        wname = locs.get(wmeta.get("ItemName") or "") or f"音擎{w['Id']}"
        wlevel = int(w.get("Level") or 0)
        break_lv = int(w.get("BreakLevel") or 0)  # 改装（精炼）
        main = wmeta.get("MainStat") or {}
        if main.get("PropertyId"):
            props[int(main["PropertyId"])] += float(main.get("PropertyValue") or 0) * (
                1 + 0.1568166666666667 * wlevel + 0.8922 * break_lv)
        sec = wmeta.get("SecondaryStat") or {}
        sec_text = ""
        if sec.get("PropertyId"):
            sec_val = float(sec.get("PropertyValue") or 0) * (1 + 0.3 * break_lv)
            props[int(sec["PropertyId"])] += sec_val
            sname, sval = fmt_prop(sec["PropertyId"], sec_val)
            sec_text = f"{sname}{sval}"
        weapon = {"name": wname, "level": wlevel, "break": break_lv,
                  "phase": int(w.get("UpgradeLevel") or 1), "secondary": sec_text}

    # ---- 驱动盘 ----
    discs, suit_counts = [], Counter()
    for item in sorted(av.get("EquippedList") or [], key=lambda x: x.get("Slot") or 0):
        eq = item.get("Equipment") or {}
        suit_id = str(((equipments.get("Items") or {}).get(str(eq.get("Id"))) or {})
                      .get("SuitId") or "")
        if suit_id:
            suit_counts[suit_id] += 1
        main = disc_main_value(eq, equipments)
        if main:
            props[main[0]] += main[1]
        subs = []
        for p in eq.get("RandomPropertyList") or []:
            total = float(p.get("PropertyValue") or 0) * int(p.get("PropertyLevel") or 1)
            props[int(p["PropertyId"])] += total
            sname, sval = fmt_prop(p["PropertyId"], total)
            subs.append(f"{sname}{sval}")
        discs.append({"slot": item.get("Slot"), "level": int(eq.get("Level") or 0),
                      "main": (fmt_prop(*main) if main else None), "subs": subs})
    suits = []
    for suit_id, n in suit_counts.most_common():
        if n < 2:
            continue
        suit = (equipments.get("Suits") or {}).get(suit_id) or {}
        for pid, val in (suit.get("SetBonusProps") or {}).items():
            props[int(pid)] += float(val or 0)  # 2件套无条件属性
        sname = locs.get(suit.get("Name") or "") or f"套装{suit_id}"
        suits.append(f"{sname}{'4' if n >= 4 else '2'}件套")

    # ---- 面板汇总 ----
    def total(base_pid, pct_pid, flat_pid):
        return round(props[base_pid] * (1 + props[pct_pid] / 10000) + props[flat_pid])
    stats = {
        "生命值": total(11101, 11102, 11103),
        "攻击力": total(12101, 12102, 12103),
        "防御力": total(13101, 13102, 13103),
        "冲击力": round(props[12201] * (1 + props[12202] / 10000)),
        "暴击率": round((props[20101] + props[20103]) / 100, 1),
        "暴击伤害": round((props[21101] + props[21103]) / 100, 1),
        "异常精通": round(props[31201] + props[31203]),
        "异常掌控": round((props[31401] + props[31403]) * (1 + props[31402] / 10000)),
        "穿透率": round((props[23101] + props[23103]) / 100, 1),
        "穿透值": round(props[23201] + props[23203]),
        "能量自动回复": round((props[30501] + props[30503]) * (1 + props[30502] / 10000) / 100, 2),
    }
    for pid in (31503, 31603, 31703, 31803, 31903, 32303):
        if props[pid]:
            stats[PROP_ZH[pid][0]] = round(props[pid] / 100, 1)
    stats["双爆分"] = round(stats["暴击率"] * 2 + stats["暴击伤害"], 1)

    return {"id": cid, "name": name, "level": level, "mindscape": mindscape,
            "core": core,
            "element": "/".join(ELEM_ZH.get(e, e) for e in meta.get("ElementTypes") or []),
            "profession": PROF_ZH.get(meta.get("ProfessionType"), meta.get("ProfessionType") or ""),
            "skills": skills, "weapon": weapon, "discs": discs, "suits": suits,
            "stats": stats}


def overview_text(uid, player, parsed):
    lines = [f"UID {uid} · {player.get('Nickname', '')}（绳匠等级{player.get('Level', '?')}）"]
    if not parsed:
        lines.append("展示柜里没有公开的代理人。需要在游戏内把代理人放进展示柜"
                     "并开启公开详情，等几分钟再查。")
        return "\n".join(lines)
    lines.append("展示柜代理人：")
    for c in parsed:
        wname = c["weapon"]["name"] if c["weapon"] else "无音擎"
        lines.append(f"· {c['name']} Lv{c['level']} 影画{c['mindscape']} "
                     f"核心{CORE_ZH[min(c['core'], 6)]} {wname} "
                     f"双爆{c['stats']['暴击率']}/{c['stats']['暴击伤害']}")
    lines.append("想看谁的详细面板，发 /面板 绝区零 代理人名 就行。")
    return "\n".join(lines)


def agent_text(uid, player, c):
    s = c["stats"]
    skill_bits = "/".join(f"{SKILL_ZH.get(i, i)}{c['skills'].get(i, 0)}"
                          for i in (0, 1, 2, 3, 6, 5) if i in c["skills"])
    lines = [f"{c['name']} Lv{c['level']} 影画{c['mindscape']} · 核心强化"
             f"{CORE_ZH[min(c['core'], 6)]} · {c['element']}属性 {c['profession']}"
             f"（{player.get('Nickname', '')} UID {uid}）",
             f"技能：{skill_bits}"]
    if c["weapon"]:
        w = c["weapon"]
        lines.append(f"音擎：{w['name']} Lv{w['level']} 改装{w['break']}"
                     + (f"（{w['secondary']}）" if w["secondary"] else ""))
    if c["suits"]:
        lines.append("驱动盘：" + " + ".join(c["suits"]))
    bits = [f"生命{s['生命值']}", f"攻击{s['攻击力']}", f"防御{s['防御力']}",
            f"冲击{s['冲击力']}", f"暴击{s['暴击率']}%", f"暴伤{s['暴击伤害']}%",
            f"异常精通{s['异常精通']}", f"异常掌控{s['异常掌控']}",
            f"穿透率{s['穿透率']}%", f"穿透值{s['穿透值']}",
            f"回能{s['能量自动回复']}"]
    for k, v in s.items():
        if k.endswith("伤害加成"):
            bits.append(f"{k}{v}%")
    lines.append("面板：" + " ".join(bits) + f" 双爆分{s['双爆分']}")
    for d in c["discs"]:
        main = f"{d['main'][0]}{d['main'][1]}" if d["main"] else "无主词条"
        lines.append(f"· {d['slot']}号位 +{d['level']} {main}｜" + " ".join(d["subs"]))
    lines.append("（数据来自游戏内展示柜 Enka.Network，套装/音擎条件效果未计入）")
    return "\n".join(lines)


def main():
    if len(sys.argv) < 2 or not sys.argv[1].isdigit() or not (8 <= len(sys.argv[1]) <= 10):
        print(json.dumps({"ok": False, "error": "需要 8~10 位数字绝区零 UID"}, ensure_ascii=False))
        return
    uid = sys.argv[1]
    want = sys.argv[2] if len(sys.argv) > 2 else None
    if want:  # 别名走本地角色表
        try:
            with open(os.path.join(BASE, "data", "plugin", "zzz_characters.json"),
                      encoding="utf-8") as f:
                chars = (json.load(f).get("characters") or {})
            for name, rec in chars.items():
                if want == name or want in (rec.get("aliases") or []):
                    want = name
                    break
        except Exception:
            pass
    try:
        data, source = fetch_panel(uid)
    except Exception as e:
        print(json.dumps({"ok": False,
                          "error": f"查不到 UID {uid} 的绝区零展示柜（{e}）。请确认 UID 没输错，"
                                   "并在游戏内把代理人放进展示柜、开启公开详情，等几分钟再查。"},
                         ensure_ascii=False))
        return
    avatars, weapons, equipments, locs = ref_data()
    info = data.get("PlayerInfo") or {}
    player = (info.get("SocialDetail") or {}).get("ProfileDetail") or {}
    parsed = [parse_agent(av, avatars, weapons, equipments, locs)
              for av in (info.get("ShowcaseDetail") or {}).get("AvatarList") or []]
    if want:
        match = [c for c in parsed if want in c["name"] or c["name"] in want]
        if not match:
            cnames = "、".join(c["name"] for c in parsed) or "（展示柜为空）"
            print(json.dumps({"ok": False,
                              "error": f"展示柜里没有「{want}」，现在展示柜里是：{cnames}。"
                                       "把代理人放进游戏内展示柜并开启公开详情，等几分钟再查。"},
                             ensure_ascii=False))
            return
        c = match[0]
        print(json.dumps({"ok": True, "text": agent_text(uid, player, c),
                          "character": c["name"], "source": source}, ensure_ascii=False))
    else:
        print(json.dumps({"ok": True, "text": overview_text(uid, player, parsed),
                          "characters": [c["name"] for c in parsed], "source": source},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
