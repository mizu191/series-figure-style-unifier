#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_real_fixture.py -- 造**真实工具导出的样子**的图稿输入（只写文本，不进任何图片）。

## 为什么需要它

本包原来的自检夹具（`make_fixture.py`）是**用本包自己的渲染器画的**图：干净的
`<rect rx>` 圆角块 + 文字，没有图标、没有 `<use>`、没有嵌套 transform。

问题在于：**案例给的图稿不是本包画的**。它们是 matplotlib / Inkscape / Origin
导出的，写法完全不同。于是出现过这种事：

- 自检 236/236 全绿；
- 真实案例上却是否决级缺陷（整张图丢掉类别色、对象数数错、素材数虚高）；
- 实考只拿到 68.5 分。

**自检必须用"别人的渲染器画的图"当夹具**，否则它证明的只是"本包能读本包"。

## 造哪三种写法

| 写法 | 特征 | 抓什么 |
|---|---|---|
| `inkscape` | 嵌套 `<g>` + 内嵌 `<style>` CSS class + **`<path>` 画的圆角框** + 盒子里**白色图形符号** | 最普通、也最容易踩的画法：主体是 path 不是 rect，图标填白色 |
| `mpl` | `<defs>` + `<use>` 复用 + `transform="matrix(...)"` + 6 位小数坐标 | 主体藏在 `<use>` 后面，形状类型不在常见白名单里 |
| `tspan` | 一个 `<text>` 挂多个 `<tspan>`（多行标签 + 副标签） | 多行文字被拆成多个元素时的标签认取 |

三种都保持同一条**对象分组契约**（真实图稿也有）：
`<g class="node node-<type>" data-node-id=... data-object-type=... data-asset-id=...>`。

## 这些夹具被用来守什么（写进本包自检）

1. **类别色不能丢**：把图稿里量到的类型色，和渲染出来的图**逐类对上**。
   "彩色块 + 白图标"画法下，若主体挑成白图标，整图会变白 —— 而"跨图同类同色"
   照样通过（错得一致）。这条判据专治那种缺陷。
2. **对象数按对象数，不按形状数**：一个对象画了主体 + 图标 + 文字好几块，
   数形状会把它数成 2–3 个。
3. **图标引用不是素材**：`<use href="#fig-icon-0">` 这种图稿内部符号名，
   不是案例给的素材编号，不能算进"用了几个素材"。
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

W, H = 760.0, 420.0

#: 每张图的对象：同一 object_type 必须同色（本题第一条硬判据）
NODES_A = [
    {"node_id": "o1", "type": "sample", "label": "Sample A", "color": "#1b6ca8",
     "asset": "sample_tube", "sublabel": "n = 3"},
    {"node_id": "o2", "type": "device", "label": "Incubator", "color": "#2a9d8f",
     "asset": "incubator", "sublabel": "37 °C"},
    {"node_id": "o3", "type": "device", "label": "Plate reader", "color": "#2a9d8f",
     "asset": "plate_reader", "sublabel": "600 nm"},
]
NODES_B = [
    {"node_id": "o1", "type": "sample", "label": "Sample A", "color": "#1b6ca8",
     "asset": "sample_tube", "sublabel": "n = 3"},
    {"node_id": "o2", "type": "device", "label": "Incubator", "color": "#2a9d8f",
     "asset": "incubator", "sublabel": "24 h"},
]

#: 真实图稿导出器**不会**给面板/图题起 `head` 这种容器名；这里也不起。
CAPTION_A = "Fig. A. Equipment at 25 °C, n = 3."
CAPTION_B = "Fig. B. Incubation, 24 h."


def _fmt(v) -> str:
    s = ("%.6f" % float(v)).rstrip("0").rstrip(".")
    return s or "0"


def _icon_body(asset):
    """盒子里那个**白色**图形符号（真实图稿最常见的画法，也是本包最容易踩的坑）。"""
    if asset == "sample_tube":
        return ('<g transform="scale(1.6)"><path d="M-4 -6 L-4 4 Q-4 8 0 8 Q4 8 4 4 '
                'L4 -6" fill="none" stroke="#ffffff" stroke-width="1.8"/>'
                '<rect x="-5" y="-8" width="10" height="2.4" rx="1" '
                'fill="#ffffff"/></g>')
    if asset == "incubator":
        return ('<g transform="scale(1.6)"><rect x="-7" y="-6" width="14" height="12" '
                'rx="1.6" fill="none" stroke="#ffffff" stroke-width="1.6"/>'
                '<circle cx="4" cy="-3" r="1.1" fill="#ffffff"/></g>')
    if asset == "plate_reader":
        return ('<g transform="scale(1.6)"><rect x="-8" y="-4" width="16" height="9" '
                'rx="1.6" fill="none" stroke="#ffffff" stroke-width="1.6"/>'
                '<path d="M-4 -4 L-4 1 L2 1" fill="none" stroke="#ffffff" '
                'stroke-width="1.4"/></g>')
    return ('<g transform="scale(1.6)"><circle cx="0" cy="0" r="6" fill="none" '
            'stroke="#ffffff" stroke-width="1.8"/></g>')


# ---------------------------------------------------------------------------
# 写法一：Inkscape —— path 画的圆角框 + 内嵌 CSS + 白色图标符号
# ---------------------------------------------------------------------------

def inkscape_figure(fig_id, title, panel, nodes, caption):
    css = (
        ".cls-panel{font-family:'DejaVu Sans', 'Liberation Sans', sans-serif;"
        "font-size:13px;font-weight:bold;fill:#1c1c1c}\n"
        ".cls-title{font-family:'DejaVu Sans', 'Liberation Sans', sans-serif;"
        "font-size:15px;font-weight:bold;fill:#1c1c1c}\n"
        ".cls-label{font-family:'DejaVu Sans', 'Liberation Sans', sans-serif;"
        "font-size:11px;fill:#1c1c1c}\n"
        ".cls-caption{font-family:'DejaVu Sans', 'Liberation Sans', sans-serif;"
        "font-size:9px;fill:#5a5a5a}\n"
        ".cls-box{stroke:#1c1c1c;stroke-width:1.4}\n")
    p = ['<?xml version="1.0" encoding="UTF-8" standalone="no"?>',
         '<svg xmlns="http://www.w3.org/2000/svg" '
         'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
         'width="%s" height="%s" viewBox="0 0 %s %s" version="1.1" '
         'inkscape:version="1.1 (c68e22c387, 2021-05-23)">'
         % (_fmt(W), _fmt(H), _fmt(W), _fmt(H)),
         '<defs id="defs1"><style type="text/css">%s</style></defs>' % css,
         '<g inkscape:label="Layer 1" inkscape:groupmode="layer" id="layer1">',
         '<rect id="bg" x="0" y="0" width="%s" height="%s" '
         'style="fill:#ffffff"/>' % (_fmt(W), _fmt(H)),
         '<text class="cls-panel" x="34" y="34" id="t-panel">%s</text>' % panel,
         '<text class="cls-title" x="%s" y="34" text-anchor="middle" '
         'id="t-title">%s</text>' % (_fmt(W / 2.0), title)]
    for i, n in enumerate(nodes):
        x = 34.0 + i * 176.0
        p.append('<g id="n%s" class="node node-%s" data-node-id="%s" '
                 'data-object-type="%s" data-asset-id="%s" data-label="%s" '
                 'inkscape:label="%s">'
                 % (n["node_id"], n["type"], n["node_id"], n["type"],
                    n.get("asset") or "", n["label"], n["label"]))
        # 圆角框画成 <path>（Inkscape 常见），而不是 <rect rx>
        p.append('<path class="cls-box" style="fill:%s" d="m %s,%s h 122 '
                 'a 10,10 0 0 1 10,10 v 64 a 10,10 0 0 1 -10,10 h -122 '
                 'a 10,10 0 0 1 -10,-10 v -64 a 10,10 0 0 1 10,-10 z" '
                 'id="box-%s"/>' % (n["color"], _fmt(x + 10), _fmt(52.0),
                                    n["node_id"]))
        p.append('<g id="icon-%s" transform="translate(%s,86)">%s</g>'
                 % (n["node_id"], _fmt(x + 56), _icon_body(n.get("asset"))))
        p.append('<text class="cls-label" x="%s" y="122" text-anchor="middle" '
                 'id="lbl-%s">%s</text>'
                 % (_fmt(x + 66), n["node_id"], n["label"]))
        p.append('</g>')
    p.append('<text class="cls-caption" x="%s" y="408" text-anchor="middle" '
             'id="t-caption">%s</text>' % (_fmt(W / 2.0), caption))
    p.append('</g></svg>')
    return "".join(p)


# ---------------------------------------------------------------------------
# 写法二：matplotlib —— defs + use + matrix()
# ---------------------------------------------------------------------------

def mpl_figure(fig_id, title, panel, nodes, caption):
    p = ['<svg xmlns="http://www.w3.org/2000/svg" '
         'xmlns:xlink="http://www.w3.org/1999/xlink" width="%s" height="%s" '
         'viewBox="0 0 %s %s" version="1.1">' % (_fmt(W), _fmt(H), _fmt(W), _fmt(H)),
         '<defs>',
         '<rect id="%s-nodebox" width="132" height="84" rx="12"/>' % fig_id]
    for i, n in enumerate(nodes):
        p.append('<g id="%s-icon-%d">%s</g>'
                 % (fig_id, i, _icon_body(n.get("asset"))))
    p.append('</defs>')
    p.append('<rect width="%s" height="%s" fill="#ffffff"/>' % (_fmt(W), _fmt(H)))
    p.append('<g id="figure_1">')
    p.append('<g id="patch_1" transform="matrix(1 0 0 1 0 0)">'
             '<text x="34" y="34" font-family="DejaVu Sans" font-size="13" '
             'font-weight="bold" fill="#1c1c1c">%s</text></g>' % panel)
    p.append('<g id="patch_2"><text x="%s" y="34" text-anchor="middle" '
             'font-family="DejaVu Sans" font-size="15" font-weight="bold" '
             'fill="#1c1c1c">%s</text></g>' % (_fmt(W / 2.0), title))
    for i, n in enumerate(nodes):
        x = 34.0 + i * 176.0
        y = 52.0
        p.append('<g id="node_%s" transform="matrix(1.000000 0.000000 0.000000 '
                 '1.000000 %s %s)" class="node node-%s" data-node-id="%s" '
                 'data-object-type="%s" data-asset-id="%s" data-label="%s">'
                 % (n["node_id"], _fmt(x), _fmt(y), n["type"], n["node_id"],
                    n["type"], n.get("asset") or "", n["label"]))
        p.append('<use xlink:href="#%s-nodebox" x="0" y="0" fill="%s" '
                 'stroke="#1c1c1c" stroke-width="1.4"/>' % (fig_id, n["color"]))
        p.append('<use xlink:href="#%s-icon-%d" x="54.000000" y="34.000000"/>'
                 % (fig_id, i))
        p.append('<text x="66.000000" y="70.000000" text-anchor="middle" '
                 'font-family="DejaVu Sans" font-size="11" fill="#1c1c1c">%s</text>'
                 % n["label"])
        p.append('</g>')
    p.append('<g id="patch_3"><text x="%s" y="408.000000" text-anchor="middle" '
             'font-family="DejaVu Sans" font-size="9" fill="#5a5a5a">%s</text></g>'
             % (_fmt(W / 2.0), caption))
    p.append('</g></svg>')
    return "".join(p)


# ---------------------------------------------------------------------------
# 写法三：多行文字（一个 text 挂多个 tspan）
# ---------------------------------------------------------------------------

def tspan_figure(fig_id, title, panel, nodes, caption):
    p = ['<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" '
         'viewBox="0 0 %s %s">' % (_fmt(W), _fmt(H), _fmt(W), _fmt(H)),
         '<rect x="0" y="0" width="%s" height="%s" fill="#ffffff"/>'
         % (_fmt(W), _fmt(H)),
         '<text class="panel-label" x="34" y="40" font-family="DejaVu Sans" '
         'font-size="13" font-weight="bold" fill="#1c1c1c">'
         '<tspan x="34" y="40">%s</tspan></text>' % panel,
         '<text class="figure-title" x="%s" y="34" text-anchor="middle" '
         'font-family="DejaVu Sans" font-size="15" font-weight="bold" '
         'fill="#1c1c1c"><tspan x="%s" y="30">%s</tspan></text>'
         % (_fmt(W / 2.0), _fmt(W / 2.0), title)]
    for i, n in enumerate(nodes):
        x = 34.0 + i * 176.0
        p.append('<g id="n%s" class="node node-%s" data-node-id="%s" '
                 'data-object-type="%s" data-asset-id="%s" data-label="%s">'
                 % (n["node_id"], n["type"], n["node_id"], n["type"],
                    n.get("asset") or "", n["label"]))
        p.append('<rect x="%s" y="52" width="132" height="84" rx="12" fill="%s" '
                 'stroke="#1c1c1c" stroke-width="1.4"/>'
                 % (_fmt(x), n["color"]))
        p.append('<g transform="translate(%s,86)">%s</g>'
                 % (_fmt(x + 56), _icon_body(n.get("asset"))))
        p.append('<text class="node-label" x="%s" y="122" text-anchor="middle" '
                 'font-family="DejaVu Sans" font-size="11" fill="#1c1c1c">'
                 '<tspan x="%s" y="118">%s</tspan>'
                 '<tspan x="%s" y="132" font-size="9" fill="#3c3c3c">%s</tspan>'
                 '</text>' % (_fmt(x + 66), _fmt(x + 66), n["label"],
                              _fmt(x + 66), n.get("sublabel") or ""))
        p.append('</g>')
    p.append('<text class="figure-caption" x="%s" y="408" text-anchor="middle" '
             'font-family="DejaVu Sans" font-size="9" fill="#5a5a5a">%s</text>'
             % (_fmt(W / 2.0), caption))
    p.append('</svg>')
    return "".join(p)


STYLES = {"inkscape": inkscape_figure, "mpl": mpl_figure, "tspan": tspan_figure}


def figure(style, fig_id, title, panel, nodes, caption):
    return STYLES[style](fig_id, title, panel, nodes, caption)


#: 哪个案例的哪张图用哪种写法 —— 一张案例里混着好几种导出器才算"像真的"
LAYOUTS = {
    "01-01": {"series_a": "inkscape", "series_b": "inkscape"},
    "01-02": {"series_a": "inkscape", "series_b": "mpl", "series_c": "inkscape"},
    "01-03": {"series_a": "inkscape", "series_b": "mpl"},
    "01-04": {"series_a": "inkscape", "series_b": "inkscape"},
}

_ALL = {"series_a": NODES_A, "series_b": NODES_B,
        "series_c": [{"node_id": "o1", "type": "sample", "label": "Sample B",
                      "color": "#1b6ca8", "asset": "sample_tube",
                      "sublabel": "n = 3"},
                     {"node_id": "o3", "type": "device", "label": "Plate reader",
                      "color": "#2a9d8f", "asset": "plate_reader",
                      "sublabel": "600 nm"}]}
_TITLES = {"series_a": ("Equipment layout", "A"),
           "series_b": ("Incubation schedule", "B"),
           "series_c": ("Reading order", "C")}
_CAPTIONS = {"series_a": CAPTION_A, "series_b": CAPTION_B,
             "series_c": "Fig. C. Plate reading, 600 nm."}

#: 期望的"图上实际看到的类别色" —— 自检拿它去对渲染结果
EXPECTED_TYPE_COLORS = {"sample": "#1b6ca8", "device": "#2a9d8f"}


def reference_style(name="series-reference"):
    return {
        "canvas": {"background": "#ffffff", "height": 420, "padding": 34,
                   "width": 760},
        "name": name,
        "object": {"box_height": 84, "box_width": 132, "gap_x": 44, "gap_y": 70,
                   "margin": 34, "radius": 12},
        "palette": {"background": "#ffffff",
                    "colors": ["#1b6ca8", "#2a9d8f", "#d1495b", "#e5a100"],
                    "id": "case_palette"},
        "stroke": {"thin": 0.9, "width": 1.4},
        "style_spec_version": "1.0",
        "typography": {"family": "DejaVu Sans",
                       "levels": {"caption": 9, "figure_title": 15,
                                  "node_label": 11, "panel_label": 13}},
    }


def asset_svg(kind):
    """一份素材文件（真实工具导出的小图标；只有描边，没有白填充）。"""
    if kind == "sample_tube":
        body = ('<path d="M10 3 L10 15 Q10 21 12 21 Q14 21 14 15 L14 3" '
                'fill="none" stroke="#333333" stroke-width="1.7"/>'
                '<rect x="9" y="2" width="6" height="2" rx="1" fill="#333333"/>')
    elif kind == "incubator":
        body = ('<rect x="3" y="4" width="18" height="16" rx="2" fill="none" '
                'stroke="#333333" stroke-width="1.7"/>'
                '<line x1="3" y1="9" x2="21" y2="9" stroke="#333333" '
                'stroke-width="1.4"/>'
                '<circle cx="17.5" cy="6.5" r="1.2" fill="#333333"/>')
    elif kind == "plate_reader":
        body = ('<rect x="2" y="7" width="20" height="11" rx="2" fill="none" '
                'stroke="#333333" stroke-width="1.7"/>'
                '<path d="M6 7 L6 12 L12 12" fill="none" stroke="#333333" '
                'stroke-width="1.4"/>'
                '<circle cx="18" cy="12.5" r="2" fill="none" stroke="#333333" '
                'stroke-width="1.4"/>')
    else:
        body = ('<circle cx="12" cy="12" r="8" fill="none" stroke="#333333" '
                'stroke-width="1.7"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
            'viewBox="0 0 24 24">%s</svg>' % body)


def build_case(out, case_id, style=None):
    """把一份"真实导出风格"的案例输入铺到 `out/`。

    `style` 给了就**整体覆盖**成那一种写法（做对照实验用）；不给就按 `LAYOUTS`
    混搭 —— 混搭才对，因为一个真实案例里的几张图通常不是同一个导出器画的。
    只写 `.svg` / `.json` / `.csv` —— 本包不许出现任何二进制文件。
    """
    layout = ({fid: style for fid in LAYOUTS[case_id]}
              if style else dict(LAYOUTS[case_id]))
    series_dir = os.path.join(out, "input", "inputs", "series")
    K.ensure_dir(series_dir)
    written = []
    names = []
    for fid, st in layout.items():
        nodes = _ALL[fid]
        title, panel = _TITLES[fid]
        svg = figure(st, fid, title, panel, nodes, _CAPTIONS[fid])
        p = os.path.join(series_dir, "%s.svg" % fid)
        K.dump_text(p, svg)
        written.append(p)
        names.append("%s.svg" % fid)

    sp = os.path.join(series_dir, "style.json")
    K.dump_json(sp, reference_style("series-%s" % case_id))
    written.append(sp)

    extra = {}
    if case_id == "01-03":
        amap = {"incubator.svg": "incubator",
                "plate_reader.svg": "plate_reader",
                "sample_tube.svg": "sample_tube"}
        am = os.path.join(series_dir, "assets_map.json")
        K.dump_json(am, amap)
        written.append(am)
        for kind in ("sample_tube", "incubator", "plate_reader"):
            ap = os.path.join(series_dir, "%s.svg" % kind)
            K.dump_text(ap, asset_svg(kind))
            written.append(ap)
        extra["assets"] = sorted(amap.keys())
        extra["asset_count"] = len(amap)
    if case_id == "01-04":
        tp = os.path.join(series_dir, "terms.csv")
        K.dump_text(tp, "en,zh\nIncubator,培养箱\nPlate reader,酶标仪\n"
                        "Sample,样本\n")
        written.append(tp)

    case = {"case_id": case_id, "figures": names,
            "objects": ["o1", "o2", "o3"],
            "style": "inputs/series/style.json",
            "preserve": [{"kind": "measure", "value": "25 °C",
                          "where": "case.json:preserve"},
                         {"kind": "count", "value": "n = 3",
                          "where": "case.json:preserve"}],
            "output_contract": ["figures", "style_spec", "asset_map",
                                "verification", "summary"]}
    case.update(extra)
    cp = os.path.join(out, "input", "case.json")
    K.dump_json(cp, case)
    written.append(cp)
    tp = os.path.join(out, "input", "task.md")
    K.dump_text(tp, "# %s\n\n系列图的素材与风格统一。保留原有科学内容"
                    "（25 °C、n = 3）。\n" % case_id)
    written.append(tp)
    return written


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--case", default="01-03",
                    choices=sorted(LAYOUTS))
    ap.add_argument("--style", default=None, choices=sorted(STYLES))
    args = ap.parse_args(argv)
    w = build_case(args.out, args.case, style=args.style)
    print(json.dumps({"case": args.case, "files": w}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
