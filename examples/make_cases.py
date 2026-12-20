#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_cases.py -- 按**真实案例清单**现场合成四个案例形状的输入。

真实清单（`resources/cases/01-xx/input_manifest.json`）里每个案例的文件是固定的：

    01-01  inputs/series/series_a.svg  series_b.svg  style.json
    01-02  inputs/series/series_a.svg  series_b.svg  series_c.svg  style.json
    01-03  inputs/series/series_a.svg  series_b.svg  style.json
           assets_map.json  sample_tube.svg  incubator.svg  plate_reader.svg
    01-04  inputs/series/series_a.svg  series_b.svg  style.json  terms.csv

本脚本按这个结构铺文件，并**刻意用四种"真实工具导出"的写法**来画同一批对象，
因为"读取器能读自己造的 SVG"没有任何意义：

    mpl        matplotlib `savefig` 风格：`<g id="figure_1">` / `<g id="patch_3">`、
               `<use xlink:href="#m1">` 标记、文字靠 `transform="translate() scale(1 -1)"`、
               `<defs><style>*{...}</style></defs>`、多维嵌套 `<g>` 各自带 transform
    inkscape   Inkscape 风格：`<style>` 里的 CSS class（`class="cls-1"`）、
               `inkscape:label` / `sodipodi:namedview`、`transform="matrix(...)"`、
               `font-family="Arial, Helvetica, sans-serif"` 这种**列表**
    tspan      多行标签：`<text>` 里套多个 `<tspan>`，每行各自给 `x` / `dy`
    rotate     旋转文字：`transform="rotate(-90 x y)"` 的纵轴标题 + `pt` 单位字号

四种写法里，对象都**不带**任何 `node-<type>` 标记 —— 真实导出不会有那种东西。
下游必须靠"几何聚类 + 就近文字"把对象与标签认出来。

    python examples/make_cases.py --out <目录>
"""

from __future__ import annotations

import argparse
import io
import json
import os

# ---------------------------------------------------------------------------
# 场景模型：同一批对象，四种画法
# ---------------------------------------------------------------------------

#: 案例用到的对象类型与类别色。放在 style.json 里，作为"声明"
TYPE_COLORS = {
    "sample": "#1b6ca8",
    "device": "#2a9d8f",
    "incubator": "#d1495b",
    "plate_reader": "#e5a100",
}


def _obj(nid, otype, label, x, y, w, h, color, extra=None):
    return {"node_id": nid, "object_type": otype, "label": label,
            "x": float(x), "y": float(y), "w": float(w), "h": float(h),
            "color": color, "extra": extra or []}


def scene_a():
    """两台设备 + 一份样品，横向一排（matplotlib 画法用）。"""
    return {
        "figure_id": "series_a", "panel": "A",
        "title": "Incubation and readout layout",
        "ylabel": "Chamber (\u00b0C)",
        "measure": "25 \u00b0C",
        "objects": [
            _obj("o1", "sample", "Sample A", 70, 120, 130, 90, "#1b6ca8",
                 ["n = 3"]),
            _obj("o2", "incubator", "Incubator", 240, 116, 150, 98, "#d1495b",
                 ["37 \u00b0C"]),
            _obj("o3", "plate_reader", "Plate reader", 430, 120, 150, 90,
                 "#e5a100", ["48 h"]),
        ],
    }


def scene_b():
    """同一批对象的另一种排布（Inkscape 画法用），用于跨图一致性。"""
    return {
        "figure_id": "series_b", "panel": "B",
        "title": "Readout workflow",
        "ylabel": "Duration (h)",
        "measure": "48 h",
        "objects": [
            _obj("o1", "sample", "Sample A", 90, 90, 120, 80, "#1b6ca8",
                 ["25 \u00b0C"]),
            _obj("o2", "incubator", "Incubator", 90, 210, 120, 80, "#d1495b",
                 ["37 \u00b0C"]),
            _obj("o3", "plate_reader", "Plate reader", 380, 150, 150, 90,
                 "#e5a100", ["48 h"]),
        ],
    }


def scene_c():
    """第三张图（01-02 才需要）：显影结果面板。"""
    return {
        "figure_id": "series_c", "panel": "C",
        "title": "Signal after readout",
        "ylabel": "Signal (a.u.)",
        "measure": "2.4 a.u.",
        "objects": [
            _obj("o1", "sample", "Sample A", 80, 130, 120, 80, "#1b6ca8"),
            _obj("o2", "device", "Device", 240, 130, 120, 80, "#2a9d8f"),
            _obj("o3", "plate_reader", "Plate reader", 400, 130, 150, 80,
                 "#e5a100", ["2.4 a.u."]),
        ],
    }


# ---------------------------------------------------------------------------
# 画法一：matplotlib savefig 风格
# ---------------------------------------------------------------------------

def emit_mpl(sc, W=640, H=360):
    p = []
    a = p.append
    a('<?xml version="1.0" encoding="utf-8" standalone="no"?>')
    a('<svg xmlns="http://www.w3.org/2000/svg" '
      'xmlns:xlink="http://www.w3.org/1999/xlink" width="%dpt" height="%dpt" '
      'viewBox="0 0 %d %d" version="1.1">' % (W * 0.75, H * 0.75, W, H))
    a(' <metadata><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
      '</rdf:RDF></metadata>')
    a(' <defs>')
    a('  <style type="text/css">*{stroke-linejoin: round; stroke-linecap: butt}</style>')
    a('  <path id="m1" d="M0 0L0 -3.5L3.5 0L0 3.5z" '
      'style="stroke:#1c1c1c;stroke-width:0.5"/>')
    a(' </defs>')
    a(' <g id="figure_1">')
    a('  <g id="patch_1">')
    a('   <path d="M0 %dL%d %dL%d 0L0 0z" style="fill:#ffffff"/>' % (H, W, H, W))
    a('  </g>')
    a('  <g id="axes_1">')
    # 绘图区底 + 轴（轴是 path，不是 line/rect）
    a('   <g id="patch_2">')
    a('    <path d="M56 %dL56 40L%d 40L%d %dz" style="fill:#ffffff"/>'
      % (H - 40, W - 30, W - 30, H - 40))
    a('   </g>')
    a('   <g id="line2d_axis">')
    a('    <path d="M 56 40 L 56 %d L %d %d" '
      'style="fill:none;stroke:#333333;stroke-width:0.8"/>' % (H - 40, W - 30, H - 40))
    a('   </g>')
    # 标题（matplotlib 用 translate + scale(1 -1) 把 y 轴翻回来）
    a('   <g id="text_title">')
    a('    <text style="font: 13px \'DejaVu Sans\'; text-anchor: middle" '
      'transform="translate(%d 26) scale(1 -1)">%s</text>' % (W // 2, _x(sc["title"])))
    a('   </g>')
    # 纵轴标题：rotate(-90) —— 旋转文字也在这套里出现一次
    a('   <g id="text_ylabel">')
    a('    <text style="font: 10px \'DejaVu Sans\'; text-anchor: middle" '
      'transform="rotate(-90 24 200) translate(24 200)">%s</text>'
      % _x(sc["ylabel"]))
    a('   </g>')
    # 对象：每个对象一个 <g id="patch_N"> 包一个 path（无 node- 标记）
    for i, o in enumerate(sc["objects"], start=3):
        a('   <g id="patch_%d">' % i)
        a('    <path d="M %.3f %.3f L %.3f %.3f L %.3f %.3f L %.3f %.3f z" '
          'style="fill:%s;stroke:#1c1c1c;stroke-width:0.8"/>'
          % (o["x"], o["y"], o["x"] + o["w"], o["y"], o["x"] + o["w"],
             o["y"] + o["h"], o["x"], o["y"] + o["h"], o["color"]))
        a('   </g>')
        a('   <g id="text_node_%d">' % i)
        a('    <text style="font: 10px \'DejaVu Sans\'; text-anchor: middle" '
          'transform="translate(%.1f %.1f) scale(1 -1)">%s</text>'
          % (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2, _x(o["label"])))
        a('   </g>')
        for j, line in enumerate(o["extra"]):
            a('   <g id="text_node_%d_m%d">' % (i, j))
            a('    <text style="font: 9px \'DejaVu Sans\'; text-anchor: middle" '
              'transform="translate(%.1f %.1f) scale(1 -1)">%s</text>'
              % (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2 + 16 * (j + 1),
                 _x(line)))
            a('   </g>')
        # 标记：<use> 引用 defs 里的 path
        a('   <g id="use_marker_%d">' % i)
        a('    <use xlink:href="#m1" transform="translate(%.1f %.1f) scale(1 -1)"/>'
          % (o["x"] + o["w"] / 2, o["y"] - 10))
        a('   </g>')
    # 面板标号
    a('   <g id="text_panel">')
    a('    <text style="font: 12px \'DejaVu Sans\'; font-weight: bold" '
      'transform="translate(64 %d) scale(1 -1)">%s</text>'
      % (H - 46, _x(sc["panel"])))
    a('   </g>')
    a('  </g>')
    a(' </g>')
    a('</svg>')
    return "\n".join(p) + "\n"


# ---------------------------------------------------------------------------
# 画法二：Inkscape 风格（CSS class + matrix + 字体列表）
# ---------------------------------------------------------------------------

def emit_inkscape(sc, W=640, H=360):
    p = []
    a = p.append
    a('<?xml version="1.0" encoding="UTF-8" standalone="no"?>')
    a('<svg xmlns="http://www.w3.org/2000/svg" '
      'xmlns:xlink="http://www.w3.org/1999/xlink" '
      'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
      'xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" '
      'width="%d" height="%d" viewBox="0 0 %d %d" version="1.1" '
      'id="svg8">' % (W, H, W, H))
    a(' <sodipodi:namedview id="namedview1" inkscape:zoom="1.2" pagecolor="#ffffff"/>')
    a(' <defs id="defs1">')
    # CSS class 定义 —— 颜色和字体都在这里，元素上只有 class
    a('  <style type="text/css">')
    a('   .bg{fill:#ffffff;}')
    a('   .axis{fill:none;stroke:#333333;stroke-width:0.8;}')
    for i, t in enumerate(sorted({o["object_type"] for o in sc["objects"]}), 1):
        col = next(o["color"] for o in sc["objects"] if o["object_type"] == t)
        a('   .box-%s{fill:%s;stroke:#1c1c1c;stroke-width:0.8;stroke-linejoin:round;}'
          % (t, col))
    a('   .label{font-family:\'Arial\', \'Helvetica\', sans-serif;font-size:10px;'
      'text-anchor:middle;fill:#1c1c1c;}')
    a('   .sub{font-family:"Arial", "Helvetica", sans-serif;font-size:9px;'
      'text-anchor:middle;fill:#444444;}')
    a('   .title{font-family:\'Arial Black\', \'Arial\', sans-serif;'
      'font-size:13px;font-weight:bold;text-anchor:middle;}')
    a('   .panel{font-family:\'Arial\', sans-serif;font-size:12px;'
      'font-weight:bold;}')
    a('  </style>')
    a(' </defs>')
    a(' <g inkscape:label="Layer 1" inkscape:groupmode="layer" id="layer1">')
    a('  <rect class="bg" x="0" y="0" width="%d" height="%d" id="bgrect"/>'
      % (W, H))
    # 嵌套矩阵变换：外层平移到绘图区，内层再平移
    a('  <g id="axes" transform="matrix(1,0,0,1,56,40)">')
    a('   <path class="axis" d="M0 0 L0 %d L%d %d" id="axispath"/>' % (H - 80, W - 86, H - 80))
    a('   <g id="titlegrp" transform="matrix(1,0,0,1,%d,-22)">' % ((W - 86) // 2))
    a('    <text class="title" x="0" y="0">%s</text>' % _x(sc["title"]))
    a('   </g>')
    for o in sc["objects"]:
        # 对象坐标转进 axes 局部坐标系（-56,-40）
        lx, ly = o["x"] - 56, o["y"] - 40
        a('   <g id="grp-%s" transform="matrix(1,0,0,1,%.1f,%.1f)">'
          % (o["node_id"], lx, ly))
        a('    <rect class="box-%s" x="0" y="0" width="%.1f" height="%.1f"/>'
          % (o["object_type"], o["w"], o["h"]))
        a('    <text class="label" x="%.1f" y="%.1f">%s</text>'
          % (o["w"] / 2, o["h"] / 2 + 4, _x(o["label"])))
        for j, line in enumerate(o["extra"]):
            a('    <text class="sub" x="%.1f" y="%.1f">%s</text>'
              % (o["w"] / 2, o["h"] / 2 + 4 + 14 * (j + 1), _x(line)))
        a('   </g>')
    a('   <text class="panel" x="8" y="%d">%s</text>' % (H - 46, _x(sc["panel"])))
    a('  </g>')
    a(' </g>')
    a('</svg>')
    return "\n".join(p) + "\n"


# ---------------------------------------------------------------------------
# 画法三：多行 <tspan>（每行各自坐标）
# ---------------------------------------------------------------------------

def emit_tspan(sc, W=640, H=360):
    p = []
    a = p.append
    a('<?xml version="1.0" encoding="utf-8"?>')
    a('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
      'viewBox="0 0 %d %d">' % (W, H, W, H))
    a(' <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    a(' <g id="frame" transform="translate(0 0)">')
    a('  <path d="M56 %d L56 40 L%d 40" fill="none" stroke="#333333" '
      'stroke-width="0.8"/>' % (H - 40, W - 30))
    # 标题用 tspan 断成两行
    a('  <text x="%d" y="30" font-family="Helvetica" font-size="13px" '
      'font-weight="bold" text-anchor="middle">' % (W // 2))
    a('   <tspan x="%d" dy="0">%s</tspan>' % (W // 2, _x(sc["title"])))
    a('   <tspan x="%d" dy="15" font-size="10px" font-weight="normal">'
      'unified series</tspan>' % (W // 2))
    a('  </text>')
    for o in sc["objects"]:
        cx = o["x"] + o["w"] / 2
        a('  <g id="obj-%s">' % o["node_id"])
        a('   <rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" '
          'stroke="#1c1c1c" stroke-width="0.8" rx="6"/>'
          % (o["x"], o["y"], o["w"], o["h"], o["color"]))
        # 多行标签：每行一个 tspan，各自 x/dy
        a('   <text font-family="Helvetica" font-size="10px" text-anchor="middle">')
        a('    <tspan x="%.1f" y="%.1f">%s</tspan>'
          % (cx, o["y"] + o["h"] / 2, _x(o["label"])))
        for j, line in enumerate(o["extra"]):
            a('    <tspan x="%.1f" dy="13">%s</tspan>' % (cx, _x(line)))
        a('   </text>')
        a('  </g>')
    a('  <text x="64" y="%d" font-family="Helvetica" font-size="12px" '
      'font-weight="bold">%s</text>' % (H - 46, _x(sc["panel"])))
    a(' </g>')
    a('</svg>')
    return "\n".join(p) + "\n"


# ---------------------------------------------------------------------------
# 画法四：旋转纵轴标题 + pt 字号
# ---------------------------------------------------------------------------

def emit_rotate(sc, W=640, H=360):
    p = []
    a = p.append
    a('<?xml version="1.0" encoding="utf-8"?>')
    a('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
      'viewBox="0 0 %d %d">' % (W, H, W, H))
    a(' <rect width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    a(' <g id="plot">')
    a('  <path d="M60 %d L60 44 L%d 44" fill="none" stroke="#333333" '
      'stroke-width="0.8"/>' % (H - 44, W - 30))
    a('  <text x="%d" y="28" font-family="Arial" font-size="13.5pt" '
      'text-anchor="middle">%s</text>' % (W // 2, _x(sc["title"])))
    # 纵轴标题：rotate(-90) 环绕锚点
    a('  <text transform="rotate(-90 30 200)" x="30" y="200" '
      'font-family="Arial" font-size="10pt" text-anchor="middle">%s</text>'
      % _x(sc["ylabel"]))
    for o in sc["objects"]:
        cx, cy = o["x"] + o["w"] / 2, o["y"] + o["h"] / 2
        # 对象用 polygon 画（不是 rect）
        a('  <g id="node-%s-g">' % o["node_id"])
        a('   <polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f" '
          'fill="%s" stroke="#1c1c1c" stroke-width="0.8"/>'
          % (o["x"], o["y"], o["x"] + o["w"], o["y"], o["x"] + o["w"],
             o["y"] + o["h"], o["x"], o["y"] + o["h"], o["color"]))
        a('   <text x="%.1f" y="%.1f" font-family="Arial" font-size="7.5pt" '
          'text-anchor="middle">%s</text>' % (cx, cy, _x(o["label"])))
        for j, line in enumerate(o["extra"]):
            a('   <text x="%.1f" y="%.1f" font-family="Arial" font-size="6.75pt" '
              'text-anchor="middle">%s</text>' % (cx, cy + 13 * (j + 1), _x(line)))
        a('  </g>')
    # 旋转的刻度文字
    a('  <text transform="rotate(-90 48 %d)" x="48" y="%d" '
      'font-family="Arial" font-size="8pt">%s</text>'
      % (H - 90, H - 90, _x(sc["measure"])))
    a('  <text x="66" y="%d" font-family="Arial" font-size="12pt" '
      'font-weight="bold">%s</text>' % (H - 48, _x(sc["panel"])))
    a(' </g>')
    a('</svg>')
    return "\n".join(p) + "\n"


EMITTERS = {"mpl": emit_mpl, "inkscape": emit_inkscape,
            "tspan": emit_tspan, "rotate": emit_rotate}


def _x(s):
    """XML 转义（只处理会破坏结构的字符）。"""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


# ---------------------------------------------------------------------------
# 素材（01-03 用）：三份小 SVG，各自一种画法
# ---------------------------------------------------------------------------

ASSET_SOURCES = {
    "sample_tube": '''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="40" height="80" viewBox="0 0 40 80">
 <g id="tube">
  <path d="M12 8 L28 8 L28 58 A8 8 0 0 1 12 58 Z" fill="#1b6ca8" stroke="#1c1c1c" stroke-width="1"/>
  <rect x="10" y="4" width="20" height="5" rx="2" fill="#e8e8e8" stroke="#1c1c1c" stroke-width="1"/>
  <path d="M14 30 L26 30" stroke="#ffffff" stroke-width="1.5" opacity="0.6"/>
 </g>
</svg>
''',
    "incubator": '''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="80" height="80" viewBox="0 0 80 80">
 <defs><style>.ib{fill:#d1495b;stroke:#1c1c1c;stroke-width:1;}</style></defs>
 <g id="incubator">
  <rect class="ib" x="6" y="10" width="68" height="60" rx="4"/>
  <rect x="12" y="18" width="56" height="34" rx="2" fill="#ffffff" stroke="#1c1c1c" stroke-width="1"/>
  <circle cx="40" cy="62" r="4" fill="#333333"/>
 </g>
</svg>
''',
    "plate_reader": '''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="90" height="70" viewBox="0 0 90 70">
 <g id="reader">
  <polygon points="8,44 82,44 74,20 16,20" fill="#e5a100" stroke="#1c1c1c" stroke-width="1"/>
  <rect x="6" y="44" width="78" height="16" rx="3" fill="#f0e0b0" stroke="#1c1c1c" stroke-width="1"/>
  <rect x="34" y="8" width="22" height="12" rx="2" fill="#ffffff" stroke="#1c1c1c" stroke-width="1"/>
 </g>
</svg>
''',
}


def style_json(case_id, name):
    return {
        "name": "series-%s" % case_id,
        "palette": {"id": "declared", "colors": list(TYPE_COLORS.values()),
                    "background": "#ffffff"},
        "typography": {
            "family": "Arial",
            "levels": {"figure_title": 13, "panel_label": 12, "node_label": 10,
                       "annotation": 9, "legend": 9, "caption": 9},
            "weight": {"figure_title": "bold", "panel_label": "bold"},
        },
        "object": {"box_width": 140, "box_height": 90, "radius": 6,
                   "margin": 26},
        "stroke": {"width": 0.8, "widths": [0.8, 1.0]},
        "canvas": {"width": 640, "height": 360, "background": "#ffffff"},
        "roles": {"ink": "#1c1c1c", "muted": "#444444", "rule": "#333333",
                  "panel": "#ffffff", "grid": "#e8e8e8"},
        "object_type_colors": dict(TYPE_COLORS),
        "consistent": ["palette", "typography", "stroke", "object", "icons"],
    }


ASSETS_MAP = {
    "sample_tube.svg": "sample_tube",
    "incubator.svg": "incubator",
    "plate_reader.svg": "plate_reader",
}

TERMS_CSV = """zh,en,note
\u6837\u54c1,sample,biological sample loaded into the tube
\u57f9\u517b\u7bb1,incubator,holds the sample at constant temperature
\u9176\u6807\u4eea,plate reader,reads absorbance after incubation
\u6e29\u5ea6,temperature,degrees Celsius
"""


def write_case(root, case_id, figs):
    base = os.path.join(root, case_id)
    series = os.path.join(base, "inputs", "series")
    os.makedirs(series, exist_ok=True)
    files = []
    for fname, style_key, sc in figs:
        path = os.path.join(series, fname)
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(EMITTERS[style_key](sc))
        files.append("inputs/series/" + fname)
    with io.open(os.path.join(series, "style.json"), "w", encoding="utf-8",
                 newline="\n") as fh:
        fh.write(json.dumps(style_json(case_id, case_id), ensure_ascii=False,
                            indent=2) + "\n")
    files.append("inputs/series/style.json")
    if case_id == "01-03":
        with io.open(os.path.join(series, "assets_map.json"), "w",
                     encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(ASSETS_MAP, ensure_ascii=False, indent=2) + "\n")
        files.append("inputs/series/assets_map.json")
        for a, src in ASSET_SOURCES.items():
            with io.open(os.path.join(series, a + ".svg"), "w",
                         encoding="utf-8", newline="\n") as fh:
                fh.write(src)
            files.append("inputs/series/" + a + ".svg")
    if case_id == "01-04":
        with io.open(os.path.join(series, "terms.csv"), "w", encoding="utf-8",
                     newline="\n") as fh:
            fh.write(TERMS_CSV)
        files.append("inputs/series/terms.csv")

    # case.json：platform 的 /input/case.json 对应物
    case = {
        "case_id": case_id,
        "figures": [f for f in files if f.endswith(".svg")
                    and "series_" in f],
        "assets": [f for f in files if os.path.basename(f) in ASSETS_MAP],
        "style_file": "inputs/series/style.json",
        "output_contract": {
            "figures": "list of generated figure file paths",
            "style_spec": "path to the reusable style configuration",
            "asset_map": "path to the reusable asset-to-stage mapping",
            "checks": "summary of the verification results",
        },
        "figures_count": len([f for f in files if "series_" in f]),
    }
    with io.open(os.path.join(base, "case.json"), "w", encoding="utf-8",
                 newline="\n") as fh:
        fh.write(json.dumps(case, ensure_ascii=False, indent=2) + "\n")
    with io.open(os.path.join(base, "task.md"), "w", encoding="utf-8",
                 newline="\n") as fh:
        fh.write("# Case %s\n\nUnify the style of the provided figure series.\n"
                 "Figures: %s\n" % (case_id, ", ".join(
                     os.path.basename(f) for f in case["figures"])))
    return base


def build(out):
    made = []
    made.append(write_case(out, "01-01",
                          [("series_a.svg", "mpl", scene_a()),
                           ("series_b.svg", "inkscape", scene_b())]))
    made.append(write_case(out, "01-02",
                          [("series_a.svg", "mpl", scene_a()),
                           ("series_b.svg", "tspan", scene_b()),
                           ("series_c.svg", "rotate", scene_c())]))
    made.append(write_case(out, "01-03",
                          [("series_a.svg", "mpl", scene_a()),
                           ("series_b.svg", "inkscape", scene_b())]))
    made.append(write_case(out, "01-04",
                          [("series_a.svg", "tspan", scene_a()),
                           ("series_b.svg", "rotate", scene_b())]))
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    made = build(args.out)
    for m in made:
        print("wrote", m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
