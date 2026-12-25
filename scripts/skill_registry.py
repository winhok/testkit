"""Declarative single source of truth for TestKit plugins, skills, and README tables.

Code = Spec = Truth:
  Edit this module when adding, removing, renaming, or re-versioning skills, then run:
      python scripts/sync_specs.py --write
  CI and `scripts/test_all.py --only contracts` enforce:
      python scripts/sync_specs.py --check
"""
from __future__ import annotations

PLUGIN_NAME = "testkit"
VERSION = "3.0.0"
AUTHOR_NAME = "winhok"
AUTHOR_URL = "https://github.com/winhok"
REPO_URL = "https://github.com/winhok/testkit"
LICENSE = "MIT"

PUBLIC_SKILLS: tuple[str, ...] = (
    "android-static-app-reverse",
    "api-test-automation",
    "app-test",
    "defect-verification",
    "log-analysis",
    "perfspec-design",
    "perfspec-run",
    "spec-verify",
    "sql-safety-review",
    "test-acceptance",
    "test-graduate",
    "testlib",
    "testspec",
    "testspec-code-calibrate",
    "video-to-issue",
    "web-app-reverse",
    "whitebox-audit",
)

CLAUDE_DESCRIPTION = (
    "TestKit 测试工具集：TestSpec 单真源测试设计与 TestLib 知识库 + PRD 形式化与规约变异验证 + "
    "语言无关白盒审查与覆盖/变异审计 + API 与三端运行测试 + "
    "无仓库 Web 应用逆向 + 录屏转缺陷单与日志诊断 + 缺陷复测 + 证据验收与迁移 + "
    "PerfSpec 多工具性能测试工作流（JMeter / Locust / k6）"
)

CODEX_DESCRIPTION = (
    "TestKit testing toolkit: slim single-source TestSpec design and TestLib management, "
    "PRD formal verification with spec mutation, language-agnostic white-box and coverage/mutation audit, "
    "API and cross-platform app testing, repository-free Web app reverse analysis, "
    "video-to-issue reporting and log diagnosis, defect verification, evidence-backed acceptance, "
    "legacy result migration, and multi-tool PerfSpec performance workflows."
)

# Each row powers both README.md and README.zh-CN.md capability tables via sync_specs.py.
CAPABILITY_ROWS: tuple[dict[str, str], ...] = (
    {
        "guide": "docs/testspec.md",
        "skill_cell": "`testspec` / `testlib` / `testspec-code-calibrate`",
        "en_label": "Requirements, test design & TestLib",
        "en_io": "PRD, product answers, and historical cases → single-source JSON cases, read-only views, Excel/XMind, and governed TestLib",
        "zh_label": "需求与用例设计",
        "zh_io": "PRD、产品回答、历史用例 → 单真源 JSON 用例、只读视图、Excel/XMind 与受控 TestLib",
    },
    {
        "guide": "docs/api-test-automation.md",
        "skill_cell": "`api-test-automation`",
        "en_label": "API automation & artifacts",
        "en_io": "OpenAPI, Swagger, YApi, Postman, or pytest → workflow execution, generative tests, normalized results, and Postman/Apifox/JMeter exports",
        "zh_label": "API 自动化测试与产物导出",
        "zh_io": "OpenAPI、Swagger、YApi、Postman、pytest → 流程执行、生成式测试、统一结果，以及 Postman/Apifox/JMeter 导出",
    },
    {
        "guide": "docs/perfspec.md",
        "skill_cell": "`perfspec-design` / `perfspec-run`",
        "en_label": "Performance testing",
        "en_io": "Performance goals → load plan & native JMeter/Locust/k6 assets → execution evidence and evaluation",
        "zh_label": "性能测试",
        "zh_io": "性能需求 → 负载计划与 JMeter/Locust/k6 原生资产 → 执行证据与只读评估",
    },
    {
        "guide": "docs/app-test.md",
        "skill_cell": "`app-test`",
        "en_label": "Cross-platform app testing",
        "en_io": "Android, iOS, or Web target → interaction assertions, evidence, and journey results",
        "zh_label": "跨端运行测试",
        "zh_io": "Android、iOS、Web 目标 → 交互断言、证据与业务旅程结果",
    },
    {
        "guide": "docs/web-app-reverse.md",
        "skill_cell": "`web-app-reverse`",
        "en_label": "Repository-free Web analysis",
        "en_io": "Website without source access → implementation evidence and TestSpec design input",
        "zh_label": "无源码 Web 分析",
        "zh_io": "无源码网站 → 实现证据与 TestSpec 设计输入",
    },
    {
        "guide": "docs/log-analysis.md",
        "skill_cell": "`log-analysis`",
        "en_label": "Log diagnosis",
        "en_io": "Logs and trace IDs → request reconstruction, field provenance, and failure or performance diagnosis",
        "zh_label": "日志诊断",
        "zh_io": "日志与 trace ID → 请求链还原、字段溯源、失败或性能根因",
    },
    {
        "guide": "docs/sql-safety-review.md",
        "skill_cell": "`sql-safety-review`",
        "en_label": "SQL review",
        "en_io": "OLTP/OLAP SQL → semantic, performance, index, transaction, and lock risks",
        "zh_label": "SQL 审查",
        "zh_io": "OLTP/OLAP SQL → 语义、性能、索引、事务与锁风险",
    },
    {
        "guide": "docs/android-static-app-reverse.md",
        "skill_cell": "`android-static-app-reverse`",
        "en_label": "Android static analysis",
        "en_io": "Authorized APK → decompilation, protection signals, API clues, and static leakage clues",
        "zh_label": "Android 静态分析",
        "zh_io": "已授权 APK → 反编译、加固线索、接口与静态泄漏线索",
    },
    {
        "guide": "docs/defect-verification.md",
        "skill_cell": "`defect-verification`",
        "en_label": "Defect verification",
        "en_io": "Defect and fix build → RED, GREEN, REGRESSION verdicts with evidence",
        "zh_label": "缺陷复测",
        "zh_io": "缺陷和修复版本 → RED、GREEN、REGRESSION 判定与证据",
    },
    {
        "guide": "docs/video-to-issue.md",
        "skill_cell": "`video-to-issue`",
        "en_label": "Video to issue",
        "en_io": "Defect recording → reproduction steps, expected/actual results, and timestamped evidence",
        "zh_label": "录屏转问题单",
        "zh_io": "缺陷录屏 → 复现步骤、预期/实际结果与时间戳证据",
    },
    {
        "guide": "docs/test-acceptance.md",
        "skill_cell": "`test-acceptance`",
        "en_label": "Test acceptance",
        "en_io": "Frozen scope, results, and evidence → coverage, evidence gaps, and current-build verdict",
        "zh_label": "测试验收",
        "zh_io": "事先确定的测试范围、结果与证据 → 覆盖检查、证据缺口和当前版本结论",
    },
    {
        "guide": "docs/spec-verify.md",
        "skill_cell": "`spec-verify`",
        "en_label": "PRD formal verification",
        "zh_label": "PRD 形式化验证",
        "en_io": "High-risk PRD rules → TLA+/Alloy/Python models, spec mutation, counterexamples, and `invariants.json` (no source code required)",
        "zh_io": "高危 PRD 规则 → TLA+/Alloy/Python 模型、规约变异检验、业务反例与 `invariants.json`（无需代码权限）",
    },
    {
        "guide": "docs/whitebox-audit.md",
        "skill_cell": "`whitebox-audit`",
        "en_label": "White-box & mutation audit",
        "zh_label": "白盒测试与变异审计",
        "en_io": "Diff, LCOV/Cobertura/JaCoCo/Go coverage, Stryker/PITest/cargo-mutants/mutmut reports, optional tests → redacted evidence bundle, rework & targeted regression",
        "zh_io": "Diff、多格式覆盖率与变异报告、可选单测 → 脱敏证据包（L1/L2 无源码权限或 L3 研发自查）、补单测与精准回归清单",
    },
    {
        "guide": "docs/test-graduate.md",
        "skill_cell": "`test-graduate`",
        "en_label": "Regression graduation",
        "en_io": "Verified UI/API runs → CI-ready Playwright/Midscene/Maestro/Arazzo/Hurl/pytest assets, `@testkit-case` index, and hygiene checks",
        "zh_label": "测试资产沉淀",
        "zh_io": "已验证的 UI/API 测试 → 可进 CI 的 Playwright/Midscene/Maestro/Arazzo/Hurl/pytest 资产、`@testkit-case` 反扫索引与脱敏检查",
    },
)


def build_claude_plugin_manifest() -> dict:
    return {
        "name": PLUGIN_NAME,
        "version": VERSION,
        "description": CLAUDE_DESCRIPTION,
        "author": {"name": AUTHOR_NAME},
        "homepage": REPO_URL,
        "repository": REPO_URL,
        "license": LICENSE,
        "keywords": [
            "testkit",
            "testspec",
            "testlib",
            "api-test-automation",
            "pytest",
            "jmx",
            "testing",
            "test-cases",
            "test-design",
            "jmeter",
            "qa",
            "api-testing",
            "log-analysis",
            "sql-review",
            "perfspec",
            "performance-testing",
            "locust",
            "k6",
            "spec-verify",
            "formal-verification",
            "whitebox-audit",
            "mutation-testing",
            "test-graduate",
        ],
    }


def build_claude_marketplace_manifest() -> dict:
    return {
        "name": PLUGIN_NAME,
        "description": "TestKit 测试工具集",
        "owner": {"name": AUTHOR_NAME},
        "plugins": [
            {
                "name": PLUGIN_NAME,
                "description": CLAUDE_DESCRIPTION,
                "version": VERSION,
                "source": "./",
                "author": {"name": AUTHOR_NAME},
            }
        ],
    }


def build_codex_plugin_manifest() -> dict:
    count = len(PUBLIC_SKILLS)
    return {
        "name": PLUGIN_NAME,
        "version": VERSION,
        "description": CODEX_DESCRIPTION,
        "author": {"name": AUTHOR_NAME, "url": AUTHOR_URL},
        "homepage": REPO_URL,
        "repository": REPO_URL,
        "license": LICENSE,
        "keywords": [
            "testkit",
            "testspec",
            "testlib",
            "api-test-automation",
            "postman",
            "pytest",
            "apifox",
            "jmx",
            "testing",
            "test-cases",
            "test-design",
            "jmeter",
            "qa",
            "api-testing",
            "log-analysis",
            "sql-review",
            "android-reverse",
            "apk-analysis",
            "web-reverse",
            "perfspec",
            "performance-testing",
            "locust",
            "k6",
            "spec-verify",
            "formal-verification",
            "whitebox-audit",
            "mutation-testing",
            "test-graduate",
        ],
        "skills": "./skills/",
        "interface": {
            "displayName": "TestKit",
            "shortDescription": "Testing design, cross-platform execution, diagnosis, and evidence-backed acceptance.",
            "longDescription": (
                f"TestKit provides {count} testing skills: slim single-source TestSpec, "
                "governed TestLib, explicit code calibration, PRD formal verification with spec mutation "
                "(spec-verify), language-agnostic white-box and coverage/mutation audit (whitebox-audit), "
                "CI regression graduation and @testkit-case indexing (test-graduate), API automation and exports, "
                "Android/iOS/Web app testing using available host tools, repository-free Web app reverse analysis, "
                "video-to-issue reporting and log diagnosis, defect verification, deterministic scope and evidence "
                "validation, acceptance, SQL review, Android static analysis, and PerfSpec performance workflows "
                "for JMeter, Locust, and k6."
            ),
            "developerName": AUTHOR_NAME,
            "category": "Developer Tools",
            "capabilities": ["Interactive", "Write", "Test", "Review"],
            "websiteURL": REPO_URL,
            "defaultPrompt": [
                "根据需求生成一套测试用例",
                "导入 OpenAPI、YApi 或 Postman 并执行 API 自动化测试",
                "分析这段服务端日志的失败原因",
            ],
            "brandColor": "#2563EB",
            "composerIcon": "./assets/icon.svg",
            "logo": "./assets/logo.svg",
        },
    }


def render_capabilities_en() -> str:
    count = len(PUBLIC_SKILLS)
    lines = [
        f"{count} skills cover the following workflows. Detailed capability guides are currently in Simplified Chinese.",
        "",
        "| Goal | Skill | Input and output |",
        "|---|---|---|",
    ]
    for row in CAPABILITY_ROWS:
        lines.append(f"| [{row['en_label']}]({row['guide']}) | {row['skill_cell']} | {row['en_io']} |")
    return "\n".join(lines)


def render_capabilities_zh() -> str:
    count = len(PUBLIC_SKILLS)
    lines = [
        f"{count} 个 skills 覆盖以下工作流程。",
        "",
        "| 目标 | Skill | 输入与产出 |",
        "|---|---|---|",
    ]
    for row in CAPABILITY_ROWS:
        lines.append(f"| [{row['zh_label']}]({row['guide']}) | {row['skill_cell']} | {row['zh_io']} |")
    return "\n".join(lines)
