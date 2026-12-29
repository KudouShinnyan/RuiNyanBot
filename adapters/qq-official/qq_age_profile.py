#!/usr/bin/env python3
"""QQ 新机器人三天慢档：同一套看门狗/适配器机制，只按机器人年龄选参数。

为什么：有新 QQ 机器人刚接通那晚被频繁重启、断线后短间隔重连并
重新取 token，第二天被平台封禁（后台显示「已封禁」，token 接口回
code=100007）。封禁原因没有实锤，不能断言就是重启/重连密度造成的，
慢档只是新机器人头三天的保守保险，不保证不封。老机器人长期用
成熟档没出过这事，也不能反推新号照抄就一定安全。

怎么分档（一套机制、两组参数，不是两套看门狗）：直接用现行
完善版，不要复现旧阶段的不完善形态（桥内自救、判活不严等），
前 72 小时只降级参数，满 72 小时完全恢复现行参数。
- 巡检频率不变：主看门狗每 1 分钟、备用巡检每 15 分钟。巡检只看
  本地健康文件，不访问 QQ 接口，改慢巡检只会晚发现掉线。
- 只慢会撞 QQ 接口的动作：看门狗重启、网关重连、401 强刷 token。
- 新号档：首次成功 READY 起 72 小时；成熟档：满 72 小时后，
  即原有参数。token 落盘缓存、取 token 失败退避、致命错误
  （100007/封禁/凭证无效）长冷却停手，两档都保留。
- Telegram/Discord 不分新旧档，本模块只给 QQ 官方机器人用。

首次 READY 怎么记、老号怎么不被打回慢档：
- 状态文件 qq_age_state.json（0600、不入仓）按 appid 哈希记
  first_ready_at；换 appid 哈希对不上，重新走新号判断。
- 新装（适配器首次启动时还没有 token_cache.json）：写 pending
  记录，首次 READY 时落 first_ready_at，72 小时从那一刻算，
  不从装好/扫码/失败尝试算。
- 老机器人升级（首次启动时 token_cache.json 已存在）：写 mature
  记录，默认成熟档，不打回慢档。手动填凭证的新机器人如果先跑过
  别的工具生成了 token_cache.json，会被当老号——启动前先跑
  `python3 qq_age_profile.py init-new --app-id YOUR_QQ_BOT_APP_ID`
  显式登记新号，或在 config 里设 qq_age_mode="new"。
- 到点正掉线/退避时不立刻切快：满 72 小时后还要 READY 稳定
  30 分钟才切成熟档（healthy_since 由调用方按自己的健康观察传，
  适配器看网关 READY、看门狗看健康巡检）。重启预算记录跨档
  带过去不清零，只是窗口/上限换成熟档参数。
- 手动档位 qq_age_mode：auto（默认，按年龄）| new | mature，
  适配器 config 与看门狗通道配置同名同义，两边读同一份状态文件、
  用本模块同一个判断，避免一边新号一边成熟。

状态查看（占位 appid 换成自己的，状态文件默认同目录）：
  python3 qq_age_profile.py status --app-id YOUR_QQ_BOT_APP_ID
"""
import argparse
import hashlib
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_STATE_FILE = os.path.join(HERE, "qq_age_state.json")
NEW_BOT_WINDOW_SECS = 72 * 3600      # 新号档时长：首次 READY 起 72 小时
STABLE_BEFORE_MATURE_SECS = 1800     # 满 72 小时后 READY 稳定 30 分钟才切快

# 一套机制的两组参数。看门狗用 restart_* 与 unhealthy_confirm_secs，
# QQ 适配器用 reconnect_* 与 token_force_min_interval_secs。
PROFILES = {
    "new": {
        "unhealthy_confirm_secs": 300,        # 不健康确认 5 分钟才允许重启
        "restart_min_interval_secs": 600,     # 重启最小间隔 10 分钟
        "restart_max_per_window": 3,          # 6 小时最多自动重启 3 次
        "restart_window_secs": 6 * 3600,
        "reconnect_base_secs": 30,            # 重连 30→60→120→300 封顶
        "reconnect_cap_secs": 300,
        "token_force_min_interval_secs": 300,  # 401 强刷最小间隔 5 分钟
    },
    "mature": {
        "unhealthy_confirm_secs": 0,          # 原有行为：判不健康即可重启
        "restart_min_interval_secs": 180,     # 重启最小间隔 3 分钟
        "restart_max_per_window": 3,          # 30 分钟最多 3 次
        "restart_window_secs": 1800,
        "reconnect_base_secs": 5,             # 重连 5→10→20→…→300 封顶
        "reconnect_cap_secs": 300,
        "token_force_min_interval_secs": 60,  # 401 强刷最小间隔 60 秒
    },
}
MODES = ("auto", "new", "mature")


def appid_hash(app_id):
    return hashlib.sha256(str(app_id or "").encode()).hexdigest()[:16]


def load_state(path=None):
    try:
        with open(path or DEFAULT_STATE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_state(state, path=None):
    p = path or DEFAULT_STATE_FILE
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.chmod(p, 0o600)
    return state


def ensure_state(path, app_id, had_token_cache, now=None):
    """适配器/桥首次启动时登记。已有同 appid 记录原样保留（更新/重启
    不重置）；换 appid 重新判断；无记录时按有没有旧 token 缓存分
    新装 pending / 老号 mature。返回状态 dict。"""
    now = int(now or time.time())
    state = load_state(path)
    h = appid_hash(app_id)
    if state.get("appid_hash") == h and state.get("kind") in (
            "pending", "ready", "mature"):
        return state
    if had_token_cache:
        state = {"appid_hash": h, "kind": "mature",
                 "first_ready_at": None, "recorded_at": now,
                 "reason": "upgrade-with-existing-token-cache"}
    else:
        state = {"appid_hash": h, "kind": "pending",
                 "first_ready_at": None, "recorded_at": now,
                 "reason": "fresh-install"}
    return save_state(state, path)


def init_new(path, app_id, now=None):
    """显式登记新号（手动填凭证、或 token 缓存已被别的工具生成时，
    在首次启动前跑）。已记录首次 READY 的同 appid 不覆盖。"""
    now = int(now or time.time())
    state = load_state(path)
    h = appid_hash(app_id)
    if state.get("appid_hash") == h and state.get("first_ready_at"):
        return state
    return save_state({"appid_hash": h, "kind": "pending",
                       "first_ready_at": None, "recorded_at": now,
                       "reason": "manual-init-new"}, path)


def record_ready(path, app_id, now=None):
    """首次成功 READY 时落 first_ready_at（只落一次）。老号 mature
    记录不改；无记录（没走 ensure_state 的老部署）不擅自建新号
    记录，按成熟档走。返回状态 dict。"""
    now = int(now or time.time())
    state = load_state(path)
    if state.get("appid_hash") != appid_hash(app_id):
        return state
    if state.get("kind") == "pending" and not state.get("first_ready_at"):
        state["kind"] = "ready"
        state["first_ready_at"] = now
        save_state(state, path)
    return state


def resolve_profile(state, mode="auto", now=None, healthy_since=None,
                    app_id=None):
    """同一个档位判断，适配器与看门狗共用。返回 dict：
    profile=new|mature、params=该档参数、remaining_secs=距满
    72 小时还剩多久（成熟/未 READY 为 None）、reason=判定理由。
    healthy_since=本次连续健康/READY 的起始时刻（调用方观察）；
    满 72 小时但健康未稳定 30 分钟（或正掉线传 None）仍按新号档，
    避免故障中切快。手动 mode=new/mature 直接定档。"""
    now = int(now or time.time())
    mode = mode if mode in MODES else "auto"
    if mode in ("new", "mature"):
        return {"profile": mode, "params": dict(PROFILES[mode]),
                "remaining_secs": None, "reason": f"manual-{mode}",
                "first_ready_at": (state or {}).get("first_ready_at")}
    state = state or {}
    if app_id is not None and state.get("appid_hash") not in (
            None, appid_hash(app_id)):
        # 状态是别的 appid 的：换了机器人且还没登记，按新装 pending
        # 保守走新号档，等适配器 ensure_state/record_ready 落新记录。
        return {"profile": "new", "params": dict(PROFILES["new"]),
                "remaining_secs": None, "reason": "appid-changed-pending",
                "first_ready_at": None}
    kind = state.get("kind")
    first_ready = state.get("first_ready_at")
    if kind == "mature" or not kind:
        # 老号升级记录 / 无记录的老部署：默认成熟档，不打回慢档。
        return {"profile": "mature", "params": dict(PROFILES["mature"]),
                "remaining_secs": None,
                "reason": "known-mature" if kind == "mature" else "no-record",
                "first_ready_at": first_ready}
    if kind == "pending" or not first_ready:
        return {"profile": "new", "params": dict(PROFILES["new"]),
                "remaining_secs": None, "reason": "pending-first-ready",
                "first_ready_at": None}
    age = now - int(first_ready)
    if age < NEW_BOT_WINDOW_SECS:
        return {"profile": "new", "params": dict(PROFILES["new"]),
                "remaining_secs": NEW_BOT_WINDOW_SECS - age,
                "reason": "within-72h", "first_ready_at": int(first_ready)}
    if healthy_since is None or \
            now - int(healthy_since) < STABLE_BEFORE_MATURE_SECS:
        return {"profile": "new", "params": dict(PROFILES["new"]),
                "remaining_secs": 0, "reason": "awaiting-stable-30m",
                "first_ready_at": int(first_ready)}
    return {"profile": "mature", "params": dict(PROFILES["mature"]),
            "remaining_secs": 0, "reason": "past-72h-stable",
            "first_ready_at": int(first_ready)}


def graduate_if_stable(path, state, info, now=None):
    """满 72 小时且已稳定 30 分钟（info.reason=past-72h-stable）时
    把毕业落盘为 mature，之后断线也不退回新号档。返回 info。"""
    if info.get("reason") == "past-72h-stable" and state.get("kind") == "ready":
        state = dict(state, kind="mature", graduated_at=int(now or time.time()),
                     reason="past-72h-stable")
        save_state(state, path)
    return info


def reconnect_backoff_secs(fail_count, profile="mature", fatal=False,
                           fatal_cooldown=3600, jitter=0.0):
    """网关重连退避：新号 30→60→120→300，成熟 5→10→20→…→300。
    jitter 由调用方传 0..0.2 的比例（测试传 0 看确定值）。"""
    if fatal:
        return fatal_cooldown
    p = PROFILES.get(profile, PROFILES["mature"])
    base = min(p["reconnect_base_secs"] * (2 ** max(fail_count - 1, 0)),
               p["reconnect_cap_secs"])
    return base + base * jitter


def main():
    ap = argparse.ArgumentParser(description="QQ 新机器人三天慢档状态/登记")
    ap.add_argument("cmd", choices=("status", "init-new"))
    ap.add_argument("--app-id", required=True, help="机器人 appid（只算哈希存档）")
    ap.add_argument("--state-file", default=DEFAULT_STATE_FILE)
    ap.add_argument("--mode", default="auto", choices=MODES,
                    help="手动档位 auto|new|mature（与 config 同口径）")
    args = ap.parse_args()
    if args.cmd == "init-new":
        state = init_new(args.state_file, args.app_id)
        print(json.dumps({"state": state}, ensure_ascii=False))
        return 0
    state = load_state(args.state_file)
    info = resolve_profile(state, mode=args.mode, app_id=args.app_id)
    print(json.dumps({"state": state, **info}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
