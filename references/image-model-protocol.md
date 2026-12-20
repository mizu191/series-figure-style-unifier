# 生图模型协议（image-model protocol）

本文件说明：**当运行环境提供生图模型/视觉工具时，如何把生图模型用在系列图任务上；没有工具时如何回退，且不伪造调用记录。**

生图模型只用于生成或替换**素材/图标/示意图**，不是用来“让模型记住整套风格”。系列风格的一致性仍由 `style.json`（色板、字号、线宽、对象几何）和 `series_render.py` 的确定性渲染保证。

## 1. 何时调用

优先调用生图模型：
- 案例明确提供 PNG/JPG/PDF 等**栅格输入**，没有可编辑 SVG 图稿，且任务要求统一/修改其中对象；
- 需要**新增或替换**一个 SVG 管线里没有的素材/图标（例如案例只给文字描述，要求补一个装置图标）；
- 需要按参考图做**局部重绘/换素材**，且已有 `assets_map.json` 指明对象与素材对应关系。

不要调用生图模型：
- 已有 SVG 图稿且只是要统一颜色/字号/线宽/图标——直接用 `style.json` 重画；
- 需要修改科学数值、标签、单位、坐标或数据关系——这些必须来自输入并通过 `series_check.py` 核对；
- 想用生图模型“重画整套图”来追求风格一致——那会引入不可复算的变形，`series_check.py` 无法证明保留项。

## 2. 调用前准备（先落盘，再调用）

在 `work/` 写 `image_model_plan.json`，每个请求一条记录：

```json
{
  "schema_version": "1.0",
  "requests": [
    {
      "request_id": "img-001",
      "purpose": "restyle_asset",
      "target": "objects/o2/asset/incubator",
      "base_reference": "inputs/series/series_a.svg",
      "asset_reference": ["inputs/series/incubator.svg"],
      "prompt": "…按第 3 节模板填…",
      "negative_constraints": ["不要生成文字、数字、单位", "不要改变对象数量和相对位置"],
      "output_path": "work/image_model_raw/img-001.png",
      "tool": "<environment tool name>",
      "model": "<model name if known>"
    }
  ]
}
```

要求：
- `purpose` 只用 `new_asset` / `restyle_asset` / `replace_asset` / `raster_input_edit` 四类；
- 路径写相对案例输入或 `work/` 的真实路径，不写不存在的文件；
- 不把 API key、token、cookie 写进计划、日志或提交包。

## 3. 提示词模板

把下面模板中的 `{{...}}` 从案例实际读取，缺项写 `not_provided`，**不要自己编数值或术语**：

```text
TASK: Create or edit ONE reusable scientific illustration asset for a unified figure series.

STYLE LOCK (must match exactly):
- palette: {{style.palette.colors}}
- background: {{style.canvas.background}}
- font family: {{style.typography.family}}
- stroke width: {{style.stroke.width}} / thin {{style.stroke.thin}}
- canvas aspect: {{width}}x{{height}} (or asset aspect from reference)
- object geometry: rounded corners radius {{style.object.radius}}, flat vector-like, clean lines

REFERENCE IMAGES:
- figure reference: {{figure_reference}}
- asset reference(s): {{asset_reference}}

TARGET:
- object/asset: {{target_object_type}} (asset id: {{asset_id}})
- required count: {{count}}
- exact label/term to preserve (if renderer draws text, do NOT draw text):
  {{terms_from_terms_csv}}

EDIT / GENERATE INSTRUCTION:
{{only_this_change}}

HARD CONSTRAINTS:
- Do NOT add text, numbers, units, arrows, legends, or watermarks. Text is rendered by the deterministic SVG pipeline.
- Do NOT change scientific content, object count, relative positions, or labels not listed above.
- Keep the same visual grammar (flat colors, line style, corner radius, perspective) as the reference.
- Output transparent or white background; no photographic background, no shadows unless present in reference.
```

完整图稿（`full-compose`）时，额外列出每个对象的 `object_type`、数量、相对布局和素材映射；只让模型画**没有文字的素材/底图**，文字由 `series_render.py` 写入。

## 4. 调用与落盘

1. 优先使用运行环境提供的生图/视觉工具；工具名和参数以环境实际文档为准。
2. 若环境提供 OpenAI 兼容图像端点，可用本包 `scripts/image_gen_client.py`（见 `--help`）做薄封装；它只读环境变量/显式配置，**没有配置就返回不可用，不发请求**。
3. 生成结果统一保存到 `work/image_model_raw/`（不要直接覆盖输入），记录：
   - 请求 id、实际 prompt 的 sha256、模型/工具名、时间、输出文件 sha256、像素尺寸（Pillow 可用时）；
   - 任何重试或失败原因。
4. 进入正式 SVG 管线前，生成结果必须成为**可核验的 SVG 素材**：
   - 若工具输出位图，先用视觉/描摹工具转成 SVG（保留 `<text>` 或保持无文字），在 `assets_map.json` 中登记目标类型，再走 `series_prep.py → series_render.py → series_check.py`；
   - 未转换的位图只能放在 `work/image_model_raw/` 作为参考，**不能声称已进入确定性渲染或已通过跨图一致性检查**。
5. 若工具只返回整张图而不是可拆素材：把整图作为 `base_reference`，不要把它直接当 SVG 图稿解析；在 `result.json.image_model_usage` 写明 `used=true` 的产物路径与未纳入自动检查的原因。

若没有可用的生图/视觉工具：
- 按确定性 SVG 路径继续执行（现有 `series_prep/render/check/assemble` 可独立完成）；
- 在 `result.json.image_model_usage` 写 `used=false`、`mode="deterministic_svg"`、`reason="tool_not_available"`（由 `series_prep.py` 探测本地适配器；平台工具可用性由 Agent 如实补充）；
- 不伪造 prompt/响应/生成文件。

## 5. 生成后核验（必须做）

- **数量**：生成/替换的素材数量必须等于 `asset_count`/`assets` 声明，不多不少；
- **保留项**：用 `series_check.py` 核对输入中的数值、单位、标签、编号、对象类型和数量；生成图里若出现额外文字/数字，不能当作保留项通过；
- **风格**：生成素材的颜色要能在 `style_spec.json` 的 `object_type_colors` 中找到；线宽/字体由 SVG 管线统一，不靠模型猜；
- **可追溯**：`image_model_usage.requests[]` 记录每个请求的 `request_id`、`purpose`、`target`、`tool`、`model`、`output`、`sha256`、`status`，以及 `used_as_asset` 与否；
- **失败回退**：生成失败、被拒或质量不达标时，不污染既有 SVG；记录失败原因，继续用确定性路径，必要时在 `uncertainty` 中明确“未完成的生图请求”。

## 6. 边界

- 生图模型生成的图像**不是科学证据**，不能替代原始数据、图注或测量值；
- 不把生成图用于修改已有图的数值、坐标轴、标签或因果关系；
- 不把未核验的位图说成“可编辑 SVG”或“已通过一致性检查”；
- 没有工具时，确定性 SVG 路径仍是本包的首选生产路径。
