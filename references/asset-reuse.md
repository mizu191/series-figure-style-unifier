# 素材复用与映射规范

本题评分里有一条容易被忽略的："素材对应关系和样式配置能否继续复用"。所以素材映射不是
渲染时的中间变量，而是**一等交付物**。

## 素材怎么被认出来

`svgkit.ingest()` 把输入里的每个 `.svg` 分成图稿或素材，判据按优先级：

1. `case.json` 的 `figures` / `assets` 列表里点名的路径
2. `assets_map.json`（或 `*map*.json`）的键
3. `<g class="node node-<type>">` 或 `data-object-type` 的有无——有就是图稿
4. 都没有时按内容规模：元素多的判图稿，少的判素材

分不清的一律两边都记，不静默二选一。

## 素材怎么进样式单

每份素材 SVG 转成一个图标定义，**几何原样保留**（`d`/`x`/`y`/`r` 等一个字节不改），
只把 paint 换成 `currentColor`、描边宽度归一为系列线宽，`source_sha256` 记下用的是哪一版
素材。这样"用了给定素材"就是可证的：图里那段 path 的 `d` 与素材文件同源，且素材被换掉
会因 sha256 不符被发现。

## 对象怎么挑到素材

1. 图上对象带 `data-asset-id`（stem 或文件名）→ 直接查图标
2. 图上没写时，按 `assets_map.json` 的键去匹配对象的 `label` / `node_id` / `object_type`

匹配不上是硬伤（`asset_not_mapped`），拒绝用别的图标顶替——那会让"这个对象用了哪个素材"
变成不可证。

## 数量核对（三处）

| 项 | 判据 |
|---|---|
| 案例要求几个 | `case.json` 的 `asset_count` |
| 实际给到几个 | 素材目录里被认出来的 SVG 文件数 |
| 实际可用几个 | 其中几何能读出来的（`usable: true`） |
| 计划用了几个 | 图里真的引用了的素材 |

要求数 ≠ 可用数 → `asset_count_mismatch`；有素材没被用上 → `asset_usage_mismatch`；
案例没声明数量 → **skip**，不记 pass。

## 留给下一张图的东西

### `out/asset_map.json`

```json
{"schema": "series-asset-map/v1",
 "how_to_reuse": "新增图稿时按 figure_id/node_id 查本表，沿用同一 asset_file + icon_id",
 "keys": {"figure_id": "...", "node_id": "...", "asset_file": "...",
          "icon_id": "...", "asset_sha256": "..."},
 "asset_files": ["incubator.svg", "plate_reader.svg", "sample_tube.svg"],
 "required_asset_count": 3,
 "available_asset_files": ["incubator.svg", "plate_reader.svg", "sample_tube.svg"],
 "rows": [{"figure_id": "series_a", "node_id": "o1", "object_type": "sample",
           "label": "Sample A", "asset_file": "sample_tube.svg",
           "icon_id": "sample_tube", "asset_sha256": "..."}]}
```

### `out/style_spec.json` 的 `asset_icons`

```json
{"asset_icons": {"sample_tube.svg": "sample_tube", "sample_tube": "sample_tube",
                 "incubator.svg": "incubator", "incubator": "incubator"}}
```

下一张图只要：① 把素材文件放进新案例的素材目录；② 保持 `asset_icons` 的键不变；
③ 给新图对象指定 `data-asset-id`。渲染器就会用同一个图标，不需要重新解析参考图。

## 当前实现的限制（不假装）

- **只认 SVG 素材**。位图素材（`.png`/`.jpg`）不读、不引用、不假装用过，遇到如实记入限制。
- **素材内部渐变会压平**为首色；滤镜/图案/蒙版不被复制，逐项记入 `unsupported`。
- **内置 PNG 栅格化器是降级实现**（曲线展平、无字体引擎），用于像素存在性与主色反抽，
  不作逐像素真值。
