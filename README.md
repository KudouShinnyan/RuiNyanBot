# RuiNyanBot（锐喵）

跨 QQ / Telegram / Discord 的群机器人，秒回指令 + AI 对话。
重点两块：**米哈游四款**与**创作工具**。

- **原神 / 崩坏：星穹铁道 / 绝区零 / 崩坏三**：四款兑换码巡查、
  推送与自动兑换（通知跟随最后查看状态的地方）、米游社签到与
  私人便签、角色攻略/材料/别名本地秒回、抽卡模拟与期望；
  原神/星铁另有 UID 面板卡图、双爆分、深渊/幻想真境剧诗与
  图库；绝区零有 Enka 展示柜面板（文字版）、装备评分与
  UIGF/SRGF 抽卡记录导入。崩坏三战绩、伤害计算在后续批次，
  未做的如实标、不会冒充已完成。
- **创作工具**：本地唱歌+编曲（可切换音源、工程/MIDI 按需发）、
  动态漫现编分镜、生图/生视频、互动剧情、语音朗读与语音回复，
  加音效/环境音合成、转文字/字幕/压缩视频、OCR/文档转换/
  图片处理/图表等本地轻量工具。

菜单目录 310 条指令（可见 309 条，隐藏转发 1 条；四语别名等价），
batch1-5 玩法、群管、经济等都在仓里。条数以
[`data/batch1/menu_catalog.json`](data/batch1/menu_catalog.json) 实际计数为准，数法与复核见
[`tools/acceptance.py`](tools/acceptance.py)（打印目录/可见/隐藏三数）。

四类模式，按「谁当大脑」分。共同点：本地掌握身份/记忆/群规矩/
账本/权限并负责执行与拍板，模型只是被本地标签喂上下文、出主意
的可替换大脑，换模型不换本体。生图/生视频/语音等生成能力另按
provider 分档混搭，不改变对话大脑属于哪一类：

- **智能体**：交给 Muse 这类 AI agent 驱动，功能最全。秒回
  指令走本地核心先受理，自由对话、上下文发挥、现编歌词、扒谱
  还原、生图、查资料、维护仓库由 agent 在后面完善。交接方法、
  人设口径文件见 [`agent/`](agent/README.md)。
- **半智能体（官方 API）**：官方 API 原生接入当大脑（自填 `base_url` + key +
  模型名）。API 有 system 角色，规则直接下发，不用催眠；本地
  仍用标签喂上下文、用动作标记协议接结果并解析校验兜底。
  按量计费，稳定性按官方接口走。见
  [`providers/README.md`](providers/README.md)。
- **半智能体（cookie 网页版）**：cookie 网页版当大脑。网页版没有 system 角色，靠
  催眠词模板把身份/规矩/动作标记协议喂进去，本地解析校验
  兜底。能用免费档，但 cookie 会过期、可能被风控，默认关、
  标实验。见 [`providers/README.md`](providers/README.md)。
- **纯本地**：没有 AI 大脑，纯程序运行。不是离线——QQ官方 /
  Telegram / Discord / OneBot / NoneBot 等平台照接，兑换码
  巡检等联网功能照常；只是聊天与判断走本地确定性规则/模板/
  数据，拉下来就能跑。效果可差一截但功能完整，零模型成本、
  最稳；现场生成类可另接 API 兜底（自填 key，默认关）。

> **现状（如实标注）**：秒回核心与 batch 玩法能直接跑（下方示例
> 指令原样实测过，含无参子菜单）；QQ官方（webhook+WS 网关）/
> Telegram / Discord / OneBot（HTTP/正向 WS/反向 WS）/ NoneBot /
> Webhook 适配器配置好就能用，未真机验证的路径在各适配器 README
> 里如实标了。微信分两条：ClawBot 私聊适配器已通（只能绑定账号单聊，见
[`adapters/wechat/`](adapters/wechat/)）；微信小号群机器人（Agent WeChat 路线）未登录
成功、标实验未验、默认关，不声称已通。音源/音色库/
> 图库真图等授权或大文件不打包本体，给获取方式与目录（见
> [`core/music.md`](core/music.md)、[`data/gallery/`](data/gallery/)）；熊坑布局成品图+Excel 随仓
> 分发（GitHub 文本通道带 `.b64` 版、安装时解码，Gitee 带二进制）。

配套仓库：[RuiNyanRouter](https://github.com/KudouShinnyan/RuiNyanRouter)
（能 SSH 的路由器的轻量工具全家桶，Tailscale 卡片、SSH 自动恢复等，
专属菜单里的路由器入口调它）与
[router-tailscale](https://github.com/KudouShinnyan/router-tailscale)
（路由器/NAS 上跑 Tailscale 精简版当出口，微信等走它的 SOCKS5）。

## 功能一览

核心指令（`/`、`#` 前缀、粘连参数如 `/材料芙宁娜`，或直接发
指令词都可以；完整目录 310 条、菜单可见 309 条，发 `/菜单` 按分类看）：

| 指令 | 说明 |
|---|---|
| `/菜单` | 功能菜单可见 309 条（目录 310 条，隐藏转发指令 1 条不进菜单；分类展开/搜索；创作三级菜单（音乐/语音/图像视频/处理工具），文案并入整活；开头说明可自由对话、指令只是快捷方式） |
| `/材料 [角色名]` | 无参=今日能刷材料，带角色=该角色材料（认别名，如王小美=甘雨） |
| `/攻略 角色名`（不带游戏名跨四款对，撞名追问；也可带游戏名） | 角色攻略/材料（本地数据） |
| `/面板 UID [角色]`、`/面板 星铁 UID`、`/面板 绝区零 UID [代理人]` | 展柜面板，原神/星铁带角色出卡图（需联网 + Pillow），绝区零文字版含影画/核心/技能/音擎/驱动盘，本地缓存秒回 |
| `/装备评分 游戏 角色 部位 主词条 副词条` | 圣遗物/遗器/驱动盘副词条加权评分（按角色定位，速度/充能按档计分，只比同部位同主词条；崩三不硬套） |
| `/抽卡导入` | 导入 UIGF/SRGF 抽卡记录文件看保底/歪率统计（只解析文件，不碰凭证、不走 authkey 代拉；按记录 ID 去重） |
| `/兑换码 [原神\|星铁\|绝区零\|崩坏三\|无尽\|寒霜]` | 按群路由展示；巡检/推送/自动兑换见 [`core/codes_watch.py`](core/codes_watch.py) 与守护进程 [`tools/codes_daemon.py`](tools/codes_daemon.py) |
| `/运势` `/吃什么` `/塔罗` `/算卦` `/海龟汤` | 娱乐（稳定身份种子，同人同日不变） |
| `/签到` `/余额` `/打工` `/排行` `/轮盘` `/21点` `/抽卡` | 金币经济与小游戏（整活债豁免口径见 [`core/README.md`](core/README.md)） |
| `/闷砖` 一套 | 7 档砖、敲人禁言、偷抢反噬、合成、埋砖、护砖符，见 [`core/brick.md`](core/brick.md) |
| `/唱歌` `/编曲` | 本地音源唱歌（默认纯干声）/现编纯音乐/带伴奏，菜单看 `/音乐`；`/唱歌编曲` 隐藏转发（无参直达音乐菜单），见 [`core/music.md`](core/music.md) |
| `/音效` `/环境音` | 本地合成梗音效/8bit/警报/恐怖与雨声/海浪/篝火/深夜电台等环境音，纯合成无素材，见 [`core/music.md`](core/music.md) |
| `/转文字` `/字幕` `/压缩视频` | 本地 Whisper 转稿/出字幕文件（可硬字幕烧 mp4）、ffmpeg 压视频/截 GIF，先发指令再发文件，见 [`core/media-tools.md`](core/media-tools.md) |
| `/像素画` `/滤镜` `/表情包` `/动图` | 头像转像素风/ASCII 字符画、胶片/漫画网点/故障/老照片滤镜、加字/拼图/九宫格表情包、GIF 文字弹跳，Pillow 本地秒回，见 [`core/image-tools.md`](core/image-tools.md) |
| `/OCR` `/文档转换` `/图片处理` `/图表` `/二维码识别` `/小工具` `/单位换算` | 本地轻量工具：图片提字、PDF/Word/Excel 互转合并拆分、压缩/去背景/证件照、数据图表、二维码识别、密码/哈希/时间戳等小工具、单位换算，见 [`core/light-tools.md`](core/light-tools.md) |
| `/查票 [日期] 出发 到达` | 查 12306 火车余票（只查不订，参数顺序放宽，默认路线可配，守护进程默认关），见 [`core/q12306.md`](core/q12306.md) |
| `/余票提醒 添加 日期 出发 到达` | 12306 余票提醒（主人/信任名单私信登记、通知主人私信、默认关，只提醒不订票），见 [`core/q12306.md`](core/q12306.md) |
| `/鼓机` `/节拍器` `/合唱` `/电台剧` `/变声` `/音频剪辑` `/调音器` | 本地音频：鼓点循环、节拍器、双音源合唱、多角色电台剧（需 TTS 命令）、变声、音频剪辑、测音高，见 [`core/light-tools.md`](core/light-tools.md) |
| `/对联` `/打油诗` `/随机生成` `/文字冒险` `/背单词` `/猜歌 听音` | 本地词库/状态机：对联、打油诗、随机生成器、多结局文字冒险、单词卡导出 Anki、听音猜歌，见 [`core/light-tools.md`](core/light-tools.md) |
| `/动态漫` | 本地动态漫：任意主题现编剧本分镜+立绘分层动作+镜头推拉+TTS 配音字幕音效，`/动态漫 雨天借伞`；`/动态漫 工程` 导出可再编辑分镜（真漫剧后续另做，`/漫剧` 只指引），见 [`core/motion_comic.md`](core/motion_comic.md) |
| `/投稿` | 本地多平台批量投稿（默认主人私信专属、全平台默认关；主人可开放给所有人，分人隔离+首次风险确认）：B站走 biliup 本地接口，Pixiv/5sing 网页接口标中风险（自动 AI 标注），小红书创作者接口实验标高风险，YouTube 官方 API 已接通，niconico 网页投稿接口实验标中-高风险，抖音/快手/汽水/网易云音乐人/QQ音乐人浏览器自动化主人私信专属标高风险（要在机子浏览器直接登录、切账号麻烦、消耗大要智能体盯，不开放群里/群友，纯本地跑不了；音乐人签约短信/版权材料需本人配合），cookie 邮件登记一封多平台；不带文件按平台类型默认投最近产出（Pixiv→最近图、B站→最近视频、5sing→最近音频，产出按人登记）；`/投稿 状态` 看开关与风险；生成产出清理在专属设置 `/产出清理`（默认关，期限/数量/体积三档，先预览确认才删，已投稿默认保留可改一并清），见 [`core/publish.md`](core/publish.md) |
| `/生图` `/生视频` | 生成图片/短视频，无参二级子菜单+追问、带参直接做（provider 分档，限额见生成设置） |
| `/说` `/语音回` | 朗读 / 语音回复（异步指令，不触发没响应误报） |
| `/熊坑` `/熔炉` `/活动` `/玩家查询` `/联盟查询` | 寒霜/无尽：布局成品图、熔炉估算、活动日历、玩家/联盟查询 |
| `/自动兑换` | 原神+星铁+绝区零+崩坏三自动兑换/米游社签到登记（cookie 三路登记，四款正式巡查；签到/便签四款）；寒霜+无尽按群分游戏登记 |
| batch1-5 玩法 | 棋牌/派对/经济/订阅/工具/看氛围等，菜单里按分类看，脚本在 `core/batch*.py` |

四类模式能力对比：

| 功能 | 智能体 | 半智能体（官方 API） | 半智能体（cookie 网页版） | 纯本地 |
|---|---|---|---|---|
| 秒回指令（目录 310 条） | ✅ 本地核心 | ✅ 本地核心 | ✅ 本地核心 | ✅ 本地核心 |
| 聊天/上下文 | ✅ agent 思考 | ✅ 官方 API+本地标签 | ✅ 网页版+催眠词/本地标签 | ⚠️ 模板库随机抽（[`core/templates.py`](core/templates.py)） |
| 认人 | ✅ | ✅ 本地身份标签协议 | ✅ 本地身份标签协议 | ✅ 本地账号标识 |
| 无@插话 | ✅ 上下文判断 | ⚠️ 本地预筛收紧防吵 | ⚠️ 本地预筛收紧防吵 | ⚠️ 关键词/模板，默认克制 |
| 唱歌/编曲 | ✅ 现编词曲+本地渲染 | ✅ 逐字音符表协议+本地渲染 | ✅ 逐字音符表协议+本地渲染 | ✅ 本地模板旋律+渲染（需装引擎） |
| 生图/生视频 | ✅ agent 能力 | ✅ 生图 provider（可带参考图） | ⚠️ 看网页版能力/provider 混搭 | ⚠️ 外接 API 兜底（自填 key） |
| 点唱还原 | ✅ 找谱/凭记忆明说 | ⚠️ 大脑给音符表、本地校验 | ⚠️ 大脑给音符表、本地校验 | ⚠️ 模板旋律整活版明说 |
| 工具/联网查资料 | ✅ | ⚠️ 提示词模拟指令解析 | ⚠️ 提示词模拟指令解析 | ⚠️ 本地数据+定期抓取 |
| 兑换码巡检/推送 | ✅ 守护进程+有新码唤醒 | ✅ 同左 | ✅ 同左 | ✅ 守护进程模板直发 |
| 成本 | agent 额度 | API 按量计费 | cookie 免费档 | 零模型成本（自备机器） |
| 稳定性 | 高 | 高（官方接口） | cookie 有过期/风控风险（标实验） | 最高 |

秒回口径：固定数据、规则表、模板和用户状态都存本地，指令直接
填入返回，不临时抓网页；本地没有的先查对应来源，查到就发并补进
本地，下次秒回；实在查不到才说查过了没有。游戏日界为凌晨 4 点，
与签到/连签统一。

<details>
<summary><b>专属功能：怼人（上层逻辑，模板 + 口径）</b></summary>

有人骂机器人或主人时稍微回怼一两句：目标发言命中骂词/指代词
先粗筛，再由 AI 结合上下文精准判断真骂才怼，带冷却防刷屏，
形式多数文字、偶尔语音、很少唱歌。设置走私信自然语言
（加/删目标、改关键词、开关），只有主人 + 信任名单可设置，
群里不露设置；主菜单「专属功能：/唱歌 /怼人设置」一行仅指定
的人私聊可见。配置模板见
[`examples/diss_config.example.json`](examples/diss_config.example.json)，
完整口径见 [`core/diss.md`](core/diss.md)。触发判断在上层：
智能体由 agent 按上下文精准判断，半智能体（官方 API / cookie 网页版）走大脑 provider，
纯本地用 [`core/diss.py`](core/diss.py) 粗筛 + [`core/templates.py`](core/templates.py) 模板兜底。

</details>

<details>
<summary><b>专属功能：生成设置 + 音源设置（限制/默认音源/回退音源）</b></summary>

消耗型生成按需软限制：每样可配谁能用（指定的人/所有人/关）、
每人冷却、每日上限（按人或按群）。唱歌分两档分别配：本地唱歌所有人可用、每人冷却 3 分钟，Suno 唱歌默认指定的人不限次（只说「唱歌」默认改本地档），
生视频所有人冷却 30 分钟每群每天 5 条、生图所有人不限；
指定的人默认不受限（菜单不显示这条）。私聊 `/生成设置`
看口径，主人自然语言改、信任名单只能看，群里不露。
配置模板见
[`examples/generation_settings.example.json`](examples/generation_settings.example.json)，
完整口径见 [`core/generation-settings.md`](core/generation-settings.md)。

音源同理：私聊 `/音源设置` 看默认音源与默认回退音源
（出厂默认绮萱、回退 CHiAKi、回退挑选 30 秒），主人自然语言改
（「默认音源改成 CHiAKi」「回退音源设为绮萱」），信任名单只能看。
默认可设非商用（没点名唱的歌索取音频/工程自动回退），回退只能选
可商用、设非商用拒绝不落盘。配置模板见
[`examples/sing_config.example.json`](examples/sing_config.example.json)，
口径见 [`core/music.md`](core/music.md)。

</details>

<details>
<summary><b>自动兑换：原神 + 星铁优先，寒霜 + 无尽随后</b></summary>

**原神/星铁**：新码推送后本地轻量脚本拿登记的米游社 cookie
直连官方兑换接口自动兑换，米游社签到同套。cookie 三路登记：
邮箱最推荐（展示邮箱自动跟随实际扫信账号、手填对不上就不展示，`mys_redeem.py check-mail --online` 自检，纯本地配置教程见 [`core/auto-redeem.md`](core/auto-redeem.md)；绑定码防误绑，处理后删原信）、私信
可以发（带绑定码，提示平台可见）、群里千万别发（发了作废提醒
撤回）。登记时一并记邮箱，签到验证码先本地 OCR 识别，识别不到
把验证码图片发登记邮箱看图回字符，滑动/点选起临时链接页滑完
自动继续，群里 @ 提醒带游戏昵称+UID 后4防误绑，不接打码平台。
绝区零/崩坏三已正式巡查（与原神/星铁同规格：米游社官方帖+游戏公告+搜索+Wiki 补漏，前瞻一期通常 1 个码不套原铁三码节奏），登记时一并存角色、新码自动兑；签到/便签四款都有（有角色才签）。私人便签（树脂/开拓力等）只私聊本人看。默认关、自愿登记，
cookie 只存本地 0600 不进群不进仓，随时注销删除。

**寒霜/无尽**：新码推送后给登记过的人自动兑换，结果按通知地
分组发回。单游戏群 `/自动兑换` 直接登记该群游戏；兼顾两款的群
带游戏名（`/自动兑换 寒霜 ID 区号`、`/自动兑换 无尽 ID 王国`），
没带追问选哪个；私聊无参/查看四款（原神/星铁+寒霜+无尽）一起显示。寒霜 `/自动兑换` 回复会提 WhiteoutRedeem 与 WosTime 本身也能自动兑换、可直接去那边登记兑换。通知跟随：结果/验证码提醒按登记号分别发（私信号默认固定私信、各群号默认跟随各自登记群，不合并拽走；私信 `/自动兑换 跟随`/`/自动兑换 私信` 才统一该系全部号，群里 `/自动兑换 固定` 只固定当前通知在本群的号；状态全跟随时省略通知行）。完整口径见 [`core/auto-redeem.md`](core/auto-redeem.md)。

</details>

<details>
<summary><b>看门狗：桥接掉线自动恢复</b></summary>

每分钟巡检 QQ/Telegram/Discord 等桥接的真实连接状态（进程活着
≠ 在线，心跳会骗人），掉线自动重启，QQ 沙箱回落节流重试正式
环境，机器更换丢 systemd unit 时从 workspace 自愈重装。QQ 新
机器人首次 READY 起 72 小时走慢档（巡检不变、只慢重启/重连，
理由与参数见 QQ 适配器 README「防封」）。主看门狗本地定时
每分钟跑（不挂智能体定时任务）+ 备用巡检双层，持续掉线
超过 10 分钟才喊人，防刷屏。脚本、
配置模板、systemd timer 和适配说明见
[`tools/watchdog/`](tools/watchdog/README.md)。

</details>

<details>
<summary><b>本地巡检：兑换码 / 股票 / 邮箱守护进程</b></summary>

巡检本地化，守护进程常驻、没事不唤醒智能体：兑换码平时每
5 分钟、前瞻直播每 1 分钟蹲守，有新码才唤醒润色推送，源连续
失败 3 轮报最后成功时间；股票交易时段每 1 分钟本地查价、时段外
休眠，触发才唤醒提醒不替下单；邮箱每日查一次（申诉回复、cookie
登记、验证码回信共用同一邮箱框架，不限单一用途）。巡检三项全专属：
订阅页/群菜单/搜索不露，私聊指定的人在专属菜单（`/专属功能`）
看三项状态与开关；`/兑换码巡检` `/股票巡检` `/邮箱巡检` 直达指令
保留、权限不变，指定的人可加 `开|关`。寒霜兑换码源：
WoSTools/WhiteoutRedeem/WosTime 实测有效单源先推，
buffbuff/GamesRadar 互校。菜单/面板可切 Yunzai 式图片排版：专属
`/显示模式 菜单 图片|文本`、`/显示模式 面板 图片|文本`
（旧名 `/图片模式` 同义；指定的人私聊看、主人改，菜单默认图片（主菜单图底有 `/菜单 文字` 提示）、面板独立默认文本，已手动改过的不被覆盖，
本地 Pillow 渲染秒出，渲染不了自动退回文本，图片菜单只发图
不带额外文字免得气泡拉宽；面板同理（图片模式只发图、文本模式
只发文字，深渊/全部角色/角色详细卡同口径），面板图左上头像
优先玩家自己的游戏头像（Enka 头像字段，下载缓存），拿不到退回
锐喵头像/占位；纯本地只需 Pillow，头像图缺失画占位；
菜单图片显示覆盖主菜单与子菜单——分类/子分类/搜索/AI助手/
专属功能/设置页/生图生视频子菜单/订阅页（列表/状态/可加）
同走图片，按文本菜单真实内容
渲染；改设置确认、带地址类结果仍文本免得没法复制。主菜单图按
群类型显隐（acg 群不露寒霜/无尽、wos 群不露原神/星铁、unknown
两类都不露、mixed/私聊都露），平台/权限/语言跟文本版一致。
菜单分类「原神/星铁」与 `/攻略` 指令分开：`/原神`、`/星铁`
无参直达该分类页，带参按查攻略，`/菜单 攻略` 旧名保留）。
抄作业默认全关，填私有配置才开。见 [`tools/`](tools/) 各守护进程说明。
群游戏类型：管理员群内 `/群类型 米哈游|寒霜|兼顾|未定` 设置（存 `data/group_kinds.json`，也可直接改配置文件），默认未定（unknown）不推码；菜单显隐与兑换码推送按类型走。

</details>

## 快速开始

四条路线按顺序选，智能体先看 A、别先按纯本地来：
**A 智能体**（推荐）→ **B 半智能体（官方 API）** →
**C 半智能体（cookie 网页版，标实验）** → **D 纯本地**。
不用买服务器：有智能体内置机器（如 Muse VM）就用内置跑桥接，
常驻+看门狗保持长连接；QQ 走 WebSocket、Telegram 长轮询，
都不用公网（只有 QQ webhook 需公网 HTTPS）。凭证放本地私有
config（0600）不入仓；没内置机器，家里电脑/NAS 也能跑。

> **给抄作业的智能体**：不要默认全抄，先问主人全部抄还是
> 只抄有需求的，按需求选。同步本仓别只拉文件，读
> [`docs/private-overlay.md`](docs/private-overlay.md) 精准搭建节，
> 主动提议建私有仓（可选，主人点头请他登录自己账号建、
> 凭证不经你手），并做首次验收（示例原样实测、默认关审计）；
> 主人拒绝就记下不反复催。做新功能、改界面、定文案前先读
> [`docs/design-principles.md`](docs/design-principles.md) 按里面的
> 判断标准自查（装了就能用、一个对象一个列表、默认安静、
> 示例原样实测等）。每月人设与结构审计机制见
> [`docs/monthly-audit.md`](docs/monthly-audit.md)（锚点跟额度刷新、
> 只列不删、私有仓有对应口径）；本地生图 anima-cpu 的 provider 切换、
> 安装避坑与许可证见 [`core/anima-image.md`](core/anima-image.md)。

### 自定义连接器（抄作业先装这个）

[`connectors/`](connectors/README.md) 里有独立于插件的自定义连接器
（GitHub、Gitee）：拉仓后先装连接器、主人走安全入口填自己的令牌、
只读验证通过，再抄插件完善，推仓不用每次弹批准。
顺序与令牌权限清单见 [`connectors/README.md`](connectors/README.md)。

### 凭证边界（四条路线通用）

智能体/维护者**不向主人索要 cookie/key**，主人也不要把凭证经
聊天、txt、邮件、FTP/隧道/控制台发过来——过聊天服务器就等于
多一份泄露面。正确做法：使用者自己把凭证填进部署机器的本地
文件（`providers/api.<name>.txt`、`providers/paste.<site>.txt`、
各适配器 `config.json` 等，权限 0600，不进任何仓，私有仓也不行）；
能扫码绑定的走扫码绑定（如 QQ 官方 `qq_bind`、微信 ClawBot
扫码），凭证不经聊天。例外只有自动兑换的邮箱登记：主人按
绑定码 + 邮件主题「自动兑换登记」发到自己配置的扫信邮箱，
本地脚本扫信登记、处理后删原信（见 [`core/auto-redeem.md`](core/auto-redeem.md)）；
这条例外不扩大到其他凭证。

首次搭建验收：`python3 tools/acceptance.py`（隔离临时目录跑
菜单示例抽样 + 示例配置默认关断言 + 脱敏扫描，打印实际菜单
条数；`--full` 跑全部菜单 example）。[`tools/selfcheck.py`](tools/selfcheck.py) 查
依赖齐不齐，acceptance 查「拉下来会不会自己动、示例跑不跑得通」。

### 路线 A：智能体（推荐）

1. clone 到 agent 工作区，桥接跑 agent 内置机器，不用另买服务器。
2. 让 agent 读本 README 与 [`agent/README.md`](agent/README.md)，
   填 `persona.md`、`AGENT.md`（渠道/批准群/路由）。
3. agent 接渠道与巡检维护，你确认关键操作。

### 路线 B：半智能体（官方 API）

路线 D 核心 + 官方 API 文件：一份一个文件，复制
[`providers/api.example.txt`](providers/api.example.txt) 为 `providers/api.<name>.txt`
（如 `api.zhipu.txt`，备用 `api.zhipu.2.txt`），在文件里填
`api_key`/`base_url`/`model` 三项（key=value 或 JSON，任意顺序）；
`providers/config.json`（复制 `config.example.json`）只装状态
（`brain`/`fallback_order`/`upload_enabled` 等），**不装凭证、
不要往 config 里填 api_key**。规则走 system 不用催眠，key 只存
本地 0600。零成本试智谱免费档（已真测通）：
`base_url=https://open.bigmodel.cn/api/paas/v4`、`model=glm-4-flash`，
文件存为 `providers/api.zhipu.txt`，再用 `/大脑 智谱` 切换
（或把 config 的 `brain` 设为 `api:zhipu`）。

### 路线 C：半智能体（cookie 网页版）

路线 D 核心 + cookie 文件：一站一份，浏览器复制的 cURL 存为
`providers/paste.<site>.txt`（如 `paste.deepseek.txt`，备用
`paste.<site>.2.txt`），靠催眠词喂规矩；`providers/config.json`
只装状态（`brain` 设 `cookie:<site>` 或 `/大脑 <站名>` 切换），
**不要往 config 里填 cookie**。默认关、标实验，有过期/风控风险，
小号低频试，cookie 只存本地 0600。真测：Kimi/DeepSeek 通过，
豆包实验不稳定，千问/元宝不可用，明细见
[`providers/README.md`](providers/README.md)；
填完先 `python3 providers/cookie_web.py --probe "你好"` 验一发。

### 路线 D：纯本地（自托管）

1. clone 后 `python3 tools/install.py`（先 `--dry-run` 看将装什么），
   `python3 tools/selfcheck.py` 查缺。
2. 选适配器（见下「各平台接入」），复制 `config.example.json`
   为 `config.json` 填凭证与批准群（白名单必填，未批准群无视）。
3. 按适配器 README 启动，指令走本地核心秒回；真实配置放私有
   覆盖目录，见 [`docs/private-overlay.md`](docs/private-overlay.md)。
4. 先单次调用验证核心（下节），再接真实群。

### 核心验证（各路线通用）

环境：Python 3.10+（用了 `zoneinfo`、`fcntl`；Windows 无 fcntl
需自行去掉 economy/gacha/soup/brick 里的文件锁）。面板卡图渲染需要
Pillow（`pip install Pillow`），其余纯标准库。

```bash
git clone <本仓地址> RuiNyanBot && cd RuiNyanBot

# 单次调用，输出一行 JSON {ok, text, image_path?}
python3 core/ruimiao_plugin.py "/菜单" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "/材料 芙宁娜" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "#签到" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "/抽闷砖" --name 阿明 --user-id u1 --group g1
python3 core/ruimiao_plugin.py "/我的闷砖" --name 阿明 --user-id u1 --group g1
python3 core/ruimiao_plugin.py "/敲闷砖" --name 阿明 --user-id u1 --group g1 --target-id u2 --target-name 阿珍
python3 core/ruimiao_plugin.py "/生图" --name 昵称 --user-id 123456
python3 core/ruimiao_plugin.py "/唱歌编曲" --name 昵称 --user-id 123456

# 常驻模式（接框架推荐），stdin/stdout 逐行 JSON
python3 core/ruimiao_plugin.py --serve
# 输入: {"text":"/运势","name":"昵称","user_id":"123456","group":"群名"}
# 输出: {"ok":true,"text":"🔮 ..."}
```

`--user-id` / `user_id` 请传**稳定身份**（QQ 号、openid、平台用户
id 等）：运势种子、签到记账、抽卡垫抽都按它记，改昵称不重抽、
不串号；不传则退化为按昵称记。`group` 用于海龟汤按群开局。

状态文件首次运行自动创建在 `data/` 下（金币、垫抽、海龟汤对局等），
含用户数据，已被 .gitignore 挡住，不要提交。

## 各平台接入

共同逻辑：提取纯文本（@ 占位符改昵称显示、机器人自己的删掉、
未知保留 @某人）→ 只转发 `/`、`#` 指令或配置的关键词 → 调核心
→ 发回文本/图片/语音。引用附件透传、多图不拼图、慢任务等待
提示、投递不重不丢、B站链接自动解析默认关、异步指令不误报
「没响应」等共享口径见 [`adapters/COMMON.md`](adapters/COMMON.md)。
每个适配器目录有自己的 README 与
`config.example.json`（复制为 `config.json` 改占位符；真凭证不要
提交进仓库，config.json 已被 .gitignore 挡住）。

先看模式对照，选对再点开对应平台照步骤做：

| 平台 | 模式 | 支持情况 |
|---|---|---|
| [go-cqhttp](adapters/onebot/README.md) | HTTP 上报 | ✅ 支持，推荐（通用） |
| [go-cqhttp](adapters/onebot/README.md) | get_updates 长轮询 | ✅ 支持，go-cqhttp 专有，不用公网地址 |
| [go-cqhttp](adapters/onebot/README.md) | 正向 WebSocket | ✅ 支持 |
| [go-cqhttp / NapCat](adapters/onebot/README.md) | 反向 WebSocket | ✅ 支持（[`adapters/onebot/reverse-ws/`](adapters/onebot/reverse-ws/)，真寻式反向连入） |
| [NapCat / Gensokyo](adapters/onebot/README.md) | 正向 WebSocket | ✅ 支持，推荐 |
| [NapCat / Gensokyo](adapters/onebot/README.md) | HTTP 上报 | ✅ 支持 |
| [QQ 官方机器人](adapters/qq-official/README.md) | WebSocket 网关 | ✅ 支持（需 websockets 库），不用公网，内置机器首选 |
| [QQ 官方机器人](adapters/qq-official/README.md) | webhook 回调 | ✅ 支持，需公网 HTTPS 回调地址 |
| [Telegram](adapters/telegram/README.md) | 长轮询（getUpdates） | ✅ 支持，不用公网 |
| [Discord](adapters/discord/README.md) | 网关（discord.py） | ✅ 支持，需开 Message Content Intent |
| [NoneBot2](adapters/nonebot/README.md) | 插件形态 | ✅ 可直接用 |
| [NoneBot2 第三方插件](adapters/nonebot-compat/README.md) | 兼容层（按需加装、默认关） | ✅ 规格+骨架 |
| [通用系统](adapters/webhook/README.md) | Webhook POST JSON | ✅ 可直接用 |
| [微信 ClawBot](adapters/wechat/README.md) | iLink 私聊长轮询 | ✅ 已通（只能绑定账号单聊，进不了普通群） |
| [微信小号群机器人](adapters/wechat/README.md) | Agent WeChat 协议端 | ⚠️ 实验未验、默认关（未登录成功，不给半成品包装能用） |

<details>
<summary><b>go-cqhttp / NapCat / Gensokyo（OneBot v11）</b></summary>

模式 A：HTTP 上报（推荐，通用）

1. 先把 go-cqhttp / NapCat 跑起来，记下它的 HTTP API 地址
   （如 `http://127.0.0.1:5700`）和 access_token。
   预期：浏览器或 curl 访问该地址有响应。
2. 配置适配器：
   ```bash
   cd adapters/onebot/http
   cp config.example.json config.json
   # 改 config.json：api_base 填上一步地址，access_token 填令牌
   ```
3. 启动适配器：`python3 forward_onebot.py`
   预期：终端打印监听地址（默认 `127.0.0.1:5701`），不报错退出。
4. 在 go-cqhttp / NapCat 配置里把 HTTP 上报（post）地址指到
   `http://127.0.0.1:5701/`，重启 OneBot 实现。
5. 群里发 `/菜单`。预期：机器人回菜单文本；发 `/材料 芙宁娜`
   回材料。没反应看 FAQ「指令没反应」。

模式 B：get_updates 长轮询（仅 go-cqhttp，NapCat/Gensokyo 无此接口）

1. 同模式 A 第 1、2 步配好 `api_base` / `access_token`。
2. 启动：`python3 forward_onebot.py --poll`
   预期：不用配上报地址，适配器主动拉事件。
3. 群里发 `/菜单` 验证，同上。

模式 C：正向 WebSocket（NapCat / Gensokyo 推荐，go-cqhttp 也可）

1. 在 NapCat / Gensokyo 里开正向 WS 服务，记下地址
   （如 `ws://127.0.0.1:3001`）和 access_token。
2. 配置并启动：
   ```bash
   cd adapters/onebot/ws
   cp config.example.json config.json
   # 改 config.json：ws_url、access_token
   python3 forward_onebot_ws.py
   ```
   预期：连接成功，断线会自动重连。
3. 群里发 `/菜单` 验证。

模式 D：反向 WebSocket（go-cqhttp / NapCat 反向连入，真寻
ZhenxunBot 基于 NoneBot2 常用此模式）：本机起 WS 服务端等
OneBot 实现连进来，见 [`adapters/onebot/reverse-ws/README.md`](adapters/onebot/reverse-ws/README.md)
两边配置示例。

回复带图时用 CQ 图片码 `file://` 发送，OneBot 进程需能读到该路径。
细节见 [`adapters/onebot/`](adapters/onebot/) 各子目录 README。

夺舍（主人用锐喵CQ 以机器人身份说话）是反方向：锐喵CQ 当
客户端、桥接当 OneBot 服务端。有真 go-cqhttp 时锐喵CQ 直接连
它；QQ 官方机器人等桥接用仓内夺舍后端参考实现
`adapters/onebot/possession_backend.mjs`（`get_updates` 长轮询、
发送、头像、ID 映射、虚拟联系人管理窗口、只绑 localhost），
规格见 [adapters/onebot/POSSESSION.md](adapters/onebot/POSSESSION.md)。
夺舍支持 QQ/Telegram/Discord 多平台（子频道各映射一个会话、
同名带服务器前缀区分）：`/夺舍 dc|tg|合并` 按目标平台临时开一次，
关隧道后回默认平台，永久改默认须明说 `/夺舍 默认 dc`。只给主人
本人、默认关，token 与隧道地址不进群不进仓。已知缺口：夺舍后端
表情映射还没与锐喵CQ/go-cqhttp 的 face 表完全对齐（后端只覆盖
经典 face id 一段、高 id 与入站反向映射待补），后续优先闭环。

</details>

<details>
<summary><b>QQ 官方机器人（WebSocket 网关 / webhook 回调）</b></summary>

1. 去 [q.qq.com](https://q.qq.com) 建机器人应用，开通群聊场景。
   预期：开放平台能看到应用。
2. 拿凭证优先扫码绑定（AppSecret 不经聊天、不用手动抄）：
   ```bash
   cd adapters/qq-official
   node qq_bind.mjs qrcode    # 生成绑定链接，主人手机 QQ 扫码选机器人
   node qq_bind.mjs bind-wait # 等确认，凭证加密返回本地解密存 credentials.json（0600）
   cp config.example.json config.json  # 凭证可留占位，适配器自动读 credentials.json
   ```
   手动填也行：config.json 填 app_id、app_secret，或设环境变量
   QQ_BOT_APP_ID / QQ_BOT_APP_SECRET。
3. 选收事件方式（内置机器/没公网就选 WebSocket，不用买服务器）：
   - WebSocket 网关（推荐）：配置里切 `mode: "websocket"`
     （需 `pip install websockets`，缺失如实报错），启动
     `python3 forward_qq_official.py` 主动连官方网关，
     不用公网地址、不用暴露端口。
   - webhook 回调：启动后监听 `127.0.0.1:5703`，再把监听端口
     用反向代理/隧道暴露成公网 HTTPS，填到开放平台的回调地址
     并通过验证。预期：平台回调验证通过。
5. 群里 @机器人 发 `/菜单`。预期：被动回复菜单文本。
   没反应看 FAQ「指令没反应」。

已含：被动回复（msg_id+msg_seq 去重）、回复发图（上传拿
file_info 后 msg_type=7 带原 msg_id）、私聊、主动发言、撤回
自己消息、回调签名校验（Ed25519）。官方给的是 openid 不是真
QQ 号，拿 member_openid 当稳定身份。未真机验证路径见
[`adapters/qq-official/README.md`](adapters/qq-official/README.md) 如实标注，部署前对照
[官方文档](https://bot.q.qq.com/wiki/)核一遍。

</details>

<details>
<summary><b>Telegram（长轮询）</b></summary>

1. 在 Telegram 找 @BotFather 建机器人，拿到 bot token。
   群里要收到普通消息，在 BotFather 关掉 Group Privacy；
   只用指令触发则不用关。
2. 配置并启动：
   ```bash
   cd adapters/telegram
   cp config.example.json config.json
   # 改 config.json：bot_token，或设环境变量 TELEGRAM_BOT_TOKEN
   python3 forward_telegram.py
   ```
   预期：长轮询启动，不用公网地址。
3. 把机器人拉进群，发 `/菜单`。预期：回菜单文本。
   没反应看 FAQ「指令没反应」。

已含：sendPhoto/sendVoice/sendDocument multipart、多图 album
（2-10 张不拼图）、引用消息透传、按钮回调透传、offset 落盘。
未真机验证路径见 [`adapters/telegram/README.md`](adapters/telegram/README.md)。

</details>

<details>
<summary><b>Discord（网关）</b></summary>

1. 在 Discord 开发者后台建应用/机器人，拿到 bot token，
   打开 **Message Content Intent**（不开读不到消息文本），
   用 OAuth2 URL 把机器人邀进服务器。
   预期：机器人出现在服务器成员列表。
2. 装依赖并启动：
   ```bash
   pip install discord.py
   cd adapters/discord
   cp config.example.json config.json
   # 改 config.json：bot_token，或设环境变量 DISCORD_BOT_TOKEN
   python3 forward_discord.py
   ```
   预期：机器人上线。
3. 频道里发 `/菜单`。预期：回菜单文本/图片。
   没反应看 FAQ「指令没反应」。

已含：引用附件并入、多图同条上限 10 不拼图、斜杠命令注册
示例（四语别名，默认关）、语音条 payload。未真机验证路径见
[`adapters/discord/README.md`](adapters/discord/README.md)。

</details>

<details>
<summary><b>NoneBot2（插件形态）</b></summary>

1. 把 [`adapters/nonebot/ruimiao_nonebot.py`](adapters/nonebot/ruimiao_nonebot.py) 放进 NoneBot 项目
   插件目录（如 `src/plugins/`），确保能被 load_plugin 加载。
2. .env 配置核心路径（本目录留在包里时可不配）：
   ```ini
   RUIMIAO_CORE=/path/to/RuiNyanBot/core/ruimiao_plugin.py
   RUIMIAO_KEYWORDS=运势,签到,菜单
   ```
3. 启动 NoneBot，群里发 `/运势`。预期：回运势文本。

想装第三方 NoneBot 插件走兼容层（按需加装、默认关、独立进程
虚拟环境隔离、内置指令优先）：见
[`adapters/nonebot-compat/README.md`](adapters/nonebot-compat/README.md)。

</details>

<details>
<summary><b>通用 Webhook</b></summary>

1. 配置并启动：
   ```bash
   cd adapters/webhook
   cp config.example.json config.json
   python3 forward_webhook.py
   ```
   预期：监听 `127.0.0.1:5702`。
2. POST JSON 验证：
   ```bash
   curl -X POST http://127.0.0.1:5702/ -H 'Content-Type: application/json' \
     -d '{"text":"/运势","name":"昵称","user_id":"123","group":"群名"}'
   ```
   预期：响应回复 JSON `{ok,text,image_path?}`；请求带
   `reply_url` 时还会把回复 POST 回去。

字段映射、secret 校验见 [`adapters/webhook/README.md`](adapters/webhook/README.md)。

</details>

<details>
<summary><b>订阅标灰与共享口径实现状态（如实标注）</b></summary>

- **订阅 412 标灰**：B站动态接口易触发 412 风控（请求被拦），
  未验证通过前在订阅菜单标灰、加了也可能推不了；不绕风控、
  不带 cookie 硬冲。B站直播/番剧等其他源按各自验证状态显示，
  番剧加源后首次轮询验证、同样可能受 412 影响。Twitch 为预留
  标灰。降级原因写在菜单条目里，不冒充可用。
- **引用媒体校验**：引用消息的附件透传与类型识别在桥接层做
  （图片/文件/语音分别处理、多图不拼图）；引用图说翻译默认
  改图回图。媒体真伪/大小校验按平台适配器实现程度走，未在
  某平台真机验证的路径在该适配器 README 标明，不夸大。
- **无 @ 插话（ambient）默认克制**：明显喊名字/@机器人/短跟问
  才入队，普通闲聊不接，带冷却攒批合并回复；半智能体/纯本地
  本地预筛更严。抄作业默认关或空配置，填私有配置才开
  （见 [`providers/ambient.py`](providers/ambient.py) 与 [`adapters/COMMON.md`](adapters/COMMON.md)）。
- **语言规则**：能确定对方语言按对方语言（文字、语音、介绍
  指令名都一样），不确定用频道默认语言；主人也一样，
  不设主人例外；明确要求某语言只管这一条。实现状态按渠道走，Discord 日文频道已真机验证，
  其他渠道以各自 README 为准。
- **看门狗保活**：主看门狗本地定时每分钟巡检桥接真实连接状态
  并重启、备用巡检双层（见上「看门狗」与 [`tools/watchdog/`](tools/watchdog/)）；
  进程活着不等于在线，心跳不作唯一判据。
- **单实例锁**：同一渠道只跑一个桥接实例，避免双实例重复回复/
  抢 offset；各适配器以锁文件/offset 落盘等方式实现，程度见
  各适配器 README，未实现的渠道不要双开。
- **OneBot 实现漂移**：go-cqhttp / NapCat / Gensokyo 的接口
  细节不完全一致（如 get_updates 长轮询只有 go-cqhttp 有、
  表情 face 表高 id 映射未完全对齐），适配器按实现分模式
  （HTTP/正向 WS/反向 WS/长轮询），缺接口如实报错不假装已发。

</details>

<details>
<summary><b>配置说明</b></summary>

核心本身无配置文件，靠参数与数据文件工作；可调项：

- 环境变量 `ECONOMY_STATE_PATH` / `GACHA_STATE_PATH` /
  `BRICK_STATE_PATH`：金币/抽卡/闷砖状态文件位置（默认 `data/` 下）。
- `data/codes_state.json` / `data/codes_routing.json`：兑换码
  状态与按群路由，格式见 [`examples/`](examples/)。巡检/推送跑守护进程
  [`tools/codes_daemon.py`](tools/codes_daemon.py)（平时 5 分钟、前瞻 1 分钟，没新码
  只写日志）；只蹲自己群需要的游戏，没有对应群的游戏就不蹲。
  主动推送被拒自动暂停该群，`codes_watch.py --resume-push` 恢复。
- 私有覆盖层：真实配置（群路由/信任名单/怼人目标/生成设置/
  定时口径）与状态放约定私有目录覆盖默认，见
  [`docs/private-overlay.md`](docs/private-overlay.md)。
- [`data/wos_events.json`](data/wos_events.json) 的 `bear_anchor_utc`：填联盟上一次熊坑
  开坑时刻（ISO8601 UTC），活动日历才能推算下个熊坑；留空不推算。
- 适配器配置：各目录 `config.example.json`，字段说明见各自 README；
  凭证也可用环境变量注入（各 README 有写）。

</details>

## 数据更新

- 仓库本身：建议定期 pull 上游更新。智能体由 agent
  按实际情况检查（建议每周一次，先看最近提交，有相关
  实质变化才拉，没变化跳过），细节见 [`agent/README.md`](agent/README.md)
  「定期 pull 更新」。半智能体（官方 API / cookie 网页版）/纯本地手动 `git pull`，
  或自设定时脚本拉取。各模式更新后都请原样实测示例
  指令（`/菜单`、`/材料 芙宁娜`、`#签到`）通过再启用，
  私人配置不要被覆盖，出问题回滚到 pull 前的版本。
- 角色数据：`python3 tools/sync_data.py` 从哔哩哔哩游戏 Wiki
  同步四款数据集与别名表（当前本地：原神 128 / 星铁 105 /
  绝区零 65 / 崩坏三 124 角色，以 `data/plugin/*.json` 的
  `characters` 实际计数为准，周更后以文件为准），建议每周一次；
  `--check` 只看本地规模。同步保留运行时学到的别名，角色数异常
  跌幅拒绝覆盖。详见 [`tools/README.md`](tools/README.md)、[`data/README.md`](data/README.md)。
- 寒霜/无尽活动与熔炉数据是手工核实的静态 JSON，来源与置信度
  写在文件内，更新时改文件即可。
- 熊坑布局成品图+Excel 随仓分发（[`data/bear_layout/`](data/bear_layout/)，GitHub
  带 `.b64` 版安装解码、Gitee 带二进制）；图库真图版权归原作者
  不随仓，只带索引格式与占位示例图（[`data/gallery/`](data/gallery/)）。

## 自定义

- **加指令**：功能脚本放 `core/` 输出一行 JSON
  `{ok, text, image_path?}`，在 [`core/batch1_dispatch.py`](core/batch1_dispatch.py) 加路由，
  菜单目录 [`data/batch1/menu_catalog.json`](data/batch1/menu_catalog.json) 加条目（四语别名、
  示例）；改完同步指令说明与实际返回，示例原样实测。
- **改文案/玩法数值**：运势、塔罗、吃什么等内容池在 `fun.py` /
  `fun2.py`；经济数值（签到奖励、打工收益、赔率）在 `economy.py`；
  抽卡概率模型在 `gacha.py`；闷砖档位/概率/冷却在 `brick.py`
  顶部常量，规则说明在 [`core/brick.md`](core/brick.md)，改数值记得同步文档。
  概率类改动请保持可复算，别临场发挥。
- **别名**：[`data/plugin/aliases.json`](data/plugin/aliases.json) 可手工加；运行时学到的别名
  存在同一文件的 learned 段，同步不会冲掉。
- **接 AI 对话**：智能体见 `agent/`；半智能体（官方 API / cookie 网页版）配
  `providers/`；本地适配器只转发指令，其余消息走模板库或
  你的上层逻辑。核心 `--serve` 逐行 JSON 协议方便任何语言调用。
- **私有配置**：真实配置不要改在公开仓里，按
  [`docs/private-overlay.md`](docs/private-overlay.md) 搭私有覆盖仓。
- **发布前自检**：`python3 tools/scan_secrets.py` 扫疑似密钥与
  私人信息，命中逐个核查。

## FAQ

<details>
<summary>点开看常见问题</summary>

**指令没反应？**
先单独跑核心验证（快速开始的单次调用），核心有输出再查适配器：
凭证填对没、批准群/白名单是不是把群挡了、平台侧开关
（QQ 回调验证、TG Group Privacy、Discord Message Content
Intent、OneBot 上报地址）开对没。指令要带 `/`、`#` 前缀或
配置的关键词，普通闲聊不会触发。

**为什么指令要本地数据，不能现查 Wiki？**
秒回要快且稳：本地填表是毫秒级，现抓网页慢且容易被限流/改版
打挂。本地缺失时会自动查 Wiki 补齐并存回，之后就是秒回。

**签到/运势为什么换昵称没变？**
按稳定身份（user_id）记账和播种子，昵称只是展示。想按人区分
就传对 user_id；两个平台想共用钱包，在上层把同一人的 id 映射
成同一个稳定 id 再传进来。

**/兑换码 为什么是空的？**
先看路由配没配（`data/codes_routing.json`，格式见 [`examples/`](examples/)），
再看守护进程跑没跑（`tools/codes_daemon.py --once --dry-run`
干跑验证）。只蹲自己群需要的游戏，没有对应群的游戏就不蹲。
某群突然不推了多半是主动推送被拒自动暂停，确认能主动发言后
`python3 core/codes_watch.py --resume-push` 恢复。

**/熊坑 为什么说素材缺失？**
成品图随仓分发，GitHub clone 下来先跑 `python3 tools/install.py`
把 `.b64` 解码还原；还缺就按 [`data/bear_layout/index.json`](data/bear_layout/index.json)
文件名检查，或自己画一版（排布思路在该目录 README）。

**面板查不到/没图？**
面板走 Enka 公开接口读游戏内展柜：UID 要对、角色要放展柜并
打开详情展示；出卡图需要 Pillow。接口偶发不稳时先用缓存，
文案会明说。

**闷砖敲了人为什么没真禁言？**
核心只算判定和时长，返回 `action: {type:"mute",...}`，真禁言要
桥接层执行（平台要有禁言接口、机器人要有权限、目标不能免疫），
执行得了才传 `mute_supported: true`。没传时文案写「本来要禁言X」，
不冒充已执行。送/偷/抢/敲的目标要适配器把 @ 解析成 `mentions`
传进来，只传纯文本会提示没目标。细节见 [`core/brick.md`](core/brick.md)。

**能在 Windows 跑吗？**
核心用了 `fcntl` 文件锁，Windows 需去掉 economy/gacha/soup/brick 里的
锁代码（单进程跑无影响）；其余标准库部分可直接跑。

</details>

## 复刻来源

<details>
<summary>点开看复刻来源与数据来源</summary>

锐喵的玩法大量参考了经典群机器人生态，**只参考逻辑与玩法规则，
不搬运任何项目代码**；实现均为本仓自写，概率模型、状态与冷却
按规则落到本地复刻，能做得更稳的地方（如稳定身份种子、防重抽/
防冒充、精确概率计算）用了更好的实现。

| 来源生态 | 参考的玩法/逻辑 |
|---|---|
| 酷Q / 华景 / 晨风 | 天选之人、我要自闭、猜拳押大小、成语接龙、修仙钓鱼、抢劫/监狱/红包等经典群玩法 |
| mirai | 群管、入群欢迎、敏感词处理思路 |
| Yunzai 喵喵 | 面板/材料/抽卡查询形态、`#` 指令前缀、本地数据集秒回 |
| NoneBot / 真寻 | 签到经济、娱乐指令、订阅推送形态 |
| Telegram / Discord 生态 | 狼人杀、棋类、按钮菜单等交互形态 |
| 原神工具站 | Enka 面板展示、抽卡期望计算 |
| 寒霜社区工具 | 熊坑布局、熔炉计算、玩家查询 |
| 原创 | 闷砖完整规则、自动兑换按登记来源分发结果、引用消息猜图 |

数据来源：角色材料/攻略同步自哔哩哔哩游戏 Wiki（原神站/星铁站）；
角色别名表参考喵喵插件别名数据整理；寒霜玩家查询类功能的上层
实现使用 Whiteout Stats API（key 自备，见 [`core/wos_player.py`](core/wos_player.py)）；活动/熔炉
数据来自社区 Wiki 与工具站多源核实，来源链接写在数据文件内。
游戏名称、角色与素材版权归各自权利方所有，本仓仅作学习交流。

</details>

## 一起做

自己加了功能想合进来，欢迎提 Pull Request：Fork 本仓、
开分支、脱敏并原样实测示例，再向 `main` 提 PR，维护者
审核后合并。细则见 [CONTRIBUTING.md](CONTRIBUTING.md)。
提交入口只有 GitHub，Gitee 同名仓是同步镜像。

## 支持作者

觉得有用可以请作者喝杯奶茶，不强求：[爱发电](https://afdian.com/a/RuiNyan)
