# Telegram 适配器（最小骨架）

纯标准库长轮询，不用装任何包。只做一件事：把 `/`、`#` 指令或关键词
转发给核心 `core/ruimiao_plugin.py`，把回复发回。AI 对话、按钮菜单、
主动推送不在骨架里，需要的自己加。

## 用法

1. 在 Telegram 里找 @BotFather 建机器人，拿到 bot token。
   群里要能收到普通消息，记得在 BotFather 关掉 Group Privacy
   （或只用指令触发，那就不用关）。
2. `cp config.example.json config.json`，填 `bot_token`
   （也可以不写文件，设环境变量 `TELEGRAM_BOT_TOKEN`）。
3. `python3 forward_telegram.py`

## 配置项

- `bot_token`：BotFather 给的令牌。**不要提交到仓库**（已在 .gitignore 里挡了 config.json）。
- `core_path`：核心入口路径，留空用 `../../core/ruimiao_plugin.py`。
- `keywords`：不加斜杠也触发的指令词。
- `chat_whitelist`：只服务这些 chat id，空 = 全部。

回复带图（面板卡图、熊坑图）时骨架只发文字提示文件路径，
要真发图请按 Bot API 的 sendPhoto multipart 补上上传逻辑。
