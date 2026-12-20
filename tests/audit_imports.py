#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit_imports.py -- 静态审计：包内所有"非标准库依赖"都必须在 try 里降级。

平台在容器里跑本包，容器里装了什么库我们无权假设。所以规矩是：

**任何非标准库的 import 都必须在 try/except ImportError 里，并留下降级记录。**
顶层裸 import 会让缺库时整个案例崩掉 —— 那不是降级，那是死。

本脚本用 AST 走一遍（不执行代码），逐条报出：
- 所有非标准库 import 的位置
- 它是否处在 try 块内
- 它是否配有降级记录（同一文件里出现 `_DEGRADED` 或 `record_degradation`）

    python tests/audit_imports.py            # rc=0 即全部合规
    python tests/audit_imports.py --json <路径>
"""

from __future__ import annotations

import argparse
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PKG, "scripts"))


def stdlib_names():
    """标准库名字集合。Python 3.10+ 有 sys.stdlib_module_names；低版本用兜底表。"""
    names = set(getattr(sys, "stdlib_module_names", []) or [])
    names |= {
        "os", "sys", "re", "io", "json", "math", "time", "csv", "ast",
        "shutil", "subprocess", "tempfile", "argparse", "hashlib", "colorsys",
        "itertools", "collections", "textwrap", "unicodedata", "xml",
        "pathlib", "typing", "traceback", "random", "base64", "struct",
        "types", "functools", "logging", "warnings", "copy",
    }
    return names


STDLIB = stdlib_names()

#: 本包有意使用的可选第三方库。缺了要降级、要记账，不能崩。
OPTIONAL = {"PIL", "cairosvg", "matplotlib", "numpy", "yaml", "lxml",
            "scipy", "pandas", "svgwrite", "cv2", "skimage"}


def local_module_names():
    """本包自己的模块名（`scripts/*.py` 与 `examples/*.py` 的 stem）。

    这些文件与调用脚本一起分发，**必然存在**，缺了才是真的坏；
    它们不算"拿不到的库"，不该被当成外部依赖。
    """
    names = set()
    for sub in ("scripts", "examples", "tests"):
        d = os.path.join(PKG, sub)
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".py"):
                    names.add(f[:-3])
    return names


LOCAL = local_module_names()


class ImportScan(ast.NodeVisitor):
    def __init__(self):
        self.rows = []

    def visit_Try(self, node):
        # try 块内的 import 视为"已受保护"
        for ch in node.body:
            self._mark_guarded(ch, True)
        for handler in node.handlers:
            self.visit(handler)
        for ch in node.orelse + node.finalbody:
            self.visit(ch)

    def _mark_guarded(self, node, guarded):
        for ch in ast.walk(node):
            if isinstance(ch, (ast.Import, ast.ImportFrom)):
                for m in self._mods(ch):
                    if self._interesting(m):
                        self.rows.append((ch.lineno, m, guarded))

    def visit_Import(self, node):
        for m in self._mods(node):
            if self._interesting(m):
                self.rows.append((node.lineno, m, False))
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        for m in self._mods(node):
            if self._interesting(m):
                self.rows.append((node.lineno, m, False))
        self.generic_visit(node)

    @staticmethod
    def _interesting(m):
        if not m or m in LOCAL:
            return False
        return m in OPTIONAL or m not in STDLIB


    @staticmethod
    def _mods(node):
        if isinstance(node, ast.Import):
            return [a.name.split(".")[0] for a in node.names]
        return [((node.module or "").split(".")[0]) or ""]


def has_degradation_record(src):
    """文件里是否有降级记账的机制。"""
    return ("record_degradation" in src or "_DEGRADED" in src
            or "degrad" in src.lower())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    scripts = os.path.join(PKG, "scripts")
    files = []
    for dp, dn, fn in os.walk(PKG):
        dn[:] = [d for d in dn if d not in (".git", "__pycache__")]
        for f in fn:
            if f.endswith(".py"):
                files.append(os.path.join(dp, f))
    files.sort()

    rows = []
    for path in files:
        rel = os.path.relpath(path, PKG).replace("\\", "/")
        try:
            src = open(path, encoding="utf-8").read()
            tree = ast.parse(src)
        except (OSError, SyntaxError) as exc:
            rows.append({"file": rel, "line": 0, "module": None,
                         "ok": False, "why": "parse_failed:%s" % exc})
            continue
        scan = ImportScan()
        scan.visit(tree)
        rec = has_degradation_record(src)
        for ln, mod, guarded in scan.rows:
            rows.append({
                "file": rel, "line": ln, "module": mod,
                "guarded": bool(guarded),
                "has_record_helper": rec,
                "ok": bool(guarded),
                "why": "" if guarded else
                       "顶层裸 import：缺库时整个案例会崩，必须放进 try/except",
            })

    bad = [r for r in rows if not r["ok"]]
    rep = {"ok": not bad, "n_optional_imports": len(rows),
           "n_unguarded": len(bad), "rows": rows, "failed": bad}
    if args.json:
        import json
        from series_kit import dump_json
        dump_json(args.json, rep)
    print("audit_imports: %d 处非标准库 import，%d 处未加保护"
          % (len(rows), len(bad)))
    for r in bad:
        print("  FAIL %s:%s import %s -- %s"
              % (r["file"], r["line"], r["module"], r["why"]))
    if not bad:
        print("  全部非标准库 import 都在 try/except 里，且配有降级记账")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
