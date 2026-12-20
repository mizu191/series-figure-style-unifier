#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_assemble.py -- 第 4 步：把产物组装成交付件与**可复用配置**。

    python scripts/series_assemble.py --work /app/work --out /app/output \\
        [--case /input/case.json] [--input /input]

产出：
| 文件 | 作用 |
|---|---|
| `result.json` | `case_id` + `output_contract` 全部字段**镜像到根层** + 状态与不确定性 |
| `asset_map.json` | **素材对应关系**：哪个对象用了哪个素材、素材文件的 sha256、图标名 |
| `style_spec.json` | **样式配置**：本系列的配色/字号/线宽/画布（可直接拿去画下一张） |
| `verification.json` | 逐条检查 + 实测值（check 步已写，这里确保它在） |
| `report.md` | 人读的交付说明：做了什么、怎么核的、哪些没做 |

三条立场：

1. **状态来自检查，不来自心情**。`status` 直接取 `series_check` 的硬/软伤结论；
   有硬伤时 rc=2，但**照样把产物写全**（留一个"看不出崩过"的结果文件比崩更糟）。
2. **合同字段交内容，不交文件名**。`figures` 交实际路径+字节+sha256；
   给不出的字段如实记 `null` 并写明原因，不塞无关数据充数。
3. **可复用配置是一等交付物**。`asset_map.json` 与 `style_spec.json` 是给"下一张图"
   读的，不是给人看的说明 —— 所以键名稳定、单位写明、入口列清楚。
"""

from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K      # noqa: E402
import svg_reader as R      # noqa: E402
import series_check as C    # noqa: E402


# ---------------------------------------------------------------------------
# 合同字段 -> 真实内容
# ---------------------------------------------------------------------------

def build_context(work, out, case):
    plan, _ = K.load_json(os.path.join(work, "plan.json"), default={})
    style_doc, _ = K.load_json(os.path.join(work, "style.json"), default={})
    drawn, _ = K.load_json(os.path.join(work, "drawn.json"), default={})
    render, _ = K.load_json(os.path.join(work, "render.json"), default={})
    inp, _ = K.load_json(os.path.join(work, "input_report.json"), default={})
    style_rep, _ = K.load_json(os.path.join(work, "style_report.json"), default={})
    assets, _ = K.load_json(os.path.join(work, "assets.json"), default={})
    inv_doc, _ = K.load_json(os.path.join(work, "invariants.json"), default={})
    deg_doc, _ = K.load_json(os.path.join(work, "degradations.json"), default={})
    img_doc, _ = K.load_json(os.path.join(work, "image_model_status.json"),
                             default={})
    plan = plan if isinstance(plan, dict) else {}
    style_doc = style_doc if isinstance(style_doc, dict) else {}
    drawn = drawn if isinstance(drawn, dict) else {}
    deg_doc = deg_doc if isinstance(deg_doc, dict) else {}
    fig_dir = os.path.join(out, "figures")

    figures = []
    for rec in drawn.get("figures") or []:
        fid = rec.get("figure_id")
        svg_p = os.path.join(fig_dir, "%s.svg" % fid)
        png_p = os.path.join(fig_dir, "%s.png" % fid)
        figures.append({
            "figure_id": fid,
            "role": (plan.get("figure_roles") or {}).get(fid),
            "svg": {"path": K.rel(svg_p, out), "bytes": _size(svg_p),
                    "sha256": _sha(svg_p)},
            "png": ({"path": K.rel(png_p, out), "bytes": _size(png_p),
                     "sha256": _sha(png_p),
                     "renderer": ((rec.get("png") or {}).get("detail") or {}).get(
                         "renderer")}
                    if os.path.exists(png_p) else None),
            "n_objects": len(rec.get("objects") or []),
            "object_types": sorted({o.get("object_type")
                                    for o in rec.get("objects") or []}),
            "assets_used": sorted({o.get("asset")
                                   for o in rec.get("objects") or []
                                   if o.get("asset")}),
            "fonts": rec.get("fonts"),
            "font_sizes": rec.get("font_sizes"),
            "stroke_widths": rec.get("stroke_widths"),
            "palette": rec.get("palette"),
            "viewbox": rec.get("viewbox"),
            "icons_used": rec.get("icons_used"),
        })

    ctx = {
        "figures": figures,
        "figure_ids": [f["figure_id"] for f in figures],
        "style_spec": style_doc,
        "style_report": style_rep,
        "plan": plan,
        "assets": assets,
        "invariants": inv_doc.get("invariants") or [],
        "unchanged_text": inv_doc.get("unchanged_text") or [],
        "requirements": inv_doc.get("requirements") or [],
        "input_report": inp,
        "case": case or {},
        "render": render,
        "out": out,
        "degradations_from_work": deg_doc.get("degradations") or [],
        "image_model_usage": (img_doc if isinstance(img_doc, dict) else {}) or {
            "used": False, "mode": "deterministic_svg",
            "protocol": "references/image-model-protocol.md",
            "local_adapter_configured": False,
            "requests": [],
            "note": "work/image_model_status.json 缺失；按未调用生图模型记录。",
        },
    }
    return ctx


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


def _mirror(key, ctx):
    """给每个合同字段挑一份**真内容**。挑不到返回 (None, 原因) —— 不编。"""
    k = str(key).lower()
    if k == "case_id":
        return None, "由脚本自己写（规范根键，不许被合同字段覆盖）"
    if "image_model" in k or "generation" in k or "生图" in k:
        return ctx.get("image_model_usage") or {}, None
    if any(t in k for t in ("figure_paths", "figures", "figure_files",
                            "artifacts", "image", "drawings", "files")):
        return ctx["figures"], None
    if "caption" in k or "figure_note" in k or "legend" in k:
        caps = {f["figure_id"]: (next(
            (p.get("caption") for p in ctx["plan"].get("figures") or []
             if p.get("figure_id") == f["figure_id"]), None))
            for f in ctx["figures"]}
        return caps, None
    if "asset_map" in k or "asset_mapping" in k or k in ("assets", "materials",
                                                         "asset_correspondence"):
        return _asset_map_doc(ctx), None
    if "style" in k or "config" in k or "spec" in k or "theme" in k:
        return ctx["style_spec"], None
    if "verif" in k or "check" in k or "quality" in k or "validat" in k:
        vp = os.path.join(ctx["out"], "verification.json")
        v, _ = K.load_json(vp, default=None)
        if isinstance(v, dict):
            return {"summary": v.get("summary"), "status": v.get("status"),
                    "failed_hard": v.get("failed_hard"),
                    "failed_soft": v.get("failed_soft"),
                    "path": K.rel(vp, ctx["out"])}, None
        return None, "verification.json 还没生成"
    if "preserv" in k or "invariant" in k or "retain" in k or "unchanged" in k:
        return {"invariants": ctx["invariants"],
                "unchanged_text": ctx["unchanged_text"],
                "requirements": ctx["requirements"]}, None
    if "consisten" in k or "unif" in k or "harmon" in k:
        vp = os.path.join(ctx["out"], "verification.json")
        v, _ = K.load_json(vp, default=None)
        rows = [r for r in ((v or {}).get("checks") or [])
                if "consist" in r.get("check", "") or "matches_spec" in
                r.get("check", "") or "consistent" in r.get("check", "")]
        return {"checks": rows,
                "n_checks": len(rows),
                "all_passed": all(r.get("ok") for r in rows) if rows else None}, None
    if "source" in k or "input" in k or "provenance" in k or "lineage" in k:
        return {"input_dir": ctx["input_report"].get("input_dir"),
                "files": ctx["input_report"].get("files"),
                "case_loaded": ctx["input_report"].get("case_loaded"),
                "task": ctx["input_report"].get("task"),
                "style_source": ctx["input_report"].get("style_source")}, None
    if "summary" in k or "overview" in k or k in ("result", "report"):
        return _summary_doc(ctx), None
    if "uncertain" in k or "limit" in k or "caveat" in k or "risk" in k:
        return _uncertainty(ctx), None
    if "count" in k or "n_" in k or k == "n":
        return {"n_figures": len(ctx["figures"]),
                "n_objects": sum(f["n_objects"] for f in ctx["figures"]),
                "n_assets_available": ctx["assets"].get("n_available"),
                "n_assets_used": ctx["assets"].get("n_used"),
                "per_figure": {f["figure_id"]: f["n_objects"]
                               for f in ctx["figures"]}}, None
    if "code" in k or k.endswith("_py") or "script" in k:
        p = os.path.join(ctx["out"], "series_code.py")
        if os.path.exists(p):
            return {"path": K.rel(p, ctx["out"]), "sha256": _sha(p),
                    "note": "本包产出的可复跑脚本，与本包真实出图共用同一入口"}, None
        return None, "可复跑脚本还没生成"
    if "style_spec_path" in k or k.endswith("path"):
        return {"style_spec.json": K.rel(os.path.join(ctx["out"], "style_spec.json"),
                                         ctx["out"]),
                "asset_map.json": K.rel(os.path.join(ctx["out"], "asset_map.json"),
                                        ctx["out"])}, None
    if "format" in k or "dpi" in k or "resolution" in k or "export" in k:
        return {"formats": ["svg"] + (["png"] if any(f["png"] for f in
                                                     ctx["figures"]) else []),
                "editability": "SVG 内文字为 <text>、图标为 <symbol>+<use>，可继续编辑",
                "png_renderer": sorted({(f["png"] or {}).get("renderer")
                                        for f in ctx["figures"] if f["png"]})}, None
    return None, "本包不知道该字段应当填什么（未识别的合同键）"


def _asset_map_doc(ctx):
    """素材对应关系 —— 可继续复用的那张表。

    这里的 `asset_file` **解析回真实的素材文件名**（带扩展名）+ 它的 sha256。
    计划里记的可能是映射表的键（`sample_tube`）也可能是文件名
    （`sample_tube.svg`），两种都接受，但交付出去的一律是**能被直接找到的那一份**。
    """
    amap = (ctx["style_spec"].get("asset_icons") or {})
    ledger_rows = ctx["input_report"].get("asset_ledger") or []
    by_key = {}
    for a in ledger_rows:
        f = a.get("file")
        if not f:
            continue
        by_key[f] = a
        by_key[os.path.splitext(f)[0]] = a
        icon = a.get("icon")
        if icon:
            by_key.setdefault(icon, a)

    def resolve(asset_id):
        if not asset_id:
            return None
        s = str(asset_id)
        return by_key.get(s) or by_key.get(os.path.basename(s)) or \
            by_key.get(os.path.splitext(os.path.basename(s))[0])

    rows = []
    for f in ctx["figures"]:
        for o in (ctx["plan"].get("figures") or []):
            if o.get("figure_id") != f["figure_id"]:
                continue
            for ob in o.get("objects") or []:
                a = ob.get("asset")
                if not a:
                    continue
                led = resolve(a) or {}
                real = led.get("file") or os.path.basename(str(a))
                rows.append({
                    "figure_id": f["figure_id"],
                    "node_id": ob.get("node_id"),
                    "object_type": ob.get("object_type"),
                    "label": ob.get("label"),
                    "asset_id_in_plan": a,
                    "asset_file": real,
                    "icon_id": led.get("icon") or amap.get(real) or
                    amap.get(os.path.splitext(real)[0]),
                    "asset_sha256": led.get("sha256"),
                    "asset_usable": led.get("usable", None),
                })
    return {
        "schema": "series-asset-map/v1",
        "how_to_reuse": (
            "新增一张图时，按 figure_id/node_id 查本表，给新对象沿用同一 "
            "asset_file + icon_id；把 asset_file 放进新案例的素材目录，"
            "并在 style_spec.json 的 asset_icons 里保持同样的键，"
            "渲染器就会用同一个图标。asset_sha256 用于确认素材没有被换掉。"),
        "keys": {
            "figure_id": "图稿标识（输入文件名去扩展名）",
            "node_id": "该图内的对象标识",
            "asset_id_in_plan": "计划/图稿里记的素材标识（可能是文件名或去扩展名）",
            "asset_file": "解析后的真实素材文件名（带扩展名，可直接去找）",
            "icon_id": "该素材在 style_spec.json:icons 里的图标键",
            "asset_sha256": "素材文件的字节哈希（防止素材被换掉而没人发现）",
            "asset_usable": "该素材的几何是否成功读入（false 表示文件在但没用上）",
        },
        "asset_files": sorted({r["asset_file"] for r in rows}),
        "required_asset_count": ctx["assets"].get("required"),
        "available_asset_files": ctx["assets"].get("available_files"),
        "rows": rows,
    }


def _summary_doc(ctx):
    return {
        "figures": ctx["figure_ids"],
        "figure_roles": ctx["plan"].get("figure_roles"),
        "n_objects_total": sum(f["n_objects"] for f in ctx["figures"]),
        "assets": ctx["assets"],
        "palette": (ctx["style_spec"].get("palette") or {}).get("colors"),
        "font_levels": (ctx["style_spec"].get("typography") or {}).get("levels"),
        "style_origin": (ctx["input_report"].get("style_source") or {}).get("origin"),
    }


def _uncertainty(ctx):
    """不确定性如实列清。**不许把没做的事写成做了。**"""
    styles = ctx["style_spec"]
    limits = list((ctx["style_report"].get("limits") or []))
    lim = [
        "文字包围盒是**估算**的（advance 宽度表，±5%），"
        "涉及文字重叠/出界的判定以此为准，不声称与渲染器像素一致。",
        "自带 PNG 栅格化器（png_fallback）的曲线按 24 段折线展平、边缘由超采样"
        "得到，用作像素存在性与主色反抽，**不作像素级真值**。",
        "本包**不生成任何新的科学内容**：对象、标签、数值一律来自输入，"
        "不推断、不补充、不改写单位。",
    ]
    # 可选依赖缺失/降级：逐条如实列出。降级本身可接受，"降级了却不说"不可接受。
    deg = ctx.get("degradations") or []
    if deg:
        lim.append("本次运行发生了 %d 类依赖降级（详见 degradations 字段）：%s"
                   % (len(deg),
                      "；".join(d["detail"] for d in deg[:4])))
    caps = ctx.get("capabilities") or {}
    if caps:
        missing = sorted(k for k, v in caps.items() if v is False)
        if missing:
            lim.append("环境里不可用的可选能力：%s —— 相关路径已降级，"
                       "见 degradations。" % missing)
    png_renderers = sorted({(f["png"] or {}).get("renderer")
                            for f in ctx["figures"] if f["png"]})
    if png_renderers and png_renderers != ["cairosvg"]:
        lim.append("本机没有 cairosvg/rsvg/inkscape，PNG 预览由自带降级栅格化器产出"
                   "（实际用的是 %s）；若依赖高保真栅格化，请在装有 cairosvg 的"
                   "环境重跑。" % png_renderers)
    div = ctx["style_report"].get("divergence") or []
    if div:
        lim.append("参考图稿之间存在 %d 处样式分歧（见 style_spec.json 的 "
                   "provenance 与 work/style_report.json 的 divergence）："
                   "生成图取的是共识值，因此与个别参考图**故意不完全相同**。"
                   % len(div))
    uns = []
    for f in (ctx["input_report"].get("figures") or []):
        for u in f.get("unsupported") or []:
            uns.append({"figure": f.get("id"), **u})
    if uns:
        lim.append("输入图里有 %d 处本读取器不解析的标签（滤镜/图案/蒙版/位图等），"
                   "已逐项记在 input_report.json:unsupported，"
                   "相关视觉效果**未被复制**。" % len(uns))
    raster = ctx["input_report"].get("raster_inputs") or []
    if raster:
        lim.append("输入包含 %d 个位图/PDF 文件（%s）：只登记清单与哈希，"
                   "未将其伪装成可编辑 SVG；若需按图稿处理，按 "
                   "references/image-model-protocol.md 调用生图/视觉工具，"
                   "或先外部转成 SVG 素材再重跑本管线。"
                   % (len(raster), [r.get("file") for r in raster[:6]]))
    img = ctx.get("image_model_usage") or {}
    if not img.get("used"):
        lim.append("本次未调用生图模型（mode=%s；本地适配器配置=%s）："
                   "系列一致性由确定性 SVG 渲染与 series_check.py 保证；"
                   "若平台提供生图工具，按 references/image-model-protocol.md "
                   "登记请求与产物后再更新 image_model_usage，不得事后伪造。"
                   % (img.get("mode") or "deterministic_svg",
                      bool(img.get("local_adapter_configured"))))
    unrec = ctx.get("_unrecognized_contract") or []
    if unrec:
        lim.append("output_contract 里有 %d 个字段本包无法给出对应内容，"
                   "已在 result.json 根层置 null 并在此说明：%s"
                   % (len(unrec), unrec))
    return {"limits": lim, "renderers": ctx["input_report"].get(
        "renderers_available"), "style_divergence": div,
        "unsupported_in_input": uns,
        "degradations": deg,
        "capabilities": caps}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

#: 规范根键：这些键的含义由本包**定义**（不是合同说了算），合同字段不许覆盖。
#: `case_id`/`status` 被覆盖过是历史事故；`figures`/`style_spec`/`asset_map`/
#: `verification` 则是"合同字段名恰好等于规范字段名"，那种情况本来就是一回事，
#: 交给 `ALIAS_TO_CANONICAL` 直接复用规范内容，不算冲突。
GUARDED_ROOT_KEYS = {"case_id", "status", "result", "ok"}

#: 合同字段名 -> 规范内容键。同名同义时直接复用，免得写出 `_contract_xxx` 这种
#: 冗余副本（那也是"结果文件里两坨一样的数据"）。
ALIAS_TO_CANONICAL = {
    "figures": "figures",
    "style_spec": "style_spec",
    "asset_map": "asset_map",
    "verification": "verification",
    "image_model_usage": "image_model_usage",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default=None)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    args = ap.parse_args()

    case_path = args.case or os.path.join(args.input, "case.json")
    case, _err = K.load_json(case_path, default={})
    if not isinstance(case, dict):
        case = {}

    plan, _e = K.load_json(os.path.join(args.work, "plan.json"), default={})
    if not isinstance(plan, dict) or not plan.get("figures"):
        K.fail_out("missing_plan", {
            "reason": "work/plan.json 缺失或没有 figures，无法组装交付件",
            "hint": "依次跑 series_prep.py → series_render.py → series_check.py",
            "work": args.work})

    ctx = build_context(args.work, args.out, case)
    # 降级账本与能力探测：**贯穿整条链**（prep/render 记的写在 work 里，
    # 这里汇总；本次进程内发生的合并进来）。这两个值必须进 result.json ——
    # 降级了却不说，等于没说。
    merged_deg = list(ctx.get("degradations_from_work") or [])
    seen_codes = {d.get("code") for d in merged_deg}
    for d in K.degradations():
        if d.get("code") not in seen_codes:
            merged_deg.append(d)
    ctx["degradations"] = merged_deg
    ctx["capabilities"] = K.probe_capabilities()
    K.ensure_dir(args.out)

    # 1) 可复用配置先落盘（合同字段可能引用它们）
    amap = _asset_map_doc(ctx)
    K.dump_json(os.path.join(args.out, "asset_map.json"), amap)
    spec = dict(ctx["style_spec"])
    spec["reuse"] = {
        "how_to_reuse": (spec.get("usage") or {}).get("how_to_reuse"),
        "how_to_add_one_figure": (spec.get("usage") or {}).get(
            "how_to_add_one_figure"),
        "stable_entry_points": (spec.get("usage") or {}).get(
            "stable_entry_points"),
        "asset_map_file": "asset_map.json",
    }
    K.dump_json(os.path.join(args.out, "style_spec.json"), spec)
    code_path = _write_series_code(args.out)
    ctx["code_path"] = code_path

    # 2) 核验。**总是重跑**：`style_spec.json` 是上一步刚写出来的，
    #    而"交付的配置能不能复现本系列配色"必须针对**交付的那一份**验证。
    #    若沿用别处产生的 verification.json，这条检查就落空了。
    vpath = os.path.join(args.out, "verification.json")
    issues, checks, summary = C.run_checks(args.work, args.out)
    K.dump_json(vpath, {
        "status": issues.status(), "generated_by": "series_check.py",
        "thresholds": C.TH, "summary": summary, "checks": checks.as_list(),
        "issues": issues.as_list(),
        "failed_hard": summary["failed_hard"],
        "failed_soft": summary["failed_soft"]})
    vdoc, _e = K.load_json(vpath, default={}) or {}
    status = vdoc.get("status") or "unknown"

    # 3) 合同字段镜像到根层。
    #    先算规范内容，再镜像合同字段 —— 这样"合同字段名 == 规范字段名"时
    #    直接复用规范内容，不必造 `_contract_xxx` 副本。
    contract = plan.get("output_contract") or []
    if isinstance(contract, dict):
        contract = list(contract.keys())
    canonical = {
        "figures": ctx["figures"],
        "style_spec": {"path": "style_spec.json",
                       "palette": (spec.get("palette") or {}).get("colors"),
                       "font_levels": (spec.get("typography") or {}).get("levels"),
                       "stroke_width": (spec.get("stroke") or {}).get("width"),
                       "n_icons": len(spec.get("icons") or {}),
                       "n_asset_aliases": len(spec.get("asset_icons") or {})},
        "asset_map": {"path": "asset_map.json",
                      "rows": len(amap.get("rows") or []),
                      "asset_files": amap.get("asset_files")},
        "verification": {"path": "verification.json",
                         "summary": vdoc.get("summary"),
                         "failed_hard": vdoc.get("failed_hard"),
                         "failed_soft": vdoc.get("failed_soft")},
        "image_model_usage": ctx.get("image_model_usage") or {},
    }
    result = {
        "case_id": plan.get("case_id") or case.get("case_id") or case.get("id"),
        "status": status,
        "ok": status == "ok",
    }
    unresolved = []
    for key in contract:
        k = str(key)
        if k in ALIAS_TO_CANONICAL:
            result[k] = canonical[ALIAS_TO_CANONICAL[k]]
            continue
        if k in ("case_id", "status", "ok") and result.get(k) is not None:
            # These guarded root fields already satisfy the contract verbatim.
            continue
        val, why = _mirror(key, ctx)
        if k in GUARDED_ROOT_KEYS:
            # 规范根键不许被覆盖（历史事故：result.json 的 case_id 变成对象、
            # status 变成对象）。冲突内容另存并说明，不做静默替换。
            result.setdefault("contract_conflicts", []).append(
                {"field": k, "why": "与规范根键同名，未覆盖；内容另存于 "
                                    "_contract_%s" % k,
                 "canonical_value": result.get(k)})
            if val is not None:
                result["_contract_%s" % k] = val
            continue
        if val is None:
            result[k] = None
            unresolved.append({"field": k, "reason": why})
        else:
            result[k] = val
    ctx["_unrecognized_contract"] = [u["field"] for u in unresolved
                                     if "未识别" in (u.get("reason") or "")]

    for k, v in canonical.items():
        result.setdefault(k, v)
    result["uncertainty"] = _uncertainty(ctx)
    result["degradations"] = ctx["degradations"]
    result["capabilities"] = ctx["capabilities"]
    result["contract_unresolved"] = unresolved
    # 合同字段声明了却**没有对应产物**时，如实降为 partial，而不是假装配齐。
    # （历史教训：把"不认识的字段"升成硬伤、或把"字段在但值空"当通过，都是反的。）
    hollow = []
    for key in contract:
        k = str(key)
        v = result.get(k)
        if v is None:
            hollow.append(k)
    # 合同字段声明了却**没有对应产物**时，如实降为 partial，而不是假装配齐。
    # （历史教训：把"不认识的字段"升成硬伤、或把"字段在但值空"当通过，都是反的。）
    if hollow and status == "ok":
        result["status"] = "partial"
        result["ok"] = False
        status = "partial"
    result["contract_hollow"] = hollow
    result["limits_and_state"] = (
        "本结果由 series_prep → series_render → series_check → series_assemble "
        "四步确定性产出；status 取自 series_check 的硬/软伤结论，"
        "非人工声明。有硬伤时 rc=2，但产物仍全部落盘。")
    K.dump_json(os.path.join(args.out, "result.json"), result)

    # 4) 人读报告
    _write_report(args.out, ctx, vdoc, result, amap)

    K.emit({
        "ok": status == "ok",
        "status": status,
        "case_id": result["case_id"],
        "contract_fields": list(contract),
        "contract_unresolved": [u["field"] for u in unresolved],
        "contract_hollow": hollow,
        "n_figures": len(ctx["figures"]),
        "outputs": sorted(os.listdir(args.out)),
        "verification_summary": vdoc.get("summary"),
    })
    return 0 if status != "blocked" else 2


def _write_series_code(out):
    """一份可复跑的最小脚本（交付物之一：让评审能自己重跑）。"""
    pkg_scripts = os.path.dirname(os.path.abspath(__file__))
    lines = [
        "#!/usr/bin/env python3",
        "# -*- coding: utf-8 -*-",
        '"""series_code.py -- 复跑本系列图的入口（由 series_assemble.py 生成）。',
        "",
        "用法：python series_code.py --input <案例输入目录> --work <work> --out <out>",
        "",
        "它按顺序调用本包的四个脚本，与真实出图用的是**同一份**代码与样式单，",
        "因此结果可复现；样式单来自 --work/style.json，不由本脚本另生一套。",
        '"""',
        "import argparse, os, subprocess, sys",
        "",
        "HERE = os.path.dirname(os.path.abspath(__file__))",
        "# 生成时本包脚本所在的真实路径；输出目录与包目录通常不在一起，",
        "# 所以默认找它，而不是只找 HERE/scripts（那里通常没有脚本）。",
        "PACKAGE_SCRIPTS = %r" % pkg_scripts,
        "",
        "",
        "def scripts_dir():",
        "    for c in (os.environ.get('SERIES_SCRIPTS'), PACKAGE_SCRIPTS,",
        "              os.path.join(HERE, 'scripts'),",
        "              '/skills/weekly-skill/scripts'):",
        "        if c and os.path.isfile(os.path.join(c, 'series_prep.py')):",
        "            return c",
        "    return PACKAGE_SCRIPTS",
        "",
        "",
        "STEPS = ['series_prep.py', 'series_render.py', 'series_check.py',",
        "         'series_assemble.py']",
        "",
        "",
        "def main():",
        "    ap = argparse.ArgumentParser()",
        "    ap.add_argument('--input', required=True)",
        "    ap.add_argument('--work', required=True)",
        "    ap.add_argument('--out', required=True)",
        "    a = ap.parse_args()",
        "    scripts = scripts_dir()",
        "    final_rc = 0",
        "    for i, step in enumerate(STEPS):",
        "        if step == 'series_prep.py':",
        "            cmd = [sys.executable, os.path.join(scripts, step),",
        "                   '--input', a.input, '--out', a.work]",
        "        else:",
        "            cmd = [sys.executable, os.path.join(scripts, step),",
        "                   '--work', a.work, '--out', a.out]",
        "            if step == 'series_assemble.py':",
        "                cmd += ['--input', a.input]",
        "        print(' '.join(cmd))",
        "        rc = subprocess.call(cmd)",
        "        if rc != 0:",
        "            final_rc = rc if final_rc == 0 else final_rc",
        "            if step != 'series_check.py':",
        "                return rc",
        "    return final_rc",
        "",
        "",
        "if __name__ == '__main__':",
        "    sys.exit(main())",
    ]
    p = os.path.join(out, "series_code.py")
    K.dump_text(p, "\n".join(lines))
    return p


def _write_report(out, ctx, vdoc, result, amap):
    s = vdoc.get("summary") or {}
    lines = []
    A = lines.append
    A("# 系列图统一 · 交付报告")
    A("")
    A("本报告由 `series_assemble.py` 依据**磁盘上的产物**生成，"
      "每个数字都可在 `verification.json` / `result.json` / `style_spec.json` "
      "里逐条核对。")
    A("")
    A("## 1. 这次交付了什么")
    A("")
    A("| 图稿 | 角色 | 对象数 | 用到的素材 | SVG 字节 | PNG |")
    A("|---|---|---|---|---|---|")
    for f in ctx["figures"]:
        A("| `%s.svg` | %s | %d | %s | %s | %s |"
          % (f["figure_id"], f.get("role") or "preserve", f["n_objects"],
             ", ".join(f["assets_used"]) or "—",
             f["svg"]["bytes"], (f["png"] or {}).get("bytes") or "—"))
    A("")
    A("可复用配置（给下一张图直接读）：")
    A("")
    A("- `style_spec.json` —— 配色 / 字号层级 / 线宽 / 画布 / 图标 / 素材映射，"
      "含 `reuse.how_to_reuse` 与 `reuse.how_to_add_one_figure`")
    A("- `asset_map.json` —— 逐对象的「哪个对象用了哪个素材」，%d 行，"
      "%d 份素材文件" % (len(amap.get("rows") or []),
                         len(amap.get("asset_files") or [])))
    A("- `series_code.py` —— 可复跑的入口脚本")
    A("")
    A("## 2. 一致性是怎么做到的")
    A("")
    A("**所有图由同一份 `style_spec.json` 驱动同一个确定性渲染函数。**")
    A("于是「第 2 张与第 1 张配色一致」不是靠模型保持，而是构造出来的恒等式：")
    A("改一处样式单，整套图一起变。跨图一致性由 `series_check.py` "
      "从**落盘的 SVG 与 PNG** 反抽实测值后两两比对，逐项报差异。")
    A("")
    pal = (ctx["style_spec"].get("palette") or {}).get("colors") or []
    lv = (ctx["style_spec"].get("typography") or {}).get("levels") or {}
    A("本系列实测共识：")
    A("")
    A("- 类别色：%s" % ", ".join("`%s`" % c for c in pal))
    A("- 字号层级：%s" % ", ".join("%s=%s" % (k, v)
                                   for k, v in sorted(lv.items())))
    A("- 线宽档位：%s" % ", ".join(
        str(x) for x in (ctx["figures"][0]["stroke_widths"] if ctx["figures"]
                         else [])))
    A("")
    A("## 3. 核验结果（真实数字）")
    A("")
    A("| 项 | 值 |")
    A("|---|---|")
    A("| 检查条目 | %s |" % s.get("total"))
    A("| 通过 | %s |" % s.get("passed"))
    A("| 失败 | %s |" % s.get("failed"))
    A("| 硬伤 | %s |" % (s.get("failed_hard") or "无"))
    A("| 软伤 | %s |" % (s.get("failed_soft") or "无"))
    A("| 状态 | `%s` |" % vdoc.get("status"))
    A("")
    A("## 4. 保留项核对")
    A("")
    A("逐项比对见 `verification.json` 的 `invariants_preserved` 与 "
      "`existing_text_preserved` 两条。本次登记：")
    A("")
    A("- 保留项 %d 条（图题/面板号/编号/定量值/对象计数/画布方向）"
      % len(ctx["invariants"]))
    A("- 原有文字 %d 段（逐字回核）" % len(ctx["unchanged_text"]))
    A("")
    A("## 5. 做不到 / 不确定的")
    A("")
    for l in result["uncertainty"]["limits"]:
        A("- %s" % l)
    if result.get("contract_unresolved"):
        A("")
        A("合同字段里本包给不出内容的（已在 result.json 置 null 并写明原因）：")
        A("")
        for u in result["contract_unresolved"]:
            A("- `%s`：%s" % (u["field"], u["reason"]))
    A("")
    K.dump_text(os.path.join(out, "report.md"), "\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
