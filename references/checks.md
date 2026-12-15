# 检查清单与判据（`run.py` 内置）

`run.py` 从**落盘的产物**反抽实测值后逐条核对，输出 `verification.json`：每条检查都带
`measured` 实测值；`skip` 与 `pass` 分开记，`skip` 不计入通过数。`status` 由检查结果决定：
有硬伤 = `blocked`，只有软伤 = `partial`，全过 = `ok`。

## 一、产物存在与可读

| 检查 | 判据 |
|---|---|
| `figures_exist` | 每张图 SVG 落盘且非空（逐图报字节数） |
| `figures_readable` | 能读回且根是 `<svg>`；失败点名文件 |
| `svg_text_preserved` | 每张图的 `<text>` 数 > 0（文字没被转成路径） |
| `png_preview_present` | 每张图 PNG 字节 > 0（软伤；无栅格化后端时如实记） |

## 二、跨图一致性（核心）

全部是"实测值两两比对"，不是读声明。

| 检查 | 判据 |
|---|---|
| `palette_consistent` | 各图填充色集合完全相同（排除背景白） |
| `type_colour_consistent` | 同一 `object_type` 在每张图里同色 |
| `font_sizes_consistent` | 各图字号集合完全相同 |
| `font_family_consistent` | 字体族只有一种 |
| `stroke_widths_consistent` | 各图线宽集合相同，且都在样式单声明的档位里 |
| `canvas_consistent` | 画布尺寸完全相同 |
| `figure_matches_style_spec` | 每张图实测的字号/线宽/字体都落在样式单声明的取值上 |

关键点：`palette_consistent` 比的是各图 SVG 里出现的填充色集合；`figure_matches_style_spec`
比的是图上取值与样式单声明的子集关系（不是只比类别色——否则样式单自己声明的墨色会被误报）。

## 三、对象与素材

| 检查 | 判据 |
|---|---|
| `objects_match_plan` | 图上对象的 `data-node-id` 与 `case.json:objects` 声明一一对应 |
| `asset_count_matches_declared` | 案例声明几个素材就应给几个、用几个；`n_usable == required` 且 `n_used == required`；案例没声明时记 **skip**（零命中不算成功） |
| `every_asset_used` | 每个给定素材都在图里出现（文件名与去扩展名视为同一素材） |
| `asset_mapping_reusable` | `style_spec.asset_icons` 非空，且 `asset_map.json` 有可复用的键说明 |

## 四、保留项

| 检查 | 判据 |
|---|---|
| `invariants_preserved` | 案例 `preserve` 声明的定量值/文字在图里原样出现 |
| `existing_text_preserved` | 参考图里已有的每一段文字在生成图里逐字保留（不是"意思对"） |
| `measures_preserved` | 从图稿原文抽出的"数字+单位"在同一条文字里同时出现 |
| `object_count_changed` | 每张图按 `object_type` 分组统计的个数保持不变 |
| `orientation_changed` | 画布方向（宽高比 >1.08 landscape / <0.92 portrait / 否则 square）不变 |

保留项只抽**客观可读**的项：图题、面板号、编号、定量值、对象计数、画布方向。不抽形容词、
不抽观点句、不猜意图。

## 五、诚实性

- 每条检查都带 `measured` 实测值；空断言的检查等于没检查。
- `skip ≠ pass`：skip 条目不计入通过数，且带 `skipped` 语义（不适用）。
- `status` 来自检查结果，不是人工声明；有硬伤时产物照样全部落盘。
