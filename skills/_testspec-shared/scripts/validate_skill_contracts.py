#!/usr/bin/env python3
"""Validate TestKit v2.0 TestSpec & TestLib skill contracts (code-driven, zero prose regex bloat).

Checks:
- Required v2.0 skills exist: testspec, testlib, testspec-code-calibrate
- Slimness ceiling: testspec/SKILL.md and testlib/SKILL.md <= 150 lines (prevents bloat regressions)
- Required scripts, tests, shared validators, and synthetic evals exist
- Every `scripts/*.py` referenced in testspec/SKILL.md and testlib/SKILL.md exists on disk
- README.md keeps explicit-invocation boundary for testspec-code-calibrate
- testspec-code-calibrate keeps agents/openai.yaml
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILLS_DIR = ROOT / "skills"
SHARED_DIR = SKILLS_DIR / "_testspec-shared"

SLIM_SKILL_MAX_LINES = 150

REQUIRED_SKILL_FILES = [
    SKILLS_DIR / "testspec" / "SKILL.md",
    SKILLS_DIR / "testlib" / "SKILL.md",
    SKILLS_DIR / "testspec-code-calibrate" / "SKILL.md",
]

REQUIRED_EVAL_FILES = [
    SKILLS_DIR / "testspec" / "evals" / "evals.json",
    SKILLS_DIR / "testlib" / "evals" / "evals.json",
    SKILLS_DIR / "testspec-code-calibrate" / "evals" / "evals.json",
    SHARED_DIR / "evals" / "evals.json",
]

REQUIRED_SCRIPT_FILES = [
    SKILLS_DIR / "testspec" / "scripts" / "generate_excel.py",
    SKILLS_DIR / "testspec" / "scripts" / "generate_xmind.py",
    SKILLS_DIR / "testspec" / "scripts" / "render_views.py",
    SKILLS_DIR / "testspec" / "scripts" / "utils.py",
    SKILLS_DIR / "testlib" / "scripts" / "detect_conflicts.py",
    SKILLS_DIR / "testlib" / "scripts" / "import_legacy_cases.py",
    SKILLS_DIR / "testlib" / "scripts" / "validate_reconciliation.py",
    SKILLS_DIR / "testlib" / "scripts" / "audit_testlib.py",
    SHARED_DIR / "scripts" / "validate_testcases.py",
    SHARED_DIR / "scripts" / "validate_testlib.py",
    SHARED_DIR / "scripts" / "rebuild_testlib_index.py",
    SHARED_DIR / "scripts" / "provenance.py",
    SHARED_DIR / "scripts" / "migrate_change_context.py",
    SHARED_DIR / "scripts" / "validate_question_graph.py",
    SHARED_DIR / "scripts" / "validate_evals.py",
    SKILLS_DIR / "testspec-code-calibrate" / "scripts" / "validate_code_calibration.py",
    SKILLS_DIR / "testspec-code-calibrate" / "scripts" / "collect_change_snapshot.py",
    SKILLS_DIR / "testspec-code-calibrate" / "scripts" / "validate_change_snapshot.py",
    SKILLS_DIR / "testspec-code-calibrate" / "scripts" / "render_code_calibration.py",
]

REQUIRED_OTHER_FILES = [
    SKILLS_DIR / "testspec-code-calibrate" / "agents" / "openai.yaml",
    ROOT / "README.md",
]

RETIRED_SKILLS = (
    "testspec-new",
    "testspec-update",
    "testspec-analysis",
    "testspec-plan",
    "testspec-points",
    "testspec-generate",
    "testspec-review",
    "testspec-publish",
    "testspec-import",
    "testspec-audit",
)

LOCAL_SCRIPT_REF_RE = re.compile(r"<skill-dir>/scripts/([A-Za-z0-9_.-]+\.py)")
SHARED_SCRIPT_REF_RE = re.compile(r"\.\./_testspec-shared/scripts/([A-Za-z0-9_.-]+\.py)")


def validate(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    skills_dir = root / "skills"
    shared_dir = skills_dir / "_testspec-shared"

    for rel_path in [
        *[p.relative_to(ROOT) for p in REQUIRED_SKILL_FILES],
        *[p.relative_to(ROOT) for p in REQUIRED_EVAL_FILES],
        *[p.relative_to(ROOT) for p in REQUIRED_SCRIPT_FILES],
        *[p.relative_to(ROOT) for p in REQUIRED_OTHER_FILES],
    ]:
        full = root / rel_path
        if not full.is_file():
            errors.append(f"缺少必需文件: {rel_path}")

    for retired in RETIRED_SKILLS:
        if (skills_dir / retired).exists():
            errors.append(f"已退役的碎片 skill 目录仍存在: skills/{retired}")

    for slim_name in ("testspec", "testlib"):
        skill_md = skills_dir / slim_name / "SKILL.md"
        if not skill_md.is_file():
            continue
        text = skill_md.read_text(encoding="utf-8")
        line_count = len(text.splitlines())
        if line_count > SLIM_SKILL_MAX_LINES:
            errors.append(
                f"skills/{slim_name}/SKILL.md 有 {line_count} 行，超过瘦身上限 {SLIM_SKILL_MAX_LINES}"
            )
        for match in LOCAL_SCRIPT_REF_RE.findall(text):
            target = skills_dir / slim_name / "scripts" / match
            if not target.is_file():
                errors.append(f"skills/{slim_name}/SKILL.md 引用了不存在的脚本: scripts/{match}")
        for match in SHARED_SCRIPT_REF_RE.findall(text):
            target = shared_dir / "scripts" / match
            if not target.is_file():
                errors.append(f"skills/{slim_name}/SKILL.md 引用了不存在的共享脚本: ../_testspec-shared/scripts/{match}")

    readme = root / "README.md"
    if readme.is_file():
        readme_text = readme.read_text(encoding="utf-8")
        if "testspec-code-calibrate" not in readme_text or "requires explicit invocation" not in readme_text:
            errors.append("README 缺少 testspec-code-calibrate 显式调用边界")

    return errors


def main() -> int:
    errors = validate(ROOT)
    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        return 1
    print("OK: skill contracts validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
