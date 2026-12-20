# series-figure-style-unifier

把同一论文/汇报里的一组科研插图统一成风格一致的系列图。面向「科研绘图｜G01 系列图的素材与
风格统一」（challenge-c6011c12）设计，也适用于任何"多张 SVG 插图需要统一配色/字体/图标/
对象画法，并复用给定素材"的场景。

## 目录

```
SKILL.md                入口（含 name/description frontmatter 与完整操作指引）
SUBMISSION.md           提交说明（好任务/好作品/好效果）
README.md               本文件
references/
  style-spec.md         样式单规范
  checks.md             检查清单与判据
  preserve-rules.md     保留项规范
  asset-reuse.md        素材复用与映射规范
scripts/
  svgkit.py             纯标准库 SVG/PNG 工具库（解析、渲染、栅格化、颜色）
  run.py                单命令流水线（ingest → 统一渲染 → 校验 → 组装交付物）
```

## 快速开始

```bash
python3 scripts/run.py --input /input --work /app/work --out /app/output
```

一条命令完成：读输入 → 建样式单 → 确定性重绘全部图稿（可编辑 SVG + PNG 预览）→ 从落盘产物
反抽实测值做跨图一致性与保留项核对 → 组装 `style_spec.json` / `asset_map.json` /
`verification.json` / `result.json` / `report.md`。

## 输入

```
/input/case.json        case_id、figures、style、objects、assets、asset_count、preserve、output_contract
/input/task.md          任务说明
/input/inputs/series/   图稿 SVG、style.json、assets_map.json、素材 SVG（及可选的 terms.csv）
```

## 输出

`/app/output/` 下的统一图稿（`figures/*.svg` + `*.png`）、可复用的 `style_spec.json` 与
`asset_map.json`、`verification.json`、以及满足 `output_contract` 的 `result.json`。

## 依赖

仅 Python 3 标准库。PNG 预览优先用 cairosvg（若环境已装），否则自动回退到内置的纯 Python
栅格化器，产出含点阵文字、数值、连线与箭头的真实像素预览；精确 Unicode 与完整图形以 SVG 为准。

上一轮输出的 `style_spec.json` 可直接作为新案例的 `style`：内嵌图标、素材映射与完整类型色映射
均可跨轮复用，新增图不必复制旧素材文件。
