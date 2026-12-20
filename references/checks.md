# 检查清单与判据（`run.py` 内置）

`run.py` 从**落盘的产物**反抽实测值后逐条核对，输出 `verification.json`：每条检查都带
`measured` 实测值；`skip` 与 `pass` 分开记，`skip` 不计入通过数。`status` 由检查结果决定：
有硬伤 = `blocked`，只有软伤 = `partial`，全过 = `ok`。有硬伤时产物照样全部落盘。

## 一、输入与样式单（诚实地读没读到）

| 检查 | 判据 |
|---|---|
| `input_read` | 每张输入图都有 path + sha256（真读到了） |
| `task_recorded` | task.md 读没读到（记 path + sha256 + 字符数；没读到记 skip，不假装读过） |
| `style_spec_present` | 样式单同时有 palette / typography / object |
| `style_spec_documented` | 有 `usage.how_to_reuse` / `how_to_add_one_figure`（配置写清了怎么复用） |
| `renderers_probed` | 记录本次 PNG 走的是哪个栅格化后端（cairosvg / 内置回退） |

## 二、产物存在与可读

| 检查 | 判据 |
|---|---|
| `figures_exist` | 每张图 SVG 落盘且非空（逐图报字节数） |
| `figures_readable` | 能读回且根是 `<svg>`；失败点名文件 |
| `svg_text_preserved` | 每张图的 `<text>` 数 > 0（文字没被转成路径） |
| `png_preview_present` | 每张图 PNG 字节 > 0（软伤；无栅格化后端时如实记） |

## 三、跨图一致性（核心）

全部是"实测值两两比对"，不是读声明。

| 检查 | 判据 |
|---|---|
| `palette_consistent` | 各图填充色集合完全相同（排除背景白） |
| `type_colour_consistent` | 同一 `object_type` 在每张图里同色 |
| `font_sizes_consistent` | 各图字号集合完全相同 |
| `font_family_consistent` | 字体族只有一种 |
| `stroke_widths_consistent` | 各图线宽集合相同，且都在样式单声明的档位里 |
| `canvas_consistent` | 画布尺寸完全相同（按朝向分组比较；竖版与横版不互相误报） |
| `figure_matches_style_spec` | 每张图实测的字号/字体族/颜色/线宽都落在样式单声明的取值上 |
| `type_colour_matches_declared_map` | 图上实际色 == 样式单声明的 `object_type_colors`（补"全系列一起换色"的盲区） |
| `style_spec_reproduces_palette` | 样式单声明的类型色 == 各图实测共识色（交付的配置真的能复现本系列） |
| `object_rendering_consistent` | 同类对象的形状签名/描边色/线宽一致（主体已标准化为样式单矩形） |
| `icon_consistent` | 同一素材在系列里必用同一 `<use href="#icon-…">` |
| `png_palette_matches_spec` | 每个类别色在真实 PNG 像素里真的出现（阈值 5 像素） |

关键点：`palette_consistent` 比的是各图 SVG 里出现的填充色集合；`figure_matches_style_spec`
比的是图上取值与样式单声明的子集关系（不是只比类别色——否则样式单自己声明的墨色会被误报）。

## 四、对象与素材

| 检查 | 判据 |
|---|---|
| `objects_match_plan` | 图上对象的 `data-node-id` 与 `case.json:objects` 声明一一对应 |
| `asset_count_matches_declared` | 案例声明几个素材就应给几个、用几个；`n_usable == required` 且 `n_used == required`；案例没声明时记 **skip**（零命中不算成功） |
| `every_asset_used` | 每个给定素材都在图里出现（文件名与去扩展名视为同一素材） |
| `asset_mapping_reusable` | `style_spec.asset_icons` 非空，且 `asset_map.json` 有可复用的键说明 |

## 五、保留项

| 检查 | 判据 |
|---|---|
| `invariants_preserved` | 案例 `preserve` 声明的定量值/文字在图里原样出现 |
| `existing_text_preserved` | 参考图里已有的每一段文字在生成图里逐字保留（不是"意思对"） |
| `measures_preserved` | 从图稿原文抽出的"数字+单位"在同一条文字里同时出现 |
| `object_counts_preserved` | 每张图按 `object_type` 分组统计的个数保持不变 |
| `orientation_preserved` | 画布方向（宽高比 >1.08 landscape / <0.92 portrait / 否则 square）不变 |

保留项只抽**客观可读**的项：图题、面板号、编号、定量值、对象计数、画布方向。不抽形容词、
不抽观点句、不猜意图。连线（link/edge）的几何与箭头、节点内多行标签、图外注释文字均逐字保留。

## 六、可读性与质量（软伤）

| 检查 | 阈值 | 依据 |
|---|---|---|
| `min_font_size` | ≥ 6.0 | 投稿图常见下限（正文 6–8 pt），低于 6 打印后不可读 |
| `text_inside_canvas` | 文字估算 bbox 在画布内，容差 5% | bbox 是估算（±5%），故给 5% 容差 |
| `no_label_overlap` | 两两重叠率 ≤ 30% | 重叠率 = 交面积 / 较小者面积 |
| `colourblind_distinct` | 三型色觉模拟后两两 ΔE76 ≥ 8 且灰度 \|ΔL*\| ≥ 6 | Viénot–Brettel–Mollon (1999) LMS 投影 |
| `text_sanity` | 无 U+FFFD、无 None/nan 占位串、无连写标点 | 防编码事故与占位符漏出 |

## 七、诚实性

- 每条检查都带 `measured` 实测值（`checks_have_measurements` 自证；空断言的检查等于没检查）。
- `skip ≠ pass`：skip 条目不计入通过数，且带不适用语义。
- `status` 来自检查结果，不是人工声明；有硬伤时产物照样全部落盘。
- 脚本意外异常时兜底写全 `result.json`（`status=input_error` 并记录错误），绝不留下空输出。
