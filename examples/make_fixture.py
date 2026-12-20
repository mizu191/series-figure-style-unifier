#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_fixture.py -- 现场合成一个「系列图」测试案例（**不往包里放任何图片**）。

用法：
    python examples/make_fixture.py --out <临时目录> [--case 01-01|01-02|01-03|01-04|broken-*]

它按本题四个公开案例的形状各造一份输入：
- 01-01：2 张系列图 + style.json
- 01-02：3 张系列图 + style.json
- 01-03：2 张系列图 + style.json + assets_map.json + 3 个素材 SVG
- 01-04：2 张系列图 + style.json + terms.csv
另外造 4 个**坏输入**（缺文件 / 坏 JSON / 空 SVG / 素材缺失），用来验证降级路径。

为什么要合成而不是直接收案例文件：本题题面写明，提交包里只要出现
pdf/docx/pptx/png 等非文本文件，整份提交按不合法处理、得 0 分。所以
测试图必须由脚本现场生成 —— 本脚本只写 .svg / .json / .csv 文本。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)
import series_kit as K  # noqa: E402


# ---------------------------------------------------------------------------
# 造图：直接用本包的渲染器画，保证 `class="node node-<type>"` 契约成立
# ---------------------------------------------------------------------------

def make_series_figure(struct, style, fig):
    """画一张"参考系列图"。这是渲染**上游**的样本，所以自带 `node-<type>` 分组。"""
    W, H = 760.0, 420.0
    cols = len(struct["objects"])
    bw, bh = 132.0, 84.0
    gap = 44.0
    ml = 34.0
    top = 52.0
    parts = []
    parts.append('<rect id="%s-bg" class="canvas-bg" x="0" y="0" width="%s" '
                 'height="%s" fill="#ffffff"/>' % (fig, W, H))
    parts.append('<g id="%s-head" class="head">' % fig)
    parts.append('<text class="panel-label" x="%s" y="34" font-family="%s" '
                 'font-size="13" font-weight="bold" fill="#1c1c1c">%s</text>'
                 % (ml, style["typography"]["family"], struct["panel"]))
    parts.append('<text class="figure-title" x="%s" y="34" text-anchor="middle" '
                 'font-family="%s" font-size="15" font-weight="bold" '
                 'fill="#1c1c1c">%s</text>'
                 % (W / 2.0, style["typography"]["family"], struct["title"]))
    parts.append("</g>")
    parts.append('<g id="%s-nodes" class="nodes">' % fig)
    for i, o in enumerate(struct["objects"]):
        x = ml + i * (bw + gap)
        y = top
        col = style["palette"]["colors"][i % len(style["palette"]["colors"])]
        parts.append('<g id="n%s" class="node node-%s" data-node-id="%s" '
                     'data-object-type="%s" data-asset-id="%s" data-label="%s">'
                     % (o["node_id"], o["object_type"], o["node_id"],
                        o["object_type"], o.get("asset") or "", o["label"]))
        parts.append('<rect x="%s" y="%s" width="%s" height="%s" rx="12" '
                     'fill="%s" stroke="#1c1c1c" stroke-width="1.4"/>'
                     % (x, y, bw, bh, col))
        text_y = y + bh - 14
        parts.append('<text class="node-label" x="%s" y="%s" text-anchor="middle" '
                     'font-family="%s" font-size="11" fill="#1c1c1c">%s</text>'
                     % (x + bw / 2.0, text_y, style["typography"]["family"],
                        o["label"]))
        parts.append("</g>")
    parts.append("</g>")
    parts.append('<g id="%s-foot" class="foot">' % fig)
    if struct.get("legend"):
        lx = ml
        for i, lg in enumerate(struct["legend"]):
            col = style["palette"]["colors"][i % len(style["palette"]["colors"])]
            parts.append('<rect class="legend-swatch" x="%s" y="%s" width="9" '
                         'height="9" rx="2" fill="%s" stroke="#9a9a9a" '
                         'stroke-width="0.9"/>' % (lx, H - 46, col))
            parts.append('<text class="legend-text" x="%s" y="%s" '
                         'font-family="%s" font-size="9.5" fill="#5a5a5a">%s</text>'
                         % (lx + 14, H - 38, style["typography"]["family"], lg))
            lx += 14 + K.text_advance(lg, 9.5) + 22
    parts.append('<text class="figure-caption" x="%s" y="%s" text-anchor="middle" '
                 'font-family="%s" font-size="9" fill="#5a5a5a">%s</text>'
                 % (W / 2.0, H - 12, style["typography"]["family"],
                    struct["caption"]))
    parts.append("</g>")
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" '
           'viewBox="0 0 %s %s">%s</svg>\n'
           % (W, H, W, H, "".join(parts)))
    return svg


def make_asset_svg(name, kind):
    """造一份素材 SVG（单色线稿，24x24 视图）。"""
    if kind == "tube":
        body = ('<path d="M10 3 L10 15 Q10 21 12 21 Q14 21 14 15 L14 3" '
                'fill="none" stroke="#333333" stroke-width="1.7"/>'
                '<rect x="9" y="2" width="6" height="2" rx="1" fill="#333333"/>')
    elif kind == "incubator":
        body = ('<rect x="3" y="5" width="18" height="15" rx="2" fill="none" '
                'stroke="#333333" stroke-width="1.7"/>'
                '<circle cx="17" cy="12" r="2.4" fill="none" stroke="#333333" '
                'stroke-width="1.4"/>'
                '<path d="M6 9 L13 9" stroke="#333333" stroke-width="1.4"/>')
    elif kind == "plate_reader":
        body = ('<path d="M3 16 L21 16 L19 9 L5 9 Z" fill="none" '
                'stroke="#333333" stroke-width="1.7"/>'
                '<rect x="8" y="4" width="8" height="4" rx="1" fill="none" '
                'stroke="#333333" stroke-width="1.4"/>')
    else:
        body = ('<circle cx="12" cy="12" r="7" fill="none" stroke="#333333" '
                'stroke-width="1.7"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
            'viewBox="0 0 24 24">%s</svg>\n' % body)


KINDS = {"sample_tube.svg": ("sample_tube", "tube"),
         "incubator.svg": ("incubator", "incubator"),
         "plate_reader.svg": ("plate_reader", "plate_reader")}

# ---------------------------------------------------------------------------
# 四个案例
# ---------------------------------------------------------------------------

CASE_01_01 = {
    "case_id": "01-01",
    "figures": ["series_a.svg", "series_b.svg"],
    "assets": [],
    "style": None,
    "structs": {
        "series_a": {
            "panel": "A", "title": "Sample handling workflow",
            "caption": "Fig. A. Workflow at 37 \u00b0C for 30 min, n = 3.",
            "legend": ["sample", "device"],
            "objects": [
                {"node_id": "o1", "object_type": "sample", "label": "Sample A"},
                {"node_id": "o2", "object_type": "device", "label": "Incubator"},
                {"node_id": "o3", "object_type": "device", "label": "Plate reader"},
            ],
        },
        "series_b": {
            "panel": "B", "title": "Readout at 24 h",
            "caption": "Fig. B. Readout at 24 h, n = 3.",
            "legend": ["sample", "device"],
            "objects": [
                {"node_id": "o1", "object_type": "sample", "label": "Sample A"},
                {"node_id": "o2", "object_type": "device", "label": "Plate reader"},
            ],
        },
    },
}

CASE_01_02 = {
    "case_id": "01-02",
    "figures": ["series_a.svg", "series_b.svg", "series_c.svg"],
    "assets": [],
    "style": None,
    "structs": {
        "series_a": CASE_01_01["structs"]["series_a"],
        "series_b": CASE_01_01["structs"]["series_b"],
        "series_c": {
            "panel": "C", "title": "Repeat at 4 \u00b0C",
            "caption": "Fig. C. Repeat at 4 \u00b0C, n = 3.",
            "legend": ["sample", "device"],
            "objects": [
                {"node_id": "o1", "object_type": "sample", "label": "Sample B"},
                {"node_id": "o2", "object_type": "device", "label": "Incubator"},
                {"node_id": "o3", "object_type": "device", "label": "Plate reader"},
                {"node_id": "o4", "object_type": "sample", "label": "Control"},
            ],
        },
    },
}

CASE_01_03 = {
    "case_id": "01-03",
    "figures": ["series_a.svg", "series_b.svg"],
    "assets": ["sample_tube.svg", "incubator.svg", "plate_reader.svg"],
    "asset_map": {"sample_tube.svg": "sample_tube",
                  "incubator.svg": "incubator",
                  "plate_reader.svg": "plate_reader"},
    "style": None,
    "structs": {
        "series_a": {
            "panel": "A", "title": "Equipment layout",
            "caption": "Fig. A. Equipment at 25 \u00b0C, n = 3.",
            "legend": ["sample", "device"],
            "objects": [
                {"node_id": "o1", "object_type": "sample", "label": "Sample A",
                 "asset": "sample_tube"},
                {"node_id": "o2", "object_type": "device", "label": "Incubator",
                 "asset": "incubator"},
                {"node_id": "o3", "object_type": "device", "label": "Plate reader",
                 "asset": "plate_reader"},
            ],
        },
        "series_b": {
            "panel": "B", "title": "Layout at 24 h",
            "caption": "Fig. B. Layout at 24 h, n = 3.",
            "legend": ["sample", "device"],
            "objects": [
                {"node_id": "o1", "object_type": "sample", "label": "Sample A",
                 "asset": "sample_tube"},
                {"node_id": "o2", "object_type": "device", "label": "Incubator",
                 "asset": "incubator"},
            ],
        },
    },
}

CASE_01_04 = {
    "case_id": "01-04",
    "figures": ["series_a.svg", "series_b.svg"],
    "assets": [],
    "style": None,
    "terms": [["term_en", "term_zh", "object_type"],
              ["Sample", "样品", "sample"],
              ["Incubator", "培养箱", "device"],
              ["Plate reader", "酶标仪", "device"]],
    "structs": {
        "series_a": CASE_01_01["structs"]["series_a"],
        "series_b": {
            "panel": "B", "title": "Readout at 24 h",
            "caption": "Fig. B. Readout at 24 h, n = 3.",
            "legend": ["sample", "device"],
            "objects": [
                {"node_id": "o1", "object_type": "sample", "label": "Sample"},
                {"node_id": "o2", "object_type": "device", "label": "Incubator"},
            ],
        },
    },
}

CASES = {"01-01": CASE_01_01, "01-02": CASE_01_02, "01-03": CASE_01_03,
         "01-04": CASE_01_04}


def _preserve_from_structs(spec):
    """保留项清单**从用例自己的图稿里读出来**，而不是我拍脑袋写一条常量。

    这样"保留项核对"才有意义：清单里写的是图稿里真有的东西（温度、时长、
    带单位的量、编号），改了图就会被抓到。案例真实给的就是这种输入。
    """
    import re
    def _dump(tok):
        return tok
    pat = re.compile(
        r"\d+(?:\.\d+)?\s*(?:°C|℃|min|h|s|%|µM|uM|mM|nM|rpm|°?C)")
    out = []
    seen = set()
    for fid in spec["figures"]:
        key = os.path.splitext(fid)[0]
        st = spec["structs"][key]
        for tok in pat.findall(st.get("caption") or ""):
            t = tok.strip()
            if t in seen:
                continue
            seen.add(t)
            out.append({"kind": "measure", "value": t,
                        "note": "图稿原文里的定量值，必须原样保留",
                        "where": "case.json:preserve"})
    return out


def default_style_doc(case_id):
    return {
        "style_spec_version": "1.0",
        "name": "series-%s" % case_id,
        "palette": {"id": "case_palette",
                    "colors": ["#1b6ca8", "#2a9d8f", "#d1495b", "#e5a100"],
                    "background": "#ffffff"},
        "typography": {"family": "DejaVu Sans",
                       "levels": {"figure_title": 15, "panel_label": 13,
                                  "node_label": 11, "caption": 9}},
        "stroke": {"width": 1.4, "thin": 0.9},
        "object": {"box_width": 132, "box_height": 84, "radius": 12,
                   "gap_x": 44, "gap_y": 70, "margin": 34},
        "canvas": {"width": 760, "height": 420, "padding": 34,
                   "background": "#ffffff"},
    }


def build_case(out, case_id, style_doc=None):
    """把一份案例输入铺到 out/。返回写出的文件清单。"""
    spec = CASES[case_id]
    series_dir = os.path.join(out, "input", "inputs", "series")
    K.ensure_dir(series_dir)
    written = []
    st = dict(style_doc or default_style_doc(case_id))
    # 造图用案例样式单里的调色板
    drawn_style = {"palette": {"colors": st["palette"]["colors"]},
                   "typography": st["typography"]}
    names = []
    for fname in spec["figures"]:
        fid = os.path.splitext(fname)[0]
        svg = make_series_figure(spec["structs"][fid], drawn_style, fid)
        p = os.path.join(series_dir, fname)
        K.dump_text(p, svg)
        written.append(p)
        names.append(fname)
    sp = os.path.join(series_dir, "style.json")
    K.dump_json(sp, st)
    written.append(sp)

    if spec.get("asset_map"):
        am = os.path.join(series_dir, "assets_map.json")
        K.dump_json(am, spec["asset_map"])
        written.append(am)
        for f in spec["assets"]:
            base, kind = KINDS[f]
            ap = os.path.join(series_dir, f)
            K.dump_text(ap, make_asset_svg(base, kind))
            written.append(ap)

    if spec.get("terms"):
        import csv
        tp = os.path.join(series_dir, "terms.csv")
        buf = []
        for row in spec["terms"]:
            buf.append(",".join('"%s"' % str(c) for c in row))
        K.dump_text(tp, "\n".join(buf))
        written.append(tp)

    # case.json
    case = {
        "case_id": case_id,
        "figures": names,
        "style": "inputs/series/style.json",
        "objects": sorted({o["node_id"] for fid in spec["figures"]
                           for o in spec["structs"][os.path.splitext(fid)[0]]["objects"]}),
    }
    if spec.get("assets"):
        case["assets"] = spec["assets"]
        case["asset_count"] = len(spec["assets"])
    case["preserve"] = _preserve_from_structs(spec)
    case["output_contract"] = ["figures", "style_spec", "asset_map",
                               "verification", "summary"]
    cp = os.path.join(out, "input", "case.json")
    K.dump_json(cp, case)
    written.append(cp)
    # task.md
    tp = os.path.join(out, "input", "task.md")
    K.dump_text(tp, "# %s\n\n\u7cfb\u5217\u56fe\u7684\u7d20\u6750\u4e0e\u98ce\u683c"
                     "\u7edf\u4e00\u3002\u4fdd\u7559\u539f\u6709\u79d1\u5b66\u5185"
                     "\u5bb9\uff0837 \u00b0C\u3001n = 3\uff09\u3002\n"
                     % case_id)
    written.append(tp)
    return written


# ---------------------------------------------------------------------------
# 坏输入
# ---------------------------------------------------------------------------

def build_broken(out, kind):
    """造 4 类坏输入，每类都能触发一条明确的降级路径。"""
    d = os.path.join(out, "input")
    K.ensure_dir(d)
    if kind == "no-figures":
        K.dump_json(os.path.join(d, "case.json"), {"case_id": "broken-01"})
        K.dump_text(os.path.join(d, "task.md"), "# broken\n")
        return ["input/case.json", "input/task.md"]
    if kind == "bad-style-json":
        files = build_case(out, "01-01")
        sp = os.path.join(out, "input", "inputs", "series", "style.json")
        K.dump_text(sp, "{ this is not json ,,, ")
        return files
    if kind == "empty-svg":
        files = build_case(out, "01-01")
        ep = os.path.join(out, "input", "inputs", "series", "series_b.svg")
        K.dump_text(ep, '<?xml version="1.0"?><svg xmlns='
                        '"http://www.w3.org/2000/svg" width="100" height="100" '
                        'viewBox="0 0 100 100"></svg>\n')
        return files
    if kind == "missing-asset":
        files = build_case(out, "01-03")
        ap = os.path.join(out, "input", "inputs", "series", "incubator.svg")
        if os.path.exists(ap):
            os.remove(ap)
        return files
    if kind == "corrupt-svg":
        files = build_case(out, "01-01")
        cp = os.path.join(out, "input", "inputs", "series", "series_a.svg")
        K.dump_text(cp, "<svg><unclosed>")
        return files
    raise SystemExit("unknown broken kind: %s" % kind)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--case", default="01-03")
    ap.add_argument("--style", default=None,
                    help="额外叠加到案例样式单上的 JSON 字符串或文件路径")
    args = ap.parse_args()

    if args.case in CASES:
        style_doc = default_style_doc(args.case)
        if args.style:
            over = (K.load_json(args.style, default={})[0]
                    if os.path.exists(args.style) else json.loads(args.style))
            style_doc = _deep(style_doc, over)
        files = build_case(args.out, args.case, style_doc)
        print(json.dumps({"ok": True, "case": args.case, "files": files},
                         ensure_ascii=False, indent=2))
    elif args.case.startswith("broken-") or args.case in (
            "no-figures", "bad-style-json", "empty-svg", "missing-asset",
            "corrupt-svg"):
        kind = args.case.replace("broken-", "")
        files = build_broken(args.out, kind)
        print(json.dumps({"ok": True, "case": kind, "files": files},
                         ensure_ascii=False, indent=2))
    else:
        raise SystemExit("unknown case: %s" % args.case)
    return 0


def _deep(a, b):
    out = dict(a)
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep(out[k], v)
        else:
            out[k] = v
    return out


if __name__ == "__main__":
    sys.exit(main())
