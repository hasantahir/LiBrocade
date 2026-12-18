# librocade

适用于 LaTeX 的程序化黎锦。`librocade` 以海南黎族织锦的风格织出锦面、边带与纹样：
每个纹样都逐针计数，并在 LuaLaTeX 中由一个小型织机模型织出。当前版本 3.5.0。English: [README.md](README.md)。

![librocade 织出的三块织物：哈方言筒裙面、纳米光子学纹样织物与儿童纹样织物](doc/images/readme-cloths.jpg)

![用 `\liviews` 以三种方式显示的一块哈方言筒裙面：带比例尺的整块锦面、放大四倍的局部，以及悬垂的褶皱](doc/images/readme-views.jpg)

## 速览

```latex
\documentclass[border=4mm]{standalone}
\usepackage{librocade}
\begin{document}
\librocade[seed=21, palette=gilt, dialect=ha, heritage composition, mirror,
  figure-sequence={sapling, peacock, hill, peacock, sapling}, figures=5,
  fringe=both, fringe-style=dense]
\end{document}
```

用 `lualatex` 编译。改变 `seed` 即得另一块织物；全部键见手册。

## 安装

将 `librocade.sty`、`librocade.lua` 与各 `librocadelibrary*.code.tex` 文件放在文档所在文件夹，
或放入 `texmf/tex/latex/librocade/`。需要 LaTeX 2020-10-01 或更新版本、TikZ 与 `pgfopts`。
LuaLaTeX 织出织物；pdfLaTeX 与 XeLaTeX 则绘制平面矢量图形。

## 功能

- **织造模型**：平纹地组织、由经纱固结的花纬浮线、布边、流苏，以及由小型路径追踪器照明的凸纹。
- **纱线的物理（3.3 版）**：成束花纬（`grid-threads`）、纺纱纤维（`fibres`）以及按重力弹性线垂挂的流苏
  （`fringe-style=dense`）。
- **经过标定的织物外观（3.5 版）**：圆润的纱粒织入细密的经面地组织，手织织物的变化按照片测得（`hand`、`material`）；
  无论材料如何，针格、挑花图、织造手册与织造文件都完全相同。多种尺度的视图：每块锦面上的比例尺、垂褶、按织造尺寸显示的一小块织物（`\liactualsize`），
  以及同样光照下的三种视图（`\liviews`）。
- **与工艺传承人合作（3.5 版）**：参考照片的请求（`\lireferencerequest`）；评审表把原大的渲染图放在织好的试样旁，附需勾选的问题（`\lireviewsheet`）；
  评审保存在配方旁并转换为设置（`\lireview`、`\lireviewsuggest`）；被接受的设置冻结为预设（`\lireviewaccept`、`preset=`）。
- **传统参照**：依据有文献记载的黎族织物的纹样、边带与方言预设，来源见手册；依据工艺传承人指导的对称构图。
- **库**：`heritage`、`kids`、`nano`、`comms`、`computing`、`shaders`（以公式写成的纹样）与 `courses`。
- **供织机使用**：WIF 织谱、SVG、PNG、计数图谱与 JSON（`\liexportall`），织者的织谱（`\lidraft`）
  及可织性筛查。
- **织机用纸**：带计数线的空白品字格纸或田字格纸（`\lipaper`），按织娘的方式把挑花图转过来、每一列为一纬、
  逐纬附计数说明与打勾方框的织造手册，并列出要准备的线、织机上的大小、纬数、要检查的事项和阅读说明（`\libooklet`，彩色或黑白），以及图稿或织物的对称性报告（`\lisymmetry`）。
- **腰带**：`layout=belt` 纵向织一条窄带，图案沿带子依次排列；织谱与图稿可以转向（`draft-rotate`、`rotate`），以便织造。
- **配方**：`\lirecipe` 把一块锦面背后的选择写成小型 JSON 文件；`\librocade[recipe=design.json]` 再次织出它。
- **来自小程序的设计**：在“织锦小工坊”中于手机上绘制、导出为 JSON 的纹样（含几何、配色与尺寸），可用 `recipe=` 织出，
  或用 `\liimport` 声明后按名称使用（见 `examples/librocade-design.json`）。
- **取其意，不复制**：不从任何来源复制设计；纹样由几何构思按规则生成（`\LiGeometry`）或重新绘制，
  只有配色取样自照片（见手册中的来源附录）。每个纹样的来源随之进入图案目录、织造手册、JSON 文件与配方。
- **设计检查**：织造之前，按织锦师傅评审中得出的规则检查每块锦面（图案相对织物足够大、点纹只作点缀、
  图案在各自格子里分开、左右均衡、浮线与针脚手工可织）；问题及修改建议写入日志（初始值 `design-check=warn`）；
  设为 `design-check=strict` 时，违反规则的锦面画成图纸并覆盖一份报告，且不从中导出任何文件。
- **AdaCAD**：`\liexportall` 同时写出 AdaCAD 可读的织谱（`<name>-adacad.wif`，或 `\liwif[for=adacad]`）。
- **双语**：`language=english|chinese`；手册有中英两版。

本模型在视觉上合理，但不是机械或民族志意义上的模拟器。

## 示例

源文件位于 [`examples/`](examples)；在该文件夹中运行 `make` 即可编译（`make png` 生成便于分享的 PNG，
需要 Poppler）。每个独立示例都有三档纱线细节：`yarn light` 在任何电脑上都能打开，`yarn showcase` 用于生成 PNG。

| 示例 | 内容 |
| --- | --- |
| `librocade-heritage` | 哈方言筒裙面：相对的孔雀、传统边带与边缘工艺 |
| `librocade-kids`、`-kids-candy` | 霸王龙与恐龙蛋，crayon 与 candy 两种配色 |
| `librocade-kids-belt`、`-kids-belt-candy` | 32 厘米长的恐龙腰带 |
| `librocade-nano` | 天线、向日葵与波带片，余弦配色 |
| `librocade-yarn` | 3.3 版的纱线选项 |
| `librocade-pinzi`、`-loom`、`-weaver-180` | 格子、织谱与 180 格织锦图纸 |
| `librocade-export`、`-v31-matte`、`-cover` | 导出格式、纱线质感与 beamer 封面 |
| `librocade-belt` | 纵向织造的腰带与转向的织谱 |
| `librocade-design` | 来自小程序的设计（JSON），以三种方式织出 |
| `librocade-loom-paper`、`-loom-paper-zh` | 织机用纸（英文与中文）：对称性、织造手册、品字格纸 |
| `librocade-booklet-guide`、`-booklet-guide-zh` | 织造手册阅读说明单（英文与中文） |
| `librocade-review`、`-review-zh` | 比例尺、原大样与放大的局部，以及供工艺传承人使用的评审表（英文与中文） |

## 文档

- 手册：用 LuaLaTeX 编译 `librocade-doc-zh.tex`（中文）或 `librocade-doc.tex`（英文）三次。
- 更新记录：[CHANGELOG.md](CHANGELOG.md)（自 2.9 版起）；手册附录载有每个版本的历史。
- 检验（在仓库根目录下运行）：`texlua tests/librocade-physics.lua`、`texlua tests/librocade-symmetry.lua`、
  `texlua tests/librocade-recipe.lua`、`texlua tests/librocade-topology.lua`、`texlua tests/librocade-loomside.lua`、
  `lualatex tests/librocade-geometry.tex`、
  `lualatex tests/librocade-topology.tex`、`lualatex tests/librocade-designcheck.tex`、`python3 tests/librocade-joints.py` 与 `python3 tests/librocade-grains.py`。

## 作者

Hasan T Abbas、符桂英（Guiying (Sarah) Fu）、王芳（Wang Fang）、杨美娇（Yang Meijiao）、唐劭岩（Tang Shaoyan）。

## 许可

版权所有 (C) 2026 Hasan T Abbas。

许可咨询：Hasan T Abbas，[Hasan.Abbas@glasgow.ac.uk](mailto:Hasan.Abbas@glasgow.ac.uk)。

本作品采用双许可（SPDX：`AGPL-3.0-or-later OR LicenseRef-Commercial`）：GNU Affero 通用公共许可证第 3 版或更新版本
（[LICENSE](LICENSE)），涵盖个人使用、教学科研、开源项目，以及使用本软件设计、织造并销售手工织品的织娘；
闭源与专有产品须取得商业许可（[COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md)）。
