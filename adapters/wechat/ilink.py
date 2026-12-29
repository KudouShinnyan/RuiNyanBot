#!/usr/bin/env python3
"""WeChat ClawBot / iLink 私聊适配器（RuiNyanBot）。

Implemented from Tencent's official openclaw-weixin protocol document
(https://github.com/tencent/openclaw-weixin/blob/main/docs/protocol_zh_CN.md).
No third-party bridge code is used. Standard library only, except optional `segno`
(pip install segno) used solely to render the login QR code locally;
without it the QR content is saved to a local file for manual rendering.

Security properties:
- The bot token lives only in data/session.json (mode 0600) and is only
  ever sent to https://*.weixin.qq.com hosts.
- Only messages from the account that scanned the login QR (the owner)
  are queued; everyone else is dropped at poll time.
- Message text and tokens are never printed by the poll/health commands.
  The reply command looks up the context token by message id so the
  agent handling a message never needs to see the token.
"""
import argparse
import base64
import ctypes
import ctypes.util
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("ILINK_DATA_DIR", ROOT / "data"))
SESSION_FILE = DATA / "session.json"
PENDING_FILE = DATA / "pending_login.json"
STATE_FILE = DATA / "state.json"
QUEUE_FILE = DATA / "queue.jsonl"
CHATLOG_FILE = DATA / "chatlog.jsonl"
QR_PNG = ROOT / "login_qr.png"
MEDIA_DIR = DATA / "media"
CDN_BASE = "https://novac2c.cdn.weixin.qq.com/c2c"
MEDIA_MAX_BYTES = 25 * 1024 * 1024

DEFAULT_BASE = "https://ilinkai.weixin.qq.com"
CHANNEL_VERSION = "2.4.10"
BOT_AGENT = "RuiNyanBot/1.0.0"
CLIENT_VERSION_INT = str((2 << 16) | (4 << 8) | 10)  # 0x00MMNNPP encoding

CONFIG_FILE = Path(os.environ.get("WECHAT_CONFIG", ROOT / "config.json"))


def adapter_enabled():
    """默认关：config.json 不存在或 enabled 不为 true 时拒绝启动
    （health/selftest 除外）。占位配置拉下来不会自己动。"""
    try:
        cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return cfg.get("enabled") is True


def ensure_data():
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DATA, 0o700)
    except OSError:
        pass


def write_json(path, obj):
    ensure_data()
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def append_jsonl(path, obj):
    ensure_data()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def read_jsonl(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return rows


def valid_base(url):
    """Only accept Tencent WeChat HTTPS hosts as API base."""
    try:
        p = urllib.parse.urlparse(url)
    except ValueError:
        return None
    if p.scheme != "https" or not p.hostname:
        return None
    host = p.hostname.lower()
    if host == "weixin.qq.com" or host.endswith(".weixin.qq.com"):
        return f"https://{host}"
    return None


def headers(auth_token=None, json_post=True, app_only=False):
    h = {
        "iLink-App-Id": "bot",
        "iLink-App-ClientVersion": CLIENT_VERSION_INT,
    }
    if app_only:
        return h
    if json_post:
        h["Content-Type"] = "application/json"
    h["AuthorizationType"] = "ilink_bot_token"
    h["X-WECHAT-UIN"] = base64.b64encode(
        str(secrets.randbits(32)).encode()
    ).decode()
    if auth_token:
        h["Authorization"] = f"Bearer {auth_token}"
    return h


def base_info():
    return {"channel_version": CHANNEL_VERSION, "bot_agent": BOT_AGENT}


def http_json(method, url, body=None, hdrs=None, timeout=40):
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


def session():
    s = read_json(SESSION_FILE)
    if not s or not s.get("bot_token"):
        return None
    s["baseurl"] = valid_base(s.get("baseurl") or "") or DEFAULT_BASE
    return s


def api_post(path, body, timeout=40):
    s = session()
    if not s:
        raise RuntimeError("not_logged_in")
    payload = dict(body)
    payload["base_info"] = base_info()
    return http_json(
        "POST", s["baseurl"] + path, payload, headers(s["bot_token"]), timeout
    )


# ---------------------------------------------------------------- login

def cmd_qrcode(_args):
    ensure_data()
    resp = http_json(
        "POST",
        DEFAULT_BASE + "/ilink/bot/get_bot_qrcode?bot_type=3",
        {"local_token_list": []},
        headers(),
        timeout=20,
    )
    qrcode = resp.get("qrcode")
    img_content = resp.get("qrcode_img_content")
    if not qrcode or not img_content:
        print(json.dumps({"status": "error", "detail": "no qrcode in response"}))
        return 1
    write_json(
        PENDING_FILE,
        {"qrcode": qrcode, "created_at": int(time.time()), "base": DEFAULT_BASE},
    )
    try:
        import segno
    except ImportError:
        txt = ROOT / "login_qr.txt"
        txt.write_text(img_content, encoding="utf-8")
        os.chmod(txt, 0o600)
        print(json.dumps({"status": "qr_content_saved", "qr_txt": str(txt),
                          "detail": "pip install segno 后重跑 qrcode 可直接出 PNG，"
                                    "或用任意二维码工具渲染该文件内容"}))
        return 0
    segno.make(img_content, error="m").save(str(QR_PNG), scale=8, border=2)
    os.chmod(QR_PNG, 0o600)
    print(json.dumps({"status": "qr_ready", "qr_png": str(QR_PNG)}))
    return 0


def cmd_login_wait(args):
    pending = read_json(PENDING_FILE)
    if not pending or not pending.get("qrcode"):
        print(json.dumps({"status": "error", "detail": "no pending login"}))
        return 1
    base = valid_base(pending.get("base") or "") or DEFAULT_BASE
    deadline = time.time() + args.timeout
    pin = args.pin
    last_status = "wait"
    while time.time() < deadline:
        qs = {"qrcode": pending["qrcode"]}
        if pin:
            qs["verify_code"] = pin
        url = base + "/ilink/bot/get_qrcode_status?" + urllib.parse.urlencode(qs)
        try:
            resp = http_json("GET", url, None, headers(app_only=True), timeout=40)
        except (urllib.error.URLError, TimeoutError, ValueError):
            time.sleep(2)
            continue
        status = resp.get("status") or "wait"
        last_status = status
        if status == "confirmed":
            token = resp.get("bot_token")
            owner = resp.get("ilink_user_id")
            if not token or not owner:
                print(json.dumps({"status": "error", "detail": "missing credentials"}))
                return 1
            write_json(
                SESSION_FILE,
                {
                    "bot_token": token,
                    "ilink_bot_id": resp.get("ilink_bot_id"),
                    "baseurl": valid_base(resp.get("baseurl") or "") or DEFAULT_BASE,
                    "ilink_user_id": owner,
                    "created_at": int(time.time()),
                },
            )
            write_json(STATE_FILE, {"cursor": "", "seen_ids": [], "last_poll_at": 0})
            for p in (PENDING_FILE, QR_PNG):
                try:
                    p.unlink()
                except OSError:
                    pass
            print(json.dumps({"status": "confirmed", "owner_bound": True}))
            return 0
        if "need_verifycode" in status:
            if pin:
                pin = None  # wrong PIN; ask again
            print(json.dumps({"status": "need_pin"}))
            return 2
        if status == "scaned":
            pin = None
            time.sleep(1)
            continue
        if status == "scaned_but_redirect":
            host = resp.get("redirect_host") or ""
            new_base = valid_base("https://" + host)
            if new_base:
                base = new_base
                pending["base"] = base
                write_json(PENDING_FILE, pending)
            continue
        if status in ("expired", "verify_code_blocked", "binded_redirect"):
            print(json.dumps({"status": status}))
            return 3
        time.sleep(1)
    print(json.dumps({"status": "timeout", "last_status": last_status}))
    return 4


# ---------------------------------------------------------------- poll

MEDIA_LABELS = {2: "[图片]", 3: "[语音]", 4: "[文件]", 5: "[视频]"}


# ---------------------------------------------------------------- media
# CDN media per official protocol doc: AES-128-ECB + PKCS#7, getUploadUrl
# then POST ciphertext to CDN, x-encrypted-param header is the download ref.

_libcrypto = None


def _crypto():
    global _libcrypto
    if _libcrypto is None:
        name = ctypes.util.find_library("crypto") or "libcrypto.so.3"
        lib = ctypes.CDLL(name)
        lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
        lib.EVP_aes_128_ecb.restype = ctypes.c_void_p
        for fn in ("EVP_EncryptInit_ex", "EVP_DecryptInit_ex"):
            f = getattr(lib, fn)
            f.argtypes = [ctypes.c_void_p] * 5
            f.restype = ctypes.c_int
        for fn in ("EVP_EncryptUpdate", "EVP_DecryptUpdate"):
            f = getattr(lib, fn)
            f.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                          ctypes.c_char_p, ctypes.c_int]
            f.restype = ctypes.c_int
        for fn in ("EVP_EncryptFinal_ex", "EVP_DecryptFinal_ex"):
            f = getattr(lib, fn)
            f.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
            f.restype = ctypes.c_int
        lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
        _libcrypto = lib
    return _libcrypto


def aes_ecb(data, key, encrypt=True):
    lib = _crypto()
    ctx = lib.EVP_CIPHER_CTX_new()
    if not ctx:
        raise RuntimeError("evp_ctx")
    try:
        init = lib.EVP_EncryptInit_ex if encrypt else lib.EVP_DecryptInit_ex
        update = lib.EVP_EncryptUpdate if encrypt else lib.EVP_DecryptUpdate
        final = lib.EVP_EncryptFinal_ex if encrypt else lib.EVP_DecryptFinal_ex
        if init(ctx, lib.EVP_aes_128_ecb(), None, key, None) != 1:
            raise RuntimeError("evp_init")
        out = ctypes.create_string_buffer(len(data) + 32)
        out_len = ctypes.c_int(0)
        if update(ctx, out, ctypes.byref(out_len), bytes(data), len(data)) != 1:
            raise RuntimeError("evp_update")
        total = out_len.value
        fin_len = ctypes.c_int(0)
        if final(ctx, ctypes.addressof(out) + total, ctypes.byref(fin_len)) != 1:
            raise RuntimeError("evp_final")
        return out.raw[: total + fin_len.value]
    finally:
        lib.EVP_CIPHER_CTX_free(ctx)


def valid_cdn_url(url):
    try:
        p = urllib.parse.urlparse(url)
    except ValueError:
        return False
    if p.scheme != "https" or not p.hostname:
        return False
    host = p.hostname.lower()
    return host.endswith(".weixin.qq.com") or host.endswith(".qq.com")


def decode_aes_key(item, kind_key):
    """image_item.aeskey (hex) wins; else media.aes_key (base64 of raw 16B
    or of 32-char hex string), per protocol doc."""
    inner = item.get(kind_key) or {}
    hexkey = inner.get("aeskey")
    if hexkey:
        try:
            k = bytes.fromhex(hexkey)
            if len(k) == 16:
                return k
        except ValueError:
            pass
    b64 = (inner.get("media") or {}).get("aes_key")
    if b64:
        try:
            raw = base64.b64decode(b64)
        except ValueError:
            return None
        if len(raw) == 16:
            return raw
        try:
            k = bytes.fromhex(raw.decode("ascii"))
            if len(k) == 16:
                return k
        except (ValueError, UnicodeDecodeError):
            pass
    return None


def sniff_ext(data, fallback=".bin"):
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[4:8] == b"ftyp":
        return ".mp4"
    if data[:4] == b"%PDF":
        return ".pdf"
    return fallback


def download_media(item, kind_key, kind):
    """Download+decrypt one inbound media item. Returns attachment dict or None."""
    inner = item.get(kind_key) or {}
    media = inner.get("media") or {}
    url = media.get("full_url")
    if not url and media.get("encrypt_query_param"):
        url = CDN_BASE + "/download?encrypted_query_param=" + urllib.parse.quote(
            media["encrypt_query_param"], safe=""
        )
    if not url or not valid_cdn_url(url):
        return None
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read(MEDIA_MAX_BYTES + 1)
    if len(data) > MEDIA_MAX_BYTES:
        return None
    key = decode_aes_key(item, kind_key)
    if key:
        data = aes_ecb(data, key, encrypt=False)
    elif kind != "image":
        return None  # official client skips keyless voice/file/video
    ensure_data()
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(MEDIA_DIR, 0o700)
    except OSError:
        pass
    name = inner.get("file_name") if kind == "file" else None
    if name:
        name = Path(name).name[:120] or "file.bin"
        ext = Path(name).suffix or sniff_ext(data)
    else:
        ext = sniff_ext(data, ".mp4" if kind == "video" else ".bin")
        name = f"{kind}{ext}"
    path = MEDIA_DIR / f"{int(time.time())}-{uuid.uuid4().hex[:8]}-{name}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    # opportunistic cleanup: media older than 7 days
    cutoff = time.time() - 7 * 86400
    for old in MEDIA_DIR.iterdir():
        try:
            if old.is_file() and old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass
    return {"path": str(path), "kind": kind, "name": name, "size": len(data)}


MEDIA_KINDS = {2: ("image_item", "image"), 4: ("file_item", "file"), 5: ("video_item", "video")}


def extract_message(msg):
    parts = []
    attachments = []
    for item in msg.get("item_list") or []:
        t = item.get("type")
        if t == 1:
            text = (item.get("text_item") or {}).get("text")
            if text:
                parts.append(text)
        elif t == 3:
            transcript = (item.get("voice_item") or {}).get("text")
            parts.append(f"[语音转写] {transcript}" if transcript else "[语音]")
        elif t in MEDIA_KINDS:
            kind_key, kind = MEDIA_KINDS[t]
            label = MEDIA_LABELS[t]
            if t == 4:
                name = (item.get("file_item") or {}).get("file_name")
                if name:
                    label = f"[文件: {name}]"
            try:
                att = download_media(item, kind_key, kind)
            except Exception:
                att = None
            if att:
                attachments.append(att)
                parts.append(label)
            else:
                parts.append(label + "（媒体下载失败，请让对方重发）")
        ref = item.get("ref_msg") or {}
        ref_items = ref.get("message_item") or {}
        if isinstance(ref_items, dict):
            ref_text = (ref_items.get("text_item") or {}).get("text")
            if ref_text:
                parts.append(f"[引用] {ref_text}")
    return "\n".join(parts).strip(), attachments


def cmd_poll(_args):
    s = session()
    if not s:
        print(json.dumps({"status": "not_logged_in", "queued": 0}))
        return 0
    state = read_json(STATE_FILE, {"cursor": "", "seen_ids": []})
    if state.get("paused_until", 0) > time.time():
        print(json.dumps({"status": "paused", "queued": len(read_jsonl(QUEUE_FILE))}))
        return 0
    if not state.get("notify_started_at"):
        try:
            api_post("/ilink/bot/msg/notifystart", {}, timeout=30)
            state["notify_started_at"] = int(time.time())
            write_json(STATE_FILE, state)
        except Exception:
            pass
    try:
        resp = api_post(
            "/ilink/bot/getupdates",
            {"get_updates_buf": state.get("cursor", "")},
            timeout=90,
        )
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        print(json.dumps({"status": "poll_error", "detail": type(e).__name__}))
        return 1
    ret = resp.get("ret", 0)
    errcode = resp.get("errcode", 0)
    if ret == -14 or errcode == -14:
        state["paused_until"] = int(time.time()) + 3600
        write_json(STATE_FILE, state)
        print(json.dumps({"status": "session_paused", "queued": len(read_jsonl(QUEUE_FILE))}))
        return 0
    if ret not in (0, None):
        print(json.dumps({"status": "api_error", "ret": ret, "errcode": errcode}))
        return 1

    owner = s.get("ilink_user_id")
    seen = set(state.get("seen_ids") or [])
    queued = 0
    dropped = 0
    for msg in resp.get("msgs") or []:
        mid = msg.get("message_id")
        if mid is not None and str(mid) in seen:
            continue
        if mid is not None:
            seen.add(str(mid))
        if msg.get("message_type") != 1 or msg.get("from_user_id") != owner:
            dropped += 1
            continue
        text, attachments = extract_message(msg)
        if not text:
            dropped += 1
            continue
        entry = {
            "id": str(mid) if mid is not None else uuid.uuid4().hex,
            "from_user_id": msg.get("from_user_id"),
            "context_token": msg.get("context_token"),
            "text": text,
            "attachments": attachments,
            "create_time_ms": msg.get("create_time_ms"),
            "received_at": int(time.time()),
        }
        append_jsonl(QUEUE_FILE, entry)
        append_jsonl(
            CHATLOG_FILE,
            {"role": "user", "text": text, "at": entry["received_at"]},
        )
        if msg.get("context_token"):
            state["latest_context_token"] = msg["context_token"]
        queued += 1

    new_cursor = resp.get("get_updates_buf")
    if new_cursor:
        state["cursor"] = new_cursor
    state["seen_ids"] = list(seen)[-500:]
    state["last_poll_at"] = int(time.time())
    state.pop("paused_until", None)
    write_json(STATE_FILE, state)
    print(
        json.dumps(
            {
                "status": "ok",
                "queued_new": queued,
                "dropped": dropped,
                "queue_depth": len(read_jsonl(QUEUE_FILE)),
            }
        )
    )
    return 0


# ---------------------------------------------------------------- send

def send_text(to_user_id, context_token, text):
    msg = {
        "from_user_id": "",
        "to_user_id": to_user_id,
        "client_id": uuid.uuid4().hex,
        "message_type": 2,
        "message_state": 2,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
    }
    if context_token:
        msg["context_token"] = context_token
    resp = api_post("/ilink/bot/sendmessage", {"msg": msg}, timeout=30)
    ret = resp.get("ret", 0)
    if ret not in (0, None):
        raise RuntimeError(f"sendmessage ret={ret} errcode={resp.get('errcode')}")
    return resp


def cmd_pending(_args):
    queue = read_jsonl(QUEUE_FILE)
    log = read_jsonl(CHATLOG_FILE)[-12:]
    print(
        json.dumps(
            {
                "pending": [
                    {
                        "id": q["id"],
                        "text": q["text"],
                        "attachments": q.get("attachments", []),
                        "received_at": q["received_at"],
                    }
                    for q in queue
                ],
                "recent_chatlog": log,
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_send(args):
    text = sys.stdin.read().strip()
    if not text:
        print(json.dumps({"status": "error", "detail": "empty text"}))
        return 1
    if len(text) > 4000:
        text = text[:4000]
    queue = read_jsonl(QUEUE_FILE)
    target = None
    reply_ids = args.reply_to or []
    if reply_ids:
        for q in queue:
            if q["id"] == reply_ids[-1]:
                target = q
                break
        if target is None:
            print(json.dumps({"status": "error", "detail": "message id not in queue"}))
            return 1
        to_user_id, context_token = target["from_user_id"], target.get("context_token")
    else:
        s = session()
        if not s:
            print(json.dumps({"status": "error", "detail": "not_logged_in"}))
            return 1
        state = read_json(STATE_FILE, {})
        to_user_id = s["ilink_user_id"]
        context_token = state.get("latest_context_token")
    try:
        send_text(to_user_id, context_token, text)
    except Exception as e:  # uncertain outcome: never auto-retry a send
        print(json.dumps({"status": "send_uncertain", "detail": type(e).__name__}))
        return 1
    append_jsonl(CHATLOG_FILE, {"role": "assistant", "text": text, "at": int(time.time())})
    if target is not None:
        remaining = [q for q in queue if q["id"] not in set(reply_ids)]
        ensure_data()
        tmp = QUEUE_FILE.with_suffix(".jsonl.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for q in remaining:
                f.write(json.dumps(q, ensure_ascii=False) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, QUEUE_FILE)
    print(json.dumps({"status": "sent", "queue_depth": len(read_jsonl(QUEUE_FILE))}))
    return 0



def upload_media(to_user_id, data, media_type):
    """media_type: 1 image, 2 video, 3 file. Returns (download_param, aeskey_hex, ciphertext_len)."""
    aeskey = secrets.token_bytes(16)
    aeskey_hex = aeskey.hex()
    filekey = secrets.token_hex(16)
    ciphertext_len = (len(data) // 16 + 1) * 16
    resp = api_post(
        "/ilink/bot/getuploadurl",
        {
            "filekey": filekey,
            "media_type": media_type,
            "to_user_id": to_user_id,
            "rawsize": len(data),
            "rawfilemd5": hashlib.md5(data).hexdigest(),
            "filesize": ciphertext_len,
            "no_need_thumb": True,
            "aeskey": aeskey_hex,
        },
        timeout=30,
    )
    upload_url = (resp.get("upload_full_url") or "").strip()
    if not upload_url and resp.get("upload_param"):
        upload_url = (
            CDN_BASE
            + "/upload?encrypted_query_param="
            + urllib.parse.quote(resp["upload_param"], safe="")
            + "&filekey="
            + urllib.parse.quote(filekey, safe="")
        )
    if not upload_url or not valid_cdn_url(upload_url):
        raise RuntimeError("no_upload_url")
    ciphertext = aes_ecb(data, aeskey, encrypt=True)
    last_err = None
    for _attempt in range(3):
        req = urllib.request.Request(
            upload_url,
            data=ciphertext,
            method="POST",
            headers={"Content-Type": "application/octet-stream"},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                download_param = r.headers.get("x-encrypted-param")
                status = r.status
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise RuntimeError(f"cdn_upload_http_{e.code}")
            last_err = e
            continue
        except (urllib.error.URLError, TimeoutError) as e:
            last_err = e
            continue
        if status == 200 and download_param:
            return download_param, aeskey_hex, len(ciphertext)
        last_err = RuntimeError(f"cdn_upload_status_{status}")
    raise RuntimeError(f"cdn_upload_failed:{type(last_err).__name__}")


def send_media_item(to_user_id, context_token, item):
    msg = {
        "from_user_id": "",
        "to_user_id": to_user_id,
        "client_id": uuid.uuid4().hex,
        "message_type": 2,
        "message_state": 2,
        "item_list": [item],
    }
    if context_token:
        msg["context_token"] = context_token
    resp = api_post("/ilink/bot/sendmessage", {"msg": msg}, timeout=30)
    ret = resp.get("ret", 0)
    if ret not in (0, None):
        raise RuntimeError(f"sendmessage ret={ret} errcode={resp.get('errcode')}")
    return resp


def cmd_send_media(args):
    caption = sys.stdin.read().strip()[:4000]
    path = Path(args.file)
    if not path.is_file():
        print(json.dumps({"status": "error", "detail": "file not found"}))
        return 1
    data = path.read_bytes()
    if not data or len(data) > MEDIA_MAX_BYTES:
        print(json.dumps({"status": "error", "detail": "file size out of range"}))
        return 1
    ext = path.suffix.lower()
    if ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"):
        kind, media_type, item_type = "image", 1, 2
    elif ext in (".mp4", ".mov", ".mkv", ".webm"):
        kind, media_type, item_type = "video", 2, 5
    else:
        kind, media_type, item_type = "file", 3, 4
    queue = read_jsonl(QUEUE_FILE)
    reply_ids = args.reply_to or []
    target = None
    if reply_ids:
        target = next((q for q in queue if q["id"] == reply_ids[-1]), None)
        if target is None:
            print(json.dumps({"status": "error", "detail": "message id not in queue"}))
            return 1
        to_user_id, context_token = target["from_user_id"], target.get("context_token")
    else:
        s = session()
        if not s:
            print(json.dumps({"status": "error", "detail": "not_logged_in"}))
            return 1
        state = read_json(STATE_FILE, {})
        to_user_id = s["ilink_user_id"]
        context_token = state.get("latest_context_token")
    try:
        download_param, aeskey_hex, ciphertext_len = upload_media(to_user_id, data, media_type)
        media_ref = {
            "encrypt_query_param": download_param,
            "aes_key": base64.b64encode(aeskey_hex.encode()).decode(),
            "encrypt_type": 1,
        }
        if kind == "image":
            item = {"type": 2, "image_item": {"media": media_ref, "mid_size": ciphertext_len}}
        elif kind == "video":
            item = {"type": 5, "video_item": {"media": media_ref, "video_size": ciphertext_len}}
        else:
            item = {
                "type": 4,
                "file_item": {
                    "media": media_ref,
                    "file_name": path.name,
                    "len": str(len(data)),
                },
            }
        if caption:
            send_text(to_user_id, context_token, caption)
        send_media_item(to_user_id, context_token, item)
    except Exception as e:  # uncertain outcome: never auto-retry a send
        print(json.dumps({"status": "send_uncertain", "detail": str(e)[:120]}))
        return 1
    append_jsonl(
        CHATLOG_FILE,
        {"role": "assistant", "text": caption or f"[{kind}: {path.name}]", "at": int(time.time())},
    )
    if target is not None:
        remaining = [q for q in queue if q["id"] not in set(reply_ids)]
        ensure_data()
        tmp = QUEUE_FILE.with_suffix(".jsonl.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for q in remaining:
                f.write(json.dumps(q, ensure_ascii=False) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, QUEUE_FILE)
    print(json.dumps({"status": "sent", "kind": kind, "queue_depth": len(read_jsonl(QUEUE_FILE))}))
    return 0


def cmd_typing(args):
    queue = read_jsonl(QUEUE_FILE)
    target = next((q for q in queue if q["id"] == args.reply_to), None)
    if target is None:
        print(json.dumps({"status": "error", "detail": "message id not in queue"}))
        return 1
    state = read_json(STATE_FILE, {})
    ticket = state.get("typing_ticket")
    if not ticket or state.get("typing_ticket_exp", 0) < time.time():
        resp = api_post(
            "/ilink/bot/getconfig",
            {
                "ilink_user_id": target["from_user_id"],
                "context_token": target.get("context_token"),
            },
            timeout=20,
        )
        ticket = resp.get("typing_ticket")
        if ticket:
            state["typing_ticket"] = ticket
            state["typing_ticket_exp"] = int(time.time()) + 540
            write_json(STATE_FILE, state)
    if not ticket:
        print(json.dumps({"status": "no_ticket"}))
        return 0
    api_post(
        "/ilink/bot/sendtyping",
        {
            "ilink_user_id": target["from_user_id"],
            "typing_ticket": ticket,
            "status": 1 if args.state == "start" else 2,
        },
        timeout=20,
    )
    print(json.dumps({"status": "ok"}))
    return 0


def cmd_health(_args):
    s = session()
    state = read_json(STATE_FILE, {})
    print(
        json.dumps(
            {
                "enabled": adapter_enabled(),
                "logged_in": bool(s),
                "owner_bound": bool(s and s.get("ilink_user_id")),
                "queue_depth": len(read_jsonl(QUEUE_FILE)),
                "media": True,
                "last_poll_at": state.get("last_poll_at", 0),
                "paused_until": state.get("paused_until", 0),
                "session_age_secs": int(time.time()) - s["created_at"]
                if s and s.get("created_at")
                else None,
            }
        )
    )
    return 0


def cmd_selftest(_args):
    """离线自测：域名校验、AES 向量、消息提取、默认关门卫。"""
    assert valid_base("https://ilinkai.weixin.qq.com")
    assert valid_base("https://evil.example.com") is None
    assert valid_base("http://ilinkai.weixin.qq.com") is None
    assert valid_cdn_url("https://novac2c.cdn.weixin.qq.com/c2c/x")
    assert not valid_cdn_url("https://example.com/x")
    key = bytes(range(16))
    assert aes_ecb(aes_ecb(b"hello wechat!!", key), key, encrypt=False) \
        == b"hello wechat!!"
    text, atts = extract_message({"item_list": [
        {"type": 1, "text_item": {"text": "你好"}},
        {"type": 3, "voice_item": {"text": "语音内容"}}]})
    assert "你好" in text and "[语音转写] 语音内容" in text and atts == []
    print(json.dumps({"status": "selftest_ok",
                      "enabled": adapter_enabled(),
                      "detail": "域名校验/AES/消息提取通过；enabled=false 时"
                                "除 health/selftest 外拒绝启动"}))
    return 0


def main():
    if "--selftest" in sys.argv[1:]:
        return cmd_selftest(None)
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("qrcode")
    lw = sub.add_parser("login-wait")
    lw.add_argument("--timeout", type=int, default=240)
    lw.add_argument("--pin", default=None)
    sub.add_parser("poll")
    sub.add_parser("pending")
    sd = sub.add_parser("send")
    sd.add_argument("--reply-to", action="append", default=None, help="queue message id (repeatable for merged messages); omit for proactive owner message")
    sm = sub.add_parser("send-media")
    sm.add_argument("--file", required=True)
    sm.add_argument("--reply-to", action="append", default=None)
    tp = sub.add_parser("typing")
    tp.add_argument("--reply-to", required=True)
    tp.add_argument("--state", choices=["start", "stop"], required=True)
    sub.add_parser("health")
    args = p.parse_args()
    if args.cmd != "health" and not adapter_enabled():
        print(json.dumps({"status": "disabled",
                          "detail": "微信 ClawBot 适配器默认关：复制 "
                                    "config.example.json 为 config.json 并把 "
                                    "enabled 改 true 后再启动"}))
        return 2
    return {
        "qrcode": cmd_qrcode,
        "login-wait": cmd_login_wait,
        "poll": cmd_poll,
        "pending": cmd_pending,
        "send": cmd_send,
        "send-media": cmd_send_media,
        "typing": cmd_typing,
        "health": cmd_health,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
