# Gitee（自定义连接器）

- `custom.gitee` 走 Gitee Open API v5（`gitee.com`），用注册好的
  私人令牌认证，令牌以 `access_token` 查询参数发送。helper 只拿
  代理凭证，请求到 `gitee.com` 时系统才换成真令牌；真令牌不落盘、
  不进参数、不进日志。
- helper 是 `python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py`，
  子命令 `user`、`repo`、`create`、`push`、`readme`、`delete`、`visibility`。

## 连接

- 注册连接时用的参数（重连时原样复用）：

```json
{
  "provider": "gitee",
  "auth_scheme": "api_key",
  "placement": "query_param:access_token",
  "api_hosts": ["gitee.com"]
}
```

- 令牌由主人在 Gitee 建：设置 → 安全设置 → 私人令牌 → 生成新令牌，
  勾 projects 权限。期限可选，选永不过期最省心。
  注意仓库级私人令牌是降权版、没权建仓，要用非仓库级私人令牌。
- 建好后智能体发起安全入口，主人把令牌填进去，不要发聊天里。
  每台机器、每个账号各建各的令牌，分别填各自安全入口。

## 只读验证

- 第一次写操作前先跑只读验证：

```text
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py user
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py repo <owner> <repo>
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py readme <owner> <repo>
```

## 常用命令

- 建仓只在仓库不存在时做，先查再建。Gitee 空仓不能设公开，
  公开仓先推文件再改可见性：

```text
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py create <name> false
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py create <name> true
```

- 整目录推送：逐文件走 contents API，内容未变的跳过。
  push 是整目录枚举，`.gitignore` 挡不住它，helper 内置通用拦截
  （凭证、`.write-lock`、备份/日志、会话残留等）无条件排除并打印清单。
  项目专属名单放连接器目录的 `deny-patterns.txt`
  （一行一个 fnmatch，`!` 开头放行），或推送时 `--exclude` 追加；
  仓内版本不带 `deny-patterns.txt`，装到别人机器就是纯通用拦截。
  `--dry-run` 只列会推什么，不真推。

```text
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py push <owner> <repo> <本地目录>
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py push <owner> <repo> <本地目录> --dry-run
```

- 删远端误推文件、改可见性（改可见性必须显式带确认）：

```text
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py delete <owner> <repo> <路径>...
python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py visibility <owner> <repo> true --confirm-visibility
```

## 出错恢复

- `repo` 返回 404 是仓库还不存在，先建仓再推。
- 写操作失败或超时后，先只读查现状再重试，第一次可能已经成功。
  push 是幂等的，未变文件跳过，重跑安全。
- 401/403 先查令牌权限（projects 勾没勾、是不是仓库级降权令牌），
  确认请求带了凭证还被拒，再走安全入口换令牌重连。

## 限制

- 每个文件一次 API 调用、调用间短暂停顿，整仓几百个文件要几分钟。
  没有批量或 git 协议推送；只改少数文件时整目录 push 也只传变了的。
