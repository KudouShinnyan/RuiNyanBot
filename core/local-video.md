# 本地生视频备用（Wan2.1）与写实生图三模型

## 分工

- 整活短片：动态漫（本地合成，快）。
- 真视频：内置生视频优先（质量/速度稳，耗额度）。
- 本地 Wan：备用，半孤儿（内置用不了）或本地模式时跑；
  排队低优先级、一次一条，生成期间回复会变慢，等待提示要明说。
- 生视频来源在 `/生成设置` 切（内置/本地/自动，默认内置，
  「生视频切本地」），仅主人私聊改。缺模型时提示下载命令，
  不在点单时静默下载大模型。

## Wan2.1-T2V-1.3B Q4（本地生视频备用）

选型理由：1.3B 是能 CPU 跑的最小档，Q4 全套约 4.73GB；
14B 档 CPU 不现实。许可证 Apache-2.0（Wan2.1/UMT5/VAE，
off-grid-ai GGUF 转换）。

| 文件 | 大小 | 来源 |
|---|---|---|
| Wan2.1-T2V-1.3B-calibrated-Q4_K_S.gguf | 816061024 | off-grid-ai/Wan2.1-T2V-1.3B-GGUF |
| umt5-xxl-encoder-Q4_K_M.gguf | 3655145312 | off-grid-ai/Video-Companions-GGUF |
| wan_2.1_vae.safetensors | 253815318 | off-grid-ai/Video-Companions-GGUF |

SHA256 与下载见清单 `core/model_manifest.json` 条目
`wan2.1-t2v-1.3b-q4`，`python3 tools/download_models.py
download wan2.1-t2v-1.3b-q4` 断点续传+校验，模型不入仓。

sd-cli 需支持 `-M vid_gen`（anima-lowmem-8+ 已含 vid_gen
模式与 .mp4 输出）。低规格起步：480×272、17–33 帧，
nice 低优先级一次一条。实测耗时/内存见下方记录
（没测完标待实测，不编数字）。

- 实测（4核7.8GB，nice低优先级，`--params-backend te=disk,vae=disk --vae-tiling`）：480×272、17帧、8fps、10步 CFG6 flow-shift 3 euler seed42，雪街猫，总耗时 15 分 39 秒（编码约78秒、采样365秒约35秒/步、VAE解码417秒），进程 RSS 观察峰值约 4.2GB，产出 103KB mp4（2.125秒）。10步低规格画面偏紫、细节糙，只证明链路通；正式出片建议20步、33帧起，耗时按步数/帧数线性涨，半小时级排队，等待提示明说。

## 写实生图三模型（优先 SDXL Turbo 快，Z-Image 质量档）

二次元走 Anima v1.2 默认/v1.1 备选（见 anima-image.md）；
写实/风景三选一，清单条目同名可自动下：

1. **SDXL Turbo Q4（优先，快）** `sdxl-turbo-q4`：2.71GB、1 步 CFG1，
   本地写实默认；taesdxl 小解码器（madebyollin/taesdxl，MIT）清单内一并下。实测：512×512 1步 CFG1 seed42 冬日咖啡馆，1 分 10 秒（采样约60秒、taesd解码约1秒），画面偏绘画感、细节糊一截，胜在快，等久不耐烦时默认它。
2. **Z-Image Turbo Q4_K（质量档）** `z-image-turbo-q4k`：
   leejet GGUF 主模型 3.86GB + Qwen3-4B 编码器 2.50GB +
   VAE 0.17GB，8 步 CFG1。写实与文字渲染最好，Apache-2.0；
   代价内存峰值高、慢。实测：512×512 8步 CFG1 euler seed42 冬日咖啡馆写实图成功，耗时 8 分 19 秒（当时机器有其他负载：编码 56 秒、采样 412 秒、VAE 23 秒），画风真写实；空载应更快，以实测负载口径为准不承诺。要质量、能等才切它。
3. **Flux Schnell Q4** `flux-schnell-q4`：主模型 6.88GB +
   T5 编码器约 4.89GB（fp8）+ CLIP-L，4 步 CFG1；
   写实强但最大最慢，VAE 官方源可能需登录手动下。

半智能体催眠切换：本地规矩按风格判断（二次元 Anima /
写实 SDXL 优先、要质量切 Z-Image / 视频 Wan 备用），大脑只回提示词+
风格标记，本地解析切模型，切不切本地拍板。

## 自动下载清单

`core/model_manifest.json` 单一数据源（名称/风格/优先级/
文件 URL/大小/SHA256/参数/许可证），`tools/download_models.py`
支持 `list` / `check [名称]` / `download <名称>` /
`download --all`：断点续传、SHA256 校验、已下跳过、
磁盘预检、zip/tar 安全解压。**默认不自动下大模型**：
陌生人拉仓不会自己下十几 GB；纯本地首次缺模型提示命令，
主人确认或显式命令才下。唱歌声库/采样同清单：能公开
直链且许可证允许的自动拉（绮萱/Awata/部分 GitHub 采样），
需登录/同意规约/来源不稳定的标手动给步骤（CHiAKi、
其余声库、GeneralUser、FluidR3、Pianobook 等），
逐个授权见 music.md。环境变量 `ANIMA_HOME` /
`SINGING_ENGINE_DIR` / `ARRANGE_ENGINE_DIR` 指已有目录。

## 下载资源全面审计

| 大类 | 清单条目 | 方式 |
|---|---|---|
| 生图模型 | anima-v1.2 / anima-v1.1 / z-image-turbo-q4k / sdxl-turbo-q4 / flux-schnell-q4 | 自动下校验（sd-cli/Flux VAE 手动注） |
| 生视频模型 | wan2.1-t2v-1.3b-q4 | 自动下校验 |
| 唱歌声库 | qixuan / awata-weak 自动；chiaki-openutau / voicebanks-manual 手动 | 官网规约/版本变的明说手动 |
| 编曲采样音色 | samples-github 自动；generaluser-gs / fluidr3-gm / samples-manual 手动 | Pianobook/Freesound 需登录不自动拉 |
| STT | faster-whisper-base | 自动下校验（pip 包另装） |
| TTS | tts-external | 外部命令私有配置，手动 |
| OCR | system-tools 内 tesseract+语言包 | 系统包手动装 |
| 图库/参考图 | gallery-sync | 运行时按需补齐，真图不入仓不批量爬 |
| 游戏数据 | game-data-sync | 每周同步本地数据集，缺失查 Wiki |
| 字体 | system-tools 内 fonts-noto-cjk | 系统包手动装 |
| 表情包/模板/动态漫/熊坑 | templates-inrepo | 代码生成/仓内模板，立绘素材自备 |
| 二进制工具 | system-tools（ffmpeg/fluidsynth/LibreOffice/pip 包） | 系统/pip 手动装，版本随发行版 |
| 私人数据凭证 | private-data-never | 绝不自动下、绝不入清单文件项，本地 0600 自备 |
