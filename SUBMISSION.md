# G01｜系列图的素材与风格统一 · 提交说明

## 好任务：面向什么、为什么值得做

**适用对象与场景。** 同一论文、项目汇报或实验方案中的多张关联科研矢量插图：它们共享流程对象、仪器图标、配色和字体规范，却可能来自 matplotlib、Inkscape 或自写 SVG 导出器，出现同类对象颜色不一致、字体混杂、线宽/圆角漂移、素材重复画法不同等问题。后续新增或替换一张图时，需要继续沿用已经确认的视觉规则。

**典型输入。** `/input/case.json` 与 `task.md`；同目录或 `inputs/series/` 下的一组 `series_*.svg`；参考 `style.json`（配色/字号层级/线宽/圆角/画布）；可选的 `assets_map.json` 与给定 SVG 图标（例如 sample tube、incubator、plate reader）；可选 `terms.csv`；以及动态的 `output_contract`。语义节点可由 `class="node node-<type>"`、`data-node-id`、`data-object-type`、`data-asset-id` 标识。

**期望产出。** 实际统一后的原生可编辑 SVG 与由最终 SVG 栅格化的 PNG 预览；可复用的 `style_config.json`（最终色彩角色、类型→颜色、字体族/字号层级、线宽、圆角、术语规则、复用协议）；逐实例可追溯的 `asset_mapping.json`（素材文件、SHA-256、节点/类型、symbol id、前景、每图计数）；`changes.json`/`verification.json`/`report.md`；以及同时含 `case_id` 并满足当前 `output_contract` 字段/路径/类型的 `result.json`。

**明确不处理。** 不把位图/PDF 自动转成语义可编辑矢量，不把位图塞进 `<image>` 冒充矢量；不创造或改写科学数据、单位、上下标、节点数、连接关系与版式方向；不把双语参考词汇表当作翻译命令；不重写手绘 `path` 的轮廓几何来强改圆角；不从自然语言猜测缺失的指定素材。生图模型仅列为可选的位图插画辅助通道，默认的保真主路是确定性展示层编辑。

**为什么值得做。** 科研图中的字体、颜色与图标并非装饰小事：颜色类别必须可追踪、单位和数值必须能逐字核对、矢量必须可继续编辑。一个能实际执行、输出可机读配置并且**敢于对篡改报失败**的 Skill，比一篇“请保持风格一致”的提示词更能降低整套图的维护成本，也让下一张新增图有明确的继承接口。

## 好作品：Skill 如何设计

**核心构思。** 把风格从“模型记忆的感觉”变成“落盘的令牌与显式映射”，所有图由同一套规则变换，再从最终文件反抽实测值核验。对已有科研 SVG，不调用扩散模型重画整图，而是只编辑展示层；给定图标以隔离的 `defs/symbol` + `use` 绑定到语义节点；最终有效令牌同时供下一次新增/替换复用。

**入口、脚本与参考的分工。**

- `SKILL.md`：有效 `name: series-style-steward` 与触发描述；先 `doctor`/`inspect`、再一键 `run` 的主流程；目标优先/类型同色/字号层级/高对比前景/素材对应等判断规则；逐项读 `verification.json` 与 `result.json` 的修复表；新增/替换的 `--prior-config` 协议；明确边界。
- `scripts/steward.py`：CLI 与运行编排。`inspect` 只读列出文件/令牌；`run` 完成统一、导出、预览、核验和交付；`reuse` 是带已确认配置的同一入口；`verify` 汇总读回状态。合同解析覆盖字段列表、嵌套/包装字段、精确文件路径及顶层 `{field:{type,required,value}}` 风格；对能明确映射的请求复制/物化真实产物，对未知语义字段保留 null 并记 unresolved。
- `scripts/steward_core.py`：Python 标准库 XML/SVG 编辑、CSS 规则/内联/继承/`var()` 读取、sRGB→Lab/对比度/混色、安全写入。保存时不做 mixed-content 缩进，避免改变 `<tspan>` 间文字。
- `scripts/steward_style.py`：把多方言 `style.json` 归一为稳定 IR；素材映射归一；术语解析。显式旧色→新色、对象类型色或分类色板优先；缺项才从图稿共识/中位数推断并写入 `inferred_fields`。双语 `en,zh` 表只存为 glossary；只有明确 `variant/alias→canonical` 才成为替换规则，最长优先、词边界并保护规范词。
- `scripts/steward_unify.py`：为节点、图标、连接线、背景、图例和文字分配语义；锁定同类对象的填充与可读前景，统一文字字体族/角色字号/层级、已有描边宽度、已有 `rect` 圆角；将外部 SVG 内部 id/class/`url(#…)` 前缀隔离并回收到统一高对比前景；逐项记录 changed property 的旧值/新值。修改白名单限于展示属性、已有图标容器和追加的 symbol；科学形状坐标/文本不被重建。
- `scripts/steward_compose.py`：处理“新增/替换图稿只给对象规格、没有现成 SVG”的案例形状。读取 `spec` 的 `objects/nodes`（对象 id、类型、标签、素材、可选副标签/坐标/尺寸）及 `connectors/edges`，生成带 `data-node-id/data-object-type/data-asset-id` 与文本角色类的原生可编辑 SVG，随后进入同一着色、字体、图标嵌入与读回核验管线。它只落实明确列出的对象，不凭空编造科学内容。
- `scripts/steward_png.py`：可选 Pillow 依赖的预览器，2× 超采样，支持输出的矩形/圆角/多边形/曲线近似/文字/渐变首色/`<use>`。它把最终 SVG 渲成实际 PNG；若 Pillow 不可用，错误进入真实状态/限制，不输出伪 PNG。
- `scripts/steward_prompts.py`：从最终样式锁（roles/palette/typography/stroke/objects/canvas 的 SHA-256）与每图真实语义节点生成 `prompts/series_style_brief.md`、逐图 `*.prompt.md`、`prompt_pack.json`，把必保留标签、色值、字体、线宽和禁止项交给平台生图工具。脚本只在有工具时由执行 Agent 另行调用；本地结果如实写 `image_model_usage.used=false`，不伪造生图。
- `scripts/steward_audit.py`：独立读回阶段，不重用修改过程中的断言。核对 XML、id 唯一、外层文本多重集、科学形状非展示属性指纹、节点 id/类型、实际类型填充、最终 text/tspan 字体族、显式色、外部素材实例计数、PNG 魔数/IHDR/非背景占比。
- `references/CONTRACTS_AND_REPAIR.md` 与 `references/IMAGE_MODEL_LANE.md`：输入方言与合同详细说明、诊断含义/修复；生图模型只在纯插画/位图辅助时按真实平台能力使用，默认不重画带精确文本的矢量图，不伪造调用记录。
- `tests/selftest.py`：只在运行时把合成夹具写到临时/指定 scratch 目录，结束后清理；包内不含 png/pdf/docx 等二进制。

**主要步骤。**

1. **只读检查**：确认案例 id、图稿清单、参考字段、素材清单/映射、术语模式与合同；保护测量值、计数、单位与节点身份。
2. **冻结原图**：任何修改前记录原始文本、科学形状签名、节点 id/类型与输入哈希。
3. **锁定令牌**：解析参考；无类型的显式映射时按首次出现顺序赋分类色；显式 old→new 或类型映射覆盖推断。角色色和 typography 层级按实际参考/共识抽出。
4. **按语义变换**：节点主形按 `object_type` 同色；文本按角色层级换族/字号/可读色；连接线、图例、背景、已有描边/圆角对应令牌；保留 `fill="none"`、tspan 与 data 属性。
5. **素材复用**：每个素材建独立前缀 `<symbol>`；每个有指定的节点在原图标容器中放一个 `<use data-asset-ref=…>`；两图同一素材得到同一几何绘制、每个实例有哈希与映射行。
6. **导出并重新打开核验**：实际写 SVG/PNG/JSON，读回文件计算核验，不在内存里自证。
7. **按合同交付**：物化指定的 `exports/…`、预览、style guide、映射副本；组装 `result.json`，状态来自核验而不是手工硬写成功。

**复用到新案例。** `run/reuse --prior-config old/style_config.json --prior-assets-map old/asset_mapping.json`。已确认的 `objects.types`、`palette`、`roles`、字体/层级、线宽、素材登记和术语规则带入新运行并优先于冲突的新输入样式；新图稿自身的科学内容/节点照常保留，只套用视觉规则。若新图只使用旧清单的部分素材，未用的备用素材如实列 `unused_assets` 并给 warn，不假称已放上。

## 好效果：实际验证、限制与诚实结论

**公开材料核查。** 通过 Playground CLI 拉取题目 `challenge-c6011c12`；锁定数据集经 SHA-256 核对为声明的 `02b6df1c…dc58`，共 5 个小 JSON：`public-manifest.json` 与 `01-01..01-04` 四份 `input_manifest.json`（每份 264–411 字节）。清单只列运行时输入文件名/轮次等，不含原始图稿、参考 `style.json`、素材本体或真实 `output_contract`；因此没有声称在官方隐藏案例上跑过，也没有引用他人或虚构的排行榜/基准分数。

**实际做过的本地验证。** 在 Windows、Python 3.12.14、Pillow 12.3.0 上执行 `PYTHONDONTWRITEBYTECODE=1 python tests/selftest.py`，最终一次输出 `SELFTEST PASS errors=0`。七个自建合成样例形状对照公开清单与任务书声明的“增补/替换”范围设计，原图均由自测脚本运行时生成（不是官方素材，也不是对官方答案的复制）：

| 自建样例 | 实际输入/压力点 | 实际核验结果 |
|---|---|---:|
| two-figures（2 图） | 2 图；CSS/Inkscape 型与 matplotlib `defs/use/matrix` 型混搭；输入 6 类字体/字号、2.4 线宽与不同填充需收敛；无外部素材映射，应保留并重染原内联图标而非虚报素材 | `success`；22 项读回通过、0 失败；类型 `sample`、`device` 得锁定分类色；65 条断言之一部分；提示词包与样式锁哈希一致且真实标注未调用模型 |
| three-figures（3 图） | 增加第三张 `<tspan>` 多行图与第三类 `reagent`；外层标签 15→11、子标签 8→9 的层级、颜色第三槽 | `success`；32 项通过、0 失败；三类型映射为给定调色板前三色，text/tspan 字体族统一 |
| assets-contract（2 图+3 素材） | `<tspan>` 图与 matplotlib 图；3 个给定素材 SVG 加入节点；合同为顶层命名 `type:path/object, value:…` 路径，要求指定 exports/previews/style_guide/asset map | `success`；22 项通过、0 失败；5 个节点各一个实例，3 素材全用，5 条 placement 有 SHA-256；6 个精确目标路径存在非空；对象型 verification 正确嵌入 |
| glossary（2 图+双语表） | `terms.csv` 为 `en,zh` 的 Incubator/Plate reader/Sample 参考词汇 | `success`；21 项通过、0 失败；解析为 `reference_glossary`、rules=0；输出保留原英文标签，未乱翻译 |
| explicit-terms（2 图+别名） | `variant,canonical` 含 Leucocyte→leukocyte、Tumour→tumor；标签含待规范别名，id/data-label 同时含原拼写 | `success`；21 项通过、0 失败；可见文本更新为规范词，原 id/`data-asset-id`、`data-label` 不被破坏，几何/节点计数不变 |
| reuse-prior（新增单图） | 新图为 `<tspan>` 型并用冲突的红色/绿色、Courier New 的恶意“新 style”；携带上轮确认配置与映射运行，只请求 sample_tube/incubator | `success`；11 通过、1 预期 warn、0 失败；仍继承已确认蓝/青类型色与 DejaVu Sans；新图正确嵌入给定图标；未用备用 plate_reader 列 `unused_assets` 并 warn，不假报已放置 |
| compose-from-spec（仅规格新增图） | 两张现有 SVG + 一个只有 JSON 对象规格的 `fig_d`（含 sample/device 对象、三枚给定素材、两条连接）；合同额外要求 `status` 为枚举 `ok/partial/needs_review` | `success`；32 项读回通过、0 失败；新图落盘 SVG+PNG，含三个语义节点、三枚 `<use>` 素材、两条连接；映射新增 3 行共 8 行；`result.json.status` 按枚举写 `ok` 而非硬编码词 |

以上 7 次 `run` 共执行 161 条读回检查记录（22+32+22+21+21+11+32），失败 0，其中 1 条为明确预留备用素材的 warn；自测脚本 65 条显式断言全部通过。另实际查看了生成的 760×420 PNG 预览：节点色块、标题/标签、三枚回收后的白色图标（试管、培养箱、酶标仪）与图例可见，非空白；还用公开同题实践构造的 2 图演示输入（不是官方数据）跑过一次端到端：`success`、22 通过、0 失败、3 素材均放置。该演示也帮助发现并修复了“新增 symbol 不应被误当普通图元二次染色”的实现缺陷。

**这些验证能说明什么。** 说明脚本在本机实际完成了多种常见 SVG 导出写法下的展示统一、对外部素材的实际复用（真正插入 symbol/use 与对应映射哈希）、对显式术语规则的精确文本改写、对参考词汇表的克制、对新增图继承旧令牌，并能从落盘 XML/PNG 读回所宣称的结构；合同适配不只是文档模板。

**仍会失败/有限制的情况。**

1. 没有官方原始材料，也未在评测容器的 `/skills/weekly-skill` 挂载环境实跑；因此不声明隐藏测试通过率或线上得分。平台若采用完全不同的 `case.json`/`output_contract` 方言，可能进入 `partial` 并列 `unresolved_required_fields`，需要按实际题面补齐语义。
2. PNG 是 Pillow 近似预览：支持常见 rect/circle/path 曲线近似/text/use 等，预览字体会按本机可用字面回退；不等同于浏览器渲染，也不验证每个字是否缺字形。
3. 统一算法假设节点有可识别语义标记（`data-object-type`、`node-<type>` 类等）或对象类型可由资产/旧色识别；没有节点结构、任意手绘图元或仅自然语言描述的输入不能保证正确分类。不会为 `path` 手绘圆角写回新半径，不为任意滤镜/渐变/复杂掩码提供像素级重绘。
4. 显式术语规则只按字面/边界替换，不处理跨多个 `<tspan>` 拆分的词、形态学屈折变化或需要领域判断的新缩写；双语表有意不改图，以免改变科学原文。
5. 核验的是 XML 语义保留、展示令牌一致、映射计数与 PNG 结构；“审阅者是否认为图足够美观/科学含义正确”仍需领域人员。它不充当数字签名或统计显著性的证明。
6. 可选生图模型协议未在本地实际请求，不能声称完成过生成式新插画；本作品的真实效果仅指上面执行过的确定性路径与合成证据。
