# PRD 形式化与规约变异验证（`spec-verify`）

[`spec-verify`](../skills/spec-verify/SKILL.md) 面向高危复杂需求（状态机、账务清结算、并发扣减、幂等重试、权限矩阵），**仅基于 PRD 工作（零业务源码权限依赖）**，产出业务反例与经规约变异检验的「PRD 核心不变量清单（`invariants.json`）」。

## 为什么需要规约变异 + 诚实门禁

- **双引擎自动探测**：本机有 `tlc`（TLA+）或 `alloy` 时优先；无 Java 依赖时自动降级到 `python-z3`、`python-hypothesis` 或纯标准库 `python-bfs`。
- **防空断言永真**：`run-mutations` 对模型注入破坏性变异（移除守卫、放宽边界、允许重复状态跃迁），只有能杀死变异体的不变量才能标记 `verified`。
- **反幻觉门禁**：未真实执行工具验证时，只允许标记 `unverified-static`；`validate` 会直接阻断 `static-only` 伪造 `verified` 或 `killed == 0` 的虚假声明。

## 与下游能力的衔接

```text
requirements.md
  └─► spec-verify（零源码权限）
        ├─► 业务反例（counterexample-found）──► open_questions（Q-* 回流产品） / p0_test_points（→ testspec）
        └─► invariants.json（核心不变量锚点）──► whitebox-audit / api-test-automation / test-graduate
```

## 工具入口

```bash
# 1) 探测可用引擎
python skills/spec-verify/scripts/spec_verify.py detect-engines

# 2) 运行规约变异检验（无 shell=True，不改动原模型）
python skills/spec-verify/scripts/spec_verify.py run-mutations \
  --model <change>/artifacts/spec-model/model.py \
  --mutations <change>/artifacts/spec-model/mutations.json \
  --cmd "python {model}" \
  --output <change>/artifacts/spec-mutation-report.json \
  --strict

# 3) 校验 invariants.json、PRD SHA-256 与规约变异报告交叉绑定
python skills/spec-verify/scripts/spec_verify.py validate \
  <change>/artifacts/invariants.json \
  --canonical <change>/requirements.md \
  --mutation-report <change>/artifacts/spec-mutation-report.json \
  --strict

# 4) 渲染只读 Markdown 报告
python skills/spec-verify/scripts/spec_verify.py render \
  <change>/artifacts/invariants.json \
  --output <change>/artifacts/invariants.md
```
