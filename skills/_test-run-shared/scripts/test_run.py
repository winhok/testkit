#!/usr/bin/env python3
"""Freeze test scope, record observations, evaluate evidence, and migrate legacy reports.

This tool never executes business operations. Runtime tools remain responsible for
execution; hashes detect changes, not authenticity of external observations.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
from excel_cases import ExcelCaseError, extract_case_definitions


class ContractError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ContractError(message)


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"duplicate JSON key: {key}")
            result[key] = value
        return result
    def invalid_constant(value):
        raise ContractError(f"non-finite JSON value: {value}")
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique, parse_constant=invalid_constant)


def write_new(path, value):
    encoded = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(encoded)


def inside(root, name):
    require(isinstance(name, str) and name and "\\" not in name, "invalid relative path")
    path = Path(name)
    require(not path.is_absolute() and ".." not in path.parts, "path must stay inside root")
    resolved = (Path(root) / path).resolve()
    require(resolved.is_relative_to(Path(root).resolve()), "symlink escapes root")
    require(resolved.is_file(), f"missing file: {name}")
    return resolved


def stamp(value):
    require(isinstance(value, str), "timestamp must be a string")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(result.tzinfo is not None, "timestamp must include timezone")
    return result


def text(value, label):
    require(isinstance(value, str) and bool(value.strip()), f"{label} must be nonempty")


def ids(items, label):
    require(isinstance(items, list) and bool(items), f"{label} must be nonempty")
    result = {}
    for item in items:
        require(isinstance(item, dict), f"{label} item must be an object")
        key = item.get("id")
        require(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]+", key), f"invalid {label} id")
        require(key not in result, f"duplicate {label} id: {key}")
        result[key] = item
    return result


def _check_source_staleness(source, root, checks):
    try:
        current_digest = digest(inside(root, source["path"]))
    except ContractError:
        return True, False, {"reason": "source-missing-or-invalid"}
    if current_digest == source["sha256"]:
        return False, False, None
    policy = source.get("staleness_policy", "file-hash")
    frozen_defs = source.get("case_definition_hashes")
    if policy == "case-definitions" and isinstance(frozen_defs, dict):
        try:
            extracted = extract_case_definitions(inside(root, source["path"]), source.get("excel_config"))
        except (ExcelCaseError, ContractError, OSError):
            return True, False, {"reason": "unparseable-excel-conservative-stale"}
        current_defs = extracted["case_definition_hashes"]
        modified_case_ids = sorted(
            cid for cid, old_hash in frozen_defs.items() if cid in current_defs and current_defs[cid] != old_hash
        )
        deleted_case_ids = sorted(cid for cid in frozen_defs if cid not in current_defs)
        if not modified_case_ids and not deleted_case_ids:
            return False, True, None
        affected_case_ids = sorted(set(modified_case_ids) | set(deleted_case_ids))
        affected_check_ids = sorted(
            key for key, check in checks.items() if check["case_id"] in affected_case_ids
        )
        return True, False, {
            "modified_case_ids": modified_case_ids,
            "deleted_case_ids": deleted_case_ids,
            "affected_case_ids": affected_case_ids,
            "affected_check_ids": affected_check_ids,
        }
    return True, False, {"reason": "file-hash-changed"}


def _validate_data_requirements(check):
    reqs = check.get("data_requirements")
    if reqs is None:
        return
    require(isinstance(reqs, list), "data_requirements must be a list")
    seen = set()
    for item in reqs:
        require(isinstance(item, dict), "data_requirements item must be an object")
        did = item.get("id")
        require(isinstance(did, str) and re.fullmatch(r"[A-Za-z0-9_-]+", did), "invalid data_requirement id")
        require(did not in seen, f"duplicate data_requirement id in check: {did}")
        seen.add(did)
        require(item.get("kind") in {"reusable", "consumable"}, "data_requirement kind must be reusable or consumable")
        text(item.get("description"), "data_requirement description")
        if "exclusive_group" in item and item["exclusive_group"] is not None:
            text(item["exclusive_group"], "data_requirement exclusive_group")
        if "available" in item and item["available"] is not None:
            require(type(item["available"]) is bool, "data_requirement available must be boolean")
        if "precondition" in item and item["precondition"] is not None:
            require(isinstance(item["precondition"], str), "data_requirement precondition must be string")


def validate_scope(scope, root, *, verify_sources=True):
    require(isinstance(scope, dict), "scope must be an object")
    require(type(scope.get("schema_version")) is int and scope["schema_version"] == 1 and scope.get("kind") == "test-scope", "unsupported scope")
    text(scope.get("run_id"), "run_id")
    require(scope.get("mode") in {"local", "acceptance"}, "mode must be local or acceptance")
    sources = ids(scope.get("sources"), "sources")
    for source in sources.values():
        require(source.get("kind") in {"requirements", "cases", "strategy", "local-check", "runner-definition", "dataset"}, "invalid source kind")
        require(re.fullmatch(r"[0-9a-f]{64}", source.get("sha256", "")), "source hash required")
        policy = source.get("staleness_policy", "file-hash")
        require(policy in {"file-hash", "case-definitions"}, "invalid staleness_policy")
        if "excel_config" in source and source["excel_config"] is not None:
            require(isinstance(source["excel_config"], dict), "excel_config must be an object")
        if verify_sources and policy != "case-definitions":
            require(digest(inside(root, source["path"])) == source["sha256"], "source content changed")
    targets = ids(scope.get("targets"), "targets")
    for target in targets.values():
        text(target.get("build"), "target build anchor")
        text(target.get("environment"), "target environment")
        require(target.get("platform") in {"api", "web", "android", "ios"}, "invalid platform")
    capabilities = ids(scope.get("capabilities"), "capabilities")
    for cap in capabilities.values():
        require(cap.get("target_id") in targets, "unknown capability target")
        require(cap.get("availability") in {"unknown", "available", "limited", "unavailable"}, "invalid availability")
        require(cap.get("authorization") in {"unknown", "granted", "denied"}, "invalid authorization")
        text(cap.get("scope"), "capability scope")
        text(cap.get("basis"), "capability evidence or missing-information reason")
        stamp(cap.get("checked_at"))
        require(isinstance(cap.get("actions"), list) and bool(cap["actions"]) and set(cap["actions"]) <= {"read", "write"}, "capability actions required")
    checks = ids(scope.get("checks"), "checks")
    for check in checks.values():
        text(check.get("case_id"), "case_id")
        text(check.get("oracle"), "oracle")
        require(check.get("source_id") in sources, "unknown check source")
        require(check.get("target_id") in targets, "unknown check target")
        require(type(check.get("required")) is bool, "required must be boolean")
        require(check.get("effect") in {"read", "write"}, "effect must be read or write")
        require(check.get("cleanup") in {"required", "not-required"}, "cleanup declaration required")
        for key in ("depends_on", "capability_ids", "requirement_refs"):
            values = check.get(key)
            require(isinstance(values, list) and len(values) == len(set(values)), f"invalid {key}")
        _validate_data_requirements(check)
        require(bool(check["capability_ids"]), "each check requires scoped capability")
        require(set(check["capability_ids"]) <= capabilities.keys(), "unknown capability")
        require(all(capabilities[c]["target_id"] == check["target_id"] for c in check["capability_ids"]), "cross-target capability")
        require(any(check["effect"] in capabilities[c]["actions"] for c in check["capability_ids"]), "effect not covered by scoped capability")
        require(set(check["depends_on"]) <= checks.keys(), "unknown dependency")
        if scope["mode"] == "acceptance":
            require(bool(check["requirement_refs"]), "acceptance checks need requirement refs")
        binding = check.get("binding")
        require(isinstance(binding, dict), "binding required")
        require(binding.get("runner") in {"observation", "testkit-arazzo", "schemathesis", "pytest"}, "unsupported binding runner")
        text(binding.get("selector"), "binding selector")
        if binding["runner"] != "observation":
            require(binding.get("definition_source_id") in sources, "runner definition must be frozen")
            require(sources[binding["definition_source_id"]]["kind"] == "runner-definition", "binding definition has wrong source kind")
    if verify_sources:
        for source in sources.values():
            if source.get("staleness_policy") == "case-definitions":
                is_stale, _, _ = _check_source_staleness(source, root, checks)
                require(not is_stale, "source content changed")
    remaining = {key: len(check["depends_on"]) for key, check in checks.items()}
    followers = {key: [] for key in checks}
    for key, check in checks.items():
        for dependency in check["depends_on"]:
            followers[dependency].append(key)
    ready = deque(key for key, count in remaining.items() if count == 0)
    visited = 0
    while ready:
        visited += 1
        for key in followers[ready.popleft()]:
            remaining[key] -= 1
            if remaining[key] == 0:
                ready.append(key)
    require(visited == len(checks), "dependency cycle")
    require(any(c["required"] for c in checks.values()), "scope must contain required checks")
    if scope["mode"] == "acceptance":
        require(any(s["kind"] == "requirements" for s in sources.values()), "acceptance needs requirements snapshot")
        require(any(s["kind"] == "cases" for s in sources.values()), "acceptance needs cases snapshot")
        require(isinstance(scope.get("source_revision"), dict) and bool(scope["source_revision"]), "acceptance needs source revision")
        text(scope.get("scope_basis"), "confirmed scope basis")
        if verify_sources:
            case_ids = set()
            requirement_ids = set()
            for source in sources.values():
                if source["kind"] == "requirements":
                    content = inside(root, source["path"]).read_text(encoding="utf-8")
                    requirement_ids.update(re.findall(r"\b(?:REQ|AC)-[A-Za-z0-9_-]+\b", content))
                    match = re.search(r"<!--\s*testspec-context\s*(\{.*?\})\s*-->", content, re.S)
                    require(match is not None, "requirements need TestSpec context; migrate legacy context first")
                    context = json.loads(match.group(1))
                    require(context.get("context_schema_version") == 2 and context.get("source_revision") == scope["source_revision"], "requirements revision mismatch")
                if source["kind"] == "cases":
                    artifact = load(inside(root, source["path"]))
                    require(artifact.get("_context", {}).get("source_revision") == scope["source_revision"], "case revision mismatch")
                    require(artifact.get("_context", {}).get("context_schema_version") == 2, "migrate TestSpec context first")
                    case_ids.update(c["id"] for c in artifact["testcases"])
            require(all(c["case_id"] in case_ids for c in checks.values()), "unknown case in acceptance scope")
            require(all(set(c["requirement_refs"]) <= requirement_ids for c in checks.values()), "unknown requirement in acceptance scope")
    return checks


def freeze(draft, root, directory):
    scope = load(draft)
    require(isinstance(scope, dict), "scope draft must be an object")
    scope.update(schema_version=1, kind="test-scope")
    for source in scope.get("sources", []):
        source_path = inside(root, source["path"])
        source["sha256"] = digest(source_path)
        if source.get("staleness_policy") == "case-definitions":
            try:
                extracted = extract_case_definitions(source_path, source.get("excel_config"))
            except ExcelCaseError as exc:
                raise ContractError(str(exc)) from exc
            source["case_definition_hashes"] = extracted["case_definition_hashes"]
            source["excel_config"] = {
                "sheet": extracted["sheet"],
                "id_column": extracted["id_column"],
                "definition_fields": extracted["definition_fields"],
            }
    validate_scope(scope, root)
    scope["frozen_at"] = datetime.now(timezone.utc).isoformat()
    directory = Path(directory)
    require(directory.resolve().is_relative_to(Path(root).resolve()), "run directory escapes root")
    require(not directory.exists(), "choose a new run directory")
    directory.mkdir(parents=True)
    write_new(directory / "scope.json", scope)
    return {"scope_sha256": digest(directory / "scope.json"), "checks": len(scope["checks"])}


def pointer(value, locator):
    require(locator.startswith("/"), "observation selector must be a JSON pointer")
    for part in locator[1:].split("/"):
        require(re.search(r"~(?![01])", part) is None, "invalid JSON pointer escape")
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            require(re.fullmatch(r"0|[1-9][0-9]*", part) is not None, "invalid array index")
            require(int(part) < len(value), "array index outside evidence")
            value = value[int(part)]
        else:
            require(isinstance(value, dict) and part in value, "pointer does not resolve")
            value = value[part]
    return value


def outcome(raw, binding):
    require(isinstance(raw, dict), "raw result must be an object")
    runner, selector = binding["runner"], binding["selector"]
    if runner == "observation":
        item = pointer(raw, selector)
        require(isinstance(item, dict), "observation must be an object")
        require(item.get("status") in {"passed", "failed", "blocked", "skipped", "inconclusive", "error"}, "invalid observation status")
        text(item.get("actual"), "observed actual value")
        text(item.get("basis"), "observation basis")
        require(item.get("method") in {"tool", "human"}, "observation method required")
        return item["status"]
    require(type(raw.get("schema_version")) is int and raw["schema_version"] == 1 and raw.get("runner") == runner, "runner/schema mismatch")
    require(raw.get("status") in {"passed", "failed", "error"}, "invalid runner status")
    if runner == "schemathesis":
        require(selector == "suite", "Schemathesis envelope only proves suite result")
        code = raw.get("returncode")
        require(type(code) is int, "returncode required")
        require(raw["status"] == ({0: "passed", 1: "failed"}.get(code, "error")), "inconsistent exit status")
        return raw["status"]
    if runner == "testkit-arazzo":
        require(isinstance(raw.get("runs"), list) and all(isinstance(r, dict) for r in raw["runs"]), "invalid workflow runs")
        candidates = [r for r in raw["runs"] if r["workflow_id"] == selector and r.get("dataset_index") == binding.get("dataset_index")]
        require(len(candidates) == 1, "workflow/dataset must match exactly once")
        result = candidates[0]
        require(result["status"] in {"passed", "failed", "error"}, "invalid workflow status")
        require(isinstance(result.get("steps"), list) and result["steps"] and all(isinstance(s, dict) for s in result["steps"]), "invalid workflow steps")
        if result["status"] == "passed":
            require(all(s.get("status") == "passed" for s in result["steps"]), "workflow hides unsuccessful step")
        return result["status"]
    require(type(raw.get("exit_code")) is int, "pytest exit code required")
    require(raw["status"] == ({0: "passed", 1: "failed"}.get(raw["exit_code"], "error")), "inconsistent pytest exit status")
    # JUnit names are not reliably identical to native nodeids. A whole invocation
    # is the only trustworthy unit in the existing normalized envelope.
    require(selector == "suite", "legacy pytest envelope supports suite mapping only")
    require(raw.get("selected_nodeids") == binding.get("nodeids") and bool(binding.get("nodeids")), "pytest selection mismatch")
    summary = raw.get("summary")
    require(isinstance(summary, dict), "pytest summary required")
    for key in ("total", "passed", "failed", "errors", "skipped"):
        require(type(summary.get(key)) is int and summary[key] >= 0, "invalid pytest count")
    require(summary["total"] > 0, "zero-test pytest result")
    require(summary["total"] == sum(summary[k] for k in ("passed", "failed", "errors", "skipped")), "inconsistent pytest summary")
    if raw["status"] == "passed":
        require(raw["summary"].get("skipped", 0) == 0 and raw["summary"].get("errors", 0) == 0 and raw["summary"].get("failed", 0) == 0, "pytest suite incomplete")
    return raw["status"]


def provenance_issues(attempt, check, scope, root):
    """Keep native verdicts, but do not promote an unbound API report to acceptance."""
    if check["binding"]["runner"] == "observation" or not attempt.get("evidence"):
        return []
    raw = load(inside(root, attempt["evidence"][0]["path"]))
    execution = raw.get("execution")
    if not isinstance(execution, dict):
        return ["runner execution provenance missing; historical report cannot prove this run"]
    issues = []
    try:
        start, end = stamp(execution.get("started_at")), stamp(execution.get("finished_at"))
        if not stamp(attempt["started_at"]) <= start <= end <= stamp(attempt["finished_at"]):
            issues.append("runner execution time outside attempt")
        for key, expected in (("started_at", start), ("finished_at", end)):
            if key in raw and stamp(raw[key]) != expected:
                issues.append("runner timestamps contradict execution provenance")
    except (ValueError, TypeError):
        issues.append("runner timestamps missing or invalid")
    sources = {s["id"]: s for s in scope["sources"]}
    expected = sources[check["binding"]["definition_source_id"]]["sha256"]
    if execution.get("definition_sha256") != expected:
        issues.append("runner definition differs from frozen definition")
    input_hashes = execution.get('input_sha256')
    known_hashes = {s['sha256'] for s in sources.values() if s['kind'] in {'runner-definition', 'dataset'}}
    if not isinstance(input_hashes, list) or not input_hashes or not all(isinstance(h, str) for h in input_hashes):
        issues.append('runner input fingerprints missing or invalid')
    elif expected not in input_hashes or not set(input_hashes) <= known_hashes:
        issues.append('runner used inputs outside the frozen definition/dataset set')
    if execution.get("inputs_unchanged") is not True:
        issues.append("runner inputs changed during execution or stability unknown")
    target = next(t for t in scope["targets"] if t["id"] == check["target_id"])
    if not target.get("url") or execution.get("target_url") != target["url"]:
        issues.append("runner target URL differs or is unverified")
    return issues


def validate_attempt(attempt, scope, root, scope_hash):
    require(isinstance(attempt, dict), "attempt must be an object")
    require(attempt.get("schema_version") == 1 and attempt.get("kind") == "test-attempt", "invalid attempt")
    require(attempt.get("scope_sha256") == scope_hash, "attempt scope mismatch")
    checks = {c["id"]: c for c in scope["checks"]}
    require(attempt.get("check_id") in checks, "unknown attempt check")
    check = checks[attempt["check_id"]]
    text(attempt.get("id"), "attempt id")
    require(re.fullmatch(r"[A-Za-z0-9_-]+", attempt["id"]), "unsafe attempt id")
    start, end = stamp(attempt.get("started_at")), stamp(attempt.get("finished_at"))
    require(stamp(scope["frozen_at"]) <= start <= end <= datetime.now(timezone.utc), "execution predates scope or invalid/future interval")
    target = next(t for t in scope["targets"] if t["id"] == check["target_id"])
    require(attempt.get("target") == target, "attempt target mismatch")
    require(attempt.get("status") in {"passed", "failed", "blocked", "skipped", "inconclusive", "error"}, "invalid attempt status")
    require(attempt.get("cleanup_status") in {"passed", "failed", "not-required", "unknown"}, "invalid cleanup status")
    if check["cleanup"] == "required":
        require(attempt["cleanup_status"] != "not-required", "cleanup required by scope")
    capabilities = {c["id"]: c for c in scope["capabilities"]}
    if attempt["status"] in {"passed", "failed"}:
        require(all(capabilities[c]["authorization"] == "granted" and capabilities[c]["availability"] in {"available", "limited"} for c in check["capability_ids"]), "execution lacks capability/authorization")
    evidence = attempt.get("evidence", [])
    require(isinstance(evidence, list), "evidence must be a list")
    if attempt["status"] in {"passed", "failed"}:
        require(bool(evidence), "passed/failed requires evidence")
    else:
        text(attempt.get("reason"), "non-verdict reason")
    for entry in evidence:
        require(isinstance(entry, dict), "evidence entry must be an object")
        path = inside(root, entry["path"])
        require(digest(path) == entry["sha256"], "evidence content changed")
        require(start <= stamp(entry["collected_at"]) <= end, "evidence timestamp outside attempt")
        text(entry.get("collector"), "evidence collector")
    if evidence:
        raw = load(inside(root, evidence[0]["path"]))
        require(outcome(raw, check["binding"]) == attempt["status"], "attempt reinterprets raw result")
    if check["cleanup"] == "required" and attempt["cleanup_status"] == "passed":
        text(attempt.get("cleanup_basis"), "cleanup evidence basis")
    if "action_initiated" in attempt and attempt["action_initiated"] is not None:
        require(type(attempt["action_initiated"]) is bool, "action_initiated must be boolean")
        if attempt["status"] in {"passed", "failed"} and attempt["action_initiated"] is False:
            raise ContractError("passed/failed attempt cannot declare action_initiated=false")
    supersedes = attempt.get("supersedes_attempt_ids")
    has_unblock_basis = attempt.get("unblock_basis") is not None
    if supersedes is not None:
        require(isinstance(supersedes, list), "supersedes_attempt_ids must be a list")
        if supersedes:
            require(attempt["status"] == "passed", "only passed attempt may supersede pre-action blocked attempts")
            require(all(isinstance(s, str) and bool(s.strip()) for s in supersedes), "invalid supersedes_attempt_ids entry")
            require(len(supersedes) == len(set(supersedes)), "duplicate supersedes_attempt_ids")
            require(attempt["id"] not in supersedes, "attempt cannot supersede itself")
            text(attempt.get("unblock_basis"), "unblock_basis")
    if has_unblock_basis and not supersedes:
        raise ContractError("unblock_basis requires non-empty supersedes_attempt_ids")
    return check


def record(draft, root, directory):
    directory = Path(directory)
    require(directory.resolve().is_relative_to(Path(root).resolve()), "run directory escapes root")
    scope = load(inside(directory, "scope.json"))
    validate_scope(scope, root)
    attempt = load(draft)
    require(isinstance(attempt, dict), "attempt draft must be an object")
    scope_hash = digest(directory / "scope.json")
    require(attempt.get("kind", "test-attempt") == "test-attempt", "cannot register another record kind as attempt")
    require(attempt.get("scope_sha256", scope_hash) == scope_hash, "draft scope mismatch")
    attempt.update(schema_version=1, kind="test-attempt", scope_sha256=scope_hash)
    for evidence in attempt.get("evidence", []):
        evidence["sha256"] = digest(inside(root, evidence["path"]))
    validate_attempt(attempt, scope, root, attempt["scope_sha256"])
    supersedes = attempt.get("supersedes_attempt_ids") or []
    if supersedes:
        existing = {}
        attempts_dir = directory / "attempts"
        if attempts_dir.is_dir():
            for path in sorted(attempts_dir.glob("*.json")):
                item = load(path)
                existing[item["id"]] = item
        for prior_id in supersedes:
            require(prior_id in existing, f"supersedes unknown attempt id: {prior_id}")
            prior = existing[prior_id]
            require(prior["check_id"] == attempt["check_id"], f"cannot supersede attempt from another check: {prior_id}")
            require(prior["status"] == "blocked", f"cannot supersede non-blocked attempt: {prior_id}")
            require(prior.get("action_initiated") is False, f"cannot supersede attempt unless action_initiated is explicitly false: {prior_id}")
            require(stamp(prior["finished_at"]) <= stamp(attempt["started_at"]), f"superseding attempt must start after blocked attempt finished: {prior_id}")
    output = directory / "attempts" / (attempt["id"] + ".json")
    require(output.resolve().is_relative_to(directory.resolve()), "attempt output escapes run directory")
    write_new(output, attempt)
    return attempt


def _load_attempts(directory, scope, root, scope_hash, checks):
    attempts, seen = [], set()
    provenance = {}
    attempts_dir = directory / "attempts"
    if attempts_dir.is_dir():
        for path in sorted(attempts_dir.glob("*.json")):
            require(path.resolve().is_relative_to(directory.resolve()), "attempt symlink escapes run")
            item = load(path)
            validate_attempt(item, scope, root, scope_hash)
            require(item["id"] not in seen, "duplicate attempt id")
            seen.add(item["id"])
            attempts.append(item)
            provenance[item["id"]] = provenance_issues(item, checks[item["check_id"]], scope, root)
    return attempts, provenance


def _aggregate_checks(checks, attempts, provenance):
    results = {}
    for key, check in checks.items():
        rows = [a for a in attempts if a["check_id"] == key]
        statuses = {a["status"] for a in rows}
        status = "not-run"
        resolved_blocked_ids = []
        unblock_bases = []
        if rows:
            status = "passed" if statuses == {"passed"} else "failed" if "failed" in statuses else "error" if "error" in statuses else "blocked" if "blocked" in statuses else "inconclusive"
            if "passed" in statuses and len(statuses) > 1:
                non_passed = [a for a in rows if a["status"] != "passed"]
                passed_rows = [a for a in rows if a["status"] == "passed"]
                by_id = {a["id"]: a for a in rows}
                superseded = {}
                valid_unblock = (
                    all(
                        a["status"] == "blocked"
                        and a.get("action_initiated") is False
                        and a["cleanup_status"] in {"not-required", "passed"}
                        and not provenance[a["id"]]
                        for a in non_passed
                    )
                    and all(
                        p["cleanup_status"] in {"not-required", "passed"} and not provenance[p["id"]]
                        for p in passed_rows
                    )
                )
                if valid_unblock:
                    for p in passed_rows:
                        p_supersedes = p.get("supersedes_attempt_ids") or []
                        p_basis = p.get("unblock_basis")
                        if not p_supersedes or not p_basis:
                            continue
                        for pid in p_supersedes:
                            prior = by_id.get(pid)
                            if (
                                prior is not None
                                and prior["status"] == "blocked"
                                and stamp(prior["finished_at"]) <= stamp(p["started_at"])
                            ):
                                superseded[pid] = p_basis
                                if p_basis not in unblock_bases:
                                    unblock_bases.append(p_basis)
                    if all(a["id"] in superseded for a in non_passed):
                        status = "passed"
                        resolved_blocked_ids = [a["id"] for a in non_passed]
                    else:
                        status = "inconclusive"
                else:
                    status = "inconclusive"
            if any(a["cleanup_status"] in {"failed", "unknown"} for a in rows):
                status = "inconclusive"
            if any(provenance[a["id"]] for a in rows):
                status = "inconclusive"
        entry = {
            "status": status,
            "attempt_ids": [a["id"] for a in rows],
            "required": check["required"],
            "case_id": check["case_id"],
            "target_id": check["target_id"],
            "oracle": check["oracle"],
            "requirement_refs": check["requirement_refs"],
            "reasons": [a["reason"] for a in rows if a.get("reason")] + [reason for a in rows for reason in provenance[a["id"]]],
            "evidence": [e for a in rows for e in a.get("evidence", [])],
        }
        if resolved_blocked_ids:
            entry["resolved_blocked_attempt_ids"] = resolved_blocked_ids
            entry["unblock_bases"] = unblock_bases
        results[key] = entry
    # A dependent pass needs a prior successful dependency, not a later repair.
    for key, check in checks.items():
        for row in [a for a in attempts if a["check_id"] == key and a["status"] == "passed"]:
            for dep in check["depends_on"]:
                prior = [a for a in attempts if a["check_id"] == dep and a["status"] == "passed" and stamp(a["finished_at"]) <= stamp(row["started_at"])]
                if not prior or results[dep]["status"] != "passed":
                    results[key]["status"] = "inconclusive"
    # Propagate failed prerequisites regardless of source-list ordering.
    for _ in checks:
        changed = False
        for key, check in checks.items():
            if results[key]["status"] == "passed" and any(results[d]["status"] != "passed" for d in check["depends_on"]):
                results[key]["status"] = "inconclusive"
                changed = True
        if not changed:
            break
    return results


def _compute_coverage_breakdown(checks, results, attempts):
    req_keys = [key for key, check in checks.items() if check["required"]]
    required_total = len(req_keys)
    recorded_count = sum(1 for key in req_keys if results[key]["attempt_ids"])
    action_initiated = 0
    action_uninitiated = 0
    action_unknown = 0
    status_counts = {
        "passed_count": 0,
        "failed_count": 0,
        "blocked_count": 0,
        "inconclusive_count": 0,
        "error_count": 0,
        "not_run_count": 0,
    }
    for key in req_keys:
        st = results[key]["status"]
        count_key = st.replace("-", "_") + "_count"
        if count_key in status_counts:
            status_counts[count_key] += 1
        rows = [a for a in attempts if a["check_id"] == key]
        if not rows:
            continue
        if any(a.get("action_initiated") is True for a in rows):
            action_initiated += 1
        elif all(a.get("action_initiated") is False for a in rows):
            action_uninitiated += 1
        else:
            action_unknown += 1
    return {
        "required_total": required_total,
        "recorded_count": recorded_count,
        "unrecorded_count": required_total - recorded_count,
        "action_initiated_count": action_initiated,
        "action_uninitiated_count": action_uninitiated,
        "action_initiation_unknown_count": action_unknown,
        **status_counts,
    }


def evaluate(root, directory, current_targets):
    directory = Path(directory)
    require(directory.resolve().is_relative_to(Path(root).resolve()), "run directory escapes root")
    scope = load(inside(directory, "scope.json"))
    checks = validate_scope(scope, root, verify_sources=False)
    require("frozen_at" in scope, "scope not frozen")
    scope_hash = digest(directory / "scope.json")
    stale = []
    non_def_modified = []
    stale_details = {}
    for source in scope["sources"]:
        is_stale, non_def, detail = _check_source_staleness(source, root, checks)
        if is_stale:
            stale.append(source["id"])
            if detail:
                stale_details[source["id"]] = detail
        elif non_def:
            non_def_modified.append(source["id"])
    require(isinstance(current_targets, list), "current targets must be explicitly supplied")
    if current_targets != scope["targets"]:
        stale.append("targets")
        stale_details["targets"] = {"reason": "targets-changed"}
    attempts, provenance = _load_attempts(directory, scope, root, scope_hash, checks)
    results = _aggregate_checks(checks, attempts, provenance)
    breakdown = _compute_coverage_breakdown(checks, results, attempts)
    required = [v["status"] for v in results.values() if v["required"]]
    verdict = "passed" if all(s == "passed" for s in required) else "failed" if "failed" in required else "blocked" if any(s in {"not-run", "blocked"} for s in required) else "inconclusive"
    return {"schema_version": 1, "kind": "test-acceptance", "scope_sha256": scope_hash,
            "run_id": scope["run_id"], "targets": scope["targets"], "source_revision": scope.get("source_revision"),
            "mode": scope["mode"], "record_validity": "valid", "acceptance_status": "stale" if stale else verdict,
            "execution_status": "not-run" if not attempts else "recorded",
            "coverage_status": "complete" if all(v["attempt_ids"] for v in results.values() if v["required"]) else "partial",
            "coverage_breakdown": breakdown,
            "stale_sources": stale,
            "non_definition_modified_sources": non_def_modified,
            "stale_details": stale_details,
            "checks": results, "attempts_sha256": fingerprint(attempts),
            "limitations": ["Content hashes do not authenticate external facts; scope, targets and observations require supported provenance."]}


def run_status(root, directory):
    directory = Path(directory)
    require(directory.resolve().is_relative_to(Path(root).resolve()), "run directory escapes root")
    scope = load(inside(directory, "scope.json"))
    checks = validate_scope(scope, root, verify_sources=False)
    require("frozen_at" in scope, "scope not frozen")
    scope_hash = digest(directory / "scope.json")
    attempts, provenance = _load_attempts(directory, scope, root, scope_hash, checks)
    results = _aggregate_checks(checks, attempts, provenance)
    breakdown = _compute_coverage_breakdown(checks, results, attempts)
    last_updated_at = max((a["finished_at"] for a in attempts), default=scope["frozen_at"])
    checks_by_status = {}
    evidence_index = {}
    for key, val in results.items():
        checks_by_status.setdefault(val["status"], []).append(key)
        if val["evidence"]:
            evidence_index[key] = [e["path"] for e in val["evidence"] if isinstance(e, dict) and e.get("path")]
    pending_required = []
    for key, check in checks.items():
        if not check["required"] or results[key]["status"] == "passed":
            continue
        unmet_deps = [d for d in check["depends_on"] if results[d]["status"] != "passed"]
        pending_required.append({
            "check_id": key,
            "case_id": check["case_id"],
            "target_id": check["target_id"],
            "status": results[key]["status"],
            "blocked_reasons": results[key]["reasons"],
            "unmet_dependencies": unmet_deps,
            "ready_to_run": not unmet_deps,
        })
    optional_keys = [key for key, check in checks.items() if not check["required"]]
    optional_summary = {
        "total": len(optional_keys),
        "recorded": sum(1 for key in optional_keys if results[key]["attempt_ids"]),
        "passed": sum(1 for key in optional_keys if results[key]["status"] == "passed"),
    }
    return {
        "schema_version": 1,
        "kind": "test-run-status",
        "run_id": scope["run_id"],
        "mode": scope["mode"],
        "scope_sha256": scope_hash,
        "frozen_at": scope["frozen_at"],
        "last_updated_at": last_updated_at,
        "total_attempts": len(attempts),
        "coverage_breakdown": breakdown,
        "optional_summary": optional_summary,
        "checks_by_status": checks_by_status,
        "pending_required_checks": pending_required,
        "evidence_index": evidence_index,
    }


def plan_data(root, *, run_dir=None, scope_path=None):
    require((run_dir is not None) ^ (scope_path is not None), "supply exactly one of run_dir or scope_path")
    passed_checks = set()
    if run_dir is not None:
        directory = Path(run_dir)
        require(directory.resolve().is_relative_to(Path(root).resolve()), "run directory escapes root")
        scope = load(inside(directory, "scope.json"))
        checks = validate_scope(scope, root, verify_sources=False)
        scope_hash = digest(directory / "scope.json")
        attempts, provenance = _load_attempts(directory, scope, root, scope_hash, checks)
        results = _aggregate_checks(checks, attempts, provenance)
        passed_checks = {k for k, v in results.items() if v["status"] == "passed"}
    else:
        scope = load(scope_path)
        checks = validate_scope(scope, root, verify_sources=False)

    capabilities = {c["id"]: c for c in scope["capabilities"]}
    reusable_map = {}
    consumable_map = {}
    exclusive_map = {}

    for key, check in checks.items():
        for req in check.get("data_requirements") or []:
            did = req["id"]
            bucket_map = reusable_map if req["kind"] == "reusable" else consumable_map
            entry = bucket_map.setdefault(did, {
                "id": did,
                "description": req["description"],
                "precondition": req.get("precondition", ""),
                "available": req.get("available", True) if req.get("available") is not None else True,
                "check_ids": [],
                "case_ids": [],
            })
            if req.get("available") is False:
                entry["available"] = False
            if key not in entry["check_ids"]:
                entry["check_ids"].append(key)
            if check["case_id"] not in entry["case_ids"]:
                entry["case_ids"].append(check["case_id"])
            group = req.get("exclusive_group")
            if group:
                g_entry = exclusive_map.setdefault(group, {
                    "exclusive_group": group,
                    "check_ids": [],
                    "case_ids": [],
                    "data_ids": [],
                })
                if key not in g_entry["check_ids"]:
                    g_entry["check_ids"].append(key)
                if check["case_id"] not in g_entry["case_ids"]:
                    g_entry["case_ids"].append(check["case_id"])
                if did not in g_entry["data_ids"]:
                    g_entry["data_ids"].append(did)

    consumable_list = [
        {**entry, "required_quantity": len(entry["check_ids"])}
        for entry in sorted(consumable_map.values(), key=lambda x: x["id"])
    ]
    reusable_list = sorted(reusable_map.values(), key=lambda x: x["id"])
    exclusive_conflicts = [
        entry for entry in sorted(exclusive_map.values(), key=lambda x: x["exclusive_group"])
        if len(entry["check_ids"]) >= 2
    ]

    runnable_now = []
    blocked_by_prereqs = []
    for key, check in checks.items():
        if key in passed_checks:
            continue
        missing_caps = [
            cid for cid in check["capability_ids"]
            if capabilities[cid]["authorization"] != "granted"
            or capabilities[cid]["availability"] not in {"available", "limited"}
        ]
        unmet_deps = [d for d in check["depends_on"] if d not in passed_checks]
        unavailable_data = [
            req["id"] for req in (check.get("data_requirements") or [])
            if req.get("available") is False
        ]
        if not missing_caps and not unmet_deps and not unavailable_data:
            runnable_now.append(key)
        else:
            blocked_by_prereqs.append({
                "check_id": key,
                "case_id": check["case_id"],
                "missing_capabilities": missing_caps,
                "unmet_dependencies": unmet_deps,
                "unavailable_data": unavailable_data,
            })

    return {
        "schema_version": 1,
        "kind": "test-data-plan",
        "run_id": scope["run_id"],
        "reusable_data": reusable_list,
        "consumable_data": consumable_list,
        "exclusive_conflicts": exclusive_conflicts,
        "runnable_now_check_ids": runnable_now,
        "blocked_by_prerequisites": blocked_by_prereqs,
    }


def migrate(source, output=None):
    raw = load(source)
    require(isinstance(raw, dict), "legacy report must be an object")
    require(raw.get("kind") != "legacy-test-record", "already migrated")
    require(type(raw.get("schema_version")) is int and raw["schema_version"] == 1 and (raw.get("runner") in {"schemathesis", "pytest", "testkit-arazzo"} or "workflow_result" in raw), "unsupported legacy result")
    require(raw.get("status") in {"passed", "failed", "error"}, "invalid legacy status")
    result = {"schema_version": 1, "kind": "legacy-test-record", "original_sha256": digest(source),
              "original": raw, "historical_status": raw["status"], "acceptance_eligible": False,
              "missing": ["pre-execution scope", "verified target identity", "assertion bindings"],
              "migration": "Re-run under frozen scope for current acceptance; retain this as historical evidence."}
    if output:
        write_new(output, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("freeze", "record", "evaluate"):
        p = sub.add_parser(name)
        p.add_argument("--root", type=Path, required=True)
        p.add_argument("--run-dir", type=Path, required=True)
        if name != "evaluate":
            p.add_argument("--input", type=Path, required=True)
        else:
            p.add_argument("--current-targets", type=Path, required=True)
            p.add_argument("--output", type=Path)
    p_status = sub.add_parser("status")
    p_status.add_argument("--root", type=Path, required=True)
    p_status.add_argument("--run-dir", type=Path, required=True)
    p_status.add_argument("--output", type=Path)

    p_data = sub.add_parser("plan-data")
    p_data.add_argument("--root", type=Path, required=True)
    src_group = p_data.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--run-dir", type=Path)
    src_group.add_argument("--input", type=Path)
    p_data.add_argument("--output", type=Path)

    p = sub.add_parser("migrate")
    p.add_argument("--input", type=Path, required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "freeze":
            result = freeze(args.input, args.root, args.run_dir)
        elif args.action == "record":
            result = record(args.input, args.root, args.run_dir)
        elif args.action == "status":
            result = run_status(args.root, args.run_dir)
            if args.output:
                write_new(args.output, result)
        elif args.action == "plan-data":
            result = plan_data(args.root, run_dir=args.run_dir, scope_path=args.input)
            if args.output:
                write_new(args.output, result)
        elif args.action == "migrate":
            result = migrate(args.input, args.output)
        else:
            result = evaluate(args.root, args.run_dir, load(args.current_targets))
            if args.output:
                write_new(args.output, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("acceptance_status", "passed") == "passed" else 1
    except (ContractError, OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(json.dumps({"record_validity": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
