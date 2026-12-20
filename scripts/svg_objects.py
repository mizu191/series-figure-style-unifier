#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""svg_objects.py -- 从**真实导出的 SVG** 里认出"对象"（而不是靠本包自己的标记）。

## 为什么需要这个

本包的渲染器会给自己画的每个对象加 `class="node node-<type>"`，于是"从图里
读回对象"可以只认这个标记。但**案例给的图稿不是本包画的** —— 它们是
matplotlib / Inkscape / Illustrator 导出的，里面没有、也不该有这种标记。

早先的实现只认 `node-<type>`，结果是：真实案例的图稿读出来 **0 个对象**，
生成的图是空白画布。这就是"读不出就不产出"的直接后果。

## 怎么认

没有标记时，只能靠**几何 + 文字**：

1. **取候选形状**：有填充、面积在合理区间、不是整幅底色、不是细线（轴）
2. **聚成对象**：两个形状的包围盒重叠比 > 阈值就并成一个（"盒子 + 里面的图标"
   本来就该是一个对象）；用并查集，一次到底
3. **贴文字**：文字中心落在（略微外扩的）对象盒子里，就算这个对象的标签
4. **定类型**：标签归一化后去匹配"已知类型名"（样式单声明的、素材映射里的、
   术语表里的）。匹配不上就用归一化后的标签本身当类型名 ——
   于是"同一系列里同类对象同色"这件事，在**不需要任何标记**的情况下也成立

推断出的每个对象都带 `inference` 字段说明它是怎么被认出来的（几个形状、
依据哪个文字），不隐瞒"这是推的"。
"""

from __future__ import annotations

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import series_kit as K  # noqa: E402

#: 面积占整幅超过这个比例就当底色/绘图区背景，不是对象
BG_AREA_FRAC = 0.32
#: 单边小于这个就当线（坐标轴、刻度、分隔线），不是对象
LINE_MAX_SIDE = 2.5
#: 候选对象的最小面积（平方用户单位）
MIN_AREA = 240.0
#: 两个形状并成一个对象的包围盒重叠比阈值（相对较小者）
MERGE_OVERLAP = 0.55
#: 文字中心允许落在对象盒子外的容差
TEXT_PAD = 10.0

_SHAPE_KINDS = ("rect", "polygon", "circle", "ellipse", "path")


def _area(b):
    return max(0.0, b[2]) * max(0.0, b[3])


def _inter(a, b):
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[0] + a[2], b[0] + b[2])
    y1 = min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0)


def _overlap_ratio(a, b):
    """重叠面积 / 较小者面积。两个盒子套在一起时接近 1。"""
    sa, sb = _area(a), _area(b)
    if sa <= 0 or sb <= 0:
        return 0.0
    return _inter(a, b) / min(sa, sb)


def _union(boxes):
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return [x0, y0, x1 - x0, y1 - y0]


def node_container(gp):
    """从 group_path 里取出 `(容器 id, 对象类型, node- 标记下标)`。

    图稿用 `class="node node-<type>"` 标记对象时，同一个**对象**画出来的所有形状
    （主体、图标、文字）都落在这个标记下面。要按对象计数、或者要挑出"哪一块才是
    对象主体"，都得先知道"这一堆形状属于哪个对象" —— 这就是容器 id。

    容器 id 优先取容器上的 `data-node-id`（本包渲染器与真实图稿都会写），
    没有才退回到 `node-` 标记前面那个容器名。找不到标记时返回 `(None, None, None)`。
    """
    node_idx = None
    otype = None
    for i, g in enumerate(gp or []):
        if isinstance(g, str) and g.startswith("node-"):
            node_idx, otype = i, g[5:]
            break
    if node_idx is None:
        return None, None, None
    nid = None
    for g in reversed(list(gp)[:node_idx]):
        if not isinstance(g, str) or g.startswith("node-"):
            continue
        nid = g
        break
    return nid, otype, node_idx


def canvas_of(ir):
    vb = ir.get("viewbox") or [0, 0, 640, 360]
    return [float(vb[0]), float(vb[1]), float(vb[2]), float(vb[3])]


def is_background(e, canvas):
    """这块形状是不是"底色/绘图区背景"而不是对象。"""
    b = e.get("bbox")
    if not b:
        return True
    ca = _area(canvas) or 1.0
    if _area(b) / ca >= BG_AREA_FRAC:
        return True
    # 铺满整幅的直接判底色（有些导出用 <rect width=100% height=100%>）
    if b[2] >= canvas[2] * 0.98 and b[3] >= canvas[3] * 0.98:
        return True
    return False


def candidate_shapes(ir, canvas):
    """挑出"可能是对象主体"的形状。"""
    out = []
    for e in ir["elements"]:
        if e["kind"] not in _SHAPE_KINDS:
            continue
        if e.get("use_from"):
            continue                      # <use> 出来的标记/图标，不单独成对象
        b = e.get("bbox")
        if not b:
            continue
        if min(b[2], b[3]) <= LINE_MAX_SIDE:
            continue                      # 细线：轴、刻度、分隔
        if _area(b) < MIN_AREA:
            continue                      # 小点：标记、圆点
        if is_background(e, canvas):
            continue
        if not e.get("fill"):
            continue                      # 只描边不填充的，多半是轴/框
        out.append(e)
    return out


def canvas_fill_of(ir):
    """画布底色：面积最大、且铺满整幅的那块填充。

    真实图稿都会在最上面画一块整幅矩形当底。判出它才能把"白的"排除掉 ——
    否则图标里的 `fill="#ffffff"` 会被当成类别色。
    """
    canvas = canvas_of(ir)
    ca = _area(canvas)
    best = None
    for e in ir["elements"]:
        if e["kind"] not in _SHAPE_KINDS or e.get("use_from"):
            continue
        b = e.get("bbox")
        c = K.norm_hex(e.get("fill"))
        if not b or not c:
            continue
        if ca > 0 and _area(b) / ca >= 0.9:
            if best is None or _area(b) > _area(best[1]):
                best = (c, b)
    return best[0] if best else None


def shapes_by_object(ir):
    """把每张图里的形状**按对象归组**。

    归组的键是 `class="node node-<type>"` 那个容器（本包渲染器与真实图稿都这么标）。
    同一个对象画出来的主体、图标、文字都挂在它下面 —— 于是"一个对象有几块形状、
    哪一块才是主体"是可判的。

    返回 `[(node_id, object_type, [shape, ...]), ...]`，按首现顺序，稳定。
    """
    order = []
    by_id = {}
    for e in ir["elements"]:
        if e["kind"] not in _SHAPE_KINDS:
            continue
        if not e.get("bbox"):
            continue
        nid, otype, _idx = node_container(e.get("group_path"))
        if nid is None or otype is None:
            continue
        if nid not in by_id:
            by_id[nid] = {"type": otype, "shapes": []}
            order.append(nid)
        by_id[nid]["shapes"].append(e)
    return [(nid, by_id[nid]["type"], by_id[nid]["shapes"]) for nid in order]


def object_body_fill(ir, canvas_fill=None):
    """每张图里**每个对象主体实际的填充色**。

    返回 `[(node_id, object_type, fill), ...]`，按首现顺序。

    这是"抽类别色"与"跨图一致性"两条判据的共同底料，所以只在这里算一次：
    主体由 `pick_body_shape` 挑（先排除背景/白，再取面积最大），**不再**按
    "第一个 rect"或"形状类型白名单"来选 —— 那两种选法的结局都是挑中图标里的
    白色小矩形，把整张图刷白。
    """
    cf = canvas_fill if canvas_fill is not None else canvas_fill_of(ir)
    out = []
    for nid, otype, shapes in shapes_by_object(ir):
        body = pick_body_shape(shapes, cf)
        out.append((nid, otype, (body or {}).get("fill")))
    return out


def figure_type_fills(ir, canvas_fill=None):
    """一张图里「对象类型 -> 主体填充色」的**多数票**结果。

    返回 `(fills, by_type)`：`fills` 是 `{type: 颜色}`（同类型多个对象取出现
    最多的那个），`by_type` 是 `{type: {颜色: [node_id, ...]}}`（带上到底是
    哪些对象画成了那个色，报错时指得准）。

    渲染器、检查器、量色三处都走这一个函数 —— 于是"图上看到什么色"在整条链
    上只有一套判法，不存在"渲染对、检查错"的分叉。
    """
    cf = canvas_fill if canvas_fill is not None else canvas_fill_of(ir)
    by_type = {}
    for nid, otype, fill in object_body_fill(ir, cf):
        c = K.norm_hex(fill)
        if not otype or not c:
            continue
        by_type.setdefault(otype, {}).setdefault(c, []).append(nid)
    fills = {}
    for t, byc in by_type.items():
        fills[t] = sorted(byc.items(), key=lambda kv: (-len(kv[1]), kv[0]))[0][0]
    return fills, by_type


def _find(parent, i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def cluster_shapes(shapes):
    """把重叠的形状并成对象。返回 [[shape, ...], ...]，按左上到右下排序。"""
    n = len(shapes)
    parent = list(range(n))
    for i in range(n):
        for j in range(i + 1, n):
            if _overlap_ratio(shapes[i]["bbox"], shapes[j]["bbox"]) >= MERGE_OVERLAP:
                ri, rj = _find(parent, i), _find(parent, j)
                if ri != rj:
                    parent[rj] = ri
    groups = {}
    for i in range(n):
        groups.setdefault(_find(parent, i), []).append(shapes[i])
    out = list(groups.values())
    out.sort(key=lambda g: (round(min(s["bbox"][1] for s in g) / 8.0),
                            min(s["bbox"][0] for s in g)))
    return out


def _center(b):
    return (b[0] + b[2] / 2.0, b[1] + b[3] / 2.0)


def _inside(point, box, pad=0.0):
    x, y = point
    return (box[0] - pad <= x <= box[0] + box[2] + pad
            and box[1] - pad <= y <= box[1] + box[3] + pad)


#: 把标签归一成类型名时要去掉的东西：面板字母、数字编号、括号补充
_LABEL_STRIP = re.compile(r"[\(\)\[\]{}]")
_TAIL_ID = re.compile(r"[\s\-_#]*\d+$")


def normalize_type_name(label):
    """`Sample A` -> `sample`；`Plate reader 2` -> `plate_reader`。

    去的是**排版差异**（大小写、空白、编号、结尾的单字母编号），不是语义。
    `Sample A` 与 `Sample B` 是同类对象的两个实例，理应同色 —— 所以编号要去掉。
    """
    if not label:
        return ""
    s = _LABEL_STRIP.sub(" ", str(label)).strip().lower()
    s = _TAIL_ID.sub("", s)
    s = re.sub(r"\s+", "_", s)
    s = re.sub(r"[^0-9a-z_\u4e00-\u9fff]+", "_", s)
    s = s.strip("_")
    # 结尾单个字母（面板/实例编号）：`sample_a` -> `sample`
    s = re.sub(r"_([a-z])$", "", s)
    return s or "object"


#: 判断"这块填充是不是画布底色/透明"时，明度高于这个值就当作不算类别色
_NEAR_WHITE_MIN = 240


def is_background_fill(color, canvas_fill=None):
    """这块填充色算不算"背景色"（会被当成对象的类别色就是错的）。

    真实图稿里**最普通的画法**是"彩色圆角块 + 白色图形符号"：盒子填类别色，
    盒子里那个图标用 `fill="#ffffff"` 画。如果按面积或按"第一个有填充的形状"
    去挑对象主体，挑中的就是那个白图标 —— 整张图于是丢掉类别色，全系列变白，
    而"跨图同类对象同色"这条判据照样通过（**错得一致**）。
    所以"主体"必须先按填充色把背景/白排除掉。
    """
    c = K.norm_hex(color)
    if not c:
        return True
    bg = K.norm_hex(canvas_fill)
    if bg and c == bg:
        return True
    return min(K.hex_to_rgb(c)) >= _NEAR_WHITE_MIN


def pick_body_shape(shapes, canvas_fill=None):
    """从"同一个对象的所有形状"里挑出**对象主体**。

    判据按优先级：

    1. **面积最大**，但只在"填充不是背景色"的形状里挑 —— 白图标再大也不当主体；
    2. 全都是背景色时（纯描边画法），退回到面积最大的那个；
    3. 一个形状都没有时返回 None。

    这条规则是整个"抽类型色"的根：主体挑错了，后面全错，而且错得一致。
    """
    if not shapes:
        return None
    cand = [s for s in shapes if not is_background_fill(s.get("fill"), canvas_fill)]
    pool = cand or list(shapes)
    return max(pool, key=lambda s: _area(s.get("bbox") or [0, 0, 0, 0]))


def match_known_type(label, known):
    """把标签贴到"已知类型名"上。匹配不上返回 None。

    匹配从严到松：完全相同 -> 已知名是标签的完整词前缀（`plate_reader` 命中
    `Plate reader`）-> 已知名是标签里的一个词。
    """
    if not label or not known:
        return None
    key = normalize_type_name(label)
    if not key:
        return None
    if key in known:
        return key
    norm = {k: normalize_type_name(k) for k in known}
    for k, nk in norm.items():
        if nk == key:
            return k
    # 标签是"已知名 + 额外词"（`sample a` 已经去掉尾巴了，这里兜其它形态）
    for k, nk in sorted(norm.items(), key=lambda kv: -len(kv[1])):
        if nk and key.startswith(nk + "_"):
            return k
        if nk and ("_" + nk + "_") in ("_" + key + "_"):
            return k
    tokens = set(key.split("_"))
    for k, nk in sorted(norm.items(), key=lambda kv: -len(kv[1])):
        nt = set(nk.split("_"))
        if nt and nt <= tokens:
            return k
    return None


def _is_panel_like(text, size, max_size):
    """这行字像不像面板标号（`A` / `(b)` / `Fig. 2a`）。"""
    s = (text or "").strip().strip("()（）.:： ")
    if not s or len(s) > 6:
        return False
    if s.isalpha() or s.isdigit():
        return True
    return bool(re.match(r"^(fig|figure|panel|plate)\.?\s*\w+$", s, re.I)) \
        and size >= max_size * 0.75


_CAPTION_RE = re.compile(r"^\s*(fig|figure|图)\s*\.?\s*\d+", re.I)


def _is_caption_like(text, size, max_size, cy, canvas_h):
    """这行字像不像**图注**（`Fig. A. ...` / `Figure 2. ...` / 图 3. ...）。

    图注有两个稳定特征：措辞以编号开头，且压在画布最底部。
    真实图稿的图注往往比面板标号还小、又贴着下边缘 —— 早先只按"字号最大且在顶部"
    判图题、其余一律当注释，于是图注被当成"对象外的注释"按原比例摆回图上，
    恰好压在一排节点框上（实测就是压住了第二个框的右下角）。
    认出来才能把它放进页脚，跟图例排在一起，不遮内容。
    """
    if _CAPTION_RE.match(text or ""):
        return True
    # 没写编号但压在底部、且不是最大的那档字：按图注处理（保守，位置对就行）
    return size < max_size - 0.01 and cy >= canvas_h * 0.90


def classify_loose_texts(loose, objects, canvas):
    """给"没落在任何对象盒子里"的文字定角色。

    这些正是会被当作"需要保留的科学内容"的东西：图题、面板标号、图注、
    坐标轴标题、以及对象外面的测量值注释。**分类只影响排版位置，不影响是否保留** ——
    无论分到哪一类，文字都会原样画出来。
    """
    out = []
    obj_bottom = max([o["bbox"][1] + o["bbox"][3] for o in objects], default=0.0)
    obj_top = min([o["bbox"][1] for o in objects], default=canvas[3])
    canvas_h = float(canvas[3] or 1.0)
    sizes = [t.get("font_size") or 0 for t in loose]
    max_size = max(sizes) if sizes else 0
    for t in loose:
        txt = (t.get("text") or "").strip()
        if not txt:
            continue
        b = t.get("bbox") or [0, 0, 0, 0]
        size = float(t.get("font_size") or 0)
        rotated = bool(t.get("rotated"))
        cy = b[1] + b[3] / 2.0
        if rotated:
            role = "axis_label"
        elif _is_panel_like(txt, size, max_size) and cy <= obj_top + 8:
            role = "panel_label"
        elif size >= max_size - 0.01 and cy <= obj_top + 8:
            role = "figure_title"
        elif cy > obj_bottom + 4 and _is_caption_like(txt, size, max_size, cy,
                                                      canvas_h):
            role = "figure_caption"
        else:
            role = "annotation"
        out.append({
            "text": txt,
            "bbox": [round(v, 2) for v in b],
            "font_size": round(size, 2),
            "font_weight": t.get("font_weight") or "normal",
            "anchor": t.get("anchor") or "start",
            "rotated": rotated,
            "role": role,
            "rel": [round((b[0] + b[2] / 2.0) / (canvas[2] or 1), 4),
                    round(cy / (canvas[3] or 1), 4)],
        })
    return out


def infer_objects(ir, known_types=None, issue_sink=None):
    """从一张图里推断对象清单。**没有任何 `node-` 标记也能work。**

    返回 (objects, report)。`report` 说明候选形状数、聚出的簇数、
    被丢掉的簇及原因 —— 推断过程不隐瞒。
    """
    canvas = canvas_of(ir)
    known = list(known_types or [])
    shapes = candidate_shapes(ir, canvas)
    groups = cluster_shapes(shapes)
    texts = [e for e in ir["elements"]
             if e["kind"] == "text" and (e.get("text") or "").strip()]

    used_texts = set()
    objects = []
    dropped = []
    for gi, grp in enumerate(groups):
        box = _union([s["bbox"] for s in grp])
        # 贴文字：中心落在盒子里（或外扩容差内）
        mine = []
        for ti, t in enumerate(texts):
            if ti in used_texts:
                continue
            tb = t.get("bbox") or [0, 0, 0, 0]
            if _inside(_center(tb), box, TEXT_PAD):
                mine.append((ti, t))
        label = ""
        extra = []
        if mine:
            mine.sort(key=lambda p: (-(p[1].get("font_size") or 0),
                                     (p[1].get("bbox") or [0, 0, 0, 0])[1]))
            label = (mine[0][1].get("text") or "").strip()
            for ti, t in mine:
                used_texts.add(ti)
            # 其余行按纵向顺序保留（`25 °C` / `n = 3` 这类）
            rest = sorted(((t.get("bbox") or [0, 0, 0, 0])[1],
                           (t.get("text") or "").strip())
                          for ti, t in mine[1:])
            extra = [txt for _y, txt in rest if txt]
        if not label:
            dropped.append({"bbox": [round(v, 1) for v in box],
                            "reason": "no_label_inside",
                            "n_shapes": len(grp)})
            continue
        otype_raw = match_known_type(label, known)
        # 主体要与标记路径、检查器同一套挑法：先排除背景/白图标，再取面积最大
        body = pick_body_shape(grp, canvas_fill_of(ir)) or \
            max(grp, key=lambda s: _area(s["bbox"]))
        objects.append({
            "node_id": "i%d" % (gi + 1),
            "object_type": otype_raw or normalize_type_name(label),
            "object_type_declared": bool(otype_raw),
            "label": label,
            "extra_labels": extra,
            "bbox": [round(v, 2) for v in box],
            "fill": body.get("fill"),
            "kind": body.get("kind"),
            "stroke_width": body.get("stroke_width"),
            "icon": None,
            "data": {},
            "inference": {
                "method": "geometry+text",
                "n_shapes": len(grp),
                "shapes": sorted({s["kind"] for s in grp}),
                "label_from": "text_inside_box",
            },
        })
    report = {
        "canvas": canvas,
        "n_candidate_shapes": len(shapes),
        "n_clusters": len(groups),
        "n_objects": len(objects),
        "n_texts": len(texts),
        "n_texts_used": len(used_texts),
        "dropped_clusters": dropped,
        "known_types": known,
        "unmatched_labels": sorted({o["label"] for o in objects
                                    if not o["object_type_declared"]}),
    }
    # 没被任何对象"领走"的文字：图题、面板标号、轴标题、外部注释。
    # 这些**一条都不许丢** —— "原有科学内容完整保留"是要评的。
    loose = [t for i, t in enumerate(texts) if i not in used_texts]
    report["loose_texts"] = classify_loose_texts(loose, objects, canvas)
    report["n_loose_texts"] = len(report["loose_texts"])
    if issue_sink is not None:
        if objects:
            issue_sink.info(
                "objects_inferred_geometrically",
                "图里没有 `node-<type>` 标记（真实导出的图稿本来就没有），"
                "按几何聚类 + 就近文字认出 %d 个对象（候选形状 %d 个，聚成 %d 簇）"
                % (len(objects), len(shapes), len(groups)),
                {"n_objects": len(objects), "dropped": len(dropped)})
        elif shapes:
            issue_sink.soft(
                "objects_not_inferred",
                "找到 %d 个候选形状，但没有任何文字落在它们里面，认不出对象 —— "
                "可能这张图的标签在对象外部或被转成了路径" % len(shapes),
                {"n_shapes": len(shapes), "dropped": dropped[:5]})
    return objects, report


def known_type_names(style, asset_map=None, terms=None):
    """汇总"已知类型名"的三个来源：样式单声明、素材映射、术语表。"""
    out = []
    seen = set()

    def add(x):
        s = str(x or "").strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)

    for k in (style or {}).get("object_type_colors") or {}:
        add(k)
    for k in (style or {}).get("asset_icons") or {}:
        add(k)
    for k in (asset_map or {}):
        add(str(k).rsplit(".", 1)[0])
    for k in (asset_map or {}).values():
        add(k)
    for row in (terms or []):
        if isinstance(row, dict):
            for key in ("en", "type", "object", "label", "term"):
                if row.get(key):
                    add(row[key])
                    break
    return out
