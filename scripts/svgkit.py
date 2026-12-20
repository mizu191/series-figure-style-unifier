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


# ---------------------------------------------------------------------------
# SVG reading: figures
# ---------------------------------------------------------------------------

def _matmul(a, b):
    """Compose two SVG affine matrices (a b c d e f)."""
    return (
        a[0] * b[0] + a[2] * b[1],
        a[1] * b[0] + a[3] * b[1],
        a[0] * b[2] + a[2] * b[3],
        a[1] * b[2] + a[3] * b[3],
        a[0] * b[4] + a[2] * b[5] + a[4],
        a[1] * b[4] + a[3] * b[5] + a[5],
    )


def _parse_transform(value):
    matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for match in re.finditer(r"([A-Za-z]+)\s*\(([^)]*)\)", str(value or "")):
        op = match.group(1)
        nums = [float(v) for v in re.findall(
            r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", match.group(2))]
        if op == "matrix" and len(nums) == 6:
            current = tuple(nums)
        elif op == "translate" and nums:
            current = (1, 0, 0, 1, nums[0], nums[1] if len(nums) > 1 else 0)
        elif op == "scale" and nums:
            current = (nums[0], 0, 0, nums[1] if len(nums) > 1 else nums[0], 0, 0)
        elif op == "rotate" and nums:
            theta = math.radians(nums[0])
            current = (math.cos(theta), math.sin(theta), -math.sin(theta), math.cos(theta), 0, 0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                current = _matmul(_matmul((1, 0, 0, 1, cx, cy), current),
                                  (1, 0, 0, 1, -cx, -cy))
        elif op == "skewX" and nums:
            current = (1, 0, math.tan(math.radians(nums[0])), 1, 0, 0)
        elif op == "skewY" and nums:
            current = (1, math.tan(math.radians(nums[0])), 0, 1, 0, 0)
        else:
            continue
        matrix = _matmul(matrix, current)
    return matrix


def _element_matrix(elem, parent_map):
    """World transform for an element, including all ancestor <g> transforms."""
    transforms = []
    current = elem
    while current is not None:
        value = elem_attr(current, "transform", None)
        if value:
            transforms.append(value)
        current = parent_map.get(current)
    if not transforms:
        return None
    matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for value in reversed(transforms):
        matrix = _matmul(matrix, _parse_transform(value))
    return matrix


def _apply_matrix(matrix, point):
    x, y = point
    return (matrix[0] * x + matrix[2] * y + matrix[4],
            matrix[1] * x + matrix[3] * y + matrix[5])


def _transformed_box(x, y, w, h, matrix):
    if matrix is None:
        return x, y, w, h
    points = [_apply_matrix(matrix, p) for p in
              ((x, y), (x + w, y), (x, y + h), (x + w, y + h))]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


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

    parent_map = {child: parent for parent in root.iter() for child in parent}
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
        "markers": [],
        "uses": [],
        "all_fills": [],
        "all_stroke_widths": [],
    }

    # Definition subtrees are reusable resources, not visible connectors or
    # figure annotations. Keep their marker XML for re-emission and exclude
    # their descendants from link/text classification.
    definition_descendants = set()
    for container in root.iter():
        if local_tag(container.tag) in ("defs", "symbol", "marker"):
            for descendant in container.iter():
                definition_descendants.add(id(descendant))
    for marker in root.iter():
        if local_tag(marker.tag) == "marker" and elem_attr(marker, "id", None):
            try:
                fig["markers"].append(ET.tostring(marker, encoding="unicode"))
            except Exception:
                pass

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

    # collect all visible <text> (definitions are not figure text)
    text_elems = [t for t in findall_local(root, "text")
                  if id(t) not in definition_descendants]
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
        shape_attrs = {}
        if shape is not None:
            shape_attrs = {k: v for k, v in shape.attrib.items()
                           if k not in ("fill", "stroke", "stroke-width", "style")}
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
            elif shape_kind in ("path", "polygon"):
                points = []
                if shape_kind == "path":
                    for subpath in _flatten_path(elem_attr(shape, "d", "")):
                        points.extend(subpath)
                else:
                    nums = [parse_len(v, 0) for v in re.split(
                        r"[,\s]+", (elem_attr(shape, "points", "") or "").strip()) if v]
                    points = list(zip(nums[0::2], nums[1::2]))
                if points:
                    xs, ys = [p[0] for p in points], [p[1] for p in points]
                    sx, sy = min(xs), min(ys)
                    sw, sh = max(xs) - sx, max(ys) - sy
            else:
                sw = parse_len(elem_attr(shape, "width"), 0)
                sh = parse_len(elem_attr(shape, "height"), 0)
                srx = parse_len(elem_attr(shape, "rx"), 0)
            sfill = color_key(elem_attr(shape, "fill", "#ffffff"))
            sstroke = color_key(elem_attr(shape, "stroke", None))
            ssw = parse_len(elem_attr(shape, "stroke-width"), 0)
        shape_transform = _element_matrix(shape, parent_map) if shape is not None else None
        if shape_transform is not None and sw > 0 and sh > 0:
            sx, sy, sw, sh = _transformed_box(sx, sy, sw, sh, shape_transform)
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
            "shape_attrs": shape_attrs,
            "transform": shape_transform,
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
        if t not in ("line", "path", "polyline", "polygon", "rect", "circle", "ellipse"):
            continue
        if _in_node_group(el) or id(el) in definition_descendants:
            continue
        cls = elem_attr(el, "class", "") or ""
        if "legend" in cls or "swatch" in cls or "bg" in cls or "canvas" in cls:
            continue
        # Skip an unclassified full-canvas background; other standalone shapes
        # are scientific/annotation graphics and must not be dropped.
        if t == "rect":
            is_canvas = (abs(parse_len(elem_attr(el, "x"), 0)) < 1e-9 and
                         abs(parse_len(elem_attr(el, "y"), 0)) < 1e-9 and
                         abs(parse_len(elem_attr(el, "width"), 0) - float(w)) < 1e-6 and
                         abs(parse_len(elem_attr(el, "height"), 0) - float(h)) < 1e-6)
            if is_canvas:
                continue
        fig["links"].append({
            "kind": t,
            "attrs": {k: v for k, v in el.attrib.items()},
            "transform": _element_matrix(el, parent_map),
        })

    # Actual icon instances, used to verify that an asset was rendered rather
    # than merely named in a data-asset-id attribute.
    for el in root.iter():
        if local_tag(el.tag) != "use":
            continue
        href = elem_attr(el, "href", None) or elem_attr(el, "xlink:href", None)
        if href:
            fig["uses"].append(href)

    # Extra texts: preserve unclassified annotations and any secondary title /
    # panel / caption elements. Only the one primary element emitted in the
    # standardized header/footer is excluded here.
    selected_special = set()
    for t in text_elems:
        cls = elem_attr(t, "class", "") or ""
        txt = text_content(t).strip()
        if not txt or _in_node_group(t) or id(t) in definition_descendants:
            continue
        if "legend" in cls:
            continue
        special_kind = None
        if "title" in cls:
            special_kind = "title"
        elif "panel" in cls:
            special_kind = "panel"
        elif "caption" in cls:
            special_kind = "caption"
        if id(t) == id(title_elem) and txt == (fig.get("title") or ""):
            continue
        if special_kind is not None:
            selected_key = (special_kind, txt)
            if txt == (fig.get(special_kind) or "") and selected_key not in selected_special:
                selected_special.add(selected_key)
                continue
            # A secondary element of the same class falls through and is kept
            # as an annotation instead of being silently discarded.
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


def assign_object_type_colors(object_types, palette_colors, initial_used=None):
    """Deterministic type -> color from palette slots (first-seen order).

    ``initial_used`` reserves colours already pinned by a reused style spec, so
    several newly introduced types cannot all receive the first palette slot.
    """
    mapping = {}
    used = {color_key(c) or c for c in (initial_used or []) if c}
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
    elif src_orient == "square" and W != H:
        # A square source must stay square; v2 accidentally made it landscape.
        W = H = max(W, H)

    # Map the original viewBox into the unified canvas with one uniform affine
    # transform. Existing 760x420 cases therefore remain byte-for-byte in the
    # same positions, while larger/smaller canvases cannot fall outside the
    # output. Node shape kind and dimensions are preserved, not standardized.
    source_box = (fig.get("canvas") or {}).get("viewbox") or [
        0.0, 0.0, (fig.get("canvas") or {}).get("width", W),
        (fig.get("canvas") or {}).get("height", H)]
    src_x, src_y = float(source_box[0]), float(source_box[1])
    src_w = float(source_box[2]) or float((fig.get("canvas") or {}).get("width", W))
    src_h = float(source_box[3]) or float((fig.get("canvas") or {}).get("height", H))
    geom_scale = min(W / src_w, H / src_h) if src_w > 0 and src_h > 0 else 1.0
    geom_ox = (W - src_w * geom_scale) / 2.0 - src_x * geom_scale
    geom_oy = (H - src_h * geom_scale) / 2.0 - src_y * geom_scale
    geom_transform = "translate(%s %s) scale(%s)" % (geom_ox, geom_oy, geom_scale)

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
    if icons or fig.get("markers"):
        parts.append("<defs>")
        for icon in icons.values():
            parts.append('<symbol id="icon-%s" viewBox="%s">'
                         % (_esc(icon["id"]), " ".join(str(v) for v in icon["viewbox"])))
            for s in icon["shapes"]:
                parts.append(_icon_shape_xml(s, stroke_width=icon_sw))
            parts.append("</symbol>")
        # Marker ids and marker-end/marker-start references survive verbatim.
        # Paint is normalized so arrows follow the same series ink colour.
        for marker in fig.get("markers", []):
            normalized = re.sub(r'#[0-9a-fA-F]{6}', str(ink), marker)
            normalized = re.sub(r'stroke-width="[^"]*"',
                                'stroke-width="%s"' % icon_sw, normalized)
            parts.append(normalized)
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

    # Preserve each usable source position independently. Only genuinely
    # unmeasurable nodes use a two-dimensional fallback grid (never reflow the
    # whole figure merely because one path lacks a simple width/height).
    gap_y = float(obj.get("gap_y", 70))
    grid_cols = max(1, int((W - 2 * margin + gap_x) // (box_w + gap_x)))
    for i, nd in enumerate(fig["nodes"]):
        otype = nd["object_type"]
        color = object_type_colors.get(otype, "#1b6ca8")
        label = nd.get("label", "") or ""
        asset = nd.get("asset", "") or ""
        has_position = nd.get("w", 0) > 0 and nd.get("h", 0) > 0
        if has_position:
            x = float(nd["x"]) * geom_scale + geom_ox
            y = float(nd["y"]) * geom_scale + geom_oy
            w = float(nd["w"]) * geom_scale
            h = float(nd["h"]) * geom_scale
            rr = float(nd.get("rx", 0) or radius) * geom_scale
        else:
            x = margin + (i % grid_cols) * (box_w + gap_x)
            y = top + (i // grid_cols) * (box_h + gap_y)
            w, h = box_w, box_h
            rr = radius
        kind = nd.get("kind", "rect")
        cx = x + w / 2.0
        parts.append('<g class="node node-%s" data-node-id="%s" '
                     'data-object-type="%s" data-label="%s" data-asset-id="%s">'
                     % (_esc(otype), _esc(nd.get("node_id", "")),
                        _esc(otype), _esc(label), _esc(asset)))
        if kind == "circle":
            parts.append('<circle cx="%s" cy="%s" r="%s" fill="%s" '
                         'stroke="%s" stroke-width="%s"/>'
                         % (cx, y + h / 2.0, min(w, h) / 2.0, color, ink, sw))
        elif kind == "ellipse":
            parts.append('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="%s" '
                         'stroke="%s" stroke-width="%s"/>'
                         % (cx, y + h / 2.0, w / 2.0, h / 2.0, color, ink, sw))
        elif (has_position and nd.get("shape_attrs") and
              (kind in ("path", "polygon") or nd.get("transform") is not None)):
            raw_attrs = dict(nd["shape_attrs"])
            raw_attrs.pop("transform", None)
            raw_attrs.pop("vector-effect", None)
            attr_str = " ".join('%s="%s"' % (k, _esc(v)) for k, v in raw_attrs.items())
            world = nd.get("transform")
            matrix_suffix = (" matrix(%s)" % " ".join(str(v) for v in world)) if world else ""
            parts.append('<%s %s transform="%s" fill="%s" stroke="%s" '
                         'stroke-width="%s" vector-effect="non-scaling-stroke"/>'
                         % (kind, attr_str, _esc(geom_transform + matrix_suffix), color, ink, sw))
        else:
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
            "label": label, "labels": all_labels, "label_base": label_base,
            "asset": asset, "icon": icon,
        })
    parts.append("</g>")

    # Links/connectors retain their geometry, arrow references and any original
    # transform. The group applies the same canvas mapping as the node bodies.
    if fig.get("links"):
        parts.append('<g class="links" transform="%s">' % _esc(geom_transform))
        for ln in fig["links"]:
            kind = ln["kind"]
            attrs = dict(ln["attrs"])
            original_fill = str(attrs.get("fill", "none")).strip()
            for paint_attr in ("stroke", "stroke-width", "fill", "style", "vector-effect", "transform"):
                attrs.pop(paint_attr, None)
            attr_str = " ".join('%s="%s"' % (k, _esc(v)) for k, v in attrs.items()
                                if v is not None)
            if ln.get("transform") is not None:
                attr_str += ' transform="matrix(%s)"' % " ".join(
                    str(v) for v in ln["transform"])
            fill_value = "none" if kind == "line" or original_fill in ("", "none") else ink
            parts.append('<%s %s fill="%s" stroke="%s" stroke-width="%s" '
                         'vector-effect="non-scaling-stroke"/>'
                         % (kind, attr_str, fill_value, ink, sw))
        parts.append("</g>")

    # extra (unclassified) texts: preserve content + position, unify font
    if fig.get("extra_texts"):
        parts.append('<g class="annotations">')
        for t in fig["extra_texts"]:
            anchor = t.get("text_anchor") or "start"
            tx = float(t["x"]) * geom_scale + geom_ox
            ty = float(t["y"]) * geom_scale + geom_oy
            parts.append('<text class="annotation" x="%s" y="%s" text-anchor="%s" '
                         'font-family="%s" font-size="%s" fill="%s">%s</text>'
                         % (tx, ty, anchor, family, fs_caption, ink,
                            _esc(t["text"])))
        parts.append("</g>")

    # Footer legend: preserve original legend wording, then append any series
    # types not already named. This keeps both existing_text_preserved and a
    # consistent cross-figure legend palette true at the same time.
    parts.append('<g class="foot">')
    base_legend = list(fig.get("legend_types", []))
    base_colors = dict(base_legend)
    legend_types = []
    seen_legend = set()
    for label in fig.get("legend", []):
        if label and label not in seen_legend:
            fallback = base_legend[len(legend_types) % len(base_legend)][1] if base_legend else rule
            legend_types.append((label, base_colors.get(label, fallback)))
            seen_legend.add(label)
    for label, color in base_legend:
        if label not in seen_legend:
            legend_types.append((label, color))
            seen_legend.add(label)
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
        "links": fig.get("links", []),
        "annotations": [
            {"x": float(t["x"]) * geom_scale + geom_ox,
             "y": float(t["y"]) * geom_scale + geom_oy,
             "text": t["text"], "anchor": t.get("text_anchor") or "start"}
            for t in fig.get("extra_texts", [])],
        "geometry": {"scale": geom_scale, "ox": geom_ox, "oy": geom_oy},
        "font_sizes": {"title": fs_title, "panel": fs_panel, "label": fs_label,
                       "legend": fs_legend, "caption": fs_caption},
        "margin": margin,
        "text_color": ink, "muted": muted,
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


# A tiny 5x7 bitmap alphabet for the dependency-free preview. The SVG always
# retains exact Unicode text; this fallback merely keeps scientific labels and
# values visible in the PNG when no SVG rendering backend is available.
_FONT_5X7 = {
    "A": "01110 10001 10001 11111 10001 10001 10001",
    "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01111 10000 10000 10000 10000 10000 01111",
    "D": "11110 10001 10001 10001 10001 10001 11110",
    "E": "11111 10000 10000 11110 10000 10000 11111",
    "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01111 10000 10000 10111 10001 10001 01111",
    "H": "10001 10001 10001 11111 10001 10001 10001",
    "I": "11111 00100 00100 00100 00100 00100 11111",
    "J": "00111 00010 00010 00010 10010 10010 01100",
    "K": "10001 10010 10100 11000 10100 10010 10001",
    "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001",
    "N": "10001 11001 10101 10011 10001 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110",
    "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101",
    "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110",
    "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110",
    "V": "10001 10001 10001 10001 10001 01010 00100",
    "W": "10001 10001 10001 10101 10101 11011 10001",
    "X": "10001 10001 01010 00100 01010 10001 10001",
    "Y": "10001 10001 01010 00100 00100 00100 00100",
    "Z": "11111 00001 00010 00100 01000 10000 11111",
    "0": "01110 10001 10011 10101 11001 10001 01110",
    "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111",
    "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010",
    "5": "11111 10000 10000 11110 00001 00001 11110",
    "6": "01110 10000 10000 11110 10001 10001 01110",
    "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110",
    "9": "01110 10001 10001 01111 00001 00001 01110",
    " ": "00000 00000 00000 00000 00000 00000 00000",
    ".": "00000 00000 00000 00000 00000 00110 00110",
    ",": "00000 00000 00000 00000 00110 00110 00100",
    ":": "00000 00110 00110 00000 00110 00110 00000",
    ";": "00000 00110 00110 00000 00110 00110 00100",
    "-": "00000 00000 00000 11111 00000 00000 00000",
    "+": "00000 00100 00100 11111 00100 00100 00000",
    "=": "00000 00000 11111 00000 11111 00000 00000",
    "/": "00001 00010 00010 00100 01000 01000 10000",
    "(": "00010 00100 01000 01000 01000 00100 00010",
    ")": "01000 00100 00010 00010 00010 00100 01000",
    "[": "01110 01000 01000 01000 01000 01000 01110",
    "]": "01110 00010 00010 00010 00010 00010 01110",
    "%": "11001 11010 00010 00100 01000 01011 10011",
    "°": "01100 10010 01100 00000 00000 00000 00000",
    "_": "00000 00000 00000 00000 00000 00000 11111",
    "?": "01110 10001 00001 00010 00100 00000 00100",
    "!": "00100 00100 00100 00100 00100 00000 00100",
    "*": "00000 10101 01110 11111 01110 10101 00000",
    "<": "00010 00100 01000 10000 01000 00100 00010",
    ">": "01000 00100 00010 00001 00010 00100 01000",
}


class Raster:
    """Tiny supersampled rasterizer for the shapes and labels we emit."""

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

    def text(self, x, baseline_y, value, rgb, font_size=11, anchor="start"):
        """Draw a readable 5x7 preview label on an SVG text baseline."""
        value = str(value or "")
        if not value:
            return
        unit = max(0.35, float(font_size) / 7.0)
        width = max(1, len(value) * 6 - 1) * unit
        if anchor == "middle":
            x -= width / 2.0
        elif anchor == "end":
            x -= width
        top = baseline_y - 7 * unit
        for index, char in enumerate(value):
            glyph = _FONT_5X7.get(char.upper(), _FONT_5X7.get(char, _FONT_5X7["?"]))
            for row, bits in enumerate(glyph.split()):
                for col, bit in enumerate(bits):
                    if bit == "1":
                        self.fill_rect(x + (index * 6 + col) * unit,
                                       top + row * unit, unit, unit, rgb)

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
        ink = _hex_to_rgb(scene.get("text_color", "#1c1c1c"))
        muted = _hex_to_rgb(scene.get("muted", "#5a5a5a"))
        fonts = scene.get("font_sizes", {})

        # Connectors first, so object bodies occlude their endpoints as in SVG.
        geometry = scene.get("geometry", {"scale": 1.0, "ox": 0.0, "oy": 0.0})
        gs, gox, goy = geometry["scale"], geometry["ox"], geometry["oy"]
        for link in scene.get("links", []):
            attrs = link.get("attrs", {})
            kind = link.get("kind")
            paths = []
            if kind == "line":
                paths = [[(parse_len(attrs.get("x1"), 0), parse_len(attrs.get("y1"), 0)),
                          (parse_len(attrs.get("x2"), 0), parse_len(attrs.get("y2"), 0))]]
            elif kind in ("polyline", "polygon"):
                nums = [parse_len(v, 0) for v in re.split(
                    r"[,\s]+", str(attrs.get("points", "")).strip()) if v]
                pts = list(zip(nums[0::2], nums[1::2]))
                if kind == "polygon" and pts:
                    pts.append(pts[0])
                paths = [pts]
            else:
                paths = _flatten_path(attrs.get("d", ""))
            for points in paths:
                if link.get("transform") is not None:
                    points = [_apply_matrix(link["transform"], point) for point in points]
                mapped = [(x * gs + gox, y * gs + goy) for x, y in points]
                if len(mapped) >= 2:
                    rst.stroke_polyline(mapped, ink, 1.4)
                    if attrs.get("marker-end"):
                        (x0, y0), (x1, y1) = mapped[-2], mapped[-1]
                        angle = math.atan2(y1 - y0, x1 - x0)
                        length = 7.0
                        arrow = [(x1 - length * math.cos(angle - 0.55),
                                  y1 - length * math.sin(angle - 0.55)), (x1, y1),
                                 (x1 - length * math.cos(angle + 0.55),
                                  y1 - length * math.sin(angle + 0.55))]
                        rst.stroke_polyline(arrow, ink, 1.4)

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
            labels = nd.get("labels") or ([nd.get("label")] if nd.get("label") else [])
            fs_label = float(fonts.get("label", 11))
            for li, label in enumerate(labels):
                if label:
                    rst.text(nd["x"] + nd["w"] / 2,
                             nd["y"] + nd["h"] * float(nd.get("label_base", 0.82)) + li * fs_label * 1.25,
                             label, ink, fs_label, "middle")

        # Header, annotations and footer are drawn last so labels remain legible.
        margin = float(scene.get("margin", 34))
        rst.text(margin, 34, scene.get("panel", ""), ink,
                 float(fonts.get("panel", 13)), "start")
        rst.text(scene["W"] / 2, 34, scene.get("title", ""), ink,
                 float(fonts.get("title", 15)), "middle")
        for annotation in scene.get("annotations", []):
            rst.text(annotation["x"], annotation["y"], annotation["text"], ink,
                     float(fonts.get("caption", 9)), annotation.get("anchor", "start"))
        ly = scene["H"] - 46
        lx = margin
        for _label, lc in scene["legend"]:
            rst.fill_rect(lx, ly, 9, 9, _hex_to_rgb(lc))
            rst.text(lx + 14, ly + 9, _label, muted,
                     float(fonts.get("legend", 9.5)), "start")
            lx += 14 + 6 * len(str(_label)) + 22
        rst.text(scene["W"] / 2, scene["H"] - 12, scene.get("caption", ""), muted,
                 float(fonts.get("caption", 9)), "middle")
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


def _asset_stem(value):
    """Canonical icon id for a filename, path, or already-normalized stem."""
    text = str(value or "").strip()
    if not text:
        return ""
    base = os.path.basename(text.replace("\\", "/"))
    return os.path.splitext(base)[0] if base.lower().endswith(".svg") else base


def _stored_icon(stem, raw):
    """Normalize an icon embedded in a previous style_spec for rendering."""
    if not isinstance(raw, dict):
        return None
    viewbox = raw.get("viewbox", raw.get("viewBox"))
    if isinstance(viewbox, str):
        viewbox = [parse_len(p, 0) for p in re.split(r"[,\s]+", viewbox.strip()) if p]
    if not isinstance(viewbox, (list, tuple)) or len(viewbox) != 4:
        return None
    shapes = raw.get("shapes")
    if not isinstance(shapes, list):
        return None
    return {"id": stem, "viewbox": [float(v) for v in viewbox],
            "shapes": [dict(s) for s in shapes if isinstance(s, dict)],
            "sha256": raw.get("source_sha256", raw.get("sha256", "")),
            "source": raw.get("source", "style_spec")}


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

    # Inventory task.md as evidence. Its prose is not silently translated into
    # scientific edits; machine-readable requirements remain in case.json.
    task_info = None
    for task_name in ("task.md", "task.txt"):
        task_path = os.path.join(input_dir, task_name)
        if os.path.isfile(task_path):
            try:
                task_text = read_text_file(task_path)
                task_info = {"path": task_path, "chars": len(task_text),
                             "sha256": sha256_file(task_path)}
            except Exception as exc:
                task_info = {"path": task_path, "error": str(exc)}
            break
    report["task"] = task_info

    def case_value(names, default=None):
        for name in names:
            value = case.get(name)
            if value is not None and value != "":
                return value
        return default

    case_id = str(case.get("case_id", "") or "")
    figures = case_value(("figures", "figure_files"), [])
    if isinstance(figures, str):
        figures = [figures]
    figures = [_item_path(f) for f in figures]

    assets = case_value(("assets", "asset_files"), [])
    if isinstance(assets, str):
        assets = [assets]
    assets = [_item_path(a) for a in assets]

    asset_count = case_value(("asset_count", "assets_count"), None)
    if asset_count is not None:
        try:
            asset_count = int(asset_count)
        except (TypeError, ValueError):
            report["problems"].append("asset_count is not an integer: %r" % asset_count)
            asset_count = None

    preserve = case_value(("preserve", "must_preserve"), [])
    output_contract = case_value(("output_contract", "output_fields", "outputs"), [])
    style_ref = case_value(("style", "style_file", "style_spec"), None)
    objects_declared = case_value(("objects", "object_plan"), [])
    normalized_objects = []
    for obj in objects_declared:
        if isinstance(obj, dict):
            obj = obj.get("node_id") or obj.get("id") or obj.get("object_id") or ""
        if obj:
            normalized_objects.append(str(obj))
    objects_declared = normalized_objects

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

    # Merge icons embedded in a previous style_spec. Actual asset files supplied
    # by the new case take precedence; embedded definitions make reuse possible
    # even when the old asset files are not copied into the new input directory.
    embedded_icons = (style_doc or {}).get("icons", {})
    if isinstance(embedded_icons, dict):
        for stem, raw in embedded_icons.items():
            canonical = _asset_stem(stem)
            icon = _stored_icon(canonical, raw)
            if icon is not None and canonical not in icons:
                icons[canonical] = icon
                asset_files.append({"file": canonical + ".svg", "stem": canonical,
                                    "path": "", "sha256": icon.get("sha256", ""),
                                    "usable": True, "embedded": True})

    # Resolve every alias in one place: explicit node attributes first, then the
    # case/asset mapping by node id, label, and object type. Both "file -> icon"
    # and "object label -> file" mappings are supported.
    aliases = {}
    for source in ((style_doc or {}).get("asset_icons", {}), asset_map):
        if isinstance(source, dict):
            for key, value in source.items():
                if isinstance(value, str) and value.strip():
                    aliases[str(key)] = value.strip()
    for item in asset_files:
        aliases[item["file"]] = item["stem"]
        aliases[item["stem"]] = item["stem"]
    lower_aliases = {k.lower(): v for k, v in aliases.items()}

    def resolve_asset(value, _seen=None):
        value = str(value or "").strip()
        if not value:
            return ""
        seen = set(_seen or ())
        if value in seen:
            return _asset_stem(value)
        seen.add(value)
        stem = _asset_stem(value)
        if stem in icons:
            return stem
        target = aliases.get(value) or lower_aliases.get(value.lower())
        if target is None and stem != value:
            target = aliases.get(stem) or lower_aliases.get(stem.lower())
        if target is not None and str(target).strip() != value:
            return resolve_asset(target, seen)
        return stem

    for fig in parsed_figures:
        for nd in fig.get("nodes", []):
            explicit = nd.get("asset", "") or ""
            if explicit:
                nd["asset"] = resolve_asset(explicit)
                continue
            for candidate in (nd.get("node_id", ""), nd.get("label", ""),
                              (nd.get("label", "") + ".svg") if nd.get("label") else "",
                              nd.get("object_type", "")):
                resolved = resolve_asset(candidate)
                if resolved in icons:
                    nd["asset"] = resolved
                    break

    # object_type -> colour. Preserve the full declared map, including types not
    # present in the newly added figure, then allocate all new types together.
    all_types = []
    for fig in parsed_figures:
        for nd in fig.get("nodes", []):
            t = nd["object_type"]
            if t and t not in all_types:
                all_types.append(t)
    palette_colors = (style_doc or {}).get("palette", {}).get("colors", [])
    declared_colors = (style_doc or {}).get("object_type_colors", None)
    object_type_colors = {}
    if isinstance(declared_colors, dict):
        for t, value in declared_colors.items():
            canonical = color_key(value)
            if canonical:
                object_type_colors[str(t)] = canonical
    new_types = [t for t in all_types if t not in object_type_colors]
    object_type_colors.update(assign_object_type_colors(
        new_types, palette_colors, initial_used=object_type_colors.values()))

    # legend types: all series types (for cross-figure palette consistency)
    for fig in parsed_figures:
        fig["legend_types"] = [(t, object_type_colors.get(t, "#1b6ca8")) for t in all_types]

    return {
        "case": case,
        "case_id": case_id,
        "figures": parsed_figures,
        "assets": asset_files,
        "assets_declared": list(assets),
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
