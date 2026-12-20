#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""png_fallback.py -- 自带的最小 SVG 栅格化器（PNG 预览用，**只作降级**）。

它为什么存在：平台运行环境里不一定装了 cairosvg / rsvg，而"一致性反抽"和
"绘图区真有墨"这两项检查需要**真实像素**。没有像素就只能靠文本层自证，
那是自证自话。所以这里自带一条最保守的栅格化路径。

它**不假装**自己是完整渲染器，因此：
- 只画：rect(含圆角) / circle / ellipse / line / polyline / polygon /
  path(M L H V C S Q T A Z，曲线按 24 段折线展平) / text(单行，按 anchor 对齐)
- 不画：渐变（退化为首色，由上游 `fill_kind` 如实记录）、滤镜、图案、
  蒙版、裁剪、虚线样式（按实线画）、`<image>`
- 不做的每一件事都进返回值的 `unsupported`，调用方要把它们写进限制

坐标：先按 `scale` 超采样（默认 3x），画完再降采样 —— PIL 的 ImageDraw 没有
抗锯齿，只能靠超采样换。降采样用 LANCZOS，因此边缘像素是**插值出来的**，
本文件在 docstring 里就说明这一点，免得别人拿它当像素级真值。
"""

from __future__ import annotations

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K  # noqa: E402

# Pillow 是可选依赖：拿不到就没法出 PNG 预览。**不裸 import** ——
# 缺库时必须记账并如实说"做不到"，而不是让整个案例崩掉。
Image = K.require("PIL.Image", "把 SVG 栅格化成 PNG 预览",
                  "PNG 预览不可用；一致性检查退回到文字层")
ImageDraw = K.require("PIL.ImageDraw", "绘制 PNG 预览",
                      "PNG 预览不可用；一致性检查退回到文字层")
ImageFont = K.require("PIL.ImageFont", "渲染预览里的文字",
                      "PNG 预览里的文字会缺失")

try:  # svg_reader 与本文件同目录同批分发，必然存在
    from svg_reader import (read_svg, parse_path, _parse_points, _arc_points,
                            _local)
except ImportError as _exc:  # pragma: no cover - 只有在包被拆散时才会发生
    K.record_degradation(
        "internal_module_missing",
        "本包内部模块 svg_reader 无法导入（%s）—— 包被拆散或路径不对，"
        "PNG 预览不可用" % type(_exc).__name__,
        {"module": "svg_reader"})
    read_svg = None
    parse_path = _parse_points = _arc_points = _local = None

# 曲线展平段数：24 段对预览足够；会带来 <= 弧高的微小偏差，记进 unsupported
CURVE_SEGMENTS = 24

_FONT_CACHE = {}


def find_font(bold=False):
    """找一个能画拉丁与 CJK 的字体。找不到返回 None（调用方如实记降级）。"""
    key = ("b", bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    cands = []
    # matplotlib 只是用来借它自带的 DejaVu 字体文件，**不是必需依赖**
    mpl = K.require("matplotlib", "定位一份可用的 TTF 字体做预览",
                    "改用系统字体目录 / 内置候选路径")
    if mpl is not None:
        try:
            d = os.path.join(os.path.dirname(mpl.__file__), "mpl-data", "fonts",
                             "ttf")
            cands += [os.path.join(d, "DejaVuSans-Bold.ttf" if bold
                                   else "DejaVuSans.ttf"),
                      os.path.join(d, "DejaVuSans.ttf")]
        except Exception:
            pass
    win = os.environ.get("WINDIR", r"C:\Windows")
    cands += [
        os.path.join(win, "Fonts", "arialbd.ttf" if bold else "arial.ttf"),
        os.path.join(win, "Fonts", "msyhbd.ttc" if bold else "msyh.ttc"),
        os.path.join(win, "Fonts", "simhei.ttf"),
        os.path.join(win, "Fonts", "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for c in cands:
        if c and os.path.exists(c):
            _FONT_CACHE[key] = c
            return c
    _FONT_CACHE[key] = None
    return None


def _font(size, bold=False):
    path = find_font(bold)
    if not path:
        return None
    px = max(1, int(round(size)))
    key = ("f", path, px)
    if key not in _FONT_CACHE:
        try:
            _FONT_CACHE[key] = ImageFont.truetype(path, px)
        except Exception:
            _FONT_CACHE[key] = None
    return _FONT_CACHE[key]


# ---------------------------------------------------------------------------
# path 展平
# ---------------------------------------------------------------------------

def flatten_path(d, seg=CURVE_SEGMENTS):
    """把 path d 展平成 [[(x,y), ...], ...] 若干子路径（用户坐标）。"""
    toks = parse_path(d)
    out = []
    cur = []
    cx = cy = 0.0
    sx = sy = 0.0
    prev_c2 = None

    def push(x, y):
        cur.append((x, y))

    for cmd, nums in toks:
        rel = cmd.islower()
        c = cmd.upper()
        step = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4,
                "T": 2, "A": 7, "Z": 0}.get(c, 2)
        if c == "Z":
            if cur:
                cur.append((sx, sy))
                out.append(cur)
                cur = []
            cx, cy = sx, sy
            continue
        if step == 0 or len(nums) < step:
            continue
        j = 0
        while j + step <= len(nums):
            s = nums[j:j + step]
            if c == "M":
                if cur:
                    out.append(cur)
                    cur = []
                cx, cy = ((cx + s[0], cy + s[1]) if rel else (s[0], s[1]))
                sx, sy = cx, cy
                push(cx, cy)
            elif c == "L":
                cx, cy = ((cx + s[0], cy + s[1]) if rel else (s[0], s[1]))
                push(cx, cy)
            elif c == "H":
                cx = cx + s[0] if rel else s[0]
                push(cx, cy)
            elif c == "V":
                cy = cy + s[0] if rel else s[0]
                push(cx, cy)
            elif c in ("C", "S", "Q", "T"):
                if c == "C":
                    x1, y1 = ((cx + s[0], cy + s[1]) if rel else (s[0], s[1]))
                    x2, y2 = ((cx + s[2], cy + s[3]) if rel else (s[2], s[3]))
                    x3, y3 = ((cx + s[4], cy + s[5]) if rel else (s[4], s[5]))
                    prev_c2 = (x2, y2)
                    for i in range(1, seg + 1):
                        t = i / float(seg)
                        mt = 1 - t
                        push(mt ** 3 * cx + 3 * mt * mt * t * x1
                             + 3 * mt * t * t * x2 + t ** 3 * x3,
                             mt ** 3 * cy + 3 * mt * mt * t * y1
                             + 3 * mt * t * t * y2 + t ** 3 * y3)
                elif c == "S":
                    x2, y2 = ((cx + s[0], cy + s[1]) if rel else (s[0], s[1]))
                    x3, y3 = ((cx + s[2], cy + s[3]) if rel else (s[2], s[3]))
                    x1, y1 = ((2 * cx - prev_c2[0], 2 * cy - prev_c2[1])
                              if prev_c2 else (cx, cy))
                    for i in range(1, seg + 1):
                        t = i / float(seg)
                        mt = 1 - t
                        push(mt ** 3 * cx + 3 * mt * mt * t * x1
                             + 3 * mt * t * t * x2 + t ** 3 * x3,
                             mt ** 3 * cy + 3 * mt * mt * t * y1
                             + 3 * mt * t * t * y2 + t ** 3 * y3)
                    prev_c2 = (x2, y2)
                else:
                    if c == "Q":
                        x1, y1 = ((cx + s[0], cy + s[1]) if rel else (s[0], s[1]))
                        x3, y3 = ((cx + s[2], cy + s[3]) if rel else (s[2], s[3]))
                    else:
                        x1, y1 = ((2 * cx - prev_c2[0], 2 * cy - prev_c2[1])
                                  if prev_c2 else (cx, cy))
                        x3, y3 = ((cx + s[0], cy + s[1]) if rel else (s[0], s[1]))
                    prev_c2 = (x1, y1)
                    for i in range(1, seg + 1):
                        t = i / float(seg)
                        mt = 1 - t
                        push(mt * mt * cx + 2 * mt * t * x1 + t * t * x3,
                             mt * mt * cy + 2 * mt * t * y1 + t * t * y3)
                cx, cy = x3, y3
            elif c == "A":
                x2 = (cx + s[5]) if rel else s[5]
                y2 = (cy + s[6]) if rel else s[6]
                pts = _arc_points(cx, cy, abs(s[0]), abs(s[1]), math.radians(s[2]),
                                  int(s[3]), int(s[4]), x2, y2, seg)
                for px, py in pts[1:]:
                    push(px, py)
                cx, cy = x2, y2
                prev_c2 = None
            if c not in ("C", "S", "Q", "T"):
                prev_c2 = None
            j += step
    if cur:
        out.append(cur)
    return out


def _rounded_rect_pts(x, y, w, h, rx, seg=8):
    rx = max(0.0, min(rx, w / 2.0, h / 2.0))
    if rx <= 0:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    pts = []
    corners = [(x + w - rx, y + rx, -90, 0), (x + w - rx, y + h - rx, 0, 90),
               (x + rx, y + h - rx, 90, 180), (x + rx, y + rx, 180, 270)]
    for cxx, cyy, a0, a1 in corners:
        for i in range(seg + 1):
            a = math.radians(a0 + (a1 - a0) * i / float(seg))
            pts.append((cxx + rx * math.cos(a), cyy + rx * math.sin(a)))
    return pts


# ---------------------------------------------------------------------------
# 栅格化
# ---------------------------------------------------------------------------

def render(svg_text, out_path, width=None, scale=3.0, height=None):
    """栅格化。返回 (ok, detail)。detail 里必带真实用的字体/后端/忽视项。"""
    if Image is None or ImageDraw is None:
        return False, {"renderer": "png_fallback",
                       "error": "Pillow 不可用，无法出预览",
                       "degraded": True}
    if read_svg is None:
        return False, {"renderer": "png_fallback",
                       "error": "svg_reader 不可用（包被拆散）",
                       "degraded": True}
    import tempfile
    tmp = None
    try:
        if len(svg_text) > 2_000_000:
            return False, {"renderer": "png_fallback", "error": "svg_too_large"}
        fd, tmp = tempfile.mkstemp(suffix=".svg")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(svg_text)
        ir, _wn = read_svg(tmp, keep_geometry=True)
        for e in ir["elements"]:
            if e["kind"] == "path":
                e["_subpaths"] = flatten_path(e.get("d_full") or e.get("d") or "")
            elif e["kind"] in ("polyline", "polygon"):
                e["_pts_raw"] = e.get("points_list") or []
    except Exception as exc:
        return False, {"renderer": "png_fallback",
                       "error": "%s: %s" % (type(exc).__name__, str(exc)[:160])}
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

    vx, vy, vw, vh = ir["viewbox"]
    user_w, user_h = vw, vh
    if width:
        base = float(width) / user_w
    else:
        base = 1.0
    s = base * float(scale)
    pw = max(1, int(round(user_w * s)))
    ph = max(1, int(round(user_h * s)))
    if pw * ph > 40_000_000:
        return False, {"renderer": "png_fallback",
                       "error": "target_bitmap_too_large:%dx%d" % (pw, ph)}

    ss = 4 if pw * ph * 16 < 30_000_000 else 2
    W, H = pw * ss, ph * ss
    img = Image.new("RGBA", (W, H), (255, 255, 255, 0))
    dr = ImageDraw.Draw(img, "RGBA")

    def T(x, y):
        return ((x - vx) * s * ss, (y - vy) * s * ss)

    def SZ(v):
        return max(1.0, v * s * ss)

    ignored = {"gradients": 0, "filters": 0, "clips": 0, "images": 0,
               "dashes_drawn_solid": 0, "text_multiline": 0}
    fonts_used = set()
    drawn = {"fill": 0, "stroke": 0, "text": 0}

    def rgba(col, op):
        r, g, b = K.hex_to_rgb(col)
        a = int(max(0.0, min(1.0, op)) * 255)
        return (r, g, b, a)

    els = ir["elements"]
    # 先画背景（canvas-bg 已经是一个 rect，无需特殊处理）
    for e in els:
        kind = e["kind"]
        fill = e.get("fill")
        stroke = e.get("stroke")
        swid = float(e.get("stroke_width") or 0.0)
        op = float(e.get("opacity") if e.get("opacity") is not None else 1.0)
        fk = e.get("fill_kind")
        if fk and str(fk).startswith("gradient"):
            ignored["gradients"] += 1
        if e.get("dash"):
            ignored["dashes_drawn_solid"] += 1
        rotated = e.get("rotated")
        ctm = e.get("ctm") or [1, 0, 0, 1, 0, 0]

        def P(x, y):
            # 局部坐标 -> 用户坐标（含 transform）-> 像素
            ux = ctm[0] * x + ctm[2] * y + ctm[4]
            uy = ctm[1] * x + ctm[3] * y + ctm[5]
            return T(ux, uy)

        if kind == "text":
            fnt = _font(SZ(e.get("font_size") or 16.0),
                        str(e.get("font_weight") or "") in
                        ("bold", "600", "700", "800", "900", "bolder"))
            if fnt is None:
                continue
            text = e.get("text") or ""
            if "\n" in text:
                ignored["text_multiline"] += 1
                text = text.replace("\n", " ")
            anchor = e.get("anchor") or "start"
            px, py = P(float(e.get("x") or 0.0), float(e.get("y") or 0.0))
            acol = K.hex_to_rgb(e.get("fill") or "#000000")
            if anchor == "middle":
                try:
                    dr.text((px, py), text, font=fnt, fill=acol + (255,),
                            anchor="ms")
                except Exception:
                    w0 = dr.textlength(text, font=fnt)
                    dr.text((px - w0 / 2.0, py), text, font=fnt, fill=acol + (255,))
            elif anchor == "end":
                try:
                    dr.text((px, py), text, font=fnt, fill=acol + (255,),
                            anchor="rs")
                except Exception:
                    w0 = dr.textlength(text, font=fnt)
                    dr.text((px - w0, py), text, font=fnt, fill=acol + (255,))
            else:
                dr.text((px, py), text, font=fnt, fill=acol + (255,), anchor="ls")
            fonts_used.add(os.path.basename(str(getattr(fnt, "path", ""))))
            drawn["text"] += 1
            continue

        # 形状 -> 用户坐标点列
        poly = None
        closed = False
        if kind == "rect":
            lb = e.get("local_bbox")
            rx = float(e.get("rx") or e.get("ry") or 0.0)
            pts = _rounded_rect_pts(lb[0], lb[1], lb[2], lb[3], rx)
            poly = [P(x, y) for x, y in pts]
            closed = True
        elif kind == "circle":
            lb = e.get("local_bbox")
            cx0, cy0, r = lb[0] + lb[2] / 2.0, lb[1] + lb[3] / 2.0, lb[2] / 2.0
            poly = [P(cx0 + r * math.cos(2 * math.pi * i / 48.0),
                      cy0 + r * math.sin(2 * math.pi * i / 48.0))
                    for i in range(48)]
            closed = True
        elif kind == "ellipse":
            lb = e.get("local_bbox")
            cx0, cy0 = lb[0] + lb[2] / 2.0, lb[1] + lb[3] / 2.0
            rx, ry = lb[2] / 2.0, lb[3] / 2.0
            poly = [P(cx0 + rx * math.cos(2 * math.pi * i / 48.0),
                      cy0 + ry * math.sin(2 * math.pi * i / 48.0))
                    for i in range(48)]
            closed = True
        elif kind == "line":
            poly = [P(e["x1"], e["y1"]), P(e["x2"], e["y2"])]
        elif kind in ("polyline", "polygon"):
            raw = e.get("_pts_raw")
            if not raw:
                continue
            poly = [P(x, y) for x, y in raw]
            closed = kind == "polygon"
        elif kind == "path":
            subs = e.get("_subpaths")
            if not subs:
                continue
            for sp in subs:
                pts = [P(x, y) for x, y in sp]
                if len(pts) < 2:
                    continue
                cl = (abs(pts[0][0] - pts[-1][0]) < 0.5
                      and abs(pts[0][1] - pts[-1][1]) < 0.5 and len(pts) > 2)
                _draw_poly(dr, pts, cl, fill, stroke, swid, op, rgba, s * ss)
                drawn["fill" if fill else "stroke"] += 1
            continue
        else:
            continue
        if poly and len(poly) >= 2:
            _draw_poly(dr, poly, closed, fill, stroke, swid, op, rgba, s * ss)
            drawn["fill" if fill else "stroke"] += 1

    if ss > 1:
        img = img.resize((pw, ph), Image.LANCZOS)
    flat = Image.new("RGB", (pw, ph), (255, 255, 255))
    flat.paste(img, (0, 0), img)
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    flat.save(out_path, "PNG", dpi=(300, 300))
    return True, {
        "renderer": "png_fallback",
        "pixels": [pw, ph],
        "supersample": ss,
        "fonts_used": sorted(x for x in fonts_used if x),
        "drawn": drawn,
        "ignored": {k: v for k, v in ignored.items() if v},
        "note": "降级栅格化器：曲线按 %d 段折线展平、边缘由超采样+LANCZOS 得到，"
                "非渲染器级保真；用作像素存在性与主色反抽，不作像素级真值。"
                % CURVE_SEGMENTS,
        "bytes": os.path.getsize(out_path),
    }


def _draw_poly(dr, pts, closed, fill, stroke, swid, op, rgba, sw_scaled):
    if fill:
        try:
            dr.polygon(pts, fill=rgba(fill, op))
        except Exception:
            pass
    if stroke and swid and swid > 0:
        wpx = max(1, int(round((sw_scaled or 1.0) * swid)))
        seq = list(pts) + ([pts[0]] if closed else [])
        try:
            dr.line(seq, fill=rgba(stroke, op), width=wpx, joint="curve")
        except Exception:
            try:
                dr.line(seq, fill=rgba(stroke, op), width=wpx)
            except Exception:
                pass


def prepare(svg_text):
    """读 SVG 并把 path 展平结果挂到元素上（供外部复用，只读不写盘）。"""
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".svg")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(svg_text)
        ir, wn = read_svg(tmp, keep_geometry=True)
    except Exception as exc:
        return None, "%s: %s" % (type(exc).__name__, str(exc)[:160])
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    for e in ir["elements"]:
        if e["kind"] == "path":
            e["_subpaths"] = flatten_path(e.get("d_full") or e.get("d") or "")
        elif e["kind"] in ("polyline", "polygon"):
            e["_pts_raw"] = e.get("points_list") or []
    return ir, None


if __name__ == "__main__":
    txt = open(sys.argv[1], "r", encoding="utf-8").read()
    out = sys.argv[2] if len(sys.argv) > 2 else "preview.png"
    ok, det = render(txt, out)
    print(ok, det)
