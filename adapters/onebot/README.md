# OneBot 适配器

接 go-cqhttp / NapCat / Gensokyo 等 OneBot v11 实现，两种接法：

- `http/`：HTTP 上报接收（通用），或 get_updates 长轮询（仅 go-cqhttp）。
- `ws/`：正向 WebSocket（NapCat/Gensokyo），纯标准库自实现 WS 客户端。

两者逻辑相同：提取纯文本（剥 CQ 码与 @机器人）→ 只转发斜杠/# 指令
或关键词 → 调核心 `core/ruimiao_plugin.py` → 发回文本/图片。
各自目录有 README 与 `config.example.json`。
