# 微信适配器：ClawBot 私聊（已通）+ 小号群路线（实验未验）

微信分两条完全不同的路线，别混：

| 路线 | 状态 | 能做什么 |
|---|---|---|
| ClawBot 私聊（本目录 [`ilink.py`](ilink.py)） | ✅ 已通、默认关 | 只能和**扫码绑定的那个账号**单聊 |
| 小号群机器人（Agent WeChat 协议端） | ⚠️ 实验未验、默认关 | 设计目标是小号进普通群，**尚未登录成功** |

## 一、ClawBot 私聊适配器（ilink.py）

依据腾讯官方 openclaw-weixin 协议文档自研实现，未用第三方
桥接项目代码。纯标准库；可选 `segno`（`pip install segno`）
只用于本地渲染登录二维码，没有时保存二维码内容文件手动渲染。
媒体加解密走系统 libcrypto（AES-128-ECB+PKCS#7）。

### 能力边界（先看清再接）

- 绑定的是独立机器人身份，**不是你的微信登录态**：只能收到
  发给 ClawBot 的消息，**看不到你的聊天记录、通讯录和朋友圈，
  也不能进普通微信群**。想服务微信群看下面第二条（未验）。
- 只有扫码绑定的账号能触发：其他发信人的消息在 poll 阶段
  丢弃，不入队。
- 文本、语音转写、媒体收发双向已实测：入站图片/文件/视频
  下载解密（≤25MB、本地 0600、7 天清理），出站发图/视频/文件。
- token 只存本地 `data/session.json`（0600），只发往
  `https://*.weixin.qq.com`；baseurl/CDN 域名都做校验。
  poll/health 不打印消息正文和 token；发送失败不自动重试
  （防重复发）；errcode -14 暂停轮询 1 小时（官方会话暂停语义）。

### 用法

```bash
cd adapters/wechat
cp config.example.json config.json   # 把 enabled 改 true（默认关）
python3 ilink.py --selftest          # 离线自测，不联网
python3 ilink.py qrcode              # 申请绑定二维码（login_qr.png）
python3 ilink.py login-wait          # 扫码确认，凭证存 data/session.json
python3 ilink.py poll                # 长轮询一轮，绑定账号消息入队
python3 ilink.py pending             # 看待处理队列（不带 token）
echo "回复文本" | python3 ilink.py send --reply-to <消息id>
python3 ilink.py send-media --file <路径> --reply-to <消息id>  # caption 走 stdin
python3 ilink.py health              # 登录状态/队列深度
```

上层（智能体/桥接）定时跑 `poll`，有新消息读 `pending` 回复；
context_token 由脚本按消息 id 查找，上层不接触 token。
不带 `--reply-to` 的 `send` 是用缓存 context_token 主动给
绑定账号发消息。登录态过期重新跑 `qrcode` + `login-wait`。
停用：把 config 的 `enabled` 改回 false；彻底移除删本目录
（含 data/session.json 凭证）并在微信 ClawBot 插件里解绑。

`data/`（session/queue/chatlog/media）含凭证与聊天记录，
绝不进仓；.gitignore 需挡 `adapters/wechat/data/`、
`adapters/wechat/config.json`、`login_qr.*`。

## 二、小号群机器人（Agent WeChat 路线）：设计与现状

目标：用一个微信小号登录协议端，进普通微信群做 @ 回复与
兑换码推送。**现状：实验未验，不要当能用。** 本仓不提供
这条路线的半成品代码包装成能用，只写设计口径与实测现状：

- **未登录成功**：协议端（Agent WeChat）装过、试登扫码后被
  追加安全限制（需好友辅助验证一类），限制未解除；群收发、
  @ 回复、推码都**未真机验证**。
- **扫码可能追加安全限制**：新号/小号扫码登录非官方协议端
  可能触发额外验证甚至限制，准备可牺牲小号，不要拿主力号试；
  主号不要用来解围验证。
- **封号风险未证明更低**：非官方协议的风险没有实锤数据，
  不打包票；低频、只处理批准群、不主动骚扰是底线。
- **出口要求**：登录与长连接的出口 IP 要稳定、尽量与小号
  常用地一致（如家里路由器出口），频繁换出口更易触发风控；
  只微信走该出口，其他渠道直连。
- **没指令不自动拉码**：登录二维码只在主人私信明确指令时
  才拉取推送，默认不自动启动、不自动推码、不重推。
- **未批准群一律无视**：真登上后也只处理批准群与兑换码队列，
  未批准群直接丢弃，不按默认套服务。
- 微信群查不了群记录，兑换码群内去重（24 小时已有人发过）
  在微信群做不了，照常发并如实标注（见 core/codes_dedup_rules.md）。
- 兑换码路由里 `wechat_enabled` 默认 false，自己接通群收发
  并真机验证后再改 true（见 examples/codes_routing.example.json）。

哪天真登录成功并真机验过群收发/@/推码，再把实现脱敏上仓
并更新本节状态；在此之前谁声称微信群已通都是夸大。
