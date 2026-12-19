# 可选生图模型通道：只画不承担科学事实重写

## 路由规则

1. **有可解析、结构标识清楚的 SVG，且要保文字/数值/上下标/拓扑** → 用 `steward.py run` 的确定性 DOM 路线。不把整张图交给扩散模型重绘，不声称生图模型使用了某配置。
2. **请求只是 PNG 预览** → 用 `steward_png.py` 对最终 SVG 做真实栅格化，不用重新生成另一幅“相似图”冒充原图预览。
3. **纯插画/纹理底图、无文字且允许位图重绘，或明确要求新绘一个说明性位图** → 可走本通道。它在本包开发机上**没有实际调用**，需要运行平台已有生图工具；不得在 `result.json` 写“已调用”或模型名，除非确有其事。
4. **缺关键科学对象、样本数值或映射关系** → 不用模型补全科学事实，标为未解决。

## 从已确认配置生成风格锁

先有 `style_config.json`，再把其中字段逐项复制成提示词，不让模型自由发挥。通用模板：

```text
Create only the requested [ILLUSTRATION ROLE] as a clean scientific illustration.
Subject and all visible text: [EXACT SUBJECT AND TEXT FROM THE AUTHORITATIVE CASE; KEEP UNITS AND CASES]
Visual continuity lock (values copied from style_config.json):
- canvas/aspect: [canvas.width] × [canvas.height], background [palette.background]
- palette: [palette.categorical], plus text [roles.text], muted [roles.muted], outline [roles.node_stroke], connector [roles.connector]
- typography: [typography.font_family]; sizes [typography.levels]
- outline weights: node [stroke.node_width], connector [stroke.connector_width]; corner radius [objects.radius]
- icon style: flat line/solid scientific pictograms, same geometric vocabulary as the supplied assets; use foreground [on-node foreground from asset_mapping.json] on that fill
Composition: preserve supplied layout, node count and orientation; no extra labels, no removed qualifiers, no new data, no decorative gradients/shadows/3D.
Output: [REQUESTED PNG OR ILLUSTRATIVE LAYER ONLY]; transparent rgba only where requested.
```

此处方括号是待由真实输入填充的占位符，不是交付值。若同时提供参考图/已批准素材，把它们作为图像参考输入；不要另行描述一个近似但不同的参考。

## 合并与验收

1. 生成物保存在 `/app/work/generated/`，先视为**未批准候选**，不直接覆盖原生 SVG 或已确认素材。
2. 需要嵌入排版时，仅将其放在明确允许的位图插画图层；文本、箭头、坐标轴、节点框仍由矢量层保留。不得把栅格图包装成 `<image>` 写入名为“editable unified SVG”的图稿冒充矢量。
3. 对合成候选做视觉回读：逐项核对对象与数量、颜色角色、字体族/层级、方向/版式、精确科学文本。用 OCR 或模型仅辅助定位，不能以模型的自我描述代替人工/脚本检查。
4. 任何不一致先重试局部区域或记录限制；只能声称实际完成且核验的部分。`result.json.image_model_usage` 若平台要求，应如实为 `{used: true, model: 实际值, mode: ..., requests: [...]}`；未用则为 `{used: false, mode: "deterministic-svg-dom", protocol: "..."}`。

## 为什么默认路线不调用扩散模型

科研系列图的首要要求是准确与可复用，而不是单张图更像海报。原生 SVG 的属性修改可以保留每个字符、每个 `tspan`、每个节点及 transform，并把色/字/线宽/图标规则导出为下轮可读的 JSON；扩散模型不能给出这种确定性保证。因此，本 Skill 将生图模型限定为明确的辅助位图通道，而不是默认“整图重画器”。
