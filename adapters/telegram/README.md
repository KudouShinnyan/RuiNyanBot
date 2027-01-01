# Telegram 适配器

纯标准库长轮询，不用装包、不用公网地址。有智能体的内置
机器（如 Muse 的 VM）直接在内置机器上常驻运行即可，
不用另买服务器。共享口径见
[`../COMMON.md`](../COMMON.md)。

## 照着做

1. 在 Telegram 里找 @BotFather 建机器人，拿到 bot token。
   群里要能收到普通消息（关键词触发），在 BotFather 关掉
   Group Privacy；只用 `/` 指令触发则不用关。
2. `cp config.example.json config.json`，填 `bot_token`
   （或环境变量 `TELEGRAM_BOT_TOKEN`）、`chat_whitelist`
   （批准群 chat id，示例里的数字换成你的；生产必填，
   未批准群直接丢弃）。**凭证不要提交到仓库。**
3. `python3 forward_telegram.py`，群里发 `/菜单` 验证。
   离线自测：`python3 forward_telegram.py --selftest`

## 能力

- 长轮询 `getUpdates`（message + callback_query，25 秒，
  单实例），offset 落盘，重启不重复处理。
- 指令 `@BotName` 剥离：`/菜单@YourBot` → `/菜单`；@ 的是
  别的机器人直接忽略（bot_username 留空时启动自动 getMe 学）。
- 引用消息透传：`reply_to_message` 文本与引用图片/文件
  file_id 进核心的 `RUIMIAO_CONTEXT.quoted`，搜图/改图等
  上层逻辑可认引用图；本条附件进 `attachments`。
- 发送：`sendMessage`、`sendPhoto`、多图 `sendMediaGroup`
  album（2-10 张同条、不拼图，超 10 分批）、`sendVoice`
  语音条（ogg/opus）、`sendDocument` 文件，multipart 上传
  纯标准库实现。核心回 `image_paths`/`voice_path`/
  `file_path` 时自动走对应发送。
- 长图降分辨率：菜单图等长图（高宽比 ≥1.6、宽 >720）发
  photo 前等比压到 720 宽 JPEG，免得被 TG 按长边强行压小
  字糊，也不分段；普通图、GIF、`sendDocument` 原文件不动。
  Pillow 可选，缺了退原图。
- 按钮回调 `callback_query`：data 当指令转发核心，回复带回
  按钮所在话题。
- 话题区（Topics）：入站原样存 `message_thread_id`（General
  为 None、不是 1），文字/图片/album/语音/文件、等待提示、
  回调回复出站非空透传、空值省略；服务消息九字段（建/关/
  改名话题、进退群、置顶）路由最前面过滤不入队不记 pending；
  context 带 `message_thread_id` 与 `claim_key`
  （chat+thread 隔离，追问状态同键）。经验全文与出处见
  [`TOPICS.md`](TOPICS.md)（作者暮色小狼，Apache-2.0，
  经其主人批准分享上仓）。主动推送不带 thread 落 General。
- 慢任务等待提示、投递日志（message_id、不重不丢）、
  B站链接默认不自动解析（`/B站解析 链接` 显式解析，
  主人/管理员 `/B站解析 开/关/状态`），见 COMMON.md。

## 引用附件避坑（抄作业必看）

最容易翻车的一处：用户先发一张图，再**引用那张图** @ 机器人
问「这是什么」，机器人却说看不到图。原因通常不是模型不会看图，
而是适配器只提取了当前这条消息的附件——引用 @ 那条本身是纯
文字，`attachments` 自然是空的；或者只把引用图的 `file_id`
存进队列，模型拿到一个 id 也看不到像素。只抄到 `file_id`
透传不算接通看图，下面几步缺一不可：

1. **附件提取分两路合并**：当前消息的附件 +
   `reply_to_message` 的附件。被引用消息的结构和普通消息
   一样，`photo`/`document`/`video`/`voice`/`audio`/
   `sticker`/`animation` 都在同一层，不用特殊解析；
   `photo` 是多尺寸数组，取 `file_size` 最大那张。引用消息
   的文字可能在 `caption` 而不在 `text`，`text` 为空时取
   `caption`，引用原文一并带进队列。
2. **入队前就下载**，不要只存 `file_id`：`getFile` 拿
   `file_path` 再拼下载 URL 拉文件，落到本地 media 目录
   （目录 0700、文件 0600，文件名加时间戳+随机后缀防撞，
   定期清理过期文件）。队列项 `attachments` 放
   `{path, name, size, kind, source, file_id}`，本地 `path`
   才是喂模型的东西。下载 URL 里带 bot token，只在下载
   函数内部用，不进日志、不进队列、不进提示词。Bot API
   `getFile` 上限 20MB，超限或下载失败要在入队文本里如实
   标注「下载失败或超过 20MB」，不静默吞掉让模型瞎猜。
3. **`source` 标清来源**：当前消息附件标 `source=current`，
   引用附件标 `source=quoted`，模型才分得清哪张是被引用的
   图、哪张是这条新发的。两路用同一个 `file_id` 去重表，
   同一文件只下载一次；总数设上限（参考值 10 个），防相册
   或连环引用把队列刷爆。
4. **提示词里明说**：只下载不说明，模型仍可能说看不到。
   入队文本加一句引用说明，大意：引用附件已下载并入
   `attachments`（`source=quoted`，列出路径），问的是引用图
   就看这些图，不要说看不到原图。
5. **只给已授权消息下载**：白名单群/信任私聊才下载附件，
   未批准群和普通私聊不下载，免得被人拿机器人当免费下载器。

本仓适配器当前把引用文本与图片/文件 `file_id` 透传进
`RUIMIAO_CONTEXT.quoted`、本条附件进 `attachments`；接智能体
队列的一方要按上面把引用附件下载落盘并标 `source=quoted`
再喂模型，只透传 `file_id` 时不要声称能看引用图。

**验收**（上线前在自己的机器人上原样跑）：群里发一张图，
再引用它 @ 机器人问图里有什么，模型能答出内容且回复落原
话题；引用自己刚发的图、引用别人的图各测一次；引用纯文字
消息不误报附件；引用带 caption 的图，引用原文不丢。

## 可靠性口径（细节只在这里写全）

- **offset 顺序**：消息处理完、先记入 processed 去重表
  （`processed_file`），再推进 offset，两者都原子写。崩溃
  重放靠 update_id/message_id 去重，至少一次不丢、不重复回。
- **门卫**：未批准群只记 pending（`pending_file`，只记群
  id/时间/触发类型，不存正文，`pending_ttl_days` 过期清理）
  不回复，主人批准后把群 id 加进 `chat_whitelist`。私聊
  主人+信任名单（`trusted_ids`）自由对话，普通人只走秒回
  指令。精确指令本地直回，异步指令先秒回等待提示再慢慢
  做，自然语言 @/自由对话才进上层队列（claim 口径见
  COMMON.md）。
- **发送限速**：按群最小间隔 `send_min_interval_secs`
  （默认 1 秒），等待提示优先跳间隔；429 只暂停出事的群
  并按 `retry_after` 重试，不堵其他群。投递日志防重复，
  网络超时结果不明不盲目重发，平台明确拒绝才重试。
- **断线退避**：1→2→4→8→16→30 秒封顶带抖动，成功清零。
  恢复汇报设门槛（断联超 5 分钟才报），走 stderr/看门狗
  唤醒发主人私聊，不发群里刷运维信息。
- **错误码**：401 停机查 token；429 按 `retry_after`；
  409 多半双实例或 webhook 没删，退避+报警排查；403 被
  踢/拉黑标记失效（`dead_chats_file`）不重试；400 带
  `migrate_to_chat_id` 是群升级超级群，登记迁移
  （`migrations_file`）更新白名单 id 后重发。
- **健康文件** `health_file`：心跳时间、连接状态、最后
  成功轮询、断联起始、最后错误；`--health` 把它翻译成
  健康契约 JSON（只读不联网，见 COMMON.md），供看门狗判活。状态/队列/凭证放持久目录，
  靠守护+开机自启拉起；出口代理 `proxy_url`（或环境变量
  `TELEGRAM_PROXY_URL`）与 bot token 分开管理，代理凭证
  过期单独分类报警，不当 token 失效。

## 配置项

- `bot_token` / `bot_username`：令牌与机器人用户名（可留空）。
- `chat_whitelist`：批准群 chat id，**空=没有批准群、群消息
  全部无视**（默认关；批准账本 approved 即时生效，未批准群
  登记 pending+账本带群名不回复，dead 群/@别的机器人不记；
  被拉入群走 my_chat_member 登记）。
- 私聊主人+信任自由对话、普通人只秒回指令，callback 私聊
  同门卫（`callback_data_prefixes` 前缀白名单）；`seen_file`
  入站去重（只存哈希）。
- `owner_ids` / `group_kinds` / `default_group_kind` /
  `default_language` / `prompt_state_file`：契约主人判定、群类型、
  菜单语言与追问状态，见 COMMON.md「上下文契约」。
- `admin_ids`：主人/管理员 user id（示例 0 换成你的）。
- `trusted_ids`：信任名单 user id（私聊自由对话）。
- `keywords` / `core_path` / `bilibili_auto_parse`（默认关）/
  `delivery_log` / `offset_file`：同其他适配器。
- `pending_file` / `pending_ttl_days` / `processed_file` /
  `health_file` / `dead_chats_file` / `migrations_file` /
  `proxy_url` / `send_min_interval_secs`：见上「可靠性口径」，
  运行时文件不入仓。

话题区透传为离线自测覆盖（入站/出站/服务消息/claim_key），
真实话题群触发待自然验证。未在真实 BotFather 账号上全量真机
验证（自测为离线纯逻辑）；
上线前在自己的机器人上试指令、引用图、album、语音条。
