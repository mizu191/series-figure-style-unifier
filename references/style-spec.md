# 样式单规范（`style_spec.json`）

样式单是本包的核心配置：所有图稿由同一个确定性渲染函数读它画出来，所以它的字段就是
"这套系列图长什么样"的完整定义。改这里，整套图一起变。

字段都有默认值（`svgkit.py` 的 `DEFAULT_STYLE`），案例只声明一部分也合法——没声明的走默认。

## 顶层

| 键 | 类型 | 说明 |
|---|---|---|
| `style_spec_version` | string | 现为 `"1.0"` |
| `name` | string | 系列名，`series-<case_id>` |
| `palette` | object | 类别色池与背景 |
| `typography` | object | 字体族与字号层级 |
| `stroke` | object | 线宽档位（width/thin/thick） |
| `object` | object | 对象盒子几何与图标/标签摆放 |
| `canvas` | object | 画布尺寸与底色 |
| `roles` | object | 语义色：ink/muted/rule |
| `object_type_colors` | object | **权威的类型→颜色映射**；渲染、检查、复用只读这一份 |
| `icons` | object | 图标形状库：name → {id, viewBox, shapes, source, source_sha256}；可直接被下一轮渲染器读取 |
| `asset_icons` | object | 素材文件名/去扩展名 → 图标名 |
| `usage` | object | 复用说明 |

## `object_type_colors`

```json
{"device": "#2a9d8f", "sample": "#1b6ca8"}
```

"同一系列同类对象同色"的唯一裁决依据。解析优先级：样式单显式声明 > 按类型首次出现顺序
从 `palette.colors` 取尚未占用的槽位。复用时先保留完整旧映射（含本轮未出现的类型），再为
全部新增类型一次性分配未占用槽位；类型数超过色槽数时按确定性顺序循环复用，并写回
`object_type_colors`，保证下一张图可复现。

## `typography`

```json
{"family": "DejaVu Sans",
 "levels": {"figure_title": 15, "panel_label": 13, "node_label": 11,
            "legend": 9.5, "caption": 9},
 "weight": {"figure_title": "bold", "panel_label": "bold"}}
```

`levels` 是字号层级：画图时只允许出现这里列出的字号，不写裸数字。于是"各图字号集合一致"
是构造出来的。

## `stroke` / `object` / `canvas`

长度单位一律是 SVG 用户单位（等同 px）。

```json
{"stroke": {"width": 1.4, "thin": 0.9, "thick": 2.0},
 "object": {"box_width": 132, "box_height": 84, "radius": 12,
            "gap_x": 44, "gap_y": 70, "margin": 34,
            "icon_size_ratio": 0.44, "icon_cy_ratio": 0.40,
            "label_baseline_ratio": 0.82},
 "canvas": {"width": 760, "height": 420, "padding": 34, "background": "#ffffff"}}
```

## `icons` 与 `asset_icons`

- **素材直通**：给定素材 SVG 的几何原样转写，只把 paint 换成 `currentColor`、描边宽度归一为
  系列线宽，`source_sha256` 记下用的是哪一版素材。图里画的就是给定素材本身，所以"用了哪个
  素材"是可证的。
- `asset_icons` 的键同时接受"文件名"与"去扩展名 stem"两种拼法，检查时视为同一个素材。

## 复用它

把本文件放到新案例的 `style`（或 `case.json` 的 `style`/`style_file` 指向本文件），
渲染器自动读它。新增图稿沿用同一 `object_type_colors` / `typography` / `stroke` /
`canvas` / `asset_icons`。`icons` 内嵌了几何定义，旧素材文件未复制到新目录时仍可生成同一
`<use>` 图标；旧映射与休眠类型不会被重置。已用上一轮交付配置驱动新增图做过端到端回归。

## 不合规写法（会被检查抓到）

| 写法 | 为什么不行 |
|---|---|
| 单张 SVG 手写 `fill="#abc"` 而不改样式单 | 跨图配色集合比对会红，且该色不在样式单里 |
| 直接给元素写 `font-size="16"` | 字号集合跨图比对会红（16 不在层级里） |
| 给某张图单独设 `viewBox` | 画布一致性会红 |
| 对象指定了素材但映射表里没有 | `asset_not_mapped`，拒绝用别的图标顶替 |
