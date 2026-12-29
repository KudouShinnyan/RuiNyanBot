#!/usr/bin/env python3
"""秒回追问状态（共享模块，各适配器共用一份实现）。

核心无参指令回 {"prompt_cmd": "面板", "text": "发我 UID..."} 时，
适配器用 PromptStore.note_result() 按「群键+发送者」存 10 分钟；
下一条不带斜杠/@ 的消息经 resolve() 判定：
  - 答案像答案（valid_answer 校验表）-> 拼回 "/面板 <答案>" 走秒回；
  - 取消词 -> 清状态，回「好，取消了。」；
  - 带 @（mentioned_bot 或正文以 @ 开头）-> 清状态、走 AI 思考，
    不被追问模板当参数吞（本地口径，见 adapters/COMMON.md）；
  - 新斜杠指令 -> 清旧状态（supersede），指令本身照常处理，
    它若再回 prompt_cmd 会存新状态；
  - 不像答案的闲聊 -> 不劫持、不清状态（10 分钟内还能回答案）；
  - 超时 -> 清状态当没这回事。
prompt_cmd 可带空格（如「唱歌 音频」），拼回用它本身作指令前缀。
状态文件是适配器本地运行时文件（0600 由目录权限管），不入仓；
各适配器默认存自己目录 prompt_state.json，可用配置 prompt_state_file 改。
"""
import json
import os
import re
import threading
import time

TTL_SECS = 600  # 10 分钟，与本地桥一致
CANCEL_RE = re.compile(
    r"^(取消|算了|不用了|没事了|キャンセル|やめる|やっぱりやめる"
    r"|cancel|never ?mind)[。！!~～]*$", re.I)
# 带附件直接处理类追问：下一条带附件消息（caption 作参数）即答案
MEDIA_PROMPT_CMDS = ("转文字", "字幕", "压缩视频", "像素画", "滤镜",
                     "表情包", "OCR", "文档转换", "图片处理", "文件整理",
                     "变声", "音频剪辑", "调音器", "二维码识别", "图表")


def is_cancel(text):
    return bool(CANCEL_RE.match((text or "").strip()))


def valid_answer(cmd, text):
    """追问答案须像答案，否则是闲聊不劫持（校验表与本地桥同口径）。"""
    t = (text or "").strip()
    if not t:
        return False
    if cmd in ("自动兑换添加", "无尽自动兑换添加"):
        return bool(re.match(
            r"^(完成|好了|取消|结束|不用了|没有了)[。！!~～]*$", t)
            or re.match(
                r"^(玩家ID|ID|id)?\s*[:：]?\s*\d{5,12}([\s,，、:：\-]+"
                r"(区号?|州号?|服号?|鯖番号?|kid)?\s*[:：]?\s*\d{1,6}\s*"
                r"(区|州|服|鯖)?|\s*(区|州|服|鯖)\s*[:：]?\s*\d{1,6})$", t)
            or re.match(r"^\d{5,12}$", t))
    if cmd in ("面板", "全部角色", "深渊"):
        return bool(re.match(r"^\d{8,10}(\s+\S+)?$", t)) \
            or bool(re.match(r"^(星铁|崩铁|原神)\s+\d{8,10}(\s+\S+)?$", t))
    if cmd in ("攻略", "材料"):
        return (len(t) <= 14 and not t.startswith("/")
                and not re.search(r"[吗呢吧？?。！!]", t)
                and not re.search(r"(怎么|如何|为什么|配队|圣遗物|抽不抽)", t))
    if cmd == "天气":
        return (len(t) <= 12 and not t.startswith("/")
                and not re.search(r"[吗呢吧？?。！!]", t)
                and not re.search(r"(怎么样|如何|天气|下雨|冷不冷|热不热)", t))
    if cmd == "翻译":
        if re.match(r"^(你好|谢谢|哈哈+|在吗|晚安|早安|好的|嗯+|哦+|知道了"
                    r"|没事|拜拜)[。！!~～]*$", t):
            return False
        return len(t) <= 500
    if cmd == "猜拳":
        return bool(re.match(
            r"^(石头|剪刀|布|锤|拳头|剪|包|✊|✌️?|🖐️?|✋|グー|チョキ|パー"
            r"|rock|paper|scissors)(\s+\d+)?$", t, re.I))
    if cmd == "掷骰子":
        return bool(re.match(r"^(\d*d\d+([+-]\d+)?|\d{1,3}|\S{1,10}\s+\d{1,3})$",
                             t, re.I))
    if cmd in ("轮盘", "21点"):
        return bool(re.match(r"^-?\d+$", t))
    if cmd == "代码":
        return 2 <= len(t) <= 2000 and not is_cancel(t)
    if cmd == "唱歌 音频":
        return bool(re.match(
            r"^(干声|乾聲|伴奏|混音|人声|人聲|完整版|成品|ボーカル|ミックス"
            r"|vocal|instrumental|mix|dry|full)(版)?[。！!~～]*$", t, re.I))
    if cmd in ("唱歌", "编曲", "唱歌编曲", "生图", "生视频"):
        return 1 <= len(t) <= 2000 and not is_cancel(t)
    if cmd in ("音效", "环境音"):
        return 1 <= len(t) <= 30 and not is_cancel(t)
    if cmd in MEDIA_PROMPT_CMDS or cmd in ("说", "语音回"):
        return 1 <= len(t) <= 500 and not is_cancel(t)
    if cmd in ("小工具", "单位换算", "图表", "二维码识别", "条码", "随机生成",
               "背单词", "鼓机", "节拍器", "合唱", "电台剧", "动态漫",
               "文字冒险"):
        return 1 <= len(t) <= 200 and not is_cancel(t)
    if cmd in ("玩家查询", "玩家英雄", "玩家装备", "玩家兵种", "玩家排名",
               "战力构成"):
        return bool(re.match(r"^\d{5,12}$", t))
    if cmd in ("联盟查询", "联盟成员"):
        return bool(re.match(r"^\d{1,6}\s+\S+$", t))
    if cmd == "区排行榜":
        return bool(re.match(r"^\d{1,6}$", t))
    if cmd == "巡检":
        return bool(re.match(
            r"^(兑换码|兌換碼|礼包码|ギフトコード|codes?|redeem|股票|株式"
            r"|stocks?|邮箱|郵箱|信箱|邮件|メール|e?mail|inbox)"
            r"(\s*(开|開啟|开启|開|关|關閉|关闭|關|オン|オフ|on|off|状态"
            r"|狀態|状態|status))?$", t, re.I))
    # 未登记校验的 prompt_cmd：短文本当答案，长篇闲聊不劫持
    return len(t) <= 60 and not is_cancel(t)


class PromptStore:
    """按 (group_key, user_id) 存追问状态，文件落盘跨重启（10 分钟）。"""

    def __init__(self, path, ttl=TTL_SECS, clock=time.time):
        self.path = path
        self.ttl = ttl
        self.clock = clock
        self._lock = threading.Lock()

    @staticmethod
    def _key(group_key, user_id):
        return f"{group_key}:{user_id}"

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save(self, data):
        d = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(d, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def set(self, group_key, user_id, prompt_cmd, raw=None):
        if not prompt_cmd:
            return
        with self._lock:
            data = self._load()
            data[self._key(group_key, user_id)] = {
                "cmd": str(prompt_cmd), "raw": raw or str(prompt_cmd),
                "at": self.clock()}
            # 顺手清过期，文件不无限长
            now = self.clock()
            data = {k: v for k, v in data.items()
                    if now - v.get("at", 0) <= self.ttl}
            self._save(data)

    def peek(self, group_key, user_id):
        rec = self._load().get(self._key(group_key, user_id))
        if rec and self.clock() - rec.get("at", 0) <= self.ttl:
            return rec
        return None

    def clear(self, group_key, user_id):
        with self._lock:
            data = self._load()
            if data.pop(self._key(group_key, user_id), None) is not None:
                self._save(data)

    def note_result(self, group_key, user_id, result):
        """核心结果带 prompt_cmd 就存追问；不带则清旧状态（已答完/被取代）。"""
        cmd = (result or {}).get("prompt_cmd")
        if cmd:
            self.set(group_key, user_id, cmd)
        else:
            self.clear(group_key, user_id)

    def resolve(self, group_key, user_id, text, mentioned_bot=False,
                has_attachments=False):
        """判定下一条消息与追问的关系，返回 action dict：
        answer{text=拼好的指令} / cancel / ai（带@走思考）/
        command（新指令取代）/ ignore（闲聊不劫持）/ none（无状态）。"""
        rec = self.peek(group_key, user_id)
        t = (text or "").strip()
        if not rec:
            return {"action": "none"}
        cmd = rec["cmd"]
        if mentioned_bot or t.startswith("@"):
            self.clear(group_key, user_id)
            return {"action": "ai", "cmd": cmd}
        if t[:1] in ("/", "#"):
            self.clear(group_key, user_id)
            return {"action": "command", "cmd": cmd}
        if cmd in MEDIA_PROMPT_CMDS and has_attachments:
            self.clear(group_key, user_id)
            return {"action": "answer", "cmd": cmd,
                    "text": f"/{rec.get('raw') or cmd}" + (f" {t}" if t else "")}
        if not t:
            return {"action": "ignore", "cmd": cmd}
        if cmd not in ("自动兑换添加", "无尽自动兑换添加") and is_cancel(t):
            self.clear(group_key, user_id)
            return {"action": "cancel", "cmd": cmd}
        if valid_answer(cmd, t):
            self.clear(group_key, user_id)
            return {"action": "answer", "cmd": cmd,
                    "text": f"/{rec.get('raw') or cmd} {t}"}
        return {"action": "ignore", "cmd": cmd}


def store_for(cfg, here):
    """适配器统一取 store：配置 prompt_state_file（相对适配器目录）。"""
    p = (cfg or {}).get("prompt_state_file") or "prompt_state.json"
    if not os.path.isabs(p):
        p = os.path.join(here, p)
    return PromptStore(p)


def selftest():
    import tempfile
    ok = []

    def check(name, cond):
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name)

    with tempfile.TemporaryDirectory() as td:
        now = [1000.0]
        store = PromptStore(os.path.join(td, "p.json"),
                            clock=lambda: now[0])
        store.note_result("g1", "u1", {"prompt_cmd": "面板", "text": "发UID"})
        r = store.resolve("g1", "u1", "100000001")
        check("/面板 追问后回 UID 命中拼回指令",
              r["action"] == "answer" and r["text"] == "/面板 100000001")
        check("答完状态清掉", store.peek("g1", "u1") is None)
        store.set("g1", "u1", "面板")
        r = store.resolve("g1", "u1", "@锐喵 帮我看看这个面板")
        check("追问后带@走 AI 不被吞、状态清掉",
              r["action"] == "ai" and store.peek("g1", "u1") is None)
        store.set("g1", "u1", "天气")
        check("闲聊不劫持且状态保留",
              store.resolve("g1", "u1", "今天天气怎么样啊")["action"]
              == "ignore" and store.peek("g1", "u1") is not None)
        check("取消词清状态回 cancel",
              store.resolve("g1", "u1", "算了")["action"] == "cancel"
              and store.peek("g1", "u1") is None)
        store.set("g1", "u1", "面板")
        check("新指令取代旧追问",
              store.resolve("g1", "u1", "/菜单")["action"] == "command"
              and store.peek("g1", "u1") is None)
        store.set("g1", "u1", "面板")
        now[0] += TTL_SECS + 1
        check("超 10 分钟超时失效",
              store.resolve("g1", "u1", "100000001")["action"] == "none")
        now[0] = 2000.0
        store.set("g1", "u2", "材料")
        check("按人隔离、材料答案校验",
              store.resolve("g1", "u1", "芙宁娜")["action"] == "none"
              and store.resolve("g1", "u2", "芙宁娜")["text"]
              == "/材料 芙宁娜")
        store.set("g1", "u1", "唱歌 音频")
        check("prompt_cmd 带空格拼回本身作前缀",
              store.resolve("g1", "u1", "伴奏")["text"] == "/唱歌 音频 伴奏")
        store.set("g1", "u1", "转文字")
        check("媒体类追问带附件直接处理",
              store.resolve("g1", "u1", "", has_attachments=True)["action"]
              == "answer")
        store.note_result("g1", "u1", {"text": "好了"})
        check("结果无 prompt_cmd 清状态", store.peek("g1", "u1") is None)
    print(f"selftest: {sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    import sys
    sys.exit(selftest() if "--selftest" in sys.argv else 0)
