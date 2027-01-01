# 调度桥：多账号并行生成（可选，默认关）

只有一个账号、或没有能调度的账号时什么都不用做：生成全在本机
照常跑，功能一样不少，不用为了它多注册账号。只有已经有多个
自己的账号互联、想让生图/生视频/唱歌并行快一点时才需要它。

本地形态：只写本地文件队列，不联网、不存凭证。选号记账在
[`../generation_dispatch.py`](../generation_dispatch.py)，队列与派活在
[`../dispatch_bridge.py`](../dispatch_bridge.py)。

## 怎么开

跟智能体说一声「并行生成开/关」即可改配置，不设菜单入口。
配置都在 `data/` 下、0600、不入仓：

- `data/generation_dispatch.json`：`enabled` 开关、`peers` 其他账号
  名字列表（可增删，2 个、3 个、更多都行；空列表就是本机跑）、
  `capacity` 每类同时几件（默认生图/生视频/唱歌各 1）。
- `data/dispatch_bridge.json`：`{"peers": {"<其他号名>": "<连接id>"},
  "relay_board": "<传话板 slug>", "file_board": "<文件交换板 slug>"}`。
  传话板和文件交换板是主号主持、其他号可用的共享 Space（传话板
  只管生成任务认领/完成，文件板只管成品文件，两板不混用）。
  配了板全程不用批文件；没配板退回连接消息派活+附件回成品，
  每件成品要主人在主聊天点接受。没有其他账号就不用配。

## 选号规则

- 内置生成（`kind=builtin`）优先派其他号，不吃主号额度，
  都满才回主号；本地生成（`kind=local`）谁空闲谁跑，
  主号同类满了派空闲号，都满回主号排队。
- 本地模型各号各装一份，内置额度各号各一份；协调对话耗少量
  token，生成本身本地跑不耗额度。私事与凭证不进任务队列和
  文件交换。
- 派出去的任务登记防重复，成品回主号、由主号发回原群；
  等待提示照常发。对方失败或超时就回退主号生成，
  不让群友等没下文。

## 派活链路

群 hook worker 通常没有给其他账号发消息的入口，选了其他号也
喊不动，只能回退主号。调度桥补这一环：

1. 群 worker 先发等待提示，再跑
   `dispatch_bridge.py enqueue --type image|video|sing
   --kind builtin|local --title <简述> --prompt-file <提示词文件>
   --reply-to <原消息id> --caption <配文>`。
   回 `account=main` 就本机生成；回 `queued=true` 就已入队
   （`data/dispatch_queue/pending/<task_id>.json`），释放慢任务
   后结束本轮，不要自己生成、不要 finish。
2. 主号 hook 每 5 秒跑 `dispatch_bridge.py hook-check`，
   有新任务才唤醒主号 worker（同批不重复唤醒）；worker
   `claim-next` 原子领一件（防重复领），跑
   `board-payload --id <task_id>` 把任务写到传话板，再跑
   `notify-text --id <task_id>` 只发一句短通知给对应账号
   （不带提示词、不带附件，不用批文件）。
3. 对方在传话板认领（已被认领就别做），按提示词生成，
   成品上传文件交换板（文件名带 task_id 前缀、备注写 task_id），
   在传话板标完成填文件板文件 id，再发一句短消息回主号连接
   （只带 task_id 和文件 id，不发附件）。主号从文件板取成品
   （`getFileContent` 按 id 取本体），按任务里的 reply 信息
   发回原群，`board-complete --id <task_id> --file-id <id>` 收尾；
   对方失败或 claimed 超时（默认 20 分钟，`reap` 回收）就
   `fail --id <task_id>` 回原任务，主号自己生成发回原群。
   注意文件板取本体是 base64 返回进智能体上下文：图片/语音
   这类几百 KB 的成品没问题，几十 MB 的大文件别走这条，
   仍走连接附件整包（要批一次）或先压缩。
4. 调度关时 enqueue 永远回 main、不写队列，单机照常。

直接在主聊天派活（不经群 worker）时可只用选号记账：
`generation_dispatch.py decide --type image|video|sing
--kind builtin|local --title <简述>` 选号登记，完成后
`finish --id <task_id>` 释放，失败 `finish --ok 0` 回
`fallback=main`。30 分钟未 finish 自动释放防死锁。

## 自测

```text
python3 ../generation_dispatch.py selftest
python3 ../dispatch_bridge.py selftest
```
