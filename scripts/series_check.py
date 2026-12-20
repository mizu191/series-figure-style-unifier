#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_check.py -- 第 3 步：从**落盘的产物**反抽实测值，逐条核验。

    python scripts/series_check.py --work /app/work --out /app/output

这个脚本的存在就是为了让"统一"和"保留"变成**可证的**，而不是声称的：

- 它 **不读渲染器的内存状态**，只读 `out/figures/*.svg` 的字节与 `*.png` 的像素。
  于是"我按样式单画了"这种说法不成立 —— 图上真的是什么，就报什么。
- **跨图一致性**是逐项实测值两两比对。不一致时报的**不是一个"不一致"**，
  而是"第 2 张的 node_label 字号实测 16，样式单与其余各图是 11"这种指名道姓的
  差异，含实测值与差集。
- **素材数量**与**保留项**各自点名：少了哪个素材、哪个数值被改了，都写出来。

退出码：0 = 无硬伤；2 = 有硬伤（不要交）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K      # noqa: E402
import svg_reader as R      # noqa: E402
import series_style as S    # noqa: E402
import svg_writer as W      # noqa: E402
import svg_objects as O     # noqa: E402

# ---------------------------------------------------------------------------
# 阈值（每一项都在 references/checks.md 里写明理由与倒推方式）
# ---------------------------------------------------------------------------
TH = {
    "ink_share_min": 0.003,          # 绘图区非背景像素占比下限
    "series_colour_min_px": 5,       # 某个类别色在 PNG 上至少要有这么多像素
    "cvd_delta_e_min": 8.0,          # 三型色觉障碍模拟后两两最小 ΔE76
    "cvd_delta_l_min": 6.0,          # 同时要求灰度 L* 相差
    "overlap_max": 0.30,             # 文字包围盒两两重叠率上限
    "min_font_pt": 6.0,              # 最小字号
    "font_rel_tol": 0.02,            # 字号与样式单的允许相对偏差
    "colour_tol": 8,                 # 颜色通道差容差（对齐抗锯齿/量化）
    "text_bbox_uncertainty": 0.05,   # 文字包围盒估算的相对不确定度
}

HARD = "hard"
SOFT = "soft"


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def style_color_universe(style_doc):
    """样式单允许出现的**颜色字面量全集**。

    一个系列的用色不只有类别色：还有墨色（文字/描边）、辅助灰、画布底色。
    把这些一并算进来，`figure_matches_style_spec` 才不会把"用了样式单自己
    声明的墨色"误报成越界。
    """
    pal = (style_doc.get("palette") or {})
    if isinstance(pal, list):
        pal = {"colors": pal}
    roles = (style_doc.get("roles") or {})
    universe = []
    for v in list(pal.get("colors") or []):
        h = K.norm_hex(v)
        if h:
            universe.append(h)
    bg = K.norm_hex(pal.get("background")) or "#ffffff"
    universe.append(bg)
    for _k, v in sorted(roles.items()):
        h = K.norm_hex(v)
        if h:
            universe.append(h)
    # 声明的类型色也是合法的图上填充色（对象主体与图例色块都会用它）
    for _t, v in sorted((style_doc.get("object_type_colors") or {}).items()):
        h = K.norm_hex(v)
        if h:
            universe.append(h)
    for name in ("link",):
        h = K.norm_hex(((style_doc.get(name) or {}).get("color")))
        if h:
            universe.append(h)
    out = []
    for c in universe:
        if c not in out:
            out.append(c)
    return sorted(out)


def allowed_stroke_widths(style_doc):
    """样式单允许出现的线宽全集。

    包含：对象描边、细/粗档、连接线宽，以及**图标定义里自己声明的**线宽
    （素材直通时线宽来自素材本身，那也是"样式单的一部分"）。
    """
    ob = style_doc.get("object") or {}
    sw = style_doc.get("stroke") or {}
    lk = style_doc.get("link") or {}
    vals = {ob.get("stroke_width"), sw.get("width"), sw.get("thin"),
            sw.get("thick"), lk.get("width")}
    import re as _re
    for name, ic in sorted((style_doc.get("icons") or {}).items()):
        for m in _re.finditer(r'stroke-width="([0-9.]+)"',
                              (ic or {}).get("raw_svg") or ""):
            try:
                vals.add(float(m.group(1)))
            except ValueError:
                pass
        for p in (ic or {}).get("paths") or []:
            if p.get("sw") is not None:
                vals.add(float(p["sw"]))
        for key in ("circles", "rects"):
            for p in (ic or {}).get(key) or []:
                if p.get("sw") is not None:
                    vals.add(float(p["sw"]))
    return sorted(v for v in vals if isinstance(v, (int, float)))
def pick_consensus(values_by_fig, agg="mode"):
    """从各图的实测值里取共识。返回 (共识值, 支持它的图数, 各图原值)。"""
    flat = []
    for fid, vals in values_by_fig.items():
        for v in vals:
            flat.append(v)
    if not flat:
        return None, 0, values_by_fig
    counts = {}
    for v in flat:
        counts[v] = counts.get(v, 0) + 1
    best = max(counts.items(), key=lambda t: (t[1], -t[0]))
    return best[0], best[1], values_by_fig


def dump_checks(obj, path):
    K.dump_json(path, obj)


# ---------------------------------------------------------------------------
# 主检查
# ---------------------------------------------------------------------------

def run_checks(work, out, png_min_px=None):
    issues = K.Issues()
    checks = K.Checks()
    png_min_px = png_min_px or TH["series_colour_min_px"]

    plan, plan_err = K.load_json(os.path.join(work, "plan.json"), default={})
    style_doc, style_err = K.load_json(os.path.join(work, "style.json"), default={})
    inv_doc, _ = K.load_json(os.path.join(work, "invariants.json"), default={})
    inp, _ = K.load_json(os.path.join(work, "input_report.json"), default={})
    assets_doc, _ = K.load_json(os.path.join(work, "assets.json"), default={})
    src = plan.get("style_source") if isinstance(plan, dict) else {}
    plan = plan if isinstance(plan, dict) else {}
    style_doc = style_doc if isinstance(style_doc, dict) else {}

    fig_dir = os.path.join(out, "figures")
    fig_ids = [f.get("figure_id") for f in (plan.get("figures") or [])]

    # ================= A. 输入与样式单 =================================
    a1 = {"n_figures_in_report": len(inp.get("figures") or []),
          "figures": [(f.get("id"), f.get("sha256")) for f in
                      (inp.get("figures") or [])]}
    checks.record("input_read",
                  bool(inp.get("figures")) and bool(inp.get("input_dir")),
                  a1, "输入报告里有没有图稿的 path+sha256")

    t = inp.get("task")
    if t:
        checks.record("task_recorded", bool(t.get("sha256")),
                      {"path": t.get("path"), "sha256": t.get("sha256"),
                       "chars": t.get("chars")},
                      "task.md 读到了，记了路径+sha256+字符数")
    else:
        checks.record("task_recorded", False,
                      {"error": (inp.get("task_error") or {}).get("error"),
                       "looked": (inp.get("task_error") or {}).get("looked")},
                      "task.md 没读到，已记下找过哪些名字", hard=False)

    pal = (style_doc.get("palette") or {})
    typo = (style_doc.get("typography") or {})
    a3 = {"palette_colors": pal.get("colors"),
          "font_levels": typo.get("levels"),
          "object_box": [(style_doc.get("object") or {}).get("box_width"),
                         (style_doc.get("object") or {}).get("box_height")],
          "stroke_width": (style_doc.get("stroke") or {}).get("width")}
    checks.record("style_spec_present",
                  bool(pal.get("colors")) and bool(typo.get("levels"))
                  and bool(a3["object_box"][0]),
                  a3, "成品样式单必须同时有配色表、字号层级与对象尺寸")

    usage = style_doc.get("usage") or {}
    a4 = {"has_how_to_reuse": bool(usage.get("how_to_reuse")),
          "has_add_one_figure": bool(usage.get("how_to_add_one_figure")),
          "stable_entry_points": usage.get("stable_entry_points"),
          "n_icons": len(style_doc.get("icons") or {}),
          "n_asset_aliases": len(style_doc.get("asset_icons") or {})}
    # 这条**只查文书**：`usage` 段写没写全。它不能证明配置真的好用 ——
    # 那件事由下面的 `style_spec_reproduces_palette` 真跑一遍来证明。
    # 名字也就如实叫 `style_spec_documented`，不叫 "reusable"。
    checks.record("style_spec_documented",
                  a4["has_how_to_reuse"] and a4["has_add_one_figure"]
                  and bool(a4["stable_entry_points"]),
                  a4, "样式单要写清复用方法（`usage` 段的三个字段）")

    # --- A5/A6 已移到 C 段之后（那里 `irs` 与 `style_bg` 都已就绪）------


    ra = inp.get("renderers_available") or {}
    checks.record("renderers_probed", bool(ra), ra,
                  "记录环境里有哪些栅格化后端（决定 PNG 预览走哪条路）")

    # ================= B. 产物存在与可读 ===============================
    svg_paths = {}
    irs = {}
    for fid in fig_ids:
        p = os.path.join(fig_dir, "%s.svg" % fid)
        svg_paths[fid] = p
    b1 = {fid: (os.path.getsize(p) if os.path.exists(p) else 0)
          for fid, p in svg_paths.items()}
    checks.record("figures_exist",
                  bool(b1) and all(v > 0 for v in b1.values()), b1,
                  "每张图的 SVG 都落盘且非空")

    bad_read = {}
    for fid, p in svg_paths.items():
        try:
            irs[fid], _wn = R.read_svg(p)
        except K.Fatal as exc:
            bad_read[fid] = exc.reason
    checks.record("figures_readable", not bad_read,
                  {"read_ok": sorted(irs.keys()), "failed": bad_read},
                  "每张图的 SVG 都能被读回")

    b3 = {fid: (len([t for t in R.texts(irs[fid]) if not t.get("use_from")])
                if fid in irs else None)
          for fid in fig_ids}
    checks.record("svg_text_preserved",
                  bool(b3) and all((v or 0) > 0 for v in b3.values()), b3,
                  "SVG 里必须还有页面 <text>（可编辑），没被转成路径"
                  "（图标素材内部的原始文字不计）")

    png_paths = {}
    png_ok = {}
    for fid in fig_ids:
        p = os.path.join(fig_dir, "%s.png" % fid)
        png_paths[fid] = p
        png_ok[fid] = os.path.getsize(p) if os.path.exists(p) else 0
    has_png = any(v > 0 for v in png_ok.values())
    if plan.get("requested_format") or has_png:
        checks.record("png_preview_present",
                      has_png and all(v > 0 for v in png_ok.values()),
                      png_ok, "需要 PNG 预览时每张图都要有真实像素",
                      hard=False)
        if not (has_png and all(v > 0 for v in png_ok.values())):
            issues.soft("png_preview_missing",
                        "有图没有 PNG 预览（%s）—— 位图产物不完整，"
                        "像素级核对会因此缺失" % png_ok, png_ok)
    else:
        checks.skip("png_preview_present",
                    "案例未要求位图产物、也没有可用栅格化后端",
                    {"requested": plan.get("requested_format")})

    # ================= C0. 交付配置真的能复现本系列（否决级）============
    #
    # 这一段要用到 `style_bg` / `style_colors` 这些从样式单解析出来的量，
    # 所以先把它们算出来（C 段稍后会复用同一批值，不重复计算）。
    style_colors = [K.norm_hex(c) for c in (pal.get("colors") or [])]
    style_bg = K.norm_hex(pal.get("background")) or "#ffffff"
    #
    # 这一段是被盲验抓出来的否决级缺陷的修复点。原实现只检查 `usage` 里三个
    # 文档字段存在，**从不验证配置文件能不能复现配色** —— 典型的"没做却报成功"。
    #
    # 现在的做法是真的跑一遍：
    #   ① 拿**落盘的 style_spec.json**（不是内存里的 style）当唯一样式来源；
    #   ② 用它渲染一张包含本系列全部 object_type 的新图；
    #   ③ 从生成图里反抽每个类型实际用了什么色；
    #   ④ 与各图实测到的类型色逐项比对，不一致就指名道姓。
    #
    # 放在这里是因为它要用 `irs`（各图 IR）与 `style_bg`。
    # 优先验证**交付出去的** out/style_spec.json；它由 assemble 写出，所以
    # 单独跑本脚本时可能还不存在 —— 那就退到 work/style.json（内容同源），
    # 并在 measured 里写明用的是哪个文件。两种都不存在才算真失败。
    spec_candidates = [
        (os.path.join(out, "style_spec.json"), "delivered:out/style_spec.json"),
        (os.path.join(work, "style.json"),
         "fallback:work/style.json（out/style_spec.json 还没生成；"
         "assemble 一定会重跑本脚本，到那时验证的是交付版本）"),
    ]
    spec_path, spec_source = None, None
    for p, src in spec_candidates:
        if os.path.exists(p):
            spec_path, spec_source = p, src
            break
    reusable_report = {"spec_source": spec_source,
                       "spec_path": spec_path,
                       "exists": bool(spec_path)}
    type_fill_actual = {}   # type -> {color: [figures]}，来自产物图
    for fid, ir in sorted(irs.items()):
        _fills, by_type = O.figure_type_fills(ir, style_bg)
        for t, byc in by_type.items():
            for c in byc:
                type_fill_actual.setdefault(t, {}).setdefault(c, []).append(fid)
    series_type_color = {t: sorted(byc.items(),
                                   key=lambda kv: -len(kv[1]))[0][0]
                         for t, byc in sorted(type_fill_actual.items())}
    reusable_report["series_actual"] = series_type_color

    if not spec_path:
        checks.record("style_spec_reproduces_palette", False, reusable_report,
                      "找不到可验证的样式单（out/style_spec.json 与 "
                      "work/style.json 都不存在）")
        issues.hard("style_spec_missing_for_reuse",
                    "既没有 out/style_spec.json 也没有 work/style.json —— "
                    "无法验证「可继续复用」",
                    {"tried": [p for p, _s in spec_candidates]})
    else:
        spec_doc, serr = K.load_json(spec_path, default=None)
        if not isinstance(spec_doc, dict):
            checks.record("style_spec_reproduces_palette", False,
                          dict(reusable_report, error=serr),
                          "style_spec.json 读不出或不是对象")
            issues.hard("style_spec_unreadable",
                        "out/style_spec.json 读不出（%s）" % serr,
                        {"path": spec_path, "error": serr})
        else:
            reuse_style = W.resolve_style(dict(spec_doc))
            probe_objs = [{"node_id": "probe_%d" % i, "object_type": t,
                           "label": t}
                          for i, t in enumerate(sorted(series_type_color))]
            probe = W.render_scene(W.Scene({"figure_id": "reuse_probe",
                                            "objects": probe_objs}),
                                   reuse_style)
            tmpp = os.path.join(out, "_reuse_probe.svg")
            K.dump_text(tmpp, probe["svg"])
            reuse_actual = {}
            try:
                pir, _w = R.read_svg(tmpp)
                # 用**同一个**“对象主体”判法反抽探针图 —— 探针图是本包渲染器
                # 画的，主体就是那个填类别色的盒子。若改用"第一个 rect"，
                # 抽到的会是图例色块或图标白块，判定就假了。
                probe_fills, _pb = O.figure_type_fills(pir, style_bg)
                for t, c in probe_fills.items():
                    reuse_actual.setdefault(t, set()).add(c)
            except K.Fatal as exc:
                issues.hard("reuse_probe_unreadable",
                            "为验证复用性渲染的探针图读不回来（%s）" % exc.reason,
                            {"reason": exc.reason})
            finally:
                try:
                    os.remove(tmpp)
                except OSError:
                    pass

            mismatches = []
            for t, want in sorted(series_type_color.items()):
                got = sorted(x for x in (reuse_actual.get(t) or set())
                             if x != style_bg and min(K.hex_to_rgb(x)) <= 240)
                if not got:
                    mismatches.append({"object_type": t, "expected": want,
                                       "found": None,
                                       "why": "用样式单渲染该类型时没有画出任何"
                                              "填充色"})
                elif not any(K.color_close(g, want, TH["colour_tol"])
                             for g in got):
                    mismatches.append({"object_type": t, "expected": want,
                                       "found": got,
                                       "why": "复现出的颜色与系列实际不同"})
            reusable_report.update({
                "reused_from_spec": {k: sorted(v) for k, v in
                                     sorted(reuse_actual.items())},
                "object_type_colors_in_spec":
                    spec_doc.get("object_type_colors"),
                "mismatches": mismatches,
            })
            checks.record("style_spec_reproduces_palette", not mismatches,
                          reusable_report,
                          "拿样式单原样渲染本系列全部对象类型，反抽出的颜色必须"
                          "等于各图实际用的颜色")
            for d in mismatches:
                issues.hard(
                    "style_spec_cannot_reproduce_palette",
                    "交付的 style_spec.json 复现不出本系列的配色："
                    "对象类型 %s 在本系列里是 %s，用它渲染新图却得到 %s —— "
                    "这个配置文件交给下一张图会画出另一种颜色"
                    % (d["object_type"], d["expected"], d["found"]),
                    {"object_type": d["object_type"], "expected": d["expected"],
                     "found": d["found"], "why": d["why"],
                     "object_type_colors_in_spec":
                         spec_doc.get("object_type_colors")})

    # --- C0b **同类对象必须等于声明的映射**（含"两张图一起互换"的情形）---
    #
    # C2 只比"图与图之间是否一致"，比不出"全系列一起把两个类型换了色"。
    # 那属于"系列内部自洽，但偏离了已确认的映射"。这里补上"必须等于映射"。
    declared_map = dict((style_doc.get("object_type_colors") or {}))
    map_measured = {"declared_map": declared_map,
                    "series_actual": series_type_color,
                    "n_types_with_declaration": len(declared_map)}
    map_bad = []
    for t, want in sorted(declared_map.items()):
        w = K.norm_hex(want)
        if w is None:
            continue  # 槽位引用，交给 C2 的一致性判据
        got = series_type_color.get(t)
        if got is None:
            map_bad.append({"object_type": t, "declared": w, "actual": None,
                            "why": "声明的类型在图上根本没出现"})
            continue
        if not K.color_close(got, w, TH["colour_tol"]):
            map_bad.append({"object_type": t, "declared": w, "actual": got})
    map_measured["mismatches"] = map_bad
    if not declared_map:
        checks.skip("type_colour_matches_declared_map",
                    "样式单没有声明 object_type_colors，本项不适用",
                    map_measured)
    else:
        checks.record("type_colour_matches_declared_map", not map_bad,
                      map_measured,
                      "图上同类对象的实际颜色必须等于样式单声明的类型->颜色映射")
        for d in map_bad:
            issues.hard(
                "type_colour_off_map",
                "对象类型 %s 的实际颜色是 %s，但样式单声明的映射写的是 %s —— "
                "系列内部可能自洽，但已经偏离了已确认的映射"
                % (d["object_type"], d["actual"], d["declared"]), d)

    # ================= C. 跨图一致性（核心） ===========================
    # （`style_colors` / `style_bg` 已在 C0 段算出）
    style_sizes = sorted({round(float(v), 3)
                          for v in (typo.get("levels") or {}).values()
                          if isinstance(v, (int, float))})
    style_family = typo.get("family")
    style_sw = (style_doc.get("object") or {}).get("stroke_width",
                                                   (style_doc.get("stroke")
                                                    or {}).get("width"))
    colour_universe = style_color_universe(style_doc)
    sw_universe = allowed_stroke_widths(style_doc)
    weights = sorted({float(v) for v in (typo.get("levels") or {}).values()
                      if isinstance(v, (int, float))})

    # 允许出现的对象填充色：样式单调色板 + 声明的类型色映射。
    # 允许"合法子集"：某张图只用到其中几种类型（或调色板是备用色集）都算合规；
    # 不允许的是图上冒出样式单之外的颜色。
    allowed_object_colours = []
    for c in list(style_colors) + [K.norm_hex(v) for v in
                                   (style_doc.get("object_type_colors") or {}).values()]:
        if c and c not in allowed_object_colours:
            allowed_object_colours.append(c)

    def sig_colors(ir):
        """"有意义的填充色"：排除背景白、画布底色、图标内部与**文字填充**。

        文字填充（墨色/灰色）属于排版色，不是对象类别色；把它算进"跨图配色
        集合"会让只有标题/图注数量不同的合法子集被误判成配色不一致。
        """
        bag = []
        for e in ir["elements"]:
            if e.get("kind") == "text":
                continue
            if set(e.get("classes") or []).intersection({"link", "link-arrow"}):
                continue
            c = e.get("fill")
            if not c or e.get("use_from"):
                continue
            if c == style_bg or min(K.hex_to_rgb(c)) > 240:
                continue
            if (e.get("id") or "").endswith("-bg"):
                continue
            bag.append(c)
        return sorted(set(bag))

    # --- C1 配色：每张图的填充色都必须来自声明色池（允许合法子集）
    colours_by_fig = {fid: sig_colors(irs[fid]) for fid in irs}
    shared_colours = None
    for cs in colours_by_fig.values():
        s = set(cs)
        shared_colours = s if shared_colours is None else (shared_colours & s)
    consensus_colours = sorted(shared_colours or [])
    c1_details = []
    for fid, cs in sorted(colours_by_fig.items()):
        extra = [c for c in cs
                 if not any(K.color_close(c, a, TH["colour_tol"])
                            for a in allowed_object_colours)]
        if extra:
            c1_details.append({"figure": fid, "extra": extra,
                               "this_figure": cs,
                               "allowed": allowed_object_colours})
    checks.record("palette_consistent", not c1_details,
                  {"allowed": allowed_object_colours,
                   "shared": consensus_colours,
                   "per_figure": colours_by_fig,
                   "mismatches": c1_details},
                  "各图的对象填充色必须来自样式单调色板或声明的类型色"
                  "（允许只用到其中的合法子集；同类同色由 C2 单独核）")
    for d in c1_details:
        issues.hard("palette_inconsistent",
                    "图 %s 出现了样式单之外的对象填充色 %s（本图 %s；"
                    "允许的色池 %s）—— 这一张没有按本系列的配色表画"
                    % (d["figure"], d["extra"], d["this_figure"],
                       d["allowed"]), d)

    # --- C2 同一对象类型跨图同色（本包最核心的一致性断言）
    type_colour = {}
    type_colour_figs = {}
    for fid, ir in sorted(irs.items()):
        # 只比**对象主体**的颜色。早先按形状类型白名单抽，会连图标里的白色
        # 小图元一起抽进来；于是"两类对象都画成白色"也能算一致 —— 错得一致。
        _fills, by_type = O.figure_type_fills(ir, style_bg)
        for t, byc in by_type.items():
            for c in byc:
                key = (t, c)
                type_colour_figs.setdefault(key, set()).add(fid)
                type_colour.setdefault(t, {}).setdefault(c, set()).add(fid)
    c2_details = []
    for t, bycol in sorted(type_colour.items()):
        if len(bycol) > 1:
            c2_details.append({"object_type": t,
                               "colours": {c: sorted(f) for c, f in bycol.items()}})
    checks.record("type_colour_consistent", not c2_details,
                  {"types": {t: {c: sorted(f) for c, f in bycol.items()}
                             for t, bycol in sorted(type_colour.items())},
                   "mismatches": c2_details},
                  "同一个 object_type 在系列每一张图里必须画成同一个填充色")
    for d in c2_details:
        pairs = sorted(d["colours"].items(), key=lambda kv: -len(kv[1]))
        base_c, base_figs = pairs[0]
        for other_c, other_figs in pairs[1:]:
            issues.hard(
                "type_colour_inconsistent",
                "对象类型 %s 在不同图里颜色不同：%s 里是 %s，而 %s 里是 %s —— "
                "同一系列同类对象必须同色"
                % (d["object_type"], base_figs, base_c, other_figs, other_c),
                {"object_type": d["object_type"], "expected": base_c,
                 "expected_in": base_figs, "found": other_c,
                 "found_in": other_figs})

    # --- C3 字号：只许用样式单声明的层级；同名角色的字号跨图一致
    #     不再要求"各图字号集合完全相同" —— 某张图没有图注/注释/图例是
    #     合法子集，不是不一致；真正要守的是"不冒出未声明字号"与
    #     "同名角色在不同图里不飘"。
    def _text_role(t):
        cls = set(t.get("classes") or [])
        for r in ("figure-title", "panel-label", "node-label",
                  "node-annotation", "legend-text", "figure-caption",
                  "axis-label", "annotation", "link-label"):
            if r in cls:
                return r
        gp = " ".join(x for x in (t.get("group_path") or [])
                      if isinstance(x, str))
        if "head" in gp:
            return "head"
        if "foot" in gp:
            return "foot"
        return "other"

    def _font_texts(ir):
        # 图标（<use> 展开自给定素材）内部的原始文字不计入图片的字体层：
        # 那是素材自带的字节，不是本系列排版的文字。
        return [t for t in R.texts(ir) if not t.get("use_from")
                and (t.get("font_size") or 0) > 0]

    sizes_by_fig = {fid: sorted({round(float(t["font_size"]), 3)
                                 for t in _font_texts(ir)})
                    for fid, ir in sorted(irs.items())}
    roles_by_fig = {}
    for fid, ir in sorted(irs.items()):
        rmap = {}
        for t in _font_texts(ir):
            rmap.setdefault(_text_role(t), set()).add(
                round(float(t["font_size"]), 3))
        roles_by_fig[fid] = {r: sorted(v) for r, v in sorted(rmap.items())}
    c3_out_of_spec = []
    if style_sizes:
        for fid, sizes in sorted(sizes_by_fig.items()):
            extra = [v for v in sizes
                     if not any(abs(v - s) <= max(TH["font_rel_tol"] * s, 0.05)
                                for s in style_sizes)]
            if extra:
                c3_out_of_spec.append({
                    "figure": fid, "font_sizes": extra,
                    "declared": style_sizes, "this_figure": sizes})
    c3_role_mismatch = []
    all_roles = sorted({r for rm in roles_by_fig.values() for r in rm})
    for r in all_roles:
        figs_with = {fid: rm[r] for fid, rm in sorted(roles_by_fig.items())
                     if r in rm}
        if len(figs_with) < 2:
            continue
        if len({tuple(v) for v in figs_with.values()}) > 1:
            c3_role_mismatch.append({"role": r, "per_figure": figs_with})
    c3_details = c3_out_of_spec + c3_role_mismatch
    checks.record("font_sizes_consistent",
                  not c3_out_of_spec and not c3_role_mismatch,
                  {"per_figure": sizes_by_fig,
                   "declared": style_sizes,
                   "role_sizes": roles_by_fig,
                   "out_of_spec": c3_out_of_spec,
                   "role_mismatches": c3_role_mismatch},
                  "每张图的字号必须取自样式单声明的层级；"
                  "同名角色（图题/节点标签/图注等）的字号在各图之间一致"
                  "（允许某张图没有某个角色）")
    for d in c3_out_of_spec:
        issues.hard(
            "font_size_inconsistent",
            "图 %s 使用了样式单未声明的字号 %s（样式单声明 %s；本图全部字号 %s）"
            "—— 同一系列只能使用声明的字号层级"
            % (d["figure"], d["font_sizes"], d["declared"], d["this_figure"]),
            d)
    for d in c3_role_mismatch:
        issues.hard(
            "font_size_inconsistent",
            "角色 %s 的字号在不同图里不一致：%s —— 同一角色必须共用同一字号"
            % (d["role"], d["per_figure"]), d)

    # --- C4 字体族（图标素材内部自带的字体不算本图的排版字体）
    fam_by_fig = {fid: sorted({t.get("font_family") for t in R.texts(ir)
                               if t.get("font_family") and not t.get("use_from")})
                  for fid, ir in sorted(irs.items())}
    c4 = {fid: v for fid, v in fam_by_fig.items()}
    uniq_fams = sorted({f for v in fam_by_fig.values() for f in v})
    checks.record("font_family_consistent", len(uniq_fams) <= 1,
                  {"per_figure": c4, "distinct": uniq_fams},
                  "各图字体族必须一致")
    if len(uniq_fams) > 1:
        issues.hard("font_family_inconsistent",
                    "各图使用了不止一种字体族：%s（按图：%s）"
                    % (uniq_fams, c4), {"distinct": uniq_fams,
                                        "per_figure": c4})

    # --- C5 线宽：只许用样式单声明的档位（允许合法子集）
    #     不再要求各图线宽集合完全相同：一张图没有连接线/没有图标，自然
    #     少一档；真正要守的是"不冒出样式单之外的线宽"。同类对象主体的
    #     线宽一致由 C7 单独核。
    sw_by_fig = {fid: sorted({round(float(v), 3) for v in ir["stroke_widths"]})
                 for fid, ir in sorted(irs.items())}
    uniq_sw = sorted({v for cs in sw_by_fig.values() for v in cs})
    c5_details = []
    if sw_universe:
        for fid, vals in sorted(sw_by_fig.items()):
            off = [v for v in vals
                   if not any(abs(v - s) <= 0.05 for s in sw_universe)]
            if off:
                c5_details.append({"figure": fid, "off_spec": off,
                                   "this_figure": vals,
                                   "style_spec_allowed": sw_universe})
    checks.record("stroke_widths_consistent", not c5_details,
                  {"per_figure": sw_by_fig, "distinct": uniq_sw,
                   "style_spec_allowed": sw_universe, "off_spec": c5_details},
                  "各图线宽必须取自样式单声明过的档位"
                  "（允许只用到其中几档；同类对象线宽由 C7 单独核）")
    for d in c5_details:
        issues.hard(
            "stroke_width_inconsistent",
            "图 %s 的线宽 %s 不在样式单声明的档位 %s 里（本图全部线宽 %s）"
            "—— 同一系列只能使用声明的线宽档位"
            % (d["figure"], d["off_spec"], d["style_spec_allowed"],
               d["this_figure"]), d)

    # --- C6 画布：方向一致 + 尺寸与系列画布相差 ≤10%
    #     参考画布优先取样式单声明的 canvas；但若所有输出图因内容排布一致
    #     扩了画布，则输出图自身的一致画布才是参考（不能拿输入画布硬卡输出）。
    #     判据是聚类一致：多数图落在同一画布簇（±10%）即可，个别偏离的图
    #     才报不一致；不再要求 viewBox 逐位相等。
    cv_by_fig = {fid: [round(v, 3) for v in ir["viewbox"]]
                 for fid, ir in sorted(irs.items())}

    def _canvas_orientation(w, h):
        ar = (w / h) if h else 1.0
        return ("landscape" if ar > 1.08 else
                "portrait" if ar < 0.92 else "square")

    def _cv_close(a, b, tol):
        return (abs(a[0] - b[0]) / max(abs(b[0]), 1e-9) <= tol
                and abs(a[1] - b[1]) / max(abs(b[1]), 1e-9) <= tol)

    cv_tol = 0.10
    cv_doc = style_doc.get("canvas") or {}
    style_w = float(cv_doc.get("width") or 0) or None
    style_h = float(cv_doc.get("height") or 0) or None
    fig_cvs = {fid: (float(cv[2]), float(cv[3]))
               for fid, cv in cv_by_fig.items()}
    by_orientation = {}
    for fid, canvas in fig_cvs.items():
        by_orientation.setdefault(_canvas_orientation(*canvas), {})[fid] = canvas
    c6_details = []
    references = {}
    # Preserve source orientation. Landscape, portrait and square figures are
    # compared within their own groups; forcing one orientation would alter the
    # scientific layout rather than unify its visual style.
    for orient, group in sorted(by_orientation.items()):
        candidates = []
        for canvas in group.values():
            if canvas not in candidates:
                candidates.append(canvas)
        if (style_w and style_h
                and _canvas_orientation(style_w, style_h) == orient
                and (style_w, style_h) not in candidates):
            candidates.append((style_w, style_h))
        if not candidates:
            continue

        def _score(candidate):
            return sum(1 for canvas in group.values()
                       if _cv_close(canvas, candidate, cv_tol))

        def _rank(candidate):
            is_style = bool(style_w and style_h
                            and _cv_close(candidate, (style_w, style_h), cv_tol))
            return (_score(candidate), 1 if is_style else 0,
                    -candidate[0], -candidate[1])

        ref_w, ref_h = max(candidates, key=_rank)
        references[orient] = [ref_w, ref_h]
        for fid, (vw, vh) in sorted(group.items()):
            if not _cv_close((vw, vh), (ref_w, ref_h), cv_tol):
                dw = abs(vw - ref_w) / ref_w
                dh = abs(vh - ref_h) / ref_h
                c6_details.append({
                    "figure": fid, "viewbox": cv_by_fig[fid],
                    "reference": [ref_w, ref_h], "orientation": orient,
                    "reasons": ["同方向组内尺寸相对 %.1fx%.1f 偏差 %.1f%%/%.1f%%（容差 %.0f%%）"
                                % (ref_w, ref_h, dw * 100, dh * 100, cv_tol * 100)]})
    checks.record("canvas_consistent", not c6_details,
                  {"per_figure": cv_by_fig,
                   "references_by_orientation": references,
                   "tolerance": cv_tol,
                   "mismatches": c6_details},
                  "保留横版/竖版/方形方向；同一方向组内尺寸与参考画布相差不超过 10%")
    for d in c6_details:
        issues.hard("canvas_inconsistent",
                    "图 %s 的画布 %s 与同方向参考画布 %s 不一致（%s）"
                    % (d["figure"], d["viewbox"], d["reference"],
                       "；".join(d["reasons"])), d)

    # --- C7 同类对象画法（形状签名 + 线宽 + 线色）
    #
    # 只比**对象主体**那块形状。早先连图标里的图元一起收进签名集合，
    # 于是同一个类型在一张图上多出一个图标形状就算"画法不一致" —— 误报。
    obj_style = {}
    for fid, ir in sorted(irs.items()):
        cf = O.canvas_fill_of(ir)
        for _nid, t, shapes in O.shapes_by_object(ir):
            body = O.pick_body_shape(shapes, cf)
            if body is None:
                continue
            key = t
            # Aspect ratio belongs to layout, not drawing grammar. Preserve
            # measured dimensions while still requiring the same shape family,
            # stroke colour, width and semantic classes for each object type.
            shape_kind = body.get("kind") or str(body.get("shape_sig") or "").split("|")[0]
            obj_style.setdefault(key, {}).setdefault(
                (shape_kind, body.get("stroke"),
                 body.get("stroke_width"),
                 tuple(body.get("classes") or [])), []).append(fid)
    c7_details = []
    for t, variants in sorted(obj_style.items()):
        variants = {k: sorted(set(v)) for k, v in variants.items()
                    if len(set(v)) < len(irs) or len(variants) == 1}
        if len(variants) > 1:
            c7_details.append({"object_type": t,
                               "variants": [{"shape_sig": k[0], "stroke": k[1],
                                             "stroke_width": k[2],
                                             "figures": v}
                                            for k, v in variants.items()]})
    checks.record("object_rendering_consistent", not c7_details,
                  {"mismatches": c7_details,
                   "types": len(obj_style)},
                  "同一 object_type 的形状类别/描边色/线宽必须一致；保留原图尺寸与长宽比")
    for d in c7_details:
        issues.hard("object_rendering_inconsistent",
                    "对象类型 %s 的画法在不同图里不一样：%s"
                    % (d["object_type"],
                       "; ".join("%s(线宽 %s) 出现在 %s" %
                                 (v["shape_sig"], v["stroke_width"], v["figures"])
                                 for v in d["variants"])),
                    d)

    # --- C8 图标：同一素材在系列里必用同一图标
    icon_by_asset = {}
    for fid, ir in sorted(irs.items()):
        for e in ir["elements"]:
            if not e.get("use_from"):
                continue
            a = (e.get("data") or {}).get("data-asset-id")
            icon_by_asset.setdefault((a or e["use_from"]), {}).setdefault(
                e["use_from"], set()).add(fid)
    c8_details = [{"asset": a, "icons": {i: sorted(f) for i, f in byic.items()}}
                  for a, byic in sorted(icon_by_asset.items())
                  if len(byic) > 1]
    checks.record("icon_consistent", not c8_details,
                  {"by_asset": {a: {i: sorted(f) for i, f in byic.items()}
                                for a, byic in sorted(icon_by_asset.items())},
                   "mismatches": c8_details},
                  "同一素材在系列所有图里必须用同一个图标")
    for d in c8_details:
        issues.hard("icon_inconsistent",
                    "素材 %s 在不同图里用了不同图标：%s"
                    % (d["asset"], d["icons"]), d)

    # --- C9 每张图实测值 vs 样式单声明（反抽比对的正向版）
    #     "越界"的判据是**样式单声明的颜色/线宽/字号全集**，不是单一类别色 ——
    #     样式单自己声明的墨色、细线、图标线宽都算合规。
    #     图标（<use> 展开自给定素材）内部的原始文字不计入字号/字体核对：
    #     那是素材自带字节（声明素材的文字卫生），不是本系列的排版文字。
    c9 = []
    for fid, ir in sorted(irs.items()):
        bad = {}
        page_texts = [t for t in R.texts(ir) if not t.get("use_from")]
        used_sizes = sorted({round(float(t["font_size"]), 3)
                             for t in page_texts if t.get("font_size")})
        extra_sizes = [v for v in used_sizes
                       if style_sizes and not any(
                           abs(v - s) <= max(TH["font_rel_tol"] * s, 0.05)
                           for s in style_sizes)]
        if extra_sizes:
            bad["font_sizes_not_in_spec"] = {
                "found": extra_sizes, "spec": style_sizes}
        bad_colours = [c for c in sig_colors(ir)
                       if colour_universe and not any(
                           K.color_close(c, s, TH["colour_tol"])
                           for s in colour_universe)]
        if bad_colours:
            bad["colours_not_in_spec"] = {
                "found": bad_colours, "spec": colour_universe}
        if sw_universe:
            off_sw = [v for v in ir["stroke_widths"]
                      if not any(abs(v - s) <= 0.05 for s in sw_universe)]
            if off_sw:
                bad["stroke_widths_not_in_spec"] = {
                    "found": off_sw, "spec": sw_universe}
        if style_family:
            off_fam = sorted({t.get("font_family") for t in page_texts
                              if t.get("font_family")
                              and t["font_family"] != style_family})
            if off_fam:
                bad["font_family_not_in_spec"] = {"found": off_fam,
                                                  "spec": style_family}
        if bad:
            c9.append({"figure": fid, **bad})
    checks.record("figure_matches_style_spec", not c9,
                  {"mismatches": c9,
                   "spec": {"fonts": style_sizes, "classes_colours": style_colors,
                            "colour_universe": colour_universe,
                            "stroke_widths_allowed": sw_universe,
                            "family": style_family}},
                  "每张图实测到的字号/配色/线宽/字体必须落在样式单声明的取值上")
    for d in c9:
        fid = d["figure"]
        for k in ("font_sizes_not_in_spec", "colours_not_in_spec",
                  "stroke_widths_not_in_spec", "font_family_not_in_spec"):
            if k in d:
                issues.hard(
                    "figure_differs_from_style_spec",
                    "图 %s 的 %s 超出样式单：实测 %s，样式单声明 %s —— "
                    "这一张没有按本系列样式单渲染"
                    % (fid, k, d[k].get("found"), d[k].get("spec")),
                    {"figure": fid, "aspect": k, **d[k]})

    # --- C10 PNG 反抽：**这一类对象被指定的颜色**必须真出现在像素里
    #     判据是"图里实际用到的类别色"，不是"调色板里的每个色" ——
    #     调色板是可用色集，案例给了 4 个颜色而图里只有 2 类对象是正常的。
    #     这里要拦的是另一种情况：SVG 里写了某个色，PNG 上却查无此色（没真画出来）。
    type_fill_in_fig = {}
    for fid, ir in sorted(irs.items()):
        # 只看**对象主体**画了什么色。白图标不是类别色，收进来会让
        # "这个色在像素里出现了"靠图标的白像素蒙混过去。
        _fills, by_type = O.figure_type_fills(ir, style_bg)
        type_fill_in_fig[fid] = {t: sorted(byc) for t, byc in sorted(by_type.items())}

    png_pal = {}
    missing_in_png = []
    unused_palette = []
    for fid in fig_ids:
        p = png_paths.get(fid)
        if not p or not os.path.exists(p):
            continue
        cols, err = K.dominant_colors(p, max_colors=48, min_count=2)
        if err:
            png_pal[fid] = {"error": err}
            continue
        counts = {c: n for c, n, _s in cols}
        png_pal[fid] = {"top_colours": [(c, n) for c, n, _s in cols[:14]],
                        "n_distinct": len(cols)}
        used_here = set()
        for t, cs in (type_fill_in_fig.get(fid) or {}).items():
            for sc in cs:
                hit = None
                for c, n in counts.items():
                    if K.color_close(c, sc, TH["colour_tol"]):
                        hit = n
                        break
                if hit is None or hit < png_min_px:
                    missing_in_png.append({
                        "figure": fid, "object_type": t, "expected": sc,
                        "expected_upstream": sc, "found_px": hit or 0,
                        "threshold": png_min_px})
                else:
                    used_here.add(sc)
        for c in style_colors:
            if not any(K.color_close(c, x, TH["colour_tol"]) for x in used_here):
                unused_palette.append({"figure": fid, "palette_colour": c})
    if png_pal:
        checks.record("png_palette_matches_spec", not missing_in_png,
                      {"per_figure": png_pal,
                       "missing": missing_in_png,
                       "figure_type_colours": type_fill_in_fig,
                       "threshold_px": png_min_px},
                      "图上用到的每个类别色都要在真实像素里真的出现")
        for d in missing_in_png:
            issues.hard(
                "series_colour_absent_in_png",
                "对象类型 %s 在图 %s 的 SVG 里画的是 %s，但在该图的真实像素里"
                "只找到 %d 个像素（阈值 %d）—— 这个颜色并没有真的被画出来"
                % (d["object_type"], d["figure"], d["expected"],
                   d["found_px"], d["threshold"]),
                d)
        if unused_palette:
            uu = sorted({u["palette_colour"] for u in unused_palette})
            issues.info("palette_colours_unused",
                        "案例给的调色板里有 %d 个颜色没被任何对象类型用到：%s —— "
                        "这是可用的备用色，不是缺陷（案例给的是可用色集）"
                        % (len(uu), uu),
                        {"unused": uu})
    else:
        # 没有像素可反抽 —— 这项**没有被执行**，而且这是一次真实的覆盖损失。
        # 记为软伤（partial），不记 pass："零命中不算成功"。
        why = ("没有可读的 PNG 预览（栅格化后端缺失或失败），"
               "无法做像素级反抽：%s"
               % {k: v.get("error") for k, v in png_pal.items()
                  if v.get("error")})
        checks.skip("png_palette_matches_spec", why,
                    {"figures_with_png": sorted(png_pal.keys()),
                     "errors": {k: v.get("error") for k, v in png_pal.items()
                                if v.get("error")}})
        issues.soft("pixel_checks_skipped",
                    "本次运行拿不到 PNG 像素（%s），"
                    "像素级的一致性反抽**未执行** —— 一致性只由文字层支持，"
                    "覆盖度低于完整运行。这一点会写进 uncertainty。"
                    % why, {"reason": why})

    # ================= D. 对象与素材 ===================================
    plan_objs = {}
    plan_assets = {}
    for f in (plan.get("figures") or []):
        fid = f.get("figure_id")
        plan_objs[fid] = [(o.get("node_id"), o.get("object_type"),
                           o.get("label"), o.get("asset") or None)
                          for o in (f.get("objects") or [])]
        plan_assets[fid] = sorted({o.get("asset") for o in (f.get("objects") or [])
                                   if o.get("asset")})
    drawn_objs = {}
    drawn_assets = {}
    for fid, ir in sorted(irs.items()):
        seen = []
        for e in ir["elements"]:
            d = e.get("data") or {}
            nid = d.get("data-node-id")
            if nid and nid not in [s[0] for s in seen]:
                # 空字符串与"没有素材"是同一件事，统一成 None 再比，
                # 免得把"没写 data-asset-id"报成"对象不符"。
                seen.append((nid, d.get("data-object-type"),
                             d.get("data-label"),
                             d.get("data-asset-id") or None))
        drawn_objs[fid] = seen
        drawn_assets[fid] = sorted({s[3] for s in seen if s[3]})
    d1_diff = {}
    for fid in sorted(set(list(plan_objs.keys()) + list(drawn_objs.keys()))):
        want = set(plan_objs.get(fid) or [])
        got = set(drawn_objs.get(fid) or [])
        if want != got:
            d1_diff[fid] = {"missing": sorted(want - got),
                            "extra": sorted(got - want)}
    checks.record("objects_match_plan", not d1_diff,
                  {"plan": plan_objs, "drawn": drawn_objs, "diff": d1_diff},
                  "图上每个对象（id/类型/标签/素材）必须与计划一一对应")
    for fid, d in d1_diff.items():
        issues.hard("object_mismatch",
                    "图 %s 的对象与计划不符：缺少 %s；多出 %s"
                    % (fid, d["missing"] or "无", d["extra"] or "无"),
                    {"figure": fid, **d})

    # Directed relations are scientific content too. Compare endpoint identity
    # and arrow direction from the serialized SVG, not from renderer memory.
    planned_links = {}
    drawn_links = {}
    for fig in plan.get("figures") or []:
        fid = fig.get("figure_id")
        planned_links[fid] = sorted(
            (str(lk.get("from")), str(lk.get("to")), bool(lk.get("arrow")))
            for lk in (fig.get("links") or []))
        paths = [e for e in (irs.get(fid) or {}).get("elements", [])
                 if "link" in (e.get("classes") or [])]
        arrows = [(str((e.get("data") or {}).get("data-link-from")),
                   str((e.get("data") or {}).get("data-link-to")))
                  for e in (irs.get(fid) or {}).get("elements", [])
                  if "link-arrow" in (e.get("classes") or [])]
        drawn_links[fid] = sorted(
            (str((e.get("data") or {}).get("data-link-from")),
             str((e.get("data") or {}).get("data-link-to")),
             (str((e.get("data") or {}).get("data-link-from")),
              str((e.get("data") or {}).get("data-link-to"))) in arrows)
            for e in paths)
    if any(planned_links.values()):
        link_diff = {fid: {"planned": planned_links[fid], "drawn": drawn_links.get(fid, [])}
                     for fid in planned_links
                     if planned_links[fid] != drawn_links.get(fid, [])}
        checks.record("links_match_plan", not link_diff,
                      {"diff": link_diff, "planned": planned_links, "drawn": drawn_links},
                      "连接关系的端点与箭头方向必须从输入保留到落盘 SVG")
        if link_diff:
            issues.hard("link_relation_mismatch",
                        "落盘连接关系或箭头方向与计划不符：%s" % sorted(link_diff),
                        link_diff)
    else:
        checks.skip("links_match_plan", "输入没有可确认的对象连接关系",
                    {"planned": planned_links, "drawn": drawn_links})

    req = assets_doc.get("required")
    have = assets_doc.get("n_usable")
    used = assets_doc.get("n_used")
    d2 = {"required": req, "n_available": assets_doc.get("n_available"),
          "n_usable": have, "n_used": used,
          "declared_key": assets_doc.get("declared_key"),
          "available_files": assets_doc.get("available_files"),
          "used": assets_doc.get("used")}
    if req is None:
        # 案例没声明数量 -> 这项**没有被执行**，记 skip，不记 pass。
        # （"零命中不算成功"：要求没被真正执行时状态必须是未执行/不适用。）
        checks.skip("asset_count_matches_declared",
                    "案例未声明素材数量（case.json 里没有 asset_count 一类键），"
                    "本项不适用，只记录实际给到几个", d2)
    else:
        # A zero-new-assets case may still instantiate icons embedded in the
        # previous style_spec. Those are reused definitions, not new files.
        inherited_reuse = (req == 0 and not assets_doc.get("available_files")
                           and have == 0 and (used or 0) > 0
                           and bool(style_doc.get("icons")))
        d2["inherited_icon_reuse"] = inherited_reuse
        ok = inherited_reuse or ((have == req) and (used == req))
        checks.record("asset_count_matches_declared", ok, d2,
                      "案例要求几个新素材就要给几个、用几个；旧样式内嵌图标不计入新素材数")
        if have != req and not inherited_reuse:
            issues.hard(
                "asset_count_mismatch",
                "案例要求 %s 个素材（case.json 的 %s），实际可用 %s 个"
                "（给到 %s 个）—— 差 %d 个：%s"
                % (req, d2["declared_key"], have, assets_doc.get("n_available"),
                   (have or 0) - req, assets_doc.get("available_files")),
                d2)
        if used is not None and used != req and not inherited_reuse:
            issues.hard(
                "asset_usage_mismatch",
                "案例要求用 %s 个素材，实际只用上 %s 个（%s）—— "
                "有素材没有被用在图稿里" % (req, used, assets_doc.get("used")),
                d2)

    # 「同一份素材的文件名与去扩展名写法」是同一个键的两种拼法，不算两个素材；
    # 只有当它的**所有拼法**都没出现时，才算这份素材真的没被用上。
    _used = {x for v in drawn_assets.values() for x in v}
    unused = [a for a in (style_doc.get("asset_icons") or {}) if a not in _used]
    unused_assets = [a for a in unused
                     if a not in _used
                     and os.path.splitext(a)[0] not in _used]
    d3 = {"alias_keys": sorted((style_doc.get("asset_icons") or {}).keys()),
          "used_in_figures": sorted(_used),
          "unused_keys": unused,
          "unused_assets": unused_assets}
    if not (assets_doc.get("available_files") or []):
        checks.skip("every_asset_used",
                    "本轮没有显式素材文件；继承样式里的休眠图标不属于本轮使用指标", d3)
    else:
        checks.record("every_asset_used", not unused_assets, d3,
                      "每个给定素材都要在系列图里真的出现（文件名与去扩展名写法视为同一个）",
                      hard=False)
        if unused_assets:
            issues.soft("asset_unused",
                        "有 %d 个给定素材没在任何图里出现：%s"
                        % (len(unused_assets), unused_assets), d3)

    # 素材映射文件（"可继续复用"的落点之一）
    amap = plan.get("assets") or {}
    d4 = {"map_in_style": len(style_doc.get("asset_icons") or {}),
          "used": d3["used_in_figures"],
          "declared_files": amap.get("available_files"),
          "origin": src.get("origin") if isinstance(src, dict) else None}
    checks.record("asset_mapping_reusable", d4["map_in_style"] > 0
                  if (amap.get("available_files") or []) else True, d4,
                  "素材对应关系要落在配置里，下一张图能直接沿用", hard=False)

    # ================= E. 保留项 =======================================
    inv = inv_doc.get("invariants") or []
    unchanged = inv_doc.get("unchanged_text") or []
    all_text = {}
    for fid, ir in irs.items():
        # 只把**页面文字**算进来：图标（<use> 展开自给定素材）内部的原始
        # 文字是素材自带的字节，不能拿来顶替/冒充本图的保留文字（素材文字卫生）。
        all_text[fid] = [t.get("text") or "" for t in R.texts(ir)
                         if not t.get("use_from")]

    e1_fail = []
    for it in inv:
        k = it.get("kind")
        v = it.get("value")
        where = str(it.get("where") or "")
        fid = where.split("@")[0].split(":")[0]
        # 案例声明的保留项（where 以 case.json 开头）是**全系列级**的约束，
        # 不绑定某一张图；从图上量出来的才绑定到那一位。
        if fid.startswith("case") or fid not in all_text:
            pool = [t for cs in all_text.values() for t in cs]
            scope = "any_figure"
        else:
            pool = all_text.get(fid) or []
            scope = fid
        if k == "figure_title":
            if not any(v == t for t in pool):
                e1_fail.append({"kind": k, "value": v, "figure": fid,
                                "why": "图题在生成图里找不到（逐字）"})
        elif k in ("panel_label",):
            if not any(v == t for t in pool):
                e1_fail.append({"kind": k, "value": v, "figure": fid,
                                "why": "该项在生成图里找不到（逐字）"})
        elif k == "numbering":
            number_pattern = re.compile(re.escape(str(v)) + r"(?![A-Za-z0-9])")
            if not any(number_pattern.search(t) for t in pool):
                e1_fail.append({"kind": k, "value": v, "figure": fid,
                                "why": "编号必须作为完整编号在原图对应文字中原样出现"})
        elif k == "declared":
            check_as = it.get("check_as") or "exact_text"
            num, unit = it.get("number"), it.get("unit")
            if check_as == "measure" and num is not None:
                hit = any((str(K.num(num)) in t or ("%g" % num) in t)
                          and unit in t for t in pool)
                if not hit:
                    e1_fail.append({
                        "kind": k, "value": v, "number": num, "unit": unit,
                        "figure": fid, "check_as": check_as,
                        "why": "案例声明要保留的数值 %s%s 没有在同一条文字里"
                               "同时出现" % (num, unit)})
            elif check_as == "numbering":
                if not any(v == t or v in t for t in pool):
                    e1_fail.append({"kind": k, "value": v, "figure": fid,
                                    "check_as": check_as,
                                    "why": "案例声明要保留的编号在图里找不到"})
            else:
                if not any(str(v) == t or str(v) in t for t in pool):
                    e1_fail.append({"kind": k, "value": v, "figure": fid,
                                    "check_as": check_as,
                                    "why": "案例声明要保留的内容在图里找不到"})
        elif k == "measure":
            num = it.get("number")
            unit = it.get("unit") or ""
            # 数值与单位必须**在同一条文字里同时出现**，且数值不得被改写。
            # 数值用"去尾零的字符串 + 原字符串"两种写法都试，避免 37 / 37.0 之争。
            def _num_ok(t):
                if num is None:
                    return str(v) in t
                return (str(K.num(num)) in t or ("%g" % num) in t
                        or str(v) in t)
            ok = any(_num_ok(t) and unit in t for t in pool)
            if not ok:
                e1_fail.append({"kind": k, "value": v, "number": num, "unit": unit,
                                "figure": scope,
                                "why": "数值 %s 与单位 %s 没有在同一条文字里同时出现"
                                       % (num, unit)})
        elif k == "object_count":
            t = it.get("object_type")
            got = 0
            for e in irs.get(fid, {"elements": []})["elements"]:
                d = e.get("data") or {}
                if d.get("data-object-type") == t and d.get("data-node-id"):
                    got += 1
            got = len({(e.get("data") or {}).get("data-node-id")
                       for e in irs.get(fid, {"elements": []})["elements"]
                       if (e.get("data") or {}).get("data-object-type") == t})
            if got != v:
                e1_fail.append({"kind": k, "object_type": t, "figure": fid,
                                "expected": v, "found": got,
                                "why": "对象数量变了"})
        elif k == "orientation":
            vx, vy, vw, vh = irs.get(fid, {"viewbox": [0, 0, 1, 1]})["viewbox"]
            ar = vw / vh if vh else 1.0
            got = ("landscape" if ar > 1.08 else
                   "portrait" if ar < 0.92 else "square")
            if got != v:
                e1_fail.append({"kind": k, "figure": fid, "expected": v,
                                "found": got, "why": "画布方向被改了"})
    checks.record("invariants_preserved", not e1_fail,
                  {"n_invariants": len(inv), "failures": e1_fail},
                  "输入图里读出来的每一项保留项，在生成图里都要逐字/逐值对上")
    for d in e1_fail:
        issues.hard("invariant_violated",
                    "保留项被改动：%s（%s，依据字段 %s）"
                    % (d.get("why"), d.get("value", d.get("object_type")),
                       d.get("kind")),
                    d)

    # 换行会把一个标签拆成多个 <text>（"Sample" + "A"），逐个节点精确匹配
    # 会误报丢失。这里按**整张图的文字节点空白归一化后拼接**再找子串：
    # 仍要求原文字连续、逐字出现（不删不改），只是容忍被换行拆开。
    def _norm_ws(s):
        return " ".join(str(s or "").split())

    concat_by_fig = {fid: _norm_ws(" ".join(_norm_ws(t) for t in ts))
                     for fid, ts in all_text.items()}
    all_concat = _norm_ws(" ".join(concat_by_fig.values()))
    e2_fail = []
    for u in unchanged:
        fid = u.get("figure")
        target = _norm_ws(u.get("text"))
        source = concat_by_fig.get(fid)
        if source is None:
            source = all_concat
        if not target or target not in source:
            e2_fail.append({"figure": fid, "slot": u.get("slot"),
                            "text": u.get("text"), "where": u.get("where")})
    checks.record("existing_text_preserved", not e2_fail,
                  {"n_checked": len(unchanged), "missing": e2_fail,
                   "matching": "whitespace-normalized substring of figure text "
                               "nodes (tolerates wrapped labels)"},
                  "参考图里已有的每一段文字，生成图里都要原样在（不删不改；"
                  "容忍换行拆成多个 <text>）")
    for d in e2_fail:
        issues.hard("text_lost_or_altered",
                    "原有文字被丢失或改写：图 %s 的 %s 槽位「%s」"
                    "（原位置 %s）在生成图里找不到"
                    % (d["figure"], d["slot"], d["text"], d.get("where")), d)

    # ================= F. 可读性与质量 =================================
    f1_fail, f2_fail, f3 = [], [], []
    for fid, ir in sorted(irs.items()):
        vx, vy, vw, vh = ir["viewbox"]
        tol = TH["text_bbox_uncertainty"]
        # 图标（素材直通）内部的原始文字不属于本图排版文字，不参与可读性判据
        ts = [t for t in R.texts(ir) if not t.get("use_from")]
        for t in ts:
            b = t["bbox"]
            if (b[0] < vx - tol * vw or b[1] < vy - tol * vh
                    or b[0] + b[2] > vx + vw + tol * vw
                    or b[1] + b[3] > vy + vh + tol * vh):
                f1_fail.append({"figure": fid, "text": t.get("text"),
                                "bbox": b, "canvas": [vx, vy, vw, vh]})
            if (t.get("font_size") or 0) < TH["min_font_pt"]:
                f3.append({"figure": fid, "text": t.get("text"),
                           "font_size": t.get("font_size")})
        for i in range(len(ts)):
            for j in range(i + 1, len(ts)):
                _inter, ratio = R.bbox_overlap(ts[i]["bbox"], ts[j]["bbox"])
                if ratio > TH["overlap_max"]:
                    f2_fail.append({"figure": fid,
                                    "a": ts[i].get("text"), "b": ts[j].get("text"),
                                    "overlap_ratio": round(ratio, 4)})
    checks.record("text_inside_canvas", not f1_fail,
                  {"n_checked": sum(len([t for t in R.texts(ir)
                                         if not t.get("use_from")])
                                    for ir in irs.values()),
                   "outside": f1_fail,
                   "tolerance": TH["text_bbox_uncertainty"]},
                  "所有文字必须在画布内（文字包围盒为估算，容差 %.0f%%）"
                  % (TH["text_bbox_uncertainty"] * 100))
    for d in f1_fail:
        issues.soft("text_outside_canvas",
                    "图 %s 的文字「%s」超出画布：bbox=%s 画布=%s"
                    % (d["figure"], d["text"], d["bbox"], d["canvas"]), d)
    checks.record("no_label_overlap", not f2_fail,
                  {"pairs_over": len(f2_fail), "worst": f2_fail[:8],
                   "threshold": TH["overlap_max"]},
                  "文字包围盒两两重叠率不得超过 %.0f%%" % (TH["overlap_max"] * 100))
    for d in f2_fail:
        issues.soft("label_overlap",
                    "图 %s 的文字「%s」与「%s」重叠 %.1f%%"
                    % (d["figure"], d["a"], d["b"], d["overlap_ratio"] * 100), d)
    checks.record("min_font_size", not f3,
                  {"violations": f3, "threshold": TH["min_font_pt"],
                   "min_seen": min([t.get("font_size") or 99
                                    for ir in irs.values() for t in R.texts(ir)
                                    if not t.get("use_from")]
                                   or [None])},
                  "最小字号不得低于 %.1f" % TH["min_font_pt"])
    for d in f3:
        issues.soft("font_too_small",
                    "图 %s 的文字「%s」字号 %.2f < 下限 %.1f"
                    % (d["figure"], d["text"], d["font_size"],
                       TH["min_font_pt"]), d)

    # 真实像素：绘图区真有墨
    ink_report = {}
    for fid in fig_ids:
        p = png_paths.get(fid)
        if not p or not os.path.exists(p):
            continue
        cols, err = K.dominant_colors(p, max_colors=32, min_count=1)
        if err:
            ink_report[fid] = {"error": err}
            continue
        total = sum(n for _c, n, _s in cols) or 1
        # 非背景 = 与画布底色明显不同的像素
        non_bg = sum(n for c, n, _s in cols
                     if not K.color_close(c, style_bg, 12))
        ink_report[fid] = {"pixels_sampled": total, "non_background": non_bg,
                           "share": round(non_bg / total, 6)}
    if ink_report and not any("error" in v for v in ink_report.values()):
        low = {f: v for f, v in ink_report.items()
               if v.get("share", 0) < TH["ink_share_min"]}
        checks.record("ink_in_figures", not low,
                      {"per_figure": ink_report,
                       "threshold": TH["ink_share_min"]},
                      "每张图的真实像素里，非背景占比要达标（图不是空白的）")
        for f, v in low.items():
            issues.hard("figure_looks_blank",
                        "图 %s 的非背景像素占比 %.4f%% < %.2f%% —— 这张图看起来是空的"
                        % (f, v["share"] * 100, TH["ink_share_min"] * 100), v)
    else:
        # 拿不到像素 -> 覆盖损失，记软伤（partial），不记 pass。
        # "零命中不算成功"：要求没被真正执行时状态必须是未执行/不适用。
        why = ("没有可读的 PNG 预览（栅格化后端缺失或失败），"
               "无法在真实像素上核对")
        checks.skip("ink_in_figures", why, {"report": ink_report})
        issues.soft("ink_check_skipped",
                    "%s —— 「绘图区真有墨」这项**未执行**" % why,
                    {"report": ink_report})

    # 色觉障碍下可分辨
    cvd_fail = []
    if len(style_colors) >= 2:
        for i in range(len(style_colors)):
            for j in range(i + 1, len(style_colors)):
                a, b = style_colors[i], style_colors[j]
                ra, rb = K.hex_to_rgb(a), K.hex_to_rgb(b)
                de = {}
                for kind in ("protan", "deutan", "tritan"):
                    de[kind] = round(K.delta_e76(K.simulate_cvd(ra, kind),
                                                 K.simulate_cvd(rb, kind)), 2)
                dl = round(abs(K.lightness(ra) - K.lightness(rb)), 2)
                worst_de = min(de.values())
                if worst_de < TH["cvd_delta_e_min"] or dl < TH["cvd_delta_l_min"]:
                    cvd_fail.append({"a": a, "b": b, "delta_e": de,
                                     "min_delta_e": worst_de,
                                     "delta_L": dl})
        checks.record("colourblind_distinct", not cvd_fail,
                      {"pairs": len(style_colors) * (len(style_colors) - 1) // 2,
                       "failures": cvd_fail,
                       "thresholds": {"delta_e": TH["cvd_delta_e_min"],
                                      "delta_L": TH["cvd_delta_l_min"]}},
                      "类别色两两要在三型色觉障碍下都分得开")
        for d in cvd_fail:
            issues.soft("colourblind_indistinct",
                        "颜色 %s 与 %s 在色觉障碍模拟下差异不足："
                        "最小 ΔE76=%.2f（下限 %.1f）、灰度 ΔL*=%.2f（下限 %.1f）"
                        % (d["a"], d["b"], d["min_delta_e"],
                           TH["cvd_delta_e_min"], d["delta_L"],
                           TH["cvd_delta_l_min"]), d)
    else:
        checks.skip("colourblind_distinct", "少于两种类别色，无需比较",
                    {"n_colours": len(style_colors)})

    bad_text = []
    for fid, ir in irs.items():
        for t in R.texts(ir):
            if t.get("use_from"):
                continue  # 素材内部原始文字不参与页面文字卫生检查
            s = t.get("text") or ""
            if "\ufffd" in s or "••" in s or s.strip().lower() in ("none", "nan",
                                                                  "null"):
                bad_text.append({"figure": fid, "text": s})
    checks.record("text_sanity", not bad_text,
                  {"violations": bad_text,
                   "n_text": sum(len([t for t in R.texts(ir)
                                      if not t.get("use_from")])
                                 for ir in irs.values())},
                  "文字里不能有替换字符、连写标点或 None/nan 占位串")

    # ================= G. 诚实性 =======================================
    empty_measured = [r["check"] for r in checks.rows
                      if r.get("measured") in (None, {}, [])]
    checks.record("checks_have_measurements", not empty_measured,
                  {"n_checks": len(checks.rows), "without_measured": empty_measured},
                  "每条检查都必须带实测值（防恒 pass 的空断言）")

    # 报告里写的必须能从磁盘核对：抽查每张图的 sha256 是否真的等于文件
    sha_mismatch = []
    drawn_doc, _e = K.load_json(os.path.join(work, "drawn.json"), default={})
    for rec in (drawn_doc or {}).get("figures") or []:
        p = rec.get("svg_path")
        if p and os.path.exists(p):
            if K.sha256_file(p) != rec.get("svg_sha256"):
                sha_mismatch.append({"figure": rec.get("figure_id"),
                                     "recorded": rec.get("svg_sha256"),
                                     "actual": K.sha256_file(p)})
    checks.record("status_matches_artifacts", not sha_mismatch,
                  {"n_records": len((drawn_doc or {}).get("figures") or []),
                   "sha_mismatch": sha_mismatch},
                  "报告里记的产物哈希必须与磁盘上的文件一致")

    summary = checks.summary()
    return issues, checks, summary


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    if not os.path.isdir(args.out):
        K.fail_out("no_output_dir", {"reason": "输出目录不存在", "out": args.out})
    if not os.path.exists(os.path.join(args.work, "plan.json")):
        K.fail_out("missing_plan", {"reason": "work/plan.json 不存在",
                                    "hint": "先跑 series_prep.py 与 series_render.py",
                                    "work": args.work})

    issues, checks, summary = run_checks(args.work, args.out)
    status = issues.status()
    rep = {
        "status": status,
        "generated_by": "series_check.py",
        "thresholds": TH,
        "summary": summary,
        "checks": checks.as_list(),
        "issues": issues.as_list(),
        "failed_hard": summary["failed_hard"],
        "failed_soft": summary["failed_soft"],
    }
    vpath = os.path.join(args.out, "verification.json")
    dump_checks(rep, vpath)
    if args.json:
        dump_checks(rep, args.json)
    K.emit({
        "ok": status != "blocked",
        "status": status,
        "n_checks": summary["total"],
        "passed": summary["passed"],
        "failed": summary["failed"],
        "skipped": summary["skipped"],
        "failed_hard": summary["failed_hard"],
        "failed_soft": summary["failed_soft"],
        "verification": vpath,
        "issues": issues.as_list(),
    })
    return 0 if status != "blocked" else 2


if __name__ == "__main__":
    sys.exit(main())
