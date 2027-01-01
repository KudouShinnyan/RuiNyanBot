#!/usr/bin/env python3
"""本地模型/声库/采样下载：清单单一数据源 core/model_manifest.json。

默认不自动下载大文件（陌生人拉仓不会自己下十几GB）：只有显式
download 才拉，纯本地首次缺模型时提示本命令、经主人确认再跑。
  list                 列清单（名称/风格/大小/许可证/手动或自动）
  check [名称]         查已下/缺失/校验（有 sha256 的验 sha256）
  download <名称>      断点续传下载+校验+解压，已下且校验过跳过
  download --all       下全部可自动拉的（手动条目只提示步骤）
环境变量 ANIMA_HOME/SINGING_ENGINE_DIR/ARRANGE_ENGINE_DIR 指已有目录。
"""
import hashlib, json, os, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
MANIFEST = next((c for c in [BASE / "core" / "model_manifest.json",
                             BASE / "model_manifest.json",
                             Path(__file__).resolve().parent / "model_manifest.json"]
                 if c.exists()), BASE / "core" / "model_manifest.json")

def load():
    d = json.loads(MANIFEST.read_text(encoding="utf-8"))
    roots = {}
    for k, v in d["roots"].items():
        roots[k] = os.environ.get(k) or str(BASE / v)
    return d, roots

def resolve(p, roots):
    for k, v in roots.items():
        p = p.replace("{" + k + "}", v)
    return Path(os.path.expanduser(p))

def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def file_state(f, roots, verify=True):
    marker = resolve(f["marker"], roots) if f.get("marker") else None
    if marker and marker.exists():
        return "已装（标记文件在）"
    p = resolve(f["path"], roots)
    if not p.exists():
        return "缺失"
    if f.get("size") and p.stat().st_size != f["size"]:
        return f"大小不符 {p.stat().st_size}!={f['size']}"
    if verify and f.get("sha256"):
        return "已下校验过" if sha256(p) == f["sha256"] else "sha256 不符"
    return "已下（只验大小）" if f.get("size") else "已下"

def entry_size(e):
    return sum(f.get("size") or 0 for f in e.get("files", []))

def fmt(n):
    return f"{n/1e9:.2f}GB" if n >= 1e9 else f"{n/1e6:.0f}MB"

def cmd_list(d, roots):
    for e in d["entries"]:
        tag = "手动" if e.get("manual") else "可自动下"
        print(f"{e['name']:22} [{e['kind']}/{e['style']}] 优先{e['priority']} {tag} {fmt(entry_size(e))}")
        print(f"  许可证: {e['license']}")
        if e.get("params"):
            print(f"  参数: {e['params']}")
        if e.get("manual_steps"):
            print(f"  手动: {e['manual_steps']}")

def cmd_check(d, roots, name=None):
    ok = True
    for e in d["entries"]:
        if name and e["name"] != name:
            continue
        if e.get("manual"):
            print(f"{e['name']}: 手动条目，步骤见 list")
            continue
        for f in e["files"]:
            st = file_state(f, roots)
            print(f"{e['name']}: {resolve(f['path'], roots).name} {st}")
            if st not in ("已下校验过", "已下（只验大小）", "已下", "已装（标记文件在）"):
                ok = False
    return 0 if ok else 1

def download_file(f, roots):
    p = resolve(f["path"], roots)
    st = file_state(f, roots)
    if st in ("已下校验过", "已下（只验大小）", "已下", "已装（标记文件在）"):
        print(f"跳过 {p.name}（{st}）")
        return True
    p.parent.mkdir(parents=True, exist_ok=True)
    need = (f.get("size") or 0) - (p.stat().st_size if p.exists() else 0)
    free = shutil.disk_usage(p.parent).free
    if need > free:
        print(f"磁盘不够：还需 {fmt(need)}，可用 {fmt(free)}")
        return False
    part = p.with_suffix(p.suffix + ".part")
    if p.exists() and not part.exists():
        p.rename(part)  # 大小/校验不符的残文件续传
    print(f"下载 {p.name} {fmt(f.get('size') or 0)} …")
    r = subprocess.run(["curl", "-fLsS", "--retry", "3", "-C", "-", "-o", str(part), f["url"]])
    if r.returncode != 0:
        print("下载失败，.part 保留，下次续传")
        return False
    if f.get("size") and part.stat().st_size != f["size"]:
        print(f"大小不符 {part.stat().st_size}!={f['size']}，不落位")
        return False
    if f.get("sha256") and sha256(part) != f["sha256"]:
        print("sha256 不符，不落位（.part 保留排查）")
        return False
    part.rename(p)
    print(f"完成 {p.name} 校验过")
    if f.get("extract_to"):
        dest = resolve(f["extract_to"], roots)
        dest.mkdir(parents=True, exist_ok=True)
        print(f"解压到 {dest}")
        if zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as z:
                for m in z.namelist():
                    if m.startswith("/") or ".." in Path(m).parts:
                        print(f"拒绝可疑路径 {m}"); return False
                z.extractall(dest)
        elif tarfile.is_tarfile(p):
            with tarfile.open(p) as t:
                t.extractall(dest, filter="data")
        else:
            print("不是 zip/tar，跳过解压手动处理")
    return True

def cmd_download(d, roots, name):
    entries = d["entries"] if name == "--all" else [e for e in d["entries"] if e["name"] == name]
    if not entries:
        print(f"清单里没有 {name}，先 list 看名称")
        return 2
    total = sum(entry_size(e) for e in entries if not e.get("manual"))
    print(f"将下载约 {fmt(total)}（已下校验过的跳过）。默认不自动下，这是显式命令触发。")
    ok = True
    for e in entries:
        if e.get("manual"):
            print(f"{e['name']}: 手动条目不自动拉。{e.get('manual_steps','')}")
            continue
        for f in e["files"]:
            ok = download_file(f, roots) and ok
        if e.get("manual_steps"):
            print(f"{e['name']} 另需手动: {e['manual_steps']}")
    return 0 if ok else 1

def main(argv):
    d, roots = load()
    if len(argv) < 2 or argv[1] == "list":
        cmd_list(d, roots); return 0
    if argv[1] == "check":
        return cmd_check(d, roots, argv[2] if len(argv) > 2 else None)
    if argv[1] == "download" and len(argv) > 2:
        return cmd_download(d, roots, argv[2])
    print(__doc__)
    return 2

if __name__ == "__main__":
    sys.exit(main(sys.argv))
