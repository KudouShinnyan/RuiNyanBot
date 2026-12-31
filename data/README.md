# data：本地数据集与运行时状态

秒回原则：固定数据、规则表、模板存本地，指令直接填入返回；
网络只用于定期同步、本地缺失补齐，或本质实时的查询（面板、天气类）。

## 随仓数据集（文本 JSON）

| 文件 | 内容 | 来源 |
|---|---|---|
| [`plugin/genshin_characters.json`](plugin/genshin_characters.json) | 原神角色材料/攻略数据（128 个角色） | 哔哩哔哩游戏 Wiki 原神站同步 |
| [`plugin/starrail_characters.json`](plugin/starrail_characters.json) | 星铁角色材料/攻略数据（105 个角色） | 哔哩哔哩游戏 Wiki 星铁站同步 |
| [`plugin/zzz_characters.json`](plugin/zzz_characters.json) | 绝区零角色材料/攻略数据（65 个角色） | 哔哩哔哩游戏 Wiki 绝区零站同步 |
| [`plugin/bh3_characters.json`](plugin/bh3_characters.json) | 崩坏三角色材料/攻略数据（124 个角色） | 哔哩哔哩游戏 Wiki 崩坏三站同步 |
| [`plugin/aliases.json`](plugin/aliases.json) | 角色别名表（原神 905 / 星铁 633 / 绝区零 207 / 崩坏三 221 条，含昵称叫法） | 参考喵喵插件别名数据整理 + 手工补充 |
| [`wos_events.json`](wos_events.json) | 寒霜启示录/无尽冬日活动周期（来源与置信度写在文件内） | 社区 Wiki 多源核实 |
| [`wos_furnace.json`](wos_furnace.json) | 熔炉升级材料表（估算口径写在文件内） | 社区工具站核实 |
| [`bear_layout/`](bear_layout/) | 熊坑布局成品图+Excel（中/日/英，下载就能用）与排布说明 | 见该目录 README |
| [`gallery/`](gallery/) | 图库索引格式说明与占位示例图（真图自备保留署名） | 见该目录 README |
| [`batch1/menu_catalog.json`](batch1/menu_catalog.json) | 菜单目录 308 条（可见 307、隐藏转发 1；四语别名、分类、示例） | 随插件维护 |
| [`batch1/enemy_index.json`](batch1/enemy_index.json)、`batch3/catalog_*.json` | 玩法目录数据 | 随插件维护 |

更新角色数据：`python3 tools/sync_data.py`（见 tools/README.md）。
上表数字以各 JSON 的 `characters` 实际计数为准（周更后以文件为准，
[`tools/acceptance.py`](../tools/acceptance.py) 会打印实际菜单条数与角色数复核）。

## 运行时状态（不进仓，首次运行自动创建）

`economy_state.json`（金币）、`gacha_state.json`（抽卡垫抽）、
`soup_state.json`（海龟汤对局）、`eat_state.json`（吃什么历史）、
面板缓存 `genshin/`、`starrail/`、兑换码 `codes_state.json` /
`codes_routing.json`（格式见 examples/）。

这些文件含用户数据，已在 .gitignore 里挡住；备份/迁移时拷整个
data 目录即可。部署后从零开始记账，不带任何人的历史状态。
