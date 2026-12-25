#!/usr/bin/env python3
"""Read-only stack detector, @testkit-case indexer, hygiene scanner, and coverage renderer.

Subcommands:
    detect-stack <repo-dir>
    scan-index <repo-dir> --output <manifest.json> [--testlib <testlib-dir>] [--strict]
    render-coverage <manifest.json> --output <coverage.md>
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

SCAN_SUFFIXES = {".ts", ".js", ".mjs", ".py", ".hurl", ".yaml", ".yml"}

# Annotations (comment or YAML key style)
CASE_RE = re.compile(
    r"(?:(?:#|//)\s*@testkit-case\s*[:=]\s*|\btestkit_case\s*:\s*['\"]?)([A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)
PRIORITY_RE = re.compile(
    r"(?:(?:#|//)\s*@testkit-priority\s*[:=]\s*|\btestkit_priority\s*:\s*['\"]?)(P[0-3])",
    re.IGNORECASE,
)
REQ_RE = re.compile(
    r"(?:(?:#|//)\s*@testkit-req\s*[:=]\s*|\btestkit_req\s*:\s*['\"]?)([A-Za-z0-9_.,\-\s]+?)(?:['\"]?\s*$)",
    re.IGNORECASE | re.MULTILINE,
)
RED_RE = re.compile(
    r"(?:(?:#|//)\s*@testkit-red-verified\s*[:=]\s*|\btestkit_red_verified\s*:\s*)(true|false)",
    re.IGNORECASE,
)

# Secret patterns (skip template/env references explicitly)
LITERAL_SECRET_PATTERNS = (
    ("BEARER_LITERAL", re.compile(r"Bearer\s+([A-Za-z0-9\-._~+/=]{12,})")),
    ("API_KEY_PREFIX", re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16})\b")),
    (
        "LITERAL_CRED_ASSIGN",
        re.compile(
            r"""\b(?:password|passwd|api[_-]?key|access[_-]?token|auth[_-]?token|client_secret|secret)\b\s*[:=]\s*["']([^"'$\{\s]{6,})["']""",
            re.IGNORECASE,
        ),
    ),
)

ENV_SAFE_LINE_RE = re.compile(
    r"(?:os\.environ|os\.getenv|process\.env|\$\{|\{\{|env\.|ENV\[|REDACTED|example|placeholder|changeme|dummy)",
    re.IGNORECASE,
)

# Hardcoded sleep anti-pattern
SLEEP_RE = re.compile(r"\b(?:time\.sleep|waitForTimeout|Thread\.sleep)\s*\(")


def _iter_files(repo_dir: Path):
    for root, dirs, files in os.walk(repo_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for fn in sorted(files):
            yield Path(root) / fn


def _is_test_candidate(path: Path) -> bool:
    name = path.name.lower()
    if name.endswith((".spec.ts", ".spec.js", ".test.ts", ".test.js", ".hurl")):
        return True
    if name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")):
        return True
    if name.endswith((".yaml", ".yml")):
        return True
    return False


def _protect_overwrite(target: Path, protected: list[Path]) -> None:
    resolved_target = target.resolve()
    for p in protected:
        resolved_p = p.resolve()
        if resolved_target == resolved_p or (
            resolved_target.exists()
            and resolved_p.exists()
            and resolved_target.samefile(resolved_p)
        ):
            raise ValueError(f"Output must not overwrite input/source file: {target}")


def detect_stack(repo_dir: Path) -> dict[str, Any]:
    ui_stacks: list[str] = []
    api_stacks: list[str] = []
    test_dirs: set[str] = set()

    has_playwright = False
    has_midscene = False
    has_maestro = (repo_dir / ".maestro").is_dir()
    has_pytest = False
    has_pytest_pw = False
    has_vitest = False
    has_hurl = False
    has_arazzo = False
    has_httpx = False

    for p in _iter_files(repo_dir):
        rel = p.relative_to(repo_dir)
        low = p.name.lower()
        if len(rel.parts) >= 2 and rel.parts[0] in ("tests", "test", "e2e", "api-tests", "__tests__"):
            test_dirs.add(rel.parts[0])
        if low.startswith("playwright.config"):
            has_playwright = True
        elif low.endswith(".hurl"):
            has_hurl = True
        elif low in ("workflow.yaml", "workflow.yml", "arazzo.yaml", "arazzo.yml"):
            has_arazzo = True
        elif low == "package.json":
            try:
                pkg = json.loads(p.read_text(encoding="utf-8"))
                deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
                if "@playwright/test" in deps or "playwright" in deps:
                    has_playwright = True
                if any(k.startswith("@midscene/") for k in deps):
                    has_midscene = True
                if "vitest" in deps:
                    has_vitest = True
            except (OSError, json.JSONDecodeError):
                pass
        elif low in ("pyproject.toml", "pytest.ini", "requirements.txt"):
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore").lower()
                if "pytest-playwright" in txt:
                    has_pytest_pw = True
                    has_playwright = True
                if "pytest" in txt:
                    has_pytest = True
                if "httpx" in txt:
                    has_httpx = True
            except OSError:
                pass

    if has_playwright:
        ui_stacks.append("pytest-playwright" if has_pytest_pw else "playwright")
    if has_midscene:
        ui_stacks.append("midscene")
    if has_maestro:
        ui_stacks.append("maestro")

    if has_arazzo:
        api_stacks.append("arazzo")
    if has_hurl:
        api_stacks.append("hurl")
    if has_pytest or has_httpx:
        api_stacks.append("pytest")
    if has_vitest:
        api_stacks.append("vitest")

    rec_ui = ui_stacks[0] if ui_stacks else "playwright"
    rec_api = api_stacks[0] if api_stacks else "arazzo"

    return {
        "repo_dir": str(repo_dir),
        "detected_ui_stacks": ui_stacks,
        "detected_api_stacks": api_stacks,
        "recommended_ui_target": rec_ui,
        "recommended_api_target": rec_api,
        "existing_test_dirs": sorted(test_dirs),
    }


def _scan_hygiene(rel_path: str, text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    hard_errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        # Skip secret checks on safe env/template lines
        if not ENV_SAFE_LINE_RE.search(line):
            for kind, pat in LITERAL_SECRET_PATTERNS:
                if pat.search(line):
                    hard_errors.append({
                        "type": "HARDCODED_SECRET",
                        "rule": kind,
                        "file": rel_path,
                        "line": lineno,
                        "message": "发现疑似硬编码凭据，请改用环境变量或受控 secret provider",
                    })
                    break
        if SLEEP_RE.search(line):
            warnings.append({
                "type": "HARDCODED_SLEEP",
                "file": rel_path,
                "line": lineno,
                "message": "发现固定 sleep 等待，请改为自动等待断言或有界轮询",
            })
    return hard_errors, warnings


def _load_testlib_cases(testlib_dir: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    modules_dir = testlib_dir / "modules"
    if not modules_dir.is_dir():
        return cases
    for path in sorted(modules_dir.rglob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        items = data.get("cases") if isinstance(data, dict) else None
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and item.get("status", "active") == "active" and item.get("id"):
                cases.append(item)
    return cases


def scan_index(
    repo_dir: Path,
    *,
    testlib_dir: Path | None = None,
) -> tuple[dict[str, Any], list[Path]]:
    assets: list[dict[str, Any]] = []
    hard_errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    protected_paths: list[Path] = []
    seen_case_ids: dict[str, list[str]] = collections.defaultdict(list)

    for p in _iter_files(repo_dir):
        if p.suffix.lower() not in SCAN_SUFFIXES or not _is_test_candidate(p):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        case_ids = CASE_RE.findall(text)
        if not case_ids:
            continue
        protected_paths.append(p)
        rel = str(p.relative_to(repo_dir)).replace("\\", "/")
        pri_match = PRIORITY_RE.search(text)
        req_match = REQ_RE.search(text)
        red_match = RED_RE.search(text)

        priority = pri_match.group(1).upper() if pri_match else "unknown"
        reqs = (
            [r.strip() for r in re.split(r"[,\s]+", req_match.group(1)) if r.strip()]
            if req_match
            else []
        )
        red_verified = (red_match.group(1).lower() == "true") if red_match else False

        file_errs, file_warns = _scan_hygiene(rel, text)
        hard_errors.extend(file_errs)
        warnings.extend(file_warns)

        unique_ids: list[str] = []
        for cid in case_ids:
            if cid not in unique_ids:
                unique_ids.append(cid)
            seen_case_ids[cid].append(rel)

        if priority == "P0" and not red_verified:
            warnings.append({
                "type": "P0_RED_NOT_VERIFIED",
                "file": rel,
                "case_ids": unique_ids,
                "message": "P0 回归资产尚未标记 @testkit-red-verified: true，检测有效性未验证",
            })

        assets.append({
            "path": rel,
            "case_ids": unique_ids,
            "priority": priority,
            "req_refs": sorted(set(reqs)),
            "red_verified": red_verified,
        })

    for cid, files in sorted(seen_case_ids.items()):
        if len(set(files)) > 1:
            warnings.append({
                "type": "DUPLICATE_CASE_ID",
                "case_id": cid,
                "files": sorted(set(files)),
                "message": f"case_id {cid} 出现在多个回归文件中",
            })

    automated_ids = sorted(seen_case_ids.keys())
    testlib_coverage: dict[str, Any] | None = None
    if testlib_dir is not None:
        modules_dir = testlib_dir / "modules"
        if modules_dir.is_dir():
            protected_paths.extend(modules_dir.rglob("*.json"))
        tl_cases = _load_testlib_cases(testlib_dir)
        tl_ids = {str(c["id"]) for c in tl_cases}
        auto_set = set(automated_ids)
        unauto_p0_p1 = sorted(
            str(c["id"])
            for c in tl_cases
            if str(c.get("priority", "")).upper() in {"P0", "P1"} and str(c["id"]) not in auto_set
        )
        orphans = sorted(auto_set - tl_ids)
        testlib_coverage = {
            "total_active_cases": len(tl_cases),
            "automated_case_ids": sorted(auto_set & tl_ids),
            "unautomated_p0_p1_case_ids": unauto_p0_p1,
            "orphan_automation_case_ids": orphans,
        }

    manifest = {
        "schema_version": 1,
        "repo_dir": str(repo_dir),
        "summary": {
            "asset_files": len(assets),
            "automated_case_count": len(automated_ids),
            "hard_error_count": len(hard_errors),
            "warning_count": len(warnings),
            "red_verified_files": sum(1 for a in assets if a["red_verified"]),
        },
        "assets": sorted(assets, key=lambda x: x["path"]),
        "hard_errors": hard_errors,
        "warnings": warnings,
        "testlib_coverage": testlib_coverage,
    }
    return manifest, protected_paths


def render_coverage_md(manifest: dict[str, Any]) -> str:
    s = manifest["summary"]
    lines = [
        "# 回归资产覆盖与健康报告（由 `graduate_audit.py` 自动生成）",
        "",
        "> 只读派生视图；以源码中的 `@testkit-case` 注解与 `regression-manifest.json` 为真源。",
        "",
        "## 总体统计",
        "",
        f"- 沉淀测试文件数：**{s['asset_files']}**",
        f"- 覆盖 `case_id` 数：**{s['automated_case_count']}**",
        f"- 已验证 RED→GREEN 文件数：**{s['red_verified_files']}**",
        f"- 硬错误（凭据泄漏等）：**{s['hard_error_count']}**",
        f"- 告警（固定 sleep / 重复 ID / P0 未验 RED）：**{s['warning_count']}**",
        "",
        "## 沉淀资产清单",
        "",
        "| 文件 | Case ID | 优先级 | REQ | RED 已验 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for a in manifest.get("assets", []):
        lines.append(
            f"| `{a['path']}` | {', '.join(a['case_ids'])} | `{a['priority']}` | "
            f"{', '.join(a['req_refs']) or '-'} | {'yes' if a['red_verified'] else 'no'} |"
        )

    cov = manifest.get("testlib_coverage")
    if cov:
        lines += [
            "",
            "## 与 TestLib 交叉覆盖",
            "",
            f"- TestLib 有效用例总数：**{cov['total_active_cases']}**",
            f"- 已自动化匹配：**{len(cov['automated_case_ids'])}**",
            f"- 未自动化 P0/P1：**{len(cov['unautomated_p0_p1_case_ids'])}** {cov['unautomated_p0_p1_case_ids'][:20]}",
            f"- 孤立自动化 ID（不在 TestLib）：**{len(cov['orphan_automation_case_ids'])}** {cov['orphan_automation_case_ids'][:20]}",
        ]

    if manifest.get("hard_errors") or manifest.get("warnings"):
        lines += ["", "## 检查发现", ""]
        for err in manifest.get("hard_errors", []):
            lines.append(f"- [ERROR] `{err['type']}` `{err['file']}:{err['line']}` — {err['message']}")
        for warn in manifest.get("warnings", []):
            loc = f"{warn.get('file', '')}:{warn['line']}" if "line" in warn else warn.get("file", warn.get("case_id", ""))
            lines.append(f"- [WARN] `{warn['type']}` `{loc}` — {warn['message']}")

    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_det = sub.add_parser("detect-stack", help="Read-only detect existing UI/API test stacks")
    p_det.add_argument("repo_dir", type=Path)

    p_scan = sub.add_parser("scan-index", help="Scan @testkit-case annotations and run hygiene checks")
    p_scan.add_argument("repo_dir", type=Path)
    p_scan.add_argument("--output", "-o", type=Path, required=True)
    p_scan.add_argument("--testlib", type=Path)
    p_scan.add_argument("--strict", action="store_true", help="Exit 2 on warnings as well as hard errors")

    p_ren = sub.add_parser("render-coverage", help="Render read-only Markdown coverage report from manifest")
    p_ren.add_argument("manifest", type=Path)
    p_ren.add_argument("--output", "-o", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "detect-stack":
        if not args.repo_dir.is_dir():
            print(f"ERROR: directory not found: {args.repo_dir}", file=sys.stderr)
            return 2
        print(json.dumps(detect_stack(args.repo_dir), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "scan-index":
        if not args.repo_dir.is_dir():
            print(f"ERROR: directory not found: {args.repo_dir}", file=sys.stderr)
            return 2
        manifest, protected = scan_index(args.repo_dir, testlib_dir=args.testlib)
        try:
            _protect_overwrite(args.output, protected)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(manifest["summary"], ensure_ascii=False))
        if manifest["hard_errors"]:
            return 2
        if args.strict and manifest["warnings"]:
            return 2
        return 0

    if args.cmd == "render-coverage":
        if not args.manifest.is_file():
            print(f"ERROR: manifest not found: {args.manifest}", file=sys.stderr)
            return 2
        try:
            _protect_overwrite(args.output, [args.manifest])
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        md = render_coverage_md(manifest)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(md, encoding="utf-8")
        print(f"OK: rendered {args.output}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
