#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_prep.py -- 第 1 步：读输入，产出「样式单 + 绘制计划 + 保留项清单」。

    python scripts/series_prep.py --input /input --out /app/work

产出（全部落在 work/）：
| 文件 | 内容 | 谁用 |
|---|---|---|
| `input_report.json` | 找过哪些目录、读到哪些文件、每项 sha256 | assemble 写进 result 的溯源 |
| `style.json` | **成品样式单**（可直接被下一张图复用） | render / check |
| `style_report.json` | 样式每个值从哪来（声明/观察/默认）+ 参考图分歧 | 人看的论证 |
| `plan.json` | 每张图要画什么（对象/素材/面板/图题/图注） | render |
| `invariants.json` | 必须保留项（逐项带出处与核法） | check |
| `assets.json` | 素材账（要求数/给到数/可用数/计划用数） | check |

**这一步是确定性的**：同样的输入两次运行，产物字节一致（JSON 键排序 + 数字
统一格式化）。有随机性就没有"跨图一致"可言。

退出码：0 正常；2 = 硬性做不下去（理由写进 stdout 的 `reason`）。
"""

from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K          # noqa: E402
import series_ingest as I       # noqa: E402
import series_style as S        # noqa: E402
import series_plan as P         # noqa: E402
import svg_objects as O         # noqa: E402
import svg_writer as W          # noqa: E402
import image_gen_client as IMG  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--out", default="/app/work")
    ap.add_argument("--max-figures", type=int, default=24)
    args = ap.parse_args()

    issues = K.Issues()
    K.ensure_dir(args.out)

    if not os.path.isdir(args.input):
        K.fail_out("no_input", {
            "reason": "输入目录不存在",
            "input": args.input,
            "hint": "本包要求 --input 指向 /input（内含 case.json 与 task.md）",
        })

    data = I.ingest(args.input, issues)
    raster_inputs = data.get("raster_inputs") or []
    img_cfg = os.path.join(args.input, "image_model.json")
    img_probe = IMG.probe_status(img_cfg if os.path.isfile(img_cfg) else None)
    image_model_status = {
        "used": False,
        "mode": "deterministic_svg",
        "protocol": "references/image-model-protocol.md",
        "local_adapter_configured": bool(img_probe.get("available")),
        "probe": img_probe,
        "requests": [],
        "note": ("本包确定性 SVG 路径不依赖生图模型；若运行环境提供了生图/视觉工具，"
                 "按 references/image-model-protocol.md 调用并把请求/产物登记到 "
                 "work/image_model_plan.json 与 work/image_model_raw/，再更新本文件的 "
                 "used/requests 字段（不得伪造调用）。"),
    }

    if not data.get("figures"):
        K.fail_out("no_figures", {
            "reason": "在输入里没有找到任何可读的图稿 SVG",
            "looked_in": data.get("looked_in"),
            "svg_found": [os.path.basename(p) for p in data["files"].get("svg", [])],
            "raster_inputs": raster_inputs,
            "hint": "支持 inputs/ materials/ data/ figures/ 及其下一层；"
                    "若只有 PNG/JPG/PDF 等位图输入，本包不会伪造可编辑 SVG 层："
                    "请按 references/image-model-protocol.md 调用平台生图/视觉工具，"
                    "或先用外部工具转为 SVG 素材后再走本确定性管线；"
                    "输入含位图时会在 input_report/uncertainty 如实登记。",
            "issues": issues.as_list(),
        })

    figures = data["figures"]
    if len(figures) > args.max_figures:
        issues.soft("too_many_figures",
                    "参考图稿 %d 张，超过单次处理上限 %d，只处理前 %d 张"
                    % (len(figures), args.max_figures, args.max_figures),
                    {"n_figures": len(figures), "cap": args.max_figures})
        figures = figures[:args.max_figures]

    # ---- 样式：默认 < 观察 < 声明 --------------------------------------
    # 声明必须取**原始样式单**（data["declared_style"]，只归一了键名）。
    # 早先用的是 ingest 已 resolve 过的 data["style"]：里面已经填满内置默认值，
    # 于是部分声明的 style.json 里没写的字段会被当成"声明"压过观察值，
    # 来源也被误标成 declared（provenance 说谎）。现在只把真的写过的键当声明。
    declared_raw = data.get("declared_style")
    if not isinstance(declared_raw, dict):
        declared_raw = {}
    declared_for_merge = {k: v for k, v in declared_raw.items()
                          if k not in ("resolved_from", "icons", "asset_icons")}
    declared_for_merge.pop("icons", None)
    declared_for_merge.pop("asset_icons", None)
    # palette 允许裸列表；先归一成 resolve_style/merge 认的对象形状
    if isinstance(declared_for_merge.get("palette"), list):
        declared_for_merge["palette"] = {
            "colors": list(declared_for_merge["palette"])}
    observed, style_report = S.derive_style(figures, declared_for_merge, issues)

    defaults = {k: v for k, v in W.DEFAULT_STYLE.items()
                if k in ("palette", "typography", "stroke", "object", "canvas",
                         "roles", "link", "consistent")}
    merged, srcmap = S.merge_priority(defaults, observed, declared_for_merge)
    merged["icons"] = data.get("icons_defs") or {}
    merged["asset_icons"] = data.get("asset_icon_map") or {}
    merged["name"] = (declared_raw.get("name")
                      or data.get("style", {}).get("name") or "series")

    # ---- 类型 -> 颜色：权威映射（D1 的修复点） --------------------------
    #
    # 「同一系列同类对象同色」这条，必须有**唯一一份**权威映射，否则渲染器
    # 与"交付出去给下一张图用的配置"会各算一套 —— 那就是"交付的样式单复现
    # 不出本系列的配色"这个缺陷的根。
    #
    # 权威来源按优先级：
    #   1. 案例在样式单里显式声明的 object_type_colors（那是要求，不是观察）
    #   2. 从参考图里量出来的共识（P.type_color_table；标记路径 + 无标记推断
    #      两条来路都量，同类多对象取多数票）
    #   3. 兜底：按类型名稳定哈希挑槽位（同图内避撞），并立刻折成具体色值
    #
    # 量出来的共识会**写回 merged**，于是它随 style.json / style_spec.json
    # 一起落盘，下一张图只读配置就能复现同一套配色。
    declared_type_colors = {k: v for k, v in
                            (declared_raw.get("object_type_colors")
                             or merged.get("object_type_colors") or {}).items()
                            if v}
    known_types = O.known_type_names(
        declared_for_merge, data.get("asset_icon_map") or {},
        (data.get("case") or {}).get("terms") or [])
    type_colors, type_color_conflicts = P.type_color_table(
        figures, known_types=known_types)
    if type_color_conflicts:
        issues.soft("type_color_inconsistent_in_input",
                    "参考图内部对同一对象类型画了不止一种填充色：%s —— "
                    "已取多数票，差异记进 style_report.divergence"
                    % "; ".join("%s=%s" % (k, v) for k, v
                                in sorted(type_color_conflicts.items())),
                    {"conflicts": type_color_conflicts})

    plan_types = sorted(set(P.all_object_types(figures, known_types=known_types))
                        | set(type_colors) | set(declared_type_colors))
    # 解析一份可用样式（palette 可能是裸列表、预设名等），兜底取色只读它
    base_style = W.resolve_style(merged)
    authoritative = dict(type_colors)           # 观察值打底
    authoritative.update(declared_type_colors)  # 声明值压过观察值
    # 全部类型一次裁决：观察/声明先落位，未覆盖的类型在**未被占用的槽位**里挑，
    # 槽位用尽则派生新色（不会两个缺失类型各自取到同一个槽）；顺手把
    # series:<i> 槽位引用折成具体 hex，交付配置里就是可读、可复现的色值。
    fixed = W.resolve_type_colors(
        dict(base_style, object_type_colors=authoritative),
        sorted(set(plan_types) | set(authoritative)))
    for t, v in fixed.items():
        if t in authoritative:
            ref = authoritative[t]
        else:
            ref = v
        if str(ref).startswith("series:") or str(ref).startswith("color:"):
            ref = W.role_color(base_style, ref)
        authoritative[t] = ref
    merged["object_type_colors"] = authoritative
    for t in sorted(authoritative):
        if t in declared_type_colors:
            srcmap["object_type_colors.%s" % t] = "declared"
        elif t in type_colors:
            srcmap["object_type_colors.%s" % t] = "observed"
        else:
            srcmap["object_type_colors.%s" % t] = "default"

    style = W.resolve_style(merged)
    style["provenance"] = srcmap
    style_report["provenance"] = dict(srcmap)

    style_path = os.path.join(args.out, "style.json")
    K.dump_json(style_path, S.style_document(style, provenance=srcmap))

    # ---- 计划 ----------------------------------------------------------
    prose = ""
    if data.get("task"):
        prose += data["task"].get("excerpt") or ""
    for k in ("task", "content", "description"):
        if isinstance(data["case"].get(k), str):
            prose += "\n" + data["case"][k]
    plans, roles = P.plan_figures(data["case"], figures, style,
                                  data.get("asset_icon_map") or {}, prose, issues)
    for pl in plans:
        pl["columns"] = None
    # 计划里的类型色**直接引用权威映射**，不再各算一套
    type_colors = {t: authoritative[t] for t in sorted(authoritative)}
    assets = P.asset_plan(data["case"], data.get("asset_ledger") or [], plans,
                          issues, style_asset_keys=list(
                              (merged.get("asset_icons") or {}).keys()))
    inv = data.get("invariants") or []
    unchanged = P.unchanged_set(figures)
    reqs = P.composition_requirements(plans, style, inv, issues)

    plan_doc = {
        "case_id": data["case"].get("case_id") or data["case"].get("id")
        or (data.get("task") or {}).get("path") or "unknown-case",
        "generated_by": "series_prep.py",
        "style_source": data.get("style_source"),
        "style_file": os.path.basename(style_path),
        "figures": plans,
        "figure_roles": roles,
        "type_colors": type_colors,
        "type_color_conflicts": type_color_conflicts,
        "assets": assets,
        "invariants": inv,
        "unchanged_text": unchanged,
        "requirements": reqs,
        "output_contract": data.get("output_contract") or [],
        "output_contract_key": data.get("output_contract_key"),
        "requested_format": data.get("requested_format"),
        "declared_assets_in_prose": data.get("declared_assets_in_prose") or [],
        "declared_counts_in_prose": data.get("declared_counts_in_prose") or [],
        "ambiguous_svgs": data.get("ambiguous_svgs") or [],
        "raster_inputs": raster_inputs,
        "image_model_usage": image_model_status,
        "limits": [],
    }

    # ---- 输入报告 ------------------------------------------------------
    rep = {
        "input_dir": data["input_dir"],
        "looked_in": data.get("looked_in"),
        "n_svg_found": len(data["files"].get("svg", [])),
        "n_figures": len(figures),
        "n_assets": len(data.get("asset_ledger") or []),
        "files": {k: [{"path": p, "sha256": _sha(p), "bytes": _size(p)}
                      for p in v]
                  for k, v in (data.get("files") or {}).items()},
        "case_loaded": data.get("case_loaded"),
        "case_error": data.get("case_error"),
        "task": {k: v for k, v in (data.get("task") or {}).items()
                 if k != "excerpt"} or None,
        "task_error": (data.get("task_error") if not data.get("task") else None),
        "style_source": data.get("style_source"),
        "asset_ledger": data.get("asset_ledger"),
        "asset_maps": data.get("asset_maps"),
        "raster_inputs": raster_inputs,
        "image_model": image_model_status,
        "figures": [{"id": ir["id"], "path": ir["path"], "sha256": ir["sha256"],
                     "viewbox": ir["viewbox"],
                     "n_elements": len(ir["elements"]),
                     "manifest": ir["manifest"],
                     "font_sizes": ir["font_sizes"],
                     "stroke_widths": ir["stroke_widths"],
                     "palette": ir["palette"],
                     "unsupported": ir["unsupported"],
                     "warnings": ir["warnings"],
                     "limits": ir["limits"]}
                    for ir in figures],
        "renderers_available": W.probe_renderers(),
    }

    # ---- 落盘 ----------------------------------------------------------
    K.dump_json(os.path.join(args.out, "input_report.json"), rep)
    K.dump_json(os.path.join(args.out, "style_report.json"), style_report)
    K.dump_json(os.path.join(args.out, "plan.json"), plan_doc)
    K.dump_json(os.path.join(args.out, "invariants.json"),
                {"invariants": inv, "unchanged_text": unchanged,
                 "requirements": reqs})
    K.dump_json(os.path.join(args.out, "assets.json"), assets)
    # 降级账本：prep 阶段的可选依赖缺失也要能传到 assemble
    K.dump_json(os.path.join(args.out, "degradations.json"),
                {"degradations": K.degradations(),
                 "capabilities": K.probe_capabilities()})
    K.dump_json(os.path.join(args.out, "image_model_status.json"),
                image_model_status)

    out = {
        "ok": True,
        "status": issues.status(),
        "work_dir": os.path.abspath(args.out),
        "case_id": plan_doc["case_id"],
        "figures": [p["figure_id"] for p in plans],
        "figure_roles": roles,
        "n_objects_total": sum(len(p["objects"]) for p in plans),
        "style_source": data.get("style_source", {}).get("origin"),
        "assets": {k: assets.get(k) for k in
                   ("required", "n_available", "n_usable", "n_used", "used")},
        "n_invariants": len(inv),
        "n_requirements": len(reqs),
        "n_unchanged_text": len(unchanged),
        "divergence": len(style_report.get("divergence") or []),
        "renderers_available": rep["renderers_available"],
        "issues": issues.as_list(),
    }
    K.emit(out)
    return 0


def _sha(p):
    try:
        return K.sha256_file(p)
    except OSError:
        return None


def _size(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return None


if __name__ == "__main__":
    sys.exit(main())
