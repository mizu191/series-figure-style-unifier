#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""palette_select.py -- 现算一组「三型色觉障碍下可分辨 + 灰度也能分开」的类别色。

    python scripts/palette_select.py --n 6                # 现算并打印实测值
    python scripts/palette_select.py --n 6 --json out.json
    python scripts/palette_select.py --check "#1b6ca8,#d1495b"   # 只体检

为什么要现算而不是内置一张表：配色要求会随案例变（有的案例给 3 类对象、
有的给 8 类），而"够不够分得开"是个**可复算的量**。这个脚本把判据摆明：

- 三型色觉障碍（protan / deutan / tritan，Viénot 1999 线性 RGB 投影）
  模拟后，任意两色的 CIE76 色差 **ΔE76 ≥ 8**
- 同时，任意两色的 **CIELAB 明度 |ΔL*| ≥ 6**（保证灰度/黑白打印也分得开）

构造方式（确定性，不用随机数）：把色槽的明度钉在等距阶梯上，再在同一明度
圆环里挑色相最远的候选。所以同一 `--n` 两次运行结果一致可用于交付。

**不假装**：找不到同时满足两项的 n 个色时，会降级报告实际能达到的最好结果
和卡在哪一对上，而不是悄悄放宽阈值。
"""

from __future__ import annotations

import argparse
import colorsys
import itertools
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import series_kit as K  # noqa: E402

CVD_KINDS = ("protan", "deutan", "tritan")
DEFAULT_MIN_DE = 8.0
DEFAULT_MIN_DL = 6.0

#: 明度阶梯的下限与上限。太低会与黑描边糊在一起，太高在白底上会发飘。
L_LO, L_HI = 15.0, 81.0


def hsv_at_lightness(h, s, target_l, iters=40):
    """固定色相与饱和度，二分出 V，使该色的 CIELAB 明度 ≈ target_l。"""
    lo, hi = 0.0, 1.0
    for _ in range(iters):
        v = (lo + hi) / 2.0
        r, g, b = colorsys.hsv_to_rgb(h / 360.0, s, v)
        if K.lightness((r * 255, g * 255, b * 255)) < target_l:
            lo = v
        else:
            hi = v
    r, g, b = colorsys.hsv_to_rgb(h / 360.0, s, (lo + hi) / 2.0)
    return K.rgb_to_hex((r * 255, g * 255, b * 255))


def worst_pair(cols, min_de=DEFAULT_MIN_DE, min_dl=DEFAULT_MIN_DL):
    """逐对复算，返回**两个独立的**最差值。

    注意这两个"最差"是**两条不同的轴**，必须分开报，否则会误导：

    - `min_delta_e`：所有对里**色觉障碍下 ΔE76 最小**的那一对
    - `min_delta_l`：所有对里**灰度 ΔL* 最小**的那一对

    早先的实现只报"ΔE 最差那一对的 ΔL*"，于是同一组色既可能报出
    `ΔL* = 18.09`（那是 min-ΔE 对的明度差）又可能报出 `8.91`（全局最小），
    两者都"对"但指的不是同一件事 —— 文档里的数因此复算不出来。
    现在两条轴各自报，并各自附带是哪一对。
    """
    rows = []
    worst_de = None
    worst_dl = None
    ok_all = True
    for a, b in itertools.combinations(cols, 2):
        ra, rb = K.hex_to_rgb(a), K.hex_to_rgb(b)
        de = {k: round(K.delta_e76(K.simulate_cvd(ra, k),
                                   K.simulate_cvd(rb, k)), 3)
              for k in CVD_KINDS}
        dl = round(abs(K.lightness(ra) - K.lightness(rb)), 3)
        m = min(de.values())
        ok = (m >= min_de) and (dl >= min_dl)
        ok_all = ok_all and ok
        row = {"a": a, "b": b, "min_delta_e": m, "delta_e": de,
               "delta_l": dl, "ok": ok}
        rows.append(row)
        if worst_de is None or m < worst_de["min_delta_e"]:
            worst_de = row
        if worst_dl is None or dl < worst_dl["delta_l"]:
            worst_dl = row
    out = {
        "ok": ok_all,
        "min_delta_e": (worst_de or {}).get("min_delta_e"),
        "min_delta_e_pair": ([worst_de["a"], worst_de["b"]] if worst_de else None),
        "min_delta_l": (worst_dl or {}).get("delta_l"),
        "min_delta_l_pair": ([worst_dl["a"], worst_dl["b"]] if worst_dl else None),
        "n_pairs": len(rows),
        "detail": rows,
    }
    # 兼容早先的键名（老调用点/老报告会读这些），但语义已分开写清
    out["delta_e"] = out["min_delta_e"]
    out["delta_l"] = out["min_delta_l"]
    out["pair"] = out["min_delta_e_pair"]
    return out


def select(n, min_de=DEFAULT_MIN_DE, min_dl=DEFAULT_MIN_DL, sat_cap=0.86):
    """按明度阶梯 + 色相分离构造 n 个类别色。确定性，无随机数。"""
    n = max(1, int(n))
    if n == 1:
        return ["#22262b"], {"ok": True, "ladder": [15.0]}
    step = (L_HI - L_LO) / float(n - 1)
    targets = [round(L_LO + step * i, 2) for i in range(n)]
    picked, used_h, log = [], [], []
    for tl in targets:
        cands = []
        for h in range(0, 360, 3):
            for si in range(20, int(sat_cap * 100) + 1, 2):
                s = si / 100.0
                hx = hsv_at_lightness(h, s, tl)
                if hx in picked:
                    continue
                if abs(K.lightness(K.hex_to_rgb(hx)) - tl) > 1.5:
                    continue
                if picked:
                    mde = min(min(K.delta_e76(K.simulate_cvd(
                        K.hex_to_rgb(hx), k),
                        K.simulate_cvd(K.hex_to_rgb(p), k))
                        for k in CVD_KINDS) for p in picked)
                    mdl = min(abs(K.lightness(K.hex_to_rgb(hx))
                                  - K.lightness(K.hex_to_rgb(p)))
                              for p in picked)
                else:
                    mde, mdl = 999.0, 999.0
                if mde >= min_de and mdl >= min_dl:
                    cands.append((mde, mdl, hx))
        if not cands:
            log.append({"target_L": tl, "status": "no_candidate_meets_thresholds"})
            continue

        def hdist(hx):
            if not used_h:
                return 180.0
            r, g, b = K.hex_to_rgb(hx)
            h, _s, _v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            return min(abs(h - uh) * 360.0 for uh in used_h)

        pref = [c for c in cands if hdist(c[2]) >= 45] or \
               [c for c in cands if hdist(c[2]) >= 28] or cands
        pref.sort(key=lambda c: (-min(hdist(c[2]), 100.0), -c[0]))
        chosen = pref[0][2]
        picked.append(chosen)
        r, g, b = K.hex_to_rgb(chosen)
        h, _s, _v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        used_h.append(h)
        log.append({"target_L": tl, "picked": chosen,
                    "delta_e_to_existing": round(chosen and pref[0][0], 3)})
    rep = {
        "n_requested": n, "n_achieved": len(picked),
        "ladder": targets, "log": log,
        "thresholds": {"min_delta_e": min_de, "min_delta_l": min_dl},
        "construction": ("明度阶梯（CIELAB L* 等距）+ 同明度圆环里挑与已选色相"
                         "最远的候选；在三型色觉障碍模拟下逐对复算，"
                         "同时要求 ΔE76 与灰度 ΔL* 达标。无随机数，可复现。"),
    }
    rep["verification"] = worst_pair(picked, min_de, min_dl) if len(picked) >= 2 \
        else {"ok": True, "note": "少于 2 色，无需比较"}
    rep["ok"] = (len(picked) == n) and bool(rep["verification"].get("ok"))
    return picked, rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--min-delta-e", type=float, default=DEFAULT_MIN_DE)
    ap.add_argument("--min-delta-l", type=float, default=DEFAULT_MIN_DL)
    ap.add_argument("--check", default=None,
                    help="逗号分隔的十六进制色，只做体检不改任何东西")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    if args.check:
        cols = [K.norm_hex(x) for x in args.check.split(",") if x.strip()]
        cols = [c for c in cols if c]
        rep = {"mode": "check", "colours": cols,
               "thresholds": {"min_delta_e": args.min_delta_e,
                              "min_delta_l": args.min_delta_l},
               "verification": worst_pair(cols, args.min_delta_e,
                                          args.min_delta_l)
               if len(cols) >= 2 else {"ok": True}}
        rep["ok"] = bool(rep["verification"].get("ok"))
    else:
        cols, rep = select(args.n, args.min_delta_e, args.min_delta_l)
        rep["mode"] = "select"
        rep["colours"] = cols
    if args.json:
        K.dump_json(args.json, rep)
    K.emit(rep)
    return 0 if rep.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
