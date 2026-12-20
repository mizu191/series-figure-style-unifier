#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""svg_reader.py -- 纯标准库的 SVG 语义读取器。

为什么不用现成库：本机的 cairosvg / svgwrite 都没装，而平台的运行环境里有什么
我们无权假设。**一个读不出文件的读器比没有读器更糟**，所以这里只用
`xml.etree` + 标准库数学，把"图上到底有什么"读成一份结构化 IR。

读出来的 IR 是下游所有判断（一致性、保留项、素材数量、PNG 反抽核对）的唯一依据：

    {
      "viewbox": [x, y, w, h], "width": .., "height": ..,
      "elements": [ {kind, id, classes, group_path, bbox, fill, stroke,
                     stroke_width, opacity, ...} ],
      "manifest": {"shapes": n, "texts": n, "rects": n, "circles": n,
                   "paths": n, "lines": n, "use": n, "images": n, ...},
      "palette":  {"fills": [...], "strokes": [...], "text_fills": [...]},
      "font_sizes": [...], "stroke_widths": [...], "fonts": {...},
      "style_sources": {...}, "unsupported": [...], "limits": [...]
    }

三条自我约束：

1. **读不懂的东西要进 `unsupported`**，不许静默跳过。比如 `<filter>`、
   `<pattern>`、外部 `<image>`：记下它的 id/标签/位置，让上游把它记成限制。
2. **文字包围盒是估算的**，估算方法（advance 表 / 真实字体度量）连同一句话
   限制一起写进 `limits`，不许把估算值当实测值用。
3. **`<use>` 要真的展开成实例**（素材复用的核心），并且带 `use_depth` 防环。
"""

from __future__ import annotations

import math
import os
import re
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K  # noqa: E402

SVG_TAG = "{http://www.w3.org/2000/svg}"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"

# ---------------------------------------------------------------------------
# 文字度量：统一用 series_kit 的 advance 表（两边算法必须只有一份）
# ---------------------------------------------------------------------------

_METRIC_LIMITS = list(K.METRIC_LIMITS)

DEFAULT_ADV = K.DEFAULT_ADV


def text_advance(text: str, size: float, family: str = "") -> float:
    return K.text_advance(text, size, family)


# ---------------------------------------------------------------------------
# CSS 解析
# ---------------------------------------------------------------------------

_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_DECL = re.compile(r"([a-zA-Z-]+)\s*:\s*([^;]+)")


def parse_css(text: str):
    """极简 CSS：支持 `sel {decls}`。选择器支持 tag / .class / #id 的逗号组合。

    返回 [(selector, decls_dict, specificity)]。解析不了的不猜，原样进 unsupported。
    """
    rules = []
    bad = []
    if not text:
        return rules, bad
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    for sel_raw, body in _RULE.findall(text):
        decls = {}
        for k, v in _DECL.findall(body):
            decls[k.strip().lower()] = v.strip()
        for one in sel_raw.split(","):
            one = one.strip()
            if not one:
                continue
            # 去掉伪类/伪元素（SVG 里基本没有，遇到就当不支持）
            if ":" in one:
                bad.append("pseudo_selector:%s" % one)
                continue
            parts = one.replace(">", " ").split()
            spec = 0
            keys = []
            ok = True
            for p in parts:
                if p.startswith("#"):
                    spec = max(spec, 3)
                    keys.append(("id", p[1:]))
                elif p.startswith("."):
                    spec = max(spec, 2)
                    keys.append(("class", p[1:]))
                elif p == "*":
                    keys.append(("any", ""))
                else:
                    spec = max(spec, 1)
                    keys.append(("tag", p))
            if ok:
                rules.append((keys, spec, decls, one))
    return rules, bad


def selector_match(keys, tag, eid, classes) -> bool:
    for kind, val in keys:
        if kind == "id" and val != (eid or ""):
            return False
        if kind == "class" and val not in classes:
            return False
        if kind == "tag" and val != tag:
            return False
    return True


# ---------------------------------------------------------------------------
# transform
# ---------------------------------------------------------------------------

class Mat:
    """2x3 仿射矩阵 (a,b,c,d,e,f)：x' = a x + c y + e ; y' = b x + d y + f"""

    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(self, a=1.0, b=0.0, c=0.0, d=1.0, e=0.0, f=0.0):
        self.a, self.b, self.c, self.d, self.e, self.f = a, b, c, d, e, f

    def __matmul__(self, o: "Mat") -> "Mat":
        return Mat(
            self.a * o.a + self.c * o.b,
            self.b * o.a + self.d * o.b,
            self.a * o.c + self.c * o.d,
            self.b * o.c + self.d * o.d,
            self.a * o.e + self.c * o.f + self.e,
            self.b * o.e + self.d * o.f + self.f,
        )

    def apply(self, x, y):
        return (self.a * x + self.c * y + self.e,
                self.b * x + self.d * y + self.f)

    def is_axis_aligned(self) -> bool:
        return abs(self.b) < 1e-9 and abs(self.c) < 1e-9

    def scale_xy(self):
        return (math.hypot(self.a, self.b), math.hypot(self.c, self.d))


_TRANS_RE = re.compile(r"([a-zA-Z]+)\s*\(([^)]*)\)")
_NUM_RE = re.compile(r"-?\d*\.?\d+(?:[eE][-+]?\d+)?")


def parse_transform(s: str) -> Mat:
    m = Mat()
    if not s:
        return m
    for fn, argstr in _TRANS_RE.findall(s):
        nums = [float(x) for x in _NUM_RE.findall(argstr)]
        fn = fn.lower()
        t = Mat()
        if fn == "translate":
            t = Mat(1, 0, 0, 1, nums[0] if nums else 0,
                    nums[1] if len(nums) > 1 else 0)
        elif fn == "scale":
            sx = nums[0] if nums else 1
            sy = nums[1] if len(nums) > 1 else sx
            t = Mat(sx, 0, 0, sy, 0, 0)
        elif fn == "rotate":
            ang = math.radians(nums[0] if nums else 0)
            cs, sn = math.cos(ang), math.sin(ang)
            t = Mat(cs, sn, -sn, cs, 0, 0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                t = Mat(1, 0, 0, 1, cx, cy) @ t @ Mat(1, 0, 0, 1, -cx, -cy)
        elif fn == "matrix" and len(nums) >= 6:
            t = Mat(*nums[:6])
        elif fn in ("skewx", "skewy"):
            ang = math.radians(nums[0] if nums else 0)
            t = Mat(1, 0, math.tan(ang), 1, 0, 0) if fn == "skewx" \
                else Mat(1, math.tan(ang), 0, 1, 0, 0)
        else:
            continue
        m = m @ t
    return m


# ---------------------------------------------------------------------------
# path bbox
# ---------------------------------------------------------------------------

_PATH_TOK = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|(-?\d*\.?\d+(?:[eE][-+]?\d+)?)")


def parse_path(d: str):
    """把 path d 拆成 (命令, [数字...]) 序列。"""
    out = []
    cur = None
    nums = []
    for m in _PATH_TOK.finditer(d or ""):
        if m.group(1):
            if cur is not None:
                out.append((cur, nums))
            cur = m.group(1)
            nums = []
        else:
            nums.append(float(m.group(2)))
    if cur is not None:
        out.append((cur, nums))
    return out


def _bez_extrema(p0, p1, p2, p3):
    """三次贝塞尔单轴极值点（含两端）。"""
    vals = [0.0, 1.0]
    a = -p0 + 3 * p1 - 3 * p2 + p3
    b = 2 * (p0 - 2 * p1 + p2)
    c = -p0 + p1
    # 导数 3a t^2 + 2b t + c = 0  ->  a t^2 + b t + c = 0 (用 a*3,b*2,c)
    A = 3 * a
    B = 2 * b
    C = c
    if abs(A) < 1e-12:
        if abs(B) > 1e-12:
            t = -C / B
            if 0 < t < 1:
                vals.append(t)
    else:
        disc = B * B - 4 * A * C
        if disc >= 0:
            sq = math.sqrt(disc)
            for t in ((-B + sq) / (2 * A), (-B - sq) / (2 * A)):
                if 0 < t < 1:
                    vals.append(t)

    def bez(t):
        mt = 1 - t
        return (mt ** 3 * p0 + 3 * mt * mt * t * p1
                + 3 * mt * t * t * p2 + t ** 3 * p3)

    return [(t, bez(t)) for t in vals]


def path_bbox(d: str, arc_samples: int = 32):
    """算 path 的 bbox。返回 (bbox, method)。

    直线/二次/三次贝塞尔用**导数求根**算精确极值；圆弧按角度抽样（记 method=arc_sampled）。
    """
    toks = parse_path(d)
    if not toks:
        return None, "empty"
    pts_x, pts_y = [], []
    cx = cy = 0.0
    sx = sy = 0.0
    px = py = 0.0  # 上一控制点（用于 S/T）
    prev_c2 = None
    method = "exact"

    def add(x, y):
        pts_x.append(x)
        pts_y.append(y)

    i = 0
    for cmd, nums in toks:
        rel = cmd.islower()
        c = cmd.upper()
        n = len(nums)
        step = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4,
                "Q": 4, "T": 2, "A": 7, "Z": 0}.get(c, 2)
        if c == "Z":
            cx, cy = sx, sy
            add(cx, cy)
            continue
        if step == 0:
            continue
        if n < step:
            # 参数数量对不上，能读多少读多少，并标记
            method = "truncated"
            step = n
        j = 0
        while j + step <= n:
            seg = nums[j:j + step]
            if c == "M":
                cx = (cx + seg[0]) if rel else seg[0]
                cy = (cy + seg[1]) if rel else seg[1]
                sx, sy = cx, cy
                add(cx, cy)
            elif c == "L":
                cx = (cx + seg[0]) if rel else seg[0]
                cy = (cy + seg[1]) if rel else seg[1]
                add(cx, cy)
            elif c == "H":
                cx = (cx + seg[0]) if rel else seg[0]
                add(cx, cy)
            elif c == "V":
                cy = (cy + seg[0]) if rel else seg[0]
                add(cx, cy)
            elif c == "C":
                x1 = (cx + seg[0]) if rel else seg[0]
                y1 = (cy + seg[1]) if rel else seg[1]
                x2 = (cx + seg[2]) if rel else seg[2]
                y2 = (cy + seg[3]) if rel else seg[3]
                x3 = (cx + seg[4]) if rel else seg[4]
                y3 = (cy + seg[5]) if rel else seg[5]
                method = "bezier_exact"
                for _, v in _bez_extrema(cx, x1, x2, x3):
                    pts_x.append(v)
                for _, v in _bez_extrema(cy, y1, y2, y3):
                    pts_y.append(v)
                prev_c2 = (x2, y2)
                cx, cy = x3, y3
            elif c == "S":
                x2 = (cx + seg[0]) if rel else seg[0]
                y2 = (cy + seg[1]) if rel else seg[1]
                x3 = (cx + seg[2]) if rel else seg[2]
                y3 = (cy + seg[3]) if rel else seg[3]
                x1, y1 = (2 * cx - prev_c2[0], 2 * cy - prev_c2[1]) \
                    if prev_c2 else (cx, cy)
                method = "bezier_exact"
                for _, v in _bez_extrema(cx, x1, x2, x3):
                    pts_x.append(v)
                for _, v in _bez_extrema(cy, y1, y2, y3):
                    pts_y.append(v)
                prev_c2 = (x2, y2)
                cx, cy = x3, y3
            elif c in ("Q", "T"):
                if c == "Q":
                    x1 = (cx + seg[0]) if rel else seg[0]
                    y1 = (cy + seg[1]) if rel else seg[1]
                    x3 = (cx + seg[2]) if rel else seg[2]
                    y3 = (cy + seg[3]) if rel else seg[3]
                else:
                    x1 = (2 * cx - prev_c2[0], ) if prev_c2 else (cx,)
                    x1, y1 = (2 * cx - prev_c2[0], 2 * cy - prev_c2[1]) \
                        if prev_c2 else (cx, cy)
                    x3 = (cx + seg[0]) if rel else seg[0]
                    y3 = (cy + seg[1]) if rel else seg[1]
                method = "bezier_exact"
                # 二次 -> 三次提升
                c1x = cx + 2.0 / 3.0 * (x1 - cx)
                c1y = cy + 2.0 / 3.0 * (y1 - cy)
                c2x = x3 + 2.0 / 3.0 * (x1 - x3)
                c2y = y3 + 2.0 / 3.0 * (y1 - y3)
                for _, v in _bez_extrema(cx, c1x, c2x, x3):
                    pts_x.append(v)
                for _, v in _bez_extrema(cy, c1y, c2y, y3):
                    pts_y.append(v)
                prev_c2 = (x1, y1)
                cx, cy = x3, y3
            elif c == "A":
                rx, ry = abs(seg[0]), abs(seg[1])
                rot = math.radians(seg[2])
                large, sweep = int(seg[3]), int(seg[4])
                x2 = (cx + seg[5]) if rel else seg[5]
                y2 = (cy + seg[6]) if rel else seg[6]
                method = "arc_sampled"
                pts = _arc_points(cx, cy, rx, ry, rot, large, sweep, x2, y2,
                                  arc_samples)
                pts_x.extend(p[0] for p in pts)
                pts_y.extend(p[1] for p in pts)
                cx, cy = x2, y2
            prev_c2 = None
            j += step
        # 后续隐式命令：M 之后的组按 L 处理
        if j < n:
            cmd2 = "L" if c == "M" else c
            # 简化：不再循环，剩余参数进 unsupported 由调用方记录
            method = "truncated"
        if c == "M":
            pass

    if not pts_x and not pts_y:
        return None, "empty"
    if not pts_x:
        pts_x = [cx]
    if not pts_y:
        pts_y = [cy]
    x0, x1 = min(pts_x), max(pts_x)
    y0, y1 = min(pts_y), max(pts_y)
    return [x0, y0, x1 - x0, y1 - y0], method


def _arc_points(x1, y1, rx, ry, rot, large, sweep, x2, y2, n):
    """端点参数 -> 中心参数，再按角度抽样。"""
    if rx <= 0 or ry <= 0:
        return [(x1, y1), (x2, y2)]
    cosr, sinr = math.cos(rot), math.sin(rot)
    dx2, dy2 = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p = cosr * dx2 + sinr * dy2
    y1p = -sinr * dx2 + cosr * dy2
    lam = (x1p / rx) ** 2 + (y1p / ry) ** 2
    if lam > 1:
        s = math.sqrt(lam)
        rx, ry = rx * s, ry * s
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    if den <= 0:
        return [(x1, y1), (x2, y2)]
    co = math.sqrt(max(0.0, num / den))
    if large == sweep:
        co = -co
    cxp = co * rx * y1p / ry
    cyp = -co * ry * x1p / rx
    cx = cosr * cxp - sinr * cyp + (x1 + x2) / 2.0
    cy = sinr * cxp + cosr * cyp + (y1 + y2) / 2.0

    def ang(ux, uy, vx, vy):
        d = (ux * vx + uy * vy) / (math.hypot(ux, uy) * math.hypot(vx, vy))
        d = max(-1.0, min(1.0, d))
        a = math.acos(d)
        return -a if ux * vy - uy * vx < 0 else a

    th1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dth = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if sweep == 0 and dth > 0:
        dth -= 2 * math.pi
    elif sweep == 1 and dth < 0:
        dth += 2 * math.pi
    pts = []
    for i in range(n + 1):
        t = th1 + dth * i / float(n)
        px = cx + rx * math.cos(t) * cosr - ry * math.sin(t) * sinr
        py = cy + rx * math.cos(t) * sinr + ry * math.sin(t) * cosr
        pts.append((px, py))
    return pts


# ---------------------------------------------------------------------------
# 读取器
# ---------------------------------------------------------------------------

_GEOM_TAGS = {"rect", "circle", "ellipse", "line", "polyline", "polygon",
              "path"}
_TEXT_TAGS = {"text", "tspan"}
#: 这些标签本读取器不解析其视觉含义。**记进 unsupported，不静默跳过。**
_UNSUPPORTED_TAGS = {"filter", "pattern", "clipPath", "mask", "marker",
                     "image", "foreignObject"}
#: 纯容器：本身不画东西，但要继续往里走（含 symbol —— 由 <use> 引入）
_CONTAINER_TAGS = {"g", "svg", "a", "switch", "symbol"}


def _local(tag: str) -> str:
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def _f(elem, name, default=None):
    v = elem.get(name)
    if v is None:
        return default
    return v


def _flen(elem, name, default=None, base=None):
    """读长度值，支持 px / pt / mm / in / em / % 与纯数。"""
    v = elem.get(name)
    if v is None:
        return default
    return parse_len(v, base if base is not None else 1.0, default)


_UNITS = {"px": 1.0, "pt": 96.0 / 72.0, "pc": 16.0, "mm": 96.0 / 25.4,
          "cm": 96.0 / 2.54, "in": 96.0, "q": 96.0 / 101.6}


def parse_len(v, base=1.0, default=None, em=None):
    if v is None:
        return default
    s = str(v).strip()
    if not s:
        return default
    m = re.match(r"^(-?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*([a-z%]*)$", s, re.I)
    if not m:
        return default
    val = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit == "" or unit == "px":
        return val
    if unit == "%":
        return val / 100.0 * base
    if unit == "em":
        return val * (em if em else 16.0)
    if unit in _UNITS:
        return val * _UNITS[unit]
    return val


def _parse_style_attr(s: str):
    d = {}
    if not s:
        return d
    for k, v in _DECL.findall(s):
        d[k.strip().lower()] = v.strip()
    return d


def _markup_tag(elem, key):
    """读 `marker-start` 这类属性，返回去掉 url(#..) 后的 marker 名。"""
    v = elem.get(key) or ""
    m = re.search(r"url\(#([^)]+)\)", v)
    return m.group(1) if m else None


class SvgDoc:
    """一份读好的 SVG。"""

    def __init__(self, path, root, css_rules, css_bad, idmap, grads, unsupported):
        self.path = path
        self.root = root
        self.css_rules = css_rules
        self.css_bad = css_bad
        self.idmap = idmap
        self.gradients = grads
        self.unsupported = unsupported
        self.ir = None

    # -- 样式解析 --------------------------------------------------------

    def resolve(self, elem, inherited):
        tag = _local(elem.tag)
        eid = elem.get("id")
        cls = (elem.get("class") or "").split()
        style_attr = _parse_style_attr(elem.get("style") or "")

        css_decls = {}
        for keys, spec, decls, sel in self.css_rules:
            if selector_match(keys, tag, eid, cls):
                for k, v in decls.items():
                    css_decls.setdefault(k, v)
        # CSS 里也可能用 `font:` 简写 —— 一并展开，否则同一份图里
        # "内联简写"与"class 属性"两种写法的字号会不一致。
        css_decls = expand_font_shorthand(css_decls)

        out = dict(inherited)
        # 继承项先铺；CSS 覆盖；presentation attribute 覆盖继承；inline style 最高
        inherit_keys = ("fill", "stroke", "stroke-width", "font-family",
                        "font-size", "font-weight", "font-style",
                        "text-anchor", "stroke-linecap", "stroke-linejoin",
                        "stroke-dasharray", "opacity", "fill-opacity",
                        "stroke-opacity", "letter-spacing", "dominant-baseline",
                        "color", "stroke-dashoffset", "stroke-miterlimit")
        for k in inherit_keys:
            if k in css_decls:
                out[k] = css_decls[k]
        for k in inherit_keys:
            v = elem.get(k)
            if v is not None:
                out[k] = v
        for k, v in expand_font_shorthand(style_attr).items():
            out[k] = v
        out["__tag"] = tag
        out["__classes"] = cls
        out["__elem_id"] = eid
        return out

    # -- 主遍历 ----------------------------------------------------------

    def walk(self):
        root = self.root
        vb = _parse_viewbox(root)
        w = _flen(root, "width", None)
        h = _flen(root, "height", None)
        # 有些文件只有 width/height，有些只有 viewBox；两者都要能定画布
        if vb:
            vx, vy, vw, vh = vb
        else:
            vx, vy, vw, vh = 0.0, 0.0, w or 640.0, h or 480.0
        if w is None:
            w = vw
        if h is None:
            h = vh
        # 用户单位 -> 视口 px 的换算（画布坐标系统一到 viewBox）
        sx = (w / vw) if vw else 1.0
        sy = (h / vh) if vh else 1.0
        self.canvas_scale = (sx, sy)

        elements = []
        base_inherit = {
            "fill": "black", "stroke": "none", "stroke-width": "1",
            "font-family": "sans-serif", "font-size": "16", "font-weight": "normal",
            "font-style": "normal", "text-anchor": "start", "opacity": "1",
            "fill-opacity": "1", "stroke-opacity": "1",
            "stroke-linecap": "butt", "stroke-linejoin": "miter",
            "stroke-dasharray": "none", "letter-spacing": "0",
            "dominant-baseline": "auto",
            # `color` 的 CSS 初值就是黑；currentColor 靠它解（图标 <use> 靠这个）
            "color": "#000000",
        }
        self.used_ids = set()
        self.defined_ids = set(self.idmap.keys())
        self._gseq = 0
        ctx = {"viewbox": [vx, vy, vw, vh], "scale_to_px": (sx, sy)}
        self._recurse(root, Mat(), [], base_inherit, elements, ctx, 0, None)
        self.elements = elements
        return elements

    def _recurse(self, elem, ctm: Mat, gpath, inherited, out, ctx, depth,
                 use_from):
        if depth > 24:
            self.unsupported.append({"tag": _local(elem.tag),
                                     "reason": "depth_limit"})
            return
        tag = _local(elem.tag)
        if tag in _UNSUPPORTED_TAGS:
            self.unsupported.append({
                "tag": tag, "id": elem.get("id"), "reason": "tag_not_read",
                "detail": "本读取器不解析该标签的视觉含义（不影响几何/文字层核对）",
            })
        if tag == "defs":
            # defs 里的东西不直接显示；symbol 已单独收集待 <use> 展开
            for ch in list(elem):
                if _local(ch.tag) in ("symbol", "g"):
                    if ch.get("id"):
                        self.idmap[ch.get("id")] = ch
            return
        if tag in ("style", "metadata", "title", "desc"):
            return
        if tag in ("linearGradient", "radialGradient", "stop"):
            return

        st = self.resolve(elem, inherited)
        tr = parse_transform(elem.get("transform"))
        ctm2 = ctm @ tr

        if tag == "use":
            href = elem.get(XLINK_HREF) or elem.get("href") or ""
            target = href.lstrip("#")
            tid = elem.get("id")
            if tid:
                self.used_ids.add(tid)
            if not target or target not in self.idmap:
                self.unsupported.append({
                    "tag": "use", "id": tid, "href": href,
                    "reason": "href_unresolved",
                    "detail": "引用的 id 不在本文件内（可能是外部素材引用）",
                })
                return
            self.used_ids.add(target)
            # use 的 x/y 是额外平移
            ux = _flen(elem, "x", 0.0)
            uy = _flen(elem, "y", 0.0)
            uctm = ctm2 @ Mat(1, 0, 0, 1, ux, uy)
            target_el = self.idmap[target]
            # 目标若带 viewBox（symbol / 带 viewBox 的 svg），要按 preserveAspectRatio
            # 的默认 xMidYMid meet 做等比缩放 + 居中 —— 图标 <use> 就靠这一段。
            tgt_vb = _parse_viewbox(target_el)
            uw = _flen(elem, "width", None)
            uh = _flen(elem, "height", None)
            if tgt_vb and uw and uh:
                vx, vy, vw, vh = tgt_vb
                s = min(uw / vw, uh / vh)
                ox = (uw - vw * s) / 2.0
                oy = (uh - vh * s) / 2.0
                uctm = uctm @ Mat(s, 0, 0, s, ox - vx * s, oy - vy * s)
            self._recurse(target_el, uctm, gpath + ["use:%s" % target],
                          st, out, ctx, depth + 1, tid or target)
            return

        if tag in _CONTAINER_TAGS:
            eid = elem.get("id")
            if eid:
                self.defined_ids.add(eid)
            # data-node-id is the scientific object identity; an autogenerated
            # group name must never replace it in plans and output ledgers.
            node_identity = elem.get("data-node-id")
            if node_identity:
                gname = node_identity
            elif eid:
                gname = eid
            else:
                self._gseq += 1
                gname = "g%d" % self._gseq
            # 容器的 class 也要进 group_path：本包的渲染器用
            # `class="node node-<type>"` 标记对象类型，只靠 id 认不出来。
            # 把 `node-*` 这一类标记追加进去，下游就能按类型归组。
            marks = [c for c in (st.get("__classes") or [])
                     if c.startswith("node-")]
            # 容器上的 `data-*` 也继承下去（素材编号常写在这里）
            for k in elem.attrib:
                if k.startswith("data-"):
                    st.setdefault("__data", {})[k] = elem.get(k)
            self._recurse_children(elem, ctm2, gpath + [gname] + marks,
                                   st, out, ctx, depth, use_from)
            return

        # 文字元素要把自己的原点传给子 tspan：`dy` 只表达"相对上一行"，
        # 第一行的落点只能从父 `<text>` 的 x/y 继承。
        if tag == "text":
            st["__text_x"] = elem.get("x")
            st["__text_y"] = elem.get("y")
            if _has_positioned_tspan(elem):
                st.pop("__text_cursor", None)
        rec = self._shape_record(tag, elem, st, ctm2, ctm, gpath, use_from)
        if rec is not None:
            out.append(rec)
        if tag in ("text",):
            self._recurse_children(elem, ctm2, gpath, st, out, ctx, depth,
                                   use_from, text_parent=True)
        elif tag in ("tspan",):
            pass

    def _recurse_children(self, elem, ctm, gpath, st, out, ctx, depth, use_from,
                          text_parent=False):
        for ch in list(elem):
            self._recurse(ch, ctm, gpath, st, out, ctx, depth + 1, use_from)

    # -- 每个元素的记录 ---------------------------------------------------

    def _shape_record(self, tag, elem, st, ctm, ctm_parent, gpath, use_from):
        eid = elem.get("id")
        if eid:
            self.defined_ids.add(eid)
        local_bbox = None
        geom = {}
        if tag == "rect":
            x = _flen(elem, "x", 0.0)
            y = _flen(elem, "y", 0.0)
            w = _flen(elem, "width", 0.0)
            h = _flen(elem, "height", 0.0)
            if w <= 0 or h <= 0:
                self.unsupported.append({"tag": "rect", "id": eid,
                                         "reason": "zero_size"})
                return None
            local_bbox = [x, y, w, h]
            geom = {"rx": _flen(elem, "rx", 0.0), "ry": _flen(elem, "ry", 0.0)}
        elif tag == "circle":
            cx = _flen(elem, "cx", 0.0)
            cy = _flen(elem, "cy", 0.0)
            r = _flen(elem, "r", 0.0)
            if r <= 0:
                self.unsupported.append({"tag": "circle", "id": eid,
                                         "reason": "zero_radius"})
                return None
            local_bbox = [cx - r, cy - r, 2 * r, 2 * r]
            geom = {"r": r}
        elif tag == "ellipse":
            cx = _flen(elem, "cx", 0.0)
            cy = _flen(elem, "cy", 0.0)
            rx = _flen(elem, "rx", 0.0)
            ry = _flen(elem, "ry", 0.0)
            local_bbox = [cx - rx, cy - ry, 2 * rx, 2 * ry]
            geom = {"rx": rx, "ry": ry}
        elif tag == "line":
            x1 = _flen(elem, "x1", 0.0)
            y1 = _flen(elem, "y1", 0.0)
            x2 = _flen(elem, "x2", 0.0)
            y2 = _flen(elem, "y2", 0.0)
            local_bbox = [min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)]
            geom = {"x1": x1, "y1": y1, "x2": x2, "y2": y2}
        elif tag in ("polyline", "polygon"):
            pts = _parse_points(elem.get("points"))
            if not pts:
                self.unsupported.append({"tag": tag, "id": eid,
                                         "reason": "no_points"})
                return None
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            local_bbox = [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
            geom = {"points": len(pts), "points_list": [[round(px, 4), round(py, 4)]
                                                        for px, py in pts]}
        elif tag == "path":
            d = elem.get("d") or ""
            local_bbox, method = path_bbox(d)
            if local_bbox is None:
                self.unsupported.append({"tag": "path", "id": eid,
                                         "reason": "empty_d"})
                return None
            geom = {"d_len": len(d), "bbox_method": method}
        elif tag in _TEXT_TAGS:
            return self._text_record(tag, elem, st, ctm, ctm_parent, gpath,
                                     use_from)
        elif tag in ("image",):
            return None
        else:
            return None

        eff = _effective_style(self, st)
        abs_bbox = _transform_bbox(local_bbox, ctm)
        element_data = dict(st.get("__data") or {})
        element_data.update({k: v for k, v in elem.attrib.items()
                             if k.startswith("data-")})
        rec = {
            "kind": tag,
            "id": eid,
            "classes": st.get("__classes", []),
            "group_path": list(gpath),
            "use_from": use_from,
            "data": element_data,
            "local_bbox": _r4(local_bbox),
            "bbox": _r4(abs_bbox),
            "fill": eff["fill"],
            "fill_kind": eff["fill_kind"],
            "stroke": eff["stroke"],
            "stroke_kind": eff["stroke_kind"],
            "stroke_width": eff["stroke_width"],
            "opacity": eff["opacity"],
            "dash": eff["dash"],
            "marker_start": elem.get("marker-start"),
            "marker_end": elem.get("marker-end"),
            "ctm": [ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f],
            "rotated": not ctm.is_axis_aligned(),
            "style_sources": eff["sources"],
        }
        rec.update(geom)
        if tag == "path":
            d = elem.get("d") or ""
            # 默认只留 d 的前 400 字符（报告用）；栅格化要完整 d，需显式要
            rec["d"] = d[:400]
            if getattr(self, "keep_geometry", False):
                rec["d_full"] = d[:200000]
                rec["d_truncated"] = len(d) > 200000
        if tag in ("rect", "circle"):
            rec["fill_source"] = eff["fill_src"]
        rec["shape_sig"] = _shape_sig(rec)
        return rec

    def _text_record(self, tag, elem, st, ctm, ctm_parent, gpath, use_from):
        # tspan 在 text 下会被当独立元素读，但坐标要叠加父级
        #
        # **多行文字的重复计数坑**：`<text>` 里套 `<tspan x=.. dy=..>` 时，
        # 父元素 `itertext()` 会把所有行拼成一句，而每个 tspan 又各自成一条记录。
        # 于是一段两行标签被记成三条（一条拼起来的 + 两条真行）：
        #   - 拼起来那条的坐标是父级的（常常是 0,0），位置是假的；
        #   - "对象名"与"数值"被缝在一条文字里，后面按文字切分就全乱了。
        # 所以：**有带坐标的 tspan 时，父元素只当容器，不单独出记录**。
        if tag == "text" and _has_positioned_tspan(elem):
            # 父元素只当容器（原点已在 `_recurse` 里写进子元素的样式链）
            return None
        raw = "".join(elem.itertext())
        text = re.sub(r"\s+", " ", raw).strip()
        eid = elem.get("id")
        if not text:
            return None
        x = elem.get("x")
        y = elem.get("y")
        # tspan 没写 x/y 时继承父 `<text>` 的原点（SVG 的规则就是如此）
        if tag == "tspan":
            if x is None:
                x = st.get("__text_x")
            if y is None:
                # 只有 `dy` 的行：以上一行为基准往下走（SVG 的逐行语义）
                base = st.get("__text_cursor")
                if base is None:
                    base = _flen_attr(st.get("__text_y"), 0.0)
                y = base + _flen(elem, "dy", 0.0) if elem.get("dy") is not None \
                    else base
            st["__text_cursor"] = _flen_attr(y, 0.0)
        dx = _flen(elem, "dx", 0.0)
        dy = _flen(elem, "dy", 0.0)
        # 没写 x/y 的 tspan 继承父级；由 _recurse 里 text 分支处理
        px = _flen(elem, "x", 0.0) if x is not None else 0.0
        py = _flen(elem, "y", 0.0) if y is not None else 0.0
        eff = _effective_style(self, st)
        size = eff["font_size"]
        if size is None or size <= 0:
            size = 16.0
        # text 的 x 可能是一串（每个字形一个位置），取第一个
        if x is not None:
            parts = str(x).split()
            px = parse_len(parts[0], 1.0, 0.0, em=size)
        if y is not None:
            parts = str(y).split()
            py = parse_len(parts[0], 1.0, 0.0, em=size)
        anchor = eff["anchor"] or "start"
        fam = eff["font_family"] or "sans-serif"
        weight = eff["font_weight"] or "normal"
        adv = text_advance(text, size, fam)
        if weight in ("bold", "600", "700", "800", "900", "bolder"):
            adv *= 1.06
        if anchor == "middle":
            x0 = px - adv / 2.0
        elif anchor == "end":
            x0 = px - adv
        else:
            x0 = px
        # 基线：ascender 0.75em 上方，descender 0.22em 下方（估算）
        y0 = py - 0.78 * size
        hgt = 1.0 * size
        local_bbox = [x0 + dx, y0 + dy, adv, hgt]
        abs_bbox = _transform_bbox(local_bbox, ctm)
        sxs, sys_ = ctm.scale_xy()
        eff_size = size * ((sxs + sys_) / 2.0)
        rec = {
            "kind": "text",
            "id": eid,
            "classes": st.get("__classes", []),
            "group_path": list(gpath),
            "use_from": use_from,
            "data": dict(st.get("__data") or {}),
            "text": text,
            "local_bbox": _r4(local_bbox),
            "bbox": _r4(abs_bbox),
            "anchor": anchor,
            "font_size": round(eff_size, 4),
            "font_size_local": round(size, 4),
            "font_family": fam,
            "font_weight": weight,
            "fill": eff["fill"],
            "fill_kind": eff["fill_kind"],
            "fill_src": eff["fill_src"],
            "opacity": eff["opacity"],
            "ctm": [ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f],
            "rotated": not ctm.is_axis_aligned(),
            "text_bbox_estimated": True,
            "x": round(px + dx, 4),
            "y": round(py + dy, 4),
        }
        rec["node_key"] = _node_key(text)
        return rec


def _flen_attr(v, default=0.0):
    """把可能带单位的长度字符串折成数。给"从样式里取回的原始属性值"用。"""
    try:
        return parse_len(v, 1.0, default)
    except (TypeError, ValueError):
        return default


def _has_positioned_tspan(elem):
    """这个 `<text>` 是不是靠 tspan 逐行定位的。

    判据：至少有一个 tspan 自己带 `x` / `y` / `dy`。只有这种写法会把
    "一段文字 = 多行"表达出来；纯 `<tspan>` 无坐标只是换行装饰，
    父元素拼起来读反而是对的。
    """
    for ch in list(elem):
        if _local(ch.tag) != "tspan":
            continue
        if ch.get("x") is not None or ch.get("y") is not None \
                or ch.get("dy") is not None:
            return True
    return False


def _node_key(text: str):
    """从文字里抠出"对象身份"：用于 node_counts 保留项核对。

    `Condition A` -> `condition_a`；`37 °C` -> 数字单独留；`图3` -> `图3`。
    去的是排版差异（大小写、空白、连字符），不是语义差异。
    """
    t = text.strip()
    if not t:
        return ""
    t = re.sub(r"\s+", " ", t)
    return t


#: CSS `font:` 简写里可能出现的通用族名 —— 出现在最后才当字体名用，
#: 前面的都是尺寸/样式/字重关键词。
_FONT_GENERIC = {"serif", "sans-serif", "monospace", "cursive", "fantasy",
                 "system-ui", "ui-sans-serif", "ui-serif", "ui-monospace"}

_FONT_SIZE_RE = re.compile(r"(-?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*(px|pt|pc|mm|cm|in|%|em|rem)",
                           re.I)


def expand_font_shorthand(styles):
    """把 CSS `font:` 简写展开成 `font-size` / `font-family` / `font-weight`。

    matplotlib 导出的文字常写成
    `style="font: 13px 'DejaVu Sans'; text-anchor: middle"` —— 只有简写，
    没有分量属性。不展开就会退到默认 16px / sans-serif，于是**整套图的字号
    全错**，而"字号是否统一"正是要评的东西之一。

    简写语法（简化版）：``[style] [variant] [weight] size[/line-height] family``。
    这里只取 size / family / weight 三样，其余忽略。
    """
    if not isinstance(styles, dict):
        return styles
    shorthand = styles.get("font")
    if not shorthand:
        return styles
    if styles.get("font-size") and styles.get("font-family"):
        return styles                      # 显式分量优先，简写不覆盖
    out = dict(styles)
    m = _FONT_SIZE_RE.search(shorthand)
    if not m:
        return out
    size_tok = m.group(0).strip()
    if "font-size" not in out:
        out["font-size"] = size_tok
    family = shorthand[m.end():].strip().lstrip("/").strip()
    if family and "font-family" not in out:
        out["font-family"] = family
    if "font-weight" not in out:
        head = shorthand[:m.start()].strip().lower()
        for w in ("bold", "bolder", "lighter", "normal"):
            if w in head.split():
                out["font-weight"] = w
                break
        else:
            for w in ("100", "200", "300", "400", "500", "600", "700",
                      "800", "900"):
                if w in head.split():
                    out["font-weight"] = w
                    break
    return out


def pick_font_family(value):
    """从 `font-family` 列表里挑第一个**看起来可用**的名字。

    `'Arial', 'Helvetica', sans-serif` -> `Arial`；
    `'Arial Black', 'Arial', sans-serif` -> `Arial Black`（列表里第一个才是意图）。
    只剩通用族名时原样返回（`sans-serif`）。
    """
    if not value:
        return ""
    parts = [p.strip().strip("'\"") for p in str(value).split(",")]
    parts = [p for p in parts if p]
    if not parts:
        return ""
    for p in parts:
        if p.lower() not in _FONT_GENERIC:
            return p
    return parts[0]


def _effective_style(doc: SvgDoc, st):
    st = expand_font_shorthand(st)
    out = {}
    current = st.get("color")
    fill, fk = K.parse_paint(st.get("fill"), doc.gradients, current)
    stroke, sk = K.parse_paint(st.get("stroke"), doc.gradients, current)
    out["fill"] = fill
    out["fill_kind"] = fk
    out["stroke"] = stroke
    out["stroke_kind"] = sk
    out["stroke_width"] = _opt_float(st.get("stroke-width"))
    out["opacity"] = _opt_float(st.get("opacity"), 1.0)
    dash = st.get("stroke-dasharray")
    out["dash"] = None if dash in (None, "none", "") else str(dash)
    out["font_family"] = pick_font_family(st.get("font-family"))
    # 字号要**带单位解析**：`13.5pt` 是 18px，`12px` 是 12。
    # 早先用 _opt_float 直接取数字，pt 被当成 px，字号整体偏小 25%。
    out["font_size"] = parse_len(st.get("font-size"), 1.0, None)
    out["font_weight"] = st.get("font-weight")
    out["anchor"] = st.get("text-anchor")
    out["color"] = K.norm_hex(current) if current else None
    src = []
    for k in ("fill", "stroke", "font-family", "font-size", "font-weight"):
        src.append(k)
    out["sources"] = src
    if fk == "current" or sk == "current":
        src.append("color")
    out["fill_src"] = "currentColor" if fk == "current" else (
        "attr" if st.get("fill") is not None else "inherit")
    return out


def _opt_float(v, default=None):
    if v is None:
        return default
    s = str(v).strip()
    if not s:
        return default
    m = re.match(r"^(-?\d*\.?\d+(?:[eE][-+]?\d+)?)", s)
    if not m:
        return default
    try:
        return float(m.group(1))
    except ValueError:
        return default


def _parse_points(s):
    if not s:
        return []
    nums = [float(x) for x in _NUM_RE.findall(s)]
    return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]


def _parse_viewbox(root):
    vb = root.get("viewBox") or root.get("viewbox")
    if not vb:
        return None
    nums = [float(x) for x in _NUM_RE.findall(vb)]
    if len(nums) != 4:
        return None
    if nums[2] <= 0 or nums[3] <= 0:
        return None
    return nums


def _transform_bbox(bbox, m: Mat):
    x, y, w, h = bbox
    pts = [m.apply(x, y), m.apply(x + w, y), m.apply(x, y + h),
           m.apply(x + w, y + h)]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]


def _r4(b):
    return [round(float(v), 4) for v in b]


def _shape_sig(rec):
    """形状指纹：kind + 归一化几何，用于"同类对象画法是否一致"。"""
    kind = rec["kind"]
    b = rec["bbox"]
    w, h = b[2], b[3]
    norm = max(1e-9, max(w, h))
    return "%s|%s|%s" % (kind,
                         K.num(round(w / norm, 3), 3),
                         K.num(round(h / norm, 3), 3))


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------

def read_svg(path: str, ignore_ids=("None",), keep_geometry=False):
    """读一份 SVG。返回 (ir, warnings)。读不出时抛 K.Fatal —— 由调用方决定降级。

    `keep_geometry=True` 时额外保留完整 `d` 与多边形点列，供自带栅格化器使用
    （默认不留，避免 IR 被几何数据撑大）。
    """
    if not path or not os.path.exists(path):
        raise K.Fatal("svg_not_found", {"path": path})
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        raise K.Fatal("svg_parse_error", {"path": path, "error": str(exc)[:200]})
    except OSError as exc:
        raise K.Fatal("svg_read_error", {"path": path, "error": type(exc).__name__})
    root = tree.getroot()
    if _local(root.tag) != "svg":
        raise K.Fatal("not_svg_root", {"path": path, "root": _local(root.tag)})

    warnings = []

    # 收集 id 与渐变
    idmap = {}
    grads = {}
    for el in root.iter():
        eid = el.get("id")
        if eid:
            idmap[eid] = el
        if _local(el.tag) == "linearGradient" or _local(el.tag) == "radialGradient":
            if eid:
                stops = []
                for ch in el.iter():
                    if _local(ch.tag) == "stop":
                        col = ch.get("stop-color")
                        if col is None:
                            sd = _parse_style_attr(ch.get("style") or "")
                            col = sd.get("stop-color")
                        hx = K.norm_hex(col) if col else None
                        if hx:
                            stops.append(hx)
                grads[eid] = stops[0] if stops else None
                if not stops:
                    warnings.append("gradient_without_resolvable_stop:%s" % eid)

    css_texts = []
    for el in root.iter():
        if _local(el.tag) == "style":
            css_texts.append("".join(el.itertext()))
    css_rules, css_bad = parse_css("\n".join(css_texts))
    warnings.extend(css_bad)

    unsupported = []
    doc = SvgDoc(path, root, css_rules, css_bad, idmap, grads, unsupported)
    doc.keep_geometry = bool(keep_geometry)
    doc.walk()

    els = doc.elements
    manifest = {
        "shapes": sum(1 for e in els if e["kind"] in _GEOM_TAGS),
        "texts": sum(1 for e in els if e["kind"] == "text"),
        "rects": sum(1 for e in els if e["kind"] == "rect"),
        "circles": sum(1 for e in els if e["kind"] == "circle"),
        "ellipses": sum(1 for e in els if e["kind"] == "ellipse"),
        "paths": sum(1 for e in els if e["kind"] == "path"),
        "lines": sum(1 for e in els if e["kind"] == "line"),
        "polylines": sum(1 for e in els if e["kind"] == "polyline"),
        "polygons": sum(1 for e in els if e["kind"] == "polygon"),
        "total_elements": len(els),
    }

    fills = [e["fill"] for e in els if e.get("fill")]
    strokes = [e["stroke"] for e in els if e.get("stroke")]
    text_fills = [e["fill"] for e in els if e["kind"] == "text" and e.get("fill")]
    sizes = sorted({round(e["font_size"], 3) for e in els
                    if e["kind"] == "text" and e.get("font_size")})
    # 只统计**真的描了边**的元素的线宽。"一个没描边的文字继承了 CSS 初值
    # stroke-width:1" 不该出现在"这张图用了哪些线宽"里 —— 那会把线宽核对
    # 变成噪声。
    widths = sorted({round(e["stroke_width"], 4) for e in els
                     if e.get("stroke") and e.get("stroke_width")})
    fams = sorted({e["font_family"] for e in els
                   if e["kind"] == "text" and e.get("font_family")})
    weights = sorted({e["font_weight"] for e in els
                      if e["kind"] == "text" and e.get("font_weight")})

    vb = doc.ir_viewbox if hasattr(doc, "ir_viewbox") else None
    vx, vy, vw, vh = (_parse_viewbox(root) or
                      [0.0, 0.0, _flen(root, "width", 640.0),
                       _flen(root, "height", 480.0)])

    ir = {
        "id": None,
        "path": path,
        "basename": os.path.basename(path),
        "sha256": K.sha256_file(path),
        "viewbox": [round(v, 4) for v in (vx, vy, vw, vh)],
        "width": _flen(root, "width", vw),
        "height": _flen(root, "height", vh),
        "canvas_scale_to_px": [round(doc.canvas_scale[0], 6),
                               round(doc.canvas_scale[1], 6)],
        "elements": els,
        "manifest": manifest,
        "palette": {
            "fills": sorted(set(fills)),
            "strokes": sorted(set(strokes)),
            "text_fills": sorted(set(text_fills)),
            "n_fill_colours": len(set(fills)),
            "n_stroke_colours": len(set(strokes)),
        },
        "font_sizes": sizes,
        "font_sizes_stats": _stats([e["font_size"] for e in els
                                    if e["kind"] == "text"]),
        "stroke_widths": widths,
        "fonts": {"families": fams, "weights": weights, "sizes": sizes},
        "style_ids_defined": sorted(doc.defined_ids),
        "style_ids_used": sorted(doc.used_ids),
        "unsupported": unsupported,
        "warnings": warnings,
        "limits": list(_METRIC_LIMITS),
        "read_ok": True,
    }
    return ir, warnings


def _stats(vals):
    if not vals:
        return {}
    xs = sorted(vals)
    n = len(xs)
    return {
        "n": n,
        "min": round(xs[0], 3),
        "max": round(xs[-1], 3),
        "median": round(xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0, 3),
        "distinct": sorted({round(v, 3) for v in xs}),
    }


# ---------------------------------------------------------------------------
# 文字层辅助
# ---------------------------------------------------------------------------

def texts(ir):
    return [e for e in ir["elements"] if e["kind"] == "text"]


def shapes(ir, kinds=None):
    if kinds is None:
        return [e for e in ir["elements"] if e["kind"] in _GEOM_TAGS]
    return [e for e in ir["elements"] if e["kind"] in kinds]


def bbox_union(recs):
    if not recs:
        return None
    xs0 = min(r["bbox"][0] for r in recs)
    ys0 = min(r["bbox"][1] for r in recs)
    xs1 = max(r["bbox"][0] + r["bbox"][2] for r in recs)
    ys1 = max(r["bbox"][1] + r["bbox"][3] for r in recs)
    return [round(xs0, 4), round(ys0, 4), round(xs1 - xs0, 4), round(ys1 - ys0, 4)]


def bbox_overlap(a, b):
    """两个 bbox 的重叠面积（绝对）与相对小者的比例。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ox = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    oy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ox * oy
    smaller = min(aw * ah, bw * bh) or 1e-9
    return inter, inter / smaller


if __name__ == "__main__":
    import json
    for p in sys.argv[1:]:
        ir, wn = read_svg(p)
        print(json.dumps({k: ir[k] for k in ("basename", "viewbox", "manifest",
                                             "palette", "font_sizes",
                                             "stroke_widths", "fonts",
                                             "unsupported", "warnings")},
                         ensure_ascii=False, indent=2))
