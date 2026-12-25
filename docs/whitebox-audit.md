# 白盒测试审查与覆盖/变异证据审计（`whitebox-audit`）

[`whitebox-audit`](../skills/whitebox-audit/SKILL.md) 提供**语言无关**的提测前白盒质量审查能力，并把「**证据生产（有代码权限侧）**」与「**证据裁决（无代码权限 QA 侧）**」解耦。

## 三档权限与成熟度模式

- **L3（研发提测自查 / CI Gate / 有只读权限测开）**：审 Diff 关联单测反模式（镜像实现、过度 Mock、无断言、跳过测试），并可用 `--redact-source` 导出**零源码泄露**的 `whitebox-evidence.json` 交给 QA。
- **L2（无代码权限 QA）**：消费脱敏 `whitebox-evidence.json`（覆盖率 + 变异报告）与 `invariants.json`/PRD，把存活变异体按 P0–P3 分级为「研发补单测清单」与「QA 黑盒精准回归清单」。
- **L1（无代码权限 QA · 仅有覆盖率）**：计算真实 Diff Coverage 缺口并映射到核心业务规则。

## 语言无关格式支持

- **覆盖率**：`LCOV`、`Cobertura XML`、`JaCoCo XML`、`Go coverprofile`（自动与 `git diff -U0` 做精确优先 + 唯一后缀路径对齐）。
- **变异测试**：`Mutation Testing Elements JSON`（StrykerJS/NET/4s）、`PITest XML`、`cargo-mutants JSON`、`generic / mutmut JSON`。

## 工具入口

```bash
# 1) 采集与归一化（研发/CI 可加 --test-dir 与 --redact-source 导出脱敏证据包）
python skills/whitebox-audit/scripts/whitebox_audit.py collect \
  --diff change.diff \
  --coverage lcov.info \
  --mutation mutation.json \
  --invariants invariants.json \
  --redact-source \
  --output whitebox-evidence.json

# 2) 校验裁决结果（防漏判 in_diff 存活变异体、防 P0 缺口强行 pass、防路径/密钥泄露）
python skills/whitebox-audit/scripts/whitebox_audit.py validate whitebox-audit.json \
  --evidence whitebox-evidence.json \
  --invariants invariants.json \
  --strict

# 3) 渲染只读 Markdown 报告
python skills/whitebox-audit/scripts/whitebox_audit.py render whitebox-audit.json \
  --evidence whitebox-evidence.json \
  --output whitebox-audit.md
```
