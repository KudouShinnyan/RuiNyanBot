# NoneBot2 插件

## 用法
1. 把 `ruimiao_nonebot.py` 放进 NoneBot 项目插件目录（如 `src/plugins/`），
   并确保 `load_plugin` / `load_plugins` 能加载到。
2. .env 配置：`RUIMIAO_CORE=/path/to/RuiNyanBot/core/ruimiao_plugin.py`
   （不配则按相对路径找包内核心，把本目录留在包里时可不配）
   可选 `RUIMIAO_KEYWORDS=运势,签到,菜单`
   `RUIMIAO_APPROVED_GROUPS=群号,群号` 批准群（**空=群消息全部
   无视、默认关**，批准账本 approved 即时生效，未批准登记后
   安静）；`RUIMIAO_OWNER_IDS=QQ号` 主人，
   `RUIMIAO_TRUSTED_IDS` 信任、`RUIMIAO_PRIVATE_WHITELIST`
   显式私聊名单（私聊只主人+信任+此名单，空不全放行）。
3. 群里发 `/运势` 等斜杠指令或关键词即触发，回复文本/图片。

无 NoneBot 环境时文件可 import，逻辑函数可单测，matcher 自动跳过。
