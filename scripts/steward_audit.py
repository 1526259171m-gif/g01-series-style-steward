#!/usr/bin/env python3
"""Read-back verification for SciSeries Steward outputs."""
from __future__ import annotations

import copy
import os
import re
import struct
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

from steward_core import (
    Cascader, NON_RENDER, SHAPES, XLINK_NS, local, normalize_color,
    parse_svg_text, rel_lum, walk, is_neutral,
)
from steward_style import TermRewriter


def _icon_roots(fig):
    return [rec["icon"] for rec in fig.get("nodes", []) if rec.get("icon") is not None]


def original_fingerprint(fig):
    root, casc = fig["root"], fig["casc"]
    icon_nodes = set()
    for rec in fig.get("nodes", []):
        if rec.get("icon") is not None:
            icon_nodes.update(walk(rec["icon"]))
    shapes = []
    texts = []
    for el in walk(root):
        tag = local(el.tag)
        if tag in ("text",) and not any(local(a.tag) == "text" for a in _ancestors(el, casc.parent)):
            texts.append("".join(el.itertext()))
        if tag not in SHAPES and tag != "use":
            continue
        if el in icon_nodes or any(a in icon_nodes for a in _ancestors(el, casc.parent)):
            continue
        if any(local(a.tag) in ("defs", "clipPath", "mask", "pattern", "marker", "symbol") for a in _ancestors(el, casc.parent) + [el]):
            continue
        keep = []
        for k in sorted(el.attrib):
            lk = local(k).lower()
            if lk in ("fill", "stroke", "stroke-width", "style", "rx", "ry", "opacity", "fill-opacity",
                      "stroke-opacity", "stroke-linecap", "stroke-linejoin", "font-family", "font-size",
                      "font-weight", "color", "stop-color"):
                continue
            keep.append((k, el.get(k)))
        shapes.append((tag, tuple(keep)))
    return {"texts": texts, "shape_tokens": Counter(shapes), "node_ids": [
        (r.get("node_id"), r.get("type"), r.get("asset_id")) for r in fig.get("nodes", [])]}


def _ancestors(el, parent):
    out = []
    cur = parent.get(el)
    while cur is not None:
        out.append(cur)
        cur = parent.get(cur)
    return out


def _check(cid, ok, detail, level="error"):
    return {"id": cid, "status": "pass" if ok else ("warn" if level == "warning" else "fail"), "detail": detail}


def verify_series(figures, outputs, config, report, png_reports, contract=None, preserve=None):
    checks = []
    per_fig = {}
    allowed = set()
    for group in ("roles", "explicit_roles"):
        for v in (config.get(group) or {}).values():
            c = normalize_color(v)
            if c:
                allowed.add(c)
    for v in (config.get("palette") or {}).get("categorical") or []:
        c = normalize_color(v)
        if c:
            allowed.add(c)
    for v in ((config.get("objects") or {}).get("types") or {}).values():
        c = normalize_color(v)
        if c:
            allowed.add(c)
    allowed.update({"#ffffff", "#000000"})
    type_colors = (config.get("objects") or {}).get("types") or {}
    target_family = (config.get("typography") or {}).get("font_family")
    placed = defaultdict(list)
    for rec in report.get("assets", []):
        placed[rec["figure"]].append(rec)

    for fig in figures:
        name = fig["name"]
        out_svg = os.path.join(outputs, "figures", name)
        pf = {"svg": "figures/" + name, "checks": {}}
        per_fig[name] = pf
        try:
            raw = open(out_svg, "r", encoding="utf-8-sig").read()
            root = parse_svg_text(raw)
            valid = local(root.tag) == "svg"
            detail = "parsed as XML; root=<svg>" if valid else "unexpected root"
        except Exception as ex:
            checks.append(_check(name + ":xml_valid", False, str(ex)))
            pf["checks"]["xml_valid"] = "fail"
            continue
        checks.append(_check(name + ":xml_valid", valid, detail))
        pf["checks"]["xml_valid"] = "pass" if valid else "fail"
        casc = Cascader(root)

        # IDs unique.
        ids = [el.get("id") for el in walk(root) if el.get("id")]
        dups = [k for k, n in Counter(ids).items() if n > 1]
        checks.append(_check(name + ":unique_ids", not dups, "duplicates=" + str(dups)))
        pf["checks"]["unique_ids"] = "pass" if not dups else "fail"

        # Visible scientific text, after only explicitly authorised aliases.
        rw = TermRewriter((config.get("terms") or {}).get("rules") or [])
        expected = Counter(rw.rewrite(t) for t in fig["original"]["texts"])
        actual = Counter("".join(el.itertext()) for el in walk(root)
                         if local(el.tag) == "text" and not any(local(a.tag) == "text" for a in _ancestors(el, casc.parent)))
        ok = expected == actual
        missing = list((expected - actual).elements())[:5]
        extra = list((actual - expected).elements())[:5]
        checks.append(_check(name + ":text_content_preserved", ok,
                             "outer text multiset %s; missing=%s extra=%s" % ("identical" if ok else "differs", missing, extra)))
        pf["checks"]["text_content_preserved"] = "pass" if ok else "fail"

        # Geometry/non-presentation token subset: inserted icons are allowed
        # additions, deletions or movement of scientific shapes are not.
        out_shapes = Counter()
        for el in walk(root):
            if local(el.tag) not in SHAPES and local(el.tag) != "use":
                continue
            if any(local(a.tag) in ("defs", "clipPath", "mask", "pattern", "marker", "symbol") for a in _ancestors(el, casc.parent) + [el]):
                continue
            if any(local(a.tag) in ("defs", "clipPath", "mask", "pattern", "marker", "symbol") for a in [el]):
                continue
            # Icons replaced/inserted are presentation areas, not scientific geometry.
            if el.get("data-asset-instance") is not None or any(a.get("data-asset-instance") is not None for a in _ancestors(el, casc.parent)):
                continue
            keep = []
            for k in sorted(el.attrib):
                lk = local(k).lower()
                if lk in ("fill", "stroke", "stroke-width", "style", "rx", "ry", "opacity", "fill-opacity",
                          "stroke-opacity", "stroke-linecap", "stroke-linejoin", "font-family", "font-size",
                          "font-weight", "color", "stop-color"):
                    continue
                keep.append((k, el.get(k)))
            out_shapes[(local(el.tag), tuple(keep))] += 1
        missing_tokens = fig["original"]["shape_tokens"] - out_shapes
        ok = not missing_tokens
        checks.append(_check(name + ":scientific_geometry_preserved", ok,
                             "%d original non-presentation shape signatures retained; missing=%d" % (
                                 sum(fig["original"]["shape_tokens"].values()), sum(missing_tokens.values()))))
        pf["checks"]["scientific_geometry_preserved"] = "pass" if ok else "fail"

        # Node ids/types/counts from output through fresh cascade.
        from steward_unify import _node_group, _icon_candidate, _main_element, _semantic_type
        out_nodes = []
        type_ok = True
        for el in walk(root):
            if not _node_group(el) or any(_node_group(a) for a in _ancestors(el, casc.parent)):
                continue
            icon = _icon_candidate(el, casc)
            main = _main_element(el, casc, icon)
            oldfill = casc.color(main, "fill", "#000000") if main is not None else None
            typ = _semantic_type(el, normalize_color(oldfill) if oldfill not in (None, "none") else oldfill,
                                 el.get("data-asset-id"))
            actual_col = normalize_color(oldfill)
            if type_colors.get(typ) and actual_col != normalize_color(type_colors[typ]):
                type_ok = False
            out_nodes.append((el.get("data-node-id") or el.get("id"), typ, el.get("data-asset-id")))
        expect_nodes = fig["original"]["node_ids"]
        ids_ok = out_nodes == expect_nodes
        checks.append(_check(name + ":nodes_and_types_preserved", ids_ok,
                             "expected %d nodes, read back %d" % (len(expect_nodes), len(out_nodes))))
        checks.append(_check(name + ":type_colours_match_config", type_ok,
                             "all object_type fills equal exported type tokens"))
        pf["checks"]["nodes_and_types_preserved"] = "pass" if ids_ok else "fail"
        pf["checks"]["type_colours_match_config"] = "pass" if type_ok else "fail"
        pf["nodes"] = [{"id": a, "type": b, "fill": type_colors.get(b), "asset": c} for a, b, c in out_nodes]

        # Typography from output computed values on outer text and explicit tspan overrides.
        bad_fonts = []
        for el in walk(root):
            if local(el.tag) not in ("text", "tspan"):
                continue
            fam = casc.computed(el, "font-family", "")
            if target_family and str(fam).strip() != str(target_family).strip():
                bad_fonts.append((el.get("id"), fam))
        checks.append(_check(name + ":font_family_unified", not bad_fonts,
                             "all text/tspan computed families == %r; outliers=%s" % (target_family, bad_fonts[:4])))
        pf["checks"]["font_family_unified"] = "pass" if not bad_fonts else "fail"

        # Declared colour vocabulary across painted elements (exclude definitions
        # that are not rendered until instantiated; symbol contents are checked
        # through their foreground declaration).
        unknown = []
        painted = set()
        for el in walk(root):
            tag = local(el.tag)
            if tag not in SHAPES and tag not in ("text", "tspan"):
                continue
            if any(local(a.tag) in ("defs", "clipPath", "mask", "pattern", "marker", "symbol") for a in _ancestors(el, casc.parent) + [el]):
                continue
            for prop in ("fill", "stroke"):
                val = casc.color(el, prop, "none")
                if val in (None, "none", "currentColor", "currentcolor"):
                    continue
                col = normalize_color(val)
                if not col:
                    continue
                painted.add(col)
                if col not in allowed:
                    unknown.append((el.get("id") or tag, prop, col))
        checks.append(_check(name + ":paints_within_declared_tokens", not unknown,
                             "painted colours=%s; undeclared=%s" % (sorted(painted), sorted(set(unknown)))))
        pf["checks"]["paints_within_declared_tokens"] = "pass" if not unknown else "fail"
        pf["painted_colours"] = sorted(painted)

        # Asset instances are read from emitted data and href attributes.
        # When an approved asset inventory is active, every requested
        # data-asset-id must really appear as an emitted instance. Without an
        # inventory (plain style-only cases), original inline pictograms are
        # recoloured in place and are not external placements.
        if (config.get("assets") or {}).get("by_id"):
            expected_assets = Counter(aid for _, _, aid in fig["original"]["node_ids"] if aid)
        else:
            expected_assets = Counter(r["asset_id"] for r in placed.get(name, []))
        actual_assets = Counter()
        for el in walk(root):
            if el.get("data-asset-instance") is not None:
                actual_assets[el.get("data-asset-instance")] += 1
        asset_ok = expected_assets == actual_assets
        checks.append(_check(name + ":asset_instances_match_placements", asset_ok,
                             "expected=%s actual=%s" % (dict(expected_assets), dict(actual_assets))))
        pf["checks"]["asset_instances_match_placements"] = "pass" if asset_ok else "fail"
        pf["assets"] = dict(actual_assets)

        # PNG preview structural check (not a claim of pixel-exact rendering).
        png_path = os.path.join(outputs, "figures", os.path.splitext(name)[0] + ".png")
        if os.path.isfile(png_path):
            data = open(png_path, "rb").read(24)
            sig_ok = data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
            if sig_ok:
                w, h = struct.unpack(">II", data[16:24])
                info = png_reports.get(name, {})
                nonblank = info.get("non_background_ratio", 1.0) > 0.01
                checks.append(_check(name + ":png_valid_nonblank", nonblank,
                                     "PNG signature/IHDR valid %dx%d; non_background_ratio=%.4f; renderer=%s; preview approximation=%s" % (
                                         w, h, info.get("non_background_ratio", -1), info.get("renderer", "unknown"), info.get("approx", True))))
                pf["checks"]["png_valid_nonblank"] = "pass" if nonblank else "fail"
                pf["png"] = {"file": "figures/" + os.path.basename(png_path), "width": w, "height": h,
                             "non_background_ratio": info.get("non_background_ratio"), "renderer": info.get("renderer")}
            else:
                checks.append(_check(name + ":png_valid_nonblank", False, "not a PNG signature/IHDR"))
                pf["checks"]["png_valid_nonblank"] = "fail"
        else:
            checks.append(_check(name + ":png_valid_nonblank", False, "preview not produced", level="warning"))
            pf["checks"]["png_valid_nonblank"] = "warn"
        pf["sha256"] = __import__("steward_core").sha256_file(out_svg)

    # Series-level checks.
    assets_expected = list(((config.get("assets") or {}).get("by_id") or {}).keys())
    actual_ids = Counter(r["asset_id"] for r in report.get("assets", []))
    if assets_expected:
        missing_assets = [a for a in assets_expected if actual_ids.get(a, 0) == 0]
        # A supplied icon may legitimately be a spare for a new/replacement
        # figure. Not using every inventory item is advisory; an unavailable
        # icon actually requested by a node has no placement and still fails
        # the stricter inventory-vs-placement checks below.
        checks.append(_check("series:all_supplied_assets_used", not missing_assets,
                             "available=%s used_counts=%s unused=%s" % (assets_expected, dict(actual_ids), missing_assets),
                             level="warning"))
    if preserve:
        joined = []
        for fig in figures:
            joined.append(" ".join(fig["original"]["texts"]))
        all_text = " ".join(joined)
        missing = []
        for item in preserve:
            val = item.get("value") if isinstance(item, dict) else item
            if val is None:
                continue
            if str(val) not in all_text:
                missing.append(str(val))
        checks.append(_check("series:case_preserve_values_present_in_inputs", not missing,
                             "preserved values verified against original text: %d checked; absent=%s" % (len(preserve), missing)))
    counts = Counter(c["status"] for c in checks)
    # The spare-asset condition is advisory unless a placement was expected and
    # failed (that is already caught by per-figure instance checks).
    return {"schema": "series-style-steward/verification-v1", "status": "pass" if counts.get("fail", 0) == 0 else "fail",
            "summary": {"pass": counts.get("pass", 0), "warn": counts.get("warn", 0), "fail": counts.get("fail", 0)},
            "checks": checks, "figures": per_fig,
            "scope_note": "Checks read emitted SVG/XML, computed presentation values, declared token vocabulary, asset markers and PNG structure. They do not replace expert review of scientific meaning or font availability."}
