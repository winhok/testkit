---
name: spec-verify
license: MIT
description: 对高危复杂 PRD（状态机、账务金额、并发锁、幂等、权限矩阵）执行形式化验证与规约变异测试（支持 TLA+/Alloy/Python Z3/Hypothesis/stdlib 状态机 BFS），输出业务反例（回流 Q-* 或 P0 测试点）与经规约变异检验的核心不变量清单 invariants.json。100% PRD 驱动，无需任何业务代码权限。用户说「PRD 形式化验证」「用 TLA+/Alloy 验需求」「规约变异」「状态机不变量」「找需求并发漏洞」「提取核心不变量」「业务反例」时使用；普通 CRUD 写用例走 testspec，比对代码实现走 testspec-code-calibrate。
---

# Spec Verify：PRD 形式化与规约变异验证

核心价值：**在写代码和测接口前，先用可执行模型抓出 PRD 自身的逻辑矛盾、并发/幂等漏洞与弱不变量。** **100% 基于 PRD 工作，零源码权限依赖。**

## 1. 适用边界与红线

- **按需用于高危复杂规则**：订单/支付/清结算、库存扣减与并发锁、优惠叠加、状态机流转、幂等重试、多角色权限矩阵。普通 CRUD 文案需求直接走 `testspec`。
- **绝不越界**：不读取或修改业务源码，**不修改 `requirements.md`**；发现代码漂移应交给 `testspec-code-calibrate`。
- **反幻觉铁律**：
  - **严禁口头模拟“已跑完 TLA+/Alloy/Z3”冒充形式化证明**。
  - 未安装对应求解器或未实际运行模型时，只允许标记 `engine: "static-only"`、`verification_mode: "unverified-static"`，所有不变量只能标 `unverified-static`。
  - 只有在真实执行基线模型通过 **且** 规约变异杀死 `>= 1` 个破坏性变异体后，才允许标 `verified`（防“空断言永真”）。
- **隐私红线**：产物中只存安全相对路径，严禁出现 `/Users/`、`/home/`、`C:\Users\` 等本机路径。

## 2. 引擎选择（语言无关）

先运行 `detect-engines`，按可用环境自动降级：

| 场景 | 优先引擎 | 说明 |
| :--- | :--- | :--- |
| 分布式协议 / 强并发交错 / 锁与重试 | `tlc`（TLA+）或 `alloy` | 检测到 `tlc`/`TLA2TOOLS_JAR` 或 `alloy`/`ALLOY_JAR` 时优先 |
| 金额约束 / 决策表 / 权限矩阵 | `python-z3` | 零 Java 依赖，约束求解快 |
| 状态机序列 / 属性边界 | `python-hypothesis` 或 `python-bfs` | `python-bfs` 基于标准库，任何环境可直接跑通 |
| 无可执行模型 | `static-only` | 只能标 `unverified-static`，明确提示未完成工具验证 |

## 3. 工作流

1. **探测引擎**：运行 `detect-engines`，记录真实可用引擎与选择依据。
2. **提取候选不变量（`INV-*`）**：从 `requirements.md` 提取可证伪的业务硬规则，标注 `category`（`state-transition`/`financial`/`concurrency`/`permission`/`boundary`/`idempotency`/`data-integrity`）与 `priority`（`P0`–`P3`）。
3. **构建可执行模型**：在 `<change>/artifacts/spec-model/` 生成对应 `.tla` / `.als` / `.py` 模型，将每条 `INV-*` 编为可失败断言；运行基线检查并收集反例路径。
4. **规约变异检验（Spec Mutation）**：编写 `mutations.json`（每项含 `id`、`invariant_id`、`description`、`target`、`replacement`），注入放宽守卫、反转 `>=`/`>`、允许重复跃迁等破坏性变异并运行 `run-mutations`。
   - `killed` → 不变量真能捕获该规约错误；
   - `survived` → 断言偏弱或存在死分支，必须标 `weak-invariant` 并加固或补问产品。
5. **输出与强校验**：写入 `<change>/artifacts/invariants.json`（含 `source_sha256`、`open_questions` 与 `p0_test_points`），依次运行 `validate --canonical ... --strict` 和 `render` 生成只读视图 `invariants.md`。

## 4. 工具入口

以下命令从 `<skill-dir>` 调用：

```bash
# 1) 探测本机可用形式化引擎
python <skill-dir>/scripts/spec_verify.py detect-engines

# 2) 运行规约变异检验（无 shell=True，不修改原模型文件）
python <skill-dir>/scripts/spec_verify.py run-mutations \
  --model <change>/artifacts/spec-model/model.py \
  --mutations <change>/artifacts/spec-model/mutations.json \
  --cmd "python {model}" \
  --output <change>/artifacts/spec-mutation-report.json \
  --strict

# 3) 校验 invariants.json 契约、PRD SHA-256 与规约变异交叉绑定门禁
python <skill-dir>/scripts/spec_verify.py validate \
  <change>/artifacts/invariants.json \
  --canonical <change>/requirements.md \
  --mutation-report <change>/artifacts/spec-mutation-report.json \
  --strict

# 4) 渲染只读 Markdown 报告
python <skill-dir>/scripts/spec_verify.py render \
  <change>/artifacts/invariants.json \
  --output <change>/artifacts/invariants.md
```

退出码：`0` = 通过；`2` = 基线失败、变异应用错误、`--strict` 下存在存活变异体或契约/诚实性校验未通过。

## 5. 下游交接

- **`counterexample-found` 且属需求模糊** → 写入 `open_questions`（`Q-*`）交产品确认，未决前不改 `requirements.md`。
- **`counterexample-found` 且属已明确规则的高危边界** → 写入 `p0_test_points` 交给 `testspec` 生成高危用例。
- **`invariants.json`**：直接作为 `whitebox-audit` 的业务锚点（也可喂给 `api-test-automation` 属性测试与 `test-graduate` 回归不变量）。
