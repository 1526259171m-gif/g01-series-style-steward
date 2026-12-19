#!/usr/bin/env python3
"""Style-token extraction and SVG presentation harmonisation for SciSeries Steward."""
from __future__ import annotations

import csv
import io
import math
import os
import re
from collections import Counter, OrderedDict, defaultdict
from pathlib import Path

from steward_core import (
    Cascader, NON_RENDER, SHAPES, SVG_NS, TEXT_TAGS, XLINK_NS, color_distance,
    contrast_ratio, darken, fmt_num, is_neutral, lighten, local, mix,
    nearest_color, normalize_color, parse_decls, parse_svg_text, rel_lum,
    set_prop, walk,
)

ROLE_CANON = {
    "background": "background", "bg": "background", "canvas": "background",
    "paper": "background", "page": "background", "canvas_bg": "background",
    "background_color": "background", "background_colour": "background",
    "ink": "text", "text": "text", "text_color": "text", "text_colour": "text",
    "foreground": "text", "fg": "text", "font_color": "text", "font_colour": "text",
    "label_color": "text", "label_colour": "text", "body_text": "text",
    "primary_text": "text", "node_text": "on_node", "text_on_node": "on_node",
    "on_primary": "on_node", "on_node": "on_node", "inverse_text": "on_node",
    "title": "title", "title_color": "title", "title_colour": "title",
    "heading_color": "title", "heading_colour": "title",
    "muted": "muted", "muted_text": "muted", "caption": "muted", "caption_color": "muted",
    "caption_colour": "muted", "legend": "muted", "legend_color": "muted",
    "secondary_text": "muted", "secondary_text_color": "muted", "subtext": "muted",
    "note_color": "muted", "footnote_color": "muted",
    "node_fill": "node_fill", "node_background": "node_fill", "primary": "primary",
    "primary_color": "primary", "primary_colour": "primary", "main": "primary",
    "node_stroke": "node_stroke", "node_border": "node_stroke", "border": "node_stroke",
    "border_color": "node_stroke", "border_colour": "node_stroke", "outline": "node_stroke",
    "outline_color": "node_stroke", "stroke_color": "node_stroke", "box_stroke": "node_stroke",
    "connector": "connector", "connector_color": "connector", "connector_colour": "connector",
    "edge": "connector", "edge_color": "connector", "line": "connector", "line_color": "connector",
    "arrow": "connector", "arrow_color": "connector", "link": "connector", "link_color": "connector",
    "accent": "accent", "accent_color": "accent", "accent_colour": "accent",
    "highlight": "accent", "secondary": "secondary", "secondary_color": "secondary",
    "surface": "surface", "panel": "surface", "panel_color": "surface",
}
ROLE_ALIASES = set(ROLE_CANON)
COLOR_KEY_TOKENS = ("color", "colour", "palette", "fill", "stroke", "ink", "background", "foreground")
CATEGORICAL_KEYS = {
    "categorical", "categorical_colors", "category_colors", "categories", "series_colors",
    "object_colors", "object_colours", "type_colors", "type_colours", "object_types",
    "type_palette", "series_palette", "data_colors", "group_colors", "class_colors",
}
RESERVED_LIST_KEYS = {"fonts", "font_families", "stroke_widths", "widths", "radii",
                      "font_sizes", "sizes", "allowed_attributes", "rules"}


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.fullmatch(r"\s*([-+]?\d+(?:\.\d+)?)\s*(?:px|pt|)?\s*", v, re.I)
        if m:
            x = float(m.group(1))
            if v.strip().lower().endswith("pt"):
                x *= 96.0 / 72.0
            return x
    return None


def _hex(v):
    if not isinstance(v, str):
        return None
    c = normalize_color(v)
    return c if c and re.fullmatch(r"#[0-9a-f]{6}", c) else None


def _walk_json(obj, path=()):
    yield path, obj
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_json(v, path + (str(k),))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_json(v, path + (str(i),))


def _collect_color_maps(raw):
    found = OrderedDict()

    def visit(obj, parent_key=""):
        if isinstance(obj, dict):
            if any(t in parent_key.lower() for t in ("color_map", "colour_map", "colour_mapping",
                                                       "color_mapping", "old_to_new")):
                for k, v in obj.items():
                    a, b = _hex(k), _hex(v) if isinstance(v, str) else None
                    if a and b:
                        found[a] = b
            for k, v in obj.items():
                visit(v, str(k))
        elif isinstance(obj, list):
            for v in obj:
                if isinstance(v, dict):
                    a = _hex(v.get("from") or v.get("source") or v.get("old"))
                    b = _hex(v.get("to") or v.get("target") or v.get("new"))
                    if a and b:
                        found[a] = b
                    visit(v, parent_key)

    visit(raw)
    return found


def parse_style(raw, source=None):
    """Normalise common style.json dialects into a stable machine-readable IR.

    Unspecified fields stay absent so the caller can infer them from the supplied
    figures; inferred values are marked separately in the final configuration.
    """
    raw = raw if isinstance(raw, dict) else {}
    roles = OrderedDict()
    type_colors = OrderedDict()
    categorical = []
    palette_dict = OrderedDict()
    levels = OrderedDict()
    family = None
    canvas = OrderedDict()
    widths_raw = OrderedDict()
    radius = None
    box = OrderedDict()
    name = raw.get("name") or raw.get("series_id") or raw.get("id")
    explicit = set()

    def add_role(role, color, label):
        if role not in roles:
            roles[role] = color
            explicit.add("roles." + role + ":" + label)

    def classify_color(keys, value):
        """keys are lowercase path components; returns nothing, records tokens."""
        nonlocal family, category_flag
        if not keys or _hex(value) is None:
            return
        last = keys[-1]
        parent = keys[-2] if len(keys) > 1 else ""
        # Explicit category / object-type maps.
        if parent in CATEGORICAL_KEYS or (parent == "palette" and last not in ROLE_ALIASES
                                          and last not in ("colors", "colours", "categorical", "roles")):
            cid = re.sub(r"\.(svg|png)$", "", str(last.replace("_", " ").replace("-", " ")))
            type_colors[last] = _hex(value)
            explicit.add("objects.types." + last)
            return
        if parent in ("roles", "theme", "palette", "colors", "colours", "semantic", "tokens") or last in ROLE_ALIASES:
            role = ROLE_CANON.get(last) or ROLE_CANON.get(last.replace("-", "_"))
            if role:
                add_role(role, _hex(value), ".".join(keys))
                if parent == "palette":
                    palette_dict[last] = _hex(value)
                return
        # Top-level descriptive keys such as title_color / connector_colour.
        role = ROLE_CANON.get(last)
        if role and (last.endswith(("_color", "_colour", "_fill", "_stroke", "_bg")) or last in ROLE_ALIASES):
            add_role(role, _hex(value), ".".join(keys))

    def walk_obj(obj, keys=()):
        nonlocal family, radius, category_flag
        if isinstance(obj, dict):
            for k0, v in obj.items():
                k = str(k0)
                kl = k.strip().lower().replace("-", "_").replace(" ", "_")
                p = keys + (kl,)
                joined = ".".join(p)
                if isinstance(v, str):
                    col = _hex(v)
                    if col:
                        classify_color(p, v)
                    elif kl in ("family", "font_family", "fontfamily", "font", "primary_font",
                                "typeface", "font_face", "font_stack") and not re.search(r"size|weight|style|color|colour", kl):
                        if family is None and v.strip():
                            family = v.strip()
                            explicit.add("typography.font_family:" + joined)
                    continue
                if isinstance(v, list):
                    cols = [_hex(x) for x in v if isinstance(x, str)]
                    if cols and len(cols) >= max(1, int(len([x for x in v if isinstance(x, str)]) * 0.6)):
                        if kl in CATEGORICAL_KEYS or (kl in ("colors", "colours") and "palette" in keys) or (
                                not keys and kl in ("palette", "colors", "colours", "categorical")):
                            categorical.extend([c for c in cols if c])
                            explicit.add("palette.categorical:" + joined)
                            continue
                        if any(t in joined for t in ("role", "theme", "semantic")):
                            for i, c in enumerate(cols):
                                palette_dict["slot_%d" % (i + 1)] = c
                            continue
                        if "stroke" in kl or "width" in kl or kl in ("fonts", "rules"):
                            continue
                        if len(cols) == len(v):
                            categorical.extend(cols)
                            explicit.add("palette.categorical:" + joined)
                            continue
                    # A list of numbers under typography/stroke is handled below.
                walk_obj(v, p)
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                if isinstance(v, (dict, list)):
                    walk_obj(v, keys)
                elif isinstance(v, str):
                    col = _hex(v)
                    if col and keys and keys[-1] in CATEGORICAL_KEYS:
                        pass  # already consumed above
        # nothing for scalar here

    category_flag = False
    walk_obj(raw)

    # Explicit scalar fields at the root and well-known containers.
    for key in ("font_family", "fontFamily", "font", "family", "typeface"):
        v = raw.get(key)
        if isinstance(v, str) and not _hex(v) and len(v) < 240:
            candidate = v.strip()
            if candidate and not any(t in key.lower() for t in ("size", "weight", "style", "color")):
                family = family or candidate
                explicit.add("typography.font_family:" + key)

    # Special common style containers.
    for container_key in ("typography", "fonts", "font", "type"):
        obj = raw.get(container_key)
        if isinstance(obj, dict):
            for k in ("family", "font_family", "fontFamily", "primary", "stack"):
                if isinstance(obj.get(k), str) and _hex(obj.get(k)) is None:
                    family = family or obj[k].strip()
                    explicit.add("typography.font_family:%s.%s" % (container_key, k))
            size_obj = None
            for k in ("levels", "sizes", "font_sizes", "scale", "hierarchy"):
                if isinstance(obj.get(k), dict):
                    size_obj = obj[k]
                    break
            if size_obj:
                for k, v in size_obj.items():
                    n = _num(v)
                    if n is not None and 3 <= n <= 250:
                        levels[str(k).strip().lower()] = n
                        explicit.add("typography.levels." + str(k))
            for k, v in obj.items():
                if k in ("family", "font_family", "fontFamily"):
                    continue
                n = _num(v)
                kl = str(k).lower()
                if n is not None and 3 <= n <= 250 and any(t in kl for t in ("size", "title", "label", "caption", "panel", "body", "heading", "legend", "footnote", "axis")):
                    levels[kl.replace("_size", "")] = n
                    explicit.add("typography.levels." + kl)
        elif isinstance(obj, list):
            nums = [_num(x) for x in obj]
            if nums and all(n is not None and 3 <= n <= 250 for n in nums):
                for i, n in enumerate(nums):
                    levels["size_%d" % (i + 1)] = n
                explicit.add("typography.levels:" + container_key)

    # Top-level size names: title_size, body_size, ...
    for k, v in raw.items():
        kl = str(k).lower()
        n = _num(v)
        if n is not None and any(t in kl for t in ("font", "title", "caption", "panel_label", "node_label", "label_size", "body_size", "heading_size")):
            if not any(t in kl for t in ("width", "height", "stroke", "weight", "line_height", "font_weight")):
                if 3 <= n <= 250:
                    norm = re.sub(r"(?:font_)?size$", "", kl).strip("_") or "body"
                    levels.setdefault(norm, n)
                    explicit.add("typography.levels." + kl)

    # Canvas.
    cv = raw.get("canvas") or raw.get("artboard") or raw.get("viewport")
    if isinstance(cv, dict):
        for k in ("width", "height", "padding"):
            n = _num(cv.get(k))
            if n is not None:
                canvas[k] = n
                explicit.add("canvas." + k)
        for k in ("background", "bg", "fill"):
            c = _hex(cv.get(k))
            if c:
                add_role("background", c, "canvas." + k)
                break
    for k in ("width", "height"):
        if k not in canvas:
            n = _num(raw.get(k))
            if n is not None and 16 <= n <= 100000:
                canvas[k] = n
                explicit.add("canvas." + k)
    vb = raw.get("viewBox") or raw.get("view_box")
    if isinstance(vb, str):
        vals = [_num(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
        if len(vals) == 4 and vals[2] and vals[3]:
            canvas.setdefault("width", vals[2])
            canvas.setdefault("height", vals[3])

    # Stroke widths, gathered from paths whose names explicitly denote strokes.
    for path, val in _walk_json(raw):
        if not path:
            continue
        keys = [p.lower() for p in path if not p.isdigit()]
        if not keys:
            continue
        last = keys[-1]
        joined = ".".join(keys)
        n = _num(val)
        if n is None or isinstance(val, list):
            continue
        is_stroke = any(t in last for t in ("stroke", "line_width", "linewidth", "border_width", "outline_width", "thickness")) or (
            "stroke" in keys and last in ("width", "thin", "thick", "hairline", "normal", "heavy", "default", "connector", "node", "edge", "arrow", "primary", "secondary"))
        if is_stroke and 0 < n <= 30 and not any(t in last for t in ("opacity", "dash", "linecap", "linejoin")):
            widths_raw[last] = n
    for k in ("stroke_width", "strokeWidth"):
        n = _num(raw.get(k))
        if n is not None and 0 < n <= 30:
            widths_raw[k.lower()] = n
            explicit.add("stroke." + k.lower())
    for k, v in raw.items():
        if str(k).lower() in ("stroke_widths", "widths") and isinstance(v, list):
            for i, x in enumerate(v):
                n = _num(x)
                if n is not None and 0 < n <= 30:
                    widths_raw["width_%d" % (i + 1)] = n

    # Radius and nominal object dimensions.
    for path, val in _walk_json(raw):
        if not path:
            continue
        keys = [p.lower() for p in path if not p.isdigit()]
        last = keys[-1]
        n = _num(val)
        if n is None:
            continue
        if last in ("radius", "corner_radius", "border_radius", "rx") and 0 <= n <= 500:
            radius = n if radius is None else radius
            explicit.add("objects.radius")
        if last in ("box_width", "box_height", "gap_x", "gap_y", "margin") and "object" in keys:
            box[last] = n
            explicit.add("objects." + last)
        if "object" in keys and last in ("width", "height") and n >= 8:
            box["box_" + last] = n
            explicit.add("objects.box_" + last)

    # Aliases for color_map / direct old->new maps.
    color_map = _collect_color_maps(raw)
    # A colour map whose keys are semantic names (not hex values) is a
    # type->colour table, the most common way a case pins object colours.
    for k, v in color_map.items():
        if not re.fullmatch(r"#[0-9a-f]{6}", k or "") and _hex(v):
            key = str(k).strip().lower()
            if key and key not in ROLE_CANON:
                type_colors.setdefault(key, _hex(v))
                explicit.add("objects.types." + key)
    for map_key in ("color_map", "colour_map", "color_mapping", "colour_mapping", "object_color_map"):
        obj = raw.get(map_key)
        if isinstance(obj, dict):
            for k, v in obj.items():
                c = _hex(v) if isinstance(v, str) else None
                if c and not re.fullmatch(r"#[0-9a-f]{6}", str(k).strip().lower()):
                    key = str(k).strip().lower()
                    if key and key not in ROLE_CANON:
                        type_colors.setdefault(key, c)
                        explicit.add("objects.types." + key)

    # Choose explicit categorical colours.
    categorical = list(OrderedDict.fromkeys(categorical))
    if not categorical:
        for k, v in palette_dict.items():
            if k not in ("background", "surface", "text", "ink", "node_stroke", "connector", "muted", "title", "on_node", "accent"):
                categorical.append(v)
    # Unknown named palette entries may be object types.
    for k, v in palette_dict.items():
        if k not in ("background", "surface", "text", "ink", "node_stroke", "connector", "muted", "title", "on_node", "accent", "slot_"):
            if k.startswith("slot_"):
                continue
            if ROLE_CANON.get(k) is None:
                type_colors.setdefault(k, v)
    # Explicit {"categories": {...}} / {"category_colors": {...}} maps.
    for map_key in ("categories", "category_colors", "category_colours", "type_colors", "type_colours",
                    "object_colors", "object_colours", "object_types", "series_types", "type_palette"):
        obj = raw.get(map_key)
        if not isinstance(obj, dict):
            continue
        for k, v in obj.items():
            c = _hex(v) if isinstance(v, str) else None
            if c and str(k).lower() not in ROLE_CANON:
                type_colors.setdefault(str(k).strip().lower(), c)
                explicit.add("objects.types." + str(k))
    if categorical:
        categorical = [c for c in OrderedDict.fromkeys(categorical) if c not in ("#ffffff", "#000000")] or categorical
    else:
        # Primary / secondary / accent are sometimes the only palette supplied.
        for r in ("primary", "secondary", "accent"):
            if r in roles and roles[r] not in categorical:
                categorical.append(roles[r])

    # Purge non-colour names that were accidentally recorded in type maps.
    for k in list(type_colors):
        if k in ROLE_CANON:
            type_colors.pop(k, None)

    # Canonical font sizes. Alias common naming styles.
    levels_out = OrderedDict((k, float(v)) for k, v in sorted(levels.items(), key=lambda kv: (-kv[1], kv[0])))
    # Stroke widths.
    stroke = OrderedDict()
    if widths_raw:
        def pick(*names):
            for name in names:
                if name in widths_raw:
                    return widths_raw[name]
            return None
        node_w = pick("node_width", "border_width", "box_width_stroke", "default", "normal",
                      "regular", "medium", "width", "stroke_width", "main", "primary")
        conn_w = pick("connector_width", "edge_width", "arrow_width", "link_width", "connector",
                      "edge", "line_width", "width", "default", "normal", "medium", "main", "primary")
        thin_w = pick("thin_width", "thin", "hairline", "light", "minor", "secondary")
        all_w = sorted(set(round(v, 4) for v in widths_raw.values()))
        if node_w is None:
            node_w = max(all_w) if all_w else None
        if conn_w is None:
            conn_w = node_w
        if thin_w is None:
            thin_w = min(all_w) if all_w else node_w
        if node_w is not None:
            stroke["node_width"] = round(float(node_w), 4)
        if conn_w is not None:
            stroke["connector_width"] = round(float(conn_w), 4)
        if thin_w is not None:
            stroke["thin_width"] = round(float(thin_w), 4)
        stroke["widths"] = all_w
        for k in widths_raw:
            explicit.add("stroke." + k)

    ir = OrderedDict()
    ir["schema"] = "series-style-steward/v1"
    ir["name"] = name
    ir["source"] = source
    ir["canvas"] = canvas
    ir["roles"] = roles
    ir["explicit_roles"] = {r: c for r, c in roles.items()}
    ir["palette"] = OrderedDict([
        ("categorical", categorical),
        ("named", palette_dict),
    ])
    ir["objects"] = OrderedDict()
    if type_colors:
        ir["objects"]["types"] = type_colors
    if radius is not None:
        ir["objects"]["radius"] = float(radius)
    if box:
        ir["objects"].update({k: float(v) for k, v in box.items()})
    ir["typography"] = OrderedDict()
    if family:
        ir["typography"]["font_family"] = family
    if levels_out:
        ir["typography"]["levels"] = levels_out
    ir["stroke"] = stroke
    ir["color_map"] = color_map
    ir["explicit_fields"] = sorted(explicit)
    ir["inferred_fields"] = []
    ir["rules"] = []
    ir["assets"] = OrderedDict()
    ir["terms"] = OrderedDict()
    return ir


def normalize_font_family(value):
    if isinstance(value, list):
        value = ", ".join(str(x) for x in value if x)
    if not isinstance(value, str):
        return None
    v = value.strip().strip('"').strip("'")
    return v or None


def size_for_role(levels, role, fallback=None):
    """Pick a declared type-scale value for the semantic text role."""
    if not levels:
        return fallback
    items = [(str(k).lower(), float(v)) for k, v in levels.items()]
    def find(tokens, exclude=()):
        for k, v in items:
            if any(t in k for t in tokens) and not any(e in k for e in exclude):
                return v
        return None
    role = (role or "label").lower()
    if role == "title":
        v = find(("figure_title", "figure title", "main_title", "title", "heading", "h1"))
    elif role == "panel":
        v = find(("panel_label", "panel label", "panel", "subtitle", "section_title"))
    elif role == "caption":
        v = find(("caption", "footnote", "foot_note", "note", "small", "legend"))
    elif role == "legend":
        v = find(("legend", "key", "caption", "footnote", "small", "note"))
    elif role == "label":
        v = find(("node_label", "node label", "body", "label", "normal", "text", "default"), exclude=("panel", "title", "caption", "axis"))
    else:
        v = None
    if v is not None:
        return v
    if items:
        ordered = sorted({v for _, v in items})
        if role in ("caption", "legend"):
            return ordered[0]
        if role == "label":
            return ordered[len(ordered) // 2] if len(ordered) > 1 else ordered[0]
        if role in ("title", "panel"):
            return ordered[-1]
    return fallback


def normalize_asset_map(raw, available_files):
    """Normalise common assets_map.json dialects.

    Returns (file_to_id, id_to_file, raw_bindings). available_files maps basename/lower
    variants to absolute paths.
    """
    file_to_id = OrderedDict()
    raw_bindings = []
    if isinstance(raw, dict):
        # Explicit bindings/rows lists.
        rows = None
        for k in ("bindings", "rows", "mappings", "assets"):
            if isinstance(raw.get(k), (list, dict)):
                rows = raw[k]
                break
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                raw_bindings.append(row)
                fn = row.get("file") or row.get("path") or row.get("source") or row.get("filename")
                fn = os.path.basename(str(fn)) if fn else None
                aid = row.get("asset_id") or row.get("id") or row.get("name") or row.get("asset")
                if isinstance(aid, dict):
                    aid = aid.get("id") or aid.get("name")
                if fn and aid:
                    file_to_id[fn] = str(aid)
            if not raw.get("bindings") and not raw.get("rows") and not raw.get("mappings") and not raw.get("assets"):
                rows = None
            elif raw_bindings and not file_to_id:
                # Bindings may only contain stage targets; assets may be a separate map/list.
                rows = None
        if isinstance(rows, dict):
            for k, v in rows.items():
                if isinstance(v, str):
                    if k.lower().endswith(".svg"):
                        cand = os.path.basename(str(v))
                        if cand in available_files:
                            file_to_id[k] = re.sub(r"\.svg$", "", cand)
                        else:
                            file_to_id[k] = v
                    elif str(v).lower().endswith(".svg"):
                        file_to_id[os.path.basename(str(v))] = k
                    else:
                        file_to_id[k if k.lower().endswith(".svg") else k + ".svg"] = v
                elif isinstance(v, dict):
                    raw_bindings.append(OrderedDict([("key", k), *v.items()]))
            rows = None
        # Simple mappings at top level.
        for k, v in raw.items():
            if k in ("bindings", "rows", "mappings", "assets", "version", "notes", "how_to_reuse"):
                continue
            if isinstance(v, str):
                if k.lower().endswith(".svg") and not v.lower().endswith(".svg"):
                    file_to_id[os.path.basename(k)] = v
                elif v.lower().endswith(".svg") and not k.lower().endswith(".svg"):
                    file_to_id[os.path.basename(v)] = k
                elif k.lower().endswith(".svg") and v.lower().endswith(".svg"):
                    file_to_id[os.path.basename(k)] = re.sub(r"\.svg$", "", os.path.basename(v))
            elif isinstance(v, dict):
                fn = v.get("file") or v.get("source") or v.get("path")
                if fn and str(fn).lower().endswith(".svg"):
                    raw_bindings.append(OrderedDict([("key", k), *v.items()]))
                    file_to_id[os.path.basename(str(fn))] = v.get("id") or k
    elif isinstance(raw, list):
        for row in raw:
            if isinstance(row, dict):
                raw_bindings.append(row)
                fn = row.get("file") or row.get("path") or row.get("source")
                aid = row.get("asset_id") or row.get("id") or row.get("name") or row.get("asset")
                if fn and aid:
                    file_to_id[os.path.basename(str(fn))] = str(aid)

    # If caller supplied no map but files exist, each filename stem is its own id.
    if not file_to_id and available_files and raw is None:
        for fn in available_files:
            if str(fn).lower().endswith(".svg"):
                file_to_id[os.path.basename(fn)] = re.sub(r"\.svg$", "", os.path.basename(fn), flags=re.I)

    # Resolve actual basenames, tolerate name vs filename in values.
    resolved = OrderedDict()
    for fn, aid in file_to_id.items():
        base = os.path.basename(fn)
        actual = None
        for cand in available_files:
            bc = os.path.basename(cand)
            if bc.lower() in (base.lower(), str(aid).lower(), str(aid).lower() + ".svg"):
                actual = bc
                break
        if actual:
            resolved[actual] = re.sub(r"\.svg$", "", str(aid), flags=re.I) if str(aid).lower().endswith(".svg") else str(aid)
        else:
            resolved[base] = str(aid)
    # Drop duplicates whose id equals another file's stem only when both names exist;
    # keep the exact declared key.
    id_to_file = OrderedDict()
    for fn, aid in resolved.items():
        id_to_file.setdefault(aid, fn)
    return resolved, id_to_file, raw_bindings


ALIAS_COLUMNS = {"source", "src", "from", "old", "old_term", "deprecated", "alias", "aliases",
                 "variant", "variants", "wrong", "nonstandard", "non_standard", "legacy",
                 "before", "find", "search", "incorrect", "unwanted", "replace"}
TARGET_COLUMNS = {"target", "to", "new", "new_term", "canonical", "canonical_term", "preferred",
                  "preferred_term", "standard", "standardized", "standardised", "unified",
                  "replacement", "correct", "after", "normalized", "normalised", "use", "final"}
GLOSSARY_EN = {"english", "en", "term_en", "term_english", "english_term", "label_en"}
GLOSSARY_ZH = {"chinese", "zh", "cn", "term_zh", "term_chinese", "chinese_term", "中文", "英文", "中文术语", "英文术语"}


def parse_terms_csv(text):
    """Parse terminology tables without silently treating bilingual reference as a rename rule.

    Only an explicit alias/variant/deprecated -> canonical mapping yields replacement rules.
    Bilingual en/zh/object_type tables are retained as a glossary, never translated.
    """
    text = (text or "").lstrip("\ufeff")
    if not text.strip():
        return {"rules": [], "glossary": [], "mode": "empty", "columns": []}
    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t|")
        delim = dialect.delimiter
    except Exception:
        delim = "\t" if "\t" in text.splitlines()[0] else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        return {"rules": [], "glossary": [], "mode": "empty", "columns": []}
    headers = [re.sub(r"\s+", "_", c.strip().lower()) for c in rows[0]]
    norm = [h.lstrip("\ufeff") for h in headers]
    src = next((i for i, h in enumerate(norm) if h in ALIAS_COLUMNS), None)
    tgt = next((i for i, h in enumerate(norm) if h in TARGET_COLUMNS), None)
    is_glossary = any(h in GLOSSARY_EN or h in GLOSSARY_ZH for h in norm)
    columns = norm
    if src is None or tgt is None:
        # Headerless two-column pairs are accepted only when the first row does
        # not look like a bilingual reference header.
        looks_header = is_glossary or any(h in ("term", "object_type", "object", "type", "category", "id", "notes") for h in norm)
        if not looks_header and len(rows[0]) >= 2:
            pairs = rows
        else:
            pairs = []
    else:
        pairs = rows[1:]
    rules = []
    refs = set()
    for row in pairs:
        if src is None or tgt is None or len(row) <= max(src, tgt):
            continue
        a, b = row[src].strip(), row[tgt].strip()
        if not a or not b or a == b:
            continue
        # Multi-alias cells are allowed only in alias/variant columns.
        key = norm[src] if src < len(norm) else ""
        sources = [s.strip() for s in re.split(r"[|;]", a) if s.strip()] if key in ("alias", "aliases", "variant", "variants") else [a]
        for s in sources:
            rules.append({"source": s, "target": b})
            refs.add(b)
    # Longest-first, do not recursively rewrite canonical targets.
    rules = [r for r in rules if r["target"] not in {x["source"] for x in rules if x is not r and len(x["source"]) < len(r["source"]) and x["target"] == r["target"]}]
    rules.sort(key=lambda r: (-len(r["source"]), r["source"]))
    glossary = []
    if rows and (len(rows) > 1 or is_glossary):
        for i, row in enumerate(rows[1:] if is_glossary or len(rows) > 1 and pairs is not rows else rows):
            if not any(c.strip() for c in row):
                continue
            glossary.append({norm[j] if j < len(norm) else str(j): c.strip() for j, c in enumerate(row)})
    return {"rules": rules, "glossary": glossary, "mode": "explicit_alias_mapping" if rules else "reference_glossary",
            "columns": columns}


class TermRewriter:
    def __init__(self, rules):
        self.rules = sorted([r for r in rules if r.get("source") and r.get("target") is not None],
                            key=lambda r: -len(r["source"]))
        self.stats = Counter()

    def _pattern(self, source):
        p = re.escape(source)
        if source and source[0].isalnum():
            p = r"(?<![A-Za-z0-9])" + p
        if source and source[-1].isalnum():
            p = p + r"(?![A-Za-z0-9])"
        return re.compile(p)

    def rewrite(self, text):
        if not self.rules or not text:
            return text
        originals = [r["target"] for r in self.rules]
        # Protect canonical targets already present in the text.
        placeholders = {}
        protected = text
        for i, t in enumerate(sorted(set(originals), key=len, reverse=True)):
            if t and t in protected:
                key = "\ue000%d\ue001" % i
                placeholders[key] = t
                protected = protected.replace(t, key)
        for rule in self.rules:
            rx = self._pattern(rule["source"])
            def repl(m):
                self.stats[(rule["source"], rule["target"])] += 1
                return rule["target"]
            protected = rx.sub(repl, protected)
        for key, t in placeholders.items():
            protected = protected.replace(key, t)
        return protected

    def apply_tree(self, root):
        changes = []
        if not self.rules:
            return changes
        for el in walk(root):
            if local(el.tag) not in ("text", "tspan", "textPath", "title", "desc"):
                continue
            # Apply to direct text only; tails belonging to child elements are
            # handled by their parent when it is a text container.
            if local(el.tag) == "tspan" and el.text is None:
                continue
            if local(el.tag) in ("title", "desc") and any(local(p.tag) in ("symbol", "marker", "clipPath", "mask") for p in []):
                continue
            old = el.text or ""
            new = self.rewrite(old)
            if new != old:
                el.text = new
                changes.append({"old": old, "new": new})
            # Tail text after a tspan is owned by this parent element.
            if local(el.tag) == "text":
                for child in list(el):
                    if child.tail:
                        old_tail = child.tail
                        new_tail = self.rewrite(old_tail)
                        if new_tail != old_tail:
                            child.tail = new_tail
                            changes.append({"old": old_tail, "new": new_tail})
        return changes
