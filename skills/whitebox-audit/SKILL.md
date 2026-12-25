---
name: whitebox-audit
license: MIT
description: 语言无关的白盒测试审查与覆盖率/变异证据分析工具：统一解析 git diff + LCOV/Cobertura/JaCoCo/Go coverprofile 覆盖率报告 + Stryker/PITest/cargo-mutants/mutmut 变异测试报告，以 spec-verify 的 invariants.json（或 PRD 核心规则）为锚点审查单测有效性并将存活变异体按 P0–P3 分级为「研发补单测清单」与「QA 黑盒精准回归清单」。同时支持有代码权限（L3 研发自查/CI/测开，可导出脱敏证据包）与无代码权限（L1/L2 QA 消费脱敏证据包）。用户说「白盒测试审查」「审研发单测」「Diff Coverage 分析」「变异测试报告分析」「Stryker/PITest/mutmut 分析」「存活变异体分级」「提测准入证据包」时使用；比对 PRD 与实现漂移走 testspec-code-calibrate，发布阶段验收走 test-acceptance。
---

# Whitebox Audit：语言无关白盒测试审查与证据分析

核心原则：**确定性脚本做报告解析与脱敏，LLM 只做业务风险定级；把「证据生产（代码侧）」和「证据裁决（QA 侧）」解耦。**

## 1. 三档权限与成熟度模式

| 级别 | 适用角色 | 输入 | 核心产出 |
| :--- | :--- | :--- | :--- |
| **L3** | 有代码权限（研发提测自查 / CI / 测开） | `diff` + 覆盖率 + 变异报告（可选）+ 单测目录/文件 + `invariants.json`/PRD | 单测反模式审查 + 覆盖/变异分级；可 `--redact-source` 导出**零源码泄露的 `whitebox-evidence.json`** 给 QA |
| **L2** | 无代码权限 QA（推荐日常提测） | 脱敏 `whitebox-evidence.json`（含覆盖率 + 变异报告）+ `invariants.json`/PRD | 存活/未覆盖变异体按 P0–P3 分级 → 补单测清单 + 黑盒精准回归清单 |
| **L1** | 无代码权限 QA（仅有覆盖率） | `diff` + 覆盖率报告（或脱敏证据包）+ `invariants.json`/PRD | 真实 Diff Coverage 缺口映射高危 `INV-*` → 补单测或黑盒补测项 |

- 变异测试强烈建议**增量模式**（如 Stryker `--since`、diff 范围 PITest、改动文件 mutmut），避免全仓执行过慢。
- **诚实边界**：未实际读取测试源码时，不得宣称 `L3`；**严禁自动修改业务代码、测试代码、CI workflow 或 `requirements.md`**；严禁把原始源码片段或密钥写入持久化报告。

## 2. 语言无关格式支持

通过 `collect` 脚本自动识别并合并，无 AST 语言绑定：

- **覆盖率**：`LCOV`、`Cobertura XML`、`JaCoCo XML`、`Go coverprofile`（自动与 `git diff -U0` 做精确优先 + 唯一后缀路径匹配，算出真实 Diff Coverage）。
- **变异测试**：`Mutation Testing Elements JSON`（StrykerJS/NET/4s）、`PITest XML`、`cargo-mutants JSON`、`generic / mutmut JSON`。

## 3. 工作流

1. **采集与归一化（禁止 LLM 直接读万行原始报告）**：运行 `whitebox_audit.py collect` 生成 `whitebox-evidence.json`；需发给无代码权限 QA 时加 `--redact-source`。
2. **锚点映射**：优先读取 `spec-verify` 产出的 `invariants.json`；若未跑过 `spec-verify`，直接从 PRD 提取轻量核心规则作为锚点。
3. **语义审计与分级**：
   - **L3 叠加单测反模式审查**：重点关注镜像实现（复制业务公式自证）、过度 Mock（测 Mock 不测逻辑）、无业务断言、只验 200 不验副作用、吞异常、跳过测试（`SKIPPED_TEST` / `ZERO_ASSERTIONS_IN_TEST_FILE` / `HIGH_MOCK_TO_ASSERT_RATIO`）。
   - **存活变异体分级**：每一个 `in_diff: true` 的 `survived`/`no_coverage` 变异体都必须进入 `mutant_triage`，按风险定 `P0–P3` 并分配 `disposition`（`must-fix-unit-test` / `qa-targeted-regression` / `both` / `equivalent-or-low-risk`）。
4. **强校验与渲染**：写入 `whitebox-audit.json`，运行 `validate --evidence ... --strict`（阻止静默丢弃 Diff 存活变异体、阻止 P0 缺口强行 `pass`、拦截路径/密钥泄露），再用 `render` 输出 `whitebox-audit.md`。

## 4. 工具入口

以下命令从 `<skill-dir>` 调用：

```bash
# 1) 采集证据（研发/CI 可加 --test-dir 与 --redact-source 生成 QA 脱敏证据包）
python <skill-dir>/scripts/whitebox_audit.py collect \
  --diff change.diff \
  --coverage lcov.info \
  --mutation mutation.json \
  --invariants invariants.json \
  --redact-source \
  --output whitebox-evidence.json

# 2) 校验裁决结果与防漏检门禁
python <skill-dir>/scripts/whitebox_audit.py validate whitebox-audit.json \
  --evidence whitebox-evidence.json \
  --invariants invariants.json \
  --strict

# 3) 渲染只读报告
python <skill-dir>/scripts/whitebox_audit.py render whitebox-audit.json \
  --evidence whitebox-evidence.json \
  --output whitebox-audit.md
```

退出码：`0` = 通过；`2` = 报告解析失败、漏判 `in_diff` 存活变异体、P0 缺口违规 `pass` 或隐私/密钥拦截。

## 5. 下游交接

- `dev_rework_items` → 退回研发提测前补单测（阻塞准入时 `verdict: "block"`）。
- `qa_targeted_regression` → 交给 `testspec` / `api-test-automation` / `app-test` 做黑盒精准回归，稳定后经 `test-graduate` 沉淀进 CI。
