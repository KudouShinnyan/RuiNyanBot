#!/usr/bin/env python3
"""Genshin character-banner gacha tools for QQ 锐喵. Pure local math, no network.

Usage:
  python3 gacha.py calc --pulls 160 [--pity 30] [--guaranteed 0] [--target 1]
  python3 gacha.py sim [--up5 胡桃] [--up4 行秋,班尼特,香菱] [--pity5 0] [--pity4 0] [--guaranteed 0]

Output: one line of JSON, {ok:true, text, ...} or {ok:false, error}.

Model (community approximation):
  5-star base rate 0.6%, soft pity from pull 74 (+6% per pull), hard pity 90.
  UP rate 50%; losing makes the next 5-star guaranteed UP.
  Capturing Radiance （捕获明光） approximated as a flat 10% chance to convert
  a lost 50/50 into the UP character (effective UP rate ~55%). The real
  mechanic scales with consecutive losses, so results are approximate.
"""
import argparse
import fcntl
import json
import os
import random
import sys

CAPTURE_RATE = 0.10  # approximate Capturing Radiance trigger on a lost 50/50


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


def p5(pity):
    """Probability the next pull (pity+1-th since last 5-star) is a 5-star."""
    n = pity + 1
    if n >= 90:
        return 1.0
    if n <= 73:
        return 0.006
    return min(1.0, 0.006 + 0.06 * (n - 73))


def p4(pity):
    """Probability the next pull is a 4-star (given it is not a 5-star).

    Base 5.1%, ~51.1% on the 9th pull (soft pity approximation), 100% on 10th.
    """
    n = pity + 1
    if n >= 10:
        return 1.0
    if n == 9:
        return 0.511
    return 0.051


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        emit({"ok": False, "error": f"参数错误：{message}"})


def cmd_calc(args):
    if args.pulls < 0:
        emit({"ok": False, "error": "--pulls 不能为负数（已有抽数，原石请先除以160换算）"})
    if not 0 <= args.pity <= 89:
        emit({"ok": False, "error": "--pity 应在 0~89 之间（距上个五星已垫的抽数）"})
    if args.guaranteed not in (0, 1):
        emit({"ok": False, "error": "--guaranteed 只能是 0 或 1"})
    if not 1 <= args.target <= 10:
        emit({"ok": False, "error": "--target 应在 1~10 之间（想抽的 UP 五星个数）"})

    # Exact DP over (pity, guaranteed, obtained). Track the distribution of
    # total pulls needed to reach the target.
    dist = {(args.pity, bool(args.guaranteed), 0): 1.0}
    finish_cdf = []  # finish_cdf[i] = P(finished within i+1 pulls)
    finished = 0.0
    expected = 0.0
    pull = 0
    while dist and pull < 5000:
        pull += 1
        expected += sum(dist.values())  # E[T] = sum of survival probabilities
        nxt = {}
        for (pity, guar, got), prob in dist.items():
            hit = p5(pity)
            # No 5-star: pity grows.
            if hit < 1.0:
                key = (pity + 1, guar, got)
                nxt[key] = nxt.get(key, 0.0) + prob * (1 - hit)
            # 5-star: UP if guaranteed, else 50% UP + capture conversion on loss.
            p_up = 1.0 if guar else 0.5 + 0.5 * CAPTURE_RATE
            p_got = prob * hit * p_up
            if got + 1 >= args.target:
                finished += p_got
            else:
                key = (0, False, got + 1)
                nxt[key] = nxt.get(key, 0.0) + p_got
            p_lose = prob * hit * (1 - p_up)
            if p_lose > 0:
                key = (0, True, got)
                nxt[key] = nxt.get(key, 0.0) + p_lose
        dist = {k: v for k, v in nxt.items() if v > 1e-15}
        finish_cdf.append(finished)

    def quantile(q):
        for i, c in enumerate(finish_cdf):
            if c >= q:
                return i + 1
        return len(finish_cdf)

    prob_within = finish_cdf[args.pulls - 1] if 0 < args.pulls <= len(finish_cdf) else (
        1.0 if args.pulls > len(finish_cdf) else 0.0)
    median = quantile(0.5)
    p90 = quantile(0.9)
    guar_text = "大保底" if args.guaranteed else "小保底"
    text = (
        f"角色池计算：目标 {args.target} 个 UP 五星，当前垫 {args.pity} 抽（{guar_text}）。\n"
        f"· 手里 {args.pulls} 抽抽满的概率：{prob_within * 100:.1f}%\n"
        f"· 期望还需：{expected:.1f} 抽（约 {expected * 160:.0f} 原石）\n"
        f"· 中位数还需：{median} 抽；90% 把握还需：{p90} 抽\n"
        f"（软保底/捕获明光为社区近似模型：74抽起每抽+6%，歪时约10%触发捕获明光，结果仅供参考）"
    )
    emit({
        "ok": True,
        "text": text,
        "probability": round(prob_within, 4),
        "expected_pulls": round(expected, 1),
        "median_pulls": median,
        "p90_pulls": p90,
    })


NON_UP_5 = ["刻晴", "莫娜", "七七", "迪卢克", "琴", "提纳里", "迪希雅"]
GENERIC_4 = ["祭礼剑", "西风猎弓", "匣里灭辰", "昭心", "笛剑", "绝弦", "流浪乐章",
             "雨裁", "西风长枪", "祭礼残章", "弓藏", "匣里龙吟", "西风秘典", "暗巷猎手"]
STAR3 = ["黎明神剑", "弹弓", "讨龙英杰谭", "黑缨枪", "铁影阔剑", "神射手之誓",
         "魔导绪论", "飞天御剑", "翡玉法球", "以理服人", "鸦羽弓", "冷刃", "吃虎鱼刀"]


STATE_F = os.environ.get("GACHA_STATE_PATH") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "gacha_state.json")


def cmd_sim(args):
    if not 0 <= args.pity5 <= 89:
        emit({"ok": False, "error": "--pity5 应在 0~89 之间"})
    if not 0 <= args.pity4 <= 9:
        emit({"ok": False, "error": "--pity4 应在 0~9 之间"})
    if args.guaranteed not in (0, 1):
        emit({"ok": False, "error": "--guaranteed 只能是 0 或 1"})
    up5 = args.up5.strip() or "UP五星"
    up4 = [s.strip() for s in args.up4.split(",") if s.strip()] or ["UP四星"]
    if len(up4) > 6:
        emit({"ok": False, "error": "--up4 最多 6 个名字，逗号分隔"})

    rng = random.Random()
    pity5, pity4 = args.pity5, args.pity4
    guar5 = bool(args.guaranteed)
    guar4 = False
    total_pulls = 0
    lock = None
    state = {}
    if args.uid:
        os.makedirs(os.path.dirname(STATE_F), exist_ok=True)
        lock = open(STATE_F + ".lock", "a+")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = json.load(open(STATE_F, encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        except Exception:
            emit({"ok": False, "error": "抽卡状态文件损坏，已停下没敢覆盖，找主人处理。"})
        if args.reset:
            state.pop(args.uid, None)
            pity5 = pity4 = 0; guar5 = guar4 = False; total_pulls = 0
        else:
            rec = state.get(args.uid, {})
            pity5 = rec.get("pity5", pity5); pity4 = rec.get("pity4", pity4)
            guar5 = rec.get("guaranteed", guar5); guar4 = rec.get("guar4", False)
            total_pulls = rec.get("total_pulls", 0)
    lines = []
    golds = purples = 0
    got_up5 = False
    for i in range(1, 11):
        if rng.random() < p5(pity5):
            golds += 1
            pity5 = 0
            pity4 += 1
            if guar5 or rng.random() < 0.5:
                name, tag = up5, "UP"
                guar5 = False
                got_up5 = True
            elif rng.random() < CAPTURE_RATE:
                name, tag = up5, "捕获明光！"
                guar5 = False
                got_up5 = True
            else:
                name, tag = rng.choice(NON_UP_5), "歪了，下个必UP"
                guar5 = True
            lines.append(f"{i}. ★★★★★ {name}（{tag}）")
        elif rng.random() < p4(pity4):
            purples += 1
            pity4 = 0
            pity5 += 1
            if guar4 or rng.random() < 0.5:
                name, tag = rng.choice(up4), "UP"
                guar4 = False
            else:
                name, tag = rng.choice(GENERIC_4), "非UP，下个四星必UP"
                guar4 = True
            lines.append(f"{i}. ★★★★ {name}（{tag}）")
        else:
            pity5 += 1
            pity4 += 1
            lines.append(f"{i}. ★★★ {rng.choice(STAR3)}")

    if golds >= 2:
        comment = f"双金起步，这波是欧皇附体（{golds} 金）"
    elif golds == 1 and got_up5:
        comment = "出 UP 金了，血赚"
    elif golds == 1:
        comment = "出金但歪了，大保底到手"
    elif purples >= 3:
        comment = f"没金但 {purples} 紫，紫气东来"
    elif purples >= 1:
        comment = "常规十连，垫抽进行中"
    else:
        comment = "全蓝天白云……下个十连必转运"
    if args.uid:
        total_pulls += 10
        state[args.uid] = {"pity5": pity5, "pity4": pity4,
                           "guaranteed": guar5, "guar4": guar4,
                           "total_pulls": total_pulls}
        tmp = f"{STATE_F}.tmp.{os.getpid()}"
        json.dump(state, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.chmod(tmp, 0o600); os.replace(tmp, STATE_F)
    text = (
        f"模拟十连（UP五星：{up5}）：\n" + "\n".join(lines) +
        f"\n结果：{golds} 金 {purples} 紫，{comment}。"
        f"当前垫抽：五星 {pity5} 抽{'（大保底）' if guar5 else ''}，四星 {pity4} 抽。"
        + (f"（你的模拟累计 {total_pulls} 抽，垫抽已记住；/抽卡 重置 可清零）" if args.uid else "")
    )
    emit({"ok": True, "text": text, "golds": golds, "purples": purples,
          "pity5": pity5, "pity4": pity4, "guaranteed": int(guar5)})


def main():
    parser = JsonArgumentParser(description="原神抽卡计算/模拟")
    sub = parser.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calc", help="抽卡期望计算")
    c.add_argument("--pulls", type=int, required=True, help="已有抽数")
    c.add_argument("--pity", type=int, default=0, help="当前垫抽")
    c.add_argument("--guaranteed", type=int, default=0, help="是否大保底 0/1")
    c.add_argument("--target", type=int, default=1, help="想抽的 UP 五星个数")
    c.set_defaults(func=cmd_calc)

    s = sub.add_parser("sim", help="模拟十连")
    s.add_argument("--up5", default="UP五星")
    s.add_argument("--up4", default="UP四星", help="逗号分隔")
    s.add_argument("--pity5", type=int, default=0)
    s.add_argument("--pity4", type=int, default=0)
    s.add_argument("--guaranteed", type=int, default=0)
    s.add_argument("--uid", default=None)
    s.add_argument("--reset", action="store_true")
    s.set_defaults(func=cmd_sim)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
