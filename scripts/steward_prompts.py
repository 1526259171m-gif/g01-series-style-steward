#!/usr/bin/env python3
"""Export a reproducible style-lock prompt pack for optional image-model work.

These prompts are derived only from the resolved style configuration and the
real semantic nodes read back by the unifier. They are provided so an executing
agent can call an image-generation tool for illustrative material with the same
tokens. Generating this text never claims that a model was invoked.
"""
from __future__ import annotations

import json
import os

from steward_core import sha256_text, write_json, write_text


def build_prompt_bundle(out_dir, style, report, figures, case_id):
    roles = style.get("roles") or {}
    palette = style.get("palette") or {}
    typo = style.get("typography") or {}
    stroke = style.get("stroke") or {}
    objs = style.get("objects") or {}
    lock_payload = {k: style.get(k) for k in ("roles", "palette", "typography", "stroke", "objects", "canvas")}
    lock_hash = sha256_text(json.dumps(lock_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    style["style_lock_sha256"] = lock_hash
    levels = ", ".join("%s=%s px" % (k, v) for k, v in (typo.get("levels") or {}).items())
    type_colors = ", ".join("%s=%s" % (k, v) for k, v in (objs.get("types") or {}).items())
    style_lines = [
        "Visual continuity lock (do not paraphrase these values):",
        "- canvas %s x %s px; background %s" % ((style.get("canvas") or {}).get("width"), (style.get("canvas") or {}).get("height"), palette.get("background")),
        "- categorical object fills: %s" % (", ".join(palette.get("categorical") or [])),
        "- semantic type assignments: %s" % type_colors,
        "- role palette: %s" % ", ".join("%s=%s" % (k, v) for k, v in roles.items() if v),
        "- typography: %s; type scale: %s" % (typo.get("font_family"), levels),
        "- strokes: node=%s connector=%s thin=%s; rounded-rectangle radius=%s" % (stroke.get("node_width"), stroke.get("connector_width"), stroke.get("thin_width"), objs.get("radius")),
        "- icon treatment: flat vector pictograms from the approved asset registry; same geometry and consistent high-contrast foreground per fill.",
    ]
    pack = {"schema": "series-style-steward/prompts-v1", "case_id": case_id, "style_lock_sha256": lock_hash, "figures": []}
    for fig in figures:
        nodes = [n for n in report.get("nodes", []) if n.get("figure") == fig["name"]]
        labels = [n.get("label") for n in nodes if n.get("label")]
        asset_lines = []
        for n in nodes:
            asset_lines.append("- node %s | object_type=%s | label=%s | fill=%s | asset=%s" % (
                n.get("node_id"), n.get("type"), n.get("label"), n.get("final_fill"), n.get("asset_id") or "inline"))
        positive = "\n".join([
            "You are producing optional illustrative reference art ONLY for a scientific figure series.",
            "Requested figure: %s (%s)." % (fig["stem"], fig["name"]),
            "If generating a raster illustration rather than editing vector objects, match the following style lock exactly.",
        ] + style_lines + [
            "Objects and exact labels in this figure:",
            "\n".join(asset_lines) if asset_lines else "- none",
            "Hard constraints: keep every label verbatim including capitalization, units and superscripts; preserve node count, identities, connections and layout orientation; no new scientific objects, data, claims, symbols, watermarks, or decorative gradients/shadows/3D.",
            "Use the palette roles only; keep typography and icon line weights consistent across the series. Do not rasterize or overwrite editable SVGs; candidate art goes to /app/work/generated/ for review.",
        ])
        negative = ("text spelling changes, missing labels, extra labels or objects, new quantitative values, removed units, new claims, "
                    "off-palette accent colours, mixed typefaces, inconsistent icon style, gradient backgrounds, drop shadows, 3D, watermarks")
        refs = []
        for a in (style.get("assets") or {}).get("by_id", {}).values():
            refs.append(a.get("file"))
        entry = {"figure": fig["name"], "id": fig["id"], "positive": positive, "negative": negative,
                 "required_labels": labels, "semantic_nodes": nodes, "type_colours": objs.get("types") or {},
                 "palette_hex": [palette.get("background"), roles.get("text"), roles.get("muted"), roles.get("node_stroke"), roles.get("connector")] + list(palette.get("categorical") or []),
                 "reference_files": refs, "style_lock_sha256": lock_hash}
        pack["figures"].append(entry)
        md = ["# 风格锁定生图提示词 · %s" % fig["name"], "", "> 可选辅助通道。仅当平台提供生图工具且任务适合位图插画时调用；确定性 SVG 主路线不依赖模型重绘。", "", "## Positive prompt", "", "```text", positive, "```", "", "## Negative prompt", "", "```text", negative, "```", "", "## Required labels", ""]
        md += ["- `%s`" % s for s in labels]
        write_text(os.path.join(out_dir, "prompts", fig["stem"] + ".prompt.md"), "\n".join(md) + "\n")
    write_text(os.path.join(out_dir, "prompts", "series_style_brief.md"), "# Series style lock\n\n" + "\n".join(style_lines) + "\n\nSHA-256: `%s`\n" % lock_hash)
    write_json(os.path.join(out_dir, "prompts", "prompt_pack.json"), pack)
    return {"directory": "prompts", "style_lock_sha256": lock_hash, "prompt_pack": "prompts/prompt_pack.json",
            "figure_prompts": ["prompts/%s.prompt.md" % f["stem"] for f in figures]}
