#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_kit.py -- 系列图统一工具包的共享层。

只放四类东西，别的不许进这里：

1. **IO**：UTF-8 文本读写、JSON 落盘（键排序、缩进 2、末尾换行）、sha256。
   统一出口是为了让"产物字节可复现"这件事只需要在一处保证。
2. **颜色**：CSS 颜色解析（命名色 / #rgb / #rrggbb / rgb() / rgba() / none / url(#grad)）、
   sRGB -> CIELAB、CIE76 色差、灰度 L*、三型色觉障碍（Viénot 1999）模拟。
   SVG 与 PNG 两侧的配色核对共用这一份数学，避免"校验器和渲染器各算一套"。
3. **问题账本 Issues**：每条带 level / code / detail / measured。
   level 只有 hard / soft / info 三种；hard 一律导致 rc=2。
   **每条必须带 measured**，空断言的检查等于没检查（这条是硬要求）。
4. **Fatal**：把"做不下去"变成一条结构化输出 + 退出码，而不是抛一坨栈。

本模块不 import 任何第三方库；只用标准库。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import time

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

#: 允许进提交包的文本扩展名（题面白名单）。
TEXT_EXT = {
    ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".tex",
    ".py", ".sh", ".js", ".svg", ".html", ".css", ".jsx", ".ts", ".tsx",
}
#: 无扩展名但合法的文件。
TEXT_NOEXT = {"LICENSE", "NOTICE", "Makefile", "Dockerfile"}

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"


class Fatal(Exception):
    """做不下去。reason 是机器可读的短代号，detail 是人看的。"""

    def __init__(self, reason: str, detail=None):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail if detail is not None else {}


def fail_out(reason: str, detail=None) -> "NoReturn":  # noqa: F821
    """打印结构化失败报告并退出 rc=2。"""
    rep = {
        "ok": False,
        "status": "blocked",
        "reason": reason,
        "detail": detail if detail is not None else {},
    }
    sys.stdout.write(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True))
    sys.stdout.write("\n")
    raise SystemExit(2)


def emit(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))
    sys.stdout.write("\n")


# --------------------------------------------------------------------------
# IO
# --------------------------------------------------------------------------

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_text(s: str) -> str:
    return sha256_bytes(s.encode("utf-8"))


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text(path: str):
    """读文本。读不到返回 (None, 原因)，不抛异常 —— 调用方必须自己决定怎么降级。"""
    if not path or not os.path.exists(path):
        return None, "not_found:%s" % path
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read(), None
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                return fh.read(), "bom_recovered"
        except Exception as exc:  # pragma: no cover
            return None, "decode_failed:%s" % type(exc).__name__
    except OSError as exc:
        return None, "read_failed:%s" % type(exc).__name__


def load_json(path: str, default=None):
    """读 JSON。坏文件返回 (default, 原因)。"""
    txt, err = read_text(path)
    if txt is None:
        return default, err
    try:
        return json.loads(txt), None
    except ValueError as exc:
        return default, "bad_json:%s" % str(exc)[:120]


def dump_text(path: str, text: str) -> str:
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    if not text.endswith("\n"):
        text += "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def dump_json(path: str, obj) -> str:
    return dump_text(path, json.dumps(obj, ensure_ascii=False, indent=2,
                                      sort_keys=True))


def ensure_dir(path: str) -> str:
    if path:
        os.makedirs(path, exist_ok=True)
    return path


def rel(path: str, base: str = None) -> str:
    """把绝对路径折成相对 base 的斜杠路径，用于报告里可读、可搬。"""
    if not path:
        return ""
    try:
        p = os.path.relpath(path, base) if base else path
    except ValueError:
        p = path
    return p.replace("\\", "/")


def now_stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def walk_files(root: str, exts=None, max_depth: int = 8):
    """按扩展名收集文件，排序保证可复现。"""
    out = []
    if not root or not os.path.isdir(root):
        return out
    root = os.path.abspath(root)
    base_depth = root.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath.count(os.sep) - base_depth >= max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames
                             if d not in ("__pycache__", ".git", ".svn"))
        for fn in sorted(filenames):
            p = os.path.join(dirpath, fn)
            if exts and os.path.splitext(fn)[1].lower() not in exts:
                continue
            out.append(p)
    return out


# --------------------------------------------------------------------------
# 颜色
# --------------------------------------------------------------------------

#: CSS 命名色（覆盖常见科研插图用色 + 全部灰阶）。
_NAMED_RAW = """
aliceblue f0f8ff antiquewhite faebd7 aqua 00ffff aquamarine 7fffd4 azure f0ffff
beige f5f5dc bisque ffe4c4 black 000000 blanchedalmond ffebcd blue 0000ff
blueviolet 8a2be2 brown a52a2a burlywood deb887 cadetblue 5f9ea0 chartreuse 7fff00
chocolate d2691e coral ff7f50 cornflowerblue 6495ed cornsilk fff8dc crimson dc143c
cyan 00ffff darkblue 00008b darkcyan 008b8b darkgoldenrod b8860b darkgray a9a9a9
darkgreen 006400 darkgrey a9a9a9 darkkhaki bdb76b darkmagenta 8b008b
darkolivegreen 556b2f darkorange ff8c00 darkorchid 9932cc darkred 8b0000
darksalmon e9967a darkseagreen 8fbc8f darkslateblue 483d8b darkslategray 2f4f4f
darkslategrey 2f4f4f darkturquoise 00ced1 darkviolet 9400d3 deeppink ff1493
deepskyblue 00bfff dimgray 696969 dimgrey 696969 dodgerblue 1e90ff firebrick b22222
floralwhite fffaf0 forestgreen 228b22 fuchsia ff00ff gainsboro dcdcdc
ghostwhite f8f8ff gold ffd700 goldenrod daa520 gray 808080 green 008000
greenyellow adff2f grey 808080 honeydew f0fff0 hotpink ff69b4 indianred cd5c5c
indigo 4b0082 ivory fffff0 khaki f0e68c lavender e6e6fa lavenderblush fff0f5
lawngreen 7cfc00 lemonchiffon fffacd lightblue add8e6 lightcoral f08080
lightcyan e0ffff lightgoldenrodyellow fafad2 lightgray d3d3d3 lightgreen 90ee90
lightgrey d3d3d3 lightpink ffb6c1 lightsalmon ffa07a lightseagreen 20b2aa
lightskyblue 87cefa lightslategray 778899 lightslategrey 778899
lightsteelblue b0c4de lightyellow ffffe0 lime 00ff00 limegreen 32cd32 linen faf0e6
magenta ff00ff maroon 800000 mediumaquamarine 66cdaa mediumblue 0000cd
mediumorchid ba55d3 mediumpurple 9370db mediumseagreen 3cb371
mediumslateblue 7b68ee mediumspringgreen 00fa9a mediumturquoise 48d1cc
mediumvioletred c71585 midnightblue 191970 mintcream f5fffa mistyrose ffe4e1
moccasin ffe4b5 navajowhite ffdead navy 000080 oldlace fdf5e6 olive 808000
olivedrab 6b8e23 orange ffa500 orangered ff4500 orchid da70d6 palegoldenrod eee8aa
palegreen 98fb98 paleturquoise afeeee palevioletred db7093 papayawhip ffefd5
peachpuff ffdab9 peru cd853f pink ffc0cb plum dda0dd powderblue b0e0e6
purple 800080 rebeccapurple 663399 red ff0000 rosybrown bc8f8f royalblue 4169e1
saddlebrown 8b4513 salmon fa8072 sandybrown f4a460 seagreen 2e8b57 seashell fff5ee
sienna a0522d silver c0c0c0 skyblue 87ceeb slateblue 6a5acd slategray 708090
slategrey 708090 snow fffafa springgreen 00ff7f steelblue 4682b4 tan d2b48c
teal 008080 thistle d8bfd8 tomato ff6347 turquoise 40e0d0 violet ee82ee
wheat f5deb3 white ffffff whitesmoke f5f5f5 yellow ffff00 yellowgreen 9acd32
"""

CSS_NAMED = {}
for _pair in re.findall(r"([a-z]+)\s+([0-9a-f]{3,6})", _NAMED_RAW):
    CSS_NAMED[_pair[0]] = "#" + _pair[1]

_HEX3 = re.compile(r"^#([0-9a-fA-F]{3})$")
_HEX6 = re.compile(r"^#([0-9a-fA-F]{6})$")
_HEX8 = re.compile(r"^#([0-9a-fA-F]{8})$")
_RGBA = re.compile(r"^rgba?\(([^)]*)\)$", re.I)
_URLGRAD = re.compile(r"^url\(\s*#([^)\s]+)\s*\)$", re.I)


def norm_hex(value) -> str:
    """任意可识别的颜色写法 -> '#rrggbb' 小写；识别不了返回 None。"""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    low = s.lower()
    if low in ("none", "transparent", "currentcolor", "inherit"):
        return None
    if low in CSS_NAMED:
        return CSS_NAMED[low]
    m = _HEX6.match(s)
    if m:
        return "#" + m.group(1).lower()
    m = _HEX8.match(s)
    if m:
        return "#" + m.group(1)[:6].lower()
    m = _HEX3.match(s)
    if m:
        c = m.group(1).lower()
        return "#" + "".join(ch * 2 for ch in c)
    m = _RGBA.match(s)
    if m:
        parts = [p.strip() for p in m.group(1).replace("/", " ").split(",")]
        if len(parts) >= 3:
            try:
                vals = []
                for p in parts[:3]:
                    if p.endswith("%"):
                        vals.append(int(round(float(p[:-1]) * 2.55)))
                    else:
                        vals.append(int(round(float(p))))
                return "#%02x%02x%02x" % tuple(max(0, min(255, v)) for v in vals)
            except ValueError:
                return None
    return None


def parse_paint(value, gradients=None, current=None):
    """把 paint 值解析成 (hex 或 None, 说明)。

    说明取值：'color' / 'none' / 'gradient:<id>' / 'current' / 'unresolved:<原值>' / 'empty'。
    渐变解析到它的第一个 stop 颜色，并在说明里留下 id —— 调用方要把"用了渐变、
    已退化为单色"这件事如实记进限制，不能不吭声地压平。
    `current` 是继承来的 `color` 值，用来解 `currentColor`（图标 `<use>` 就靠它）。
    """
    if value is None:
        return None, "empty"
    s = str(value).strip()
    if not s:
        return None, "empty"
    low = s.lower()
    if low == "none":
        return None, "none"
    if low in ("currentcolor", "current"):
        if current:
            return norm_hex(current), "current"
        return None, "current_unresolved"
    if low == "inherit":
        return None, "inherit"
    m = _URLGRAD.match(s)
    if m:
        gid = m.group(1)
        if gradients:
            g = gradients.get(gid)
            if g:
                return g, "gradient:%s" % gid
        return None, "unresolved:%s" % s
    hx = norm_hex(s)
    if hx:
        return hx, "color"
    return None, "unresolved:%s" % s


def hex_to_rgb(hx: str):
    hx = (hx or "").lstrip("#")
    if len(hx) != 6:
        return (0, 0, 0)
    return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))


def rgb_to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(max(0, min(255, round(c)))) for c in rgb)


def mix_with_white(hex_color, t: float) -> str:
    """按比例 `t`（0..1）把颜色混向白色。用于调色板槽位不够时派生可辨色。"""
    r, g, b = hex_to_rgb(hex_color)
    t = max(0.0, min(1.0, float(t)))
    return rgb_to_hex((r + (255 - r) * t, g + (255 - g) * t, b + (255 - b) * t))


def mix_with_black(hex_color, t: float) -> str:
    """按比例 `t`（0..1）把颜色混向黑色。**向黑派生时要保住对比**：
    低于 ~0.55 的变黑在深色底上会糊，所以上限压到 0.62 并保底明度。"""
    r, g, b = hex_to_rgb(hex_color)
    t = max(0.0, min(0.62, float(t)))
    out = (r * (1 - t), g * (1 - t), b * (1 - t))
    if max(out) < 42:          # 别派生出近黑，否则和描边撞
        out = tuple(min(255, c + 42) for c in out)
    return rgb_to_hex(out)


def _srgb_lin(c: float) -> float:
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rgb_to_lab(rgb):
    """sRGB(0-255) -> CIELAB(D65)。"""
    r, g, b = (_srgb_lin(c) for c in rgb[:3])
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b
    x, y, z = x / 0.95047, y / 1.00000, z / 1.08883

    def f(t):
        return t ** (1.0 / 3.0) if t > 216.0 / 24389.0 else (841.0 / 108.0) * t + 4.0 / 29.0

    fx, fy, fz = f(x), f(y), f(z)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def delta_e76(rgb1, rgb2) -> float:
    l1, a1, b1 = rgb_to_lab(rgb1)
    l2, a2, b2 = rgb_to_lab(rgb2)
    return math.sqrt((l1 - l2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2)


def lightness(rgb) -> float:
    return rgb_to_lab(rgb)[0]


# Viénot, Brettel & Mollon (1999) 线性 RGB 上的 LMS 投影。三型各一个 3x3。
_CVD_M = {
    "protan": ((0.11238, 0.88762, 0.0),
               (0.11238, 0.88762, 0.0),
               (0.00401, -0.00401, 1.0)),
    "deutan": ((0.29275, 0.70725, 0.0),
               (0.29275, 0.70725, 0.0),
               (-0.02234, 0.02234, 1.0)),
    "tritan": ((1.0, 0.0, 0.0),
               (0.0, 1.0, 0.0),
               (-0.01113, 0.01113, 1.0)),
}


def simulate_cvd(rgb, kind: str):
    """模拟一型色觉障碍后的 sRGB。kind ∈ protan/deutan/tritan。"""
    mat = _CVD_M.get(kind)
    if mat is None:
        return tuple(rgb[:3])
    lin = [_srgb_lin(c) for c in rgb[:3]]
    out = []
    for row in mat:
        out.append(sum(row[i] * lin[i] for i in range(3)))
    res = []
    for c in out:
        c = max(0.0, min(1.0, c))
        v = 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055
        res.append(int(round(v * 255)))
    return tuple(res)


def contrast_ratio(rgb1, rgb2) -> float:
    def lum(rgb):
        r, g, b = (_srgb_lin(c) for c in rgb[:3])
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    l1, l2 = lum(rgb1), lum(rgb2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def color_close(a: str, b: str, tol: int = 8) -> bool:
    """两个 hex 是否"看起来是同一个颜色"（通道最大差 <= tol）。"""
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return max(abs(ra[i] - rb[i]) for i in range(3)) <= tol


def sort_hex(seq):
    return sorted(set(x for x in seq if x))


def dominant_colors(png_path: str, max_colors: int = 24, min_count: int = 8):
    """从真实 PNG 像素里反抽主色。

    返回 ([(hex, count, share)], 原因)。按计数降序。用 Pillow 量化，**不猜**：
    这是"图上真的画出来了没有"的唯一证据来源。读不出就返回 ([], 原因)。

    先合成到白底再量化：Pillow 的 MEDIANCUT 在 RGBA 上会抛 ValueError，
    而"半透明像素叠在白底上是什么颜色"也正是人眼看图时看到的东西。
    """
    Image = require("PIL.Image", "从 PNG 反抽主色（像素级核对）",
                    "跳过像素级核对，只用文字层")
    if Image is None:
        return [], "no_pillow"
    if not os.path.exists(png_path):
        return [], "not_found"
    try:
        im = Image.open(png_path)
        w, h = im.size
        if w * h > 4_000_000:
            im.thumbnail((1200, 1200))
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, (0, 0), im)
            im = bg
        else:
            im = im.convert("RGB")
        q = im.quantize(colors=max_colors, method=Image.MEDIANCUT)
        palette = q.getpalette() or []
        counts = sorted(q.getcolors() or [], key=lambda t: -t[0])
    except Exception as exc:
        return [], "decode_failed:%s" % type(exc).__name__
    total = float(sum(c for c, _ in counts)) or 1.0
    out = []
    for cnt, idx in counts:
        if cnt < min_count:
            continue
        base = idx * 3
        if base + 2 >= len(palette):
            continue
        rgb = (palette[base], palette[base + 1], palette[base + 2])
        out.append((rgb_to_hex(rgb), cnt, round(cnt / total, 6)))
    return out, None


def image_size(png_path: str):
    Image = require("PIL.Image", "读 PNG 尺寸/dpi", "PNG 分辨率信息不可得")
    if Image is None:
        return None, None, "no_pillow"
    try:
        with Image.open(png_path) as im:
            return im.size, im.info.get("dpi"), im.mode
    except Exception as exc:
        return None, None, "error:%s" % type(exc).__name__


# --------------------------------------------------------------------------
# 问题账本
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# 能力探测与降级账本
# --------------------------------------------------------------------------
#
# 平台在容器里跑本包，容器里装了什么第三方库我们**无权假设**。所以规矩是：
#
# 1. 任何非标准库的 import 都必须在 try/except ImportError 里
#    （`tests/audit_imports.py` 用 AST 静态把关，顶层裸 import 会被判失败）；
# 2. 缺库之后走备用路径，**或**如实说"做不到"；
# 3. 每一次降级都要进这个账本，最终出现在 `result.json` 的 `uncertainty` 里。
#
# 第 3 条是重点：降级本身可接受，"降级了却不说"不可接受。

_DEGRADED = []

#: 探测结果缓存（只探一次，值稳定）。
_CAPS = {}


def probe_capabilities(force=False):
    """探测可选依赖是否可用。**不 import 失败就抛** —— 全部 try 住。"""
    if _CAPS and not force:
        return dict(_CAPS)
    caps = {}
    for mod, key in (("PIL", "pillow"), ("cairosvg", "cairosvg"),
                     ("matplotlib", "matplotlib"), ("numpy", "numpy"),
                     ("yaml", "yaml"), ("lxml", "lxml")):
        try:
            __import__(mod)
            caps[key] = True
        except Exception:
            caps[key] = False
    import shutil as _sh
    for exe, key in (("rsvg-convert", "rsvg_convert"), ("inkscape", "inkscape")):
        caps[key] = bool(_sh.which(exe))
    _CAPS.clear()
    _CAPS.update(caps)
    return dict(caps)


def record_degradation(code: str, detail: str, measured=None, once=True):
    """记一条降级。同一 code 默认只记一次（避免刷屏），但计数保留。"""
    for row in _DEGRADED:
        if once and row["code"] == code:
            row["count"] += 1
            return row
    row = {"code": code, "detail": detail, "count": 1,
           "measured": measured if measured is not None else {"detail": detail}}
    _DEGRADED.append(row)
    return row


def degradations():
    """当前累积的降级清单（按首次出现顺序，稳定可复现）。"""
    return [dict(r) for r in _DEGRADED]


def reset_degradations():
    _DEGRADED[:] = []


def require(module_name: str, purpose: str, fallback: str):
    """尝试拿一个可选库。拿不到就记账并返回 None。

    用法：

        Image = K.require("PIL.Image", "PNG 像素反抽", "跳过像素级检查")

    这不是装饰性的 —— 调用方**必须**处理 None，否则就是又一处"缺库即崩"。
    """
    try:
        mod = __import__(module_name, fromlist=["_"])
        return mod
    except Exception as exc:
        record_degradation(
            "optional_dependency_missing",
            "缺少可选依赖 %s（用于%s）：%s。降级为%s。"
            % (module_name, purpose, type(exc).__name__, fallback),
            {"module": module_name, "purpose": purpose, "fallback": fallback,
             "error": "%s: %s" % (type(exc).__name__, str(exc)[:120])})
        return None


# --------------------------------------------------------------------------
# 文字度量（读取器估算 bbox 与渲染器换行共用同一套 —— 两边算法必须一致，
# 否则"我按 A 排的版、你按 B 量的重叠"就成了自相矛盾）
# --------------------------------------------------------------------------

#: Helvetica/Arial AFM advance 表（单位 1/1000 em）。
HELV_ADV = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667,
    "'": 191, "(": 333, ")": 333, "*": 389, "+": 584, ",": 278, "-": 333,
    ".": 278, "/": 278, "0": 556, "1": 556, "2": 556, "3": 556, "4": 556,
    "5": 556, "6": 556, "7": 556, "8": 556, "9": 556, ":": 278, ";": 278,
    "<": 584, "=": 584, ">": 584, "?": 556, "@": 1015, "A": 667, "B": 667,
    "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278,
    "J": 500, "K": 667, "L": 556, "M": 833, "N": 722, "O": 778, "P": 667,
    "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667, "W": 944,
    "X": 667, "Y": 667, "Z": 611, "[": 278, "\\": 278, "]": 278,
    "^": 469, "_": 556, "`": 333, "a": 556, "b": 556, "c": 500, "d": 556,
    "e": 556, "f": 278, "g": 556, "h": 556, "i": 222, "j": 222, "k": 500,
    "l": 222, "m": 833, "n": 556, "o": 556, "p": 556, "q": 556, "r": 333,
    "s": 500, "t": 278, "u": 556, "v": 500, "w": 722, "x": 500, "y": 500,
    "z": 500, "{": 334, "|": 260, "}": 334, "~": 584,
}

GREEK_CHARS = "αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"
MATH_CHARS = "±×÷≈≠≤≥∞∑√°μΩ"

DEFAULT_ADV = 0.55  # em 比例的兜底 advance

METRIC_LIMITS = [
    "文字包围盒由 advance 宽度表估算（Helvetica/Arial 度量 + CJK 全宽 1.0em + "
    "符号回退），非真实字体度量；宽度误差约 ±5%，未计入字形左右 bearings。"
    "涉及文字重叠/出界的判定以此估算为准，不声称与渲染器像素一致。",
]


def text_advance(text: str, size: float, family: str = "") -> float:
    """估算一段文字的 advance 总宽（用户单位）。"""
    total = 0.0
    for ch in str(text):
        o = ord(ch)
        if o > 0x2E80:  # CJK / 全角
            total += 1.0
        elif ch in HELV_ADV:
            total += HELV_ADV[ch] / 1000.0
        elif ch in GREEK_CHARS or ch in MATH_CHARS:
            total += 0.62
        else:
            total += DEFAULT_ADV
    return total * float(size)


class Issues:
    """问题账本。硬伤 -> rc=2；软伤 -> partial；info 只记录不判状态。"""

    def __init__(self):
        self.items = []

    def add(self, level: str, code: str, detail: str, measured=None, **extra):
        item = {"level": level, "code": code, "detail": detail}
        item["measured"] = measured if measured is not None else {"detail": detail}
        for k, v in extra.items():
            item[k] = v
        self.items.append(item)
        return item

    def hard(self, code: str, detail: str, measured=None, **extra):
        return self.add("hard", code, detail, measured, **extra)

    def soft(self, code: str, detail: str, measured=None, **extra):
        return self.add("soft", code, detail, measured, **extra)

    def info(self, code: str, detail: str, measured=None, **extra):
        return self.add("info", code, detail, measured, **extra)

    def hard_codes(self):
        return [i["code"] for i in self.items if i["level"] == "hard"]

    def soft_codes(self):
        return [i["code"] for i in self.items if i["level"] == "soft"]

    def count(self, level=None):
        if level is None:
            return len(self.items)
        return sum(1 for i in self.items if i["level"] == level)

    def as_list(self):
        return list(self.items)

    def status(self) -> str:
        if self.hard_codes():
            return "blocked"
        if self.soft_codes():
            return "partial"
        return "ok"


class Checks:
    """检查台账。每条 pass/fail 都强制带 measured —— 这是防"恒 pass 空断言"的闸门。"""

    def __init__(self):
        self.rows = []

    def record(self, name: str, ok: bool, measured, detail: str = "", hard: bool = True):
        self.rows.append({
            "check": name,
            "ok": bool(ok),
            "hard": bool(hard),
            "detail": detail,
            "measured": measured,
        })
        return bool(ok)

    def skip(self, name: str, why: str, measured=None):
        self.rows.append({
            "check": name, "ok": True, "hard": False, "skipped": True,
            "detail": why, "measured": measured if measured is not None else {"skipped": why},
        })
        return True

    def failed_hard(self):
        return [r["check"] for r in self.rows if not r["ok"] and r["hard"]]

    def failed_soft(self):
        return [r["check"] for r in self.rows if not r["ok"] and not r["hard"]]

    def summary(self):
        return {
            "total": len(self.rows),
            "passed": sum(1 for r in self.rows if r["ok"]),
            "failed": sum(1 for r in self.rows if not r["ok"]),
            "skipped": sum(1 for r in self.rows if r.get("skipped")),
            "hard": sum(1 for r in self.rows if r["hard"]),
            "failed_hard": self.failed_hard(),
            "failed_soft": self.failed_soft(),
        }

    def as_list(self):
        return list(self.rows)


def num(x, digits: int = 3):
    """把数字格式化成稳定的短字符串（报告里比对用，避免 0.30000000000000004）。"""
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    if abs(f - round(f)) < 1e-12:
        return str(int(round(f)))
    return ("%%.%df" % digits) % f


def approx_equal(a, b, tol: float = 1e-6) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False
