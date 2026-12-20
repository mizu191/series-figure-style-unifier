#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""image_gen_client.py -- 可选的生图模型薄封装（纯标准库，默认不联网）。

它只做三件事：
  1) `--probe`：报告当前环境是否显式配置了 OpenAI 兼容图像端点；
  2) `--dry-run`：打印将要发送的请求（不含密钥），不联网；
  3) 真正调用：仅在显式配置端点与密钥时，向 `/images/generations` 或
     `/images/edits` 发一次请求，把返回图像写到 `--out`。

配置来源（按优先级）：
  - `--config <json>` 或环境变量 IMAGE_MODEL_CONFIG 指向的 JSON；
  - 环境变量 IMAGE_MODEL_ENDPOINT / IMAGE_MODEL_BASE_URL / OPENAI_BASE_URL；
  - 密钥环境变量名可用配置里的 `api_key_env` 指定，否则读
    IMAGE_MODEL_API_KEY 或 OPENAI_API_KEY；
  - 模型名可用配置 `model` 或 IMAGE_MODEL_MODEL / OPENAI_IMAGE_MODEL。

没有显式配置就返回 `available=false`，**不猜平台内部接口、不发请求**。
平台/Agent 自带的生图工具不是通过本适配器调用的，见
`references/image-model-protocol.md`。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

PROTOCOL = "references/image-model-protocol.md"


def _env(name):
    return os.environ.get(name) or None


def _load_config(path=None):
    p = path or _env("IMAGE_MODEL_CONFIG")
    if not p:
        return {}, None
    if not os.path.isfile(p):
        return {}, "config_not_found:%s" % p
    try:
        with open(p, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
        if not isinstance(cfg, dict):
            return {}, "config_not_object"
        return cfg, None
    except Exception as exc:  # noqa: BLE001
        return {}, "config_unreadable:%s" % exc


def _norm_base(endpoint):
    base = str(endpoint or "").strip().rstrip("/")
    for suffix in ("/images/generations", "/images/edits"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    return base


def _endpoint_url(base, kind):
    base = _norm_base(base)
    return base + ("/images/edits" if kind == "edits" else "/images/generations")


def resolve_config(config_path=None):
    """返回不含密钥值的配置摘要。"""
    cfg, err = _load_config(config_path)
    endpoint = (cfg.get("endpoint") or cfg.get("base_url")
                or _env("IMAGE_MODEL_ENDPOINT")
                or _env("IMAGE_MODEL_BASE_URL")
                or _env("OPENAI_BASE_URL"))
    endpoint = _norm_base(endpoint) if endpoint else None
    api_key_env = cfg.get("api_key_env")
    api_key = None
    if api_key_env:
        api_key = _env(str(api_key_env))
    if not api_key:
        api_key = _env("IMAGE_MODEL_API_KEY") or _env("OPENAI_API_KEY")
    model = (cfg.get("model") or _env("IMAGE_MODEL_MODEL")
             or _env("OPENAI_IMAGE_MODEL"))
    try:
        timeout = float(cfg.get("timeout_s") or _env("IMAGE_MODEL_TIMEOUT_S")
                        or 120)
    except (TypeError, ValueError):
        timeout = 120.0
    return {
        "endpoint": endpoint,
        "api_key": api_key,
        "api_key_env": api_key_env,
        "model": model,
        "timeout_s": timeout,
        "config_error": err,
    }


def probe_status(config_path=None):
    """只探测配置，不联网。密钥值永不返回。"""
    c = resolve_config(config_path)
    has_endpoint = bool(c["endpoint"])
    has_key = bool(c["api_key"])
    if c["config_error"]:
        reason = c["config_error"]
    elif not has_endpoint and not has_key:
        reason = "no_endpoint_or_key_config"
    elif not has_endpoint:
        reason = "missing_endpoint"
    elif not has_key:
        reason = "missing_api_key"
    else:
        reason = "configured"
    return {
        "available": bool(has_endpoint and has_key),
        "configured": bool(has_endpoint or has_key),
        "endpoint_configured": has_endpoint,
        "api_key_configured": has_key,
        "api_key_env": c["api_key_env"],
        "model": c["model"],
        "reason": reason,
        "adapter": "image_gen_client.py",
        "protocol": PROTOCOL,
        "note": ("本适配器只检查显式环境配置；平台/Agent 自带的生图工具"
                 "不经过这里，按协议由 Agent 直接调用并如实登记。"),
    }


def _multipart(fields, files):
    boundary = "----g01-image-%s" % uuid.uuid4().hex
    chunks = []
    for key, value in fields.items():
        if value is None:
            continue
        chunks.append(("--%s\r\n" % boundary).encode("utf-8"))
        chunks.append(("Content-Disposition: form-data; name=\"%s\"\r\n\r\n"
                       % key).encode("utf-8"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    for field, path in files:
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as fh:
            data = fh.read()
        chunks.append(("--%s\r\n" % boundary).encode("utf-8"))
        chunks.append(("Content-Disposition: form-data; name=\"%s\"; "
                       "filename=\"%s\"\r\n"
                       % (field, os.path.basename(path))).encode("utf-8"))
        chunks.append(("Content-Type: %s\r\n\r\n" % ctype).encode("utf-8"))
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(chunks), "multipart/form-data; boundary=%s" % boundary


def _post(url, headers, body, timeout):
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def generate(prompt, out_path, config_path=None, refs=None, size=None,
             model_override=None, dry_run=False):
    """生成/编辑一张图。返回结果字典；可用时写文件，否则抛 RuntimeError。"""
    refs = [os.path.abspath(p) for p in (refs or [])]
    for p in refs:
        if not os.path.isfile(p):
            raise RuntimeError("reference_not_found:%s" % p)
    c = resolve_config(config_path)
    status = probe_status(config_path)
    model = model_override or c["model"]
    kind = "edits" if refs else "generations"
    url = _endpoint_url(c["endpoint"], kind) if c["endpoint"] else None
    fields = {"model": model, "prompt": prompt, "n": "1",
              "response_format": "b64_json"}
    if size:
        fields["size"] = size
    if not dry_run:
        if not status["available"]:
            raise RuntimeError("image_model_unavailable:%s" % status["reason"])
    plan = {
        "status": "dry_run" if dry_run else "requested",
        "endpoint": url,
        "kind": kind,
        "model": model,
        "prompt": prompt,
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "size": size,
        "n": 1,
        "references": refs,
        "out": os.path.abspath(out_path) if out_path else None,
        "available": status["available"],
        "config_reason": status["reason"],
    }
    if dry_run:
        return plan
    if not out_path:
        raise RuntimeError("missing_out_path")
    if not url:
        raise RuntimeError("missing_endpoint")
    headers = {"Authorization": "Bearer %s" % c["api_key"],
               "User-Agent": "g01-image-gen-client/1.0"}
    if refs:
        # OpenAI 兼容 edits 端点使用 multipart/form-data 的 image[] 文件字段。
        fields_for_form = dict(fields)
        fields_for_form.pop("n", None)
        body, ctype = _multipart(fields_for_form,
                                 [("image[]", p) for p in refs])
        headers["Content-Type"] = ctype
    else:
        body = json.dumps(fields, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    t0 = time.time()
    try:
        raw = _post(url, headers, body, c["timeout_s"])
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError("http_%s:%s" % (exc.code, detail)) from exc
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("request_failed:%s" % exc) from exc
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
        item = (data.get("data") or [])[0]
        if item.get("b64_json"):
            content = base64.b64decode(item["b64_json"])
        elif item.get("url"):
            with urllib.request.urlopen(item["url"], timeout=c["timeout_s"]) as resp:
                content = resp.read()
        else:
            raise RuntimeError("no_image_in_response")
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("response_parse_failed:%s" % exc) from exc
    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "wb") as fh:
        fh.write(content)
    plan.update({
        "status": "ok",
        "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "elapsed_s": round(time.time() - t0, 3),
    })
    return plan


def main():
    # Machine-readable JSON must remain UTF-8 even on Windows/GBK consoles.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(
        description="G01 optional image-model adapter (pure stdlib, no secrets stored)")
    ap.add_argument("--probe", action="store_true",
                    help="只读配置，报告是否可用；不联网")
    ap.add_argument("--dry-run", action="store_true",
                    help="打印将发送的请求元数据，不联网")
    ap.add_argument("--config", default=None, help="JSON config path")
    ap.add_argument("--prompt", default=None)
    ap.add_argument("--out", default=None, help="output image path")
    ap.add_argument("--ref", action="append", default=[],
                    help="reference image path; repeatable (uses /images/edits)")
    ap.add_argument("--size", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--manifest-out", default=None)
    args = ap.parse_args()

    if args.probe:
        print(json.dumps(probe_status(args.config), ensure_ascii=False,
                         indent=2, sort_keys=True))
        return 0
    if not args.prompt:
        ap.error("--prompt is required unless --probe")
    try:
        rep = generate(args.prompt, args.out, args.config, args.ref,
                       args.size, args.model, args.dry_run)
    except RuntimeError as exc:
        err = {"ok": False, "status": "failed", "reason": str(exc),
               "probe": probe_status(args.config)}
        print(json.dumps(err, ensure_ascii=False, indent=2, sort_keys=True))
        return 2
    if args.manifest_out:
        parent = os.path.dirname(os.path.abspath(args.manifest_out))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.manifest_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
    print(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
