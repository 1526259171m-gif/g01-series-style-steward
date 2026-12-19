#!/usr/bin/env python3
"""Semantic, presentation-only SVG unification and vector-asset reuse."""
from __future__ import annotations

import copy
import math
import re
import xml.etree.ElementTree as ET
from collections import Counter, OrderedDict, defaultdict

from steward_core import (
    Cascader, SHAPES, SVG_NS, XLINK_NS, color_distance, contrast_ratio, darken,
    deepcopy_el, fmt_num, is_neutral, lighten, local, mix, nearest_color,
    normalize_color, rel_lum, set_prop, walk,
)
from steward_style import TermRewriter, size_for_role


def _tokens(el):
    return ((el.get("id") or "") + " " + (el.get("class") or "")).lower()


def _node_group(el):
    if local(el.tag) != "g":
        return False
    if el.get("data-node-id") is not None or el.get("data-object-type") is not None:
        return True
    classes = set((el.get("class") or "").split())
    if "node" in classes or "stage" in classes or "step" in classes:
        return True
    # Some exporters mark only the id. Avoid matching a plural "nodes"
    # container that wraps all real node groups.
    ident = (el.get("id") or "").lower()
    return bool(re.search(r"(^|[-_ ])node[-_ ]?[0-9a-z]+$", ident)) and not re.search(r"(^|[-_ ])nodes($|[-_ ])", ident)


def _ancestor(el, parent_map, tag=None):
    cur = parent_map.get(el)
    while cur is not None:
        if tag is None or local(cur.tag) == tag:
            return cur
        cur = parent_map.get(cur)
    return None


def _inside_any(el, parent_map, tags):
    cur = el
    while cur is not None:
        if local(cur.tag) in tags:
            return True
        cur = parent_map.get(cur)
    return False


def _href(el):
    return el.get("href") or el.get("{%s}href" % XLINK_NS) or ""


def _set_href(el, value):
    if "href" in el.attrib or el.get("{%s}href" % XLINK_NS) is None:
        el.set("href", value)
    else:
        el.set("{%s}href" % XLINK_NS, value)


def _id_map(root):
    return {el.get("id"): el for el in walk(root) if el.get("id")}


def _icon_candidate(group, casc):
    """Find the existing pictogram holder inside a node, if any."""
    for ch in list(group):
        tag = local(ch.tag)
        if tag == "use":
            href = _href(ch).lower()
            if any(t in href for t in ("icon", "glyph", "pictogram")):
                return ch
        if tag == "g":
            toks = _tokens(ch)
            if re.search(r"(icon|glyph|pictogram|symbol|artwork|picto)", toks):
                return ch
            # Exporters sometimes omit icon ids entirely. A text-free direct
            # shape group after the box is the conventional pictogram wrapper.
            if not any(local(d.tag) in ("text", "tspan", "textPath") for d in walk(ch)):
                if any(local(d.tag) in SHAPES or local(d.tag) == "use" for d in walk(ch)):
                    if not any(local(d.tag) in ("text",) for d in walk(ch)):
                        # Do not mistake a nested second node for an icon.
                        if not _node_group(ch):
                            return ch
    return None


def _main_element(group, casc, icon):
    if local(group.tag) in SHAPES:
        return group
    icon_nodes = set(walk(icon)) if icon is not None else set()
    parent_map = casc.parent
    # Prefer immediate visual children, retaining document order.
    candidates = []
    for el in walk(group):
        if el is group or el in icon_nodes:
            continue
        if any(a in icon_nodes for a in _ancestors(el, parent_map)):
            continue
        tag = local(el.tag)
        if tag in SHAPES or tag == "use":
            candidates.append(el)
    for el in candidates:
        tag = local(el.tag)
        if tag == "use":
            href = _href(el).lower()
            if any(t in href for t in ("icon", "glyph", "pictogram")):
                continue
            # The first non-icon use is conventionally the node's box/background.
            return el
        fill = casc.color(el, "fill", "#000000")
        stroke = casc.color(el, "stroke", "none")
        if tag in ("path", "polygon") and (fill in ("none", None)) and stroke not in ("none", None, "#000000"):
            # Open icon paths are generally reached before only in ungrouped icons.
            continue
        if fill not in (None, "none"):
            return el
    return candidates[0] if candidates else None


def _ancestors(el, parent_map):
    out = []
    cur = parent_map.get(el)
    while cur is not None:
        out.append(cur)
        cur = parent_map.get(cur)
    return out


def _semantic_type(group, old_fill, asset_id=None):
    t = group.get("data-object-type") or group.get("data-node-type") or group.get("data-type")
    if t:
        return str(t).strip().lower().replace(" ", "_")
    for cls in (group.get("class") or "").split():
        if cls.startswith("node-") and cls not in ("node-container",):
            return cls[5:].lower().replace(" ", "_")
        if cls.startswith("type-"):
            return cls[5:].lower().replace(" ", "_")
    if asset_id:
        return str(asset_id).strip().lower().replace(" ", "_")
    if old_fill:
        return "color_" + old_fill.lstrip("#")
    return "node"


def _text_role(el, is_node=False):
    toks = _tokens(el)
    if is_node:
        return "label"
    if re.search(r"(figure[-_ ]?title|main[-_ ]?title|heading|headline|\btitle\b|\bheading\b)", toks):
        return "title"
    if re.search(r"(panel[-_ ]?label|panel|\b[a-d]\b)", toks) and not re.search(r"caption|legend", toks):
        return "panel"
    if re.search(r"(caption|footnote|note|annotation)", toks):
        return "caption"
    if re.search(r"(legend|key-text)", toks):
        return "legend"
    if re.search(r"(label|body|axis|tick)", toks):
        return "label"
    return None


def _is_bg_shape(el, casc, canvas):
    if local(el.tag) != "rect":
        return False
    toks = _tokens(el)
    if re.search(r"(canvas[-_ ]?bg|background|\bbg\b|backdrop)", toks):
        return True
    try:
        w = float(el.get("width", 0))
        h = float(el.get("height", 0))
    except Exception:
        return False
    return canvas[0] > 0 and canvas[1] > 0 and w >= 0.9 * canvas[0] and h >= 0.9 * canvas[1]


def _recolor_subtree(root, foreground, casc):
    """Recolour an inline icon while keeping its geometry and fill=none."""
    touched = 0
    for el in walk(root):
        tag = local(el.tag)
        if tag not in SHAPES and tag != "use":
            continue
        fill = casc.color(el, "fill", "#000000")
        stroke = casc.color(el, "stroke", "none")
        if fill not in (None, "none"):
            set_prop(el, "fill", foreground)
            touched += 1
        if stroke not in (None, "none"):
            set_prop(el, "stroke", foreground)
            touched += 1
    return touched


def _choose_on(fill, ink, explicit=None):
    if explicit and contrast_ratio(fill, explicit) >= 3.0:
        return explicit
    white = "#ffffff"
    # Prefer one consistent light pictogram/text ink on chromatic medium/dark
    # fills. Only light fills switch to the dark ink role to remain legible.
    if contrast_ratio(fill, white) >= 3.0:
        return white
    if contrast_ratio(fill, ink) >= 3.0:
        return ink
    return "#ffffff" if contrast_ratio(fill, white) >= contrast_ratio(fill, ink) else ink


def _safe_ident(text):
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", str(text)).strip("-") or "asset"


def _prefix_asset_tree(src_root, prefix, foreground):
    """Copy an asset SVG into a collision-free, recoloured symbol body."""
    asset_casc = Cascader(src_root)
    root_copy = deepcopy_el(src_root)
    id_list = []
    for el in walk(root_copy):
        old = el.get("id")
        if old:
            id_list.append(old)
    rename = {old: prefix + "-" + _safe_ident(old) for old in id_list}
    for el in walk(root_copy):
        for attr in ("id", "class"):
            val = el.get(attr)
            if val is None:
                continue
            if attr == "id":
                el.set("id", rename.get(val, val if val.startswith(prefix) else prefix + "-" + _safe_ident(val)))
            else:
                el.set("class", " ".join(prefix + "-" + c for c in val.split()))
        for attr, val in list(el.attrib.items()):
            if isinstance(val, str) and "url(#" in val:
                def repl(m):
                    rid = m.group(1)
                    return "url(#%s)" % rename.get(rid, rid if rid.startswith(prefix) else prefix + "-" + _safe_ident(rid))
                el.set(attr, re.sub(r"url\(#([^)]+)\)", repl, val))
            if attr.endswith("}href") or attr == "href":
                if val.startswith("#"):
                    rid = val[1:]
                    _set_href(el, "#" + rename.get(rid, rid if rid.startswith(prefix) else prefix + "-" + _safe_ident(rid)))
        # Use original computed values before adding overrides to descendants.
        orig_map = {}
        # root_copy ids were renamed; map by traversal order to src_root.
    src_nodes = list(walk(src_root))
    dst_nodes = list(walk(root_copy))
    for src, dst in zip(src_nodes, dst_nodes):
        tag = local(dst.tag)
        if tag == "style":
            dst.text = ""
            continue
        if tag not in SHAPES and tag != "use":
            continue
        old_fill = asset_casc.color(src, "fill", "#000000")
        old_stroke = asset_casc.color(src, "stroke", "none")
        if tag == "line":
            if old_stroke not in (None, "none"):
                set_prop(dst, "stroke", foreground)
            continue
        if old_fill not in (None, "none"):
            set_prop(dst, "fill", foreground)
        if old_stroke not in (None, "none"):
            set_prop(dst, "stroke", foreground)
    view_box = root_copy.get("viewBox") or src_root.get("viewBox") or "0 0 24 24"
    return view_box, list(root_copy)


def _parse_viewbox(root):
    vb = root.get("viewBox") or root.get("viewbox")
    if vb:
        nums = []
        for x in re.split(r"[\s,]+", vb.strip()):
            try:
                nums.append(float(x))
            except Exception:
                pass
        if len(nums) == 4:
            return nums
    def dim(name, default=760.0):
        m = re.search(r"[-+]?\d+(?:\.\d+)?", root.get(name) or "")
        return float(m.group(0)) if m else default
    return [0.0, 0.0, dim("width"), dim("height")]


def infer_and_complete(figures, style, prior=False, contract_preserve=None):
    """Gather original semantics and fill missing design tokens from supplied materials."""
    inferred = list(style.get("inferred_fields") or [])
    # Phase 1: describe original documents without changing them.
    all_nodes = []
    all_outer_texts = []
    bg_votes = Counter()
    family_votes = Counter()
    role_fills = defaultdict(Counter)
    role_sizes = defaultdict(Counter)
    role_families = defaultdict(Counter)
    node_strokes = Counter()
    node_widths = Counter()
    connector_colors = Counter()
    connector_widths = Counter()
    radius_votes = Counter()
    type_old = defaultdict(Counter)
    type_order = []
    for fig in figures:
        root = fig["root"]
        casc = Cascader(root)
        fig["casc"] = casc
        canvas = _parse_viewbox(root)[2:]
        fig["original_canvas"] = _parse_viewbox(root)
        node_map = {}
        nodes = []
        for el in walk(root):
            if not _node_group(el):
                continue
            # Do not treat nested node-like wrappers as additional objects.
            anc = _ancestor(el, casc.parent)
            if any(_node_group(a) for a in _ancestors(el, casc.parent)):
                continue
            icon = _icon_candidate(el, casc)
            main = _main_element(el, casc, icon)
            old_fill = None
            old_stroke = None
            old_width = None
            if main is not None:
                if local(main.tag) == "use":
                    old_fill = normalize_color(main.get("fill")) or casc.color(main, "fill", "#000000")
                    old_stroke = normalize_color(main.get("stroke")) or casc.color(main, "stroke", "none")
                else:
                    old_fill = casc.color(main, "fill", "#000000")
                    old_stroke = casc.color(main, "stroke", "none")
                old_width = casc.number(main, "stroke-width", 1.0)
                if local(main.tag) == "rect":
                    try:
                        rx = float(main.get("rx", main.get("ry", 0)) or 0)
                        if rx:
                            radius_votes[round(rx, 2)] += 1
                    except Exception:
                        pass
            old_fill = normalize_color(old_fill) if old_fill not in (None, "none") else old_fill
            old_stroke = normalize_color(old_stroke) if old_stroke not in (None, "none") else old_stroke
            asset_id = el.get("data-asset-id") or el.get("data-asset") or None
            typ = _semantic_type(el, old_fill, asset_id)
            rec = {"fig": fig, "group": el, "icon": icon, "main": main,
                   "old_fill": old_fill, "old_stroke": old_stroke, "old_width": old_width,
                   "type": typ, "asset_id": asset_id,
                   "node_id": el.get("data-node-id") or el.get("id") or "node-%d" % (len(nodes) + 1),
                   "foreground": None, "asset_placed": False}
            nodes.append(rec)
            if old_fill not in (None, "none"):
                type_old[typ][old_fill] += 1
                if typ not in type_order:
                    type_order.append(typ)
            if old_stroke not in (None, "none"):
                node_strokes[old_stroke] += 1
                node_widths[round(old_width, 3)] += 1
            for d in walk(el):
                node_map[d] = rec
        fig["nodes"] = nodes
        all_nodes.extend(nodes)

        # Background and generic shapes.
        for el in walk(root):
            tag = local(el.tag)
            if tag == "rect" and _is_bg_shape(el, casc, canvas):
                c = casc.color(el, "fill", "#ffffff")
                if c not in (None, "none"):
                    bg_votes[c] += 1
            if tag in ("text",) and el not in node_map and _ancestor(el, casc.parent, "text") is None:
                role = _text_role(el)
                old_f = casc.color(el, "fill", "#000000")
                old_sz = casc.number(el, "font-size", 16.0)
                fam = casc.computed(el, "font-family", "sans-serif")
                rec = {"fig": fig, "el": el, "role": role, "old_fill": old_f, "old_size": old_sz,
                       "old_family": fam}
                all_outer_texts.append(rec)
                if fam:
                    role_families[role or "other"][fam] += 1
                    family_votes[fam] += 1
                if old_f not in (None, "none"):
                    role_fills[role or "other"][old_f] += 1
                role_sizes[role or "other"][round(old_sz, 2)] += 1
            # Connector-like elements outside nodes and defs.
            if tag in ("line", "polyline") and el not in node_map and not _inside_any(el, casc.parent, {"defs", "mask", "clipPath", "pattern", "marker"}):
                stroke = casc.color(el, "stroke", "none")
                if stroke not in (None, "none"):
                    connector_colors[stroke] += 1
                    connector_widths[round(casc.number(el, "stroke-width", 1.0), 3)] += 1
            elif tag == "path" and el not in node_map and not _inside_any(el, casc.parent, {"defs", "mask", "clipPath", "pattern", "marker"}):
                if re.search(r"(connector|arrow|edge|link|flow)", _tokens(el)):
                    stroke = casc.color(el, "stroke", "none")
                    if stroke not in (None, "none"):
                        connector_colors[stroke] += 1
                        connector_widths[round(casc.number(el, "stroke-width", 1.0), 3)] += 1

    # Phase 2: fill in unspecified tokens.
    roles = style.setdefault("roles", OrderedDict())
    explicit_roles = set(style.get("explicit_roles") or {})
    if "background" not in roles:
        roles["background"] = bg_votes.most_common(1)[0][0] if bg_votes else "#ffffff"
        inferred.append("roles.background")
    bg = roles["background"]
    ink_votes = Counter()
    for r in ("title", "panel", "label", "other"):
        ink_votes.update(role_fills.get(r, {}))
    if "text" not in roles:
        roles["text"] = ink_votes.most_common(1)[0][0] if ink_votes else (role_fills.get("label", Counter()).most_common(1)[0][0] if role_fills.get("label") else "#1c1c1c")
        inferred.append("roles.text")
    if "title" not in roles:
        roles["title"] = roles["text"]
        if "text" not in explicit_roles:
            inferred.append("roles.title=text")
    if "muted" not in roles:
        if role_fills.get("caption"):
            roles["muted"] = role_fills["caption"].most_common(1)[0][0]
            inferred.append("roles.muted")
        elif role_fills.get("legend"):
            roles["muted"] = role_fills["legend"].most_common(1)[0][0]
            inferred.append("roles.muted")
        else:
            roles["muted"] = mix(roles["text"], bg, 0.32)
            inferred.append("roles.muted=derived")
    if "node_stroke" not in roles:
        if node_strokes:
            roles["node_stroke"] = node_strokes.most_common(1)[0][0]
            inferred.append("roles.node_stroke")
    if "connector" not in roles:
        if connector_colors:
            roles["connector"] = connector_colors.most_common(1)[0][0]
        elif roles.get("node_stroke"):
            roles["connector"] = roles["node_stroke"]
        else:
            roles["connector"] = roles["text"]
        inferred.append("roles.connector")

    palette = style.setdefault("palette", OrderedDict())
    categorical = list(palette.get("categorical") or [])
    if not categorical:
        # No explicit categorical palette: use a declared node fill or the
        # majority colours seen in the first supplied figure, never invention.
        if roles.get("node_fill") and not type_old:
            categorical = [roles["node_fill"]]
        elif type_old:
            for typ in type_order:
                categorical.append(type_old[typ].most_common(1)[0][0])
        elif roles.get("primary"):
            categorical = [roles["primary"]]
        elif roles.get("node_fill"):
            categorical = [roles["node_fill"]]
        inferred.append("palette.categorical")
    categorical = list(OrderedDict.fromkeys(normalize_color(c) for c in categorical if normalize_color(c)))
    palette["categorical"] = categorical
    palette["background"] = bg
    palette["ink"] = roles["text"]
    palette["muted"] = roles["muted"]
    if roles.get("node_stroke"):
        palette["node_stroke"] = roles["node_stroke"]
    palette["connector"] = roles["connector"]

    # Typography.
    typo = style.setdefault("typography", OrderedDict())
    if not typo.get("font_family"):
        typo["font_family"] = family_votes.most_common(1)[0][0] if family_votes else "sans-serif"
        inferred.append("typography.font_family")
    levels = OrderedDict(typo.get("levels") or {})
    if not levels:
        inferred_levels = OrderedDict()
        for role in ("figure_title", "panel_label", "node_label", "caption", "label", "legend"):
            mapped = {"figure_title": "title", "panel_label": "panel", "node_label": "label",
                      "caption": "caption", "label": "other", "legend": "legend"}[role]
            source = role_fills and role_sizes.get(mapped)
            if mapped == "label" and not source:
                # Gather direct child text of nodes separately below.
                sizes = Counter()
                for rec in all_nodes:
                    for t in walk(rec["group"]):
                        if local(t.tag) == "text" and _ancestor(t, rec["fig"]["casc"].parent, "text") is None:
                            sizes[round(rec["fig"]["casc"].number(t, "font-size", 16.0), 2)] += 1
                source = sizes
            if source:
                inferred_levels[role] = float(source.most_common(1)[0][0])
        # Node labels often dominate the type scale; use them when CSS classes
        # did not name the role on direct node text.
        for role, mapped in (("figure_title", "title"), ("panel_label", "panel"), ("caption", "caption")):
            if role not in inferred_levels and role_sizes.get(mapped):
                inferred_levels[role] = float(role_sizes[mapped].most_common(1)[0][0])
        levels = OrderedDict(sorted(inferred_levels.items(), key=lambda kv: -float(kv[1])))
        inferred.append("typography.levels")
    typo["levels"] = levels
    typo["font_family"] = str(typo["font_family"]).strip()

    # Strokes.
    stroke = style.setdefault("stroke", OrderedDict())
    if not stroke.get("node_width"):
        stroke["node_width"] = float(node_widths.most_common(1)[0][0]) if node_widths else 1.0
        inferred.append("stroke.node_width")
    if not stroke.get("connector_width"):
        stroke["connector_width"] = float(connector_widths.most_common(1)[0][0]) if connector_widths else float(stroke["node_width"])
        inferred.append("stroke.connector_width")
    if not stroke.get("thin_width"):
        candidate = [v for v in (connector_widths,)] if connector_widths else []
        all_known = [v for v in (float(stroke["node_width"]), float(stroke["connector_width"]))]
        stroke["thin_width"] = min(all_known)
        inferred.append("stroke.thin_width")
    stroke["widths"] = sorted(set(round(float(v), 4) for v in [stroke.get("node_width"), stroke.get("connector_width"), stroke.get("thin_width")] + list(stroke.get("widths") or []) if v is not None))
    if "radius" not in style.setdefault("objects", OrderedDict()) and radius_votes:
        style["objects"]["radius"] = float(radius_votes.most_common(1)[0][0])
        inferred.append("objects.radius")

    # Canvas.
    cv = style.setdefault("canvas", OrderedDict())
    first_vb = figures[0]["original_canvas"] if figures else [0, 0, 760, 420]
    if not cv.get("width"):
        cv["width"] = float(first_vb[2])
        inferred.append("canvas.width")
    if not cv.get("height"):
        cv["height"] = float(first_vb[3])
        inferred.append("canvas.height")
    if not cv.get("background"):
        cv["background"] = bg
        inferred.append("canvas.background")

    # Assign semantic type -> colour. Explicit maps and prior configurations win.
    objects = style.setdefault("objects", OrderedDict())
    types_cfg = OrderedDict()
    explicit_types = objects.get("types") or {}
    normkey = lambda s: re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")
    explicit_norm = {normkey(k): normalize_color(v) for k, v in explicit_types.items() if normalize_color(v)}
    all_types = list(type_order)
    for t in type_order:
        if t.startswith("color_") and categorical:
            old = "#" + t.split("_", 1)[1]
            target = nearest_color(old, categorical)
        elif normkey(t) in explicit_norm:
            target = explicit_norm[normkey(t)]
        elif any(normalize_color(c) for c in type_old[t]):
            # Honour an explicit old->new color map when supplied.
            cm = style.get("color_map") or {}
            mapped = [cm.get(c) for c, _ in type_old[t].most_common() if cm.get(c)]
            if mapped:
                target = mapped[0]
            else:
                target = None
        else:
            target = None
        if target is None:
            if categorical:
                idx = all_types.index(t) if t in all_types else 0
                if idx < len(categorical):
                    target = categorical[idx]
                else:
                    base = categorical[idx % len(categorical)]
                    # Deterministic accessible tint/shade for extra categories.
                    cycle = idx // len(categorical)
                    target = mix(base, "#ffffff", 0.16 * cycle) if cycle % 2 else mix(base, "#000000", 0.13 * cycle)
            elif roles.get("node_fill"):
                target = roles["node_fill"]
            elif type_old.get(t):
                target = type_old[t].most_common(1)[0][0]
            else:
                target = roles["text"]
        types_cfg[t] = target
    objects["types"] = types_cfg
    # Populate named palette with final semantic mapping for reuse.
    palette["types"] = types_cfg
    style["roles"] = roles
    style["inferred_fields"] = sorted(set(inferred) - set(style.get("explicit_fields") or []))
    style["locked"] = bool(prior)
    style["canvas"] = cv
    style["palette"] = palette
    style["typography"] = typo
    style["stroke"] = stroke
    style["objects"] = objects
    style["rules"] = build_rules(style)
    style["input_observations"] = {
        "type_order": type_order,
        "type_colors_observed": {t: dict(c) for t, c in type_old.items()},
        "frames": [fig["name"] for fig in figures],
        "node_count": len(all_nodes),
    }
    return style, all_nodes, all_outer_texts


def build_rules(style):
    """Human- and machine-readable invariants exported with every run."""
    r = style.get("roles", {})
    t = style.get("typography", {})
    s = style.get("stroke", {})
    rules = []
    for typ, color in (style.get("objects", {}).get("types") or {}).items():
        rules.append({"selector": "g.node[data-object-type=%s] > primary shape" % typ,
                      "set": {"fill": color}, "scope": "all figures and future additions"})
    rules.extend([
        {"selector": "canvas background", "set": {"fill": r.get("background", style.get("palette", {}).get("background"))}},
        {"selector": "node stroke", "set": {"stroke": r.get("node_stroke"), "stroke-width": s.get("node_width")}},
        {"selector": "connector", "set": {"stroke": r.get("connector"), "stroke-width": s.get("connector_width")}},
        {"selector": "text", "set": {"font-family": t.get("font_family")}},
        {"selector": "figure title", "set": {"fill": r.get("title", r.get("text"))}},
        {"selector": "caption / legend", "set": {"fill": r.get("muted")}},
        {"selector": "rounded node rect", "set": {"rx": style.get("objects", {}).get("radius")}},
    ])
    return rules


def _set_icon_candidate(rec, foreground, fig, asset_ctx, style, report):
    """Place the approved SVG asset in the node's existing icon holder."""
    group = rec["group"]
    candidate = rec["icon"]
    fill = rec["target_fill"]
    asset_id = rec["resolved_asset_id"]
    aid_entry = asset_ctx["by_id"][asset_id]
    sym_id = "stwd-asset-%s-%s" % (_safe_ident(asset_id), foreground.lstrip("#"))
    root = fig["root"]
    ids = {el.get("id") for el in walk(root)}
    if sym_id not in ids:
        view_box, children = _prefix_asset_tree(aid_entry["root"], sym_id, foreground)
        symbol = ET.Element("{%s}symbol" % SVG_NS, {"id": sym_id, "viewBox": aid_entry.get("viewBox") or view_box,
                                                   "data-asset-id": asset_id, "data-source": aid_entry["basename"]})
        for ch in children:
            symbol.append(ch)
        defs = next((ch for ch in list(root) if local(ch.tag) == "defs"), None)
        if defs is None:
            defs = ET.Element("{%s}defs" % SVG_NS)
            root.insert(0, defs)
        defs.append(symbol)
    use = ET.Element("{%s}use" % SVG_NS, {"href": "#" + sym_id, "x": "-12", "y": "-12", "width": "24", "height": "24",
                                            "data-asset-ref": asset_id})
    if candidate is not None:
        parent = fig["casc"].parent.get(candidate)
        if local(candidate.tag) == "g" and candidate in list(group):
            wrapper = candidate
            for ch in list(wrapper):
                wrapper.remove(ch)
            wrapper.text = None
            wrapper.set("data-asset-instance", asset_id)
            wrapper.append(use)
        else:
            # Replace a <use> (matplotlib style) or nested icon holder with a
            # translated group whose origin is the original icon centre.
            x = candidate.get("x", "0") or "0"
            y = candidate.get("y", "0") or "0"
            wrapper = ET.Element("{%s}g" % SVG_NS, {"id": "stwd-icon-%s" % _safe_ident(rec["node_id"]),
                                                    "class": "icon asset-icon", "data-asset-instance": asset_id})
            old_tf = candidate.get("transform")
            tf = "translate(%s %s)" % (x, y)
            wrapper.set("transform", (old_tf + " " + tf).strip() if old_tf else tf)
            wrapper.append(use)
            if parent is not None:
                idx = list(parent).index(candidate)
                parent.remove(candidate)
                parent.insert(idx, wrapper)
            else:
                group.append(wrapper)
            candidate = wrapper
    else:
        # No pre-existing icon holder: add a compact centred glyph above the
        # first text. Geometry of the box and all original children is untouched.
        wrapper = ET.Element("{%s}g" % SVG_NS, {"id": "stwd-icon-%s" % _safe_ident(rec["node_id"]),
                                                "class": "icon asset-icon", "data-asset-instance": asset_id})
        main = rec["main"]
        tx, ty = 66.0, 34.0
        if main is not None and local(main.tag) == "rect":
            try:
                tx = float(main.get("x", 0)) + float(main.get("width", 132)) / 2.0
                ty = float(main.get("y", 0)) + float(main.get("height", 84)) * 0.38
            except Exception:
                pass
        wrapper.set("transform", "translate(%s %s)" % (fmt_num(tx), fmt_num(ty)))
        wrapper.append(use)
        group.append(wrapper)
        candidate = wrapper
    rec["asset_placed"] = True
    report.append({"figure": fig["name"], "node_id": rec["node_id"], "object_type": rec["type"],
                   "asset_id": asset_id, "symbol_id": sym_id, "foreground": foreground,
                   "source": aid_entry["basename"], "source_sha256": aid_entry["sha256"],
                   "node_fill": fill})


def harmonize(figures, style, asset_ctx=None, term_rules=None, prior=False):
    """Apply the resolved rules in place. Returns a detailed change report."""
    style, nodes, outer_texts = infer_and_complete(figures, style, prior=prior)
    roles = style["roles"]
    bg = roles["background"]
    ink = roles["text"]
    muted = roles["muted"]
    conn = roles["connector"]
    family = style["typography"]["font_family"]
    levels = style["typography"]["levels"]
    stroke = style["stroke"]
    type_colors = style["objects"]["types"]
    rewriter = TermRewriter(term_rules or [])
    report = {"schema": "series-style-steward/report-v1", "figures": {}, "nodes": [], "texts": [],
              "assets": [], "terms": [], "warnings": []}
    asset_ctx = asset_ctx or {"by_id": {}}

    # Index original old colour -> target colour from node fills.
    old_to_target = defaultdict(Counter)
    old_to_type = defaultdict(Counter)
    for rec in nodes:
        if rec["old_fill"] not in (None, "none"):
            old_to_target[rec["old_fill"]][type_colors[rec["type"]]] += 1
            old_to_type[rec["old_fill"]][rec["type"]] += 1
    for a, b in (style.get("color_map") or {}).items():
        old_to_target[a][b] += 100
    old_to_target = {k: v.most_common(1)[0][0] for k, v in old_to_target.items()}
    palette_targets = list(OrderedDict.fromkeys(list(type_colors.values()) + list(style["palette"].get("categorical") or []) + [c for c in (roles.get("accent"), roles.get("secondary"), roles.get("primary"), roles.get("node_fill")) if c]))

    for fig in figures:
        root = fig["root"]
        casc = fig["casc"]
        changes = []
        fig["changes"] = changes
        fr = {"name": fig["name"], "nodes": len(fig["nodes"]), "changes": changes,
              "canvas_before": fig["original_canvas"]}
        report["figures"][fig["name"]] = fr

        def log_change(kind, target, prop, old, new, reason):
            changes.append({"kind": kind, "target": target, "property": prop, "old": old, "new": new, "reason": reason})

        # Terms: only explicit alias -> canonical tables are actionable.
        if rewriter.rules:
            edits = rewriter.apply_tree(root)
            if edits:
                report["terms"].append({"figure": fig["name"], "edits": edits})

        # Inline CSS without !important is already overridden by our inline
        # longhands; strip !important so the emitted inline rules are reliable.
        for st in walk(root):
            if local(st.tag) == "style" and st.text and "!important" in st.text:
                st.text = re.sub(r"\s*!important\s*", "", st.text, flags=re.I)

        # Canvas size and background.
        cv = style["canvas"]
        target_w, target_h = float(cv.get("width") or 0), float(cv.get("height") or 0)
        if target_w > 0 and target_h > 0:
            old_w, old_h = root.get("width"), root.get("height")
            vb = root.get("viewBox")
            if old_w != fmt_num(target_w):
                log_change("canvas", "root", "width", old_w, fmt_num(target_w), "reference canvas")
                root.set("width", fmt_num(target_w))
            if old_h != fmt_num(target_h):
                log_change("canvas", "root", "height", old_h, fmt_num(target_h), "reference canvas")
                root.set("height", fmt_num(target_h))
            if vb:
                nums = _parse_viewbox(root)
                if abs(nums[2] - target_w) > 0.02 * max(1.0, target_w) or abs(nums[3] - target_h) > 0.02 * max(1.0, target_h):
                    # Keep geometry stable; only normalise viewport dimensions.
                    log_change("canvas", "root", "viewBox", vb, vb, "kept to preserve geometry; viewport scaled to target")
        fr["canvas_after"] = _parse_viewbox(root)

        # Background rectangles first.
        for el in walk(root):
            if local(el.tag) == "rect" and _is_bg_shape(el, casc, fig["original_canvas"][2:]):
                old = casc.color(el, "fill", "#ffffff")
                if old != bg:
                    set_prop(el, "fill", bg)
                    log_change("shape", el.get("id") or "canvas-bg", "fill", old, bg, "canvas background token")

        # Node presentations (only this figure's semantic records).
        for rec in [r for r in nodes if r["fig"] is fig]:
            group = rec["group"]
            target_fill = type_colors[rec["type"]]
            rec["target_fill"] = target_fill
            main = rec["main"]
            label = rec["node_id"]
            if main is not None and rec["old_fill"] not in (None, "none"):
                if normalize_color(rec["old_fill"]) != target_fill:
                    set_prop(main, "fill", target_fill)
                    log_change("node", label, "fill", rec["old_fill"], target_fill,
                               "object_type=%s -> locked token" % rec["type"])
            if main is not None and rec["old_stroke"] not in (None, "none") and roles.get("node_stroke"):
                if normalize_color(rec["old_stroke"]) != roles["node_stroke"]:
                    set_prop(main, "stroke", roles["node_stroke"])
                    log_change("node", label, "stroke", rec["old_stroke"], roles["node_stroke"], "node outline token")
                nw = fmt_num(stroke["node_width"])
                if rec["old_width"] is not None and abs(float(rec["old_width"]) - float(stroke["node_width"])) > 1e-6:
                    set_prop(main, "stroke-width", nw)
                    log_change("node", label, "stroke-width", fmt_num(rec["old_width"]), nw, "node stroke token")
                elif main.get("stroke-width") is None:
                    set_prop(main, "stroke-width", nw)
            if main is not None and local(main.tag) == "rect" and style.get("objects", {}).get("radius") is not None:
                rv = fmt_num(style["objects"]["radius"])
                old_rx = main.get("rx")
                old_rx_num = None
                if old_rx is not None:
                    mrx = re.findall(r"[-+]?\d*\.?\d+", old_rx)
                    old_rx_num = float(mrx[0]) if mrx else None
                if old_rx_num is None or abs(old_rx_num - float(rv)) > 1e-6:
                    if old_rx is not None:
                        log_change("node", label, "rx", old_rx, rv, "corner radius token")
                        main.set("rx", rv)
                        main.set("ry", rv)
            fg = _choose_on(target_fill, ink, roles.get("on_node") if "on_node" in set(style.get("explicit_roles") or {}) else None)
            rec["foreground"] = fg

            # Resolve asset before touching the old icon.
            asset_entry = None
            raw_aid = rec.get("asset_id")
            if raw_aid and asset_ctx.get("by_id"):
                for k, entry in asset_ctx["by_id"].items():
                    if _safe_ident(k).lower() == _safe_ident(raw_aid).lower():
                        rec["resolved_asset_id"] = k
                        asset_entry = entry
                        break

            # Typography inside this node.
            for el in walk(group):
                if local(el.tag) not in ("text", "tspan", "textPath"):
                    continue
                # Skip text inside nested node groups (none expected, defensive).
                parent_text = _ancestor(el, casc.parent, "text")
                ts = round(casc.number(el, "font-size", 16.0), 2)
                old_role = "label" if parent_text is None else None
                if parent_text is None:
                    role = "label"
                    target_sz = size_for_role(levels, role, ts)
                    set_prop(el, "font-family", family)
                    if abs(target_sz - ts) > 1e-6 or el.get("font-size") is None:
                        set_prop(el, "font-size", fmt_num(target_sz) + "px")
                        log_change("text", label, "font-size", fmt_num(ts), fmt_num(target_sz), "node label type scale")
                    set_prop(el, "fill", fg)
                    if normalize_color(casc.color(el, "fill", "#000000")) != fg:
                        log_change("text", label, "fill", casc.color(el, "fill", "#000000"), fg, "accessible on-node foreground")
                    rec["_text_target"] = (target_sz, fg)
                else:
                    target_parent = rec.get("_text_target") or (size_for_role(levels, "label", ts), fg)
                    set_prop(el, "font-family", family)
                    if casc.own(el, "font-size") is not None:
                        parent_old = casc.number(parent_text, "font-size", 16.0)
                        if ts < parent_old * 0.93:
                            target_sz = size_for_role(levels, "caption", ts)
                            set_prop(el, "font-size", fmt_num(target_sz) + "px")
                            if abs(target_sz - ts) > 1e-6:
                                log_change("text", label + "/tspan", "font-size", fmt_num(ts), fmt_num(target_sz), "secondary on-node tier")
                        elif ts > parent_old * 1.07:
                            target_sz = size_for_role(levels, "title", ts)
                            set_prop(el, "font-size", fmt_num(target_sz) + "px")
                            if abs(target_sz - ts) > 1e-6:
                                log_change("text", label + "/tspan", "font-size", fmt_num(ts), fmt_num(target_sz), "emphasised on-node tier")
                    # Color on a tspan is set only when it had its own paint.
                    own_fill = casc.own(el, "fill")
                    if own_fill is not None and normalize_color(casc.color(el, "fill", "#000000")) != fg:
                        set_prop(el, "fill", fg)
                if el.get("font-family") != family or family not in (el.get("style") or ""):
                    # set_prop above already added the inline declaration; logging
                    # is based on original computed family.
                    old_fam = casc.computed(el, "font-family", family)
                    if old_fam != family and parent_text is None:
                        log_change("text", label, "font-family", old_fam, family, "series font family")
            rec.pop("_text_target", None)

            if asset_entry is not None:
                _set_icon_candidate(rec, fg, fig, asset_ctx, style, report["assets"])
            elif rec["icon"] is not None:
                cnt = _recolor_subtree(rec["icon"], fg, casc)
                # matplotlib-style icon groups can live in <defs> and be used
                # by reference; recolour the referenced original as well.
                if local(rec["icon"].tag) == "use":
                    rid = _href(rec["icon"]).lstrip("#")
                    target = _id_map(root).get(rid)
                    if target is not None:
                        cnt += _recolor_subtree(target, fg, casc)
                if cnt:
                    log_change("icon", label, "ink", "original icon ink", fg, "on-node pictogram foreground")
            report["nodes"].append({"figure": fig["name"], "node_id": label,
                                    "label": group.get("data-label") or next(("".join(t.itertext()).strip() for t in walk(group) if local(t.tag) == "text"), label),
                                    "type": rec["type"],
                                    "original_fill": rec["old_fill"], "final_fill": target_fill,
                                    "asset_id": rec.get("resolved_asset_id") if rec.get("asset_placed") else None})

        # Other text: hierarchy, font and contrast.
        node_set = {id(n["group"]) for n in nodes}
        for rec in outer_texts:
            if rec["fig"] is not fig:
                continue
            el = rec["el"]
            role = rec["role"]
            old_sz = rec["old_size"]
            if role is None:
                if levels:
                    # Use the nearest declared size to retain intended hierarchy.
                    nearest = min(levels.values(), key=lambda v: abs(float(v) - old_sz))
                    target_sz = float(nearest)
                else:
                    target_sz = old_sz
                target_col = ink
            else:
                target_sz = size_for_role(levels, role, old_sz)
                target_col = roles.get("title", ink) if role in ("title", "panel") else (muted if role in ("caption", "legend") else ink)
            target_family = family
            old_fam = casc.computed(el, "font-family", family)
            set_prop(el, "font-family", target_family)
            set_prop(el, "font-size", fmt_num(target_sz) + "px")
            set_prop(el, "fill", target_col)
            tlabel = el.get("id") or ("%s@%d" % (local(el.tag), list(walk(root)).index(el)))
            if abs(old_sz - target_sz) > 1e-6:
                log_change("text", tlabel, "font-size", fmt_num(old_sz), fmt_num(target_sz), "%s type scale" % (role or "nearest"))
            if normalize_color(rec["old_fill"]) != target_col:
                log_change("text", tlabel, "fill", rec["old_fill"], target_col, "%s text token" % (role or "body"))
            if old_fam != target_family:
                log_change("text", tlabel, "font-family", old_fam, target_family, "series font family")
            for child in list(el.iter()):
                if local(child.tag) != "tspan":
                    continue
                set_prop(child, "font-family", target_family)
                if casc.own(child, "font-size") is not None:
                    cs = round(casc.number(child, "font-size", old_sz), 2)
                    if cs < old_sz * 0.93:
                        mapped = size_for_role(levels, "caption", cs)
                    elif cs > old_sz * 1.07:
                        mapped = size_for_role(levels, "title", cs)
                    else:
                        mapped = target_sz
                    set_prop(child, "font-size", fmt_num(mapped) + "px")
                if casc.own(child, "fill") is not None:
                    own_old = casc.color(child, "fill", target_col)
                    if normalize_color(own_old) != normalize_color(rec["old_fill"]):
                        set_prop(child, "fill", muted if role not in ("caption",) else target_col)
            report["texts"].append({"figure": fig["name"], "role": role or "nearest", "text": "".join(el.itertext()).strip(),
                                    "original_size": old_sz, "final_size": target_sz, "fill": target_col})

        # Non-node rendered shapes: backgrounds already done; connectors and
        # legend swatches / simple fallback nodes are harmonised by semantics.
        for el in walk(root):
            tag = local(el.tag)
            if tag not in SHAPES:
                continue
            # Symbols/instances created during this pass are already painted
            # with their approved foreground; they are absent from the original
            # parent map and must not be treated as scientific leaves.
            if el not in casc.parent:
                continue
            if any(id(a) in node_set for a in [el]) or any(_node_group(a) for a in _ancestors(el, casc.parent)):
                continue
            if _inside_any(el, casc.parent, {"defs", "clipPath", "mask", "pattern", "marker"}):
                continue
            if tag == "rect" and _is_bg_shape(el, casc, fig["original_canvas"][2:]):
                continue
            toks = _tokens(el)
            old_fill = casc.color(el, "fill", "#000000")
            old_stroke = casc.color(el, "stroke", "none")
            is_closed = tag in ("rect", "circle", "ellipse", "polygon")
            is_conn = tag in ("line", "polyline") or bool(re.search(r"(connector|arrow|edge|link|flow)", toks)) or (
                tag == "path" and old_fill in (None, "none") and not _inside_any(el, casc.parent, {"defs"}))
            label = el.get("id") or ("%s@%d" % (tag, list(walk(root)).index(el)))
            if is_conn:
                if old_stroke not in (None, "none"):
                    if normalize_color(old_stroke) != conn:
                        set_prop(el, "stroke", conn)
                        log_change("connector", label, "stroke", old_stroke, conn, "connector token")
                    ow = casc.number(el, "stroke-width", 1.0)
                    if abs(ow - float(stroke["connector_width"])) > 1e-6:
                        set_prop(el, "stroke-width", fmt_num(stroke["connector_width"]))
                        log_change("connector", label, "stroke-width", fmt_num(ow), fmt_num(stroke["connector_width"]), "connector stroke token")
                continue
            # Legend swatch matching by adjacent label or old colour.
            is_legend_swatch = bool(re.search(r"(legend|key).*(swatch|marker)|swatch", toks))
            mapped = None
            if is_legend_swatch and old_fill not in (None, "none"):
                parent = casc.parent.get(el)
                if parent is not None:
                    sibs = list(parent)
                    try:
                        idx = sibs.index(el)
                    except ValueError:
                        idx = -1
                    if idx >= 0:
                        for nxt in sibs[idx + 1:idx + 4]:
                            if local(nxt.tag) == "text":
                                label_txt = "".join(nxt.itertext()).strip().lower()
                                for typ, col in type_colors.items():
                                    if typ.lower() == label_txt or typ.lower().replace("_", " ") == label_txt:
                                        mapped = col
                                break
                if mapped is None:
                    mapped = old_to_target.get(normalize_color(old_fill))
                if mapped is None and palette_targets:
                    mapped = nearest_color(old_fill, palette_targets)
            elif old_fill not in (None, "none"):
                if normalize_color(old_fill) in old_to_target:
                    mapped = old_to_target[normalize_color(old_fill)]
                elif normalize_color(old_fill) == bg or rel_lum(old_fill) > 0.94:
                    mapped = bg
                elif rel_lum(old_fill) < 0.08:
                    mapped = ink
                elif palette_targets and not is_neutral(old_fill, 8):
                    mapped = nearest_color(old_fill, palette_targets)
            if mapped is not None and normalize_color(old_fill) != normalize_color(mapped):
                set_prop(el, "fill", mapped)
                log_change("shape", label, "fill", old_fill, mapped,
                           "legend swatch mapping" if is_legend_swatch else "anchored palette convergence")
            # Neutral decorative strokes follow the outline/connector role.
            if old_stroke not in (None, "none") and is_legend_swatch and roles.get("node_stroke"):
                set_prop(el, "stroke", roles["node_stroke"])
                set_prop(el, "stroke-width", fmt_num(stroke["thin_width"]))

        fr["changes_count"] = len(changes)
        fr["svg_sha256"] = None
    report["summary"] = {
        "figures": len(figures), "nodes": len(nodes), "changes": sum(len(f.get("changes") or []) for f in figures),
        "asset_placements": len(report["assets"]), "term_edits": sum(len(x.get("edits") or []) for x in report["terms"]),
    }
    return style, report
