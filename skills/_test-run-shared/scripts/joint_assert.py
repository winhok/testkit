#!/usr/bin/env python3
"""Cross-platform joint assertion evaluator producing test_run.py-compatible observation.json.

Binds UI, API, and authorized read-only query observations to a single business record
with automatic redaction, async window checks, and field-level diffs.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_REDACT_KEYS = frozenset(
    {
        "password",
        "passwd",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "client_secret",
        "cookie",
        "authorization",
        "api_key",
        "apikey",
        "phone",
        "mobile",
        "id_card",
        "bank_card",
    }
)
SECRET_VALUE_RE = re.compile(
    r"(?:\bBearer\s+[A-Za-z0-9._\-]{12,}\b|\bsk-[A-Za-z0-9_\-]{12,}\b|\bgh[pousr]_[A-Za-z0-9]{16,}\b|\bAKIA[0-9A-Z]{16}\b)"
)
SUPPORTED_OPS = frozenset({"eq", "ne", "gte", "lte", "in", "exists", "delta_eq"})


class JointAssertError(ValueError):
    """Raised when a joint assertion input spec is invalid."""


def _parse_stamp(value: str, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise JointAssertError(f"{label} must be a timezone-aware ISO timestamp string")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise JointAssertError(f"{label} must include timezone")
    return dt


def _redact_value(value: Any, sensitive_keys: set[str], counter: list[int]) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            kl = str(k).lower()
            if kl in sensitive_keys or any(tok in kl for tok in ("password", "secret", "token", "cookie", "api_key")):
                out[k] = "[REDACTED]"
                counter[0] += 1
            else:
                out[k] = _redact_value(v, sensitive_keys, counter)
        return out
    if isinstance(value, list):
        return [_redact_value(item, sensitive_keys, counter) for item in value]
    if isinstance(value, str) and SECRET_VALUE_RE.search(value):
        counter[0] += 1
        return "[REDACTED]"
    return value


def _resolve_path(data: Any, path_expr: str) -> tuple[bool, Any]:
    if not isinstance(path_expr, str) or not path_expr.strip():
        return False, None
    cur = data
    if path_expr.startswith("/"):
        parts = path_expr[1:].split("/")
        for part in parts:
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(cur, list):
                if not re.fullmatch(r"0|[1-9][0-9]*", part):
                    return False, None
                idx = int(part)
                if idx >= len(cur):
                    return False, None
                cur = cur[idx]
            elif isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return False, None
        return True, cur
    for part in path_expr.split("."):
        if isinstance(cur, list) and part.isdigit():
            idx = int(part)
            if idx >= len(cur):
                return False, None
            cur = cur[idx]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def evaluate_joint_assertion(spec: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise JointAssertError("spec must be a JSON object")
    corr_key = spec.get("correlation_key")
    corr_val = spec.get("correlation_value")
    if not isinstance(corr_key, str) or not corr_key.strip():
        raise JointAssertError("correlation_key must be a non-empty string")
    if corr_val is None or (isinstance(corr_val, str) and not corr_val.strip()):
        raise JointAssertError("correlation_value must be non-empty")

    raw_layers = spec.get("layers")
    if not isinstance(raw_layers, dict) or not raw_layers:
        raise JointAssertError("layers must be a non-empty object")

    assertions = spec.get("assertions")
    if not isinstance(assertions, list) or not assertions:
        raise JointAssertError("assertions must be a non-empty list")

    extra_redact = spec.get("redact_fields") or []
    if not isinstance(extra_redact, list):
        raise JointAssertError("redact_fields must be a list")
    sensitive_keys = {k.lower() for k in DEFAULT_REDACT_KEYS} | {str(k).lower() for k in extra_redact}
    redaction_counter = [0]

    # Authorize & redact layers
    auth_issues: list[str] = []
    redacted_layers: dict[str, Any] = {}
    layer_meta: dict[str, dict[str, Any]] = {}
    correlation_matched = True
    correlation_mismatches: list[dict[str, Any]] = []

    for lname, lobj in raw_layers.items():
        if not isinstance(lobj, dict):
            raise JointAssertError(f"layer '{lname}' must be an object")
        if lname == "readonly_query":
            basis = lobj.get("authorization_basis")
            if not isinstance(basis, str) or not basis.strip():
                auth_issues.append("readonly_query layer is missing authorization_basis")
        l_corr = lobj.get("correlation_value")
        if l_corr != corr_val:
            correlation_matched = False
            correlation_mismatches.append(
                {"layer": lname, "expected": corr_val, "actual": l_corr}
            )
        layer_meta[lname] = lobj
        redacted_layers[lname] = _redact_value(lobj.get("data", {}), sensitive_keys, redaction_counter)

    # Check async observation window
    async_within_window = True
    async_issues: list[dict[str, Any]] = []
    async_cfg = spec.get("async_window")
    if async_cfg is not None:
        if not isinstance(async_cfg, dict):
            raise JointAssertError("async_window must be an object")
        action_at = _parse_stamp(async_cfg.get("action_at"), "async_window.action_at")
        max_wait = async_cfg.get("max_wait_seconds")
        if not _is_number(max_wait) or max_wait < 0:
            raise JointAssertError("async_window.max_wait_seconds must be a non-negative number")
        deadline = action_at + timedelta(seconds=float(max_wait))
        for lname, lobj in layer_meta.items():
            obs_raw = lobj.get("observed_at")
            if not obs_raw:
                continue
            obs_at = _parse_stamp(obs_raw, f"layers.{lname}.observed_at")
            elapsed = round((obs_at - action_at).total_seconds(), 3)
            if obs_at < action_at:
                async_within_window = False
                async_issues.append(
                    {
                        "layer": lname,
                        "code": "OBSERVED_BEFORE_ACTION",
                        "elapsed_seconds": elapsed,
                        "max_wait_seconds": max_wait,
                    }
                )
            elif obs_at > deadline:
                async_within_window = False
                async_issues.append(
                    {
                        "layer": lname,
                        "code": "ASYNC_TIMEOUT",
                        "elapsed_seconds": elapsed,
                        "max_wait_seconds": max_wait,
                    }
                )

    diffs: list[dict[str, Any]] = []
    checks_passed = 0
    checks_failed = 0

    for idx, rule in enumerate(assertions, start=1):
        if not isinstance(rule, dict):
            raise JointAssertError(f"assertions[{idx}] must be an object")
        aid = str(rule.get("id") or f"JA-{idx}")
        desc = str(rule.get("description") or "")
        lname = rule.get("layer")
        path_expr = rule.get("path")
        op = rule.get("op")
        expected = rule.get("expected")

        if lname not in raw_layers:
            raise JointAssertError(f"{aid}: unknown layer '{lname}'")
        if op not in SUPPORTED_OPS:
            raise JointAssertError(f"{aid}: unsupported op '{op}'")

        raw_found, raw_actual = _resolve_path(raw_layers[lname].get("data", {}), path_expr)
        _, red_actual = _resolve_path(redacted_layers[lname], path_expr)

        diff_entry: dict[str, Any] = {
            "id": aid,
            "description": desc,
            "layer": lname,
            "path": path_expr,
            "op": op,
            "expected": expected,
            "actual": red_actual if raw_found else None,
        }

        passed = False
        err: str | None = None
        if op == "exists":
            passed = raw_found and raw_actual is not None
            if not passed:
                err = "path not found or null"
        elif not raw_found:
            err = f"path '{path_expr}' not found in layer '{lname}'"
        elif op == "eq":
            passed = raw_actual == expected
        elif op == "ne":
            passed = raw_actual != expected
        elif op == "gte":
            if _is_number(raw_actual) and _is_number(expected):
                passed = raw_actual >= expected
            else:
                err = "gte requires numeric actual and expected"
        elif op == "lte":
            if _is_number(raw_actual) and _is_number(expected):
                passed = raw_actual <= expected
            else:
                err = "lte requires numeric actual and expected"
        elif op == "in":
            if isinstance(expected, list):
                passed = raw_actual in expected
            else:
                err = "in requires expected list"
        elif op == "delta_eq":
            base_layer = rule.get("baseline_layer")
            base_path = rule.get("baseline_path")
            if base_layer not in raw_layers:
                raise JointAssertError(f"{aid}: unknown baseline_layer '{base_layer}'")
            b_found, b_raw = _resolve_path(raw_layers[base_layer].get("data", {}), base_path)
            _, b_red = _resolve_path(redacted_layers[base_layer], base_path)
            diff_entry["baseline_actual"] = b_red if b_found else None
            if not b_found:
                err = f"baseline path '{base_path}' not found in layer '{base_layer}'"
            elif not (_is_number(raw_actual) and _is_number(b_raw) and _is_number(expected)):
                err = "delta_eq requires numeric actual, baseline_actual, and expected"
            else:
                delta = round(raw_actual - b_raw, 6)
                diff_entry["actual_delta"] = delta
                passed = delta == expected

        diff_entry["passed"] = passed
        if err:
            diff_entry["error"] = err
        diffs.append(diff_entry)
        if passed:
            checks_passed += 1
        else:
            checks_failed += 1

    if auth_issues:
        status = "inconclusive"
        actual_summary = "; ".join(auth_issues)
    elif not correlation_matched or not async_within_window or checks_failed > 0:
        status = "failed"
        parts = []
        if not correlation_matched:
            parts.append(f"correlation mismatch ({len(correlation_mismatches)})")
        if not async_within_window:
            parts.append(f"async window violation ({len(async_issues)})")
        if checks_failed > 0:
            parts.append(f"{checks_failed}/{len(diffs)} joint assertions failed")
        actual_summary = "; ".join(parts)
    else:
        status = "passed"
        actual_summary = f"all {checks_passed} joint assertions passed for {corr_key}={corr_val}"

    return {
        "schema_version": 1,
        "kind": "joint-observation",
        "assertion": {
            "status": status,
            "actual": actual_summary,
            "basis": f"joint_assert across layers={','.join(sorted(raw_layers))} ({corr_key}={corr_val})",
            "method": "tool",
        },
        "joint_details": {
            "correlation_key": corr_key,
            "correlation_value": corr_val,
            "correlation_matched": correlation_matched,
            "correlation_mismatches": correlation_mismatches,
            "async_within_window": async_within_window,
            "async_issues": async_issues,
            "auth_issues": auth_issues,
            "checks_passed": checks_passed,
            "checks_failed": checks_failed,
            "redacted_fields_count": redaction_counter[0],
            "diffs": diffs,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_eval = sub.add_parser("evaluate", help="Evaluate joint assertions and emit observation.json.")
    p_eval.add_argument("--input", required=True, type=Path)
    p_eval.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        if not args.input.is_file():
            raise JointAssertError(f"input file not found: {args.input}")
        spec = json.loads(args.input.read_text(encoding="utf-8"))
        result = evaluate_joint_assertion(spec)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "output": str(args.output.name),
                    "status": result["assertion"]["status"],
                    "checks_passed": result["joint_details"]["checks_passed"],
                    "checks_failed": result["joint_details"]["checks_failed"],
                    "redacted_fields_count": result["joint_details"]["redacted_fields_count"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if result["assertion"]["status"] == "passed" else 1
    except (JointAssertError, OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
