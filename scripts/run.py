#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run.py -- single-command pipeline for G01 series-figure style unification.

Usage:
    python run.py --input /input --work /app/work --out /app/output

It ingests the case input, builds a reusable style spec, deterministically
re-renders every figure as editable SVG + PNG preview, verifies cross-figure
consistency and content preservation from the files actually written to disk,
then assembles the deliverables required by the case output_contract.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import svgkit as K  # noqa: E402


# ---------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------

def _figures_from_output(out_dir, figure_names):
    """Re-read the written figures so checks operate on on-disk bytes."""
    out = {}
    for fn in figure_names:
        fid = os.path.splitext(os.path.basename(fn))[0]
        svg_path = os.path.join(out_dir, "figures", fid + ".svg")
        png_path = os.path.join(out_dir, "figures", fid + ".png")
        parsed = K.read_svg_figure(svg_path) if os.path.isfile(svg_path) else None
        out[fid] = {"svg": svg_path, "png": png_path, "parsed": parsed,
                    "svg_size": os.path.getsize(svg_path) if os.path.isfile(svg_path) else 0,
                    "png_size": os.path.getsize(png_path) if os.path.isfile(png_path) else 0}
    return out


def _figure_colors(parsed):
    """All fill colors appearing in the figure (canonical hex), excluding background."""
    colors = set()
    if parsed is None:
        return colors
    for c in parsed.get("all_fills", []):
        colors.add(c)
    colors.discard("#ffffff")
    return colors


def _figure_type_colors(parsed):
    out = {}
    if parsed is None:
        return out
    for nd in parsed.get("nodes", []):
        t = nd.get("object_type")
        if t and nd.get("fill"):
            out.setdefault(t, set()).add(nd["fill"])
    return {t: sorted(c) for t, c in out.items()}


def _figure_font_sizes(parsed):
    if parsed is None:
        return set()
    return {float(t["font_size"]) for t in parsed.get("texts", []) if t.get("font_size")}


def _figure_font_families(parsed):
    if parsed is None:
        return set()
    return {t["font_family"] for t in parsed.get("texts", []) if t.get("font_family")}


def _figure_stroke_widths(parsed):
    if parsed is None:
        return set()
    return set(parsed.get("all_stroke_widths", []))


def run_checks(model, figures_out, style_spec, asset_map, out_dir):
    checks = []
    hard = []
    soft = []
    issues = []

    def rec(code, status, hard_flag, measured, detail=""):
        checks.append({"code": code, "status": status, "hard": bool(hard_flag),
                       "measured": measured})
        if detail:
            issues.append({"code": code, "detail": detail})
        if status == "fail" and hard_flag:
            hard.append(code)
        elif status == "fail" and not hard_flag:
            soft.append(code)

    fids = list(figures_out.keys())

    # --- existence / readability ---
    if not fids:
        rec("no_figures", "fail", True, {"figures": 0},
            "no readable figure files were declared/found in the input")
    all_exist = bool(fids)
    for fid, fo in figures_out.items():
        if fo["svg_size"] <= 0:
            all_exist = False
            rec("figures_exist", "fail", True, {"figure": fid, "bytes": fo["svg_size"]})
    if all_exist:
        rec("figures_exist", "pass", True, {"figures": fids, "bytes": {f: figures_out[f]["svg_size"] for f in fids}})

    readable = bool(fids) and all(fo["parsed"] is not None for fo in figures_out.values())
    rec("figures_readable", "pass" if readable else "fail", True,
        {"figures": {f: (figures_out[f]["parsed"] is not None) for f in fids}})
    if not readable:
        for f in fids:
            if figures_out[f]["parsed"] is None:
                rec("figure_unreadable", "fail", True, {"figure": f}, "figure %s unreadable" % f)

    text_counts = {f: len(fo["parsed"]["texts"]) if fo["parsed"] else 0 for f, fo in figures_out.items()}
    text_ok = bool(fids) and all(v > 0 for v in text_counts.values())
    rec("svg_text_preserved", "pass" if text_ok else "fail", True, {"text_counts": text_counts})

    png_ok = bool(fids) and all(fo["png_size"] > 0 for fo in figures_out.values())
    if png_ok:
        rec("png_preview_present", "pass", False, {"png_bytes": {f: figures_out[f]["png_size"] for f in fids}})
    else:
        rec("png_preview_present", "fail", False,
            {"png_bytes": {f: figures_out[f]["png_size"] for f in fids}},
            "missing png preview")

    # --- cross-figure consistency ---
    palettes = {f: _figure_colors(fo["parsed"]) for f, fo in figures_out.items()}
    if palettes:
        consensus = None
        for p in palettes.values():
            consensus = p if consensus is None else consensus & p
        consistent = all(p == consensus for p in palettes.values())
        if consistent:
            rec("palette_consistent", "pass", True, {"palette": sorted(consensus or [])})
        else:
            rec("palette_consistent", "fail", True,
                {"palettes": {f: sorted(p) for f, p in palettes.items()}},
                "palette differs across figures")
    else:
        rec("palette_consistent", "skip", True, {})

    type_colors = {f: _figure_type_colors(fo["parsed"]) for f, fo in figures_out.items()}
    tcc_ok = True
    tcc_detail = {}
    all_types = set()
    for tc in type_colors.values():
        all_types |= set(tc.keys())
    for t in sorted(all_types):
        vals = {f: tc.get(t, []) for f, tc in type_colors.items()}
        present = [v for v in vals.values() if v]
        if present:
            first = present[0]
            if any(v != first for v in present):
                tcc_ok = False
                tcc_detail[t] = vals
    if tcc_ok and all_types:
        rec("type_colour_consistent", "pass", True, {"types": sorted(all_types)})
    elif all_types:
        rec("type_colour_consistent", "fail", True, {"types": tcc_detail},
            "object types differ in colour across figures")
    else:
        rec("type_colour_consistent", "skip", True, {})

    font_sizes = {f: _figure_font_sizes(fo["parsed"]) for f, fo in figures_out.items()}
    if font_sizes:
        fs_consensus = None
        for s in font_sizes.values():
            fs_consensus = s if fs_consensus is None else fs_consensus & s
        fs_ok = all(s == fs_consensus for s in font_sizes.values())
        if fs_ok:
            rec("font_sizes_consistent", "pass", True, {"font_sizes": sorted(fs_consensus or [])})
        else:
            rec("font_sizes_consistent", "fail", True,
                {"font_sizes": {f: sorted(s) for f, s in font_sizes.items()}},
                "font sizes differ across figures")

    families = {f: _figure_font_families(fo["parsed"]) for f, fo in figures_out.items()}
    fam_all = set()
    for s in families.values():
        fam_all |= s
    fam_ok = len(fam_all) <= 1
    if fam_ok and fam_all:
        rec("font_family_consistent", "pass", True, {"families": sorted(fam_all)})
    elif fam_all:
        rec("font_family_consistent", "fail", True, {"families": {f: sorted(s) for f, s in families.items()}})

    stroke_w = {f: _figure_stroke_widths(fo["parsed"]) for f, fo in figures_out.items()}
    if stroke_w:
        sw_consensus = None
        for s in stroke_w.values():
            sw_consensus = s if sw_consensus is None else sw_consensus & s
        sw_ok = all(s == sw_consensus for s in stroke_w.values())
        if sw_ok:
            rec("stroke_widths_consistent", "pass", True, {"stroke_widths": sorted(sw_consensus or [])})
        else:
            rec("stroke_widths_consistent", "fail", True,
                {"stroke_widths": {f: sorted(s) for f, s in stroke_w.items()}})

    # canvas consistency is checked within each orientation group (a portrait
    # figure and a landscape figure legitimately have different canvas sizes;
    # what matters is that each orientation group is internally consistent and
    # that orientation is preserved, which is checked separately below)
    canvas_groups = {}
    for f, fo in figures_out.items():
        p = fo["parsed"]
        orient = p.get("orientation") if p else None
        size = (p["canvas"]["width"], p["canvas"]["height"]) if p else (0, 0)
        canvas_groups.setdefault(orient, {})[f] = size
    canvas_bad = {o: s for o, s in canvas_groups.items() if len(set(s.values())) > 1}
    if not canvas_bad:
        rec("canvas_consistent", "pass", True,
            {"canvas_by_orientation": {str(o): sorted(set(s.values())) for o, s in canvas_groups.items()}})
    else:
        rec("canvas_consistent", "fail", True, {"canvas": canvas_bad})

    # --- objects and assets ---
    plan = {}
    for f, fo in figures_out.items():
        p = fo["parsed"]
        if p is None:
            continue
        plan[f] = [{"node_id": nd["node_id"], "object_type": nd["object_type"],
                    "label": nd["label"], "asset": nd["asset"]} for nd in p["nodes"]]

    # An explicitly requested but unavailable icon is a hard mapping failure;
    # never substitute a different scientific object icon silently.
    unmapped = sorted({nd["asset"] for nodes in plan.values() for nd in nodes
                       if nd.get("asset") and nd["asset"] not in model.get("icons", {})})
    if unmapped:
        rec("asset_not_mapped", "fail", True, {"unmapped": unmapped},
            "objects reference unavailable assets: %s" % ", ".join(unmapped))
    elif any(nd.get("asset") for nodes in plan.values() for nd in nodes):
        rec("asset_not_mapped", "pass", True,
            {"mapped": sorted({nd["asset"] for nodes in plan.values() for nd in nodes if nd.get("asset")})})
    else:
        rec("asset_not_mapped", "skip", True, {"note": "no object requested an asset"})

    # object counts per figure (from the plan built off output figures)
    counts_ok = True
    for f, fo in figures_out.items():
        p = fo["parsed"]
        if p is None:
            continue
        types_in = {}
        for nd in p["nodes"]:
            types_in[nd["object_type"]] = types_in.get(nd["object_type"], 0) + 1
    # compare output object ids to declared objects (if declared)
    if model["objects_declared"]:
        declared = set(model["objects_declared"])
        all_ids = set()
        for f in plan.values():
            for nd in f:
                all_ids.add(nd["node_id"])
        missing = declared - all_ids
        extra = all_ids - declared
        if not missing and not extra:
            rec("objects_match_plan", "pass", True, {"declared": sorted(declared)})
        else:
            rec("objects_match_plan", "fail", True, {"missing": sorted(missing), "extra": sorted(extra)})
    else:
        rec("objects_match_plan", "skip", True, {})

    # Asset count and actual use. Count distinct canonical icon ids rather than
    # object rows: one asset used by two objects is still one used asset.
    used_assets = set()
    for f, fo in figures_out.items():
        parsed = fo["parsed"]
        if parsed is None:
            continue
        icon_refs = set(parsed.get("uses") or [])
        for nd in parsed.get("nodes", []):
            asset = nd.get("asset")
            if asset and ("#icon-" + asset) in icon_refs:
                used_assets.add(asset)
    declared_count = model["asset_count"]
    assets = model["assets"]
    declared_asset_files = set(model.get("assets_declared") or [])
    usable = [a for a in assets if a.get("usable")]
    required_assets = [a for a in assets if a["file"] in declared_asset_files]
    if declared_count is None:
        rec("asset_count_matches_declared", "skip", True,
            {"note": "case did not declare asset_count"})
    else:
        # When a case adds new assets on top of a reused style, count the assets
        # declared by this case, not dormant icons inherited from that style.
        if int(declared_count) == 0 and not required_assets:
            countable = []
        else:
            countable = required_assets if required_assets else usable
        usable_counted = [a for a in countable if a.get("usable")]
        used_counted = {a["stem"] for a in countable if a["stem"] in used_assets}
        n_usable = len(usable_counted)
        n_used = len(used_counted)
        ok = n_usable == int(declared_count) and n_used == int(declared_count)
        rec("asset_count_matches_declared", "pass" if ok else "fail", True,
            {"required": int(declared_count), "available": len(countable),
             "usable": n_usable, "used": n_used},
            ("" if ok else "asset count/use mismatch: required %s, usable %s, used %s"
             % (declared_count, n_usable, n_used)))

    if required_assets:
        unused = [a["stem"] for a in required_assets if a["stem"] not in used_assets]
        if not unused:
            rec("every_asset_used", "pass", True, {"used": sorted(used_assets)})
        else:
            rec("every_asset_used", "fail", True, {"unused": unused},
                "declared assets not used in figures: %s" % ", ".join(unused))
    else:
        rec("every_asset_used", "skip", True,
            {"note": "no explicit asset list; reused icons need not all appear in a new figure"})

    asset_icons = style_spec.get("asset_icons", {})
    if asset_icons and asset_map.get("rows"):
        rec("asset_mapping_reusable", "pass", True, {"asset_icons_keys": len(asset_icons),
                                                     "rows": len(asset_map["rows"])})
    else:
        rec("asset_mapping_reusable", "skip", True, {"note": "no assets in this case"})

    # --- preservation ---
    preserved = _check_preservation(model, figures_out)
    checks.extend(preserved["checks"])
    issues.extend(preserved["issues"])
    hard.extend(preserved["hard"])
    soft.extend(preserved["soft"])

    # figure matches style spec (sizes/fonts/families within declared)
    declared_levels = {float(v) for v in (style_spec.get("typography", {}).get("levels", {}).values())}
    declared_family = style_spec.get("typography", {}).get("family", "")
    for f, fo in figures_out.items():
        p = fo["parsed"]
        if p is None:
            continue
        extra_sizes = sorted(s for s in _figure_font_sizes(p) if declared_levels and not any(abs(s - d) <= 0.05 for d in declared_levels))
        bad_family = [fam for fam in _figure_font_families(p) if fam and fam != declared_family]
        if not extra_sizes and not bad_family:
            rec("figure_matches_style_spec", "pass", True, {"figure": f})
        else:
            rec("figure_matches_style_spec", "fail", True,
                {"figure": f, "font_sizes_not_in_spec": extra_sizes,
                 "font_families_not_in_spec": bad_family})

    status = "blocked" if hard else ("partial" if soft else "ok")
    summary = ("ok: %d checks passed" % sum(1 for c in checks if c["status"] == "pass")
               if status == "ok" else
               "blocked: %d hard failures; partial: %d soft" % (len(hard), len(soft))
               if status == "blocked" else
               "partial: %d soft failures" % len(soft))
    verification = {
        "status": status,
        "summary": summary,
        "checks": checks,
        "failed_hard": sorted(set(hard)),
        "failed_soft": sorted(set(soft)),
        "issues": issues,
        "input_report": model["report"],
    }
    return verification


def _check_preservation(model, figures_out):
    checks = []
    issues = []
    hard = []
    soft = []

    def rec(code, status, hard_flag, measured, detail=""):
        checks.append({"code": code, "status": status, "hard": bool(hard_flag),
                       "measured": measured})
        if detail:
            issues.append({"code": code, "detail": detail})
        if status == "fail" and hard_flag:
            hard.append(code)
        elif status == "fail" and not hard_flag:
            soft.append(code)

    # declared preserve items
    preserve = model["preserve"]
    # collect all output text
    all_text = {}
    for f, fo in figures_out.items():
        p = fo["parsed"]
        all_text[f] = "\n".join(t["text"] for t in (p["texts"] if p else []))

    if preserve:
        ok_all = True
        for item in preserve:
            if not isinstance(item, dict):
                continue
            value = item.get("value", "") or ""
            kind = item.get("kind", "")
            # value must appear (verbatim) in at least one figure
            found_in = [f for f, txt in all_text.items() if value and value in txt]
            if value and not found_in:
                ok_all = False
                rec("invariant_violated", "fail", True,
                    {"kind": kind, "value": value},
                    "declared preserve value not found: %s" % value)
        if ok_all:
            rec("invariants_preserved", "pass", True,
                {"preserve_count": len([p for p in preserve if isinstance(p, dict)])})

    # existing text preservation: every input figure's text must be in its output
    for f in figures_out:
        src = None
        for fig in model["figures"]:
            if fig.get("figure_id") == f:
                src = fig
                break
        if src is None:
            continue
        src_texts = [t["text"].strip() for t in src.get("texts", []) if t["text"].strip()]
        out_texts = [t["text"].strip() for t in (figures_out[f]["parsed"]["texts"] if figures_out[f]["parsed"] else [])]
        missing = [s for s in src_texts if s and s not in out_texts]
        if missing:
            rec("text_lost_or_altered", "fail", True,
                {"figure": f, "missing": missing[:20]},
                "existing text lost in %s: %s" % (f, ", ".join(missing[:5])))
        else:
            rec("existing_text_preserved", "pass", True, {"figure": f, "texts": len(src_texts)})

    # measures extracted from source captions/text
    src_measures = set()
    for fig in model["figures"]:
        for t in fig.get("texts", []):
            src_measures.update(K.extract_measures(t["text"]))
    out_all = "\n".join(all_text.values())
    for m in src_measures:
        if m not in out_all:
            rec("invariant_violated", "fail", True, {"measure": m},
                "measure not preserved: %s" % m)
            break
    else:
        if src_measures:
            rec("measures_preserved", "pass", True, {"measures": sorted(src_measures)})

    # orientation consistency (per figure: output orientation == source orientation)
    for f in figures_out:
        src = None
        for fig in model["figures"]:
            if fig.get("figure_id") == f:
                src = fig
                break
        if src is None or figures_out[f]["parsed"] is None:
            continue
        src_orient = src.get("orientation")
        out_orient = figures_out[f]["parsed"].get("orientation")
        if src_orient and out_orient and src_orient != out_orient:
            rec("orientation_changed", "fail", True,
                {"figure": f, "before": src_orient, "after": out_orient},
                "orientation changed for %s" % f)

    # object counts (per type, per figure) preserved
    for f in figures_out:
        src = None
        for fig in model["figures"]:
            if fig.get("figure_id") == f:
                src = fig
                break
        if src is None:
            continue
        src_counts = {}
        for nd in src.get("nodes", []):
            src_counts[nd["object_type"]] = src_counts.get(nd["object_type"], 0) + 1
        out_counts = {}
        p = figures_out[f]["parsed"]
        for nd in (p["nodes"] if p else []):
            out_counts[nd["object_type"]] = out_counts.get(nd["object_type"], 0) + 1
        if src_counts != out_counts:
            rec("object_count_changed", "fail", True,
                {"figure": f, "before": src_counts, "after": out_counts},
                "object count changed for %s" % f)

    return {"checks": checks, "issues": issues, "hard": hard, "soft": soft}


# ---------------------------------------------------------------------------
# assembly
# ---------------------------------------------------------------------------

def build_style_spec(model):
    style = dict(model["style"] or {})
    style["style_spec_version"] = "1.0"
    style["name"] = "series-%s" % (model["case_id"] or "case")
    style["object_type_colors"] = model["object_type_colors"]
    # Asset aliases are merged, not reset: a reused style must retain mappings
    # for dormant objects as well as for objects in the newly added figure.
    asset_icons = dict(style.get("asset_icons") or {})
    for a in model["assets"]:
        stem = a["stem"]
        asset_icons[stem + ".svg"] = stem
        asset_icons[stem] = stem
    for k, v in (model["asset_map_input"] or {}).items():
        if isinstance(v, str):
            asset_icons[k] = v
    style["asset_icons"] = asset_icons
    # icons definitions (paint normalized to currentColor + series stroke width,
    # so the full stroke-width set stays within the declared levels)
    icon_sw = float((style.get("stroke") or {}).get("width", 1.4))
    icons_out = {}
    for stem, icon in model["icons"].items():
        shapes = []
        for s in icon["shapes"]:
            s2 = dict(s)
            s2["stroke_width"] = icon_sw
            shapes.append(s2)
        icons_out[stem] = {"id": stem, "viewBox": icon["viewbox"], "shapes": shapes,
                           "source": icon.get("source") or ("asset:%s.svg" % stem),
                           "source_sha256": icon.get("sha256", "")}
    style["icons"] = icons_out
    style["usage"] = {
        "how_to_reuse": ("把本文件作为新案例的 style.json（或 case.json 的 style 指向本文件），"
                         "新增图稿沿用同一 object_type_colors / typography / stroke / canvas / asset_icons。"),
        "how_to_add_one_figure": ("在 plan 里追加一个 figure（字段照抄已有项），再运行 "
                                  "python scripts/run.py --input /input --work /app/work --out /app/output；"
                                  "渲染器会读同一份样式单，保证配色/字号/线宽/图标一致。"),
        "stable_entry_points": ["scripts/run.py"],
    }
    return style


def build_asset_map(model, out_dir):
    rows = []
    for fig in model["figures"]:
        for nd in fig.get("nodes", []):
            a = nd.get("asset", "") or ""
            if not a:
                continue
            sha = ""
            for af in model["assets"]:
                if af["stem"] == a:
                    sha = af["sha256"]
                    break
            rows.append({
                "figure_id": fig.get("figure_id"),
                "node_id": nd.get("node_id", ""),
                "object_type": nd.get("object_type", ""),
                "label": nd.get("label", ""),
                "asset_file": a + ".svg",
                "icon_id": a,
                "asset_sha256": sha,
            })
    return {
        "schema": "series-asset-map/v1",
        "how_to_reuse": ("新增图稿时，按 figure_id/node_id 查本表，给同一对象沿用同一 "
                         "asset_file + icon_id；素材文件放回新案例素材目录并保持 icon_id 不变。"),
        "keys": {"figure_id": "图稿标识", "node_id": "对象标识", "asset_file": "素材文件名",
                 "icon_id": "图标名", "asset_sha256": "所用素材版本"},
        "asset_files": [a["file"] for a in model["assets"]],
        "required_asset_count": model["asset_count"],
        "available_asset_files": [a["file"] for a in model["assets"] if a.get("usable")],
        "rows": rows,
    }


def build_result(model, figure_names, style_spec, asset_map, verification, out_dir):
    figures_list = []
    preservation_failures = {
        "text_lost_or_altered", "object_count_changed", "orientation_changed",
        "invariant_violated", "figure_unreadable",
    }
    failed_codes = set(verification.get("failed_hard") or [])
    for fn in figure_names:
        fid = os.path.splitext(os.path.basename(fn))[0]
        src = None
        for fig in model["figures"]:
            if fig.get("figure_id") == fid:
                src = fig
                break
        n_before = len(src["nodes"]) if src else 0
        written = K.read_svg_figure(os.path.join(out_dir, "figures", fid + ".svg"))
        n_after = len(written["nodes"]) if written else 0
        figures_list.append({
            "figure_id": fid,
            "svg": "figures/%s.svg" % fid,
            "png": "figures/%s.png" % fid,
            "svg_sha256": K.sha256_file(os.path.join(out_dir, "figures", fid + ".svg")),
            "png_sha256": K.sha256_file(os.path.join(out_dir, "figures", fid + ".png")),
            "node_count_before": n_before,
            "node_count_after": n_after,
            "conserved": bool(written and n_before == n_after and not (failed_codes & preservation_failures)),
            "changes": ["配色统一", "字体统一", "线宽统一", "画布统一"],
        })

    result = {"case_id": model["case_id"]}
    contract_gaps = []
    # Mirror every requested field to the root layer. Common aliases map to the
    # actual artifacts; an unknown mandatory field remains null and makes the
    # status partial rather than being reported as a completed delivery.
    for field in model["output_contract"]:
        key = str(field).strip().lower()
        if key in ("figures", "unified_figures", "figure_files"):
            result[field] = figures_list
        elif key in ("style_spec", "style_config", "style_configuration"):
            result[field] = "style_spec.json"
        elif key in ("asset_map", "asset_mapping", "assets_map", "asset_to_stage_mapping"):
            result[field] = "asset_map.json"
        elif key in ("verification", "checks", "compliance_checks", "validation"):
            result[field] = "verification.json"
        elif key == "summary":
            result[field] = ("统一了 %d 张系列图稿；跨图配色/字号/线宽/画布一致；"
                             "校验状态 %s" % (len(figure_names), verification["status"]))
        elif key in ("report", "delivery_report"):
            result[field] = "report.md"
        elif key in ("exceptions", "limitations"):
            result[field] = list(model["report"].get("problems") or [])
        elif key in ("case_id", "status"):
            continue
        else:
            result[field] = None
            contract_gaps.append(field)
    result["status"] = ("partial" if contract_gaps and verification["status"] == "ok"
                        else verification["status"])
    if contract_gaps:
        result["contract_gaps"] = contract_gaps
    result["output_files"] = {
        "figures_dir": "figures/",
        "style_spec": "style_spec.json",
        "asset_map": "asset_map.json",
        "verification": "verification.json",
        "report": "report.md",
    }
    return result


def build_report(model, style_spec, asset_map, verification):
    lines = []
    lines.append("# 系列图风格统一 · 交付说明")
    lines.append("")
    lines.append("- case_id: %s" % model["case_id"])
    lines.append("- 图稿数: %d" % len(model["figures"]))
    lines.append("- 素材数: %d" % len(model["assets"]))
    lines.append("- 校验状态: %s" % verification["status"])
    lines.append("- 样式来源: %s" % model["style_hint"])
    lines.append("")
    lines.append("## 样式单")
    lines.append("")
    lines.append("- 类别色映射: %s" % json.dumps(model["object_type_colors"], ensure_ascii=False))
    lines.append("- 字号层级: %s" % json.dumps((style_spec.get("typography") or {}).get("levels", {}), ensure_ascii=False))
    lines.append("- 字体族: %s" % (style_spec.get("typography") or {}).get("family", ""))
    lines.append("")
    lines.append("## 保留项核对")
    lines.append("")
    for c in verification["checks"]:
        if c["status"] != "pass":
            lines.append("- [%s] %s" % (c["status"], c["code"]))
    lines.append("")
    if verification["issues"]:
        lines.append("## 问题")
        lines.append("")
        for i in verification["issues"]:
            lines.append("- %s: %s" % (i["code"], i["detail"]))
    else:
        lines.append("## 问题")
        lines.append("")
        lines.append("（无）")
    lines.append("")
    if model["report"]["problems"]:
        lines.append("## 输入限制")
        lines.append("")
        for p in model["report"]["problems"]:
            lines.append("- %s" % p)
    lines.append("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--only", default=None,
                    help="optional: prep|render|check|assemble (default: all)")
    args = ap.parse_args()

    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.out, exist_ok=True)
    os.makedirs(os.path.join(args.out, "figures"), exist_ok=True)

    model = None
    try:
        model = K.ingest(args.input)
        K.write_json(os.path.join(args.work, "model.json"), model)

        figure_names = [fig.get("filename") or (fig.get("figure_id") + ".svg")
                        for fig in model["figures"]]

        if args.only in (None, "render"):
            style_spec = build_style_spec(model)
            K.write_json(os.path.join(args.work, "style_spec.json"), style_spec)
            asset_map = build_asset_map(model, args.out)

            for fig in model["figures"]:
                fid = fig.get("figure_id")
                if not fid:
                    continue
                svg, scene = K.render_figure(fig, style_spec, model["icons"],
                                             model["object_type_colors"])
                svg_path = os.path.join(args.out, "figures", fid + ".svg")
                K.write_text_file(svg_path, svg)
                png_path = os.path.join(args.out, "figures", fid + ".png")
                ok, nbytes, backend = K.try_render_png(svg, scene, png_path)
                fig["png_backend"] = backend

            # re-read written figures and verify
            figures_out = _figures_from_output(args.out, figure_names)
            verification = run_checks(model, figures_out, style_spec, asset_map, args.out)

            K.write_json(os.path.join(args.out, "style_spec.json"), style_spec)
            K.write_json(os.path.join(args.out, "asset_map.json"), asset_map)
            K.write_json(os.path.join(args.out, "verification.json"), verification)
            result = build_result(model, figure_names, style_spec, asset_map, verification, args.out)
            K.write_json(os.path.join(args.out, "result.json"), result)
            K.write_text_file(os.path.join(args.out, "report.md"),
                              build_report(model, style_spec, asset_map, verification))
    except Exception as e:
        # never leave /app/output without a result.json: record the failure honestly
        err_result = {
            "case_id": (model or {}).get("case_id", "") if model else "",
            "status": "input_error",
            "error": str(e),
        }
        for field in ((model or {}).get("output_contract") or []):
            if field not in err_result:
                err_result[field] = None
        K.write_json(os.path.join(args.out, "result.json"), err_result)
        K.write_json(os.path.join(args.out, "verification.json"),
                     {"status": "blocked", "summary": "pipeline error: %s" % e,
                      "checks": [], "failed_hard": ["pipeline_error"],
                      "issues": [{"code": "pipeline_error", "detail": str(e)}]})
        print(json.dumps({"case_id": (model or {}).get("case_id", "") if model else "",
                          "status": "error", "error": str(e)}, ensure_ascii=False, indent=2))
        return 2

    # summary to stdout (single source of truth for the agent)
    summary = {
        "case_id": model["case_id"],
        "status": "done",
        "verification_status": None,
        "outputs": [],
    }
    for f in sorted(os.listdir(args.out)):
        p = os.path.join(args.out, f)
        if os.path.isfile(p):
            summary["outputs"].append(f)
    vp = os.path.join(args.out, "verification.json")
    if os.path.isfile(vp):
        try:
            v = json.loads(K.read_text_file(vp))
            summary["verification_status"] = v.get("status")
            summary["failed_hard"] = v.get("failed_hard", [])
        except Exception:
            pass
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["verification_status"] != "blocked" else 2


if __name__ == "__main__":
    sys.exit(main())
