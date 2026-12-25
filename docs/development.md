# 验证和维护 TestKit

本指南面向 TestKit 维护者。它说明如何运行稳定检查、管理公开评测（eval）、维护 TestLib，并在发布前检查插件包装。

## 安装开发依赖

完整稳定检查还需要 PATH 上的 Node.js 20+（Web 会话和 AST 分析）。安装分析依赖：`npm ci --prefix skills/web-app-reverse --ignore-scripts`。浏览器本体不是离线检查依赖。

建议使用仓库虚拟环境：

```bash
uv venv --python 3.14 .venv
source .venv/bin/activate
uv pip install -r requirements.txt
uv pip check
```

## 运行稳定检查

运行插件包装、契约、eval 定义和单元测试：

```bash
python scripts/test_all.py
```

按检查组运行：

```bash
python scripts/test_all.py --only packaging
python scripts/test_all.py --only contracts
python scripts/test_all.py --only evals
python scripts/test_all.py --only unit
```

检查组职责如下：

| 检查组 | 验证内容 |
|---|---|
| `packaging` | Codex、Claude Code 插件 manifest 和目录包装 |
| `contracts` | TestSpec context v2、question graph、plan、迁移、跨 skill 输入与状态契约 |
| `evals` | 全仓 synthetic eval、触发边界、版本基线工具和 TestSpec 上下文链 |
| `unit` | adapters、runner、迁移器、生成器和知识库工具 |

执行与验收定向检查：`python skills/_test-run-shared/tests/test_test_run.py`。覆盖冻结范围、漏测、过期、证据变更、权限、依赖、重试、清理、API 适配与旧报告迁移。新增行为 eval 定义不等于已运行模型评测；三端真实环境验收另行记录工具、目标及证据。

核心门禁属性测试（Hypothesis）：`python tests/test_core_invariants_pbt.py`，已纳入 `unit` 组，验证 `test_run.py`、`whitebox_audit.py`、`joint_assert.py`、`graduate_audit.py`、`spec_verify.py` 的状态机、ID 唯一性、脱敏与反幻觉不变量；未安装 `hypothesis` 时自动跳过属性测试。

发版前定点变异抽检（按需，不进入默认 CI）：

```bash
# 默认自动探测 mutmut，未安装时使用内置 stdlib AST 变异器（仅翻转比较/布尔门禁运算符）
python scripts/run_mutation_spotcheck.py --target test_run --max-mutants 15 --output /tmp/spotcheck.json
python scripts/test_all.py --only mutation-spotcheck

# 可直接交给 whitebox-audit 消费
python skills/whitebox-audit/scripts/whitebox_audit.py collect \
  --mutation /tmp/spotcheck.json \
  --output /tmp/spotcheck-evidence.json
```

旧脚本回归：`python tests/test_legacy_script_regressions.py`，已纳入 unit 组，使用合成数据和工具 mock，覆盖输入保护、公司导出格式、迁移、TestLib、网络与静态分析边界。

## 运行 API live eval

API live eval 使用 DummyJSON 公开练习账号：

```bash
export DUMMYJSON_USERNAME=emilys
export DUMMYJSON_PASSWORD=emilyspass

python scripts/test_all.py --only live-api-test-automation
```

该检查需要网络。Schemathesis 如果发现公共服务的协议缺陷，可以返回测试失败；配置、认证或传输错误使用不同状态。

## 保护 eval 隐私

公开 TestSpec eval 只提交标记为 `synthetic` 的内联 fixture。本地业务材料放入已忽略的以下目录：

- `testspec/`
- `skills/**/evals/private/`

公开 eval 不得包含：

- 用户主目录绝对路径
- 邮箱、IP 地址或通用唯一标识符（UUID）
- 非 `example.invalid`（含其子域名）URL；公开格式标识 URL 除外
- 编辑器聊天记录路径
- 真实 PRD、用例、凭据或业务标识

仓库校验器会检查这些规则。模型行为 eval 仍需要支持 `evals/evals.json` 的运行器。

## 维护触发边界与版本基线

五个新增 Skills 的行为集包含 33 个离线合成场景（app-test 11、web-app-reverse 6、defect-verification 5、video-to-issue 4、test-acceptance 7），每个场景均附输入文件与稳定 assertion ID。程序断言检查显式要求的 eval-result.json；部分场景另检查输入内容完整性，定性断言检查结论依据、操作边界与未验证事实。Web 场景覆盖全局逆向地图、范围与覆盖口径、逆向到 TestSpec 的证据交接，以及瞬时取证假绿、共享故障 oracle 和回归重试洗绿。全部是文件驱动场景，不替代真实浏览器、真机和外部 Issue 连接器测试；校验场景结构不等于模型行为评测已通过。

移动端协议测试：`python skills/app-test/tests/test_mobile_execution.py`。包括 ADB mock、Appium 错误/清理场景和临时 loopback HTTP 服务，验证真实 HTTP 编解码与会话顺序；不连接任何设备。受限沙箱禁止绑定本地端口时，应在允许 loopback 的环境运行，不能把该测试跳过后声称协议已验证。

```bash
python scripts/check_new_skill_evals.py
python scripts/check_new_skill_evals.py --probe-helpers
```

第一条验证 fixture hash、断言语法、空答案拒绝和输入修改检测；不执行模型评测。第二条已纳入标准 evals 检查组，另测试生产辅助脚本对已提供记录的判定，任何结果违背预期即返回非零。不要把该探针的结果计作模型通过率。

模型评测时，每个 case 使用全新隔离目录，保留完整 Skills/shared 依赖；只给模型 prompt 与 files，不提供 expected_output、assertions 或审查答案。模型输出落盘后才运行程序断言，由独立评审依据 qualitative rubric 判断定性项。用户要求的额外 eval-result.json 是评测输出约定，不修改正式产物协议。不得把本任务的参考推演或 fixture 检查结果冒充 baseline/candidate/without-skill 实测结果。使用此新数据集对三个组重新运行，不与旧的空 fixture 集混算。

PerfSpec 的 21 个文件驱动合成场景也纳入 `check_new_skill_evals.py`：验证关键决策与正式产物断言拒绝空输出、全部输入摘要检测修改。成功生成场景包含完整 ready plan 与原生输入，检查输出文件摘要、必需场景映射；结果场景检查正式 JSON/report 与 report-only 缺失值。包括负载语义、造数推导、工具能力缺口、缺失百分位、分位数聚合、不可比基线、中止恢复和清理未知。它们是行为评测定义，尚未执行模型 baseline/candidate/without-skill 对比，也不证明 JMeter/Locust/k6 真实工具执行。

根目录 `evals/skill-routing.json` 为每个公开 skill 保存至少一个 should-trigger 样本和一个 near-miss 排除样本。相邻能力必须成对覆盖；`testspec-plan` 必须分别排除明确的 analysis、points 和 generate 请求。新增、删除或改名 skill 时必须同步该文件。

Question graph 与旧 change 迁移的定向测试：

```bash
python skills/_testspec-shared/tests/test_question_graph.py
```

模型 eval runner 应对旧版、候选版和不加载 skill 的控制组使用完全相同的 prompt、fixture 与 assertion ID，并把 eval 定义内容哈希写入 `eval_set_sha256`。比较结果：

```bash
python scripts/compare_eval_runs.py \
  --baseline eval-results/previous.json \
  --candidate eval-results/candidate.json \
  --without-skill eval-results/without-skill.json \
  --output eval-results/comparison.json
```

任一旧版已通过断言在候选版失败、控制组通过整条用例，或候选版不优于控制组，比较命令都会失败。这样可区分真实 skill 增益与任何模型都能通过的弱断言。运行结果属于本地证据，除非完全合成且明确需要，否则不提交。

仓库级静态检查：

```bash
python scripts/validate_skill_repository.py
```

它检查公开 skill 的 frontmatter、MIT license、入口行数、reference 路由、合成 eval 和全量触发边界，并拒绝跟踪 Python cache 或把 `skills/` 根目录变成 Python package。

## 维护 TestLib

`testspec-publish` 是 TestLib 的正常写入入口。维护脚本不能替代 publish 流程。

只读检查 TestLib 健康度：

```bash
python skills/_testspec-shared/scripts/validate_testlib.py \
  --testlib testspec/testlib
```

联合审计重复、错放和 provenance 风险：

```bash
python skills/testspec-audit/scripts/audit_testlib.py \
  --testlib testspec/testlib
```

重建 TestLib 索引：

```bash
python skills/_testspec-shared/scripts/rebuild_testlib_index.py \
  --testlib testspec/testlib
```

审计默认只读。合并、废弃或迁移用例前，需要确认具体 case ID。

## 检查目录和链接

新增、删除或重命名 skill 后，需要同步检查：

- `.codex-plugin/plugin.json`
- `.claude-plugin/plugin.json`
- `.claude-plugin/marketplace.json`
- 根目录 `README.md`
- `scripts/test_all.py`

运行以下命令检查空白错误和旧名称残留：

```bash
git diff --check
rg "old_skill_name" README.md skills scripts .*-plugin
```

## 发布前检查

发布前完成以下检查：

1. 运行 `python scripts/test_all.py`
2. 运行受影响 skill 的定向测试
3. 检查 `git diff --check`
4. 确认没有提交 `__pycache__`、真实凭据或私有 eval
5. 确认 manifest、README 和 skill 名称一致
6. 对需要网络的 live eval 单独记录结果

## PerfSpec 产物评测

PerfSpec 的 formal-artifacts 断言调用 `skills/_perfspec-shared/scripts/eval_artifacts.py`。外部隔离评测的 grader 需显式设置 `TESTKIT_ROOT` 为完整 TestKit checkout；模型只收到 prompt/files，不收到 assertion helper、expected_output 或示例结果答案。该 helper 检查文件结构、引用和摘要，不执行工具、不计算 SLA、不认证外部事实。`check_new_skill_evals.py` 会为 grader 设置此环境。
无冻结身份的 evaluate 场景由 grader 指定 `unbound_report_only=True`，拒绝结果补造 spec/run/plan/target/execution 身份；runner 和 window 的非空值仍须在原始 JSON 中有明确来源。其他 report-only 若引用 execution，则验证文件、摘要及身份绑定。ready 负载计划与结果必测范围、阈值 ID 也由产物断言校验。
local/acceptance 结果还须绑定冻结 scope 和本次 profile。passed 分支检查必测 checks 全集、所选 profile 的负载与窗口、有限指标值和最低样本数、阈值实际值与指标的对应关系。回归包含删除单个必测 check、缺失值/空样本、smoke/正式 profile 混用；不引入原生 SLA 计算器。
当前通过还需将输入摘要与冻结 scope 来源和实际文件绑定；脚本、数据漂移及摘要漏项都有独立负向回归。阈值必需字段在 plan 阶段检查，draft 可显式 null，不能省略字段。结果的 execution 是 `{path,sha256}` 引用，详情保存在 execution.json。

`python skills/_perfspec-shared/scripts/test_eval_artifacts.py` 已纳入 unit 组：从完整合成项目检查成功产物，再注入单一缺失文件、错误摘要、漏场景、checks 数组/ID 错配与清理未知。另通过现有 freeze/record/evaluate 跑合成基线 → 单一 SLA 失败 → 新运行恢复，不运行压测工具或 HTTP 服务。这是本地契约回归，不是模型或真实压测验收。

Web 会话定向检查：`python skills/app-test/tests/test_web_session.py` 和 `node skills/app-test/tests/test_ego_session.mjs`（需 Node.js），已纳入 unit 组。它们验证观察适配器、会话身份、认证阻塞和脱敏输出。

Web 工具发现检查：`python skills/app-test/tests/test_web_check.py`。app-test 追加已登录会话预检和受阻静态诊断两个 synthetic eval；模型评测按上述 eval 流程执行。Windows 企业 SSO 实测交回使用者。

无源码 Web 定向测试：`python skills/web-app-reverse/tests/test_capture_pipeline.py`、`node skills/web-app-reverse/tests/test_ast.mjs` 和 `node skills/web-app-reverse/tests/test_capture_page.mjs`，覆盖离线 HAR/目录、来源校验、AST、候选地图、采集范围和清理；已加入稳定 unit 组。
