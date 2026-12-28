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
- access_token 自动缓存、提前 60 秒刷新，401 时刷新重试一次。

## 配置项

- `app_id` / `app_secret`：开放平台凭证。
- `mode`：`webhook` | `websocket`；`listen_host`/`listen_port`
  webhook 监听地址；`intents` WS 网关订阅（默认群+C2C）。
- `group_whitelist` / `private_whitelist`：批准群/私聊 openid，
  空 = 全部（仅测试，生产必填）。
- `bot_openid`：机器人自己的 openid（@ 替换删掉自己）；
  `nickname_map`：openid → 昵称，@ 占位符改昵称显示，未知
  显示 `@某人`。
- `proactive_groups`：已确认能主动发言的群。
- `admin_ids`：主人/管理员 openid（`/B站解析 开/关/状态`）。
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
- 引用图片官方不带原图：入站图按群/发送者/时间存本地索引，
  机器人自己发的图也要登记（上传时存副本、发送成功按群记
  outbound+配文），引用时按消息ID/配文/被引者（含机器人自己）
  匹配，引用没带作者时同群最近一张低置信候选并标注，猜不到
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
