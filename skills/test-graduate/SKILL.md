---
name: test-graduate
license: MIT
description: 将 app-test、api-test-automation 或 defect-verification 验证通过的 P0/P1 测试沉淀为目标仓库可进 CI 的确定性回归资产（Playwright、Midscene YAML、Maestro YAML、Arazzo、Hurl、pytest），并通过 @testkit-case 注解反扫生成 regression-manifest.json 覆盖索引与脱敏/反脆弱检查。用户说「把测试沉淀下来」「生成回归脚本」「把 UI/API 用例固化进 CI」「统计自动化覆盖率」「建立回归索引」时使用。首次执行测试走 app-test 或 api-test-automation，维护用例知识库走 testlib。
---

# Test Graduate：测试资产沉淀与代码即规格索引

核心思想：**探索用 Agent，门禁靠代码。** 把跑通的 P0/P1 关键路径编译为脱离 LLM 也能稳定跑在 CI 里的确定性资产，并让 `@testkit-case` 代码注解成为自动化覆盖率的唯一真源。

## 1. 定位与操作边界

- **只沉淀已验证的关键路径**：优先 P0（阻断/冒烟）与 P1（核心规则/高风险边界），不为 P3 边缘体验写沉重 UI 脚本。
- **职责不越界**：不替代 `app-test` / `api-test-automation` 执行首次测试；不修改 `testspec/testlib/`（知识库归 `testlib`）；**未经明确授权不得修改 CI workflow 或 Git hooks**。
- **脱敏与防假绿红线**：
  - 严禁硬编码凭据、Token、Cookie、密码（统一走环境变量 / `storageState` / secret provider）。
  - 严禁固定 `sleep`（`time.sleep`、`waitForTimeout`、`Thread.sleep`）；一律用自动等待断言或有界轮询。
  - 优先先证 **RED**（在缺陷版本或可控负向夹具失败）再证 **GREEN**；无法获得缺陷版本时必须显式标 `@testkit-red-verified: false`，不得宣称检测有效性已验证。
  - **CI 失败绝不自动自愈洗绿**；自愈仅限本地/PR 阶段提修复 diff 供人工 review。

## 2. 按目标仓库原生技术栈沉淀

先运行 `detect-stack` 探测仓库既有栈，**绝不强行引入异构框架**：

| 端 | 推荐沉淀格式 | 核心约束 |
| :--- | :--- | :--- |
| **Web UI（确定性流）** | Playwright（`*.spec.ts` / `pytest-playwright`） | 语义定位（`getByRole`/`getByLabel`）、`storageState` 复用登录、API 造数前置、自动等待断言 |
| **Web UI（Canvas/弱 DOM）** | Midscene YAML | 仅视觉判断用语义断言；硬规则/数值/持久化仍用 Playwright/API 确定性 oracle |
| **Mobile UI** | Maestro YAML 或既有 Appium/XCUITest/Espresso | 声明式定位与独立清理，记录原生/WebView 边界 |
| **API 回归** | Arazzo 1.1（`workflow.yaml`）、Hurl（`.hurl`）或既有 `pytest`/`vitest` | 环境变量参数化 base URL、响应变量传递、失败路径 cleanup |

## 3. 代码即规格注解（`@testkit-case`）

每条沉淀资产在文件头或用例旁携带机器可扫注解（支持 `#`、`//` 注释及 YAML `testkit_case:` 字段）：

```ts
// @testkit-case: COUPON-001
// @testkit-priority: P0
// @testkit-req: REQ-001
// @testkit-red-verified: true
```

## 4. 工具入口

以下命令从 `<skill-dir>` 调用：

```bash
# 1) 只读探测目标仓库既有测试栈
python <skill-dir>/scripts/graduate_audit.py detect-stack <repo-dir>

# 2) 反扫 @testkit-case 注解 + 脱敏/sleep 检查 + 可选交叉比对 TestLib 覆盖率
python <skill-dir>/scripts/graduate_audit.py scan-index <repo-dir> \
  --output <repo-dir>/regression-manifest.json \
  --testlib <repo-dir>/testspec/testlib \
  --strict

# 3) 从 manifest 渲染只读覆盖与健康摘要 Markdown
python <skill-dir>/scripts/graduate_audit.py render-coverage \
  <repo-dir>/regression-manifest.json \
  --output <repo-dir>/regression-coverage.md
```

退出码：`0` = 干净通过；`2` = 发现硬编码凭据（或 `--strict` 模式下存在固定 sleep / 重复 case_id / P0 未验 RED）。

## 5. 交付检查

- 说明探测到的仓库技术栈与选用的沉淀格式。
- 列出实际新增/修改的回归资产路径及对应 `@testkit-case` / `@testkit-red-verified` 状态。
- 附上 `scan-index` 退出码、硬错误/告警数及（如有）TestLib 未自动化 P0/P1 清单。
- 明确是否修改了 CI workflow（默认不修改）。
