#!/usr/bin/env python3
"""UIGF/SRGF 抽卡记录导入与统计 for QQ bot 锐喵.

只解析用户导出的 UIGF（原神）/ SRGF（星铁）JSON 文件，不碰凭证、
不走 authkey 代拉（代拉先不做，要拉记录请用各导出工具生成文件再发）。
导入按记录 ID 合并去重，存本地 data/gacha_records/<game>-<uid>.json
（0600，不进仓）；重复导入同一文件不会重复计数。统计按卡池类型分开：
总抽数、五星数与平均出货抽数、当前垫抽、四星平均、歪率估算
（角色池五星里常驻角色占比，文件本身不带 UP 信息，只能按常驻名单估，
输出里明说）。

Usage:
  gacha_import.py import --game genshin --file <uigf.json>
  gacha_import.py import --game starrail --file <srgf.json>
  gacha_import.py stats  --game genshin --uid 123456789
Output: one JSON object {ok, text, ...} or {ok:false, error}
"""
import argparse, json, os, sys, time
from collections import defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))
BASE = _HERE if os.path.isdir(os.path.join(_HERE, "data", "plugin")) else os.path.dirname(_HERE)  # 平铺(qq-bridge)/仓布局(core/)都认
STORE = os.environ.get("GACHA_RECORDS_DIR") or os.path.join(BASE, "data", "gacha_records")

GAME_NAME = {"genshin": "原神", "starrail": "星铁", "zzz": "绝区零"}
# 卡池类型名（UIGF gacha_type / SRGF gacha_type）
POOL_NAME = {
    "genshin": {"100": "新手祈愿", "200": "常驻祈愿", "301": "角色活动祈愿",
                "302": "武器活动祈愿", "400": "角色活动祈愿2", "500": "集录祈愿"},
    "starrail": {"1": "常驻跃迁", "2": "新手跃迁", "11": "角色活动跃迁",
                 "12": "光锥活动跃迁", "21": "角色联动跃迁", "22": "光锥联动跃迁"},
    "zzz": {"1": "常驻频段", "2": "独家频段", "3": "音擎频段", "5": "邦布频段"},
}
CHARACTER_POOLS = {"genshin": {"301", "400"}, "starrail": {"11", "21"},
                   "zzz": {"2"}}
# 常驻五星名单（歪率估算用；随版本可能增补，估算口径输出里明说）
STANDARD_TOP = {
    "genshin": {"刻晴", "莫娜", "七七", "迪卢克", "琴", "提纳里", "迪希雅", "梦见月瑞希"},
    "starrail": {"姬子", "瓦尔特", "布洛妮娅", "杰帕德", "克拉拉", "彦卿", "白露"},
    "zzz": {"猫又", "11号", "珂蕾妲", "莱卡恩", "格莉丝", "丽娜"},
}
TOP_RANK = {"genshin": "5", "starrail": "5", "zzz": "4"}  # 绝区零 S=4


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


def extract_records(data, game):
    """兼容 UIGF v3（info+list）、UIGF v4（hk4e/hkrpg 数组）、SRGF（info+list）。"""
    uid, records = "", []
    if isinstance(data, dict):
        info = data.get("info") or {}
        uid = str(info.get("uid") or "")
        if isinstance(data.get("list"), list):
            records = data["list"]
        else:  # UIGF v4: {"hk4e": [{uid, list}], "hkrpg": [...]}
            key = {"genshin": "hk4e", "starrail": "hkrpg", "zzz": "nap"}.get(game)
            for entry in data.get(key) or []:
                if isinstance(entry, dict):
                    uid = uid or str(entry.get("uid") or "")
                    records += entry.get("list") or []
    elif isinstance(data, list):
        records = data
    out = []
    for r in records:
        if not isinstance(r, dict) or not r.get("id"):
            continue
        out.append({
            "id": str(r["id"]),
            "gacha_type": str(r.get("gacha_type") or r.get("uigf_gacha_type") or ""),
            "item_id": str(r.get("item_id") or ""),
            "name": str(r.get("name") or ""),
            "item_type": str(r.get("item_type") or ""),
            "rank_type": str(r.get("rank_type") or ""),
            "time": str(r.get("time") or ""),
            "count": int(r.get("count") or 1),
        })
    return uid, out


def store_path(game, uid):
    return os.path.join(STORE, f"{game}-{uid}.json")


def load_store(game, uid):
    path = store_path(game, uid)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return (json.load(f).get("records") or [])


def save_store(game, uid, records):
    os.makedirs(STORE, exist_ok=True)
    path = store_path(game, uid)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"game": game, "uid": uid, "updated_at": int(time.time()),
                   "records": records}, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def sort_key(r):
    # 记录 ID 单调递增，时间兜底；同 ID 已去重
    return (r.get("time") or "", int(r["id"]) if r["id"].isdigit() else 0, r["id"])


def stats_text(game, uid, records):
    records = sorted(records, key=sort_key)
    top_rank = TOP_RANK[game]
    top_name = "S级" if game == "zzz" else "五星"
    pools = defaultdict(list)
    for r in records:
        pools[r["gacha_type"]].append(r)
    lines = [f"{GAME_NAME[game]}抽卡记录（UID {uid}，共 {len(records)} 抽）"]
    for gtype in sorted(pools, key=lambda x: int(x) if x.isdigit() else 99):
        rows = pools[gtype]
        pname = POOL_NAME.get(game, {}).get(gtype, f"卡池{gtype}")
        pity, top_pities, mid_pities, since_mid = 0, [], [], 0
        tops = []
        for r in rows:
            pity += 1
            since_mid += 1
            if r["rank_type"] == top_rank:
                top_pities.append(pity)
                tops.append(r)
                pity = 0
                since_mid = 0
            elif r["rank_type"] == str(int(top_rank) - 1):
                mid_pities.append(since_mid)
                since_mid = 0
        bits = [f"{len(rows)}抽", f"{top_name}{len(tops)}个"]
        if top_pities:
            bits.append(f"平均{sum(top_pities) / len(top_pities):.1f}抽出{top_name}")
        bits.append(f"当前垫{pity}抽")
        if mid_pities:
            mid_name = "A级" if game == "zzz" else "四星"
            bits.append(f"{mid_name}平均{sum(mid_pities) / len(mid_pities):.1f}抽")
        lines.append(f"· {pname}：" + "，".join(bits))
        if tops:
            lines.append(f"  {top_name}：" + "、".join(
                f"{r['name']}({p}抽)" for r, p in zip(tops, top_pities)))
        if gtype in CHARACTER_POOLS.get(game, set()) and tops:
            standard = STANDARD_TOP.get(game, set())
            lost = [r for r in tops if r["name"] in standard]
            lines.append(f"  歪率估算：{len(lost)}/{len(tops)}"
                         f"（{len(lost) / len(tops) * 100:.0f}%，按常驻名单估，"
                         "文件不带 UP 信息，仅供参考）")
    return "\n".join(lines)


def cmd_import(args):
    if args.game not in GAME_NAME:
        emit({"ok": False, "error": "game 只能是 genshin/starrail/zzz"})
    try:
        with open(args.file, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        emit({"ok": False, "error": f"文件不存在：{args.file}"})
    except Exception as e:
        emit({"ok": False, "error": f"文件解析失败（{e}），要 UIGF/SRGF 导出的 JSON 文件。"})
    uid, records = extract_records(data, args.game)
    uid = args.uid or uid
    if not uid:
        emit({"ok": False, "error": "文件里没有 UID，带 --uid 指定这个记录是谁的。"})
    if not records:
        emit({"ok": False, "error": "文件里没有可导入的抽卡记录（认 UIGF/SRGF 的 list 结构）。"})
    existing = load_store(args.game, uid)
    seen = {r["id"] for r in existing}
    added = [r for r in records if r["id"] not in seen]
    merged = sorted(existing + added, key=sort_key)
    save_store(args.game, uid, merged)
    text = (f"导入完成：文件里 {len(records)} 条，新增 {len(added)} 条，"
            f"按记录 ID 去重跳过 {len(records) - len(added)} 条，"
            f"本地共 {len(merged)} 条。\n" + stats_text(args.game, uid, merged))
    emit({"ok": True, "game": args.game, "uid": uid, "added": len(added),
          "duplicates": len(records) - len(added), "total": len(merged),
          "text": text})


def cmd_stats(args):
    records = load_store(args.game, args.uid)
    if not records:
        emit({"ok": False,
              "error": f"本地还没有 {GAME_NAME.get(args.game, args.game)} UID {args.uid} "
                       "的抽卡记录，先发 UIGF/SRGF 文件导入。"})
    emit({"ok": True, "game": args.game, "uid": args.uid,
          "total": len(records), "text": stats_text(args.game, args.uid, records)})


def main():
    parser = argparse.ArgumentParser(description="UIGF/SRGF 抽卡记录导入与统计（只解析文件）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("import", help="导入 UIGF/SRGF JSON，按记录 ID 去重合并")
    i.add_argument("--game", choices=sorted(GAME_NAME), default="genshin")
    i.add_argument("--file", required=True)
    i.add_argument("--uid", default="")
    i.set_defaults(func=cmd_import)
    s = sub.add_parser("stats", help="看已导入记录的保底/歪率统计")
    s.add_argument("--game", choices=sorted(GAME_NAME), default="genshin")
    s.add_argument("--uid", required=True)
    s.set_defaults(func=cmd_stats)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
