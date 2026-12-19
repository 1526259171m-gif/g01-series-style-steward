#!/usr/bin/env python3
"""Series Style Steward — dependency-free SVG, CSS, colour and file helpers.

The module deliberately edits presentation only. Geometry, text payloads, ids,
links and data-* annotations are read, not regenerated.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from collections import OrderedDict
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"

SHAPES = {"rect", "circle", "ellipse", "line", "polyline", "polygon", "path"}
TEXT_TAGS = {"text", "tspan", "textPath", "title", "desc"}
NON_RENDER = {"defs", "style", "metadata", "title", "desc", "clipPath", "mask",
              "pattern", "linearGradient", "radialGradient", "filter", "script",
              "marker", "symbol"}

NAMED_COLORS = {
    "aliceblue": "#f0f8ff", "antiquewhite": "#faebd7", "aqua": "#00ffff",
    "aquamarine": "#7fffd4", "azure": "#f0ffff", "beige": "#f5f5dc",
    "bisque": "#ffe4c4", "black": "#000000", "blanchedalmond": "#ffebcd",
    "blue": "#0000ff", "blueviolet": "#8a2be2", "brown": "#a52a2a",
    "burlywood": "#deb887", "cadetblue": "#5f9ea0", "chartreuse": "#7fff00",
    "chocolate": "#d2691e", "coral": "#ff7f50", "cornflowerblue": "#6495ed",
    "cornsilk": "#fff8dc", "crimson": "#dc143c", "cyan": "#00ffff",
    "darkblue": "#00008b", "darkcyan": "#008b8b", "darkgoldenrod": "#b8860b",
    "darkgray": "#a9a9a9", "darkgreen": "#006400", "darkgrey": "#a9a9a9",
    "darkkhaki": "#bdb76b", "darkmagenta": "#8b008b", "darkolivegreen": "#556b2f",
    "darkorange": "#ff8c00", "darkorchid": "#9932cc", "darkred": "#8b0000",
    "darksalmon": "#e9967a", "darkseagreen": "#8fbc8f", "darkslateblue": "#483d8b",
    "darkslategray": "#2f4f4f", "darkslategrey": "#2f4f4f", "darkturquoise": "#00ced1",
    "darkviolet": "#9400d3", "deeppink": "#ff1493", "deepskyblue": "#00bfff",
    "dimgray": "#696969", "dimgrey": "#696969", "dodgerblue": "#1e90ff",
    "firebrick": "#b22222", "floralwhite": "#fffaf0", "forestgreen": "#228b22",
    "fuchsia": "#ff00ff", "gainsboro": "#dcdcdc", "ghostwhite": "#f8f8ff",
    "gold": "#ffd700", "goldenrod": "#daa520", "gray": "#808080",
    "green": "#008000", "greenyellow": "#adff2f", "grey": "#808080",
    "honeydew": "#f0fff0", "hotpink": "#ff69b4", "indianred": "#cd5c5c",
    "indigo": "#4b0082", "ivory": "#fffff0", "khaki": "#f0e68c",
    "lavender": "#e6e6fa", "lavenderblush": "#fff0f5", "lawngreen": "#7cfc00",
    "lemonchiffon": "#fffacd", "lightblue": "#add8e6", "lightcoral": "#f08080",
    "lightcyan": "#e0ffff", "lightgoldenrodyellow": "#fafad2", "lightgray": "#d3d3d3",
    "lightgreen": "#90ee90", "lightgrey": "#d3d3d3", "lightpink": "#ffb6c1",
    "lightsalmon": "#ffa07a", "lightseagreen": "#20b2aa", "lightskyblue": "#87cefa",
    "lightslategray": "#778899", "lightslategrey": "#778899", "lightsteelblue": "#b0c4de",
    "lightyellow": "#ffffe0", "lime": "#00ff00", "limegreen": "#32cd32",
    "linen": "#faf0e6", "magenta": "#ff00ff", "maroon": "#800000",
    "mediumaquamarine": "#66cdaa", "mediumblue": "#0000cd", "mediumorchid": "#ba55d3",
    "mediumpurple": "#9370db", "mediumseagreen": "#3cb371", "mediumslateblue": "#7b68ee",
    "mediumspringgreen": "#00fa9a", "mediumturquoise": "#48d1cc", "mediumvioletred": "#c71585",
    "midnightblue": "#191970", "mintcream": "#f5fffa", "mistyrose": "#ffe4e1",
    "moccasin": "#ffe4b5", "navajowhite": "#ffdead", "navy": "#000080",
    "oldlace": "#fdf5e6", "olive": "#808000", "olivedrab": "#6b8e23",
    "orange": "#ffa500", "orangered": "#ff4500", "orchid": "#da70d6",
    "palegoldenrod": "#eee8aa", "palegreen": "#98fb98", "paleturquoise": "#afeeee",
    "palevioletred": "#db7093", "papayawhip": "#ffefd5", "peachpuff": "#ffdab9",
    "peru": "#cd853f", "pink": "#ffc0cb", "plum": "#dda0dd",
    "powderblue": "#b0e0e6", "purple": "#800080", "rebeccapurple": "#663399",
    "red": "#ff0000", "rosybrown": "#bc8f8f", "royalblue": "#4169e1",
    "saddlebrown": "#8b4513", "salmon": "#fa8072", "sandybrown": "#f4a460",
    "seagreen": "#2e8b57", "seashell": "#fff5ee", "sienna": "#a0522d",
    "silver": "#c0c0c0", "skyblue": "#87ceeb", "slateblue": "#6a5acd",
    "slategray": "#708090", "slategrey": "#708090", "snow": "#fffafa",
    "springgreen": "#00ff7f", "steelblue": "#4682b4", "tan": "#d2b48c",
    "teal": "#008080", "thistle": "#d8bfd8", "tomato": "#ff6347",
    "turquoise": "#40e0d0", "violet": "#ee82ee", "wheat": "#f5deb3",
    "white": "#ffffff", "whitesmoke": "#f5f5f5", "yellow": "#ffff00",
    "yellowgreen": "#9acd32",
}


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def walk(root):
    yield root
    for child in list(root):
        if isinstance(child.tag, str):
            yield from walk(child)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return default


def read_text(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except Exception:
        return default


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, allow_nan=False)
        fh.write("\n")


def write_text(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(131072), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def register_namespaces_from_text(text):
    ns = dict(re.findall(r'xmlns(?::([A-Za-z_][\w.-]*))?="([^"]+)"', text))
    for prefix, uri in ns.items():
        if prefix in ("xml", "xmlns"):
            continue
        try:
            ET.register_namespace(prefix, uri)
        except Exception:
            pass
    # Stable conventional prefixes for common SVG extensions.
    for prefix, uri in (("xlink", XLINK_NS), ("inkscape", "http://www.inkscape.org/namespaces/inkscape"),
                        ("sodipodi", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd")):
        try:
            ET.register_namespace(prefix, uri)
        except Exception:
            pass
    return ns


def parse_svg_text(text, register=True):
    # ElementTree ignores DTDs and never resolves external entities. Reject a
    # DOCTYPE before parsing so a case file cannot broaden the input surface.
    if re.search(r"<!DOCTYPE", text, re.I):
        raise ValueError("DOCTYPE is not accepted in SVG input")
    if register:
        register_namespaces_from_text(text)
    root = ET.fromstring(text)
    if local(root.tag) != "svg":
        raise ValueError("root element is not <svg>")
    return root


def load_svg(path):
    return parse_svg_text(Path(path).read_text(encoding="utf-8-sig"))


def svg_text(root):
    # Do not pretty-print mixed content: indentation inserts whitespace into
    # <text>/<tspan> tails and would change the scientific text payload.
    body = ET.tostring(root, encoding="unicode", short_empty_elements=True)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"


def save_svg(root, path):
    text = svg_text(root)
    write_text(path, text)
    return len(text.encode("utf-8"))


def fmt_num(value):
    try:
        v = float(value)
    except Exception:
        return str(value)
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%.4f" % v).rstrip("0").rstrip(".")


def parse_decls(text):
    out = OrderedDict()
    if not text:
        return out
    # Semicolons inside url(...) are rare in SVG presentation; protect them.
    protected = re.sub(r"\([^)]*\)", lambda m: m.group(0).replace(";", "\x1f"), str(text))
    for item in protected.split(";"):
        if ":" not in item:
            continue
        k, v = item.split(":", 1)
        k = k.strip().lower()
        v = v.replace("\x1f", ";").strip()
        v = re.sub(r"\s*!important\s*$", "", v, flags=re.I).strip()
        if k and v:
            out[k] = v
    return out


def decls_text(decls):
    return ";".join("%s:%s" % (k, v) for k, v in decls.items())


def set_prop(el, prop, value):
    """Set a presentation property in both attribute form and inline CSS."""
    if value is None:
        return
    value = str(value)
    el.set(prop, value)
    decls = parse_decls(el.get("style", ""))
    decls[prop.lower()] = value
    # Longhands win over any earlier legacy shorthand.
    shorthand = {"font-family": "font", "font-size": "font", "font-weight": "font"}.get(prop.lower())
    if shorthand and shorthand in decls:
        # Keep shorthand but move it before the explicit longhand.
        old = decls.pop(shorthand)
        new = OrderedDict([(shorthand, old)])
        new.update(decls)
        decls = new
    el.set("style", decls_text(decls))


def pop_prop(el, prop):
    el.attrib.pop(prop, None)
    decls = parse_decls(el.get("style", ""))
    if prop.lower() in decls:
        decls.pop(prop.lower())
        if decls:
            el.set("style", decls_text(decls))
        else:
            el.attrib.pop("style", None)


def _var_resolve(value, variables, depth=0):
    if not isinstance(value, str) or "var(" not in value or depth > 8:
        return value

    def repl(m):
        body = m.group(1).strip()
        name, _, fallback = body.partition(",")
        return variables.get(name.strip(), fallback.strip() if fallback else m.group(0))

    return _var_resolve(re.sub(r"var\(([^()]*)\)", repl, value), variables, depth + 1)


def _specificity(selector):
    s = re.sub(r"\[[^\]]+\]", "", selector)
    ids = len(re.findall(r"#[A-Za-z_][\w-]*", s))
    classes = len(re.findall(r"\.[A-Za-z_][\w-]*", s))
    attrs = len(re.findall(r"\[[^\]]+\]", selector))
    tags = len(re.findall(r"(^|[\s>+~])([A-Za-z][\w-]*)", s))
    return (ids, classes + attrs, tags)


def _match_simple(el, selector):
    selector = selector.strip()
    if not selector or selector in (":root", "svg", "*"):
        return True
    # Support the final compound selector of a descendant chain.
    selector = re.split(r"\s+|>", selector)[-1].strip()
    if any(c in selector for c in (":", "+", "~")):
        # Pseudo-classes such as :first-child are not needed for token lookup.
        selector = re.sub(r":[\w-]+(?:\([^)]*\))?", "", selector)
    if not selector or selector == "*":
        return True
    tag = re.match(r"^([A-Za-z][\w-]*)", selector)
    if tag and local(el.tag) != tag.group(1):
        return False
    for ident in re.findall(r"#([A-Za-z_][\w.-]*)", selector):
        if el.get("id") != ident:
            return False
    classes = set((el.get("class") or "").split())
    for cls in re.findall(r"\.([A-Za-z_][\w-]*)", selector):
        if cls not in classes:
            return False
    for key, val in re.findall(r"\[([\w:-]+)(?:=[\"']?([^\]\"']+)[\"']?)?\]", selector):
        if key not in el.attrib or (val and el.get(key) != val):
            return False
    return bool(tag or "#" in selector or "." in selector or "[" in selector)


class Cascader:
    """Small read-only CSS cascade used before edits to describe inputs."""

    def __init__(self, root):
        self.root = root
        self.parent = {}
        for el in walk(root):
            for ch in list(el):
                self.parent[ch] = el
        self.rules = []
        self.variables = {}
        order = 0
        for el in walk(root):
            if local(el.tag) != "style" or not (el.text or "").strip():
                continue
            css = re.sub(r"/\*.*?\*/", "", el.text, flags=re.S)
            for sel_group, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
                decls = parse_decls(body)
                for k, v in decls.items():
                    if k.startswith("--"):
                        self.variables.setdefault(k, v)
                for sel in sel_group.split(","):
                    sel = sel.strip()
                    if sel:
                        self.rules.append((sel, decls, order, _specificity(sel)))
                        order += 1

    def own(self, el, prop):
        inline = parse_decls(el.get("style", ""))
        if prop in inline:
            return _var_resolve(inline[prop], self.variables)
        best = None
        for sel, decls, order, spec in self.rules:
            if prop in decls and _match_simple(el, sel):
                score = (spec, order)
                if best is None or score > best[0]:
                    best = (score, decls[prop])
        if best is not None:
            return _var_resolve(best[1], self.variables)
        if prop in el.attrib:
            return _var_resolve(el.get(prop), self.variables)
        return None

    def computed(self, el, prop, default=None, inherit=True, depth=0):
        v = self.own(el, prop)
        if v is not None:
            return v
        if inherit and el in self.parent and self.parent[el] is not None and depth < 100:
            return self.computed(self.parent[el], prop, default, inherit, depth + 1)
        return default

    def color(self, el, prop="fill", default="#000000"):
        v = self.computed(el, prop, default)
        if v is None:
            return default
        v = str(v).strip()
        if v.lower() == "currentcolor":
            return normalize_color(self.computed(el, "color", "#000000")) or default
        return normalize_color(v) or v

    def number(self, el, prop, default):
        v = self.computed(el, prop, None)
        if v is None:
            return float(default)
        m = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", str(v))
        if not m:
            return float(default)
        n = float(m.group(0))
        if str(v).strip().endswith("pt"):
            n *= 96.0 / 72.0
        return n


def normalize_color(value):
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in ("none", "transparent", "inherit", "currentcolor", "initial", "unset"):
        return None if s in ("none", "transparent") else s
    if s.startswith("url("):
        return None
    if s in NAMED_COLORS:
        return NAMED_COLORS[s]
    if re.fullmatch(r"#[0-9a-f]{3}", s):
        return "#" + "".join(c * 2 for c in s[1:])
    if re.fullmatch(r"#[0-9a-f]{4}", s):
        return "#" + "".join(c * 2 for c in s[1:4])
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return s
    if re.fullmatch(r"#[0-9a-f]{8}", s):
        return s[:7]  # ignore alpha for token matching; alpha stays in SVG
    m = re.fullmatch(r"rgba?\(\s*([\d.]+%?)\s*[,\s]\s*([\d.]+%?)\s*[,\s]\s*([\d.]+%?)(?:[,\s/]+[\d.]+%?)?\s*\)", s)
    if m:
        vals = []
        for part in m.groups():
            vals.append(float(part[:-1]) * 2.55 if part.endswith("%") else float(part))
        return hex_from_rgb(*vals)
    return None


def rgb_tuple(color):
    h = normalize_color(color)
    if not h or not h.startswith("#") or len(h) < 7:
        return None
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def hex_from_rgb(r, g, b):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(float(v))))) for v in (r, g, b))


def rel_lum(color):
    rgb = rgb_tuple(color)
    if rgb is None:
        return 1.0
    vals = []
    for c in rgb:
        v = c / 255.0
        vals.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def contrast_ratio(a, b):
    la, lb = rel_lum(a), rel_lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def mix(c1, c2, t):
    a, b = rgb_tuple(c1), rgb_tuple(c2)
    if a is None or b is None:
        return c1
    return hex_from_rgb(*(a[i] * (1.0 - t) + b[i] * t for i in range(3)))


def lighten(c, t=0.25):
    return mix(c, "#ffffff", t)


def darken(c, t=0.25):
    return mix(c, "#000000", t)


def rgb_to_lab(color):
    rgb = rgb_tuple(color)
    if rgb is None:
        return None
    vals = []
    for c in rgb:
        v = c / 255.0
        vals.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    r, g, b = vals
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
    y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750)
    z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883
    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def color_distance(a, b):
    la, lb = rgb_to_lab(a), rgb_to_lab(b)
    if la is None or lb is None:
        return 1e9
    return math.sqrt(sum((la[i] - lb[i]) ** 2 for i in range(3)))


def nearest_color(color, candidates):
    cands = [normalize_color(c) for c in candidates or []]
    cands = [c for c in cands if c]
    if not cands:
        return None
    if normalize_color(color) in cands:
        return normalize_color(color)
    return min(cands, key=lambda c: color_distance(color, c))


def is_neutral(color, chroma_threshold=11.0):
    lab = rgb_to_lab(color)
    if lab is None:
        return True
    return math.hypot(lab[1], lab[2]) < chroma_threshold


def safe_path(root, relative):
    """Resolve a relative output path, refusing escape from root."""
    root = os.path.abspath(root)
    rel = str(relative).replace("\\", "/").lstrip("./")
    dest = os.path.abspath(os.path.join(root, rel))
    if not (dest == root or dest.startswith(root + os.sep)):
        raise ValueError("path escapes output root: %s" % relative)
    return dest


def copy_file(src, dst):
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        fo.write(fi.read())


def deepcopy_el(el):
    return copy.deepcopy(el)
