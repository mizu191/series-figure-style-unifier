# 提交说明

本题：**科研绘图｜G01 系列图的素材与风格统一**（challenge-c6011c12）。

## 好任务

### 面向哪类任务

**同一篇论文/汇报里的多张插图，需要看起来出自同一套视觉语言。** 现实触发场景：

- 论文有 3–8 张插图，投稿前发现 Fig.2 的蓝和 Fig.4 的蓝不是一个蓝，字号也差一档；
- 课题组每季度加一张新图，每加一张都要重对一遍配色和图标，对到第五张就没人记得原来是什么色；
- 同一套流程示意图要放到论文、海报、答辩 PPT 三处，对象画法（离心管、培养箱、酶标仪）必须长得一样。

### 适用对象、典型输入与期望产出

- **对象**：SVG 图稿（流程图、示意图、布局图、设备关系图这类"对象 + 连线"的插图），以及可被当作图标复用的 SVG 素材。
- **输入**：`/input/case.json` + `task.md` + 一组图稿 + 参考样式（`style.json`）+ 可选素材与素材映射（`assets_map.json`）。
- **产出**：统一风格后的整套图稿（可编辑 SVG + PNG 预览）、**可继续复用的样式配置**与**素材对应关系**、符合平台约定的 `result.json`。

### 明确不处理的情况

- **位图/PDF 输入**：本包要读图稿的几何与文字层，输入必须是 SVG；`.png`/`.pdf` 如实记入限制，不假装读到。
- **不生成科学内容**：不推断对象、不补数据、不换算单位、不翻译术语；术语表只记文件清单，不套用到图上。
- **不做"局部重绘、非目标像素不变"**：那是另一类任务；本包走"按样式单重画整套"，故靠保留项核对证明原有内容还在。
- **不做领域判断、不用扩散/生图模型来保持一致性**：一致性靠配置与确定性渲染。

### 为什么值得做

1. 痛点真实且反复发生：系列图不一致不是审美问题，是"风格没有被外化成配置"的工程问题。
2. 它把"主观的风格统一"变成可核对的量：配色集合、字号集合、线宽集合、同类对象颜色都能从落盘 SVG/PNG 反抽出来两两比对。
3. 交付物是配置而非成品图：下一张图直接读上一轮的 `style_spec.json` 就能沿用，比"再生成一张风格接近的图"有用得多。

## 好作品

### 入口与分工

入口 `SKILL.md` 给出"一条命令 + 两项核查"的流程；实现集中在两个纯标准库脚本：

| 文件 | 分工 |
|---|---|
| `SKILL.md` | 入口：Workflow / 输入输出契约 / 校验清单 / Failure modes / 边界 |
| `scripts/svgkit.py` | 共享层：SVG 语义读取（命名空间容忍、文字层、对象节点、画布方向）、颜色解析、确定性渲染、素材→图标转写、纯 Python PNG 栅格化 |
| `scripts/run.py` | 单命令流水线：ingest → 建样式单 → 重绘（SVG+PNG）→ 从落盘产物反抽核对 → 组装 `style_spec.json`/`asset_map.json`/`verification.json`/`result.json`/`report.md` |
| `references/*.md` | 四份规范：样式单、检查清单与判据、保留项、素材复用 |

### 主要步骤与判断规则

1. **读输入、定样式。** 样式取值：案例显式声明 > 内置默认；类型→颜色的映射按类型首次出现顺序
   从调色板取未占用槽位，并写进 `style_spec.object_type_colors` 作为唯一裁决依据。
2. **确定性重绘 + 内容守恒。** 一致性在此被构造出来：同类对象读同一色槽、所有字号只从
   `typography.levels` 取、所有线宽只从声明档位取、画布统一。文字保持 `<text>`、图标抽成
   `<symbol>`+`<use>`，每个对象带 `data-node-id`/`data-object-type`/`data-label`/`data-asset-id`。
   **结构内容原样保留**：节点间连线（link/edge）的几何与箭头逐字保留、节点内多行标签全部保留、
   未分类的注释文字按原位保留、每张图按自身画布朝向渲染（竖版不压成横版）。
3. **从落盘产物反抽核对。** 跨图一致性逐项比（配色集合、同类对象颜色、字号集合、字体族、
   线宽集合、画布、每张图 vs 样式单），对象与素材数量三处核对，保留项逐字回核。
4. **组装。** `result.json` 的字段**完全由 `case.json:output_contract` 决定**（镜像到根层），
   `status` 直接取核对结论，不是人工声明。

### 如何调用并复用到新案例

- **换输入**：把新案例材料放进 `/input`，跑同一条命令。
- **复用上一轮风格**：把上一轮 `style_spec.json` 放到新案例的 `style` 位置，渲染器自动读它。
- **只加一张图**：把新图稿放进素材目录并加入 `case.json:figures`，再跑同一条命令；新图配色/字号/线宽/图标自动与本系列一致，因为读的是同一份配置。

## 好效果

### 实际做过的验证

在本地用**重构出的案例形状**（01-01 两图无素材 / 01-02 三图无素材 / 01-03 两图 + 3 份素材 +
素材映射，输入图刻意做成跨图配色不一致）跑了端到端自测，结果：

- 三组案例 `run.py` 均 rc=0，`verification.json` 的 `status` 全部 `ok`，`failed_hard` 为空；
- 产物全部落盘：每张图 SVG + PNG、`style_spec.json`、`asset_map.json`、`verification.json`、
  `result.json`、`report.md`；
- `result.json` 含 `case_id` 与 `output_contract` 全部字段；
- PNG 预览经 Pillow 读回验证：真实 RGB 像素，且 `#1b6ca8`（sample）、`#2a9d8f`（device）等
  类别色在像素层确实出现（`png_palette_matches_spec` 的对应前提）；
- 无 cairosvg 的环境自动走纯 Python 栅格化回退，PNG 仍产出。

具体核对项（01-03 素材案例）：`palette_consistent` / `type_colour_consistent` /
`font_sizes_consistent` / `font_family_consistent` / `stroke_widths_consistent` /
`canvas_consistent` / `objects_match_plan` / `asset_count_matches_declared`（3=3=3，非 skip）/
`every_asset_used` / `asset_mapping_reusable` / `invariants_preserved` /
`existing_text_preserved` / `measures_preserved` 均通过。输入图中 `device` 类在 series_a 里
被故意画成红、绿两种色，统一后重绘为一致的 `#2a9d8f`，`type_colour_consistent` 通过——
这正是本题第 2 条评分维度要的"同类对象同色"。

**内容保留（进阶自测）**：另构造了含节点连线、节点内多行标签（`Sample A` + `n = 3`）、
图外注释文字（`Pre-incubated at 4 °C`）、以及一张竖版图（420×760）的案例，跑通后确认：
连线 `<line>` 与箭头标记、多行标签、注释文字全部逐字保留，竖版图保持竖版朝向不压成横版。

**负向注入（试金石，证明检查不是恒真）**：把 series_b 里 `device` 的填充色改成
`#ff0000`，`verification.status` 变 `blocked` 且 `failed_hard` 含
`palette_consistent`/`type_colour_consistent`；把 `25 °C` 改成 `99 °C`，
`failed_hard` 含 `invariant_violated`/`text_lost_or_altered`。两条路径都点名了差异，
不是"看着差不多"糊过去。

### 仍会失败 / 有限制的情况

1. **位图与 PDF 输入不支持**：如实记入限制，不假装处理。
2. **内置 PNG 栅格化是降级实现**（无字体引擎、曲线展平）：够做像素存在性与主色反抽，
   不作逐像素真值；这一点由脚本记入报告，不是事后补的说明。
3. **重画路线不做"像素不变"级保留证明**：比的是语义层（对象、文字、颜色、字号、线宽、计数、
   画布），对"按样式单重画"是合适口径。
4. **素材内部渐变/滤镜/图案/蒙版不完整复现**：渐变压平为首色，滤镜等逐项记 `unsupported`。
5. 以上验证用的是**重构出的案例形状**，未接触平台隐藏测试案例；真实测试案例的个别字段名或
   目录布局如有差异，脚本已做同义键与递归搜索兼容，但无法保证覆盖所有未知变体。
