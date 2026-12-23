# 本地漫剧流水线（/漫剧）

动态漫/视觉小说路数的本地短剧制作：中间有结构化工程层（分镜 +
图层 + 时间轴），哪镜不对改哪镜重渲，不整条重抽。定位与 AI 视频
抽卡的取舍：动作走程序化模板（见下「动作层」），换来的是成片率、
角色一致性和可再编辑；大动作场面靠 AI 视频补镜头，两者可混剪。

## 用法

- `/漫剧 日常`（墨镜小哥/校园或自拟主题；无参追问主题）：预置
  剧本拆分镜 → 立绘分层摆位 → 表情按台词切 → 镜头推拉 →
  TTS 配音 + 字幕 + 音效/环境音对齐 → ffmpeg 出 mp4（540×960，
  30 秒内），异步渲染好了另发。冷却 60 秒、单渲队列等待满 2 个
  婉拒（指定的人不受限）。
- `/漫剧 工程 日常`：只导出工程 JSON（分镜表），不渲染。
- `/漫剧 渲染` 带工程 JSON 文件：按工程文件渲染。改台词/镜头/
  图层后带回来即可，哪镜不对改哪镜。
- 四语别名等价：`/漫劇`、`/モーションコミック`、`/manju`。

## 工程层（project.json）

```json
{
  "version": 1, "kind": "manju-project", "title": "…",
  "width": 540, "height": 960, "fps": 24,
  "assets": {"characters": {"ruimiao": {
      "poses": {"front": {"path": "…"}, "side": {"path": "…"},
                "back": {"path": "…"}},
      "expressions": {"happy": {"path": ""}, "angry": {"path": ""}}}},
    "backgrounds": {"scene": {"path": "…"}}},
  "shots": [{
    "background": "classroom",
    "camera": {"from": {"scale": 1.05, "x": 0.42, "y": 0.5},
               "to":   {"scale": 1.22, "x": 0.5,  "y": 0.46}},
    "layers": [{"character": "ruimiao", "pose": "front", "x": 0.5,
                "scale": 0.88, "flip": false, "enter": "slide_left",
                "emotion": "happy"}],
    "dialogue": [{"speaker": "锐喵", "text": "…", "emotion": "happy",
                  "pitch": 1.0}],
    "sfx": [{"name": "ding", "at": 0.1}],
    "ambient": "forest", "min_duration": 2.2
  }]
}
```

- `layers.x/scale` 为相对坐标（scale = 占画布高比例），`enter`：
  fade/slide_left/slide_right/hop_in/spin_in/drop_in/none；
  `flip` 表朝向，`depth` 视差深度（0 远 1 近），`idle` 待机
  呼吸/眨眼/飘动开关（默认开）。
- 动作层：`layers.action` 单个动作名，或 `layers.actions`
  时间轴表 `[{"name":"walk","at":0,"dur":3,"from_x":0.18,
  "to_x":0.58},{"name":"wave","at":3.2}]`。模板：walk/run
  （位移+步频起伏+摆动+影子）、wave、nod、shake_head、turn
  （横向压缩翻面）、spin、jump（抛物线+挤压拉伸）、bow、
  bounce、sway、dance、crouch、stretch、recoil、peek、float、
  look_around、tiptoe、clap。常开待机：呼吸缩放、重心微晃、
  头发/裙摆切片飘动（脚钉地）、眨眼、口型随配音 RMS 波形
  张合（脸部锚点按资产文件名标定，未标定立绘只做身体动作）。
- 视差：远景放大微糊慢移、人物/道具按 depth、前景地面带
  快移，镜头摇移时三层错速；`camera.shake` 镜头震动。
- 粒子 `effect`：petals/sparkles/hearts/stars/rain/snow/
  leaves/bubbles/confetti/fireflies/speedlines/dust。
- `camera.from/to` 为推拉摇移起止（scale>1 推近，x/y 为裁切窗
  中心相对坐标），smoothstep 插值。
- `dialogue.pitch` 变调分角色；每句配音实测时长决定分镜时长与
  字幕窗，字幕与配音天然对齐。
- `sfx.name` 走 `core/sfx.py` 本地合成（ding/levelup/coin/knock
  等），`ambient` 为环境音垫底（forest/crickets/wind 等）。
- 上限：12 镜、24 句台词、单句 80 字（防刷屏与 CPU 占用）。

## 资产层

- 角色定妆三视图（纯色背景）放 `data/reference/ruimiao-turnaround.png`
  （或环境变量 `MANJU_TURNAROUND`），首次使用自动裁切 front/side/
  back 并泛洪抠图成透明立绘，缓存在 `data/manju_assets/`。
  场景定妆图放 `data/reference/ruimiao-2d-manju.webp` 作开场背景。
- 表情差分：`assets.characters.<id>.expressions.<emotion>.path`
  给了透明差分图路径就整层替换立绘；没给时用表情符号层（汗/怒筋/
  问号/感叹号/心，矢量绘制）+ 动作（倾斜/抖动/说话点头）表达，
  不假装改了脸。情绪：neutral/happy/angry/surprised/sad/thinking/
  love/shy/proud，按当前台词自动切。
- 背景：classroom/street/sunset/night/plain 程序化生成（无素材
  依赖），scene 用场景定妆图。
- 已知边界：侧面姿势若肤色与背景同色，泛洪抠图会漏进脸部——
  预置剧本用正面（flip 表朝向）+ 背面；有透明立绘 PNG 直接填
  `poses.<pose>.path` 覆盖即可。新人物/新场景先建母版入库，
  复杂动作靠分层 + 可复用关键帧模板攒资产。

## 合成层与依赖

- Pillow 逐帧分层合成（远景 → 立绘动作 → 道具 → 前景 →
  粒子 → 字幕）管道喂 ffmpeg libx264，CPU 串行单渲；
  540×960/24fps，42 秒成片本机渲染约 2 分 44 秒（含 TTS）。
- 配音走本地 TTS 命令：环境变量 `TTS_CMD`（默认 `tts`，
  `speak --voice <id> --language zh --text-stdin --output <file>`
  接口）+ `TTS_VOICE` 声线 ID（私有配置填，不入仓）。TTS 缺失时
  静音 + 字幕，时长按字数估，成片说明里明说（纯本地诚实降级）。
- 三套模式：智能体可现场写新剧本分镜填进工程 JSON 再渲染；
  半智能体/纯本地用预置剧本 + 手改工程文件，渲染全本地。

## 直测

```bash
python3 core/manju.py selfcheck
python3 core/manju.py process --arg '日常'
python3 core/manju.py process --arg '工程 日常'
python3 core/manju.py process --arg '渲染 /path/to/project.json'
```
