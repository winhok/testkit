#!/usr/bin/env python3
"""Opt-in pre-release mutation spot-checker for TestKit's core gate scripts.

Supports:
  - `ast` engine (default fallback, stdlib-only): flips gate-critical comparisons
    and boolean operators in an isolated temp copy and emits whitebox-audit-compatible
    `generic-json` output.
  - `mutmut` engine (when installed): delegates to mutmut in a temp workspace.

Usage:
  python scripts/run_mutation_spotcheck.py --target spec_verify --max-mutants 15 --output report.json
  python scripts/run_mutation_spotcheck.py --all --max-mutants 10
  python scripts/run_mutation_spotcheck.py --source path/to/mod.py --test path/to/test_mod.py
"""
from __future__ import annotations

import argparse
import ast
import concurrent.futures
import copy
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

TARGETS: dict[str, dict[str, Any]] = {
    "test_run": {
        "copy_dir": "skills/_test-run-shared",
        "extra_dirs": ["skills/defect-verification"],
        "source": "skills/_test-run-shared/scripts/test_run.py",
        "tests": [
            "skills/_test-run-shared/tests/test_test_run.py",
            "skills/_test-run-shared/tests/test_execution_enhancements.py",
        ],
    },
    "spec_verify": {
        "copy_dir": "skills/spec-verify",
        "extra_dirs": [],
        "source": "skills/spec-verify/scripts/spec_verify.py",
        "tests": ["skills/spec-verify/tests/test_spec_verify.py"],
    },
    "whitebox_audit": {
        "copy_dir": "skills/whitebox-audit",
        "extra_dirs": [],
        "source": "skills/whitebox-audit/scripts/whitebox_audit.py",
        "tests": ["skills/whitebox-audit/tests/test_whitebox_audit.py"],
    },
    "graduate_audit": {
        "copy_dir": "skills/test-graduate",
        "extra_dirs": [],
        "source": "skills/test-graduate/scripts/graduate_audit.py",
        "tests": ["skills/test-graduate/tests/test_graduate_audit.py"],
    },
}

CMP_FLIPS: dict[type[ast.cmpop], tuple[type[ast.cmpop], str]] = {
    ast.LtE: (ast.Lt, "CmpFlip: <= -> <"),
    ast.Lt: (ast.LtE, "CmpFlip: < -> <="),
    ast.GtE: (ast.Gt, "CmpFlip: >= -> >"),
    ast.Gt: (ast.GtE, "CmpFlip: > -> >="),
    ast.Eq: (ast.NotEq, "CmpFlip: == -> !="),
    ast.NotEq: (ast.Eq, "CmpFlip: != -> =="),
    ast.Is: (ast.IsNot, "CmpFlip: is -> is not"),
    ast.IsNot: (ast.Is, "CmpFlip: is not -> is"),
    ast.In: (ast.NotIn, "CmpFlip: in -> not in"),
    ast.NotIn: (ast.In, "CmpFlip: not in -> in"),
}

BOOL_FLIPS: dict[type[ast.boolop], tuple[type[ast.boolop], str]] = {
    ast.And: (ast.Or, "BoolFlip: and -> or"),
    ast.Or: (ast.And, "BoolFlip: or -> and"),
}


def _is_main_guard(node: ast.Compare) -> bool:
    return (
        isinstance(node.left, ast.Name)
        and node.left.id == "__name__"
        and len(node.comparators) == 1
        and isinstance(node.comparators[0], ast.Constant)
        and node.comparators[0].value == "__main__"
    )


def _collect_ast_sites(tree: ast.AST) -> list[dict[str, Any]]:
    sites: list[dict[str, Any]] = []
    for idx, node in enumerate(ast.walk(tree)):
        if isinstance(node, ast.Compare):
            if _is_main_guard(node):
                continue
            for op_idx, op in enumerate(node.ops):
                flip = CMP_FLIPS.get(type(op))
                if flip is not None:
                    sites.append(
                        {
                            "kind": "cmp",
                            "node_index": idx,
                            "op_index": op_idx,
                            "line": int(getattr(node, "lineno", 0)),
                            "mutator": flip[1].split(":", 1)[0],
                            "description": flip[1],
                            "new_op": flip[0],
                        }
                    )
        elif isinstance(node, ast.BoolOp):
            flip = BOOL_FLIPS.get(type(node.op))
            if flip is not None:
                sites.append(
                    {
                        "kind": "bool",
                        "node_index": idx,
                        "op_index": 0,
                        "line": int(getattr(node, "lineno", 0)),
                        "mutator": flip[1].split(":", 1)[0],
                        "description": flip[1],
                        "new_op": flip[0],
                    }
                )
    sites.sort(key=lambda s: (s["line"], s["node_index"], s["op_index"]))
    return sites


def _apply_ast_site(base_tree: ast.AST, site: dict[str, Any]) -> str:
    tree = copy.deepcopy(base_tree)
    nodes = list(ast.walk(tree))
    target = nodes[site["node_index"]]
    if site["kind"] == "cmp":
        target.ops[site["op_index"]] = site["new_op"]()
    else:
        target.op = site["new_op"]()
    ast.fix_missing_locations(tree)
    return ast.unparse(tree) + "\n"


def _select_even_sample(sites: list[dict[str, Any]], max_mutants: int) -> list[dict[str, Any]]:
    if max_mutants <= 0 or len(sites) <= max_mutants:
        return sites
    step = len(sites) / max_mutants
    chosen: list[dict[str, Any]] = []
    seen: set[int] = set()
    for i in range(max_mutants):
        idx = min(int(i * step), len(sites) - 1)
        if idx not in seen:
            seen.add(idx)
            chosen.append(sites[idx])
    return chosen


def _stage_workspace(
    dst: Path,
    *,
    copy_dir: str | None,
    extra_dirs: list[str],
    custom_source: Path | None,
    custom_tests: list[Path],
) -> tuple[Path, list[Path]]:
    if custom_source is not None:
        src_dst = dst / custom_source.name
        shutil.copy2(custom_source, src_dst)
        test_dsts: list[Path] = []
        for t in custom_tests:
            td = dst / t.name
            shutil.copy2(t, td)
            test_dsts.append(td)
        return src_dst, test_dsts

    assert copy_dir is not None
    shutil.copytree(REPO_ROOT / copy_dir, dst / copy_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in extra_dirs:
        shutil.copytree(REPO_ROOT / extra, dst / extra, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return dst / copy_dir, []


def _run_tests(test_cmds: list[list[str]], cwd: Path, timeout_sec: int) -> tuple[str, int | None]:
    for cmd in test_cmds:
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
        except subprocess.TimeoutExpired:
            return "timeout", None
        if proc.returncode != 0:
            return "killed", proc.returncode
    return "survived", 0


def run_ast_spotcheck(
    *,
    label: str,
    rel_source: str,
    source_path: Path,
    copy_dir: str | None,
    extra_dirs: list[str],
    test_rel_paths: list[str],
    custom_tests: list[Path] | None = None,
    max_mutants: int = 15,
    timeout_sec: int = 20,
    workers: int = 4,
) -> tuple[dict[str, Any], int]:
    original_src = source_path.read_text(encoding="utf-8")
    base_tree = ast.parse(original_src, filename=source_path.name)
    all_sites = _collect_ast_sites(base_tree)
    sites = _select_even_sample(all_sites, max_mutants)

    def _build_test_cmds(work_root: Path) -> list[list[str]]:
        if custom_tests is not None:
            return [[sys.executable, str(work_root / t.name)] for t in custom_tests]
        return [[sys.executable, str(work_root / rel)] for rel in test_rel_paths]

    with tempfile.TemporaryDirectory(prefix=f"spotcheck-{label}-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        base_dir = tmp_root / "baseline"
        base_dir.mkdir(parents=True, exist_ok=True)
        _stage_workspace(
            base_dir,
            copy_dir=copy_dir,
            extra_dirs=extra_dirs,
            custom_source=source_path if custom_tests is not None else None,
            custom_tests=custom_tests or [],
        )
        base_status, base_rc = _run_tests(_build_test_cmds(base_dir), base_dir, timeout_sec)
        if base_status != "survived":
            return {
                "schema_version": 1,
                "engine": "ast",
                "target": label,
                "source": rel_source,
                "baseline_passed": False,
                "baseline_exit_code": base_rc,
                "summary": {"total": 0, "killed": 0, "survived": 0, "timeout": 0, "mutation_score": 0.0},
                "mutants": [],
            }, 2

        def _eval_one(pair: tuple[int, dict[str, Any]]) -> dict[str, Any]:
            idx, site = pair
            mut_dir = tmp_root / f"m_{idx}"
            mut_dir.mkdir(parents=True, exist_ok=True)
            _stage_workspace(
                mut_dir,
                copy_dir=copy_dir,
                extra_dirs=extra_dirs,
                custom_source=source_path if custom_tests is not None else None,
                custom_tests=custom_tests or [],
            )
            mut_src_path = (mut_dir / source_path.name) if custom_tests is not None else (mut_dir / rel_source)
            try:
                mutated_code = _apply_ast_site(base_tree, site)
                ast.parse(mutated_code, filename=source_path.name)
            except SyntaxError:
                return {
                    "id": f"{label.upper()}-{idx}",
                    "file": rel_source,
                    "line": site["line"],
                    "mutator": site["mutator"],
                    "status": "ignored",
                    "description": site["description"],
                }
            mut_src_path.write_text(mutated_code, encoding="utf-8")
            status, _ = _run_tests(_build_test_cmds(mut_dir), mut_dir, timeout_sec)
            return {
                "id": f"{label.upper()}-{idx}",
                "file": rel_source,
                "line": site["line"],
                "mutator": site["mutator"],
                "status": status,
                "description": site["description"],
            }

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            mutants = list(pool.map(_eval_one, enumerate(sites, start=1)))

    killed = sum(1 for m in mutants if m["status"] == "killed")
    survived = sum(1 for m in mutants if m["status"] == "survived")
    timed_out = sum(1 for m in mutants if m["status"] == "timeout")
    denom = killed + survived + timed_out
    score = round((killed + timed_out) / denom, 4) if denom > 0 else 0.0

    return {
        "schema_version": 1,
        "engine": "ast",
        "target": label,
        "source": rel_source,
        "baseline_passed": True,
        "total_candidate_sites": len(all_sites),
        "summary": {
            "total": len(mutants),
            "killed": killed,
            "survived": survived,
            "timeout": timed_out,
            "mutation_score": score,
        },
        "mutants": mutants,
    }, 0


def _has_mutmut() -> bool:
    return shutil.which("mutmut") is not None or importlib.util.find_spec("mutmut") is not None


def _run_mutmut_check(source_path: Path, test_paths: list[Path], timeout_sec: int) -> tuple[dict[str, Any], int]:
    if not _has_mutmut():
        return {
            "error": "mutmut is not installed. Install with `uv pip install \"mutmut<3\"` or use --engine ast/auto."
        }, 2
    runner_cmd = " && ".join(f"{sys.executable} {t}" for t in test_paths)
    with tempfile.TemporaryDirectory(prefix="mutmut-spotcheck-") as tmp:
        tmp_root = Path(tmp)
        proc = subprocess.run(
            ["mutmut", "run", f"--paths-to-mutate={source_path}", f"--runner={runner_cmd}"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=timeout_sec * 10,
        )
        summary_proc = subprocess.run(
            ["mutmut", "results"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        (tmp_root / "results.txt").write_text(summary_proc.stdout, encoding="utf-8")
        return {
            "schema_version": 1,
            "engine": "mutmut",
            "source": str(source_path.name),
            "exit_code": proc.returncode,
            "results_excerpt": summary_proc.stdout[:2000],
            "mutants": [],
        }, 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--target", choices=sorted(TARGETS))
    mode.add_argument("--all", action="store_true")
    mode.add_argument("--source", type=Path)
    parser.add_argument("--test", action="append", default=[], type=Path, help="Test file(s) for --source mode.")
    parser.add_argument("--engine", choices=("auto", "ast", "mutmut"), default="auto")
    parser.add_argument("--max-mutants", type=int, default=15)
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    use_mutmut = args.engine == "mutmut" or (args.engine == "auto" and _has_mutmut())

    if args.source is not None:
        if not args.source.is_file() or not args.test:
            print(json.dumps({"error": "--source requires an existing file and at least one --test file"}), file=sys.stderr)
            return 2
        if args.engine == "mutmut":
            report, code = _run_mutmut_check(args.source, args.test, args.timeout)
        else:
            report, code = run_ast_spotcheck(
                label=args.source.stem,
                rel_source=args.source.name,
                source_path=args.source,
                copy_dir=None,
                extra_dirs=[],
                test_rel_paths=[],
                custom_tests=args.test,
                max_mutants=args.max_mutants,
                timeout_sec=args.timeout,
                workers=args.workers,
            )
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return code

    target_names = sorted(TARGETS) if args.all else [args.target]
    if args.engine == "mutmut" and not _has_mutmut():
        print(json.dumps({"error": "mutmut is not installed. Install with `uv pip install \"mutmut<3\"` or use --engine ast/auto."}), file=sys.stderr)
        return 2

    all_mutants: list[dict[str, Any]] = []
    per_target: list[dict[str, Any]] = []
    exit_code = 0
    for name in target_names:
        cfg = TARGETS[name]
        if use_mutmut and args.engine == "mutmut":
            rep, code = _run_mutmut_check(
                REPO_ROOT / cfg["source"],
                [REPO_ROOT / t for t in cfg["tests"]],
                args.timeout,
            )
        else:
            rep, code = run_ast_spotcheck(
                label=name,
                rel_source=cfg["source"],
                source_path=REPO_ROOT / cfg["source"],
                copy_dir=cfg["copy_dir"],
                extra_dirs=cfg["extra_dirs"],
                test_rel_paths=cfg["tests"],
                max_mutants=args.max_mutants,
                timeout_sec=args.timeout,
                workers=args.workers,
            )
        per_target.append(rep)
        all_mutants.extend(rep.get("mutants", []))
        if code != 0:
            exit_code = code

    if len(target_names) == 1:
        combined = per_target[0]
    else:
        killed = sum(m["status"] == "killed" for m in all_mutants)
        survived = sum(m["status"] == "survived" for m in all_mutants)
        timed_out = sum(m["status"] == "timeout" for m in all_mutants)
        denom = killed + survived + timed_out
        combined = {
            "schema_version": 1,
            "engine": "mutmut" if (use_mutmut and args.engine == "mutmut") else "ast",
            "targets": per_target,
            "summary": {
                "total": len(all_mutants),
                "killed": killed,
                "survived": survived,
                "timeout": timed_out,
                "mutation_score": round((killed + timed_out) / denom, 4) if denom > 0 else 0.0,
            },
            "mutants": all_mutants,
        }

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(combined, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(combined, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
