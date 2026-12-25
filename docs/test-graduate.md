# 测试资产沉淀（`test-graduate`）

[`test-graduate`](../skills/test-graduate/SKILL.md) 将 `app-test`、`api-test-automation` 或 `defect-verification` 验证通过的 P0/P1 用例沉淀为**可脱离 LLM 稳定运行在 CI 里的确定性回归资产**，并通过源码中的 `@testkit-case` 注解实现 **`code = spec = truth`** 覆盖索引。

## 三段式闭环

```text
探索 / 验收（app-test · api-test-automation）
  → 沉淀毕业（test-graduate：匹配目标栈 · 脱敏 · 去固定 sleep · RED→GREEN）
  → CI 棘轮门禁（regression-manifest.json 反扫覆盖率 · 失败阻断不自动洗绿）
```

## 推荐沉淀栈（先探测后生成）

- **Web UI（确定性流）**：Playwright（语义定位、`storageState` 复用登录、API 造数）
- **Web UI（Canvas / 弱 DOM）**：Midscene YAML（硬规则仍用确定性断言）
- **Mobile UI**：Maestro YAML 或既有 Appium / XCUITest / Espresso
- **API**：Arazzo 1.1（`workflow.yaml`）、Hurl（`.hurl`）或既有 `pytest` / `vitest`

## 工具入口

```bash
# 探测目标仓库既有测试栈
python skills/test-graduate/scripts/graduate_audit.py detect-stack <repo-dir>

# 反扫 @testkit-case 注解 + 凭据/sleep 检查 + TestLib 覆盖率交叉比对
python skills/test-graduate/scripts/graduate_audit.py scan-index <repo-dir> \
  --output <repo-dir>/regression-manifest.json \
  --testlib <repo-dir>/testspec/testlib \
  --strict

# 渲染只读覆盖与健康报告
python skills/test-graduate/scripts/graduate_audit.py render-coverage \
  <repo-dir>/regression-manifest.json \
  --output <repo-dir>/regression-coverage.md
```

## 安全与防假绿红线

- 严禁硬编码 Token / Password / Cookie；发现即返回退出码 `2`。
- 禁用 `time.sleep` / `waitForTimeout` / `Thread.sleep`；`--strict` 模式下阻断。
- P0 回归资产未标 `@testkit-red-verified: true` 时显式告警。
- 不修改 `testspec/testlib/`；未经明确授权不改 CI workflow 或 Git hooks。
