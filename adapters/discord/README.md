# Discord 适配器（最小骨架）

基于 discord.py，只做指令转发：频道里发 `/`、`#` 指令或关键词
（或 @ 机器人），调核心 `core/ruimiao_plugin.py` 后回复文本/图片。
AI 对话、原生斜杠命令、按钮菜单、主动推送不在骨架里。

## 用法

1. 在 Discord 开发者后台建应用/机器人，拿到 bot token，
   打开 **Message Content Intent**（不然读不到消息文本），
   用 OAuth2 URL 把机器人邀进服务器。
2. `pip install discord.py`
3. `cp config.example.json config.json`，填 `bot_token`
   （也可以设环境变量 `DISCORD_BOT_TOKEN`）。
   **凭证不要提交到仓库**（config.json 已被 .gitignore 挡住）。
4. `python3 forward_discord.py`

## 配置项

- `bot_token`：机器人令牌。
- `core_path`：核心入口路径，留空用 `../../core/ruimiao_plugin.py`。
- `keywords`：不加斜杠也触发的指令词。
- `channel_whitelist`：只服务这些频道 id（数字），空 = 全部。
