#!/usr/bin/env python3
"""脱敏扫描：提交/发布前扫一遍仓库，找疑似密钥与私人信息。

用法：python3 tools/scan_secrets.py [目录]（默认仓库根）
逐行报告命中（文件:行号 [规则] 片段），退出码 0=无命中，1=有命中需人工核查。
占位符（YOUR_...、空字符串、example）不算命中；规则名本身出现在
代码/文档里（如变量名 access_token）只要后面没跟实际值就不报。

另有文件名黑名单：凭证/登记/状态/备份残留类文件只要出现在仓目录里
就报命中（不管内容），因为双推有一条是整目录枚举、.gitignore 挡不住，
推送前靠本扫描兜底。黑名单与 .gitignore 对应段保持同步。
"""
import fnmatch
import os
import re
import sys

RULES = [
    ("密钥赋值", re.compile(
        r"(?i)(token|secret|password|passwd|api[_-]?key|cookie|app[_-]?secret)"
        r"\s*[:=]\s*[\"'](?!(?:|YOUR_[A-Z_]+|example|placeholder|xxx+)[\"'])"
        r"[^\"'\s]{8,}[\"']")),
    ("Bearer令牌", re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{16,}")),
    ("邮箱", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("长十六进制ID", re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}(?![0-9a-fA-F])")),
    ("本机绝对路径", re.compile(r"/(?:home|Users)/[A-Za-z0-9._\-]+/")),
    # cookie 串：已知登录 cookie 键名直接跟实际值（代码里拼 f"ltoken={...}"
    # 的值是花括号、键名后跟引号/变量的都不命中）
    ("Cookie值", re.compile(
        r"(?i)\b(SESSDATA|bili_jct|DedeUserID(?:__ckMd5)?|cookie_token(?:_v2)?"
        r"|ltoken(?:_v2)?|ltuid(?:_v2)?|stoken|account_id|buvid3|acw_tc"
        r"|_m_h5_tk(?:_enc)?)\s*=\s*[A-Za-z0-9%._\-]{8,}(?!\()")),
    # 整串 Cookie 头：name=value; name2=value2 至少两段且值够长
    ("Cookie串", re.compile(
        r"(?i)cookie\s*[:=]\s*[\"']?[A-Za-z0-9_\-]+=\S{8,}"
        r"(?:;\s*[A-Za-z0-9_\-]+=[^;\s\"']+)+")),
]
# 文件名黑名单（fnmatch 匹配仓库相对路径；.example 模板不命中）：
# 凭证目录/登记表/扫码绑定/填好的人设/运行时状态/备份与缓存残留。
NAME_BLACKLIST = [
    "data/publish/*", "*/data/publish/*",
    "mys_redeem_registry.json", "*/mys_redeem_registry.json",
    "pending_bind.json", "*/pending_bind.json",
    "bili_pending_bind.json", "*/bili_pending_bind.json",
    "bind_qr_url.txt", "*/bind_qr_url.txt",
    "agent/persona.md", "agent/AGENT.md",
    "data/watch_switches.json", "data/stock_watch_config.json",
    "data/stock_watch_status.json", "data/mail_watch_config.json",
    "diss_config.json", "*/diss_config.json",
    "data/*_state.json", "data/*/*_state.json", "core/data/*_state.json",
    "data/generation_usage.json",
    "*.bak", "*.bak-*", "*.orig", "*.rej", "*~",
    "*/tg_photo_cache/*", "tg_photo_cache/*",
    "config.json", "*/config.json",
    "prompt_state.json", "*/prompt_state.json",
    "claim_queue.json", "*/claim_queue.json",
    "data/menu_image/*", "core/data/migration.json",
    "adapters/wechat/data/*", "*/adapters/wechat/data/*",
    "session.json", "*/session.json",
    "login_qr*", "*/login_qr*",
]


def name_blacklisted(rel):
    if ".example." in rel or rel.endswith(".example.json"):
        return False
    return any(fnmatch.fnmatch(rel, pat) for pat in NAME_BLACKLIST)

SKIP_DIRS = {".git", "__pycache__", "vendor", "engines", "private"}
# 已知误报：隧道 SSH 目标、示例域名不是邮箱
EMAIL_ALLOW = ("@free.pinggy.io", "@example.com", "@example.org")
# 已知误报：Ed25519 曲线常数（公开数学常数，不是 ID）
LINE_ALLOW = ("27742317777372353535851937790883648493",)
SKIP_FILES = {"scan_secrets.py"}  # 本文件含规则正则本身
TEXT_EXT = {".py", ".md", ".json", ".txt", ".yml", ".yaml", ".toml", ".cfg",
            ".ini", ".sh", ".mjs", ".js", ""}


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    hits = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in sorted(filenames):
            rel = os.path.relpath(os.path.join(dirpath, fn), root)
            if name_blacklisted(rel.replace(os.sep, "/")):
                hits += 1
                print(f"{rel} [文件名黑名单] 凭证/状态/残留文件不该出现在仓目录")
                continue
            ext = os.path.splitext(fn)[1]
            # .bak/.orig 残留即使没被黑名单先拦下也要扫内容（旧版可能带凭证）
            if fn in SKIP_FILES or (ext not in TEXT_EXT
                                     and not re.search(r"\.(bak|orig)(-|$)", fn)):
                continue
            path = os.path.join(dirpath, fn)
            try:
                lines = open(path, encoding="utf-8").read().splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for i, line in enumerate(lines, 1):
                for name, pat in RULES:
                    m = pat.search(line)
                    if m and not any(a in line for a in LINE_ALLOW) and not (
                            name == "邮箱" and any(
                                a in line for a in EMAIL_ALLOW)):
                        hits += 1
                        print(f"{rel}:{i} [{name}] {line.strip()[:120]}")
    print(f"扫描完成：{hits} 处命中" + ("，请逐个核查" if hits else "，干净"))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
