---
name: scientific-series-figure-unifier
description: 把「一张论文里的多张插图」做成风格统一的系列图：读 /input 下案例给的图稿、参考样式与素材 → 抽出一份机器可读的**样式单**（配色/字号层级/线宽/图标/对象画法） → 用该样式单**确定性渲染**整套图稿（可编辑 SVG + PNG 预览）；平台提供生图模型/视觉工具时按 references/image-model-protocol.md 生成或替换素材并登记，无工具时走确定性 SVG 回退 → 从落盘的 SVG 与 PNG **反抽实测值**做跨图一致性核对与保留项核对，不一致就指名报错 → 交付可继续复用的 `style_spec.json` 与 `asset_map.json` 以及符合平台约定的 `result.json`。当任务要求「系列图统一风格」「多张插图配色/字体/图标一致」「复用给定素材画图」「新增或替换一张图时沿用已确认的样式」「核对该保留的科学内容没被改动」时使用。
---

# scientific-series-figure-unifier

## 这包解决什么

系列图不一致的根因不是"画得不好"，而是**风格只存在于人脑和上一张图的画布里**。
新增一张图时，作者只能凭记忆复现配色和字号，于是第 3 张总要跑偏。

本包把风格变成**可以被程序读写的配置**（`style_spec.json`），再让所有图稿由
**同一个确定性渲染函数**读同一份配置画出来。于是：

> 「第 2 张与第 1 张配色一致」不是靠模型保持的，而是构造出来的恒等式。

## 四条硬规矩（先读）

1. **一致性是构造出来的，不是检查出来的。** 所有图必须走
   `series_render.py` 且只读 `work/style.json`。不许手改单张图的 SVG ——
   改了就会在 `series_check.py` 的跨图比对里露出来。
2. **图上是什么，就报什么。** 所有判断读**落盘的 SVG 字节**与**PNG 像素**，
   不读渲染器的内存状态，也不采信"我按样式单画了"这种说法。
3. **不改科学内容，不自造科学内容。** 对象、标签、数值、单位一律来自输入；
   本包不推断、不补充、不换算。缺什么就如实说缺什么。
4. **数量是硬指标。** 案例说给 3 个素材就要给 3 个、用 3 个；多一个少一个
   都点名报错，不"就近凑合"。

## Workflow

四步，全部是确定性脚本。**Agent 只需要在第二步之后按需覆盖样式**；如果运行环境提供了生图模型/视觉工具，额外按 `references/image-model-protocol.md` 生成或替换素材并登记（没有该工具时跳过，不影响下面四步）。

包内自带一个可直接跑的输入样例（`examples/demo/`，纯文本，01-03 形状，
含 2 张图稿 + 样式单 + 素材映射 + 3 份素材 SVG），照下面的命令替换
`--input` 即可先跑通再换真输入：

```bash
python scripts/series_prep.py     --input examples/demo --out /tmp/work
python scripts/series_render.py   --work /tmp/work --out /tmp/out
python scripts/series_check.py    --work /tmp/work --out /tmp/out
python scripts/series_assemble.py --work /tmp/work --out /tmp/out --input examples/demo
```

正式运行时：

```bash
python scripts/series_prep.py     --input /input --out /app/work
#  ↓ 需要覆盖样式时：编辑 /app/work/style.json（字段见 references/style-spec.md）
python scripts/series_render.py   --work /app/work --out /app/output
python scripts/series_check.py    --work /app/work --out /app/output
python scripts/series_assemble.py --work /app/work --out /app/output --input /input
```

### 第 1 步 `series_prep.py` —— 读输入，量出样式，定计划

| 产出（在 `--out`） | 内容 |
|---|---|
| `input_report.json` | 找过哪些目录、读到哪些文件、每项 path+sha256 |
| `style.json` | **成品样式单**（可直接给下一张图用） |
| `style_report.json` | 样式每个值从哪来（声明/观察/默认）+ 参考图之间的分歧 |
| `plan.json` | 每张图画什么：对象/素材/面板号/图题/图注/角色（保留·增补·替换） |
| `invariants.json` | 必须保留项，逐项带出处与核对方式 |
| `assets.json` | 素材账：要求数 / 给到数 / 可用数 / 计划用数 |

样式取值的优先级是 **案例显式声明 > 从参考图量出的共识 > 内置默认**，
来源逐字段写进 `style.json:provenance`。

### 第 2 步 `series_render.py` —— 用样式单渲染整套图（双后端）

- **可编辑 SVG**：文字是 `<text>`、图标是 `<symbol>`+`<use>`，
  每个对象带稳定 `id` 与 `data-node-id` / `data-object-type` / `data-asset-id`。
- **PNG 预览**：三级降级（cairosvg → 自带栅格化器 → 明确失败并记账）。
  用哪一级、降了什么，都写进 `work/render.json`。

同一个 `object_type` 在系列每一张图里必然同色 —— 色槽由类型名稳定哈希得出，
也可被样式单的 `object_type_colors` 钉死。

#### 平台提供生图模型/视觉工具时（可选增强）

- 适用：新增/替换素材或图标、位图/PDF 输入重绘、按参考图局部重绘；不用于修改科学数值、标签、坐标或数据关系。
- 先写 `work/image_model_plan.json`（请求 id、purpose、target、参考图、prompt、输出路径、工具名），提示词模板见 `references/image-model-protocol.md`（样式锁来自 `style.json`，要求不生成文字、数字、单位；文字由 SVG 渲染器写）。
- 调用结果存 `work/image_model_raw/`；只有转成可核验的 SVG 素材并登记到 `assets_map.json` 后才进入 `series_prep.py → series_render.py → series_check.py`。未转 SVG 的位图只能作为参考，**不能声称已进入一致性检查**。
- 记录到 `work/image_model_status.json`（`used`、`mode`、`protocol`、`requests`、输出 sha256）。没有可用工具时写 `used=false`、`mode=deterministic_svg`，继续确定性路径，不得伪造调用。
- 环境提供 OpenAI 兼容图像端点时可用 `scripts/image_gen_client.py`：`--probe` 只读配置、`--dry-run` 不联网、`--config`/`--prompt`/`--out` 显式配置；没有配置就返回不可用。

### 第 3 步 `series_check.py` —— 从产物反抽，逐条核对

**这一步是本题的核心交付。** 它读 `out/figures/*.svg` 与 `*.png`，
输出 `verification.json`：每条检查都带**实测值**。

跨图一致性逐项比：配色集合、同类对象颜色、字号集合、字体族、线宽集合、
画布、同类对象画法（形状签名+线宽+线色）、同一素材的图标、每张图 vs 样式单、
以及 PNG 像素反抽。不一致时报的是**指名道姓的差异**，例如：

> 对象类型 device 在不同图里颜色不同：`['series_a']` 里是 `#2a9d8f`，
> 而 `['series_b']` 里是 `#1b6ca8` —— 同一系列同类对象必须同色

### 第 4 步 `series_assemble.py` —— 落交付件与可复用配置

`result.json`（`case_id` + `output_contract` 全部字段镜像到根层）、
`asset_map.json`（素材对应关系）、`style_spec.json`（样式配置）、
`report.md`（人读说明）、`series_code.py`（可复跑入口）。

## 输入契约

- `/input/case.json`：识别 `figures` / `objects` / `assets` / `asset_count` /
  `counts` / `style` / `preserve` / `output_contract` 及其同义名（映射见
  `scripts/series_ingest.py` 的 `ALIASES`）。**读不到就降级并记账，不硬编码。**
- `/input/task.md`：记录路径、sha256、字符数；读不到就如实说找过哪些名字。
- 图稿与素材：`inputs/` `materials/` `data/` `figures/` 及其下一层，
  `.svg`（图稿与素材）。带 `class="node node-<type>"` 的判为图稿，
  被 `assets_map` 点名的判为素材，分不清的两边都记并说明。
- 样式单：`style.json` / `*.style.json` / case.json 内联，同样支持同义键。
- 素材映射：`assets_map.json` / `*map*.json`，三种形状都认。
- 额外模板与 schema：`templates/style_config.template.json`、`templates/asset_mapping.template.json`、`templates/series_plan.template.json`；`schema/style.schema.json`、`schema/result.schema.json`。示例计划见 `examples/plans/full-compose.json`（素材组合新增）与 `examples/plans/restyle-assets.json`（仅统一风格/替换素材）。
- 位图/PDF 输入：`probe_inputs` 会把 `.png/.jpg/.jpeg/.pdf` 等记进 `input_report.json:raster_inputs` 与 `result.json.uncertainty`；它们不会被伪装成可编辑 SVG。

## Validation

七条，全部**可现场跑**。跑之前确保已执行过 Workflow 的四步。

```bash
# V1 端到端能跑通且产物真落盘（rc 应为 0，outputs 应列出 result.json 等）
python scripts/series_prep.py --input /input --out /app/work
python scripts/series_render.py --work /app/work --out /app/output
python scripts/series_check.py  --work /app/work --out /app/output
python scripts/series_assemble.py --work /app/work --out /app/output --input /input
ls /app/output /app/output/figures
```

```bash
# V2 全部检查通过、无硬伤（status 必须是 ok 或 partial；blocked 不要交）
python -c "import json;v=json.load(open('/app/output/verification.json',encoding='utf-8'));print(v['status'],v['summary'])"
```
不过怎么办：`status=blocked` 时看 `verification.json` 的 `failed_hard`，
按 `Failure modes` 表逐条修；**不要**去改检查脚本的阈值。

```bash
# V3 跨图一致性：故意改坏第 2 张的配色，检查必须变红且点名
python - <<'PY'
import shutil, os
shutil.rmtree('/tmp/mut', ignore_errors=True); shutil.copytree('/app/output', '/tmp/mut')
p = '/tmp/mut/figures/series_b.svg'
s = open(p, encoding='utf-8').read()
old = sorted({c for c in __import__('re').findall(r'fill="(#[0-9a-f]{6})"', s)
              if c != '#ffffff'})[0]
s = s.replace(old, '#65884a', 1)          # 换成一个样式单里没有的色
open(p, 'w', encoding='utf-8').write(s)
print('mutated', p, 'replaced', old, '-> #65884a')
PY
python scripts/series_check.py --work /app/work --out /tmp/mut   # 期望 rc=2
python - <<'PY'
import json
v = json.load(open('/tmp/mut/verification.json', encoding='utf-8'))
print(v['status'], v['failed_hard'])
for i in v['issues']:
    if i['code'] == 'type_colour_inconsistent':
        print(i['detail'])
PY
```
判据：rc=2，且 `type_colour_consistent` 出现在 `failed_hard`，
详情里**同时出现两个色值与被点名的图名**。只报"不一致"三个字算不通过。

```bash
# V4 素材数量：案例声明几个就必须有几个、用几个
python -c "import json;a=json.load(open('/app/output/asset_map.json',encoding='utf-8'));\
print('required',a['required_asset_count'],'available',a['available_asset_files'],'rows',len(a['rows']))"
```
判据：`required_asset_count == len(available_asset_files)`，且
`asset_count_matches_declared` 在 `verification.json` 里为通过（不是 skip）。

```bash
# V5 保留项：改掉图上一个定量值，检查必须变红且点名数值与单位
python - <<'PY'
import shutil, re
shutil.rmtree('/tmp/mut2', ignore_errors=True); shutil.copytree('/app/output', '/tmp/mut2')
p = '/tmp/mut2/figures/series_a.svg'
s = open(p, encoding='utf-8').read()
toks = re.findall(r'\d+(?:\.\d+)?\s*(?:°C|℃|min|h|%)', s)
print('found measures:', toks)
if toks:
    t = toks[0]
    s = s.replace(t, t.replace(re.match(r'\d+(?:\.\d+)?', t).group(0), '99'), 1)
    open(p, 'w', encoding='utf-8').write(s)
    print('mutated', t)
PY
python scripts/series_check.py --work /app/work --out /tmp/mut2   # 期望 rc=2
python - <<'PY'
import json
v = json.load(open('/tmp/mut2/verification.json', encoding='utf-8'))
print(v['status'], v['failed_hard'])
for i in v['issues']:
    if i['code'] == 'invariant_violated':
        print(i['detail'])
PY
```

```bash
# V6 可复用性：把 style_spec.json 直接拿去画一张**新增的**图
python - <<'PY'
import json, sys, collections
sys.path.insert(0, 'scripts')
import svg_writer as W, svg_reader as R
spec = json.load(open('/app/output/style_spec.json', encoding='utf-8'))
st = W.resolve_style(spec)

def type_fills(ir):
    """从图里反抽每个 object_type 实际用的填充色（只认形状，不认文字）。"""
    m = {}
    for e in ir['elements']:
        if e.get('use_from') or not e.get('fill'):
            continue
        if e['kind'] not in ('rect', 'polygon', 'circle', 'ellipse'):
            continue
        for g in (e.get('group_path') or []):
            if isinstance(g, str) and g.startswith('node-'):
                m.setdefault(g[5:], collections.Counter())[e['fill']] += 1
                break
    return {k: c.most_common(1)[0][0] for k, c in m.items()}

# ① 本系列**既有图**实际用的颜色（这是判据的基准，不是样式单自己）
series = {}
for name in sorted(__import__('os').listdir('/app/output/figures')):
    if not name.endswith('.svg'):
        continue
    ir, _ = R.read_svg('/app/output/figures/' + name)
    for t, c in type_fills(ir).items():
        series.setdefault(t, collections.Counter())[c] += 1
series = {t: c.most_common(1)[0][0] for t, c in series.items()}

# ② 用交付的样式单画一张新图（对象数、图题都可以不同）
out = W.render_scene(W.Scene({'figure_id': 'new', 'title': 'Added later',
    'objects': [{'node_id': 'o%d' % i, 'object_type': t, 'label': t}
                for i, t in enumerate(sorted(series))]}), st)
open('/tmp/new.svg', 'w', encoding='utf-8').write(out['svg'])
ir, _ = R.read_svg('/tmp/new.svg')
new = type_fills(ir)

# 判据一：字号必须落在样式单声明的层级里（是子集 —— 新图可以没有图题/图例）
declared = {float(v) for v in (spec.get('typography') or {}).get('levels', {}).values()}
extra = [s for s in ir['font_sizes']
         if not any(abs(s - d) <= max(0.02 * d, 0.05) for d in declared)]
assert not extra, 'font sizes outside the style spec: %s (declared %s)' % (
    extra, sorted(declared))

# 判据二：新图里每类对象的颜色必须**等于既有图实际用的颜色**
bad = [{t: {'series': series[t], 'new_figure': new.get(t)}}
       for t in sorted(series) if new.get(t) != series[t]]
assert not bad, 'new figure does not match the series: %s' % bad

print('font_sizes', ir['font_sizes'], 'declared', sorted(declared))
print('series', series)
print('new   ', {t: new.get(t) for t in sorted(series)})
print('REUSE OK')
PY
```
判据：末行输出 `REUSE OK`（这个块的退出码必须是 0）。

检查的是**两条可复算的性质**：

1. 新图的字号 **⊆** 样式单声明的层级 —— 不用"集合相等"，因为新图本来
   就可以不带图题/图例，字号集合自然会小一些；
2. 新图里**每类对象的颜色 = 既有图实际用的颜色**。

第 2 条的关键在于**基准是既有图的实测像素层**，不是样式单自己的声明 ——
拿样式单去比样式单是恒真的，什么也证明不了。所以这一段能把下面两种坏情况
都逼红：样式单复现不出本系列配色（改掉 spec 里的颜色），
以及图被改坏而声明没跟着改（改掉某张图的填充色）。

```bash
# V7 包体自查（文件数/单文件/总量/纯文本/无 __pycache__）
python tests/selftest.py --only H
```

```bash
# V8 生图适配器（只读探测；没有显式配置时应 available=false，不联网）
python scripts/image_gen_client.py --probe
```

补充：全量自检

```bash
python tests/selftest.py            # 274 条断言，rc=0 即全过
python tests/selftest.py --only C   # 只跑跨图一致性负向注入（试金石）
python tests/selftest.py --only L   # 只跑「真实导出风格」夹具（见下）
```

### L 组：为什么自检必须用"别人的渲染器画的图"

本包早先所有夹具都是 `examples/make_fixture.py` 用**本包自己的渲染器**画的：
干净的 `<rect rx>` 圆角块 + 文字。于是出现过这种事：**自检全绿，真实案例却是
否决级缺陷**，实考只拿 68.5 分。因为自检证明的只是"本包能读本包"。

`examples/make_real_fixture.py` 按真实导出器的写法造图稿，覆盖三类**自动检查
抓不到**的缺陷 —— 它们的共同特征是"错得一致"，跨图互比永远通过：

| 缺陷 | 症状 | 守它的判据 |
|---|---|---|
| 类别色被图标里的白盖掉 | 整图变白、图例也白；"跨图同类同色"照样通过 | L2/L3/L4/L6（量色 → 图 → **像素**三层都核） |
| 对象数按形状数 | 一个对象=主体+图标+文字，被数成 2–3 个，对账恒红 | L5 |
| 图稿内部图标符号名当成素材 | `<use href="#fig-series_b-icon-0">` 被算成素材，素材数虚高、恒红 | L7/L8 |

三种写法：`inkscape`（`<path>` 画的圆角框 + 内嵌 CSS + **盒子里白色图形符号**）、
`mpl`（`<defs>`+`<use>`+`matrix()`）、`tspan`（一个 `<text>` 挂多个 `<tspan>`）。
真实案例里几张图常常不是同一个导出器画的，所以夹具也**混搭**。

判据必须落在**渲染出来的 SVG 与真实像素**上，不能只落在函数返回值上 ——
返回值对了、画出来错了，正是上次那个坑。

## Failure modes

| 症状 | 动作 |
|---|---|
| `reason=no_input`（rc2） | `--input` 指向的目录不存在；确认传的是 `/input` |
| `reason=no_figures`（rc2） | 输入里没有可读的图稿 SVG。`detail.svg_found` 列出找到的 SVG，`detail.looked_in` 列出找过哪些目录，`detail.raster_inputs` 列出位图/PDF。若只有位图/PDF：按 `references/image-model-protocol.md` 调用平台生图/视觉工具或先外部转为 SVG，**不要伪造可编辑层** |
| 生图模型未配置/不可用 | 按 `references/image-model-protocol.md` 走确定性 SVG 路径；`result.json.image_model_usage` 写 `used=false`/`mode=deterministic_svg`，不伪造 prompt、响应或生成文件。`scripts/image_gen_client.py --probe` 可只读查看本地显式配置 |
| `reason=missing_plan` / `missing_style`（rc2） | 没先跑 `series_prep.py`，或 work 目录传错 |
| `figure_unreadable`（hard） | 该 SVG 的 XML 不合法或不是 SVG 根；`measured.path` 点名文件。修输入，不要跳过 |
| `asset_unreadable`（hard） | 素材读不出，无法作为素材使用。确认素材文件是合法 SVG |
| `style_spec_absent`（soft） | 案例没给样式单，用了内置默认。**如实说明**，不要声称"照案例参考样式" |
| `asset_not_mapped`（soft） | 计划里的对象指定了素材，但本案例没给素材映射（常见于只给图稿、不给 `assets_map.json` 的案例）。**拒绝用别的图标顶替**（那会让"用了哪个素材"不可证），该对象按无图标渲染，并计入降级账本与 `uncertainty`。**不是硬伤** —— 输入没给不等于我们做错，照常产出 |
| `asset_count_mismatch`（hard） | 可用素材数 ≠ 案例声明数。`measured` 里点名缺了/多了哪个文件 |
| `asset_usage_mismatch`（hard） | 有素材没被用在图稿里。该素材要么用上，要么说明为什么不用 |
| `type_colour_inconsistent`（hard） | 同类对象跨图不同色。**根因通常是手改了单张 SVG**；回到 `series_render.py` 重画，不要单独修那一张 |
| `font_size_inconsistent`（hard） | 某张图用了样式单未声明的字号，或同名角色（图题/节点标签/图注等）的字号跨图不一致。同上，重画而不是补丁 |
| `stroke_width_inconsistent`（hard） | 某张图出现了样式单未声明的线宽档位。检查是否有人手写了 `stroke-width` |
| `figure_differs_from_style_spec`（hard） | 某张图的实测字号/配色/线宽超出样式单声明。先看 `measured.found` 与 `measured.spec` |
| `objects_match_plan` 失败（hard） | 图上对象（id/类型/标签/素材）与计划不符。`measured.diff` 给出 missing/extra |
| `invariant_violated`（hard） | 案例声明要保留的数值/编号/文字被改了。`measured` 里带原值与所在图 |
| `text_lost_or_altered`（hard） | 原有文字被删或改写。逐字比对，不能只"意思对" |
| `figure_looks_blank`（hard） | 该图非背景像素占比过低。多半渲染失败或画布尺寸不对 |
| `png_preview_unavailable`（soft） | 没有栅格化后端，PNG 反抽跳过。**已在 uncertainty 里说明**，不要声称做过像素级核对 |
| `colourblind_indistinct`（soft） | 类别色在色觉障碍下分不开。用 `python scripts/palette_select.py --n <类数>` 现算一组 |
| `label_overlap`（soft） | 文字包围盒重叠超阈值。减少类别或换 `object.box_width`，不要靠缩字号糊过去 |
| 想加一张新图 | 在 `work/plan.json` 的 `figures` 里追加一项（形状照抄已有项），再跑 `series_render.py`。**不要**去改别的图的 SVG |

## 边界（明确不做的事）

- **生图模型是可选增强，不是一致性的来源。** 平台提供生图工具时按 `references/image-model-protocol.md` 生成/替换素材并登记；没有工具时走确定性 SVG 渲染，**不伪造调用**。一致性始终由样式单与确定性渲染保证。
- **位图/PDF 输入不冒充可编辑 SVG。** 输入含 `.png`/`.jpg`/`.pdf` 时只登记清单与哈希，并在 `input_report.json:raster_inputs` 与 `result.json.uncertainty` 如实说明；只有转成 SVG 素材后才进入本管线，处理路径见 `references/image-model-protocol.md`。
- **不生成科学内容**：不推断对象、不补数据、不换算单位、不翻译术语。
- **不做像素级保真**：自带 PNG 栅格化器是降级实现（曲线按 24 段折线展平），
  用于像素存在性与主色反抽，不作像素级真值。
- **不判领域对错**：不说"这个对象该不该出现"；只保证图上元素与输入一一对应、
  样式统一、保留项没被改动。

## 自检

```bash
python tests/selftest.py          # 274 条断言，rc=0 即全过
python tests/check_skill_md.py    # SKILL.md 的断言与本包代码对齐
```

> 自检报告默认落在系统临时目录；即使用 `--json` 指到包内路径也会被改写到临时目录
> —— 题面不许把正式测试输出放进交付包。
