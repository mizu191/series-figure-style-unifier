# 检查清单与阈值依据（`series_check.py`）

`series_check.py` 从**落盘的产物**反抽实测值后逐条核对。这份文档写清
每条检查**查什么、怎么查、阈值为什么是这个数、不过怎么办**。

阈值集中在 `scripts/series_check.py` 顶部的 `TH` 字典，改阈值要同步改这里。

---

## 一、输入与样式单

| 检查 | 查什么 | 怎么查 | 不过怎么办 |
|---|---|---|---|
| `input_read` | 输入是否真读到 | `input_report.json` 里每张图有 path+sha256；为空即失败 | 输入目录传错了 |
| `task_recorded` | task.md 读没读到 | 读到记 path+sha256+字符数；没读到记"找过哪些名字" | 软伤。不假装读过 |
| `style_spec_present` | 样式单是否成形 | 必须同时有配色表、字号层级、对象尺寸 | 案例没给样式单时走内置默认，并记 `style_spec_absent` |
| `style_spec_documented` | 配置**写没写清**怎么复用（只查文书） | 必须有 `usage.how_to_reuse` / `how_to_add_one_figure` / `stable_entry_points` | 补 `usage` 段。**注意：这条不证明配置真的好用** —— 下面那条才证明 |
| `style_spec_reproduces_palette` | 交付的配置**真的**能复现本系列配色 | 拿落盘的 `style_spec.json` 当唯一样式来源，渲染一张含本系列全部 `object_type` 的**新图**，从新图反抽每个类型实际用的色，逐项与本系列各图实测色比对 | 把观察到的类型色共识写进样式单的 `object_type_colors`（`series_prep.py` 已自动做） |
| `type_colour_matches_declared_map` | 图上实际色 == 样式单**声明**的映射 | 逐类型比对 `style_spec.object_type_colors` 与图上实测填充色 | 这一条补 `type_colour_consistent` 的盲区：全系列**一起**把两个类型换色时，图间仍自洽，只有这条会红 |
| `renderers_probed` | 环境有哪些栅格化后端 | 探测 cairosvg / rsvg / inkscape / 内置 | 结果写进 result，决定 PNG 走哪条路，并进 `degradations` |

## 二、产物存在与可读

| 检查 | 查什么 | 怎么查 |
|---|---|---|
| `figures_exist` | 每张图 SVG 落盘且非空 | 逐图报字节数 |
| `figures_readable` | 能读回来 | 失败时点名图名与原因 |
| `svg_text_preserved` | 文字没被转成路径 | 每张图的 `<text>` 数必须 > 0 |
| `png_preview_present` | 有真实像素 | 每张图 PNG 字节 > 0（软伤；无栅格化后端时记 skip） |

## 三、跨图一致性（核心）

**全部基于落盘产物的实测值；判据是结构一致（声明色池/层级/档位 + 同类同角色一致），
不是要求各图长得一模一样 —— 合法子集（某图少一类对象/少一个角色）不算不一致。**

| 检查 | 判据 | 报出来时的样子 |
|---|---|---|
| `palette_consistent` | 每张图的对象填充色都来自样式单调色板或声明的类型色（允许合法子集；文字填充不计入） | 列出允许色池、本图颜色与越界色 |
| `type_colour_consistent` | 同一 `object_type` 在每张图里同色 | 「对象类型 device 在不同图里颜色不同：`['series_a']` 里是 `#2a9d8f`，而 `['series_b']` 里是 `#1b6ca8`」 |
| `font_sizes_consistent` | 每张图的字号都取自样式单声明的层级；同名角色（图题/节点标签/图注等）跨图字号一致（允许某张图没有某个角色） | 「图 series_b 使用了样式单未声明的字号 `[16.0]`」 |
| `font_family_consistent` | 页面文字的字体族只有一种（图标素材内部自带字体不计） | 列出全部字体族与按图分布 |
| `stroke_widths_consistent` | 每张图的线宽都取自样式单声明的档位（允许合法子集；同类对象线宽由 C7 单独核） | 列出该图越界线宽与允许档位 |
| `canvas_consistent` | 保留横版/竖版/方形方向；同一方向组内尺寸与参考画布（多数输出图；并列时优先样式单声明）相差不超过 10% | 分方向列出参考画布与偏差原因 |
| `object_rendering_consistent` | 同类对象的形状类别/描边色/线宽一致；尺寸与长宽比作为布局信息保留，不强行统一 | 列出每种画法变体及其出现在哪些图 |
| `icon_consistent` | 同一素材在系列里必用同一图标 | 列出素材与它的多个图标 |
| `figure_matches_style_spec` | 每张图实测的字号/配色/线宽/字体都落在样式单声明的取值上 | 「图 series_b 的 font_sizes_not_in_spec 超出样式单：实测 `[16.0]`，样式单声明 `[9.0, 9.5, 11.0, 13.0, 15.0]`」 |
| `png_palette_matches_spec` | 图上用到的每个类别色在真实像素里**真的出现** | 「对象类型 device 在图 series_b 的 SVG 里画的是 #2a9d8f，但在该图的真实像素里只找到 0 个像素（阈值 5）」 |

**关于 `figure_matches_style_spec` 的判据**：比较对象是样式单里声明的
**颜色字面量全集**（类别色 + `object_type_colors` 的值 + `roles` 里的墨色/灰 +
背景 + 连接线色）与**线宽档位全集**（对象描边 + 细/粗 + 连接线 + 图标自带的
`stroke-width`）。不是只比类别色 —— 否则"用了样式单自己声明的墨色"会被误报成越界。
图标（`<use>` 展开自给定素材）内部的原始文字不计入字号/字体核对（素材文字卫生）。

**关于 `palette_consistent` 与 `png_palette_matches_spec` 的分工**：
前者比"各图 SVG 里的对象填充色是否都来自声明色池"（允许合法子集；文字填充不计），
后者比"SVG 里写的类别色在 PNG 上是否真被画出来"。两者都不能少 ——
前者拦"第 2 张用了色池之外的色"，后者拦"写了但没画出来"；"同类同色"由
`type_colour_consistent` 与 `type_colour_matches_declared_map` 负责。

## 四、对象与素材

| 检查 | 查什么 | 判据 |
|---|---|---|
| `objects_match_plan` | 图上每个对象（`data-node-id` / `data-object-type` / `data-label` / `data-asset-id`）与计划一一对应 | 空字符串与"没有素材"归一为 None 再比；原图 `data-node-id` 不被内部序号替换 |
| `links_match_plan` | 输入可确认的连接关系与箭头方向是否保留 | 端点必须落在不同对象上才识别为连接；从落盘 SVG 回读 `data-link-from/to` 与箭头；无连接时 skip |
| `asset_count_matches_declared` | 案例声明几个**本轮新增素材**就应给几个、用几个 | `n_usable == required` **且** `n_used == required`；旧样式内嵌图标不计入新素材数；案例没声明时记 **skip** |
| `every_asset_used` | 本轮每个显式素材文件都在图里出现 | 文件名与去扩展名写法视为同一个素材；本轮无素材文件时 skip，不检查休眠继承图标 |
| `asset_mapping_reusable` | 素材对应关系落在配置里 | `style_spec.asset_icons` 非空，且 `asset_map.json` 有可复用的键说明 |

## 五、保留项

| 检查 | 查什么 | 判据 |
|---|---|---|
| `invariants_preserved` | 从输入图读出的每一项保留项在生成图里仍成立 | 图题/面板号逐字；定量值要求数值与单位**在同一条文字里同时出现**；编号逐字；对象计数逐值；画布方向一致 |
| `existing_text_preserved` | 参考图里已有的每一段文字都在生成图里 | 按整张图文字节点空白归一化后拼接做子串比对（容忍换行拆成多个 `<text>`），仍逐字不删不改 |

保留项的**范围**：案例声明的（`where` 以 `case.json` 开头）算全系列级约束，
从某张图量出来的绑到那一位。

抽取规则（`series_ingest.extract_invariants`）：

- **图题**：字号最大的那一段文字
- **面板号**：形如 `(a)` / `A` / `b` 的短标签
- **编号**：`Fig. 3` / `Figure 2a` / `Table 1` / `Panel B` / `图3` / `表2`
- **定量值**：数字 + 单位（`°C` `℃` `K` `%` `min` `h` `s` `µL` `mL` `µM` `mM`
  `nM` `rpm` `×g` `mg/mL` `U/mL` `V` `Hz` `nm` `mm` `Da` `bp` 等）
- **对象计数 / 形状签名**：按 `class="node node-<type>"` 分组统计
  （只数**实心对象主体**，图标 `<use>` 展开出的内部图元与连接线不算，
  否则一个对象会被数成好几遍）
- **画布方向**：宽高比 > 1.08 记 landscape、< 0.92 记 portrait、否则 square

**只抽能从图上客观读出来的项。** 不抽形容词、不抽观点句、不猜意图。

## 六、可读性与质量

| 检查 | 阈值 | 依据 |
|---|---|---|
| `text_inside_canvas` | 文字 bbox 在画布内，容差 5% | 文字 bbox 是**估算**的（±5%），所以给 5% 容差；超出记软伤 |
| `no_label_overlap` | 两两重叠率 ≤ **30%** | 重叠率 = 交面积 / 较小者面积。30% 是"看起来还分得开"的经验上限；超过就该改布局而不是缩字号 |
| `min_font_size` | ≥ **6.0** | 投稿图常见下限（正文 6–8 pt）；低于 6 打印后不可读 |
| `ink_in_figures` | 非背景像素占比 ≥ **0.3%** | 这是"图不是空白"的下限。实测正常图在 5%–20%，空白图 < 0.01%，两个数量级的间隙，阈值放在中间很安全 |
| `colourblind_distinct` | 三型色觉障碍模拟后两两 **ΔE76 ≥ 8** 且灰度 **\|ΔL*\| ≥ 6** | ΔE76 ≥ 8 是"肉眼可辨"的常用门槛；灰度要求来自"黑白打印也要分得开"。两者同时要求 —— 内置 `verified8` 实测最差 **ΔE76 = 18.24**、**灰度最小明度差 \|ΔL*\| = 8.91**（复算：`python scripts/palette_select.py --check "#468916,#9e20c8,#41514e,#582e0e,#f954a7,#b8af7d,#22262b,#f1bcbc"`） |
| `text_sanity` | 无 U+FFFD、无连写标点、无 None/nan 占位串 | 防编码事故与占位符漏出 |

色觉障碍模拟用 Viénot–Brettel–Mollon (1999) 在线性 RGB 上的 LMS 投影，
三型各一个 3×3 矩阵，实现在 `series_kit.simulate_cvd`。

## 七、诚实性

| 检查 | 查什么 |
|---|---|
| `checks_have_measurements` | **每条**检查都必须带 `measured`。空断言的检查等于没检查 |
| `status_matches_artifacts` | `drawn.json` 里记的产物 sha256 必须等于磁盘上的文件 |

另外：

- **skip ≠ pass**：`checks.record` 与 `checks.skip` 分开记，skip 条目
  `hard=False` 且带 `skipped=True`，不计入通过数。
- **零命中不算成功**：要求没被真正执行时状态必须是"未执行/不适用"。
  例如案例没声明素材数量时，`asset_count_matches_declared` 记 skip，
  不记 pass。
- **状态来自检查**：`status = blocked`（有硬伤）/ `partial`（只有软伤）/ `ok`。
  有硬伤时 rc=2，**但产物照样全部落盘** —— 留一个"看不出崩过"的结果文件更糟。

## 阈值为什么集中在一处

`TH` 字典是唯一真源，`SKILL.md` 里提到的数字由 `tests/check_skill_md.py`
自动与它对齐 —— 改了阈值忘了改文档会被自检抓出来。
