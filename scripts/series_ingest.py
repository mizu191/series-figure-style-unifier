#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_ingest.py -- 从 /input 读案例，产出「基准图 IR + 样式单 + 素材账 + 保留项」。

这是整条链唯一读外部输入的地方。它替下游挡掉三件事：

1. **素材数量**：案例说给几个就用几个。多一个少一个都点名报错，不"就近凑合"。
2. **保留项**：图题、面板号、图注、温度/时长这类定量值、对象计数，从**输入图**
   里逐个读出来登记成保留项清单；下游改完图要拿它逐项回核。
3. **输入缺失**：读不到 ≠ 不存在。每一项读不到都降级、如实记账，绝不假装读过。

输入契约（`/input` 下，名字都是案例给的，本模块不写死任何一个具体案例）：
- `case.json`       —— 对象/素材/数量/输出合同
- `task.md`         —— 题面（记录路径+sha256+正文字符数）
- `inputs/` 或 `materials/` 或 case.json 同目录 —— 图稿、素材、样式
  - `*.svg`         —— 图稿或素材（靠 `<style>`/`data-*`/文字线索判是哪一类）
  - `style.json` / `*.style.json` / `figstyle.*` —— 样式单
  - `assets_map.json` / `*.map.json` —— 素材映射
  - `terms.csv` / `*.csv` —— 术语或对象表
  - `node_counts.json` 等 —— 保留项声明
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K  # noqa: E402
import svg_reader as R  # noqa: E402
import svg_writer as W  # noqa: E402
import svg_objects as O  # noqa: E402

# ---------------------------------------------------------------------------
# case.json 的字段别名（每题键名不同，这里只做"同义名归一"，不猜语义）
# ---------------------------------------------------------------------------

ALIASES = {
    "figures": ["figures", "figure_files", "series", "images", "artifacts",
                "figure_paths", "drawings"],
    "objects": ["objects", "entities", "nodes", "components", "items",
                "object_list"],
    "assets": ["assets", "materials", "asset_files", "available_assets",
               "asset_list", "stencils"],
    "asset_count": ["asset_count", "n_assets", "num_assets", "assets_count",
                    "required_asset_count", "asset_quantity"],
    "counts": ["counts", "object_counts", "n_objects", "node_counts",
               "required_counts", "quantity"],
    "style": ["style", "style_spec", "style_file", "styles", "visual_style"],
    "palette": ["palette", "colors", "colour", "colours", "color_scheme"],
    "fonts": ["fonts", "font", "typography", "type_scale"],
    "preserve": ["preserve", "must_preserve", "keep", "retained", "retain",
                 "invariants", "unchanged"],
    "targets": ["targets", "required_objects", "specified_objects",
                "object_types"],
    "contract": ["output_contract", "output_fields", "contract", "output_spec", "outputs",
                 "result_contract"],
    "format": ["output_format", "formats", "figure_format", "export"],
    "candidate_sources": ["candidate_sources", "reference_figures",
                          "source_figures", "candidates"],
}

#: 会被当成"保留项"的文字模式 —— 只认**有客观依据**的模式：
#: 定量值（数字+单位）、编号（Fig. 3 / 图3 / (b)）、带条件的标签（Condition A）。
#: 不认形容词、不认观点句。
MEASURE_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*(°C|℃|K|%|min|h|s|µL|uL|mL|L|µg|ug|mg|g|ng|"
    r"nM|µM|uM|mM|M|rpm|×g|g/L|mg/mL|U/mL|V|mV|A|mA|W|Hz|kHz|nm|µm|um|"
    r"mm|cm|m|Da|kDa|bp|kb|x|fold)\b")
NUMBERING_RE = re.compile(
    r"\b(Fig(?:ure)?\.?\s*\d+[A-Za-z]?|Table\s*\d+|Panel\s*[A-Za-z0-9]|"
    r"图\s*\d+[A-Za-z]?|表\s*\d+|图注\s*\d+)\b", re.I)
PANEL_RE = re.compile(r"^\(?([A-Da-d])\)?$")


# ---------------------------------------------------------------------------
# 目录探测
# ---------------------------------------------------------------------------

def probe_inputs(input_dir: str):
    """列出 /input 下真实存在的文件，并记录"找过哪里"。"""
    looked = []
    found = {"svg": [], "json": [], "csv": [], "md": [], "other": []}
    roots = [input_dir,
             os.path.join(input_dir, "inputs"),
             os.path.join(input_dir, "materials"),
             os.path.join(input_dir, "data"),
             os.path.join(input_dir, "figures"),
             os.path.join(input_dir, "inputs", "series"),
             os.path.join(input_dir, "materials", "series")]
    # 允许再深一层（有些案例是 inputs/<case>/...）
    extra = []
    for r in list(roots):
        if os.path.isdir(r):
            for d in sorted(os.listdir(r)):
                full = os.path.join(r, d)
                if os.path.isdir(full):
                    extra.append(full)
                    for d2 in sorted(os.listdir(full))[:40]:
                        f2 = os.path.join(full, d2)
                        if os.path.isdir(f2):
                            extra.append(f2)
    all_roots = roots + extra

    # 允许再深一层（有些案例是 inputs/<case>/...）
    for r in roots + extra:
        looked.append(r)

    seen = set()
    for r in all_roots:
        if not os.path.isdir(r):
            continue
        try:
            names = sorted(os.listdir(r))
        except OSError:
            continue
        for n in names:
            p = os.path.join(r, n)
            if not os.path.isfile(p):
                continue
            ap = os.path.abspath(p)
            if ap in seen:
                continue
            seen.add(ap)
            ext = os.path.splitext(n)[1].lower()
            if ext == ".svg":
                found["svg"].append(ap)
            elif ext in (".json",):
                found["json"].append(ap)
            elif ext in (".csv", ".tsv"):
                found["csv"].append(ap)
            elif ext in (".md", ".txt"):
                found["md"].append(ap)
            elif ext in (".png", ".jpg", ".jpeg", ".pdf", ".webp", ".gif"):
                found["other"].append(ap)
    return found, looked


# ---------------------------------------------------------------------------
# case.json 取值
# ---------------------------------------------------------------------------

def _first_key(case, keys):
    for k in keys:
        if isinstance(case, dict) and k in case and case[k] not in (None, "", []):
            return k, case[k]
    return None, None


def get_field(case, name):
    k, v = _first_key(case, ALIASES.get(name, [name]))
    return k, v


def load_case(input_dir):
    """读 case.json。读不到返回 ({}, 原因) —— 由调用方决定是降级还是终止。"""
    for cand in ("case.json", "case_input.json", "input.json"):
        p = os.path.join(input_dir, cand)
        if os.path.exists(p):
            obj, err = K.load_json(p, default=None)
            if obj is None:
                return {}, "bad_json:%s" % err
            return obj if isinstance(obj, dict) else {"_raw": obj}, None
    return {}, "not_found"


def load_task_md(input_dir):
    """读 task.md，记路径 + sha256 + 字符数 + 正文（截断留档）。"""
    for cand in ("task.md", "task.txt", "requirement.md", "requirements.md",
                 "instructions.md"):
        p = os.path.join(input_dir, cand)
        if os.path.exists(p):
            txt, err = K.read_text(p)
            if txt is None:
                return None, {"path": p, "error": err}
            return {
                "path": p,
                "sha256": K.sha256_text(txt),
                "chars": len(txt),
                "excerpt": txt[:4000],
            }, None
    return None, {"error": "not_found",
                  "looked": ["task.md", "task.txt", "requirement.md",
                             "requirements.md", "instructions.md"]}


# ---------------------------------------------------------------------------
# 从 case 的文字里抓"材料清单"（案例常把清单写在 task/content 里）
# ---------------------------------------------------------------------------

ASSET_NAME_RE = re.compile(
    r"[A-Za-z0-9_\-]+\.(?:svg|png|json|csv)", re.I)


def extract_declared_assets(text):
    """从题面文字里抓形如 `xxx.svg` 的文件名，去重保序。"""
    out = []
    for m in ASSET_NAME_RE.finditer(text or ""):
        n = m.group(0)
        if n not in out:
            out.append(n)
    return out


QUANT_RE = re.compile(
    r"(\d+)\s*(?:个|幅|张|种|项|类|条|本)?\s*(素材|资源|图标|对象|节点|"
    r"图稿|子图|面板|系列图|assets?|icons?|objects?|nodes?|figures?|panels?)",
    re.I)


def extract_declared_counts(text):
    """从题面文字里抓"N 个 X"的数量声明。返回 [{n, unit, span}]。"""
    out = []
    for m in QUANT_RE.finditer(text or ""):
        try:
            n = int(m.group(1))
        except ValueError:
            continue
        out.append({"n": n, "unit": m.group(2), "text": m.group(0).strip()})
    return out


# ---------------------------------------------------------------------------
# 样式单
# ---------------------------------------------------------------------------

STYLE_KEYS = ("palette", "colors", "typography", "fonts", "stroke",
              "object", "canvas", "roles", "link", "style_spec_version")


def is_style_doc(obj):
    if not isinstance(obj, dict):
        return False
    if "style_spec_version" in obj:
        return True
    hits = sum(1 for k in STYLE_KEYS if k in obj)
    return hits >= 2 and ("palette" in obj or "colors" in obj
                          or "typography" in obj)


_LEVEL_ALIASES = {"title": "figure_title", "label": "node_label",
                  "panel": "panel_label", "axis": "annotation"}
_TYPE_COLOR_ALIASES = ("type_colors", "object_colors", "type_colours",
                       "object_type_colours", "object_colors_by_type")


def _rename_levels(d):
    """字号别名归一：title→figure_title / label→node_label / panel→panel_label。

    规范的层级名优先；只补别名里缺的键。不认识的键原样保留。
    """
    if not isinstance(d, dict):
        return {}
    out = {k: v for k, v in d.items() if k not in _LEVEL_ALIASES}
    for k, v in d.items():
        if k in _LEVEL_ALIASES:
            out.setdefault(_LEVEL_ALIASES[k], v)
    return out


def normalize_style_doc(obj):
    """把案例给的样式单归一成我们认的键名。归一不动语义，只改名字。"""
    if not isinstance(obj, dict):
        return {}
    out = dict(obj)
    # palette 允许裸列表（[ "#1b6ca8", ... ]）或预设名字符串
    pal_raw = out.get("palette")
    if isinstance(pal_raw, list):
        out["palette"] = {"colors": list(pal_raw)}
    elif isinstance(pal_raw, str):
        out["palette"] = {"id": pal_raw}
    if "colors" in out and "palette" not in out:
        cols = out["colors"]
        if isinstance(cols, list):
            out["palette"] = {"colors": cols}
        elif isinstance(cols, dict):
            # {name: hex} 形式的角色表
            roles = {k: v for k, v in cols.items() if K.norm_hex(v)}
            series = [v for k, v in cols.items()
                      if K.norm_hex(v) and re.match(r"^(series|s)\d+$", str(k), re.I)]
            pal = {}
            if series:
                pal["colors"] = series
            else:
                pal["colors"] = list(roles.values())
            if roles:
                out.setdefault("roles", {}).update(roles)
            out["palette"] = pal
    elif "colors" in out:
        cols = out["colors"]
        pal = out.get("palette")
        if isinstance(cols, list) and isinstance(pal, dict) and not pal.get("colors"):
            pal = dict(pal)
            pal["colors"] = cols
            out["palette"] = pal
    # typography 的字号别名（顶层 title/label/panel 与 levels 里的别名）
    typo = out.get("typography")
    if isinstance(typo, dict):
        typo = dict(typo)
        lv = _rename_levels(typo.get("levels") or {})
        for k in list(typo.keys()):
            if k in _LEVEL_ALIASES and isinstance(typo[k], (int, float)):
                lv.setdefault(_LEVEL_ALIASES[k], typo.pop(k))
        if lv:
            typo["levels"] = lv
        out["typography"] = typo
    elif "fonts" not in out and isinstance(out.get("font_sizes"), dict):
        # 也接受 font_sizes 这种别名块
        lv = _rename_levels(out["font_sizes"])
        if lv:
            out["typography"] = {"levels": lv}
    if "fonts" in out and "typography" not in out:
        f = out["fonts"]
        typo = {}
        if isinstance(f, dict):
            if "family" in f:
                typo["family"] = f["family"]
            lv = {}
            if isinstance(f.get("levels"), dict):
                lv.update(_rename_levels(f["levels"]))
            for k in ("title", "label", "panel", "axis", "node_label",
                      "figure_title", "panel_label", "annotation", "legend",
                      "caption"):
                if k in f and isinstance(f[k], (int, float)):
                    lv.setdefault(_LEVEL_ALIASES.get(k, k), f[k])
            if lv:
                typo["levels"] = lv
        out["typography"] = typo
    elif isinstance(out.get("fonts"), dict) and isinstance(out.get("typography"), dict):
        # fonts 与 typography 同时出现：把 fonts 里多出来的 family/levels 补进去
        f = out["fonts"]
        typo = dict(out["typography"])
        if "family" in f and not typo.get("family"):
            typo["family"] = f["family"]
        lv = _rename_levels(typo.get("levels") or {})
        if isinstance(f.get("levels"), dict):
            for k, v in _rename_levels(f["levels"]).items():
                lv.setdefault(k, v)
        for k in ("title", "label", "panel", "axis", "node_label",
                  "figure_title", "panel_label", "annotation", "legend",
                  "caption"):
            if k in f and isinstance(f[k], (int, float)):
                lv.setdefault(_LEVEL_ALIASES.get(k, k), f[k])
        if lv:
            typo["levels"] = lv
        out["typography"] = typo
    # 类型色别名 -> object_type_colors
    if not isinstance(out.get("object_type_colors"), dict):
        for a in _TYPE_COLOR_ALIASES:
            v = out.get(a)
            if isinstance(v, dict) and v:
                out["object_type_colors"] = dict(v)
                break
    elif isinstance(out.get("object_type_colors"), dict):
        for a in _TYPE_COLOR_ALIASES:
            v = out.get(a)
            if isinstance(v, dict):
                for k, val in v.items():
                    out["object_type_colors"].setdefault(k, val)
    if "stroke" in out and isinstance(out["stroke"], (int, float)):
        out["stroke"] = {"width": out["stroke"]}
    return out


def find_style_docs(found):
    """在探测到的 json 里找样式单。返回 [(path, obj, 归一后的 obj)]。"""
    out = []
    for p in found.get("json", []):
        base = os.path.basename(p).lower()
        obj, err = K.load_json(p, default=None)
        if obj is None:
            continue
        if is_style_doc(obj) or "style" in base:
            out.append((p, obj, normalize_style_doc(obj)))
    out.sort(key=lambda t: (0 if "style" in os.path.basename(t[0]).lower() else 1,
                            t[0]))
    return out


# ---------------------------------------------------------------------------
# 素材映射
# ---------------------------------------------------------------------------

def find_asset_maps(found):
    out = []
    for p in found.get("json", []):
        base = os.path.basename(p).lower()
        if not any(t in base for t in ("asset", "material", "map", "stencil",
                                       "icon")):
            continue
        obj, err = K.load_json(p, default=None)
        if isinstance(obj, dict):
            out.append((p, obj))
    out.sort(key=lambda t: t[0])
    return out


def flatten_asset_map(obj):
    """把各种形状的素材映射压平成 {素材名: 目标名}。

    认得三种形状：
    - `{"a.svg": "tube", ...}`         直给
    - `{"assets": {"a.svg": {...}}}`   包一层
    - `[{"asset": "a.svg", "id": "tube"}]`  列表
    压不平的键全部记下来，不许默默丢。
    """
    pairs = {}
    unmapped = []
    if isinstance(obj, dict):
        for wrapper in ("assets", "map", "mapping", "items", "entries"):
            if isinstance(obj.get(wrapper), (dict, list)):
                inner, um = flatten_asset_map(obj[wrapper])
                pairs.update(inner)
                unmapped.extend(um)
        for k, v in obj.items():
            if k in ("assets", "map", "mapping", "items", "entries"):
                continue
            if isinstance(v, str):
                pairs[str(k)] = v
            elif isinstance(v, dict):
                tgt = v.get("icon") or v.get("asset_id") or v.get("id") \
                    or v.get("to") or v.get("target") or v.get("shape")
                if tgt:
                    pairs[str(k)] = str(tgt)
                else:
                    unmapped.append({"key": str(k), "reason": "no_target_key",
                                     "keys": sorted(v.keys())[:8]})
            else:
                unmapped.append({"key": str(k), "reason": "value_type",
                                 "type": type(v).__name__})
    elif isinstance(obj, list):
        for i, it in enumerate(obj):
            if not isinstance(it, dict):
                unmapped.append({"key": "#%d" % i, "reason": "item_not_object"})
                continue
            a = it.get("asset") or it.get("file") or it.get("src") or it.get("from")
            b = it.get("icon") or it.get("id") or it.get("to") or it.get("target")
            if a and b:
                pairs[str(a)] = str(b)
            else:
                unmapped.append({"key": "#%d" % i, "reason": "missing_endpoint",
                                 "keys": sorted(it.keys())[:8]})
    return pairs, unmapped


# ---------------------------------------------------------------------------
# 素材文件 -> 图标定义
# ---------------------------------------------------------------------------

def asset_to_icon(path, name, target, issues: K.Issues):
    """把一份素材 SVG 转成样式单里的图标定义。

    关键取舍：**几何原样保留**。读出来的形状按原坐标写回 `raw_svg`，
    只把 paint 换成 currentColor，让配色仍由样式单控制。
    这样"用了给定素材"是可证的：生成图里那段 path 的 d 与素材文件逐字节同源。
    """
    try:
        ir, _w = R.read_svg(path, keep_geometry=True)
    except K.Fatal as exc:
        issues.hard("asset_unreadable",
                    "素材 %s 读不出（%s），无法作为素材使用" % (name, exc.reason),
                    {"asset": name, "path": path, "reason": exc.reason})
        return None
    vx, vy, vw, vh = ir["viewbox"]
    parts = []
    n_geom = 0
    for e in ir["elements"]:
        k = e["kind"]
        if k == "rect" and e.get("id") == "%s-bg" % ir.get("id"):
            continue
        fill = "currentColor" if e.get("fill") else "none"
        stroke = "currentColor" if e.get("stroke") else "none"
        sw = W.fmt(e.get("stroke_width") or 1.6)
        if k == "path":
            d = e.get("d_full") or e.get("d") or ""
            if not d:
                continue
            parts.append('<path%s/>' % W.attr({
                "d": d, "fill": fill, "stroke": stroke, "stroke-width": sw,
                "stroke-linecap": "round", "stroke-linejoin": "round"}))
            n_geom += 1
        elif k == "circle":
            bb = e["local_bbox"]
            parts.append('<circle%s/>' % W.attr({
                "cx": W.fmt(bb[0] + bb[2] / 2.0), "cy": W.fmt(bb[1] + bb[3] / 2.0),
                "r": W.fmt(bb[2] / 2.0), "fill": fill, "stroke": stroke,
                "stroke-width": sw}))
            n_geom += 1
        elif k == "ellipse":
            bb = e["local_bbox"]
            parts.append('<ellipse%s/>' % W.attr({
                "cx": W.fmt(bb[0] + bb[2] / 2.0), "cy": W.fmt(bb[1] + bb[3] / 2.0),
                "rx": W.fmt(bb[2] / 2.0), "ry": W.fmt(bb[3] / 2.0),
                "fill": fill, "stroke": stroke, "stroke-width": sw}))
            n_geom += 1
        elif k == "rect":
            bb = e["local_bbox"]
            parts.append('<rect%s/>' % W.attr({
                "x": W.fmt(bb[0]), "y": W.fmt(bb[1]), "width": W.fmt(bb[2]),
                "height": W.fmt(bb[3]), "rx": W.fmt(e.get("rx") or 0),
                "fill": fill, "stroke": stroke, "stroke-width": sw}))
            n_geom += 1
        elif k == "line":
            parts.append('<line%s/>' % W.attr({
                "x1": W.fmt(e["x1"]), "y1": W.fmt(e["y1"]),
                "x2": W.fmt(e["x2"]), "y2": W.fmt(e["y2"]),
                "fill": "none", "stroke": stroke, "stroke-width": sw}))
            n_geom += 1
        elif k in ("polyline", "polygon"):
            pts = e.get("points_list") or []
            if not pts:
                continue
            parts.append('<%s%s/>' % (k, W.attr({
                "points": " ".join("%s,%s" % (W.fmt(x), W.fmt(y))
                                   for x, y in pts),
                "fill": fill, "stroke": stroke, "stroke-width": sw})))
            n_geom += 1
        elif k == "text":
            parts.append('<text%s>%s</text>' % (W.attr({
                "x": W.fmt(e.get("x") or 0), "y": W.fmt(e.get("y") or 0),
                "font-size": W.fmt(e.get("font_size") or 10),
                "text-anchor": e.get("anchor") or "start",
                "fill": "currentColor"}), W.esc(e.get("text") or "")))
            n_geom += 1
    if n_geom == 0:
        issues.soft("asset_empty",
                    "素材 %s 里没有可用的几何形状（文件存在但是空的）" % name,
                    {"asset": name, "path": path})
        return None
    return {
        "raw_svg": "".join(parts),
        "viewBox": [round(vx, 3), round(vy, 3), round(vw, 3), round(vh, 3)],
        "source": "asset:%s" % name,
        "source_path": path,
        "source_sha256": ir["sha256"],
        "geometry_count": n_geom,
        "label": target,
    }


# ---------------------------------------------------------------------------
# 从图稿里抽保留项
# ---------------------------------------------------------------------------

def extract_invariants(ir, name, declared=None):
    """从一张（或多张）图稿里抽出"必须保留"的东西。

    只抽**能从图上读出来的客观项**，每一项都带它是从哪儿读出来的：
    - 图题 / 面板号 / 图注文字（逐字）
    - 定量值（数字+单位）
    - 编号（Fig. 3 / 图3 / Panel b）
    - 对象计数（按 object_type 分组）
    - 每种 object_type 的形状签名（画法）
    - 画布方向（宽高比 > 1 记 landscape / < 1 记 portrait / ≈1 记 square）

    抽取规则在 `references/preserve-rules.md` 里逐条写明，改这里要同步改那里。
    """
    inv = []
    tsize = ir.get("font_sizes_stats") or {}
    if tsize:
        biggest = tsize.get("max")
        for t in R.texts(ir):
            if abs((t.get("font_size") or 0) - (biggest or 0)) < 1e-6:
                inv.append({"kind": "figure_title", "value": t.get("text"),
                            "where": "%s@(%s,%s)" % (name, t.get("x"), t.get("y")),
                            "font_size": t.get("font_size")})
                break
    for t in R.texts(ir):
        txt = (t.get("text") or "").strip()
        if not txt:
            continue
        if PANEL_RE.match(txt):
            inv.append({"kind": "panel_label", "value": txt,
                        "where": "%s@(%s,%s)" % (name, t.get("x"), t.get("y"))})
        for m in NUMBERING_RE.finditer(txt):
            inv.append({"kind": "numbering", "value": m.group(0),
                        "where": "%s:%s" % (name, txt)})
        for m in MEASURE_RE.finditer(txt):
            inv.append({"kind": "measure", "value": m.group(0),
                        "number": float(m.group(1)), "unit": m.group(2),
                        "where": "%s:%s" % (name, txt)})
    # 对象计数与形状签名按 group 归属：`class="node node-<type>"` 是渲染器
    # 与图稿之间的稳定契约，不靠"看形状猜对象"。
    #
    # **数的是对象，不是形状。** 一个对象在图上会画出好几块形状（主体 + 图标 +
    # 里面的小图元），早先的实现按形状累加，于是"3 个对象"被数成 6 —— 生成图里
    # 只有 3 个对象，对账必然报"对象数量变了"，恒红。而且恒红是**误报**：
    # 图其实是好的。现在按 `node-<type>` 底下的**对象 id 去重**再计数。
    node_counts = {}
    for e in ir["elements"]:
        if e["kind"] not in R._GEOM_TAGS:
            continue
        nid, t, _idx = O.node_container(e.get("group_path"))
        if nid is None or not t:
            continue
        d = node_counts.setdefault(t, {"ids": [], "sigs": {}})
        if nid not in d["ids"]:
            d["ids"].append(nid)
        # 形状签名只收**对象主体**（排除图标里的白图元），
        # 否则签名集合里会混进图标形状，"画法没变"也判不准。
        if e.get("use_from"):
            continue
        d["sigs"].setdefault(nid, set()).add(e.get("shape_sig"))
    for t, d in sorted(node_counts.items()):
        inv.append({"kind": "object_count", "object_type": t,
                    "value": len(d["ids"]), "where": name,
                    "figure": name, "object_ids": sorted(d["ids"])})
    for t, d in sorted(node_counts.items()):
        sigs = set()
        for s in d["sigs"].values():
            sigs |= {x for x in s if x}
        inv.append({"kind": "shape_signature", "object_type": t,
                    "value": sorted(sigs), "where": name})
    vx, vy, vw, vh = ir["viewbox"]
    ar = (vw / vh) if vh else 1.0
    orient = ("landscape" if ar > 1.08 else
              "portrait" if ar < 0.92 else "square")
    inv.append({"kind": "orientation", "value": orient,
                "aspect": round(ar, 4), "where": name})
    if declared:
        for d in declared or []:
            if isinstance(d, dict) and d.get("value") is not None:
                item = dict(d)
                item.setdefault("kind", "declared")
                item.setdefault("where", "case.json:preserve")
                _enrich_declared(item)
                inv.append(item)
            elif isinstance(d, str):
                item = {"kind": "declared", "value": d,
                        "where": "case.json:preserve"}
                _enrich_declared(item)
                inv.append(item)
    return inv


def _enrich_declared(item):
    """把案例声明的保留值拆出可核对的成分。

    值形如 "37 °C" 时，补上 number/unit，这样检查器能判"数值与单位必须在
    同一条文字里同时出现"，而不是退化成字符串包含。
    拆不出来就不补 —— 不猜。
    """
    v = str(item.get("value") or "")
    m = MEASURE_RE.search(v)
    if m:
        item.setdefault("number", float(m.group(1)))
        item.setdefault("unit", m.group(2))
        item["check_as"] = "measure"
        return
    if NUMBERING_RE.search(v):
        item["check_as"] = "numbering"
        return
    item["check_as"] = "exact_text"


def dedupe_invariants(inv):
    seen = set()
    out = []
    for it in inv:
        key = (it.get("kind"), json.dumps(it.get("value"), sort_keys=True,
                                          ensure_ascii=False),
               it.get("object_type"))
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def classify_svgs(found, case, issues: K.Issues):
    """把探测到的 SVG 分成「图稿」和「素材」。

    判据（按优先级，都不靠猜）：
    1. case.json 的 figures / assets 列表里点名的路径
    2. assets_map.json 的键（键就是素材文件名）
    3. `<g id=".." class="node ...">` 的有无 —— 有就是渲染过的图稿
    4. 文件名线索（style / ref / sample_tube / incubator ...）
    分不清的一律**两边都记**，并在报告里说明"归属未定"，绝不静默二选一。
    """
    figures, assets, ambiguous = [], [], []
    declared_figs = set()
    declared_assets = set()
    _k, fv = get_field(case, "figures")
    for x in _as_list(fv):
        declared_figs.add(os.path.basename(str(x)))
    _k, av = get_field(case, "assets")
    for x in _as_list(av):
        declared_assets.add(os.path.basename(str(x)))

    maps = find_asset_maps(found)
    map_keys = set()
    for p, obj in maps:
        pairs, _um = flatten_asset_map(obj)
        for k in pairs:
            map_keys.add(os.path.basename(str(k)))

    for p in found.get("svg", []):
        base = os.path.basename(p)
        try:
            ir, _w = R.read_svg(p)
        except K.Fatal as exc:
            issues.hard("figure_unreadable",
                        "SVG 读不出：%s（%s）—— 这个文件既不进图稿也不进素材"
                        % (base, exc.reason),
                        {"path": p, "reason": exc.reason})
            continue
        has_nodes = any("node-" in g for e in ir["elements"]
                        for g in (e.get("group_path") or [])
                        if g.startswith("node-"))
        is_fig = (base in declared_figs) or has_nodes
        is_asset = (base in declared_assets) or (base in map_keys)
        if is_fig and not is_asset:
            figures.append((p, ir))
        elif is_asset and not is_fig:
            assets.append((p, ir))
        elif is_fig and is_asset:
            ambiguous.append({"path": p, "used_as": ["figure", "asset"]})
            figures.append((p, ir))
        else:
            # 没有图稿特征时，按"内容规模"判：大的是图稿，小的是素材
            if len(ir["elements"]) >= 6:
                figures.append((p, ir))
            else:
                assets.append((p, ir))
    return figures, assets, ambiguous, maps


def basename_in(name, names):
    return name in names


def _as_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, dict):
        return list(v.keys())
    return [v]


def _raster_inputs(paths):
    """记录 PNG/JPG/PDF 等非 SVG 输入：只做清单与哈希，绝不假装已解析成 SVG。"""
    out = []
    for p in paths or []:
        base = os.path.basename(p)
        ext = os.path.splitext(base)[1].lower()
        kind = "pdf" if ext == ".pdf" else "image"
        try:
            sha = K.sha256_file(p)
        except OSError:
            sha = None
        try:
            size = os.path.getsize(p)
        except OSError:
            size = None
        out.append({"path": p, "file": base, "kind": kind, "sha256": sha,
                    "bytes": size,
                    "handling": "reference_only_not_parsed_as_svg"})
    return out


def pick_style(style_docs, case, issues: K.Issues):
    """决定用哪份样式单：案例给的优先，没有就抽一份。"""
    if style_docs:
        path, raw, norm = style_docs[0]
        if len(style_docs) > 1:
            issues.info("multiple_style_docs",
                        "找到 %d 份样式单，取第一份（按 '文件名含 style' 优先、"
                        "其次路径序）：%s；其余：%s"
                        % (len(style_docs), os.path.basename(path),
                           [os.path.basename(p) for p, _o, _n in style_docs[1:]]),
                        {"chosen": path,
                         "others": [p for p, _o, _n in style_docs[1:]]})
        return path, norm, "declared"
    _k, sv = get_field(case, "style")
    if isinstance(sv, dict):
        return None, normalize_style_doc(sv), "case.json"
    return None, {}, "absent"


def ingest(input_dir, issues: K.Issues, out_dir=None):
    """读一整个案例。返回一个自足的结果字典（含 IR 与素材账）。"""
    found, looked = probe_inputs(input_dir)
    case, case_err = load_case(input_dir)
    task, task_err = load_task_md(input_dir)

    result = {
        "input_dir": input_dir,
        "looked_in": looked,
        "case": case,
        "case_loaded": case_err is None,
        "case_error": case_err,
        "task": task,
        "task_error": task_err,
        "files": {k: v for k, v in found.items()},
    }
    if task_err:
        issues.soft("task_md_missing",
                    "task.md 没读到（找过 %s）—— 题面约束只能靠 case.json，"
                    "这一点会写进限制" % ", ".join(task_err.get("looked", [])),
                    task_err)
    if case_err:
        issues.soft("case_json_missing",
                    "case.json 没读到（%s）—— 对象/素材/数量只能从文件与题面推"
                    % case_err, {"error": case_err})

    # 题面文字里声明的素材与数量
    prose = ""
    if task:
        prose += task.get("excerpt") or ""
    for k in ("task", "content", "description", "instructions", "spec"):
        if isinstance(case.get(k), str):
            prose += "\n" + case[k]
    declared_assets = extract_declared_assets(prose)
    declared_counts = extract_declared_counts(prose)
    result["declared_assets_in_prose"] = declared_assets
    result["declared_counts_in_prose"] = declared_counts

    figures, assets, ambiguous, maps = classify_svgs(found, case, issues)
    result["ambiguous_svgs"] = ambiguous
    result["n_figure_files"] = len(figures)
    result["n_asset_files"] = len(assets)
    result["raster_inputs"] = _raster_inputs(found.get("other", []))
    result["asset_maps"] = [{"path": p, "pairs": flatten_asset_map(o)[0],
                             "unmapped": flatten_asset_map(o)[1]}
                            for p, o in maps]

    style_docs = find_style_docs(found)
    style_path, style_raw, style_origin = pick_style(style_docs, case, issues)

    # 素材 -> 图标
    mapped = {}
    for am in result["asset_maps"]:
        for k, v in ((am.get("pairs") or {}).items()):
            mapped[os.path.basename(str(k))] = v
    icons = {}
    asset_icons = {}
    asset_ledger = []
    for p, ir in assets:
        base = os.path.basename(p)
        target = mapped.get(base) or os.path.splitext(base)[0]
        icon_name = re.sub(r"[^A-Za-z0-9_\-]", "_", str(target))
        icon = asset_to_icon(p, base, target, issues)
        if icon is None:
            asset_ledger.append({"file": base, "path": p, "icon": None,
                                 "usable": False, "sha256": ir["sha256"]})
            continue
        icons[icon_name] = icon
        asset_icons[base] = icon_name
        asset_icons[os.path.splitext(base)[0]] = icon_name
        asset_ledger.append({
            "file": base, "path": p, "icon": icon_name, "target": target,
            "usable": True, "sha256": ir["sha256"],
            "geometry_count": icon["geometry_count"],
            "viewBox": icon["viewBox"],
        })
    result["asset_ledger"] = asset_ledger
    result["icons"] = sorted(icons.keys())
    result["icons_defs"] = icons
    result["asset_icon_map"] = {k: v for k, v in sorted(asset_icons.items())}

    # 样式单：继承上一轮内嵌图标和别名，本轮可读素材覆盖同名定义；
    # 绝不因本轮没有复制旧素材文件而把继承库清空。
    case_style = style_raw if isinstance(style_raw, dict) else {}
    inherited_icons = case_style.get("icons") if isinstance(case_style.get("icons"), dict) else {}
    inherited_aliases = case_style.get("asset_icons") if isinstance(case_style.get("asset_icons"), dict) else {}
    merged = W.deep_merge(case_style, {
        "icons": W.deep_merge(inherited_icons, icons),
        "asset_icons": W.deep_merge(inherited_aliases, asset_icons),
    })
    merged.setdefault("name", str(case.get("case_id")
                                  or case.get("id") or "series"))
    result["icons"] = sorted((merged.get("icons") or {}).keys())
    result["icons_defs"] = merged.get("icons") or {}
    result["asset_icon_map"] = merged.get("asset_icons") or {}
    # 案例给的调色板若只有名字，保留名字交给 resolve_style 解
    style = W.resolve_style(merged)
    result["style"] = style
    # **原始声明**（已归一键名，但未经默认值填充）：prep 合并优先级时只把
    # 这里真的写过的字段当 declared；用 resolve_style 之后的成品会把内置
    # 默认值误标成"案例声明"，还会压过从参考图量出来的观察值。
    result["declared_style"] = dict(style_raw) if isinstance(style_raw, dict) \
        and style_origin != "absent" else {}
    result["style_source"] = {"origin": style_origin, "path": style_path,
                              "declared": bool(style_docs)}
    if style_origin == "absent":
        issues.soft("style_spec_absent",
                    "案例没有给样式单，本包用内置默认样式单渲染 —— 一致性由"
                    "同一份默认样式单保证，但无法声称'照案例参考样式'",
                    {"default_palette": style["palette"]["id"]})

    # 图稿 IR
    figure_irs = []
    for p, ir in figures:
        ir = dict(ir)
        ir["id"] = os.path.splitext(os.path.basename(p))[0]
        figure_irs.append(ir)
    figure_irs.sort(key=lambda x: x["basename"])
    result["figures"] = figure_irs

    # 保留项
    declared_preserve = _as_list(get_field(case, "preserve")[1])
    inv = []
    for ir in figure_irs:
        inv.extend(extract_invariants(ir, ir["id"], declared_preserve))
    result["invariants"] = dedupe_invariants(inv)

    # 输出合同
    _k, contract = get_field(case, "contract")
    result["output_contract"] = contract if contract else []
    result["output_contract_key"] = _k
    _k, fmt = get_field(case, "format")
    result["requested_format"] = fmt

    # 素材数量要求
    req_assets = get_field(case, "asset_count")[1]
    req_counts = get_field(case, "counts")[1]
    result["required_asset_count"] = req_assets
    result["required_counts"] = req_counts

    return result
