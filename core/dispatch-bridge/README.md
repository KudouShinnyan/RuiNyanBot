# 调度桥：多账号并行生成（可选，默认关）

只有一个账号、或没有能调度的账号时什么都不用做：生成全在本机
照常跑，功能一样不少，不用为了它多注册账号。只有已经有多个
自己的账号互联、想让生图/生视频/唱歌并行快一点时才需要它。

本地形态：只写本地文件队列，不联网、不存凭证。选号记账在
[`../generation_dispatch.py`](../generation_dispatch.py)，队列与派活在
[`../dispatch_bridge.py`](../dispatch_bridge.py)。

## 怎么开

跟智能体说一声即可改配置，不设菜单入口：主聊天说一声、或主人私聊
`/生成设置` 说「优先备用号」「优先2号」「优先3号」「优先2号3号」
「优先主号2号」「调度关」（备用号统称其他账号按 peers 顺序；
可列单个或多个，顺序即优先级，没列的只在列的都忙/不通/失败时兜底），
都写进下面配置文件，不临时定义、不写死派哪边。
配置都在 `data/` 下、0600、不入仓：

- `data/generation_dispatch.json`：`enabled` 开关、`priority` 优先号
  （留空=默认顺序；有序列表如 `["backup","third"]`，顺序即优先级，没列的只兜底）、`peers` 其他账号
  名字列表（可增删，2 个、3 个、更多都行；空列表就是本机跑）、
  `capacity` 每类同时几件（默认生图/生视频/唱歌各 1）。
- `data/dispatch_bridge.json`：`{"peers": {"<其他号名>": "<连接id>"},
  "relay_board": "<传话板 slug>", "file_board": "<文件交换板 slug>"}`。
  传话板和文件交换板是主号主持、其他号可用的共享 Space（传话板
  只管生成任务认领/完成，文件板只管成品文件，两板不混用）。
  没配板退回连接消息派活+附件回成品，每件成品要主人在
  主聊天点接受。没有其他账号就不用配。
  实测限制（2027-01-01）：传话板写任务/认领/标状态全通，
  但其他号往主号主持的文件板传成品时，`$file` 文件直传只许
  用在自己主持的 Space 上，对他人 Space 只能 base64 直传，
  几百 KB 的图片 base64 转写不可靠。所以文件板回成品目前
  只适合小文件；图片/视频成品要么仍走连接附件（批一次），
  要么等文件板支持分段追加上传/peer Space 支持 $file。
  传话板本身的价值是任务/认领/状态/失败回退有据可查、
  不靠聊天记录传话。

## 选号规则

- 配了 `priority` 时两种生成都按列表顺序派（如主号每周额度
  没剩时优先备用号），没列的号只在列的都忙/不通/失败时补上
  兜底，不参与正常优先级。
  没配时：内置生成（`kind=builtin`）优先派其他号，不吃主号额度，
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
   注意双向都是 base64 进智能体上下文：对方上传和主号取回
   都要转写，只适合小文件；图片成品实测 367KB 就卡在上传
   这一步（见上实测限制），别硬转写。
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

## MQTT 中继（日常主力，传话板兜底）

跨账号指令会触发安全确认、附件要批文件；共享板本地脚本监听不了，
智能体定时看板又耗额度。MQTT 中继绕开这三样：几只桥都主动连出
到同一 broker（如路由器上 mosquitto，RuiNyanRouter 的 MQTT 工具
管理账号），任务和成品都走 broker 分块转发，路由器不存文件，
全程不用点不用批。传话板/出件板保留作 broker 挂了时兜底，
不定时看板。

只有两个文件：主号侧 `dispatch_bridge.py`（协议核心也在里面），
生成侧 `relay_worker.py` import 它。纯标准库 MQTT 3.1.1 客户端，
不用装 paho；支持经 HTTP CONNECT/SOCKS5 代理连 broker
（机器 Tailscale 只出不进时走运行时代理）。

协议（主题前缀可配，默认 `ruinyan/dispatch`）：

- `<prefix>/task/<peer>` 主号→生成侧任务 JSON（QoS1）
- `<prefix>/result/<task_id>/meta` 成品元数据（名/大小/sha256/块数）
- `<prefix>/result/<task_id>/<i>` 成品第 i 块原始字节（256KB/块，
  流水线发不逐块等确认）
- `<prefix>/heartbeat/<peer>` 生成侧心跳（保留消息看在线）
- `<prefix>/fail/<task_id>` 生成侧失败原因

主号收齐拼好对 sha256，哈希不对/失败/超时回退主号生成；
taskId 去重，生成侧重复任务不重生成。

配置（本地 0600 不入仓，仓里只有占位）：主号
`data/dispatch_bridge.json` 加 `"relay": "mqtt"` 与
`"mqtt": {"enabled": true, "host": "<broker地址>", "port": 1883,
"username": "<账号>", "password": "<密码>",
"prefix": "ruinyan/dispatch", "socks5": "http://<代理主机>:3130"}`；
没填默认关、本机生成照常。生成侧 `relay_worker.json`：
`{"peer": "<本号名>", "mqtt": {...同上...}, "inbox_mode": true}`，
跑 `relay_worker.py run` 常驻监听。`inbox_mode` 时任务落
`data/relay_inbox/<task_id>.json` 唤醒智能体生成（内置生图等
脚本调不了的走这条），成品写 `data/relay_outbox/<task_id>.bin`
脚本自动分块回传；配 `generate_cmd` 则脚本直接生成。

主号派活：`dispatch_bridge.py mqtt-roundtrip --id <task_id>
--out <成品路径>` 先订阅成品再派任务，收齐落盘；
`mqtt-peers` 看哪些 peer 在线。成品回主号后由主号发回原群，
三桥（QQ/TG/DC）只接任务进来和成品发回两个口，协议一份。

### 通用配置例子（照抄改密码就能用）

命名约定与 RuiNyanRouter MQTT 工具预设对齐：broker 账号
`ruinyan-dispatch`、主题前缀 `ruinyan/dispatch`、端口 1883；
peer 名自定（`peer1`、`peer2`…），不写死任何具体账号。
在路由器 MQTT 卡账号列表里加账号 `ruinyan-dispatch` 设个密码，
下面两份配置填同一套账号密码即可。

主号 `data/dispatch_bridge.json`：

```json
{
  "relay": "mqtt",
  "peers": {"peer1": "<peer1 的连接id, 只走板兜底时才需要>"},
  "relay_board": "<传话板 slug, 兜底用可留空>",
  "file_board": "<文件交换板 slug, 兜底用可留空>",
  "mqtt": {
    "enabled": true,
    "host": "<broker 地址, 如路由器局域网 IP 或 tailnet IP>",
    "port": 1883,
    "username": "ruinyan-dispatch",
    "password": "ruinyan",
    "prefix": "ruinyan/dispatch",
    "socks5": ""
  }
}
```

生成侧每台一份 `relay_worker.json`（peer 名各填自己的）：

```json
{
  "peer": "peer1",
  "inbox_mode": true,
  "mqtt": {
    "host": "<broker 地址>",
    "port": 1883,
    "username": "ruinyan-dispatch",
    "password": "ruinyan",
    "prefix": "ruinyan/dispatch",
    "socks5": ""
  }
}
```

`socks5` 直连 broker 留空；机器只能经代理连出时填
`http://<代理主机>:3130`（HTTP CONNECT）或 `127.0.0.1:1080`
（SOCKS5）。真实密码只进本地 0600 配置，不入仓不发聊天。
生成侧把 `dispatch_bridge.py` 与 `relay_worker.py` 放同一目录，
`python3 relay_worker.py run` 常驻即可。
