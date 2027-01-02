#!/usr/bin/env python3
"""把 connectors/ 里的自定义连接器装到本机。

用法：
  python3 connectors/install.py github gitee
  python3 connectors/install.py github --force
  python3 connectors/install.py github --dest-root /tmp/test-connectors

默认装到 ~/workspace/custom-connectors/custom.<provider>/。
目标已存在且内容不同时不直接覆盖：列出差异并退出，带 --force 才
先把旧目录备份成 custom.<provider>.bak-<时间> 再装；本机专属的
deny-patterns.txt 和运行时 .write-lock 始终保留，不被覆盖或删除。
装完只是文件就位，令牌还要主人自己走安全入口填，见 connectors/README.md。
"""
import argparse, filecmp, os, shutil, sys, time

KEEP = {"deny-patterns.txt", ".write-lock"}
SKIP_DIRS = {"__pycache__", ".git"}

def tree_files(root):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            out[os.path.relpath(p, root)] = p
    return out

def install(provider, dest_root, force):
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       f"custom.{provider}")
    if not os.path.isdir(src):
        print(f"没有这个连接器: custom.{provider}")
        return 2
    dest = os.path.join(dest_root, f"custom.{provider}")
    src_files = tree_files(src)
    if os.path.isdir(dest):
        dest_files = tree_files(dest)
        diff = []
        for rel, p in sorted(src_files.items()):
            q = dest_files.get(rel)
            if q is None:
                diff.append(f"新增 {rel}")
            elif not filecmp.cmp(p, q, shallow=False):
                diff.append(f"不同 {rel}")
        if diff and not force:
            print(f"custom.{provider} 已存在且与仓内版本不同，不直接覆盖：")
            for line in diff:
                print(" ", line)
            print("确认要用仓内版本替换就加 --force（旧目录会先备份）。")
            return 3
        if diff and force:
            backup = dest + ".bak-" + time.strftime("%Y%m%d%H%M%S")
            shutil.copytree(dest, backup)
            print(f"旧目录已备份到 {backup}")
    os.makedirs(dest, exist_ok=True)
    for rel, p in sorted(src_files.items()):
        if os.path.basename(rel) in KEEP and os.path.exists(
                os.path.join(dest, rel)):
            print(f"保留本机文件 {rel}")
            continue
        q = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        shutil.copy2(p, q)
    print(f"custom.{provider} 已装到 {dest}")
    return 0

def main():
    ap = argparse.ArgumentParser(description="安装自定义连接器")
    ap.add_argument("providers", nargs="+", help="如 github gitee")
    ap.add_argument("--force", action="store_true",
                    help="目标不同时备份旧目录后覆盖")
    ap.add_argument("--dest-root",
                    default=os.path.expanduser("~/workspace/custom-connectors"))
    a = ap.parse_args()
    rc = 0
    for provider in a.providers:
        rc = install(provider, os.path.expanduser(a.dest_root), a.force) or rc
    return rc

if __name__ == "__main__":
    sys.exit(main())
