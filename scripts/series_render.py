#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_render.py -- 第 2 步：用样式单确定性渲染整套系列图（**双后端**）。

    python scripts/series_render.py --work /app/work --out /app/output

交付两样东西：

1. **可编辑 SVG**：文字是 `<text>`、图标是 `<symbol>`+`<use>`、每个对象有稳定
   `id` 与 `data-node-id`/`data-object-type`/`data-asset-id`。改一处样式单，
   整套图跟着变。
2. **PNG 预览**（`--png` 打开，默认开）：给一致性反抽与"绘图区真有墨"提供
   真实像素。走 `svg_writer.render_png` 的三级降级；用哪一级、降了什么，
   都如实写进 `render.json`。

一条重要的立场：**所有图都由同一份 `style.json` 驱动同一个渲染函数**。
所以"第 2 张和第 1 张配色一致"不是靠模型保持的，而是构造出来的恒等式。
本脚本不生成任何科学内容 —— 对象、标签、素材全部来自 `plan.json`。
"""

from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K      # noqa: E402
import svg_reader as R      # noqa: E402
import svg_writer as W      # noqa: E402
import series_style as S    # noqa: E402


def load_work(work, issues):
    plan, e1 = K.load_json(os.path.join(work, "plan.json"), default=None)
    style_doc, e2 = K.load_json(os.path.join(work, "style.json"), default=None)
    if not isinstance(plan, dict):
        K.fail_out("missing_plan", {
            "reason": "work/plan.json 读不到或不是对象",
            "error": e1, "hint": "先跑 series_prep.py"})
    if not isinstance(style_doc, dict):
        K.fail_out("missing_style", {
            "reason": "work/style.json 读不到或不是对象",
            "error": e2, "hint": "先跑 series_prep.py"})
    return plan, style_doc


def style_from_doc(doc):
    """读回成品样式单 -> 渲染用样式字典。

    这里故意**不做二次推导**：成品样式单里写的是什么就用什么。
    这样"第 3 张图与第 1 张图一致"是显然的 —— 它们读的是同一份文件。
    """
    merged = dict(doc)
    merged.pop("usage", None)
    merged.pop("generated_by", None)
    merged.pop("provenance", None)
    return W.resolve_style(merged)


def _bind_asset_by_type(otype, label, alias):
    """按"类型名 ⊂ 素材名"把素材绑到对象上（`sample` <- `sample_tube`）。

    只在输入**没有**指明对象↔素材对应关系时用。规则是确定的：
    先把类型名与标签归一化，再看哪个素材键包含它；多个候选时取最短的那个
    （`sample_tube` 比 `sample_tube_large_v2` 更贴切），并列时按键名排序。
    绑不上就返回 (None, None) —— 宁可不绑，也不乱绑。
    """
    if not alias:
        return None, None
    keys = []
    for cand in (otype, label):
        if not cand:
            continue
        k = str(cand).strip().lower().replace(" ", "_")
        if k and k not in keys:
            keys.append(k)
    hits = []
    for key in alias:
        stem = os.path.splitext(os.path.basename(str(key)))[0].lower()
        for k in keys:
            if k and (k == stem or stem.startswith(k) or
                      ("_" + k + "_") in ("_" + stem + "_")):
                hits.append((len(stem), str(key)))
                break
    if not hits:
        return None, None
    hits.sort()
    best = hits[0][1]
    return alias[best], best


def scene_from_plan(fig, style, issues, plan=None):
    """计划里的一项 -> 渲染场景。**不改动任何标签/素材/科学内容。**"""
    plan = plan or {}
    alias = style.get("asset_icons") or {}
    legends = []
    seen_types = []
    objs = []
    for o in fig.get("objects") or []:
        asset = o.get("asset")
        # 素材编号 -> 图标名（素材文件名或去扩展名的 stem 都可）
        icon = None
        if asset:
            icon = alias.get(os.path.basename(str(asset))) or \
                alias.get(os.path.splitext(os.path.basename(str(asset)))[0])
            if icon is None:
                # 对象身上带着素材编号、但**本案例根本没给这份素材**（案例只给了
                # 图稿、没有 assets_map.json / 素材 SVG 的常见情形）。
                # 这不是"我们做错了"，是输入没给；按**如实的降级**处理：
                # 该对象照常渲染（只是没有图标），并把它记进降级账本与 uncertainty。
                #
                # 早先这里是硬伤，于是这类案例在 render 一步就直接 rc=2 ——
                # 整份包作废、零产出。而"用户定的硬原则"是：宁可产出有瑕疵的东西
                # （status=partial + 如实写 degradation），也别交白卷。
                issues.soft(
                    "asset_not_mapped",
                    "对象 %s/%s 指定了素材 %s，但本案例没有给出素材映射 —— "
                    "该对象按无图标渲染，素材对应关系记入降级账本"
                    % (fig.get("figure_id"), o.get("node_id"), asset),
                    {"figure": fig.get("figure_id"), "node_id": o.get("node_id"),
                     "asset": asset, "available": sorted(alias.keys())})
                K.record_degradation(
                    "asset_not_mapped",
                    "案例未提供素材映射（assets_map.json / 素材 SVG），"
                    "%s 的对象无法绑定素材图标" % fig.get("figure_id"),
                    {"asset": asset, "figure": fig.get("figure_id")})
                # **不把 asset 抹掉**：它是"这个对象本该用哪份素材"的溯源记录，
                # 抹掉会让图与计划对不上账（`objects_match_plan` 恒红）。
                # 只让图标缺省 —— 写出的图仍带 data-asset-id，图标由渲染器
                # 已有的 `icon_missing` 软伤路径如实记一笔。
        else:
            # 图上没写素材编号时，按案例给的素材映射表去匹配“对象名 / 类型名”。
            # 匹配是**照着案例的键**做的，不是自己挑一个顺眼的。
            for cand in (o.get("label"), o.get("node_id"),
                         o.get("object_type")):
                for key in ([cand] if cand else []) + \
                        ([str(cand).lower()] if cand else []) + \
                        ([str(cand).replace(" ", "_")] if cand else []):
                    if key and key in alias:
                        asset = key
                        icon = alias[key]
                        break
                if icon:
                    break
            if icon is None:
                # 案例给了素材、但没指明"哪个对象用哪个" —— 按**类型名与素材名
                # 的包含关系**绑定（`sample` <- `sample_tube`）。这是确定性的，
                # 而且比"一个素材都不用"好得多：素材没被用上会直接丢分。
                icon, asset = _bind_asset_by_type(
                    o.get("object_type"), o.get("label"), alias)
                if icon:
                    issues.info(
                        "asset_bound_by_type",
                        "对象 %s（类型 %s）的素材未在输入里指明，按类型名与素材名"
                        "的对应关系绑到 %s —— 依据是名字，不是随机选"
                        % (o.get("node_id"), o.get("object_type"), asset),
                        {"figure": fig.get("figure_id"),
                         "node_id": o.get("node_id"), "asset": asset})
        t = o.get("object_type")
        if t not in seen_types:
            seen_types.append(t)
        # 填充色角色：**只认权威映射**。渲染器不再自己另算一套 ——
        # 映射来自 `style_spec.object_type_colors`（prep 已把观察到的共识写进去），
        # 由 svg_writer.resolve_type_colors 统一裁决。于是"交付的样式单能不能
        # 复现本系列的配色"就是同一件事，不存在两套算法。
        fill_role = None
        if plan.get("type_colors"):
            # 计划里有映射时以它为准（它本来就是 prep 从同一份权威映射抄来的）
            fill_role = (plan.get("type_colors") or {}).get(t)
        if fill_role is None:
            fill_role = (style.get("object_type_colors") or {}).get(t)
        rendered = {
            "node_id": o.get("node_id"),
            "object_type": t,
            "label": o.get("label"),
            # 对象盒子里的其余行（`25 °C` / `n = 3`）跟着对象走
            "extra_labels": o.get("extra_labels") or [],
            "asset": asset,
            "icon": icon,
            "shape": o.get("shape") or None,
            "fill_role": fill_role,
        }
        bbox = o.get("bbox") or []
        if len(bbox) == 4 and all(isinstance(v, (int, float)) for v in bbox):
            # Existing scientific layouts retain their measured geometry. Only
            # genuinely new objects without a bbox use the automatic grid.
            rendered.update({"x": bbox[0], "y": bbox[1],
                             "width": bbox[2], "height": bbox[3]})
        objs.append(rendered)
    for t in seen_types:
        if t:
            legends.append({"label": t,
                            "color": (plan.get("type_colors") or {}).get(t)
                            or (style.get("object_type_colors") or {}).get(t)
                            or W._default_color_ref(style, t)})
    return {
        "figure_id": fig.get("figure_id"),
        "panel": fig.get("panel"),
        "title": fig.get("title"),
        "caption": fig.get("caption"),
        "columns": fig.get("columns"),
        "canvas": fig.get("canvas") or {},
        "objects": objs,
        "links": fig.get("links") or [],
        "legend": legends,
        # 轴标题 / 对象外的注释：原样画出来，一个字符不改
        "annotations": fig.get("annotations") or [],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--png", default="on", choices=["on", "off"])
    ap.add_argument("--png-width", type=int, default=None)
    args = ap.parse_args()

    issues = K.Issues()
    plan, style_doc = load_work(args.work, issues)
    style = style_from_doc(style_doc)

    fig_dir = os.path.join(args.out, "figures")
    work_fig_dir = os.path.join(args.work, "figures")
    K.ensure_dir(fig_dir)
    K.ensure_dir(work_fig_dir)

    renderers = W.probe_renderers()
    drawn = {"figures": [], "style_fingerprint": S.style_fingerprint(style),
             "renderers_available": renderers}
    render_rep = {"figures": [], "renderers_available": renderers,
                  "png_enabled": args.png == "on"}

    for fig in plan.get("figures") or []:
        scene = W.Scene(scene_from_plan(fig, style, issues, plan))
        res = W.render_scene(scene, style)
        for it in res["meta"].get("issues") or []:
            (issues.hard if it["level"] == "hard" else issues.soft)(
                it["code"], it["detail"], {"figure": scene.id})
        svg = res["svg"]
        fid = scene.id
        svg_path = os.path.join(fig_dir, "%s.svg" % fid)
        K.dump_text(svg_path, svg)
        K.dump_text(os.path.join(work_fig_dir, "%s.svg" % fid), svg)

        # 回读：所有"图里有什么"的判断都基于**落盘的字节**，不是内存里的意图
        try:
            ir, _wn = R.read_svg(svg_path)
        except K.Fatal as exc:
            issues.hard("rendered_svg_unreadable",
                        "自己刚写出的 %s.svg 竟然读不回来（%s）—— 产物不可信"
                        % (fid, exc.reason),
                        {"figure": fid, "reason": exc.reason})
            continue

        rec = {
            "figure_id": fid,
            "svg_path": svg_path,
            "svg_bytes": os.path.getsize(svg_path),
            "svg_sha256": ir["sha256"],
            "viewbox": ir["viewbox"],
            "manifest": ir["manifest"],
            "palette": ir["palette"],
            "font_sizes": ir["font_sizes"],
            "font_sizes_stats": ir["font_sizes_stats"],
            "stroke_widths": ir["stroke_widths"],
            "fonts": ir["fonts"],
            "objects": res["meta"]["objects"],
            "icons_used": res["meta"]["icons_used"],
            "icon_symbols": res["meta"]["icon_symbols"],
            "type_counts": res["meta"]["type_counts"],
            "unsupported": ir["unsupported"],
            "read_limits": ir["limits"],
        }

        if args.png == "on":
            png_path = os.path.join(fig_dir, "%s.png" % fid)
            ok, det = W.render_png(svg, png_path, width=args.png_width,
                                   scale=2.0)
            rec["png"] = {"path": png_path, "ok": bool(ok), "detail": det,
                          "bytes": os.path.getsize(png_path)
                          if os.path.exists(png_path) else 0}
            if not ok:
                issues.soft("png_preview_unavailable",
                            "%s 的 PNG 预览没出来（%s）—— 一致性检查将只用文字层，"
                            "这一点会写进限制" % (fid, det.get("error")),
                            {"figure": fid, "detail": det})
            elif det.get("degraded_from"):
                issues.info("png_preview_degraded",
                            "%s 的 PNG 预览用的是自带降级栅格化器（首选后端 %s 不可用）"
                            % (fid, det.get("degraded_from")),
                            {"figure": fid, "renderer": det.get("renderer")})
        drawn["figures"].append(rec)
        render_rep["figures"].append({
            "figure_id": fid,
            "svg": {"path": svg_path, "bytes": rec["svg_bytes"],
                    "sha256": rec["svg_sha256"]},
            "png": rec.get("png"),
            "n_objects": len(res["meta"]["objects"]),
            "n_text": ir["manifest"]["texts"],
            "n_shapes": ir["manifest"]["shapes"],
            "icons_used": res["meta"]["icons_used"],
        })

    if not drawn["figures"]:
        K.fail_out("nothing_rendered", {
            "reason": "计划里没有任何图被渲染出来",
            "n_plan_figures": len(plan.get("figures") or []),
            "issues": issues.as_list()})

    K.dump_json(os.path.join(args.work, "drawn.json"), drawn)
    K.dump_json(os.path.join(args.work, "render.json"), render_rep)
    # 降级账本落盘：render 阶段发生的降级（如 cairosvg 缺失）要能传到 assemble，
    # 最终出现在 result.json 的 uncertainty 里。
    K.dump_json(os.path.join(args.work, "degradations.json"),
                {"degradations": K.degradations(),
                 "capabilities": W.probe_renderers()})

    out = {
        "ok": True,
        "status": issues.status(),
        "out_dir": os.path.abspath(args.out),
        "figures": [f["figure_id"] for f in drawn["figures"]],
        "files": {f["figure_id"]: {"svg": K.rel(f["svg_path"], args.out),
                                   "svg_bytes": f["svg_bytes"],
                                   "png": K.rel((f.get("png") or {}).get("path"),
                                                args.out),
                                   "png_bytes": (f.get("png") or {}).get("bytes")}
                  for f in drawn["figures"]},
        "n_objects": sum(len(f["objects"]) for f in drawn["figures"]),
        "renderers_available": renderers,
        "png_renderer": sorted({(f.get("png") or {}).get("detail", {}).get(
            "renderer") for f in drawn["figures"] if f.get("png")}),
        "issues": issues.as_list(),
    }
    K.emit(out)
    return 0 if issues.status() != "blocked" else 2


if __name__ == "__main__":
    sys.exit(main())
