# 使用 TestSpec 设计和维护测试用例

TestSpec 将需求材料转换为可审计的测试分析、测试点和测试用例。它以当前产品需求文档（PRD）为主基线，并通过显式分支处理需求更新、历史用例、代码证据和测试知识库（TestLib）维护。

## v2.0 精简架构（3 个核心 Skill）

TestKit v2.0 将原有的 11 个碎片 `testspec-*` skills 收敛为 3 个职责清晰、代码锁死的 Skill：

| Skill | 契约入口 | 职责 | 关键产物 |
|---|---|---|---|
| `testspec` | [SKILL.md](../skills/testspec/SKILL.md) | 需求整理、规则变更收敛、风险与边界推导、测试点/用例生成、复核与导出 | 单真源 `requirements.md` + `artifacts/testcases.json`、只读 `views/*.md`、Excel/XMind |
| `testlib` | [SKILL.md](../skills/testlib/SKILL.md) | 受控入库发布、冲突检测、历史用例隔离导入与只读审计 | `testspec/testlib/` 模块用例、索引、`reconciliation.json`、审计报告 |
| `testspec-code-calibrate` | [SKILL.md](../skills/testspec-code-calibrate/SKILL.md) | 显式授权下的代码与 PRD 对照校准（不默认扫描） | `code-calibration.json` |

> 核心原则：**单真源（`artifacts/testcases.json`）+ 按需渲染（`render_views.py`）+ 代码锁死校验（`validate_testcases.py` / `sync_specs.py --check`）**。支持 `P0–P3` 风险驱动优先级，其中 `P0` 自动进入冒烟集合。

## 迁移旧 change

active workflow 只接受 context schema v2。先检查：

```bash
python skills/_testspec-shared/scripts/migrate_change_context.py \
  --change-dir testspec/changes/<name> \
  --check
```

需要人工分类的 question 可通过 `--question-map` 提供覆盖。确认报告后把 `--check` 改成 `--write`。迁移会保留正文、用例和 revision，为现有 revision 记录 `strategy_requirement: skipped`，不会反推虚假的 strategy。

迁移合并各阶段的问题 registry：重复 Q-ID 以 canonical 为准，下游新增的独立 Q-ID、依赖和阶段阻塞信息会保留。analysis 可验证 fact 并提出新问题，但不能修改既有 canonical 产品 decision 或自行接受新增产品决策。

## 收敛需求事实

当前 PRD、产品回答和验收规则是权威来源。TestLib、历史用例和代码只能提供回归提示或实现证据。

当产品补充接口文档、UI、权限规则或字段口径时，执行：

```text
testspec-update
```

如果实现与产品意图冲突，先记录差异并请求产品确认，再通过 `testspec-update` 修改 canonical requirements。

## 导入历史用例

`testspec-import` 支持 Excel、CSV、JSON、Markdown、TXT 和 XMind。导入结果只写入当前变更的隔离区，不会直接修改 TestLib。

```text
testspec-import legacy-cases.xlsx
```

旧用例必须在 `imports/reconciliation.json` 中按当前 PRD 分类。标记为 `legacy-import + unverified`、来源缺失或信任状态非法的内容不能通过 review 和 publish。

完成 reconciliation 后，重新执行 analysis、按需 plan、points、generate 和 review，生成原生候选用例。

## 使用代码校准需求

`testspec-code-calibrate` 只在你明确授权代码角色、Git ref 和仓库内 scope 后运行。它不会直接修改 `requirements.md`。

支持三种模式：

- **Comparison**：比较当前 PRD 与完整实现快照
- **Recovery**：从遗留实现恢复非 canonical 行为草稿
- **Change-diff**：比较生产、测试或需求分支的静态变更

```text
用代码校准当前 PRD，比较 main 和 feature/login 的登录行为
```

每种模式都生成经过校验的 `code-calibration.json`。代码与需求的冲突需要产品确认。

代码来源也可以是已授权、已冻结的 Android 反编译输出，但不会由逆向 skill 自动进入校准。用户必须显式调用 `testspec-code-calibrate`，并提供角色、安全来源标签和相对 scope；非 Git 快照使用 `unavailable` ref/commit，并用 `snapshot_reason` 绑定 APK/split SHA-256、包版本、反编译工具和覆盖缺口。反编译证据始终保持 `authority: reference`。

## 使用无仓库 Web 实现证据

拿不到 Web 代码仓库时，先运行 `web-app-reverse`，从站点已交付资源、浏览器状态和已有运行记录建立全局测试地图：

```text
web-app-reverse
→ testspec-new（尚无 change 时）
→ testspec-analysis
→ testspec-plan（条件必需）
→ testspec-points
→ testspec-generate
```

逆向报告在 TestSpec 中属于 `type: ui`、`authority: reference` 的实现证据，用于扩展风险、边界和测试点，不是 `code-calibration.json`，也不能覆盖 PRD 或直接定义 oracle。发现实现与需求冲突时，先经产品确认，再由 `testspec-update` 收敛。

## 使用无仓库 App 实现证据

拿不到 Android 代码仓库时，先运行 `android-static-app-reverse`。普通静态报告可以作为 `type: code`、`authority: reference` 的输入交给 `testspec-analysis`，但必须保留 APK/split 身份、分析范围、证据 locator、置信度和覆盖缺口。

需要把实际反编译代码与 PRD 对照时，必须显式启用代码校准：

```text
android-static-app-reverse
→ testspec-new（尚无 change 时）
→ testspec-code-calibrate（按需、显式授权）
→ 产品确认（存在 conflict/code-only/unknown 时）
→ testspec-analysis
→ testspec-plan（条件必需）
→ testspec-points
→ testspec-generate
```

没有显式授权时，`android-static-app-reverse` 不得调用 `testspec-code-calibrate`，`testspec-analysis` 也不得读取反编译代码正文；它只能消费已交付的静态报告。无论哪条路径，反编译代码都不是原始源码、canonical requirement 或运行通过证据。

## 生成和评审用例

生成 Excel 或 XMind 用例：

```text
testspec-generate Excel
testspec-generate XMind
```

执行默认评审或深度评审：

```text
testspec-review
testspec-review --deep
```

评审会检查上游输入健康度、覆盖关系、用例字段、优先级、可执行性和 TestLib 信任边界。发现问题后，按报告指向返回 generate、points 或 analysis 修正。

### 根据评审定向返修

Analysis、Points 和 Generate 可以按评审 issue ID 定向修改，保留无关内容与稳定 ID。返修记录绑定原评审快照，复评负责确认问题是否解决；产品口径变化仍交由需求更新。

即使需求 revision 不变，上游修改也会使下游产物失效。重建后的产物绑定直接上游内容摘要，避免旧用例或旧评审因版本号相同而被误用。具体收据和验证命令见[共享返修契约](../skills/_testspec-shared/references/review-repair.md)。

## 发布和审计 TestLib

`testspec-publish` 只发布评审通过的用例，并按模块和功能增量合并：

```text
testspec-publish
```

`testspec-audit` 默认只读。它识别重复、错放、来源缺失和未验证历史导入，并输出 lifecycle proposal：

```text
testspec-audit
```

合并、废弃或迁移用例前，需要确认具体 case ID。

## 遵守 TestSpec 边界

执行 TestSpec 时遵守以下数据和权限边界：

- 不用代码覆盖当前 PRD
- 不把历史用例直接写入 TestLib
- 不跳过 analysis 和 points 直接扩写大量用例
- strategy required 时不跳过 plan
- 不发布未通过 review 或 provenance 不完整的用例
- 不在审计阶段自动修改 TestLib

完整执行契约位于各 `skills/testspec-*/SKILL.md`。
