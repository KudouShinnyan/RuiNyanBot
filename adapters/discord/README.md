# Discord 适配器

基于 discord.py。共享口径见 [`../COMMON.md`](../COMMON.md)。

## 照着做

1. 在 Discord 开发者后台建应用/机器人，拿到 bot token，
   打开 **Message Content Intent**（不然读不到消息文本），
   用 OAuth2 URL 把机器人邀进服务器（权限至少：查看频道、
   发送消息、嵌入链接、附加文件、读取消息历史）。
2. `pip install discord.py`
3. `cp config.example.json config.json`，填 `bot_token`
   （或环境变量 `DISCORD_BOT_TOKEN`）、`channel_whitelist`
   （批准频道 id，示例 0 换成你的；生产必填，未批准频道
   直接丢弃）。**凭证不要提交到仓库。**
4. `python3 forward_discord.py`，频道里发 `/菜单` 或
   @ 机器人验证。离线自测（不需 discord.py）：
   `python3 forward_discord.py --selftest`

## 能力

- @ 改昵称显示：正文 `<@id>` 按 mentions 换 `@昵称`，
  机器人自己的删掉，未知 `@某人`，不留原始 ID。
- 引用消息附件并入：`message.reference` 拉引用消息，
  引用图与本条附件一起透传核心 `RUIMIAO_CONTEXT`；
  回复多图同条发、上限 10 张分批，不拼图；长文按
  2000 字切分。
- 原生斜杠命令注册示例：`enable_slash_commands: true` 后
  注册 `/歌う`、`/編曲`、`/メニュー`、`/運勢` 并 sync。
  四语别名口径：同一功能中文/繁体/日文/英文名等价
  （如 唱歌=歌う=sing），注册时按频道语言选一套名字，
  别名表在代码 `SLASH_COMMAND_SPECS`；介绍指令时用频道
  语言的指令名，不沿用触发者打的别名语言。注册/sync
  失败只记日志，不拖垮消息监听。
- 语音条：ogg/opus + `flags=8192`（IS_VOICE_MESSAGE）+
  waveform/duration 走原始 API 发送，是真语音条不是
  音频附件；核心回 `voice_path`/`voice_duration` 时走这条。
- 语音频道互动（默认关，`voice_channel.py` 侧车，跑在 Bot
  机器上、不是路由器上）：进/退批准
  的语音频道、放歌（带音频附件）、TTS 说话、听人说话本地
  转写回复。有人进批准频道自动跟上、没人自动退，多个频道
  有人优先跟主人所在频道；手动退后本轮不自动跟回。语音里
  喊机器人名字/明显跟它说话才接，普通闲聊不接也不记录，
  冷却防抢话；回复语言按说话人定（日文频道里说中文就用
  中文接、中文频道里说日文就用日文接），频道语言（如
  雑談/イベント日文、中文频中文）只作判不出时的兜底，
  转写自动识别语言、TTS 跟说话人走。转写、回复文字和歌词
  发上麦语音频道自带文字区（同一 voice channel_id 直接发
  消息），发失败回退普通批准频道并记日志；进出提示/错误
  不发任何文字频道。上麦唱歌/放歌时 TTS 只报歌名应一声、
  不念歌词，歌词发语音频道文字区，渲染好在频道里播。
  主人/管理员发
  `/语音频道 开`（日文 `/ボイスチャンネル オン`）登记本
  服务器全部语音频道为白名单并启用，`/语音频道 进/退/停/
  说 文字/放歌` 日常控制。依赖单独装：
  `pip install "discord.py[voice]==2.7.1" "discord-ext-voice-recv==0.5.2a179" "davey==0.1.6" faster-whisper`
  并需系统 ffmpeg 与 libopus。Discord 语音自 2026-03-01
  强制 DAVE 端到端加密，收音要给 voice-recv 的解码器补
  DAVE 解密（侧车已内置补丁）；版本钉死别随手升，升了先
  在自己服务器实测听/说。TTS 命令在 `voice_channel.tts_cmd`
  配置（`{lang}`/`{out}` 占位、文本走 stdin）。
  UDP 被禁时走中继：Discord 语音走 UDP，Bot 机器 UDP 出网
  被禁（只剩 TCP/代理出口）时，语音包经 TCP 连中继端的
  udp-relay 代发。中继端不限路由器：Windows/macOS/Linux/
  NAS/小主机任一台 UDP 通畅、Bot 能 TCP 够到的机器都能跑
  （Extras `udp-relay` 包有各平台版）；路由器只是常见一端，
  RuiNyanRouter 网页「网络」页 UDP 中继卡是现成入口（默认
  端口 1056、token 鉴权、只绑回环/局域网/tailnet）。Bot 端
  在侧车 `data/voice_channel.json` 顶层加
  `"udp_relay": {"host": "<中继端tailnet或局域网地址>", "port": 1056, "token": "<与中继端同一份>"}`，
  或环境变量 `VC_UDP_RELAY=host:port` + `VC_UDP_RELAY_TOKEN`。
  token 不入仓不发群，中继端轮换后两边同步。没配且 UDP
  通畅不用开。主人私信 `/路由器 网络 UDP中继` 看说明+状态。
- 慢任务等待提示（typing + 文案）、投递日志（message_id、
  不重不丢）、B站链接默认不自动解析（`/B站解析 链接`
  显式解析，主人/管理员 `/B站解析 开/关/状态`）。
- 语言口径（上层实现，适配器透传 `default_language`）：
  能确定对方语言按对方语言回复（文字/语音同理），不确定
  用频道默认语言；主人也一样，不设主人例外；指令别名语言
  不能冒充对方语言；明确要求某种语言只管这一条。朗读按文本实际语言。

### 语音频道运行位置与要求

- **跑在哪**：侧车 `voice_channel.py` 跟 Bot 一起跑在 Bot 机器
  上（进频道、收音转写、TTS、放歌都在这台机器），路由器不跑
  语音本身，最多当中继端（见下）。
- **正常不用中继**：Bot 机器 UDP 出网通畅时，语音 UDP 直连
  Discord，不配 `udp_relay`、不用开任何中继。
- **UDP 被禁才配中继**：只剩 TCP/代理出口时才配 `udp_relay`，
  语音包经 TCP 连中继端代发。中继端不限路由器，Windows/
  macOS/Linux/NAS/小主机任一台 UDP 通畅、Bot 能 TCP 够到的
  机器都行（Extras `udp-relay` 包有各平台版）；路由器只是
  常见一端，RuiNyanRouter 的 UDP 中继卡是现成入口。
- **纯本地依赖**：Python + `discord.py[voice]==2.7.1`、
  `discord-ext-voice-recv==0.5.2a179`、`davey==0.1.6`、
  `faster-whisper`（base 模型本地转写、不上传录音），系统需
  `ffmpeg` 与 `libopus`。TTS 走配置的 `voice_channel.tts_cmd`
  本地命令（或自己接的 provider），不配 TTS 就只听不说。
- **硬件建议**：不用 GPU。转写吃 CPU，建议多核 CPU、预留
  约 1GB 内存给侧车+模型（base 模型文件约百 MB 级）；只放歌/
  TTS 不转写时要求低得多。机器太弱先关 `listen` 只放歌说话。

## 配置项

- `bot_token`：机器人令牌。
- `--health`：只读健康契约 JSON（不联网，见 COMMON.md）；
  `health_file` 状态原子写，ready/resumed/disconnect+周期心跳。
- `channel_whitelist`：批准频道 id，**空=没有批准频道、服务器
  消息全部无视**（默认关；批准账本 approved 即时生效；
  未批准频道只有 @机器人/斜杠显式调用、或整个服务器还没有
  批准频道（新服务器）才登记待批准，已批准服务器其他频道
  普通说话不登记，登记后也安静）；
  `guild_whitelist` 非空再叠过滤。
  DM 只主人/管理员/信任名单放行。`seen_file` 入站去重。
  原生斜杠显式 contexts=[0,1]（服务器+DM），followup 按
  2000 切分记投递日志。
- `owner_ids` / `trusted_ids` / `group_kinds` /
  `default_group_kind`（默认 wos 寒霜套）/ `prompt_state_file`：
  契约主人判定、群类型与追问状态，见 COMMON.md「上下文契约」。
- `admin_ids`：主人/管理员 user id（示例 0 换成你的）。
- `default_language`：频道默认语言（如 `ja`）。
- `enable_slash_commands`：原生斜杠命令开关（默认关）。
- `keywords` / `core_path` / `bilibili_auto_parse`（默认关）/
  `delivery_log`：同其他适配器。
- `voice_channel`：语音频道互动配置（默认关，结构见
  config.example.json；运行时状态在 `voice_data/`，不入仓）。
- `udp_relay`（侧车 `data/voice_channel.json` 顶层，可选）：
  UDP 被禁时经中继端 udp-relay 转发语音（不限路由器），见上。

未在真实 Discord 服务器上全量真机验证（自测为离线纯逻辑）；
斜杠命令注册、语音条 flags、语音频道听/说上线前请在自己的服务器实测。
机器人只能删自己发的消息（撤重复靠投递日志里的 id）。
