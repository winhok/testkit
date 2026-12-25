---
name: perfspec-run
license: MIT
description: 执行已授权的 JMeter、Locust 或 k6 性能测试，或只读评估已有性能执行证据。覆盖就绪检查、隔离造数、小负载验证、正式负载、监控中止、清理与证据记录，以及对已有原始结果的测量有效性、负载达成、功能与 SLA 判定和基线比较。只写计划或生成脚本走 perfspec-design。
---

# PerfSpec：性能执行与结果评估

支持两种边界清晰的工作模式：**Run（已授权压测执行）** 与 **Evaluate（只读评估已有证据）**。

读取 [执行与验收交接](../_perfspec-shared/references/execution.md)、[结果与比较契约](../_perfspec-shared/references/result-contract.md) 与 [共享执行契约](../_test-run-shared/references/execution-contract.md)。按工具只读 [JMeter](../_perfspec-shared/references/jmeter.md)、[Locust](../_perfspec-shared/references/locust.md) 或 [k6](../_perfspec-shared/references/k6.md)。

## 模式 A：压测执行（Run）

1. **授权与就绪核对**：核对 `plan`、`asset-manifest.json`、脚本/数据及实际 target URL、build、环境与角色。将工具可用性与操作授权分开检查；**GET 压测同样产生负载，不能把 read 权限解释为任意压力许可**。
2. **隔离数据准备**：按已授权 seed 方案先冻结到独立 local 运行，逐步登记本次实体与失败副作用；保存 `preparation.json`，部分失败不盲目重放。
3. **小负载验证（Smoke）**：在独立运行目录先冻结输入与必测 checks，验证业务成功、动态关联与清理；不覆盖正式证据。
4. **正式负载执行**：在新的 `test-runs/<run-id>/` 冻结正式 profile 全部必测 checks（含 blocked 项）与输入摘要，采集起止时间、版本、目标身份、原始结果、压测机与后端监控信号。
5. **中止与清理**：达中止条件时优雅停止并记录未完成旅程；中断恢复不自动重放写操作；仅清理本次可识别数据/会话/进程。**cleanup required 的失败或 unknown 阻止通过**。
6. 输出 `execution.json`、原始结果与脱敏日志；收集失败/blocked/aborted 同样如实记录，不造伪 JTL。

## 模式 B：只读结果评估（Evaluate / report-only）

只分析已有证据时**不重新发压、不降低阈值、不自动修改计划**。

1. 校验原始证据、输入摘要、目标与时间窗口；只有历史报告时标为 `report-only`，不补造执行前 freeze 或部署身份。
2. 按冻结场景全集映射稳定标签，显式列漏测、未映射与中断；不把 transaction 父样本与请求子样本重复统计。
3. 分别计算 `execution_validity`、`load_status`、`functional_status`、`sla_status` 与 `verdict`。工具退出 0 不证明 SLA 或清理完成。
4. 分开预热/爬坡/稳态测量窗口，区分 HTTP 耗时/TTFB/业务旅程时间；缺失数据保留 `null`/`unknown`。**严禁对多个 worker 或标签的 P95 求平均冒充整体 P95**。
5. 基线比较先核对可比条件（场景、profile、数据类别、配置、环境、口径）；事后改阈值不能洗绿原运行。
6. 监控诊断区分压测机与服务端、事实与假设。输出新的 `performance-result.json` 与 `performance-report.md`；需要正式验收时生成可审查 observation 交由 `test-acceptance` 计算冻结范围结论。
