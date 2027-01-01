# 本地生图 anima-cpu：provider 切换、安装为什么会被拦、许可证

生图多一档本地 provider（[anima-cpu](https://github.com/sepiablue-ai/anima-cpu)，
stable-diffusion.cpp 的 sd-cli 跑 Anima 模型，纯 CPU 无 GPU）。
切换只加在专属菜单的 `/生成设置`（仅主人私聊改、指定的人看、群里不露）：
「生图切本地 / 生图切内置 / 生图切自动」，默认内置。**其他行为照旧**——
谁能用、冷却、每日上限、参考图库存、发图方式都不变，区别只是走哪个 provider。
当前档与本地装没装：`generation_gate.py provider`（JSON）。

- 内置：原有生图，快、质量稳，耗额度。
- 本地：不耗 token，代价时间和 CPU（512 图约 1 分钟量级、大图更久），
  内存约 1.2–2GB，一次只跑一张，生成期间回复会变慢；等待提示写
  「本地画图约 1 分钟」，不承诺精确时长。参考图走 SnapRef 同角色复现，
  头像库存照用（一图一角色，不能叠 LoRA）。失败如实报错，**不自动回退内置**，
  免得掩盖故障。
- 自动：本地装好优先本地，本地失败才回退内置并明说。

模型与 sd-cli 二进制不入仓：仓里只放切换逻辑、调用封装与本文档，
使用者自己跑 anima-cpu 的 `install.sh` 拉取（逐文件 SHA256 校验、只写
`ANIMA_HOME`、无 sudo；`--snapref` 另下约 764MB 适配器，模型合计约 2.1GB）。
`ANIMA_HOME` 建议放持久目录（如 `~/workspace/anima`，扛 VM 替换）；
探测查 `bin-lowmem/sd-cli` + 四个模型齐不齐，缺了提示跑 install.sh，
**不在点单时静默下载 2GB**。LoRA 按需追加，不预装。

## 安装为什么会被拦、怎么才不会被拦

在智能体环境里克隆仓库没事，被拦的是**运行下载脚本**：`install.sh`
会从网络拉二进制和大模型，执行风险检查会拦下派子代理运行它，
主人确认过也可能再拦（子代理那层确认不算数）。正确姿势：

1. 主人在主聊明确批准运行 `install.sh`（说清是这个脚本）。
2. 先只读审查脚本：下载什么、SHA256 校验、只写 `ANIMA_HOME`、无 sudo、
   SnapRef 仅 `--snapref` 才下——审查结论念给主人听。
3. **主会话直接跑，不再委托子代理**；SnapRef 同样主会话直跑。
4. 不要拆步骤绕检查：手动分开下模型、校验、放置本质是规避，
   被拦就走上面三步，不要换花样绕。

## 许可证（分层标注）

- anima-cpu 仓库脚本与文档：MIT。
- sd-cli：stable-diffusion.cpp（MIT）fork，含 SnapRef 移植（Apache-2.0）。
- Anima 模型 + SnapRef v3 适配器：CircleStone Labs Non-Commercial——
  **模型非商用、生成图可商用、转换后的 LoRA 非商用**（派生物同限）。
- Steppe 高速与脸检测模型：MIT。
- `convert_lora.py` 本身 MIT，但转换产物非商用，最容易漏标。

## 模型版本：优先 v1.2，旧版备选回退

- **优先（本地默认）**：Anima Turbo **v1.2 Q6_K**，文件
  `anima-turbo-v1.2-Q6_K.gguf`，来源 Hugging Face
  `Pentium95/Anima-Turbo-v1.2-GGUF`，大小 1896243072 字节，
  SHA256 `432534236bc6f1407845411254f4517a5e2c878426e23ca99bab75de581f1629`。
  参数：512×512、**8 步**、CFG 1、euler / beta；实测约 1 分 28 秒，
  SnapRef 贴角色验过（约 1 分 42 秒）。画风比旧版精致，速度不输旧版。
- **备选回退**：旧版 Turbo v1.1 Q4，文件 `anima-q4.gguf`
  （anima-cpu install.sh 默认拉的那套），参数 **4 步**、CFG 1、
  euler / beta。下载源挂了、内存紧或新版出问题时回退旧版；
  本地只保留 v1.2，探测以 v1.2 为准；旧版只记在本文档作备选，回退时照记录重新下载。
- **LoRA 不默认叠**：Turbo 已蒸馏调优，叠风格 LoRA 容易把画风带偏、
  强度要逐个试；SnapRef 贴角色时也不能叠 LoRA。明确要特定画风时
  才按需加，默认只跑模型本体。
- 模型本体不入仓，仓里只记版本/来源/校验/参数，回退照此记录下旧版。

## 多风格与半智能体切换口径

- 本地按需求风格判断切模型：二次元/贴角色走 Anima，
  写实/风景走写实模型（按需预装验过再启用），拿不准默认二次元。
  整活贴角色、要快不耗额度走本地；真要精致成品/复杂构图走内置；
  内置用不了（半孤儿）全走本地按风格切。
- 半智能体（官方 API / cookie 网页版）同样能切：本地规矩写清风格
  判断与各模型参数，催眠协议里大脑只回提示词 + 风格标记，
  本地解析后切模型——切不切、切哪个本地拍板，不靠大脑自觉。

写实三模型（Z-Image 优先/SDXL Turbo/Flux Schnell）、本地生视频 Wan 备用与自动下载清单见 [`local-video.md`](local-video.md)。
