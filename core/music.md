# 本地唱歌 + 编曲 + 音效/环境音（core/music）

本地音源唱歌、现编纯音乐编曲、音效/环境音合成、朗读/语音回的语音条投递。纯本地
（非智能体）模式拉下来装好引擎就能跑；智能体/半智能体模式在上面
现编歌词、扒谱还原、按上下文发挥，指令与菜单不变。

| 文件 | 功能 |
|---|---|
| `sing.py` | /唱歌 入口：校验、冷却/队列、等待提示、投递、工程/MIDI 按需发、PV 入口转发；`ai` 子命令接现编歌词+音符 |
| `midi_channels.py` | 翻唱找谱：本地 midi_cache 索引 + 多渠道按需查询轮询限频，版权档标记 |
| `pv.py` | 唱歌 PV 入口：形态/字幕/角色/画幅解析，经典 PV 关键图镜头合成，其余形态转发 music_video |
| `music_video.py` | 音乐视频本地渲染：频谱/鼓点分析，组合（律动+歌词）/律动/歌词MV/节拍剪辑/立绘律动/口型律动/舞台拆件七形态，唱歌编曲成品可套 |
| `local_sing.py` | 本地渲染：OpenUtau + 音源，6 套旋律风格、伴奏混音、存档、复用上一首人声 |
| `arrange.py` | /编曲：FluidSynth + SoundFont 现编纯音乐，9 套风格（与唱歌同名同义）、可选主音色、MIDI 存档 |
| `guzheng.py` | 真古筝采样渲染：中国风/古风主奏选到古筝时本地换采样（MIDI 仍写 GM 107），缺采样回退 GM |
| `desc_title.py` | 描述处理：摘修饰词调速度/情绪、标题凝练（共享模块） |
| `phoneme_map.py` | 跨语种近音映射：中↔日↔英逐音节映射、多音字词典、带歌词工程导出 |
| `sfx.py` | /音效 梗音效/8bit/警报/恐怖 + /环境音 雨声/海浪/篝火/深夜电台，纯标准库合成无素材 |
| `voice_cmd.py` | /说 原样朗读、/语音回 语音回复（TTS + 投递） |
| `voice_silk.py` | 任意音频 → QQ 语音条 silk（ffmpeg + pilk） |

依赖同仓 `core/generation_gate.py`（生成设置：谁能用/冷却/每日上限、
指定的人判定）。脚本 `BASE` 指仓库根，数据在 `data/`，兄弟脚本同在
`core/` 平铺互引。引擎目录按仓库位置推导，不依赖 `HOME`
（桥接 daemon 环境可能无 HOME，`expanduser` 会落错目录）。

## 目录放法与环境变量

音源/音色库本体不入仓（体积与授权），按下表放好或用环境变量指过去。
自检认文件不认来源：链接过期时手动下好放到指定目录即可，不必改代码。

```
engines/
  singing-prototype/        # SINGING_ENGINE_DIR（旧名 SING_ENGINE_DIR 兼容）
    ou/OpenUtau.Cli         # OpenUtau CLI
    ou/Singers/Chiaki/      # CHiAKi 音源（CLI 包内含）
    singers/qixuan/         # 绮萱 Qixuan（默认音源，少女音须署名+标AI）
    singers/awata-weak/     # Awata Weak DiffSinger（候选，少女音可商用免许可）
    singers/kumi/           # 笔音クミ DiffSinger（候选，少女音可商用免许可；Hitsune_Kumi+0_CORE）
    singers/hanami/         # Hoshino Hanami DiffSinger（候选少女音，可商用须署名）
    singers/ritsu-ds/       # 波音リツ DiffSinger（候选，可商用免署名）
    singers/ritsu-utau/     # 波音リツ UTAU 连续音（候选，非AI快档）
    singers/teto/           # 重音テト UTAU（候选，非AI快档）
    singers/tsukuyomi/      # つくよみちゃん UTAU（候选，非AI快档）
    singers/reika/          # 三色零歌（可选，非商用）
    singers/ayaka/          # 三色彩歌（可选，非商用）
  music-arrange/            # ARRANGE_ENGINE_DIR
    soundfonts/generaluser-gs/GeneralUser-GS.sf2  # 默认库(真古筝其余轨也走它)
    soundfonts/FluidR3_GM.sf2           # 回退库
    soundfonts/guzheng-osaka-sunset/*.nki  # 古筝采样(可选, 缺失回退GM)
    vendor/mido/            # pip install --target engines/music-arrange/vendor mido
  suno-skill/sunoai-cn-music/   # SUNO_SKILL_DIR（可选，Suno 档）
    scripts/music-client.mjs
vendor/pilk/                # pip install --target vendor pilk（仓库根执行）
data/
  phoneme/char_pinyin.json  # 跨语种映射字表（见下）
  sing_archive/ arrange_archive/   # 工程存档（运行时生成，0600）
  sing_queue.jsonl          # TG/DC 投递队列，各桥消费
```

| 环境变量 | 作用 | 默认 |
|---|---|---|
| `SINGING_ENGINE_DIR` | 唱歌引擎/音源目录 | `engines/singing-prototype/` |
| `ARRANGE_ENGINE_DIR` | 编曲引擎目录 | `engines/music-arrange/` |
| `ARRANGE_SOUNDFONT` | 指定 SoundFont 文件 | 显式指定永远优先；未指定时默认 GeneralUser GS（真古筝采样时其余轨同样走默认候选序，不搞特殊），缺失/损坏回退 FluidR3，再退 `soundfonts/` 其他库与系统路径 |
| `GUZHENG_NKI` | 指定古筝采样 .nki 文件 | 引擎 `soundfonts/guzheng-osaka-sunset/` 下第一个 .nki |
| `SUNO_SKILL_DIR` | Suno 引擎（指 `sunoai-cn-music/` 本身或含它的根目录） | `engines/suno-skill/sunoai-cn-music/` |
| `QQ_BRIDGE_CMD` | QQ 投递桥接 CLI（如 `adapters/qq/bridge.mjs`，.mjs/.js 自动用 node 跑；也可填可执行文件或带参数命令） | 未配 = 纯本地无桥接，QQ 投递如实失败记日志，不装成功 |
| `TTS_CMD` / `TTS_VOICE` | 朗读 TTS 命令 / 声线 ID（私有配置填，不入仓） | `tts` / 空（服务默认声线；注意有些服务 default 是男声，别默认串男声） |
| `QQ_DATA_DIR` | 数据目录 | `data/` |

系统依赖：`ffmpeg`/`ffprobe`（转码混音）、`fluidsynth`（编曲渲染）、
Node（Suno 档与 .mjs 桥接时）。fluidsynth 优先用引擎
`bin/fluidsynth`（持久版）：apt 装在 `/usr` 的随 VM/容器更换消失、
会让 /编曲 间歇必然失败；持久版做法是 `apt-get download fluidsynth
libfluidsynth3` 及系统缺失的依赖库 deb，`dpkg-deb -x` 解到引擎
`fluidsynth-persist/`，再写 `bin/fluidsynth` wrapper 设
`LD_LIBRARY_PATH` 指向解压的库目录后 exec 真二进制。系统版只作兜底。

## 音源/音色库获取与授权

- **绮萱 Qixuan v2.7.0（默认音源，DiffSinger 中/日/英）**：
  GitHub `yqzhishen/qixuan-diffsinger` releases 下
  `Qixuan_v2.7.0_DiffSinger_OpenUtau.zip`，解到
  `engines/singing-prototype/singers/qixuan/`。
  授权：声库**可商用、利润不计额度**（投稿/发行/广告收益均可），
  公开平台须在明显位置署名「绮萱」+「DiffSinger」并标注 AI 合成
  （脚本完成文案自动标「音源：绮萱 (DiffSinger)，AI合成」）；
  禁血腥暴力色情人身攻击、政治/宗教宣传、拿合成人声训练/蒸馏、
  改模型权重。人物形象图单独授权、**不可商用**，别拿来当封面。
  **声码器坑**：包内不带声码器，官方指定社区声码器
  `pc_nsf_hifigan_44.1k_hop512_128bin_2025.02` 权重是
  CC BY-NC-SA **非商用**，整条链商用不干净。干净链做法：把
  CHiAKi 自带声码器 `chiaki_vocoder_2026.12.2`（Apache-2.0，
  含权重）的 `dsvocoder/` 拷进绮萱目录，`dsconfig.yaml` 里
  `vocoder:` 改成 `chiaki_vocoder_2026.12.2`（参数同为
  44.1k/hop512/128bin，已实测中/日/英可渲）。这种改版只本地用、
  不要再分发。原默认浅律 Asaritsu 非商用已移除，点名浅律自动
  用当前默认音源；默认/回退音源在专属私聊 `/音源设置` 维护
  （`core/voice_settings.py` + `data/sing_config.json`，出厂默认
  绮萱、回退 CHiAKi，示例 `examples/sing_config.example.json`）：
  指定的人可看、只有主人能改，私聊自然语言改（「默认音源改成
  CHiAKi」「回退音源设为绮萱」）。默认可设非商用（没点名唱的歌
  索取音频/工程走回退），回退只能选可商用、设非商用拒绝不落盘；
  配置手填无效回退自动改用第一个可商用不随机。索取音频时给
  30 秒挑选可商用音源，超时按默认回退音源重渲；工程只改音源名
  不重渲。默认音源未装时脚本自动退已装可商用音源，不整首失败。
- **CHiAKi（可选音源，DiffSinger）**：OpenUtau-Chiaki CLI 包内含。
  GitHub `chiakich/OpenUtau-chiaki` releases 下
  `OpenUtau-Chiaki-cli-linux-x64.tar.gz`，解到
  `engines/singing-prototype/ou/`（解压加 `--no-same-owner`）。
  该 CLI 包只有 DiffSinger、缺 UTAU 渲染器 `libworldline.so`，
  从上游 OpenUtau（GitHub `openutau/OpenUtau`）linux-x64 包里抽
  这一个文件补进 `ou/`，三色家 UTAU 音源才渲得出。
  授权：免费，作品可商用/贩售/广告收益，**须标 credit
  `Vocal: CHiAKi (DiffSinger)`**（脚本完成文案自动带）；音源本身
  不可单独再分发/贩售，分享贴官方下载页；立绘不可用在周边。
  CHiAKi 多语言（中/日/英 phonemizer 按歌词语言自动选）。
- **三色零歌 / 三色彩歌（UTAU 中文 CVVC，可选）**：官网
  `harujpg.wixsite.com/sanshoku` 配布所下载，解到
  `engines/singing-prototype/singers/reika/`、`singers/ayaka/`。
  授权：**免费非商用**；作品公开时尽量在易确认处标音源名（脚本
  自动标）；音源文件不可无联系再分发/贩售；商业活动相关用途须
  事前联系作者；禁止改音源做新角色、政治/宗教/诽谤用途。
  三色家只有中文 phonemizer，日英歌词请用绮萱/Awata Weak/笔音クミ/CHiAKi。
- **候选声源（2026-12-27 定：UTAU 听感差一截不设默认，默认回绮萱
  （少女音中文稳，须署名+标AI）；Awata Weak/笔音クミ/CHiAKi稚嫩
  保留候选，以下均可切换，`/唱歌 换音源` 列表标注商用/署名）**：
  - **波音リツ DiffSinger（日文）**：官方配布下载解到
    `singers/ritsu-ds/`。授权：**商用可、署名不要**（官方规约
    「商用利用可です。クレジット表記不要」），无 AI 标注要求；
    DiffSinger 本身是 AI，平台投稿口径另算。休止音符用 `br`
    （SP/R 都不认，脚本已处理）。
  - **波音リツ UTAU 连续音 Ver1.5.1（日文，非AI快档）**：解到
    `singers/ritsu-utau/`，授权同上商用可免署名。库里没有 `R`
    的 oto，脚本用真休止音符。点名「波音リツ」走 DiffSinger 版，
    「波音リツUTAU」走 UTAU 版。
  - **重音テト UTAU（日文，非AI快档）**：官方站
    `kasaneteto.jp` 下载解到 `singers/teto/`。授权：个人投稿/
    广告收益/同人贩售/付费配信不算商用、免许可免署名，企业主导
    商用需另行许可（Crypton 窗口）；音源不可再分发。
  - **つくよみちゃん UTAU（日文，非AI快档）**：官方配布解到
    `singers/tsukuyomi/`。授权：个人/法人营利非营利大抵可用，
    主唱须署名「つくよみちゃんUTAU音源」（脚本完成文案自动带）。
  - 以上四款只有日文 phonemizer：点名唱中/英歌词时脚本自动近音
    映射到日语演唱，不换音源不失败。UTAU 三款拼接合成约 5 秒
    出歌（非 AI 生成），DiffSinger 约 40 秒。
  - **笔音クミ Hitsune Kumi（候选，少女音，DiffSinger 多语含普通话）**：
    官方站 `cubialpha.wixsite.com/kumivoice` 配布解到
    `singers/kumi/`（`Hitsune_Kumi/` 与同级 `0_CORE/` 保持相对
    结构，dsconfig 以 `../0_CORE` 引共享模型）。授权：**商用免
    许可、未要求署名、未要求标 AI**（官方规约原文；本身是
    DiffSinger AI，平台口径另算）；再配布须署名 Cubialpha+附
    官网链接。中文词典上游缺 an/en 独立条目，本地副本
    `Hitsune_Kumi/dsdur/dsdict-zh.yaml` 补
    `an:[zh/a, zh/N]`、`en:[zh/e, zh/N]` 后中/日/英可唱。
  - **CHiAKi稚嫩（候选）**：同 CHiAKi 声库，渲染加
    `--curve genc=-40` 调稚嫩少女向（原版偏御姐）；授权同
    CHiAKi（可商用须标 credit），点名「CHiAKi稚嫩」切换。
  - **Awata Weak v3（候选，少女音，DiffSinger 中/日/英）**：官方
    GitHub `hhskt/Awata_Weak` 配布解到 `singers/awata-weak/`。
    授权：**商用可、无需许可、正常使用不要求署名、不要求标
    AI**（包内 readme 原文；转其他引擎须 credit HHS_kt，禁止
    冒充作者与过度粗口/不尊重角色的作品）。注意训练数据含
    公开数据集，这是作者的授权口径。**中文要先修词典**：上游
    `dsdur/dspitch` 的 `dsdict.yaml`/`dsdict-zh.yaml` 中文条目
    是整音节（`yue -> zh/yue`），主/dur/pitch 模型音素集却只有
    拆分声母+韵母（`zh/y`、`zh/ve`），不修中文直接报
    Unrecognized phoneme。解压后跑
    `python3 tools/awata_zh_dict_fix.py engines/singing-prototype/singers/awata-weak`
    把 601 条拼音条目改拆分（自动备份 `.orig`），中/日/英
    即可唱（2026-12-27 实测中文渲染通）。脚本还给 -n 韵尾
    （an/ian/uan/van/en/in/un/vn）追加显式 `zh/n` 段：模型
    内部鼻化弱、短音符尾巴又被下字声母吃掉，不加时「晚风」
    听着像「wa 风」，加了 dur 模型给 80–150ms 鼻音段。尾 n
    还要按上下文收短（渲染层自动，`local_sing._apply_nasal_cap`）：
    句尾/长音符 dur 会把 n 拉到 500ms+ 哼鼻音、温→暖这类
    n 韵尾接 n 声母连哼、晚安/安温连读也重；用 ustx
    phoneme_overrides offset 把尾 n 按上下文收短（句尾 70ms、
    下字鼻音声母 25ms、下字元音起头 35ms 防尾 n 串成下字声母
    如「晚安」听成「晚 nan」、下字滑音起头 60ms），下字阻塞音
    声母的短音符（晚风）不动；安类元音起头 an+n 拆 zh/a+zh/n、
    温类声母+un+n 拆 zh/u+zh/en（w 拉长、en 收短）、暖类
    声母+uan+n 拆 zh/u+zh/an（主元音 en/an 给足音符四到五成、
    offset 迭代校准时长）防 un/uan 元音滑音弱听成「们/满」。
    下字元音起头（晚安）尾 n 收短仍串成下字声母听成
    「晚 nan」，改尾 n 换 cl 喉塞间隔段 45ms 切开两字。
    后鼻音同理：词典给 ang/eng/ing/ong 追加显式 en/ng 段、
    uang/iang/iong 拆 ua+ang / ia+ang / i+ong（不拆时「窗」
    滑音+ng 双弱听成 chua），尾 en/ng 按上下文收短
    （句尾 90ms、下字鼻音声母 40ms、滑音 70ms、元音起头
    换 cl），ang/ong 段时长迭代校准。
  - **Hoshino Hanami ~AI❤dol~ v1.0（少女音，DiffSinger
    中/日/英）**：作者 Lotte V 官方站配布解到 `singers/hanami/`。
    授权：**商用可、无需事前许可、不要求标 AI，必须署名原
    作者**（脚本完成文案自动带 `Vocal: Hoshino Hanami
    (DiffSinger) / Lotte V`）；不得修改/再分发原始音频，移植
    须许可。中文数据较少（约 6 分钟），日文约 40 分钟。
- **GeneralUser GS（默认 GM 音色库，2026-12-27 换默认）**：
  作者 S. Christian Collins，官网
  https://www.schristiancollins.com/generaluser ，下
  `GeneralUser-GS.sf2`（v2.0.3 约 32 MB）放引擎
  `soundfonts/generaluser-gs/`。授权 GeneralUser GS License
  v2.0：做音乐私用/商用无限制，可用于软件项目、可改库；
  **注意作者明说部分采样来自网上免费音色库、不能 100% 确定
  全部来源**（确认无商业采样包来源），打包进商用软件需自行
  权衡。纯 GM 编曲/其他风格/唱歌抽轨与现编伴奏默认用它，
  缺失/损坏自动回退 FluidR3 不中断，存档 meta 记实际
  `soundfont` 名。采样不入仓。
- **Fluid R3 GM SoundFont（回退音色库）**：Debian/Ubuntu
  `apt install fluidsynth fluid-soundfont-gm` 后把
  `/usr/share/sounds/sf2/FluidR3_GM.sf2` 复制到引擎
  `soundfonts/`（或直接用系统路径/`ARRANGE_SOUNDFONT` 指过去）。
  授权 **MIT**（Frank Wen），可自由使用/复制/分发含商用渲染音频，
  副本保留版权声明。`mido`（写 MIDI）：
  `pip install --target engines/music-arrange/vendor mido`。
- **Osaka-Sunset 古筝采样（中国风/古风主奏池之一，可选）**：
  来源页 https://www.osaka-sunset.de/html/guzheng.html ，
  下载包 `guzheng_by_Osaka-Sunset.zip`（约 25 MB，内含 Kontakt
  monolith `.nki`），解到引擎
  `soundfonts/guzheng-osaka-sunset/`（或 `GUZHENG_NKI` 指过去）。
  作者自录 21 弦逐弦采样、4 力度层。授权：可用于私人或商业
  目的，**不得出售乐器或采样本身、不得打包进音色库出售**，
  所以采样不入仓、只写获取方式。GM 音色表没有古筝，MIDI 里
  主旋律仍写 program 107（日本筝编号）保证传 MidiShow 等站
  兼容，只有本地渲染的音频换真古筝采样（`core/guzheng.py`：
  .nki 实测 84 个 WAV = 20 根发音弦 x 4 力度层 + 4 个刮奏采样；
  1-3 层常规力度，第 4 层官方 vel 121-127 带弯音揉弦，本地另在
  长音/乐句尾音启用；乐句头叠真刮奏采样，谱里合成刮奏音型
  识别后换真采样；非五声音阶最近弦移调、摇指同音止音）；采样或
  numpy/scipy 缺失自动回退 GM 日本筝渲染不中断，存档
  meta.json 的 `lead_render` 记实际档位
  （guzheng-sample/gm/gm-koto-fallback）。
  **选库定版（2026-12-27）**：真古筝直接搭默认音源，其余
  GM 轨走默认候选序（GeneralUser 优先、FluidR3 回退），
  不搞特殊。早先弯音/刮奏没接上时古筝搭 GeneralUser 有点
  违和、曾特殊优先 FluidR3；弯音揉弦与真刮奏接上后搭
  GeneralUser 饱满不违和（江南烟雨/文艺复兴的皓神两首
  对比试听定版），统一默认。`ARRANGE_SOUNDFONT` 显式指定
  永远优先，不被此规则覆盖。
- **额外真采样乐器（2026-12-27 逐样核查接入，`core/extra_samples.py`）**：
  像古筝一样单独映射：显式主音色走对应真采样，伴奏轨按 program
  自动（弦乐和弦轨→弦乐组、竖琴琶音轨→竖琴、钢琴轨→Salamander、
  贝斯轨→电贝斯、鼓轨→原声鼓组，电子/8bit 除外），其余轨默认
  GM 音源，MIDI 本体仍写 GM program，采样缺失逐轨回退 GM 不中断，
  meta `lead_render` 记实际档位。采样只存引擎 `soundfonts/<目录>/`
  不入仓，复刻者按下面来源自行下载；目录名带后缀也能认
  （`EXTRA_SAMPLE_<KEY>_DIR` 可指定）。力度层/演奏法按包里有的用：
  round-robin 轮换、短音走 short/staccato 奏法、长音颤音揉弦、
  三味线按力度选 ff/f/sukui/pizz/p 奏法、合唱按 vel 选 p/mf/f 层、
  钢琴 16 力度层+延音踏板。已接入（来源/授权）：
  二胡 sfzinstruments/aliexpress-erhu CC0（长/短/sul tasto，
  SFZ 标注比实际发声低八度已修正）；竹笛 Freesound Hypnotriod
  「Flute Dizi C」CC0 逐音（预览 MP3，音域 MIDI 67–91）；
  钢琴 Salamander Grand（Alexander Holm，FreePats SF2 版，
  **CC BY 3.0** 发布须署名，16 力度层，SF2 简化版无踏板共鸣噪声）；
  弦乐/竖琴 VSCO 2 CE CC0（独奏小提琴/大提琴组/小提琴组/竖琴，
  SusVib 长音 2–3 力度层，短音 Spic）；木吉他 FreePats Spanish
  Classical CC0（尼龙弦，单力度层）；电吉他 Karoryfer Emilyguitar
  CC0（2022-11-04 后版，4 力度层×3RR，直录）；电贝斯 Karoryfer
  Growlybass CC0（4 力度层×4RR+release）；鼓组 MuldjordKit
  FreePats 版 **CC BY 4.0**（credits 写 Drum samples provided by
  DrumGizmo.org，键位非 GM 已映射）；三味线 yukinisuzume 原始采样
  （乐曲使用自由可商用，采样包本身不可再分发，5 奏法×23 自然音，
  attack 静音头渲染层自动裁）；太鼓 SCC 版 CC BY-SA 要署名已停用
  （2026-12-27 定，无合格真太鼓 CC0 包，回退 GM program 116，
  以后有无需署名的放 soundfonts/taiko-cc0/ 自动接上）；合唱 epic-choir
  **CC BY 4.0**（署名 VocalSet+thepok，SATB ah 元音 p/mf/f）；
  民族打击 VCSL CC0（锣/木鱼/镲按音高段映射，世界打击近似）；
  Pianobook 包（2026-12-27 注册下载接入，社区授权免版税商用免署名、
  禁再分发采样，只存本地不入仓）：琵琶 Pipa by Eamon（Kontakt 包
  自有 WAV，弹拨 pluck+轮指 tremolo 三力度层，长音走轮指）、
  尺八 MDM Shakuhachi SFZ（A3–D5 逐半音，Eamon 版 Kontakt 包备选）、
  太鼓 LOW Explosive Taiko（Kontakt 包自有 WAV，Odaiko/Okedo/Shime
  按音高段分鼓、Vel1–5 力度层、长音 Buzz 滚奏）、竹笛 MDM Dizi
  SFZ（E4 起逐半音，HZ Dizi G legato 包备选，优先于旧 Freesound）。
  **没有合格免费逐音包、继续 GM 的**：篠笛、唢呐、扬琴、古琴
  （只有开放弦一遍原料不够格；Pianobook 也无包）。
  主音色名照样可点（篠笛/唢呐/古琴/扬琴），本地没采样
  就回退 GM 对应 program，不冒充真采样。钢琴 Yamaha S6 Pianobook
  包 5.6GB 未下载不接，仍 Salamander。
  **逐样下载与放置**（解压到引擎 `soundfonts/<目录>/`，目录名
  带后缀也能认，`EXTRA_SAMPLE_<KEY>_DIR` 可改指；采样不入仓）：
  | 乐器 | 目录 | 来源下载 | 授权/署名 |
  |---|---|---|---|
  | 古筝 | `guzheng-osaka-sunset/` | osaka-sunset.de/html/guzheng.html 的 `guzheng_by_Osaka-Sunset.zip` | 私人/商业可用，不得出售采样本身 |
  | 二胡 | `erhu-aliexpress/` | github.com/sfzinstruments/aliexpress-erhu Release | CC0 |
  | 竹笛 | `dizi-freesound/` | freesound.org/people/Hypnotriod/packs/21613 逐音（原 WAV 需登录，hq 预览 MP3 可用） | CC0 |
  | 钢琴 | `salamander-grand/` | freepats.zenvoid.org/Piano/acoustic-grand-piano.html 的 SalamanderGrandPiano-SF2 包 | CC BY 3.0，署名 Alexander Holm |
  | 小提琴/大提琴/弦乐组/竖琴 | `vsco2-strings/` | github.com/sgossner/VSCO-2-CE（SFZ 分支，弦乐子集即可） | CC0 |
  | 木吉他 | `guitar-acoustic-spanish-classical-freepats/` | github.com/freepats/spanish-classical-guitar Release | CC0 |
  | 电吉他 | `guitar-electric-emilyguitar-karoryfer/` | github.com/sfzinstruments/karoryfer.emilyguitar Release（2022-11-04 后版） | CC0 |
  | 电贝斯 | `bass-electric-growlybass-karoryfer/` | github.com/sfzinstruments（Karoryfer Growlybass，2022-11-04 后版） | CC0 |
  | 鼓组 | `drums-acoustic-muldjordkit-freepats/` | FreePats MuldjordKit 版（freepats.zenvoid.org） | CC BY 4.0，credits 写 Drum samples provided by DrumGizmo.org |
  | 三味线 | `shamisen-yukinisuzume/` | yukinisuzume.seesaa.net/article/36973394.html 原始采样 rar | 乐曲自由可商用，采样包不可再分发 |
  | 合唱 | `choir-epic-choir/` | github.com/thepok/epic-choir Release | CC BY 4.0，署名 VocalSet + epic-choir by thepok |
  | 民族打击 | `folkperc-vcsl/` | github.com/sgossner/VCSL（锣/木鱼/镲子集） | CC0 |
  | 琵琶 | `pianobook-pipa/` | pianobook.co.uk/packs/pipa（免费注册下载） | Pianobook 社区授权：成品免版税商用免署名，禁再分发采样 |
  | 尺八 | `pianobook-shakuhachi/`（mdm/ 主用、eamon/ 备选） | Pianobook 搜 MDM Shakuhachi / Shakuhachi Eamon | 同上 |
  | 太鼓 | `pianobook-taiko/`（旧备选 `taiko-cc0/`，SCC CC BY-SA 版不用） | Pianobook 搜 LOW Explosive Taiko | 同上 |
  | 竹笛（Pianobook 优先） | `pianobook-dizi/`（mdm/ 主用、hz/ 备选），旧 `dizi-freesound/` 备选保留 | Pianobook 搜 MDM Dizi / HZ Dizi G | 同上；旧包 CC0 |
  缺任一样不影响其他乐器：该轨回退 GM program，其余照常真采样。
  **音色回退链（2026-12-27 定）**：Pianobook 包若取代上面某样，
  放引擎 `soundfonts/pianobook-<key>/`（钢琴 `pianobook-piano/`），
  代码映射优先 Pianobook 目录、缺失回退旧采样目录、再缺回退 GM。
  上表旧来源保留作备选不删：没 Pianobook 账号也能照旧来源抄，
  效果以旧包为准；有账号下到更好的 Pianobook 包放优先目录即自动
  取代，不用改代码。Pianobook 采样同样只存本地不入仓，授权按各包
  页面与 Pianobook 社区授权（成品可用、采样不可再分发）。
- **pilk（QQ 语音条 silk 编码）**：在仓库根执行
  `pip install --target vendor pilk`。`voice_silk.py` 启动自检：
  pilk/ffmpeg 缺失时输出 JSON 如实报错并指明装法，
  **不归因于「群里没开主动发言」**——语音条发不出先查本地依赖。
- **跨语种字表** `data/phoneme/char_pinyin.json`：格式
  `{"字": "无声调拼音", ...}`（参考实现 44440 字）。可用拼音库
  （如 pypinyin）批量生成，或由 Unihan `kMandarin` 转换；多音字
  靠 `phoneme_map.py` 内置 100 词常用多音词词典长词优先纠正，
  词典外取字表首读。字表缺失时 zh→ja 映射退化（覆盖率看
  `phoneme_map.py` 输出的 coverage），先补字表再用跨语种功能。

## 行为口径（已实装，改前先读）

### /唱歌

- 本地档**对所有人开放**，默认绮萱 **纯干声**（不用伴奏）；
  可切 Awata Weak/笔音クミ/CHiAKi稚嫩/CHiAKi/Hoshino Hanami/波音リツ/重音テト/つくよみちゃん/三色零歌/三色彩歌
  （`/唱歌 CHiAKi 主题` 等，候选列表与商用/署名标注见上「候选声源」）；6 套旋律风格（中国风小调/欢快儿歌/
  抒情慢歌/摇滚快歌/古风/流行副歌）按主题情绪自动选或指定，
  同风格内弧线/节奏/拖腔由种子组合，不套同一条旋律。
- 每人冷却 3 分钟（生成设置可配）、全局单渲、等待队列满 3 首
  婉拒；**指定的人不受冷却/队列限制**，internal（机器人主动唱）
  不受拦且插队首。长歌词不截断照唱；随意发挥约 20–40 秒完整一段。
- 队列恢复（2026-12-27）：running 带 worker pid/心跳/阶段，
  桥接重启（READY 跑 `sing.py recover`）/入队/worker 启动时
  判定 stale——worker 已死立即重新入队队首重渲，不等 20 分钟
  也不丢歌；心跳停滞超 20 分钟视为挂死同样恢复并杀旧进程。
  已投递（delivered 标记/TG·DC 队列已有成品/QQ 送达记录）只清
  running 不重发；已渲完存档/Suno 已下载成品直接投递不重渲；
  长歌分段 chunk 先渲 tmp 原子替换，恢复时完整段复用、只重渲
  未完成段。恢复封顶 3 次防坏任务无限循环。
- **带伴奏**是显式选项（`/唱歌 带伴奏 主题`）：编曲引擎按同风格/
  同调/同速出伴奏轨混音（1 小节前奏、人声压过伴奏），引擎缺失
  退回合成伴奏不让整首失败；不说带伴奏就是纯干声。
- **Suno 档**（参数带 `suno`）完整编曲，默认只给指定的人
  （生成设置 `sing_suno` 档可改，与本地唱歌 `sing_local` 分开配/记账），
  普通人婉拒并引导本地档；凭证由 Suno 引擎自管、不入仓，
  引擎不在位如实报错。提交结果不明时不重提（防重复扣积分）。
- 无参进二级子菜单 + 10 分钟追问（追问状态由调度层按群+发送者
  存）；追问只回风格/音色/音源/「带伴奏」没给主题也直接随意
  发挥受理，不重发子菜单；真无参才进子菜单。直接 @ 喊唱歌
  随意发挥不追问（调度层口径）。
- 工程存档 `data/sing_archive/<job>/`（score.json/song.ustx/
  song.mid/song.mp3/meta.json）；`/唱歌 工程|MIDI|音频 [歌名]` 按需发（不带歌名最近一首，带歌名按名模糊取，撞名弹序号+时间+形态列表回序号选、状态按人存10分钟；`/唱歌 存档 列表` 看自己的；存档按点唱人账号归属各拿各的，列表/按名取/最近一首/PV 只看自己的，主人/指定的人可看全部），
  发送文件名按实情命名（如 `锐喵MIDI_歌名.mid`），不挂 VOCALOID。
  跨语种映射工程 `/唱歌 工程 日语|中文` 本地生成近音版再发。
- 唱歌 PV / 音乐视频：`/唱歌 PV [歌名] [组合|律动|歌词MV|节拍|立绘|口型|舞台|经典PV] [PV字幕|卡拉OK|普通字幕|无字幕] [横屏|竖屏] [角色 名/背景]`（形态不写默认组合=律动+歌词纯视觉，不叠角色背景，显式写角色/背景才按需叠，立绘/口型/舞台版保留角色；律动=环形/柱状频谱+波形+粒子+光效随节拍，歌词MV=逐句逐字高亮，节拍=图片按鼓点切换缩放，立绘=立绘随节拍轻晃+表情差分切换，口型=立绘大画面嘴部开合对歌词逐字时间轴（假名/拉丁按 aiueo 元音变嘴形、汉字按字变宽、无歌词退音量包络）、差分姿势按句轮换+轻晃/点头/弹跳/反向倾动作轮换、已知差分嘴位+倾角标定（嘴随脸朝向旋转、嘴宽按脸宽比例、开合收敛、原嘴残影扩散抹净）用户给图肤色连通域检测嘴位可手动框覆盖（mouth 参数可带倾角），舞台=Halfne Miku Studio 形态锐喵版真小组件（立绘按解剖多边形切成头/马尾/双臂/躯干/裙/双腿独立透明件，隐藏部扩边扩散补绘，关节层级大摆幅舞蹈臂±30°/马尾±24°/裙±14°/腿±11°+弹簧滞后过冲，不垫淡底；`music_video.py components <立绘> <目录>` 可导出组件 PNG）+aiueo 五元音嘴形差分+眨眼（已知差分逐张标定臂形/关节、用户给图走通用多边形，素材全是锐喵母版差分拆件不用 SWF 原素材；口型版整图形态保留，两形态分开），经典PV=关键图镜头版。本地 `music_video.py` ffmpeg+频谱/鼓点分析渲染，画面跟着音乐走不走 AI 生视频；编曲/任意音频成品可 `music_video.py render <audio> <out.mp4> [form] [portrait|landscape] [标题]` 直套）（默认竖屏9:16，横屏16:9，素材复用只重合成，投稿文案竖屏抖音优先/横屏B站优先；三视图抠图素材停用，只用透明差分/定妆；构图关键图大画面为主，角色半身/特写/剪影/不出现按段落选，不贴整身小图；关键图带角色主体不叠贴锐喵，纯场景才融入，生图提示词纯场景无角色或锐喵本人融入二选一）
  给存档做 PV（不带歌名做最近一首），点唱带 PV 唱完音频先发、
  PV 补发。歌词时间轴读 score.json（带伴奏含 4 拍前奏偏移），
  重复行自动认副歌、高潮镜头加重；无 Galgame 对话框。素材：
  存档 `pv_assets/key*` 生图关键图优先复用（换字幕只重合成），
  没有用现成背景降级并明说；纯本地无生图 provider 走降级版。
  角色默认锐喵立绘差分，`角色 名` 查存档生图参考/图库立绘/
  头像库存（徽章降级），无库存明说降级回锐喵。文件名
  《歌名》（PV）.mp4。PV 完成后附投稿文案（抖音/B站标题/简介/
  标签，含实际音源署名（默认绮萱，须署名+标AI合成），可复制单独成行，
  存档 pv_post.txt）。
  四类模式下 PV 差异：智能体可生图补 3-6 张关键图存 pv_assets
  复用、按歌词现编分镜意象；半智能体（官方 API/cookie）靠催眠
  出分镜/生图提示词，本地合成，生图 provider 没配则降级；
  纯本地全自洽可用——现成素材池按意象关键词匹配背景/程序化
  色板、角色默认锐喵差分或图库换角色、字幕三档、模板投稿
  文案，缺图降级明说，不冒充生图素材。

### 带文件唱歌（2026-12-26 翻车总结落规则）

- 支持格式额外列表子页：主菜单只留一行入口，`/唱歌 格式`
  回完整列表（跟随显示模式出图片/文字版，可输出的排前面、
  只读排后面，分区标题只写可输出/只读不强调优先；扩展名
  与解析器实际支持一一对应，含旧 VOCALOID2 .vsq），识别和索要共用同一份——列表明说这是支持识别、
  也会按需求向群友索要的格式（需要文件时从列表指定一种，
  如只要 vsqx 带歌词或 mainline 带伴奏），不另设索要格式表。
  列表含（MIDI、vsq/vsqx/vpr/vprx、ust/ustx、Synthesizer V
  svp/s5p、CeVIO ccs/ccst、DiffSinger ds、MusicXML/NEUTRINO
  musicxml/mxl/xml、ACE acep 试读、mp3 先认歌名找工程/MIDI、
  找不到再粗扒）；VoiSona
  tssln/DeepVocal dv 二进制直读不了，列表里明说导出
  MIDI/MusicXML。每项标 [可输出]/[只读]：可输出 MIDI、
  .ustx、音频；VSQX/CeVIO/Synthesizer V/DiffSinger/
  MusicXML/ACE 只读，索要工程给 MIDI/.ustx/音频替代，
  不承诺返原格式。
- `/唱歌`、`/编曲` 无参追问页跟随显示模式菜单设置：图片模式
  出图片版（分区排版、四语；无复制需求，底部不加文字子命令
  提示），文字模式出文字版，渲染失败退文字。音乐菜单唱歌/编曲
  行只留简洁版，细则在各自无参页。其他成页无参介绍/追问页
  （音效/环境音/互动剧情/动态漫/巡检等）同口径跟随显示模式，
  短追问与含链接/绑定码等复制内容的页保留文字。
  开头先说直接 @ 把想唱的说清楚效果最好、指令是快捷方式回得快
  走本地模板（唱的音源一样）；顺序怎么点→风格·音源·伴奏→
  翻唱→唱完之后，翻唱正常陈述回歌名找谱/有文件也可以发，
  不放最前、不防御式强调。
- 带工程/MIDI 文件喊唱歌：**直接读
  文件唱、不回通用追问**；带 mp3 喊唱歌先认歌名找工程/MIDI
  照谱唱（见下 mp3 优先级），不回通用追问（先发文件再喊也行；明显要唱不用 @ 也接，
  调度层 task 触发）。文件先下载存档再处理，别只剩裸「唱歌」二字。
- 工程文件优先于 MIDI（VOCALOID/UTAU/Synthesizer V/CeVIO 等
  带词工程逐音符带词最好）；MIDI 列轨道挑主旋律轨（非鼓/单音性/音域/歌词 meta，mainline 只是 MIDI 内部挑轨信号），回复说明
  挑了哪轨；**文件名/轨道名带 `mainline` 的优先认作主旋律**
  （整份 mainline 文件没 vsqx 也行，歌名不带 mainline 后缀）；
  工程认人声轨音符+歌词（拼音按同音字发音）。分轨工程按时间重叠率判：补音轨（重叠<0.5、主轨休止处填音）合并只并没被覆盖的音符，同旋律多轨副本/和声轨（重叠>=0.5、只是声源不同）不合并，合并了在轨名交代补音轨。
- **音符/歌词对齐明说**：字少于音符用「啦」/拖腔补，字多于音符
  只唱对齐部分不硬塞，等待提示写清对齐方式。
- **伴奏默认不带（2026-12-27 定版）**：整活、翻唱找谱、
  发工程/MIDI 文件唱、PV 点唱默认都纯干声；明确说带伴奏
  （`/唱歌 带伴奏 歌名/主题`、追问回复「带伴奏 古风 江南」）
  或明确发了伴奏文件，才带伴奏。
- **伴奏来源自洽优先级**：群友给了伴奏音频文件先用文件
  （明确给的照用不判定）；多轨 MIDI 先做**伴奏质量判定**
  （`accompaniment_quality`，全本地计算纯本地同样能判）：伴奏
  轨/通道数、贝斯根音是否跟和声动（单一音占比）、伴奏密度
  与音域、持续音机械轮换、主旋律复制/叠加轨，多项毛病叠加
  （strikes>=3）判不合格。合格才抽掉主旋律轨、其余轨（含鼓）
  渲染复用原伴奏（同调同速对齐，不用找伴奏 mp3——不一定
  找得到）；不合格不硬用，改现编同调伴奏并一句话说明
  （如「原 MIDI 伴奏质量不行（贝斯几乎只弹一个音…），伴奏
  改现编」）。用户明确说「就要原伴奏/原伴奏别换」则尊重
  复用并明说质量问题。单轨 mainline/工程没伴奏轨现编。
  TYPE 0 一轨多通道先按通道拆轨再挑主旋律/判定/抽轨。
  任一档失败自动降下一档，等待提示按实际形态：默认干声不提伴奏，带伴奏才提来源
  （复用原 MIDI 抽轨/现编/给的文件）。
- **混音按实际情况优化**（伴奏覆盖人声教训）：先量人声/伴奏门控
  响度，人声保持自然响度只微调（增益封顶 +3dB，不硬拉防失真），
  伴奏基准只压到人声下方约 2dB 保留存在感，人声段 sidechain
  ducking 温和自动小压、间奏/前奏伴奏自动恢复；不许固定音量硬叠
  （外部伴奏 mp3 常比人声响 10dB 以上），也不许把伴奏压没。
- **mp3 优先级降低（2026-12-27）**：发 mp3 不直接粗扒，先认
  歌名（话里《歌名》/「这首是X」> ID3 标签 > 文件名，通用名/
  下载哈希名认不出不硬猜）走翻唱找谱（工程 > MIDI）照谱唱，
  更准；认不出歌名、或没找到带歌词的谱，才降级 mp3 粗扒
  （只扒音高走向，节奏/装饰音靠补，本地音源做不到跟原唱
  一模一样，等待提示交代是照谱还是粗扒、不冒充原曲）。
  对方明说「直接扒/别找谱」才跳过找谱照音频扒。伴奏 mp3
  认出歌名找谱唱时拿它当伴奏文件对齐混音。
- 怼唱歌吐槽带现状交代（本地实现/条件有限/没扒谱明说），
  类比 VOCALOID 调教，不吹不装，该重唱重唱。同一标志词（VOCALOID/调教/失败率）连着几轮不重复，怼句轮换别像复制粘贴。
  唱好之后怼/炫耀也一样：结合当次这首歌、找谱过程、对方
  刚说的话现编，文案池模板只作参考兜底，不要套同一句。
- 编曲点名已有曲子先找 MIDI（本地缓存→渠道）照谱渲染，显式带风格才换风格（换配器不换音符）、没说风格照原曲；找不到才 AI 扒谱，不拿模板顶替。
- 自测：`python3 core/sing.py selftest`（对齐交代/默认伴奏/粗扒
  局限文案断言）。

### 点唱已有歌 / 梗歌（旋律还原）

- 点唱已有歌曲：先找 **MIDI/UST/简谱扒原旋律**，用
  `sing.py ai --lyrics <词> --notes '[["字","E4","1/4"],...]'`
  传原旋律唱**标志性段落**（副歌一小段），不现编小调顶替、
  不拒绝原歌词。梗歌（如「鸡你太美」这类）同理：必须 `--notes`
  传原旋律唱标志段落，不许套风格模板旋律只换歌词。
- 找不到谱：凭记忆还原并**在等待提示里明说**；没真传 notes
  不许写「凭记忆还原」；实在还原不了，明说这是模板旋律整活版，
  不冒充原曲。找谱与措辞在调度/AI 层，脚本只认 notes 是否真传。
- 翻唱查询优先级（2026-12-27）：工程文件 > MIDI，工程逐音符
  歌词+延音转音唱得更准。先查本地工程缓存并判断有没歌词：
  有歌词（或用户给了歌词配词）照工程唱；本地工程没歌词就另找
  带词工程（工程渠道见下），还找不到就用 MIDI 里的原歌词配
  工程音符唱；翻唱不唱无词版，没歌词请对方发原歌词配词。
  群友发的工程/MIDI 唱完都登记索引（明确用完删除的不登记），
  同名工程与 MIDI 并存不互覆盖。本地只有 MIDI 缓存也不跳过
  工程渠道：先轮询工程渠道，找不到带词工程再用本地 MIDI，
  回退一句话带过（「没找到带词工程，用本地 MIDI 配原歌词唱」），
  不念查找顺序/渠道名单；等待提示简洁一句。
- 谱面缓存管理（2026-12-27）：找到的工程/MIDI 不完美不想复用，
  `/唱歌 缓存 换一份 歌名` 删旧份并标记同一份 hash 不再回来、
  重新轮询渠道找新份；`/唱歌 缓存 删除|不用|恢复|列表 [歌名]`
  （可加 `工程`/`MIDI` 只动一类）。不用=文件留着但查找跳过、
  渠道再下到同一份拒存，恢复后可再命中；删除清负缓存。
  翻唱时说「换一份」同理，「不用缓存」只绕开这次不删。
  纯本地适配：全是本地索引操作，渠道关着也能删/标记，换一份
  没渠道可找就明说请发新文件登记，不假装换了。群里删/换只
  主人能动（共享缓存防乱删），列表谁都能看；本地自己跑放行。
- 工程渠道已接（2026-12-27）：VSQX.TOP / Vocaloader /
  BowlRoll / UTAU.forum 按需单首查询轮询（限频 20 秒、不批量爬、歌名
  匹配才进详情下载、zip 解包无参/base/untuned 优先避套参），
  只读音符歌词自己渲染、署名来源、不上仓不投稿变现；查到
  存本地缓存下次秒回，查不到负缓存 7 天明说试过哪些渠道；
  歌名按中文/日文/英文写法轮查、锚文本与 URL 都认歌名，
  找到无词工程不停、继续找带词的（带词优先），查询失败/
  限频不写负缓存（站点恢复后能再查）。
  渠道可经 `data/midi_channels.json` 的 `project_channels`
  关或改 search_url/限频。真查状态（2026-12-27 千本樱）：
  Vocaloader 已探通（搜索→详情 form 下载 filetype 认格式，
  千本桜 VSQ 带词工程已下到缓存；旧 .vsq 已补解析 DM 段
  音符+罗马字歌词转假名）；UTAU.forum 搜索端点修正为
  /search/search（结果多为帖子、外链下载不一定直达）；
  VSQX.TOP 当前 514 Frequency Capped/断连，站点限频恢复
  后自动再查（失败不写负缓存）；BowlRoll 已探通轻量接入
  （搜索 JSON API + 详情页 cookie/csrf_token + POST
  download-check 换一次性下载 URL，不跑浏览器；要下载键/
  要登录的跳过不猜不绕，MMD 素材候选降权、zip 无工程继续
  下一候选；千本桜 zip 内 .svp 工程已真查下到）。DeviantArt
  工程库是外链 Drive，未接，不冒充已通。
- MIDI 渠道已接（2026-12-26）：`/唱歌 翻唱 歌名`（或照原曲唱/
  歌手-歌名）在工程渠道没找到带词工程后查本地 `data/midi_cache/` 索引
  （歌名/歌手/来源/版权档/主旋律轨/歌词对齐状态）；本地也没有
  再多渠道按需
  单首查询轮询（BitMidi/FreeMidi/MIDIWorld/VGMusic 流行·游戏档，
  Mutopia 公有领域/CC 档），同渠道限频 20 秒、不批量爬、结果
  链接须与歌名匹配才下载、校验 MThd 后存本地缓存下次秒回；
  查不到负缓存 7 天并明说试过哪些渠道，请群友发
  mainline/工程/mp3，不拿模板旋律冒充。版权档：公有领域/CC
  可投稿，流行渠道无逐文件许可只个人群内翻唱学习、不上仓
  不投稿变现，群友自发文件唱完登记索引（明确用完删除的不登记）。
  缓存与索引只存本地不上仓（.gitignore 挡），渠道可经
  `data/midi_channels.json` 关或改 search_url/限频。
- 花积分的 MIDI 站（如 MidiShow，下载扣积分、上传赚积分）
  不无条件用，积分有限会用完：默认只走免费渠道（本地缓存/
  工程渠道/MIDI 免费渠道），找不到就明说请发工程/mainline/mp3；
  花积分找谱只限：指定的人有需求（复用生成设置里指定的人
  机制、不单独维护名单）、主人指定的整活对象点唱（唱好顺便
  看情况怼/炫耀）、以及主人明确批准的情况；普通群友
  点唱不花积分。此类站正式接入未实装，目前靠主人授权手动
  下载登记缓存，口径先定在这里。
- 音轨判定加强：每轨打分带理由（mainline/歌词/旋律名强信号，
  单音性/人声音区/覆盖时长加分，贝斯音色·低音区·和弦叠音·
  同音重复扣分）；前两名接近且无决定性信号时列轨道候选问
  「第N轨」，回数字照那轨唱，不硬猜。
- 凭记忆还原是智能体能力；用户发 mp3 先认歌名找工程/MIDI
  照谱唱，找不到再粗扒音高（见带文件唱歌节），交代局限。

### 追加版本复用上一首

- 上一首干声、追加「带伴奏版」且没给新主题：复用存档人声轨
  直接叠伴奏，不重编词曲、不重渲人声、不重发歌词。
- 上一首带伴奏、追加「纯干声版」：直接发存档人声轨。
- 连发追加条件合并：唱X紧跟「要带伴奏/换风格/换音源」等
  只追加条件没给新主题，合并成一首不发两首。歌词/等待提示
  没发出来就是还没完成，直接并入同一首；已发等待提示但未
  开始渲染同样并入并更新提示形态；已开始渲染的记 amendment，
  投递前按新条件重渲只发一首。
- 同配置重唱（两次都带/都不带伴奏）或带新主题：全新生成。
- 上一首是 Suno 版/没唱过/存档被清（无存档人声）：明说
  「没有可复用的存档人声，这首全新生成」，不假装同一首。
- 用户说「不复用/重新唱/刚才没还原」等纠正：强制全新生成
  （`_no_reuse` 判定），优先于复用判定，不要只传带伴奏触发复用。
- 提示条数：新歌三条（等待提示带歌词、完成提示带歌名/音源、
  语音条）；复用版两条（等待提示已带歌名/版本说明 + 语音条，
  不再发完成提示）。没开主动发言的被动回复群同样补完成提示，
  与能主动发言群对齐（被动回复名额够用）。
- 等待提示超时说明只加「不确定能主动发言的 QQ 群」，文案
  「要是等太久还没发出来，就是回复窗口过了，再 @ 我一下就行」，
  不写「超过一小时」吓人；能主动发言的群/私聊/TG/DC 不加。

### 人名/术语展示与发音分离

- 人名/昵称/游戏术语在歌词、标题、回复里**展示原样**（多人、
  直接打字不 @ 也认，不翻译、不音译改名），只在演唱发音层
  映射近音：`--pron-map '{"taro":"たろう","小明":"しゃおみん"}'`
  显式映射优先，没给的按语种自动兜底；`--display-lyrics` 传
  展示版歌词（与 `--notes` 同用时 notes 里写发音）。存档保留
  原名版歌词 + render 版。
- 歌词里的人名按触发者给的名字原样进主题，不预置任何真人
  专属歌词模板。主题词先核对是不是成员昵称：像食物/物品的词
  也可能是群友昵称，是人就把歌词核心落在人身上，字面意象只
  点缀（调度/AI 层口径）。
- 主题核心事件在歌词里写明谁对谁做了什么、主客不含糊；游戏
  术语用目标语言官方表记，不直译拼读；没明说的头衔不擅自升格。
- 日语现编断句（2026-12-27 修复）：长句按空格/助词/接续切
  4-10 拍乐句，换气只落文节边界不劈词；假名按拍等时八分，
  句内不插随机休止/拖腔，ん同音延续、ー占两拍、促音占一拍。
- 日语歌词必须**纯假名**（汉字+假名混写会 phoneme_errors）；
  助词按读音唱：は→わ、へ→え、を→お，展示仍写原字，词内は
  （はくしゅ/のはしゃ）与笑声あはは不误改；外来小假名
  てぃ/でぃ 唱不出，渲染层兜底换 てい/でい，展示不动。
- 跨语种映射走**明确本地参数**（纯本地没有「直接跟我说」）：
  `/唱歌 主题 日语音源|中文音源`、`/唱歌 工程 日语|中文`，
  本地解析不走 AI；正常唱歌默认口径不变，映射只特殊需求。
  近音不是原音，口音限制如实说明（见 `phoneme_map.py` 头注）。

### /编曲

- FluidSynth + MIDI 现编纯音乐，9 套风格（中国风/古风/儿歌/
  抒情/摇滚/流行/电子/爵士/8bit，与唱歌同名同义同一套、
  指定方式与菜单文案两边一致，2026-12-27 对齐），可选主音色
  （古筝/二胡/琵琶/竹笛/钢琴/小提琴/大提琴/弦乐/木吉他/电吉他/竖琴/合唱/三味线/太鼓/合成器等，真采样映射见上额外采样条），
  按主题情绪自动选风格，种子=主题+风格哈希可复现，约 30–60 秒。
  中国风/古风不写主音色不限古筝：在古筝/二胡/琵琶/竹笛真采样
  里按主题情绪选（思念离别二胡、江湖侠气琵琶、山水清风竹笛、
  江南烟雨古筝），无情绪词按主题种子轮换；显式指定优先不强换，
  选中采样缺失顺位回退池内其他、全缺回退 GM。唱歌带中国风/古风
  伴奏时伴奏琶音轨同一套选择，唱歌默认无伴奏口径不变。真采样
  其余轨同样走默认音源
  GeneralUser（选库定版见上古筝条）。
- 参考学习（2026-12-27）：唱现有歌找的 MIDI 缓存（`data/midi_cache/`，
  不上仓）只提取聚合风格特征沉淀到 `data/arrange_reference.json`
  （0600，只统计量）：配器组合频次、伴奏/鼓密度、切分比例、速度
  与调式分布、贝斯根音走向间隔、段落密度曲线。生成时借鉴结构
  参数（配器权重/琶音密度/切分和弦/贝斯经过音/进行偏好/段落
  力度），主旋律仍按主题种子现编，不存不复制任何音符序列。
  质量门槛：先过 `sing.accompaniment_quality`（strikes>=3 跳过），
  单轨无伴奏/点缀轨/机械重复/伴奏太稀也跳过，差劲的 MIDI 不进
  模板特征；合格样本<2 或无缓存时走原模板。唱歌现编伴奏
  （`compose_accompaniment`）与编曲共用同一套特征一起变好。唱歌
  现编旋律同样参考不照抄：另提取主旋律聚合特征（音程走向分布/
  节奏型时值分布/乐句长度/音域/重复变奏结构），整活现编时只借
  参数（跳进/同音/音区跨度/换气/切分/乐句重复变奏概率，钳制
  靠拢一半），不复制原旋律音符序列，自测断言生成旋律与缓存
  旋律间隔序列最长公共连续段<8。聚合统计模板上仓
  `data/arrange_reference_template.json`（只统计量无音符序列/
  歌名/链接，缓存 MIDI 本体不上仓），抄作业无缓存也能用；
  本地有合格缓存时重提取覆盖模板。定期重提取并入每周插件数据
  更新：`/更新 参考特征`（`/更新 全部` 含此项）或 `arrange.py
  reference-refresh`，新缓存合格自动进特征、差的跳过，返回
  版本/样本数/跳过原因可查；`reference-export-template` 导出
  上仓模板，`reference-profile` 看特征，`reference-selftest`
  自测。以后翻唱存新 MIDI、每周更新风格，特征越攒越准。
- 选音源（2026-12-27）：`/编曲 音源 GeneralUser 主题`（默认）/
  `/编曲 音源 FluidR3 主题`，大小写/别名宽松（generaluser、
  fluid 也认，裸 generaluser/fluidr3 也认），不写走默认
  GeneralUser；选的库排候选序前面，缺失/损坏回退另一库。
  `/唱歌 带伴奏 音源 FluidR3 主题` 同样认（选了即带伴奏），
  与换歌唱音源靠值区分。存档 meta 记 `soundfont`（实际库）
  与 `soundfont_choice`（选的档）。
- 冷却 3 分钟、独立单渲队列（等待满 3 首婉拒）不堵唱歌，
  指定的人不受限；无参子菜单+追问、只回风格/音色没主题也
  随意发挥；`/编曲 MIDI` 按需发最近一首存档。
- 描述不是主题时 `desc_title.py` 本地规则处理：摘情绪/速度
  修饰词调 BPM/风格倾向（修饰词不进标题），剩余描述凝练成
  标题（明确主题/歌名原样保留、没主题《即兴小曲》）。标题
  不盲截字数：完整短分句整句用、太长只在自然边界凝练，
  拉丁/日文人名原样不截一半；纯歌词（没给主题）从整首歌词
  找反复出现的副歌/钩子句当标题，不拿首句截字凑怪名。

### /说、/语音回

- `/说 <文字>`（`/说话` 别名）原样朗读，限 100 字、每人冷却
  60 秒（owner/指定的人不受限），对所有人开放；无参进追问。
- `/语音回 <问题>` 等同 @ 提问但语音回复，桥接层在发送路径
  拦截转语音条；自然说「用语音回我」也触发（调度层）。
- 朗读按要读文本的实际语言发音（中文读中文），判不出才用
  频道语言兜底；回复语言按对方语言，明确要求某语言优先。
- 投递：QQ 群语音条/私聊语音（走 `QQ_BRIDGE_CMD`，主动发言
  未确认时被动回复原消息降级）；TG/DC 写 `data/sing_queue.jsonl`
  各桥消费。投递不重不丢：状态不确定先核查是否送达，确认
  没送达才重发。

## /音效 与 /环境音（本地轻量，纯合成无素材）

- `/音效 <名字>`：跳跃/金币/升级/失败/激光（8bit）、叮/心跳/
  爆炸/警报/恐怖/滑哨/敲门，可「随机」；无参子菜单+10分钟追问
  直接回名字。纯标准库合成（22050Hz 单声道），有 ffmpeg 转
  mp3、没有发 wav；不依赖唱歌/编曲引擎，纯本地模式拉下来
  就能跑。
- `/环境音 <名字> [秒数]`：雨声/雷雨/海浪/篝火/溪流/森林/
  虫鸣/风声/深夜电台（lofi 和弦垫+黑胶噼啪），默认 30 秒、
  可带 10-60 秒，全部噪声整形/振荡器合成、无音频素材。
  种子=名字+请求者+时间，同名每次略有不同。
- 所有人可用，每人冷却 30 秒（指定的人不受限），独立单渲
  队列等待满 3 个婉拒，不堵唱歌/编曲；60 秒环境音合成约
  3-5 秒 CPU（异步 worker，不堵秒回通道）。
- 四语别名等价：简体 `/音效` `/环境音`、繁体 `/音效` `/環境音`、
  日文 `/効果音` `/環境音`（Discord）、英文 `/sfx` `/ambience`
  （Telegram 原生命令）；参数名四语都认（跳跃/ジャンプ/jump、
  雨声/雨/rain 等），菜单示例原样可触发。

## 菜单口径

- 创作三级菜单 `/音乐` 是唱歌/编曲的唯一菜单页；`/唱歌编曲`
  与之重复已撤子菜单并在菜单隐藏，指令保留：无参直达音乐
  菜单，带参按线索转发唱歌/编曲。
- 本地秒回编词按主题词/情绪/韵脚适配：歌词模板带
  mood/tags/rhyme 元数据，`template_lib.adapt_lyrics` 打分选
  最贴的填 scene/name/thing 槽位、偶数行韵尾同家族；每周
  补库生成的新歌词模板同样带元数据、自动参与适配。
- 四语别名等价：简体 `/唱歌` `/编曲`、繁体 `/唱歌` `/編曲`、
  日文 `/歌う` `/編曲`（Discord）、英文 `/sing` `/arrange`
  （Telegram 原生命令）；别名语言不能冒充对方语言，回复语言
  按对方语言判定。
- 音乐菜单写清：斜杠指令模板填词快（参数明确、本地解析），
  直接 @ 自由发挥更对梗图/上下文（智能体模式）；纯本地模式
  没有 @ 自由发挥，跨语种等特殊需求走明确参数。
- 慢任务先发等待提示（唱歌等待提示带歌词），好了另发；
- 唱歌等待提示按实际阶段适配，不套通用模板：查本地缓存/轮询 MIDI 渠道、查到来源与主旋律轨、读工程人声轨、抽轨伴奏/现编伴奏/伴奏文件对齐/纯干声、排队、渲染混音、PV 补发都按真实形态说；没查到不声称照谱唱，没传音符不声称原旋律还原。
  生成设置限额（谁能用/冷却/每日上限）在子菜单如实写，
  指定的人默认不受限这条不占菜单长度。

## 自检（离线，不真渲长歌）

```bash
python3 -m py_compile core/sing.py core/arrange.py core/local_sing.py \
  core/desc_title.py core/phoneme_map.py core/voice_cmd.py core/voice_silk.py
python3 core/sing.py --help
python3 core/sing.py cmd --ctx '{}' --arg ''        # 无参子菜单文案+prompt_cmd
python3 core/arrange.py cmd --ctx '{}' --arg ''     # 无参子菜单文案+prompt_cmd
python3 core/sfx.py sfx --ctx '{}' --arg ''         # 音效子菜单文案+prompt_cmd
python3 core/sfx.py render --arg 'sfx 跳跃' --out /tmp/sfx-test      # 直渲验证
python3 core/sfx.py render --arg 'ambient 雨声 10' --out /tmp/sfx-test
python3 core/voice_cmd.py say --ctx '{}' --arg ''   # 追问文案
python3 core/phoneme_map.py --lyrics '银行行长去长城' --from zh --to ja
python3 core/voice_silk.py in.mp3 out.silk          # pilk 缺失应 JSON 报错指明装法
```

缺什么如实报什么：引擎/音源/音色库/mido/pilk/TTS/桥接缺失都有
明确报错与装法，不装成功、不归因主动发言。状态/存档路径可用
`QQ_DATA_DIR`、`SING_STATE_PATH`、`ARRANGE_STATE_PATH` 等环境
变量指到临时目录做隔离测试，别污染正式 `data/`。
