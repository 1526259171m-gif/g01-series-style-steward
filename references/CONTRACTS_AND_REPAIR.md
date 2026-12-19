# 输入契约、可复用配置与排错

本文件解释 `scripts/steward.py` 实际识别的结构。核心原则：**字段值来自输入或生成物；缺的保持缺失并报告，不能用貌似合理的示例值填充。**

## 1. 运行时路径与文件发现

典型挂载：

| 角色 | 路径 |
|---|---|
| Skill 目录（入口所在） | `/skills/weekly-skill` |
| 运行时输入/任务书 | `/input/case.json`、`/input/task.md` |
| 工作诊断 | `/app/work`（写入 `inspection.json`、`run_summary.json`、`harmonization_report.json`） |
| 最终输出 | `/app/output`（`result.json` 必须位于此层） |

`discover()` 在输入目录内寻找：

- 图稿：`case.json.figures` 中的字符串/对象（`source_svg`, `source`, `svg`, `file`, `path` 等别名）；若没有声明则取非素材的 `.svg`。对象也可只有 `spec`/`specification`/`figure_spec`（JSON 文件或内联 dict），或位于 `add_figures`/`new_figures`/`added_figures`/`replacements`/`additions`。仅有 `spec` 时，`steward_compose.py` 用 `objects/nodes/panels`（`id/node_id`, `type/object_type`, `label/name/text`, `asset/asset_id`, 可选 `sublabel`, `x/y/width/height`, `rx/radius`）及可选 `connectors/edges`（`from/to`）生成新图；标题/面板号/图注取 `title/panel/caption`。新图与输入 SVG 一样经过统一的类型着色、字体、资产 symbol 插入与读回核验。
- 参考：`style`, `style_config`, `style_spec`, `style_file`, `style_path`, `style_json`, `reference_style`，或唯一的 `style.json`。
- 素材映射：`assets_map`, `asset_map`, `asset_mapping` 或 `assets_map.json`。
- 术语：`terms`, `terms_csv`, `terminology`, `glossary` 或 `terms.csv`。
- 素材本体：输入中不是图稿的 `.svg`，映射的文件名/slug 与本体匹配。

相对路径相对于输入目录、`case.json` 所在目录及常见 `inputs/series/` 查找。最终图稿文件名为输入基名，保存在 `output/figures/`；同名不同目录的图稿会在发现阶段被拒绝，避免相互覆盖。

## 2. `style.json` 方言

`steward_style.parse_style` 接受：

```json
{
  "name": "series-name",
  "canvas": {"width": 760, "height": 420, "background": "#ffffff", "padding": 34},
  "palette": {"background": "#ffffff", "colors": ["#2563eb", "#0f9d8f", "#d1495b", "#e5a100"]},
  "typography": {"family": "DejaVu Sans", "levels": {"figure_title": 15, "panel_label": 13, "node_label": 11, "caption": 9}},
  "stroke": {"thin": 0.9, "width": 1.4},
  "object": {"radius": 12, "box_width": 132, "box_height": 84, "gap_x": 44, "gap_y": 70, "margin": 34}
}
```

另外支持：

- 顶层 `palette`/`categorical` 的颜色列表，或 `fonts.family` + `fonts.sizes`；`palette: {"sample":"#…","device":"#…"}`、`categories/category_colors/object_types/type_colors` 的名字→颜色表，或 `color_map` 中非十六进制键（如 `control→#abcdef`）都视为显式对象类型色；全十六进制 `color_map` 才是旧色→新色；
- `stroke_widths`/`widths` 列表，或 `stroke.node_width`、`stroke.connector_width`、`stroke.thin_width`；
- `title_color`、`primary_color`、`node_stroke`、`connector_color`、`text_color` 等角色别名；
- `color_map`/`color_mapping` 的旧色→新色映射；
- 无 `style.json` 时从输入多数/共识与中位数补全，写入 `inferred_fields`，不会暗中当作参考显式要求。

**分类色分配**：显式 `objects.types`/对象类型字典/显式 `color_map` 优先；否则整组中首次出现的对象类型依次取 `palette.categorical`。这是没有显式类型色表时的确定性规则，不应伪称读到了不存在的映射。

## 3. `assets_map.json` 方言

最常见：

```json
{"sample_tube.svg": "sample_tube", "incubator.svg": "incubator", "plate_reader.svg": "plate_reader"}
```

也接受 id→文件的反向表、`bindings`/`rows`/`mappings` 列表，以及 `{"assets": {...}}`。最终每个输出 SVG 只嵌入本图用到的素材，每个 symbol 的 id 以 `stwd-asset-` 开头，内部 id/class/`url(#…)` 加该前缀。`asset_mapping.json` 可被下一次运行重新读入；它记录实际使用，不靠声明的 `asset_count` 假装配齐。

实例挂接优先替换已有的图标容器（命名的 `icon/glyph/pictogram` 子组、matplotlib 的图标 `<use>`、无文本直接图形组）；没有占位图标时在当前节点内依据主矩形几何追加小型图标组。这是展示层增补，不改主形坐标或尺寸。

## 4. `terms.csv`

- **规范化**：表头明确出现别名来源列（如 `variant`, `alias`, `deprecated`, `old_term`, `incorrect`）和规范目标列（`canonical`, `preferred`, `target`, `new_term` 等）时，替换仅作用于 `<text>/<tspan>/<title>/<desc>` 的文本载荷。最长优先、ASCII 字母数字边界，先保护规范目标避免重复改写。`data-label` 等原始标注不改。
- **参考词汇**：`en,zh,object_type` 或 `english,chinese` 是双语参考，解析为 `reference_glossary`，**不翻译标签**。没有明确别名关系的两列不被擅自当重命名。

## 5. `result.json` 与 `output_contract`

标准结果总含：`case_id`, `status`, `ok`, `figures`, `unified_svgs`, `png_previews`, `style_config`, `asset_mapping`, `verification`, `summary`, `limitations`, `uncertainty`, `reusable_config`, `sources`, `assets`, `rules`, `preservation`, `contract_report`。字段是路径字符串时相对于 `result.json` 所在输出目录。

磁盘上同时写 `style_config.json` 及别名 `style_spec.json`/`style_guide.json`，`asset_mapping.json` 及别名 `asset_map.json`/`assets_map_resolved.json`；每张图记录含 `id/figure_id/name/svg/file/svg_path/png/preview/png_path/sha256/source/source_svg/source_sha256/operation/composed`，方便不同下游命名约定直接读取。若合同把 `status` 声明为枚举，`result.json.status` 会选兼容的枚举值（成功优先 `success`，否则 `ok`/`completed` 等），内部运行状态与摘要仍保持真实结果。

每次 `run` 还输出 `prompts/series_style_brief.md`、逐图 `prompts/<stem>.prompt.md` 与 `prompts/prompt_pack.json`。它们是最终令牌（含 `style_config.json.style_lock_sha256`）和语义节点的文本投影，供确有生图工具时按 [IMAGE_MODEL_LANE.md](IMAGE_MODEL_LANE.md) 使用；生成本身不等于调用模型，结果中的 `image_model_usage.used` 由实际调用决定。

合同识别：

- 字段列表：`output_contract: ["figures","style_spec","asset_map","verification","summary"]`；
- 包装对象：`required_fields`, `fields`, `required`, `result_fields`，以及 `schema.properties/required`；
- 路径列表：`required_files`, `artifacts`, `expected_outputs`；
- 顶层命名规格（本包日志中称 organizer-local 风格）：
  ```json
  {"series_a": {"type": "path", "required": true, "value": "exports/series_a_unified.svg"},
   "style_guide": {"type": "path", "required": true, "value": "style_guide.json"}}
  ```
- `type: object` 的 `verification/checks/audit` 会在结果内嵌核验对象；`type: object` 的 `style*`/`asset*` 同理嵌配置/映射；`type: path/file/string` 用相对路径。
- 常见字段别名包含 `figures/unified_figures/generated_artifacts`, `unified_svgs/svgs`, `png_previews/previews`, `style_config/style_spec/style_guide/reusable_style_config`, `asset_map/assets_map/asset_mapping/asset_to_stage_mapping`, `verification/checks/audit`。

脚本物化有把握的精确路径，然后校验必需字段存在、基本类型、值非 null、路径非空文件。**没有把握的字段名保持 `null`、记入 `unresolved_required_fields` 和 `contract_report.issues`，`status` 从 `success` 降为 `partial`。** 不允许捏造字段语义或声称全齐。

## 6. 核验读回的真实含义

`verification.json.checks` 每条都有 `id/status/detail`。来源是重新解析最终输出而不是复制报告中的声明：

- `xml_valid`：落盘 SVG 可解析且根是 `<svg>`。
- `unique_ids`：每图 `id` 唯一（插入 symbol 已前缀隔离）。
- `text_content_preserved`：每个外层 `<text>` 的 `itertext()` 多重集，与输入经已授权术语规则后的期望一致。保存时有意不做 mixed-content 缩进，避免在 tspan 间插入空白。
- `scientific_geometry_preserved`：输入中非图标、非展示形状签名的多重集包含于输出；签名含标签、id、`d`/坐标/尺寸/`points`/transform/data-* 等，不含可改的展示属性及 `rx/ry`。图标容器允许替换，新增 symbol 不算科学形状。
- `nodes_and_types_preserved`：重新计算每个节点 id、语义类型、素材标注匹配。
- `type_colours_match_config`：输出实际主填充等于导出的该类型颜色。
- `font_family_unified`：每个 text/tspan 从输出级联求得的字体族等于配置；字体安装/字形覆盖是另外的渲染事项。
- `paints_within_declared_tokens`：渲染叶的显式/计算填充描边均属于声明色或允许的中性前景。
- `asset_instances_match_placements`：每图 `data-asset-instance` 计数与报告 placements 一致。
- `png_valid_nonblank`：PNG 魔数、IHDR、非背景占比；提示近似渲染与 renderer。
- `case_preserve_values_present_in_inputs`：案例 `preserve.value` 在原图文本里确实存在。**这是输入保全核对项，不替代对输出/科学语义的人工审阅。**

## 7. 定向排错

1. **字体/颜色推断错**：打开 `inspection.json.style_detected` 与 `style_config.json.inferred_fields`。把明确参考补进输入 `style.json`（如对象类型→颜色、字体族/层级）后从干净输出目录重跑；不要把导出的错误推断再当 prior。
2. **素材没放上**：查 `style_config.json.assets.by_id` 与 `asset_mapping.json.unused_assets`；确认 `data-asset-id` 与 slug 一致、文件在输入中真实存在。未声明的备用素材不自动乱插。
3. **字体观感不对**：SVG 声明了令牌但运行预览器不一定装有该字体；Pillow 预览会尽量选 Arial/DejaVu/微软雅黑等已装字面，属于预览降级，记录在 `result.json.limitations`。权威 SVG 仍是目标字体声明。
4. **重跑污染**：从不修改的原始输入重新运行 `run`，不要以上一轮 `figures/` 作为新输入。清理旧输出目录可防止合同副本残留，但本工具写出的科学文本/几何/素材实例计数均读回自本次文件。
5. **仅诊断不交付**：`PYTHONDONTWRITEBYTECODE=1` 避免向 Skill 包写 `__pycache__`；不要在输出目录放凭据、二进制测试样图或未脱敏日志。
