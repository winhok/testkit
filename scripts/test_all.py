#!/usr/bin/env python3
"""Run the repository's stable verification checks."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]

CHECKS = {
    "packaging": [
        [sys.executable, "tests/test_plugin_packaging.py"],
    ],
    "contracts": [
        [sys.executable, "scripts/sync_specs.py", "--check"],
        [sys.executable, "skills/_testspec-shared/scripts/validate_skill_contracts.py"],
    ],
    "evals": [
        [sys.executable, "scripts/check_new_skill_evals.py", "--probe-helpers"],
        [sys.executable, "scripts/validate_skill_repository.py"],
        [sys.executable, "skills/_testspec-shared/scripts/validate_evals.py"],
        [sys.executable, "skills/_testspec-shared/tests/test_eval_tools.py"],
        [sys.executable, "skills/_testspec-shared/tests/test_question_graph.py"],
        [sys.executable, "tests/test_skill_governance.py"],
    ],
    "unit": [
        [sys.executable, "skills/web-app-reverse/tests/test_capture_pipeline.py"],
        ["node", "skills/web-app-reverse/tests/test_ast.mjs"],
        ["node", "skills/web-app-reverse/tests/test_capture_page.mjs"],
        [sys.executable, "skills/app-test/tests/test_web_check.py"],
        ["node", "skills/app-test/tests/test_ego_session.mjs"],
        [sys.executable, "skills/app-test/tests/test_web_session.py"],
        [sys.executable, "skills/_perfspec-shared/scripts/test_eval_artifacts.py"],
        [sys.executable, "skills/app-test/tests/test_mobile_execution.py"],
        [sys.executable, "tests/test_legacy_script_regressions.py"],
        [sys.executable, "skills/_test-run-shared/tests/test_test_run.py"],
        [sys.executable, "skills/_test-run-shared/tests/test_execution_enhancements.py"],
        [sys.executable, "skills/_test-run-shared/tests/test_review_regressions.py"],
        [sys.executable, "skills/_test-run-shared/tests/test_defect_lineage.py"],
        [sys.executable, "skills/_testspec-shared/tests/test_review_repairs.py"],
        [sys.executable, "skills/_test-run-shared/tests/test_inspection_tools.py"],
        [sys.executable, "skills/api-test-automation/tests/test_source_adapters.py"],
        [sys.executable, "skills/api-test-automation/tests/test_code_source_adapter.py"],
        [sys.executable, "skills/api-test-automation/tests/test_run_api.py"],
        [sys.executable, "skills/api-test-automation/tests/test_pytest_compat.py"],
        [sys.executable, "skills/api-test-automation/tests/test_workflow_cli.py"],
        [sys.executable, "skills/api-test-automation/tests/test_workflow_support.py"],
        [sys.executable, "skills/api-test-automation/tests/test_legacy_migration.py"],
        [sys.executable, "skills/api-test-automation/tests/test_run_automation.py"],
        [sys.executable, "skills/api-test-automation/tests/test_cli_smoke.py"],
        [sys.executable, "skills/api-test-automation/tests/test_skill_contract.py"],
        [sys.executable, "skills/api-test-automation/tests/test_generate_artifacts.py"],
        [sys.executable, "skills/testspec-code-calibrate/tests/test_validate_code_calibration.py"],
        [sys.executable, "skills/testspec-code-calibrate/tests/test_change_diff_tools.py"],
        [sys.executable, "skills/testspec-code-calibrate/tests/test_multisource_calibration_v2.py"],
        [sys.executable, "skills/testspec/tests/test_generate_excel.py"],
        [sys.executable, "skills/testspec/tests/test_generate_xmind.py"],
        [sys.executable, "skills/testspec/tests/test_smoke_testcase.py"],
        [sys.executable, "skills/testspec/tests/test_render_views.py"],
        [sys.executable, "skills/testlib/tests/test_detect_conflicts.py"],
        [sys.executable, "skills/testlib/tests/test_import_legacy_cases.py"],
        [sys.executable, "skills/testlib/tests/test_audit_testlib.py"],
        [sys.executable, "skills/spec-verify/tests/test_spec_verify.py"],
        [sys.executable, "skills/whitebox-audit/tests/test_whitebox_audit.py"],
        [sys.executable, "skills/test-graduate/tests/test_graduate_audit.py"],
        [sys.executable, "skills/_testspec-shared/tests/test_validate_skill_contracts.py"],
        [sys.executable, "skills/_testspec-shared/tests/test_testlib_tools.py"],
        [sys.executable, "tests/test_core_invariants_pbt.py"],
    ],
    "mutation-spotcheck": [
        [sys.executable, "scripts/run_mutation_spotcheck.py", "--target", "spec_verify", "--max-mutants", "15"],
    ],
    "live-api-test-automation": [
        [sys.executable, "skills/api-test-automation/evals/run_live_eval.py"],
    ],
}


def run_check(name: str) -> int:
    print(f"== {name} ==")
    for command in CHECKS[name]:
        print("+ " + " ".join(command))
        env = {**os.environ, "TESTKIT_TEST_ALL_CHILD": "1"}
        result = subprocess.run(command, cwd=REPO_ROOT, env=env)
        if result.returncode != 0:
            return result.returncode
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only",
        choices=sorted(CHECKS),
        help="Run a single check group instead of the full suite.",
    )
    args = parser.parse_args()

    names = [args.only] if args.only else ["packaging", "contracts", "evals", "unit"]
    for name in names:
        code = run_check(name)
        if code:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
