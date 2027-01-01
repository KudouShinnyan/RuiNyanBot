# core：秒回核心与全部玩法插件

本地数据 + 本地状态，纯标准库为主（面板卡图渲染需要 Pillow，
唱歌/编曲需要本地引擎，见 [`music.md`](music.md)）。通用入口是
`ruimiao_plugin.py`：先走 `batch1_dispatch.py` 全量调度
（菜单目录 310 条、可见 309 条、隐藏转发 1 条，四语别名等价；
条数以 [`data/batch1/menu_catalog.json`](../data/batch1/menu_catalog.json) 实际计数为准，复核见
[`tools/acceptance.py`](../tools/acceptance.py)），调度不认识时退回内置子集。
其余脚本按功能拆分，也可以单独跑（每个脚本头部有用法）。

```bash
python3 core/ruimiao_plugin.py "/菜单" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "/材料 芙宁娜" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "/生图" --name 昵称 --user-id 123456   # 无参子菜单
python3 core/ruimiao_plugin.py --serve   # stdin/stdout 逐行 JSON，常驻接框架
```

三套模式共用这条秒回受理路径：智能体模式由 agent 接
`needs_ai` 的 `ai_text` 继续思考；半智能体模式由
`providers/` 的 cookie/API 大脑接；纯本地模式只跑本地
确定性逻辑，`needs_ai` 类功能回等待/说明文案，不装成功。

| 文件 | 功能 |
|---|---|
| [`ruimiao_plugin.py`](ruimiao_plugin.py) | 通用入口：全量调度、粘连参数拆分、单次/常驻调用 |
| [`batch1_dispatch.py`](batch1_dispatch.py) | 全量指令调度（菜单目录 [`data/batch1/menu_catalog.json`](../data/batch1/menu_catalog.json)，310 条） |
| [`batch1_foundation.py`](batch1_foundation.py) / [`batch1_fun.py`](batch1_fun.py) / [`batch1_games.py`](batch1_games.py) / [`batch1_act.py`](batch1_act.py) / [`batch1_ext.py`](batch1_ext.py) | batch1 玩法：基础/菜单、娱乐、游戏、行动、扩展（含 B站解析默认关口径） |
| `batch2_*.py` | batch2 玩法：核心、经济、娱乐、游戏、订阅、工具、按钮 |
| `batch3_*.py` | batch3 玩法：棋牌、经济、派对、平台、工具 |
| [`batch4_revive.py`](batch4_revive.py) / [`batch5_atmosphere.py`](batch5_atmosphere.py) | batch4 复活类、batch5 看氛围（默认关、按群开） |
| [`group_admin.py`](group_admin.py) | 群管（默认关按群开：禁言/敏感词/刷屏/入群审核/踢人双开关，平台没接口明说） |
| [`economy.py`](economy.py) | 签到/余额/打工/排行/轮盘/21点；整活债豁免（余额 < -20000 花金币门槛当 0、押注走正常上限、债不清、平回 ≥0 自动恢复；转账/红包/市场/拍卖等价转出走 `--strict-balance` 按真实余额查，豁免不放行） |
| [`fun.py`](fun.py) / [`fun2.py`](fun2.py) / [`soup.py`](soup.py) / [`gacha.py`](gacha.py) | 运势/吃什么、塔罗/算卦、海龟汤、模拟十连 |
| [`guide.py`](guide.py) / [`ja_content.py`](ja_content.py) | 原神/星铁/绝区零/崩坏三角色材料/攻略（本地数据集 + Wiki 同步补齐）、日文内容映射 |
| [`genshin_panel.py`](genshin_panel.py) / [`starrail_panel.py`](starrail_panel.py) / [`zzz_panel.py`](zzz_panel.py) / [`mys_master.py`](mys_master.py) | UID 面板（原神/星铁卡图、绝区零文字版含影画/核心/技能/音擎/驱动盘，Enka 展示柜+本地缓存）；米游社主 cookie 查询（凭证本地 0600、不进仓，限流口径见文件头） |
| [`gear_score.py`](gear_score.py) / [`gacha_import.py`](gacha_import.py) | 装备评分（副词条按角色定位加权，速度/充能阈值档计分，只比同部位同主词条，崩三不硬套）；UIGF/SRGF 抽卡导入（只解析文件不碰凭证，按记录 ID 去重，保底/歪率统计，记录本地 0600 不进仓） |
| [`codes_watch.py`](codes_watch.py) / [`codes_latest.py`](codes_latest.py) | 兑换码巡检/推送/自动兑换调度与最新码展示；主动推送被拒自动暂停该群、`--resume-push` 恢复 |
| [`wos_redeem.py`](wos_redeem.py) / [`wjdr_redeem.py`](wjdr_redeem.py) | 寒霜/无尽自动兑换（登记口径见文件头） |
| [`wos_player.py`](wos_player.py) / [`wos_bear.py`](wos_bear.py) / [`wos_events.py`](wos_events.py) / [`wos_furnace.py`](wos_furnace.py) / [`wos_gallery.py`](wos_gallery.py) | 寒霜玩家/联盟查询（API key 本地自备）、熊坑配比、活动日历、熔炉估算、寒霜图库 |
| [`gallery.py`](gallery.py) | 图库索引与按角色随机（只带逻辑，素材自备见 [`data/gallery/`](../data/gallery/)；存储按 IP·角色名建键同名不串图，本地没有去米哈游四款 BWIKI/同人图源补齐，/图片 IP 角色名 可指定、多义列候选） |
| [`sing.py`](sing.py) / [`arrange.py`](arrange.py) / [`local_sing.py`](local_sing.py) / [`desc_title.py`](desc_title.py) / [`phoneme_map.py`](phoneme_map.py) / [`voice_cmd.py`](voice_cmd.py) / [`voice_silk.py`](voice_silk.py) | 本地唱歌+编曲、标题凝练、跨语种音素映射、朗读/语音回、QQ 语音条转码；口径与音源获取见 [`music.md`](music.md) |
| `image_tools.py` / [`image-tools.md`](image-tools.md) | 像素画/ASCII、图片滤镜、表情包加字拼图、GIF 文字弹跳（Pillow 本地秒回） |
| `light_tools.py` / `light_media.py` / [`light-tools.md`](light-tools.md) | 本地轻量第四批+剩余项：OCR/文档转换/图片处理/图表/二维码识别/条码/小工具/单位换算/背单词/文件整理/音频剪辑/鼓机/节拍器/合唱/电台剧/变声/调音器/对联/打油诗/随机生成/文字冒险/猜歌听音（依赖与限制见 light-tools.md） |
| `diss.py` / [`diss.md`](diss.md) | 怼人模板化（目标/骂词/形式比例全配置、认账号哈希防冒充） |
| `generation_gate.py` / [`generation-settings.md`](generation-settings.md) | 生成设置检查（唱歌/生视频/生图限谁/冷却/每日上限/生图 provider 内置·本地 anima-cpu·自动，指定的人默认不受限；本地口径见 [`anima-image.md`](anima-image.md)，生视频 Wan 备用/写实三模型/自动下载清单见 [`local-video.md`](local-video.md)） |
| [`dispatch_bridge.py`](dispatch_bridge.py) / [`generation_dispatch.py`](generation_dispatch.py) / [`dispatch-bridge/README.md`](dispatch-bridge/README.md) | 调度桥：多账号并行生成选号与本地文件队列派活（可选、默认关，没多账号本机照常） |
| [`image_reuse.py`](image_reuse.py) | 改图结果复用缓存（原图哈希+规范化要求、public/private 隔离、私聊成品不进群） |
| [`possession.py`](possession.py) | 夺舍后端参考实现（go-cqhttp 兼容 OneBot 接口、只绑 localhost、token 不入仓） |
| [`watch_status.py`](watch_status.py) | 巡检三项全专属（专属菜单列状态开关，订阅页/群菜单/搜索不露，直达指令保留）；开关位 `data/watch_switches.json`，守护进程每轮读 `enabled`，状态文件缺失如实显示未配置 |
| [`subscription_poll.py`](subscription_poll.py) | 订阅巡检 |
| [`template_lib.py`](template_lib.py) | 模板库+每周补库（唱歌旋律/歌词、编曲风格、动态漫剧本、互动剧情多题材、怼人招呼文案；[`data/template_lib.json`](../data/template_lib.json)，哈希去重、结构校验、同周幂等，每周一随插件数据更新每类补3条） |
| [`templates.py`](templates.py) | 纯本地随机模板库（怼人/招呼/道谢/整活/祝福，智能体优先临场发挥、模板兜底） |
| `brick.py` / [`brick.md`](brick.md) | 闷砖完整玩法与规则 |
| [`brain_menu.py`](brain_menu.py) | 大脑切换/凭证管理指令入口（实现见 [`providers/brain_menu.py`](../providers/brain_menu.py)） |
| [`claim_queue.py`](claim_queue.py) | 群回复合并 claim 队列参考实现（一次 claim 最老一组、同组单 worker、租约恢复） |
| [`codes_channel.py`](codes_channel.py) / [`codes_push.py`](codes_push.py) | Discord 推码子频道、按游戏推码开关（纯本地可用） |
| [`context_contract.py`](context_contract.py) / [`prompt_state.py`](prompt_state.py) / [`inbound_seen.py`](inbound_seen.py) | 适配器→核心上下文契约、秒回追问状态、入站事件去重（各适配器共用单一实现） |
| [`extra_samples.py`](extra_samples.py) / [`guzheng.py`](guzheng.py) | 额外真采样乐器渲染、真古筝采样（弯音/刮奏） |
| [`group_kind.py`](group_kind.py) / [`group_switch.py`](group_switch.py) | 群游戏类型、群/频道总开关（纯本地可用，状态存 data/） |
| [`image_mode.py`](image_mode.py) / [`image_records.py`](image_records.py) | 菜单/面板图片·文本显示模式、生图记录（按人登记可查） |
| [`manju.py`](manju.py) / [`manju_assets_build.py`](manju_assets_build.py) | 旧名兼容转发入口（已改名 motion_comic 系列） |
| `media_tools.py` / [`media-tools.md`](media-tools.md) | 转文字/字幕/压缩视频/GIF（本地 Whisper + ffmpeg） |
| [`midi_channels.py`](midi_channels.py) | MIDI 渠道与本地缓存索引（翻唱找谱） |
| [`migration.py`](migration.py) | 状态迁移（换平台/群迁移，模糊匹配只提示确认） |
| `motion_comic.py` / `motion_comic_assets_build.py` / [`motion_comic.md`](motion_comic.md) | 本地动态漫流水线、资产建库与口径（`/漫剧` 只指引） |
| [`music_video.py`](music_video.py) / [`pv.py`](pv.py) | 音乐视频本地渲染、唱歌 PV（频谱律动+逐字歌词等形态） |
| `mys_redeem.py` / [`auto-redeem.md`](auto-redeem.md) | 米哈游自动兑换+邮箱 cookie 登记（默认关、自愿登记） |
| [`output_records.py`](output_records.py) / [`output_cleanup.py`](output_cleanup.py) | 统一产出记录（按人登记）、产出清理（主人专属、默认关） |
| [`owner_ops.py`](owner_ops.py) / [`update_cmd.py`](update_cmd.py) | 主人跨平台通知/新群批准/专属运维、`/更新` 统一入口 |
| `publish.py` / [`publish.md`](publish.md) | 本地多平台批量投稿（默认关、风险标级，见 publish.md） |
| [`redeem_notify.py`](redeem_notify.py) | 自动兑换通知跟随（按人+游戏系+登记号记通知地） |
| [`reserved_qq.py`](reserved_qq.py) | QQ 登录端预留能力执行映射（官方 Bot 无接口项默认关、登录端生效） |
| [`sfx.py`](sfx.py) | 音效合成+环境音（纯合成无素材） |
| [`spine_proto.py`](spine_proto.py) | Spine 式骨骼动画原型（自研 rig，非官方运行时，实验） |
| `story.py` / [`story.md`](story.md) | 互动剧情（多题材分支，不限战斗） |
| [`voice_settings.py`](voice_settings.py) | 音源设置专属私聊入口（默认/回退音源） |
| [`wx_login.py`](wx_login.py) | `/微信登录` 专属入口（私信指定的人发才拉二维码、默认不自动拉码；小号群路线实验未验，见 [`adapters/wechat/`](../adapters/wechat/)） |

设计口径：本地已有的直接发；本地没有的先查对应来源，查到就发
并补进本地，下次秒回；实在查不到才说查过了没有。指令说明与
实际返回保持一致，示例指令必须原样可跑（含无参子菜单）。

注：`economy.py` 的 `adjust` 子命令与 `--rule-break` 是给上层桥接的内部接口（结算发奖、指定用户玩法），只能本地命令行调用，不要把群消息文本直接透传成这些参数。`brick.py` 的 `--rule-break` 与 `step`（埋砖踩中检查）同理，见 [`brick.md`](brick.md)。
