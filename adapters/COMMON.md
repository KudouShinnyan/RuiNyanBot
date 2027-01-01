# 适配器共享口径

QQ 官方 / Telegram / Discord / OneBot（http、ws、reverse-ws）适配器
共同遵守的口径。**运行位置**：有智能体的内置机器（如 Muse
的 VM）就用内置机器跑桥接，不用另买服务器；常驻进程 +
看门狗/自启保持长连接，凭证放本地私有 config（0600）不入仓。
QQ 官方 WebSocket 网关与 Telegram 长轮询都是主动向外连，
不用公网地址/回调；只有 QQ webhook 模式需要公网 HTTPS。
各适配器代码里都有对应的 `ASYNC_COMMANDS` 名单、
`wait_hint_text`、`bilibili_action` 与投递日志实现，改口径时同步改。

## 指令转发

- 只转发 `/`、`#` 指令或配置的关键词，其余消息不劫持闲聊
  （Discord @ 机器人、按钮回调等平台明确触发的除外）。
- 正文里的 @ 一律改昵称显示：机器人自己的删掉，已知昵称换
  `@昵称`，未知保留 `@某人`（OneBot 的 QQ 号可读，未知显示
  `@QQ号`），不把平台原始 ID 留在正文里。
- 引用消息与附件透传给核心：走下面的「上下文契约」。QQ 官方
  群事件的引用正文在 `msg_elements`
  的 `message_type=103` 元素里、`ref_msg_idx` 在
  `message_scene.ext`，没有 `message_reference.content`；
  拼给大脑时把「[引用 某人：原文]」放在本条问题前面先认
  引用再答，平台没给正文就按本地消息索引（入站时存
  `msg_idx`→昵称/原文）找回，查不到明说看不到被引原文、
  请对方发出来，不要把「能用吗」这类问题理解成问机器人
  在不在，更不要装懂。
- 猜引用分层（一般只对 QQ 官方 Bot 生效）：平台能直接给
  引用原文/附件的（Telegram `reply_to_message`、Discord
  `referenced_message`、正常 QQ 号/OneBot 能取到被引消息的）
  直接看、标来源 `source=quoted`，不要猜；本地索引按消息
  ID 精确对上的也算直接关联。实在拿不到（QQ 官方引用不带
  原图等）才推测关联，交代依据与置信，候选全对不上才请
  对方直接发图。
- 批准群/频道白名单（全部适配器默认关）：未批准的群/频道消息
  直接丢弃、不回复；白名单为空 = 没有批准群/频道、群消息全部
  无视，填了才服务对应群（QQ 官方 `group_whitelist`、Telegram
  `chat_whitelist`、Discord `channel_whitelist`、OneBot 三形态
  `group_whitelist`、NoneBot `RUIMIAO_APPROVED_GROUPS`）。
  私聊口径统一：QQ 官方/OneBot（三形态）/NoneBot 私聊只
  主人+信任+显式 `private_whitelist`（NoneBot
  `RUIMIAO_TRUSTED_IDS`/`RUIMIAO_PRIVATE_WHITELIST`），其余全
  丢弃，`private_whitelist` 空不再全放行；Telegram 主人+信任
  自由对话、普通人只走秒回指令（含 callback 私聊门卫）；
  Discord DM 只主人/管理员/信任名单；webhook 靠 secret 必填，
  secret 持有者即受信（能冒充任意 user_id 发指令，secret 只给
  可信调用方、不要发进群/公开仓）。
- 未批准群登记：被拉进新群/新服务器、或在未批准处明确找
  机器人（@机器人/斜杠、callback 等显式调用）调共享登记
  （`core/owner_ops.register_group`，带 platform+adapter+群键+
  群名），群里安静不回复。Discord 例外收紧：已批准服务器
  （已有批准频道）的其他未批准频道里普通说话不登记（如介绍
  频道打招呼），只有 @/显式调用、或整个服务器还没有批准
  频道（新服务器）才登记；被移出群不登记。
  同群通知 1 小时节流，拒绝后 7 天
  抑制期。批准即时生效：适配器每次判定查配置白名单∪账本
  approved（`group_approvals_file` 配置化，默认
  `core/data/group_approvals.json`），不用重启。通知出口
  `owner_notify.json` 配置化，默认空=不通知（结果带
  `notify_status=not_configured`）；各适配器 `--notify-owner`
  从 stdin 读正文发主人私信，可作通知命令。webhook 无群概念，
  不登记。

## 上下文契约（适配器 -> 核心）

单一定义处 `core/context_contract.py`：字段清单、取值枚举、
归一函数都在那里，适配器与核心不许自创一套。适配器用
`build_context()` 组 dict，经环境变量 `RUIMIAO_CONTEXT`（JSON）
交给核心入口 `core/ruimiao_plugin.py`（`--serve` 也可放请求
`context` 字段）；核心归一后拼 dispatch 的 ctx，platform/语言/
主人/群类型/引用/附件不再恒默认 QQ/中文/非主人。

- `platform` 枚举：`qq`（官方 Bot 与 OneBot 登录端都是 qq，
  靠 `adapter` 区分 qq-official/onebot-http/onebot-ws/
  onebot-reverse-ws/nonebot）、`tg`、`dc`、`wechat`、`webhook`。
  旧写法（telegram/discord/qq-official 等）归一时映射到枚举。
- `group_kind`：`acg`（原神/星铁套）/`wos`（寒霜/无尽套）/
  `c2c`（私聊）/`group`。配置 `group_kinds{群键:类型}` 优先，
  其次 `default_group_kind`（Discord 默认 wos、其余 acg），
  私聊恒 c2c。寒霜路由/菜单裁剪靠它。
- `menu_lang`：`zh`/`zh-tw`/`ja`/`en`，配置 `default_language`
  （Discord 默认 ja、其余 zh）；`trigger_lang` 为触发语种证据。
- `is_owner` 按配置 `owner_ids` 判，未配退 `admin_ids`（老配置
  只有一份主人/管理员名单时兼容）；`is_admin`/`is_trusted`
  同理透传。主人专属功能靠它，不靠昵称。
- `has_quote`/`quoted_text`/`quoted_name`/`quoted`、
  `attachments[{type,filename,url,path,size,content_type,file_id}]`
  （引用附件并入）、`mentions[{uid,name,raw_id,bot,owner}]`、
  `image_path`/`image_url`（首图派生）都在契约里，改图/搜图/
  认引用靠它。
- 隔离自测：各适配器 `--selftest` 模拟入站断言 ctx 的
  platform/lang/is_owner/引用/附件；核心入口 context 带
  `debug_ctx: true` 时结果回 `_ctx` 归一摘要供断言。

## 秒回追问状态

共享实现 `core/prompt_state.py`，各适配器共用：核心无参指令
回 `prompt_cmd`（如 `/面板` 无参）时按「群键+发送者」存
10 分钟（`prompt_state_file`，运行时文件不入仓）；下一条
不带斜杠/@ 且像答案（校验表 `valid_answer`，如面板回 UID、
材料回角色名）拼回 `/面板 <答案>` 走秒回；取消词清状态回
「好，取消了。」；带 @ 的说法清状态走 AI 思考、不被追问
模板吞；新斜杠指令取代旧追问；不像答案的闲聊不劫持；
超时失效。`prompt_cmd` 可带空格（如「唱歌 音频」）作前缀。
媒体类追问（转文字/滤镜等）下一条带附件直接处理。

## 慢任务等待提示与异步指令

- 异步指令（`/说`、`/语音回`、`/唱歌`、`/编曲`、`/生图`、
  `/生视频`、`/面板` 等，见各适配器 `ASYNC_COMMANDS`）受理后
  先发等待提示再慢慢做；它们是桥接层已处理名单，**不触发
  「这个功能刚才没响应」类超时误报**。
- 自由说法慢任务（「给某人唱一首」「帮我画一张」「做个视频」等
  明确祈使说法）进 AI 队列/转发核心前，桥接层同样先秒回一句
  按实际任务说的等待提示（在准备唱了/在画啦…，语言跟随对方），
  避免忙时干等几分钟像掉线；只认明确做事说法，提问（「你会
  唱歌吗」）、吐槽、否定和普通闲聊不发。已有提示不重复：斜杠
  指令的 accepted/needs_ai 提示与这条只发一条，入队条目带
  `wait_hint_sent` 标记时 worker 不再发通用等待提示，歌词/阶段
  说明可单独发或并入完成提示。
- 不能/不确定能主动发言的 QQ 群，等待提示多一句：
  「要是等太久还没发出来就是回复窗口过了，再 @ 我一下就行。」
  不写「超过一小时」之类夸张时长。能主动发言的群/平台不带这句。
- 多图/连发多请求多成品：全部生成完**一次** `send-images`
  （重复 `--file`）发完，禁止逐张 `send-image`——第一张会消费
  全部合并的 reply id，第二张报 message id not in queue 卡住。
  发送确定失败（不在队列/被动名额或窗口过期/主动发言被拒）的
  成品自动进本地补发队列（24 小时过期、`send_uncertain` 不入队
  防双发）；下次同群有人 @ 时桥接层自动用新 msg_id 被动补发，
  多图一次发完（名额不够走 Markdown 一条），pending 同时带
  `deferred_media` 兜底说明。发送返回 `deferred:true` 时不要
  重复生成、不要当场硬补，等下次 @ 自动补发。
- 回复慢/被催时按实际情况提一句正在忙什么（如在加新功能、
  唱歌渲染、生图排队、查参考图），不套「稍等一下」空话、
  不编造没在做的事；不确定就只说手头这件。忙完自然接上
  原话题，不反复道歉。私事类忙碌只含糊说「在处理别的事」，
  不透露细节。
- 私信唱歌/语音投递：`sing_queue` 条目必须带 `group_kind`
  （群 `group`/`wos`、私信 `c2c`），各桥消费时批准频道照常
  白名单校验，`c2c` 私信放行发回原私信频道，不要只按批准
  频道过滤把私信条目永远卡在队列。Discord 原生斜杠要在私信
  可见须注册**全局**命令且 `contexts: [0, 1]`（服务器+私信），
  guild 命令私信里不出现；全局注册后清掉 guild 同名命令防重复，
  handler 对无 `guild_id` 的私信按 `group_kind: "c2c"` 放行，
  未批准服务器频道仍拦截。
- 信任名单私信三桥放行（按接入能力，认账号哈希/跨平台绑定不认
  昵称，名单存本地私有配置不入仓）：Telegram 信任名单私聊入队、
  可主动私信（对方先点开私聊/`/start` 开通道，没开明说需先 start）；
  Discord 信任名单 DM 入队、可主动 DM；QQ 登录端/夺舍可私信信任
  名单；QQ 官方Bot 受平台限制明说——没私聊过机器人的群成员拿不到
  user_openid 主动私信不了（信任名单也一样，得先私聊机器人开通道），
  「桥私聊只接主人」只在接入官方Bot时用，不套到 TG/DC。非主人非
  信任私聊只走秒回指令、不进 AI 队列防刷，不主动私信。
- 慢任务队列清理：claim-release 标 slow 的条目，投递走主动发送
  （不带 reply id）时发送路径不会自动清条目，结案后必须显式
  dismiss 标记完成（唱歌 finish_job 已按 msg_id 清）。dismiss 须
  放行 slow / slow_reclaimed 条目，普通 @/主人条目仍不可 dismiss
  防静默丢弃。回收重派前先核查是否已送达，已送达 dismiss 清理、
  不要再 claim-release；回收次数设上限（2 次）防无限唤醒。

## 群回复合并 claim 租约

参考实现：`core/claim_queue.py`（单一实现，桥接/守护共用，
不要各写一套）。`ClaimQueue` 类或 CLI
（`--data-dir <dir> enqueue|pending|claim-release|check-send|
dismiss|complete|sweep`，输出一行 JSON）；隔离自测
`python3 core/claim_queue.py claim-sim`（只用临时目录）覆盖
双发拦截、孤儿回收与节流、并行分组、慢任务释放、积压唤醒、
回收上限。队列文件 `claim_queue.json` 是运行时状态不入仓。

智能体模式下同一群/频道/私聊同时只让一个 worker 思考：`pending`
时按群/频道 claim 全部非 slow 条目并返回 token，后到的 worker 看到
busy 安静退出；持有者回复前和结束前用 `pending --claim <token>`
收思考期间的新消息合并/排队。组合口径：

- Telegram 话题区群 claim 键用 context 的 `claim_key`
  （`chat_id:message_thread_id`，General 无 thread 即纯 chat_id），
  不同话题并行、同一话题串行；入队时把 `claim_key` 与
  `message_thread_id` 一起存，回复原样透传 thread、General 省略
  不填 1。经验全文见 [`telegram/TOPICS.md`](telegram/TOPICS.md)
  （作者暮色小狼，Apache-2.0）。
- 租约 120 秒，带 token 复查 `pending` 会刷新；思考/生成可能超过
  120 秒的先 claim-release（慢任务）或中途复查刷新，别闷头等过期。
  按群/频道 claim、同群串行不同群并行，pending 一次只 claim
  最老的一组，其余留给并行 worker。
- 守护巡检（约每 10 秒）回收租约过期但条目还在队列的孤儿 claim：
  删掉过期 claim 并重写队列文件触发 hook 唤醒新 worker 接手；给
  条目打唤醒标记节流，孤儿 45 秒重唤醒，不刷唤醒。
  未过期 claim 不动，不误抢活 worker。
- 发送侧归属校验：所有带 `--reply-to` 的发送都带
  `--claim <token>`。条目已被新 token 活 claim（原 worker 租约
  过期迟到）时发送被拦下、返回 `claim_lost` 不发送，防双发；
  worker 收到 `claim_lost` 安静退出，不要重发也不要换 id 重试。
  不带 token 的发送不校验（兼容旧 worker/脚本的正常发送）；
  claim-release 后的 slow 条目不校验，原 worker 生成完照常发送。
  放行时刷新/补上发送者的 claim，防发送途中租约过期被抢；
  租约过期但还没人接手的条目放行并重新 claim 给发送者，不丢回复。
- slow_task 超时回收不变：超过 20 分钟未发出取消 slow 标记重新
  可 claim 并重写队列唤醒，回收次数设上限防无限唤醒；带
  slow_reclaimed 的条目先确认没发过再重新生成/发送。
- 隔离自测：`core/claim_queue.py claim-sim`（只用临时目录）
  覆盖孤儿过期回收唤醒与节流、未过期不误抢、迟到发送被拦
  （claim_lost）、slow/无 token 发送不误拦、slow 回收上限、
  同组串行不同组并行、慢任务释放不堵文字。
- 独立触发的回怼/watch 类条目（如盯作息查房）用独立 claim
  key，不与同群 @ 消息同批合并：同批时 worker 只回 @ 那条就
  退出会把 watch 条目拖到租约过期才回收。watch 不吃普通
  ambient 插话冷却（由它自己的冷却管，身份认账号标识哈希
  不认昵称，昵称改了照样认、冒充昵称不触发；骂别人/自嘲
  安静）。无活 claim 覆盖又压了 25 秒以上的条目（漏唤醒
  兜底），守护巡检主动重写队列唤醒，之后按 45 秒节流。

## 重连/重启退避（防限频打成封禁）

- 固定间隔死循环重连是禁忌：网关重连用指数退避
  （5→10→20→…→300 秒封顶带抖动），Telegram 长轮询恢复要快
  用 1→2→4→8→16→30 秒封顶（细节见 Telegram 适配器 README
  「可靠性口径」）；平台给了 `retry_after` 就按它等；连通
  （READY/轮询成功）后才清零。
- 凭证/token 落盘缓存跨重启复用（0600、不入仓），取 token
  失败也退避且失败状态落盘，进程被看门狗重启不会立刻再撞
  接口；凭证无效/被封这类致命错误长冷却并停手查后台，
  不要反复重启试探。
- 看门狗重启限频：成熟档同渠道最小间隔 3 分钟、30 分钟内
  最多 3 次（`tools/watchdog` 内置）。QQ 新机器人首次 READY
  起 72 小时走新号慢档（一套机制按年龄选参数、巡检不变、
  TG/DC 不分档），理由与参数表只在 QQ 适配器 README「防封」
  一节写。

## 健康契约（--health）

单一契约：QQ/Discord/Telegram 适配器 `--health` 只读本地状态
文件、不联网不取 token，stdout 末行 JSON 恒含
`{bound, gateway_connected, connected, daemon_heartbeat_age_secs,
disconnected_age_secs, last_event_age_secs, api_base, mode}`
（定义在 `core/context_contract.health_payload`）。状态原子写
0600：QQ READY/RESUMED/心跳/断线、Discord ready/resumed/
disconnect+周期心跳、Telegram 把 health.json 翻译成契约字段。
看门狗判定：`ok = bound and gateway_connected and
daemon_heartbeat_age_secs is not None and age < hb_max`
（0 秒合法）；QQ 沙箱恢复后 `api_base` 不含 sandbox 才算 ok。
QQ 沙箱回落：正式环境拿 gateway 失败回落
`sandbox.api.sgroup.qq.com`（致命 token 错误 100007 不回落），
沙箱超 1 小时先切正式重试、失败再回落，状态文件 0600 不入仓，
`--health` 输出当前 `api_base`。QQ 主动发言学习：
`proactive_state_file` 记每群 ok/no/unknown，只有真主动发送
（不带 msg_id）按结果学习（40034105 记 no），手填
`proactive_groups` 作种子，被动回复成功不记 ok；等待提示剥
回复窗口句查学习状态。

## 投递不重不丢

- 入站去重：`core/inbound_seen.SeenStore`（cap 2000、TTL 7 天），
  key=sha256(adapter|event|group|msg_id)[:32] 只存哈希不存原始
  id/正文；过白名单/门卫后、进核心前 `check_and_mark`，处理
  失败 `unmark` 可重放。各适配器 `seen_file` 配置。
- 出站 dedup key 单一格式
  `{adapter}:{kind}:{group}:{inbound_id}:{chunk}:{sha256(content)[:16]}`
  （`context_contract.dedup_key`）；QQ msg_seq 判定重复后再分配，
  不进 key。图片/语音/文件 key 同样带入站 id。
- 每次发送结果记 `delivery_log.jsonl`（含平台 `message_id`），
  供核查是否送达、撤重复；索引封顶 5000、坏行跳过。
- 发送异常分两类：平台明确拒绝（HTTP 错误、ok=false 等，确认
  没送达）才重试；网络超时/断线等结果不明的不盲目重发，先查
  投递日志确认没送达再发。宁可慢一点，不要发两条一样的。

## B站链接解析

- **自动解析默认关闭**（QQ/Discord/OneBot 同口径，Telegram
  本无自动触发也同此口径）：群里随手发的 B站链接不自动解析，
  半截解析比不解析更讨厌。
- 显式 `/B站解析 链接` 才解析；**解析失败必须回失败说明**，
  不许只发等待提示没下文。
- 按群开关保留：主人/管理员 `/B站解析 开/关/状态` 控制本群
  自动解析（`admin_ids` 配置，状态存 `bilibili_switches.json`）。

## 凭证与脱敏

- 真凭证只放本地 `config.json`（已被 .gitignore 挡住）或环境
  变量，永不提交；示例一律 `YOUR_...` 占位符。
- 投递日志、开关状态、offset 等运行时文件不进仓库。

## 引用触发与生视频分工

- 引用机器人自己的消息、或引用带 @机器人/机器人名字的消息，
  即使当前消息没带 @ 也触发回复（QQ/TG/DC 同口径），不受
  ambient 插话冷却限制；引用普通群友消息不触发。
- 「生视频/做个视频/让图动起来」默认走 AI 生视频，不默认
  改成本地动态漫；只有明确说「动态漫」才走动态漫现编。
  AI 生视频被渠道限制拦下也不要悄悄拿动态漫顶替。动态漫脚本为 `core/motion_comic.py`（旧 `core/manju.py` 只作兼容转发）。
- 创作菜单三级：音乐 / 语音 / 图像视频 / 处理工具，文案
  类留在整活（按使用意图分，不按产出形式分）。
- 唱歌默认发语音条；索取音频文件走 `/唱歌 音频`（带伴奏追问干声/伴奏/混音，没伴奏直接发干声）。默认/回退音源在专属私聊 `/音源设置` 维护（出厂默认绮萱可商用、回退 CHiAKi，指定的人可看、主人改，私聊自然语言；默认可设非商用，回退只能可商用）。默认可商用时索取直接发原文件；默认非商用且没点名唱的歌（及已移除浅律旧存档）索取音频才回退，配置手填无效回退自动改用第一个可商用音源不随机；索取时给30秒（`fallback_pick_seconds`）回音源名挑选，超时按默认回退音源重渲；索取工程只改音源名为回退音源不重渲，伴奏轨不回退；显式点名的非商用音源保留原样。音乐菜单唱歌条目不预写署名，索取音频/工程时按实际音源（回退则按回退音源）写署名，伴奏/MIDI不套音源署名。菜单排版：子分类名只出现一次（如 `/音乐（9）`），长描述换行缩进、描述不重复指令名。追问状态 `prompt_cmd` 可带空格（如「唱歌 音频」），桥接拼回时用它本身作指令前缀，答案认形态词或回退音源名。斜杠后带空格也认（「/ 唱歌」「/ 唱歌 江南」同「/唱歌」）。追问状态下带 @ 的消息走 AI 思考、不被追问模板当参数吞（状态清掉），普通回复才走模板追问。

- `/唱歌 换音源`（繁体 `/唱歌 換音源`、日文 `/歌う 音源切替`、英文 `/sing voicebank`）回音源列表：按现行音源表标当前默认与商用/非商用，进 10 分钟追问，直接回音源名或「音源名 主题」「音源名 带伴奏 主题」接着唱，不加斜杠不用 @，列表本身不吃冷却；只有参数恰好是换音源类词才走列表，带主题的正常点歌（如 `/唱歌 换音源之歌`）不劫持、照常当主题唱。
- 为群成员写歌/整活先认梗：成员有固定梗图/口头禅的，歌词副歌必须带上梗图原句，漏了就是没抓住梗（具体人名、梗图与原句存本地私有上下文/头像库存，公开仓只写通用规则、不写具体某人）。旧 Bot 下线类整活梗同理：按「旧 Bot 没登下线、群友老找它、主人整活说被他杀了」编，不要编成真人悲情故事、不要真血腥；具体 Bot 名与群友名只存本地私有上下文。
- 不存在的斜杠指令安静不报错、不进 AI 队列（群里常有其他 bot 的指令，带其他 bot 后缀的如 `/startgame@werewolfbot` 更要直接吞掉不抢话）。
