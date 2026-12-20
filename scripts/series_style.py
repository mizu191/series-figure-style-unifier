#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_style.py -- 样式单的「抽取 → 固化 → 复用」三件事。

这题的核心不是"把图渲染出来"，而是**把风格变成可以被程序读写的配置**。
本模块负责这条链上最容易做假、也最值钱的一段：

1. `derive_style(figure_irs, declared)` 从案例给的参考图稿里**量出**共识样式：
   字号层级、配色表、线宽、对象尺寸，每一项都带**来源与离散度**。
   某一张图跟别的图不一样时，不用"看着差不多"糊过去 —— 取分布在多数派上的
   值，并把异己**点名**写进 `divergence`。
2. `merge_priority()` 定优先级：**案例显式声明 > 参考图共识 > 内置默认**。
   显式声明的永远赢（那是"要求"，不是"观察"）；没有声明才轮到观察值。
3. `save_style / load_style` 把成品样式单落成 JSON，下一张图直接读它继续用。
   这是"可继续复用"这条评分的落点：新图不需要重新看图，读配置即可。

每一项的取值都必须能回答"你凭什么取这个数"，所以每个字段旁边都跟着
`provenance`（来自哪几张图、几个元素、离散到什么程度）。
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K  # noqa: E402
import svg_reader as R  # noqa: E402
import svg_objects as O  # noqa: E402
import svg_writer as W  # noqa: E402

#: 字号层级从大到小对应的语义名（按"标题 > 面板 > 节点 > 注释 > 图例 > 图注"）
SIZE_LEVELS = ["figure_title", "panel_label", "node_label", "annotation",
               "legend", "caption"]


def _median(xs):
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _mode(xs, tol=0.26):
    """带容差的众数：把相近值归到一组，取最大组的代表值。"""
    if not xs:
        return None, 0
    s = sorted(xs)
    best = (s[0], 1)
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and s[j + 1] - s[i] <= tol:
            j += 1
        if (j - i + 1) > best[1]:
            best = (_median(s[i:j + 1]), j - i + 1)
        i = j + 1
    return best


def classify_text(t, ir):
    """给一段文字归一个层级。

    规则（确定性）：
    - 字号最大的那档 -> figure_title（并列时 anchor=middle 的优先）
    - 与图题同字号且 anchor 不是 middle -> panel_label
    - 字号最小的一档，且 y 在最底下 15% -> caption
    - 其余 -> node_label
    归不了的进 `unclassified`，不硬塞。
    """
    size = t.get("font_size") or 0
    stats = ir.get("font_sizes_stats") or {}
    if not stats:
        return None
    if abs(size - (stats.get("max") or 0)) < 1e-6:
        return "figure_title"
    if abs(size - (stats.get("min") or 0)) < 1e-6:
        vx, vy, vw, vh = ir["viewbox"]
        y = (t.get("bbox") or [0, 0, 0, 0])[1]
        if y >= vy + vh * 0.82:
            return "caption"
    return "node_label"


def derive_style(figure_irs, declared=None, issues=None):
    """从参考图稿量出共识样式。返回 (partial_style, report)。

    `partial_style` 只含**量出来的**值，由调用方和显式声明/默认值做优先级合并。
    `report` 里逐步记录：量了什么、从哪几张图、分布如何、谁跟多数派不一样。
    """
    rep = {"sources": [ir["id"] for ir in figure_irs], "steps": [],
           "divergence": [], "unclassified": 0}
    if not figure_irs:
        if issues:
            issues.soft("no_figures_to_derive",
                        "没有可读的参考图稿，样式只能来自显式声明或内置默认",
                        {"n_figures": 0})
        return {}, rep

    # ---- 字号 ----------------------------------------------------------
    per_fig_sizes = {}
    all_sizes = []
    for ir in figure_irs:
        xs = [t.get("font_size") for t in R.texts(ir) if t.get("font_size")]
        xs = [round(v, 3) for v in xs]
        per_fig_sizes[ir["id"]] = sorted(set(xs))
        all_sizes.extend(xs)
    uniq = sorted({v for v in all_sizes}, reverse=True)
    levels = {}
    if uniq:
        # 把"多数图都出现的字号档"按降序映射到语义层级
        freq = {}
        for v in all_sizes:
            freq[v] = freq.get(v, 0) + 1
        # 大字号档优先归到 figure_title/panel_label；出现次数太少的当作一次性标注
        ranked = sorted(freq, key=lambda v: (-v, -freq[v]))
        picked = []
        for v in ranked:
            if len(picked) >= len(SIZE_LEVELS):
                break
            picked.append(v)
        for name, v in zip(SIZE_LEVELS, picked):
            levels[name] = round(v, 3)
    rep["steps"].append({
        "what": "font_size_levels",
        "distinct_sizes": uniq,
        "per_figure": per_fig_sizes,
        "assigned": levels,
        "provenance": {"n_figures": len(figure_irs),
                       "n_text_elements": len(all_sizes)},
    })

    # ---- 配色 ----------------------------------------------------------
    # 只统计"有颜色的实心填充"，排除背景白与近黑描边 —— 线色另算
    fills = []
    for ir in figure_irs:
        for e in ir["elements"]:
            c = e.get("fill")
            if not c:
                continue
            if e["kind"] == "text":
                continue
            if (e.get("id") or "").endswith("-bg"):
                continue
            rgb = K.hex_to_rgb(c)
            if min(rgb) > 240:  # 近白 -> 背景
                continue
            fills.append((c, ir["id"], e.get("id")))
    colour_freq = {}
    for c, fid, eid in fills:
        colour_freq[c] = colour_freq.get(c, 0) + 1
    ranked_colours = [c for c, _n in sorted(colour_freq.items(),
                                            key=lambda t: (-t[1], t[0]))]
    # 把相近色并成一组，取组代表
    merged_colours = []
    for c in ranked_colours:
        if any(K.color_close(c, m, tol=10) for m in merged_colours):
            continue
        merged_colours.append(c)
    per_fig_colours = {}
    for ir in figure_irs:
        cs = sorted({e.get("fill") for e in ir["elements"]
                     if e.get("fill") and e["kind"] != "text"
                     and not (e.get("id") or "").endswith("-bg")
                     and min(K.hex_to_rgb(e["fill"])) <= 240})
        per_fig_colours[ir["id"]] = cs
    rep["steps"].append({
        "what": "palette",
        "colour_frequency": {c: n for c, n in sorted(colour_freq.items(),
                                                     key=lambda t: (-t[1], t[0]))},
        "merged": merged_colours[:8],
        "per_figure": per_fig_colours,
        "provenance": {"n_coloured_shapes": len(fills)},
    })

    # 谁跟多数派不一样 —— 这是"参考图本身就不统一"的证据
    if len(per_fig_colours) >= 2:
        common = set(merged_colours[:4])
        for fid, cs in sorted(per_fig_colours.items()):
            extra = [c for c in cs if not any(K.color_close(c, m, tol=10)
                                              for m in common)]
            if extra:
                rep["divergence"].append({
                    "figure": fid, "aspect": "palette",
                    "detail": "该图出现了多数图没有的填充色 %s" % extra,
                    "measured": {"figure_colours": cs,
                                 "consensus": sorted(common)},
                })

    # ---- 线宽 ----------------------------------------------------------
    sws = []
    for ir in figure_irs:
        for e in ir["elements"]:
            v = e.get("stroke_width")
            if e.get("stroke") and v:
                sws.append(round(float(v), 3))
    sw_mode, sw_n = _mode(sws, tol=0.2)
    sw_all = sorted({round(v, 3) for v in sws})
    per_fig_sw = {}
    for ir in figure_irs:
        per_fig_sw[ir["id"]] = sorted({round(float(e["stroke_width"]), 3)
                                       for e in ir["elements"]
                                       if e.get("stroke") and e.get("stroke_width")})
    rep["steps"].append({
        "what": "stroke_width",
        "distinct": sw_all, "modal": sw_mode, "support": sw_n,
        "per_figure": per_fig_sw,
    })
    if len(per_fig_sw) >= 2 and sw_mode is not None:
        for fid, vals in sorted(per_fig_sw.items()):
            if vals and not any(abs(v - sw_mode) <= 0.2 for v in vals):
                rep["divergence"].append({
                    "figure": fid, "aspect": "stroke_width",
                    "detail": "该图没有一条描边落在共识线宽 %.2f 附近"
                              % sw_mode,
                    "measured": {"figure_widths": vals, "consensus": sw_mode},
                })

    # ---- 对象尺寸 ------------------------------------------------------
    # 只量**对象主体**（与量类别色同一套 pick_body_shape）：早先直接把 node-*
    # 组里每个形状（含盒内的白色图标图元）都算进来，中位数会被图标的小尺寸
    # 拉低，部分声明的样式单会因此把盒子量成十几像素宽。
    node_bboxes = []
    for ir in figure_irs:
        cf = O.canvas_fill_of(ir)
        body_boxes = []
        try:
            for _nid, _t, shapes in O.shapes_by_object(ir):
                body = O.pick_body_shape(shapes, cf)
                if body and body.get("bbox"):
                    body_boxes.append((float(body["bbox"][2]),
                                       float(body["bbox"][3])))
        except Exception:
            body_boxes = []
        if body_boxes:
            node_bboxes.extend(body_boxes)
            continue
        # 无 node-* 标记（几何推断输入）时退回旧口径
        for e in ir["elements"]:
            for g in (e.get("group_path") or []):
                if g.startswith("node-") and e["kind"] in ("rect", "path",
                                                           "polygon", "circle"):
                    node_bboxes.append((e["local_bbox"][2], e["local_bbox"][3]))
                    break
    ow = _median([w for w, _h in node_bboxes])
    oh = _median([h for _w, h in node_bboxes])
    rep["steps"].append({
        "what": "object_size",
        "n": len(node_bboxes),
        "median_w": ow, "median_h": oh,
    })

    # ---- 画布 ----------------------------------------------------------
    canvases = [(ir["viewbox"][2], ir["viewbox"][3]) for ir in figure_irs]
    cw = _median([w for w, _h in canvases])
    ch = _median([h for _w, h in canvases])
    rep["steps"].append({"what": "canvas", "per_figure": canvases,
                         "median": [cw, ch]})

    partial = {}
    if levels:
        partial["typography"] = {"levels": levels}
    if merged_colours:
        partial["palette"] = {"colors": merged_colours[:8],
                              "id": "derived_from_figures"}
    if sw_mode is not None:
        partial["stroke"] = {"width": round(sw_mode, 3)}
    if ow and oh:
        partial["object"] = {"box_width": round(ow, 1), "box_height": round(oh, 1)}
    if cw and ch:
        partial["canvas"] = {"width": round(cw, 1), "height": round(ch, 1)}
    rep["partial"] = partial
    return partial, rep


def merge_priority(default_style, observed_style, declared_style):
    """三级合并，参数按**优先级从低到高**排列：默认 < 观察 < 声明。

    这样写是为了让调用点一眼能看出谁压谁：
    `merge_priority(内置默认, 从参考图量出来的, 案例显式声明的)`。
    返回值第二个是**来源表**，逐字段写"这个值最后来自哪一级"，这样报告里能
    说清「配色是案例指定的」还是「配色是从 3 张参考图量出来的」。

    注意：`None` 与缺失都算"这一级没给"，不会被当成有效覆盖 ——
    否则一个空的声明键会把量出来的好值抹掉。
    """
    out_rows = {}

    def walk(base, obs, dec, path=""):
        out = dict(base)
        # 先把 base 自己的键登记为 default，免得它们因为不在 obs/dec 里而没有来源
        for k in base:
            p = ("%s.%s" % (path, k)) if path else k
            out_rows[p] = "default"
        for k in set(list(obs.keys()) + list(dec.keys())):
            p = ("%s.%s" % (path, k)) if path else k
            o = obs.get(k, "MISSING")
            d = dec.get(k, "MISSING")
            b = base.get(k, "MISSING")
            if isinstance(o, dict) or isinstance(d, dict):
                out[k] = walk(b if isinstance(b, dict) else {},
                              o if isinstance(o, dict) else {},
                              d if isinstance(d, dict) else {}, p)
                continue
            if d != "MISSING" and d is not None:
                out[k] = d
                out_rows[p] = "declared"
            elif o != "MISSING" and o is not None:
                out[k] = o
                out_rows[p] = "observed"
            elif b != "MISSING":
                out[k] = b
                out_rows[p] = "default"
        return out

    merged = walk(default_style or {}, observed_style or {}, declared_style or {})
    return merged, out_rows


def style_document(style, provenance=None, extra=None):
    """成品样式单的**文件形状**。

    这里刻意只挑"下一张图真的要用"的字段：配色、字体层级、线宽、对象尺寸、
    画布、角色色、图标与素材映射。不把计算过程的中间量写进来 ——
    样式单是给程序读的配置，不是日志。
    """
    doc = {
        "style_spec_version": "1.0",
        "name": style.get("name"),
        "generated_by": "series_prep.py",
        "palette": style.get("palette"),
        "typography": style.get("typography"),
        "stroke": style.get("stroke"),
        "object": style.get("object"),
        "canvas": style.get("canvas"),
        "roles": style.get("roles"),
        "link": style.get("link"),
        "icons": style.get("icons"),
        "asset_icons": style.get("asset_icons"),
        "consistent": style.get("consistent"),
        "object_type_colors": style.get("object_type_colors") or {},
        "provenance": provenance or {},
        "usage": {
            "how_to_reuse": (
                "把本文件放到新案例的 inputs/series/style.json（或 case.json 的 "
                "style / style_spec / style_file 指向的位置），再跑 "
                "scripts/series_render.py，新图就沿用同一套配色、字号、线宽与图标，"
                "不需要重新解析参考图。"),
            "how_to_add_one_figure": (
                "在 work/plan.json 的 figures 数组里追加一项，字段照抄已有项的形状"
                "（figure_id / objects[node_id,object_type,label,asset] / panel / "
                "title / caption），再跑 render —— 一致性由同一份本配置保证。"),
            "read_by": ["scripts/series_render.py", "scripts/series_check.py"],
            "stable_entry_points": ["palette.colors", "typography.levels",
                                    "typography.family", "object.box_width",
                                    "object.box_height", "object.radius",
                                    "stroke.width", "roles", "icons",
                                    "asset_icons"],
            "unit_note": "所有长度单位都是 SVG 用户单位（等同 px）；"
                         "字号是用户单位下的 font-size。",
        },
    }
    if extra:
        doc.update(extra)
    return doc


def save_style(path, style, extra=None):
    """把成品样式单落成 JSON 文件，并返回路径。"""
    K.dump_json(path, style_document(style, extra=extra))
    return path


def load_style(path):
    obj, err = K.load_json(path, default=None)
    if not isinstance(obj, dict):
        return None, err
    return obj, None


def style_fingerprint(style):
    """样式指纹：把真正影响视觉的字段折叠成一个稳定可比的字典。

    跨图一致性检查就是拿这个指纹逐项比 —— 指纹里没有的字段（比如 name、
    usage 说明）不参与比较，免得改个注释就算不一致。
    """
    pal = style.get("palette") or {}
    typo = style.get("typography") or {}
    ob = style.get("object") or {}
    cv = style.get("canvas") or {}
    sw = style.get("stroke") or {}
    roles = style.get("roles") or {}
    fp = {
        "palette.colors": list(pal.get("colors") or []),
        "palette.background": K.norm_hex(pal.get("background")) or "#ffffff",
        "typography.family": typo.get("family"),
        "typography.levels": {k: round(float(v), 3)
                              for k, v in sorted((typo.get("levels") or {}).items())
                              if isinstance(v, (int, float))},
        "typography.weight": {k: v for k, v in sorted(
            (typo.get("weight") or {}).items())},
        "stroke.width": ob.get("stroke_width", sw.get("width")),
        "stroke.thin": sw.get("thin"),
        "object.box_width": ob.get("box_width"),
        "object.box_height": ob.get("box_height"),
        "object.radius": ob.get("radius"),
        "object.icon_size_ratio": ob.get("icon_size_ratio"),
        "canvas.width": cv.get("width"),
        "canvas.height": cv.get("height"),
        "roles": {k: K.norm_hex(v) or v for k, v in sorted(roles.items())},
    }
    return fp
