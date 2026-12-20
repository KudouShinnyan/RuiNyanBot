# 夺舍：让主人用锐喵CQ 以机器人身份说话

「夺舍」是主人用锐喵CQ 客户端连上机器人后端，以机器人
身份收发消息，和机器人并行使用：群里看到的是机器人在
说话，实际是主人在打字。机器人不让位，主人夺舍发的
消息内部要标记成主人代发，机器人不回复自己，但记进
上下文。

## 先分清方向

本目录其他适配器是**机器人连 OneBot 实现**（机器人当
客户端，go-cqhttp/NapCat 当服务端）。夺舍正好反过来：
**锐喵CQ 当客户端，机器人桥接当服务端**，对外提供一个
go-cqhttp 形状的 OneBot v11 HTTP API。不要拿现有转发
适配器去接锐喵CQ，方向不对。

两种部署：

1. **有真 go-cqhttp 在跑**：锐喵CQ 本来就按 go-cqhttp
   的 HTTP API + `get_updates` 长轮询写的，直接连
   go-cqhttp 即可，不需要本节的后端。注意 NapCat、
   Gensokyo 没有 `get_updates` 长轮询，接不了锐喵CQ，
   配置里补字段也变不出来。
2. **QQ 官方机器人等没有 OneBot 服务端的桥接**：桥接
   自己实现一个最小 OneBot HTTP 服务端给锐喵CQ 连，
   规格见下。参考实现随适配器补完进度开源；在此之前，
   智能体可按本节规格在自己的桥接上实现。

## 后端接口规格（最小集）

监听本机端口（默认 5700，与锐喵CQ 默认填写一致），
所有请求都要鉴权：`Authorization: Bearer <token>` 或
`?access_token=<token>`。token 本地生成、0600 保存，
不进仓库、不进群。

| 接口 | 用途 |
|---|---|
| `/get_updates` | 长轮询拉事件（go-cqhttp 扩展），参数 `timeout`/`limit`，返回事件数组 |
| `/send_group_msg` | 以机器人身份发群消息，只许发已批准群 |
| `/send_private_msg` | 发私聊，只许发主人/已与机器人私聊过的人 |
| `/send_msg` | 按 `message_type` 分发上面两个 |
| `/get_login_info` | 机器人自己的 ID 与昵称 |
| `/get_status` | 在线状态，客户端用来探活 |
| `/get_version_info` | 应用名/版本/`protocol_version: v11` |
| `/get_friend_list` | 好友列表（见过的人即可） |
| `/get_group_list` / `/get_group_info` | 已批准群列表与信息 |
| `/get_group_member_list` / `/get_group_member_info` | 群成员（见过的即可） |
| `/get_stranger_info` | 用户资料 |
| `/get_msg` | 按 message_id 查一条入站消息 |
| `/get_avatar` | 头像图，参数 `user_id` 或 `group_id`、`size` |

响应统一 go-cqhttp 形状：`{status, retcode, data}`，
失败时 retcode 非 0 并带可读说明。参数同时认 query、
JSON body 与 form-urlencoded，客户端怎么发都接得住。

## 事件格式

入站消息事件（`post_type: "message"`）至少带：
`self_id`、`message_type`（group/private）、`user_id`、
群消息的 `group_id`、`message`、`raw_message`、
`message_id`、`time`、`sender: {user_id, nickname, card}`。

机器人自己发的消息也要以 `post_type: "message_sent"`
事件推回事件流，否则夺舍端看不到机器人回复、会话会
对不上。私聊的 `message_sent` 事件 `user_id` 填对方，
不要填机器人自己，否则客户端会单独建一个会话。
客户端经 `send_*` 自己发的消息不要再回推，避免重复。

## ID 与头像

QQ 官方机器人只给 openid、给不了真 QQ 号。后端把
openid 哈希映射成稳定的数字 ID 给客户端用，映射表
本地持久化（0600），openid 本身不出机器。数字 ID 不是
真 QQ 号，客户端按真号拼头像会拿到陌生人头像，所以
头像走 `/get_avatar`：机器人自己用主人给的角色图，
其他人/群没有真头像时用昵称首字生成的占位图，不要
冒充真头像。性别、年龄、等级这类官方 API 给不了的
字段填 unknown/0，不要编。

昵称与群名同样只能从入站事件里学：没见过的人/群用
占位名，见过之后用真实昵称覆盖。不要为了凑列表去
调没有权限的成员接口。

## 消息内容转换

- 出站认 CQ 码与消息段两种形态：`[CQ:at,qq=<数字ID>]`
  按 ID 映射转成平台的 @；纯文本 `<@id>` 在 QQ 官方
  群不渲染，要走平台的 @ 标签。
- `[CQ:face,id=N]`：官方 API 没有表情段，转成最接近
  的 Unicode emoji，不要发「[face暂不支持]」占位。
  客户端的表情编号可能与标准对照表对不上，收到对不上
  的 id 先记录、按实际效果校准。
- 图片等其他段不支持时明确占位说明，不要静默丢弃。

## 暴露到公网

后端只绑 `127.0.0.1`，不要直接绑 `0.0.0.0`。锐喵CQ
在外网连时，在前面放隧道或反向代理转发到本机端口；
客户端填隧道给的地址和端口（不一定是 5700，客户端
可改）。隧道地址和 token 只发主人私聊，不进群、不进
仓库。免费隧道约 1 小时过期是常态：自动重连，地址
变了私聊推主人新地址，token 保持不变。

## 安全口径

- 夺舍等于拿机器人身份说话，只给主人本人，不给其他
  人，哪怕是信任名单里的人。默认关，主人自己开。
- 发送范围在后端卡死：群只许已批准群，私聊只许主人
  和已与机器人私聊过的人；未批准群一律无视，不因为
  夺舍端请求就破例。
- token 按密码保管：0600、常数时间比较、请求体大小
  上限、未知接口 404。日志里不要打印 token。
- 主人代发的消息在桥接内部标记来源，机器人不触发
  自己、不当群友发言处理，但记入群上下文供后续回复
  引用。
