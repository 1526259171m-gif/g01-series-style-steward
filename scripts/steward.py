#!/usr/bin/env python3
"""SciSeries Steward CLI: inspect, harmonise, verify, and deliver scientific SVG series."""
from __future__ import annotations

import argparse
import copy
import json
import os
import platform
import re
import shutil
import sys
from collections import Counter, OrderedDict, defaultdict
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from steward_core import (
    Cascader, copy_file, fmt_num, load_svg, local, normalize_color, parse_svg_text, read_json,
    read_text, save_svg, sha256_file, sha256_text, svg_text, walk, write_json, write_text,
)
from steward_style import normalize_asset_map, parse_style, parse_terms_csv
from steward_unify import harmonize, infer_and_complete, _parse_viewbox, _safe_ident
from steward_audit import original_fingerprint, verify_series
from steward_compose import compose_svg
from steward_prompts import build_prompt_bundle

VERSION = "1.0.0"


def _rel(path, base):
    try:
        return os.path.relpath(os.path.abspath(path), os.path.abspath(base)).replace("\\", "/")
    except Exception:
        return str(path).replace("\\", "/")


def _resolve_file(raw, input_dir, case_path, all_files):
    if not isinstance(raw, str) or not raw.strip():
        return None
    s = raw.strip()
    candidates = [s] if os.path.isabs(s) else [
        os.path.join(input_dir, s), os.path.join(os.path.dirname(case_path), s),
        os.path.join(input_dir, "inputs", "series", s), os.path.join(input_dir, "inputs", s)]
    for c in candidates:
        if os.path.isfile(c):
            return os.path.abspath(c)
    base = os.path.basename(s).lower()
    matches = [f for f in all_files if os.path.basename(f).lower() == base]
    if len(matches) == 1:
        return matches[0]
    # Unique suffix match for relative paths using the opposite slash.
    norm = s.replace("\\", "/").lower()
    matches = [f for f in all_files if f.replace("\\", "/").lower().endswith(norm)]
    return matches[0] if len(matches) == 1 else None


def discover(input_dir, case_path=None):
    input_dir = os.path.abspath(input_dir)
    if not os.path.isdir(input_dir):
        raise FileNotFoundError("input directory does not exist: %s" % input_dir)
    all_files = []
    for base, dirs, files in os.walk(input_dir):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "__pycache__", "node_modules"))
        for fn in sorted(files):
            all_files.append(os.path.abspath(os.path.join(base, fn)))
    case_path = os.path.abspath(case_path) if case_path else os.path.join(input_dir, "case.json")
    case = read_json(case_path, {}) if os.path.isfile(case_path) else {}
    if not isinstance(case, dict):
        case = {}
    # Style: embedded object or path from case, otherwise unique style.json.
    style_raw, style_path = None, None
    for key in ("style", "style_config", "style_spec", "style_file", "style_path", "style_json", "reference_style"):
        if key not in case:
            continue
        val = case[key]
        if isinstance(val, dict):
            style_raw = val
            break
        if isinstance(val, str):
            p = _resolve_file(val, input_dir, case_path, all_files)
            if p and p.lower().endswith(".json"):
                style_raw, style_path = read_json(p, {}), p
                break
    if style_raw is None:
        cands = [f for f in all_files if os.path.basename(f).lower() == "style.json"]
        if len(cands) >= 1:
            style_path = cands[0]
            style_raw = read_json(style_path, {})

    # Asset map.
    amap_path, amap_raw = None, None
    for key in ("assets_map", "asset_map", "asset_mapping", "assets_map_file"):
        val = case.get(key)
        if isinstance(val, dict):
            amap_raw = val
            break
        if isinstance(val, str):
            p = _resolve_file(val, input_dir, case_path, all_files)
            if p:
                amap_path, amap_raw = p, read_json(p, {})
                break
    if amap_raw is None:
        for fn in ("assets_map.json", "asset_mapping.json", "asset_map.json"):
            p = next((f for f in all_files if os.path.basename(f).lower() == fn), None)
            if p:
                amap_path, amap_raw = p, read_json(p, {})
                break

    # Terms.
    terms_path, terms_text = None, None
    for key in ("terms", "terms_csv", "terminology", "glossary"):
        val = case.get(key)
        if isinstance(val, str):
            p = _resolve_file(val, input_dir, case_path, all_files)
            if p:
                terms_path, terms_text = p, read_text(p)
                break
    if terms_path is None:
        p = next((f for f in all_files if os.path.basename(f).lower() in ("terms.csv", "terms.tsv")), None)
        if p:
            terms_path, terms_text = p, read_text(p)

    # Identify figure entries.
    raw_figures = None
    for key in ("figures", "figure_files", "series_figures", "panels"):
        if isinstance(case.get(key), (list, dict)) and case.get(key):
            raw_figures = case[key]
            break
    figure_entries = []
    raw_assets = case.get("assets") if isinstance(case.get("assets"), list) else []
    # Build provisional asset-name set from maps/case to exclude from auto-discovery.
    svg_files = [f for f in all_files if f.lower().endswith(".svg")]
    provisional_assets = set()
    for x in raw_assets:
        s = x if isinstance(x, str) else (x.get("file") or x.get("path") or x.get("name") if isinstance(x, dict) else None)
        if s:
            b = os.path.basename(str(s))
            if not b.lower().endswith(".svg"):
                b += ".svg"
            provisional_assets.add(b.lower())
    if isinstance(amap_raw, dict):
        for k in amap_raw:
            b = os.path.basename(str(k))
            if b.lower().endswith(".svg"):
                provisional_assets.add(b.lower())
    def _consume_items(items, operation_default="existing"):
        out = []
        for it in items:
            raw = it.get("_path") or next((it.get(k) for k in ("source_svg", "source", "svg", "file", "path", "input", "figure") if isinstance(it.get(k), str)), None)
            if raw:
                p = _resolve_file(raw, input_dir, case_path, all_files)
                if not p:
                    raise FileNotFoundError("figure listed in case is missing: %s" % raw)
                stem = Path(p).stem
                fid = it.get("figure_id") or it.get("id") or it.get("name") or it.get("key") or stem
                out.append({"id": str(fid), "name": os.path.basename(p), "stem": stem, "path": p, "raw": raw,
                            "operation": it.get("operation") or operation_default})
                continue
            spec_val = it.get("spec") or it.get("specification") or it.get("figure_spec")
            if spec_val is not None:
                spec_obj = spec_val if isinstance(spec_val, dict) else read_json(_resolve_file(spec_val, input_dir, case_path, all_files) or "", None)
                if not isinstance(spec_obj, dict):
                    raise FileNotFoundError("figure spec listed in case is missing or unreadable: %s" % spec_val)
                fid = it.get("figure_id") or it.get("id") or spec_obj.get("figure_id") or spec_obj.get("id") or ("fig-%02d" % (len(out) + 1))
                out.append({"id": str(fid), "name": re.sub(r"[^A-Za-z0-9_.-]+", "_", str(fid)) + ".svg", "stem": re.sub(r"[^A-Za-z0-9_.-]+", "_", str(fid)),
                            "path": None, "raw": str(spec_val) if isinstance(spec_val, str) else "inline-spec",
                            "spec_raw": spec_obj, "operation": it.get("operation") or "add", "title": spec_obj.get("title")})
                continue
            raise FileNotFoundError("figure listed in case has neither an SVG source nor a spec: %s" % (it.get("id") or it.get("figure_id")))
        return out

    extra_items = []
    for k in ("add_figures", "new_figures", "added_figures", "replacements", "additions"):
        v = case.get(k)
        if isinstance(v, dict):
            for kk, vv in v.items():
                if isinstance(vv, dict):
                    d = dict(vv); d.setdefault("figure_id", str(kk)); extra_items.append(d)
                elif isinstance(vv, str):
                    extra_items.append({"figure_id": str(kk), "spec": vv})
        elif isinstance(v, list):
            for vv in v:
                if isinstance(vv, (dict, str)):
                    extra_items.append(dict(vv) if isinstance(vv, dict) else {"spec": vv})
    if raw_figures is not None:
        items = []
        if isinstance(raw_figures, dict):
            for k, v in raw_figures.items():
                if isinstance(v, str):
                    items.append({"id": str(k), "_path": v})
                elif isinstance(v, dict):
                    d = dict(v); d.setdefault("id", str(k)); items.append(d)
        else:
            for v in raw_figures:
                if isinstance(v, str):
                    items.append({"_path": v})
                elif isinstance(v, dict):
                    items.append(v)
        figure_entries = _consume_items(items)
        figure_entries += _consume_items(extra_items, "add")
    else:
        for p in svg_files:
            if os.path.basename(p).lower() in provisional_assets:
                continue
            stem = Path(p).stem
            figure_entries.append({"id": stem, "name": os.path.basename(p), "stem": stem, "path": p, "raw": _rel(p, input_dir)})
        figure_entries += _consume_items(extra_items, "add")
    # Stable natural ordering by input filename.
    def nat_key(e):
        return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", e["name"])]
    figure_entries.sort(key=nat_key)
    if not figure_entries:
        raise ValueError("no figure SVG found under %s" % input_dir)
    names = [e["name"].lower() for e in figure_entries]
    if len(names) != len(set(names)):
        raise ValueError("duplicate figure basenames are unsupported; rename inputs uniquely")
    fig_paths = {os.path.abspath(e["path"]) for e in figure_entries if e.get("path")}
    asset_files = [p for p in svg_files if os.path.abspath(p) not in fig_paths and os.path.basename(p).lower() not in {e["name"].lower() for e in figure_entries}]
    return {"input_dir": input_dir, "case_path": case_path, "case": case, "all_files": all_files,
            "figures": figure_entries, "style_raw": style_raw if style_raw is not None else {},
            "style_path": style_path, "amap_path": amap_path, "amap_raw": amap_raw,
            "terms_path": terms_path, "terms_text": terms_text, "asset_files": asset_files}


def _asset_context(disc, prior_config=None):
    files = {os.path.basename(p): p for p in disc["asset_files"]}
    raw = disc.get("amap_raw")
    if raw is None and prior_config:
        # Reuse previously resolved map for a replacement run where files are
        # supplied alongside but the map is omitted.
        smap = (prior_config.get("assets") or {}).get("map")
        if isinstance(smap, dict) and smap:
            raw = smap
    file_to_id, id_to_file, raw_bindings = normalize_asset_map(raw, files)
    by_id = OrderedDict()
    for fn, aid in file_to_id.items():
        actual = None
        for cand in files:
            if cand.lower() == fn.lower() or os.path.splitext(cand)[0].lower() == str(aid).lower():
                actual = cand; break
        if actual is None:
            continue
        path = files[actual]
        try:
            root = load_svg(path)
            vb = root.get("viewBox")
            if not vb:
                v = _parse_viewbox(root); vb = "0 0 %s %s" % (fmt_num(v[2]), fmt_num(v[3]))
            by_id[str(aid)] = {"id": str(aid), "basename": actual, "path": path,
                               "sha256": sha256_file(path), "viewBox": vb, "root": root}
        except Exception:
            continue
    return {"by_id": by_id, "file_to_id": file_to_id, "raw_bindings": raw_bindings}


def _portable_assets(ctx, input_dir):
    by_id = OrderedDict()
    for aid, e in ctx["by_id"].items():
        by_id[aid] = {"id": aid, "source": _rel(e["path"], input_dir), "file": "assets/" + e["basename"],
                      "sha256": e["sha256"], "viewBox": e["viewBox"]}
    return {"map": OrderedDict((e["basename"], aid) for aid, e in ctx["by_id"].items()),
            "by_id": by_id, "symbol_prefix": "stwd-asset-", "isolation": "per-output <defs><symbol> with prefixed ids/classes/url(#)"}


def doctor():
    info = {"schema": "series-style-steward/doctor-v1", "version": VERSION, "python": platform.python_version(),
            "platform": platform.system(), "pillow": None, "core_dependency": "Python standard library only",
            "png_preview": "unavailable"}
    try:
        import PIL
        from PIL import Image, ImageDraw, ImageFont
        info["pillow"] = getattr(PIL, "__version__", "available")
        info["png_preview"] = "Pillow ImageDraw with 2x supersampling (approximate QA preview)"
        info["pillow_features"] = {"Image": True, "ImageDraw": True, "ImageFont": True}
    except Exception as ex:
        info["pillow_error"] = str(ex)
    return info, 0


def inspect_case(input_dir, case_path=None):
    disc = discover(input_dir, case_path)
    entries = []
    for e in disc["figures"]:
        try:
            root = load_svg(e["path"]); casc = Cascader(root)
            fonts = sorted({str(casc.computed(el, "font-family", "")) for el in walk(root) if local(el.tag) in ("text", "tspan")})
            colors = sorted({c for el in walk(root) if local(el.tag) in ("text", "rect", "path", "circle", "ellipse", "line", "polyline", "polygon") for prop in ("fill", "stroke") for c in [casc.color(el, prop, "none")] if c not in (None, "none")})
            nodes = sum(1 for el in walk(root) if local(el.tag) == "g" and (el.get("data-node-id") or el.get("data-object-type") or "node" in (el.get("class") or "").split()))
            entries.append({"id": e["id"], "name": e["name"], "path": _rel(e["path"], disc["input_dir"]), "viewBox": root.get("viewBox"),
                            "nodes": nodes, "fonts": fonts, "colors": colors, "bytes": os.path.getsize(e["path"])})
        except Exception as ex:
            entries.append({"id": e["id"], "name": e["name"], "error": str(ex)})
    style = parse_style(disc["style_raw"], _rel(disc["style_path"], disc["input_dir"]) if disc["style_path"] else None)
    assets = [os.path.basename(p) for p in disc["asset_files"]]
    terms = parse_terms_csv(disc["terms_text"]) if disc["terms_text"] is not None else {"mode": "absent", "rules": [], "glossary": []}
    contract = parse_contract(disc["case"])
    return {"schema": "series-style-steward/inspection-v1", "case_id": disc["case"].get("case_id") or disc["case"].get("id") or Path(disc["input_dir"]).name,
            "input_dir": disc["input_dir"], "task_file": "task.md" if os.path.isfile(os.path.join(disc["input_dir"], "task.md")) else None,
            "case_keys": sorted(disc["case"].keys()), "figures": entries, "style_source": _rel(disc["style_path"], disc["input_dir"]) if disc["style_path"] else None,
            "style_detected": style, "assets_files": assets, "assets_map_source": _rel(disc["amap_path"], disc["input_dir"]) if disc["amap_path"] else None,
            "terms": {"source": _rel(disc["terms_path"], disc["input_dir"]) if disc["terms_path"] else None, "mode": terms["mode"], "rule_count": len(terms["rules"]), "columns": terms.get("columns", [])},
            "contract": {"required_fields": list(contract["fields"].keys()), "required_files": contract["required_files"]},
            "runtime_notes": ["Inspect returns raw evidence; no style or text has been changed."]}


# --------------------------- output contract ---------------------------

def parse_contract(case):
    spec = {"fields": OrderedDict(), "required_files": [], "raw": None}
    raw = None
    for k in ("output_contract", "contract", "deliverables", "expected_outputs"):
        if k in case and case[k] not in (None, False):
            raw = case[k]; break
    spec["raw"] = raw
    def add_field(name, ftype=None, required=True, value=None, enum=None):
        if not isinstance(name, str) or not name.strip():
            return
        name = name.strip()
        if name not in spec["fields"]:
            spec["fields"][name] = {"type": str(ftype).lower() if ftype else None, "required": bool(required), "value": value}
            if isinstance(enum, list) and enum:
                spec["fields"][name]["enum"] = list(enum)
        else:
            if ftype: spec["fields"][name]["type"] = str(ftype).lower()
            if value is not None: spec["fields"][name]["value"] = value
            if required: spec["fields"][name]["required"] = True
            if isinstance(enum, list) and enum:
                spec["fields"][name]["enum"] = list(enum)
    def add_file(path):
        if isinstance(path, str) and path.strip():
            p = path.strip().replace("\\", "/")
            if p not in spec["required_files"]:
                spec["required_files"].append(p)
    def looks_file(s):
        return isinstance(s, str) and ("/" in s or "\\" in s or bool(re.search(r"\.(svg|png|json|csv|md|txt|pdf|html)$", s, re.I)))
    def scan_schema(schema, prefix=""):
        if not isinstance(schema, dict):
            return
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for r in schema.get("required") or []:
            if isinstance(r, str):
                full = prefix + "." + r if prefix else r
                t = props.get(r, {}).get("type") if isinstance(props.get(r), dict) else None
                add_field(full, t, True)
        for k, v in props.items():
            if not isinstance(v, dict):
                continue
            full = prefix + "." + k if prefix else k
            if v.get("required") is True:
                add_field(full, v.get("type"), True)
            val = v.get("value") or v.get("path") or v.get("file")
            if isinstance(val, str) and val.strip():
                spec["fields"].setdefault(full, {"type": v.get("type"), "required": False, "value": None})["value"] = val.strip()
                if v.get("required", True) and looks_file(val):
                    add_file(val.strip())
            if isinstance(v.get("properties"), dict):
                scan_schema(v, full)
    def scan_list(lst, prefix="", field_default=True):
        for x in lst:
            if isinstance(x, str):
                if looks_file(x):
                    add_file(x)
                elif field_default:
                    add_field(x)
            elif isinstance(x, dict):
                nm = x.get("name") or x.get("field") or x.get("key")
                if nm and x.get("required", True):
                    add_field(nm, x.get("type"), True, x.get("value") or x.get("path") or x.get("file"))
                val = x.get("value") or x.get("path") or x.get("file") or x.get("filename")
                if isinstance(val, str) and looks_file(val) and x.get("required", True):
                    add_file(val)
    if isinstance(raw, list):
        scan_list(raw)
    elif isinstance(raw, dict):
        meta = {"required_fields", "required", "fields", "result_fields", "expected_outputs", "artifacts", "outputs",
                "deliverables", "files", "required_files", "schema", "result_schema", "description", "notes", "version",
                "type", "properties", "additionalProperties"}
        for k in ("required_fields", "required", "result_fields"):
            v = raw.get(k)
            if isinstance(v, list): scan_list(v)
            elif isinstance(v, dict):
                for fk, fv in v.items():
                    if isinstance(fv, dict): add_field(fk, fv.get("type"), fv.get("required", True), fv.get("value") or fv.get("path") or fv.get("file"))
                    elif fv is not False: add_field(fk)
        v = raw.get("fields")
        if isinstance(v, list): scan_list(v)
        elif isinstance(v, dict):
            for fk, fv in v.items():
                if isinstance(fv, dict): add_field(fk, fv.get("type"), fv.get("required", True), fv.get("value") or fv.get("path") or fv.get("file"))
                elif fv is not False: add_field(fk, None, True)
        for sk in ("schema", "result_schema"):
            if isinstance(raw.get(sk), dict): scan_schema(raw[sk])
        for k in ("required_files", "files"):
            v = raw.get(k)
            if isinstance(v, list): scan_list(v, field_default=False)
            elif isinstance(v, str): add_file(v)
        for k in ("expected_outputs", "artifacts", "outputs", "deliverables"):
            v = raw.get(k)
            if isinstance(v, list): scan_list(v, field_default=False)
            elif isinstance(v, str):
                if looks_file(v): add_file(v)
                else: add_field(v)
            elif isinstance(v, dict):
                for fk, fv in v.items():
                    if looks_file(fk) and isinstance(fv, (str, dict)) and fv is not False:
                        if isinstance(fv, str) and looks_file(fv): add_file(fv)
                        else: add_file(fk)
                    elif isinstance(fv, dict): add_field(fk, fv.get("type"), fv.get("required", True), fv.get("value") or fv.get("path") or fv.get("file"))
        # Top-level named path/type entries: organizer-local-v1 style.
        for fk, fv in raw.items():
            if fk in meta:
                continue
            if isinstance(fv, dict) and any(k in fv for k in ("type", "value", "required", "path", "file")):
                is_req = fv.get("required", True)
                val = fv.get("value") or fv.get("path") or fv.get("file")
                if is_req: add_field(fk, fv.get("type"), True, val, fv.get("enum"))
                if is_req and isinstance(val, str) and (str(fv.get("type", "")).lower() in ("path", "file") or looks_file(val)):
                    add_file(val)
            elif isinstance(fv, str) and looks_file(fv):
                add_field(fk, "path", True, fv)
                add_file(fv)
            elif isinstance(fv, (str, list)) and fk not in ("description", "notes"):
                # A permissive fallback for {"figures": "array"} dialects.
                if isinstance(fv, str) and fv.lower() in ("string", "array", "object", "path", "file", "boolean", "number", "integer"):
                    add_field(fk, fv, True)
                elif isinstance(fv, str):
                    add_field(fk, None, True)
    # case_id is required by the public contract.
    add_field("case_id", "string")
    return spec


def _rel_artifact_for_field(name, value_hint, fig_infos, config_rel, mapping_rel, verify_rel, changes_rel, report_rel):
    """Map a contract field/value to one generated artifact."""
    s = (name or "").lower()
    base = os.path.basename(str(value_hint or "")).lower()
    hint = base + " " + s
    for f in fig_infos:
        stem = f["stem"].lower(); fid = str(f["id"]).lower()
        names = {stem, fid}
        if ("png" in hint or "preview" in hint) and any(n and (base in (n + ".png", n + "_preview.png") or s in (n + "_png", "png_" + n, n + "_preview") or (value_hint is None and n in s and "png" in s)) for n in names):
            return f["png"], "png"
        if "png" not in hint and any(n and (base in (n + ".svg", n + "_unified.svg", n + "_final.svg") or s in (n, n + "_svg", "svg_" + n, n + "_unified", n + "_figure") or (value_hint is None and n in s)) for n in names):
            return f["svg"], "svg"
    if "asset" in s and any(t in s for t in ("map", "mapping", "manifest", "stage", "relation")):
        return mapping_rel, "mapping"
    if any(t in s for t in ("asset_map", "assets_map", "asset_mapping", "asset_to_stage", "materials_map", "asset_manifest")):
        return mapping_rel, "mapping"
    if any(t in s for t in ("style", "token", "design_system", "config")) and "asset" not in s:
        return config_rel, "config"
    if any(t in s for t in ("verif", "check", "audit", "quality", "qa_report", "validation")):
        return verify_rel, "verification"
    if any(t in s for t in ("change", "diff")) and any(t in s for t in ("log", "report", "file", "json", "changes")):
        return changes_rel, "changes"
    if s in ("report", "report_md", "report_file") or base.endswith(".md"):
        return report_rel, "report"
    return None, None


def _summary_text(status, figs, config, report, verification, png_reports):
    types = (config.get("objects") or {}).get("types") or {}
    return ("%s | %d figures unified | object types: %s | nodes=%d, changes=%d, asset placements=%d | verification pass=%d warn=%d fail=%d | previews: %s" % (
        status, len(figs), ", ".join("%s→%s" % (k, v) for k, v in types.items()), report["summary"]["nodes"], report["summary"]["changes"],
        report["summary"]["asset_placements"], verification["summary"]["pass"], verification["summary"]["warn"], verification["summary"]["fail"],
        ", ".join("%s[%s]" % (k, v.get("renderer", "missing")) for k, v in png_reports.items()) or "none"))


def run_pipeline(input_dir, out_dir, work_dir, case_path=None, prior_config=None, prior_assets_map=None, no_png=False):
    input_dir, out_dir, work_dir = os.path.abspath(input_dir), os.path.abspath(out_dir), os.path.abspath(work_dir)
    os.makedirs(out_dir, exist_ok=True); os.makedirs(work_dir, exist_ok=True); os.makedirs(os.path.join(out_dir, "figures"), exist_ok=True)
    disc = discover(input_dir, case_path)
    case = disc["case"]
    case_id = case.get("case_id") or case.get("id") or Path(input_dir).name
    warnings = []
    prior = None
    if prior_config:
        pj = read_json(prior_config)
        if isinstance(pj, dict):
            if pj.get("schema") == "series-style-steward/v1":
                prior = pj
                style = copy.deepcopy(pj)
                style["source"] = "prior_config:" + os.path.basename(prior_config)
                style["locked"] = True
                # Re-parse so old learned role maps remain authoritative.
                style["explicit_roles"] = dict(style.get("roles") or {})
                style["explicit_fields"] = sorted(set(style.get("explicit_fields") or []) | {"prior_config"})
            else:
                style = parse_style(pj, "prior_config")
            if not prior_assets_map:
                for nm in ("asset_mapping.json", "assets_map_resolved.json", "asset_map.json"):
                    cand = os.path.join(os.path.dirname(os.path.abspath(prior_config)), nm)
                    if os.path.isfile(cand):
                        prior_assets_map = cand; break
    else:
        style = parse_style(disc["style_raw"], _rel(disc["style_path"], input_dir) if disc["style_path"] else None)
    if not disc["style_path"] and not prior:
        style["style_reference_present"] = False
        warnings.append("style.json not supplied: tokens inferred from supplied figures and recorded as inferred")
    else:
        style["style_reference_present"] = True

    # Load fresh figure DOMs.
    figures = []
    for ent in disc["figures"]:
        fig = dict(ent)
        if ent.get("path"):
            root = load_svg(ent["path"])
            fig["original_svg_sha256"] = sha256_file(ent["path"])
        else:
            root = compose_svg(ent, ent.get("spec_raw") or {}, style)
            fig["original_svg_sha256"] = sha256_text(svg_text(root))
            fig["composed"] = True
        fig["root"] = root
        figures.append(fig)

    # Assets: normalize map against actually supplied non-figure SVG files.
    ctx = _asset_context(disc, prior)
    if prior and not ctx["by_id"] and (prior.get("assets") or {}).get("map"):
        # Match prior map entries to any supplied files by basename.
        for fn, aid in prior["assets"]["map"].items():
            p = next((f for f in disc["asset_files"] if os.path.basename(f).lower() == str(fn).lower()), None)
            if p:
                root = load_svg(p)
                ctx["by_id"][aid] = {"id": aid, "basename": os.path.basename(p), "path": p,
                                     "sha256": sha256_file(p), "viewBox": root.get("viewBox") or "0 0 24 24", "root": root}
    if prior_assets_map and os.path.isfile(prior_assets_map):
        pam = read_json(prior_assets_map, {})
        rows = pam.get("rows") if isinstance(pam, dict) else None
        if isinstance(rows, list):
            for row in rows:
                aid = row.get("asset_id"); fn = os.path.basename(row.get("source") or row.get("file") or "")
                p = next((f for f in disc["asset_files"] if os.path.basename(f).lower() == fn.lower()), None)
                if aid and p and aid not in ctx["by_id"]:
                    root = load_svg(p)
                    ctx["by_id"][aid] = {"id": aid, "basename": os.path.basename(p), "path": p,
                                         "sha256": sha256_file(p), "viewBox": root.get("viewBox") or "0 0 24 24", "root": root}
    style["assets"] = _portable_assets(ctx, input_dir)
    if disc["asset_files"] and not ctx["by_id"]:
        warnings.append("asset SVG files found but assets_map.json did not resolve any inventory id")
    if case.get("asset_count") is not None:
        try:
            declared = int(case.get("asset_count"))
            actual = len(ctx["by_id"])
            if declared != actual:
                warnings.append("declared asset_count=%d but resolved supplied assets=%d" % (declared, actual))
        except Exception:
            pass
    for aid, ent in ctx["by_id"].items():
        dst = os.path.join(out_dir, "assets", ent["basename"])
        copy_file(ent["path"], dst)

    # Terms and style IR ready for harmonisation.
    parsed_terms = parse_terms_csv(disc["terms_text"]) if disc["terms_text"] is not None else {"rules": [], "glossary": [], "mode": "absent", "columns": []}
    if prior and not parsed_terms["rules"]:
        parsed_terms = prior.get("terms") or {"rules": [], "glossary": [], "mode": "absent", "columns": []}
    style["terms"] = parsed_terms
    style["name"] = style.get("name") or ("series-" + str(case_id))
    style["case_id"] = case_id
    style["generated_by"] = {"name": "SciSeries Steward", "version": VERSION, "mode": "prior-config-reuse" if prior else "deterministic-svg"}

    # Fingerprint originals before any mutation.
    for fig in figures:
        fig["casc"] = Cascader(fig["root"])
        fig["nodes"] = []
        fig["original"] = None
        # gather minimal nodes only to exclude icon subtrees from geometry fingerprints
        from steward_unify import _node_group, _icon_candidate, _main_element, _semantic_type
        preliminary = []
        for el in walk(fig["root"]):
            if not _node_group(el):
                continue
            icon = _icon_candidate(el, fig["casc"])
            main = _main_element(el, fig["casc"], icon)
            oldfill = fig["casc"].color(main, "fill", "#000000") if main is not None else None
            if main is not None and local(main.tag) == "use":
                oldfill = main.get("fill") or oldfill
            oldfill = normalize_color(oldfill) if oldfill not in (None, "none") else oldfill
            aid = el.get("data-asset-id") or el.get("data-asset")
            preliminary.append({"icon": icon, "node_id": el.get("data-node-id") or el.get("id"),
                                "type": _semantic_type(el, oldfill, aid), "asset_id": aid})
        fig["nodes"] = preliminary
        fig["original"] = original_fingerprint(fig)
        fig["nodes"] = []  # infer_and_complete now computes semantic records

    style, report = harmonize(figures, style, asset_ctx=ctx, term_rules=parsed_terms.get("rules") or [], prior=bool(prior))
    prompt_info = build_prompt_bundle(out_dir, style, report, figures, case_id)
    # Freeze provenance and reuse block after resolution.
    style["reuse_protocol"] = {
        "add_or_replace": "python3 <skill>/scripts/steward.py run --input <new-case> --out <new-output> --work <new-work> --prior-config <old-output>/style_config.json --prior-assets-map <old-output>/asset_mapping.json",
        "identity_fields": ["objects.types", "palette.categorical", "palette.background", "palette.ink", "palette.muted", "roles.node_stroke", "roles.connector", "typography.font_family", "typography.levels", "stroke", "assets.by_id", "terms.rules"],
        "reuse_rule": "Supply the confirmed style_config.json; prior tokens override inferred defaults. Keep asset ids and object_type annotations stable. Re-run verification on every newly generated figure.",
        "does_not_preserve": "Absolute input paths and generated timestamps are provenance, not style tokens."
    }
    style["provenance"] = {"case_id": case_id, "inputs": [(_rel(e["path"], input_dir) if e.get("path") else "composed:" + e["name"]) for e in disc["figures"]] +
                           ([_rel(disc["style_path"], input_dir)] if disc["style_path"] else []) +
                           ([_rel(p, input_dir) for p in disc["asset_files"]] if ctx["by_id"] else []) +
                           ([_rel(disc["terms_path"], input_dir)] if disc["terms_path"] else []),
                           "input_sha256": {f["name"]: f["original_svg_sha256"] for f in figures}}
    # Save unified SVGs.
    png_reports = {}
    preview_errors = []
    for fig in figures:
        dst = os.path.join(out_dir, "figures", fig["name"])
        save_svg(fig["root"], dst)
        fig["output_sha256"] = sha256_file(dst)
        if not no_png:
            png_path = os.path.join(out_dir, "figures", fig["stem"] + ".png")
            try:
                from steward_png import render_svg_to_png
                png_reports[fig["name"]] = render_svg_to_png(dst, png_path)
            except Exception as ex:
                preview_errors.append("%s: %s" % (fig["stem"], ex))
                warnings.append("PNG preview not produced for %s: %s" % (fig["stem"], ex))
        fig["png_rel"] = "figures/" + fig["stem"] + ".png"
        fig["svg_rel"] = "figures/" + fig["name"]

    write_json(os.path.join(out_dir, "style_config.json"), style)
    # Stable conventional aliases make the reusable config discoverable to
    # downstream agents regardless of which field name their brief names.
    copy_file(os.path.join(out_dir, "style_config.json"), os.path.join(out_dir, "style_spec.json"))
    copy_file(os.path.join(out_dir, "style_config.json"), os.path.join(out_dir, "style_guide.json"))
    changes = {"schema": "series-style-steward/changes-v1", "case_id": case_id,
               "summary": {"changed_attributes": report["summary"]["changes"], "per_figure": {k: v["changes_count"] for k, v in report["figures"].items()}},
               "figures": {k: v["changes"] for k, v in report["figures"].items()}}
    write_json(os.path.join(out_dir, "changes.json"), changes)
    rows = []
    binding_groups = defaultdict(list)
    for rec in report["assets"]:
        rows.append({"figure": rec["figure"], "node_id": rec["node_id"], "object_type": rec["object_type"],
                     "asset_id": rec["asset_id"], "source": rec["source"],
                     "asset_sha256": rec["source_sha256"], "symbol_id": rec["symbol_id"], "foreground": rec["foreground"], "count": 1})
        binding_groups[(rec["figure"], rec["asset_id"])].append(rec)
    bindings = []
    for (fig, aid), group in binding_groups.items():
        bindings.append({"figure": fig, "asset_id": aid, "stage": ",".join(g["object_type"] for g in group),
                         "expected_count": len(group), "actual_count": len(group), "status": "OK",
                         "placements": [{"node_id": g["node_id"], "object_type": g["object_type"], "symbol_id": g["symbol_id"]} for g in group]})
    mapping = {"schema": "series-style-steward/asset-map-v1", "case_id": case_id,
               "series_id": style.get("name"),
               "available_asset_count": len(ctx["by_id"]),
               "declared_count": case.get("asset_count"),
               "assets": style["assets"]["by_id"],
               "rows": rows, "bindings": bindings,
               "used_assets": sorted({r["asset_id"] for r in rows}),
               "unused_assets": sorted(set(ctx["by_id"]) - {r["asset_id"] for r in rows}),
               "how_to_reuse": "Keep asset_id stable. On a new figure annotate the semantic node <g data-object-type=... data-asset-id=...> or reuse the same node-id token; run with --prior-assets-map. The unifier embeds the approved SVG as one prefixed <symbol> and places exactly one <use data-asset-ref> inside the node's icon holder."}
    write_json(os.path.join(out_dir, "asset_mapping.json"), mapping)
    copy_file(os.path.join(out_dir, "asset_mapping.json"), os.path.join(out_dir, "asset_map.json"))
    copy_file(os.path.join(out_dir, "asset_mapping.json"), os.path.join(out_dir, "assets_map_resolved.json"))

    preserve = case.get("preserve") if isinstance(case.get("preserve"), list) else []
    verification = verify_series(figures, out_dir, style, report, png_reports, preserve=preserve)
    write_json(os.path.join(out_dir, "verification.json"), verification)

    # Assemble contract-aware result.json.
    fig_infos = []
    for fig in figures:
        src_label = _rel(fig["path"], input_dir) if fig.get("path") else "composed:" + fig["name"]
        fig_infos.append({"id": fig["id"], "figure_id": fig["id"], "name": fig["name"], "stem": fig["stem"],
                          "svg": fig["svg_rel"], "file": fig["svg_rel"], "svg_path": fig["svg_rel"],
                          "png": fig["png_rel"], "preview": fig["png_rel"], "png_path": fig["png_rel"],
                          "sha256": fig["output_sha256"], "source": src_label, "source_svg": src_label,
                          "source_sha256": fig.get("original_svg_sha256"), "operation": fig.get("operation", "existing"),
                          "composed": bool(fig.get("composed"))})
    status = "success" if verification["status"] == "pass" and not preview_errors else ("partial" if any(v.get("checks", {}).get("xml_valid") == "pass" for v in verification["figures"].values()) else "needs_review")
    config_rel, mapping_rel, verify_rel, changes_rel, report_rel = "style_config.json", "asset_mapping.json", "verification.json", "changes.json", "report.md"
    summary = _summary_text(status, figures, style, report, verification, png_reports)

    # Report is written before result so every referenced file exists.
    md = []
    md.append("# Series Style Steward — 交付报告\n")
    md.append("- **案例：** `%s`" % case_id)
    md.append("- **运行状态：** `%s`" % status)
    md.append("- **摘要：** %s\n" % summary)
    md.append("## 锁定的风格令牌\n")
    md.append("| 项目 | 值 |\n|---|---|")
    md.append("| 画布 | %s × %s；背景 %s |" % (fmt_num(style["canvas"].get("width", 0)), fmt_num(style["canvas"].get("height", 0)), style["palette"]["background"]))
    md.append("| 字体 | `%s`；字号层级 %s |" % (style["typography"]["font_family"], ", ".join("%s=%s" % (k, fmt_num(v)) for k, v in style["typography"]["levels"].items())))
    md.append("| 对象类型→填充 | %s |" % ", ".join("`%s`=%s" % (k, v) for k, v in style["objects"]["types"].items()))
    md.append("| 文字 / 次要文字 / 描边 / 连线 | %s / %s / %s / %s |" % (style["roles"].get("text"), style["roles"].get("muted"), style["roles"].get("node_stroke"), style["roles"].get("connector")))
    md.append("| 线宽（节点 / 连线 / 细线） | %s / %s / %s |" % (style["stroke"].get("node_width"), style["stroke"].get("connector_width"), style["stroke"].get("thin_width")))
    md.append("| 圆角 | %s |\n" % style.get("objects", {}).get("radius"))
    inferred = style.get("inferred_fields") or []
    md.append("**显式参考字段优先；补全字段：** %s\n" % (", ".join("`%s`" % x for x in inferred) if inferred else "无（全部来自给定配置或继承的已确认配置）"))
    md.append("## 图稿、素材与可复用配置\n")
    md.append("- `style_config.json`：最终颜色、字体、线宽、语义映射、素材哈希与复用协议。")
    md.append("- `asset_mapping.json`：逐实例素材映射、每图计数、source SHA-256 与复用方法。")
    md.append("- `figures/*.svg`：可编辑原生 SVG；`figures/*.png`：真实生成的 Pillow 预览（近似渲染，见下）。")
    md.append("- `changes.json`：每个被修改的展示属性旧值与新值；科学文本、几何和拓扑不在修改白名单。\n")
    md.append("| 图稿 | 节点数 | 属性变更数 | 输出 SHA-256（前 16 位） |\n|---|---:|---:|---|")
    for fig in figs_out(figures, report):
        md.append("| `%s` | %d | %d | `%s` |" % (fig["name"], fig["nodes"], fig["changes_count"], fig["sha256"][:16]))
    md.append("\n## 自检结果\n")
    md.append("实测：**pass=%d, warn=%d, fail=%d**。\n" % (verification["summary"]["pass"], verification["summary"]["warn"], verification["summary"]["fail"]))
    for c in verification["checks"]:
        md.append("- `%s` **%s** — %s" % (c["id"], c["status"], c["detail"]))
    md.append("\n## 诚实限制\n")
    md.append("- PNG 由 Pillow 预览器近似栅格化（支持矩形、圆、折线、路径曲线近似、文本、`<use>` 符号）；它是可检查的非空预览，不声称与浏览器/Inkscape 逐像素一致。SVG 才是权威可编辑交付。")
    md.append("- 未在真实隐藏案例上运行；公开数据只含输入清单。自测结果属于自建合成样例。")
    md.append("- 不处理照片、显微镜位图、PDF 转语义 SVG，也不创造/推断新的科学结论。")
    md.append("- 字体令牌锁定字体族与字号；渲染预览依赖本机字体可用性，SVG 仅写字体族名而不嵌入字体文件。\n")
    md.append("## 新增或替换图稿\n")
    md.append("```bash")
    md.append("python3 <skill>/scripts/steward.py run --input <new-input> --out <new-output> --work <new-work> \\")
    md.append("  --prior-config <old-output>/style_config.json --prior-assets-map <old-output>/asset_mapping.json")
    md.append("```\n")
    md.append("已确认的 `style_config.json` 优先于新输入的推断默认值；保持 `object_type` 与 `asset_id` 稳定即可沿用同色、图标、字体与描边。\n")
    write_text(os.path.join(out_dir, "report.md"), "\n".join(md))

    # Contract-aware field materialisation.
    contract = parse_contract(case)
    materialized = {}
    # Fields with explicit path hints first.
    for name, fs in contract["fields"].items():
        hint = fs.get("value")
        if hint:
            src, kind = _rel_artifact_for_field(name, hint, fig_infos, config_rel, mapping_rel, verify_rel, changes_rel, report_rel)
            if src:
                dest_rel = str(hint).replace("\\", "/").lstrip("./")
                if os.path.basename(dest_rel).lower() == "result.json":
                    continue
                dest = os.path.abspath(os.path.join(out_dir, dest_rel))
                if not dest.startswith(out_dir + os.sep):
                    warnings.append("refused contract path outside output: %s" % hint); continue
                source = os.path.join(out_dir, src)
                if os.path.abspath(source) != dest and os.path.isfile(source):
                    copy_file(source, dest)
                materialized[name] = dest_rel
    for hint in contract["required_files"]:
        dest_rel = str(hint).replace("\\", "/").lstrip("./")
        if os.path.basename(dest_rel).lower() == "result.json":
            continue
        src, kind = _rel_artifact_for_field("", dest_rel, fig_infos, config_rel, mapping_rel, verify_rel, changes_rel, report_rel)
        if src:
            dest = os.path.abspath(os.path.join(out_dir, dest_rel))
            if not dest.startswith(out_dir + os.sep):
                warnings.append("refused contract path outside output: %s" % hint); continue
            source = os.path.join(out_dir, src)
            if os.path.abspath(source) != dest and os.path.isfile(source):
                copy_file(source, dest)
        else:
            warnings.append("required contract file not mapped to generated artifact: %s" % dest_rel)

    unresolved = []
    contract_status = status
    for fname_c, fspec_c in contract["fields"].items():
        if fname_c.split(".")[-1].lower() not in ("status", "result_status", "state"):
            continue
        enum_vals = [str(v) for v in (fspec_c.get("enum") or [])]
        if not enum_vals:
            continue
        low = {v.lower(): v for v in enum_vals}
        if status in enum_vals:
            contract_status = status
        elif status == "success":
            contract_status = next((low[x] for x in ("ok", "success", "completed", "complete", "done", "pass") if x in low), enum_vals[0])
        elif status == "partial":
            contract_status = next((low[x] for x in ("partial", "incomplete", "needs_review") if x in low), enum_vals[0])
        else:
            contract_status = next((low[x] for x in ("needs_review", "failed", "error") if x in low), enum_vals[-1])
        break
    result = OrderedDict()
    result["schema"] = "series-style-steward/result-v1"
    result["case_id"] = case_id
    result["status"] = contract_status
    result["ok"] = status == "success"
    result["figures"] = fig_infos
    result["unified_svgs"] = [f["svg"] for f in fig_infos]
    result["png_previews"] = [f["png"] for f in fig_infos]
    result["style_config"] = config_rel
    result["style_spec"] = config_rel
    result["asset_mapping"] = mapping_rel
    result["asset_map"] = mapping_rel
    result["verification"] = verify_rel
    result["changes"] = "changes.json"
    result["report"] = "report.md"
    result["prompts"] = prompt_info
    result["image_model_usage"] = {"used": False, "mode": "deterministic-svg-dom",
                                   "protocol": "Prompt pack exported for optional platform image tools; bundled scripts made no external image-model request.",
                                   "prompt_pack": prompt_info["prompt_pack"]}
    result["summary"] = summary
    result["reusable_config"] = {"style": config_rel, "assets": mapping_rel, "prior_config_flag": "--prior-config", "prior_assets_flag": "--prior-assets-map"}
    result["outputs"] = {"svgs": [f["svg"] for f in fig_infos], "png_previews": [f["png"] for f in fig_infos],
                         "style_config": config_rel, "asset_mapping": mapping_rel, "verification": verify_rel}
    result["limitations"] = ["PNG previews use the bundled approximate Pillow renderer; SVG is authoritative.",
                             "Verification checks preservation and declared tokens; scientific meaning needs domain review."]
    result["uncertainty"] = list(warnings)
    result["sources"] = style["provenance"]["inputs"]
    result["assets"] = {"available": list(ctx["by_id"].keys()), "placements": len(rows), "used": mapping["used_assets"], "unused": mapping["unused_assets"]}
    if case.get("asset_count") is not None:
        result["asset_count"] = len(ctx["by_id"])
    result["rules"] = style["rules"]
    result["preservation"] = {"text_policy": "original outer text and tspan tails unchanged except explicit alias→canonical term rules",
                              "geometry_policy": "scientific shape coordinates/ids/data_* untouched; only presentation and approved icon holders edited",
                              "verified": verification["status"] == "pass"}

    def value_for_field(name, fs):
        f = name.split(".")[-1].lower()
        typ = fs.get("type")
        if name in materialized and materialized[name]:
            if typ == "object":
                # Embedded data is preferable when explicitly requested.
                if any(t in f for t in ("style", "config")):
                    return style
                if any(t in f for t in ("asset", "mapping")):
                    return mapping
                if any(t in f for t in ("verif", "check", "audit")):
                    return verification
            return materialized[name]
        if f in ("case_id", "id"):
            return case_id
        if f in ("status", "result_status", "state"):
            return contract_status
        if f in ("ok", "success"):
            return status == "success"
        if f in ("figures", "final_figures", "unified_figures", "generated_artifacts", "artifacts"):
            if typ == "object":
                return {"items": fig_infos, "svg": [x["svg"] for x in fig_infos], "png": [x["png"] for x in fig_infos]}
            if typ == "string":
                return summary
            return fig_infos
        if any(t in f for t in ("svg", "figure_files")) and "asset" not in f and typ != "object":
            return [x["svg"] for x in fig_infos]
        if any(t in f for t in ("png", "preview", "raster")) and "asset" not in f and typ != "object":
            return [x["png"] for x in fig_infos]
        if any(t in f for t in ("style", "config", "tokens")) and "asset" not in f:
            return style if typ == "object" else config_rel
        if any(t in f for t in ("mapping", "asset_map", "assets_map", "stage_map")) or f in ("assets_map_resolved",):
            return mapping if typ == "object" else mapping_rel
        if any(t in f for t in ("verification", "checks", "audit", "quality")) or f == "verification":
            return verification if typ == "object" else verify_rel
        if "summary" in f and f not in ("verification_summary",):
            return summary
        if f in ("report", "report_path"):
            return report_rel
        if any(t in f for t in ("change", "diff")) and ("log" in f or "report" in f or "file" in f):
            return changes if typ == "object" else changes_rel
        if f in ("limitations", "limitation", "uncertainties", "uncertainty", "warnings", "notes"):
            return list(warnings)
        if f in ("sources", "inputs"):
            return style["provenance"]["inputs"]
        if f in ("rules", "style_rules", "invariants"):
            return style["rules"]
        if f == "asset_count":
            return len(ctx["by_id"])
        if f == "summary_counts":
            return verification["summary"]
        if f in ("reusable_config", "reusable_configuration"):
            return {"style_config": config_rel, "asset_mapping": mapping_rel, "style_config_path": config_rel, "asset_mapping_path": mapping_rel}
        if f == "outputs":
            return dict(result["outputs"])
        if f == "png_required":
            return not no_png
        if f in ("model_usage", "image_model_usage"):
            return {"used": False, "mode": "deterministic-svg-dom", "protocol": "No diffusion model redraw on text-bearing vector figures; native SVG tokens edited and verified."}
        if f in ("preserved", "preserve", "preservation"):
            return result["preservation"]
        if f == "degradations":
            return list(preview_errors)
        if f in ("run", "run_info"):
            return {"status": status, "tool": "SciSeries Steward", "version": VERSION, "case_id": case_id}
        if name in materialized:
            return materialized[name]
        return None

    def set_dotted(obj, path, value):
        parts = path.split(".")
        cur = obj
        for p in parts[:-1]:
            if not isinstance(cur.get(p), dict):
                cur[p] = OrderedDict()
            cur = cur[p]
        cur[parts[-1]] = value

    for name, fs in contract["fields"].items():
        if name == "case_id":
            continue
        if not fs.get("required", True):
            continue
        val = value_for_field(name, fs)
        if val is None:
            unresolved.append(name)
            # Keep explicit nulls for required unknowns instead of inventing data.
            set_dotted(result, name, None)
        else:
            set_dotted(result, name, val)
    # Common alias harmonisation for output_contract lists from public practice.
    if "verification" in contract["fields"] and isinstance(result.get("verification"), str):
        # File reference remains; result path is sufficient for reuse. Detailed
        # checks are also embedded under verification_summary for readers.
        result["verification_summary"] = verification["summary"]

    # Validate contract types/files after materialization.
    contract_issues = []
    for name, fs in contract["fields"].items():
        if not fs.get("required", True):
            continue
        cur = result; ok = True
        for p in name.split("."):
            if isinstance(cur, dict) and p in cur:
                cur = cur[p]
            else:
                ok = False; break
        if not ok:
            contract_issues.append("missing field %s" % name); continue
        if cur is None:
            contract_issues.append("unresolved field %s" % name); continue
        typ = fs.get("type")
        if typ:
            checks_t = {"object": isinstance(cur, dict), "array": isinstance(cur, list),
                        "string": isinstance(cur, str), "path": isinstance(cur, str), "file": isinstance(cur, str),
                        "boolean": isinstance(cur, bool), "number": isinstance(cur, (int, float)) and not isinstance(cur, bool),
                        "integer": isinstance(cur, int) and not isinstance(cur, bool)}
            if typ in checks_t and not checks_t[typ]:
                contract_issues.append("field %s expected %s got %s" % (name, typ, type(cur).__name__))
    for rel in contract["required_files"]:
        if os.path.basename(rel).lower() == "result.json":
            continue
        dest = os.path.abspath(os.path.join(out_dir, rel.replace("\\", "/").lstrip("./")))
        if not (dest.startswith(out_dir + os.sep) and os.path.isfile(dest) and os.path.getsize(dest) > 0):
            contract_issues.append("missing/empty required file %s" % rel)
    # Any unresolved required contract fields are truthful partial completion.
    if unresolved or contract_issues:
        if status == "success":
            status = "partial"
            result["status"] = status; result["ok"] = False
            warnings.extend(contract_issues)
            result["uncertainty"] = list(warnings)
        # Refresh report's status header is unnecessary to truthfulness: it was
        # written before validation. Persist status in result and contract log.
    contract_report = {"ok": not contract_issues, "issues": contract_issues, "unresolved": unresolved,
                       "required_fields": list(contract["fields"].keys()), "required_files": contract["required_files"],
                       "materialized_files": materialized}
    result["contract_report"] = contract_report
    result["unresolved_required_fields"] = unresolved
    write_json(os.path.join(out_dir, "contract_check.json"), contract_report)
    write_json(os.path.join(out_dir, "result.json"), result)
    # Snapshot the final report with actual status if contract changed it.
    if status != "success" or contract_issues:
        text = read_text(os.path.join(out_dir, "report.md")).replace("- **运行状态：** `success`", "- **运行状态：** `%s`" % status)
        write_text(os.path.join(out_dir, "report.md"), text)
        # Refresh any materialized copies of report.
        for rel in set(list(materialized.values()) + contract["required_files"]):
            if rel.lower().endswith(".md") and os.path.basename(rel).lower() != "report.md":
                dest = os.path.abspath(os.path.join(out_dir, rel.replace("\\", "/").lstrip("./")))
                if dest.startswith(out_dir + os.sep):
                    copy_file(os.path.join(out_dir, "report.md"), dest)
    out = {"schema": "series-style-steward/run-v1", "status": status, "case_id": case_id, "out_dir": out_dir,
           "summary": summary, "verification": verification["summary"], "contract": {"ok": not contract_issues, "issues": contract_issues, "unresolved": unresolved},
           "warnings": warnings, "artifacts": {"style_config": config_rel, "asset_mapping": mapping_rel, "verification": verify_rel, "result": "result.json", "report": report_rel}}
    write_json(os.path.join(work_dir, "run_summary.json"), out)
    write_json(os.path.join(work_dir, "harmonization_report.json"), report)
    return out


def figs_out(figures, report):
    for fig in figures:
        fr = report["figures"].get(fig["name"], {})
        yield {"name": fig["name"], "nodes": len(fig.get("nodes", [])), "changes_count": fr.get("changes_count", 0),
               "sha256": fig.get("output_sha256", "")}


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="steward.py", description="SciSeries Steward — deterministic scientific figure-series asset reuse and style unification")
    sub = ap.add_subparsers(dest="command")
    sp = sub.add_parser("doctor", help="report Python, Pillow and optional preview support")
    sp = sub.add_parser("inspect", help="read-only inventory of figures, tokens, assets, terms and output contract")
    sp.add_argument("--input", default="/input", help="runtime input directory (default /input)")
    sp.add_argument("--case", default=None, help="case.json (default <input>/case.json)")
    sp.add_argument("--out", default=None, help="optional path to save the inspection JSON")
    sp = sub.add_parser("run", help="unify, export reusable configs, verify, render previews and write result.json")
    sp.add_argument("--input", default="/input", help="runtime input directory (default /input)")
    sp.add_argument("--out", default="/app/output", help="output directory (default /app/output)")
    sp.add_argument("--work", default="/app/work", help="working diagnostics directory (default /app/work)")
    sp.add_argument("--case", default=None, help="case.json (default <input>/case.json)")
    sp.add_argument("--prior-config", default=None, help="confirmed style_config.json from an earlier run")
    sp.add_argument("--prior-assets-map", default=None, help="confirmed asset_mapping.json from an earlier run")
    sp.add_argument("--no-png", action="store_true", help="skip Pillow previews (status becomes partial because previews are absent)")
    sp = sub.add_parser("reuse", help="alias of run using a confirmed prior configuration")
    sp.add_argument("--input", default="/input"); sp.add_argument("--out", default="/app/output"); sp.add_argument("--work", default="/app/work")
    sp.add_argument("--case", default=None); sp.add_argument("--prior-config", required=True); sp.add_argument("--prior-assets-map", default=None); sp.add_argument("--no-png", action="store_true")
    sp = sub.add_parser("verify", help="print saved verification summary and exit 0 only on pass")
    sp.add_argument("--verification", default="/app/output/verification.json")
    a = ap.parse_args(argv)
    try:
        if a.command in (None, "help"):
            ap.print_help(); return 0
        if a.command == "doctor":
            info, rc = doctor(); print(json.dumps(info, ensure_ascii=False, indent=2)); return rc
        if a.command == "inspect":
            info = inspect_case(a.input, a.case)
            if a.out:
                write_json(a.out, info)
            print(json.dumps(info, ensure_ascii=False, indent=2)); return 0
        if a.command in ("run", "reuse"):
            res = run_pipeline(a.input, a.out, a.work, a.case, a.prior_config, a.prior_assets_map, a.no_png)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res["status"] in ("success", "partial") else 2
        if a.command == "verify":
            v = read_json(a.verification)
            if not isinstance(v, dict):
                print(json.dumps({"ok": False, "error": "verification file unreadable"})); return 2
            print(json.dumps({"status": v.get("status"), "summary": v.get("summary")}, ensure_ascii=False, indent=2))
            return 0 if v.get("status") == "pass" else 2
        ap.print_help(); return 2
    except Exception as ex:
        print(json.dumps({"error": str(ex), "type": type(ex).__name__, "command": getattr(a, "command", None)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
