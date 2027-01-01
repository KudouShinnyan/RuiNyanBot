# QQ 官方机器人适配器

走 QQ 官方机器人开放平台（q.qq.com），两种收事件方式任选，
发送走官方 HTTP API。共享口径（等待提示、投递不重不丢、B站
默认不自动解析、异步指令名单）见 [`../COMMON.md`](../COMMON.md)。

## 两种收事件方式

| 方式 | 配置 | 依赖 | 适合 |
|---|---|---|---|
| WebSocket 网关 | `mode: "websocket"` | `pip install websockets` | 不想暴露端口/没公网（内置机器首选，不用买服务器） |
| webhook 回调 | `mode: "webhook"` | 纯标准库 | 有公网 HTTPS 回调地址（自托管可选） |

webhook 的回调地址校验（op=13）与事件签名按官方口径做
Ed25519（种子 = AppSecret 重复填充/截断到 32 字节），适配器
内置纯 Python 实现。WS 网关走 `GET /gateway/bot` +
Identify/心跳/Resume，断线自动重连；缺 websockets 库时如实
报错提示安装，不假装能跑。

## 照着做

1. 在 q.qq.com 建机器人，开通群聊与单聊场景；在机器人资料卡
   按需开「获取群内全部消息」与「主动发言」（不开则只能收到
   @ 消息、只能被动回复）。
2. 拿凭证优先扫码绑定（不用手动抄 AppSecret、不经聊天）：
   `node qq_bind.mjs qrcode` 生成绑定链接（存
   `bind_qr_url.txt`，只给主人本人看），主人手机 QQ 扫码选
   机器人，再跑 `node qq_bind.mjs bind-wait` 等确认。本地生成
   AES-256 密钥，AppSecret 加密返回、本地解密存
   `credentials.json`（0600），适配器自动读它（config 没填
   凭证时兜底，owner 自动进 `admin_ids`）。
   手动填也行：`cp config.example.json config.json` 填
   `app_id` / `app_secret`（或环境变量 `QQ_BOT_APP_ID` /
   `QQ_BOT_APP_SECRET`）。再填 `bot_openid`、
   `group_whitelist`（批准群的 group_openid，生产必填，
   未批准群直接丢弃）。**凭证不要提交到仓库**（config.json
   与 credentials.json 已被 .gitignore 挡住）。
3. 选收事件方式：
   - websocket（推荐，智能体/内置机器先看这条）：
     `pip install websockets` 后把 `mode` 改成 `"websocket"`
     再运行，主动连官方网关，不需要公网地址。有智能体的
     内置机器（如 Muse 的 VM）直接在内置机器上常驻
     运行即可，不用另买服务器；
   - webhook（自托管可选）：`python3 forward_qq_official.py`，
     把监听端口用反向代理/隧道暴露成公网 HTTPS，填到开放
     平台回调地址。
4. 群里 @ 机器人发 `/菜单` 验证；离线自测：
   `python3 forward_qq_official.py --selftest`

## 发送能力

- **群被动回复**：带触发消息 `msg_id` + 递增 `msg_seq` 去重
  （同一条触发消息回复多次靠 msg_seq 区分）。
- **群发图回复**：先上传媒体（`/v2/groups/{id}/files`）拿
  `file_info`，再 `msg_type=7` 带原 `msg_id` 发图；等待提示
  先发掉后也能这样补发图。
- **私聊（C2C）回复/发图**：`/v2/users/{openid}/...`。
- **主动发言**：不带 `msg_id` 发送（需资料卡开主动发言权限、
  受频次限制；被拒如实报错不反复试）。已确认能主动发言的群
  填 `proactive_groups`，等待提示就不带回复窗口说明；上层/AI 手写提示误带那句时，发送前也会自动剥掉（不能/不确定能主动发言的群保留）。
- **撤回自己发的消息**：`recall_group_message`（官方限约
  2 分钟内，message_id 查投递日志）。
- access_token 落盘缓存（`token_cache.json`，0600、不入仓）、
  提前 60 秒刷新，401 时刷新重试一次；**重启不重新取 token**，
  缓存没过期就直接复用。

## 防封：别拿重启和重连撞接口

教训：有新机器人刚接通那晚被频繁重启、网关断开后每 5 秒重连
并重新取 token，第二天机器人被平台封禁（后台显示「已封禁」，
token 接口回 `code=100007 appid invalid`，不能解封也不能注销）。
**封禁原因没有实锤**，不能断言就是重启/重连密度造成的；下面
这套是降低撞接口密度的保守保险，**不保证不封**。

两档都保留的底线：

- **token 落盘缓存**：适配器已内置，token 存本地 0600 文件跨
  重启复用，过期前 60 秒才刷新；不要每次启动/重连都调
  `getAppAccessToken`。
- **取 token 失败退避**：30→60→120→300→600 秒递增，失败状态
  也落盘（进程被重启也不会立刻再撞）。
- **致命错误停手**：`code=100007`、凭证无效、后台显示封禁
  这类重试也没用的错误，长冷却 1 小时并先去 q.qq.com 后台
  看机器人状态，不要反复重启/重扫码试探，更不要新建机器人
  绕封禁。处理完（或换了凭证）删 `token_cache.json` 再启动。

### 新机器人三天慢档：一套机制按年龄选参数

同一套看门狗 + 适配器代码，只按机器人年龄换参数，不弄两套。
直接用现行机制（判活、token 缓存、失败退避、致命错误停手、
重启预算都在），前 72 小时只把下面几个参数降级改慢，满 72
小时完全恢复现行参数。
巡检频率不变（主看门狗每 1 分钟、备用巡检每 15 分钟，巡检
只看本地健康文件、不访问 QQ 接口，改慢巡检只会晚发现掉线）；
只慢会撞 QQ 接口的动作。Telegram/Discord 不分新旧档。

| 参数 | 新号档（首次 READY 起 72 小时） | 成熟档（满 72 小时后） |
|---|---|---|
| 不健康确认 | 持续不健康 5 分钟才允许看门狗重启（进程直接没了可提前） | 判不健康即可重启 |
| 看门狗重启限频 | 最小间隔 10 分钟、6 小时最多 3 次，超了只报警 | 最小间隔 3 分钟、30 分钟最多 3 次 |
| 网关重连退避 | 30→60→120→300 秒封顶带抖动 | 5→10→20→…→300 秒封顶带抖动 |
| 401 强刷 token 最小间隔 | 5 分钟 | 60 秒 |

代价：前三天真掉线时恢复可能晚 5–10 分钟。换来的是自动重启、
重连、取 token 的密度明显降下来。

怎么做（抄作业照这个顺序）：

1. **新装不用额外操作**：适配器首次启动时还没有
   `token_cache.json`，会自动在同目录写 `qq_age_state.json`
   （0600、不入仓）记 pending；首次成功 READY 时落
   `first_ready_at`，72 小时从那一刻算，不从装好/扫码/失败
   尝试算。webhook 模式没有 READY 事件，首次成功取 token
   视为接通、从那一刻算。状态按 appid 哈希记，换机器人
   重新走新号档，更新程序/重启机器不重置。
2. **手动填凭证的新机器人**：如果先跑过别的工具、已经生成了
   `token_cache.json`，会被当老号。首次启动前先显式登记新号
   （占位 appid 换成自己的，只算哈希存档）：
   `python3 qq_age_profile.py init-new --app-id YOUR_QQ_BOT_APP_ID`
3. **老机器人升级**：首次启动时已有 `token_cache.json` 的，
   自动记 mature、默认成熟档，不打回慢档；无记录的老部署
   也按成熟档。想强制慢档就把 config 的 `qq_age_mode` 设
   `"new"`。
4. **看门狗指向同一份状态文件**：`tools/watchdog` 配置里 QQ
   通道填 `qq_age_state_file`（适配器那份 `qq_age_state.json`
   的路径）与 `qq_age_mode`，两边共用
   `qq_age_profile.py` 同一个档位判断，避免一边新号一边成熟。
   不配这两项的通道（TG/DC）行为不变。
5. **切换**：满 72 小时且 READY 稳定 30 分钟才切成熟档并
   落盘毕业；到点正掉线/退避不立刻切快。重启预算记录跨档
   带过去不清零，只是计数窗口换成熟档参数。
6. **手动档位与状态查看**：config 的 `qq_age_mode` 可设
   `auto`（默认按年龄）| `new` | `mature`，看门狗通道配置
   同名同义，两边要设一致。看当前档和剩余时间：
   `python3 qq_age_profile.py status --app-id YOUR_QQ_BOT_APP_ID`
   （config 填好后也可用 `python3 forward_qq_official.py --qq-age-status`；
   看门狗 `--dry-run` 输出里有 `qq_age` 一段。）
7. **默认关审计**：慢档只是填了 QQ 凭证、机器人真跑起来后
   才生效的保护参数，不是自动巡检开关。没填凭证适配器不
   启动、不会自己记状态；看门狗仍要自己装 timer/cron 才跑，
   拉下仓库不会自己动。
8. 新机器人上线头几天仍要克制：先离线自测、单实例跑稳，
   调试重启攒着改完再重启，别改一行重启一次。慢档挡的是
   自动重启/重连密度，挡不住人手动连环重启。

## 配置项

- `app_id` / `app_secret`：开放平台凭证。
- `mode`：`webhook` | `websocket`；`listen_host`/`listen_port`
  webhook 监听地址；`intents` WS 网关订阅（默认群+C2C）。
- `group_whitelist`：批准群 openid，**空=没有批准群、群消息
  全部无视**（默认关；批准账本 approved 即时生效，未批准群
  首条/GROUP_ADD_ROBOT 登记后安静）；`private_whitelist`：
  显式批准私聊 openid，私聊只主人+信任+此名单，空不全放行。
- `owner_ids` / `trusted_ids`：主人/信任名单 openid（契约
  is_owner/is_trusted；owner_ids 空则退 admin_ids）；
  `owner_union_ids` / `trusted_union_ids`：union_openid 名单，
  member/union 任一命中；`identity_state_file` 学习回填
  （只在已有一项验证通过时学另一项）。qq_bind 扫码 owner
  自动进 owner 名单作种子。
- `--health`：只读健康契约 JSON（不联网不取 token），见
  COMMON.md；`health_file`/`sandbox_state_file` 状态 0600。
  正式拿 gateway 失败回落沙箱（致命 token 错误 100007 不
  回落），沙箱超 1 小时先切正式重试。
- `proactive_state_file`：主动发言学习 ok/no/unknown，只有真
  主动发送按结果学（40034105 记 no），`proactive_groups`
  手填作种子。`seen_file`：入站去重（只存哈希）。
- `group_kinds` / `default_group_kind` / `default_language`：
  群类型（acg/wos，寒霜群填 wos）与菜单语言，见 COMMON.md
  「上下文契约」。`prompt_state_file`：追问状态文件（不入仓）。
- `bot_openid`：机器人自己的 openid（@ 替换删掉自己）；
  `nickname_map`：openid → 昵称，@ 占位符改昵称显示，未知
  显示 `@某人`。
- `admin_ids`：主人/管理员 openid（`/B站解析 开/关/状态`）。
- `qq_age_mode` / `qq_age_state_file`：新机器人三天慢档档位
  （`auto`|`new`|`mature`）与首次 READY 状态文件，见上「防封」。
- `bilibili_auto_parse`：B站链接自动解析，**默认关**；显式
  `/B站解析 链接` 才解析，失败回失败说明（见 COMMON.md）。
- `keywords` / `core_path` / `delivery_log` /
  `bilibili_switch_file`：同其他适配器。

## 说明

- 官方给的是 openid 不是真 QQ 号；拿 member_openid 当稳定
  身份传核心（签到记账、运势种子按它记，改昵称不串号）。
- 引用/附件透传核心的 `RUIMIAO_CONTEXT`：引用正文从
  `msg_elements` 的 103 元素解析为 `quoted_text`（连同
  `quoted_name`/`has_quote`/`quoted_ref_idx`），上层拼
  「[引用 某人：原文]」先认引用再答；查不到原文明说看不到。
- 猜引用一般只对 QQ 官方 Bot 生效：官方引用不带原图才推测
  关联；本地索引按消息 ID 精确对上的标直接关联、不用交代
  推测。其他平台/正常 QQ 号能直接取到被引原文附件的直接
  看标来源，还是看不到才猜。
- 嵌套引用要追引用链：每条消息入索引时连同它自己引用了谁
  （`quoted_name`/`quoted_ref_idx`/`quoted_has_image`）一起存，
  别人再引用这条评论时按索引追到原图作者，拼
  「[引用链：甲引用了乙的评论；乙当时引用的是丙的图片；
  指代按引用链解析]」给上层，分清引用者、被引评论者、原图
  作者，评论针对哪张图。旧索引没存链时，被引评论开头 @ 的
  人推测为原图作者并标注不确定。「一样画风/穿着/照着改」
  这类说法也触发引用图推测，原图按原图作者匹配，不按被引
  评论者匹配；「他/大叔」先指被引评论者。
- 引用图片官方不带原图：入站图按群/发送者/时间存本地索引，
  机器人自己发的图也要登记（上传时存副本、发送成功按群记
  outbound+配文），引用时按消息ID/配文/被引者（含机器人自己）
  匹配，引用没带作者时同群最近一张低置信候选并标注。推测
  关联时回复里顺带交代来源，如「（引用图是按同群记录推测
  关联的那张「……」）」，不装作确定；低置信也先按最像的
  候选做并说明是推测的，候选全对不上才明说可能猜错、请
  直接发图，不要一上来就说看不到；无候选不要凭空描述，
  明说看不到请直接发图，不串群。
- QQ 表情正文是 `<faceType=…,faceId="…",ext="…">` 占位符：
  type6 是自定义表情/表情包，图本身走 attachments 下载存索引
  并标 `is_face`；系统表情 ext 里有名字。占位符转可读文本
  （`[自定义表情]`/`[表情:名字]`），引用表情时优先匹配表情图，
  「把某人整成这个样子」这类说法也触发引用图推测。
- 怼人粗筛守卫：目标说「AI…」先看对象，明确 @ 别人、引用
  别人、或点名别的 AI（如 DeepSeek 娘）且没提机器人/主人时
  不入队怼人，避免把说别人 AI 的话误判成骂机器人；没带对象
  或提了机器人/主人的照常入队精准判断。
- 字段以[官方文档](https://bot.q.qq.com/wiki/)最新版为准；
  本适配器未在真实开放平台账号上全量真机验证（自测为离线
  纯逻辑），上线前请在自己的机器人上逐项试：webhook 校验、
  WS 网关、被动回复、发图、主动发言。
