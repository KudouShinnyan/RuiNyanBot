# providers：三套模式与 provider 接口层

现场生成、需要「大脑」的功能（聊天、生图、生视频、语音）抽象成
provider 接口层：本地实现 / 智能体实现 / API（或 cookie 网页版）实现
三选一，菜单指令不变。**按能力分档、可混搭**：对话、生图、生视频、
语音各选各的（比如对话走官方 API、生图走 cookie 站点、语音走本地）；
生图走单独的生图 provider，不走语言 API，cookie 站点生图可带参考图。

## 架构口径（别反过来）

本地掌握身份、记忆、群规矩、账本、权限，负责执行与拍板；
模型只是被本地标签喂上下文、出主意的可替换大脑。换模型不换本体：
认人靠本地稳定身份打的标签（`base.format_tagged_message`），
动作靠本地解析校验（`action_parse.py`），账本和权限永远在本地。
key / cookie 只存本地私有配置，不进仓（见
[docs/private-overlay.md](../docs/private-overlay.md)）。

## 三套模式能力对比

半智能体分 API 档与 cookie 档两列写，模式本身是三套。

| 能力 | 智能体 | 半智能体（官方 API） | 半智能体（cookie 网页版） | 纯本地 |
|---|---|---|---|---|
| 聊天 | 完整，上下文理解最强 | 强，靠催眠词+身份标签 | 强，靠催眠词+身份标签 | 模板/规则接话（core/templates.py），不闲聊 |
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
| 稳定性 | 高 | 高（官方接口） | 低：接口会变、cookie 过期、风控/封号风险，默认关 | 最高，离线可跑 |

智能体模式也可按需**手动**切 cookie/API provider（如生视频额度紧
切网页版、对话省额度切另一家），默认不切；切了之后失败要回退并
如实说明（`base.FallbackChatProvider`），风控类失败停下不硬冲。

## 文件

| 文件 | 内容 |
|---|---|
| `base.py` | 接口（Chat/Media/Voice）、按能力选择、回退、限频、身份标签 |
| `openai_compat.py` | 官方 API 档：OpenAI 兼容适配器（base_url+key+模型名自填，豆包火山方舟/元宝腾讯混元/DeepSeek/千问等可换，纯标准库 urllib） |
| `cookie_web.py` | cookie 网页版档：通用框架（每站一个适配器、默认关、限频、风控停下、会话复用+本地摘要重置）+ 示例适配器规格 + 豆包/Kimi/DeepSeek/千问适配器（实验、默认关，cookie 本地私有填，临时测试后关；千问 WAF 签名头整串 cURL 粘贴自动拆（也可私有配置 extra_headers 单独填）；DeepSeek 每发先 create_pow_challenge 拿挑战、本地纯 Python 解 DeepSeekHashV1 PoW（约十几秒），鉴权靠整串拆出的 Authorization userToken）+ 元宝适配器（实验、默认关，模板法三路对照待真测，见下「元宝：模板法对照」） |
| `media.py` | 生图/生视频抓取闭环骨架：提交→轮询→下载转存本地→交桥接发群，不甩临时链接；可带参考图 |
| `action_parse.py` | 动作标记本地解析校验与兜底（整句一音展开、缺文字补等待提示、格式错当纯聊天）；判断类专用解析：怼人 `parse_diss_reply`（名单/冷却校验）、无 @ `parse_ambient_judge`（更严阈值拍板）、推送文案 `validate_push_copy`（码逐字校验）/ `polish_push_copy_or_fallback`（不过回退本地模板） |
| `ambient.py` | 无 @ 插话本地预筛（收紧防吵）+ 异步指令名单 |
| `prompts/` | 催眠词模板（见下表，均带正反例与发出前自检） |

### prompts/ 催眠词模板索引

| 文件 | 内容 |
|---|---|
| `prompts/system-prompt.md` | 身份标签协议 + 动作标记协议总纲（半智能体系统提示） |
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

## cookie 五站真测状态

状态以本地真 cookie 实测为准，没测过的不冒充通过：

| 站点 | 状态 | 说明 |
|---|---|---|
| 豆包 | 回复已验证通过 | 催眠词+完整动作块验通；整串 body 模板原样保留（cmd/bash cURL 都认），只换文本与消息 id，`a_bogus` 默认去掉、失败带原签名重试、再失败降级新建。网页/App 历史同步不追求（回复不一定进会话历史），能回复即可 |
| Kimi | 已验证通过 | 会话复用、refresh_token 自动刷新已实装 |
| DeepSeek | 已验证通过 | 大肥鱼也能当大脑了：PoW 本地求解、会话复用落盘，催眠词完整动作块验通 |
| 千问 | WAF 对照诊断待真测 | qianwen.com 模板换文本被阿里 WAF punish（rgv587）；已加 `--probe-qwen-diag` 三路对照：①去 bx-* 签名头换文本 ②带签名换文本 ③整串原样重放对照，另有 chat.qwen.ai 国际版路（贴该站整串，Authorization 自动透传）；国际版整串 query/body 的 chat_id 已自动对齐（cmd cURL 的 ^ 转义残留会让两边对不上回 Bad_Request）；哪条通就把 `qwen_mode` 写进 config 固定 |
| 元宝 | 模板法对照待真测 | 旧路换 prompt 回 HTTP 400（疑 QIMEI 签名绑定请求体）；已按豆包模板法改：整串 body 原样只换 prompt/displayPrompt、offset/conversationId 不动、紧凑序列化、模板模式不补造头，加 `--probe-yuanbao-diag` 三路对照（①去 QIMEI 签名头换文本 ②带签名模板换文本 ③整串原样重放），哪条换文本路通把 `yuanbao_mode` 写进 config 固定，见下 |

## 元宝：模板法对照待真测

元宝旧结论是实验不可用：`api/chat` 强制 QIMEI 动态签名
（`X-Uskey`/`X-Bus-Params-Md5`/`X-Timestamp` 一组，外加
`X-HY93`/`X-device-id` 等设备指纹头），整串复制
`api/chat/<对话id>` 请求、签名齐全新鲜、复用
conversationId/chatModelId、请求体只换
`prompt`/`displayPrompt`，站点仍回 HTTP 400 空响应，
疑签名绑定原请求体、透传旧签名发不了新问题。

豆包整串 body 模板法跑通后，元宝按同一套再试一轮，
并把之前和浏览器原请求对不上的地方收紧：模板只换
`prompt`/`displayPrompt`，`offsetOfHour`/
`conversationId` 等其余字段逐字不动；紧凑序列化贴近
浏览器原请求；模板模式不补造原请求没有的头
（`chat_version`/`X-Traceparent` 等有就原样带、没有不加）。
判读靠三路对照诊断（同千问 `--probe-qwen-diag`）：

```bash
# config 里 site 改 "yuanbao"、enabled 改 true；
# 元宝网页发一条，F12 网络页过滤 api/chat，右键对话 id
# 那个请求「复制为 cURL」整串覆盖 providers/paste.txt，
# 复制完立刻跑（签名时间戳放久过期）：
python providers/cookie_web.py --probe-yuanbao-diag "你好"
```

- ①去签名头换文本通：config 加 `"yuanbao_mode": "unsigned"`
  固定，之后普通 `--probe` / `--probe-file` 发新问题。
- ②带签名模板换文本通：加 `"yuanbao_mode": "signed"` 固定
  （也是默认）。
- ③原样重放通、①②不通：QIMEI 签名绑请求体，cookie 档
  发不了新问题，别反复复制整串硬冲，走官方 API 档
  （腾讯混元，`openai_compat.py`，config 示例已内置
  api_key/base_url/model 空字段）。
- 三条都不通：签名过期或浏览器指纹对不上，重新复制
  api/chat 整串立刻跑诊断；还不行走官方 API 档。

注意③原样重放会把整串里那句原话再发一遍到原会话，
介意就先在元宝开个新会话随便发一句再复制那条。
签名纯本地无法可靠生成，本仓不绕过/伪造签名。
诊断输出不含 cookie/签名值，整段发回即可判读。

## cookie 档一发真测（填完 cookie 只发一条验证）

适配器默认关（元宝模板法对照待真测，见上，先跑诊断再决定）。想自己验一站通不通，不用先把
整套半智能体接起来，三步：

1. 复制模板为本地私有配置（不进仓）：

   ```bash
   cp providers/config.example.json providers/config.json
   ```

2. 改 `capabilities.chat` 段，只动三处：`provider` 是
   `"cookie_web"`，`site` 填 `doubao` / `kimi` /
   `deepseek` / `qwen` / `yuanbao` 之一（元宝先跑
   `--probe-yuanbao-diag` 三路对照，见上），`enabled` 改 `true`，剩下整串粘贴。示例里内置的
   `api_key`/`base_url`/`model` 是官方 API 档用的，cookie 档留空不用填；
   切官方 API 时把 `provider` 改 `openai_compat` 再填这三项。

   豆包会话默认复用、不每次新建：适配器内存里本来就靠
   `conversation_id` 续聊，只是 probe 每跑一次是新进程、
   内存会话留不住；现在 `conversation_id` 存到
   `providers/doubao_session.local.json`（不进仓），之后
   每次 probe/调用续聊同一会话，启动行
   `session=复用已存会话`；第一次或删掉那个文件后是
   `session=新建后保存复用`。种子/已存会话续聊失败
   （如 710020202）会自动降级新建会话临时回复并如实提示，
   降级也失败会明说没重试成功（签名 `a_bogus` 可能绑定
   请求体/已过期，重新复制整串后立刻跑）。想开新会话就删
   `doubao_session.local.json`，或加
   `"reuse_session": false` 每次新建不落盘。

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

   其他站：浏览器登录该站网页版随便发一句话，F12「网络」页
   找到发消息的请求（豆包过滤 `completion`、千问过滤
   `chat`（qianwen.com 的 chat?biz_id=ai_qwen 请求） 复制完立刻跑；千问若回 WAF punish（rgv587），跑 `python providers/cookie_web.py --probe-qwen-diag "你好"` 三路对照（去签名头/带签名/原样重放，通的那条把 `qwen_mode` 写进 config），或登录 chat.qwen.ai 过滤 completions 复制整串试国际版路；元宝过滤 `api/chat` 复制对话 id 那个请求
   整串后立刻跑 `--probe-yuanbao-diag` 三路对照，见上），
   右键「复制为 cURL」整串存进
   `paste.txt`，
   cookie、原请求 query 整串（豆包 `msToken`/`a_bogus`/`device_id`/
   `web_id`/`fp` 等）、请求体里的 `bot_id`/`agentId`、浏览器
   `User-Agent`、各站签名头整串保留（元宝 QIMEI 全套
   `X-Uskey`/`X-Bus-Params-Md5`/`X-Timestamp`/`X-HY93`/
   `X-device-id`（`X-HY92` 有就带、真机 api/chat 整串不一定有）
   缺了可能回「服务繁忙，请稍后再试」；只贴
   cookie 不够）、`Authorization` 自动拆好，不用逐个抄。元宝
   签名里的时间戳那组放久会过期，复制完整串覆盖 `paste.txt`
   后立刻跑 probe，别隔一阵再跑。复制的是 api/chat 请求时
   会复用整串里的 conversationId/chatModelId 只发一发（签名
   不先拿去建会话用两次，否则站点回「无法回答」）；请求体
   直接用整串 `--data-raw` 的真机原样 JSON 当模板、只换
   `prompt`/`displayPrompt`/`conversationId`，其余字段逐字
   保留（解析不出模板才退回构造形状）；`Content-Type`/
   `Accept`/`chat_version`/`X-Traceparent`/`X-Agentid` 也以
   整串原值为准，不写死猜、不改格式重造（头名下划线不会被
   清洗剥掉，`chat_version` 不会变成 `chatversion` 重复发）；
   cmd 整串
   头名带的 `^` 残留会自动清洗去重，不会原样发出去。只贴
   Cookie/URL 拆不出 `bot_id` 时用豆包默认助手 `bot_id` 兜底
   （空值站点回 invalid param），整串 cURL 最稳；cmd 的 `^"`
   转义也认。
   只贴 Cookie 头、只贴 completion URL、PowerShell
   `Invoke-WebRequest`、fetch 整串、或整串直接贴进旧
   `cookie` 字段也认；键名大小写（`Cookie`/`Paste`）也认。
   `paste` 只贴 URL 时保留单独填的 `cookie` 字段，不会覆盖。怕 JSON 转义麻烦：整串原样存成
   `providers/paste.txt`（已在 .gitignore 里挡住不进仓；
   config 里旧 `paste` 没留空也不怕，`paste.txt` 最新整串
   优先覆盖，记事本 UTF-16 保存也认），或跑 probe 时加
   `--paste-file 路径`。cmd cURL 的 `^\^"` 转义、头名大小写、
   `-H` 后无空格都认，签名头不会因分词拆错位被丢。
   旧字段 `cookie`/`extra_query`/`extra_headers`/`auth_token`
   仍可单独填，粘贴解析出的值优先。签名参数会过期，过期重新
   复制一串覆盖即可，本仓不生成也不绕过。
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

   启动先打认到哪几项（site/enabled/cookie/bot_id，Kimi 看
   `auth=认到了/没认到（会 401）`、`refresh=认到了/没认到` 和 `session=复用已存会话/
   新建后保存复用`，元宝 agent_id/签名参数——
   签名头也算、只报头名不回显值；元宝
   QIMEI 头缺哪个、签名时间戳是不是太旧也会先提醒）；填了却报没认到 cookie 时，报错会说清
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
