---
name: series-figure-style-unifier
description: 把同一论文/汇报里的一组科研插图统一成风格一致的系列图。读取 /input 下案例给定的图稿、参考样式（style.json）、素材与素材映射，抽出一份机器可读的样式单（配色/字号层级/线宽/对象画法/图标），用同一份样式单确定性重绘整套图稿（可编辑 SVG + PNG 预览），再从落盘的 SVG/PNG 反抽实测值逐项核对跨图一致性与科学内容保留，最后交付可复用的 style_spec.json、asset_map.json、verification.json 与符合 output_contract 的 result.json。当任务要求"系列图统一配色/字体/图标/对象画法""复用给定素材画图""新增或替换一张图时沿用已确认样式""核对原有科学内容未被改动"时使用。
---

# series-figure-style-unifier

## 这包解决什么

系列图不一致的根因是：风格只存在于人脑和上一张图的画布里，新增一张图只能凭记忆复现。
本包把风格外化成机器可读的配置（`style_spec.json`），让整套图由**同一个确定性渲染函数**
读**同一份配置**画出来。于是"第 2 张与第 1 张配色一致"不是靠模型保持，而是构造出来的恒等式。

## 四条硬规矩（先读，冲突时以本节为准）

1. **一致性靠构造，不靠事后检查。** 所有图稿必须走 `scripts/run.py` 渲染，只读同一份样式单；
   不要手改单张 SVG 的颜色/字号/线宽——改一处，跨图比对就会红。
2. **图上是什么就报什么。** 所有判断读落盘的 SVG 字节与 PNG 像素，不采信"我按样式单画了"。
3. **不改科学内容、不自造科学内容。** 对象、标签、数值、单位一律来自输入；不推断、不补充、
   不换算、不翻译术语。缺什么就如实记缺什么。
4. **数量是硬指标。** 案例声明几个素材就必须有几个、用几个；多一个少一个都点名报错，不"就近凑合"。

## Workflow（正式运行：一条命令）

```bash
python3 /skills/weekly-skill/scripts/run.py \
  --input /input --work /app/work --out /app/output
```

脚本按顺序完成：读输入 → 建样式单 → 确定性重绘全部图稿（SVG + PNG）→ 从落盘产物反抽实测值
做跨图一致性与保留项核对 → 组装交付物。脚本始终把 `result.json` 与 `verification.json` 写全，
即使有硬伤也保留产物（隐藏"看不出崩过"的结果更糟）。

运行后**必须**做两件核查：

```bash
# 1) result.json 必须存在且含 case_id + output_contract 全部字段
python3 -c "import json;r=json.load(open('/app/output/result.json',encoding='utf-8'));c=json.load(open('/input/case.json',encoding='utf-8'));print(r.get('case_id'), all(k in r for k in c.get('output_contract',[])))"

# 2) 校验状态必须是 ok（blocked 不要交付；按失败清单修完再交）
python3 -c "import json;v=json.load(open('/app/output/verification.json',encoding='utf-8'));print(v['status'], v.get('failed_hard'))"
```

若 `verification.status == 'ok'`，直接交付 `/app/output` 下的全部文件即可。

## 输入契约（`/input`）

```
/input/case.json      必读：case_id、figures、style、objects、assets、asset_count、
                      preserve、output_contract（及其同义键，见下）
/input/task.md        必读：记录 path+sha256+字符数，读不到如实记"找过哪些名字"
/input/inputs/series/ 图稿 SVG（series_*.svg）、style.json、assets_map.json、素材 SVG、
                      terms.csv（若有）
```

`case.json` 识别这些键及其同义名（脚本里 `ingest()` 已兼容）：

| 键 | 同义名 |
|---|---|
| `figures` | `figure_files` |
| `assets` | `asset_files` |
| `asset_count` | `assets_count` |
| `style` | `style_file`、`style_spec` |
| `output_contract` | `output_fields`、`outputs` |
| `preserve` | `must_preserve` |

图稿与素材的判定：被 `figures` 点名的、含 `<g class="node node-<type>">` 或
`data-object-type` 的判为图稿；被 `assets` / `assets_map.json` 键点名的判为素材；
分不清的两边都记，不静默二选一。

## 输出契约（写入 `/app/output`）

| 文件 | 内容 |
|---|---|
| `figures/*.svg` | 统一风格后的图稿：文字是真 `<text>`，图标是 `<symbol>`+`<use>`，每个对象带 `data-node-id` / `data-object-type` / `data-label` / `data-asset-id` |
| `figures/*.png` | 每张图的像素预览（cairosvg 优先，否则内置纯 Python 栅格化回退） |
| `style_spec.json` | 样式单：palette / typography / stroke / object / canvas / roles / object_type_colors / icons / asset_icons / usage（复用说明） |
| `asset_map.json` | 逐对象素材对应关系：figure_id/node_id/object_type/label/asset_file/icon_id/asset_sha256 + how_to_reuse |
| `verification.json` | 逐条检查 + 实测值 + status（ok/partial/blocked）+ failed_hard + issues |
| `result.json` | `case_id` + `output_contract` 全部字段镜像到根层 + `status` + `output_files` |
| `report.md` | 人读交付说明 |

`result.json` 的字段**完全由 `case.json` 的 `output_contract` 决定**（不是写死五个键）。
给不出内容的字段置 `null` 并说明原因，此时 `status` 如实降为 `partial`，不假装配齐。

## 校验脚本内置的检查（都从落盘产物反抽，不是声明）

- 产物：`figures_exist`、`figures_readable`、`svg_text_preserved`、`png_preview_present`
- 跨图一致：`palette_consistent`、`type_colour_consistent`、`font_sizes_consistent`、
  `font_family_consistent`、`stroke_widths_consistent`、`canvas_consistent`、
  `figure_matches_style_spec`
- 对象与素材：`objects_match_plan`、`asset_count_matches_declared`、`every_asset_used`、
  `asset_mapping_reusable`
- 保留项：`invariants_preserved`、`existing_text_preserved`、`measures_preserved`、
  `object_count_changed`、`orientation_changed`

保留项的抽取只做**客观可读**的项：图题、面板号、编号、定量值（数字+单位）、
每类对象的个数、画布方向；不抽形容词/观点句、不猜意图。案例 `preserve` 声明的值
（`where` 以 `case.json` 开头）是全系列级约束——在任一图里原样出现即可。

## Failure modes（症状 → 动作）

| 症状 | 动作 |
|---|---|
| `case.json` 读不到 | 确认传的是 `/input`；脚本会在 `input_report.problems` 点名。不要硬编码路径 |
| 某张图 `unreadable`（verification 里 `figure_unreadable`） | 确认该 SVG 是合法 XML 且根是 `<svg>`；脚本不静默跳过，修输入或如实记限制 |
| `asset_count_mismatch`（硬伤） | 案例声明 N、可用 M、用了 K，三处不一致。`measured` 里点名缺了/多了哪个文件 |
| `type_colour_inconsistent`（硬伤） | 同类对象跨图不同色。根因通常是手改了单张 SVG；回到 `run.py` 重画，不要单独修一张 |
| `text_lost_or_altered`（硬伤） | 原有文字被删/改写。逐字比对，不能只"意思对" |
| `object_count_changed` / `orientation_changed`（硬伤） | 对象数或画布方向变了；回到 `run.py` 重画，不要删节点腾地方 |
| `png_preview_unavailable`（软伤） | 无栅格化后端时自动走纯 Python 回退；若仍失败，`status` 降为 `partial` 并说明，不假装做过像素核对 |
| 想加一张新图 | 把新图稿按同样输入契约放进案例目录并加入 `case.json:figures`，再跑 `run.py`；渲染器读同一份样式单，配色/字号/线宽/图标自动一致 |

## 边界（明确不做）

- **不用扩散/生图模型来"保持一致性"**：一致性靠配置 + 确定性渲染，不靠模型发挥。
- **不处理位图/PDF 输入**：图稿必须是 SVG（本包要读几何与文字层）。`.png`/`.pdf` 如实记入限制，不假装读到。
- **不生成科学内容**：不推断对象、不补数据、不换算单位、不翻译术语（`terms.csv` 只记文件清单，不套用到图上）。
- **不做像素级保真**：内置 PNG 栅格化器是降级实现，用于像素存在性与主色反抽，不作逐像素真值。
- **不判领域对错**：不说"这个对象该不该出现"，只保证图上元素与输入一一对应、样式统一、保留项未被改动。
