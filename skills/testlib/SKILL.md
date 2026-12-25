---
name: testlib
license: MIT
description: 管理 TestSpec 测试知识库（testspec/testlib/）：将评审通过的用例增量发布入库与冲突检测、将历史 Excel/CSV/JSON/Markdown/XMind 用例隔离导入并与当前 PRD 对齐，以及只读审计知识库结构健康、重复项和 provenance 风险。用户要「发布用例」「入库」「导入历史用例」「迁移旧 Excel/XMind」「审计 TestLib」「检查重复用例」时使用。普通需求分析、测试点拆解与用例生成走 testspec。
---

# TestLib：测试知识库发布、导入与审计

铁律：绝不静默删除已有 TestLib 用例，绝不隐式覆盖不同 ID 的语义匹配项，绝不跳过确认直接修改 `testspec/testlib/`。

## 1. 三项职责与操作边界

1. **发布入库（Publish）**：仅将当前需求对齐且已完成评审的用例增量合并进 `testspec/testlib/`。
   - **无条件阻断**：`legacy-import + unverified`、来源/信任字段缺失或非法（`provenance-unknown`）、incoming 同批次重复 ID 或硬冲突。
   - 写入 `testspec/testlib/` 前必须先向用户汇报新增/更新/冲突摘要并获得明确确认。
2. **历史隔离导入（Import）**：支持 Excel、CSV、JSON、Markdown、TXT、XMind。
   - 只写入当前变更隔离区（staging artifact + `reconciliation.json`），**绝不直接写入 TestLib**，也不得覆盖原始输入文件。
   - 导入数据必须按当前 PRD 完成 reconciliation 后，才能回到 `testspec` 重新生成原生候选用例。
3. **只读审计（Audit）**：检查结构健康、疑似重复、模块错放、`provenance` 缺失和未验证历史导入。
   - **永久只读**：只输出证据与生命周期建议（merge/deprecate/move proposal），不修改或删除任何 TestLib 文件。

## 2. 工具入口

以下命令从 `<skill-dir>` 与共享目录 `../_testspec-shared` 调用：

```bash
# 发布前冲突检测（退出码 2 表示存在硬冲突，必须停止写入）
python <skill-dir>/scripts/detect_conflicts.py --incoming <change>/artifacts/testcases.json --testlib testspec/testlib

# 历史用例隔离导入与 reconciliation 校验
python <skill-dir>/scripts/import_legacy_cases.py --input <legacy-file> --output <staging.json> --reconciliation-output <reconciliation.json>
python <skill-dir>/scripts/validate_reconciliation.py --import-file <staging.json> --reconciliation <reconciliation.json>

# 只读审计、结构校验与索引重建
python <skill-dir>/scripts/audit_testlib.py --testlib testspec/testlib --output <audit-report.json>
python ../_testspec-shared/scripts/validate_testlib.py --testlib testspec/testlib
python ../_testspec-shared/scripts/rebuild_testlib_index.py --testlib testspec/testlib
```

## 3. 交付检查

- 明确说明本次属于只读审计、隔离导入还是受控发布，列出实际写入路径。
- 报告冲突项、重复项、未验证历史导入数量及被阻断原因；不得隐藏部分导入或降级风险。
- 需求口径变更、新用例设计与 Excel/XMind 导出交回 `testspec`；代码校准需显式调用 `testspec-code-calibrate`。
