# AGENT.md — 给 Agent 的操作手册

你是被要求把一份五线谱变成**数字简谱 PDF** 的 Agent。这份文件告诉你：需要什么环境、
先判断什么、按什么顺序做、以及哪些事绝对不能做。

先读这一页。然后加载技能 `.agents/skills/mxl2jianpu/SKILL.md`，那里有完整的判断依据。

---

## 1. 硬性前提：你必须能读图

三条路线都要看谱面，只是看的时机不同：B2 靠看图读出每一个音，A 靠看图核对 OCR，
B1 的解析本身不看图，但曲名、隐藏的拍号变化和最后的逐页验收都要看。

- 如果你**能**读取图片：按本文件继续。
- 如果你**不能**读取图片：停下来，直接告诉用户：

  > 这个任务需要多模态模型。我必须把 `score.pdf` 渲染成图片并对照谱面；
  > 我当前无法读取图像，继续做只会产出看起来合理但实际错误的谱子。
  > 请换成支持视觉的模型，或由人工完成核对。

  唯一的例外是 B1 的纯解析部分：你可以跑 `probe` 和 `vector` 并报告数字，
  但必须明说你没看过谱面、标题栏和验收都还没做。不要把这说成完成了。

不要试图用纯文本「推断」谱面内容。OCR 把 6/8 认成 4/4 时文件内部完全自洽，
只有看图才能发现。

---

## 2. 环境

### 平台

| 项 | 要求 |
|---|---|
| Agent 平台 | 任何能执行 shell 且支持视觉的 Agent。已验证：[DeepSeek Harness](https://github.com/deepseek-ai)（本仓库的 `.agents/skills/` 布局即为其技能目录约定） |
| 操作系统 | Windows / Linux / macOS 均可。工具本身跨平台，只有外部程序的查找路径与 Windows 相关 |
| 语言运行时 | **Python 3.10+**，需要能 `import` 本仓库的 `mxl2jianpu` 包 |

### 必须就绪的三样东西

在开始之前逐项确认。缺少任何一项都必须先装好，不要带着缺失往下走。

| 组件 | 作用 | 如何就绪 |
|---|---|---|
| **LilyPond 2.24+** | 把 LilyPond 源码排成 PDF | 唯一需要单独安装的外部程序。Windows `winget install LilyPond.LilyPond`；macOS `brew install lilypond`；Linux 用发行版包管理器 |
| **PyMuPDF** | B1 读矢量坐标，也把 PDF 转成图片给你看 | `pip install pymupdf`（只渲染图片的话 `pypdfium2` 也行，B1 不行） |
| **jianpu-ly** | 简谱预处理 | **已内置于** `mxl2jianpu/vendor/jianpu-ly/`，无需安装 |

`run.py` 会自动处理包路径，所以**不需要设置 PYTHONPATH**。所有命令统一这样调用：

```powershell
python mxl2jianpu/run.py tools      # 应打印 lilypond 与 jianpu-ly 的路径
```

`tools` 是环境自检：它把两个外部依赖的解析结果打印出来。
**如果它报错，先解决环境问题，不要绕开。**

可用的环境变量（仅在自动查找失败时需要）：

```powershell
$env:MXL2JP_LILYPOND = "C:\path\to\lilypond.exe"
$env:MXL2JP_JIANPULY  = "C:\path\to\jianpu-ly.py"
```

### 自检

`tools` 是最快的环境自检：它把两个外部依赖的解析结果打印出来。

```powershell
python mxl2jianpu/run.py tools
```

期望看到两行都有真实路径：

```
lilypond : C:\...\lilypond.exe
jianpu-ly: C:\...\jianpu-ly.exe   (或 vendor/jianpu-ly/jianpu-ly.py)
```

若 `lilypond` 显示 `None`，说明排版引擎没装好；若 `jianpu-ly` 显示 `None`，
说明 `vendor/` 目录缺失。**先解决，不要带着缺失往下走。**

再确认渲染链路能通（用一份最小简谱试排一次，不需要任何乐谱文件）：

```powershell
"1=D`n4/4`n1 2 3 4 | 5 6 7 1 |" > smoke.txt
python mxl2jianpu/scripts/smoke_test.py smoke.txt
```

预期末行 `SMOKE PASS`。这条命令只验证 jianpu-ly → LilyPond → PDF 这条链，
不涉及任何乐谱数据。


---

## 3. 第一步永远是判断输入

不要从文件名猜，也不要因为用户说「这是 Sibelius 的谱子」就假定它是矢量 PDF——
扫描的打印稿元数据里照样写着 Sibelius。

```powershell
python mxl2jianpu/run.py probe score.pdf
```

| probe 的结论 | 走哪条 |
|---|---|
| `vector-sibelius` | **B1**。先试它，几秒钟就知道成不成 |
| `vector-other` / `vector-outlines` | 先问用户能不能拿到源文件导出的 MusicXML；拿不到按扫描谱处理 |
| `scanned` | 有 Audiveris 且谱子长、密、多声部走 **A**；否则 **B2** |
| `unknown` | 渲染一页看清楚再说，这可能根本不是谱子 |

用户已经给了 `.mxl` 就直接走 A，不用再纠结。用户给的是图片（PNG/JPG）就只有 B2。

选完先告诉用户你选了哪条、为什么，再往下做。B1 报「不支持」时不要绕过去：
把原话转述给用户，说明是哪一页哪个系统，然后换 A 或 B2。

印刷谱永远是**唯一权威**。OCR 结果、矢量解析、你自己的转录都只是待核对的读数。

---

## 4. 路线 B1：矢量解析

完整依据见 `SKILL.md`。骨架是：

```powershell
python mxl2jianpu/run.py pages score.pdf -o look --dpi 200   # 先看标题栏
python mxl2jianpu/run.py vector score.pdf -o work/score.musicxml `
    --json work/score.json --title 曲名 --composer 作曲 --part 乐器
python mxl2jianpu/run.py convert work/score.musicxml -o out --stem 曲名 --source score.pdf --transcription work/score.json
```

标题、作曲、乐器名来自谱面，解析器不会去猜文本。谱面没有就留空，不要拿文件名当曲名。

校验失败时先看失败的形状：

- **整段小节差同样的拍数** —— 多半是拍号变了而 PDF 没印出来。去谱面看那一段的开头，
  确认之后用 `--time-change 141=4/4 --evidence "time-signature=141=3=你看到了什么"`
  重跑。没有证据命令会拒绝，这和 A 的规则一样。
- **零星一两个小节** —— 解析器可能在那儿遇到了没验证过的写法。把那一小节裁出来看，
  报告给用户，不要手动改 JSON 凑数。
- **`unsupported:` 开头** —— 范围问题（大谱表、倚音、反复、别的字体……）。换路线。

解析器会列出没带过来的东西（速度标记、排练号、渐强渐弱）。这些要进你的报告，
需要的话你可以在转录 JSON 里按谱面补上速度和排练号，再跑 `transcribe`。

---

## 5. 路线 B2：看图转录

这条路的成败全在节奏：**逐个系统裁剪，逐小节转录，做完一个系统就校验一次。**
一口气「读」完一整页是出错的主要原因。细节和转录格式见 `SKILL.md`，
样例在 `mxl2jianpu/examples/transcription.json`。

1. `pages --dpi 250` 渲染全部页面，先做盘点：几页、每页几个系统、每个系统几小节、
   调号拍号在哪儿变、标题栏写了什么。把骨架（小节号、页码、调号、拍号）先写下来。
2. 逐个系统 `crop --zoom 3` 放大。先数小节，再读音。每个系统开头都重新确认谱号和调号。
3. 逐小节写进转录 JSON，音高写实际发声音高（`F#4`、`Bb3`）。变音记号只在本小节内有效。
4. 每做完一个系统跑 `transcribe work/score.json --check-only`。时值不对就回去放大重看
   那一小节：数符尾、找附点、找休止符、看是不是连音。**不要补休止符凑数。**
5. 看不清就给那个音标 `uncertain` 并写明候选。时值通常是确定的，先把确定的部分写对。

时值校验只证明算术。把 E 读成 F、漏一个升号、整体高一个八度，小节照样加得满，
所以第 7 节的逐页对照在这条路上不是礼貌步骤，是唯一的音高检查。

---

## 6. 路线 A：OCR 加核对

你手上有两个输入：`score.pdf` 是唯一权威，`score.mxl` 是待核对的证据，一定有错，
只是错在哪儿未知。不要把 OCR 当成「待完善的草稿」去改进。

```powershell
python mxl2jianpu/run.py pages score.pdf -o look --dpi 200     # 先看谱
python mxl2jianpu/run.py diagnose score.mxl                    # 哪里可疑
python mxl2jianpu/run.py review-bars score.mxl                 # 按差多少拍分组
```

工具列出的是**问题清单，不是答案**。对每一组可疑小节：裁剪对应页面 → 看清谱面 →
决定 OCR 是否正确。**没有看过图就不要写 override。**

```powershell
python mxl2jianpu/run.py build score.mxl -o out --stem 曲名 `
    --title 曲名 --composer 作曲 --part 乐器 `
    --time-change 89=6/8 --evidence "time-signature=89=2=第 89 小节前印 6/8" `
    --drop-tuplets 136   --evidence "tuplet=136=3=六个普通八分音符，无连音括号"
```

每一条 override 都必须有对应证据，否则命令会拒绝执行。这是设计，不是障碍。

---

## 7. 三条路共同的收尾

**校验。** `vector`、`transcribe`、`convert`、`build` 都会自己跑逐小节时值校验，
过不了就不产出。A 还要多跑一个音高检查，因为拍数正确但丢了音的情况是存在的：

```powershell
python mxl2jianpu/run.py check out/曲名.musicxml
python mxl2jianpu/scripts/verify_pitches.py score.mxl out/曲名.musicxml   # 只有 A
```

**逐页对照。** 对照版里已经裁了原谱（给了 `--source` 时），打开 `out/曲名.staff.pdf` 逐行比对上下两行；`compare_kind` 是 `re-engraved` 时它证明不了任何事，要另外拿原谱并排看。重点：拍号和调号变化的位置、
八度点方向、变音记号、和弦有没有丢音、标题栏文字。这一步不能省。
整体偏一个八度的错误在文本里看不出来，两页并排一眼就能看见。
B2 还要特别看重复段落——模型很容易把「看起来一样」的两段抄成一样的。

**如果存在上一版：**

```powershell
python mxl2jianpu/run.py review out_v2 out_v1 -o diff --label 已修正
```

---

## 8. 绝对不要做的事

| 禁止 | 原因 |
|---|---|
| 不看图就下结论 | 文件自洽的错误只有谱面能发现 |
| 为了让校验通过而改数据 | 补休止符凑数、删掉多出来的音，都是把错误藏起来 |
| 从小节长度反推拍号 | 拍号要由看过谱面的人陈述，并带证据 |
| 编造标题、作曲、乐器 | 谱面没有就是没有 |
| 添加谱面上不存在的音符、记号 | 这是最严重的错误：产出看起来完美的假谱 |
| 绕过 `--evidence` 或不支持报错 | 无证据的修改等同猜测；不支持就是没验证过 |
| 静默跳过看不清的地方 | 必须列出来，说清楚哪一小节、为什么看不清 |

**看不清时的正确回答是「不确定」，不是「大概是」。**

---

## 9. 交付时怎么说

报告里必须有路线和这些数字，且来自实际输出：

```
原始谱 : score.pdf, 4 页（probe: vector-sibelius）
路线   : B1 矢量解析
解析   : 186 小节，1258 个音符头，52 处轮指，69 处重音
陈述   : 1 处，均有 evidence（见 work/changes.json）
  - 拍号 141 -> 4/4    p.3 「A' 新段落每小节四拍，原谱没印 4/4」
校验   : 186 / 186 小节时值精确加满；成品已逐页对照原谱
未带   : 速度标记 4 处、排练号 3 处、渐强 1 处（位置已列）
未定   : 无（或逐条列出看不清的小节）
交付   : out/曲名.jianpu.pdf, out/曲名.staff.pdf, work/score.json
```

A 的报告还要有音高差异数字；B2 的报告还要说明你逐页对照过、以及哪些地方标了不确定。
只说「转换完成，PDF 已生成」而没有校验数字，等于没做完。

如果你没能看图，就直说。**没和印刷谱核对过的谱子不算完成，无论 PDF 多漂亮。**

---

## 10. 需要更多细节时

| 文件 | 内容 |
|---|---|
| `.agents/skills/mxl2jianpu/SKILL.md` | 三条路线的完整流程、判断依据、每种异常的表现与处置 |
| `.agents/skills/mxl2jianpu/PROMPTS.md` | 可直接复用的提示词 |
| `mxl2jianpu/README.md` | 工具参考：每个命令、转录格式、B1 的确切范围 |
| `mxl2jianpu/docs/USAGE.md` | 一次完整的路线 A 实操记录，含真实排错过程 |
| `mxl2jianpu/examples/transcription.json` | 转录格式的合成样例 |
