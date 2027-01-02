#!/usr/bin/env python3
"""Gitee Open API v5 helper. Credential via custom.gitee surrogate (access_token query)."""
import base64, fnmatch, json, os, sys, time, urllib.request, urllib.error, urllib.parse
sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import url_with_surrogate_query_param, read_json_response

BASE = "https://gitee.com/api/v5"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        raise RuntimeError("redirect refused")

def call(method, path, params=None, body=None):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    url = url_with_surrogate_query_param(url, "custom.gitee", allowed_hosts=["gitee.com"])
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        # Gitee API accepts form-encoded; access_token also in body harmless but keep in query only
        data = urllib.parse.urlencode(body).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=60) as r:
            return r.status, read_json_response(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            return e.code, {}

def cmd_user():
    s, d = call("GET", "/user")
    print(s, json.dumps({k: d.get(k) for k in ("login", "name", "id")}, ensure_ascii=False))

def cmd_repo(owner, repo):
    s, d = call("GET", f"/repos/{owner}/{repo}")
    print(s, json.dumps({k: d.get(k) for k in ("full_name", "private", "html_url")}, ensure_ascii=False) if isinstance(d, dict) else d)

def cmd_create(name, private):
    body = {"name": name, "auto_init": "false"}
    if private:
        body["private"] = "true"
    s, d = call("POST", "/user/repos", body=body)
    print(s, json.dumps({k: d.get(k) for k in ("full_name", "private", "html_url", "message")}, ensure_ascii=False) if isinstance(d, dict) else d)

def cmd_visibility(owner, repo, private):
    s, d = call("PATCH", f"/repos/{owner}/{repo}", body={"name": repo, "private": str(private).lower()})
    print(s, json.dumps({k: d.get(k) for k in ("full_name", "private", "html_url", "message")}, ensure_ascii=False) if isinstance(d, dict) else d)

def list_tree(owner, repo):
    s, d = call("GET", f"/repos/{owner}/{repo}/git/trees/master", params={"recursive": "1"})
    if s != 200 or not isinstance(d, dict):
        # try main
        s, d = call("GET", f"/repos/{owner}/{repo}/git/trees/main", params={"recursive": "1"})
    out = {}
    if isinstance(d, dict):
        for t in d.get("tree", []):
            if t.get("type") == "blob":
                out[t["path"]] = t.get("sha")
    return out

# 通用推送拦截：push 是整目录枚举，.gitignore 挡不住它，凭证与运行时
# 残留在这里无条件排除。项目专属名单不写死在代码里：放连接器目录的
# deny-patterns.txt（一行一个 fnmatch，! 开头为放行），或推送时用
# --exclude 追加。仓内版本不带 deny-patterns.txt，装到别人机器就是
# 纯通用拦截；本机已有的 deny-patterns.txt 安装时不覆盖。
GENERIC_DENY = [
    ".git/*", "*/.git/*", "__pycache__/*", "*/__pycache__/*", "*.pyc",
    ".write-lock", "*/.write-lock", ".env", ".env.*", "*/.env", "*/.env.*",
    "*.pem", "*.key", "id_rsa*", "*/id_rsa*", "id_ed25519*", "*/id_ed25519*",
    "credentials*.json", "*/credentials*.json", "*secret*.json", "*/secret*.json",
    "*.bak", "*.bak-*", "*.orig", "*.rej", "*~", "*.log",
    "session.json", "*/session.json", "login_qr*", "*/login_qr*",
]

def load_deny(extra=None):
    deny, allow = list(GENERIC_DENY), []
    profile = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "deny-patterns.txt")
    patterns = []
    if os.path.exists(profile):
        patterns += [l.strip() for l in open(profile, encoding="utf-8")
                     if l.strip() and not l.startswith("#")]
    patterns += extra or []
    for pat in patterns:
        (allow if pat.startswith("!") else deny).append(pat.lstrip("!"))
    return deny, allow

def push_excluded(rel, deny, allow):
    rel = rel.replace(os.sep, "/")
    if ".example." in rel or rel.endswith(".example.json"):
        return False
    if any(fnmatch.fnmatch(rel, pat) for pat in allow):
        return False
    return any(fnmatch.fnmatch(rel, pat) for pat in deny)

def cmd_push(owner, repo, localdir, extra_exclude=None, dry_run=False):
    deny, allow = load_deny(extra_exclude)
    existing = {} if dry_run else list_tree(owner, repo)
    files = []
    excluded = []
    for root, dirs, names in os.walk(localdir):
        dirs[:] = [x for x in dirs if x not in (".git", "__pycache__")]
        for n in names:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, localdir)
            if rel.endswith(".muse-github-snapshot-sync.json") or ".tmp-" in rel:
                continue
            if push_excluded(rel, deny, allow):
                excluded.append(rel)
                continue
            files.append((rel, p))
    files.sort()
    if excluded:
        print(f"excluded by deny list ({len(excluded)}): "
              + ", ".join(sorted(excluded)))
    if dry_run:
        for rel, _ in files: print('would push', rel)
        print(f'dry-run total={len(files)}')
        return
    ok = fail = 0
    for rel, p in files:
        content = base64.b64encode(open(p, "rb").read()).decode()
        path_q = urllib.parse.quote(rel)
        if rel in existing:
            # need blob sha for update: get contents
            s, d = call("GET", f"/repos/{owner}/{repo}/contents/{path_q}")
            sha = d.get("sha") if isinstance(d, dict) else None
            # compare content to skip unchanged
            if isinstance(d, dict) and d.get("content"):
                remote = d["content"].replace("\n", "")
                if remote == content:
                    ok += 1
                    continue
            s, d = call("PUT", f"/repos/{owner}/{repo}/contents/{path_q}",
                        body={"content": content, "message": f"sync {rel}", "sha": sha or ""})
        else:
            s, d = call("POST", f"/repos/{owner}/{repo}/contents/{path_q}",
                        body={"content": content, "message": f"sync {rel}"})
        if s in (200, 201):
            ok += 1
        else:
            fail += 1
            print("FAIL", rel, s, str(d)[:200])
        time.sleep(0.35)
    print(f"pushed ok={ok} fail={fail} total={len(files)}")

def cmd_delete(owner, repo, rel):
    """删远端单个文件（清误推的残留/状态文件用）。"""
    path_q = urllib.parse.quote(rel)
    s, d = call("GET", f"/repos/{owner}/{repo}/contents/{path_q}")
    if s != 200 or not isinstance(d, dict) or not d.get("sha"):
        print("SKIP (not found)", rel, s)
        return
    s, d = call("DELETE", f"/repos/{owner}/{repo}/contents/{path_q}",
                body={"message": f"remove {rel} (runtime residue, not source)",
                      "sha": d["sha"]})
    print("DELETE", rel, s, "" if s in (200, 204) else str(d)[:200])

def cmd_readme(owner, repo):
    s, d = call("GET", f"/repos/{owner}/{repo}/contents/README.md")
    if s == 200 and isinstance(d, dict) and d.get("content"):
        text = base64.b64decode(d["content"]).decode("utf-8", "replace")
        print(s, text[:300].replace("\n", " | "))
    else:
        print(s, str(d)[:200])

if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "user": cmd_user()
    elif a[0] == "repo": cmd_repo(a[1], a[2])
    elif a[0] == "create": cmd_create(a[1], a[2] == "true")
    elif a[0] == "push":
        extra, dry, rest = [], False, a[4:]
        while rest:
            if rest[0] == "--exclude": extra.append(rest[1]); rest = rest[2:]
            elif rest[0] == "--dry-run": dry = True; rest = rest[1:]
            else: raise SystemExit(f"unknown push option: {rest[0]}")
        cmd_push(a[1], a[2], os.path.expanduser(a[3]), extra, dry)
    elif a[0] == "readme": cmd_readme(a[1], a[2])
    elif a[0] == "delete":
        for rel in a[3:]:
            cmd_delete(a[1], a[2], rel); time.sleep(0.35)
    elif a[0] == "visibility":
        if "--confirm-visibility" not in a[4:]:
            raise SystemExit("拒绝：改公开/私有要显式带 --confirm-visibility")
        cmd_visibility(a[1], a[2], a[3] == "true")
