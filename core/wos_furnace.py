#!/usr/bin/env python3
"""寒霜启示录(Whiteout Survival)熔炉/火晶升级材料计算器。

数据: data/wos_furnace.json (wostools.net / wiki.wosforge.org / clashhaven 交叉核对, 2026-12-16)
仅熔炉本体材料, 不含前置建筑(大使馆/兵营/研究中心等); 时间为基础建造时间。

用法:
  python3 wos_furnace.py --from 25 --to 30
  python3 wos_furnace.py --fc-from 1 --fc-to 5        # FC1 -> FC5 (fc-from 0 = 30级)
  python3 wos_furnace.py --from 28 --to FC3           # 普通级与火晶可混搭; 也支持 30-2 / FC2-3 等小步
  python3 wos_furnace.py --from 25 --to 30 --have meat=500M,wood=5亿,coal=100M,iron=20M
  python3 wos_furnace.py --fc-from 0 --fc-to 10 --have fc=3000,rfc=100 --detail
  python3 wos_furnace.py --from 25 --to 30 --json     # 机器可读输出(供机器人接入)
  python3 wos_furnace.py --reach --from FC3-2 --have meat=10亿,wood=8亿,coal=2亿,iron=5000万,fc=3000,rfc=100
      # 反向: 报当前阶段+现有材料, 逐小步扣, 算能升到哪、卡在哪种材料(没报的材料按0算)
  加 --convert-rfc: 精炼火晶不足时用库存火晶在晶体实验室超级精炼兑换补足(期望值折算,
      优先每周最便宜档; 正向/--reach 都支持; 默认不开)
库存键: meat/肉 wood/木 coal/煤 iron/铁 fc/火晶 rfc/精炼火晶; 数值支持 K/M/B/万/亿 后缀。
"""
import argparse, json, math, os, re, sys

DATA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "wos_furnace.json")
RES = [("meat", "肉"), ("wood", "木"), ("coal", "煤"), ("iron", "铁"),
       ("fire_crystal", "火晶"), ("refined_fire_crystal", "精炼火晶")]
ALIASES = {"meat": "meat", "肉": "meat", "wood": "wood", "木": "wood", "coal": "coal", "煤": "coal",
           "iron": "iron", "铁": "iron", "fc": "fire_crystal", "火晶": "fire_crystal",
           "rfc": "refined_fire_crystal", "精炼": "refined_fire_crystal", "精炼火晶": "refined_fire_crystal"}


def load_stages():
    with open(DATA_PATH, encoding="utf-8") as f:
        data = json.load(f)
    stages = data["levels"] + data["fc_steps"]  # 有序: 1..30, 30-1..30-4, FC1, FC1-1..FC10
    return data, stages


def norm(token):
    t = str(token).strip().upper().replace(" ", "")
    if re.fullmatch(r"\d+", t):
        return str(int(t))
    return t  # 30-1 / FC1 / FC1-3


def fmt(n):
    if n >= 100_000_000:
        return f"{n:,} ({n/1e8:.2f}亿)"
    if n >= 10_000:
        return f"{n:,} ({n/1e4:.1f}万)"
    return f"{n:,}"


def fmt_time(sec):
    d, rem = divmod(int(sec), 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = [f"{d}天"] if d else []
    if h:
        parts.append(f"{h}小时")
    if m and not d:
        parts.append(f"{m}分")
    if s and not d and not h and not m:
        parts.append(f"{s}秒")
    return "".join(parts) or "0"


def parse_amount(s):
    s = str(s).strip().replace(",", "").replace("_", "")
    mult = 1
    for suf, m in [("亿", 10**8), ("万", 10**4), ("B", 10**9), ("M", 10**6), ("K", 10**3)]:
        if s.upper().endswith(suf):
            mult, s = m, s[: -len(suf)]
            break
    return int(round(float(s) * mult))


def parse_have(items):
    have = {}
    for item in items or []:
        for pair in item.split(","):
            if not pair.strip():
                continue
            if "=" not in pair:
                sys.exit(f"库存格式不对: {pair!r}, 应为 meat=500M 这种")
            k, v = pair.split("=", 1)
            key = ALIASES.get(k.strip().lower()) or ALIASES.get(k.strip())
            if not key:
                sys.exit(f"不认识的库存键: {k!r} (可用 meat/wood/coal/iron/fc/rfc 或 肉/木/煤/铁/火晶/精炼火晶)")
            have[key] = parse_amount(v)
    return have


# 晶体实验室超级精炼: 火晶换精炼火晶, 概率产出, 按周分档, 每周上限100次, 周一UTC重置
# (wiki.wosforge.org Crystal Laboratory + 社区攻略, 2026-12-16 查证)
# 每档: (每周次数, 每次火晶, 每次期望产精炼)。第一档每天第一次半价:
# 摊开7天做满20次共 7*10+13*20=330 火晶, 期望产约29精炼。
RFC_TIERS = [(20, 20, 1.45), (20, 50, 2.15), (20, 100, 3.2),
             (20, 130, 3.45), (20, 160, 3.7)]


def _tier1_cost(attempts):
    """第一档 attempts 次的火晶成本(摊开多周, 每周前7次按每日首抽半价10算)。"""
    cost = 0
    left = attempts
    while left > 0:
        a = min(20, left)
        cost += min(7, a) * 10 + max(0, a - 7) * 20
        left -= a
    return cost


def plan_convert_cheap(need_rfc):
    """只用每周最便宜档(前20次)换 need_rfc 精炼: 期望口径。"""
    if need_rfc <= 0:
        return {"need_rfc": 0, "attempts": 0, "fc_cost": 0,
                "expected_yield": 0, "weeks": 0}
    attempts = math.ceil(need_rfc / RFC_TIERS[0][2])
    return {"need_rfc": need_rfc, "attempts": attempts,
            "fc_cost": _tier1_cost(attempts),
            "expected_yield": round(attempts * RFC_TIERS[0][2], 1),
            "weeks": math.ceil(attempts / 20)}


def plan_convert_rush(need_rfc):
    """赶时间口径: 每周从便宜档往贵档用满(上限100次/周), 最少几周换够。"""
    if need_rfc <= 0:
        return {"need_rfc": 0, "attempts": 0, "fc_cost": 0,
                "expected_yield": 0, "weeks": 0}
    got, cost, attempts, weeks = 0.0, 0, 0, 0
    while got < need_rfc:
        weeks += 1
        for ti, (cap, price, y) in enumerate(RFC_TIERS):
            if got >= need_rfc:
                break
            a = min(cap, math.ceil((need_rfc - got) / y))
            cost += _tier1_cost(a) if ti == 0 else a * price
            attempts += a
            got += a * y
    return {"need_rfc": need_rfc, "attempts": attempts, "fc_cost": cost,
            "expected_yield": round(got, 1), "weeks": weeks}


def convert_summary(need_rfc):
    cheap = plan_convert_cheap(need_rfc)
    rush = plan_convert_rush(need_rfc)
    return {"need_rfc": need_rfc, "cheap": cheap, "rush": rush,
            "note": "超级精炼概率产出, 以上为期望值非保证; 每周档位周一UTC重置, 上限100次/周"}


def print_convert_lines(conv, indent="  "):
    c, r = conv["cheap"], conv["rush"]
    print(f"{indent}精炼火晶不足 {fmt(conv['need_rfc'])}, 按期望用火晶兑换补足"
          f"(概率产出, 期望值非保证):")
    print(f"{indent}  只用便宜档(每周前20次): 约 {fmt(c['fc_cost'])} 火晶"
          f"(约{c['attempts']}次, 期望产约{c['expected_yield']}精炼), 大约 {c['weeks']} 周")
    if r["weeks"] < c["weeks"]:
        print(f"{indent}  赶时间用满档位: 最少约 {r['weeks']} 周, "
              f"但要约 {fmt(r['fc_cost'])} 火晶(约{r['attempts']}次)")


def run_reach(args, stages, i, frm):
    """反向: 从 frm 逐小步扣库存, 任一材料不够就停。没报的材料按 0 算。"""
    have = parse_have(args.have)
    unreported = [zh for k, zh in RES if k not in have]
    remaining = {k: have.get(k, 0) for k, _ in RES}
    consumed = {k: 0 for k, _ in RES}
    total_time = 0
    reached_i = i
    blocked = []          # 下一步卡住的材料: [{key, zh, need, have, short}]
    next_level = None
    conv_fc_total = 0     # --convert-rfc 累计用掉的火晶(期望口径)
    conv_rfc_total = 0.0  # 累计期望换到的精炼
    conv_need_total = 0   # 累计靠兑换补的精炼缺口
    conv_attempts_total = 0  # 累计兑换次数(增量计价, 半价/档位不因分步重置)
    for s in stages[i + 1:]:
        short = [(k, zh, s[k] - remaining[k]) for k, zh in RES if s[k] > remaining[k]]
        # 精炼不足但其他材料都够时, 可用剩余火晶兑换补足(期望折算)
        conv = None
        if args.convert_rfc and short:
            others = [x for x in short if x[0] != "refined_fire_crystal"]
            rfc_short = next((d for k, _, d in short
                              if k == "refined_fire_crystal"), 0)
            if rfc_short and not others:
                plan = plan_convert_cheap(rfc_short)
                # 增量计价: 接续此前兑换次数, 每日半价/每周档位不分步重置
                plan["fc_cost"] = (_tier1_cost(conv_attempts_total + plan["attempts"])
                                   - _tier1_cost(conv_attempts_total))
                fc_avail = remaining["fire_crystal"] - s["fire_crystal"]
                if plan["fc_cost"] <= fc_avail:
                    conv = plan
                else:
                    next_level = s["level"]
                    blocked = [{"key": "refined_fire_crystal", "name": "精炼火晶",
                                "need": s["refined_fire_crystal"],
                                "have": round(remaining["refined_fire_crystal"], 1),
                                "short": round(rfc_short, 1),
                                "convert_fc_need": plan["fc_cost"],
                                "fc_available_for_convert": max(0, fc_avail)}]
                    break
        if short and not conv:
            next_level = s["level"]
            blocked = [{"key": k, "name": zh, "need": s[k],
                        "have": remaining[k], "short": d} for k, zh, d in short]
            break
        if conv:
            remaining["fire_crystal"] -= conv["fc_cost"]
            consumed["fire_crystal"] += conv["fc_cost"]
            remaining["refined_fire_crystal"] += conv["expected_yield"]
            conv_fc_total += conv["fc_cost"]
            conv_attempts_total += conv["attempts"]
            conv_rfc_total += conv["expected_yield"]
            conv_need_total = round(conv_need_total + conv["need_rfc"], 1)
        for k, _ in RES:
            remaining[k] -= s[k]
            consumed[k] += s[k]
        total_time += s["time_seconds"]
        reached_i += 1
    conv_summary = convert_summary(conv_need_total) if conv_need_total else None
    if conv_summary:
        conv_summary["actual_fc_spent"] = conv_fc_total
        conv_summary["actual_expected_yield"] = round(conv_rfc_total, 1)
    remaining["refined_fire_crystal"] = round(remaining["refined_fire_crystal"], 1)
    reached = stages[reached_i]["level"]
    steps = reached_i - i
    unverified = [s for s in stages[i + 1: reached_i + 1] if not s.get("verified", True)]

    if args.json:
        print(json.dumps({
            "mode": "reach", "from": frm, "reached": reached, "steps": steps,
            "maxed": next_level is None, "next_level": next_level,
            "blocked_by": blocked, "have": have, "consumed": consumed,
            "remaining": remaining, "unreported": unreported,
            "convert_rfc": conv_summary,
            "time_seconds": total_time,
            "unverified_levels": [{"level": s["level"], "notes": s["notes"]} for s in unverified],
            "note": "仅熔炉本体,不含前置建筑;没报的材料按0算;基础时间未计建造速度加成",
        }, ensure_ascii=False, indent=1))
        return

    if next_level is None:
        print(f"从 {frm} 出发: 材料够升满到 {reached}(已是最高), 共升 {steps} 步(仅熔炉本体,不含前置建筑)")
    elif steps:
        print(f"从 {frm} 出发: 现有材料能升到 {reached}, 共升 {steps} 步(仅熔炉本体,不含前置建筑)")
    else:
        print(f"从 {frm} 出发: 现有材料连下一步 {next_level} 都升不了(仅熔炉本体,不含前置建筑)")
    if blocked:
        print(f"卡在升 {next_level} 这一步:")
        for b in blocked:
            print(f"  {b['name']}: 需要 {fmt(b['need'])}, 只剩 {fmt(b['have'])}, 还差 {fmt(b['short'])}")
            if "convert_fc_need" in b:
                print(f"    靠兑换补这 {fmt(b['short'])} 精炼期望要约 "
                      f"{fmt(b['convert_fc_need'])} 火晶, 扣掉本步火晶后只剩 "
                      f"{fmt(b['fc_available_for_convert'])}, 火晶也不够换")
    if conv_summary:
        print(f"  精炼靠兑换补了 {fmt(conv_need_total)}(期望产约"
              f"{conv_summary['actual_expected_yield']}), 用掉约 "
              f"{fmt(conv_fc_total)} 火晶(概率产出, 期望值非保证)")
        print(f"  只用便宜档(每周前20次)大约 {conv_summary['cheap']['weeks']} 周"
              + (f"; 赶时间用满档位最少约 {conv_summary['rush']['weeks']} 周"
                 f"(约 {fmt(conv_summary['rush']['fc_cost'])} 火晶)"
                 if conv_summary['rush']['weeks'] < conv_summary['cheap']['weeks']
                 else ""))
    print("消耗 / 剩余:")
    for k, zh in RES:
        if consumed[k] or remaining[k] or k in have:
            print(f"  {zh}: 用掉 {fmt(consumed[k])} | 剩余 {fmt(remaining[k])}")
    if steps:
        print(f"  基础建造时间: {fmt_time(total_time)} (未计建造速度加成/联盟帮助)")
    if unreported:
        print(f"  ⚠ 没报的材料按 0 算: {'、'.join(unreported)}。有的话报全再算, 结果可能更高")
    for s in unverified:
        print(f"  ⚠ {s['level']}级数据未完全核实: {s['notes']}")


def main():
    ap = argparse.ArgumentParser(description="寒霜启示录熔炉/火晶升级材料计算器(仅熔炉本体)")
    ap.add_argument("--from", dest="frm", help="起始等级: 1-30 / 30-1..30-4 / FC1-FC10 / FC1-1等小步")
    ap.add_argument("--to", dest="to", help="目标等级, 格式同 --from")
    ap.add_argument("--fc-from", type=int, help="起始火晶档 0-10 (0=30级)")
    ap.add_argument("--fc-to", type=int, help="目标火晶档 1-10")
    ap.add_argument("--have", action="append", help="现有库存, 如 meat=500M,wood=5亿,fc=3000 (可重复)")
    ap.add_argument("--reach", action="store_true",
                    help="反向模式: --from 当前阶段 + --have 现有材料, 算能升到哪(不需要 --to)")
    ap.add_argument("--convert-rfc", action="store_true",
                    help="精炼火晶不足时用库存火晶超级精炼兑换补足(期望折算, 优先便宜档)")
    ap.add_argument("--detail", action="store_true", help="逐级/逐小步明细")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args()

    if args.reach:
        if args.frm:
            frm = norm(args.frm)
        elif args.fc_from is not None:
            if not (0 <= args.fc_from <= 10):
                sys.exit("数据缺失/超出范围: 火晶档只支持 0(=30级) 到 FC10")
            frm = "30" if args.fc_from == 0 else f"FC{args.fc_from}"
        else:
            sys.exit("--reach 要给 --from 当前阶段, 如 --reach --from FC3-2 --have fc=3000,...")
        if not args.have:
            sys.exit("--reach 要给 --have 现有材料, 如 --have meat=10亿,wood=8亿,coal=2亿,iron=5000万,fc=3000,rfc=100")
        to = None
    elif args.fc_from is not None or args.fc_to is not None:
        if args.fc_from is None or args.fc_to is None:
            sys.exit("--fc-from 和 --fc-to 要一起给")
        if not (0 <= args.fc_from <= 10 and 1 <= args.fc_to <= 10):
            sys.exit("数据缺失/超出范围: 火晶档只支持 0(=30级) 到 FC10, 没有更高等级数据")
        frm = "30" if args.fc_from == 0 else f"FC{args.fc_from}"
        to = f"FC{args.fc_to}"
    elif args.frm and args.to:
        frm, to = norm(args.frm), norm(args.to)
    else:
        ap.print_help()
        sys.exit(2)

    data, stages = load_stages()
    idx = {s["level"].upper(): i for i, s in enumerate(stages)}
    for t in (frm,) if args.reach else (frm, to):
        if t not in idx:
            sys.exit(f"数据缺失: 没有「{t}」这一级的数据。支持范围: 1-30、30-1~30-4、FC1-FC10(含每档小步 FCx-1~FCx-4)")

    if args.reach:
        run_reach(args, stages, idx[frm], frm)
        return
    i, j = idx[frm], idx[to]
    if j <= i:
        sys.exit(f"目标等级 {to} 不高于起始等级 {frm}, 无需升级(或检查是否写反)")

    steps = stages[i + 1: j + 1]
    total = {k: sum(s[k] for s in steps) for k, _ in RES}
    total_time = sum(s["time_seconds"] for s in steps)
    unverified = [s for s in steps if not s.get("verified", True)]
    have = parse_have(args.have)
    missing = {k: max(0, total[k] - have.get(k, 0)) for k, _ in RES} if have else None
    conv_summary = None
    if args.convert_rfc:
        rfc_short = max(0, total["refined_fire_crystal"]
                        - have.get("refined_fire_crystal", 0))
        if rfc_short:
            conv_summary = convert_summary(rfc_short)
            # 兑换要花的火晶计入火晶总需求/缺口
            total = dict(total)
            total["fire_crystal"] += conv_summary["cheap"]["fc_cost"]
            if missing is not None:
                missing["fire_crystal"] = max(
                    0, total["fire_crystal"] - have.get("fire_crystal", 0))
                missing["refined_fire_crystal"] = 0

    if args.json:
        print(json.dumps({
            "from": frm, "to": to, "steps": len(steps), "total": total,
            "convert_rfc": conv_summary,
            "time_seconds": total_time, "have": have, "missing": missing,
            "unverified_levels": [{"level": s["level"], "notes": s["notes"]} for s in unverified],
            "detail": steps if args.detail else None,
            "note": "仅熔炉本体,不含前置建筑;基础时间未计建造速度加成",
        }, ensure_ascii=False, indent=1))
        return

    print(f"熔炉 {frm} → {to}: 共 {len(steps)} 步(仅熔炉本体,不含前置建筑)")
    if args.detail:
        for s in steps:
            mats = " ".join(f"{zh}{fmt(s[k])}" for k, zh in RES if s[k])
            print(f"  升{s['level']}: {mats or '无材料'} | {fmt_time(s['time_seconds'])}"
                  + (f" | 前置:{s['prerequisite']}" if s.get("prerequisite") else ""))
    print("累计需要:")
    for k, zh in RES:
        if total[k] or k in have:
            line = f"  {zh}: {fmt(total[k])}"
            if conv_summary and k == "fire_crystal":
                line += f"(含兑换精炼约{fmt(conv_summary['cheap']['fc_cost'])})"
            if have:
                if conv_summary and k == "refined_fire_crystal":
                    line += f" | 已有 {fmt(have.get(k, 0))} | 不足部分靠火晶兑换补"
                else:
                    line += f" | 已有 {fmt(have.get(k, 0))} | 还差 {fmt(missing[k])}" if missing[k] else f" | 已有 {fmt(have.get(k, 0))} | 够了✓"
            print(line)
    if conv_summary:
        print_convert_lines(conv_summary)
    print(f"  基础建造时间: {fmt_time(total_time)} (未计建造速度加成/联盟帮助)")
    for s in unverified:
        print(f"  ⚠ {s['level']}级数据未完全核实: {s['notes']}")


if __name__ == "__main__":
    main()
