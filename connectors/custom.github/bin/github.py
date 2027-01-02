#!/usr/bin/env python3
"""GitHub REST API helper. Credential via custom.github surrogate (Bearer).

真令牌只存在注册连接里，本脚本只拿代理凭证，请求到 api.github.com 时
由系统换成真令牌。不要把令牌写进参数、环境变量、文件或日志。
"""
import argparse, base64, fnmatch, json, os, sys, urllib.error, urllib.parse, urllib.request
sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response

BASE = "https://api.github.com"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        raise RuntimeError("redirect refused, verify the endpoint")

def call(method, path, params=None, body=None):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28",
               "User-Agent": "custom-github-connector"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    add_surrogate_to_request(req, "custom.github", allowed_hosts=["api.github.com"])
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=120) as r:
            if r.status == 204:
                return r.status, {}
            return r.status, read_json_response(r)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"message": raw[:300]}

def show(status, data, keys=None):
    if keys and isinstance(data, dict):
        data = {k: data.get(k) for k in keys if data.get(k) is not None}
    print(status, json.dumps(data, ensure_ascii=False))
    return 0 if status < 400 else 1

def repo_path(owner, repo):
    return f"/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"

# 通用推送拦截：凭证与运行时残留不入仓。项目专属名单用 --exclude 追加，
# 或在连接器目录放 deny-patterns.txt（一行一个 fnmatch，! 开头为放行）。
GENERIC_DENY = [
    ".git/*", "*/.git/*", "__pycache__/*", "*/__pycache__/*", "*.pyc",
    ".write-lock", "*/.write-lock", ".env", ".env.*", "*/.env", "*/.env.*",
    "*.pem", "*.key", "id_rsa*", "*/id_rsa*", "id_ed25519*", "*/id_ed25519*",
    "credentials*.json", "*/credentials*.json", "*secret*.json", "*/secret*.json",
    "*.bak", "*.bak-*", "*.orig", "*.rej", "*~", "*.log",
    "session.json", "*/session.json", "login_qr*", "*/login_qr*",
    ".muse-github-snapshot-sync.json", "*/.muse-github-snapshot-sync.json",
]

def load_deny(extra):
    deny, allow = list(GENERIC_DENY), []
    profile = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "deny-patterns.txt")
    patterns = []
    if os.path.exists(profile):
        patterns += [l.strip() for l in open(profile, encoding="utf-8")
                     if l.strip() and not l.startswith("#")]
    patterns += extra or []
    for p in patterns:
        (allow if p.startswith("!") else deny).append(p.lstrip("!"))
    return deny, allow

def excluded(rel, deny, allow):
    if ".example." in rel or rel.endswith(".example.json"):
        return False
    if any(fnmatch.fnmatch(rel, p) for p in allow):
        return False
    return any(fnmatch.fnmatch(rel, p) for p in deny)

def collect(localdir, paths, deny, allow):
    """返回 [(仓库相对路径, 本地绝对路径)] 与被拦截清单。"""
    files, blocked = [], []
    for item in paths or ["."]:
        target = os.path.normpath(os.path.join(localdir, item))
        if os.path.isfile(target):
            rel = os.path.relpath(target, localdir).replace(os.sep, "/")
            (blocked if excluded(rel, deny, allow) else files).append(rel)
            if rel not in blocked:
                files[-1] = (rel, target)
        elif os.path.isdir(target):
            for root, dirs, names in os.walk(target):
                dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
                for n in sorted(names):
                    p = os.path.join(root, n)
                    rel = os.path.relpath(p, localdir).replace(os.sep, "/")
                    if ".tmp-" in rel:
                        continue
                    if excluded(rel, deny, allow):
                        blocked.append(rel)
                    else:
                        files.append((rel, p))
        else:
            raise SystemExit(f"本地路径不存在: {item}")
    # 去重保序
    seen, out = set(), []
    for rel, p in files:
        if rel not in seen:
            seen.add(rel); out.append((rel, p))
    return sorted(out), sorted(set(blocked))

def cmd_push(a):
    localdir = os.path.expanduser(a.localdir)
    deny, allow = load_deny(a.exclude)
    files, blocked = collect(localdir, a.paths, deny, allow)
    if blocked:
        print(f"excluded by deny list ({len(blocked)}): " + ", ".join(blocked))
    if a.dry_run:
        for rel, _ in files:
            print("would push", rel)
        print(f"dry-run total={len(files)} deletes={len(a.delete or [])}")
        return 0
    rp = repo_path(a.owner, a.repo)
    # 远端分支现状：不存在则按空仓处理（首提交无父提交）
    s, ref = call("GET", f"{rp}/git/ref/heads/{urllib.parse.quote(a.branch)}")
    head_sha, base_tree = None, None
    if s == 200:
        head_sha = ref["object"]["sha"]
        s2, commit = call("GET", f"{rp}/git/commits/{head_sha}")
        if s2 != 200:
            return show(s2, commit)
        base_tree = commit["tree"]["sha"]
    elif s != 404:
        return show(s, ref)
    entries = []
    for rel, p in files:
        content = base64.b64encode(open(p, "rb").read()).decode()
        s, blob = call("POST", f"{rp}/git/blobs",
                       body={"content": content, "encoding": "base64"})
        if s != 201:
            print("FAIL blob", rel); return show(s, blob)
        mode = "100755" if os.access(p, os.X_OK) else "100644"
        entries.append({"path": rel, "mode": mode, "type": "blob",
                        "sha": blob["sha"]})
    for rel in a.delete or []:
        entries.append({"path": rel, "mode": "100644", "type": "blob",
                        "sha": None})
    tree_body = {"tree": entries}
    if base_tree:
        tree_body["base_tree"] = base_tree
    s, tree = call("POST", f"{rp}/git/trees", body=tree_body)
    if s != 201:
        return show(s, tree)
    if base_tree and tree["sha"] == base_tree:
        print(f"unchanged tree={tree['sha']} head={head_sha} files={len(files)}")
        return 0
    commit_body = {"message": a.message, "tree": tree["sha"],
                   "parents": [head_sha] if head_sha else []}
    s, commit = call("POST", f"{rp}/git/commits", body=commit_body)
    if s != 201:
        return show(s, commit)
    if head_sha:
        s, d = call("PATCH", f"{rp}/git/refs/heads/{urllib.parse.quote(a.branch)}",
                    body={"sha": commit["sha"], "force": False})
    else:
        s, d = call("POST", f"{rp}/git/refs",
                    body={"ref": f"refs/heads/{a.branch}", "sha": commit["sha"]})
    if s not in (200, 201):
        return show(s, d)
    print(f"pushed commit={commit['sha']} branch={a.branch} "
          f"files={len(files)} deletes={len(a.delete or [])}")
    return 0

def main():
    ap = argparse.ArgumentParser(description="GitHub 自定义连接器 helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("whoami")
    p = sub.add_parser("repo"); p.add_argument("owner"); p.add_argument("repo")
    p = sub.add_parser("create"); p.add_argument("name")
    p.add_argument("--private", action="store_true")
    p.add_argument("--description", default="")
    p.add_argument("--homepage", default="")
    p.add_argument("--empty", action="store_true", help="不自动初始化 README")
    p = sub.add_parser("push"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("localdir"); p.add_argument("paths", nargs="*",
                   help="只推这些相对路径（文件或目录），不写推整目录")
    p.add_argument("--branch", default="main")
    p.add_argument("--message", default="sync via custom.github")
    p.add_argument("--delete", action="append", help="删除远端路径，可重复")
    p.add_argument("--exclude", action="append", help="追加拦截 fnmatch，可重复")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("tree"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("--branch", default="main"); p.add_argument("--prefix", default="")
    p = sub.add_parser("file"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("path"); p.add_argument("--branch", default="main")
    p = sub.add_parser("branch-create"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("branch"); p.add_argument("--from-branch", default="main")

    p = sub.add_parser("pr-list"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("--state", default="open")
    p = sub.add_parser("pr-create"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("head"); p.add_argument("base"); p.add_argument("title")
    p.add_argument("--body", default="")
    p = sub.add_parser("pr-merge"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("number", type=int)
    p.add_argument("--method", default="merge", choices=["merge", "squash", "rebase"])

    p = sub.add_parser("issue-list"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("--state", default="open")
    p = sub.add_parser("issue-create"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("title"); p.add_argument("--body", default="")
    p = sub.add_parser("issue-comment"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("number", type=int); p.add_argument("body")
    p = sub.add_parser("issue-close"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("number", type=int)

    p = sub.add_parser("actions-list"); p.add_argument("owner"); p.add_argument("repo")
    p = sub.add_parser("actions-run"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("workflow"); p.add_argument("--ref", default="main")
    p.add_argument("--inputs", default="", help="JSON 对象字符串")
    p = sub.add_parser("actions-runs"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("--per-page", type=int, default=10)
    p = sub.add_parser("actions-delete-run"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("run_id", type=int)

    p = sub.add_parser("release-list"); p.add_argument("owner"); p.add_argument("repo")
    p = sub.add_parser("release-create"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("tag"); p.add_argument("--name", default="")
    p.add_argument("--body", default=""); p.add_argument("--target", default="")
    p.add_argument("--draft", action="store_true")
    p.add_argument("--prerelease", action="store_true")

    p = sub.add_parser("repo-update"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("--description"); p.add_argument("--homepage")
    p.add_argument("--default-branch"); p.add_argument("--name")
    p.add_argument("--visibility", choices=["public", "private"])
    p.add_argument("--confirm-visibility", action="store_true",
                   help="改公开/私有必须显式带这个确认")
    p.add_argument("--archived", choices=["true", "false"])
    p.add_argument("--confirm-archive", action="store_true")
    p = sub.add_parser("topics"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("topics", nargs="+")
    p = sub.add_parser("delete-repo"); p.add_argument("owner"); p.add_argument("repo")
    p.add_argument("--confirm-delete", required=True,
                   help="必须原样写 owner/repo 才删")

    a = ap.parse_args()
    rp = repo_path(a.owner, a.repo) if hasattr(a, "owner") else None

    if a.cmd == "whoami":
        s, d = call("GET", "/user")
        return show(s, d, ("login", "name", "id", "html_url"))
    if a.cmd == "repo":
        s, d = call("GET", rp)
        return show(s, d, ("full_name", "private", "default_branch",
                           "description", "homepage", "topics", "html_url",
                           "pushed_at", "message"))
    if a.cmd == "create":
        body = {"name": a.name, "private": a.private,
                "description": a.description, "homepage": a.homepage,
                "auto_init": not a.empty}
        s, d = call("POST", "/user/repos", body=body)
        return show(s, d, ("full_name", "private", "html_url", "message"))
    if a.cmd == "push":
        return cmd_push(a)
    if a.cmd == "tree":
        s, d = call("GET", f"{rp}/git/trees/{urllib.parse.quote(a.branch)}",
                    params={"recursive": "1"})
        if s != 200:
            return show(s, d)
        items = [t for t in d.get("tree", []) if t.get("type") == "blob"
                 and t["path"].startswith(a.prefix)]
        for t in items:
            print(t["sha"], t.get("size", ""), t["path"])
        print(f"total={len(items)} truncated={d.get('truncated')}")
        return 0
    if a.cmd == "file":
        path_q = urllib.parse.quote(a.path)
        s, d = call("GET", f"{rp}/contents/{path_q}", params={"ref": a.branch})
        return show(s, d, ("path", "sha", "size", "html_url", "message"))
    if a.cmd == "branch-create":
        s, ref = call("GET", f"{rp}/git/ref/heads/{urllib.parse.quote(a.from_branch)}")
        if s != 200:
            return show(s, ref)
        s, d = call("POST", f"{rp}/git/refs",
                    body={"ref": f"refs/heads/{a.branch}",
                          "sha": ref["object"]["sha"]})
        return show(s, d, ("ref", "message"))
    if a.cmd == "pr-list":
        s, d = call("GET", f"{rp}/pulls", params={"state": a.state})
        if s == 200:
            for pr in d:
                print(pr["number"], pr["state"], pr["title"], pr["html_url"])
            print(f"total={len(d)}"); return 0
        return show(s, d)
    if a.cmd == "pr-create":
        s, d = call("POST", f"{rp}/pulls",
                    body={"title": a.title, "head": a.head,
                          "base": a.base, "body": a.body})
        return show(s, d, ("number", "state", "html_url", "message"))
    if a.cmd == "pr-merge":
        s, d = call("PUT", f"{rp}/pulls/{a.number}/merge",
                    body={"merge_method": a.method})
        return show(s, d, ("sha", "merged", "message"))
    if a.cmd == "issue-list":
        s, d = call("GET", f"{rp}/issues", params={"state": a.state})
        if s == 200:
            for it in d:
                if "pull_request" not in it:
                    print(it["number"], it["state"], it["title"], it["html_url"])
            return 0
        return show(s, d)
    if a.cmd == "issue-create":
        s, d = call("POST", f"{rp}/issues",
                    body={"title": a.title, "body": a.body})
        return show(s, d, ("number", "state", "html_url", "message"))
    if a.cmd == "issue-comment":
        s, d = call("POST", f"{rp}/issues/{a.number}/comments",
                    body={"body": a.body})
        return show(s, d, ("id", "html_url", "message"))
    if a.cmd == "issue-close":
        s, d = call("PATCH", f"{rp}/issues/{a.number}", body={"state": "closed"})
        return show(s, d, ("number", "state", "html_url", "message"))
    if a.cmd == "actions-list":
        s, d = call("GET", f"{rp}/actions/workflows")
        if s == 200:
            for w in d.get("workflows", []):
                print(w["id"], w["state"], w["path"], w["name"])
            return 0
        return show(s, d)
    if a.cmd == "actions-run":
        body = {"ref": a.ref}
        if a.inputs:
            body["inputs"] = json.loads(a.inputs)
        wf = urllib.parse.quote(a.workflow, safe="")
        s, d = call("POST", f"{rp}/actions/workflows/{wf}/dispatches", body=body)
        return show(s, d if d else {"dispatched": a.workflow, "ref": a.ref})
    if a.cmd == "actions-runs":
        s, d = call("GET", f"{rp}/actions/runs",
                    params={"per_page": a.per_page})
        if s == 200:
            for r in d.get("workflow_runs", []):
                print(r["id"], r["status"], r.get("conclusion"),
                      r["name"], r["head_branch"], r["html_url"])
            return 0
        return show(s, d)
    if a.cmd == "actions-delete-run":
        s, d = call("DELETE", f"{rp}/actions/runs/{a.run_id}")
        return show(s, d if d else {"deleted_run": a.run_id})
    if a.cmd == "release-list":
        s, d = call("GET", f"{rp}/releases")
        if s == 200:
            for r in d:
                print(r["id"], r["tag_name"], r["name"], r["html_url"])
            return 0
        return show(s, d)
    if a.cmd == "release-create":
        body = {"tag_name": a.tag, "name": a.name or a.tag, "body": a.body,
                "draft": a.draft, "prerelease": a.prerelease}
        if a.target:
            body["target_commitish"] = a.target
        s, d = call("POST", f"{rp}/releases", body=body)
        return show(s, d, ("id", "tag_name", "html_url", "message"))
    if a.cmd == "repo-update":
        body = {}
        if a.description is not None: body["description"] = a.description
        if a.homepage is not None: body["homepage"] = a.homepage
        if a.default_branch: body["default_branch"] = a.default_branch
        if a.name: body["name"] = a.name
        if a.visibility:
            if not a.confirm_visibility:
                print("拒绝：改公开/私有要显式带 --confirm-visibility")
                return 2
            body["private"] = a.visibility == "private"
        if a.archived:
            if not a.confirm_archive:
                print("拒绝：归档/取消归档要显式带 --confirm-archive")
                return 2
            body["archived"] = a.archived == "true"
        if not body:
            print("没给要改的字段"); return 2
        s, d = call("PATCH", rp, body=body)
        return show(s, d, ("full_name", "private", "description", "homepage",
                           "default_branch", "archived", "html_url", "message"))
    if a.cmd == "topics":
        s, d = call("PUT", f"{rp}/topics", body={"names": a.topics})
        return show(s, d)
    if a.cmd == "delete-repo":
        if a.confirm_delete != f"{a.owner}/{a.repo}":
            print("拒绝：--confirm-delete 必须原样写 owner/repo")
            return 2
        s, d = call("DELETE", rp)
        return show(s, d if d else {"deleted": f"{a.owner}/{a.repo}"})
    return 2

if __name__ == "__main__":
    sys.exit(main())
