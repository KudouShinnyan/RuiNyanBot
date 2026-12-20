# RuiNyanBot（锐喵）

跨 QQ / Telegram / Discord 的群机器人：原神、崩坏：星穹铁道、
寒霜启示录（Whiteout Survival）、无尽冬日功能，秒回指令 + AI 对话。

本仓包含**秒回核心**（本地数据、本地状态、纯标准库为主）和
各平台**转发适配器**，两种用法：

- **智能体模式**：交给 Muse 这类 AI agent 驱动。秒回指令走
  本地核心，自由对话、上下文理解、生图、查资料、维护仓库由
  agent 负责。交接方法、人设口径文件见 [`agent/`](agent/README.md)。
- **非智能体模式**：纯程序运行，不需要 AI。适配器直接接
  QQ官方 / Telegram / Discord / OneBot / NoneBot，配置好就能用，
  只跑秒回指令和固定逻辑。

兑换码巡检与主动推送、自动兑换、各渠道完整桥接（群管、语音、
图库发送等）属于部署方的上层逻辑，不在本仓内；智能体模式下
通常由 agent 按口径文件自行实现，非智能体模式需自己接。

> **现状（如实标注）**：秒回核心能直接跑（下方示例指令实测过）；
> QQ官方 / Telegram / Discord 适配器是最小骨架，只做指令转发，
> 接真实平台要自己补一截（图片发送、主动发言、群管等）；
> OneBot / NoneBot / Webhook 转发适配器可直接用。大批玩法插件
> （batch 玩法群、三桥本体）与私人状态交织较深，尚未全部开源化，
> 完整版在路上，分批推进中；闷砖已先行完整开源（规则 + 实现，
> 见功能表与 [`core/brick.md`](core/brick.md)）。

## 功能一览

核心指令（`/`、`#` 前缀或直接发指令词都可以）：

| 指令 | 说明 | 智能体 | 非智能体 |
|---|---|---|---|
| `/菜单` | 功能菜单 | ✅ | ✅ |
| `/材料 [角色名]` | 无参=今日能刷材料，带角色=该角色材料（认别名，如王小美=甘雨） | ✅ | ✅ |
| `/攻略 角色名`、`/攻略 星铁 角色名` | 角色攻略（本地数据） | ✅ | ✅ |
| `/面板 UID [角色]`、`/面板 星铁 UID` | 展柜面板，带角色出卡图（需联网 + Pillow） | ✅ | ✅ |
| `/兑换码 [原神\|星铁\|无尽\|寒霜]` | 读本地兑换码状态文件展示（巡检自备） |
| `/运势` | 今日运势（稳定身份种子，同人同日不变，含分项） | ✅ | ✅ |
| `/吃什么 [换一个]` | 今天吃什么，避开近 7 次主推 | ✅ | ✅ |
| `/塔罗 [问题]` / `/算卦 [问题]` | 大阿卡纳 / 三枚铜钱起卦，同日同问同结果 | ✅ | ✅ |
| `/海龟汤 [提示\|揭晓]` | 海龟汤开局/提示/揭晓（提问判断需上层 AI 或人工主持） |
| `/签到` `/余额` `/打工` `/排行` | 金币经济：连签加成、里程碑、打工冷却与事件分档 | ✅ | ✅ |
| `/轮盘 金额`、`/21点 金额` | 小游戏（公平赔率，每日额度） | ✅ | ✅ |
| `/抽卡 [角色名]`、`/抽卡 重置` | 模拟十连，按人记垫抽/大小保底 | ✅ | ✅ |
| `/闷砖` `/抽闷砖` `/敲闷砖 @群友` `/送闷砖` `/偷闷砖` `/抢闷砖` `/合成闷砖` `/埋闷砖` `/我的闷砖` `/护砖符` | 闷砖完整玩法：7 档砖、敲人禁言、偷抢反噬、合成、埋砖、护砖符，完整规则见 [`core/brick.md`](core/brick.md)（敲/送/偷/抢需适配器传 @ 目标，真禁言需桥接层执行 mute action） | ✅ | ✅ |
| `/熊坑 [单熊坑\|双熊坑] [日文\|英文]` | 熊坑布局图（素材自备，见 data/bear_layout/） |
| `/熔炉 起 止` | 熔炉材料估算，如 `/熔炉 25 30`、`/熔炉 FC1 FC5` | ✅ | ✅ |
| `/活动` | 寒霜/无尽活动日历 | ✅ | ✅ |

核心指令两种模式都支持。模式差异在指令之外：

| 功能 | 智能体模式 | 非智能体模式 |
|---|---|---|
| 秒回指令（上表） | ✅ 本地核心 | ✅ 本地核心 |
| 自由对话 / @提问 / 上下文理解 | ✅ agent 思考回复 | ❌ 无（或自接聊天逻辑） |
| 生图 / 改图 | ✅ 需 agent 有生图能力 | ❌ |
| 攻略问答 / 联网查资料 | ✅ agent 查证后答 | ⚠️ 只有 `/攻略` 本地数据 |
| 本地数据缺失自动补齐 | ✅ agent 查来源补进本地 | ⚠️ 仅核心内置的 Wiki 补齐 |
| 海龟汤提问判断 | ✅ agent 主持 | ⚠️ 只能开局/提示/揭晓 |
| 兑换码巡检 / 主动推送 / 自动兑换 | ⚠️ agent 按口径实现 | ⚠️ 需自写巡检脚本 |
| 仓库维护 / 数据同步 | ✅ agent 定期做 | ⚠️ 手动或自设定时任务 |

秒回口径：固定数据、规则表、模板和用户状态都存本地，指令直接
填入返回，不临时抓网页；本地没有的先查对应来源，查到就发并补进
本地，下次秒回；实在查不到才说查过了没有。游戏日界为凌晨 4 点，
与签到/连签统一。

<details>
<summary><b>专属功能：怼人（上层逻辑，模板 + 口径）</b></summary>

有人骂机器人或主人时稍微回怼一两句：目标发言命中骂词/指代词
先粗筛，再由 AI 结合上下文精准判断真骂才怼，带冷却防刷屏，
形式多数文字、偶尔语音、很少唱歌。设置走私信自然语言
（加/删目标、改关键词、开关），只有主人 + 信任名单可设置，
群里不露设置；主菜单「专属功能：/唱歌 /怼人设置」一行仅指定
的人私聊可见。配置模板见
[`examples/diss_config.example.json`](examples/diss_config.example.json)，
完整口径见 [`core/diss.md`](core/diss.md)。触发判断属上层逻辑，
不在秒回核心内，智能体模式由 agent 按口径实现，非智能体模式
需自己接。

</details>

<details>
<summary><b>专属功能：生成设置（唱歌/生视频/生图限制）</b></summary>

消耗型生成按需软限制：每样可配谁能用（指定的人/所有人/关）、
每人冷却、每日上限（按人或按群）。默认唱歌指定的人不限次、
生视频所有人冷却 30 分钟每群每天 5 条、生图所有人不限；
指定的人默认不受限（菜单不显示这条）。私聊 `/生成设置`
看口径，主人自然语言改、信任名单只能看，群里不露。
配置模板见
[`examples/generation_settings.example.json`](examples/generation_settings.example.json)，
完整口径见 [`core/generation-settings.md`](core/generation-settings.md)。

</details>

<details>
<summary><b>自动兑换：寒霜 + 无尽（按群分游戏）</b></summary>

新码推送后给登记过的人自动兑换，结果按登记来源分组发回。
单游戏群 `/自动兑换` 直接登记该群游戏；兼顾两款的群带游戏名
（`/自动兑换 寒霜 ID 区号`、`/自动兑换 无尽 ID 王国`），
没带追问选哪个；查看时兼顾群同时显示两款。轻量脚本直连
官方兑换接口，不操控浏览器。完整口径见
[`core/auto-redeem.md`](core/auto-redeem.md)。

</details>

<details>
<summary><b>看门狗：桥接掉线自动恢复</b></summary>

每分钟巡检 QQ/Telegram/Discord 等桥接的真实连接状态（进程活着
≠ 在线，心跳会骗人），掉线自动重启，QQ 沙箱回落节流重试正式
环境，机器更换丢 systemd unit 时从 workspace 自愈重装。主看门狗
+ 备用巡检双层，持续掉线超过 10 分钟才喊人，防刷屏。脚本、
配置模板、systemd timer 和适配说明见
[`tools/watchdog/`](tools/watchdog/README.md)。

</details>

## 快速开始

先选路线：**路线 A 非智能体**（纯程序，配置好就能用）或
**路线 B 智能体**（交给 AI agent 驱动，功能最全）。

### 路线 A：非智能体模式

1. clone 本仓，选一个适配器（见下「各平台接入」），复制其
   `config.example.json` 为 `config.json` 填好机器人凭证与批准群。
2. 按适配器 README 启动转发程序；指令自动走本地核心秒回。
3. 先用单次调用验证核心（见下方命令），再接真实群。

### 路线 B：智能体模式

1. 把本仓 clone 到你的 AI agent（如 Muse）工作区。
2. 让 agent 先读本 README 与 [`agent/README.md`](agent/README.md)，
   按其中说明复制并填写 `persona.md`（人设口径）与
   `AGENT.md`（渠道、批准群、路由）。
3. agent 负责接渠道、双通道分工（指令秒回 / 闲聊思考）、
   定时巡检与仓库维护；你只需确认关键操作。

### 核心验证（两条路线通用）

环境：Python 3.10+（用了 `zoneinfo`、`fcntl`；Windows 无 fcntl
需自行去掉 economy/gacha/soup/brick 里的文件锁）。面板卡图渲染需要
Pillow（`pip install Pillow`），其余纯标准库。

```bash
git clone <本仓地址> RuiNyanBot && cd RuiNyanBot

# 单次调用，输出一行 JSON {ok, text, image_path?}
python3 core/ruimiao_plugin.py "/菜单" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "/材料 芙宁娜" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "#签到" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "/抽闷砖" --name 阿明 --user-id u1 --group g1
python3 core/ruimiao_plugin.py "/我的闷砖" --name 阿明 --user-id u1 --group g1
python3 core/ruimiao_plugin.py "/敲闷砖" --name 阿明 --user-id u1 --group g1 --target-id u2 --target-name 阿珍

# 常驻模式（接框架推荐），stdin/stdout 逐行 JSON
python3 core/ruimiao_plugin.py --serve
# 输入: {"text":"/运势","name":"昵称","user_id":"123456","group":"群名"}
# 输出: {"ok":true,"text":"🔮 ..."}
```

`--user-id` / `user_id` 请传**稳定身份**（QQ 号、openid、平台用户
id 等）：运势种子、签到记账、抽卡垫抽都按它记，改昵称不重抽、
不串号；不传则退化为按昵称记。`group` 用于海龟汤按群开局。

状态文件首次运行自动创建在 `data/` 下（金币、垫抽、海龟汤对局等），
含用户数据，已被 .gitignore 挡住，不要提交。

## 各平台接入

共同逻辑：提取纯文本（剥 @机器人 与平台标记）→ 只转发 `/`、`#`
指令或配置的关键词 → 调核心 → 发回文本/图片。其余消息放行给
你的聊天逻辑，避免劫持闲聊。每个适配器目录有自己的 README 与
`config.example.json`（复制为 `config.json` 改占位符；真凭证不要
提交进仓库，config.json 已被 .gitignore 挡住）。

先看模式对照，选对再点开对应平台照步骤做：

| 平台 | 模式 | 支持情况 |
|---|---|---|
| go-cqhttp | HTTP 上报 | ✅ 支持，推荐（通用） |
| go-cqhttp | get_updates 长轮询 | ✅ 支持，go-cqhttp 专有，不用公网地址 |
| go-cqhttp | 正向 WebSocket | ✅ 支持（`adapters/onebot/ws/`） |
| go-cqhttp | 反向 WebSocket | ❌ 暂不支持（适配器未做，欢迎 PR） |
| NapCat / Gensokyo | 正向 WebSocket | ✅ 支持，推荐 |
| NapCat / Gensokyo | HTTP 上报 | ✅ 支持 |
| QQ 官方机器人 | webhook 回调 | ⚠️ 最小骨架，需公网 HTTPS 回调地址 |
| QQ 官方机器人 | WebSocket 网关 | ⚠️ 未内置，需自己换收事件段 |
| Telegram | 长轮询（getUpdates） | ⚠️ 最小骨架，不用公网 |
| Discord | 网关（discord.py） | ⚠️ 最小骨架，需开 Message Content Intent |
| NoneBot2 | 插件形态 | ✅ 可直接用 |
| 通用系统 | Webhook POST JSON | ✅ 可直接用 |

<details>
<summary><b>go-cqhttp / NapCat / Gensokyo（OneBot v11）</b></summary>

模式 A：HTTP 上报（推荐，通用）

1. 先把 go-cqhttp / NapCat 跑起来，记下它的 HTTP API 地址
   （如 `http://127.0.0.1:5700`）和 access_token。
   预期：浏览器或 curl 访问该地址有响应。
2. 配置适配器：
   ```bash
   cd adapters/onebot/http
   cp config.example.json config.json
   # 改 config.json：api_base 填上一步地址，access_token 填令牌
   ```
3. 启动适配器：`python3 forward_onebot.py`
   预期：终端打印监听地址（默认 `127.0.0.1:5701`），不报错退出。
4. 在 go-cqhttp / NapCat 配置里把 HTTP 上报（post）地址指到
   `http://127.0.0.1:5701/`，重启 OneBot 实现。
5. 群里发 `/菜单`。预期：机器人回菜单文本；发 `/材料 芙宁娜`
   回材料。没反应看 FAQ「指令没反应」。

模式 B：get_updates 长轮询（仅 go-cqhttp，NapCat/Gensokyo 无此接口）

1. 同模式 A 第 1、2 步配好 `api_base` / `access_token`。
2. 启动：`python3 forward_onebot.py --poll`
   预期：不用配上报地址，适配器主动拉事件。
3. 群里发 `/菜单` 验证，同上。

模式 C：正向 WebSocket（NapCat / Gensokyo 推荐，go-cqhttp 也可）

1. 在 NapCat / Gensokyo 里开正向 WS 服务，记下地址
   （如 `ws://127.0.0.1:3001`）和 access_token。
2. 配置并启动：
   ```bash
   cd adapters/onebot/ws
   cp config.example.json config.json
   # 改 config.json：ws_url、access_token
   python3 forward_onebot_ws.py
   ```
   预期：连接成功，断线会自动重连。
3. 群里发 `/菜单` 验证。

反向 WebSocket：暂不支持。你的 OneBot 实现只能反向 WS 时，
改用上面任一模式，或自己补一个 WS 服务端转发（逻辑同正向版）。

回复带图时用 CQ 图片码 `file://` 发送，OneBot 进程需能读到该路径。
细节见 `adapters/onebot/` 各子目录 README。

夺舍（主人用锐喵CQ 以机器人身份说话）是反方向：锐喵CQ 当
客户端、桥接当 OneBot 服务端。有真 go-cqhttp 时锐喵CQ 直接连
它；QQ 官方机器人等桥接要自己提供最小 OneBot HTTP 服务端
（`get_updates` 长轮询、发送、头像、ID 映射、隧道与鉴权），
规格见 [adapters/onebot/POSSESSION.md](adapters/onebot/POSSESSION.md)。
夺舍只给主人本人、默认关，token 与隧道地址不进群不进仓。

</details>

<details>
<summary><b>QQ 官方机器人（webhook 回调，最小骨架）</b></summary>

1. 去 [q.qq.com](https://q.qq.com) 建机器人应用，拿到 AppID /
   AppSecret，开通群聊场景。预期：开放平台能看到应用。
2. 配置适配器：
   ```bash
   cd adapters/qq-official
   cp config.example.json config.json
   # 改 config.json：app_id、app_secret
   # 或设环境变量 QQ_BOT_APP_ID / QQ_BOT_APP_SECRET
   ```
3. 启动：`python3 forward_qq_official.py`
   预期：监听 `127.0.0.1:5703`。
4. 把监听端口用反向代理/隧道暴露成公网 HTTPS，填到开放平台的
   回调地址并通过验证。预期：平台回调验证通过。
   不想暴露端口的改走官方 WebSocket 网关：事件结构相同，
   把收事件那段换掉即可，骨架未内置，需自己补。
5. 群里 @机器人 发 `/菜单`。预期：被动回复菜单文本。
   没反应看 FAQ「指令没反应」。

骨架限制：只发文字（带图需先走官方文件上传接口拿 media，
骨架未做）；主动发言、群管、获取全部消息不在骨架内；
回调签名校验只留 TODO，生产部署前对照
[官方文档](https://bot.q.qq.com/wiki/)补齐。
官方给的是 openid 不是真 QQ 号，骨架拿 member_openid 当稳定身份。

</details>

<details>
<summary><b>Telegram（长轮询，最小骨架）</b></summary>

1. 在 Telegram 找 @BotFather 建机器人，拿到 bot token。
   群里要收到普通消息，在 BotFather 关掉 Group Privacy；
   只用指令触发则不用关。
2. 配置并启动：
   ```bash
   cd adapters/telegram
   cp config.example.json config.json
   # 改 config.json：bot_token，或设环境变量 TELEGRAM_BOT_TOKEN
   python3 forward_telegram.py
   ```
   预期：长轮询启动，不用公网地址。
3. 把机器人拉进群，发 `/菜单`。预期：回菜单文本。
   没反应看 FAQ「指令没反应」。

骨架限制：回复带图时只发文字提示文件路径，真发图需按 Bot API
sendPhoto multipart 自己补；AI 对话、按钮菜单、主动推送不在骨架内。

</details>

<details>
<summary><b>Discord（网关，最小骨架）</b></summary>

1. 在 Discord 开发者后台建应用/机器人，拿到 bot token，
   打开 **Message Content Intent**（不开读不到消息文本），
   用 OAuth2 URL 把机器人邀进服务器。
   预期：机器人出现在服务器成员列表。
2. 装依赖并启动：
   ```bash
   pip install discord.py
   cd adapters/discord
   cp config.example.json config.json
   # 改 config.json：bot_token，或设环境变量 DISCORD_BOT_TOKEN
   python3 forward_discord.py
   ```
   预期：机器人上线。
3. 频道里发 `/菜单`。预期：回菜单文本/图片。
   没反应看 FAQ「指令没反应」。

骨架限制：AI 对话、原生斜杠命令、按钮菜单、主动推送不在骨架内。

</details>

<details>
<summary><b>NoneBot2（插件形态）</b></summary>

1. 把 `adapters/nonebot/ruimiao_nonebot.py` 放进 NoneBot 项目
   插件目录（如 `src/plugins/`），确保能被 load_plugin 加载。
2. .env 配置核心路径（本目录留在包里时可不配）：
   ```ini
   RUIMIAO_CORE=/path/to/RuiNyanBot/core/ruimiao_plugin.py
   RUIMIAO_KEYWORDS=运势,签到,菜单
   ```
3. 启动 NoneBot，群里发 `/运势`。预期：回运势文本。

</details>

<details>
<summary><b>通用 Webhook</b></summary>

1. 配置并启动：
   ```bash
   cd adapters/webhook
   cp config.example.json config.json
   python3 forward_webhook.py
   ```
   预期：监听 `127.0.0.1:5702`。
2. POST JSON 验证：
   ```bash
   curl -X POST http://127.0.0.1:5702/ -H 'Content-Type: application/json' \
     -d '{"text":"/运势","name":"昵称","user_id":"123","group":"群名"}'
   ```
   预期：响应回复 JSON `{ok,text,image_path?}`；请求带
   `reply_url` 时还会把回复 POST 回去。

字段映射、secret 校验见 `adapters/webhook/README.md`。

</details>

<details>
<summary><b>配置说明</b></summary>

核心本身无配置文件，靠参数与数据文件工作；可调项：

- 环境变量 `ECONOMY_STATE_PATH` / `GACHA_STATE_PATH` /
  `BRICK_STATE_PATH`：金币/抽卡/闷砖状态文件位置（默认 `data/` 下）。
- `data/codes_state.json` / `data/codes_routing.json`：兑换码
  状态与按群路由，格式见 `examples/`。核心只读展示，码源自备。
  巡检只蹲自己群需要的游戏：没有无尽/寒霜的群就不蹲这两款，
  原神/星铁同理，没有对应群就不蹲，别四款全开白费巡检。
- `data/wos_events.json` 的 `bear_anchor_utc`：填联盟上一次熊坑
  开坑时刻（ISO8601 UTC），活动日历才能推算下个熊坑；留空不推算。
- 适配器配置：各目录 `config.example.json`，字段说明见各自 README；
  凭证也可用环境变量注入（各 README 有写）。

</details>

## 数据更新

- 仓库本身：建议定期 pull 上游更新。智能体模式由 agent
  按实际情况检查（建议每周一次，先看最近提交，有相关
  实质变化才拉，没变化跳过），细节见 `agent/README.md`
  「定期 pull 更新」。非智能体模式手动 `git pull`，
  或自设定时脚本拉取。两种模式更新后都请原样实测示例
  指令（`/菜单`、`/材料 芙宁娜`、`#签到`）通过再启用，
  私人配置不要被覆盖，出问题回滚到 pull 前的版本。
- 角色数据：`python3 tools/sync_data.py` 从哔哩哔哩游戏 Wiki
  同步原神（124 角色）/星铁（94 角色）数据集与别名表，建议每周一次；
  `--check` 只看本地规模。同步保留运行时学到的别名，角色数异常
  跌幅拒绝覆盖。详见 `tools/README.md`、`data/README.md`。
- 寒霜/无尽活动与熔炉数据是手工核实的静态 JSON，来源与置信度
  写在文件内，更新时改文件即可。
- 图库与熊坑布局图的图片二进制不进仓，只放索引与说明
  （`data/gallery/`、`data/bear_layout/`），素材自备。

## 自定义

- **加指令**：在 `core/ruimiao_plugin.py` 的 `handle()` 里加分发，
  功能脚本放 `core/`，输出一行 JSON `{ok, text, image_path?}` 即可；
  菜单文案在同文件 `MENU` 常量，改完记得同步指令说明与实际返回。
- **改文案/玩法数值**：运势、塔罗、吃什么等内容池在 `fun.py` /
  `fun2.py`；经济数值（签到奖励、打工收益、赔率）在 `economy.py`；
  抽卡概率模型在 `gacha.py`；闷砖档位/概率/冷却在 `brick.py`
  顶部常量，规则说明在 `core/brick.md`，改数值记得同步文档。
  概率类改动请保持可复算，别临场发挥。
- **别名**：`data/plugin/aliases.json` 可手工加；运行时学到的别名
  存在同一文件的 learned 段，同步不会冲掉。
- **接 AI 对话**：智能体模式见 `agent/`；非智能体模式下适配器
  只转发指令，其余消息在你的上层逻辑里处理。核心的 `--serve`
  逐行 JSON 协议方便任何语言调用。
- **发布前自检**：`python3 tools/scan_secrets.py` 扫疑似密钥与
  私人信息，命中逐个核查。

## FAQ

<details>
<summary>点开看常见问题</summary>

**指令没反应？**
先单独跑核心验证（快速开始的单次调用），核心有输出再查适配器：
凭证填对没、批准群/白名单是不是把群挡了、平台侧开关
（QQ 回调验证、TG Group Privacy、Discord Message Content
Intent、OneBot 上报地址）开对没。指令要带 `/`、`#` 前缀或
配置的关键词，普通闲聊不会触发。

**为什么指令要本地数据，不能现查 Wiki？**
秒回要快且稳：本地填表是毫秒级，现抓网页慢且容易被限流/改版
打挂。本地缺失时会自动查 Wiki 补齐并存回，之后就是秒回。

**签到/运势为什么换昵称没变？**
按稳定身份（user_id）记账和播种子，昵称只是展示。想按人区分
就传对 user_id；两个平台想共用钱包，在上层把同一人的 id 映射
成同一个稳定 id 再传进来。

**/兑换码 为什么是空的？**
本仓不带兑换码巡检，`data/codes_state.json` 需要你自己填或写
巡检脚本往里写，格式见 `examples/codes_state.example.json`。
自己写巡检时按群判断蹲哪几款：只蹲自己群需要的游戏，没有
无尽/寒霜的群就不蹲这两款，原神/星铁同理，没有对应群就不蹲。

**/熊坑 为什么说素材缺失？**
布局图是图片二进制，不随仓分发。按 `data/bear_layout/index.json`
的文件名把图放进去即可，或自己画一版（排布思路在该目录 README）。

**面板查不到/没图？**
面板走 Enka 公开接口读游戏内展柜：UID 要对、角色要放展柜并
打开详情展示；出卡图需要 Pillow。接口偶发不稳时先用缓存，
文案会明说。

**闷砖敲了人为什么没真禁言？**
核心只算判定和时长，返回 `action: {type:"mute",...}`，真禁言要
桥接层执行（平台要有禁言接口、机器人要有权限、目标不能免疫），
执行得了才传 `mute_supported: true`。没传时文案写「本来要禁言X」，
不冒充已执行。送/偷/抢/敲的目标要适配器把 @ 解析成 `mentions`
传进来，只传纯文本会提示没目标。细节见 `core/brick.md`。

**能在 Windows 跑吗？**
核心用了 `fcntl` 文件锁，Windows 需去掉 economy/gacha/soup/brick 里的
锁代码（单进程跑无影响）；其余标准库部分可直接跑。

</details>

## 复刻来源

<details>
<summary>点开看复刻来源与数据来源</summary>

锐喵的玩法大量参考了经典群机器人生态，**只参考逻辑与玩法规则，
不搬运任何项目代码**；实现均为本仓自写，概率模型、状态与冷却
按规则落到本地复刻，能做得更稳的地方（如稳定身份种子、防重抽/
防冒充、精确概率计算）用了更好的实现。

| 来源生态 | 参考的玩法/逻辑 |
|---|---|
| 酷Q / 华景 / 晨风 | 天选之人、我要自闭、猜拳押大小、成语接龙、修仙钓鱼、抢劫/监狱/红包等经典群玩法 |
| mirai | 群管、入群欢迎、敏感词处理思路 |
| Yunzai 喵喵 | 面板/材料/抽卡查询形态、`#` 指令前缀、本地数据集秒回 |
| NoneBot / 真寻 | 签到经济、娱乐指令、订阅推送形态 |
| Telegram / Discord 生态 | 狼人杀、棋类、按钮菜单等交互形态 |
| 原神工具站 | Enka 面板展示、抽卡期望计算 |
| 寒霜社区工具 | 熊坑布局、熔炉计算、玩家查询 |
| 原创 | 闷砖完整规则、自动兑换按登记来源分发结果、引用消息猜图 |

数据来源：角色材料/攻略同步自哔哩哔哩游戏 Wiki（原神站/星铁站）；
角色别名表参考喵喵插件别名数据整理；寒霜玩家查询类功能的上层
实现使用 Whiteout Stats API（本仓核心未含该查询）；活动/熔炉
数据来自社区 Wiki 与工具站多源核实，来源链接写在数据文件内。
游戏名称、角色与素材版权归各自权利方所有，本仓仅作学习交流。

</details>

## 一起做

自己加了功能想合进来，欢迎提 Pull Request：Fork 本仓、
开分支、脱敏并原样实测示例，再向 `main` 提 PR，维护者
审核后合并。细则见 [CONTRIBUTING.md](CONTRIBUTING.md)。
提交入口只有 GitHub，Gitee 同名仓是同步镜像。

## 许可证

MIT，见 [LICENSE](LICENSE)。署名 KudouShinnyan。

## 支持作者

觉得有用可以请作者喝杯奶茶，不强求：[爱发电](https://afdian.com/a/RuiNyan)
