# librocade

适用于 LaTeX 的程序化黎锦图案。

`librocade` 以 TikZ 绘制黎锦风格的锦面。黎锦是海南黎族的传统织物。每个纹样都像在织机上一样逐针计数：
默认按踞腰织机的品字斜格（相邻两行针错开半针）计数，设 `lattice=square` 则按方形针格计数，
并在简化的、视觉上合理的织造模型中逐针织出。手册把其素材分为三类：
传统参照（依据有文献记载的黎族织物）、织造研究（织机模型）与实验性（作者自行创作的纹样）。
一套仿照 `siunitx` 的键值接口控制设计的七个方面：疏密、形状、配色、纹样、线迹、粒度（针格大小）与随机种子。

本宏包的主要功能：

- 在 LuaLaTeX 下，一个以 Lua 编写的织机收集 TikZ 路径，对齐到针格，织出经面平纹地组织、
  由经纱压住的花纬浮线、经向条纹、布边与由经纱构成的流苏，并以一个小型路径追踪器照明；
- 针迹着色器：以公式写成、在每一针处求值的纹样；手册有一章专门介绍纹样背后的数学
  （度量与等值集、回纹、七个饰带群、壁纸群、经纱扎染、Voronoi 卵石、菲涅耳波带片、叶序、
  阵列因子、干涉与莫尔条纹）；
- 与 TikZ 相同的架构：核心加上库 `comms`、`computing`、`nano`、`shaders`、`courses`、`heritage` 与 `kids`；
  `brocade` 环境与 pic `li panel`、`li figure`、`li band`、`li swatch`；带具名锚点的节点；
  以针为单位的坐标系 `stitch cs`；样式钩子；
- 可织性筛查（`\liweavability`、`\liweavabilityvalue`）：估计一块织物对手工织者的要求，
  是供审阅设计的估计而非认证；织者的织谱及其挑花杆（`\lidraft`）；
- 织物背面（`side=back`）、双面绣（`technique=embroidery`），以及供织造软件与织机使用的
  WIF 织谱（`\liwif`、`\lidrawdown`）；
- 与 `pgfplots` 共享颜色映射与循环列表（`colormap`、`cycle-list`、`\lipalettetopgfplots`）；
- 依据工艺传承人指导的对称构图：`symmetry=none|left-right|top-bottom|both` 与
  `top-bottom=structural|literal`，以及样式 `heritage composition`；
- 2.7 版起，键 `language=english|chinese` 选择宏包自身排印的文字（组件目录、可织性筛查表与织谱说明）的语言，
  手册另有简体中文版；
- 2.8 版起，默认载入的库 `kids` 提供为儿童设计的图案：恐龙（`trex`、`triceratops`、`stegosaurus`、
  `brachiosaurus`、`pteranodon`、`ankylosaurus`、`raptor`、`dinoegg`）、中国家庭常见的宠物（`cat`、
  `kitten`、`dog`、`puppy`、`rabbit`、`goldfish`、`hamster`、`budgie`）与儿童小人偶（`child`、`girl`、
  `friends`、`kite`、`balloon`），边带 `dinoprints`、`pawprints` 与 `paperdolls`，调色板 `crayon` 与
  `candy`，以及样式 `dino-figures`、`pet-figures`、`child-figures`、`kids-figures`、`kids-bands` 与
  `kids-panel`。这些是作者自行设计的图案，不承载传统含义。

该模型在视觉上是合理的，但不是机械或民族志意义上的模拟器：它不表示纱线直径、张力、织缩、经密、
纤维、纺纱、染料化学、踞腰织机的力学、各地的制作方法，也不完整区分黎族的各项技艺。

```latex
\begin{brocade}[seed=5, fit-width=\linewidth]
  \node[white] at (brocade.pane center) {Title};
\end{brocade}

\begin{tikzpicture}
  \pic[li={seed=4}, rotate=30] (f) at (0,0) {li figure=frog};
  \draw[->] (f-brocade.east) -- ++(1,0);
\end{tikzpicture}

\liband{lattice}\lidraft      % 边带及其挑花杆
\liwif{lattice}               % 及其 WIF 织谱（lattice.wif）
\librocade[seed=5, side=back] % 织物的背面
```

## 文件

| 文件 | 用途 |
| --- | --- |
| `librocade.sty` | 宏包 |
| `librocade.lua` | 织造引擎（LuaLaTeX） |
| `librocadelibrary*.code.tex` | 库 comms、computing、nano、shaders、courses、heritage 与 kids，以及可选库 caustic |
| `caustics/` | 把织物转化为焦散透镜的工具：`caustic_forge.py`、`setup_blender_scene.py`、`trace_check.py`、`Makefile` 与五个纹样（见手册附录 C） |
| `librocade-doc.tex`、`doc/` | 英文手册的源文件（以 LuaLaTeX 编译得到 `librocade-doc.pdf`） |
| `librocade-doc-zh.tex`、`doc-zh/` | 简体中文手册的源文件（以 LuaLaTeX 配合 `ctex` 编译，中文字体自动检测） |
| `CHANGELOG.md` | 各版本的更改 |
| `LICENSE`、`COMMERCIAL-LICENSE.md` | AGPL-3.0 许可证与商业许可条款 |
| `examples/librocade-cover.tex` | beamer 封面与章节幻灯片 |
| `examples/librocade-loom.tex` | 正面与背面、WIF 织谱及其组织图、使用织物颜色的 pgfplots 绘图；写出 `librocade-loom-lattice.wif` |
| `examples/librocade-pinzi.tex` | 方格与品字斜格上的椰树纹及其织谱，以及一块踞腰织机锦面的正面与背面；写出 `librocade-pinzi-lattice.wif` |
| `examples/librocade-export.tex` | 一次编译写出六种导出格式：`coconut-pinzi.wif`、`.svg`、`.png`、`.txt`、`.csv` 与 `.json` |
| `examples/librocade-v31-matte.tex` | 哑光与光泽纱线、侧边流苏、双色辫子边、海南织边与配色；写出 `hainan-matte-v31.*` 文件 |
| `examples/*.pdf` | 编译好的示例 |
| `README.md`、`README-zh.md` | 英文与中文的简要说明 |

## 安装

把 `librocade.sty`、`librocade.lua` 与 `librocadelibrary*.code.tex` 文件放在文档所在的文件夹中，
或放在本地 TeX 目录树中，例如 `texmf/tex/latex/librocade/`。本宏包需要 LaTeX 2020-10-01 或更新版本、
TikZ、`pgfopts` 与 `graphicx`；键 `colormap`、`cycle-list` 与命令 `\lipalettetopgfplots` 还需要 `pgfplots`。

织造渲染需要 LuaLaTeX。使用 pdfLaTeX 或 XeLaTeX 时，同样的设计以平滑的矢量图形绘制。

使用 `language=chinese` 时，文档本身必须能够排版中文，例如以 LuaLaTeX 配合 `ctex`；宏包不载入任何中文字体。
编译中文手册需要 `ctex` 与 `luatexja`（TeX Live 中为 `collection-langchinese` 与
`collection-langjapanese`），并自动选用找到的第一套中文字体：macOS 上为 Songti SC 与 PingFang SC，
Linux 上为 Noto CJK SC、思源（Source Han）与 Fandol，Windows 上为 SimSun 与 SimHei：

```sh
lualatex librocade-doc-zh.tex   # 运行三次；每个示例都在排版时织造，一次需要数分钟
```

## 用法

```latex
\usepackage[palette=navy]{librocade}
\lisetup{density=sparse, language=chinese}

\librocade[seed=7]                        % 一整块锦面
\librocade[seed=3018, comms-course]       % 具名样式
\librocade[seed=3, kids-panel]            % 儿童锦面
\lifigure{trex}                           % 一只霸王龙
\lifigure[fit-height=2cm]{turtle}         % 图块上的一个图案
\liband[width=12cm]{mountain}             % 一条侧边带
\lipalette{indigo}                        % 调色板色块
\lishader{field:frets}                    % 由着色器织出的色样
\licatalogue                              % 所有组件，带标签

\librocade[centre=field, field=moire]     % 由公式织出的中央图框
\librocade[warp-aspect=0.78, tie-pattern=satin] \liweavability
\librocade[heritage composition, palette=cobalt]  % 上下、左右对称的构图
```

针迹着色器返回 `(x, y)` 处那一针的颜色：

```latex
\DeclareLiShader{fig:rose}{
  local r, th = l2(x, y), atan2(y, x)
  if r > 7 * P.u * abs(cos(3 * th)) then return 0 end
  return (r < 2.5 * P.u) and 2 or 1
}
\DeclareLiFigure{rose}{\LiShade{fig:rose}}
```

新的素材只需声明一次，之后与内置组件的用法相同：

```latex
\DeclareLiPalette{glasgow}{1B2A41}{F2C14E,F78154,4D9078,B4436C,E8E1D5}
\DeclareLiFigure{key}{\draw[li thread] (0,3) circle (2.5); ...}
\DeclareLiBand[a row of hourglasses]{hourglass}{...}
\DeclareLiStyle{my cover}{palette=glasgow, lower-band=hourglass}
```

选项名称可以用连字符或空格书写（`figure-scale` 或 `figure scale`）。为早期单文件 `li-brocade.tex`
编写的文档无需修改即可使用：`\LiBrocade`、`\LiCatalogue`、`\LiDefinePalette` 与 `\LiDefineFigure`
保留为同义词。键、取值、图案与边带的名称以及日志中的信息都保持英文。

## 作者

Hasan T Abbas 与符桂英（Guiying (Sarah) Fu）王芳（Wang Fang）杨美娇（Yang Meijiao。

## 许可

版权所有 (C) 2026 Hasan T Abbas 与符桂英（Guiying (Sarah) Fu）。本作品采用 **GNU AGPLv3（`AGPL-3.0-or-later`）+ 商业双许可**（详见 `LICENSE` 与 `COMMERCIAL-LICENSE.md`）：个人使用、高校教学科研、开源项目，以及织娘使用本软件设计、织造并销售手工实物织品均完全免费；闭源商业集成需另行获取商业授权。

### 2.9 版（2026-11-30）——品字斜格（`pinzi`）踞腰织机骨架

- 新增键 `lattice=pinzi|square`（在 `loom-model=physical` 与 `structure=backstrap brocade` 下**默认启用 `pinzi`**；`loom-model=free` 与双面绣保留 `square`）。
- 在 `lattice=pinzi` 下，奇数行错开半针，使浮线、固结经纱、浮雕阴影、着色器、`stitch cs:`、织物背面回转及 WIF 1.1 导出均遵循踞腰织机的品字斜格纱线骨架；居中竖直笔画自动按 `1–2–1`（品字）排布，纹样不歪斜。
- `\lidraft` 在 `lattice=pinzi` 下自动绘制错缝品字织谱纸与蓝色计数基准线（`draft-guides=10`）。
- 在 `heritage` 库中新增椰树纹样 `coconut`，并在 `examples/librocade-pinzi.tex` 中提供方格与品字斜格对照示例（附编译后的 PDF 与 WIF 织谱）。

### 3.0 版（2026-11-30）——原生导出套件与精简手册

- 新增六种零外部依赖的原生 Lua 导出：`\liwif`（WIF 1.1）、`\lisvg`（矢量 SVG）、`\lipng`（内置 `zlib` 压缩 PNG）、`\lichart`（`.txt`/`.csv` 计数织稿）、`\lijson`（结构化 JSON）及一键导出 `\liexportall`。
- `lattice=pinzi`（品字斜格）成为默认设置。
- 精简手册结构，移除重复教程、重复组件目录与第三方 `pgfplots` 坐标轴示例。

### v3.1 更新要点（哑光手纺棉质感与织机细节）

- **哑光手纺棉纱着色器**（默认 `yarn-finish=matte`，可用 `yarn-finish=glossy` 切换回 v3.0 光泽胶囊风格），PDF / SVG / PNG 同步生效，默认物理织机浮线固结 `max-float=3`。
- **随纱线粗细与织向自适应的流苏**：新增 `fringe=sides|left|right` 与 `fringe-direction=auto|vertical|horizontal`，以及 `fringe west`/`fringe east` 锚点。
- **传统织机边缘工艺**：新增 `border=twined`、`twined-cord=true`（双色辫子边）、`selvedge=hainan`（多条彩经织边）及四款海南传世实物配色（`hainan-indigo`、`hainan-ochre`、`hainan-forest`、`hainan-festival`）。
- 详见 `CHANGELOG.md` 与 `examples/librocade-v31-matte.tex`。

### 3.1.3 版（2026-12-03）

- 文档与发布一致性：两种语言的手册均补充了 3.1 版新增的键（`yarn-finish`、`fringe=sides|left|right`、
  `fringe-direction`、`border=twined`、`twined-cord`、`selvedge=hainan` 与四款海南配色）以及新的初始值
  `max-float=3`；引擎在导出文件中报告的版本改为 3.1.3；示例及其导出文件已重新生成；英文说明中的许可条款
  改为 AGPL 与商业双许可。设计不变。

### 光学焦散（`caustics` 分支，实验性）

- 可选库 `caustic`（`\uselibrocadelibrary{caustic}`）提供黑底调色板与样式，以及把织物针格写为 JSON 的命令
  `\licausticexport`。
- 文件夹 `caustics/` 把针格转化为一块自由曲面亚克力（PMMA）透镜，以光投射出纹样：`caustic_forge.py`
  求解最优传输与透镜曲面，写出 STL 文件、滤色掩膜与场景清单；`setup_blender_scene.py` 以 Blender 与
  BlendLuxCore 渲染静帧与旋转转台动画；`trace_check.py` 以 Python 光线追踪预览透镜，无需 Blender。
  在 `caustics/` 中运行：`make trace PATTERN=patterns/li_diamond.tex`。
- 两种语言手册的附录 C 介绍其动机、光学原理、仿真、实体加工要求与命令。
