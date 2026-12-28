#!/usr/bin/env python3
"""生图记录(2026-12-28): 谁生了哪些图按人登记, 可查列表/最近/第N张,
并供 /投稿 默认投最后一张、记录N 指定。

登记: 生图/改图产出后由生成方调用 register(文件本体引用现有存档不复制);
按账号哈希隔离存 data/image_records/<hash>.json(0600 不入仓),
每人最近 200 条, 超出只删旧记录不删图; 图已不存在的记录标失效。
查询: /生图记录 列表(序号+时间+提示词摘要, 只看自己的)
      /生图记录 最近 发最后一张; /生图记录 N 发第N张(1=最近)
      主人 /生图记录 汇总 只条数与哈希前缀, 不露他人图。
调用: image_records.py register --uid <账号哈希> --platform qq --prompt '..'
        --path <成品路径> --source <群/私信> --kind 生图|改图
      image_records.py cmd --ctx '<json>' --arg '<参数>'
      image_records.py selftest
输出一行 JSON。
"""
import argparse
import hashlib
import json
import os
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE) if os.path.basename(_HERE) == "core" else _HERE
DATA_DIR = os.environ.get("IMAGE_RECORDS_DIR") or os.path.join(
    _ROOT, "data", "image_records")
MAX_PER_USER = 200


def user_key(uid, platform="qq"):
    if not uid:
        return ""
    return hashlib.sha256(f"{platform}:{uid}".encode()).hexdigest()[:16]


def _path(key):
    return os.path.join(DATA_DIR, key + ".json")


def _load(key):
    try:
        with open(_path(key), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {"items": []}
    except Exception:
        return {"items": []}


def _save(key, data):
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        os.chmod(DATA_DIR, 0o700)
    except OSError:
        pass
    tmp = _path(key) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, _path(key))


def _image_size(path):
    try:
        from PIL import Image
        with Image.open(path) as im:
            return f"{im.width}x{im.height}"
    except Exception:
        return ""


def register(uid, platform, prompt, path, source="", kind="生图"):
    key = user_key(uid, platform)
    if not key or not path:
        return {"ok": False, "text": "登记失败: 缺账号或路径。"}
    data = _load(key)
    rec = {"ts": int(time.time()), "prompt": (prompt or "")[:200],
           "path": path, "source": source or "", "kind": kind or "生图",
           "size": _image_size(path) if os.path.exists(path) else ""}
    data["items"].append(rec)
    data["items"] = data["items"][-MAX_PER_USER:]  # 只删旧记录不删图
    _save(key, data)
    try:  # 产出清理自动模式钩子(默认关, 开了才顺手清)
        import output_cleanup
        output_cleanup.maybe_auto_after_register(
            DATA_DIR, os.path.join(_ROOT, "data", "image_records"))
    except Exception:
        pass
    return {"ok": True, "text": f"已登记生图记录(共{len(data['items'])}条)。",
            "count": len(data["items"])}


def items_newest_first(key):
    return list(reversed(_load(key)["items"]))


def get_nth(key, n):
    """第N张(1=最近); 返回记录或 None。"""
    items = items_newest_first(key)
    return items[n - 1] if 1 <= n <= len(items) else None


def latest(key):
    return get_nth(key, 1)


def list_text(key, limit=20):
    items = items_newest_first(key)
    if not items:
        return ("【生图记录】\n你还没有生图记录。/生图 生成后会自动登记。\n"
                "/生图记录 最近 发最后一张")
    lines = ["【生图记录】", f"共 {len(items)} 张(只看自己的, 1=最近):"]
    for i, r in enumerate(items[:limit], 1):
        when = time.strftime("%m-%d %H:%M", time.localtime(r.get("ts", 0)))
        gone = "" if os.path.exists(r.get("path", "")) else " [图已失效]"
        lines.append(f"{i}. {when} {r.get('kind','生图')} "
                     f"{(r.get('prompt') or '(无提示词)')[:40]}{gone}")
    if len(items) > limit:
        lines.append(f"…还有 {len(items)-limit} 张更早的")
    lines.append("发图: /生图记录 最近 或 /生图记录 序号; 投稿默认投最后一张: /投稿 Pixiv")
    return "\n".join(lines)


def summary_text():
    lines = ["【生图记录汇总】", "只显示哈希前缀与条数, 不露他人图。"]
    total = 0
    if os.path.isdir(DATA_DIR):
        for name in sorted(os.listdir(DATA_DIR)):
            if not name.endswith(".json"):
                continue
            d = _load(name[:-5])
            if d["items"]:
                total += len(d["items"])
                lines.append(f"- {name[:8]}… {len(d['items'])} 张")
    if total == 0:
        lines.append("还没有生图记录。")
    return "\n".join(lines)


def cmd(ctx, arg):
    arg = (arg or "").strip()
    uid = str((ctx or {}).get("uid") or "")
    platform = (ctx or {}).get("platform") or "qq"
    owner = bool((ctx or {}).get("is_owner") or (ctx or {}).get("from_owner"))
    if arg in ("汇总", "全部") and owner and \
            (ctx or {}).get("group_kind") in (None, "c2c"):
        return {"ok": True, "text": summary_text()}
    key = user_key(uid, platform)
    if not key:
        return {"ok": True, "text": "认不出你的账号, 查不了生图记录。"}
    if not arg or arg in ("列表", "list"):
        return {"ok": True, "text": list_text(key)}
    n = 1 if arg in ("最近", "最新", "last") else None
    if n is None and arg.isdigit():
        n = int(arg)
    if n is not None:
        rec = get_nth(key, n)
        if not rec:
            return {"ok": True, "text": "没有这一张。发 /生图记录 看列表。"}
        if not os.path.exists(rec["path"]):
            return {"ok": True, "text": f"第{n}张的图文件已不存在(记录失效): "
                    f"{(rec.get('prompt') or '')[:40]}"}
        when = time.strftime("%m-%d %H:%M", time.localtime(rec.get("ts", 0)))
        return {"ok": True, "image_path": rec["path"],
                "text": f"第{n}张 {when} {(rec.get('prompt') or '')[:60]}"}
    return {"ok": True, "text": list_text(key)}


def selftest():
    import tempfile
    global DATA_DIR
    tmp = tempfile.mkdtemp(prefix="image-records-selftest-")
    DATA_DIR = tmp
    img = os.path.join(tmp, "a.png")
    with open(img, "wb") as f:
        f.write(b"fake-png")
    img2 = os.path.join(tmp, "b.png")
    with open(img2, "wb") as f:
        f.write(b"fake-png2")
    assert register("alice", "qq", "戴墨镜的猫", img, "群", "生图")["ok"]
    assert register("alice", "qq", "夜市霓虹", img2, "私信", "改图")["ok"]
    assert register("bob", "qq", "别人的图", img, "群")["ok"]
    alice = {"uid": "alice", "platform": "qq", "group_kind": "group"}
    bob = {"uid": "bob", "platform": "qq", "group_kind": "c2c"}
    lst = cmd(alice, "")["text"]
    assert "共 2 张" in lst and "夜市霓虹" in lst and "别人的图" not in lst, lst
    r = cmd(alice, "最近")
    assert r["image_path"] == img2, r  # 最后一张
    r = cmd(alice, "2")
    assert r["image_path"] == img, r
    assert cmd(bob, "最近")["image_path"] == img
    assert "没有这一张" in cmd(alice, "9")["text"]
    # 失效标记
    os.remove(img2)
    assert "图已失效" in cmd(alice, "")["text"]
    assert "已不存在" in cmd(alice, "最近")["text"]
    # 主人汇总只条数
    owner = {"uid": "o", "platform": "qq", "is_owner": True, "group_kind": "c2c"}
    s = cmd(owner, "汇总")["text"]
    assert "2 张" in s and "戴墨镜" not in s, s
    # 上限清理只删记录
    for i in range(MAX_PER_USER + 5):
        register("carol", "qq", f"图{i}", img, "群")
    assert len(_load(user_key("carol"))["items"]) == MAX_PER_USER
    assert oct(os.stat(_path(user_key("alice"))).st_mode)[-3:] == "600"
    print("image_records selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--ctx", default="{}")
    ap.add_argument("--arg", default="")
    ap.add_argument("--uid", default="")
    ap.add_argument("--platform", default="qq")
    ap.add_argument("--prompt", default="")
    ap.add_argument("--path", default="")
    ap.add_argument("--source", default="")
    ap.add_argument("--kind", default="生图")
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
        return
    if a.cmd == "register":
        print(json.dumps(register(a.uid, a.platform, a.prompt, a.path,
                                  a.source, a.kind), ensure_ascii=False))
        return
    if a.cmd == "cmd":
        print(json.dumps(cmd(json.loads(a.ctx or "{}"), a.arg),
                         ensure_ascii=False))
        return
    print(json.dumps({"ok": False, "error": f"unknown cmd {a.cmd}"},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
