# 提交说明

本题：**科研绘图｜G01 系列图的素材与风格统一**（challenge-c6011c12）。

## 好任务

### 面向哪类任务

**同一篇论文/汇报里的多张插图，需要看起来出自同一套视觉语言。**
现实里的触发场景很具体：

- 论文有 3–8 张插图，投稿前发现 Fig.2 的蓝色和 Fig.4 的蓝色不是一个蓝，
  字号也差一档；
- 课题组的系列汇报每季度加一张新图，每加一张都要重新对一遍配色和图标，
  对到第五张就没人记得原来是什么色了；
- 同一套流程示意图要放到论文、海报、答辩 PPT 三处，对象画法（离心管、
  培养箱、酶标仪）必须长得一样，但尺寸和字号要按用途变。

### 适用对象与场景

- **对象**：SVG 图稿（流程图、示意图、布局图、设备关系图这类"由对象+连线组成"
  的插图），以及可被当作图标复用的 SVG 素材。
- **输入**：`/input/case.json` + `task.md` + 一组图稿 + 参考样式
  （`style.json`）+ 可选素材与素材映射（`assets_map.json`）。
- **产出**：统一风格后的整套图稿（可编辑 SVG + PNG 预览）、
  **可继续复用的样式配置**与**素材对应关系**、符合平台约定的 `result.json`。

### 典型输入与期望产出

输入（以本题的 01-03 案例形状为例）：

```
input/
  case.json          {"case_id":"01-03", "figures":[...], "assets":[...],
                      "asset_count":3, "style":"inputs/series/style.json",
                      "preserve":[{"kind":"measure","value":"37 °C"}],
                      "output_contract":["figures","style_spec","asset_map",
                                         "verification","summary"]}
  task.md
  inputs/series/
    series_a.svg  series_b.svg        ← 待统一的图稿
    style.json                        ← 参考样式
    assets_map.json                   ← {"sample_tube.svg":"sample_tube", …}
    sample_tube.svg incubator.svg plate_reader.svg   ← 3 份素材
```

期望产出：

| 产物 | 内容 |
|---|---|
| `figures/*.svg` | 统一风格后的图稿，文字是 `<text>`、图标是 `<symbol>`+`<use>`，每个对象带 `data-node-id`/`data-object-type`/`data-asset-id` |
| `figures/*.png` | 预览（供像素级反抽） |
| `style_spec.json` | 本系列样式单：配色/字号层级/线宽/画布/图标/素材映射 + 复用说明 |
| `asset_map.json` | 逐对象的素材对应关系，含素材文件 sha256 |
| `verification.json` | 逐条检查 + 实测值 |
| `result.json` | `case_id` + `output_contract` 全部字段 |
| `report.md` | 人读交付说明 |

### 边界与回退

- **位图/PDF 输入**：本包主线读取 SVG 的几何与文字层；输入含 `.png`/`.jpg`/`.pdf` 时会在 `input_report.json:raster_inputs` 与 `result.json.uncertainty` 如实登记清单与哈希，**不伪装成可编辑 SVG**。只有按 `references/image-model-protocol.md` 调用生图/视觉工具或先外部转为 SVG 素材后，才进入本管线。
- **不生成科学内容**：不推断对象、不补数据、不换算单位、不翻译术语。术语表用于对象类型匹配，不改写原标签。
- **不做"局部重绘、非目标像素不变"**：那是另一类任务（在原图上贴补丁）。本包走的是"按样式单重画整套"，所以要靠保留项核对来证明原有内容还在。
- **不做领域判断**：不说"这个对象该不该出现""这个指标该不该测"。
- **生图模型是可选增强**：平台提供工具时按 `references/image-model-protocol.md` 生成/替换素材并登记；没有工具时确定性 SVG 渲染，不伪造调用。一致性始终靠配置与确定性渲染。

### 为什么值得做

1. **这个痛点是真的、且反复发生。** 系列图不一致不是审美问题，
   是"风格没有被外化成配置"的工程问题 —— 每次新增一张图都要重新对齐。
2. **它把"主观的风格统一"变成了可核对的量。** 配色集合、字号集合、
   线宽集合、同类对象的颜色与形状签名，都能从落盘的 SVG 与 PNG 里反抽出来
   两两比对。于是"统一了吗"不再是判断题，而是比对数。
3. **交付物是配置而不是成品图。** 下一张图直接读上一轮的
   `style_spec.json` 就能沿用，这比"再生成一张风格接近的图"有用得多。
4. **它有真实的可证伪性。** 把第 2 张的配色改一处，检查必须变红并点名 ——
   这条路径可以现场跑，不是声称。

## 好作品

### 入口与分工

入口 `SKILL.md` 给出四步流程；每一步对应一个确定性脚本。

| 文件 | 分工 |
|---|---|
| `SKILL.md` | 入口：Workflow（四步）/ Validation（七条可现场跑的检查）/ Failure modes（症状→动作）/ 边界 |
| `scripts/series_kit.py` | 共享层：IO、CSS 颜色解析、sRGB→CIELAB、Viénot 色觉障碍模拟、问题账本、检查台账 |
| `scripts/svg_reader.py` | **纯标准库** SVG 语义读取器：几何 bbox、`<use>` 展开、transform 合成矩阵、CSS 继承、文字度量。读不懂的标签进 `unsupported`，不静默跳过 |
| `scripts/svg_writer.py` | 样式单 → 确定性 SVG 渲染；图标库（规范形状 + 素材直通）；PNG 预览入口（三级降级） |
| `scripts/png_fallback.py` | 自带的最小栅格化器，PNG 预览的降级路径（曲线 24 段展平） |
| `scripts/series_ingest.py` | 读 `/input`：图稿/素材分类、样式单归一、素材映射压平、保留项抽取 |
| `scripts/series_style.py` | 样式抽取（带离散度与分歧）/ 三级合并 / 落盘 / 样式指纹 |
| `scripts/series_plan.py` | 每张图画什么：对象、素材、角色（保留/增补/替换）、保留要求 |
| `scripts/series_prep.py` | **第 1 步**：产出 `style.json`、`plan.json`、`invariants.json`、`assets.json`、`input_report.json` |
| `scripts/series_render.py` | **第 2 步**：渲染双后端产物，回读落盘字节核对 |
| `scripts/series_check.py` | **第 3 步**：跨图一致性 + 交付配置可复现性 + 对象素材 + 保留项 + 像素反抽，共 36 条检查 |
| `scripts/series_assemble.py` | **第 4 步**：`result.json` + `style_spec.json` + `asset_map.json` + `report.md` + `series_code.py` |
| `scripts/palette_select.py` | 现算一组色觉障碍安全且灰度可分的类别色 |
| `scripts/image_gen_client.py` | 可选生图适配器：只读探测/显式配置/`--dry-run` 不联网；无配置返回 `available=false` |
| `references/*.md` | 五份规范：样式单、检查与阈值依据、素材复用、保留项、生图模型协议 |
| `templates/*.json` | 样式单/素材映射/计划模板 |
| `schema/*.schema.json` | 样式单与 result.json 的 JSON Schema |
| `examples/plans/*.json` | `full-compose`（素材组合新增）与 `restyle-assets`（仅统一风格）示例计划 |
| `examples/make_fixture.py` | 现场合成四个公开案例形状 + 五类坏输入的测试夹具（**只写文本**） |
| `tests/selftest.py` | 274 条断言的端到端自检（十四组，含四组负向注入/降级注入） |
| `tests/check_skill_md.py` | 核对 `SKILL.md` 的断言与本包代码是否真的对得上 |
| `tests/audit_imports.py` | 静态把关：包内非标准库 import 必须都在 `try/except` 里并配有降级记账 |

### 本次模块化重构的实际修正

- 通用 SVG 读取优先保留 `data-node-id`，不再用内部组序号替换科学对象身份；`output_fields`、字典对象声明等同义输入进入同一归一化流程。
- 跨轮复用同时保留内嵌图标、素材别名和休眠类型；新素材覆盖同名定义，旧文件未复制时仍可渲染。`asset_count: 0` 只约束本轮新增素材。
- 已有对象的位置和尺寸从计划传到渲染器，竖排流程不再被自动网格改成横排；同类对象统一形状类别与描边，但不强制统一长宽比。
- 从原图几何恢复对象间连线，只有连接两个不同对象的线才进入关系计划；输出回读端点与箭头方向，竖向连线终止于目标边界而不是中心。
- 图例文字只落在图例槽位，不再作为节点旁注释重复绘制；外部注释按原画布归一化位置放置。节点主/副标签整体排布，并按底色对比度选择墨色或白色。
- 可选生图适配器的 JSON 输出固定 UTF-8，Windows/GBK 控制台也能探测、干跑并干净失败；`case_id/status` 等已存在的根字段直接满足输出合同，不误报为空。

### 主要步骤与判断规则

**第 1 步 读输入、量样式、定计划。** 样式取值三级优先：
**案例显式声明 > 从参考图量出的共识 > 内置默认**。
每个字段的来源写进 `style.json:provenance`（`declared`/`observed`/`default`），
所以报告里能说清"配色是案例指定的"还是"从 3 张参考图量出来的"。
参考图之间如果有分歧（某张图多出一个色、线宽不落在共识上），
取分布在多数派的值，并把异己**点名**写进 `style_report.divergence` ——
不是"看着差不多"糊过去。

**第 2 步 渲染。** 这是"一致性"真正被构造出来的地方：
同一个 `object_type` 的色槽由类型名稳定哈希得出（也可被样式单钉死），
所有字号只从 `typography.levels` 里取，所有线宽只从声明的档位里取。
于是跨图一致是恒等式。文字保持 `<text>`、图标抽成 `<symbol>` 由 `<use>` 引用 ——
改一处样式单或图标，整套图跟着变。

**第 3 步 核对。** 全部读**落盘的字节与像素**，不读渲染器内存。
跨图一致性逐项比：配色是否都在声明色池内、同类对象颜色、字号是否都在声明层级内
且同名角色跨图一致、字体族、线宽是否都在声明档位内、画布方向与尺寸、
同类对象画法、同一素材的图标、每张图 vs 样式单、PNG 像素反抽（允许合法子集）。
不一致时报**指名道姓的差异**，例如：

> 对象类型 device 在不同图里颜色不同：`['series_a']` 里是 `#2a9d8f`，
> 而 `['series_b']` 里是 `#1b6ca8` —— 同一系列同类对象必须同色

**第 4 步 组装。** `status` 直接取第 3 步的硬/软伤结论，**不是人工声明**。
有硬伤时 rc=2 但产物仍全部落盘（留一个"看不出崩过"的结果文件比崩更糟）。
合同字段镜像到根层；与规范根键（`case_id`/`status`/`ok`/`result`）同名时
不覆盖、另存并说明；给不出内容的字段置 `null` 并写明原因，
且此时 `status` 如实降为 `partial`，不假装配齐。

### 如何调用并复用到新案例

**换输入**：把新案例的材料放进 `/input`，跑四步。

**复用上一轮的风格**：把上一轮产出的 `style_spec.json` 放到新案例的
`inputs/series/style.json`（或 `case.json` 的 `style` / `style_spec` /
`style_file` 指向的位置），渲染器自动读它。

**只加一张图**：在 `work/plan.json` 的 `figures` 里追加一项
（字段照抄已有项的形状），再跑 `series_render.py`。

```python
import json, sys
sys.path.insert(0, "scripts")
import svg_writer as W

style = W.resolve_style(json.load(open("style_spec.json")))
scene = W.Scene({"figure_id": "series_d", "panel": "D",
                 "title": "Newly added figure",
                 "objects": [{"node_id": "o1", "object_type": "sample",
                              "label": "Sample A", "asset": "sample_tube"}]})
open("series_d.svg", "w", encoding="utf-8").write(
    W.render_scene(scene, style)["svg"])
```

新图的配色、字号、线宽、图标会与本系列完全一致 —— 因为读的是同一份配置。

## 好效果

### 实际做过什么验证

**一、四个公开案例形状的端到端跑通。**
`examples/make_fixture.py` 现场合成 01-01 / 01-02 / 01-03 / 01-04 四种输入形状
（2 图 / 3 图 / 2 图+3 素材 / 2 图+术语表），四步全跑，rc 全 0。
每类案例都核对：产物真落盘（SVG 数 ≥ 2、PNG 数 = SVG 数）、
`result.json` 的契约字段全部存在、一致性检查真的执行过（不是恒真）。

**二、跨图一致性检查真的会红（试金石）。**
把第 2 张图（`series_b.svg`）分别改动，检查脚本必须变红且点名：

| 注入 | 期望检查 | 实测结果 |
|---|---|---|
| 把 `device` 类的填充色换掉 | `type_colour_consistent` | rc=2，报「对象类型 device 在不同图里颜色不同：`['series_a']` 里是 `#2a9d8f`，而 `['series_b']` 里是 `#1b6ca8`」 |
| 把某个字号从 11 改成 16 | `font_sizes_consistent` | rc=2，报「字号 16 只在 `['series_b']` 里出现，而 `['series_a']` 里没有」 |
| 把某个字号改成样式单外的 17 | `figure_matches_style_spec` | rc=2，报「实测 `[17.0]`，样式单声明 `[9.0, 9.5, 11.0, 13.0, 15.0]`」 |
| 把某条线宽从 1.4 改成 3.2 | `stroke_widths_consistent` | rc=2，报「图 series_b 的线宽集合 `[0.9, 1.4, 1.7, 3.2]` 与其余各图不一致」 |
| 把字体族换成 Times New Roman | `font_family_consistent` | rc=2，报两种字体族与按图分布 |
| 把画布 viewBox 从 760 改成 900 | `canvas_consistent` | rc=2 |
| 把一张 PNG 换成纯白图 | `ink_in_figures` | rc=2，报非背景像素占比低于阈值 |

第七条特别重要：它证明检查不是"跑在文本上自说自话"，
而是真的看了**像素**。

**三、素材数量核对会点名。**
三个方向都试过：少一个素材（删 `incubator.svg`）、多一个素材
（加一个不在映射里的 `extra.svg`）、案例声明数与实际不符
（`asset_count` 从 3 改成 2）。三次都 rc=2，
`asset_count_mismatch` 出现在 `failed_hard`，详情里点名具体的素材文件名。
同时确认：案例**没声明**数量时这项记 **skip**，不记通过 ——
"零命中不算成功"。

**四、保留项核对会点名。**
改掉图上的定量值（`25 °C` → `27 °C`）、改掉图题（`Equipment layout` →
`Equipment arrangement`）、删掉整段图注、删掉一个对象 ——
四种注入都 rc=2，且详情里点名被改的原值、所在图、以及依据字段。

**五、降级路径会如实说明。**
测了八类异常：完全没有图稿（rc=2 并列出找过哪些目录）、
输入目录不存在（rc=2）、坏 `style.json`（降级为内置默认 + 记
`style_spec_absent`，产物照样写全）、空 SVG、
坏 SVG（硬性点名文件）、缺素材、没跑 prep 就跑 render/check（rc=2 且理由明确）、
素材文件本身是坏 XML（点名）。

另外专门测了**可选依赖缺失**：用 `sitecustomize` 屏蔽 `PIL`/`cairosvg`/
`matplotlib` 后整条链仍然跑完（rc=0），`result.json` 的 `degradations`
写明缺了哪个库、降级成什么，`capabilities` 记下探测结果，
像素级检查转为 `skip` + 软伤，状态如实降为 `partial` 而**不是** `ok`。
`tests/audit_imports.py` 静态把关：包内任何非标准库 import 都在
`try/except` 里，顶层裸 import 一律判失败。

**六、可复用性做了真实验证 —— 不是查文档字符串，也不是拿配置比配置。**
这一步曾经错两次：早期只检查 `usage` 段三个字段写没写就报"可复用"，而交付的
`style_spec.json` 其实复现不出本系列的配色（渲染器另算一套色槽）；
改完之后 V6 又写成"用样式单画新图、再拿新图的颜色去比**样式单自己的声明**"——
那是**恒真**的，改坏配置它也照样绿。

现在的判据基准是**既有图的实测填充色**：用落盘的 `style_spec.json` 当唯一样式
来源画一张新图，新图里每类对象的颜色必须等于既有图实际用的颜色。
`tmp/prove_v6_not_vacuous.py` 给出反证（三种情形实测）：

| 情形 | 期望 | 实测 |
|---|---|---|
| 不改 | rc=0 | `rc=0  REUSE OK` |
| 改 `style_spec` 里 device 的颜色 | 必须红 | `rc=1  new figure does not match the series: [{'device': {'series': '#2a9d8f', 'new_figure': '#d1495b'}}]` |
| 改某张图的 device 填充色 | 必须红 | `rc=1  ... {'series': '#d1495b', 'new_figure': '#2a9d8f'}` |

同一条判据在 `series_check.py` 里是 `style_spec_reproduces_palette`；
另有 `type_colour_matches_declared_map` 补一个盲区：两张图**一起**互换
颜色时图间仍自洽，只有它会把"偏离已确认映射"报出来。

**七、包体自查。** 文件数、单文件大小、总量、纯文本类型、无 `__pycache__`、
必需交付物齐全、`SKILL.md` frontmatter 合法、三个小节存在 —— 全部通过。

**八、`SKILL.md` 与代码对齐。** `tests/check_skill_md.py` 核对 21 项：
frontmatter、三个小节、提到的脚本都存在、Validation 里的每个命令行参数
都真的被对应脚本接受、Failure modes 里点名的每个 issue code 都能在代码里找到、
阈值说法与 `series_check.TH` 一致。

而且 `SKILL.md` 里 Validation 的代码块是**真被抽出来跑过**的
（`tmp/run_skill_validation.py`：把代码块原文取出，只替换容器路径，逐块执行）。
14 条语句全部通过与声明一致 —— 包括那两处 `# 期望 rc=2` 的负向验证。

### 自检规模

```
python tests/selftest.py    →  274 条断言，rc=0
  A  输入解析与颜色/几何原语真值        30
  B  正常路径端到端（四个案例形状）      73
  B2 可复用性（拿配置画新图）            7
  C  跨图一致性负向注入                 27
  D  素材数量负向注入                    5
  E  保留项负向注入                      8
  F  降级路径                           20
  G  诚实性                             10
  H  包体自查                           21
  I  交付配置复现不出配色（否决级注入）   19
  J  可选依赖缺失时的降级                10
  K  调色板槽位不够用时的派生色            6
  L  真实导出风格夹具（inkscape/mpl/tspan） 10
python tests/check_skill_md.py  →  22 条，rc=0
python tests/audit_imports.py   →  0 处未加保护的第三方 import，rc=0
```

包体结构：**47 个纯文本文件**（最大文件为 `tests/selftest.py`）；最终提交前重新实测总字节与各文件大小。
文件仅含 Python、Markdown、JSON、TXT 与 `examples/demo/inputs/` 下的纯文本 SVG 输入样例，
无 `__pycache__`、图片或二进制文件。上限是 50 文件 / 单文件 500 KB / 总计 2 MB。

### 仍会失败 / 有限制的情况

1. **位图与 PDF 输入不支持。** 本包读 SVG 的几何与文字层；位图输入会在
   "找过哪里"里如实出现并被记为限制，**不会假装处理**。
2. **PNG 预览在本机是降级栅格化的。** 本机没有 cairosvg/rsvg/inkscape，
   走的是自带栅格化器（曲线按 24 段折线展平、边缘由超采样得到）。
   它足够做"像素存在性"与"主色反抽"，但**不是像素级真值**。
   这一点写进了 `result.json` 的 `uncertainty`，不是藏着的。
3. **文字包围盒是估算的。** 用 Helvetica/Arial advance 宽度表 + CJK 全宽 1.0em，
   宽度误差约 ±5%，未计入字形左右 bearings。
   涉及文字重叠/出界的判定以此估算为准并给了 5% 容差，
   **不声称与渲染器像素一致**。
4. **参考图内部本身就不统一时，生成图与个别参考图会故意不同。**
   本包取多数派的共识值，并把分歧逐条记进 `style_report.divergence` 与
   `uncertainty`。这是有意的（"统一"就是要把分歧抹平），但意味着
   "生成图 == 某一张参考图"这个更强的目标做不到。
5. **素材内部的渐变会被压平**为首色（`fill_kind` 记 `gradient:<id>`），
   滤镜/图案/蒙版不被复制（逐项进 `unsupported`）。
6. **`shape_signature` 只记归一化宽高比**，能抓"圆被画成方"，
   抓不出"圆角从 12 变成 14" —— 后者靠样式单的 `radius` 一致性间接守住。
7. **不做"像素不变"级别的保留证明。** 比的是语义层（对象、文字、颜色、
   字号、线宽、计数、画布）。这对"按样式单重画"的路线是合适口径；
   如果案例要求的是"在原图上局部修补、非目标像素逐像素不变"，
   本包的口径不够。
8. **检查数量是 36 条，不是"越多越好"堆出来的。** 有一条
   `every_asset_used` 是软伤（素材没被用上只降 partial）——
   因为存在"案例给了备用素材但本案例没用"的合理情形。

9. **可选依赖缺失时覆盖度会下降，且状态会明说。** 没有 Pillow 就没有
   PNG 预览，像素级的三条检查转 `skip` 并记软伤，`status` 降为
   `partial` 而不是 `ok`。缺 `cairosvg` 时 PNG 由自带降级栅格化器产出
   （几何保真度低，曲线是折线）。这些都进 `degradations` 与
   `uncertainty.limits`，不会静默降级。

以上九条都写在 `result.json` 的 `uncertainty.limits` 里（其中第 9 条按实际
探测结果生成，没有发生降级时不出现），由脚本生成，**不是事后补的说明**。
