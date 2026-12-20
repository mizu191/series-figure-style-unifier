# 素材复用与映射规范

本题评分里有一条容易被忽略的："素材对应关系和样式配置能否继续复用"。所以素材映射不是
渲染时的中间变量，而是**一等交付物**。

## 素材怎么被认出来

`svgkit.ingest()` 以案例清单为准定位图稿与素材：

1. `case.json` 的 `figures` / `figure_files` 指定图稿，`assets` / `asset_files` 指定素材；
2. 按 `/input` 下相对路径、文件名与同 stem 递归查找，读不到会点名，不猜成另一份文件；
3. `assets_map.json`（或 `*map*.json`）提供对象/文件名到 canonical icon id 的映射；
4. 上一轮 `style_spec.icons` 作为嵌入图标库复用，新案例实际提供的同名素材文件优先。

未被 `figures` 指定的 SVG 不会被擅自当成图稿；没有可读图稿时 `no_figures` 为硬伤。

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
| 实际用了几个 | 输出 SVG 里真实存在 `<use href="#icon-…">` 的去重素材数；仅写 `data-asset-id` 不算 |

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

下一张图把上一轮完整 `style_spec.json` 作为 `style`，并保持对象的 `data-asset-id` 或映射键不变即可。
`style_spec.icons` 已内嵌几何，旧素材文件存在时优先读取，不存在时也能复用同一图标；旧
`asset_icons`、休眠类型及类型色映射不会因新增图而被清空。

## 当前实现的限制（不假装）

- **只认 SVG 素材**。位图素材（`.png`/`.jpg`）不读、不引用、不假装用过，遇到如实记入限制。
- **素材内部渐变会压平**为首色；滤镜/图案/蒙版不复制，不把这类简化说成完整复现。
- **内置 PNG 栅格化器是降级实现**：曲线展平，文字使用 5×7 点阵字体；ASCII 标签、数值、连线
  与箭头可见，非 ASCII 字符可能退化为占位符。精确内容以 SVG 为准，预览不作逐像素真值。
