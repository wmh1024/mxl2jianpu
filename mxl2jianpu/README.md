# mxl2jianpu

把一份五线谱变成**简谱 PDF** 和**简谱+五线谱对照 PDF**。三种输入，同一条后段：

- **A · OCR**：扫描谱 PDF 加 Audiveris 等的 `.mxl`。识别结果看着像谱，但小节经常
  对不上，所以工具先诊断、再按证据修复，最后和上一版逐小节比对、把改动标红。
- **B1 · 矢量解析**：Sibelius 直接导出的 PDF。音符头是字体字形，符干横梁是画出来的线，
  谱线说明音高在哪儿，所以这里是测量，不是识别。
- **B2 · 看图转录**：扫描 PDF 或图片。多模态模型逐个系统裁剪、逐小节写进转录 JSON，
  工具校验后再转 MusicXML。

B1 和 B2 写同一种转录 JSON、过同一套校验，然后和 A 汇合。怎么选路线见仓库根 README，
完整流程见 `.agents/skills/mxl2jianpu/SKILL.md`；这一页是工具参考。

## 这个工具假定你有视觉能力

B2 靠看图读音，A 靠看图核对 OCR，B1 也要看标题栏、隐藏的拍号和最后的成品。所以：

- **必须有能读图的模型。** 纯文本模型跑这个流程，只会产出看起来合理、实际错误的谱子。
- **印刷谱是唯一权威。** OCR 结果、矢量解析和模型转录都不是待改进的草稿，而是待核对的证据。

工具在机制上限制了「私自修改」：对 OCR 的改动、B1 补的隐藏拍号都必须带 `--evidence`，
写明第几页、看到什么。没有证据的改动会被拒绝执行，证据会写进 `changes.json`。

| 命令 | 作用 |
|---|---|
| `probe` | 判断 PDF 是矢量还是扫描，并推荐路线 |
| `vector` | B1：按字形坐标解析 Sibelius 矢量 PDF |
| `transcribe` | B2：校验转录 JSON 并转 MusicXML |
| `check` | 单独跑逐小节时值门槛 |
| `pages` | 把印刷谱每页渲染成图片，供模型查看 |
| `crop` | 放大裁剪某页的某个区域 |
| `diagnose` | 列出 OCR 的缺陷 |
| `review-bars` | 按「差多少拍」把可疑小节分组 |
| `repair` / `build` | 带证据修复并渲染 |
| `review` | 两版比对，改动处标红 |

## 依赖

| 工具 | 用途 | 查找顺序 |
|---|---|---|
| [LilyPond](https://lilypond.org/) 2.24+ | 排版成 PDF | `$MXL2JP_LILYPOND` → `PATH` → WinGet / Program Files |
| [jianpu-ly](https://github.com/ssb22/jianpu-ly) | 简谱预处理 | 已内置于 `vendor/` |
| Python 3.10+ | 运行本工具 | — |
| `pymupdf` | B1 读矢量坐标，也渲染页面图片给模型看 | `pip install pymupdf`（只渲染图片时 `pypdfium2` 也行） |

```powershell
python mxl2jianpu/run.py tools     # 确认 lilypond 和 jianpu-ly 都找到了
```

下文命令都以 `python mxl2jianpu/run.py <命令>` 的形式给出。`run.py` 会自动处理
包路径，从任意目录执行都不需要设置 `PYTHONPATH`。

如果更习惯模块方式，等价写法是先设路径再调用：

```powershell
$env:PYTHONPATH = "<repo>/mxl2jianpu"
python mxl2jianpu/run.py tools
```

## 先判断输入：`probe`

```powershell
python mxl2jianpu/run.py probe score.pdf          # 加 --json 给脚本用
```

它看的是文件里实际有什么，不是文件名和 producer：谱线是不是画出来的线、音符是不是
音乐字体的字形、图片占了页面多大。扫描的 Sibelius 打印稿元数据里照样写 Sibelius，
但结论会是 `scanned`。

| 结论 | 意思 | 路线 |
|---|---|---|
| `vector-sibelius` | 有谱线，字形在 Sibelius 音乐字体里 | B1 |
| `vector-other` | 有谱线，字形是别的制谱软件的字体 | 先要源文件的 MusicXML；要不到按扫描谱 |
| `vector-outlines` | 有谱线，但字形已转成轮廓，没有字体信息 | 同上 |
| `scanned` | 每页基本是一张大图 | A 或 B2 |
| `unknown` | 什么都不像 | 渲染一页看清楚再说 |

## B1：`vector`

```powershell
python mxl2jianpu/run.py vector score.pdf -o work/score.musicxml `
    --json work/score.json --title 曲名 --composer 作曲 --part 乐器
```

几何全部以谱线间距为单位测，所以谱表大小无所谓。解析器会读五线谱和系统、小节线组、
印刷小节号（拿它和自己数的小节交叉核对）、高音谱号、系统开头的调号、双小节线后的
系统内转调、系统末尾的提示调号与提示拍号、印刷拍号、三类音符头、符干、1–4 道横梁、
单旗、附点、八分到二分休止、临时变音记号、和弦、轮指、重音、力度，以及系统内的连线和
延音线。标题、作曲、乐器名由你从谱面读了传进来；文本层里标题和页眉混在一起，猜不得。

**范围是窄的，而且是故意窄的。** 验证过的只有一份谱子：单声部、高音谱表、Sibelius
Helsinki，186 小节逐事件对过，音高、时值、附点、休止、轮指零差异。超出这个范围，
解析器带着页码和系统号停下来，而不是近似：

| 会拒绝 | 原因 |
|---|---|
| MuseScore / Finale / Dorico / LilyPond 的字体 | 字形布局不是验证过的那一套 |
| 钢琴大谱表、多谱表系统、多声部迹象 | 声部分配要靠判断，坐标给不出来 |
| 低音谱号、谱号变化 | 没验证过 |
| 倚音、提示音符、连音括号、反复小节线、还原记号式调号取消 | 同上 |
| 不认识的音乐字形、没有音头的符干、印刷小节号和计数对不上 | 说明谱面有解析器没见过的写法 |

速度标记、排练号、渐强渐弱会数出来并警告「没带过来」，指法、歌词和普通文字也不带。
Opus 共用 Sibelius 的字形布局，所以允许，但会提醒你抽查；降号和还原号沿用同一布局，
验证谱里没有这两类字形，用到时也会提醒。

### 隐藏的拍号

Sibelius 允许隐藏拍号，验证谱第 141 小节回到 4/4 就没印。解析器**不会**从小节长度
反推——它让那 46 个小节一起校验失败，把问题摆出来。看过谱面的人这样陈述：

```powershell
python mxl2jianpu/run.py vector score.pdf -o work/score.musicxml `
    --time-change 141=4/4 `
    --evidence "time-signature=141=3=A' 段落从这里开始，每小节四拍，6/8 到 140 结束；原谱没印 4/4"
```

`--key-change BAR=FIFTHS` 同理。少了证据命令直接拒绝，证据会写进输出旁边的
`changes.json`。校验失败时 `--json` 仍然会写出（方便你查），MusicXML 不会。

## B2：转录 JSON 和 `transcribe`

```powershell
python mxl2jianpu/run.py transcribe work/score.json --check-only   # 每做完一个系统跑一次
python mxl2jianpu/run.py transcribe work/score.json -o work/score.musicxml
```

格式故意做得很小，因为它是给模型手写的。完整样例在 `examples/transcription.json`
（现编的五小节，不是真曲子），骨架是这样：

```json
{
  "format": "mxl2jianpu-transcription", "version": 1,
  "title": "…", "composer": "…", "part": "…",
  "bars": [
    {"number": 1, "page": 1, "key": {"fifths": 2}, "time": [4, 4],
     "events": [
       {"type": "note", "pitches": ["D4", "F#4"], "duration": "eighth"},
       {"type": "rest", "duration": "eighth"},
       {"type": "note", "pitches": ["A4"], "duration": "half",
        "dots": 1, "tremolo": 3}
     ]}
  ],
  "uncertain": [{"bar": 12, "page": 1, "what": "第二个音可能是 E4 或 F4"}]
}
```

几条约定，写错了校验会直接说：

- 音高写**实际发声音高**，按谱面拼写（`F#4`、`Bb3`、`Fn4`）。和弦是同一个事件里的
  多个音高。要不要印变音记号由转换器按调号和本小节前文推导，你不用管。
- `key` 和 `time` 写在第一小节，之后只在变化处再写。小节号必须连续。
- 时值用 `whole` / `half` / `quarter` / `eighth` / `16th` / `32nd` / `64th`，
  整小节休止用 `bar`。附点是 `dots`，连音是 `tuplet`（组内休止照写），
  另外还有 `tremolo`、`marks`、`dynamic`、`fingering`、`slur`、`tie_start` / `tie_stop`。
  小节上可以带 `rehearsal`、`tempo`、`words`、`repeat_start` / `repeat_end`、`final`。
- **未知字段直接报错。** 把 `marks` 写成 `articulation` 应该听到抱怨，而不是悄悄丢掉记号。
- `uncertain` 默认拦下转换。看不清就标，写明候选；要继续得显式传 `--allow-uncertain`，
  命令仍会把未定处打印出来。

格式说不了多声部、倚音和不完整的弱起小节，因为下游排版还没有诚实的办法渲染它们。
遇到这些，A 会把声部折成和弦音，其余要人来决定。

## 硬门槛：每个小节必须加满

`vector`、`transcribe`、`convert`、`build` 都会自己跑逐小节校验，`check` 可以单独跑：

```powershell
python mxl2jianpu/run.py check work/score.musicxml
```

时值用精确分数算，所以三连音小节要么加满要么没加满，没有容差可以藏。过不了就不写
MusicXML、也不排版，错的小节逐条列出；整段差同样的拍数时，输出会直说这多半是拍号变了
而输入没说。**不要补休止符凑数**——那只是让校验闭嘴，谱子照样是错的。

这道门槛只证明算术。把 E 读成 F、漏一个升号、整体高一个八度，小节照样加得满，
所以 B2 必须把成品五线谱和原谱逐个系统对一遍，那是这条路唯一的音高检查。

## 路线 A 的流程

### 1. 先看谱

```powershell
python mxl2jianpu/run.py pages score.pdf -o look --dpi 200
```

在做任何判断之前先把谱看清楚：几页、每页几个系统、拍号和调号在哪些小节变、
有没有反复记号、标题栏写的是什么。细节看不清就裁剪放大：

```powershell
python mxl2jianpu/run.py crop score.pdf -p 2 --box 0.05,0.42,0.55,0.52 -o look/p2-m17.png
```

`--box` 是相对页面的比例 `x0,y0,x1,y1`，从左上角量起。

### 2. 问工具哪里可能错了

```powershell
python mxl2jianpu/run.py diagnose score.mxl
```

输出按类别归并的问题清单。能查出来的都是文件本身能证明的：

| 类别 | 含义 |
|---|---|
| `bar-length` | 某个声部的小节长度对不上拍号（最常见） |
| `duration-type` | `<duration>` 和 `<type>` 互相矛盾 |
| `divisions-change` | `<divisions>` 在曲中变化，时值不可跨段比较 |
| `duplicate-number` | 小节号重复 |
| `orphan-chord` | `<chord/>` 前面没有音符 |

再按「差多少拍」分组：

```powershell
python mxl2jianpu/run.py review-bars score.mxl
```

整段成批差同一拍数，通常是**拍号被识别错**；零星几个小节差一点，多半是漏了休止符。
但这只是线索，不是结论——要去谱面上确认。

### 3. 对照谱面确认

这一步**必须看图**，不能靠推断：OMR 把 6/8 认成 4/4 时，文件内部是完全自洽的，
任何文件层面的检查都发现不了，只有谱面能证明。

确认之后，把结论连同依据一起交给工具：

```powershell
--time-change 89=6/8 --evidence "time-signature=89=2=第 89 小节前印 6/8"
```

### 4. 修复

```powershell
python mxl2jianpu/run.py repair score.mxl -o fixed.musicxml `
    --title 曲名 --composer 作曲 --part 乐器 `
    --time-change 89=6/8 --evidence "time-signature=89=2=第 89 小节前印 6/8" `
    --time-change 140=4/4 --evidence "time-signature=140=3=第 141 小节回到 4/4" `
    --drop-tuplets 136 --evidence "tuplet=136=3=六个普通八分音符，无连音括号"
```

`--evidence` 的格式是 `类型=小节=页码=看到的什么`，每一条 override 都必须有一条对应的证据，
否则命令拒绝执行。改动会写进 `changes.json`。

修复顺序（`pipeline.apply_repairs`）：

1. 覆盖拍号
2. 去除指定小节的伪连音标记
3. **合并声部**（把内声部折叠成和弦音，保证不丢音）
4. **补齐/裁剪小节**
5. 统一 `<divisions>` 网格
6. 重编小节号
7. 写入元数据

第 3 步在第 4 步之前，这样补齐时看到的是最终单声部形态；第 4 步又会重跑一次，保证叠加和弦后仍然满拍。

### 5. 渲染

```powershell
python mxl2jianpu/run.py convert fixed.musicxml -o out --stem 曲名 `
    --source score.pdf --transcription work/score.json
```

默认一次出两个产物：`曲名.jianpu.pdf`（纯简谱）和 `曲名.staff.pdf`（对照版），
`--outputs jianpu|compare` 可以只要一个，`build` 同理。

对照版能做到哪一等，取决于输入路线量到了什么，命令会把 `compare_kind` 打出来：

| `compare_kind` | 什么时候 | 对照版里是什么 |
|---|---|---|
| `note-aligned` | B1，`layout` 里有每个音符的位置 | 原谱整行裁切，简谱逐音写在音符下面 |
| `bar-aligned` | B2 记录了系统框和小节线（页面分数坐标） | 原谱整行裁切，小节线对齐，小节内按时值排 |
| `re-engraved` | 没给 `--source`，或路线 A 只有 MusicXML | `WithStaff` 重排的五线谱，标题注明「非原稿」 |

`layout` 的写法在 `mxl2jp/transcription.py` 开头。两个要点：系统的 `box` 要在谱表
上下留足余量（力度在下面很远，速度和排练号在上面），第一小节给 `music_x0` 标出
谱号调号之后音乐真正开始的地方。版面没覆盖全部小节、或某个小节的 `events` 个数
和转录对不上，工具都会拒绝——半测量的坐标会把数字对到错误的音上。

### 6. 出对比版

```powershell
python mxl2jianpu/run.py review out_v2 out_v1 -o diff --label 已修正
```

逐小节比对两版的简谱文本，把不同的地方用**红色音符 + 红色粗小节线 + 红框标签**标出来。

或者一步到位：

```powershell
python mxl2jianpu/run.py build score.mxl -o out --stem 曲名 -v `
    --title 曲名 --composer 作曲 --part 乐器 `
    --time-change 89=6/8 --time-change 140=4/4 --drop-tuplets 136
```

## 校验

改完必须验证，两个脚本配合：

```powershell
python scripts\check_bars.py out\曲名.musicxml     # 每小节拍数是否满
python scripts\verify_pitches.py origin.mxl out\曲名.musicxml   # 音高是否丢了
```

`check_bars` 应报 `bars off: 0`，`verify_pitches` 应报 `every bar has the same pitches`。

转换失败时，`find_bad_bar.py` 用二分法定位第一个让 jianpu-ly 报错的小节：

```powershell
python scripts\find_bad_bar.py out\曲名.jianpu.txt
```

`debug_bar.py` 可以手算一小节每个 token 的时值：

```powershell
python scripts\debug_bar.py "q,63 q0. q0. 0 -"
```

## 比对的口径

`compare.changed_bars(old, new, notes_only=False)` 有两种口径：

- **默认**：逐 token 比对，能发现任何写法变化。
- **`notes_only=True`**：只看发声的音符，忽略休止符怎么写。

休止符有多种等价写法——`q0 q0`、`q0. q0. 0 -`、`q0 0` 可能都是同一段静默。
复核「有没有改错音」时用 `notes_only`，否则会被写法差异淹没；
检查「这一版到底动了哪些小节」时用默认口径。

## 几个容易踩的坑

**八度记号的方向由调号决定。** jianpu-ly 把 `1=X` 实现成 `\transpose c X`，起点是 `c`（C3）。
所以不带点的音符在 X 是 G/A/B 时实际发 X3，在 X 是 C/D/E/F 时发 X4。
`jianpu.jianpu.to_jianpu` 按这个规则选基准八度，换调时不用改配置。

**`<backup>` / `<forward>` 也要缩放。** 统一 `<divisions>` 时如果只改 `<note>`，
游标会在多声部小节里漂移，后面的音符全部错位。

**不能丢音。** 合并声部时，落在已发声位置上的音要变成和弦音；
直接把内声部删掉会让五线谱少音，而这在简谱上不容易看出来。

**六连音的 `<duration>` 是压缩值。** 去掉 `time-modification` 后必须按 `<type>` 重算时值，
否则音符仍按 1/3 拍发声。

**伪连音的小节号。** OMR 里的小节号可能和重排后的编号不同，`--drop-tuplets` 用**源文件**的编号。

## 目录

```
mxl2jianpu/
├── examples/       转录格式的合成样例
├── tests/          合成几何与合成音乐的测试，不含真实乐谱
├── mxl2jp/
│   ├── vector.py      B1：PDF 几何提取、probe、Sibelius 矢量解析
│   ├── transcription.py  B1/B2 共用的转录格式、校验与 MusicXML 转换
│   ├── validation.py  MusicXML 的逐小节时值门槛
│   ├── musicxml.py    解析 .mxl/.musicxml，遍历小节
│   ├── diagnose.py    OMR 缺陷诊断
│   ├── repair.py      各类修复
│   ├── jianpu.py      固定调 → 首调，生成 jianpu-ly 输入
│   ├── rests.py       休止符合并
│   ├── render.py      调用 jianpu-ly / LilyPond
│   ├── compare.py     两版比对 + 红框标注
│   ├── pipeline.py    流程编排
│   └── cli.py         命令行
├── scripts/
│   ├── check_bars.py      每小节拍数检查
│   ├── verify_pitches.py  音高对比
│   ├── dump_bars.py       打印指定小节的原始事件
│   └── find_bad_bar.py    二分定位首个报错小节
└── docs/USAGE.md
```

## 许可

本工具代码由本项目提供。jianpu-ly 与 LilyPond 各自遵循其原有许可。
