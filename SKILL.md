---
name: series-style-steward
description: Reuse approved assets and lock palette, typography, stroke, icon and geometry tokens across scientific SVG figure series. Use for multi-figure style harmonisation, newly added or replacement figures, vector asset-to-object mapping, and auditable delivery of editable SVGs, PNG previews, reusable style/asset configurations and contract-compliant result.json.
---

# SciSeries Steward — 科研系列图的素材与风格统一

把“保持一系列图看起来像同一套”从口头要求变成**可执行的展示层变换 + 可读回的核验**。默认主路直接编辑原生 SVG 的展示属性：科学文本、数值、单位、上下标、节点数、连接关系、坐标与版式方向都不重画。素材通过隔离的 `<defs><symbol>` 与 `<use data-asset-ref>` 复用；PNG 是从最终 SVG 实际生成的预览。若案例以对象规格 JSON 要求新增图稿（只有 `spec`、没有现成 SVG），脚本会先按同一语义标注和给定对象生成新图，再套用已确认的配色、字体与素材规则。

脚本根目录是**本文件所在目录**。平台运行时通常为 `/skills/weekly-skill`；以下 `$SK` 代表它。核心只需 Python 3.9+ 标准库；PNG 预览需要 Pillow（代码内延迟导入，缺失时不会伪造预览）。

## 0. 先确认环境与输入，不靠猜

```bash
export PYTHONDONTWRITEBYTECODE=1
SK=/skills/weekly-skill
python3 "$SK/scripts/steward.py" doctor
python3 "$SK/scripts/steward.py" inspect \
  --input /input --case /input/case.json --out /app/work/inspection.json
```

`inspect` 只读。先读 `/input/task.md`、`/input/case.json` 和检查结果，锁定：

1. **案例身份与交付合同**：`case_id`；`figures`、`style_spec`/`style_config`、`asset_map`、`verification`、`summary` 等必交字段；合同中的路径、对象、数组、枚举与文件位置。合同与默认别名冲突时以实际案例为准。
2. **图稿与参考**：每个图的基名、画布、节点组、字体/颜色现状。`style.json` 是目标，不是要修改的输入。
3. **对象类型与素材**：节点组通常形如 `<g class="node node-<type>" data-node-id="..." data-object-type="..." data-asset-id="...">`。`data-object-type`、`data-node-id`、`data-asset-id` 是稳定身份，不覆盖。`assets_map.json` 的“文件→素材 id”与案例 `asset_count` 分别记录。
   `figures` / `add_figures` / `new_figures` 的某项若只有 `spec`（JSON 文件或内联对象）没有 SVG 源，规格可列 `objects/nodes` 的 `node_id/object_type/label/asset_id/sublabel` 与可选 `connectors`；`steward_compose.py` 生成带相同 `data-*` 标注的新 SVG，随后仍走同一令牌与读回核验。
4. **术语表语义**：只有当列名明确为 `variant/alias/deprecated/... → canonical/target/preferred/...` 时才做文字规范化。`en,zh[,object_type]` 双语表是参考词汇，**不自动翻译图中的科学标签**。
5. **保护内容**：`case.json` 的 `preserve`、图内测量值/计数/单位、上下标、图注和节点数量。无法从输入确定的新颜色/科学含义不得发明。

## 1. 一键统一、出图、读回并交付

```bash
python3 "$SK/scripts/steward.py" run \
  --input /input --out /app/output --work /app/work --case /input/case.json
```

`run` 顺序执行：

| 阶段 | 脚本 | 实际动作 |
|---|---|---|
| 解析参考 | `steward_style.py` | 读取扁平/嵌套 `style.json`：`palette.colors|categorical`、对象类型→颜色、字体族与字号层级、线宽、圆角、画布。缺项才从给定图稿共识补全，并写入 `inferred_fields`。 |
| 冻结与原图 | `steward_unify.py`, `steward_compose.py` | 现有 SVG 在改动前记录节点身份、文本和科学几何指纹；仅有对象 `spec` 的新图按规格中的对象/类型/标签/素材/坐标/连线生成带 `data-*` 的原生图稿后进入同一管线。对象类型按**显式类型映射 → 显式 old→new `color_map` → 调色板顺序**分配；没有显式分类色板时才学习输入共识。 |
| 术语（条件） | `TermRewriter` | 仅显式别名→规范词；最长优先、ASCII 词边界、保护已经是规范词的文本。仅改文本节点，不碰 id、class、`data-label`。 |
| 素材（有映射时） | `steward_unify.py` | 读取给定 SVG 的几何；每个输出图自包含 `<symbol id="stwd-asset-…">`，内部 id/class/`url(#…)` 加前缀防碰撞；在该节点的图标容器放一个 `<use data-asset-ref="…">`。按底色选统一的高对比前景（中深色底用白图标，浅色底用深色）。 |
| 统一展层 | `steward_unify.py` | 只对白名单展示属性写属性值及内联声明以压过普通 CSS：背景、节点主形填充、已有描边颜色/线宽、已有 `rect` 圆角、文字字体族/字号层级/文字色、高对比节点前景、连接线描边与宽度、图例色块。`fill="none"` 保留。 |
| 导出与预览 | `steward.py`, `steward_png.py`, `steward_prompts.py` | 写原生可编辑 SVG、Pillow 2× 超采样 PNG（含定位 tspan、可选箭头三角形近似）、`style_config.json`、`asset_mapping.json`、`changes.json`、`verification.json`、`report.md`、`result.json`、`prompts/` 风格锁定提示词包；按案例合同物化指定路径。 |
| 读回核验 | `steward_audit.py` | 重新打开落盘文件，核验 XML、ID 唯一、文本多重集、几何指纹、节点/类型、实际类型填充、字体、声明色词表、素材实例和 PNG 结构。 |

**首选直接运行一条命令**，不要先把同一工作拆成多轮重复请求。命令打印简明运行 JSON；退出码 `0` 包含 `success` 或如实降级的 `partial`，`2` 表示核验失败，`1` 表示输入/运行异常。必须读取 `status`、`verification`、`contract`、`warnings`，不能只看退出码。

## 2. 判定规则与默认锁定值

- **目标优先**：参考 `style.json` 明确的色/字/线宽/圆角优先；目标没写的字体色、次要文字色、描边色从输入共识推断并明确标记。参考本身矛盾时，让全部输出收敛到同一目标，而不是保留某一张的偏差。
- **对象类型同色**：相同 `data-object-type` 在所有图中使用同一填充；不同图出现新类型时，若未给显式类型色，则按整组首次出现顺序取下一枚 `categorical` 色。类别多于色板槽位时用确定性 tint/shade 扩展，记录在 `objects.types`。
- **层级而不是一刀切**：图题/面板号/节点标签/图注有独立字号。`tspan` 相对外层显著更小的副标签映射到 caption 级，强调下标不压坏化学式。不要合并、重写或重新拼装 `<tspan>` 文本。
- **可读性**：节点文字/图标按目标填充自动选高对比前景；所有图用同一算法。白色是允许的 on-node 前景，记录在 `style_config.json` 的角色中。
- **素材一一对应**：每个声明且实际有目标的节点得到一个实例。`asset_mapping.json` 的 `rows` 给逐实例 `node_id/object_type/asset_id/source_sha256/foreground`；`bindings` 给每图计数和 `status`；`unused_assets` 如实列出备用素材。
- **配色不靠猜的例外**：无显式分类色板且没有节点类型可学时保留输入主色；非节点彩色装饰按已学 old→target 或 Lab 最近目标收敛；中性背景/墨色单独处理。所有实际改动进入 `changes.json`。
- **不把“有 PNG”当像素级通过**：PNG 验证签名、IHDR、尺寸、非背景占比，报告也会声明它是近似预览。SVG 才是权威交付。

## 3. 读取结果、修复与状态

`run` 后按这个顺序读：

```bash
python3 "$SK/scripts/steward.py" verify --verification /app/output/verification.json
python3 -m json.tool /app/output/result.json
```

常见信号及处理：

| 信号 | 含义与处理 |
|---|---|
| `status: success`（或合同枚举要求的 `ok`/`completed`），`fail: 0` | SVG、PNG、配置与当前可解析合同齐备。`result.json.status` 按合同枚举映射，运行日志保留内部状态。仍需领域人员确认科学含义与预览字体观感。 |
| `status: partial` + `unresolved_required_fields` | 合同出现不认识的字段名/结构。读原合同的 `value/type/description`；只有语义无歧义时才在 `result.json` 补齐并重新校验，无法确定就如实保留。不得伪造分数、验证或结果。 |
| `text_content_preserved` fail | 输出可见文本与原图不同。检查是否误用了不明确的术语表或原始输入编码异常；不要关闭该检查来“通过”。明确别名映射应以 `style_config.json` 的 `terms` 字段为准。 |
| `scientific_geometry_preserved` fail | 科学形状的非展示属性发生变化，属阻断缺陷。由 `changes.json` 定位；不要交付宣称已统一成功的版本。 |
| `paints_within_declared_tokens` fail | 图中有未纳入目标的彩色装饰、嵌入素材或特殊绘制。读 `detail` 的颜色与对象，补全参考或保留为 `partial`，不要假报合规。 |
| `asset_instances_match_placements` / 缺失素材 | 节点 `data-asset-id` 与映射/清单不一致。修正映射（输入侧）或明确缺失，不静默换素材、不虚增数量。 |
| `png_valid_nonblank` warn，`previews: missing` | Pillow 缺失或渲染异常。`result.json.uncertainty` 会写原因，状态为 `partial`；在可渲染环境重跑。 |
| `all_supplied_assets_used` warn | 清单里有备用素材未被本图使用。不是硬伤；检查这是否符合案例明确数量要求。 |

若 `case.json` 的 `output_contract` 给的是自定义固定路径（例如 `series_a_unified.svg`、`exports/series_b.png`、`style_guide.json`、`reuse/assets_map_copy.json`），脚本会优先物化这些精确路径并让结果字段指向它们。若 `required_files` 指向完全无法识别的业务文件，保持缺失并记录，不能放占位假文件。示例见 [CONTRACTS_AND_REPAIR.md](references/CONTRACTS_AND_REPAIR.md)。

## 4. 新增或替换图稿时沿用已确认规则

把上次的 `style_config.json`（已确认的颜色/字体/字号/描边/类型映射/素材哈希/术语规则）和 `asset_mapping.json` 传入新运行：

```bash
python3 "$SK/scripts/steward.py" run \
  --input /new-input --out /new-output --work /new-work \
  --prior-config /old-output/style_config.json \
  --prior-assets-map /old-output/asset_mapping.json
```

`reuse` 是同一入口的别名，`--prior-config` 必填：

```bash
python3 "$SK/scripts/steward.py" reuse --input /new-input --out /new-output --work /new-work \
  --prior-config /old-output/style_config.json \
  --prior-assets-map /old-output/asset_mapping.json
```

复用约束：

1. 已确认配置的参数优先于新输入中的冲突值；真实新图稿若改变科学内容/节点数，应保留新内容、只沿用视觉令牌。
2. 新节点沿用稳定的 `data-object-type`（旧类型）即可继承颜色/文字/圆角；新的类型才用下一槽或需在案例明确配置。保留素材 id 可复用同一几何图标；新的图标没有旧哈希时脚本只据当前 `assets_map.json` 建新登记。
3. 只新增/替换图中使用的素材会进入新 `asset_mapping.json.rows`；旧清单中没用到的备用图标保留在 `available`/`unused_assets` 并记 warn，不假冒已放置。
4. 每次新增或替换后都重新跑核验；配置可复现只证明令牌一致，不证明新图科学正确。
5. 若新增/替换图稿只给对象规格，`figures` 项写 `{"figure_id":"fig_d","spec":"specs/fig_d.json"}`（或直接放内联 `spec`）。规格里的 `objects/nodes` 每项至少含 `node_id/object_type/label`，可选 `asset_id/sublabel/x/y/width/height`；可给 `connectors` 的 `from/to`。脚本按确认的画布/字体/圆角/类型色生成并核验；它不负责从自然语言补造未列出的科学对象。

## 5. 何时使用生图模型

**默认不调用扩散重绘。** 含精确文字、化学式、上下标、测量值和拓扑的 SVG 若整图交给生图模型，很容易悄悄改字或改节点；确定性原生 DOM 路线更可核验。对于纯插画/照片底图或必须从文字描述新画位图的场景，才按 [IMAGE_MODEL_LANE.md](references/IMAGE_MODEL_LANE.md) 的可选协议调用平台实际可用的生图模型；本包不自带凭据或联网图像客户端，也不声称在本地执行过生图请求。生图产物若出现在输出中，须在结果里如实标明使用了模型及其来源。

`run` 已自动导出 `prompts/series_style_brief.md`、`prompts/<figure>.prompt.md` 与 `prompts/prompt_pack.json`，其中颜色角色、类型色、字体层级、线宽、圆角、必保留标签及 `style_lock_sha256` 均来自当前落盘结果。若执行 Agent 的宿主确实暴露生图工具且任务需要位图插画，可把对应 `positive`/`negative` 与参考文件交给该工具，将候选写到 `/app/work/generated/` 后人工/脚本复核；不存在工具或纯矢量任务就跳过，`result.json.image_model_usage.used` 保持 `false`。

## 6. 明确不处理的情况

- 不把 PNG/JPEG/PDF 自动变成语义 SVG；不把嵌入的位图包进 `<image>` 冒充可编辑矢量。
- 不从自然语言创造研究对象、科学数据、实验结论或新连接；不额外翻译未获明确别名映射的科学标签。
- 不重写用 `<path>` 手绘的圆角轮廓来强改几何半径；圆角令牌只作用于已有 `rect` 的展示属性，其他形状保持原几何。
- 不保证任意不常见的 SVG 导出器、滤镜、渐变网格、TextPath 或脚本生成图的语义识别质量；看见 `partial`/fail/未解析字段就如实说明。
- 不证明本机已安装字体能覆盖每个字形；不把自建合成样例结果当作隐藏案例或平台分数。

更细的字段映射、输入方言和排错见 [CONTRACTS_AND_REPAIR.md](references/CONTRACTS_AND_REPAIR.md)。可编辑性/复用的实测说明见根目录 `SUBMISSION.md`。
