# examples：配置示例

- `codes_state.example.json`：兑换码状态文件格式，复制为
  `data/codes_state.json` 使用。核心只读这个文件展示 `/兑换码`；
  码从哪来（手工填、自己写巡检脚本抓）由部署方决定，
  巡检与主动推送见 [`core/codes_watch.py`](../core/codes_watch.py)（推送被拒自动暂停该群，`--resume-push` 恢复）。
- `codes_routing.example.json`：按群路由，复制为
  `data/codes_routing.json`，指定每个群 `/兑换码` 默认回哪几款游戏。
- `diss_config.example.json`：怼人（专属功能）配置模板，复制为
  `core/data/diss_config.json` 改占位符（真实配置含目标账号哈希，
  不要提交）；触发判断属上层逻辑，口径见 [`core/diss.md`](../core/diss.md)。

各平台适配器的配置示例在各自目录的 `config.example.json`，
复制为同目录 `config.json` 改占位符即可；`config.json` 已被
.gitignore 挡住，不要把真凭证提交进仓库。
- `generation_settings.example.json`：生成设置（唱歌/生视频/生图
  限谁/冷却/每日上限），复制为 `data/generation_settings.json`。
- `group_admin.example.json`：群管开关结构（默认全关、按群开）。
- `allow.example.json`：批准群与主人/信任名单结构（真实标识
  0600 存 `data/allow.json`，不要提交）。
- `private-overlay/`：私有配置覆盖层目录模板，见
  [`docs/private-overlay.md`](../docs/private-overlay.md)（示例加载器需接线，core 不自动读）。
- `watch_switches.example.json`：巡检三项（兑换码/股票/邮箱）
  开关位，抄作业默认全关。
- `publish.example.json`：多平台投稿开关形状（默认全关、
  不开放给所有人），真实配置在 `data/publish/` 不进仓。
- `link_auto.example.json`：B站链接自动解析按群开关，
  默认关（空列表）。
- `sing_config.example.json`：默认/回退音源（出厂默认绮萱
  Qixuan、回退 CHiAKi）。
- 无 @ 插话（ambient）没有独立配置文件：开关与冷却在桥接/
  上层配置里，抄作业默认关或空配置，口径见
  [`providers/ambient.py`](../providers/ambient.py) 与 [`adapters/COMMON.md`](../adapters/COMMON.md)。
- 自动兑换示例在 [`core/mys_redeem_config.example.json`](../core/mys_redeem_config.example.json)
  （默认关）；大脑状态示例在 [`providers/config.example.json`](../providers/config.example.json)
  （只装状态，凭证 `api.<name>.txt`/`paste.<site>.txt` 本地填）；
  微信 ClawBot 示例在 [`adapters/wechat/config.example.json`](../adapters/wechat/config.example.json)
  （默认关）。
