#!/usr/bin/env python3
"""Original synthetic regression tests for SciSeries Steward.

All fixtures are generated inside a TemporaryDirectory and removed afterwards.
No binary example is shipped in the Skill package. These are author-created
samples, not official hidden cases or benchmark scores.
"""
from __future__ import annotations

import copy
import html
import json
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL / "scripts"))

from steward import doctor, inspect_case, parse_contract, run_pipeline
from steward_core import Cascader, load_svg, local, normalize_color, read_json, walk
from steward_style import parse_style, parse_terms_csv

TARGET = ["#2563eb", "#0f9d8f", "#d1495b", "#e5a100"]
TYPEFACE = "DejaVu Sans"


def style_doc():
    return {
        "name": "steward-synthetic-reference",
        "style_spec_version": "1.0",
        "canvas": {"background": "#ffffff", "height": 420, "padding": 34, "width": 760},
        "palette": {"background": "#ffffff", "colors": TARGET, "id": "synthetic-palette"},
        "object": {"box_height": 84, "box_width": 132, "gap_x": 44, "gap_y": 70, "margin": 34, "radius": 12},
        "stroke": {"thin": 0.9, "width": 1.4},
        "typography": {"family": TYPEFACE, "levels": {"caption": 9, "figure_title": 15, "node_label": 11, "panel_label": 13}},
    }


def icon_inline(kind, col="#ffffff", scale=1.0):
    if kind.startswith("sample"):
        body = ('<path d="M-4 -7 L-4 4 Q-4 8 0 8 Q4 8 4 4 L4 -7" fill="none" stroke="%s" stroke-width="1.8"/>'
                '<rect x="-5" y="-9" width="10" height="2.4" rx="1" fill="%s"/>') % (col, col)
    elif kind.startswith("incubator"):
        body = ('<rect x="-7" y="-6" width="14" height="12" rx="1.6" fill="none" stroke="%s" stroke-width="1.6"/>'
                '<circle cx="4" cy="-3" r="1.1" fill="%s"/>') % (col, col)
    elif kind.startswith("plate"):
        body = ('<rect x="-8" y="-4" width="16" height="9" rx="1.6" fill="none" stroke="%s" stroke-width="1.6"/>'
                '<path d="M-4 -4 L-4 1 L2 1" fill="none" stroke="%s" stroke-width="1.4"/>') % (col, col)
    else:
        body = '<circle cx="0" cy="0" r="6" fill="none" stroke="%s" stroke-width="1.8"/>' % col
    return ('<g transform="scale(%s)">%s</g>' % (scale, body)) if scale != 1.0 else body


def render_figure(kind, figid, title, panel, nodes, caption, oldmap=None):
    W, H = 760, 420
    oldmap = oldmap or {"sample": "#e11d48", "device": "#7c3aed", "reagent": "#0f766e"}
    xs = [34.0 + i * 176.0 for i in range(len(nodes))]
    if kind == "inkscape":
        css = (
            ".figure-title{font-family:'Liberation Serif',serif;font-size:19px;font-weight:bold;fill:#172033}"
            ".panel-label{font-family:'Courier New',monospace;font-size:12px;font-weight:bold;fill:#172033}"
            ".node-label{font-family:'Liberation Serif',serif;font-size:15px;fill:#111111}"
            ".figure-caption{font-family:Georgia,serif;font-size:11px;fill:#4b5563}"
            ".legend-text{font-family:Georgia,serif;font-size:11px;fill:#4b5563}"
            ".gbox{stroke:#111111;stroke-width:2.4}"
        )
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<svg xmlns="http://www.w3.org/2000/svg" width="760" height="420" viewBox="0 0 760 420">',
               '<defs><style type="text/css"><![CDATA[%s]]></style></defs>' % css,
               '<rect id="%s-bg" class="canvas-bg" x="0" y="0" width="760" height="420" fill="#ffffff"/>' % figid,
               '<g id="head"><text class="panel-label" x="34" y="34">%s</text>' % html.escape(panel),
               '<text class="figure-title" x="380" y="34" text-anchor="middle">%s</text></g>' % html.escape(title)]
        for i, n in enumerate(nodes):
            x = xs[i]
            out.append('<g id="n%s" class="node node-%s" data-node-id="%s" data-object-type="%s" data-asset-id="%s" data-label="%s">' %
                       (n["id"], n["type"], n["id"], n["type"], n["asset"], html.escape(n["label"])))
            # Rounded box is a path-like outline for this writer; radius differs from target.
            out.append('<rect class="gbox" x="%s" y="52" width="132" height="84" rx="4" fill="%s" stroke="#111111" stroke-width="2.4"/>' % (x, oldmap[n["type"]]))
            out.append('<g id="icon-%s" transform="translate(%s 86)">%s</g>' % (n["id"], x + 66, icon_inline(n["asset"], "#ffffff", 1.8)))
            out.append('<text class="node-label" x="%s" y="122" text-anchor="middle">%s</text></g>' % (x + 66, html.escape(n["label"])))
        # A grey connector and a small legend are shared conventions.
        if len(nodes) > 1:
            out.append('<line id="flow-1" class="connector" x1="%s" y1="94" x2="%s" y2="94" stroke="#64748b" stroke-width="2.8"/>' % (xs[0] + 132, xs[1] - 1))
        out.append('<g id="legend">')
        lx = 34.0
        seen = []
        for n in nodes:
            if n["type"] in seen:
                continue
            seen.append(n["type"])
            out.append('<rect class="legend-swatch" x="%s" y="374" width="9" height="9" rx="1" fill="%s" stroke="#9ca3af" stroke-width="1.1"/>' % (lx, oldmap[n["type"]]))
            out.append('<text class="legend-text" x="%s" y="382">%s</text>' % (lx + 14, html.escape(n["type"])))
            lx += 70 + 6 * len(n["type"])
        out.append('<text class="figure-caption" x="380" y="408" text-anchor="middle">%s</text></g></svg>' % html.escape(caption))
        return "".join(out)
    if kind == "mpl":
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="760" height="420" viewBox="0 0 760 420">',
               '<defs><rect id="%s-nodebox" width="132" height="84" rx="4"/>' % figid]
        for i, n in enumerate(nodes):
            out.append('<g id="%s-icon-%d">%s</g>' % (figid, i, icon_inline(n["asset"], "#f8fafc", 1.8)))
        out.append('</defs><rect id="%s-bg" x="0" y="0" width="760" height="420" fill="#ffffff"/>' % figid)
        out.append('<g id="figure_1"><text class="panel-label" x="34" y="34" font-family="Courier New" font-size="12" font-weight="bold" fill="#172033">%s</text>' % html.escape(panel))
        out.append('<text class="figure-title" x="380" y="34" text-anchor="middle" font-family="Liberation Serif" font-size="20" font-weight="bold" fill="#172033">%s</text>' % html.escape(title))
        for i, n in enumerate(nodes):
            x = xs[i]
            out.append('<g id="node_%s" transform="matrix(1 0 0 1 %s 52)" class="node node-%s" data-node-id="%s" data-object-type="%s" data-asset-id="%s" data-label="%s">' %
                       (n["id"], x, n["type"], n["id"], n["type"], n["asset"], html.escape(n["label"])))
            out.append('<use xlink:href="#%s-nodebox" x="0" y="0" fill="%s" stroke="#111111" stroke-width="2.4"/>' % (figid, oldmap[n["type"]]))
            out.append('<use class="pictogram" xlink:href="#%s-icon-%d" x="54" y="34"/>' % (figid, i))
            out.append('<text class="node-label" x="66" y="70" text-anchor="middle" font-family="Liberation Serif" font-size="15" fill="#111111">%s</text></g>' % html.escape(n["label"]))
        if len(nodes) > 1:
            out.append('<line id="flow-1" class="connector" x1="%s" y1="94" x2="%s" y2="94" stroke="#64748b" stroke-width="2.8"/>' % (xs[0] + 132, xs[1] - 1))
        lx = 34.0
        seen = []
        for n in nodes:
            if n["type"] in seen:
                continue
            seen.append(n["type"])
            out.append('<rect class="legend-swatch" x="%s" y="374" width="9" height="9" rx="1" fill="%s" stroke="#9ca3af" stroke-width="1.1"/>' % (lx, oldmap[n["type"]]))
            out.append('<text class="legend-text" x="%s" y="382" font-family="Georgia" font-size="11" fill="#4b5563">%s</text>' % (lx + 14, html.escape(n["type"])))
            lx += 70 + 6 * len(n["type"])
        out.append('<text class="figure-caption" x="380" y="408" text-anchor="middle" font-family="Georgia" font-size="11" fill="#4b5563">%s</text></g></svg>' % html.escape(caption))
        return "".join(out)
    if kind == "tspan":
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<svg xmlns="http://www.w3.org/2000/svg" width="760" height="420" viewBox="0 0 760 420">',
               '<rect id="%s-bg" x="0" y="0" width="760" height="420" fill="#ffffff"/>' % figid]
        out.append('<text class="panel-label" x="34" y="34" font-family="Courier New" font-size="12" font-weight="bold" fill="#172033"><tspan x="34" y="34">%s</tspan></text>' % html.escape(panel))
        out.append('<text class="figure-title" x="380" y="34" text-anchor="middle" font-family="Liberation Serif" font-size="20" font-weight="bold" fill="#172033"><tspan x="380" y="34">%s</tspan></text>' % html.escape(title))
        for i, n in enumerate(nodes):
            x = xs[i]
            out.append('<g id="n%s" class="node node-%s" data-node-id="%s" data-object-type="%s" data-asset-id="%s" data-label="%s">' %
                       (n["id"], n["type"], n["id"], n["type"], n["asset"], html.escape(n["label"])))
            out.append('<rect class="node-box" x="%s" y="52" width="132" height="84" rx="4" fill="%s" stroke="#111111" stroke-width="2.4"/>' % (x, oldmap[n["type"]]))
            out.append('<g transform="translate(%s 86)">%s</g>' % (x + 66, icon_inline(n["asset"], "#ffffff", 1.8)))
            out.append('<text class="node-label" x="%s" y="122" text-anchor="middle" font-family="Liberation Serif" font-size="15" fill="#111111"><tspan x="%s" y="118">%s</tspan><tspan x="%s" y="133" font-size="8" fill="#374151">n = 3</tspan></text></g>' %
                       (x + 66, x + 66, html.escape(n["label"]), x + 66))
        if len(nodes) > 1:
            out.append('<line id="flow-1" class="connector" x1="%s" y1="94" x2="%s" y2="94" stroke="#64748b" stroke-width="2.8"/>' % (xs[0] + 132, xs[1] - 1))
        lx = 34.0
        seen = []
        for n in nodes:
            if n["type"] in seen:
                continue
            seen.append(n["type"])
            out.append('<rect class="legend-swatch" x="%s" y="374" width="9" height="9" rx="1" fill="%s" stroke="#9ca3af" stroke-width="1.1"/>' % (lx, oldmap[n["type"]]))
            out.append('<text class="legend-text" x="%s" y="382" font-family="Georgia" font-size="11" fill="#4b5563">%s</text>' % (lx + 14, html.escape(n["type"])))
            lx += 70 + 6 * len(n["type"])
        out.append('<text class="figure-caption" x="380" y="408" text-anchor="middle" font-family="Georgia" font-size="11" fill="#4b5563">%s</text></svg>' % html.escape(caption))
        return "".join(out)
    raise ValueError(kind)


def nodes_a():
    return [{"id": "o1", "type": "sample", "label": "Sample A", "asset": "sample_tube"},
            {"id": "o2", "type": "device", "label": "Incubator", "asset": "incubator"},
            {"id": "o3", "type": "device", "label": "Plate reader", "asset": "plate_reader"}]


def nodes_b():
    return [{"id": "o1", "type": "sample", "label": "Sample A", "asset": "sample_tube"},
            {"id": "o2", "type": "device", "label": "Incubator", "asset": "incubator"}]


def asset_svg(kind):
    if kind == "sample_tube":
        body = '<path d="M10 3 L10 15 Q10 21 12 21 Q14 21 14 15 L14 3" fill="none" stroke="#333333" stroke-width="1.7"/><rect x="9" y="2" width="6" height="2" rx="1" fill="#333333"/>'
    elif kind == "incubator":
        body = '<rect x="3" y="4" width="18" height="16" rx="2" fill="none" stroke="#333333" stroke-width="1.7"/><line x1="3" y1="9" x2="21" y2="9" stroke="#333333" stroke-width="1.4"/><circle cx="17.5" cy="6.5" r="1.2" fill="#333333"/>'
    else:
        body = '<rect x="2" y="7" width="20" height="11" rx="2" fill="none" stroke="#333333" stroke-width="1.7"/><path d="M6 7 L6 12 L12 12" fill="none" stroke="#333333" stroke-width="1.4"/><circle cx="18" cy="12.5" r="2" fill="none" stroke="#333333" stroke-width="1.4"/>'
    return '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">%s</svg>' % body


def build_case(root, case_id="01-01", layouts=None, assets=False, terms=None, contract=None, evil_style=False):
    root = Path(root); series = root / "inputs" / "series"; series.mkdir(parents=True, exist_ok=True)
    layouts = layouts or {"series_a": "inkscape", "series_b": "mpl"}
    content = {
        "series_a": (nodes_a(), "Equipment layout", "A", "Fig. A. Equipment at 25 °C; n = 3."),
        "series_b": (nodes_b(), "Incubation schedule", "B", "Fig. B. Incubation for 24 h; n = 3."),
        "series_c": ([{"id": "o1", "type": "sample", "label": "Sample B", "asset": "sample_tube"},
                      {"id": "o2", "type": "device", "label": "Plate reader", "asset": "plate_reader"},
                      {"id": "o3", "type": "reagent", "label": "Assay dye", "asset": "dye"}],
                     "Signal readout", "C", "Fig. C. Readout at 600 nm; n = 3."),
    }
    for fid, kind in layouts.items():
        ns, title, panel, cap = content.get(fid) or (nodes_b(), "Added figure", "D", "Fig. D. Added at 25 °C; n = 3.")
        (series / (fid + ".svg")).write_text(render_figure(kind, fid, title, panel, ns, cap), encoding="utf-8")
    sd = style_doc()
    if evil_style:
        sd["palette"]["colors"] = ["#ff0000", "#00ff00"]
        sd["typography"]["family"] = "Courier New"
    (series / "style.json").write_text(json.dumps(sd, indent=2), encoding="utf-8")
    amap = {"sample_tube.svg": "sample_tube", "incubator.svg": "incubator", "plate_reader.svg": "plate_reader"}
    if assets:
        for fn in ("sample_tube.svg", "incubator.svg", "plate_reader.svg"):
            (series / fn).write_text(asset_svg(fn[:-4]), encoding="utf-8")
        (series / "assets_map.json").write_text(json.dumps(amap, indent=2), encoding="utf-8")
    if terms is not None:
        (series / "terms.csv").write_text(terms, encoding="utf-8", newline="")
    case = {"case_id": case_id, "figures": [fid + ".svg" for fid in layouts], "style": "inputs/series/style.json",
            "objects": ["o1", "o2", "o3"],
            "preserve": [{"kind": "measure", "value": "25 °C"}, {"kind": "count", "value": "n = 3"}],
            "output_contract": ["figures", "style_spec", "asset_map", "verification", "summary"]}
    if assets:
        case["assets"] = sorted(amap); case["asset_count"] = len(amap)
    if terms is not None:
        case["terms"] = "inputs/series/terms.csv"
    if contract is not None:
        case["output_contract"] = contract
    (root / "case.json").write_text(json.dumps(case, indent=2), encoding="utf-8")
    (root / "task.md").write_text("# Private synthetic fixture\n\nPreserve 25 °C and n = 3.\n", encoding="utf-8")
    return root


def read_out(out, name="result.json"):
    return json.loads(Path(out, name).read_text(encoding="utf-8"))


def check(cond, label, errors):
    if not cond:
        errors.append(label)
        print("  FAIL", label)
    else:
        print("  ok  ", label)


def run_case(name, inp, tmp, extra=None, errors=None):
    extra = extra or {}
    out = Path(tmp) / (name + "-out"); work = Path(tmp) / (name + "-work")
    print("\n[%s] %s" % (name, inp))
    res = run_pipeline(str(inp), str(out), str(work), **extra)
    print("  ->", res["status"], res["verification"], "contract", res["contract"])
    check(res["status"] == "success", name + ": run status success", errors)
    check(res["verification"]["fail"] == 0, name + ": verification zero failures", errors)
    check(res["contract"]["ok"], name + ": contract ok", errors)
    return res, out, work


def main():
    errors = []
    print("SciSeries Steward selftest (author-made synthetic fixtures only)")
    doc, rc = doctor(); print("Python", doc["python"], "Pillow", doc["pillow"])
    # STEWARD_SELFTEST_BASE lets a restricted runner choose a writable scratch
    # parent. Plain mkdir (not tempfile's restricted ACL) also works under
    # Windows runners that deny directory creation inside a mkdtemp folder.
    class Scratch:
        def __enter__(self):
            base = Path(os.environ.get("STEWARD_SELFTEST_BASE") or os.getcwd())
            p = base / ("steward-selftest-%d" % os.getpid())
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)
            p.mkdir(parents=True, exist_ok=True)
            self.path = p
            return p
        def __exit__(self, *exc):
            if not os.environ.get("STEWARD_KEEP"):
                shutil.rmtree(self.path, ignore_errors=True)
            return False
    with Scratch() as td:
        T = Path(td)
        # ---- case 1: two figures, two exporters, no asset substitution yet ----
        in1 = build_case(T / "in1", "01-01")
        res1, out1, work1 = run_case("two-figures", in1, T, errors=errors)
        cfg1 = read_out(out1, "style_config.json"); r1 = read_out(out1)
        check(cfg1["objects"]["types"] == {"sample": TARGET[0], "device": TARGET[1]}, "case1: type->palette order locked", errors)
        check(cfg1["typography"]["font_family"] == TYPEFACE, "case1: font token from reference", errors)
        check((out1 / "prompts" / "series_style_brief.md").is_file() and (out1 / "prompts" / "prompt_pack.json").is_file()
              and r1.get("prompts", {}).get("style_lock_sha256") == cfg1.get("style_lock_sha256")
              and r1.get("image_model_usage", {}).get("used") is False, "case1: prompt pack/style lock exported; no image-model call falsely claimed", errors)
        check(cfg1["stroke"]["node_width"] == 1.4 and cfg1["stroke"]["connector_width"] == 1.4 and cfg1["stroke"]["thin_width"] == 0.9, "case1: stroke hierarchy extracted", errors)
        check(cfg1["objects"]["radius"] == 12.0, "case1: radius token extracted", errors)
        for fid in ("series_a", "series_b"):
            root = load_svg(out1 / "figures" / (fid + ".svg")); casc = Cascader(root)
            vals = [casc.color(el, "fill", "none") for el in walk(root) if local(el.tag) == "text" and casc.color(el, "fill", "none") != "none"]
            fams = {casc.computed(el, "font-family", "") for el in walk(root) if local(el.tag) in ("text", "tspan")}
            png = (out1 / "figures" / (fid + ".png")).read_bytes()
            check(fams == {TYPEFACE}, fid + ": every text/tspan computed font unified", errors)
            check(png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000, fid + ": real non-empty PNG preview", errors)
            allowed_text = {"#ffffff", cfg1["roles"]["text"], cfg1["roles"]["title"], cfg1["roles"]["muted"]} | set(TARGET)
            check(all(v in allowed_text for v in vals), fid + ": text colours use declared/derived tokens", errors)
        outa = (out1 / "figures" / "series_a.svg").read_text(encoding="utf-8")
        check("#0f9d8f" in outa and '#7c3aed' not in outa, "case1: mismatched device fills converged", errors)
        check("n = 3" in outa and "25 °C" in outa, "case1: protected numeric values retained", errors)
        check(set(r1) >= {"case_id", "status", "figures", "style_spec", "asset_map", "verification", "summary"}, "case1: list contract mirrored into result", errors)
        # ---- case 2: three figures incl. all three exporter dialects and third type ----
        in2 = build_case(T / "in2", "01-02", {"series_a": "inkscape", "series_b": "mpl", "series_c": "tspan"})
        res2, out2, work2 = run_case("three-figures", in2, T, errors=errors)
        cfg2 = read_out(out2, "style_config.json")
        check(cfg2["objects"]["types"] == {"sample": TARGET[0], "device": TARGET[1], "reagent": TARGET[2]}, "case2: third object type receives third categorical token", errors)
        check(res2["verification"]["pass"] >= 30, "case2: at least 30 read-back checks passed", errors)
        # tspan sub-tier should be caption size 9, outer label 11.
        rootc = load_svg(out2 / "figures" / "series_c.svg"); casc = Cascader(rootc)
        txt = [el for el in walk(rootc) if local(el.tag) == "text" and "node-label" in (el.get("class") or "")][0]
        spans = [el for el in txt if local(el.tag) == "tspan"]
        check(len(spans) == 2 and abs(casc.number(txt, "font-size", 0) - 11) < .01 and abs(casc.number(spans[1], "font-size", 0) - 9) < .01, "case2: tspan hierarchy mapped to label/caption scale", errors)
        # ---- case 3: approved vector assets + organizer-local path contract ----
        contract3 = {
            "series_a": {"type": "path", "required": True, "value": "exports/series_a_unified.svg"},
            "series_b": {"type": "path", "required": True, "value": "exports/series_b_unified.svg"},
            "series_a_preview": {"type": "path", "required": True, "value": "exports/series_a.png"},
            "series_b_preview": {"type": "path", "required": True, "value": "previews/series_b.png"},
            "style_guide": {"type": "path", "required": True, "value": "style_guide.json"},
            "asset_map": {"type": "path", "required": True, "value": "reuse/assets_map_copy.json"},
            "verification": {"type": "object", "required": True},
            "summary": {"type": "string", "required": True},
        }
        in3 = build_case(T / "in3", "01-03", {"series_a": "tspan", "series_b": "mpl"}, assets=True, contract=contract3)
        res3, out3, work3 = run_case("assets-contract", in3, T, errors=errors)
        map3 = read_out(out3, "asset_mapping.json"); r3 = read_out(out3)
        check(map3["available_asset_count"] == 3 and map3["used_assets"] == ["incubator", "plate_reader", "sample_tube"] and map3["unused_assets"] == [], "case3: all three supplied icons actually placed", errors)
        check(len(map3["rows"]) == 5 and all(len(x) == 64 for x in [r["asset_sha256"] for r in map3["rows"]]), "case3: five placements with source SHA-256", errors)
        for rel in ("exports/series_a_unified.svg", "exports/series_b_unified.svg", "exports/series_a.png", "previews/series_b.png", "style_guide.json", "reuse/assets_map_copy.json"):
            check((out3 / rel).is_file() and (out3 / rel).stat().st_size > 0, "case3: contract path materialized " + rel, errors)
        check(r3["series_a"] == "exports/series_a_unified.svg" and r3["series_b"] == "exports/series_b_unified.svg", "case3: organizer-local path fields reflect real outputs", errors)
        check(isinstance(r3["verification"], dict) and r3["verification"]["status"] == "pass", "case3: verification object embedded when contract asks for object", errors)
        for fid in ("series_a", "series_b"):
            rr = load_svg(out3 / "figures" / (fid + ".svg"))
            instances = [e.get("data-asset-instance") for e in walk(rr) if e.get("data-asset-instance")]
            symbols = {e.get("id"): e.get("data-source") for e in walk(rr) if local(e.tag) == "symbol"}
            check(len(instances) == (len(nodes_a()) if fid == "series_a" else len(nodes_b())), fid + ": one asset instance per semantic node", errors)
            check(all(k.startswith("stwd-asset-") and k.endswith("-ffffff") for k in symbols), fid + ": isolated, consistently recoloured symbols", errors)
        # ---- case 4: reference glossary is not a translation request ----
        glossary = "en,zh\nIncubator,培养箱\nPlate reader,酶标仪\nSample,样本\n"
        in4 = build_case(T / "in4", "01-04", {"series_a": "inkscape", "series_b": "tspan"}, terms=glossary)
        res4, out4, work4 = run_case("glossary", in4, T, errors=errors)
        cfg4 = read_out(out4, "style_config.json")
        check(cfg4["terms"]["mode"] == "reference_glossary" and not cfg4["terms"]["rules"] and len(cfg4["terms"]["glossary"]) == 3, "case4: bilingual table retained as glossary, not guessed replacements", errors)
        check("Incubator" in (out4 / "figures" / "series_a.svg").read_text(encoding="utf-8") and "培养箱" not in (out4 / "figures" / "series_a.svg").read_text(encoding="utf-8"), "case4: original English science labels untouched", errors)
        # Explicit aliases ARE actionable, only in text payload.
        in5 = build_case(T / "in5", "01-04-alias", {"series_a": "inkscape", "series_b": "tspan"},
                         terms="variant,canonical\nLeucocyte,leukocyte\nTumour,tumor\n")
        for fn in ("series_a.svg", "series_b.svg"):
            p = in5 / "inputs" / "series" / fn
            txt = p.read_text(encoding="utf-8").replace("Sample A", "Leucocyte marker").replace("Sample B", "Tumour marker")
            p.write_text(txt, encoding="utf-8")
        res5, out5, work5 = run_case("explicit-terms", in5, T, errors=errors)
        s5 = (out5 / "figures" / "series_a.svg").read_text(encoding="utf-8")
        r5 = load_svg(out5 / "figures" / "series_a.svg")
        visible5 = " ".join("".join(el.itertext()) for el in walk(r5) if local(el.tag) == "text")
        check("leukocyte marker" in visible5 and "Leucocyte marker" not in visible5 and any(el.get("data-label") == "Leucocyte marker" for el in walk(r5)), "explicit aliases: text normalised; ids/data attributes protected", errors)
        # ---- reuse on a new figure: prior confirmed tokens must beat a conflicting new style ----
        in6 = build_case(T / "in6", "01-03-next", {"series_d": "tspan"}, assets=True, evil_style=True)
        res6, out6, work6 = run_case("reuse-prior", in6, T, extra={"prior_config": str(out3 / "style_config.json"), "prior_assets_map": str(out3 / "asset_mapping.json")}, errors=errors)
        cfg6 = read_out(out6, "style_config.json")
        check(cfg6["objects"]["types"] == cfg1["objects"]["types"], "reuse: confirmed type colours inherited over conflicting new style", errors)
        check(cfg6["typography"]["font_family"] == TYPEFACE and res6["status"] == "success", "reuse: confirmed font inherited; new figure verified", errors)
        root6 = load_svg(out6 / "figures" / "series_d.svg")
        check(any(e.get("data-asset-instance") == "sample_tube" for e in walk(root6)) and any(e.get("data-asset-instance") == "device" for e in walk(root6)) is False, "reuse: approved sample_tube icon embedded on added figure", errors)
        # ---- spec-only addition: compose a brand-new annotated figure and apply confirmed style/rules ----
        in7 = build_case(T / "in7", "01-03-compose", {"series_a": "inkscape", "series_b": "mpl"}, assets=True,
                         contract={"required_fields": ["figures", "style_config", "asset_mapping", "verification", "summary"],
                                   "status": {"type": "string", "required": True, "enum": ["ok", "partial", "needs_review"]}})
        (in7 / "specs").mkdir()
        spec7 = {"figure_id": "fig_d", "panel": "D", "title": "Added readout workflow",
                 "caption": "Fig. D. Added workflow at 25 °C; n = 3.",
                 "objects": [{"node_id": "o1", "object_type": "sample", "label": "Sample C", "asset_id": "sample_tube", "sublabel": "n = 3"},
                             {"node_id": "o2", "object_type": "device", "label": "Incubator", "asset_id": "incubator"},
                             {"node_id": "o3", "object_type": "device", "label": "Plate reader", "asset_id": "plate_reader"}],
                 "connectors": [{"from": "o1", "to": "o2"}, {"from": "o2", "to": "o3"}]}
        (in7 / "specs" / "fig_d.json").write_text(json.dumps(spec7, ensure_ascii=False, indent=2), encoding="utf-8")
        cj7 = json.loads((in7 / "case.json").read_text(encoding="utf-8"))
        cj7["figures"].append({"figure_id": "fig_d", "spec": "specs/fig_d.json", "operation": "add"})
        (in7 / "case.json").write_text(json.dumps(cj7, ensure_ascii=False, indent=2), encoding="utf-8")
        res7, out7, work7 = run_case("compose-from-spec", in7, T, errors=errors)
        r7 = read_out(out7); m7 = read_out(out7, "asset_mapping.json")
        d7 = next(x for x in r7["figures"] if x.get("id") == "fig_d")
        check(d7.get("id") == "fig_d" and d7.get("composed") is True and (out7 / d7["svg"]).is_file() and (out7 / d7["png"]).is_file(), "compose: spec-only addition materialized as real SVG + PNG with metadata", errors)
        root7 = load_svg(out7 / "figures" / "fig_d.svg")
        nodes7 = [(e.get("data-node-id"), e.get("data-object-type")) for e in walk(root7) if e.get("data-node-id")]
        placed7 = [e.get("data-asset-instance") for e in walk(root7) if e.get("data-asset-instance")]
        check(nodes7 == [("o1", "sample"), ("o2", "device"), ("o3", "device")] and placed7 == ["sample_tube", "incubator", "plate_reader"], "compose: new figure carries semantic node annotations and three approved icons", errors)
        check(len(m7["rows"]) == 8 and len([r for r in m7["rows"] if r["figure"] == "fig_d.svg"]) == 3 and r7["status"] == "ok", "compose: mapping extended by three rows; status enum honoured as ok", errors)
        # ---- style dialect / term parser / inspection smoke checks ----
        alt = parse_style({"palette": ["#0072B2", "#D55E00"], "fonts": {"family": "Arial", "sizes": {"title": 18, "body": 12}},
                           "stroke_widths": [1, 2], "radius": 6, "color_map": {"#ff0000": "#0072B2"}})
        check(alt["palette"]["categorical"] == ["#0072b2", "#d55e00"] and alt["typography"]["font_family"] == "Arial" and alt["color_map"] == {"#ff0000": "#0072b2"}, "dialect: list palette, fonts/sizes, widths, mapping parsed", errors)
        alt2 = parse_style({"color_map": {"control": "#abcdef"}})
        check(alt2["objects"]["types"] == {"control": "#abcdef"}, "dialect: named color_map keys become semantic object-type tokens", errors)
        tt = parse_terms_csv("variant,canonical\nLeucocyte,leukocyte\nnaïve,native\n")
        check(tt["mode"] == "explicit_alias_mapping" and len(tt["rules"]) == 2, "dialect: explicit alias columns parsed", errors)
        insp = inspect_case(str(in3), str(in3 / "case.json"))
        check(insp["case_id"] == "01-03" and len(insp["figures"]) == 2 and len(insp["style_detected"]["palette"]["categorical"]) == 4, "inspect: reports inventory/tokens without mutating inputs", errors)

    print("\nSELFTEST", "PASS" if not errors else "FAIL", "errors=%d" % len(errors))
    if errors:
        print("\n".join(errors)); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
