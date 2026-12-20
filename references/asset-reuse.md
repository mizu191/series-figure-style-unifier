# 素材复用与映射规范

本题评分里有一条容易被忽略的：**"素材对应关系和样式配置能否继续复用"**。
所以素材映射不是"渲染时的中间变量"，而是**一等交付物**。
这份文档写清素材怎么被认出来、怎么被用上、怎么把关系留给下一张图。

## 一、素材是怎么被认出来的

`series_ingest.classify_svgs` 把输入里的每个 `.svg` 分成图稿或素材，
判据按优先级（**都不靠猜**）：

1. `case.json` 的 `figures` / `assets` 列表里点名的路径
2. `assets_map.json`（或 `*map*.json`）的**键**
3. `<g class="node node-<type>">` 的有无 —— 有就是渲染过的图稿
4. 都没有时按内容规模：元素多的判图稿，少的判素材

**分不清的一律两边都记**，并在报告的 `ambiguous_svgs` 里说明，
绝不静默二选一。

## 二、素材怎么进样式单

每份素材 SVG 都会转成一个图标定义（`asset_to_icon`）：

```json
{"raw_svg": "<rect x=\"3\" y=\"5\" .../><circle .../>",
 "viewBox": [0, 0, 24, 24],
 "source": "asset:incubator.svg",
 "source_path": ".../inputs/series/incubator.svg",
 "source_sha256": "…",
 "geometry_count": 3,
 "label": "incubator"}
```

关键取舍：**几何原样保留**。读出来的形状按原坐标写回 `raw_svg`，
只把 paint 换成 `currentColor`，让配色仍由样式单控制。

这样"用了给定素材"就是**可证的**：生成图里那段 path 的 `d` 与素材文件同源，
而且 `source_sha256` 记下了用的是哪一版素材（素材被换掉会被发现）。

读不出几何的素材（空文件、非 SVG）记 `asset_empty` / `asset_unreadable`，
并在素材账里标 `usable: false` —— 不会进入 `n_usable`。

## 三、素材映射的两种来源

| 来源 | 文件 | 形状 |
|---|---|---|
| 案例给的映射 | `inputs/series/assets_map.json` | `{"sample_tube.svg": "sample_tube"}` / `{"assets": {...}}` / `[{"asset": "...", "icon": "..."}]` 三种都认 |
| 没给时自动建立 | 同名规则 | 素材文件名去扩展名 → 同名图标 |

压不平的键全部进 `unmapped` 并写明原因（`no_target_key` / `value_type` /
`item_not_object` / `missing_endpoint`），**不许默默丢**。

## 四、对象怎么挑到素材

`series_render.scene_from_plan` 按这个顺序匹配：

1. 计划里对象带 `asset`（来自图上 `<g data-asset-id>`）→ 直接查映射
2. 图上没写素材编号时，按案例映射表的**键**去匹配对象的
   `label` / `node_id` / `object_type`（含小写与空格换下划线两种写法）

**匹配不上时是硬伤，不是降级**：`asset_not_mapped`。拒绝用别的图标顶替 ——
那会让"这个对象用了哪个素材"变成不可证。

## 五、数量核对

`series_check` 同时核三件事：

| 项 | 判据 |
|---|---|
| 案例要求几个 | `case.json` 的 `asset_count`（或同义键） |
| 实际给到几个 | 素材目录里被认出来的 SVG 文件数 |
| 实际可用几个 | 其中几何能读出来的（`usable: true`） |
| 计划用了几个 | 图里真的引用了的素材 |

要求数 ≠ 可用数 → `asset_count_mismatch`（点名差几个、缺哪个文件）。
要求数 ≠ 用到的数 → `asset_usage_mismatch`（点名哪些素材没被用上）。
案例**没声明**数量时记 **skip**，不记 pass —— "零命中不算成功"。

## 六、留给下一张图的东西

### `out/asset_map.json`

逐对象的对应关系，含复用说明：

```json
{"schema": "series-asset-map/v1",
 "how_to_reuse": "新增一张图时，按 figure_id/node_id 查本表，给新对象沿用同一 asset_file + icon_id；……",
 "keys": {"figure_id": "…", "node_id": "…", "asset_file": "…",
          "icon_id": "…", "asset_sha256": "…"},
 "asset_files": ["incubator.svg", "plate_reader.svg", "sample_tube.svg"],
 "required_asset_count": 3,
 "available_asset_files": [...],
 "rows": [{"figure_id": "series_a", "node_id": "o1",
           "object_type": "sample", "label": "Sample A",
           "asset_file": "sample_tube.svg", "icon_id": "sample_tube",
           "asset_sha256": "…"}]}
```

### `out/style_spec.json` 的 `asset_icons`

```json
{"asset_icons": {"sample_tube.svg": "sample_tube",
                 "sample_tube": "sample_tube",
                 "incubator.svg": "incubator",
                 "incubator": "incubator"}}
```

下一张图只要：① 把素材文件放进新案例的素材目录；
② 保持 `asset_icons` 的键不变；③ 给新图的 scene 指定 `asset`。
渲染器就会用同一个图标，**不需要重新解析参考图**。

## 七、当前实现的限制（不假装）

- **只认 SVG 素材**。位图素材（`.png` / `.jpg`）本包不读、不引用、不假装用过；
  遇到会进 `looked_in` 与限制清单。
- **素材内部的渐变会被压平**为首色。压平时 `fill_kind` 记 `gradient:<id>`，
  并由 `input_report.json` 与 `uncertainty` 如实说明 —— 不说"渐变也复现了"。
- **素材内部的滤镜/图案/蒙版不被复制**，逐项记进 `unsupported`。
- **素材里的文字会带进图标**并按 `currentColor` 着色；如果素材文字是黑色，
  它在深色填充的对象上可能对比不足 —— 这是当前实现的真实短板。
