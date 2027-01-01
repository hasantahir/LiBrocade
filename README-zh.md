# librocade

`librocade` 在 LaTeX 中绘制黎锦。黎锦是海南黎族的花纹织物，织物上的人、蛙、鹿、鸟都是数着经纬线织出来的，
所以每个设计都落在格子上。宏包的做法相同：把图案一针一针放到格子上，再逐线画出织物。使用它不需要懂得织造。

当前版本为 4.0.0（2027 年 1 月 1 日），中英文手册的 PDF 见[发布页面](https://github.com/hasantahir/LiBrocade/releases)。English: [README.md](README.md)。

![librocade 绘制的三块织物：山形两侧相向的孔雀，光学与天线题材的四个图案，以及两只恐龙和一枚恐龙蛋](doc/images/readme-cloths.jpg)

![用 `\liviews` 以三种方式显示的同一块锦面：带比例尺的整块锦面、放大四倍的局部，以及悬垂的褶皱](doc/images/readme-views.jpg)

## 前言

我在巴基斯坦的木尔坦长大。那座城市在当地以蓝陶闻名，尽管中亚也自有理由主张这门手艺的起源。蓝陶的花纹随处可见：清真寺上、明信片上、店铺里。我就生活在这些花纹中间，是它们训练了我的眼睛。从那以后，看到地毯和织物，我总会留意其中的设计。

2023 年秋天，我来到海南陵水，为电子科技大学格拉斯哥学院授课，又遇到了一个让花纹走上街头的地方。黎锦的几何纹样出现在路牌上，也出现在当地的咖啡馆里，一眼就吸引了我。不久我了解到，黎族传统的纺、染、织、绣技艺已被联合国教科文组织列为非物质文化遗产。我的中文很有限，也没有纺织方面的背景。我手边有的是 LaTeX、TikZ，以及通信系统与程序设计课程的讲稿。于是我开始用代码绘制这些纹样，放进幻灯片里，希望借此吸引学生。

到了 2026 年，这个尝试早已不限于幻灯片。只把花纹画出来已经不够，我想弄懂这门手艺。于是，在无人引荐的情况下，我开始主动联系陵水一带的黎锦手艺人。对他们来说，我是个外国人，也是网上来的陌生人。他们完全可以不理会我，却向我敞开了大门。最初的见面全靠翻译软件，却变成了长达数小时的交谈。

这个项目能一步步走到今天，靠的是他们的意见。他们提出修改建议，让我看到他们怎样画图稿、怎样读图稿，也会告诉我哪些设计不好织。更重要的是，他们始终让这门技艺的精髓得以体现，而不只是织物的外观。`LiBrocade` 做得对的地方，很多都要归功于他们，我由衷感谢。

我也从朋友 Guo 那里得到许多启发。这位朋友记录那些鲜为人知、在主流媒体上很少见到的中国传统，并总是慷慨地解答我的许多问题。

关于所用的工具，我也想坦诚说明。没有生成式人工智能的突破性进展，就不会有这个项目。这些进展改变的不只是教育，还有我们看待和使用计算机的方式。

`LiBrocade` 是一份感激的致敬，献给热情好客的海南人民。它为分享他们的手艺而作，也希望有条理地帮助这门手艺保存下去。我愿意继续完善它，希望它能成为手艺人设计时的辅助工具，同时也为推广这门技艺出一份力。

Hasan T Abbas  
2026 年 12 月

*本前言为 Hasan T Abbas 的个人文字，不代表其他作者。*

## 快速入门

```latex
\documentclass[border=4mm]{standalone}
\usepackage{librocade}
\begin{document}
\librocade[seed=21, palette=gilt, symmetry=both, fringe=both,
  figure-sequence={peacock, hill, peacock}, figures=3]
\end{document}
```

用 `lualatex` 编译。换一个 `seed`（种子）就得到另一块织物，同一个种子总是给出同一块。
去掉 `figure-sequence`，图案也由种子选择。

日常使用的命令有这些：

| 命令 | 作用 |
| --- | --- |
| `\librocade[...]` | 绘制一整块织物 |
| `\lifigure[...]{frog}` | 绘制单个图案 |
| `\liband[...]{wave}` | 绘制一条花纹边带 |
| `\lipalette{jade}` | 显示一套配色 |
| `\lisetup{...}` | 为其后的内容设定选项 |

## 安装

把 `librocade.sty`、`librocade.lua` 与各个 `librocadelibrary*.code.tex` 文件放在文档旁边，
或放进 `texmf/tex/latex/librocade/`。宏包需要 2020 年 10 月或更新的 LaTeX，以及 TikZ 与 `pgfopts`。

使用 LuaLaTeX 时逐线绘制织物。用 pdfLaTeX 或 XeLaTeX 也能编译同一份文档，但图案是平滑的形状，也不能导出文件。

## 第 4 版的变化

- **图案按砖格绘制。** 黎族织者把设计画在品字格纸上，格子像砖块那样逐行错开。品字格现在是初始的格子，
  所有图案和边带都为它一块砖一块砖地重新画过。
- **大小保持均衡。** 无论 `grid`（针格）和 `density`（疏密）取什么值，图案的高度都约为侧边带的两倍半。
  用 `proportions=free` 可以自己设定高度。
- **默认只出现有记载的黎族图案。** 我们自创的图案在写出名称时才会使用。
- **织物可以任意加长。** `length` 会重复图案行。用 `loom-width` 给出织机的宽度后，
  如果织物更宽，会报告应分成几条来织。
- **图案可以连锁。** `centre=interlock` 让图案共用轮廓线并布满中央图框，许多黎锦就是这样织的。
- **手册重新编写**，并根据文献说明传统纹样的含义。

因此，织物的样子与 3.6 版不同。要让旧文档保持原样，请使用 `\usepackage[compatibility=3.6]{librocade}`。

## 图案

初始图案是十二个有记载的黎族类型，包括蛙纹、人形纹、鹿纹和榕树纹。`heritage` 库参照近年织造的黎锦，
又增加了九个。它们都由我们自行绘制，没有复制任何织者的图稿或织物，手册附录记录了每个图案的依据。

其他库把同样的做法用于别的题材：`comms`、`computing` 与 `nano` 是工程题材，`kids` 是儿童题材，
`shaders` 是以公式写成的花纹，`courses` 用于课程幻灯片。您可以用几行 TikZ 代码（`\DeclareLiFigure`）
或一张图稿（`\DeclareLiChartFigure`）添加自己的图案。

## 从纸面到织机

- **设计检查。** 每块锦面都按手艺人评审中得出的规则测量，例如图案要足够大、不能互相碰到。
  问题连同修改办法写入日志。设为 `design-check=strict` 时，有问题的锦面只画成平面图纸，也不能导出。
- **图纸与织造手册。** `\lidraft` 绘制织者用的图纸。`\libooklet` 生成织造手册，逐纬给出计数说明和打勾的方框，
  并列出要准备的线，可以是彩色或黑白。`\lipaper` 打印空白的品字格纸或田字格纸。
- **文件。** `\liexportall` 把设计写成织造软件使用的 WIF（另有一份供 AdaCAD 使用），
  以及 SVG、PNG、文本、CSV 与 JSON。
- **配方与手机上的设计。** `\lirecipe` 保存一块织物背后的选择，`\librocade[recipe=...]` 再次织出它。
  `\liimport` 读入在微信小程序“织锦小工坊”中绘制的图案。
- **请织者评审。** `\liactualsize` 按实际大小打印织物的一部分，`\lireviewsheet` 把它放在织好的试样旁，
  并附上需要勾选的问题。

宏包中的织机是用于作图的模型。它对浮线和挑花杆的估计有助于审阅设计，织物能否织成仍要由织者判断。

## 示例

源文件位于 [`examples/`](examples)。在该文件夹中运行 `make` 即可编译，运行 `make png` 生成 PNG（需要 Poppler）。

| 示例 | 内容 |
| --- | --- |
| `librocade-heritage` | 哈方言筒裙面，孔雀相向而立 |
| `librocade-interlock` | 连锁图案 |
| `librocade-kids`、`-kids-belt` | 锦面上的恐龙，以及 32 厘米长的恐龙腰带 |
| `librocade-nano` | 天线、向日葵与波带片 |
| `librocade-cover` | beamer 幻灯片封面 |
| `librocade-belt` | 纵向织造的腰带与转向的织谱 |
| `librocade-pinzi`、`-loom`、`-weaver-180` | 格子、织谱与 180 列宽的图纸 |
| `librocade-yarn`、`-v31-matte` | 纱线的画法 |
| `librocade-export` | 全部导出格式 |
| `librocade-design` | 来自小程序的设计，以三种方式织出 |
| `librocade-loom-paper`、`-loom-paper-zh` | 对称性报告、织造手册与品字格纸 |
| `librocade-booklet-guide`、`-booklet-guide-zh` | 织造手册的阅读说明单 |
| `librocade-review`、`-review-zh` | 实际大小的织物，以及评审表 |

名称以 `-zh` 结尾的是中文版。

## 文档

- 手册的中文版是 `librocade-doc-zh.tex`，英文版是 `librocade-doc.tex`，用 LuaLaTeX 编译三次。
- [CHANGELOG.md](CHANGELOG.md) 列出 2.9 版以来各版本的改动（英文）。
- 宏包的检验程序位于 [`tests/`](tests)，在仓库根目录下运行，命令写在每个文件的开头。

## 作者

Hasan T Abbas、符桂英（Guiying (Sarah) Fu）、王芳（Wang Fang）、杨美娇（Yang Meijiao）、唐劭岩（Tang Shaoyan）。

## 许可

版权所有 (C) 2026 Hasan T Abbas。

许可咨询：Hasan T Abbas，[Hasan.Abbas@glasgow.ac.uk](mailto:Hasan.Abbas@glasgow.ac.uk)。

本作品采用双许可（SPDX：`AGPL-3.0-or-later OR LicenseRef-Commercial`）：GNU Affero 通用公共许可证第 3 版或更新版本
（[LICENSE](LICENSE)），涵盖个人使用、教学科研、开源项目，以及使用本软件设计、织造并销售手工织品的手艺人；
闭源与专有产品须取得商业许可（[COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md)）。
