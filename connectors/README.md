# 自定义连接器

这里放的是给 Muse 自己用的自定义连接器，跟 RuiNyanBot 插件是两回事：
不装插件也能单独用，插件也不依赖它们。每个连接器一个目录，
`connector.yaml` 是描述，`CONNECTOR.md` 是用法，`bin/` 里是 helper。

- `custom.github/`：走 GitHub REST API，fine-grained PAT。
  建仓、整批推文件、PR、Issue、Actions、Release、改 About/topics
  都能走 API，不用每次弹批准。
- `custom.gitee/`：走 Gitee Open API v5，私人令牌。
  查仓、建仓、整目录推送、删远端文件。

仓里只有代码和说明，没有令牌，也没有「已连接」状态。
令牌永远只进各自主人的安全入口，不经聊天、不入仓。

## 抄作业顺序

1. 拉下本仓。
2. 装连接器（只装需要的）：

   ```text
   python3 connectors/install.py github gitee
   ```

   装到 `~/workspace/custom-connectors/custom.<provider>/`。
   目标已存在且内容不同时不会直接覆盖，会列出差异；
   确认替换再加 `--force`，旧目录会先备份。
   本机专属的 `deny-patterns.txt`（推送拦截名单）和运行时
   `.write-lock` 始终保留。
3. 智能体发起安全入口，主人填自己的令牌。
   GitHub 令牌怎么建、勾哪些权限，见
   [`custom.github/CONNECTOR.md`](custom.github/CONNECTOR.md)；
   Gitee 见 [`custom.gitee/CONNECTOR.md`](custom.gitee/CONNECTOR.md)。
4. 跑一次只读验证，确认令牌和权限对：

   ```text
   python3 ~/workspace/custom-connectors/custom.github/bin/github.py whoami
   python3 ~/workspace/custom-connectors/custom.gitee/bin/gitee.py user
   ```
5. 再抄插件、补自己的私有配置。完善过程里推仓走自定义连接器，
   不用每次弹批准。

先抄插件、最后装连接器也行，只是第一次推自己仓库前得补上。

## 自检

```text
python3 connectors/selfcheck.py
```

查文件齐不齐、helper 能不能编译、安装脚本在临时目录能不能装、
有没有把令牌或运行时文件带进仓。
