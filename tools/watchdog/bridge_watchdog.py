#!/usr/bin/env python3
"""跨渠道看门狗：每分钟巡检各桥接健康，掉线自动重启，只在状态变化时喊人。

为什么需要它（实测教训）：
- 桥接进程活着 ≠ 在线：网关断了、心跳还在刷，群里就是没反应。
  所以健康判断要看网关连接状态，不能只看进程/心跳文件。
- QQ 官方机器人会回落沙箱环境：网关连着、健康看着正常，但群事件
  收不到。检测 api_base 是沙箱时，节流重启逼它重试正式环境。
- 机器更换/重启后 /etc/systemd/system 里的 unit 会丢，服务静默消失。
  重启前先从 workspace 里的 unit 文件重装，unit 自愈。
- 机器切换会造成短暂抖动，掉线先自动重启自愈，持续掉线超过
  10 分钟才喊人，恢复了只在报过警时才报恢复，防刷屏。
- 重启本身也要限频（教训：新 QQ 机器人被频繁重启、每次重启
  重新取 token，第二天被平台封禁；封禁原因未实锤）：成熟档
  同一渠道重启最小间隔 3 分钟、30 分钟窗口内最多重启 3 次，
  预算用完只报警不再重启。QQ 新机器人首次 READY 起 72 小时
  走新号慢档（不健康确认 5 分钟、重启间隔 10 分钟、6 小时
  最多 3 次），巡检频率不变、只慢重启这类撞接口动作；一套
  机制按年龄选参数，细节见 QQ 适配器 README「防封」一节与
  adapters/qq-official/qq_age_profile.py。桥接侧 token 还要
  落盘缓存跨重启复用、取 token 失败退避，两边一起做。

用法：
  cp watchdog_config.example.json watchdog_config.json  # 改成自己的
  python3 bridge_watchdog.py --config watchdog_config.json
  python3 bridge_watchdog.py --config watchdog_config.json --dry-run

输出一行：quiet（无事）或 WAKE <说明>（状态变化，需要喊人/agent）。
外层脚本（bridge-watchdog.sh / systemd timer / cron）负责每分钟跑一次，
看到 WAKE 再通知。配置格式见 watchdog_config.example.json 与 README.md。
"""
import argparse
import json
import pathlib
import subprocess
import sys
import time

# QQ 新号慢档与适配器共用同一模块/同一状态文件（仓库内相对路径；
# 单独复制看门狗时把 qq_age_profile.py 一并带上并设
# 通道 qq_age_profile_path，找不到模块则 QQ 按成熟档并在 actions 提示）。
_QQ_AGE = None
for _cand in (pathlib.Path(__file__).resolve().parent.parent.parent
              / "adapters" / "qq-official",):
    if (_cand / "qq_age_profile.py").exists():
        sys.path.insert(0, str(_cand))
        import qq_age_profile as _QQ_AGE  # noqa: E402
        break

DEFAULTS = {
    "state_dir": "~/.local/state/bridge-watchdog",
    "heartbeat_max_age_secs": 180,
    "poll_max_age_secs": 600,
    "restart_wait_secs": 6,
    "alert_after_secs": 600,       # 持续掉线多久才喊人
    "alert_repeat_secs": 7200,     # 重复报警最小间隔
    "sandbox_retry_interval_secs": 300,  # 沙箱回落重试节流，防限频
    "restart_min_interval_secs": 180,   # 同渠道两次重启最小间隔
    "restart_max_per_window": 3,        # 窗口内最多重启次数
    "restart_window_secs": 1800,        # 重启预算窗口
}


def run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception:
        return ""


def health_json(cmd):
    """health 命令约定：stdout 最后一行是 JSON。"""
    out = run(cmd)
    try:
        return json.loads(out.splitlines()[-1]) if out else {}
    except Exception:
        return {}


def expand(p):
    return str(pathlib.Path(p).expanduser()) if p else p


class Watchdog:
    def __init__(self, cfg, dry_run=False):
        self.cfg = {**DEFAULTS, **cfg}
        self.dry_run = dry_run
        self.state_dir = pathlib.Path(expand(self.cfg["state_dir"]))
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.actions = []  # dry-run/日志用：本轮打算或实际执行的重启
        self.qq_age = {}   # QQ 通道当前档位（dry-run/状态查看用）

    # ---------- 重启限频（防重启循环撞平台接口被封） ----------
    def _restart_budget_file(self):
        return self.state_dir / "restart_budget.json"

    def _restart_allowed(self, ch, now=None, params=None):
        """返回 (允许?, 原因)。预算落盘，备用巡检/看门狗自身重启
        也共用同一份，不会两边各重启一轮。dry-run 只判断不记账。
        params=QQ 年龄档位参数时覆盖通道/全局限频；预算记录按最长
        窗口（6 小时）保留，跨档切换不清零，只是计数窗口换档位参数。"""
        now = int(now or time.time())
        try:
            budget = json.loads(self._restart_budget_file().read_text())
        except Exception:
            budget = {}
        params = params or {}
        window = int(params.get("restart_window_secs",
                                ch.get("restart_window_secs",
                                       self.cfg["restart_window_secs"])))
        keep = max(window, 6 * 3600)
        stored = [int(t) for t in budget.get(ch["name"], [])
                  if now - int(t) < keep]
        stamps = [t for t in stored if now - t < window]
        min_gap = int(params.get("restart_min_interval_secs",
                                 ch.get("restart_min_interval_secs",
                                        self.cfg["restart_min_interval_secs"])))
        max_n = int(params.get("restart_max_per_window",
                               ch.get("restart_max_per_window",
                                      self.cfg["restart_max_per_window"])))
        if stamps and now - stamps[-1] < min_gap:
            return False, f"距上次重启不足{min_gap}秒"
        if len(stamps) >= max_n:
            return False, f"{window // 60}分钟内已重启{len(stamps)}次"
        if not self.dry_run:
            stored.append(now)
            budget[ch["name"]] = stored
            try:
                self._restart_budget_file().write_text(
                    json.dumps(budget, ensure_ascii=False))
            except Exception:
                pass
        return True, ""

    # ---------- QQ 年龄档位（与适配器共用状态文件/判断） ----------
    def _channel_health_file(self):
        return self.state_dir / "channel_health.json"

    def _track_health(self, name, ok, now):
        """记连续健康/不健康起始时刻（新号档确认与满72h稳定切换用）。
        dry-run 只读不写，判断基于已有记录。"""
        try:
            meta = json.loads(self._channel_health_file().read_text())
        except Exception:
            meta = {}
        m = dict(meta.get(name) or {})
        if ok:
            m.setdefault("healthy_since", now)
            m.pop("unhealthy_since", None)
        else:
            m.setdefault("unhealthy_since", now)
            m.pop("healthy_since", None)
        if not self.dry_run:
            meta[name] = m
            try:
                self._channel_health_file().write_text(
                    json.dumps(meta, ensure_ascii=False))
            except Exception:
                pass
        return m

    def _qq_age_info(self, ch, now, healthy_since=None):
        """通道配了 qq_age_state_file/qq_age_mode 才启用年龄档位
        （只有 QQ 通道配，TG/DC 不分新旧档）。返回 info 或 None。"""
        if not (ch.get("qq_age_state_file") or ch.get("qq_age_mode")):
            return None
        mod = _QQ_AGE
        if mod is None and ch.get("qq_age_profile_path"):
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "qq_age_profile", expand(ch["qq_age_profile_path"]))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
        if mod is None:
            self.actions.append(
                f"qq-age-profile-module-missing {ch['name']}（按成熟档）")
            return {"profile": "mature", "params": {},
                    "remaining_secs": None, "reason": "module-missing"}
        state_path = expand(ch.get("qq_age_state_file") or "")
        state = mod.load_state(state_path) if state_path else {}
        info = mod.resolve_profile(state, mode=ch.get("qq_age_mode", "auto"),
                                   now=now, healthy_since=healthy_since)
        if state_path and not self.dry_run:
            mod.graduate_if_stable(state_path, state, info, now=now)
        self.qq_age[ch["name"]] = {
            k: info.get(k) for k in
            ("profile", "remaining_secs", "reason", "first_ready_at")}
        return info

    # ---------- 重启（含 unit 自愈） ----------
    def restart(self, ch, params=None):
        """真重启返回 True；被限频挡下返回 False（调用方别再
        睡等复查，状态按离线走报警节流）。"""
        unit = ch.get("unit")
        if not unit:
            return False
        allowed, why = self._restart_allowed(ch, params=params)
        if not allowed:
            self.actions.append(
                f"restart-suppressed {unit}（{why}，防重启循环撞接口）")
            return False
        self.actions.append(f"restart {unit}")
        if self.dry_run:
            return True
        unit_file = expand(ch.get("unit_file"))
        if unit_file and pathlib.Path(unit_file).exists():
            # 机器更换后 unit 可能已丢：每次重启前都从 workspace 重装，
            # 保证 unit 永远和仓库里那份一致。
            run(["cp", unit_file, f"/etc/systemd/system/{unit}"], 10)
            run(["systemctl", "daemon-reload"], 15)
        run(["systemctl", "restart", unit], 25)
        if ch.get("enable_after_restart"):
            run(["systemctl", "enable", unit], 15)
        return True

    # ---------- 各类型健康判断 ----------
    def _gateway_ok(self, ch, h):
        """健康契约判定: ok=bound and gateway_connected and
        heartbeat age is not None and age<hb_max（0秒合法）；
        api_base 含 sandbox 不算 ok（沙箱收不到群事件）。"""
        ready_key = ch.get("ready_key", "bound")
        hb_max = ch.get("heartbeat_max_age_secs",
                        self.cfg["heartbeat_max_age_secs"])
        age = h.get("daemon_heartbeat_age_secs")
        if "sandbox" in str(h.get("api_base") or ""):
            return False
        return bool(h.get(ready_key)) and \
            bool(h.get("gateway_connected")) and \
            age is not None and age < hb_max

    def check_gateway(self, ch, now=None):
        """QQ/Discord 类：bound/setup + gateway_connected + 心跳新鲜。
        QQ 通道配了年龄档位时，新号档（首次 READY 起 72 小时）不健康
        先确认 5 分钟才重启（进程直接没了、health 无输出可提前），
        重启限频也用新号参数；巡检频率不变。Discord 不配年龄档位，
        行为与原来一致。"""
        now = int(now or time.time())
        h = health_json([expand(c) for c in ch["health_cmd"]])
        ready_key = ch.get("ready_key", "bound")
        ok = self._gateway_ok(ch, h)
        track = self._track_health(ch["name"], ok, now)
        info = self._qq_age_info(ch, now, track.get("healthy_since"))
        params = info["params"] if info else None
        if info and not h and ch.get("unit") and \
                run(["systemctl", "is-active", ch["unit"]]) != "active":
            # 进程直接没了（health 无输出且 unit 不活跃）：不等新号档
            # 5 分钟确认，立即按档位预算重启。health 脚本坏了但进程
            # 还活着时 unit 是 active，不走这条。
            if self.restart(ch, params=params) and not self.dry_run:
                time.sleep(self.cfg["restart_wait_secs"])
                h = health_json([expand(c) for c in ch["health_cmd"]])
                ok = self._gateway_ok(ch, h)
        elif h.get(ready_key) and not ok:
            confirm = int((params or {}).get("unhealthy_confirm_secs") or 0)
            process_dead = not h  # health 无输出：进程没了，不等确认
            unhealthy_since = int(track.get("unhealthy_since") or now)
            if confirm and not process_dead and \
                    now - unhealthy_since < confirm:
                self.actions.append(
                    f"restart-deferred {ch['name']}（新号档不健康确认"
                    f"{confirm // 60}分钟，已{now - unhealthy_since}秒）")
            elif self.restart(ch, params=params) and not self.dry_run:
                time.sleep(self.cfg["restart_wait_secs"])
                h = health_json([expand(c) for c in ch["health_cmd"]])
                ok = self._gateway_ok(ch, h)
                track = self._track_health(ch["name"], ok, int(time.time()))
                self._qq_age_info(ch, int(time.time()),
                                  track.get("healthy_since"))
        # 沙箱回落（QQ 官方机器人）：网关连着但群事件可能收不到，
        # api_base 是沙箱且距上次正式重试超过节流间隔，清重试计时
        # 并重启逼它重试正式环境。节流防把限频越打越重；
        # 重启瞬间可能漏一条群消息，取舍是漏一瞬好过整段收不到。
        sb = ch.get("sandbox_recovery")
        if sb and h.get(ready_key) and \
                "sandbox" in str(h.get(sb.get("api_base_key", "api_base")) or ""):
            state_file = pathlib.Path(expand(sb["state_file"]))
            try:
                st = json.loads(state_file.read_text())
            except Exception:
                st = {}
            key = sb.get("retry_key", "formal_retry_at")
            interval = sb.get("interval_secs",
                              self.cfg["sandbox_retry_interval_secs"])
            if int(time.time()) - int(st.get(key) or 0) > interval:
                self.actions.append(f"sandbox-retry {ch['name']}")
                if not self.dry_run:
                    st[key] = 0
                    try:
                        state_file.write_text(
                            json.dumps(st, ensure_ascii=False))
                    except Exception:
                        pass
                if self.restart(ch, params=params) and not self.dry_run:
                    time.sleep(self.cfg["restart_wait_secs"])
                    h = health_json([expand(c) for c in ch["health_cmd"]])
                    ok = bool(h.get("gateway_connected"))
        return ok

    def check_telegram(self, ch):
        """Telegram 类：心跳不够，daemon 轮询失败时心跳照样刷，
        必须看 connected；断开后给 180 秒宽限等首个长轮询完成。"""
        def tg_ok(h):
            hb_max = ch.get("heartbeat_max_age_secs",
                            self.cfg["heartbeat_max_age_secs"])
            age = h.get("daemon_heartbeat_age_secs")
            if not h.get(ch.get("ready_key", "bound")) or \
                    age is None or age >= hb_max:
                return False
            if h.get("connected"):
                return True
            age = h.get("disconnected_age_secs")
            return age is not None and age < hb_max

        h = health_json([expand(c) for c in ch["health_cmd"]])
        ok = tg_ok(h)
        if h.get(ch.get("ready_key", "bound")) and not ok:
            if self.restart(ch) and not self.dry_run:
                time.sleep(self.cfg["restart_wait_secs"])
                h = health_json([expand(c) for c in ch["health_cmd"]])
                ok = tg_ok(h)
        return ok

    def check_poll(self, ch):
        """轮询类（如微信 ClawBot hook 轮询）：只看 last_poll 新鲜度，
        不自动重启（重启解决不了 hook/机器问题），靠报警喊人。"""
        h = health_json([expand(c) for c in ch["health_cmd"]])
        age = int(time.time()) - int(h.get(ch.get("poll_key", "last_poll_at")) or 0)
        ready = h.get(ch.get("ready_key", "logged_in"))
        return bool(ready) and age < ch.get(
            "poll_max_age_secs", self.cfg["poll_max_age_secs"])

    def check_systemd(self, ch):
        """纯 systemd 服务（如本地待命的 OneBot 后端）：不在线就
        重装 unit 并拉起。注意按需开启的隧道不要放进这里自动开。"""
        unit = ch["unit"]
        ok = run(["systemctl", "is-active", unit]) == "active"
        if not ok:
            if self.restart(ch) and not self.dry_run:
                time.sleep(3)
                ok = run(["systemctl", "is-active", unit]) == "active"
        return ok

    CHECKERS = {
        "gateway": check_gateway,
        "telegram": check_telegram,
        "poll": check_poll,
        "systemd": check_systemd,
    }

    # ---------- 主巡检 + 报警节流 ----------
    def run_once(self):
        channels = {}
        for ch in self.cfg.get("channels", []):
            if not ch.get("enabled", True):
                continue
            checker = self.CHECKERS.get(ch.get("type", "gateway"))
            if checker is None:
                continue
            try:
                channels[ch["name"]] = bool(checker(self, ch))
            except Exception:
                channels[ch["name"]] = False

        notify_file = self.state_dir / "notify.json"
        try:
            meta = json.loads(notify_file.read_text())
        except Exception:
            meta = {}
        now = int(time.time())
        changes = []
        for name, ok in channels.items():
            m = meta.setdefault(name, {})
            if ok:
                if m.get("reported"):
                    changes.append(f"{name}恢复在线")
                m.pop("down_since", None)
                m["reported"] = False
            else:
                m.setdefault("down_since", now)
                if now - int(m["down_since"]) >= self.cfg["alert_after_secs"] \
                        and now - int(m.get("last_alert") or 0) \
                        >= self.cfg["alert_repeat_secs"]:
                    m["last_alert"] = now
                    m["reported"] = True
                    changes.append(f"{name}掉线超过"
                                   f"{self.cfg['alert_after_secs'] // 60}分钟"
                                   "（已尝试自动重启）")
        if not self.dry_run:
            notify_file.write_text(json.dumps(meta, ensure_ascii=False))
            (self.state_dir / "state.json").write_text(
                json.dumps(channels, ensure_ascii=False))
        return channels, changes


def main():
    ap = argparse.ArgumentParser(description="跨渠道桥接看门狗")
    ap.add_argument("--config", default="watchdog_config.json")
    ap.add_argument("--dry-run", action="store_true",
                    help="只判断不重启、不写状态，打印打算执行的动作")
    args = ap.parse_args()
    cfg = json.loads(pathlib.Path(args.config).read_text())
    wd = Watchdog(cfg, dry_run=args.dry_run)
    channels, changes = wd.run_once()
    if args.dry_run:
        print(json.dumps({"channels": channels, "actions": wd.actions,
                          "changes": changes, "qq_age": wd.qq_age},
                         ensure_ascii=False))
        return
    if changes:
        print("WAKE " + "；".join(changes) + "。当前状态：" +
              "、".join(f"{k}{'在线' if v else '离线'}"
                        for k, v in channels.items()))
    else:
        print("quiet")


def selftest():
    import tempfile
    ok = []
    def check(name, cond):
        ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name)
    with tempfile.TemporaryDirectory() as td:
        wd = Watchdog({"state_dir": td})
        ch = {"name": "QQ", "unit": "qq-bridge.service"}
        now = int(time.time())
        check("首次重启放行", wd._restart_allowed(ch, now)[0])
        check("3分钟内第二次重启被挡",
              not wd._restart_allowed(ch, now + 60)[0])
        check("间隔够了放行第二次",
              wd._restart_allowed(ch, now + 200)[0])
        wd._restart_allowed(ch, now + 400)
        check("30分钟内第4次重启被挡（预算3次）",
              not wd._restart_allowed(ch, now + 600)[0])
        check("窗口过去后恢复放行",
              wd._restart_allowed(ch, now + 1900)[0])
        wd2 = Watchdog({"state_dir": td}, dry_run=True)
        check("dry-run 只判断不记账",
              wd2._restart_allowed({"name": "TG", "unit": "x.service"},
                                   now)[0]
              and not (pathlib.Path(td) / "restart_budget.json")
              .read_text().count("TG"))
    # QQ 新号三天慢档：一套机制按年龄选参数（TG/DC 不配年龄档位）
    if _QQ_AGE is not None:
        with tempfile.TemporaryDirectory() as td:
            now = int(time.time())
            age_file = str(pathlib.Path(td) / "qq_age_state.json")
            _QQ_AGE.ensure_state(age_file, "APP_A", False, now=now - 7200)
            _QQ_AGE.record_ready(age_file, "APP_A", now=now - 3600)
            wd = Watchdog({"state_dir": td}, dry_run=True)
            ch = {"name": "QQ", "unit": "qq.service",
                  "qq_age_state_file": age_file, "qq_age_mode": "auto",
                  "health_cmd": ["python3", "-c",
                                 "import json;print(json.dumps("
                                 "{'bound':True,'gateway_connected':False,"
                                 "'daemon_heartbeat_age_secs':10}))"]}
            (pathlib.Path(td) / "channel_health.json").write_text(json.dumps(
                {"QQ": {"unhealthy_since": now - 60}}))
            okk = wd.check_gateway(ch, now=now)
            check("新号档不健康未满5分钟不重启",
                  not okk and any(a.startswith("restart-deferred")
                                  for a in wd.actions)
                  and wd.qq_age["QQ"]["profile"] == "new")
            (pathlib.Path(td) / "channel_health.json").write_text(json.dumps(
                {"QQ": {"unhealthy_since": now - 400}}))
            wd.actions.clear()
            wd.check_gateway(ch, now=now)
            check("新号档不健康满5分钟才重启",
                  any(a.startswith("restart ") for a in wd.actions))
            ch_dead = dict(ch, health_cmd=["python3", "-c", "pass"])
            (pathlib.Path(td) / "channel_health.json").write_text(json.dumps(
                {"QQ": {"unhealthy_since": now - 10}}))
            wd.actions.clear()
            wd.check_gateway(ch_dead, now=now)
            check("新号档进程直接没了不等确认立即重启",
                  any(a.startswith("restart ") for a in wd.actions))
            new_params = _QQ_AGE.PROFILES["new"]
            mat_params = _QQ_AGE.PROFILES["mature"]
            wd2 = Watchdog({"state_dir": td})
            check("新号档重启间隔10分钟、6小时最多3次",
                  wd2._restart_allowed(ch, now, new_params)[0]
                  and not wd2._restart_allowed(ch, now + 300, new_params)[0]
                  and wd2._restart_allowed(ch, now + 600, new_params)[0]
                  and wd2._restart_allowed(ch, now + 1200, new_params)[0]
                  and not wd2._restart_allowed(ch, now + 1800, new_params)[0])
            check("预算跨档不清零：切成熟档仍数最近30分钟记录",
                  not wd2._restart_allowed(ch, now + 1500, mat_params)[0]
                  and wd2._restart_allowed(ch, now + 3001, mat_params)[0])
            # 满72小时+稳定30分钟毕业落盘
            _QQ_AGE.save_state(
                {"appid_hash": _QQ_AGE.appid_hash("APP_A"), "kind": "ready",
                 "first_ready_at": now - 73 * 3600}, age_file)
            ch_ok = dict(ch, health_cmd=["python3", "-c",
                         "import json;print(json.dumps("
                         "{'bound':True,'gateway_connected':True,"
                         "'daemon_heartbeat_age_secs':5}))"])
            (pathlib.Path(td) / "channel_health.json").write_text(json.dumps(
                {"QQ": {"healthy_since": now - 1800}}))
            wd3 = Watchdog({"state_dir": td})
            check("满72小时稳定30分钟切成熟档并毕业落盘",
                  wd3.check_gateway(ch_ok, now=now)
                  and wd3.qq_age["QQ"]["profile"] == "mature"
                  and _QQ_AGE.load_state(age_file)["kind"] == "mature")
            ch_manual = dict(ch, qq_age_mode="mature")
            wd4 = Watchdog({"state_dir": td}, dry_run=True)
            check("手动档位覆盖（看门狗侧）",
                  wd4._qq_age_info(ch_manual, now)["profile"] == "mature")
    with tempfile.TemporaryDirectory() as td:
        wd = Watchdog({"state_dir": td}, dry_run=True)
        ch = {"name": "QQ", "ready_key": "bound"}
        check("健康判定: 心跳0秒合法、缺bound/缺心跳不ok、沙箱不ok",
              wd._gateway_ok(ch, {"bound": True,
                                  "gateway_connected": True,
                                  "daemon_heartbeat_age_secs": 0,
                                  "api_base": "https://api.sgroup.qq.com"})
              and not wd._gateway_ok(ch, {"bound": False,
                                          "gateway_connected": True,
                                          "daemon_heartbeat_age_secs": 0})
              and not wd._gateway_ok(ch, {"bound": True,
                                          "gateway_connected": True})
              and not wd._gateway_ok(
                  ch, {"bound": True, "gateway_connected": True,
                       "daemon_heartbeat_age_secs": 0,
                       "api_base":
                       "https://sandbox.api.sgroup.qq.com"}))
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    import sys as _sys
    if "--selftest" in _sys.argv:
        raise SystemExit(selftest())
    main()
