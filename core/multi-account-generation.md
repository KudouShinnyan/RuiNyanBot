# 多账号并行生成调度（可选，默认关）

这页是可选增强，默认关。只有一个账号、或没有能调度的账号时，
什么都不用做：生成全在本机照常跑，功能一样不少，不缺任何东西，
也不用为了它多注册账号。只有已经有多个自己的账号互联、
想让生成并行快一点时，才需要往下看。

## 怎么开

跟智能体说一声「并行生成开/关」即可改配置，不设菜单入口。
默认关，配置在 `data/generation_dispatch.json`（0600，不入仓）：
`peers` 填其他账号的名字列表，可增删，2 个、3 个、更多都行；
空列表就是只有主号、本机跑。

## 调度规则

- 生成前跑 `generation_dispatch.py decide --type image|video|sing --kind builtin|local --title <简述>`。
- 内置生成（kind=builtin）优先派其他号，不吃主号额度，
  两边都满才回主号；本地生成（kind=local）谁空闲谁跑，
  主号同类任务满了（默认每类同时 1 件）派空闲号，都满回主号排队。
- 派出去的任务在共享任务板登记防重复，成品走共享文件交换回主号，
  由主号发回原群；等待提示照常发，不让群友干等没下文。
- 完成后 `generation_dispatch.py finish --id <task_id>` 释放；
  对方失败 `finish --ok 0`，回退主号生成。

## 调度桥（群 worker 喊不动其他号时）

群 hook worker 通常没有给其他账号发消息的入口，decide 派了其他号
也喊不动，只能回退主号。调度桥补这一环，本地文件队列形态，
不联网、不存凭证：

1. 群 worker 先发等待提示，再跑
   `dispatch_bridge.py enqueue --type image|video|sing --kind builtin|local
   --title <简述> --prompt-file <提示词文件> --reply-to <原消息id>
   --caption <配文>`。回 `account=main` 就本机生成；
   回 `queued=true` 就已入队，释放慢任务后结束本轮，
   不要自己生成、不要 finish。
2. 主号 hook 每 5 秒跑 `dispatch_bridge.py hook-check`，
   有新任务才唤醒主号 worker（同批不重复唤醒）；
   worker `claim-next` 原子领一件（防重复领），按
   `data/dispatch_bridge.json`（0600，不入仓，
   `{"peers": {"<其他号名>": "<连接id>"}}`）里的连接派给对应账号。
3. 成品回主号后按任务里的 reply 信息发回原群，
   `dispatch_bridge.py complete --id <task_id>`；
   对方失败或 claimed 超时（默认 20 分钟，`reap` 回收）就
   `fail --id <task_id>`，回原任务，主号自己生成发回原群，
   不让群友等没下文。
4. 调度关时 enqueue 永远回 main、不写队列，单机照常；
   没有其他账号就不用配 dispatch_bridge.json，功能不少。
- 本地生图/生视频/唱歌渲染和内置生图/生视频都走同一套选号；
  本地模型各号各装一份，内置额度各号各一份。
- 私事与凭证不进任务板和文件交换；协调对话本身耗少量 token，
  生成本身本地跑不耗额度。

## 自测

`python3 generation_dispatch.py selftest`
`python3 dispatch_bridge.py selftest`
