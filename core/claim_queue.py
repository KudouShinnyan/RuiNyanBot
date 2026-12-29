#!/usr/bin/env python3
"""群回复合并 claim 队列参考实现（共享模块，单一实现）。

规格见 adapters/COMMON.md「群回复合并 claim 租约」，本模块是其
参考实现：智能体模式下同一群/频道/私聊同时只让一个 worker 思考，
不同组并行。本地桥（QQ/TG/DC）与抄作业者共用这份逻辑，不要各写一套。

口径（与 COMMON.md 一致）：
- 租约 120 秒；带 token 复查 pending 刷新租约并收思考期间的新消息。
- pending 一次只 claim 最老的一组（一个群/私聊/频道），其余留给
  并行 worker；同组串行、不同组并行；后到 worker 看到 busy 安静退出
  （pending 返回 token=None 时不要抢）。
- 慢任务 claim-release：条目标 slow、释放 claim，生成完照常发送
  （发送不校验 slow 条目）；结案后 dismiss 显式清理，dismiss 只放行
  slow/slow_reclaimed 条目，普通条目不可 dismiss 防静默丢弃。
- 发送带 claim token 防双发：条目已被新 token 活 claim（原 worker
  租约过期迟到）时 check_send 返回 claim_lost、不发送，worker 安静
  退出不重发不换 id 重试；不带 token 的发送不校验（兼容旧脚本）；
  租约过期但没人接手的条目放行并重新 claim 给发送者，不丢回复；
  放行时刷新发送者租约，防发送途中过期被抢。
- 守护 sweep：回收过期孤儿 claim 并唤醒（孤儿重唤醒节流 45 秒）；
  无活 claim 覆盖又压了 25 秒以上的条目（漏唤醒兜底）主动唤醒，
  之后按 45 秒节流；slow 超 20 分钟未发出取消 slow 重新可 claim
  并唤醒，回收上限 2 次防无限唤醒，带 slow_reclaimed 的条目先
  确认没发过再重新生成/发送。未过期 claim 不动，不误抢活 worker。
- 独立触发类条目（回怼/watch）用独立 claim key（group_key 加后缀，
  如 "g1#watch"），不与同群 @ 消息同批合并。

存储：单个 JSON 文件（entries + claims + wake 节流），文件锁 +
原子写，多进程安全。队列文件是运行时状态（含群/用户标识），不入仓
（.gitignore 与脱敏扫描黑名单已挡 claim_queue.json）。

用法（桥接脚本/守护调用）：
  python3 core/claim_queue.py --data-dir <dir> enqueue --group g1 --text '...'
  python3 core/claim_queue.py --data-dir <dir> pending [--claim <token>]
  python3 core/claim_queue.py --data-dir <dir> claim-release --claim <token>
  python3 core/claim_queue.py --data-dir <dir> check-send --entry <id> --claim <token>
  python3 core/claim_queue.py --data-dir <dir> dismiss --entry <id>
  python3 core/claim_queue.py --data-dir <dir> complete --entry <id>
  python3 core/claim_queue.py --data-dir <dir> sweep
  python3 core/claim_queue.py claim-sim    # 隔离自测（只用临时目录）
输出一行 JSON。
"""
import argparse
import fcntl
import json
import os
import sys
import time
import uuid

LEASE_SECS = 120          # claim 租约
ORPHAN_THROTTLE_SECS = 45  # 孤儿/积压重唤醒节流
BACKLOG_WAKE_SECS = 25     # 无 claim 积压超过此秒数主动唤醒
SLOW_TIMEOUT_SECS = 20 * 60  # slow 条目超时回收
MAX_RECLAIM = 2            # slow 回收上限，防无限唤醒


class ClaimQueue:
    def __init__(self, path, lease=LEASE_SECS,
                 orphan_throttle=ORPHAN_THROTTLE_SECS,
                 backlog_wake=BACKLOG_WAKE_SECS,
                 slow_timeout=SLOW_TIMEOUT_SECS,
                 max_reclaim=MAX_RECLAIM, clock=time.time):
        self.path = path
        self.lease = lease
        self.orphan_throttle = orphan_throttle
        self.backlog_wake = backlog_wake
        self.slow_timeout = slow_timeout
        self.max_reclaim = max_reclaim
        self.clock = clock

    # ---------------------------------------------------------- 存储
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("entries", [])
                data.setdefault("claims", {})
                data.setdefault("wake_at", {})
                return data
        except Exception:
            pass
        return {"entries": [], "claims": {}, "wake_at": {}}

    def _save(self, data):
        d = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(d, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def _locked(self, fn):
        d = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(d, exist_ok=True)
        with open(self.path + ".lock", "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = self._load()
            result, dirty = fn(data)
            if dirty:
                self._save(data)
            return result

    # ---------------------------------------------------------- 入队
    def enqueue(self, group_key, entry=None, **fields):
        e = dict(entry or {})
        e.update(fields)
        e.setdefault("id", uuid.uuid4().hex[:16])
        e["group_key"] = str(group_key)
        e.setdefault("at", self.clock())
        e.setdefault("slow", False)
        e.setdefault("reclaim_count", 0)

        def fn(data):
            data["entries"].append(e)
            return {"ok": True, "entry": e}, True
        return self._locked(fn)

    # ---------------------------------------------------------- claim
    def _live_claim(self, data, group_key, now):
        c = data["claims"].get(group_key)
        if c and c.get("expires_at", 0) > now:
            return c
        return None

    def pending(self, token=None):
        """claim 最老一组未被活 claim 覆盖的非 slow 条目。

        带 token 且租约活着：刷新租约，返回该组全部非 slow 条目
        （含思考期间新到的，合并/排队由 worker 决定）。
        无可 claim（全被别人 claim 或队列空）：token=None，worker
        安静退出。一次只 claim 一组，其余组留给并行 worker。"""
        now = self.clock()

        def fn(data):
            if token:
                for gk, c in data["claims"].items():
                    if c.get("token") == token and \
                            c.get("expires_at", 0) > now:
                        c["expires_at"] = now + self.lease
                        entries = [e for e in data["entries"]
                                   if e["group_key"] == gk
                                   and not e.get("slow")]
                        c["entry_ids"] = [e["id"] for e in entries]
                        return {"ok": True, "token": token,
                                "group_key": gk, "entries": entries,
                                "expires_at": c["expires_at"]}, True
            # 最老的一组：按组内最老非 slow 条目的时间排序
            groups = {}
            for e in data["entries"]:
                if e.get("slow"):
                    continue
                gk = e["group_key"]
                if self._live_claim(data, gk, now):
                    continue
                groups.setdefault(gk, []).append(e)
            if not groups:
                return {"ok": True, "token": None, "group_key": None,
                        "entries": []}, False
            gk = min(groups, key=lambda g: min(e["at"] for e in groups[g]))
            new_token = uuid.uuid4().hex
            entries = sorted(groups[gk], key=lambda e: e["at"])
            data["claims"][gk] = {
                "token": new_token, "expires_at": now + self.lease,
                "entry_ids": [e["id"] for e in entries]}
            return {"ok": True, "token": new_token, "group_key": gk,
                    "entries": entries,
                    "expires_at": now + self.lease}, True
        return self._locked(fn)

    def claim_release(self, token, entry_ids=None):
        """慢任务释放：条目标 slow 并释放整组 claim，同组其余文字
        条目立刻可被新 worker claim（慢任务不堵文字）。"""
        now = self.clock()

        def fn(data):
            released = []
            for gk, c in list(data["claims"].items()):
                if c.get("token") != token:
                    continue
                ids = entry_ids if entry_ids is not None \
                    else list(c.get("entry_ids") or [])
                for e in data["entries"]:
                    if e["id"] in ids and e["group_key"] == gk:
                        e["slow"] = True
                        e["slow_since"] = now
                        released.append(e["id"])
                # 慢任务释放整组 claim：原 worker 去生成慢任务，
                # 同组其余文字条目立刻可被新 worker claim，不堵文字
                del data["claims"][gk]
            return {"ok": bool(released), "released": released}, \
                bool(released)
        return self._locked(fn)

    # ---------------------------------------------------------- 发送校验
    def check_send(self, entry_id, token=None):
        """发送前归属校验。返回 {ok, result: ok|claim_lost|not_found}。
        claim_lost 时不许发送，worker 安静退出。"""
        now = self.clock()

        def fn(data):
            entry = next((e for e in data["entries"]
                          if e["id"] == entry_id), None)
            if entry is None:
                return {"ok": False, "result": "not_found"}, False
            if entry.get("slow") or not token:
                # slow 条目（claim-release 后）与无 token 发送不校验
                return {"ok": True, "result": "ok"}, False
            gk = entry["group_key"]
            c = self._live_claim(data, gk, now)
            if c and c.get("token") != token:
                return {"ok": False, "result": "claim_lost"}, False
            # 自己活 claim 刷新；过期/无 claim 放行并重新 claim 给发送者
            data["claims"][gk] = {
                "token": token, "expires_at": now + self.lease,
                "entry_ids": [e["id"] for e in data["entries"]
                              if e["group_key"] == gk
                              and not e.get("slow")]}
            return {"ok": True, "result": "ok"}, True
        return self._locked(fn)

    # ---------------------------------------------------------- 结案
    def complete(self, entry_id, token=None):
        """条目已回复/已处理：移出队列；带 token 时校验归属，
        别人的活 claim 条目不许代结案（返回 claim_lost）。"""
        now = self.clock()

        def fn(data):
            entry = next((e for e in data["entries"]
                          if e["id"] == entry_id), None)
            if entry is None:
                return {"ok": False, "result": "not_found"}, False
            if token and not entry.get("slow"):
                c = self._live_claim(data, entry["group_key"], now)
                if c and c.get("token") != token:
                    return {"ok": False, "result": "claim_lost"}, False
            data["entries"] = [e for e in data["entries"]
                               if e["id"] != entry_id]
            gk = entry["group_key"]
            c = data["claims"].get(gk)
            if c:
                c["entry_ids"] = [i for i in c.get("entry_ids") or []
                                  if i != entry_id]
                if not c["entry_ids"] and not any(
                        e["group_key"] == gk and not e.get("slow")
                        for e in data["entries"]):
                    del data["claims"][gk]
            return {"ok": True, "result": "completed"}, True
        return self._locked(fn)

    def dismiss(self, entry_id):
        """显式清理 slow 条目（主动发送不自动清，结案后必须 dismiss）。
        普通 @/主人条目不可 dismiss，防静默丢弃。"""
        def fn(data):
            entry = next((e for e in data["entries"]
                          if e["id"] == entry_id), None)
            if entry is None:
                return {"ok": False, "result": "not_found"}, False
            if not (entry.get("slow") or entry.get("slow_reclaimed")):
                return {"ok": False, "result": "not_slow"}, False
            data["entries"] = [e for e in data["entries"]
                               if e["id"] != entry_id]
            return {"ok": True, "result": "dismissed"}, True
        return self._locked(fn)

    # ---------------------------------------------------------- 守护巡检
    def sweep(self):
        """守护巡检（约每 10 秒）：回收孤儿 claim、积压唤醒、slow
        超时回收。返回 {wake: [group_key...], reclaimed_slow: [id...]}，
        调用方对 wake 的组重写队列文件/触发 hook 唤醒新 worker。"""
        now = self.clock()

        def fn(data):
            wake = []

            def want_wake(gk):
                last = data["wake_at"].get(gk, 0)
                if now - last >= self.orphan_throttle:
                    data["wake_at"][gk] = now
                    if gk not in wake:
                        wake.append(gk)
                    return True
                return False

            # 孤儿 claim：租约过期但条目还在 -> 删 claim + 节流唤醒
            for gk, c in list(data["claims"].items()):
                if c.get("expires_at", 0) <= now:
                    del data["claims"][gk]
                    if any(e["group_key"] == gk and not e.get("slow")
                           for e in data["entries"]):
                        want_wake(gk)
            # slow 超时回收（上限防无限唤醒）
            reclaimed = []
            for e in data["entries"]:
                if e.get("slow") and now - e.get("slow_since", now) \
                        >= self.slow_timeout:
                    if e.get("reclaim_count", 0) < self.max_reclaim:
                        e["slow"] = False
                        e["slow_reclaimed"] = True
                        e["reclaim_count"] = e.get("reclaim_count", 0) + 1
                        e["at"] = now  # 回收后按新条目排队
                        reclaimed.append(e["id"])
                        want_wake(e["group_key"])
                    else:
                        e["reclaim_exhausted"] = True  # 不再唤醒
            # 无 claim 积压 25 秒漏唤醒兜底（45 秒节流）
            for e in data["entries"]:
                if e.get("slow"):
                    continue
                gk = e["group_key"]
                if not self._live_claim(data, gk, now) \
                        and now - e.get("at", now) >= self.backlog_wake:
                    want_wake(gk)
            return {"ok": True, "wake": wake,
                    "reclaimed_slow": reclaimed}, True
        return self._locked(fn)


def queue_for(data_dir):
    return ClaimQueue(os.path.join(data_dir, "claim_queue.json"))


def claim_sim():
    """隔离自测（只用临时目录）：双发拦截、孤儿回收、并行分组、
    慢任务释放、积压唤醒、回收上限、dismiss 护栏。"""
    import tempfile
    ok = []

    def check(name, cond):
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name)

    with tempfile.TemporaryDirectory() as td:
        now = [1000.0]
        q = ClaimQueue(os.path.join(td, "claim_queue.json"),
                       clock=lambda: now[0])
        q.enqueue("g1", text="一")
        q.enqueue("g1", text="二")
        q.enqueue("g2", text="三")
        p1 = q.pending()
        check("一次只 claim 最老一组（g1 两条）",
              p1["group_key"] == "g1" and len(p1["entries"]) == 2)
        p2 = q.pending()
        check("不同组并行（g2 被第二个 worker claim）",
              p2["group_key"] == "g2" and p2["token"] != p1["token"])
        p3 = q.pending()
        check("同组串行：无可 claim 时 token=None 安静退出",
              p3["token"] is None and p3["entries"] == [])
        q.enqueue("g1", text="思考期间新消息")
        p1b = q.pending(token=p1["token"])
        check("带 token 复查收新消息并刷新租约",
              len(p1b["entries"]) == 3
              and p1b["expires_at"] == now[0] + LEASE_SECS)
        # 双发拦截：p1 租约过期，g1 被新 worker 接手，p1 迟到发送被拦
        e1 = p1["entries"][0]["id"]
        now[0] += LEASE_SECS + 1
        sw = q.sweep()
        check("孤儿 claim 过期回收并唤醒",
              "g1" in sw["wake"] and "g2" in sw["wake"])
        sw2 = q.sweep()
        check("孤儿重唤醒 45 秒节流（不刷唤醒）", sw2["wake"] == [])
        p4 = q.pending()
        check("回收后新 worker 接手最老组", p4["group_key"] == "g1")
        check("迟到发送被拦 claim_lost（防双发）",
              q.check_send(e1, token=p1["token"])["result"] == "claim_lost")
        check("活 claim 持有者发送放行",
              q.check_send(e1, token=p4["token"])["ok"])
        check("无 token 发送不校验（兼容旧脚本）",
              q.check_send(e1)["ok"])
        # 慢任务释放：不堵同组文字，发送不校验，dismiss 清理
        slow_id = p4["entries"][0]["id"]
        rel = q.claim_release(p4["token"], entry_ids=[slow_id])
        q.enqueue("g1", text="慢任务期间的文字")
        p5 = q.pending()
        check("慢任务 claim-release 后同组可被新 worker claim",
              rel["released"] == [slow_id]
              and p5["group_key"] == "g1"
              and slow_id not in [e["id"] for e in p5["entries"]])
        check("slow 条目发送不校验",
              q.check_send(slow_id, token=p1["token"])["ok"])
        check("dismiss 只放行 slow、普通条目拒绝",
              q.dismiss(p5["entries"][0]["id"])["result"] == "not_slow"
              and q.dismiss(slow_id)["ok"])
        # 积压唤醒：无 claim 压 25 秒
        q2 = ClaimQueue(os.path.join(td, "q2.json"), clock=lambda: now[0])
        q2.enqueue("g9", text="漏唤醒")
        now[0] += BACKLOG_WAKE_SECS - 1
        check("积压未满 25 秒不唤醒", q2.sweep()["wake"] == [])
        now[0] += 1
        check("无 claim 积压 25 秒主动唤醒", q2.sweep()["wake"] == ["g9"])
        check("积压唤醒后 45 秒节流", q2.sweep()["wake"] == [])
        # slow 超时回收与上限
        q3 = ClaimQueue(os.path.join(td, "q3.json"), clock=lambda: now[0])
        q3.enqueue("g7", text="唱歌")
        pp = q3.pending()
        sid = pp["entries"][0]["id"]
        q3.claim_release(pp["token"])
        for i in range(MAX_RECLAIM):
            now[0] += SLOW_TIMEOUT_SECS
            sw = q3.sweep()
            assert sid in sw["reclaimed_slow"], sw
            pp = q3.pending()
            q3.claim_release(pp["token"])
            now[0] += ORPHAN_THROTTLE_SECS  # 过节流窗
        now[0] += SLOW_TIMEOUT_SECS
        sw = q3.sweep()
        check("slow 回收上限 2 次后不再唤醒",
              sw["reclaimed_slow"] == [] and "g7" not in sw["wake"])
        # 未过期 claim 不误抢
        q4 = ClaimQueue(os.path.join(td, "q4.json"), clock=lambda: now[0])
        q4.enqueue("g5", text="活 worker")
        pp = q4.pending()
        now[0] += 10
        check("未过期 claim sweep 不动、不误抢",
              q4.sweep()["wake"] == [] and q4.pending()["token"] is None)
        check("complete 结案移出队列",
              q4.complete(pp["entries"][0]["id"], token=pp["token"])["ok"]
              and q4.pending()["token"] is None)
    print(f"claim-sim: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="claim 队列参考实现")
    ap.add_argument("--data-dir", default=".",
                    help="队列文件目录（claim_queue.json 放这里）")
    ap.add_argument("cmd", choices=["enqueue", "pending", "claim-release",
                                    "check-send", "dismiss", "complete",
                                    "sweep", "claim-sim"])
    ap.add_argument("--group", default="")
    ap.add_argument("--text", default="")
    ap.add_argument("--claim", default=None)
    ap.add_argument("--entry", default="")
    a = ap.parse_args(argv)
    if a.cmd == "claim-sim":
        return claim_sim()  # 只用临时目录，不碰 --data-dir
    q = queue_for(a.data_dir)
    if a.cmd == "enqueue":
        r = q.enqueue(a.group, text=a.text)
    elif a.cmd == "pending":
        r = q.pending(token=a.claim)
    elif a.cmd == "claim-release":
        r = q.claim_release(a.claim)
    elif a.cmd == "check-send":
        r = q.check_send(a.entry, token=a.claim)
    elif a.cmd == "dismiss":
        r = q.dismiss(a.entry)
    elif a.cmd == "complete":
        r = q.complete(a.entry, token=a.claim)
    else:
        r = q.sweep()
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
