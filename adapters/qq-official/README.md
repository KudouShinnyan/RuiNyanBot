# QQ 官方机器人适配器（最小骨架）

走 QQ 官方机器人开放平台（q.qq.com）的 webhook 回调 + HTTP API，
纯标准库。只做指令转发：群里 @ 机器人发 `/`、`#` 指令或关键词，
调核心 `core/ruimiao_plugin.py` 后被动回复。

**这是骨架，不是完整桥**：AI 对话、主动发言、群管、图片/语音发送、
获取群内全部消息等上层逻辑都不在里面；回调签名校验只留了 TODO，
生产部署前请对照[官方文档](https://bot.q.qq.com/wiki/)补齐并核对
事件字段与 ACK 格式。

## 用法

1. 在 q.qq.com 建机器人，拿到 AppID / AppSecret，开通群聊场景。
2. `cp config.example.json config.json`，填 `app_id` / `app_secret`
   （也可以设环境变量 `QQ_BOT_APP_ID` / `QQ_BOT_APP_SECRET`）。
   **凭证不要提交到仓库**（config.json 已被 .gitignore 挡住）。
3. `python3 forward_qq_official.py`，把监听端口用反向代理/隧道
   暴露成公网 HTTPS，填到开放平台的回调地址。
   不想暴露端口的，改走官方 WebSocket 网关：事件结构相同，
   把收事件那段换掉即可，转发逻辑不用动。

## 配置项

- `app_id` / `app_secret`：开放平台凭证。
- `listen_host` / `listen_port`：webhook 监听地址。
- `core_path`：核心入口路径，留空用 `../../core/ruimiao_plugin.py`。
- `keywords`：不加斜杠也触发的指令词。
- `group_whitelist`：只服务这些群的 group_openid，空 = 全部。

## 说明

- 官方给的是 openid 不是真 QQ 号，骨架直接拿 member_openid 当
  稳定身份传给核心（签到记账、运势种子都按它记，改昵称不串号）。
- 被动回复带触发消息的 `msg_id`；主动发言要群主在机器人资料卡
  开启对应权限，骨架里没做。
- 回复带图（面板卡图等）需要先走官方文件上传接口拿到 media 再发，
  骨架只发文字，按需补。
