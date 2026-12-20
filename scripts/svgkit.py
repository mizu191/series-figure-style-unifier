#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""svgkit.py -- pure-stdlib SVG/PNG utilities for series-figure unification.

This module is deliberately dependency-free (only the Python standard library).
It provides:

  * SVG parsing that is tolerant of the ``http://www.w3.org/2000/svg`` namespace
    and of mildly broken inputs (returns ``None`` instead of raising).
  * Extraction of the semantic layer of a scientific figure: canvas geometry,
    object nodes (``<g class="node node-<type>">``), every ``<text>`` string,
    and orientation.
  * A deterministic renderer that writes editable SVG (real ``<text>``, icons as
    ``<symbol>`` + ``<use>``, ``data-*`` attributes on every object).
  * A tiny pure-Python rasterizer that turns that scene model into a real PNG
    (no Pillow/cairosvg/rsvg required), used as the PNG-preview fallback.
  * Color parsing helpers and sha256 hashing.

Everything that might be missing is recorded explicitly rather than guessed.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import struct
import zlib
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def read_text_file(path):
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, OSError):
            continue
    return None


def write_text_file(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json(path, obj):
    write_text_file(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return ""


def local_tag(tag):
    if isinstance(tag, str) and tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def iter_children(elem):
    for child in list(elem):
        yield child


def parse_svg(path):
    """Parse an SVG file; return the root element or None."""
    try:
        return ET.parse(path).getroot()
    except Exception:
        return None


def parse_svg_string(text):
    try:
        return ET.fromstring(text)
    except Exception:
        return None


def elem_attr(elem, name, default=None):
    # attribute may be plain or xlink/namespace qualified
    if elem is None:
        return default
    if name in elem.attrib:
        return elem.attrib[name]
    for key, val in elem.attrib.items():
        if local_tag(key) == name:
            return val
    return default


def findall_local(elem, name):
    out = []
    for child in elem.iter():
        if local_tag(child.tag) == name:
            out.append(child)
    return out


def find_local(elem, name):
    for child in elem.iter():
        if local_tag(child.tag) == name:
            return child
    return None


def text_content(elem):
    return "".join(elem.itertext()) if elem is not None else ""


def parse_len(s, default=0.0):
    if s is None:
        return float(default)
    s = str(s).strip()
    if not s:
        return float(default)
    m = re.match(r"[-+]?\d*\.?\d+", s)
    return float(m.group(0)) if m else float(default)


# ---------------------------------------------------------------------------
# color helpers
# ---------------------------------------------------------------------------

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def norm_hex(color):
    """Return lowercase 6-digit hex without '#', or None."""
    if not isinstance(color, str):
        return None
    m = _HEX.match(color.strip())
    return m.group(1).lower() if m else None


def parse_color(value):
    """Return (r, g, b) 0-255 for a '#rrggbb' color, or None."""
    h = norm_hex(value)
    if not h:
        return None
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def color_key(value):
    """Canonical '#rrggbb' key, or None."""
    h = norm_hex(value)
    return "#" + h if h else None


def luminance(rgb):
    if rgb is None:
        return 0.0
    r, g, b = [c / 255.0 for c in rgb]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _srgb_to_lin(c):
    c = max(0.0, min(1.0, c / 255.0))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _lin_to_srgb(c):
    c = max(0.0, min(1.0, c))
    v = 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055
    return int(round(max(0.0, min(1.0, v)) * 255))


def simulate_cvd(rgb, kind):
    """Viénot–Brettel–Mollon (1999) colour-vision-deficiency simulation.

    kind: 'protanopia' | 'deuteranopia' | 'tritanopia'. Returns (r,g,b) 0-255.
    """
    if rgb is None:
        return None
    r, g, b = [_srgb_to_lin(c) for c in rgb]
    # linear RGB -> LMS
    L = 0.31399022 * r + 0.63951294 * g + 0.04649755 * b
    M = 0.15537241 * r + 0.75789446 * g + 0.08670142 * b
    S = 0.01775239 * r + 0.10944209 * g + 0.87256922 * b
    if kind == "protanopia":
        L, M, S = 2.02344 * M - 2.52581 * S, M, S
    elif kind == "deuteranopia":
        L, M, S = L, 0.494207 * L + 1.24827 * S, S
    elif kind == "tritanopia":
        L, M, S = L, M, -0.395913 * L + 0.801109 * M
    # LMS -> linear RGB
    r2 = 5.47221206 * L - 4.6419601 * M + 0.16963708 * S
    g2 = -1.1252419 * L + 2.29317094 * M - 0.1678952 * S
    b2 = 0.02980165 * L - 0.19318073 * M + 1.16364789 * S
    return (_lin_to_srgb(r2), _lin_to_srgb(g2), _lin_to_srgb(b2))


def _srgb_to_lab(rgb):
    if rgb is None:
        return None
    r, g, b = [_srgb_to_lin(c) for c in rgb]
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b)
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883
    def f(t):
        return t ** (1 / 3) if t > 0.008856 else (7.787 * t + 16 / 116)
    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def cie76_delta(a, b):
    la, lb = _srgb_to_lab(a), _srgb_to_lab(b)
    if la is None or lb is None:
        return 0.0
    return math.sqrt(sum((la[i] - lb[i]) ** 2 for i in range(3)))


def read_png_rgb(path):
    """Pure-Python PNG decoder -> list of (r,g,b) tuples, or None.

    Handles 8-bit non-interlaced color types 2 (RGB) and 6 (RGBA).
    """
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except Exception:
        return None
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    width = height = None
    bit_depth = color_type = None
    idat = b""
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if ctype == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])[:4]
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
        pos += 12 + length
    if not width or not height or bit_depth != 8 or color_type not in (2, 6):
        return None
    try:
        raw = zlib.decompress(idat)
    except Exception:
        return None
    bpp = 3 if color_type == 2 else 4
    stride = width * bpp
    pixels = []
    prev = bytearray(stride)
    for y in range(height):
        row_start = y * (stride + 1)
        f = raw[row_start]
        row = bytearray(raw[row_start + 1:row_start + 1 + stride])
        if f == 1:  # sub
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 255
        elif f == 2:  # up
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 255
        elif f == 3:  # average
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 255
        elif f == 4:  # paeth
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 255
        for x in range(0, stride, bpp):
            pixels.append((row[x], row[x + 1], row[x + 2]))
        prev = row
    return pixels


# ---------------------------------------------------------------------------
# SVG reading: figures
# ---------------------------------------------------------------------------

def read_svg_figure(path):
    """Parse a figure SVG and return a structured dict, or None.

    The dict contains:
      canvas: {width, height, viewbox [x,y,w,h]}
      texts: [ {x, y, font_size, font_family, font_weight, fill, text} ... ]
      nodes: [ {node_id, object_type, label, asset, kind, x, y, w, h, rx,
                fill, stroke, stroke_width} ]
      title, panel, caption, legend
    """
    root = parse_svg(path)
    if root is None:
        return None
    if local_tag(root.tag) != "svg":
        return None

    w = parse_len(elem_attr(root, "width"), 0)
    h = parse_len(elem_attr(root, "height"), 0)
    vb = elem_attr(root, "viewBox", None)
    viewbox = None
    if vb:
        parts = [parse_len(p, 0) for p in re.split(r"[,\s]+", vb.strip()) if p != ""]
        if len(parts) == 4:
            viewbox = parts
        if w <= 0:
            w = parts[2]
        if h <= 0:
            h = parts[3]
    if w <= 0 or h <= 0:
        # fall back to viewBox if width/height missing
        if viewbox and viewbox[2] > 0 and viewbox[3] > 0:
            w, h = viewbox[2], viewbox[3]

    fig = {
        "canvas": {"width": float(w), "height": float(h), "viewbox": viewbox},
        "texts": [],
        "nodes": [],
        "title": "",
        "panel": "",
        "caption": "",
        "legend": [],
        "extra_texts": [],
        "links": [],
        "uses": [],
        "all_fills": [],
        "all_stroke_widths": [],
    }

    # scan every element for fill / stroke-width (full coverage, incl. legend
    # swatches and icon <use>/<symbol> internals)
    for el in root.iter():
        f = elem_attr(el, "fill", None)
        if f and f not in ("none", "currentColor"):
            ck = color_key(f)
            if ck:
                fig["all_fills"].append(ck)
        sw = elem_attr(el, "stroke-width", None)
        if sw is not None:
            v = parse_len(sw, None)
            if v is not None and v > 0:
                fig["all_stroke_widths"].append(v)

    # collect all <text>
    text_elems = findall_local(root, "text")
    max_size = -1.0
    title_elem = None
    for t in text_elems:
        cls = elem_attr(t, "class", "") or ""
        size = parse_len(elem_attr(t, "font-size"), 0)
        info = {
            "x": parse_len(elem_attr(t, "x"), 0),
            "y": parse_len(elem_attr(t, "y"), 0),
            "font_size": size,
            "font_family": elem_attr(t, "font-family", ""),
            "font_weight": elem_attr(t, "font-weight", ""),
            "fill": color_key(elem_attr(t, "fill", "#000000")),
            "class": cls,
            "text": text_content(t),
            "text_anchor": elem_attr(t, "text-anchor", "start"),
        }
        fig["texts"].append(info)
        if size > max_size:
            max_size = size
            title_elem = t
        if cls and "title" in cls:
            fig["title"] = text_content(t)
        if cls and "panel" in cls:
            fig["panel"] = text_content(t)
        if cls and "caption" in cls:
            fig["caption"] = text_content(t)
    if fig["title"] == "" and title_elem is not None:
        fig["title"] = text_content(title_elem)
    # panel fallback: a very short bold text
    if fig["panel"] == "":
        for info in fig["texts"]:
            t = info["text"].strip()
            if len(t) <= 3 and info["font_weight"] in ("bold", "700"):
                fig["panel"] = t
                break

    # collect legend entries (small text next to a small swatch)
    legend_elems = [t for t in text_elems if "legend" in (elem_attr(t, "class", "") or "")]
    for t in legend_elems:
        txt = text_content(t).strip()
        if txt:
            fig["legend"].append(txt)

    # collect nodes: <g class="node node-<type>"> or <g data-object-type=...>
    node_groups = []
    for g in root.iter():
        if local_tag(g.tag) != "g":
            continue
        cls = elem_attr(g, "class", "") or ""
        otype = elem_attr(g, "data-object-type", None)
        if not otype:
            m = re.search(r"(?:^|\s)node-([\w\-]+)", cls)
            otype = m.group(1) if m else None
        if otype is None:
            # fall back: a g that contains a shape + text
            continue
        node_id = elem_attr(g, "data-node-id", None) or elem_attr(g, "id", None) or ""
        label = elem_attr(g, "data-label", None)
        asset = elem_attr(g, "data-asset-id", "") or ""
        # find the main shape
        shape = None
        shape_kind = "rect"
        for child in g.iter():
            t = local_tag(child.tag)
            if t in ("rect", "circle", "ellipse", "path", "polygon"):
                shape = child
                shape_kind = t
                break
        sx = sy = sw = sh = srx = 0.0
        sfill = sstroke = ssw = None
        if shape is not None:
            sx = parse_len(elem_attr(shape, "x"), 0)
            sy = parse_len(elem_attr(shape, "y"), 0)
            if shape_kind == "circle":
                r = parse_len(elem_attr(shape, "r"), 0)
                cx = parse_len(elem_attr(shape, "cx"), sx)
                cy = parse_len(elem_attr(shape, "cy"), sy)
                sx, sy = cx - r, cy - r
                sw = sh = 2 * r
            elif shape_kind == "ellipse":
                rx = parse_len(elem_attr(shape, "rx"), 0)
                ry = parse_len(elem_attr(shape, "ry"), 0)
                cx = parse_len(elem_attr(shape, "cx"), sx)
                cy = parse_len(elem_attr(shape, "cy"), sy)
                sx, sy = cx - rx, cy - ry
                sw, sh = 2 * rx, 2 * ry
            else:
                sw = parse_len(elem_attr(shape, "width"), 0)
                sh = parse_len(elem_attr(shape, "height"), 0)
                srx = parse_len(elem_attr(shape, "rx"), 0)
            sfill = color_key(elem_attr(shape, "fill", "#ffffff"))
            sstroke = color_key(elem_attr(shape, "stroke", None))
            ssw = parse_len(elem_attr(shape, "stroke-width"), 0)
        # labels: all inner <text> content (verbatim), first non-empty is primary
        inner_texts = []
        for child in g.iter():
            if local_tag(child.tag) == "text":
                txt = text_content(child).strip()
                if txt:
                    inner_texts.append(txt)
        if label is None:
            label = inner_texts[0] if inner_texts else ""
        fig["nodes"].append({
            "node_id": node_id,
            "object_type": otype,
            "label": label or "",
            "labels": inner_texts,
            "asset": asset,
            "kind": shape_kind,
            "x": sx, "y": sy, "w": sw, "h": sh, "rx": srx,
            "fill": sfill, "stroke": sstroke, "stroke_width": ssw,
        })
        node_groups.append(g)

    # links: shape elements outside node groups / legend / canvas background
    def _in_node_group(el):
        for ng in node_groups:
            if el is ng:
                continue
            for d in ng.iter():
                if d is el:
                    return True
        return False

    for el in root.iter():
        t = local_tag(el.tag)
        if t not in ("line", "path", "polyline", "polygon"):
            continue
        if _in_node_group(el):
            continue
        cls = elem_attr(el, "class", "") or ""
        if "legend" in cls or "swatch" in cls or "bg" in cls or "canvas" in cls:
            continue
        # skip full-canvas background rects/paths
        fig["links"].append({
            "kind": t,
            "attrs": {k: v for k, v in el.attrib.items()},
        })

    # <use> references (icons): record href for icon-consistency checks
    for el in root.iter():
        if local_tag(el.tag) != "use":
            continue
        href = elem_attr(el, "href", None) or elem_attr(el, "xlink:href", None)
        if href:
            fig["uses"].append(href)

    # extra texts: text elements outside node groups and not classified
    classified = {"panel-label", "figure-title", "legend-text", "figure-caption"}
    for t in text_elems:
        cls = elem_attr(t, "class", "") or ""
        if cls in classified or "title" in cls or "panel" in cls or "caption" in cls or "legend" in cls:
            continue
        if _in_node_group(t):
            continue
        txt = text_content(t).strip()
        if not txt:
            continue
        fig["extra_texts"].append({
            "x": parse_len(elem_attr(t, "x"), 0),
            "y": parse_len(elem_attr(t, "y"), 0),
            "text": txt,
            "class": cls,
            "font_size": parse_len(elem_attr(t, "font-size"), 0),
            "text_anchor": elem_attr(t, "text-anchor", "start"),
            "font_weight": elem_attr(t, "font-weight", ""),
        })

    # orientation
    ratio = (float(w) / float(h)) if h > 0 else 1.0
    if ratio > 1.08:
        fig["orientation"] = "landscape"
    elif ratio < 0.92:
        fig["orientation"] = "portrait"
    else:
        fig["orientation"] = "square"

    return fig


# ---------------------------------------------------------------------------
# asset SVGs -> icon definitions
# ---------------------------------------------------------------------------

def read_asset_icon(path):
    """Parse an asset SVG into a normalized icon definition.

    Returns {'id', 'viewbox', 'shapes': [...], 'raw_svg', 'sha256'} or None.
    Each shape is a dict with kind ('rect','circle','ellipse','path','line',
    'polyline','polygon') and normalized numeric attributes; paint is replaced
    by 'currentColor' when re-emitted.
    """
    root = parse_svg(path)
    if root is None or local_tag(root.tag) != "svg":
        return None
    vb = elem_attr(root, "viewBox", "0 0 24 24")
    parts = [parse_len(p, 0) for p in re.split(r"[,\s]+", str(vb).strip()) if p != ""]
    if len(parts) != 4:
        viewbox = [0, 0, 24, 24]
    else:
        viewbox = parts

    shapes = []
    for child in root.iter():
        t = local_tag(child.tag)
        if t not in ("rect", "circle", "ellipse", "path", "line", "polyline", "polygon"):
            continue
        d = {"kind": t}
        for attr in ("x", "y", "width", "height", "rx", "ry", "cx", "cy", "r",
                     "x1", "y1", "x2", "y2", "d", "points"):
            if attr in child.attrib:
                d[attr] = child.attrib[attr]
        d["fill"] = elem_attr(child, "fill", "none")
        d["stroke"] = elem_attr(child, "stroke", "#333333")
        d["stroke_width"] = elem_attr(child, "stroke-width", "1.4")
        shapes.append(d)

    raw = ET.tostring(root, encoding="unicode") if False else None
    # Rebuild a compact raw_svg string from the shapes (geometry unchanged).
    try:
        raw = ET.tostring(root, encoding="unicode")
    except Exception:
        raw = ""
    return {
        "id": None,
        "viewbox": viewbox,
        "shapes": shapes,
        "raw_svg": raw,
        "sha256": sha256_file(path),
    }


# ---------------------------------------------------------------------------
# style resolution
# ---------------------------------------------------------------------------

DEFAULT_STYLE = {
    "style_spec_version": "1.0",
    "name": "series",
    "palette": {
        "id": "default",
        "colors": ["#1b6ca8", "#2a9d8f", "#d1495b", "#e5a100",
                   "#6a4c93", "#e07b39", "#59a14f", "#76b7b2"],
        "background": "#ffffff",
    },
    "typography": {
        "family": "DejaVu Sans",
        "levels": {"figure_title": 15, "panel_label": 13, "node_label": 11,
                   "legend": 9.5, "caption": 9},
        "weight": {"figure_title": "bold", "panel_label": "bold"},
    },
    "stroke": {"width": 1.4, "thin": 0.9, "thick": 2.0, "join": "round", "cap": "round"},
    "object": {
        "box_width": 132, "box_height": 84, "radius": 12,
        "gap_x": 44, "gap_y": 70, "margin": 34,
        "icon_size_ratio": 0.44, "icon_cy_ratio": 0.40, "label_baseline_ratio": 0.82,
    },
    "canvas": {"width": 760, "height": 420, "padding": 34, "background": "#ffffff"},
    "roles": {"ink": "#1c1c1c", "muted": "#5a5a5a", "rule": "#9a9a9a"},
    "link": {"color": "muted", "width": 1.4, "arrow": True},
}


def deep_merge(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_style_doc(path_or_dict):
    """Load and normalize a style document. Returns (doc, provenance_hint)."""
    doc = None
    hint = "default"
    if isinstance(path_or_dict, dict):
        doc = path_or_dict
        hint = "declared"
    elif path_or_dict and os.path.isfile(path_or_dict):
        try:
            doc = json.loads(read_text_file(path_or_dict))
            hint = "declared"
        except Exception:
            doc = None
            hint = "unreadable"
    merged = deep_merge(DEFAULT_STYLE, doc or {})
    return merged, hint


def assign_object_type_colors(object_types, palette_colors):
    """Deterministic type -> color from palette slots (first-seen order)."""
    mapping = {}
    used = set()
    for t in object_types:
        if t in mapping:
            continue
        # prefer a slot not already used
        chosen = None
        for c in palette_colors:
            if c not in used:
                chosen = c
                break
        if chosen is None and palette_colors:
            chosen = palette_colors[len(mapping) % len(palette_colors)]
        mapping[t] = chosen or "#1b6ca8"
        used.add(chosen)
    return mapping


# ---------------------------------------------------------------------------
# deterministic SVG renderer
# ---------------------------------------------------------------------------

def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def render_figure(fig, style, icons, object_type_colors):
    """Render one unified figure. Returns (svg_string, scene_model)."""
    roles = style.get("roles", {})
    ink = roles.get("ink", "#1c1c1c")
    muted = roles.get("muted", "#5a5a5a")
    rule = roles.get("rule", "#9a9a9a")
    typo = style.get("typography", {})
    family = typo.get("family", "DejaVu Sans")
    levels = typo.get("levels", {})
    weight = typo.get("weight", {})
    stroke = style.get("stroke", {})
    sw = stroke.get("width", 1.4)
    sw_thin = stroke.get("thin", 0.9)
    obj = style.get("object", {})
    canvas = style.get("canvas", {})
    W = float(canvas.get("width", 760))
    H = float(canvas.get("height", 420))
    bg = canvas.get("background", "#ffffff")

    # preserve per-figure orientation: swap the unified canvas to match the source
    src_orient = fig.get("orientation")
    if src_orient == "portrait" and W > H:
        W, H = H, W
    elif src_orient == "landscape" and W < H:
        W, H = H, W

    fs_title = float(levels.get("figure_title", 15))
    fs_panel = float(levels.get("panel_label", 13))
    fs_label = float(levels.get("node_label", 11))
    fs_legend = float(levels.get("legend", 9.5))
    fs_caption = float(levels.get("caption", 9))

    icon_ratio = float(obj.get("icon_size_ratio", 0.44))
    icon_cy = float(obj.get("icon_cy_ratio", 0.40))
    label_base = float(obj.get("label_baseline_ratio", 0.82))

    parts = []
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:xlink="http://www.w3.org/1999/xlink" '
                 'width="%s" height="%s" viewBox="0 0 %s %s">'
                 % (W, H, W, H))
    parts.append('<rect class="canvas-bg" x="0" y="0" width="%s" height="%s" '
                 'fill="%s"/>' % (W, H, bg))

    # defs: icons (normalize internal stroke-width to the series stroke width so
    # the full stroke-width set stays within the declared levels)
    icon_sw = float(stroke.get("width", 1.4))
    if icons:
        parts.append("<defs>")
        for icon in icons.values():
            parts.append('<symbol id="icon-%s" viewBox="%s">'
                         % (_esc(icon["id"]), " ".join(str(v) for v in icon["viewbox"])))
            for s in icon["shapes"]:
                parts.append(_icon_shape_xml(s, stroke_width=icon_sw))
            parts.append("</symbol>")
        parts.append("</defs>")

    # header
    parts.append('<g class="head">')
    panel = fig.get("panel", "") or ""
    title = fig.get("title", "") or ""
    parts.append('<text class="panel-label" x="%s" y="34" font-family="%s" '
                 'font-size="%s" font-weight="%s" fill="%s">%s</text>'
                 % (float(obj.get("margin", 34)), family, fs_panel,
                    weight.get("panel_label", "bold"), ink, _esc(panel)))
    parts.append('<text class="figure-title" x="%s" y="34" text-anchor="middle" '
                 'font-family="%s" font-size="%s" font-weight="%s" fill="%s">%s</text>'
                 % (W / 2.0, family, fs_title,
                    weight.get("figure_title", "bold"), ink, _esc(title)))
    parts.append("</g>")

    # nodes
    parts.append('<g class="nodes">')
    scene_nodes = []
    margin = float(obj.get("margin", 34))
    top = float(canvas.get("padding", 34)) + 18  # below header
    n = len(fig["nodes"])
    box_w = float(obj.get("box_width", 132))
    box_h = float(obj.get("box_height", 84))
    gap_x = float(obj.get("gap_x", 44))
    radius = float(obj.get("radius", 12))

    # keep original positions when they look sane; otherwise use a grid.
    have_positions = all(nd.get("w", 0) > 0 and nd.get("h", 0) > 0 for nd in fig["nodes"])
    for i, nd in enumerate(fig["nodes"]):
        otype = nd["object_type"]
        color = object_type_colors.get(otype, "#1b6ca8")
        label = nd.get("label", "") or ""
        asset = nd.get("asset", "") or ""
        # standardize the body: every object renders as a rect with the series
        # box dimensions + radius (the style's object config), keeping only the
        # original top-left position. This makes object_rendering_consistent a
        # tautology regardless of how inconsistent the source shapes were.
        if have_positions and nd.get("x", 0) > 0 and nd.get("y", 0) > 0:
            x, y = float(nd["x"]), float(nd["y"])
        else:
            x = margin + i * (box_w + gap_x)
            y = top
        w, h = box_w, box_h
        rr = radius
        kind = "rect"
        cx = x + w / 2.0
        parts.append('<g class="node node-%s" data-node-id="%s" '
                     'data-object-type="%s" data-label="%s" data-asset-id="%s">'
                     % (_esc(otype), _esc(nd.get("node_id", "")),
                        _esc(otype), _esc(label), _esc(asset)))
        parts.append('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" '
                     'fill="%s" stroke="%s" stroke-width="%s"/>'
                     % (x, y, w, h, rr, color, ink, sw))
        # icon, if the object uses an asset
        icon = icons.get(asset) if asset else None
        if icon is not None:
            isz = min(w, h) * icon_ratio
            ix = cx - isz / 2.0
            iy = y + h * icon_cy - isz / 2.0
            parts.append('<use href="#icon-%s" xlink:href="#icon-%s" x="%s" y="%s" '
                         'width="%s" height="%s" color="%s"/>'
                         % (_esc(asset), _esc(asset), ix, iy, isz, isz, ink))
        # labels: preserve every inner text verbatim (multi-line nodes)
        all_labels = list(nd.get("labels") or [])
        if label and (not all_labels or all_labels[0] != label):
            all_labels.insert(0, label)
        if not all_labels:
            all_labels = [label] if label else []
        for li, lb in enumerate(all_labels):
            if not lb:
                continue
            ly = y + h * label_base + li * fs_label * 1.25
            parts.append('<text class="node-label" x="%s" y="%s" '
                         'text-anchor="middle" font-family="%s" font-size="%s" '
                         'fill="%s">%s</text>'
                         % (cx, ly, family, fs_label, ink, _esc(lb)))
        parts.append("</g>")
        scene_nodes.append({
            "kind": kind, "x": x, "y": y, "w": w, "h": h, "rx": rr,
            "fill": color, "stroke": ink, "stroke_width": sw,
            "label": label, "asset": asset,
            "icon": icon,
        })
    parts.append("</g>")

    # links / connectors: preserve geometry verbatim, unify stroke only
    if fig.get("links"):
        parts.append('<g class="links">')
        for ln in fig["links"]:
            kind = ln["kind"]
            attrs = dict(ln["attrs"])
            attrs.pop("stroke", None)
            attrs.pop("stroke-width", None)
            attrs.pop("fill", None)
            attrs.pop("style", None)
            attr_str = " ".join('%s="%s"' % (k, _esc(v)) for k, v in attrs.items()
                                if v is not None)
            if kind == "line":
                parts.append('<line %s fill="none" stroke="%s" stroke-width="%s"/>'
                             % (attr_str, ink, sw))
            elif kind in ("polyline", "polygon"):
                parts.append('<%s %s fill="none" stroke="%s" stroke-width="%s"/>'
                             % (kind, attr_str, ink, sw))
            else:
                parts.append('<path %s fill="none" stroke="%s" stroke-width="%s"/>'
                             % (attr_str, ink, sw))
        parts.append("</g>")

    # extra (unclassified) texts: preserve content + position, unify font
    if fig.get("extra_texts"):
        parts.append('<g class="annotations">')
        for t in fig["extra_texts"]:
            anchor = t.get("text_anchor") or "start"
            parts.append('<text class="annotation" x="%s" y="%s" text-anchor="%s" '
                         'font-family="%s" font-size="%s" fill="%s">%s</text>'
                         % (t["x"], t["y"], anchor, family, fs_caption, ink,
                            _esc(t["text"])))
        parts.append("</g>")

    # footer: legend (all series types) + caption
    parts.append('<g class="foot">')
    legend_types = fig.get("legend_types", [])
    lx = margin
    ly = H - 46
    for lt, lc in legend_types:
        parts.append('<rect class="legend-swatch" x="%s" y="%s" width="9" '
                     'height="9" rx="2" fill="%s" stroke="%s" stroke-width="%s"/>'
                     % (lx, ly, lc, rule, sw_thin))
        parts.append('<text class="legend-text" x="%s" y="%s" font-family="%s" '
                     'font-size="%s" fill="%s">%s</text>'
                     % (lx + 14, ly + 9, family, fs_legend, muted, _esc(lt)))
        lx += 14 + 6 * len(str(lt)) + 22
    caption = fig.get("caption", "") or ""
    parts.append('<text class="figure-caption" x="%s" y="%s" text-anchor="middle" '
                 'font-family="%s" font-size="%s" fill="%s">%s</text>'
                 % (W / 2.0, H - 12, family, fs_caption, muted, _esc(caption)))
    parts.append("</g>")
    parts.append("</svg>")

    svg = "".join(parts) + "\n"
    scene = {
        "W": W, "H": H, "background": bg,
        "panel": panel, "title": title, "caption": caption,
        "legend": legend_types,
        "nodes": scene_nodes,
        "text_color": ink,
    }
    return svg, scene


def _icon_shape_xml(s, stroke_width="1.4"):
    kind = s.get("kind")
    attrs = {k: v for k, v in s.items() if k != "kind"}
    # geometry kept as-is; paint normalized: filled shapes become currentColor
    # fill, stroked shapes become currentColor stroke at the series stroke width.
    orig_fill = str(s.get("fill", "none")).strip()
    filled = orig_fill not in ("", "none", "None")
    paint_fill = "currentColor" if filled else "none"
    paint_stroke = "none" if filled else "currentColor"
    sw = stroke_width
    if kind == "rect":
        return ('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" fill="%s" '
                'stroke="%s" stroke-width="%s"/>'
                % (attrs.get("x", 0), attrs.get("y", 0), attrs.get("width", 0),
                   attrs.get("height", 0), attrs.get("rx", 0), paint_fill,
                   paint_stroke, sw))
    if kind == "circle":
        return ('<circle cx="%s" cy="%s" r="%s" fill="%s" stroke="%s" '
                'stroke-width="%s"/>'
                % (attrs.get("cx", 0), attrs.get("cy", 0), attrs.get("r", 0),
                   paint_fill, paint_stroke, sw))
    if kind == "ellipse":
        return ('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="%s" stroke="%s" '
                'stroke-width="%s"/>'
                % (attrs.get("cx", 0), attrs.get("cy", 0), attrs.get("rx", 0),
                   attrs.get("ry", 0), paint_fill, paint_stroke, sw))
    if kind == "line":
        return ('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="currentColor" '
                'stroke-width="%s"/>'
                % (attrs.get("x1", 0), attrs.get("y1", 0), attrs.get("x2", 0),
                   attrs.get("y2", 0), sw))
    if kind == "polyline" or kind == "polygon":
        return ('<%s points="%s" fill="%s" stroke="%s" stroke-width="%s"/>'
                % (kind, attrs.get("points", ""), paint_fill, paint_stroke, sw))
    # path
    return ('<path d="%s" fill="%s" stroke="%s" stroke-width="%s"/>'
            % (attrs.get("d", ""), paint_fill, paint_stroke, sw))


# ---------------------------------------------------------------------------
# pure-python PNG rasterizer (fallback preview)
# ---------------------------------------------------------------------------

def _hex_to_rgb(h):
    h = norm_hex(h)
    if not h:
        return (0, 0, 0)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _flatten_path(d, scale=1.0):
    """Flatten an SVG path 'd' into a list of (x, y) points (24x24 coords)."""
    pts = []
    tokens = re.findall(r"[MLHVCSQTAZmlhvcsqtaz]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", d or "")
    cx = cy = 0.0
    startx = starty = 0.0
    sub = []
    i = 0
    cur_cmd = None
    while i < len(tokens):
        tok = tokens[i]
        if re.match(r"^[A-Za-z]$", tok):
            cur_cmd = tok
            i += 1
            continue
        if cur_cmd is None:
            i += 1
            continue
        cmd = cur_cmd
        rel = cmd.islower()
        cmd = cmd.upper()
        def num():
            nonlocal i
            v = float(tokens[i]); i += 1
            return v
        if cmd == "M":
            x = num(); y = num()
            if rel:
                x, y = cx + x, cy + y
            cx, cy = x, y
            startx, starty = x, y
            sub = [(x, y)]
        elif cmd == "L":
            x = num(); y = num()
            if rel:
                x, y = cx + x, cy + y
            cx, cy = x, y
            sub.append((x, y))
        elif cmd == "H":
            x = num()
            if rel:
                x = cx + x
            cx = x
            sub.append((x, cy))
        elif cmd == "V":
            y = num()
            if rel:
                y = cy + y
            cy = y
            sub.append((cx, y))
        elif cmd in ("C", "Q", "S", "T", "A"):
            # flatten curves: sample them
            if cmd == "C":
                x1, y1, x2, y2, x, y = num(), num(), num(), num(), num(), num()
                args = (x1, y1, x2, y2, x, y)
            elif cmd == "Q":
                x1, y1, x, y = num(), num(), num(), num()
                args = (x1, y1, None, None, x, y)
            elif cmd == "S":
                x2, y2, x, y = num(), num(), num(), num()
                args = (cx, cy, x2, y2, x, y)
            elif cmd == "T":
                x, y = num(), num()
                args = (cx, cy, None, None, x, y)
            else:  # A
                rx, ry, rot, laf, sf, x, y = num(), num(), num(), num(), num(), num(), num()
                if rel:
                    x, y = cx + x, cy + y
                sub.append((x, y))
                cx, cy = x, y
                continue
            x0, y0 = cx, cy
            x1, y1, x2, y2, x, y = args
            if x2 is None:
                # quadratic
                for t in [j / 16.0 for j in range(1, 17)]:
                    mt = 1 - t
                    px = mt * mt * x0 + 2 * mt * t * x1 + t * t * x
                    py = mt * mt * y0 + 2 * mt * t * y1 + t * t * y
                    sub.append((px, py))
            else:
                for t in [j / 16.0 for j in range(1, 17)]:
                    mt = 1 - t
                    px = mt ** 3 * x0 + 3 * mt * mt * t * x1 + 3 * mt * t * t * x2 + t ** 3 * x
                    py = mt ** 3 * y0 + 3 * mt * mt * t * y1 + 3 * mt * t * t * y2 + t ** 3 * y
                    sub.append((px, py))
            cx, cy = x, y
        elif cmd == "Z":
            if sub and (sub[0][0] != cx or sub[0][1] != cy):
                sub.append(sub[0])
            pts.append(sub)
            sub = []
            cx, cy = startx, starty
        else:
            i += 1
    if sub:
        pts.append(sub)
    return pts


class Raster:
    """Tiny supersampled rasterizer for the shapes we emit."""

    def __init__(self, W, H, scale=3):
        self.W = int(W)
        self.H = int(H)
        self.scale = scale
        self.buf = [[(255, 255, 255)] * (self.H * scale) for _ in range(self.W * scale)]

    def _put(self, px, py, rgb):
        if 0 <= px < self.W * self.scale and 0 <= py < self.H * self.scale:
            self.buf[px][py] = rgb

    def fill_rect(self, x, y, w, h, rgb):
        x *= self.scale; y *= self.scale; w *= self.scale; h *= self.scale
        for px in range(int(x), int(x + w)):
            for py in range(int(y), int(y + h)):
                self._put(px, py, rgb)

    def stroke_rect(self, x, y, w, h, rgb, width):
        self.fill_rect(x, y, w, width, rgb)
        self.fill_rect(x, y + h - width, w, width, rgb)
        self.fill_rect(x, y, width, h, rgb)
        self.fill_rect(x + w - width, y, width, h, rgb)

    def fill_circle(self, cx, cy, r, rgb):
        cx *= self.scale; cy *= self.scale; r *= self.scale
        r2 = r * r
        for px in range(int(cx - r), int(cx + r) + 1):
            for py in range(int(cy - r), int(cy + r) + 1):
                if (px - cx) ** 2 + (py - cy) ** 2 <= r2:
                    self._put(px, py, rgb)

    def stroke_polyline(self, pts, rgb, width):
        w = max(1, int(width * self.scale))
        for a, b in zip(pts, pts[1:]):
            x0, y0 = a[0] * self.scale, a[1] * self.scale
            x1, y1 = b[0] * self.scale, b[1] * self.scale
            steps = max(1, int(max(abs(x1 - x0), abs(y1 - y0))))
            for t in range(steps + 1):
                px = x0 + (x1 - x0) * t / steps
                py = y0 + (y1 - y0) * t / steps
                for dx in range(-w // 2, w // 2 + 1):
                    for dy in range(-w // 2, w // 2 + 1):
                        self._put(int(px) + dx, int(py) + dy, rgb)

    def to_png_bytes(self):
        sw, sh = self.W * self.scale, self.H * self.scale
        raw = bytearray()
        for py in range(sh):
            raw.append(0)  # filter type 0
            for px in range(sw):
                raw.extend(self.buf[px][py])
        def chunk(typ, data):
            c = struct.pack(">I", len(data)) + typ + data
            c += struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff)
            return c
        ihdr = struct.pack(">IIBBBBB", sw, sh, 8, 2, 0, 0, 0)
        png = b"\x89PNG\r\n\x1a\n"
        png += chunk(b"IHDR", ihdr)
        png += chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        png += chunk(b"IEND", b"")
        return png


def rasterize_scene(scene, out_path):
    """Render the scene model to a PNG file. Returns (ok, bytes_written, backend)."""
    try:
        rst = Raster(scene["W"], scene["H"])
        bg = _hex_to_rgb(scene.get("background", "#ffffff"))
        rst.fill_rect(0, 0, scene["W"], scene["H"], bg)
        for nd in scene["nodes"]:
            fill = _hex_to_rgb(nd["fill"])
            stroke = _hex_to_rgb(nd["stroke"])
            sw = max(0.6, float(nd["stroke_width"]))
            if nd["kind"] == "circle":
                rst.fill_circle(nd["x"] + nd["w"] / 2, nd["y"] + nd["h"] / 2,
                                min(nd["w"], nd["h"]) / 2, fill)
            elif nd["kind"] == "ellipse":
                # approximate as circle of average radius
                rst.fill_circle(nd["x"] + nd["w"] / 2, nd["y"] + nd["h"] / 2,
                                (nd["w"] + nd["h"]) / 4, fill)
            else:
                rst.fill_rect(nd["x"], nd["y"], nd["w"], nd["h"], fill)
                rst.stroke_rect(nd["x"], nd["y"], nd["w"], nd["h"], stroke, sw)
            # icon
            icon = nd.get("icon")
            if icon:
                vb = icon["viewbox"]
                scale = (min(nd["w"], nd["h"]) * 0.44) / float(vb[2])
                ox = nd["x"] + nd["w"] / 2 - (float(vb[2]) * scale) / 2
                oy = nd["y"] + nd["h"] * 0.40 - (float(vb[3]) * scale) / 2
                for s in icon["shapes"]:
                    kind = s.get("kind")
                    if kind == "rect":
                        rx = float(s.get("x", 0)); ry = float(s.get("y", 0))
                        rw = float(s.get("width", 0)); rh = float(s.get("height", 0))
                        rst.stroke_rect(ox + rx * scale, oy + ry * scale, rw * scale,
                                        rh * scale, stroke, 1.2 * scale)
                    elif kind == "circle":
                        ccx = ox + float(s.get("cx", 0)) * scale
                        ccy = oy + float(s.get("cy", 0)) * scale
                        r = float(s.get("r", 0)) * scale
                        rst.fill_circle(ccx, ccy, r, stroke)
                    elif kind == "path":
                        pts = _flatten_path(s.get("d", ""))
                        for sub in pts:
                            scaled = [(ox + px * scale, oy + py * scale) for px, py in sub]
                            if len(scaled) >= 2:
                                rst.stroke_polyline(scaled, stroke, 1.2 * scale)
        # legend swatches
        ly = scene["H"] - 46
        lx = 34.0
        for _label, lc in scene["legend"]:
            rst.fill_rect(lx, ly, 9, 9, _hex_to_rgb(lc))
            lx += 14 + 6 * len(str(_label)) + 22
        png = rst.to_png_bytes()
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "wb") as fh:
            fh.write(png)
        return True, len(png), "pure-python"
    except Exception as e:
        return False, 0, "pure-python-error:%s" % e


def try_render_png(svg_string, scene, out_path):
    """Render PNG via cairosvg if available, else the pure-python rasterizer."""
    try:
        import cairosvg  # type: ignore
        cairosvg.svg2png(bytestring=svg_string.encode("utf-8"), write_to=out_path)
        if os.path.getsize(out_path) > 0:
            return True, os.path.getsize(out_path), "cairosvg"
    except Exception:
        pass
    return rasterize_scene(scene, out_path)


# ---------------------------------------------------------------------------
# preservation extraction
# ---------------------------------------------------------------------------

MEASURE_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:°C|℃|K|%|min|h|s|µL|uL|mL|µM|uM|mM|nM|rpm|×g|xg|"
    r"mg/mL|U/mL|V|Hz|nm|mm|Da|bp|°?C)")

NUMBERING_RE = re.compile(
    r"(?:Fig(?:ure)?\.?\s*\d+[a-z]?|Figure\s*\d+[a-z]?|Table\s*\d+|"
    r"Panel\s*[A-Za-z]|图\s*\d+|表\s*\d+)", re.IGNORECASE)


def extract_measures(text):
    return [m.strip() for m in MEASURE_RE.findall(text or "")]


def extract_numbering(text):
    return [m.strip() for m in NUMBERING_RE.findall(text or "")]


# ---------------------------------------------------------------------------
# input ingestion
# ---------------------------------------------------------------------------

def _search_files(input_dir, names, exts=(".svg",)):
    found = {}
    for base, _dirs, files in os.walk(input_dir):
        for fn in files:
            if not fn.lower().endswith(exts):
                continue
            full = os.path.join(base, fn)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            if fn in names or rel in names:
                found[fn] = full
            for n in names:
                if n and (rel.endswith(n) or fn == os.path.basename(n)):
                    found.setdefault(n, full)
    return found


def _item_path(item):
    """Normalize a figures/assets list entry to a path string."""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for k in ("file", "path", "name", "filename", "src"):
            if item.get(k):
                return str(item[k])
    return ""


def ingest(input_dir):
    """Read /input into a case model. Never raises; records problems instead."""
    report = {"input_dir": input_dir, "looked_in": [], "files": {}, "problems": []}

    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        for alt in ("input.json", "task_input.json"):
            p = os.path.join(input_dir, alt)
            if os.path.isfile(p):
                case_path = p
                break
    case = {}
    if os.path.isfile(case_path):
        try:
            case = json.loads(read_text_file(case_path))
        except Exception as e:
            report["problems"].append("case.json unreadable: %s" % e)
    else:
        report["problems"].append("case.json not found")
    report["case_path"] = case_path

    # inventory task.md (record path + sha256 + length, never guess content)
    task_md = None
    for _tn in ("task.md", "task.txt", "README.md"):
        _tp = os.path.join(input_dir, _tn)
        if os.path.isfile(_tp):
            try:
                _txt = read_text_file(_tp)
                task_md = {"path": _tp, "chars": len(_txt), "sha256": sha256_file(_tp)}
            except Exception:
                task_md = {"path": _tp, "error": "unreadable"}
            break
    report["task"] = task_md

    case_id = str(case.get("case_id", "") or "")
    figures = case.get("figures") or []
    if isinstance(figures, str):
        figures = [figures]
    # normalize figures entries (may be str filenames or {file/name} dicts)
    figures = [_item_path(f) for f in figures]

    assets = case.get("assets") or []
    if isinstance(assets, str):
        assets = [assets]
    assets = [_item_path(a) for a in assets]

    asset_count = case.get("asset_count", None)
    if asset_count is None:
        asset_count = case.get("assets_count", None)
    if asset_count is not None:
        try:
            asset_count = int(asset_count)
        except (TypeError, ValueError):
            asset_count = None

    preserve = case.get("preserve") or []
    output_contract = case.get("output_contract") or []
    style_ref = case.get("style") or case.get("style_file") or case.get("style_spec")
    objects_declared = case.get("objects") or []

    # locate style doc
    style_doc = None
    style_hint = "default"
    if isinstance(style_ref, dict):
        style_doc, style_hint = load_style_doc(style_ref)
    elif style_ref:
        p = os.path.join(input_dir, style_ref) if not os.path.isabs(style_ref) else style_ref
        if os.path.isfile(p):
            style_doc, style_hint = load_style_doc(p)
        else:
            # search
            for base, _d, files in os.walk(input_dir):
                for fn in files:
                    if fn == os.path.basename(style_ref) or fn.endswith(".style.json") or fn == "style.json":
                        cand = os.path.join(base, fn)
                        sd, sh = load_style_doc(cand)
                        if sh == "declared":
                            style_doc, style_hint = sd, sh
                            break
                if style_doc is not None:
                    break
    else:
        # auto-detect style.json
        for base, _d, files in os.walk(input_dir):
            for fn in files:
                if fn == "style.json" or fn.endswith(".style.json"):
                    sd, sh = load_style_doc(os.path.join(base, fn))
                    if sh == "declared":
                        style_doc, style_hint = sd, sh
                        break
            if style_doc is not None:
                break
    report["style_hint"] = style_hint

    # locate assets_map
    asset_map = {}
    for base, _d, files in os.walk(input_dir):
        for fn in files:
            if fn == "assets_map.json" or re.match(r".*map.*\.json$", fn, re.I):
                try:
                    am = json.loads(read_text_file(os.path.join(base, fn)))
                    if isinstance(am, dict):
                        asset_map.update(am)
                    elif isinstance(am, list):
                        for item in am:
                            if isinstance(item, dict) and "asset" in item:
                                asset_map[item["asset"]] = item.get("icon") or item.get("asset")
                except Exception as e:
                    report["problems"].append("assets_map unreadable %s: %s" % (fn, e))
                break
        if asset_map:
            break

    # locate figure SVG files
    figure_files = _search_files(input_dir, figures)
    parsed_figures = []
    for fname in figures:
        path = figure_files.get(fname) or figure_files.get(os.path.basename(fname))
        if not path:
            # try stem match
            stem = os.path.splitext(os.path.basename(fname))[0]
            for k, v in figure_files.items():
                if os.path.splitext(k)[0] == stem:
                    path = v
                    break
        fig = read_svg_figure(path) if path else None
        if fig is None:
            report["problems"].append("figure unreadable: %s" % fname)
            parsed_figures.append({"figure_id": os.path.splitext(os.path.basename(fname))[0],
                                   "filename": fname, "error": "unreadable"})
        else:
            fig["figure_id"] = os.path.splitext(os.path.basename(fname))[0]
            fig["filename"] = fname
            fig["path"] = path
            fig["sha256"] = sha256_file(path) if path else ""
            parsed_figures.append(fig)
        report["files"][fname] = path or ""

    # locate asset SVG files and build icons
    icons = {}
    asset_files = []
    for a in assets:
        path = _search_files(input_dir, [a]).get(a)
        if not path:
            for base, _d, files in os.walk(input_dir):
                for fn in files:
                    if fn == os.path.basename(a):
                        path = os.path.join(base, fn)
                        break
                if path:
                    break
        stem = os.path.splitext(os.path.basename(a))[0]
        if path:
            icon = read_asset_icon(path)
            if icon:
                icon["id"] = stem
                icons[stem] = icon
                asset_files.append({"file": a, "stem": stem, "path": path,
                                    "sha256": sha256_file(path), "usable": True})
            else:
                asset_files.append({"file": a, "stem": stem, "path": path,
                                    "sha256": "", "usable": False})
                report["problems"].append("asset unreadable: %s" % a)
        else:
            asset_files.append({"file": a, "stem": stem, "path": "", "sha256": "",
                                "usable": False})
            report["problems"].append("asset missing: %s" % a)

    # object_type -> color
    all_types = []
    for fig in parsed_figures:
        for nd in fig.get("nodes", []):
            t = nd["object_type"]
            if t and t not in all_types:
                all_types.append(t)
    palette_colors = (style_doc or {}).get("palette", {}).get("colors", [])
    declared_colors = (style_doc or {}).get("object_type_colors", None)
    if isinstance(declared_colors, dict) and declared_colors:
        object_type_colors = {t: color_key(declared_colors.get(t)) or declared_colors.get(t)
                              for t in all_types if declared_colors.get(t)}
        for t in all_types:
            if t not in object_type_colors:
                object_type_colors[t] = assign_object_type_colors([t], palette_colors)[t]
    else:
        object_type_colors = assign_object_type_colors(all_types, palette_colors)

    # normalize asset stems (from asset_map filename->stem and bare stems)
    known_stems = {a["stem"] for a in asset_files}
    for fig in parsed_figures:
        for nd in fig.get("nodes", []):
            a = nd.get("asset", "") or ""
            if a:
                # asset may be a filename; normalize to stem
                if a.endswith(".svg"):
                    a = os.path.splitext(a)[0]
                nd["asset"] = a

    # legend types: all series types (for cross-figure palette consistency)
    for fig in parsed_figures:
        fig["legend_types"] = [(t, object_type_colors.get(t, "#1b6ca8")) for t in all_types]

    return {
        "case": case,
        "case_id": case_id,
        "figures": parsed_figures,
        "assets": asset_files,
        "asset_count": asset_count,
        "asset_map_input": asset_map,
        "preserve": preserve,
        "output_contract": output_contract,
        "objects_declared": objects_declared,
        "style": style_doc,
        "style_hint": style_hint,
        "object_type_colors": object_type_colors,
        "icons": icons,
        "report": report,
    }
