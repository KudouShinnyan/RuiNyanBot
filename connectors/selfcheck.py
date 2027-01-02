#!/usr/bin/env python3
"""connectors/ 自检：文件齐、helper 可编译、临时目录可装、无凭证残留。"""
import os, py_compile, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
REQUIRED = [
    "README.md", "install.py", "selfcheck.py",
    "custom.github/connector.yaml", "custom.github/CONNECTOR.md",
    "custom.github/bin/github.py",
    "custom.gitee/connector.yaml", "custom.gitee/CONNECTOR.md",
    "custom.gitee/bin/gitee.py",
]
FORBIDDEN_NAMES = {".write-lock", "deny-patterns.txt"}
SECRET_RE = re.compile(
    r"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"Bearer\s+[A-Za-z0-9._\-]{16,})")

def main():
    fails = []
    for rel in REQUIRED:
        if not os.path.isfile(os.path.join(ROOT, rel)):
            fails.append(f"缺文件 {rel}")
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), ROOT)
            if fn in FORBIDDEN_NAMES:
                fails.append(f"运行时/本机文件不该入仓 {rel}")
            if fn.endswith(".py"):
                try:
                    py_compile.compile(os.path.join(dirpath, fn), doraise=True)
                except py_compile.PyCompileError as e:
                    fails.append(f"编译失败 {rel}: {e}")
            if fn.endswith((".py", ".md", ".yaml", ".txt")):
                text = open(os.path.join(dirpath, fn),
                            encoding="utf-8").read()
                if SECRET_RE.search(text):
                    fails.append(f"疑似真令牌 {rel}")
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, "install.py"),
             "github", "gitee", "--dest-root", tmp],
            capture_output=True, text=True)
        if r.returncode != 0:
            fails.append(f"临时目录安装失败: {r.stdout} {r.stderr}")
        else:
            for rel in ("custom.github/bin/github.py",
                        "custom.gitee/bin/gitee.py"):
                if not os.path.isfile(os.path.join(tmp, rel)):
                    fails.append(f"安装后缺 {rel}")
            # 再装一次应识别为无差异、不报错
            r2 = subprocess.run(
                [sys.executable, os.path.join(ROOT, "install.py"),
                 "github", "--dest-root", tmp],
                capture_output=True, text=True)
            if r2.returncode != 0:
                fails.append(f"重复安装失败: {r2.stdout} {r2.stderr}")
    if fails:
        print("selfcheck FAIL")
        for f in fails:
            print(" -", f)
        return 1
    print("selfcheck ok")
    return 0

if __name__ == "__main__":
    sys.exit(main())
