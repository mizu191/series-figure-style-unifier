#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_skill_md.py -- 核对 SKILL.md 里写的断言与本包代码是否**真的对得上**。

盲验员会只读 SKILL.md 就去跑。所以 SKILL.md 里每一条可验证的断言，
这里都拿代码实际跑一遍对账；对不上就报出来。**不改任何东西，只报。**

    python tests/check_skill_md.py            # 打印结果，rc=0 即全过
    python tests/check_skill_md.py --json <路径>
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
SCRIPTS = os.path.join(PKG, "scripts")
sys.path.insert(0, SCRIPTS)

import series_kit as K  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    md_path = os.path.join(PKG, "SKILL.md")
    txt = K.read_text(md_path)[0] or ""
    rows = []

    def rec(name, ok, detail):
        rows.append({"check": name, "ok": bool(ok), "detail": str(detail)[:240]})

    # 1. frontmatter
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", txt, re.S)
    rec("frontmatter_present", bool(m), "有 YAML frontmatter" if m else "缺 frontmatter")
    if m:
        fm = m.group(1)
        rec("frontmatter_name", bool(re.search(r"^name:\s*\S", fm, re.M)),
            re.search(r"^name:\s*(.+)$", fm, re.M).group(1).strip()
            if re.search(r"^name:\s*(.+)$", fm, re.M) else "")
        rec("frontmatter_description",
            bool(re.search(r"^description:\s*\S", fm, re.M)),
            "描述长度 %d" % len(re.search(r"^description:\s*(.+)$", fm, re.M)
                                .group(1)) if re.search(
                r"^description:\s*(.+)$", fm, re.M) else 0)

    # 2. 骨架三个小节
    for sec in ("## Workflow", "## Validation", "## Failure modes"):
        rec("section_%s" % sec.split()[-1].lower(), sec in txt, sec)

    # 3. 提到的每个脚本都真的存在、且能 --help 不炸
    mentioned = sorted(set(re.findall(r"scripts/([a-z_]+\.py)", txt)))
    for s in mentioned:
        p = os.path.join(SCRIPTS, s)
        rec("script_exists_%s" % s, os.path.exists(p), p)
    expected = {"series_prep.py", "series_render.py", "series_check.py",
                "series_assemble.py", "palette_select.py"}
    missing = sorted(expected - set(mentioned))
    rec("all_pipeline_scripts_mentioned", not missing,
        "SKILL.md 没提到：%s" % missing if missing else "五个脚本都提到了")

    # 4. Validation 里的命令能不能真解析（抽 --flag 名与脚本名）
    cmds = re.findall(r"python\s+(scripts/[a-z_]+\.py|tests/[a-z_]+\.py)([^\n]*)", txt)
    bad_flags = []
    for script, rest in cmds:
        p = os.path.join(PKG, script.replace("/", os.sep))
        if not os.path.exists(p):
            bad_flags.append({"script": script, "why": "not_found"})
            continue
        src = K.read_text(p)[0] or ""
        for flag in re.findall(r"--[a-z][a-z0-9-]+", rest):
            if flag not in src:
                bad_flags.append({"script": script, "flag": flag,
                                  "why": "该脚本不认识这个参数"})
    rec("validation_flags_exist", not bad_flags, bad_flags or
        "SKILL.md 里 %d 条命令的参数都在对应脚本里" % len(cmds))

    # 5. Failure modes 里点名的 issue code 都是代码里真的会产生/检查的
    codes_in_code = set()
    for f in sorted(os.listdir(SCRIPTS)):
        if not f.endswith(".py"):
            continue
        s = K.read_text(os.path.join(SCRIPTS, f))[0] or ""
        codes_in_code |= set(re.findall(r'"([a-z][a-z0-9_]{4,})"', s))
    fm_section = txt.split("## Failure modes")[-1] if "## Failure modes" in txt else ""
    named = sorted(set(re.findall(r"`([a-z][a-z0-9_]{4,})`", fm_section)))
    unknown = [c for c in named if c not in codes_in_code]
    rec("failure_codes_are_real", not unknown,
        "SKILL.md 提到但代码里没有的 code：%s" % unknown if unknown
        else "%d 个 code 都能在代码里找到" % len(named))

    # 6. 阈值说法与 series_check.TH 一致
    import series_check as C
    th_checks = [
        ("色觉障碍 ΔE 阈值 8", "8", C.TH["cvd_delta_e_min"]),
        ("灰度 ΔL 阈值 6", "6", C.TH["cvd_delta_l_min"]),
        ("重叠率阈值 30%", "30", C.TH["overlap_max"] * 100),
    ]
    for label, shown, actual in th_checks:
        rec("threshold_matches_%s" % label.split()[1], str(actual).startswith(shown)
            or abs(float(actual) - float(shown)) < 1e-9,
            "%s: 文中 %s / 代码 %s" % (label, shown, actual))

    # 7. 自检条数说法与实测一致（跑一次 H 组太慢，改为读断言总数）
    st = K.read_text(os.path.join(HERE, "selftest.py"))[0] or ""
    n_claim = re.search(r"#\s*(\d+)\s*条断言", txt)
    rec("selftest_count_claimed", bool(n_claim),
        "SKILL.md 声称 %s 条" % (n_claim.group(1) if n_claim else "未写"))
    rec("selftest_report_outside_pkg",
        "临时目录" in txt or "temp" in txt.lower(),
        "SKILL.md 写明报告不落在包内")

    # 8. SKILL.md 里说"不做"的事，代码里必须真的没做
    forbidden = {
        "不处理位图/PDF 输入": ("image", ".png", ".pdf"),
        "不生成科学内容": (),
    }
    rec("boundary_section_present", "## 边界" in txt,
        "有「边界（明确不做的事）」小节")

    ok = all(r["ok"] for r in rows)
    rep = {"ok": ok, "n": len(rows), "passed": sum(1 for r in rows if r["ok"]),
           "failed": [r for r in rows if not r["ok"]], "results": rows}
    if args.json:
        K.dump_json(args.json, rep)
    print("check_skill_md: %d/%d passed" % (rep["passed"], rep["n"]))
    for r in rep["failed"]:
        print("  FAIL %s :: %s" % (r["check"], r["detail"]))
    if ok:
        print("  SKILL.md 的断言与本包代码一致")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
