#!/usr/bin/env python3
"""12306 火车余票查询（只查不订）。

作者: 老滑稽, Apache-2.0。锐喵补充: 默认路线配置化、参数顺序放宽、
席别补全、缓存落数据目录原子写、守护进程默认关、三桥 dispatch 接入。

群里用法（裸发或斜杠都行）:
  查票                      # 用配置的默认路线查今天; 没配默认路线回用法
  查票 明天                 # 默认路线查明天
  查票 明天 广州南 虎门      # 日期在前
  查票 广州南 虎门          # 站名在前, 默认今天
  查票 广州南 虎门 明天      # 日期在后

命令行:
  python3 q12306.py 明天 广州南 虎门 [--next=6] [--json]
  python3 q12306.py --daemon   # 可选守护进程(默认关, 见 core/q12306.md)
  python3 q12306.py selftest

配置: data/q12306/config.json（0600, 不进仓）, 示例
examples/q12306_config.example.json。环境变量优先于配置文件:
Q12306_FROM / Q12306_TO（默认路线）、Q12306_SOCKS5（可选 SOCKS5 出口）、
Q12306_HTTPS_PROXY/https_proxy（HTTP CONNECT 出口）、Q12306_DAEMON=1（才走守护进程）、Q12306_DATA_DIR、
Q12306_CONFIG。

数据源: 12306 官方 leftTicket/queryG, 无 key、无账号登录。
机房 IP 易被风控, 住宅出口更稳; 查询结果本地缓存 45 秒防连刷。
"""
import base64
import datetime
import gzip
import json
import os
import socket
import ssl
import sys
import tempfile
import time
import urllib.parse

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("Q12306_DATA_DIR") or os.path.join(BASE, "data", "q12306")
CONFIG_PATH = os.environ.get("Q12306_CONFIG") or os.path.join(DATA_DIR, "config.json")
HOST = "kyfw.12306.cn"
COOKIE_TTL = 20 * 60
RESULT_TTL = 45
NET_TIMEOUT = 15

USAGE = ("查火车余票这样发：\n"
         "查票 明天 广州南 虎门\n"
         "查票 广州南 虎门（默认今天，日期也可放最后）\n"
         "配了默认路线后只发「查票」或「查票 明天」就行。")

# 常用站先内置，查不到再拉全量站名表缓存
STATIONS = {
    "虎门": "IUQ", "广州南": "IZQ", "广州": "GZQ", "广州东": "GGQ",
    "广州北": "GBQ", "深圳北": "IOQ", "深圳": "SZQ", "福田": "NZQ",
    "东莞": "RTQ", "东莞东": "DMQ", "常平": "DAQ", "惠州南": "KNQ",
    "佛山西": "FOQ", "肇庆东": "FCQ", "珠海": "ZHQ", "中山": "ZSQ",
    "长沙南": "CWQ", "武汉": "WHN", "北京西": "BXP", "上海虹桥": "AOH",
    "杭州东": "HGH", "南京南": "NKH", "成都东": "ICW", "重庆北": "CUW",
    "西安北": "EAY", "郑州东": "ZAF", "南昌西": "NCG", "福州": "FZS",
    "厦门北": "XKS", "昆明南": "KOM", "贵阳北": "KQW", "南宁东": "NFZ",
}

# 12306 result 字段索引（多源公开资料核对一致）:
# 21 高级软卧 23 软卧/一等卧 25 特等座 26 无座 28 硬卧/二等卧
# 29 硬座 30 二等座 31 一等座 32 商务座 33 动卧。
# 软座索引各资料说法不一（24/27）, 拿不准不列。
SEATS = [(32, "商务"), (31, "一等"), (30, "二等"), (25, "特等"),
         (33, "动卧"), (21, "高级软卧"), (23, "软卧"), (28, "硬卧"),
         (29, "硬座"), (26, "无座")]

DATE_WORDS = {"今天": 0, "今日": 0, "today": 0,
              "明天": 1, "明日": 1, "tomorrow": 1,
              "后天": 2, "明后天": 2, "明後日": 2}


class UserError(Exception):
    """大白话报错, 直接回给群友, 不抛 traceback。"""


def _path(name):
    return os.path.join(DATA_DIR, name)


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def default_route(cfg=None):
    cfg = load_config() if cfg is None else cfg
    frm = (os.environ.get("Q12306_FROM") or cfg.get("default_from") or "").strip()
    to = (os.environ.get("Q12306_TO") or cfg.get("default_to") or "").strip()
    return (frm, to) if frm and to else (None, None)


def socks5_addr(cfg=None):
    cfg = load_config() if cfg is None else cfg
    return (os.environ.get("Q12306_SOCKS5") or cfg.get("socks5") or "").strip()


def daemon_enabled(cfg=None):
    cfg = load_config() if cfg is None else cfg
    env = os.environ.get("Q12306_DAEMON")
    if env is not None:
        return env.strip() in ("1", "true", "yes", "on")
    return bool(cfg.get("daemon_enabled"))


def atomic_write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)),
                               prefix=".tmp-q12306-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_json_heal(path, default):
    """缓存损坏自愈: 读不出就当没有, 不报错不卡死。"""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def shanghai_today():
    return datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))).date()


def parse_date_token(tok):
    """日期词/ISO 日期 -> date; 不是日期返回 None; 像日期但非法抛 UserError。"""
    low = tok.lower()
    if tok in DATE_WORDS:
        return shanghai_today() + datetime.timedelta(days=DATE_WORDS[tok])
    if low in DATE_WORDS:
        return shanghai_today() + datetime.timedelta(days=DATE_WORDS[low])
    if len(tok) == 10 and tok[4] == "-" and tok[7] == "-":
        try:
            return datetime.date.fromisoformat(tok)
        except ValueError:
            raise UserError(f"日期「{tok}」不对，写成 2026-12-31 这样，或者直接说明天。")
    return None


def parse_query(tokens, cfg=None):
    """tokens -> (date_iso, frm, to, next_n)。顺序放宽, 日期可前可后可省。"""
    nxt = None
    rest = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t.startswith("--next"):
            if "=" in t:
                v = t.split("=", 1)[1]
            else:
                i += 1
                v = tokens[i] if i < len(tokens) else ""
            try:
                nxt = int(v)
            except ValueError:
                raise UserError("--next 后面跟数字，比如 --next=6。")
            if nxt <= 0:
                raise UserError("--next 要大于 0。")
        elif t in ("--json",):
            pass
        else:
            rest.append(t)
        i += 1
    date = None
    stations = []
    for t in rest:
        d = parse_date_token(t)
        if d is not None:
            if date is not None:
                raise UserError("日期写了两个，留一个就行。\n" + USAGE)
            date = d
        else:
            stations.append(t)
    if date is None:
        date = shanghai_today()
    if date < shanghai_today():
        raise UserError("这个日期已经过去了，查今天或之后的吧。")
    if len(stations) == 0:
        frm, to = default_route(cfg)
        if not frm:
            raise UserError("还没配默认路线，先带上出发和到达站。\n" + USAGE)
    elif len(stations) == 2:
        frm, to = stations
    elif len(stations) == 1:
        raise UserError("只写了一个站，出发和到达都要写。\n" + USAGE)
    else:
        raise UserError("站名写多了，只写出发和到达两个站。\n" + USAGE)
    if frm == to:
        raise UserError("出发和到达是同一个站，换一个到达站吧。")
    return date.isoformat(), frm, to, nxt


def https_proxy_addr(cfg=None):
    cfg = load_config() if cfg is None else cfg
    return (os.environ.get("Q12306_HTTPS_PROXY")
            or os.environ.get("https_proxy")
            or os.environ.get("HTTPS_PROXY")
            or cfg.get("https_proxy") or "").strip()


def _proxy_connect(host, port, proxy):
    """HTTP CONNECT 代理（机房/容器出口常见）。凭证只用不回显。"""
    u = urllib.parse.urlparse(proxy if "://" in proxy else "http://" + proxy)
    if u.scheme.startswith("socks"):
        return socks_connect(host, port, f"{u.hostname}:{u.port or 1080}")
    s = socket.create_connection((u.hostname, u.port or 3128),
                                 timeout=NET_TIMEOUT)
    s.settimeout(NET_TIMEOUT)
    req = (f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n")
    if u.username:
        cred = base64.b64encode(
            f"{urllib.parse.unquote(u.username)}:"
            f"{urllib.parse.unquote(u.password or '')}".encode()).decode()
        req += f"Proxy-Authorization: Basic {cred}\r\n"
    req += "\r\n"
    s.sendall(req.encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = s.recv(4096)
        if not chunk:
            raise ConnectionError("代理连接被关闭")
        buf += chunk
    status = buf.split(b"\r\n", 1)[0].decode(errors="replace")
    if " 200 " not in status and not status.endswith(" 200"):
        raise ConnectionError(f"代理 CONNECT 失败: {status}")
    return s


def socks_connect(host, port, socks5):
    if not socks5:
        proxy = https_proxy_addr()
        if proxy:
            return _proxy_connect(host, port, proxy)
        return socket.create_connection((host, port), timeout=NET_TIMEOUT)
    if ":" not in socks5:
        raise UserError("SOCKS5 出口配置不对，要写成 host:port。")
    shost, sport = socks5.rsplit(":", 1)
    s = socket.create_connection((shost, int(sport)), timeout=NET_TIMEOUT)
    s.settimeout(NET_TIMEOUT)
    s.sendall(b"\x05\x01\x00")
    if s.recv(2) != b"\x05\x00":
        raise ConnectionError("SOCKS5 握手失败")
    h = host.encode()
    s.sendall(b"\x05\x01\x00\x03" + bytes([len(h)]) + h + port.to_bytes(2, "big"))
    r = s.recv(64)
    if len(r) < 2 or r[1] != 0:
        raise ConnectionError("SOCKS5 连接失败")
    return s


class Conn:
    """一条 TLS 连接复用多次请求（keep-alive）。"""
    def __init__(self, socks5=""):
        raw = socks_connect(HOST, 443, socks5)
        self.ss = ssl.create_default_context().wrap_socket(raw, server_hostname=HOST)
        self.ss.settimeout(NET_TIMEOUT)
        self.buf = b""

    def get(self, path, cookies=""):
        req = (f"GET {path} HTTP/1.1\r\nHost: {HOST}\r\n"
               "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
               "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36\r\n"
               "Accept: */*\r\nAccept-Encoding: gzip\r\n"
               "Referer: https://kyfw.12306.cn/otn/leftTicket/init\r\n")
        if cookies:
            req += f"Cookie: {cookies}\r\n"
        req += "\r\n"
        self.ss.sendall(req.encode())
        while b"\r\n\r\n" not in self.buf:
            c = self.ss.recv(16384)
            if not c:
                raise ConnectionError("连接被关闭")
            self.buf += c
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        head_s = head.decode(errors="replace")
        headers = {}
        for line in head_s.split("\r\n")[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers.setdefault(k.strip().lower(), []).append(v.strip())
        body = b""
        if "chunked" in ",".join(headers.get("transfer-encoding", [])):
            while True:
                while b"\r\n" not in self.buf:
                    self.buf += self.ss.recv(16384)
                line, self.buf = self.buf.split(b"\r\n", 1)
                n = int(line.strip() or b"0", 16)
                if n == 0:
                    while not self.buf.startswith(b"\r\n"):
                        if b"\r\n\r\n" in self.buf:
                            _, self.buf = self.buf.split(b"\r\n\r\n", 1)
                            break
                        self.buf += self.ss.recv(16384)
                    else:
                        self.buf = self.buf[2:]
                    break
                while len(self.buf) < n + 2:
                    self.buf += self.ss.recv(16384)
                body += self.buf[:n]
                self.buf = self.buf[n + 2:]
        else:
            n = int(headers.get("content-length", ["0"])[0])
            while len(self.buf) < n:
                self.buf += self.ss.recv(16384)
            body, self.buf = self.buf[:n], self.buf[n:]
        if "gzip" in ",".join(headers.get("content-encoding", [])):
            body = gzip.decompress(body)
        return head_s.split("\r\n")[0], headers, body


def load_cookies():
    d = load_json_heal(_path("cookies.json"), {})
    if isinstance(d, dict) and time.time() - d.get("ts", 0) < COOKIE_TTL:
        return d.get("cookies") or ""
    return ""


def save_cookies(cookies):
    try:
        atomic_write_json(_path("cookies.json"),
                          {"ts": time.time(), "cookies": cookies})
    except OSError:
        pass


def station_code(name, conn_holder):
    if name in STATIONS:
        return STATIONS[name]
    cache = load_json_heal(_path("stations.json"), {})
    if not isinstance(cache, dict):
        cache = {}
    if name in cache:
        return cache[name]
    conn = conn_holder()
    _, _, body = conn.get("/otn/resources/js/framework/station_name.js")
    text = body.decode(errors="replace")
    for part in text.split("@")[1:]:
        f = part.split("|")
        if len(f) >= 3:
            cache[f[1]] = f[2]
    try:
        atomic_write_json(_path("stations.json"), cache)
    except OSError:
        pass
    if name in cache:
        return cache[name]
    raise UserError(f"没找到车站「{name}」，检查一下站名（要带南/北/东等后缀）。")


def _query_network(date, frm, to, cfg=None):
    socks5 = socks5_addr(cfg)
    conn = None

    def holder():
        nonlocal conn
        if conn is None:
            conn = Conn(socks5)
        return conn

    from_code = station_code(frm, holder)
    to_code = station_code(to, holder)
    path = ("/otn/leftTicket/queryG?leftTicketDTO.train_date="
            + urllib.parse.quote(date)
            + f"&leftTicketDTO.from_station={from_code}"
            + f"&leftTicketDTO.to_station={to_code}&purpose_codes=ADULT")
    cookies = load_cookies()
    for attempt in (1, 2):
        try:
            c = holder()
            if not cookies:
                # init 必须走这个路径, 走错会 302 到风控页
                _, headers, _ = c.get("/otn/leftTicket/init")
                cookies = "; ".join(
                    v.split(";")[0] for v in headers.get("set-cookie", []))
                if cookies:
                    save_cookies(cookies)
            _, _, body = c.get(path, cookies)
            j = json.loads(body)
            return j["data"]["result"], j["data"]["map"]
        except UserError:
            raise
        except Exception:
            if attempt == 2:
                raise UserError("12306 没查到（可能被风控或网络不通），"
                                "等一会儿再试，别连刷。")
            cookies = ""
            conn = None  # 换新连接 + 新 cookie 重试一次


def query(date, frm, to, cfg=None):
    """45 秒结果缓存 + 可选守护进程, 都不通走直连。"""
    key = f"{date}|{frm}|{to}"
    cache = load_json_heal(_path("result_cache.json"), {})
    if not isinstance(cache, dict):
        cache = {}
    hit = cache.get(key)
    if isinstance(hit, dict) and time.time() - hit.get("ts", 0) < RESULT_TTL \
            and isinstance(hit.get("trains"), list):
        return hit["trains"]
    got = None
    if daemon_enabled(cfg):
        got = query_via_daemon(date, frm, to)
    if got is None:
        got = _query_network(date, frm, to, cfg)
    res, mp = got
    trains = parse_trains(res, mp, frm, to)
    cache[key] = {"ts": time.time(), "trains": trains}
    # 只留最近 50 条, 防缓存文件无限涨
    if len(cache) > 50:
        for k in sorted(cache, key=lambda k: cache[k].get("ts", 0))[:len(cache) - 50]:
            del cache[k]
    try:
        atomic_write_json(_path("result_cache.json"), cache)
    except OSError:
        pass
    return trains


def parse_trains(res, mp, frm, to):
    trains = []
    for r in res or []:
        f = r.split("|")
        if len(f) < 34:
            continue
        if mp.get(f[6]) != frm or mp.get(f[7]) != to:
            continue  # 12306 会扩到同城站, 只留精确匹配
        seats = {}
        for idx, name in SEATS:
            v = (f[idx] or "").strip()
            if v and v not in ("-", "--"):
                seats[name] = v
        trains.append({"车次": f[3], "出发": f[8], "到达": f[9],
                       "历时": f[10], "席别": seats})
    return trains


def format_result(date, frm, to, trains, nxt=None, now_hm=None):
    total = len(trains)
    if date == shanghai_today().isoformat():
        now = now_hm or datetime.datetime.now(
            datetime.timezone(datetime.timedelta(hours=8))).strftime("%H:%M")
        upcoming = [t for t in trains if t["出发"] >= now]
        if total and not upcoming:
            return (f"{date} {frm} -> {to}：今天这条线已无后续车次，"
                    "可以查明天（查票 明天 "
                    f"{frm} {to}）。")
        trains = upcoming
    if not trains:
        return f"{date} {frm} -> {to}：没查到车次，确认一下站名和日期。"
    shown = trains[:nxt] if nxt else trains
    lines = [f"{date} {frm} -> {to}（{len(trains)} 趟"
             + (f"，先看前 {len(shown)} 趟" if len(shown) < len(trains) else "")
             + "）"]
    for t in shown:
        seats = " ".join(f"{k}{v}" for k, v in t["席别"].items()) \
            or "席别余票未公布"
        lines.append(f"{t['车次']} {t['出发']}->{t['到达']} "
                     f"历时{t['历时']} {seats}")
    return "\n".join(lines)


def handle_arg(arg, cfg=None, default_next=6):
    """dispatch 入口: arg 是指令后面的文本, 返回回群里的话。"""
    try:
        date, frm, to, nxt = parse_query((arg or "").split(), cfg)
        trains = query(date, frm, to, cfg)
        return format_result(date, frm, to, trains,
                             nxt if nxt is not None else default_next)
    except UserError as e:
        return str(e)
    except Exception:
        return "查票刚才出错了，等一会儿再试。"


# ---- 可选守护进程: 默认关。手动 --daemon 或装示例 unit 才常驻,
# 保持 TLS 热连接。客户端只有 daemon_enabled 时才走它, 异常直连兜底。
def daemon_main():
    import threading
    cfg = load_config()
    state = {"conn": None, "cookies": load_cookies(), "cache": {}}
    lock = threading.Lock()

    def get_conn():
        if state["conn"] is None:
            state["conn"] = Conn(socks5_addr(cfg))
            if not state["cookies"]:
                _, headers, _ = state["conn"].get("/otn/leftTicket/init")
                state["cookies"] = "; ".join(
                    v.split(";")[0] for v in headers.get("set-cookie", []))
                if state["cookies"]:
                    save_cookies(state["cookies"])
        return state["conn"]

    def do_query(date, frm, to):
        key = (date, frm, to)
        hit = state["cache"].get(key)
        if hit and time.time() - hit[0] < RESULT_TTL:
            return hit[1], hit[2]
        from_code = station_code(frm, get_conn)
        to_code = station_code(to, get_conn)
        path = ("/otn/leftTicket/queryG?leftTicketDTO.train_date="
                + urllib.parse.quote(date)
                + f"&leftTicketDTO.from_station={from_code}"
                + f"&leftTicketDTO.to_station={to_code}&purpose_codes=ADULT")
        for attempt in (1, 2):
            try:
                _, _, body = get_conn().get(path, state["cookies"])
                j = json.loads(body)
                res, mp = j["data"]["result"], j["data"]["map"]
                state["cache"][key] = (time.time(), res, mp)
                return res, mp
            except Exception:
                state["conn"] = None
                state["cookies"] = ""
                if attempt == 2:
                    raise

    os.makedirs(DATA_DIR, exist_ok=True)
    sock_path = _path("daemon.sock")
    try:
        os.unlink(sock_path)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path)
    os.chmod(sock_path, 0o600)
    srv.listen(8)
    print("q12306 daemon ready", flush=True)
    while True:
        cli, _ = srv.accept()
        try:
            cli.settimeout(20)
            data = b""
            while not data.endswith(b"\n"):
                chunk = cli.recv(4096)
                if not chunk:
                    break
                data += chunk
            req = json.loads(data or b"{}")
            with lock:
                res, mp = do_query(req["date"], req["from"], req["to"])
            cli.sendall(json.dumps(
                {"result": res, "map": mp}).encode() + b"\n")
        except Exception as e:
            try:
                cli.sendall(json.dumps({"error": str(e)}).encode() + b"\n")
            except Exception:
                pass
        finally:
            cli.close()


def query_via_daemon(date, frm, to):
    """守护在跑就走它; 不在/异常/超时返回 None, 调用方直连兜底。"""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(8)
        s.connect(_path("daemon.sock"))
        s.sendall(json.dumps({"date": date, "from": frm, "to": to}).encode()
                  + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        s.close()
        j = json.loads(data)
        if "error" in j:
            return None
        return j["result"], j["map"]
    except Exception:
        return None


def selftest():
    global DATA_DIR, CONFIG_PATH
    import shutil
    tmp = tempfile.mkdtemp(prefix="q12306-selftest-")
    old_data, old_cfg = DATA_DIR, CONFIG_PATH
    old_env = {k: os.environ.pop(k, None) for k in
               ("Q12306_FROM", "Q12306_TO", "Q12306_SOCKS5", "Q12306_DAEMON")}
    try:
        DATA_DIR = tmp
        CONFIG_PATH = os.path.join(tmp, "config.json")
        today = shanghai_today()
        tomorrow = (today + datetime.timedelta(days=1)).isoformat()
        # 参数各顺序
        assert parse_query(["明天", "广州南", "虎门"], {})[:3] == \
            (tomorrow, "广州南", "虎门")
        assert parse_query(["广州南", "虎门"], {})[:3] == \
            (today.isoformat(), "广州南", "虎门")
        assert parse_query(["广州南", "虎门", "明天"], {})[:3] == \
            (tomorrow, "广州南", "虎门")
        assert parse_query([], {"default_from": "广州南",
                                "default_to": "虎门"})[1:] == \
            ("广州南", "虎门", None)
        assert parse_query(["明天"], {"default_from": "广州南",
                                      "default_to": "虎门"})[0] == tomorrow
        assert parse_query(["广州南", "虎门", "--next=3"], {})[3] == 3
        # 未配默认路线回用法, 不查写死路线
        try:
            parse_query([], {})
            raise AssertionError("未配默认路线应报错")
        except UserError as e:
            assert "还没配默认路线" in str(e) and "查票 明天" in str(e)
        # 非法日期/单站大白话
        for bad in (["2026-13-99", "广州南", "虎门"], ["广州南"],
                    ["广州南", "广州南"]):
            try:
                parse_query(bad, {})
                raise AssertionError(bad)
            except UserError:
                pass
        # 席别过滤: 只显示有值的, 不刷 -
        f = [""] * 40
        f[3], f[6], f[7], f[8], f[9], f[10] = \
            "G1", "IZQ", "IUQ", "08:00", "08:30", "00:30"
        f[30], f[31], f[32], f[23], f[28], f[29], f[26] = \
            "有", "--", "", "3", "无", "12", "--"
        trains = parse_trains(["|".join(f)], {"IZQ": "广州南", "IUQ": "虎门"},
                              "广州南", "虎门")
        assert trains[0]["席别"] == {"二等": "有", "软卧": "3",
                                     "硬卧": "无", "硬座": "12"}, trains
        out = format_result(tomorrow, "广州南", "虎门", trains)
        assert "二等有" in out and "一等" not in out and "--" not in out
        # 今天全过点直说无后续, 不回退已发车
        out = format_result(today.isoformat(), "广州南", "虎门", trains,
                            now_hm="23:59")
        assert "已无后续车次" in out and "G1" not in out, out
        # 缓存原子写 0600 + 损坏自愈
        p = os.path.join(tmp, "c.json")
        atomic_write_json(p, {"a": 1})
        assert oct(os.stat(p).st_mode)[-3:] == "600"
        assert load_json_heal(p, {}) == {"a": 1}
        with open(p, "w") as fh:
            fh.write("{坏了")
        assert load_json_heal(p, {"x": 2}) == {"x": 2}
        # 守护默认关; 显式开才走, 不在跑兜底 None
        assert daemon_enabled({}) is False
        assert daemon_enabled({"daemon_enabled": True}) is True
        assert query_via_daemon(tomorrow, "广州南", "虎门") is None
        # 环境变量覆盖配置
        os.environ["Q12306_FROM"] = "深圳北"
        assert default_route({"default_from": "广州南",
                              "default_to": "虎门"}) == ("深圳北", "虎门")
        del os.environ["Q12306_FROM"]
        # 老滑稽已有能力保留断言
        assert COOKIE_TTL == 20 * 60 and RESULT_TTL == 45
        assert STATIONS["广州南"] == "IZQ" and STATIONS["虎门"] == "IUQ"
        _src = open(os.path.abspath(__file__), encoding="utf-8").read()
        for _k in ("leftTicket/queryG", "/otn/leftTicket/init",
                   "station_name.js", "gzip.decompress", "Q12306_SOCKS5"):
            assert _k in _src, _k
        # 精确站匹配: 同城扩站不混进来
        _f2 = list(f); _f2[6] = "GZQ"
        assert parse_trains(["|".join(_f2)],
                            {"GZQ": "广州", "IUQ": "虎门"},
                            "广州南", "虎门") == []
        print("q12306 selftest ok")
    finally:
        DATA_DIR, CONFIG_PATH = old_data, old_cfg
        for k, v in old_env.items():
            if v is not None:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "selftest":
        selftest()
        return 0
    if "--daemon" in argv:
        daemon_main()
        return 0
    if argv and argv[0] == "cmd":
        # dispatch: q12306.py cmd --ctx '<json>' --arg '<文本>'
        arg = ""
        i = 1
        while i < len(argv):
            if argv[i] == "--arg" and i + 1 < len(argv):
                arg = argv[i + 1]
                i += 2
            elif argv[i] == "--ctx" and i + 1 < len(argv):
                i += 2
            else:
                i += 1
        print(json.dumps({"ok": True, "text": handle_arg(arg)},
                         ensure_ascii=False))
        return 0
    as_json = "--json" in argv
    try:
        date, frm, to, nxt = parse_query(argv)
        t0 = time.time()
        trains = query(date, frm, to)
        elapsed = time.time() - t0
        if as_json:
            print(json.dumps({"date": date, "from": frm, "to": to,
                              "elapsed_s": round(elapsed, 2),
                              "trains": trains[:nxt] if nxt else trains}, ensure_ascii=False))
        else:
            print(format_result(date, frm, to, trains, nxt))
        return 0
    except UserError as e:
        print(str(e))
        return 1
    except Exception:
        print("查票刚才出错了，等一会儿再试。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
