#!/usr/bin/env python3
"""Language-agnostic PRD formal verification & spec mutation helper for spec-verify.

Subcommands:
    detect-engines   Probe locally installed verification engines (TLC, Alloy, Z3, Hypothesis, stdlib BFS).
    run-mutations    Execute spec mutants against an executable .tla/.als/.py model (no shell=True).
    validate         Validate invariants.json schema, source SHA-256, and anti-hallucination honesty gates.
    render           Render invariants.json into a read-only Markdown summary.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

VALID_ENGINES = frozenset(
    {"tlc", "alloy", "python-z3", "python-hypothesis", "python-bfs", "static-only"}
)
VALID_VERIFICATION_MODES = frozenset({"tool-verified", "unverified-static"})
VALID_CATEGORIES = frozenset(
    {
        "state-transition",
        "financial",
        "concurrency",
        "permission",
        "boundary",
        "idempotency",
        "data-integrity",
    }
)
VALID_PRIORITIES = frozenset({"P0", "P1", "P2", "P3"})
VALID_STATUSES = frozenset(
    {"verified", "counterexample-found", "weak-invariant", "unverified-static"}
)
VALID_HANDOFFS = frozenset({"product-question", "p0-test-point"})

INV_ID_RE = re.compile(r"^INV-\d+$")
Q_ID_RE = re.compile(r"^Q-\d+$")
USER_HOME_RE = re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)")
PARSE_ERROR_RE = re.compile(
    r"(?:SyntaxError|IndentationError|TabError|Parse error|Parsing or semantic analysis failed"
    r"|Lexical error|Syntax error|was expecting|Encountered \")",
    re.IGNORECASE,
)
COMPANION_SUFFIXES = frozenset({".cfg", ".tla", ".als", ".py"})


def _iter_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)


def _normalize_sha256(value: str) -> str:
    raw = value.strip().lower()
    if raw.startswith("sha256:"):
        raw = raw[len("sha256:") :]
    return raw


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_safe_relative_path(raw: str) -> bool:
    if not raw or not raw.strip():
        return False
    if USER_HOME_RE.search(raw):
        return False
    if raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", raw):
        return False
    parts = re.split(r"[\\/]+", raw)
    return ".." not in parts


def _detect_jar(env_var: str, common_names: tuple[str, ...]) -> str | None:
    env_val = os.environ.get(env_var, "").strip()
    if env_val and Path(env_val).is_file():
        return env_val
    search_dirs = [
        Path.cwd(),
        Path.cwd() / "tools",
        Path("/opt"),
        Path("/usr/local/lib"),
    ]
    for base in search_dirs:
        if not base.is_dir():
            continue
        for name in common_names:
            candidate = base / name
            if candidate.is_file():
                return str(candidate)
    return None


def detect_engines() -> dict[str, Any]:
    java_path = shutil.which("java")
    tlc_bin = shutil.which("tlc")
    tlc_jar = _detect_jar("TLA2TOOLS_JAR", ("tla2tools.jar",))
    tlc_available = bool(tlc_bin or (java_path and tlc_jar))

    alloy_bin = shutil.which("alloy")
    alloy_jar = _detect_jar("ALLOY_JAR", ("alloy.jar", "org.alloytools.alloy.dist.jar"))
    alloy_available = bool(alloy_bin or (java_path and alloy_jar))

    python_z3 = importlib.util.find_spec("z3") is not None
    python_hypothesis = importlib.util.find_spec("hypothesis") is not None
    python_bfs = True

    if tlc_available:
        recommended = "tlc"
    elif alloy_available:
        recommended = "alloy"
    elif python_z3:
        recommended = "python-z3"
    elif python_hypothesis:
        recommended = "python-hypothesis"
    else:
        recommended = "python-bfs"

    return {
        "engines": {
            "tlc": {
                "available": tlc_available,
                "binary": tlc_bin,
                "jar": tlc_jar if (java_path and tlc_jar) else None,
            },
            "alloy": {
                "available": alloy_available,
                "binary": alloy_bin,
                "jar": alloy_jar if (java_path and alloy_jar) else None,
            },
            "java": {
                "available": bool(java_path),
                "binary": java_path,
            },
            "python_z3": {"available": python_z3},
            "python_hypothesis": {"available": python_hypothesis},
            "python_bfs": {"available": python_bfs},
        },
        "recommended_engine": recommended,
    }


def _build_cmd(template_args: list[str], model_path: Path) -> list[str]:
    model_str = str(model_path)
    if any("{model}" in arg for arg in template_args):
        return [arg.replace("{model}", model_str) for arg in template_args]
    return [*template_args, model_str]


def _stage_model_dir(src_dir: Path, dst_dir: Path, exclude_paths: set[Path]) -> None:
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in sorted(src_dir.iterdir()):
        if not item.is_file() or item.suffix.lower() not in COMPANION_SUFFIXES:
            continue
        if item.resolve() in exclude_paths:
            continue
        shutil.copy2(item, dst_dir / item.name)


def _execute_model(
    template_args: list[str], model_path: Path, timeout_sec: int, cwd: Path
) -> tuple[str, int | None, str]:
    cmd = _build_cmd(template_args, model_path)
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        return "timeout", None, f"timed out after {timeout_sec}s"
    except OSError as exc:
        return "exec-error", None, str(exc)

    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
    snippet = (proc.stderr or proc.stdout or "").strip()
    if len(snippet) > 400:
        snippet = snippet[:400] + "..."
    if proc.returncode == 0:
        return "passed", proc.returncode, snippet
    if PARSE_ERROR_RE.search(combined):
        return "parse-error", proc.returncode, snippet
    return "failed", proc.returncode, snippet


def run_mutations(
    model_path: Path,
    mutations_path: Path,
    cmd_template: str,
    timeout_sec: int = 30,
    output_path: Path | None = None,
    strict: bool = False,
) -> tuple[dict[str, Any], int]:
    if not model_path.is_file():
        return {"error": f"model file not found: {model_path}"}, 2
    if not mutations_path.is_file():
        return {"error": f"mutations file not found: {mutations_path}"}, 2

    try:
        template_args = shlex.split(cmd_template)
    except ValueError as exc:
        return {"error": f"invalid --cmd template: {exc}"}, 2
    if not template_args:
        return {"error": "--cmd template must not be empty"}, 2

    try:
        spec = json.loads(mutations_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"error": f"failed to parse mutations JSON: {exc}"}, 2

    mutants = spec.get("mutations")
    if not isinstance(mutants, list):
        return {"error": "mutations JSON must contain a 'mutations' list"}, 2

    original_text = model_path.read_text(encoding="utf-8")
    model_name = model_path.name
    is_python_model = model_path.suffix.lower() == ".py"
    exclude_paths = {mutations_path.resolve()}
    if output_path is not None:
        exclude_paths.add(output_path.resolve())
    results: list[dict[str, Any]] = []
    by_invariant: dict[str, dict[str, int]] = {}

    with tempfile.TemporaryDirectory(prefix="spec-verify-mut-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        baseline_dir = tmp_root / "baseline"
        _stage_model_dir(model_path.parent, baseline_dir, exclude_paths)
        baseline_copy = baseline_dir / model_name
        baseline_copy.write_text(original_text, encoding="utf-8")

        base_state, base_rc, base_msg = _execute_model(
            template_args, baseline_copy, timeout_sec, baseline_dir
        )
        if base_state != "passed":
            report = {
                "schema_version": 1,
                "model_file": model_name,
                "baseline_passed": False,
                "baseline_state": base_state,
                "baseline_exit_code": base_rc,
                "baseline_output": base_msg,
                "total": len(mutants),
                "killed": 0,
                "survived": 0,
                "timeout": 0,
                "apply_error": 0,
                "kill_rate": 0.0,
                "by_invariant": {},
                "results": [],
            }
            if output_path is not None:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            return report, 2

        killed = survived = timeout_count = apply_error = 0
        for idx, item in enumerate(mutants, start=1):
            if not isinstance(item, dict):
                apply_error += 1
                results.append(
                    {
                        "id": f"SM-{idx}",
                        "invariant_id": "",
                        "status": "apply-error",
                        "reason": "mutation entry must be an object",
                    }
                )
                continue

            mut_id = str(item.get("id") or f"SM-{idx}")
            inv_id = str(item.get("invariant_id") or "")
            desc = str(item.get("description") or "")
            target = item.get("target")
            replacement = item.get("replacement")

            inv_bucket = by_invariant.setdefault(
                inv_id or "UNSCOPED",
                {"total": 0, "killed": 0, "survived": 0, "timeout": 0, "apply_error": 0},
            )
            inv_bucket["total"] += 1

            if (
                not isinstance(target, str)
                or not target
                or not isinstance(replacement, str)
            ):
                apply_error += 1
                inv_bucket["apply_error"] += 1
                results.append(
                    {
                        "id": mut_id,
                        "invariant_id": inv_id,
                        "description": desc,
                        "status": "apply-error",
                        "reason": "target must be a non-empty string and replacement must be a string",
                    }
                )
                continue

            match_count = original_text.count(target)
            if match_count == 0:
                apply_error += 1
                inv_bucket["apply_error"] += 1
                results.append(
                    {
                        "id": mut_id,
                        "invariant_id": inv_id,
                        "description": desc,
                        "status": "apply-error",
                        "reason": "target snippet not found in model",
                    }
                )
                continue
            if match_count > 1:
                apply_error += 1
                inv_bucket["apply_error"] += 1
                results.append(
                    {
                        "id": mut_id,
                        "invariant_id": inv_id,
                        "description": desc,
                        "status": "apply-error",
                        "reason": f"target snippet matched {match_count} times; must be unique",
                    }
                )
                continue

            mutated_text = original_text.replace(target, replacement, 1)
            if is_python_model:
                try:
                    ast.parse(mutated_text, filename=model_name)
                except SyntaxError as exc:
                    apply_error += 1
                    inv_bucket["apply_error"] += 1
                    results.append(
                        {
                            "id": mut_id,
                            "invariant_id": inv_id,
                            "description": desc,
                            "status": "apply-error",
                            "reason": f"mutated Python model has syntax error: {exc.msg}",
                        }
                    )
                    continue

            mut_dir = tmp_root / f"m_{idx}"
            _stage_model_dir(model_path.parent, mut_dir, exclude_paths)
            mut_copy = mut_dir / model_name
            mut_copy.write_text(mutated_text, encoding="utf-8")

            run_state, rc, output = _execute_model(
                template_args, mut_copy, timeout_sec, mut_dir
            )
            reason = None
            if run_state == "timeout":
                status = "timeout"
                timeout_count += 1
                inv_bucket["timeout"] += 1
            elif run_state == "parse-error":
                status = "apply-error"
                apply_error += 1
                inv_bucket["apply_error"] += 1
                reason = "engine reported syntax/parse error"
            elif run_state == "failed":
                status = "killed"
                killed += 1
                inv_bucket["killed"] += 1
            elif run_state == "passed":
                status = "survived"
                survived += 1
                inv_bucket["survived"] += 1
            else:
                status = "apply-error"
                apply_error += 1
                inv_bucket["apply_error"] += 1

            entry: dict[str, Any] = {
                "id": mut_id,
                "invariant_id": inv_id,
                "description": desc,
                "status": status,
                "exit_code": rc,
                "output_excerpt": output,
            }
            if reason:
                entry["reason"] = reason
            results.append(entry)

    total = len(mutants)
    evaluated = killed + survived
    kill_rate = round(killed / evaluated, 4) if evaluated > 0 else 0.0
    report = {
        "schema_version": 1,
        "model_file": model_name,
        "baseline_passed": True,
        "total": total,
        "killed": killed,
        "survived": survived,
        "timeout": timeout_count,
        "apply_error": apply_error,
        "kill_rate": kill_rate,
        "by_invariant": by_invariant,
        "results": results,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    exit_code = 0
    if apply_error > 0:
        exit_code = 2
    elif strict and survived > 0:
        exit_code = 2
    return report, exit_code


def validate_invariants(
    invariants_path: Path,
    canonical_path: Path | None = None,
    mutation_report_path: Path | None = None,
    strict: bool = False,
) -> tuple[dict[str, Any], int]:
    errors: list[str] = []
    warnings: list[str] = []

    if not invariants_path.is_file():
        return {"valid": False, "errors": [f"file not found: {invariants_path}"], "warnings": []}, 2

    try:
        data = json.loads(invariants_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"valid": False, "errors": [f"invalid JSON: {exc}"], "warnings": []}, 2

    if not isinstance(data, dict):
        return {"valid": False, "errors": ["root must be a JSON object"], "warnings": []}, 2

    for text in _iter_strings(data):
        if USER_HOME_RE.search(text):
            errors.append(f"privacy violation: absolute user-home path leaked: {text[:80]}")
            break

    if data.get("schema_version") != 1:
        errors.append("schema_version must be 1")

    change_id = data.get("change_id")
    if not isinstance(change_id, str) or not change_id.strip():
        errors.append("change_id must be a non-empty string")

    source_file = data.get("source_file")
    if not isinstance(source_file, str) or not _is_safe_relative_path(source_file):
        errors.append("source_file must be a safe relative path (no '..', no absolute path)")

    source_sha = data.get("source_sha256")
    if not isinstance(source_sha, str) or not re.match(
        r"^(?:sha256:)?[0-9a-fA-F]{64}$", source_sha.strip()
    ):
        errors.append("source_sha256 must be a valid 64-hex SHA-256 digest (optionally prefixed with 'sha256:')")
    elif canonical_path is not None:
        if not canonical_path.is_file():
            errors.append(f"canonical file not found: {canonical_path}")
        else:
            actual = _sha256_file(canonical_path)
            if _normalize_sha256(source_sha) != actual:
                errors.append(
                    f"source_sha256 mismatch: expected {actual}, got {_normalize_sha256(source_sha)}"
                )

    engine = data.get("engine")
    if engine not in VALID_ENGINES:
        errors.append(f"engine must be one of {sorted(VALID_ENGINES)}")

    mode = data.get("verification_mode")
    if mode not in VALID_VERIFICATION_MODES:
        errors.append(f"verification_mode must be one of {sorted(VALID_VERIFICATION_MODES)}")

    open_questions = data.get("open_questions", [])
    question_ids: set[str] = set()
    if not isinstance(open_questions, list):
        errors.append("open_questions must be a list when provided")
    else:
        for idx, q in enumerate(open_questions, start=1):
            if not isinstance(q, dict):
                errors.append(f"open_questions[{idx}] must be an object")
                continue
            qid = q.get("id")
            if not isinstance(qid, str) or not Q_ID_RE.match(qid):
                errors.append(f"open_questions[{idx}].id must match ^Q-\\d+$")
                continue
            question_ids.add(qid)
            if not isinstance(q.get("question"), str) or not q["question"].strip():
                errors.append(f"open_questions[{idx}].question must be non-empty")

    invariants = data.get("invariants")
    if not isinstance(invariants, list) or not invariants:
        errors.append("invariants must be a non-empty list")
        invariants = []

    mutation_report: dict[str, Any] | None = None
    report_by_invariant: dict[str, Any] = {}
    if mutation_report_path is not None:
        if not mutation_report_path.is_file():
            errors.append(f"mutation report not found: {mutation_report_path}")
        else:
            try:
                loaded_report = json.loads(mutation_report_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"invalid mutation report JSON: {exc}")
            else:
                if not isinstance(loaded_report, dict):
                    errors.append("mutation report root must be a JSON object")
                elif loaded_report.get("baseline_passed") is not True:
                    errors.append("mutation report baseline_passed must be true")
                elif not isinstance(loaded_report.get("by_invariant"), dict):
                    errors.append("mutation report by_invariant must be an object")
                else:
                    mutation_report = loaded_report
                    report_by_invariant = loaded_report["by_invariant"]

    seen_ids: set[str] = set()
    has_verified = False
    is_static = engine == "static-only" or mode == "unverified-static"

    for idx, inv in enumerate(invariants, start=1):
        prefix = f"invariants[{idx}]"
        if not isinstance(inv, dict):
            errors.append(f"{prefix} must be an object")
            continue

        inv_id = inv.get("id")
        if not isinstance(inv_id, str) or not INV_ID_RE.match(inv_id):
            errors.append(f"{prefix}.id must match ^INV-\\d+$")
        elif inv_id in seen_ids:
            errors.append(f"duplicate invariant id: {inv_id}")
        else:
            seen_ids.add(inv_id)
            prefix = inv_id

        for field in ("title", "rule"):
            val = inv.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{prefix}.{field} must be a non-empty string")

        if inv.get("category") not in VALID_CATEGORIES:
            errors.append(f"{prefix}.category must be one of {sorted(VALID_CATEGORIES)}")

        if inv.get("priority") not in VALID_PRIORITIES:
            errors.append(f"{prefix}.priority must be one of {sorted(VALID_PRIORITIES)}")

        status = inv.get("verification_status")
        if status not in VALID_STATUSES:
            errors.append(f"{prefix}.verification_status must be one of {sorted(VALID_STATUSES)}")
            continue

        if is_static and status == "verified":
            errors.append(
                f"{prefix}: honesty gate violation — cannot mark 'verified' under engine={engine} / mode={mode}"
            )

        if status == "verified":
            has_verified = True
            mut = inv.get("spec_mutation")
            if not isinstance(mut, dict):
                errors.append(f"{prefix}: 'verified' requires spec_mutation summary object")
            else:
                total = mut.get("total")
                killed = mut.get("killed")
                if not isinstance(total, int) or isinstance(total, bool) or total < 1:
                    errors.append(f"{prefix}: spec_mutation.total must be integer >= 1")
                if not isinstance(killed, int) or isinstance(killed, bool) or killed < 1:
                    errors.append(f"{prefix}: 'verified' requires spec_mutation.killed >= 1")
                if (
                    isinstance(total, int)
                    and isinstance(killed, int)
                    and not isinstance(total, bool)
                    and not isinstance(killed, bool)
                    and killed < total
                ):
                    msg = f"{prefix}: spec_mutation killed {killed}/{total} (< 100%); consider 'weak-invariant'"
                    if strict:
                        errors.append(msg)
                    else:
                        warnings.append(msg)
                if mutation_report is not None and isinstance(inv_id, str) and inv_id:
                    bucket = report_by_invariant.get(inv_id)
                    if not isinstance(bucket, dict):
                        errors.append(f"{prefix}: missing from mutation report by_invariant")
                    else:
                        if bucket.get("total") != total or bucket.get("killed") != killed:
                            errors.append(
                                f"{prefix}: spec_mutation ({killed}/{total}) mismatches mutation report "
                                f"({bucket.get('killed')}/{bucket.get('total')})"
                            )
                        if bucket.get("apply_error", 0) != 0:
                            errors.append(
                                f"{prefix}: mutation report has apply_error={bucket.get('apply_error')}"
                            )
                        if strict and bucket.get("survived", 0) != 0:
                            errors.append(
                                f"{prefix}: strict gate violation — mutation report has survived={bucket.get('survived')}"
                            )

        if status == "counterexample-found":
            ce = inv.get("counterexample")
            if not isinstance(ce, dict):
                errors.append(f"{prefix}: 'counterexample-found' requires counterexample object")
            else:
                if not isinstance(ce.get("summary"), str) or not ce["summary"].strip():
                    errors.append(f"{prefix}.counterexample.summary must be non-empty")
                trace = ce.get("trace")
                if not isinstance(trace, list) or not trace:
                    errors.append(f"{prefix}.counterexample.trace must be a non-empty list")
                handoff = ce.get("handoff")
                if handoff not in VALID_HANDOFFS:
                    errors.append(
                        f"{prefix}.counterexample.handoff must be one of {sorted(VALID_HANDOFFS)}"
                    )
                elif handoff == "product-question":
                    qid = ce.get("question_id")
                    if not isinstance(qid, str) or qid not in question_ids:
                        errors.append(
                            f"{prefix}.counterexample.question_id '{qid}' not found in open_questions"
                        )

    if strict and has_verified and mutation_report_path is None:
        errors.append(
            "strict gate violation: 'verified' invariants require --mutation-report to cross-check real execution"
        )

    valid = not errors
    return {"valid": valid, "errors": errors, "warnings": warnings}, (0 if valid else 2)


def render_markdown(data: dict[str, Any]) -> str:
    lines: list[str] = [
        f"# 规约不变量验证报告 — `{data.get('change_id', 'unknown')}`",
        "",
        f"- **来源文档**: `{data.get('source_file', '')}`",
        f"- **来源 SHA-256**: `{data.get('source_sha256', '')}`",
        f"- **验证引擎**: `{data.get('engine', '')}`",
        f"- **验证模式**: `{data.get('verification_mode', '')}`",
        "",
    ]

    if data.get("verification_mode") == "unverified-static":
        lines.extend(
            [
                "> **提示**：当前为 `unverified-static`（未经过真实求解器/状态机执行），不变量不可视作已完成形式化证明。",
                "",
            ]
        )

    lines.extend(
        [
            "## 核心不变量清单",
            "",
            "| ID | Priority | Category | Status | Spec Mutants Killed | Rule |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )

    for inv in data.get("invariants", []):
        mut = inv.get("spec_mutation")
        if isinstance(mut, dict) and "killed" in mut and "total" in mut:
            mut_cell = f"{mut['killed']}/{mut['total']}"
        else:
            mut_cell = "-"
        rule = str(inv.get("rule", "")).replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| `{inv.get('id', '')}` | `{inv.get('priority', '')}` | `{inv.get('category', '')}` "
            f"| `{inv.get('verification_status', '')}` | {mut_cell} | {rule} |"
        )

    open_questions = data.get("open_questions", [])
    ce_by_q: dict[str, dict[str, Any]] = {}
    p0_points: list[dict[str, Any]] = list(data.get("p0_test_points", []))

    for inv in data.get("invariants", []):
        ce = inv.get("counterexample")
        if isinstance(ce, dict):
            if ce.get("handoff") == "product-question" and ce.get("question_id"):
                ce_by_q[str(ce["question_id"])] = {"inv_id": inv.get("id"), **ce}
            elif ce.get("handoff") == "p0-test-point":
                p0_points.append(
                    {
                        "invariant_id": inv.get("id"),
                        "summary": ce.get("summary", ""),
                        "trace": ce.get("trace", []),
                    }
                )

    lines.extend(["", "## 业务反例与待确认问题（`Q-*`）", ""])
    if not open_questions:
        lines.append("无待产品确认问题。")
    else:
        for q in open_questions:
            qid = q.get("id", "")
            lines.append(f"- **`{qid}`**：{q.get('question', '')}")
            ce = ce_by_q.get(qid)
            if ce:
                lines.append(f"  - 来源不变量：`{ce.get('inv_id', '')}` — {ce.get('summary', '')}")
                trace = ce.get("trace", [])
                if trace:
                    trace_str = " → ".join(str(step) for step in trace)
                    lines.append(f"  - 反例路径：{trace_str}")

    lines.extend(["", "## 高危 P0 测试点（供 `testspec` 消费）", ""])
    if not p0_points:
        lines.append("无额外反例衍生 P0 测试点。")
    else:
        for pt in p0_points:
            if isinstance(pt, str):
                lines.append(f"- {pt}")
            elif isinstance(pt, dict):
                inv_ref = pt.get("invariant_id", "")
                summary = pt.get("summary") or pt.get("title") or ""
                prefix = f"`{inv_ref}`：" if inv_ref else ""
                lines.append(f"- {prefix}{summary}")
                trace = pt.get("trace") or []
                if trace:
                    lines.append(f"  - 复现路径：{' → '.join(str(s) for s in trace)}")

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("detect-engines", help="Probe available local verification engines.")

    mut_p = sub.add_parser("run-mutations", help="Run spec mutants against a model file.")
    mut_p.add_argument("--model", required=True, type=Path)
    mut_p.add_argument("--mutations", required=True, type=Path)
    mut_p.add_argument("--cmd", required=True, help="Command template containing {model}; no shell=True.")
    mut_p.add_argument("--timeout", type=int, default=30)
    mut_p.add_argument("--output", type=Path)
    mut_p.add_argument("--strict", action="store_true")

    val_p = sub.add_parser("validate", help="Validate invariants.json contract and honesty gates.")
    val_p.add_argument("input", type=Path)
    val_p.add_argument("--canonical", type=Path)
    val_p.add_argument("--mutation-report", type=Path)
    val_p.add_argument("--strict", action="store_true")

    ren_p = sub.add_parser("render", help="Render invariants.json to read-only Markdown.")
    ren_p.add_argument("input", type=Path)
    ren_p.add_argument("--output", required=True, type=Path)

    args = parser.parse_args(argv)

    if args.command == "detect-engines":
        print(json.dumps(detect_engines(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "run-mutations":
        report, code = run_mutations(
            model_path=args.model,
            mutations_path=args.mutations,
            cmd_template=args.cmd,
            timeout_sec=args.timeout,
            output_path=args.output,
            strict=args.strict,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return code

    if args.command == "validate":
        result, code = validate_invariants(
            invariants_path=args.input,
            canonical_path=args.canonical,
            mutation_report_path=args.mutation_report,
            strict=args.strict,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code

    if args.command == "render":
        if not args.input.is_file():
            print(json.dumps({"error": f"file not found: {args.input}"}), file=sys.stderr)
            return 2
        try:
            data = json.loads(args.input.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"invalid JSON: {exc}"}), file=sys.stderr)
            return 2
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(render_markdown(data), encoding="utf-8")
        print(json.dumps({"rendered": str(args.output)}, ensure_ascii=False))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
