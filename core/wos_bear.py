#!/usr/bin/env python3
"""寒霜启示录（Whiteout Survival / 无尽冬日）熊坑（Bear Trap / Bear Hunt）配比计算器。

用法:
  python3 wos_bear.py --march 100000 --role leader
  python3 wos_bear.py --march 100000 --role joiner
  python3 wos_bear.py --march 100000 --role leader --stage gen3
  python3 wos_bear.py --march 100000 --ratio 1:2:7
  python3 wos_bear.py --list-stages
  python3 wos_bear.py --march 100000 --role leader --json

比例顺序一律: 盾兵 Infantry : 矛兵 Lancer : 射手 Marksman。
注意 1:1:8 = 10%/10%/80%; 1:1:98 是百分比写法 = 1%/1%/98%, 两者不是一回事。

数据来源(2026-12-16 检索核实, 社区攻略非官方数值):
  [1] Mobalyst Bear Trap guide
      https://mobalyst.com/whiteout-survival/guides/bear-trap-guide
      Gen1 车头 30/30/40; Gen4+ 10/10/80; 跟车仅 1 号位首个远征技能生效,
      Jessie/Jasser/Jeronimo 满级 +25% 全军伤害, Seo-yoon +25% 攻击。
  [2] Whiteout Survival Wiki (wosforge) Bear Hunt
      https://wiki.wosforge.org/wiki/Bear_Hunt
      按代车头: G1 3/3/4, G2 2/3/5, G3 1/2/7, G4-6 Reina 系 1/3/6 或 Mia 系 1/1/8,
      G7+ 1/1/8, G9+ 另有激进 1/1/98。
  [3] TapTap 无尽冬日《萌新必备快速通道（打熊篇）》(中文)
      https://www.taptap.cn/moment/671497141952185512
      车身(跟车)理想 1/2/7, 前期弓兵少时 1/4/5; 车头 G1 3/3/4, G2 2/3/5,
      G3 1/2/7, G4-6 1/3/6(Reina/玲奈系), G7 1/1/8。
  [4] A Jack Of Bear Trap Guide / WSCO Formation Guide / WOS Forge
      https://www.ajackof.com/games/whiteout-survival-wos/whiteout-survival-bear-trap-guide/
      https://www.whiteoutsurvival-community.com/tools/wiki/events/formation-guide-wsco.html
      https://wosforge.com/en/whiteout-survival-bear-hunt-guide
      车头 1/1/8(10/10/80) 为通行基线; 跟车英文站多推 0/0/100 全射手。
      —— 与 [3] 中文站跟车 1/2/7 存在分歧, 本脚本默认跟车用全射手,
         用 --stage gen3 可切中文站 1/2/7, 以自己盟规/战报为准。
  [5] Astris / Ton 熊坑策略(争议点)
      https://blog.astris.kr/en/posts/de10cdea-1098-472c-aaed-f18f6fc592da
      称纯 100% 射手(车头)可能受罚、需留少量盾矛, 机制有争议未定论;
      后期高练度有 1%/1%/98% 打法。

未核实(不要当结论):
  - 没有查到按 T10/T11 兵阶或火晶 FC 等级直接分档的官方/通行比例表。
    已知仅: 代数越高射手占比越高; Mia 火晶3、玲奈(Reina)矛兵火晶5(偏 30% 矛,
    即 1/3/6)、Lynn 偏重射手(1/1/8)等英雄/火晶技能会改变最优比[2][3]。
    T11/FC 本身不自动等于该上 1/1/98, 射手存量不够填多队时反而掉总伤[4]。
  - 跟车全射手 vs 1/2/7 孰优无统一结论(见上分歧), 建议同车头各测一轮看战报。
"""
import argparse
import json
import sys

# stage -> {role: (ratio tuple, 说明)}
STAGES = {
    "gen1": {
        "label": "1代(新区前期)",
        "leader": ((3, 3, 4), "车头 3/3/4: 尼莫/娜塔莉亚+茉莉+巴希提[2][3]; Mobalyst 同为 30/30/40[1]"),
        "joiner": ((1, 4, 5), "跟车 1/4/5: 中文站前期弓兵少时车身比[3]; 英文站则推全射手[4], 有分歧"),
    },
    "gen2": {
        "label": "2代",
        "leader": ((2, 3, 5), "车头 2/3/5: 尼莫+菲兰德+阿隆索[2][3]"),
        "joiner": ((1, 2, 7), "跟车 1/2/7: 中文站车身理想比(3代起弓兵多, 2代过渡)[3]; 英文站推全射手[4]"),
    },
    "gen3": {
        "label": "3代",
        "leader": ((1, 2, 7), "车头 1/2/7: 娜塔莉亚/尼莫+米娅+阿隆索[2][3]"),
        "joiner": ((1, 2, 7), "跟车 1/2/7: 中文站车身理想比[3]; 英文站推全射手 0/0/100[4], 有分歧"),
    },
    "gen4": {
        "label": "4-6代(Mia系)",
        "leader": ((1, 1, 8), "车头 1/1/8: Mia+Lynn 系[2]; 若用玲奈/Reina 系则是 1/3/6, 用 --ratio 1:3:6[2][3]"),
        "joiner": ((0, 0, 100), "跟车全射手 0/0/100[4]; 中文站仍有 1/2/7 说法[3], 以盟规为准"),
    },
    "reina": {
        "label": "4-6代(玲奈/Reina系)",
        "leader": ((1, 3, 6), "车头 1/3/6: 尼莫+玲奈+阿隆索/格温/韦恩, 玲奈3技能+矛兵火晶5偏重矛[2][3]"),
        "joiner": ((0, 0, 100), "跟车全射手 0/0/100[4]; 中文站 1/2/7 说法见 --stage gen3[3]"),
    },
    "gen7": {
        "label": "7代+",
        "leader": ((1, 1, 8), "车头 1/1/8(10/10/80): 尼莫/赫克托+米娅+布拉德利起通行基线[1][2][3][4]"),
        "joiner": ((0, 0, 100), "跟车全射手 0/0/100[4]"),
    },
    "late": {
        "label": "9代+/后期激进(射手存量充足才用)",
        "leader": ((1, 1, 98), "车头 1/1/98 即 1%/1%/98%: G9+ 激进版, 非通用, 射手不够填多队会掉总伤[2][4][5]"),
        "joiner": ((0, 0, 100), "跟车全射手 0/0/100[4]; 纯射手是否受罚有争议[5], 看战报"),
    },
}
# 别名
STAGES["early"] = STAGES["gen1"]
STAGES["mid"] = STAGES["gen3"]

DEFAULT = {
    "leader": ((1, 1, 8), "默认车头 1/1/8(10/10/80) 通行基线[1][4]; 新区/低代别直接抄, 用 --stage gen1/gen2/gen3"),
    "joiner": ((0, 0, 100), "默认跟车全射手 0/0/100[4]; 中文站 1/2/7 见 --stage gen3, 有分歧以盟规/战报为准"),
}

NOTES = {
    "leader": [
        "车头三英雄的全部远征技能+自身属性都生效, 高练度账号才开车; 盾/矛/射各一英雄。",
        "熊不还手, 只看攻击/杀伤, 所以越后期越堆射手; 但留少量盾矛触发英雄技能(如米娅需矛兵在场)。",
        "代差/火晶: 无按 T10/T11、FC 分档的核实比例表(未核实); 玲奈系偏 1/3/6、Mia+Lynn 系偏 1/1/8。",
    ],
    "joiner": [
        "跟车只生效 1 号位(最左)英雄的首个远征技能, 2/3 号位只加带兵量; 全车取等级最高的 4 个跟车技能。",
        "1 号位优先 Jessie(杰西)/Jasser(杰塞尔)/Jeronimo(尼莫, 不开车时)满级 +25% 全军伤害, 或 Seo-yoon(书允) +25% 攻击; 技能没练满可能被挤出前 4。",
        "别带首技能对伤害无用的英雄占 1 号位, 宁可不带英雄; 具体名单以盟规和集结小黄旗生效技能为准。",
    ],
}


def parse_ratio(text):
    parts = text.replace("/", ":").replace(",", ":").split(":")
    if len(parts) != 3:
        raise ValueError(f"比例格式应为 盾:矛:射, 如 1:1:8, 收到: {text!r}")
    try:
        vals = tuple(float(p) for p in parts)
    except ValueError:
        raise ValueError(f"比例里有非数字: {text!r}")
    if any(v < 0 for v in vals) or sum(vals) <= 0:
        raise ValueError(f"比例不能为负且总和须大于 0: {text!r}")
    return vals


def split_march(march, ratio):
    """按比例分兵, 最大余数法保证三者之和恰好等于 march。"""
    total = sum(ratio)
    raw = [march * r / total for r in ratio]
    counts = [int(x) for x in raw]
    remain = march - sum(counts)
    order = sorted(range(3), key=lambda i: raw[i] - counts[i], reverse=True)
    for i in order[:remain]:
        counts[i] += 1
    return counts


def fmt_ratio(ratio):
    def f(v):
        return str(int(v)) if float(v).is_integer() else str(v)
    return ":".join(f(v) for v in ratio)


def main(argv=None):
    p = argparse.ArgumentParser(description="寒霜启示录熊坑配比计算器(盾:矛:射)")
    p.add_argument("--march", type=int, default=100000, help="行军带兵量(默认 100000)")
    p.add_argument("--role", choices=["leader", "joiner"], default="leader",
                   help="leader=车头(集结发起者), joiner=跟车/车身")
    p.add_argument("--ratio", help="自定义比例 盾:矛:射, 如 1:1:8 / 1:2:7 / 0:0:100 / 1:1:98")
    p.add_argument("--stage", choices=sorted(STAGES), help="阶段预设(见 --list-stages)")
    p.add_argument("--list-stages", action="store_true", help="列出全部阶段预设与出处")
    p.add_argument("--json", action="store_true", help="输出 JSON(供机器人调用)")
    args = p.parse_args(argv)

    if args.list_stages:
        for key in ["gen1", "gen2", "gen3", "gen4", "reina", "gen7", "late"]:
            s = STAGES[key]
            print(f"{key:6s} {s['label']}")
            print(f"       车头 {fmt_ratio(s['leader'][0])}  {s['leader'][1]}")
            print(f"       跟车 {fmt_ratio(s['joiner'][0])}  {s['joiner'][1]}")
        print("别名: early=gen1, mid=gen3")
        return 0

    if args.march <= 0:
        p.error("--march 须为正整数")

    if args.ratio:
        try:
            ratio = parse_ratio(args.ratio)
        except ValueError as e:
            p.error(str(e))
        source = "自定义比例(用户指定, 出处自负; 通行比见 --list-stages)"
        stage_label = args.stage or "custom"
    elif args.stage:
        ratio, source = STAGES[args.stage][args.role]
        stage_label = f"{args.stage}({STAGES[args.stage]['label']})"
    else:
        ratio, source = DEFAULT[args.role]
        stage_label = "default"

    inf, lan, mar = split_march(args.march, ratio)
    role_cn = "车头" if args.role == "leader" else "跟车"
    total_r = sum(ratio)
    pct = [100.0 * r / total_r for r in ratio]

    if args.json:
        print(json.dumps({
            "march": args.march, "role": args.role, "stage": stage_label,
            "ratio": fmt_ratio(ratio),
            "infantry": inf, "lancer": lan, "marksman": mar,
            "percent": [round(x, 2) for x in pct],
            "source": source, "notes": NOTES[args.role],
        }, ensure_ascii=False))
        return 0

    print(f"熊坑配比 | {role_cn} | 阶段 {stage_label} | 带兵 {args.march:,}")
    print(f"比例 盾:矛:射 = {fmt_ratio(ratio)}  ({pct[0]:.1f}% / {pct[1]:.1f}% / {pct[2]:.1f}%)")
    print(f"  盾兵 Infantry : {inf:,}")
    print(f"  矛兵 Lancer   : {lan:,}")
    print(f"  射手 Marksman : {mar:,}")
    print(f"出处: {source}")
    print("注意:")
    for n in NOTES[args.role]:
        print(f"  - {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
