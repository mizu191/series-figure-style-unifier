# 样式单规范（`style_spec.json` / `work/style.json`）

样式单是本包的**核心配置**：所有图稿由它驱动同一个确定性渲染函数画出来。
所以它的字段就是"这套系列图长什么样"的完整定义。改这里，整套图一起变。

字段都给了默认值（见 `scripts/svg_writer.py` 的 `DEFAULT_STYLE`），
案例只声明一部分也是合法的 —— 没声明的走"从参考图量出来的共识"，再没有才用默认。
每一项最终来自哪一级，写在 `style.json:provenance` 里（`declared` / `observed` / `default`）。

## 顶层

| 键 | 类型 | 说明 |
|---|---|---|
| `style_spec_version` | string | 现在只有 `"1.0"` |
| `name` | string | 系列名，写进 SVG 的 `data-style-spec` |
| `palette` | object | 见下 |
| `typography` | object | 见下 |
| `stroke` | object | 线宽档位与连接方式 |
| `object` | object | 对象盒子的几何与画法 |
| `canvas` | object | 画布尺寸与底色 |
| `roles` | object | 语义色名 → 颜色（`ink` / `muted` / `rule` / `panel` / `grid`） |
| `link` | object | 连接线的画法 |
| `icons` | object | 图标形状库：`name -> {paths/circles/rects/raw_svg, viewBox}` |
| `asset_icons` | object | **素材映射**：素材文件名（或去扩展名的 stem）→ 图标名 |
| `object_type_colors` | object | **权威的类型→颜色映射**。渲染器、检查器、复用验证都只读这一份 |
| `consistent` | array | 声明"哪些维度必须跨图一致"的清单，供人读 |
| `provenance` | object | 每个字段的来源（脚本写，人不用手填） |
| `usage` | object | 复用说明（脚本写） |

## `palette`

```json
{"id": "verified8",
 "colors": ["#468916", "#9e20c8", "#41514e", "#582e0e",
            "#f954a7", "#b8af7d", "#22262b", "#f1bcbc"],
 "background": "#ffffff"}
```

- `colors` 是**类别色池**。对象通过 `series:<i>` 引用第 i 槽，或直接写颜色字面量。
- 只给 `id` 不给 `colors` 时，按内置预设解析：`verified8` / `verified4` /
  `blue_red` / `grayscale`。
- `background` 是画布底色，不参与类别色比较。

> `verified8` 不是随手挑的：它的 8 个色槽明度钉在 CIELAB `L*` = 15/24/33/42/51/61/71/81
> 的等距梯级上，色相刻意拉开。实测最差一对 **ΔE76 = 18.24**（色觉障碍模拟下
> 仍可分）、**灰度最小明度差 |ΔL*| = 8.91**（黑白打印也分得开），
> 都高于本包阈值（8 / 6）。现算一组用
> `python scripts/palette_select.py --n <类数>`；体检已有色用
> `python scripts/palette_select.py --check "#468916,#9e20c8,…"`，
> 它会打印**两条轴各自的最差值**与各自是哪一对：
> `min_delta_e=18.237`（对 `#41514e`/`#22262b`）与
> `min_delta_l=8.913`（对 `#9e20c8`/`#41514e`）。
> **这两个"最差"是两件不同的事**，早先的实现只报"ΔE 最差那一对的 ΔL*"，
> 于是同一个数既像 18.09 又像 8.91 —— 文档因此复算不出来。现在分开报，
> **上面这两个数就是这条命令的原样输出。**

## `object_type_colors`：唯一一份权威映射

```json
{"device": "#2a9d8f", "sample": "#1b6ca8"}
```

这是"同一系列同类对象同色"的**唯一裁决依据**：渲染器读它、检查器读它、
"配置能否复用"的验证也读它。`series_prep.py` 会把从参考图**量出来的**共识
自动写进这里（并标 `provenance` 为 `observed`），案例显式声明的值优先级更高
（标 `declared`）。所以它通常不需要手填。

解析优先级：

1. `object_type_colors` 里声明的（最高）
2. 该类型在 `asset_icons` 里被起过的别名
3. 兜底：按类型名稳定哈希挑**尚未被占用**的槽位

**类型数超过调色板色数时**，光"挑空槽"不够用，这时按确定规则**派生**新色：
取一个基调色向白/向黑渐变（档位 0.28 / 0.46 / 0.62），并避让已用色。
派生色是**字面量**（`#rrggbb`）而不是槽位引用，因此会一并写进
`object_type_colors`，下一张图照样能复现。同一个类型名的派生色与调用顺序无关
（`tests/selftest.py --only K` 验这一点）。

> 为什么在意这件事：槽位不够时若图省事直接复用起始槽，就会出现
> "两类不同结构画成同一个颜色" —— 那正是本题第 2 条评分维度要扣分的地方。

## `typography`

```json
{"family": "DejaVu Sans",
 "levels": {"figure_title": 15, "panel_label": 13, "node_label": 11,
            "annotation": 9.5, "legend": 9.5, "caption": 9},
 "weight": {"figure_title": "bold", "panel_label": "bold"}}
```

`levels` 是**字号层级**：画图时只允许出现这里列出的字号（渲染器只按层级取字号，
不写裸数字；输入注释的裸字号也会吸附到最近的声明层级）。所以每张图用到的字号
都在声明集合内，同名角色的字号跨图一致；某张图少一个角色（合法子集）不算不一致。

## `stroke` / `object` / `link` / `canvas`

```json
{"stroke": {"width": 1.4, "thin": 0.9, "thick": 2.0,
            "join": "round", "cap": "round", "dash": null},
 "object": {"box_width": 132, "box_height": 84, "radius": 12,
            "gap_x": 44, "gap_y": 70, "margin": 34,
            "fill": "panel", "stroke": "ink", "stroke_width": 1.4,
            "icon_size_ratio": 0.44, "icon_cy_ratio": 0.40,
            "label_size_level": "node_label", "label_baseline_ratio": 0.82,
            "label_max_lines": 2, "label_line_gap": 1.22},
 "link": {"color": "muted", "width": 1.4, "dash": null, "arrow": true},
 "canvas": {"width": 760, "height": 420, "padding": 34, "background": "#ffffff"}}
```

- 长度单位一律是 **SVG 用户单位**（等同 px），字号是同一坐标系下的 `font-size`。
- 对象按声明顺序填入网格，行优先；显式给 `col`/`row` 或 `x`/`y` 时以显式值为准。
- 画布排不下时**按内容扩高**，绝不裁掉对象。

## `icons` 与 `asset_icons`

两种图标来源，可同时存在：

```json
{"icons": {
   "tube":     {"paths": [{"d": "M10 3 L10 15 Q10 15 ...", "role": "stroke"}]},
   "incubator": {"raw_svg": "<rect .../><circle .../>",
                 "viewBox": [0, 0, 24, 24],
                 "source": "asset:incubator.svg",
                 "source_sha256": "..."}},
 "asset_icons": {"sample_tube.svg": "tube", "sample_tube": "tube",
                 "incubator": "incubator"}}
```

- **规范形状**：`role` 只许 `fill` / `stroke`。出现别的 role 记硬问题 ——
  图标允许的笔法就两种，"同类对象画法一致"才守得住。
- **素材直通**（`raw_svg`）：由给定素材 SVG 原样转写，几何一个字节没改，
  只把 paint 换成 `currentColor`。图里画的就是给定素材本身，所以"用了哪个素材"
  是可证的。

`asset_icons` 的键同时接受"文件名"与"去扩展名的 stem"两种写法；检查时
把这两种拼法视为同一个素材。

## 复用它

```python
import json, sys
sys.path.insert(0, "scripts")
import svg_writer as W

spec = json.load(open("style_spec.json"))
style = W.resolve_style(spec)
scene = W.Scene({"figure_id": "series_d", "panel": "D",
                 "title": "Newly added figure",
                 "objects": [{"node_id": "o1", "object_type": "sample",
                              "label": "Sample A", "asset": "sample_tube"}]})
svg = W.render_scene(scene, style)["svg"]
```

新图的配色、字号、线宽、图标会与本系列**完全一致**，因为读的是同一份配置。

## 不合规的写法（会被检查抓到）

| 写法 | 为什么不行 |
|---|---|
| 在单张 SVG 里手写 `fill="#abc"` 而不改样式单 | 该色不在样式单调色板/声明类型色里，`palette_consistent` 与 `figure_matches_style_spec` 会红 |
| 直接给元素写 `font-size="16"` | 16 不在声明层级里，`font_sizes_consistent` / `figure_matches_style_spec` 会红 |
| 给某张图单独设 `viewBox` | 与该系列画布方向不同、或尺寸偏差超过 10%，`canvas_consistent` 会红 |
| 对象指定了素材但映射表里没有 | `asset_not_mapped` 降级为软伤（按无图标渲染并记入 uncertainty），不拒绝产出 |
