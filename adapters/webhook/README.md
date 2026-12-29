# 通用 Webhook 转发

任何能发 HTTP POST JSON 的系统都能接。纯标准库。

## 用法
1. `cp config.example.json config.json`
2. 在 `config.json` 里设置 `secret`（不设拒绝启动），`python3 forward_webhook.py`（默认 127.0.0.1:5702）
3. POST JSON（请求头带 `X-Ruimiao-Secret: <你的secret>`）：`{"text":"/运势","name":"昵称","user_id":"123","group":"群名"}`
   响应即回复 JSON `{ok,text,image_path?}`；请求带 `reply_url` 时还会把回复 POST 回去。

## 配置项
- `field_map`：你的 JSON 字段到核心字段的映射，支持点号嵌套如 `message.text`
- `secret`：**必填**，为空拒绝启动（默认关）；请求头 `X-Ruimiao-Secret` 须与它一致才处理
- `default_reply_url`：默认回推地址
- `keywords` / `trigger_prefix` / `core_path`：同其他适配器
