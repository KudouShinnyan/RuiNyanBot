#!/usr/bin/env python3
"""入站事件去重 SeenStore（批次8，单一实现，各适配器共用）。

key = sha256(f"{adapter}|{event}|{group}|{msg_id}")[:32]，只存哈希
与时间戳，不存原始 id/正文（状态文件泄漏也不暴露群/用户标识）。
check_and_mark 必须在白名单/门卫通过之后、进核心之前调用：
未批准群/陌生人私聊不占去重表（批准后同条重放还能处理）；
处理失败可 unmark 让平台重放时重试。封顶 cap 条、TTL 过期清理，
锁 + 原子写（0600），多进程/多线程同文件安全靠文件锁串行化。
"""
import hashlib
import json
import os
import threading
import time

try:
    import fcntl
except ImportError:  # 非 POSIX 退化为进程内锁
    fcntl = None

DEFAULT_CAP = 2000
DEFAULT_TTL_SECS = 7 * 86400


def seen_key(adapter, event, group, msg_id):
    raw = f"{adapter}|{event}|{group}|{msg_id}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class SeenStore:
    def __init__(self, path, cap=DEFAULT_CAP, ttl=DEFAULT_TTL_SECS):
        self.path = str(path)
        self.cap = int(cap)
        self.ttl = float(ttl)
        self._lock = threading.Lock()

    # -- 文件层：锁文件串行化读-改-写，临时文件+rename 原子替换
    def _locked(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)),
                    exist_ok=True)
        lock_path = self.path + ".lock"
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        return fd

    def _unlock(self, fd):
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save(self, data):
        tmp = f"{self.path}.tmp.{os.getpid()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)
        os.chmod(self.path, 0o600)

    def _prune(self, data, now):
        data = {k: v for k, v in data.items()
                if now - float(v or 0) <= self.ttl}
        if len(data) > self.cap:  # 留最新 cap 条
            data = dict(sorted(data.items(), key=lambda kv: kv[1])
                        [-self.cap:])
        return data

    def check_and_mark(self, adapter, event, group, msg_id, now=None):
        """已见过返回 True（调用方丢弃）；没见过标记并返回 False。
        msg_id 为空时不去重（返回 False 且不标记），防无 id 事件互杀。"""
        if msg_id is None or str(msg_id) == "":
            return False
        now = time.time() if now is None else now
        key = seen_key(adapter, event, group, msg_id)
        with self._lock:
            fd = self._locked()
            try:
                data = self._prune(self._load(), now)
                if key in data:
                    return True
                data[key] = now
                self._save(self._prune(data, now))
                return False
            finally:
                self._unlock(fd)

    def unmark(self, adapter, event, group, msg_id):
        """处理失败撤销标记，平台重放时可重试。"""
        if msg_id is None or str(msg_id) == "":
            return
        key = seen_key(adapter, event, group, msg_id)
        with self._lock:
            fd = self._locked()
            try:
                data = self._load()
                if data.pop(key, None) is not None:
                    self._save(data)
            finally:
                self._unlock(fd)

    def __len__(self):
        return len(self._load())


def store_for(cfg, base_dir, default="seen.json"):
    """适配器统一入口：cfg seen_file（相对适配器目录）+ 可选 cap/ttl。"""
    p = (cfg or {}).get("seen_file") or default
    if not os.path.isabs(p):
        p = os.path.join(base_dir, p)
    return SeenStore(p, cap=(cfg or {}).get("seen_cap", DEFAULT_CAP),
                     ttl=(cfg or {}).get("seen_ttl_secs",
                                         DEFAULT_TTL_SECS))


def selftest():
    import tempfile
    ok = []

    def check(name, cond):
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name)

    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "seen.json")
        s = SeenStore(path, cap=3, ttl=100)
        check("首见放行、重放拦截",
              not s.check_and_mark("qq-official", "GROUP", "G1", "m1",
                                   now=1000)
              and s.check_and_mark("qq-official", "GROUP", "G1", "m1",
                                   now=1001))
        check("同 msg_id 不同群/适配器不互杀",
              not s.check_and_mark("qq-official", "GROUP", "G2", "m1",
                                   now=1002)
              and not s.check_and_mark("telegram", "message", "G1", "m1",
                                       now=1003))
        raw = open(path, encoding="utf-8").read()
        check("只存哈希不存原始 id/群键",
              "m1" not in raw and "G1" not in raw
              and oct(os.stat(path).st_mode)[-3:] == "600")
        s.unmark("qq-official", "GROUP", "G1", "m1")
        check("unmark 后可重试",
              not s.check_and_mark("qq-official", "GROUP", "G1", "m1",
                                   now=1004))
        check("TTL 过期后不再拦截",
              not s.check_and_mark("qq-official", "GROUP", "G1", "m1",
                                   now=1004 + 101))
        for i in range(5):
            s.check_and_mark("a", "e", "g", f"x{i}", now=2000 + i)
        check("封顶 cap 条", len(s) == 3)
        check("空 msg_id 不去重不标记",
              not s.check_and_mark("a", "e", "g", "", now=3000)
              and not s.check_and_mark("a", "e", "g", None, now=3000))
        check("key 形状 sha256 前32",
              len(seen_key("a", "b", "c", "d")) == 32)
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    import sys
    sys.exit(selftest() if "--selftest" in sys.argv else 0)
