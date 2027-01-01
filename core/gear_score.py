#!/usr/bin/env python3
"""装备评分（原神圣遗物 / 星铁遗器 / 绝区零驱动盘）for QQ bot 锐喵.

副词条加权评分：权重按游戏 + 角色定位（archetype）出表，角色定位先查
显式覆盖表，再按本地角色数据（data/plugin/<game>_characters.json 的
元素/命途/职业）推断，推断不出用通用输出表。速度、能量回复这类
阈值词条不线性计分：按档位给分，够档多给、超档边际递减，避免
「速度堆满分最高」的误导。崩坏三圣痕/武器体系不同，不硬套评分。

评分只适合同部位、同主词条之间横向比较；跨部位/跨主词条/跨角色
比分数没有意义，输出里会明说。

Usage:
  gear_score.py score --game genshin --character 胡桃 --slot 生之花 \
      --main 生命值 --subs 暴击率7.8,暴击伤害15.6,生命值%9.3,攻击力%5.3
  gear_score.py score --game starrail --character 黄泉 --slot 脚部 \
      --main 速度 --subs 暴击率5.8,暴击伤害11.6,攻击力%7.8,速度4
  gear_score.py score --game zzz --character 艾莲 --slot 4号位 \
      --main 暴击率 --subs 暴击伤害9.6,攻击力%6,穿透值18,生命值%3
  gear_score.py score --game bh3 --character 琪亚娜   # 不评分，明说原因
Output: one JSON object {ok, text, score?, grade?} or {ok:false, error}
"""
import argparse, json, os, re, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
BASE = _HERE if os.path.isdir(os.path.join(_HERE, "data", "plugin")) else os.path.dirname(_HERE)  # 平铺(qq-bridge)/仓布局(core/)都认

GAME_NAME = {"genshin": "原神", "starrail": "星铁", "zzz": "绝区零", "bh3": "崩坏三"}

# 副词条权重：每 1 单位（% 词条按百分点、固定值按点数）的分数。
# 双爆按 暴击率×2 + 暴击伤害 的通行口径定锚，其余按定位相对价值折算。
ARCHETYPES = {
    "crit_dps": {  # 双爆输出（原神/星铁/绝区零强攻通用）
        "暴击率": 2.0, "暴击伤害": 1.0, "攻击力%": 1.0, "攻击力": 0.06,
        "生命值%": 0.3, "生命值": 0.01, "防御力%": 0.2, "防御力": 0.04,
        "元素精通": 0.25, "击破特攻": 0.4, "效果命中": 0.3, "效果抵抗": 0.15,
        "异常精通": 0.3, "穿透值": 0.5, "穿透率": 1.0, "冲击力": 0.3,
        "异常掌控": 0.3,
    },
    "hp_dps": {  # 生命转模输出（胡桃/夜兰/那维莱特等）
        "暴击率": 2.0, "暴击伤害": 1.0, "生命值%": 1.0, "生命值": 0.03,
        "攻击力%": 0.4, "攻击力": 0.03, "元素精通": 0.4,
        "防御力%": 0.1, "防御力": 0.02,
    },
    "def_dps": {  # 防御转模（荒泷一斗/阿贝多/云堇等）
        "暴击率": 2.0, "暴击伤害": 1.0, "防御力%": 1.0, "防御力": 0.08,
        "攻击力%": 0.4, "攻击力": 0.03, "生命值%": 0.2, "生命值": 0.01,
        "元素精通": 0.2,
    },
    "em_dps": {  # 精通/异常输出（妮露/久岐忍/绝区零异常）
        "元素精通": 0.6, "异常精通": 0.8, "攻击力%": 0.8, "攻击力": 0.05,
        "暴击率": 1.2, "暴击伤害": 0.6, "生命值%": 0.5, "生命值": 0.02,
        "防御力%": 0.2, "防御力": 0.03, "穿透值": 0.4, "异常掌控": 0.5,
        "击破特攻": 0.5,
    },
    "break_dps": {  # 击破（星铁击破队/绝区零击破）
        "击破特攻": 1.0, "冲击力": 0.8, "攻击力%": 0.8, "攻击力": 0.05,
        "暴击率": 0.8, "暴击伤害": 0.4, "生命值%": 0.3, "生命值": 0.01,
        "防御力%": 0.3, "防御力": 0.04, "效果命中": 0.4,
        "异常精通": 0.4, "穿透值": 0.4,
    },
    "support": {  # 辅助/治疗/护盾：生存与功能词条优先，双爆不值钱
        "生命值%": 0.9, "生命值": 0.025, "防御力%": 0.7, "防御力": 0.06,
        "攻击力%": 0.5, "攻击力": 0.03, "效果命中": 0.6, "效果抵抗": 0.4,
        "击破特攻": 0.4, "暴击率": 0.6, "暴击伤害": 0.3,
        "元素精通": 0.3, "异常精通": 0.3, "冲击力": 0.4, "穿透值": 0.2,
    },
}
ARCHETYPE_ZH = {"crit_dps": "双爆输出", "hp_dps": "生命转模输出",
                "def_dps": "防御转模输出", "em_dps": "精通/异常输出",
                "break_dps": "击破", "support": "辅助/生存"}

# 显式覆盖：转模/特殊定位角色（其余按本地角色数据推断）
CHARACTER_ARCHETYPE = {
    "胡桃": "hp_dps", "夜兰": "hp_dps", "那维莱特": "hp_dps", "芙宁娜": "hp_dps",
    "妮露": "em_dps", "久岐忍": "em_dps", "纳西妲": "em_dps",
    "荒泷一斗": "def_dps", "阿贝多": "def_dps", "云堇": "def_dps",
    "钟离": "support", "心海": "support", "白术": "support",
    "流萤": "break_dps", "波提欧": "break_dps", "乱破": "break_dps",
    "阮·梅": "support", "花火": "support", "知更鸟": "support",
    "藿藿": "support", "符玄": "support", "砂金": "support",
    "安比": "break_dps", "珂蕾妲": "break_dps", "莱卡恩": "break_dps",
    "简": "em_dps", "格莉丝": "em_dps", "柏妮思": "em_dps", "雅": "em_dps",
    "妮可": "support", "丽娜": "support", "苍角": "support", "凯撒": "support",
}

# 阈值词条：(档位门槛, 该档累计分)；档内线性补、超最高档边际按 0.2 分/单位递减，
# 不让速度/充能靠堆量刷分。门槛按单件副词条常见堆叠量级定。
THRESHOLD_STATS = {
    "速度": [(2, 3.0), (4, 7.0), (6, 11.0), (9, 14.0), (12, 16.0)],
    "能量回复效率": [(3, 3.0), (5.8, 6.0), (8.7, 8.0)],
    "元素充能效率": [(5.5, 3.0), (11, 6.0), (16.5, 8.0), (22, 9.0)],
    "能量自动回复": [(0.06, 3.0), (0.12, 6.0)],
}
THRESHOLD_OVER = 0.2  # 超档后每单位边际分


def threshold_score(stat, value):
    tiers = THRESHOLD_STATS[stat]
    score, prev_v, prev_s = 0.0, 0.0, 0.0
    for gate, tier_score in tiers:
        if value >= gate:
            score, prev_v, prev_s = tier_score, gate, tier_score
        else:
            # 档内按比例补，避免差 0.1 就少一整档
            score = prev_s + (tier_score - prev_s) * (value - prev_v) / (gate - prev_v)
            return round(score, 1)
    return round(score + (value - prev_v) * THRESHOLD_OVER, 1)


def infer_archetype(game, character):
    if character in CHARACTER_ARCHETYPE:
        return CHARACTER_ARCHETYPE[character], "显式表"
    try:
        with open(os.path.join(BASE, "data", "plugin", f"{game}_characters.json"),
                  encoding="utf-8") as f:
            chars = json.load(f).get("characters") or {}
    except Exception:
        chars = {}
    rec = chars.get(character)
    if not rec:  # 别名反查
        for name, r in chars.items():
            if character in (r.get("aliases") or []):
                rec = r
                break
    basic = " ".join(rec.get("basic") or []) if rec else ""
    if any(k in basic for k in ("丰饶", "存护", "同谐", "支援", "防护")):
        return "support", "本地角色数据"
    if any(k in basic for k in ("击破",)):
        return "break_dps", "本地角色数据"
    if any(k in basic for k in ("异常",)):
        return "em_dps", "本地角色数据"
    return "crit_dps", "通用输出表" if not rec else "本地角色数据"


def parse_subs(text):
    subs = []
    for part in re.split(r"[,，、\s]+", (text or "").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(.+?)(-?\d+(?:\.\d+)?)(%?)", part)
        if not m:
            raise ValueError(f"副词条「{part}」没看懂，写法如 暴击率7.8,暴击伤害15.6")
        name, value, pct = m.group(1), float(m.group(2)), m.group(3)
        if pct and not name.endswith("%") and name not in THRESHOLD_STATS:
            name += "%"
        subs.append((name, value))
    return subs


def grade_of(score):
    # 单件副词条满强化量级：双爆件约 35~45 分为顶级，按此定档（仅同部位同主词条可比）
    for gate, grade in ((38, "S"), (30, "A"), (22, "B"), (14, "C")):
        if score >= gate:
            return grade
    return "D"


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


def cmd_score(args):
    if args.game == "bh3":
        emit({"ok": True, "game": "bh3", "score": None,
              "text": "崩坏三不套装备评分：圣痕是套装效果+词缀洗练的体系，"
                      "和原神/星铁/绝区零的副词条加权不是一回事，硬套分数只会误导。"
                      "看圣痕先看套装是否成型、词缀是否对口（攻击/暴击/对应伤害），"
                      "具体配装发 /攻略 崩坏三 角色名。"})
    if not args.subs:
        emit({"ok": False, "error": "要带副词条，比如 --subs 暴击率7.8,暴击伤害15.6,生命值%9.3,攻击力%5.3"})
    try:
        subs = parse_subs(args.subs)
    except ValueError as e:
        emit({"ok": False, "error": str(e)})
    if not (1 <= len(subs) <= 6):
        emit({"ok": False, "error": "副词条应是 1~6 条"})
    archetype, how = infer_archetype(args.game, args.character or "")
    weights = ARCHETYPES[archetype]
    lines, total, unknown = [], 0.0, []
    for name, value in subs:
        if name in THRESHOLD_STATS:
            pts = threshold_score(name, value)
            lines.append(f"· {name}{value:g} → {pts} 分（阈值词条按档计分，不线性堆）")
        elif name in weights:
            pts = round(value * weights[name], 1)
            lines.append(f"· {name}{value:g} × 权重{weights[name]} → {pts} 分")
        else:
            unknown.append(name)
            pts = 0.0
            lines.append(f"· {name}{value:g} → 0 分（{ARCHETYPE_ZH[archetype]}表里不计这个词条）")
        total += pts
    total = round(total, 1)
    grade = grade_of(total)
    head = (f"{GAME_NAME[args.game]}装备评分"
            + (f"（{args.character}，{ARCHETYPE_ZH[archetype]}权重·{how}）" if args.character
               else f"（{ARCHETYPE_ZH[archetype]}权重）")
            + (f" {args.slot}" if args.slot else "")
            + (f" 主词条{args.main}" if args.main else "")
            + f"：{total} 分（{grade} 档）")
    text = "\n".join([head] + lines + [
        "注意：这分只适合同部位、同主词条之间横向比较；跨部位/跨主词条/"
        "跨角色比分数没有意义。速度、充能按档位计分，够档后边际递减。"])
    emit({"ok": True, "game": args.game, "character": args.character,
          "archetype": archetype, "score": total, "grade": grade, "text": text})


def main():
    parser = argparse.ArgumentParser(description="装备评分（原神/星铁/绝区零，崩三不硬套）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score", help="副词条加权评分")
    s.add_argument("--game", choices=sorted(GAME_NAME), default="genshin")
    s.add_argument("--character", default="")
    s.add_argument("--slot", default="")
    s.add_argument("--main", default="")
    s.add_argument("--subs", default="")
    s.set_defaults(func=cmd_score)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
