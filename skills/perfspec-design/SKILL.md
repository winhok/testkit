---
name: perfspec-design
license: MIT
description: 性能测试设计一体化工作流（需求分析、工具无关测试计划与原生压测资产生成/适配）：复用 TestSpec/SLO 梳理目标与缺口、制定 JMeter/Locust/k6 负载模型与 SLA 计划，并生成或改造原生 JMX/Python/k6 脚本及数据清理资产。仅本地设计与生成，不执行压测或造数请求；运行与结果评估使用 perfspec-run，仅 OpenAPI 转 JMX 骨架也可直接用 api-test-automation。
---

# PerfSpec：性能设计（分析 + 计划 + 资产生成）

纯本地阶段：将业务性能目标转成可追溯计划与可审查原生资产，**不运行压测、不发网络请求、不实际写库或调用造数 API**。

读取 [生命周期与来源规则](../_perfspec-shared/references/lifecycle.md) 与 [需求与计划契约](../_perfspec-shared/references/plan-contract.md)。按所选工具只读对应参考：[JMeter](../_perfspec-shared/references/jmeter.md)、[Locust](../_perfspec-shared/references/locust.md) 或 [k6](../_perfspec-shared/references/k6.md)。

## Phase 1：需求分析（`analysis.md` + `requirements.json`）

1. 复用已确认的范围、环境、业务规则与 SLO，记录来源摘要；区分当前需求、生产观测、历史报告和建议，不把历史阈值自动升级为当前标准。
2. 明确问题类型（可靠性、容量上限、突增恢复、稳定性或回退），用完整业务旅程定义场景（角色、鉴权、请求顺序、关联、成功 oracle 与副作用）。
3. 明确负载单位（并发用户 / 业务迭代到达率 / 请求速率）及指标口径（请求 vs 旅程、窗口、失败样本是否计入）；**未知阈值保留 `unknown`，不得发明默认 SLA**。
4. 只询问会改变计划或结论的缺口；有 blocker 时只输出 draft，禁止包装成可执行计划。

## Phase 2：测试计划（`plan.json` + `plan.md`）

1. 分离业务逻辑与负载 profile（smoke/average/stress/spike/soak/breakpoint 按需选取）。
2. 明确 `closed`（并发用户）或 `open`（迭代到达率）模型，分开 `ramp`、`warmup`、`measurement` 与 `cooldown`；不把爬坡总时长冒充稳态持续时间。
3. 为每场景定义 oracle、稳定标签、判定阈值、最少样本/最短测量时间及基线可比条件。
4. 核对原生工具能力（`supported`/`conditional`/`unsupported`/`unknown`），不支持的特性不得静默降级。
5. 设计数据隔离、唯一性、消耗余量与清理策略；规划中止条件与压测机监控。`ready` 只表示决策已定，不表示脚本已验证或环境可访问。

## Phase 3：原生资产生成/适配（`assets/<runner>/` + `asset-manifest.json`）

1. 核对 `plan` 为 `ready` 与源内容一致；改造已有 JMX/locustfile/k6 脚本时保留用户修改，做最小适配。
2. 映射场景、oracle、变量提取与阈值；缺少状态码/关联字段/认证时报告 blocker，不默认 200 或降级为无鉴权。
3. 分离环境参数与秘密（token/password 仅通过环境变量/受控秘密注入）；数据准备与清理脚本仅限定本次可识别实体。
4. 写入 `asset-manifest.json`（含 `schema_version`、`spec_id`、`plan_sha256`、`runner`、输入/输出 SHA-256、场景映射、warnings、validation）。
5. 仅做与任务相称的静态校验（XML/语法解析）；smoke 缩减负载作为独立 profile，不覆盖正式 profile。

## 输出与边界

工作区位于目标项目 `perfspec/<spec-id>/`，不改 TestSpec context、TestLib、产品需求或冻结运行。仅 OpenAPI 工具导出也可使用 `api-test-automation`（`generate_artifacts.py`）。实际造数、压测执行与结果评估交由 `perfspec-run`。
