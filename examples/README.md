# examples：配置示例

- `codes_state.example.json`：兑换码状态文件格式，复制为
  `data/codes_state.json` 使用。核心只读这个文件展示 `/兑换码`；
  码从哪来（手工填、自己写巡检脚本抓）由部署方决定，
  本仓不带兑换码巡检与主动推送。
- `codes_routing.example.json`：按群路由，复制为
  `data/codes_routing.json`，指定每个群 `/兑换码` 默认回哪几款游戏。

各平台适配器的配置示例在各自目录的 `config.example.json`，
复制为同目录 `config.json` 改占位符即可；`config.json` 已被
.gitignore 挡住，不要把真凭证提交进仓库。
