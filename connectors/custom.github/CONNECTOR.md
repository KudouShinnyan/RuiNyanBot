# GitHub（自定义连接器）

- `custom.github` 走 GitHub REST API（`api.github.com`），用注册好的
  fine-grained PAT 认证，令牌以 Bearer 头发送。helper 只拿代理凭证，
  请求到 `api.github.com` 时系统才换成真令牌；真令牌不落盘、
  不进参数、不进日志。
- helper 是 `python3 ~/workspace/custom-connectors/custom.github/bin/github.py`，
  子命令见下面。官方 GitHub 连接器可以同时保持连着，分工用：
  官方偏读和搜索，这个偏日常写。

## 连接

- 注册连接时用的参数（重连时原样复用）：

```json
{
  "provider": "github",
  "auth_scheme": "api_key",
  "placement": "bearer_header",
  "api_hosts": ["api.github.com"]
}
```

- 令牌由主人在 GitHub 建：Settings → Developer settings →
  Personal access tokens → Fine-grained tokens → Generate new token。
  推荐设置：Resource owner 选自己账号；Repository access 选
  **All repositories**（建仓时新仓还没法提前勾选，必须选这个）；
  Expiration 可选 No expiration，省得过期续令牌。
- Repository permissions 全部选 Read and write：
  Administration（建仓、改 About/topics/可见性）、Contents
  （推文件、Release）、Pull requests、Issues、Actions、Workflows
  （改 workflow 文件）、Discussions、Pages、Variables、Secrets。
  Metadata 自动只读，不用手动加。Profile 没有只读档，不加。
  Repository hooks、Environments、Deployments、Projects 用不上先不加。
- 建好后智能体发起安全入口，主人把令牌填进去，不要发聊天里。
  每台机器、每个账号各建各的令牌，分别填各自安全入口。

## 只读验证

- 第一次写操作前先跑只读验证（2027-01-02 实测返回账号名）：

```text
python3 ~/workspace/custom-connectors/custom.github/bin/github.py whoami
python3 ~/workspace/custom-connectors/custom.github/bin/github.py repo <owner> <repo>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py tree <owner> <repo> --branch main --prefix connectors/
python3 ~/workspace/custom-connectors/custom.github/bin/github.py file <owner> <repo> README.md
```

## 常用命令

- 建仓（默认公开、自动初始化 README；`--private` 私有，`--empty` 空仓）：

```text
python3 ~/workspace/custom-connectors/custom.github/bin/github.py create <name> --description <简介>
```

- 整批推文件：走 Git Data API，一次提交。只推列出的相对路径，
  不写路径推整目录；二进制按 base64 blob 推，可执行位保留；
  `--delete` 删远端路径；内容没变（tree 相同）不产生空提交；
  推送不 force，远端分支被别人推进过会失败，先查再推。

```text
python3 ~/workspace/custom-connectors/custom.github/bin/github.py push <owner> <repo> <本地目录> connectors README.md --branch main --message <提交说明>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py push <owner> <repo> <本地目录> --dry-run
```

- 推送拦截：凭证与运行时残留（`.env*`、`*.pem`、`*.key`、
  `credentials*.json`、`.write-lock`、备份/日志等）无条件排除并打印清单。
  项目专属名单放连接器目录的 `deny-patterns.txt`
  （一行一个 fnmatch，`!` 开头放行），或推送时 `--exclude` 追加。
  仓内版本不带 `deny-patterns.txt`。
- PR 与 Issue：

```text
python3 ~/workspace/custom-connectors/custom.github/bin/github.py pr-create <owner> <repo> <head分支> <base分支> <标题> --body <正文>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py pr-merge <owner> <repo> <编号> --method squash
python3 ~/workspace/custom-connectors/custom.github/bin/github.py issue-create <owner> <repo> <标题> --body <正文>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py issue-comment <owner> <repo> <编号> <正文>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py issue-close <owner> <repo> <编号>
```

- Actions 与 Release（Release 只建不传资产：资产上传走
  `uploads.github.com`，不在注册主机里，传资产走网页或官方路）：

```text
python3 ~/workspace/custom-connectors/custom.github/bin/github.py actions-list <owner> <repo>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py actions-run <owner> <repo> <workflow文件> --ref main
python3 ~/workspace/custom-connectors/custom.github/bin/github.py actions-runs <owner> <repo>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py actions-delete-run <owner> <repo> <run_id>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py release-create <owner> <repo> <tag> --name <名称> --body <说明>
```

- 改仓库设置（Administration 权限）：

```text
python3 ~/workspace/custom-connectors/custom.github/bin/github.py repo-update <owner> <repo> --description <简介> --homepage <网址>
python3 ~/workspace/custom-connectors/custom.github/bin/github.py topics <owner> <repo> <topic1> <topic2>
```

## 危险动作护栏

- 改公开/私有必须显式带确认，不带直接拒绝：

```text
python3 ~/workspace/custom-connectors/custom.github/bin/github.py repo-update <owner> <repo> --visibility private --confirm-visibility
```

- 归档/取消归档要 `--confirm-archive`；删仓要原样写仓库全名：

```text
python3 ~/workspace/custom-connectors/custom.github/bin/github.py delete-repo <owner> <repo> --confirm-delete <owner>/<repo>
```

## 出错恢复

- 401/403 先查请求本身：主机是不是 `api.github.com`、令牌权限勾全没、
  Repository access 是不是 All repositories。确认请求带了凭证还被拒，
  再走安全入口换令牌重连。
- 写操作超时或失败后，先只读查现状再重试，第一次可能已经成功。
  push 是幂等的，内容没变不会重复提交。
- 未实测项如实标注：whoami、repo、tree、file、push 已实测；
  create、PR、Issue、Actions、Release、repo-update、topics、
  delete-repo 按官方 API 写的，第一次用时先小范围验证。
