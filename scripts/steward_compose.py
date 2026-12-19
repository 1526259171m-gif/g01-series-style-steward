#!/usr/bin/env python3
"""Deterministic composition of NEW figures from a case-provided object spec.

Used when /input/case.json asks the agent to add or replace a figure by content
spec instead of supplying an existing SVG. The composed SVG carries the same
semantic annotations (data-node-id / data-object-type / data-asset-id) and text
classes as a supplied figure, so the normal harmonisation pipeline applies the
confirmed palette, typography and asset rules to it.
"""
from __future__ import annotations

import html
import xml.etree.ElementTree as ET

from steward_core import SVG_NS


def _num(v, default):
    try:
        return float(v)
    except Exception:
        return float(default)


def _first(*vals):
    for v in vals:
        if v not in (None, ""):
            return v
    return None


def _obj_id(obj, i):
    return str(_first(obj.get("node_id"), obj.get("id"), obj.get("figure_id"),
                      obj.get("name"), "n%d" % (i + 1)))


def _obj_type(obj, i):
    return str(_first(obj.get("object_type"), obj.get("type"), obj.get("category"),
                      obj.get("class"), "node%d" % (i + 1))).lower().replace(" ", "_")


def _obj_asset(obj):
    v = _first(obj.get("asset_id"), obj.get("asset"), obj.get("icon"))
    if isinstance(v, dict):
        v = v.get("id") or v.get("name")
    return str(v) if v else None


def compose_svg(entry, spec, style):
    """entry: discovered figure entry; spec: dict; style: parsed IR."""
    spec = spec if isinstance(spec, dict) else {}
    cv = style.get("canvas") or {}
    w = _num(_first(spec.get("width"), cv.get("width")), 760)
    h = _num(_first(spec.get("height"), cv.get("height")), 420)
    objects = spec.get("objects") or spec.get("nodes") or spec.get("panels") or []
    if isinstance(objects, dict):
        objects = [dict(obj, id=k) for k, obj in objects.items() if isinstance(obj, dict)]
    objs = []
    for i, o in enumerate(objects):
        if isinstance(o, str):
            o = {"label": o}
        if not isinstance(o, dict):
            continue
        objs.append({"node_id": _obj_id(o, i), "type": _obj_type(o, i),
                     "label": str(_first(o.get("label"), o.get("name"), o.get("text"), o.get("title"), "")),
                     "sublabel": str(o.get("sublabel") or o.get("note") or ""),
                     "asset": _obj_asset(o), "x": _num(o.get("x"), None) if o.get("x") is not None else None,
                     "y": _num(o.get("y"), None) if o.get("y") is not None else None,
                     "w": _num(o.get("width"), 132), "h": _num(o.get("height"), 84),
                     "rx": _num(o.get("radius") or o.get("rx"), (style.get("objects") or {}).get("radius", 12))})
    fig_id = str(entry.get("id") or spec.get("figure_id") or spec.get("id") or "figure")
    title = str(_first(spec.get("title"), spec.get("figure_title"), entry.get("title"), ""))
    panel = str(_first(spec.get("panel"), spec.get("panel_label"), entry.get("panel"), ""))
    caption = str(_first(spec.get("caption"), spec.get("figure_caption"), entry.get("caption"), ""))
    background = str(_first(spec.get("background"), (style.get("palette") or {}).get("background"), "#ffffff"))

    svg = ET.Element("{%s}svg" % SVG_NS, {
        "width": ("%g" % w), "height": ("%g" % h),
        "viewBox": "0 0 %g %g" % (w, h), "data-composed": "1",
    })
    ET.SubElement(svg, "{%s}rect" % SVG_NS, {
        "id": fig_id + "-bg", "class": "canvas-bg", "x": "0", "y": "0",
        "width": ("%g" % w), "height": ("%g" % h), "fill": background,
    })
    head = ET.SubElement(svg, "{%s}g" % SVG_NS, {"id": fig_id + "-head", "class": "head"})
    if panel:
        ET.SubElement(head, "{%s}text" % SVG_NS, {
            "class": "panel-label", "x": "34", "y": "34", "font-weight": "bold",
        }).text = panel
    if title:
        ET.SubElement(head, "{%s}text" % SVG_NS, {
            "class": "figure-title", "x": ("%g" % (w / 2.0)), "y": "34",
            "text-anchor": "middle", "font-weight": "bold",
        }).text = title

    # Box geometry: spec coordinates win; otherwise auto-flow rightward.
    margin = _num((style.get("objects") or {}).get("margin"), 34)
    gap_x = _num((style.get("objects") or {}).get("gap_x"), 44)
    gap_y = _num((style.get("objects") or {}).get("gap_y"), 70)
    box_w = _num((style.get("objects") or {}).get("box_width"), 132)
    box_h = _num((style.get("objects") or {}).get("box_height"), 84)
    first_y = _num(_first(spec.get("top"), (style.get("objects") or {}).get("top")), 52)
    per_row = int(max(1, _num(spec.get("per_row"), 9999)))
    row_width = (box_w + gap_x) * min(per_row, max(1, len(objs))) - gap_x
    nodes = ET.SubElement(svg, "{%s}g" % SVG_NS, {"id": fig_id + "-nodes", "class": "nodes"})
    positions = []
    for i, o in enumerate(objs):
        if o["x"] is not None and o["y"] is not None:
            x, y = o["x"], o["y"]
        else:
            col = i % per_row; row = i // per_row
            x = margin + (max(0, w - 2 * margin) - row_width) / 2.0 + col * (box_w + gap_x)
            y = first_y + row * (box_h + gap_y)
        positions.append((x, y))
        g = ET.SubElement(nodes, "{%s}g" % SVG_NS, {
            "id": ("node-" + str(o["node_id"])), "class": "node node-" + o["type"],
            "data-node-id": str(o["node_id"]), "data-object-type": o["type"],
            "data-label": o["label"],
        })
        if o["asset"]:
            g.set("data-asset-id", o["asset"])
        ET.SubElement(g, "{%s}rect" % SVG_NS, {
            "class": "node-box", "x": ("%g" % x), "y": ("%g" % y),
            "width": ("%g" % o["w"]), "height": ("%g" % o["h"]),
            "rx": ("%g" % o["rx"]), "fill": background, "stroke": "#000000", "stroke-width": "1",
        })
        if o["label"]:
            text = ET.SubElement(g, "{%s}text" % SVG_NS, {
                "class": "node-label", "x": ("%g" % (x + o["w"] / 2.0)),
                "y": ("%g" % (y + o["h"] / 2.0 + 4)), "text-anchor": "middle",
            })
            text.text = o["label"]
            if o["sublabel"]:
                ET.SubElement(text, "{%s}tspan" % SVG_NS, {
                    "x": ("%g" % (x + o["w"] / 2.0)),
                    "y": ("%g" % (y + o["h"] / 2.0 + 18)),
                    "font-size": "8", "fill": "#374151",
                }).text = o["sublabel"]
    # Connectors listed in the spec keep node-to-node topology.
    for c in spec.get("connectors") or spec.get("edges") or []:
        if not isinstance(c, dict):
            continue
        src = str(c.get("from") or c.get("source") or "")
        dst = str(c.get("to") or c.get("target") or "")
        p1 = p2 = None
        for (x, y), o in zip(positions, objs):
            if str(o["node_id"]) == src or str(o["node_id"]) == dst:
                if src and str(o["node_id"]) == src:
                    p1 = (x + o["w"], y + o["h"] / 2.0)
                if dst and str(o["node_id"]) == dst:
                    p2 = (x, y + o["h"] / 2.0)
        if p1 and p2:
            ET.SubElement(svg, "{%s}line" % SVG_NS, {
                "class": "connector", "x1": ("%g" % p1[0]), "y1": ("%g" % p1[1]),
                "x2": ("%g" % p2[0]), "y2": ("%g" % p2[1]),
                "stroke": "#64748b", "stroke-width": "2",
            })
    if caption:
        foot = ET.SubElement(svg, "{%s}g" % SVG_NS, {"id": fig_id + "-foot", "class": "foot"})
        ET.SubElement(foot, "{%s}text" % SVG_NS, {
            "class": "figure-caption", "x": ("%g" % (w / 2.0)), "y": ("%g" % (h - 12)),
            "text-anchor": "middle",
        }).text = caption
    return svg
