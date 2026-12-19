# core：秒回核心

本地数据 + 本地状态，纯标准库（面板卡图渲染需要 Pillow）。
入口是 `ruimiao_plugin.py`，其余脚本按功能拆分，由入口子进程调用，
也可以单独跑（每个脚本头部有用法）。

```bash
python3 core/ruimiao_plugin.py "/材料 芙宁娜" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py --serve   # stdin/stdout 逐行 JSON，常驻接框架
```

| 文件 | 功能 |
|---|---|
| `ruimiao_plugin.py` | 通用入口：指令分发、菜单、单次/常驻两种调用 |
| `fun.py` | 运势、吃什么（稳定身份种子，同人同日不变） |
| `fun2.py` | 塔罗、算卦等娱乐（含日文展示映射） |
| `economy.py` | 签到/余额/打工/排行/轮盘/21点（金币经济，凌晨 4 点游戏日界） |
| `gacha.py` | 模拟十连（按人记垫抽/大小保底） |
| `guide.py` | 角色材料/攻略（本地数据集 + Wiki 同步/补齐） |
| `genshin_panel.py` / `starrail_panel.py` | UID 展柜面板与卡图（Enka 公开数据） |
| `codes_latest.py` | 读本地兑换码状态文件（巡检/推送不在本仓） |
| `soup.py` | 海龟汤开局/提示/揭晓（提问判断需上层 AI 或人工主持） |
| `brick.py` | 闷砖完整玩法：抽/敲/送/偷/抢/合成/埋/我的闷砖/护砖符，返回 mute action 由桥接层执行真禁言 |
| `brick.md` | 闷砖完整规则、数值表、文案口径与接入方式（mentions / mute_supported / 埋砖踩中检查） |
| `wos_bear.py` | 熊坑配比计算（盾:矛:射） |
| `wos_events.py` | 寒霜/无尽活动日历 |
| `wos_furnace.py` | 熔炉材料估算 |
| `diss.md` | 怼人（专属功能）配置与口径说明，触发判断属上层逻辑不在核心内，模板见 `examples/diss_config.example.json` |

设计口径：本地已有的直接发；本地没有的先查对应来源，查到就发
并补进本地，下次秒回；实在查不到才说查过了没有。指令说明与
实际返回保持一致，示例指令必须原样可跑。

注：`economy.py` 的 `adjust` 子命令与 `--rule-break` 是给上层桥接的内部接口（结算发奖、指定用户玩法），只能本地命令行调用，不要把群消息文本直接透传成这些参数。`brick.py` 的 `--rule-break` 与 `step`（埋砖踩中检查）同理，见 `brick.md`。
