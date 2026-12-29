#!/usr/bin/env python3
"""Discord 语音频道互动侧车 (2026-12-29 锐锐批准接入)。

适配器 (forward_discord.py) 管指令/开关/队列, 本进程只管语音:
进/退频道、播放音频文件、TTS 说话、听人说话转文字。
IPC 走 data/voice_channel/ 下的 jsonl 文件 (control 进, events 出),
不另开端口。配置 data/voice_channel.json, 按服务器开关, 默认关:
没 enabled 的服务器侧车根本不启动 (Node 监督), 批准的语音频道
白名单外不进。

DAVE: 2026-03 起 Discord 语音强制 DAVE 端到端加密, 无 DAVE 的
连接会被拒 (4017)。发送靠 discord.py 2.7.1 + davey; 接收靠
discord-ext-voice-recv, 但它还没发带 DAVE 解密的正式版
(0.5.2a179 收到的还是加密帧), 所以下面给 PacketDecoder 打了
解密补丁: 用 discord.py 自己的 dave_session 在 Opus 解码前
decrypt。版本钉死 discord.py[voice]==2.7.1 /
discord-ext-voice-recv==0.5.2a179 / davey==0.1.6, 升级前先
在自己的服务器实测收音 (上游发正式版后可删补丁)。

接话口径 (锐锐定): 喊锐喵/问锐喵/明显跟锐喵说话才接,
普通闲聊不接、不记录、不出侧车; 回复冷却防抢话, 播放中
不接新话 (喊停除外)。回复语言按说话人定: 日文频道里
有人说中文就用中文接, 中文频道里有人说日文就用日文接;
频道语言 (如 JRX 雑談/イベント日文、VC中文聊天频中文)
只是听不清/判不出时的兜底。转写自动识别语言, TTS 跟
说话人语言走。

依赖装法 (本地 vendor, 不进仓):
  pip install --target vendor "discord.py[voice]==2.7.1" \
      "discord-ext-voice-recv==0.5.2a179" "davey==0.1.6"
转写用本地 faster-whisper (qq-bridge vendor+模型, 没有就
pip install faster-whisper 并下载 base 模型), 不上传。
TTS 默认 /opt/hatch/bin/tts (本机), 抄作业改 config tts_cmd
模板 ({text} 走 stdin, {lang}/{out} 占位)。
"""
import asyncio
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
import uuid
import wave

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DISCORD_DATA_DIR") or os.path.join(BASE, "data")
VC_DIR = os.path.join(DATA, "voice_channel")
CONFIG_PATH = os.path.join(DATA, "voice_channel.json")
CONTROL_PATH = os.path.join(VC_DIR, "control.jsonl")
EVENTS_PATH = os.path.join(VC_DIR, "events.jsonl")
STATE_PATH = os.path.join(VC_DIR, "state.json")
CRED_PATH = os.path.join(DATA, "credentials.json")
QQ_BRIDGE = os.path.join(BASE, "..", "qq-bridge")
for _p in (os.path.join(BASE, "vendor"), os.path.join(QQ_BRIDGE, "vendor")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_TTS_CMD = (["/opt/hatch/bin/tts", "speak", "--voice",
                    "avocado_v2:vd5007_ja_jp_34cb081f",
                    "--language", "{lang}", "--text-stdin",
                    "--output", "{out}"]
                   if os.path.exists("/opt/hatch/bin/tts") else None)
SILENCE_FLUSH_SECS = 1.2       # 说完停顿多久算一句
MAX_UTTERANCE_SECS = 30        # 单句上限, 超了先切
MIN_UTTERANCE_SECS = 0.4
FOLLOWUP_WINDOW_SECS = 60      # 接话后同人追问窗口
DEFAULT_COOLDOWN_SECS = 45     # 频道级回复冷却, 防抢话
USER_COOLDOWN_SECS = 20

# ------------------------------------------------------------ 纯逻辑

# 喊名变体: 正名 + 常见转写误听 (瑞喵/睿喵/锐秒) + 日文名
NAME_RE = re.compile(
    r"(锐喵|銳喵|瑞喵|睿喵|锐秒|瑞苗|锐苗|鋭にゃん|锐にゃん|ルイニャン|"
    r"ruinyan|rui\s*nyan)", re.IGNORECASE)
# 问句/祈使标记 (有喊名或明显对话语境时才算问锐喵)
ASK_RE = re.compile(
    r"(\?|？|吗|嘛|呢|怎么|什么|为什么|为何|能不能|可以|帮我|帮忙|"
    r"唱|讲|说说|告诉|听听|来一|放一|播|"
    r"か[。．\s]*$|の[。．\s]*$|教えて|やって|歌って|うたって|"
    r"して|ください|お願い|どう|なに|何|いつ|どこ|だれ|誰|"
    r"聞かせて|きかせて|流して|かけて|話して|はなして|"
    r"\b(please|can you|could you|sing|play|tell me|what|why|how)\b)",
    re.IGNORECASE)
STOP_RE = re.compile(r"(停|止まって|止めて|とめて|やめて|stop)", re.IGNORECASE)
LEAVE_RE = re.compile(r"(退|出去|离开|出て|でて|帰って|leave|disconnect)",
                      re.IGNORECASE)


def channel_lang(name, configured=None, default="ja"):
    """频道语言: 配置优先; 名字带中文/Chinese 判中文; 其余默认
    (Discord 寒霜服务器默认日文)。JRX: 雑談/イベント->ja,
    VC中文聊天频->zh。"""
    if configured:
        return configured
    if name and re.search(r"(中文|汉语|漢語|chinese)", str(name), re.I):
        return "zh"
    return default


# 中文口语/简体字线索: 汉字本身中日共用, 只靠汉字判会把日文
# 汉字句误判中文, 所以汉字句先看这些强线索, 再看 ASR 识别。
_ZH_MARKERS = re.compile(
    r"(的|了|吗|呢|吧|啊|呀|请问|能不能|可以吗|怎么|什么|为什么|"
    r"今天|明天|昨天|天气|唱一首|中文|汉语|普通话|谢谢|你好|您好|"
    r"早上好|晚上好|锐喵|瑞喵|睿喵|这|国|语|说|听|谁|么|为|还|"
    r"过|进|远|运|达|选|适|遗|欢|乐|爱|书|长|门|问|间|开|关|"
    r"来|时|会|个|们|里|后|现|实|应|该|让|给|把|被|对|从|到)")


def speaker_lang(transcript, detected=None, probability=None,
                 channel_default="ja"):
    """按说话人实际语言定回复语言, 频道语言只兜底。

    假名是日文强线索 (中文句子里偶尔带一个日文词不算, 看占比);
    谚文韩文; 拉丁字母成句英文; 纯汉字句先看中文口语/简体强
    线索, 没有再信 ASR 自动识别 (置信度太低不信), 最后才用
    频道默认。这样日文频道说中文接中文、中文频道说日文接日文。
    """
    text = (transcript or "").strip()
    fallback = channel_default if channel_default in (
        "ja", "zh", "en", "ko") else "ja"
    if not text:
        return fallback
    kana = len(re.findall(r"[ぁ-んァ-ヶー]", text))
    han = len(re.findall(r"[\u4e00-\u9fff]", text))
    hangul = len(re.findall(r"[\uac00-\ud7a3]", text))
    latin_words = re.findall(r"[A-Za-z]{2,}", text)
    if hangul >= 2 and hangul >= kana:
        return "ko"
    if kana >= 2 and kana / max(1, kana + han) >= 0.15:
        return "ja"
    if kana and not han:
        return "ja"
    if len(latin_words) >= 2 and not han and not kana:
        return "en"
    if han and _ZH_MARKERS.search(text):
        return "zh"
    det = str(detected or "").lower()[:2]
    try:
        prob = float(probability) if probability is not None else None
    except (TypeError, ValueError):
        prob = None
    if det in ("ja", "zh", "en", "ko") and (prob is None or prob >= 0.35):
        return det
    if han:
        # 纯汉字又无强线索/ASR 不可信: 频道兜底 (日文频道汉字句
        # 多半日文, 中文频道多半中文), 不硬猜。
        return fallback
    if latin_words:
        return "en"
    return fallback


def should_reply(transcript, *, humans=2, followup=False,
                 playing=False, cooldown_left=0, user_cooldown_left=0,
                 is_owner=False):
    """语音接话判定。返回 (接不接, 原因)。
    喊名在句首(呼格)或喊名+问句/祈使 -> 接; 只是提到锐喵
    的闲聊不接。没喊名时: 一对一(只有一位真人)问句/祈使,
    或接话窗口内同人追问 -> 接; 多人闲聊不接。
    播放中不接(喊停除外, 由调用方先判 stop); 冷却中不接
    (主人不受频道冷却限, 仍受播放限)。"""
    text = (transcript or "").strip()
    if not text:
        return False, "empty"
    named = NAME_RE.search(text)
    if playing:
        return False, "playing"
    if cooldown_left > 0 and not is_owner:
        return False, "cooldown"
    if user_cooldown_left > 0 and not is_owner:
        return False, "user_cooldown"
    if named:
        head = text[:named.start()].strip(" 　、,，!！")
        rest = text[named.end():].strip(" 　、,，!！")
        # 句首提到但在聊锐喵的事 (锐喵刚才唱得不错) 不是喊它
        about = re.match(r"(刚才|刚刚|昨天|前天|上次|他|她|它|唱得|"
                         r"说的|さっき|昨日|きのう)", rest)
        if about and not re.search(r"(\?|？|吗|能不能|可以|教えて|"
                                   r"ください|お願い)", text):
            return False, "mentioned_only"
        if ASK_RE.search(text) or re.search(
                r"(你好|您好|早上好|晚上好|こんにちは|こんばんは|"
                r"おはよう|やっほー|hello|hi\b)", text, re.I):
            return True, "asked"           # 问/祈使/打招呼
        if len(head) <= 2 and not about:
            return True, "called"          # 句首呼格: 锐喵, ...
        return False, "mentioned_only"     # 只是聊到锐喵
    if ASK_RE.search(text) and (humans <= 1 or followup):
        return True, "followup" if followup else "one_on_one"
    return False, "chatter"


def spoken_intent(transcript):
    """喊名后的口头指令: stop/leave/None。没喊名不算指令。"""
    text = (transcript or "").strip()
    if not NAME_RE.search(text):
        return None
    if STOP_RE.search(text):
        return "stop"
    if LEAVE_RE.search(text):
        return "leave"
    return None


def pcm_rms(pcm):
    if not pcm or len(pcm) < 2:
        return 0.0
    n = len(pcm) // 2
    total = 0
    for (v,) in struct.iter_unpack("<h", pcm[:n * 2]):
        total += v * v
    return math.sqrt(total / n)


def stereo48k_to_mono16k(pcm):
    """48kHz 立体声 s16 -> 16kHz 单声道 s16 (3 抽 1 平均)。"""
    frames = len(pcm) // 4
    out = bytearray()
    vals = struct.unpack("<%dh" % (frames * 2), pcm[:frames * 4])
    mono = [(vals[i * 2] + vals[i * 2 + 1]) // 2 for i in range(frames)]
    for i in range(0, frames - 2, 3):
        out += struct.pack("<h", (mono[i] + mono[i + 1] + mono[i + 2]) // 3)
    return bytes(out)


def load_config(path=CONFIG_PATH):
    try:
        cfg = json.load(open(path, encoding="utf-8"))
    except Exception:
        return {"guilds": {}}
    if not isinstance(cfg, dict):
        return {"guilds": {}}
    cfg.setdefault("guilds", {})
    return cfg


def guild_cfg(cfg, guild_id):
    g = (cfg.get("guilds") or {}).get(str(guild_id)) or {}
    return g if g.get("enabled") else None


def approved_voice_channel(cfg, guild_id, channel_id):
    """白名单里的语音频道才进; 返回频道条目(含 lang)或 None。"""
    g = guild_cfg(cfg, guild_id)
    if not g:
        return None
    for ch in g.get("channels") or []:
        if str(ch.get("id")) == str(channel_id):
            return {**ch, "lang": channel_lang(ch.get("name"), ch.get("lang"),
                                               g.get("default_lang", "ja"))}
    return None


# ------------------------------------------------------------ IPC

def emit(event):
    os.makedirs(VC_DIR, exist_ok=True)
    event = {**event, "at": int(time.time())}
    with open(EVENTS_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def write_state(state):
    os.makedirs(VC_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, STATE_PATH)


# ------------------------------------------------------------ 转写

_asr_model = None
_asr_lock = None


def _load_asr(cfg):
    global _asr_model
    if _asr_model is not None:
        return _asr_model
    from faster_whisper import WhisperModel
    model_dir = (cfg.get("asr_model_dir") or os.environ.get("WHISPER_MODEL_DIR")
                 or os.path.join(QQ_BRIDGE, "data", "models",
                                 "faster-whisper-base"))
    src = model_dir if os.path.isdir(model_dir) else (cfg.get("asr_model")
                                                      or "base")
    _asr_model = WhisperModel(src, device="cpu", compute_type="int8")
    return _asr_model


def _read_wav_samples(path):
    """读侧车自己写的 16kHz 单声道 s16 WAV -> float32 采样。

    直接喂采样给 faster-whisper, 不走它内部 PyAV 解码:
    vendor 里 faster-whisper 与 av 版本对不上时 av.open 会因
    metadata_errors 参数直接报错, 听人说话整条链会哑掉。
    不是预期格式回 None, 调用方退回传路径。
    """
    try:
        import numpy as np
        with wave.open(path, "rb") as w:
            if (w.getnchannels() != 1 or w.getsampwidth() != 2
                    or w.getframerate() != 16000):
                return None
            frames = w.readframes(w.getnframes())
        return np.frombuffer(frames, dtype=np.int16).astype(
            np.float32) / 32768.0
    except Exception:
        return None


def transcribe_wav(path, channel_default, cfg):
    """自动识别说话人语言转写 (不锁频道语言)。

    返回 (transcript, reply_lang, detected_lang, probability)。
    频道语言只在判不出时兜底, 所以日文频道说中文能转中文、
    中文频道说日文能转日文。
    """
    model = _load_asr(cfg)
    audio = _read_wav_samples(path)
    segments, info = model.transcribe(
        audio if audio is not None else path,
        language=None, vad_filter=True, beam_size=1)
    transcript = "".join(s.text for s in segments).strip()
    detected = getattr(info, "language", None)
    probability = getattr(info, "language_probability", None)
    lang = speaker_lang(transcript, detected, probability,
                        channel_default or "ja")
    return transcript, lang, detected, probability


# ------------------------------------------------------------ 侧车

def run_sidecar():
    import discord
    from discord.ext import voice_recv
    if not discord.opus.is_loaded():
        for _lib in ("libopus.so.0", "opus", "libopus.so"):
            try:
                discord.opus.load_opus(_lib)
                break
            except Exception:
                continue

    # DAVE 收音解密补丁 (见文件头): voice-recv 0.5.2a179 的
    # PacketDecoder 直接 Opus 解码加密帧; 先用 discord.py 的
    # dave_session 解密再解码, 坏包跳过不拖垮收音循环。
    try:
        import davey
        _media_audio = davey.MediaType.audio
    except Exception:
        _media_audio = None
    _orig_process = voice_recv.opus.PacketDecoder._process_packet

    def _patched_process(self, packet):
        try:
            vc = self.sink.voice_client
            session = getattr(getattr(vc, "_connection", None),
                              "dave_session", None)
            data = getattr(packet, "decrypted_data", None)
            if session is not None and data and _media_audio is not None:
                uid = self._cached_id or vc._get_id_from_ssrc(self.ssrc)
                if uid:
                    packet.decrypted_data = session.decrypt(
                        int(uid), _media_audio, bytes(data))
        except Exception:
            pass  # 解不开的包交给解码器报错/跳过, 不崩循环
        return _orig_process(self, packet)

    voice_recv.opus.PacketDecoder._process_packet = _patched_process

    # UDP-over-TCP 中继(可选): 本机 UDP 出网被禁时, 语音 UDP 包
    # 经 TCP 中继(udp_relay/main.go, 放路由器/服务器)转发。
    # 配置 voice_channel.json 顶层 udp_relay {host,port,token},
    # 或环境 VC_UDP_RELAY=host:port + VC_UDP_RELAY_TOKEN。
    # 中继在 tailnet(100.64/10)时 TCP 经 Tailscale 代理(3130)连。
    _relay_cfg = (load_config().get("udp_relay") or {})
    if os.environ.get("VC_UDP_RELAY"):
        _h, _, _p = os.environ["VC_UDP_RELAY"].rpartition(":")
        _relay_cfg = {"host": _h, "port": int(_p or 1056),
                      "token": os.environ.get("VC_UDP_RELAY_TOKEN", "")}
    if _relay_cfg.get("host") and _relay_cfg.get("token"):
        import base64 as _b64
        import socket as _socket
        import threading as _threading
        from urllib.parse import urlparse as _urlparse

        class RelaySocket:
            family = _socket.AF_INET
            type = _socket.SOCK_DGRAM
            proto = 0

            def __init__(self):
                self._tcp = None
                self._buf = bytearray()
                self._timeout = None
                self._lock = _threading.Lock()
                self._target = None

            def setblocking(self, flag):
                self._timeout = None if flag else 0.0

            def settimeout(self, t):
                self._timeout = t

            def gettimeout(self):
                return self._timeout

            def setsockopt(self, *a):
                pass

            def getsockopt(self, *a):
                return 0

            def fileno(self):
                return self._tcp.fileno() if self._tcp else -1

            def getsockname(self):
                return ("0.0.0.0", 0)

            def _open_tcp(self):
                host = str(_relay_cfg["host"])
                port = int(_relay_cfg.get("port") or 1056)
                proxy = os.environ.get("VC_RELAY_PROXY") or ""
                if not proxy:
                    base = (os.environ.get("https_proxy")
                            or os.environ.get("HTTPS_PROXY") or "")
                    # tailnet 地址走 Tailscale 代理端口 3130
                    try:
                        import ipaddress as _ip
                        if base and _ip.ip_address(host) in \
                                _ip.ip_network("100.64.0.0/10"):
                            proxy = base.rsplit(":", 1)[0] + ":3130"
                    except ValueError:
                        pass
                if proxy:
                    u = _urlparse(proxy)
                    s = _socket.create_connection(
                        (u.hostname, u.port), timeout=15)
                    auth = ""
                    if u.username:
                        cred = _b64.b64encode(
                            f"{u.username}:{u.password or ''}"
                            .encode()).decode()
                        auth = f"Proxy-Authorization: Basic {cred}\r\n"
                    s.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\n"
                              f"Host: {host}:{port}\r\n{auth}\r\n"
                              .encode())
                    buf = b""
                    while b"\r\n\r\n" not in buf:
                        chunk = s.recv(4096)
                        if not chunk:
                            raise ConnectionError("relay proxy closed")
                        buf += chunk
                    head, _, rest = buf.partition(b"\r\n\r\n")
                    if b" 200" not in head.split(b"\r\n")[0]:
                        raise ConnectionError(
                            "relay proxy refused: "
                            + head.decode("utf8", "ignore")[:160])
                    self._buf += rest
                    return s
                return _socket.create_connection((host, port), timeout=15)

            def connect(self, addr):
                self._target = addr
                self._tcp = self._open_tcp()
                self._tcp.settimeout(15)
                self._tcp.sendall(
                    f"AUTH {_relay_cfg['token']} {addr[0]} {addr[1]}\n"
                    .encode())
                line = bytearray()
                while not line.endswith(b"\n"):
                    if self._buf:
                        line.append(self._buf.pop(0))
                    else:
                        chunk = self._tcp.recv(64)
                        if not chunk:
                            raise ConnectionError("relay closed on auth")
                        self._buf += chunk
                if bytes(line).strip() != b"OK":
                    raise ConnectionError("relay auth failed")
                self._tcp.settimeout(self._timeout)
                self._tcp.setsockopt(_socket.IPPROTO_TCP,
                                     _socket.TCP_NODELAY, 1)

            def send(self, data):
                frame = struct.pack(">H", len(data)) + bytes(data)
                with self._lock:
                    self._tcp.sendall(frame)
                return len(data)

            def sendto(self, data, addr=None):
                return self.send(data)

            def sendall(self, data, flags=0):
                return self.send(data)

            def _read_exact(self, n):
                while len(self._buf) < n:
                    chunk = self._tcp.recv(65536)
                    if not chunk:
                        raise ConnectionError("relay closed")
                    self._buf += chunk
                out = bytes(self._buf[:n])
                del self._buf[:n]
                return out

            def recv(self, bufsize):
                # 一帧 = 一个 UDP 包; 非阻塞时没数据抛 BlockingIOError
                if len(self._buf) < 2:
                    self._tcp.settimeout(self._timeout)
                    try:
                        chunk = self._tcp.recv(65536)
                    except (_socket.timeout, TimeoutError):
                        raise BlockingIOError("relay no data")
                    if not chunk:
                        raise ConnectionError("relay closed")
                    self._buf += chunk
                    if len(self._buf) < 2:
                        raise BlockingIOError("relay partial frame")
                n = struct.unpack(">H", bytes(self._buf[:2]))[0]
                if len(self._buf) < 2 + n:
                    # 帧没到齐: 等齐(TCP 本地/局域网很快)
                    self._tcp.settimeout(5)
                    try:
                        while len(self._buf) < 2 + n:
                            chunk = self._tcp.recv(65536)
                            if not chunk:
                                raise ConnectionError("relay closed")
                            self._buf += chunk
                    finally:
                        self._tcp.settimeout(self._timeout)
                payload = bytes(self._buf[2:2 + n])
                del self._buf[:2 + n]
                return payload[:bufsize]

            def recvfrom(self, bufsize):
                return self.recv(bufsize), self._target

            def close(self):
                try:
                    if self._tcp:
                        self._tcp.close()
                except Exception:
                    pass
                self._tcp = None

        from discord.voice_state import VoiceConnectionState as _VCS
        _orig_create_socket = _VCS._create_socket

        def _relay_create_socket(self):
            self.socket = RelaySocket()
            self.socket.setblocking(False)
            self._socket_reader.resume()

        _VCS._create_socket = _relay_create_socket
        print("voice UDP via relay", _relay_cfg["host"],
              _relay_cfg.get("port"), flush=True)


    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token:
        token = json.load(open(CRED_PATH, encoding="utf-8"))["token"]

    # UDP 自检(语音音频走 UDP, 不通时进频道会超时; 日志留痕)
    try:
        import socket as _sock
        _u = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
        _u.bind(("127.0.0.1", 0)); _u.settimeout(2)
        _u.sendto(b"hi", _u.getsockname())
        print("udp localhost ok", _u.recvfrom(10)[0], flush=True)
        _u.close()
    except Exception as _e:
        print("udp localhost fail", type(_e).__name__, _e, flush=True)
    intents = discord.Intents.none()
    intents.guilds = True
    intents.voice_states = True
    # 出网代理: 环境里有 https_proxy 时 REST/网关/语音网关都走它
    # (语音 UDP 音频不走 HTTP 代理, 直连不通时进频道会超时报错)
    _proxy = (os.environ.get("DISCORD_PROXY")
              or os.environ.get("https_proxy")
              or os.environ.get("HTTPS_PROXY") or "")
    _kw = {}
    if _proxy:
        from urllib.parse import urlparse, unquote
        import aiohttp
        _u = urlparse(_proxy)
        _kw["proxy"] = f"{_u.scheme}://{_u.hostname}:{_u.port or 3128}"
        if _u.username:
            _kw["proxy_auth"] = aiohttp.BasicAuth(
                unquote(_u.username), unquote(_u.password or ""))
    client = discord.Client(intents=intents, **_kw)

    # guild_id -> {vc, channel_id, name, lang, text_channel_id,
    #              queue: [play items], playing, last_reply_at,
    #              user_reply_at: {}, followup: {uid: until}}
    sessions = {}
    utterances = {}   # (guild_id, uid) -> {pcm: bytearray, last, name}
    control_offset = [0]
    if os.path.exists(CONTROL_PATH):
        control_offset[0] = os.path.getsize(CONTROL_PATH)

    def session_state():
        return {"heartbeat_at": int(time.time()),
                "sessions": {gid: {"voice_channel_id": s["channel_id"],
                                   "name": s["name"], "lang": s["lang"],
                                   "playing": bool(s["playing"]),
                                   "queued": len(s["queue"])}
                             for gid, s in sessions.items()}}

    class Sink(voice_recv.AudioSink):
        def __init__(self, guild_id):
            super().__init__()
            self.guild_id = str(guild_id)

        def wants_opus(self):
            return False

        def write(self, user, data):
            if user is None or getattr(user, "bot", False):
                return
            sess = sessions.get(self.guild_id)
            if not sess or not sess.get("listen", True):
                return
            key = (self.guild_id, str(user.id))
            buf = utterances.setdefault(
                key, {"pcm": bytearray(), "last": time.time(),
                      "name": getattr(user, "display_name", None)
                      or getattr(user, "name", "群友")})
            buf["pcm"] += data.pcm or b""
            buf["last"] = time.time()

        def cleanup(self):
            pass

    async def play_next(guild_id):
        sess = sessions.get(guild_id)
        if not sess or sess["playing"] or not sess["queue"]:
            return
        item = sess["queue"].pop(0)
        sess["playing"] = item
        write_state(session_state())
        path = item.get("path")
        try:
            if item.get("kind") == "say":
                path = await synthesize(item["text"], item.get("lang")
                                        or sess["lang"])
            if not path or not os.path.exists(path):
                raise RuntimeError("audio file missing")
            done = asyncio.Event()
            loop = asyncio.get_running_loop()
            source = discord.FFmpegPCMAudio(path)
            play_err = []

            def _after(e):
                if e is not None:
                    play_err.append(f"{type(e).__name__}: {e}")
                loop.call_soon_threadsafe(done.set)
            sess["vc"].play(source, after=_after)
            emit({"type": "play_started", "guild_id": guild_id,
                  "kind": item.get("kind"), "title": item.get("title")})
            await done.wait()
            if play_err:
                emit({"type": "error", "guild_id": guild_id,
                      "where": "play", "detail": play_err[0][:200]})
            emit({"type": "play_done", "guild_id": guild_id,
                  "kind": item.get("kind"), "title": item.get("title")})
        except Exception as e:
            emit({"type": "error", "guild_id": guild_id,
                  "where": "play", "detail": f"{type(e).__name__}: {e}"[:200]})
        finally:
            sess["playing"] = None
            write_state(session_state())
            asyncio.ensure_future(play_next(guild_id))

    async def synthesize(text, lang):
        cfg = load_config()
        cmd_tpl = cfg.get("tts_cmd") or DEFAULT_TTS_CMD
        if not cmd_tpl:
            raise RuntimeError("tts_cmd not configured")
        os.makedirs(os.path.join(VC_DIR, "tts"), exist_ok=True)
        out = os.path.join(VC_DIR, "tts", f"say-{uuid.uuid4().hex[:12]}.mp3")
        cmd = [str(a).replace("{lang}", lang or "ja").replace("{out}", out)
               for a in cmd_tpl]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        await asyncio.wait_for(
            proc.communicate((text or "")[:500].encode()), timeout=120)
        if proc.returncode != 0 or not os.path.exists(out) \
                or os.path.getsize(out) < 1024:
            raise RuntimeError("tts failed")
        return out

    async def do_join(ctrl):
        cfg = load_config()
        gid = str(ctrl["guild_id"])
        entry = approved_voice_channel(cfg, gid, ctrl["voice_channel_id"])
        if not entry:
            emit({"type": "error", "guild_id": gid, "where": "join",
                  "detail": "voice channel not approved / feature off"})
            return
        guild = client.get_guild(int(gid))
        channel = guild.get_channel(int(ctrl["voice_channel_id"])) \
            if guild else None
        if channel is None:
            emit({"type": "error", "guild_id": gid, "where": "join",
                  "detail": "voice channel not found"})
            return
        old = sessions.get(gid)
        if old and old["channel_id"] == str(channel.id) \
                and old["vc"].is_connected():
            emit({"type": "joined", "guild_id": gid,
                  "voice_channel_id": str(channel.id),
                  "name": channel.name, "lang": entry["lang"],
                  "already": True})
            return
        if old:
            await do_leave(gid)
        # self_deaf=False 才能听见人说话 (默认进频道是聋的)
        vc = await channel.connect(cls=voice_recv.VoiceRecvClient,
                                   self_deaf=False, self_mute=False)
        g = guild_cfg(cfg, gid) or {}
        sessions[gid] = {
            "vc": vc, "channel_id": str(channel.id),
            "name": channel.name, "lang": entry["lang"],
            "text_channel_id": str(ctrl.get("text_channel_id")
                                   or g.get("text_channel_id") or ""),
            "listen": g.get("listen", True) is not False,
            "cooldown": int(g.get("reply_cooldown_secs")
                            or DEFAULT_COOLDOWN_SECS),
            "queue": [], "playing": None, "last_reply_at": 0,
            "user_reply_at": {}, "followup": {},
        }
        if sessions[gid]["listen"]:
            vc.listen(Sink(gid))
        write_state(session_state())
        emit({"type": "joined", "guild_id": gid,
              "voice_channel_id": str(channel.id), "name": channel.name,
              "lang": entry["lang"]})

    async def do_leave(gid):
        sess = sessions.pop(str(gid), None)
        if sess:
            try:
                if sess["vc"].is_playing():
                    sess["vc"].stop()
                await sess["vc"].disconnect(force=True)
            except Exception:
                pass
            emit({"type": "left", "guild_id": str(gid),
                  "voice_channel_id": sess["channel_id"],
                  "name": sess["name"]})
        write_state(session_state())

    async def handle_control(ctrl):
        action = ctrl.get("action")
        gid = str(ctrl.get("guild_id") or "")
        try:
            if action == "join":
                await do_join(ctrl)
            elif action == "leave":
                await do_leave(gid)
            elif action == "stop":
                sess = sessions.get(gid)
                if sess:
                    sess["queue"] = []
                    if sess["vc"].is_playing():
                        sess["vc"].stop()
                    emit({"type": "stopped", "guild_id": gid})
            elif action in ("play_file", "say"):
                sess = sessions.get(gid)
                if not sess:
                    emit({"type": "error", "guild_id": gid, "where": action,
                          "detail": "not in a voice channel"})
                    return
                sess["queue"].append({
                    "kind": "file" if action == "play_file" else "say",
                    "path": ctrl.get("path"), "text": ctrl.get("text"),
                    "title": ctrl.get("title"),
                    "lang": ctrl.get("lang") or sess["lang"]})
                await play_next(gid)
            elif action == "status":
                emit({"type": "status", **session_state()})
        except Exception as e:
            emit({"type": "error", "guild_id": gid, "where": str(action),
                  "detail": str(e)[:200]})

    async def control_loop():
        while True:
            try:
                if os.path.exists(CONTROL_PATH):
                    size = os.path.getsize(CONTROL_PATH)
                    if size < control_offset[0]:
                        control_offset[0] = 0
                    if size > control_offset[0]:
                        with open(CONTROL_PATH, "rb") as f:
                            f.seek(control_offset[0])
                            chunk = f.read()
                        control_offset[0] = size
                        for line in chunk.decode("utf-8", "ignore") \
                                .splitlines():
                            if line.strip():
                                await handle_control(json.loads(line))
            except Exception as e:
                print("control loop error:", e, flush=True)
            await asyncio.sleep(0.5)

    async def utterance_loop():
        global _asr_lock
        _asr_lock = asyncio.Lock()
        while True:
            await asyncio.sleep(0.3)
            now_t = time.time()
            for key, buf in list(utterances.items()):
                dur = len(buf["pcm"]) / (48000 * 4)
                if dur < MIN_UTTERANCE_SECS:
                    if now_t - buf["last"] > SILENCE_FLUSH_SECS:
                        utterances.pop(key, None)
                    continue
                if now_t - buf["last"] < SILENCE_FLUSH_SECS \
                        and dur < MAX_UTTERANCE_SECS:
                    continue
                utterances.pop(key, None)
                gid, uid = key
                sess = sessions.get(gid)
                if not sess:
                    continue
                pcm = bytes(buf["pcm"])
                if pcm_rms(pcm) < 120:   # 噪音/静音不转写
                    continue
                asyncio.ensure_future(
                    process_utterance(gid, uid, buf["name"], pcm))

    async def process_utterance(gid, uid, name, pcm):
        sess = sessions.get(gid)
        if not sess:
            return
        cfg = load_config()
        os.makedirs(os.path.join(VC_DIR, "utt"), exist_ok=True)
        wav_path = os.path.join(VC_DIR, "utt",
                                f"utt-{uuid.uuid4().hex[:12]}.wav")
        try:
            with wave.open(wav_path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(stereo48k_to_mono16k(pcm))
            async with _asr_lock:
                transcript, reply_lang, detected_lang, lang_prob = \
                    await asyncio.get_running_loop() \
                    .run_in_executor(None, transcribe_wav,
                                     wav_path, sess["lang"], cfg)
        except Exception as e:
            emit({"type": "error", "guild_id": gid, "where": "asr",
                  "detail": str(e)[:200]})
            return
        finally:
            try:
                os.remove(wav_path)
            except OSError:
                pass
        if not transcript:
            return
        # 口头指令先判 (喊停不受冷却/播放限)
        intent = spoken_intent(transcript)
        if intent == "stop":
            sess["queue"] = []
            if sess["vc"].is_playing():
                sess["vc"].stop()
            emit({"type": "stopped", "guild_id": gid, "by": name})
            return
        if intent == "leave":
            owner = str(cfg.get("owner_id") or "")
            if owner and uid == owner:
                await do_leave(gid)
                return
        humans = sum(1 for m in sess["vc"].channel.members if not m.bot) \
            if sess["vc"].channel else 2
        now_t = time.time()
        ok, reason = should_reply(
            transcript, humans=humans,
            followup=sess["followup"].get(uid, 0) > now_t,
            playing=bool(sess["playing"]),
            cooldown_left=sess["cooldown"] - (now_t - sess["last_reply_at"]),
            user_cooldown_left=USER_COOLDOWN_SECS
            - (now_t - sess["user_reply_at"].get(uid, 0)),
            is_owner=bool(cfg.get("owner_id"))
            and uid == str(cfg.get("owner_id")))
        if not ok:
            return   # 闲聊不接、不记录、不出侧车
        sess["last_reply_at"] = now_t
        sess["user_reply_at"][uid] = now_t
        sess["followup"][uid] = now_t + FOLLOWUP_WINDOW_SECS
        emit({"type": "utterance", "guild_id": gid,
              "voice_channel_id": sess["channel_id"],
              "voice_channel_name": sess["name"],
              "text_channel_id": sess["text_channel_id"],
              "user_id": uid, "user_name": name,
              "transcript": transcript, "lang": reply_lang,
              "channel_lang": sess["lang"],
              "detected_lang": detected_lang,
              "lang_probability": lang_prob,
              "reason": reason})

    @client.event
    async def on_ready():
        print(f"voice sidecar ready as {client.user}", flush=True)
        write_state(session_state())
        emit({"type": "ready", **session_state()})
        asyncio.ensure_future(control_loop())
        asyncio.ensure_future(utterance_loop())

        async def heartbeat():
            while True:
                write_state(session_state())
                await asyncio.sleep(10)
        asyncio.ensure_future(heartbeat())

    client.run(token, log_handler=None)


# ------------------------------------------------------------ 自测

def selftest():
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))

    check("lang zh channel", channel_lang("VC中文聊天频") == "zh")
    check("lang ja zatsudan", channel_lang("雑談") == "ja")
    check("lang ja event", channel_lang("イベント") == "ja")
    check("lang configured wins",
          channel_lang("雑談", configured="zh") == "zh")
    check("speaker zh in ja channel",
          speaker_lang("锐喵，今天天气怎么样", "zh", 0.9, "ja") == "zh")
    check("speaker ja in zh channel",
          speaker_lang("鋭にゃん、今日の天気はどう", "ja", 0.9, "zh")
          == "ja")
    check("speaker zh markers beat bad asr",
          speaker_lang("锐喵，你能唱一首中文歌吗", "ja", 0.8, "ja")
          == "zh")
    check("speaker ja kana beat bad asr",
          speaker_lang("鋭にゃん、歌ってください", "zh", 0.8, "zh")
          == "ja")
    check("speaker kanji-only trusts asr ja",
          speaker_lang("今日天気如何", "ja", 0.8, "zh") == "ja")
    check("speaker ambiguous falls back channel",
          speaker_lang("今日天気", "ja", 0.1, "zh") == "zh")
    check("speaker en", speaker_lang("RuiNyan sing a song", "en", 0.9,
                                     "ja") == "en")
    check("called zh", should_reply("锐喵，今天天气怎么样")[0])
    check("called ja", should_reply("鋭にゃん、歌って")[0])
    check("asked zh", should_reply("能不能让锐喵唱一首")[0])
    check("mentioned only no",
          not should_reply("锐喵刚才唱得不错啊")[0])
    check("chatter multi no",
          not should_reply("今天天气怎么样", humans=3)[0])
    check("one on one yes",
          should_reply("今天天气怎么样", humans=1)[0])
    check("followup yes",
          should_reply("那明天呢", humans=3, followup=True)[0])
    check("chatter statement no",
          not should_reply("我昨天去吃拉面了", humans=1)[0])
    check("playing no", not should_reply("锐喵唱歌", playing=True)[0])
    check("cooldown no",
          not should_reply("锐喵唱歌", cooldown_left=10)[0])
    check("owner bypass cooldown",
          should_reply("锐喵唱歌", cooldown_left=10, is_owner=True)[0])
    check("stop intent", spoken_intent("锐喵停一下") == "stop")
    check("stop ja", spoken_intent("鋭にゃん止めて") == "stop")
    check("no name no intent", spoken_intent("停一下") is None)
    cfg = {"guilds": {"1": {"enabled": True, "channels": [
        {"id": "10", "name": "雑談"}, {"id": "11", "name": "VC中文聊天频"}]}}}
    check("approved ja",
          approved_voice_channel(cfg, "1", "10")["lang"] == "ja")
    check("approved zh",
          approved_voice_channel(cfg, "1", "11")["lang"] == "zh")
    check("unapproved channel none",
          approved_voice_channel(cfg, "1", "99") is None)
    cfg_off = {"guilds": {"1": {"enabled": False, "channels": [
        {"id": "10", "name": "雑談"}]}}}
    check("default off none",
          approved_voice_channel(cfg_off, "1", "10") is None)
    pcm = struct.pack("<6h", 1000, 1000, 2000, 2000, 3000, 3000)
    mono = stereo48k_to_mono16k(pcm)
    check("downsample", struct.unpack("<h", mono)[0] == 2000)
    check("rms", pcm_rms(struct.pack("<2h", 100, -100)) == 100)
    failed = [n for n, ok in checks if not ok]
    print(json.dumps({"selftest": f"{len(checks) - len(failed)}/{len(checks)}",
                      "failed": failed}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    run_sidecar()
