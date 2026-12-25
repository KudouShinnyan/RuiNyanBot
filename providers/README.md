# providers：四类模式与 provider 接口层

现场生成、需要「大脑」的功能（聊天、生图、生视频、语音）抽象成
provider 接口层：智能体 / 半智能体（官方 API）/ 半智能体（cookie 网页版）/ 纯本地四类，菜单指令不变。**按能力分档、可混搭**：对话、生图、生视频、
语音各选各的（比如对话走官方 API、生图走 cookie 站点、语音走本地）；
生图走单独的生图 provider，不走语言 API，cookie 站点生图可带参考图。

## 架构口径（别反过来）

本地掌握身份、记忆、群规矩、账本、权限，负责执行与拍板；
模型只是被本地标签喂上下文、出主意的可替换大脑。换模型不换本体：
认人靠本地稳定身份打的标签（`base.format_tagged_message`），
动作靠本地解析校验（`action_parse.py`），账本和权限永远在本地。
key / cookie 只存本地私有配置，不进仓（见
[docs/private-overlay.md](../docs/private-overlay.md)）。

## 四类模式能力对比

半智能体分官方 API 与 cookie 网页版两类写，与智能体、纯本地合称四类。

| 能力 | 智能体 | 半智能体（官方 API） | 半智能体（cookie 网页版） | 纯本地 |
|---|---|---|---|---|
| 聊天 | 完整，上下文理解最强 | 强，system 角色下发规则+身份标签 | 强，靠催眠词+身份标签 | 模板/规则接话（core/templates.py），不闲聊 |
| 认人 | 本地标签+记忆 | 本地标签（id后4+角色） | 本地标签（同左） | 本地身份种子/账本，认人不靠模型 |
| 无@插话 | 本地预筛后临场判断 | 本地预筛收紧后喂模型判断回/不回，本地更严阈值拍板（prompts/ambient-judge-spec.md） | 同左，且限频更严防吵防刷 | 本地规则：喊名字/@/短跟问才回模板 |
| 兑换码推送文案 | 临场写，本地仍逐字校验码 | 本地喂码/游戏/群类型，模型只润色文案，码逐字校验不过回退本地模板（prompts/push-copy-spec.md） | 同左 | 本地模板直发（core/templates.py） |
| 怼人判断 | 结合上下文临场判断 | 本地粗筛后喂模型判断真骂/阴阳，目标名单与冷却本地管（prompts/diss-judge-spec.md） | 同左 | 本地规则粗筛+模板回怼（core/templates.py） |
| 唱歌 | 现编歌词+逐字音符，本地渲染 | 动作标记带逐字音符表，本地解析渲染 | 同左（催眠词规格见 prompts/sing-spec.md） | 本地风格模板旋律+本地音源渲染 |
| 编曲 | 现编音轨表，本地渲染 | 动作标记带音轨表 | 同左（prompts/arrange-spec.md） | 本地风格模板编曲 |
| 生图 | 自身能力，可贴参考图临场判断 | 单独生图 provider（API） | cookie 站点生图，可带参考图上传 | 外接 API 兜底（自填 key）或不开 |
| 点唱还原 | 找谱/凭记忆还原原旋律并明说 | 靠模型记忆写原旋律音符，还原不了明说模板版 | 同左 | 模板旋律整活版，明说不冒充原曲 |
| 工具 | 可调用本地工具链 | 无 function calling，靠动作标记模拟 | 同左 | 本地指令全套（core/ 秒回核心） |
| 成本 | 智能体额度 | 按 token 计费，自选服务商 | 网页版额度，通常免费但限频 | 零外部成本（外接 API 除外） |
| 稳定性 | 高 | 高（官方接口） | 低：接口会变、cookie 过期、风控/封号风险，默认关 | 最高（平台/巡检联网照常） |

智能体模式也可按需**手动**切 cookie/API provider（如生视频额度紧
切网页版、对话省额度切另一家），默认不切；切了之后失败要回退并
如实说明（`base.FallbackChatProvider`），风控类失败停下不硬冲。

## 文件

| 文件 | 内容 |
|---|---|
| `base.py` | 接口（Chat/Media/Voice）、按能力选择、回退、限频、身份标签 |
| `openai_compat.py` | 官方 API 档：OpenAI 兼容适配器（base_url+key+模型名自填，豆包火山方舟/元宝腾讯混元/DeepSeek/千问等可换，纯标准库 urllib） |
| `cookie_web.py` | cookie 网页版档：通用框架（每站一个适配器、默认关、限频、风控停下、会话复用）+ 豆包/Kimi/DeepSeek/千问/元宝适配器（实验、默认关，cookie 本地私有填；五站真测状态见下表，豆包实验不稳定、千问/元宝实验不可用） |
| `media.py` | 生图/生视频抓取闭环骨架：提交→轮询→下载转存本地→交桥接发群，不甩临时链接；可带参考图 |
| `action_parse.py` | 动作标记本地解析校验与兜底（整句一音展开、缺文字补等待提示、格式错当纯聊天）；判断类专用解析：怼人 `parse_diss_reply`（名单/冷却校验）、无 @ `parse_ambient_judge`（更严阈值拍板）、推送文案 `validate_push_copy`（码逐字校验）/ `polish_push_copy_or_fallback`（不过回退本地模板） |
| `ambient.py` | 无 @ 插话本地预筛（收紧防吵）+ 异步指令名单 |
| `prompts/` | 催眠词模板（见下表，均带正反例与发出前自检） |

### prompts/ 催眠词模板索引

| 文件 | 内容 |
|---|---|
| `prompts/system-prompt.md` | 身份标签协议 + 动作标记协议总纲（半智能体催眠词总纲） |
| `prompts/sing-spec.md` | 唱歌逐字音符表 `[[action:sing]]` |
| `prompts/arrange-spec.md` | 编曲音轨表 `[[action:arrange]]` |
| `prompts/image-spec.md` | 生图 prompt `[[action:image]]` |
| `prompts/video-spec.md` | 生视频 prompt `[[action:video]]`（动作/镜头运动、duration/aspect、抓取闭环引用 media.py） |
| `prompts/push-copy-spec.md` | 推送文案润色（兑换码等）：模型只润色、码逐字保留，本地校验不过回退模板；称呼按游戏、前瞻分条 |
| `prompts/diss-judge-spec.md` | 怼人判断 `[[action:diss target=… form=…]]` / 不怼：真骂阴阳才怼，名单与冷却本地管 |
| `prompts/ambient-judge-spec.md` | 无 @ 判断 `[[judge:ambient verdict=… confidence=…]]`：只回回/不回+理由，本地更严阈值拍板 |
| `config.example.json` | 按能力分档的配置模板，复制为本地 `config.json` 改占位符 |

## 费用、限流与风险（如实说清）

- 官方 API：按所选服务商计价（token/次），429 以
  `kind=rate_limited` 抛出，上层退避或回退，不要猛重试。
- cookie 网页版：实验性质，默认关。接口随时变、cookie 会过期、
  账号有风控/封号风险；用可牺牲小号、低频（框架默认间隔 8 秒），
  遇验证码/风控立刻停下人工确认，不绕过。
- 生图/生视频外接：通常按次或额度计费，生成设置（谁能用/冷却/
  每日上限）由上层统一管（core/generation-settings.md），
  本层只管抓取闭环；成品先下载转存本地再发群，链接过期重试
  拿新链接，实在不行如实报错不装成功。
- 全部骨架离线可测、未绑死任何一家；真接哪家，按该家当前接口
  改字段映射后自行验证，再打开 enabled。

## 官方 API 真测状态

| 服务商 | 状态 | 说明 |
|---|---|---|
| 智谱 BigModel（glm-4-flash） | 已验证通过，免费推荐 | OpenAI 兼容，`base_url=https://open.bigmodel.cn/api/paas/v4`、`model=glm-4-flash`；key 在控制台（open.bigmodel.cn/console）右上角菜单→API Key→标准 API Key 生成，只存本地。真测回复与唱歌动作块都正常；免费模型偏弱、能用，正式用可换同平台更强模型或别家 |

填法：`capabilities.chat` 填 `api_key`/`base_url`/`model` 三项 +
`enabled` 改 `true`，`provider`/`site` 保持模板默认不用改，
不用 paste.txt；`python providers/cookie_web.py --probe "你好"`
启动行报「官方 API 档」就是走对了。

## cookie 五站真测状态

状态以本地真 cookie 实测为准，没测过的不冒充通过：

| 站点 | 状态 | 说明 |
|---|---|---|
| 豆包 | **实验不稳定**（单发曾通、多轮未解） | 催眠词+完整动作块曾验通，整串 body 模板原样保留（cmd/bash cURL 都认），但不能当稳定大脑用，优先 DeepSeek/Kimi 或官方 API 档。2026-12-26 真机：原样重放通；只换文本（id/时间/参数全原样，text_only）单发通、回复 306 字——签名不绑文本；但纯 text_only 同一套 id 连发不同问题被服务端去重重放（回复一字不差），换整套 id/时间触发风控（710022004 rate limited / 710022002 访问频繁）。正常路默认每次新建会话（`conversation_id=""`、`need_create_conversation=True`、section 空/index=None、id 按整串模板格式每发新生成且互不相同、create_time=now），query 带整串非单次参数（整串值覆盖写死默认，只排除 x-flow-trace/last-event-id/sec-fetch-*）、headers 带整串非单次头、body 借整串模板骨架（ext 清旧会话关联保留、option/client_meta 额外字段补齐）。注：纯 12-24 极简恢复版 2026-12-26 真机连跑两次回 710020202 invalid param，说明极简形状与当前接口已不对齐，不能只归因 paste 过期，故改此对齐形态（改后未真机复测）。版本考古结论：12-24 通过版两次 HTTP200 抽到回复、后全通过（前文+完整动作块）才跳去测其他站；12-25 后为会话复用/整串模板改成续聊已有会话（模板全字段、种子/已存 section/index、整串 query/headers 全保留、text_only 同套 id），单发曾通 306 字但连发去重、换 id 限流——后来改动把默认路径换离了通过版。整串模板续聊现只作显式模式（`doubao_mode="template"` 链 / `text_only` / `uk_only` 诊断）。曾改只轮换 unique_key（幂等键）想破去重，**但轮换后多发均限流**：两发 probe 回 710022002 访问频繁（06:38 与冷却约 19 分钟后的 06:57），第三个号首发也回 710022004 rate limited（shark_admin）。unique_key 轮换因此降为去重检测后的显式降级/诊断选项（`doubao_mode="uk_only"` 或诊断第二路），不作默认首发，避免首发就触发风控。**多轮未适配成功、单发可用**：同套 id 连发去重会报错，提示重新复制整串或切兜底。**不要连发试错、不要多号轮换绕限流**；遇限流立刻停、冷却至少 10 分钟，冷却后也只跑一条验证。推荐追问块已过滤不进正文，会话 id 以 ACK 为准落盘；网页/App 历史同步不追求（回复不一定进会话历史） |
| Kimi | 已验证通过 | 会话复用、refresh_token 自动刷新已实装 |
| DeepSeek | 已验证通过 | 大肥鱼也能当大脑了：PoW 本地求解、会话复用落盘，催眠词完整动作块验通 |
| 千问 | 实验不可用 | WAF 拦死，见下「千问 / 元宝」节 |
| 元宝 | 实验不可用 | QIMEI 签名绑死，见下「千问 / 元宝」节 |

## 千问 / 元宝：实验不可用（已真测）

两站都是签名绑请求/指纹、本地无法可靠生成，代码保留标不可用，
别反复试，走半智能体（官方 API）档（千问走通义、元宝走腾讯混元）：

- **千问**：国内站 qianwen.com 与国际版 chat.qwen.ai 均已真测，
  WAF punish/captcha 拦死（去签名/带签名/原样重放三路对照均不通）。
- **元宝**：`api/chat` 强制 QIMEI 动态签名，整串 body 模板法
  三路对照（去签名/带签名/原样重放）均 HTTP 400。

豆包是实验不稳定档：正常路默认每次新建会话
（上下文靠催眠词标签历史喂入，不靠站点会话续聊；
query/headers 带整串非单次参数、body 借模板骨架、
id 按模板格式新生成。纯 12-24 极简恢复版真机连跑
两次 710020202，已按当前整串形状对齐、未真机复测），
unique_key 轮换多发均限流、只作显式降级/诊断选项，
想当大脑优先 DeepSeek/Kimi 或官方 API 档，豆包只建议
小号低频单发试。不要连发试错；真要复核也先冷却
至少 10 分钟、现有会话刚发一条复制 `completion`
整串覆盖 `paste.txt` 后只跑一条普通 probe，遇限流
710022002/710022004 立刻停、别接着跑诊断四路。
**豆包最佳实践（实验不稳定，按最好形态用）**：

- 用可牺牲小号、低频单发，别拿主力号、别多号轮换绕限流。
- 每次验证用新鲜整串：现有会话刚发一条，F12 过滤
  `completion` 复制整串覆盖 `paste.txt` 后立刻只跑一条；
  签名放久过期，旧整串别反复试。
- 本地限速与冷却已落盘 `providers/doubao_state.local.json`
  （不进仓）：默认两发最小间隔 60 秒
  （`doubao_min_interval_seconds` 可改），遇
  710022002/710022004 记录冷却截止、默认冷却 600 秒
  （`doubao_cooldown_seconds` 可改）；间隔/冷却期内
  probe 与正式发送直接报还剩多久、不真发，避免连发
  续限流。状态文件别删来绕冷却——删了也只是本地
  不拦，服务端限流还在。
- 回复去重检测：与上一条回复哈希相同但问题不同
  （长回复）判服务端去重重放、不报成功，报错提示
  重新复制整串再单发或切兜底，别拿缓存回复当新
  问题答案；确需试 unique_key 轮换只能显式开
  `doubao_mode="uk_only"` 或跑诊断第二路，该路多发
  均曾限流、撞限流立刻停。
- 失败/限流/去重就停发冷却，急用切 DeepSeek/Kimi
  cookie 档或官方 API 档兜底（智谱免费档已真测通），
  不要连发试错、不要换整套 id 硬冲。
- 如实状态：12-24 通过版自构造新建会话曾两次
  HTTP200 并全通过，但纯极简恢复版 2026-12-26 真机
  连跑两次 710020202 invalid param，现默认已改
  整串形状对齐版（未真机复测、别连发验证，probe 会打
  legacy 脱敏形状行只报字段名）；整串模板续聊多轮未适配成功
  （同套 id 去重、轮换 id/unique_key 触发风控，
  第三个号首发轮换也限流），整体仍标实验不稳定，
  不能当稳定大脑。

最小变量对照诊断只在确需定位时跑（每路只发一发、
间隔至少 60 秒，遇限流立刻停）：

```bash
python providers/cookie_web.py --probe-doubao-diag "你好"
```

判读：诊断是模板路对照（正常路默认已恢复 12-24
通过版自构造新建会话，不走模板）；①只换文本 id
全原样通且回复对题=模板单发可用（多轮仍有去重
重放风险）；②只换文本+只轮换 unique_key（显式降级）
通而①不通，才考虑显式开 `doubao_mode="uk_only"`，
且该路多发均曾限流、撞限流立刻停；③保留全部原参数
换文本+换整套 id；④原文本只换 id 通而换文本不通=
签名绑请求体文本，发不了新问题；四路都不通=把形状行
发回维护者。诊断先打模板形状（只报键名/类型/长度，
不报值），输出可整段发回维护者。

想自己复核判读，千问/元宝各有三路对照诊断（整串复制完立刻跑，
签名放久过期；③原样重放会把原话再发一遍，介意先开新会话发一句）：

```bash
# 千问：qianwen.com 过滤 chat 复制整串，或 chat.qwen.ai 过滤 completions
python providers/cookie_web.py --probe-qwen-diag "你好"
# 元宝：过滤 api/chat，复制对话 id 那个请求整串
python providers/cookie_web.py --probe-yuanbao-diag "你好"
```

判读：①或②通就把对应 `qwen_mode` / `yuanbao_mode`
（`unsigned` / `signed`）写进 config 固定；③通而①②不通=
签名绑请求体，发不了新问题；三条都不通=签名过期或指纹对不上。
本仓不绕过/伪造签名，诊断输出不含 cookie/签名值。

## cookie 档一发真测（填完 cookie 只发一条验证）

适配器默认关（千问/元宝实验不可用，见上）。想自己验一站通不通，不用先把
整套接起来，三步：

1. 复制模板为本地私有配置（不进仓）：

   ```bash
   cp providers/config.example.json providers/config.json
   ```

2. 改 `capabilities.chat` 段，只动三处：`provider` 是
   `"cookie_web"`，`site` 填 `doubao` / `kimi` /
   `deepseek` / `qwen` / `yuanbao` 之一（千问/元宝实验不可用，见上），`enabled` 改 `true`，剩下整串粘贴。示例里内置的
   `api_key`/`base_url`/`model` 是半智能体（官方 API）用的，cookie 档留空不用填；
   切官方 API 时填这三项 + `enabled` 改 `true` 就行，`api_key` 填了
   probe 就优先走 OpenAI 兼容，`provider`/`site` 保持模板默认不用改、
   也不用 paste.txt（智谱 BigModel 免费档已真测通、推荐先试，
   见上「官方 API 真测状态」）。

   豆包默认每次新建会话（12-24 通过版行为，启动行
   `session=每次新建（12-24通过版默认）`）：自构造
   极简 body，不用整串模板/种子/已存续聊，上下文靠
   催眠词标签历史喂入。整串只取 cookie、bot_id 与
   query 四件套（msToken/a_bogus/device_id/web_id）。
   显式 `doubao_mode="template"` 才走整串模板续聊链
   （text_only 先行、非限流失败降级，种子/已存
   section/index 落盘 `doubao_session.local.json`）；
   `text_only`/`uk_only` 是单发诊断/显式降级。
   unique_key 轮换不在默认顺序里。遇限流
   710022002/710022004 立刻停、不换 id 重试，冷却
   至少 10 分钟别连发、别重新复制，冷却后再只跑
   一条命令。纯 text_only 同一套 id 连发已实测被
   去重重放（去重报错提示重新复制整串或切兜底），
   轮换 unique_key 多发均限流（含第三个号首发
   710022004，见状态表）：模板续聊多轮未适配成功，
   默认已恢复 12-24 通过版（恢复后未真机复测），
   豆包整体标实验不稳定，别连发试错，优先
   DeepSeek/Kimi/API 档。
   想开新会话就删
   `doubao_session.local.json`，或加
   `"reuse_session": false` 每次新建不落盘。
   **换账号测试**：已存会话文件只有一个槽位、不分账号；
   新号整串是已有会话（带不同 `conversation_id`）时
   种子优先、不会串号，新号整串是新会话时脚本也不会
   把旧号已存注入模板。但最干净还是换号前先删（或
   改名备份）`providers/doubao_session.local.json`，
   `paste.txt` 用新号现有会话刚发的 `completion` 整串
   覆盖，并确认 `config.json` 里没手动留旧号的
   `bot_id`/`conversation_id`/`section_id`（整串抽到
   的会覆盖，抽不到时旧值会残留）；启动行应是
   `session=复用整串种子会话` 或`新建后保存复用`，
   若显示`复用已存会话`说明还在用旧号会话，先停下
   删已存文件再测。换号只为隔离限流状态验证一发，
   别多号轮换连发绕限流。

   **Kimi 全新弄直接走控制台 token 对，不用先去「网络」页
   过滤 `chat` 复制 `Chat` 请求：**

   1. 浏览器登录 Kimi 网页版，按 F12 切到「控制台」
      （第一次往控制台粘贴，浏览器可能先让你手打
      `allow pasting` 回车才许粘，照做一次就行）。
   2. 粘下面这一行回车，剪贴板里就是 token 对 JSON：

      ```js
      copy(JSON.stringify({access_token:localStorage.getItem('access_token'),refresh_token:localStorage.getItem('refresh_token')}))
      ```

   3. 把剪贴板整串贴进 `providers/paste.txt` **覆盖**保存
      （不是追加；config 里不用填 paste），然后直接跳到
      第 3 步跑 probe。启动行 `auth=认到了`、`refresh=认到了`
      就是带上了；token 对里本来没有 cookie，启动时那句
      「paste 没拆出 cookie」的注意行可以不管。
   4. 之后不用再复制：access JWT 只活约 15 分钟，过期回 401
      时会自动用 refresh_token 换新 token 对、存到
      `providers/kimi_token.local.json`（不进仓）并重试一次，
      直到 refresh 也过期（约 90 天）才按上面重新复制一次；
      不想自动刷新在 `capabilities.chat` 里加
      `"auto_refresh": false`。token 对只贴本地文件、
      不要发给任何人。
   5. 会话默认复用、不每次新建：响应里的 `chat.id` 存到
      `providers/kimi_session.local.json`（不进仓），之后每次
      probe/调用都带 `chat_id` 续聊同一个会话，启动行
      `session=复用已存会话`；第一次或删掉那个文件后是
      `session=新建后保存复用`（新建这一个、以后复用它）。
      想开新会话就删 `kimi_session.local.json`，或加
      `"reuse_session": false` 每次新建不落盘。

   Kimi 兜底路（控制台拿不到 token 对时才用）：F12「网络」页
   过滤 `chat` 找名字叫 `Chat` 的请求，右键「复制为 cURL」
   整串贴 `paste.txt`——鉴权靠它的 `Authorization: Bearer`
   JWT 加 cookie 里 `kimi-auth` 同一个值，自动拆好；只贴
   普通 cookie 会回 HTTP 401 `unauthenticated`。这条路没有
   refresh_token，约 15 分钟过期就得重新复制，所以全新弄
   优先上面的控制台 token 对。也可以在 `capabilities.chat`
   里单独填 `"refresh_token"`。

   DeepSeek 走「网络」页：过滤 `completion` 复制发消息的
   请求整串贴 `paste.txt`（`site` 填 `deepseek`），
   `Authorization` userToken 和 cookie 自动拆，启动行
   `auth=认到了，pow=本地求解` 就是对的；整串里的旧
   `X-Ds-Pow-Response` 不用管、会被丢弃，每发 completion
   前自动新拿 PoW 挑战本地解（纯 Python 约十几秒，probe
   会慢一会儿不是卡死），不用自己填 PoW。回
   `INVALID_POW_RESPONSE` 多半是旧版没本地求解，拉最新再跑；
   还回就把启动行+响应摘要发回来（不含 cookie/token）。
   会话默认复用、不每次新建：`chat_session_id` 和
   `parent_message_id` 存到
   `providers/deepseek_session.local.json`（不进仓），之后
   每次 probe/调用续聊同一会话，启动行
   `session=复用已存会话`；第一次或删掉那个文件后是
   `session=新建后保存复用`。已存会话失效（回 4xx 或抽不到
   回复）会自动清掉新建重试一次并提示。想开新会话就删
   `deepseek_session.local.json`，或加
   `"reuse_session": false` 每次新建不落盘。probe 还会打
   `probe：形状 …` 诊断行（只有事件名/键名/p/o/长度，
   不含正文和 cookie）：回复抽不全时把形状行整段发回，
   就能定位 patch 形状。

   其他站（豆包等）：浏览器登录网页版发一句话，F12「网络」页
   找到发消息的请求（豆包过滤 `completion`），右键「复制为 cURL」
   整串存进 `paste.txt` 覆盖保存，复制完立刻跑（签名参数会过期）。
   cookie、原请求 query、请求体里的 `bot_id`/`agentId`、浏览器
   `User-Agent`、各站签名头、`Authorization` 都自动拆好，不用逐个抄；
   只贴 Cookie 头、只贴 URL、PowerShell `Invoke-WebRequest`、fetch
   整串也认，cmd 的 `^"` 转义、记事本 UTF-16 保存也认。旧字段
   `cookie`/`extra_query`/`extra_headers`/`auth_token` 仍可单独填，
   粘贴解析出的值优先。`paste.txt` 已在 .gitignore 里不进仓，
   config 里旧 `paste` 没留空也不怕，`paste.txt` 最新整串优先覆盖。

3. 只发一发看回复（cookie 不回显；enabled 没开、没填 cookie、
   site 写错都在发请求前报错，不会乱发）：

   ```bash
   python3 providers/cookie_web.py --probe "你好，请只回一句：收到"
   # 配置不在默认位置时：--config 路径
   ```

> Windows 上 `python3` 没输出就换 `python`（Store 别名可能静默退出），例如 `python providers/cookie_web.py --probe "你好"`。正常会先打 `probe：读配置 …`，没这行就是 Python 本身没跑起来。

   多行催眠词不要往命令行里多行粘贴（Windows 会把每一行当一条命令）。把整段存成文件再用 `--probe-file` 读：仓库带了一份唱歌动作标记示例，复制改名就能测：

   ```bat
   copy providers\probe-prompt.example.txt providers\prompt.txt
   python providers/cookie_web.py --probe-file providers/prompt.txt
   ```

   `providers/prompt.txt` 已在 .gitignore 里，不进仓；自己写多行 prompt 也是存这个文件（记事本存的 BOM 也认）。回复里标记前有一句话、末尾有完整的 `[[action:sing]]...[[/action]]`（含 title/tempo/style/chords/notes 逐字音符），就是催眠词动作标记验通；只有标记没前文、或 notes 格式乱，就是半通过。豆包回复是 SSE 增量下发（`STREAM_CHUNK` 补丁片段 + `CHUNK_DELTA` 裸片段），适配器按序拼接、完整消息快照只补尾不重复拼，长回复不会只剩一片。

   启动先打认到哪几项（site/enabled/cookie/bot_id 等，只报头名
   不回显值）；填了却报没认到 cookie 时，报错会说清
   是 paste 没拆出 cookie、还是填错段（要填 `capabilities.chat`，
   不是 image 段）、还是改错文件（改 `config.json` 不是
   `config.example.json`）。回复打出来就是这站当前能通；发完还会打响应状态和前 200 字脱敏摘要（`probe：HTTP 200，响应前200字（脱敏）：…`，不含 cookie），抽不到回复时靠它看站点到底回了什么。报错会写停在哪一步（没配置 /
   默认关 / 风控 / 过期 / 抽不到回复），遇风控或过期停下人工确认，
   不要连发重试。测完把 `enabled` 改回 `false` 并删掉 `paste.txt`，真要用再开，
   建议可牺牲小号、低频。

## 自测（全部离线，不联网、不登录任何站）

```bash
python3 providers/base.py --selftest
python3 providers/openai_compat.py --selftest
python3 providers/cookie_web.py --selftest
python3 providers/media.py --selftest
python3 providers/action_parse.py --selftest
python3 providers/ambient.py --selftest
python3 core/templates.py --selftest
```
