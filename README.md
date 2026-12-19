# SciSeries Steward · G01 系列图的素材与风格统一

面向科研 SVG 系列图的**可复用、可审计风格统一 Skill**：先锁定参考令牌与对象语义，再只改展示层、复用给定矢量素材、读回检查，最后导出原生可编辑图稿与下轮可用的配置。

## 交付物导航

| 路径 | 作用 |
|---|---|
| [SKILL.md](SKILL.md) | 平台读取的入口：触发描述、步骤、判断规则、失败处理、新增图复用 |
| [SUBMISSION.md](SUBMISSION.md) | 评审说明：好任务 / 好作品 / 好效果（只写实际做过的验证） |
| [scripts/steward.py](scripts/steward.py) | 统一 CLI：`doctor`, `inspect`, `run`, `reuse`, `verify`、合同物化与结果组装 |
| [scripts/steward_core.py](scripts/steward_core.py) | 无第三方依赖的 SVG/XML、CSS 级联读取、颜色计算、安全 I/O |
| [scripts/steward_style.py](scripts/steward_style.py) | 多方言参考令牌解析、素材映射、术语表语义、别名改写 |
| [scripts/steward_unify.py](scripts/steward_unify.py) | 语义角色、配色/字体/描边统一、隔离 `<symbol>` 图标复用、变更日志 |
| [scripts/steward_compose.py](scripts/steward_compose.py) | 仅有对象规格 JSON 的新增图稿合成：生成带 `data-node-id/data-object-type/data-asset-id` 标注的原生 SVG，再交给统一管线套用已确认规则 |
| [scripts/steward_png.py](scripts/steward_png.py) | 可选 Pillow 预览，2× 超采样，支持本包输出的矩形/路径/圆/文字/`use` |
| [scripts/steward_prompts.py](scripts/steward_prompts.py) | 从最终样式锁与语义节点生成 `prompts/` 提示词包，供平台确有生图工具时使用；不声称已调用 |
| [scripts/steward_audit.py](scripts/steward_audit.py) | 重新读取落盘文件的结构、内容、令牌、素材与 PNG 核验 |
| [tests/selftest.py](tests/selftest.py) | 原创合成夹具回归；运行时才生成图稿/PNG，结束后清理 |
| [references/CONTRACTS_AND_REPAIR.md](references/CONTRACTS_AND_REPAIR.md) | 方言、输出合同、核验字段与定向排错 |
| [references/IMAGE_MODEL_LANE.md](references/IMAGE_MODEL_LANE.md) | 明确限定为可选辅助位图的生图模型协议；核心矢量路线无需模型重绘 |
| [GITHUB_URL.txt](GITHUB_URL.txt) | 本题公开仓库入口 |

## 工作方式

平台把包挂到 `/skills/weekly-skill`，输入在 `/input`，结果写到 `/app/output`：

```bash
export PYTHONDONTWRITEBYTECODE=1
SK=/skills/weekly-skill
python3 "$SK/scripts/steward.py" inspect --input /input --out /app/work/inspection.json
python3 "$SK/scripts/steward.py" run --input /input --out /app/output --work /app/work
python3 "$SK/scripts/steward.py" verify --verification /app/output/verification.json
```

新增或替换图稿沿用旧配置：

```bash
python3 "$SK/scripts/steward.py" reuse --input /new-input --out /new-output --work /new-work \
  --prior-config /old-output/style_config.json \
  --prior-assets-map /old-output/asset_mapping.json
```

## 为什么是原生 SVG 展示层而不是扩散整图重绘

对含精确文字、单位、上下标、定量值和拓扑的 SVG，整图重生成风险最高的是“看起来差不多但科学内容变了”。本作品直接处理 XML DOM：文本、tspan、坐标、transform、科学形状 id 与 `data-*` 不重建；只改白名单展示属性。统一后的每图仍是可编辑矢量，素材为真实 `<symbol>/<use>`，不是把 PNG 嵌进 SVG。Pillow 预览器只负责把最终 SVG 栅格化成 QA 图，并明确标注近似性。

## 实际自测环境与结果

开发机：Windows、Python 3.12.14、Pillow 12.3.0；核心样式与核验只依赖标准库，Pillow 为实际生成 PNG 的可选依赖。

最终一次执行：

```text
PYTHONDONTWRITEBYTECODE=1 python tests/selftest.py
SELFTEST PASS errors=0
```

自建合成夹具的 7 次端到端运行均得到内部 `status=success`、`contract.ok=true`、核验失败数 0；65 条显式断言全过。各次读回检查：2 图 22 项通过；3 图 32 项通过；带 3 个给定素材及固定路径合同 22 项通过；双语参考术语表 21 项；显式别名规范化 21 项；新增图带冲突新样式仍继承旧令牌 11 项通过 + 1 项“备用素材未使用”预期 warn；仅有对象规格的新增图合成且复用旧令牌 32 项通过。详见 [SUBMISSION.md](SUBMISSION.md) 与仓库内自测代码；这些数字是自建样例，不是官方隐藏案例或平台排行榜分数。

## 已知边界

- 公开数据只提供四份输入清单，无官方原始 SVG/素材可供本地评测。
- PNG 预览是 Pillow 对当前 SVG 子集的近似栅格化，不声称与浏览器无差异；SVG 权威。
- 手绘 `<path>` 的轮廓几何不改；不会把位图/PDF 变成语义矢量，不从自然语言创造科学结论，不自动翻译双语参考标签。
- 字体族/字号写入输出并读回；字体是否安装、实际字形覆盖与最细排版仍须人眼在目标渲染器确认。
- 生图模型协议只写在参考文档中；本地没有发起模型请求，未声称做过生成式重绘。
