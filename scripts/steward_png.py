#!/usr/bin/env python3
"""Optional Pillow preview renderer for the SVG subset used by scientific figures.

The editable SVG is always the authoritative artifact. This renderer is a QA
preview (not a browser-grade compositor); its tier and approximations are
recorded in verification output. Pillow is imported lazily.
"""
from __future__ import annotations

import math
import os
import re
import xml.etree.ElementTree as ET
from collections import OrderedDict

from steward_core import (
    Cascader, NAMED_COLORS, SHAPES, XLINK_NS, local, normalize_color,
    parse_decls, parse_svg_text, rgb_tuple, walk,
)


def _rgba(value, opacity=1.0, default=None):
    if value is None and default is not None:
        value = default
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in ("none", "transparent", "inherit", "url", ""):
        return None
    if s.startswith("url("):
        return None
    if s.startswith("#") and len(s) in (5, 9):
        h = normalize_color(s)
        rgb = rgb_tuple(h)
        a = int(s[-2:], 16) if len(s) == 9 else int(s[-1] * 2, 16)
        return (rgb[0], rgb[1], rgb[2], int(max(0, min(255, a * float(opacity)))))
    h = normalize_color(s)
    rgb = rgb_tuple(h) if h else None
    if rgb is None:
        # rgba(...) with alpha
        m = re.fullmatch(r"rgba\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*\)", s)
        if m:
            r, g, b, a = [float(x) for x in m.groups()]
            return (int(r), int(g), int(b), int(a * float(opacity) * 255))
        return None
    return (rgb[0], rgb[1], rgb[2], int(max(0, min(255, 255.0 * float(opacity)))))


def _ident():
    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mul(m, n):
    # m then n? SVG nested transforms: parent @ child.
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + c * B, b * A + d * B, a * C + c * D, b * C + d * D,
            a * E + c * F + e, b * E + d * F + f)


def _apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _translate(tx, ty=0.0):
    return (1.0, 0.0, 0.0, 1.0, tx, ty)


def _scale(sx, sy=None):
    return (sx, 0.0, 0.0, sx if sy is None else sy, 0.0, 0.0)


def _rotate(angle, cx=0.0, cy=0.0):
    r = math.radians(angle)
    co, si = math.cos(r), math.sin(r)
    m = (co, si, -si, co, 0.0, 0.0)
    if cx or cy:
        return _mul(_mul(_translate(cx, cy), m), _translate(-cx, -cy))
    return m


def _skew(ax=0.0, ay=0.0):
    return (1.0, math.tan(math.radians(ay)), math.tan(math.radians(ax)), 1.0, 0.0, 0.0)


def parse_transform(text):
    m = _ident()
    if not text:
        return m
    for name, raw in re.findall(r"([A-Za-z]+)\s*\(([^)]*)\)", str(text)):
        vals = []
        for token in re.split(r"[\s,]+", raw.strip()):
            if not token:
                continue
            try:
                vals.append(float(token))
            except Exception:
                pass
        if name == "matrix" and len(vals) >= 6:
            n = tuple(vals[:6])
        elif name == "translate" and vals:
            n = _translate(vals[0], vals[1] if len(vals) > 1 else 0.0)
        elif name == "scale" and vals:
            n = _scale(vals[0], vals[1] if len(vals) > 1 else vals[0])
        elif name == "rotate" and vals:
            n = _rotate(vals[0], vals[1] if len(vals) > 2 else 0.0, vals[2] if len(vals) > 2 else 0.0)
        elif name == "skewX" and vals:
            n = _skew(vals[0], 0)
        elif name == "skewY" and vals:
            n = _skew(0, vals[0])
        else:
            continue
        m = _mul(m, n)
    return m


def _f(el, name, default=0.0):
    raw = el.get(name)
    if raw is None:
        return float(default)
    m = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", raw)
    return float(m.group(0)) if m else float(default)


def _path_subpaths(d):
    """Flatten M/L/H/V/C/S/Q/T/A/Z to polygons; adequate for preview QA."""
    tokens = re.findall(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d or "")
    i = 0
    cmd = None
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    last_ctrl = None
    subpaths = []
    pts = []
    closed = []
    def is_cmd(t):
        return len(t) == 1 and t.isalpha()
    def nums(n):
        nonlocal i
        if i + n > len(tokens) or any(is_cmd(t) for t in tokens[i:i + n]):
            return None
        out = [float(t) for t in tokens[i:i + n]]
        i += n
        return out
    def sample_quad(p0, p1, p2, steps=8):
        return [((1-t)**2*p0[0]+2*(1-t)*t*p1[0]+t*t*p2[0],
                 (1-t)**2*p0[1]+2*(1-t)*t*p1[1]+t*t*p2[1]) for t in [j/steps for j in range(1, steps+1)]]
    def sample_cubic(p0, p1, p2, p3, steps=12):
        out = []
        for j in range(1, steps + 1):
            t = j / steps; u = 1 - t
            out.append((u**3*p0[0]+3*u*u*t*p1[0]+3*u*t*t*p2[0]+t**3*p3[0],
                        u**3*p0[1]+3*u*u*t*p1[1]+3*u*t*t*p2[1]+t**3*p3[1]))
        return out
    while i < len(tokens):
        if is_cmd(tokens[i]):
            cmd = tokens[i]; i += 1
            if cmd in ("Z", "z"):
                if pts:
                    pts.append(start); closed.append(True); subpaths.append((pts, True))
                    pts = []; cur = start
                last_ctrl = None
                continue
        elif cmd is None:
            i += 1; continue
        rel = cmd.islower(); C = cmd.upper()
        if C == "M":
            v = nums(2)
            if v is None: break
            x, y = v
            if rel: x += cur[0]; y += cur[1]
            if pts:
                subpaths.append((pts, False))
            pts = [(x, y)]; cur = start = (x, y)
            cmd = "l" if rel else "L"
            last_ctrl = None
        elif C == "L":
            v = nums(2)
            if v is None: break
            x, y = v
            if rel: x += cur[0]; y += cur[1]
            cur = (x, y); pts.append(cur); last_ctrl = None
        elif C == "H":
            v = nums(1)
            if v is None: break
            x = v[0] + (cur[0] if rel else 0)
            cur = (x, cur[1]); pts.append(cur); last_ctrl = None
        elif C == "V":
            v = nums(1)
            if v is None: break
            y = v[0] + (cur[1] if rel else 0)
            cur = (cur[0], y); pts.append(cur); last_ctrl = None
        elif C == "Q":
            v = nums(4)
            if v is None: break
            ctrl = (v[0] + (cur[0] if rel else 0), v[1] + (cur[1] if rel else 0))
            end = (v[2] + (cur[0] if rel else 0), v[3] + (cur[1] if rel else 0))
            pts.extend(sample_quad(cur, ctrl, end)); last_ctrl = ctrl; cur = end
        elif C == "T":
            v = nums(2)
            if v is None: break
            ctrl = (2*cur[0]-last_ctrl[0], 2*cur[1]-last_ctrl[1]) if last_ctrl else cur
            end = (v[0] + (cur[0] if rel else 0), v[1] + (cur[1] if rel else 0))
            pts.extend(sample_quad(cur, ctrl, end)); last_ctrl = ctrl; cur = end
        elif C == "C":
            v = nums(6)
            if v is None: break
            off = cur if rel else (0, 0)
            c1 = (v[0]+off[0], v[1]+off[1]); c2 = (v[2]+off[0], v[3]+off[1]); end = (v[4]+off[0], v[5]+off[1])
            pts.extend(sample_cubic(cur, c1, c2, end)); last_ctrl = c2; cur = end
        elif C == "S":
            v = nums(4)
            if v is None: break
            off = cur if rel else (0, 0)
            c1 = (2*cur[0]-last_ctrl[0], 2*cur[1]-last_ctrl[1]) if last_ctrl else cur
            c2 = (v[0]+off[0], v[1]+off[1]); end = (v[2]+off[0], v[3]+off[1])
            pts.extend(sample_cubic(cur, c1, c2, end)); last_ctrl = c2; cur = end
        elif C == "A":
            v = nums(7)
            if v is None: break
            end = (v[5] + (cur[0] if rel else 0), v[6] + (cur[1] if rel else 0))
            # A straight chord is acceptable for small rounded-corner arcs in
            # a preview; it is not used as a geometric verification.
            pts.append(end); cur = end; last_ctrl = None
        else:
            i += 1
    if pts:
        subpaths.append((pts, False))
    return subpaths


class PreviewRenderer:
    def __init__(self, root, supersample=2):
        from PIL import Image, ImageDraw, ImageFont  # lazy optional dependency
        self.Image, self.ImageDraw, self.ImageFont = Image, ImageDraw, ImageFont
        self.root = root
        self.casc = Cascader(root)
        self.ids = {el.get("id"): el for el in walk(root) if el.get("id")}
        vb = root.get("viewBox") or root.get("viewbox")
        nums = []
        if vb:
            try:
                nums = [float(x) for x in re.split(r"[\s,]+", vb.strip())]
            except Exception:
                nums = []
        if len(nums) != 4 or nums[2] <= 0 or nums[3] <= 0:
            nums = [0.0, 0.0, _f(root, "width", 760.0), _f(root, "height", 420.0)]
        self.vb = nums
        self.out_w = max(1, int(round(_f(root, "width", nums[2]))))
        self.out_h = max(1, int(round(_f(root, "height", nums[3]))))
        self.ss = max(1, int(supersample))
        self.W, self.H = self.out_w * self.ss, self.out_h * self.ss
        self.image = Image.new("RGBA", (self.W, self.H), (255, 255, 255, 255))
        self.draw = ImageDraw.Draw(self.image, "RGBA")
        self.base = _mul(_scale(self.W / nums[2], self.H / nums[3]), _translate(-nums[0], -nums[1]))
        self.font_cache = {}
        self._gradients = {}
        for el in walk(root):
            if local(el.tag) in ("linearGradient", "radialGradient") and el.get("id"):
                self._gradients[el.get("id")] = el

    def _paint(self, value, inherited, opacity=1.0, prop="fill"):
        raw = value if value is not None else inherited
        if raw is None:
            raw = "#000000" if prop == "fill" else "none"
        s = str(raw).strip()
        if s.startswith("url("):
            m = re.match(r"url\(#([^)]+)\)", s)
            if m and m.group(1) in self._gradients:
                grad = self._gradients[m.group(1)]
                stops = [x for x in list(grad) if local(x.tag) == "stop"]
                if stops:
                    col = stops[0].get("stop-color") or parse_decls(stops[0].get("style", "")).get("stop-color")
                    return _rgba(col, opacity, "#000000")
            return None
        if s.lower() == "currentcolor":
            return _rgba(inherited.get("color", "#000000"), opacity)
        return _rgba(s, opacity)

    def _state(self, el, inherited):
        st = dict(inherited)
        # Palette is inherited; values on this node override.
        for prop in ("fill", "stroke", "color", "font-family", "font-size", "font-weight",
                     "text-anchor", "stroke-linecap", "stroke-linejoin", "visibility",
                     "marker-start", "marker-mid", "marker-end", "stroke-dasharray"):
            v = self.casc.own(el, prop)
            if v is not None:
                st[prop] = v
        for prop, default in (("opacity", "1"), ("fill-opacity", "1"), ("stroke-opacity", "1"),
                              ("stroke-width", "1")):
            v = self.casc.own(el, prop)
            if v is not None:
                st[prop] = v
            elif prop.startswith("stroke-width"):
                st.setdefault(prop, default)
        return st

    def _font(self, family, size, bold=False, text=""):
        family_key = str(family or "sans-serif").split(",")[0].strip().strip("'\"").lower()
        px = max(1, int(round(size)))
        key = (family_key, px, bold, any(ord(ch) > 127 for ch in text))
        if key in self.font_cache:
            return self.font_cache[key]
        win = os.environ.get("WINDIR", r"C:\Windows")
        regular = os.path.join(win, "Fonts", "arial.ttf")
        boldf = os.path.join(win, "Fonts", "arialbd.ttf")
        cjk = os.path.join(win, "Fonts", "msyh.ttc")
        linux_cjk = ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                     "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"]
        candidates = []
        if key[3]:
            candidates += [cjk] + linux_cjk
        if "mono" in family_key or "courier" in family_key:
            candidates += [os.path.join(win, "Fonts", "consola.ttf"), "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]
        elif "serif" in family_key and "sans" not in family_key or "times" in family_key or "georgia" in family_key:
            candidates += [os.path.join(win, "Fonts", "timesbd.ttf" if bold else "times.ttf"),
                           "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"]
        candidates += [boldf if bold else regular,
                       "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                       "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"]
        font = None
        for path in candidates:
            try:
                if path and os.path.exists(path):
                    font = self.ImageFont.truetype(path, px)
                    break
            except Exception:
                pass
        if font is None:
            try:
                font = self.ImageFont.load_default(size=px)
            except Exception:
                font = self.ImageFont.load_default()
        self.font_cache[key] = font
        return font

    def _draw_text(self, el, m, inherited):
        text = "".join(el.itertext())
        if not text.strip():
            return
        st = self._state(el, inherited)
        if str(st.get("visibility", "visible")) in ("hidden", "collapse"):
            return
        fs = _f(el, "font-size", 16.0) if el.get("font-size") else 16.0
        raw_fs = st.get("font-size", "16")
        mm = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)", str(raw_fs))
        if mm:
            fs = float(mm.group(0))
            if str(raw_fs).strip().endswith("pt"):
                fs *= 96.0 / 72.0
        sx = math.hypot(m[0], m[1]); sy = math.hypot(m[2], m[3]); s = (sx + sy) / 2.0
        x, y = _apply(m, _f(el, "x", 0.0), _f(el, "y", 0.0))
        opacity = float(st.get("opacity", 1)) * float(st.get("fill-opacity", 1))
        col = self._paint(st.get("fill", "#000000"), "#000000", opacity)
        if not col:
            return
        bold = str(st.get("font-weight", "normal")).lower() in ("bold", "600", "700", "800", "900")
        family = st.get("font-family", "Arial")
        font = self._font(family, fs * s, bold, text)
        anchor = str(st.get("text-anchor", "start")).lower()
        pil_anchor = {"middle": "ms", "end": "rs"}.get(anchor, "ls")
        try:
            self.draw.text((x, y), text, fill=col, font=font, anchor=pil_anchor)
        except Exception:
            try:
                self.draw.text((x, y), text, fill=col, font=font)
            except Exception:
                pass

    def _draw_text_runs(self, el, m, inherited):
        """Draw outer text and positioned tspan runs separately (multi-line labels)."""
        parent_st = self._state(el, inherited)
        if str(parent_st.get("visibility", "visible")) in ("hidden", "collapse"):
            return
        spans = [ch for ch in list(el) if local(ch.tag) == "tspan"]
        if not spans:
            if (el.text or "").strip():
                self._draw_text(el, m, inherited)
            return
        # Outer text before the first tspan (if any).
        if (el.text or "").strip():
            self._draw_text(el, m, inherited)
        for sp in spans:
            if (sp.text or "").strip():
                self._draw_text(sp, m, parent_st)
            if (sp.tail or "").strip():
                # Tail runs sit after the last positioned span; approximate at
                # the parent anchor. Real scientific labels rarely use tails.
                proxy = ET.Element("{%s}text" % sp.tag.split("}")[0].strip("{"), dict(el.attrib))
                proxy.text = sp.tail
                self._draw_text(proxy, m, inherited)

    def _arrow(self, pts, color, scale, at_end=True):
        """Approximate SVG marker-end/marker-start as a filled triangle."""
        if not color or len(pts) < 2:
            return
        p_prev, p_tip = (pts[-2], pts[-1]) if at_end else (pts[1], pts[0])
        dx, dy = p_tip[0] - p_prev[0], p_tip[1] - p_prev[1]
        norm = math.hypot(dx, dy)
        if norm < 1e-6:
            return
        ux, uy = dx / norm, dy / norm
        size = max(6.0, min(18.0, 10.0 * scale))
        bx, by = p_tip[0] - ux * size, p_tip[1] - uy * size
        px, py = -uy * size * 0.43, ux * size * 0.43
        self.draw.polygon([p_tip, (bx + px, by + py), (bx - px, by - py)], fill=color)

    def _draw_shape(self, el, tag, m, st):
        opacity = float(st.get("opacity", 1) or 1)
        fill = self._paint(st.get("fill", "#000000" if tag not in ("line", "polyline") else "none"),
                           "#000000", opacity * float(st.get("fill-opacity", 1) or 1), "fill")
        stroke = self._paint(st.get("stroke", "none"), "none", opacity * float(st.get("stroke-opacity", 1) or 1), "stroke")
        try:
            sw_raw = float(re.search(r"[-+]?\d*\.?\d+", str(st.get("stroke-width", "1"))).group(0))
        except Exception:
            sw_raw = 1.0
        sw = max(1, int(round(sw_raw * math.sqrt(abs(m[0] * m[3] - m[1] * m[2])))))
        if tag == "rect":
            x, y, w, h = _f(el, "x", 0), _f(el, "y", 0), _f(el, "width", 0), _f(el, "height", 0)
            if w <= 0 or h <= 0:
                return
            rx, ry = _f(el, "rx", 0), _f(el, "ry", _f(el, "rx", 0))
            pts = [_apply(m, x, y), _apply(m, x + w, y), _apply(m, x + w, y + h), _apply(m, x, y + h)]
            axis = abs(m[1]) < 1e-6 and abs(m[2]) < 1e-6 and m[0] > 0 and m[3] > 0
            if axis and (rx or ry):
                sx, sy = abs(m[0]), abs(m[3])
                x0, y0 = _apply(m, x, y); x1, y1 = _apply(m, x + w, y + h)
                radius = int(round(min(rx * sx, ry * sy, abs(x1 - x0) / 2, abs(y1 - y0) / 2)))
                self.draw.rounded_rectangle([min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)],
                                            radius=max(0, radius), fill=fill, outline=stroke, width=sw if stroke else 1)
            else:
                if fill:
                    self.draw.polygon(pts, fill=fill)
                if stroke:
                    self.draw.line(pts + [pts[0]], fill=stroke, width=sw, joint="curve")
        elif tag in ("circle", "ellipse"):
            cx, cy = _f(el, "cx", 0), _f(el, "cy", 0)
            rx = _f(el, "r", 0) if tag == "circle" else _f(el, "rx", 0)
            ry = _f(el, "r", 0) if tag == "circle" else _f(el, "ry", 0)
            if rx <= 0 or ry <= 0:
                return
            pts = [_apply(m, cx + rx * math.cos(2 * math.pi * i / 48), cy + ry * math.sin(2 * math.pi * i / 48)) for i in range(48)]
            if fill:
                self.draw.polygon(pts, fill=fill)
            if stroke:
                self.draw.line(pts + [pts[0]], fill=stroke, width=sw, joint="curve")
        elif tag == "line":
            p1 = _apply(m, _f(el, "x1", 0), _f(el, "y1", 0)); p2 = _apply(m, _f(el, "x2", 0), _f(el, "y2", 0))
            if stroke:
                self.draw.line([p1, p2], fill=stroke, width=sw)
                if str(st.get("marker-end", "none")).lower() not in ("none", ""):
                    self._arrow([p1, p2], stroke, math.sqrt(abs(m[0] * m[3] - m[1] * m[2])), True)
                if str(st.get("marker-start", "none")).lower() not in ("none", ""):
                    self._arrow([p1, p2], stroke, math.sqrt(abs(m[0] * m[3] - m[1] * m[2])), False)
        elif tag in ("polyline", "polygon"):
            vals = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)", el.get("points", ""))]
            pts = [_apply(m, vals[i], vals[i + 1]) for i in range(0, len(vals) - 1, 2)]
            if len(pts) < 2:
                return
            if tag == "polygon" and fill:
                self.draw.polygon(pts, fill=fill)
            if stroke:
                self.draw.line(pts + ([pts[0]] if tag == "polygon" else []), fill=stroke, width=sw, joint="curve")
                if str(st.get("marker-end", "none")).lower() not in ("none", ""):
                    self._arrow(pts, stroke, math.sqrt(abs(m[0] * m[3] - m[1] * m[2])), True)
        elif tag == "path":
            for pts, closed in _path_subpaths(el.get("d", "")):
                mapped = [_apply(m, x, y) for x, y in pts]
                if len(mapped) < 2:
                    continue
                if fill and len(mapped) >= 3:
                    self.draw.polygon(mapped, fill=fill)
                if stroke:
                    self.draw.line(mapped, fill=stroke, width=sw, joint="curve")
                    if str(st.get("marker-end", "none")).lower() not in ("none", ""):
                        self._arrow(mapped, stroke, math.sqrt(abs(m[0] * m[3] - m[1] * m[2])), True)

    def draw_node(self, el, m, inherited, depth=0):
        if depth > 80 or not isinstance(el.tag, str):
            return
        tag = local(el.tag)
        if tag in ("defs", "style", "metadata", "title", "desc", "clipPath", "mask", "pattern",
                   "linearGradient", "radialGradient", "filter", "marker", "symbol", "script"):
            return
        st = self._state(el, inherited)
        if str(st.get("visibility", "visible")) in ("hidden", "collapse") or str(st.get("display", "block")) == "none":
            return
        mm = _mul(m, parse_transform(el.get("transform")))
        if tag == "use":
            href = (el.get("href") or el.get("{%s}href" % XLINK_NS) or "").strip()
            if not href.startswith("#"):
                return
            target = self.ids.get(href[1:])
            if target is None or target is el:
                return
            x, y = _f(el, "x", 0), _f(el, "y", 0)
            local_m = _translate(x, y)
            if local(el.tag) == "symbol" or local(target.tag) == "symbol":
                tw, th = _f(el, "width", 0), _f(el, "height", 0)
                tvb = []
                try:
                    tvb = [float(q) for q in re.split(r"[\s,]+", (target.get("viewBox") or "0 0 %s %s" % (tw or 24, th or 24)).strip())]
                except Exception:
                    tvb = [0, 0, tw or 24, th or 24]
                if len(tvb) == 4 and tw > 0 and th > 0 and tvb[2] > 0 and tvb[3] > 0:
                    local_m = _mul(local_m, _mul(_scale(tw / tvb[2], th / tvb[3]), _translate(-tvb[0], -tvb[1])))
            child_m = _mul(mm, local_m)
            # Children of a referenced symbol/group see the use element's styles.
            if local(target.tag) in ("g", "svg", "symbol"):
                for ch in list(target):
                    self.draw_node(ch, child_m, st, depth + 1)
            else:
                self.draw_node(target, child_m, st, depth + 1)
        elif tag in SHAPES:
            self._draw_shape(el, tag, mm, st)
        elif tag == "text":
            # Render outer text once; all tspans contribute through itertext().
            self._draw_text_runs(el, mm, inherited)
        if tag not in ("text",) and not (tag == "use"):
            for ch in list(el):
                self.draw_node(ch, mm, st, depth + 1)

    def _anc(self):
        # Only used for an extremely defensive nested-text check.
        return []

    def render(self, out_path):
        self.draw_node(self.root, self.base, {}, 0)
        rgb = self.image.convert("RGB")
        if self.ss > 1:
            rgb = rgb.resize((self.out_w, self.out_h), self.Image.Resampling.LANCZOS)
        rgb.save(out_path, "PNG", optimize=True)
        # Pixel activity measured against the most common (background) colour.
        small = rgb.copy()
        small.thumbnail((180, 180))
        colors = small.getcolors(maxcolors=180 * 180) or []
        colors.sort(reverse=True)
        bg_count = colors[0][0] if colors else 0
        total = max(1, sum(c for c, _ in colors))
        return {"renderer": "Pillow-preview-v1", "width": self.out_w, "height": self.out_h,
                "non_background_ratio": round(1.0 - bg_count / total, 4),
                "dominant_colors": ["#%02x%02x%02x" % c for _, c in colors[:8]],
                "approx": True}


def render_svg_to_png(svg_or_root, out_path, supersample=2):
    root = svg_or_root if hasattr(svg_or_root, "tag") else parse_svg_text(open(svg_or_root, "r", encoding="utf-8-sig").read())
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    return PreviewRenderer(root, supersample).render(out_path)
