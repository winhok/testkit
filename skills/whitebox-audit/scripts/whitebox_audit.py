#!/usr/bin/env python3
"""Language-agnostic coverage, mutation, and white-box test audit helper.

Subcommands:
    collect   Parse unified diff + LCOV/Cobertura/JaCoCo/Go coverage + Stryker/PITest/
              cargo-mutants/generic mutation reports (+ optional L3 test hygiene scan)
              into normalized whitebox-evidence.json (supports --redact-source for QA).
    validate  Validate whitebox-audit.json against evidence, invariants, and privacy gates.
    render    Render whitebox-audit.json into a readable Markdown report.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

USER_HOME_RE = re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)")
SECRET_RE = re.compile(
    r"(?:\bsk-[A-Za-z0-9]{16,}\b|\bghp_[A-Za-z0-9]{20,}\b|\bAKIA[0-9A-Z]{16}\b|\bBearer\s+[A-Za-z0-9._\-]{16,}\b)"
)
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
GO_BLOCK_RE = re.compile(r"^(.+?):(\d+)\.\d+,(\d+)\.\d+\s+(\d+)\s+(\d+)\s*$")

VALID_AUDIT_LEVELS = frozenset({"L1", "L2", "L3"})
VALID_VERDICTS = frozenset({"pass", "conditional-pass", "block"})
VALID_PRIORITIES = frozenset({"P0", "P1", "P2", "P3"})
VALID_DISPOSITIONS = frozenset(
    {
        "must-fix-unit-test",
        "qa-targeted-regression",
        "both",
        "equivalent-or-low-risk",
    }
)

SKIP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:test|it|describe)\.skip\s*\("),
    re.compile(r"\b(?:xit|xdescribe)\s*\("),
    re.compile(r"@pytest\.mark\.skip\b"),
    re.compile(r"@unittest\.skip\b"),
    re.compile(r"@(?:Disabled|Ignore)\b"),
    re.compile(r"\bt\.Skip(?:f|Now)?\s*\("),
)
ASSERT_RE = re.compile(
    r"(?:\bassert\b|\bexpect\s*\(|\bassertEquals\s*\(|\bassertTrue\s*\(|\bassertFalse\s*\("
    r"|\bassertNotNull\s*\(|\bassertNull\s*\(|\bassertThrows\s*\(|\bassertThat\s*\("
    r"|\brequire\.[A-Z]\w*\s*\(|\bpytest\.raises\s*\(|\bt\.(?:Error|Errorf|Fatal|Fatalf)\s*\()"
)
MOCK_RE = re.compile(
    r"(?:\bmock\b|\bMagicMock\b|\bAsyncMock\b|\bpatch\s*\(|\bjest\.fn\b|\bvi\.fn\b"
    r"|\bspyOn\s*\(|\bstub\s*\(|\bMockito\b|\bwhen\s*\(|\bcreateMock\b"
    r"|\bunittest\.mock\b|\bsinon\.|\bgomock\b)",
    re.IGNORECASE,
)
LOW_SIGNAL_MUTATORS = (
    "stringliteral",
    "logging",
    "logger",
    "console",
    "tostring",
    "hashcode",
)
TEST_FILE_EXTS = frozenset(
    {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".java", ".kt", ".go", ".rs", ".cs"}
)


def _iter_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)


def _normalize_path(raw: str) -> str:
    p = raw.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _is_safe_rel_path(raw: str) -> bool:
    if not raw or not raw.strip():
        return False
    if USER_HOME_RE.search(raw):
        return False
    if raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", raw):
        return False
    return ".." not in re.split(r"[\\/]+", raw)


def _safe_display_path(raw: str, redact: bool) -> str:
    norm = _normalize_path(raw)
    if redact and (not _is_safe_rel_path(norm)):
        parts = [part for part in norm.split("/") if part and part != ".."]
        if len(parts) >= 3:
            return "/".join(parts[-3:])
        return parts[-1] if parts else "unknown"
    return norm


def _resolve_against_diff(raw_path: str, diff_paths: set[str]) -> str:
    norm = _normalize_path(raw_path)
    if not diff_paths:
        return norm
    if norm in diff_paths:
        return norm
    matches = [
        dp
        for dp in diff_paths
        if dp.endswith("/" + norm) or norm.endswith("/" + dp)
    ]
    if len(matches) == 1:
        return matches[0]
    return norm


def _compress_ranges(lines: list[int]) -> list[str]:
    if not lines:
        return []
    ordered = sorted(set(lines))
    ranges: list[str] = []
    start = prev = ordered[0]
    for ln in ordered[1:]:
        if ln == prev + 1:
            prev = ln
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = ln
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ranges


def _normalize_mutation_status(raw: str) -> str:
    s = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if s in {"killed", "caught", "caughtmutant"}:
        return "killed"
    if s in {"survived", "missed", "missedmutant"}:
        return "survived"
    if s in {"no_coverage", "nocoverage", "not_covered", "uncovered"}:
        return "no_coverage"
    if s in {"timeout", "timed_out"}:
        return "timeout"
    return "ignored"


def _is_low_signal(mutator: str, description: str) -> bool:
    hay = f"{mutator} {description}".lower()
    return any(tok in hay for tok in LOW_SIGNAL_MUTATORS)


def parse_unified_diff(path: Path) -> dict[str, set[int]]:
    text = path.read_text(encoding="utf-8")
    diff_map: dict[str, set[int]] = {}
    current_file: str | None = None
    next_line = 0
    in_hunk = False

    for line in text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip().split("\t", 1)[0]
            if target == "/dev/null":
                current_file = None
            else:
                target = target.replace("\\", "/")
                if target.startswith(("b/", "a/")):
                    target = target[2:]
                current_file = _normalize_path(target)
                diff_map.setdefault(current_file, set())
            in_hunk = False
            continue

        if line.startswith("diff --git "):
            in_hunk = False
            continue

        hunk = HUNK_RE.match(line)
        if hunk and current_file is not None:
            next_line = int(hunk.group(1))
            count = int(hunk.group(2)) if hunk.group(2) is not None else 1
            in_hunk = count > 0
            continue

        if in_hunk and current_file is not None:
            if line.startswith("+") and not line.startswith("+++"):
                diff_map[current_file].add(next_line)
                next_line += 1
            elif line.startswith("-") and not line.startswith("---"):
                continue
            elif line.startswith("\\"):
                continue
            else:
                next_line += 1

    return {k: v for k, v in diff_map.items() if v}


def _merge_line_hits(store: dict[str, dict[int, bool]], file_path: str, line_no: int, covered: bool) -> None:
    if line_no <= 0:
        return
    bucket = store.setdefault(file_path, {})
    bucket[line_no] = bucket.get(line_no, False) or covered


def _parse_lcov(text: str, diff_paths: set[str], store: dict[str, dict[int, bool]]) -> None:
    current: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("SF:"):
            current = _resolve_against_diff(line[3:], diff_paths)
        elif line.startswith("DA:") and current is not None:
            parts = line[3:].split(",")
            if len(parts) >= 2:
                try:
                    ln = int(parts[0])
                    hits = int(parts[1])
                except ValueError:
                    continue
                _merge_line_hits(store, current, ln, hits > 0)
        elif line == "end_of_record":
            current = None


def _parse_go_cover(text: str, diff_paths: set[str], store: dict[str, dict[int, bool]]) -> None:
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("mode:"):
            continue
        match = GO_BLOCK_RE.match(line)
        if not match:
            continue
        file_path = _resolve_against_diff(match.group(1), diff_paths)
        start_ln = int(match.group(2))
        end_ln = int(match.group(3))
        count = int(match.group(5))
        covered = count > 0
        for ln in range(start_ln, max(start_ln, end_ln) + 1):
            _merge_line_hits(store, file_path, ln, covered)


def _parse_cobertura(root: ET.Element, diff_paths: set[str], store: dict[str, dict[int, bool]]) -> None:
    for cls in root.findall(".//class"):
        filename = cls.attrib.get("filename", "").strip()
        if not filename:
            continue
        resolved = _resolve_against_diff(filename, diff_paths)
        for ln_el in cls.findall("./lines/line"):
            try:
                ln = int(ln_el.attrib["number"])
                hits = int(float(ln_el.attrib.get("hits", "0")))
            except (KeyError, ValueError):
                continue
            _merge_line_hits(store, resolved, ln, hits > 0)


def _parse_jacoco(root: ET.Element, diff_paths: set[str], store: dict[str, dict[int, bool]]) -> None:
    for pkg in root.findall(".//package"):
        pkg_name = pkg.attrib.get("name", "").strip().replace("\\", "/")
        for src in pkg.findall("./sourcefile"):
            src_name = src.attrib.get("name", "").strip()
            if not src_name:
                continue
            rel = f"{pkg_name}/{src_name}" if pkg_name else src_name
            resolved = _resolve_against_diff(rel, diff_paths)
            for ln_el in src.findall("./line"):
                try:
                    ln = int(ln_el.attrib["nr"])
                    ci = int(ln_el.attrib.get("ci", "0"))
                except (KeyError, ValueError):
                    continue
                _merge_line_hits(store, resolved, ln, ci > 0)


def parse_coverage_file(
    path: Path, diff_paths: set[str], store: dict[str, dict[int, bool]]
) -> str:
    text = path.read_text(encoding="utf-8")
    stripped = text.lstrip()
    if stripped.startswith("<"):
        root = ET.fromstring(stripped)
        tag = root.tag.split("}")[-1].lower()
        if tag == "coverage":
            _parse_cobertura(root, diff_paths, store)
            return "cobertura"
        if tag == "report":
            _parse_jacoco(root, diff_paths, store)
            return "jacoco"
        raise ValueError(f"unsupported XML coverage format root tag <{root.tag}> in {path}")
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if first_line.startswith("mode:"):
        _parse_go_cover(text, diff_paths, store)
        return "go-coverprofile"
    if "SF:" in text and "DA:" in text:
        _parse_lcov(text, diff_paths, store)
        return "lcov"
    raise ValueError(f"unrecognized coverage report format: {path}")


def _pitest_path(mutated_class: str, source_file: str) -> str:
    cls = mutated_class.split("$", 1)[0].strip()
    if "." in cls:
        pkg = cls.rsplit(".", 1)[0].replace(".", "/")
        return f"{pkg}/{source_file}"
    return source_file


def parse_mutation_file(
    path: Path, diff_map: dict[str, set[int]], redact: bool
) -> tuple[str, list[dict[str, Any]]]:
    diff_paths = set(diff_map)
    text = path.read_text(encoding="utf-8")
    stripped = text.lstrip()
    parsed: list[dict[str, Any]] = []

    if stripped.startswith("<"):
        root = ET.fromstring(stripped)
        tag = root.tag.split("}")[-1].lower()
        if tag != "mutations":
            raise ValueError(f"unsupported XML mutation format root tag <{root.tag}> in {path}")
        for idx, mut in enumerate(root.findall("./mutation"), start=1):
            raw_status = mut.attrib.get("status") or mut.findtext("status") or "ignored"
            source_file = (mut.findtext("sourceFile") or "").strip()
            mutated_class = (mut.findtext("mutatedClass") or "").strip()
            method = (mut.findtext("mutatedMethod") or "").strip()
            mutator = (mut.findtext("mutator") or "").strip()
            desc = (mut.findtext("description") or "").strip()
            try:
                line_no = int((mut.findtext("lineNumber") or "0").strip())
            except ValueError:
                line_no = 0
            rel = _resolve_against_diff(_pitest_path(mutated_class, source_file), diff_paths)
            in_diff = line_no in diff_map.get(rel, set()) if diff_map else False
            entry: dict[str, Any] = {
                "id": f"PIT-{idx}",
                "file": _safe_display_path(rel, redact),
                "line": line_no,
                "mutator": mutator,
                "status": _normalize_mutation_status(raw_status),
                "in_diff": in_diff,
                "low_signal_hint": _is_low_signal(mutator, desc),
            }
            if method:
                entry["method"] = method
            if not redact and desc:
                entry["description"] = desc
            parsed.append(entry)
        return "pitest-xml", parsed

    payload = json.loads(stripped)
    if not isinstance(payload, dict):
        raise ValueError(f"mutation JSON root must be an object: {path}")

    # 1) Mutation Testing Elements JSON (StrykerJS / Stryker.NET / Stryker4s)
    if isinstance(payload.get("files"), dict):
        for file_key, file_obj in payload["files"].items():
            if not isinstance(file_obj, dict):
                continue
            rel = _resolve_against_diff(file_key, diff_paths)
            for idx, mut in enumerate(file_obj.get("mutants", []), start=1):
                if not isinstance(mut, dict):
                    continue
                loc = mut.get("location") or {}
                start = loc.get("start") or {}
                line_no = int(start.get("line") or 0)
                mutator = str(mut.get("mutatorName") or mut.get("mutator") or "")
                desc = str(mut.get("description") or "")
                status = _normalize_mutation_status(str(mut.get("status") or "ignored"))
                in_diff = line_no in diff_map.get(rel, set()) if diff_map else False
                entry = {
                    "id": str(mut.get("id") or f"STRYKER-{idx}"),
                    "file": _safe_display_path(rel, redact),
                    "line": line_no,
                    "mutator": mutator,
                    "status": status,
                    "in_diff": in_diff,
                    "low_signal_hint": _is_low_signal(mutator, desc),
                }
                if not redact:
                    if desc:
                        entry["description"] = desc
                    if mut.get("replacement") is not None:
                        entry["replacement"] = str(mut["replacement"])
                parsed.append(entry)
        return "stryker-elements", parsed

    # 2) cargo-mutants outcomes.json
    if isinstance(payload.get("outcomes"), list):
        for idx, item in enumerate(payload["outcomes"], start=1):
            if not isinstance(item, dict):
                continue
            scenario = item.get("scenario") or {}
            mut = scenario.get("Mutant")
            if not isinstance(mut, dict):
                continue
            rel = _resolve_against_diff(str(mut.get("file") or ""), diff_paths)
            span = mut.get("span") or {}
            start = span.get("start") or {}
            line_no = int(start.get("line") or mut.get("line") or 0)
            mutator = str(mut.get("genre") or mut.get("mutator") or "cargo-mutant")
            summary = str(item.get("summary") or "ignored")
            desc = str(mut.get("name") or "")
            fn_obj = mut.get("function") or {}
            method = str(fn_obj.get("function_name") or "") if isinstance(fn_obj, dict) else ""
            in_diff = line_no in diff_map.get(rel, set()) if diff_map else False
            entry = {
                "id": f"CARGO-{idx}",
                "file": _safe_display_path(rel, redact),
                "line": line_no,
                "mutator": mutator,
                "status": _normalize_mutation_status(summary),
                "in_diff": in_diff,
                "low_signal_hint": _is_low_signal(mutator, desc),
            }
            if method:
                entry["method"] = method
            if not redact:
                if desc:
                    entry["description"] = desc
                if mut.get("replacement") is not None:
                    entry["replacement"] = str(mut["replacement"])
            parsed.append(entry)
        return "cargo-mutants", parsed

    # 3) Generic / mutmut JSON
    if isinstance(payload.get("mutants"), list):
        for idx, mut in enumerate(payload["mutants"], start=1):
            if not isinstance(mut, dict):
                continue
            rel = _resolve_against_diff(str(mut.get("file") or ""), diff_paths)
            line_no = int(mut.get("line") or 0)
            mutator = str(mut.get("mutator") or mut.get("operator") or "generic")
            desc = str(mut.get("description") or "")
            status = _normalize_mutation_status(str(mut.get("status") or "ignored"))
            in_diff = line_no in diff_map.get(rel, set()) if diff_map else False
            entry = {
                "id": str(mut.get("id") or f"MUT-{idx}"),
                "file": _safe_display_path(rel, redact),
                "line": line_no,
                "mutator": mutator,
                "status": status,
                "in_diff": in_diff,
                "low_signal_hint": _is_low_signal(mutator, desc),
            }
            if mut.get("method"):
                entry["method"] = str(mut["method"])
            if not redact:
                if desc:
                    entry["description"] = desc
                if mut.get("replacement") is not None:
                    entry["replacement"] = str(mut["replacement"])
            parsed.append(entry)
        return "generic-json", parsed

    raise ValueError(f"unrecognized JSON mutation report format: {path}")


def _disambiguate_mutant_ids(mutants: list[dict[str, Any]]) -> None:
    counts: dict[str, int] = {}
    for mut in mutants:
        counts[mut["id"]] = counts.get(mut["id"], 0) + 1
    for mut in mutants:
        if counts[mut["id"]] > 1:
            mut["raw_id"] = mut["id"]
            mut["id"] = f"{mut['file']}:{mut['line']}:{mut['raw_id']}"
    second_counts: dict[str, int] = {}
    for mut in mutants:
        second_counts[mut["id"]] = second_counts.get(mut["id"], 0) + 1
    seen_seq: dict[str, int] = {}
    for mut in mutants:
        cur = mut["id"]
        if second_counts[cur] > 1:
            seq = seen_seq.get(cur, 0) + 1
            seen_seq[cur] = seq
            mut.setdefault("raw_id", cur)
            mut["id"] = f"{cur}#{seq}"


def _relativize_test_path(path: Path, base_dir: Path | None) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        pass
    if base_dir is not None:
        try:
            rel = resolved.relative_to(base_dir.resolve()).as_posix()
            base_name = base_dir.resolve().name
            return f"{base_name}/{rel}" if base_name else rel
        except ValueError:
            pass
    return _safe_display_path(str(path), redact=True)


def scan_test_hygiene(
    test_dirs: list[Path], test_files: list[Path], redact: bool
) -> list[dict[str, Any]]:
    candidates: list[tuple[Path, Path | None]] = []
    seen: set[Path] = set()
    for tf in test_files:
        resolved = tf.resolve()
        if resolved.is_file() and resolved not in seen:
            seen.add(resolved)
            candidates.append((tf, None))
    for td in test_dirs:
        if not td.is_dir():
            continue
        for item in sorted(td.rglob("*")):
            if item.is_file() and item.suffix.lower() in TEST_FILE_EXTS:
                resolved = item.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    candidates.append((item, td))

    results: list[dict[str, Any]] = []
    for path, base_dir in candidates:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        skipped_count = sum(len(pat.findall(text)) for pat in SKIP_PATTERNS)
        assert_count = len(ASSERT_RE.findall(text))
        mock_count = len(MOCK_RE.findall(text))
        signals: list[str] = []
        if skipped_count > 0:
            signals.append("SKIPPED_TEST")
        if assert_count == 0:
            signals.append("ZERO_ASSERTIONS_IN_TEST_FILE")
        if mock_count >= 4 and mock_count >= assert_count * 2:
            signals.append("HIGH_MOCK_TO_ASSERT_RATIO")
        results.append(
            {
                "file": _relativize_test_path(path, base_dir),
                "skipped_count": skipped_count,
                "assert_count": assert_count,
                "mock_count": mock_count,
                "signals": signals,
            }
        )
    return results


def _load_invariants_context(path: Path) -> list[dict[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    context: list[dict[str, str]] = []
    for inv in data.get("invariants", []):
        if isinstance(inv, dict) and inv.get("id"):
            context.append(
                {
                    "id": str(inv["id"]),
                    "title": str(inv.get("title", "")),
                    "priority": str(inv.get("priority", "")),
                    "category": str(inv.get("category", "")),
                }
            )
    return context


def collect_evidence(
    diff_path: Path | None,
    coverage_paths: list[Path],
    mutation_paths: list[Path],
    invariants_path: Path | None,
    test_dirs: list[Path],
    test_files: list[Path],
    redact_source: bool,
    output_path: Path,
) -> tuple[dict[str, Any], int]:
    diff_map = parse_unified_diff(diff_path) if diff_path else {}
    diff_paths = set(diff_map)

    cov_store: dict[str, dict[int, bool]] = {}
    cov_formats: list[str] = []
    for cp in coverage_paths:
        fmt = parse_coverage_file(cp, diff_paths, cov_store)
        if fmt not in cov_formats:
            cov_formats.append(fmt)

    overall_coverable = sum(len(lines) for lines in cov_store.values())
    overall_covered = sum(1 for lines in cov_store.values() for hit in lines.values() if hit)
    overall_rate = round(overall_covered / overall_coverable, 4) if overall_coverable > 0 else 0.0

    diff_coverable = 0
    diff_covered = 0
    uncovered_diff_files: list[dict[str, Any]] = []
    if diff_map:
        for file_path in sorted(diff_map):
            changed_lines = diff_map[file_path]
            file_cov = cov_store.get(file_path, {})
            coverable_in_diff = sorted(ln for ln in changed_lines if ln in file_cov)
            covered_in_diff = [ln for ln in coverable_in_diff if file_cov[ln]]
            uncovered_in_diff = [ln for ln in coverable_in_diff if not file_cov[ln]]
            diff_coverable += len(coverable_in_diff)
            diff_covered += len(covered_in_diff)
            if uncovered_in_diff:
                uncovered_diff_files.append(
                    {
                        "file": _safe_display_path(file_path, redact_source),
                        "diff_coverable": len(coverable_in_diff),
                        "diff_covered": len(covered_in_diff),
                        "diff_line_rate": round(len(covered_in_diff) / len(coverable_in_diff), 4)
                        if coverable_in_diff
                        else 0.0,
                        "uncovered_ranges": _compress_ranges(uncovered_in_diff),
                    }
                )
    diff_rate = round(diff_covered / diff_coverable, 4) if diff_coverable > 0 else 0.0

    mut_formats: list[str] = []
    all_mutants: list[dict[str, Any]] = []
    for mp in mutation_paths:
        fmt, entries = parse_mutation_file(mp, diff_map, redact_source)
        if fmt not in mut_formats:
            mut_formats.append(fmt)
        all_mutants.extend(entries)
    _disambiguate_mutant_ids(all_mutants)

    counts = {"killed": 0, "survived": 0, "no_coverage": 0, "timeout": 0, "ignored": 0}
    in_diff_total = in_diff_killed = in_diff_survived = in_diff_no_cov = in_diff_timeout = 0
    for mut in all_mutants:
        st = mut["status"]
        counts[st] = counts.get(st, 0) + 1
        if mut["in_diff"]:
            in_diff_total += 1
            if st == "killed":
                in_diff_killed += 1
            elif st == "survived":
                in_diff_survived += 1
            elif st == "no_coverage":
                in_diff_no_cov += 1
            elif st == "timeout":
                in_diff_timeout += 1

    denom = counts["killed"] + counts["survived"] + counts["no_coverage"] + counts["timeout"]
    mut_score = round((counts["killed"] + counts["timeout"]) / denom, 4) if denom > 0 else 0.0
    in_diff_denom = in_diff_killed + in_diff_survived + in_diff_no_cov + in_diff_timeout
    in_diff_score = (
        round((in_diff_killed + in_diff_timeout) / in_diff_denom, 4) if in_diff_denom > 0 else 0.0
    )

    actionable = [m for m in all_mutants if m["status"] in {"survived", "no_coverage"}]
    actionable.sort(key=lambda m: (not m["in_diff"], m["low_signal_hint"], m["file"], m["line"], m["id"]))

    test_hygiene = scan_test_hygiene(test_dirs, test_files, redact_source)
    if test_hygiene:
        detected_level = "L3"
    elif all_mutants:
        detected_level = "L2"
    elif cov_store:
        detected_level = "L1"
    else:
        detected_level = "L0"

    invariants_ctx = _load_invariants_context(invariants_path) if invariants_path else []

    evidence = {
        "schema_version": 1,
        "redacted": redact_source,
        "detected_audit_level": detected_level,
        "coverage_summary": {
            "formats": cov_formats,
            "overall_coverable_lines": overall_coverable,
            "overall_covered_lines": overall_covered,
            "overall_line_rate": overall_rate,
            "diff_coverable_lines": diff_coverable,
            "diff_covered_lines": diff_covered,
            "diff_line_rate": diff_rate,
            "uncovered_diff_files": uncovered_diff_files,
        },
        "mutation_summary": {
            "formats": mut_formats,
            "total": len(all_mutants),
            "killed": counts["killed"],
            "survived": counts["survived"],
            "no_coverage": counts["no_coverage"],
            "timeout": counts["timeout"],
            "ignored": counts["ignored"],
            "mutation_score": mut_score,
            "in_diff_total": in_diff_total,
            "in_diff_survived": in_diff_survived,
            "in_diff_no_coverage": in_diff_no_cov,
            "in_diff_mutation_score": in_diff_score,
        },
        "actionable_mutants": actionable,
        "invariants_context": invariants_ctx,
        "test_hygiene_signals": test_hygiene,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return evidence, 0


def validate_audit(
    audit_path: Path,
    evidence_path: Path | None = None,
    invariants_path: Path | None = None,
    strict: bool = False,
) -> tuple[dict[str, Any], int]:
    errors: list[str] = []
    warnings: list[str] = []

    if not audit_path.is_file():
        return {"valid": False, "errors": [f"file not found: {audit_path}"], "warnings": []}, 2
    try:
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"valid": False, "errors": [f"invalid JSON: {exc}"], "warnings": []}, 2
    if not isinstance(audit, dict):
        return {"valid": False, "errors": ["root must be a JSON object"], "warnings": []}, 2

    for text in _iter_strings(audit):
        if USER_HOME_RE.search(text):
            errors.append(f"privacy violation: absolute user-home path leaked: {text[:80]}")
            break
    for text in _iter_strings(audit):
        if SECRET_RE.search(text):
            errors.append("privacy violation: potential secret/token pattern detected")
            break

    if audit.get("schema_version") != 1:
        errors.append("schema_version must be 1")

    level = audit.get("audit_level")
    if level not in VALID_AUDIT_LEVELS:
        errors.append(f"audit_level must be one of {sorted(VALID_AUDIT_LEVELS)}")

    verdict = audit.get("verdict")
    if verdict not in VALID_VERDICTS:
        errors.append(f"verdict must be one of {sorted(VALID_VERDICTS)}")

    for key in (
        "invariant_coverage",
        "unit_test_findings",
        "mutant_triage",
        "dev_rework_items",
        "qa_targeted_regression",
    ):
        if not isinstance(audit.get(key), list):
            errors.append(f"{key} must be a list")

    triaged_ids: set[str] = set()
    p0_blocker_found = False
    for idx, entry in enumerate(audit.get("mutant_triage", []), start=1):
        if not isinstance(entry, dict):
            errors.append(f"mutant_triage[{idx}] must be an object")
            continue
        mid = entry.get("mutant_id")
        if not isinstance(mid, str) or not mid.strip():
            errors.append(f"mutant_triage[{idx}].mutant_id must be a non-empty string")
        else:
            triaged_ids.add(mid)
        prio = entry.get("priority")
        if prio not in VALID_PRIORITIES:
            errors.append(f"mutant_triage[{idx}].priority must be one of {sorted(VALID_PRIORITIES)}")
        disp = entry.get("disposition")
        if disp not in VALID_DISPOSITIONS:
            errors.append(f"mutant_triage[{idx}].disposition must be one of {sorted(VALID_DISPOSITIONS)}")
        if not isinstance(entry.get("rationale"), str) or not entry["rationale"].strip():
            errors.append(f"mutant_triage[{idx}].rationale must be non-empty")
        if prio == "P0" and disp in {"must-fix-unit-test", "both"}:
            p0_blocker_found = True

    p0_uncovered_inv = False
    known_invs: set[str] = set()
    if invariants_path is not None:
        if not invariants_path.is_file():
            errors.append(f"invariants file not found: {invariants_path}")
        else:
            try:
                inv_data = json.loads(invariants_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"invalid invariants JSON: {exc}")
            else:
                known_invs = {
                    str(i["id"])
                    for i in inv_data.get("invariants", [])
                    if isinstance(i, dict) and i.get("id")
                }

    for idx, item in enumerate(audit.get("invariant_coverage", []), start=1):
        if not isinstance(item, dict):
            errors.append(f"invariant_coverage[{idx}] must be an object")
            continue
        inv_id = str(item.get("invariant_id") or "")
        if known_invs and inv_id and inv_id not in known_invs:
            warnings.append(f"invariant_coverage[{idx}] references unknown invariant_id '{inv_id}'")
        if item.get("priority") == "P0" and item.get("status") == "uncovered":
            p0_uncovered_inv = True

    evidence: dict[str, Any] | None = None
    if evidence_path is not None:
        if not evidence_path.is_file():
            errors.append(f"evidence file not found: {evidence_path}")
        else:
            try:
                loaded_ev = json.loads(evidence_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"invalid evidence JSON: {exc}")
            else:
                if not isinstance(loaded_ev, dict):
                    errors.append("evidence root must be a JSON object")
                else:
                    evidence = loaded_ev

    if evidence is not None:
        for mut in evidence.get("actionable_mutants", []):
            if mut.get("in_diff") and mut.get("id") not in triaged_ids:
                errors.append(
                    f"in-diff actionable mutant '{mut.get('id')}' is missing from mutant_triage"
                )
        if level == "L3" and evidence.get("detected_audit_level") != "L3":
            findings = audit.get("unit_test_findings", [])
            has_reviewed_file = any(
                isinstance(f, dict) and isinstance(f.get("file"), str) and f["file"].strip()
                for f in findings
            )
            if not has_reviewed_file:
                errors.append(
                    "audit_level 'L3' requires evidence.detected_audit_level=='L3' or unit_test_findings citing reviewed test files"
                )

    if strict and (p0_blocker_found or p0_uncovered_inv):
        qa_reg = audit.get("qa_targeted_regression", [])
        if verdict == "pass":
            errors.append(
                "strict gate violation: verdict cannot be 'pass' when P0 surviving mutants or uncovered P0 invariants exist"
            )
        elif verdict == "conditional-pass" and not qa_reg:
            errors.append(
                "strict gate violation: 'conditional-pass' with P0 gaps requires non-empty qa_targeted_regression"
            )

    if strict and evidence is not None:
        uncovered_diff = evidence.get("coverage_summary", {}).get("uncovered_diff_files") or []
        mut_total = evidence.get("mutation_summary", {}).get("total", 0)
        if (
            uncovered_diff
            and mut_total == 0
            and verdict == "pass"
            and not audit.get("invariant_coverage")
            and not audit.get("dev_rework_items")
            and not audit.get("qa_targeted_regression")
        ):
            errors.append(
                "strict gate violation: L1 uncovered diff files exist; verdict 'pass' requires explicit invariant_coverage rationale or rework/regression disposition"
            )

    valid = not errors
    return {"valid": valid, "errors": errors, "warnings": warnings}, (0 if valid else 2)


def render_markdown(audit: dict[str, Any], evidence: dict[str, Any] | None = None) -> str:
    lines = [
        "# 白盒测试审查与覆盖/变异证据报告",
        "",
        f"- **审计级别**: `{audit.get('audit_level', '')}`",
        f"- **提测结论**: `{audit.get('verdict', '')}`",
        "",
    ]

    if evidence:
        cov = evidence.get("coverage_summary", {})
        mut = evidence.get("mutation_summary", {})
        lines.extend(
            [
                "## 证据摘要",
                "",
                f"- **脱敏状态**: `{'redacted' if evidence.get('redacted') else 'raw'}`",
                f"- **Diff 行覆盖率**: {cov.get('diff_covered_lines', 0)}/{cov.get('diff_coverable_lines', 0)} ({cov.get('diff_line_rate', 0.0) * 100:.1f}%)",
                f"- **全局行覆盖率**: {cov.get('overall_covered_lines', 0)}/{cov.get('overall_coverable_lines', 0)} ({cov.get('overall_line_rate', 0.0) * 100:.1f}%)",
                f"- **变异得分（全局）**: {mut.get('mutation_score', 0.0) * 100:.1f}%（survived={mut.get('survived', 0)}, no_coverage={mut.get('no_coverage', 0)}）",
                f"- **变异得分（Diff）**: {mut.get('in_diff_mutation_score', 0.0) * 100:.1f}%（in_diff_survived={mut.get('in_diff_survived', 0)}, in_diff_no_coverage={mut.get('in_diff_no_coverage', 0)}）",
                "",
            ]
        )

    lines.extend(["## PRD 不变量覆盖矩阵", ""])
    inv_cov = audit.get("invariant_coverage", [])
    if not inv_cov:
        lines.append("未提供不变量覆盖映射。")
    else:
        lines.extend(["| Invariant | Priority | Status | Evidence |", "| :--- | :--- | :--- | :--- |"])
        for row in inv_cov:
            lines.append(
                f"| `{row.get('invariant_id', '')}` | `{row.get('priority', '')}` "
                f"| `{row.get('status', '')}` | {str(row.get('evidence', '')).replace('|', '\\|')} |"
            )

    lines.extend(["", "## 研发补单测清单（Dev Rework）", ""])
    rework = audit.get("dev_rework_items", [])
    if not rework:
        lines.append("无必须补齐的单测项。")
    else:
        for item in rework:
            if isinstance(item, str):
                lines.append(f"- {item}")
            elif isinstance(item, dict):
                lines.append(
                    f"- **`{item.get('priority', '')}`** {item.get('summary', '')} "
                    f"(`{item.get('target', '')}`)"
                )

    lines.extend(["", "## 单测反模式审查发现（L3）", ""])
    ut_findings = audit.get("unit_test_findings", [])
    if not ut_findings:
        lines.append("无单测反模式发现（或当前为 L1/L2 无源码模式）。")
    else:
        for f in ut_findings:
            if isinstance(f, str):
                lines.append(f"- {f}")
            elif isinstance(f, dict):
                lines.append(
                    f"- **`{f.get('severity', f.get('priority', ''))}`** `{f.get('file', '')}` "
                    f"— {f.get('pattern', '')}: {f.get('summary', '')}"
                )

    lines.extend(["", "## 黑盒精准回归清单（QA Targeted Regression）", ""])
    qa_reg = audit.get("qa_targeted_regression", [])
    if not qa_reg:
        lines.append("无新增精准回归项。")
    else:
        for item in qa_reg:
            if isinstance(item, str):
                lines.append(f"- {item}")
            elif isinstance(item, dict):
                lines.append(
                    f"- **`{item.get('priority', '')}`** {item.get('summary', '')}"
                    + (f"（来源：`{item.get('source', '')}`）" if item.get("source") else "")
                )

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    col_p = sub.add_parser("collect", help="Collect & normalize coverage, mutation, and hygiene evidence.")
    col_p.add_argument("--diff", type=Path)
    col_p.add_argument("--coverage", action="append", default=[], type=Path)
    col_p.add_argument("--mutation", action="append", default=[], type=Path)
    col_p.add_argument("--invariants", type=Path)
    col_p.add_argument("--test-dir", action="append", default=[], type=Path)
    col_p.add_argument("--test-file", action="append", default=[], type=Path)
    col_p.add_argument("--redact-source", action="store_true")
    col_p.add_argument("--output", required=True, type=Path)

    val_p = sub.add_parser("validate", help="Validate whitebox-audit.json.")
    val_p.add_argument("input", type=Path)
    val_p.add_argument("--evidence", type=Path)
    val_p.add_argument("--invariants", type=Path)
    val_p.add_argument("--strict", action="store_true")

    ren_p = sub.add_parser("render", help="Render whitebox-audit.json to Markdown.")
    ren_p.add_argument("input", type=Path)
    ren_p.add_argument("--evidence", type=Path)
    ren_p.add_argument("--output", required=True, type=Path)

    args = parser.parse_args(argv)

    if args.command == "collect":
        try:
            evidence, code = collect_evidence(
                diff_path=args.diff,
                coverage_paths=args.coverage,
                mutation_paths=args.mutation,
                invariants_path=args.invariants,
                test_dirs=args.test_dir,
                test_files=args.test_file,
                redact_source=args.redact_source,
                output_path=args.output,
            )
        except (OSError, ValueError, ET.ParseError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(
            json.dumps(
                {
                    "output": str(args.output),
                    "detected_audit_level": evidence["detected_audit_level"],
                    "redacted": evidence["redacted"],
                    "diff_line_rate": evidence["coverage_summary"]["diff_line_rate"],
                    "actionable_mutants": len(evidence["actionable_mutants"]),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return code

    if args.command == "validate":
        result, code = validate_audit(
            audit_path=args.input,
            evidence_path=args.evidence,
            invariants_path=args.invariants,
            strict=args.strict,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code

    if args.command == "render":
        if not args.input.is_file():
            print(json.dumps({"error": f"file not found: {args.input}"}), file=sys.stderr)
            return 2
        evidence = None
        if args.evidence is not None:
            if not args.evidence.is_file():
                print(json.dumps({"error": f"evidence file not found: {args.evidence}"}), file=sys.stderr)
                return 2
            evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
        audit = json.loads(args.input.read_text(encoding="utf-8"))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(render_markdown(audit, evidence), encoding="utf-8")
        print(json.dumps({"rendered": str(args.output)}, ensure_ascii=False))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
