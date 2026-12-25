#!/usr/bin/env python3
"""Excel case-definition snapshots and human/automation collaborative sync.

Subcommands:
    extract-definitions   Compute canonical per-case SHA-256 hashes (ignoring comments/styles).
    import-human          Extract human verification columns into normalized JSON.
    sync-excel            Write automation verdicts into separate columns with conflict detection.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DEFINITION_FIELDS: tuple[str, ...] = ("preconditions", "steps", "expected")
AUTO_COLUMNS: tuple[str, ...] = (
    "auto_status",
    "auto_build",
    "auto_updated_at",
    "auto_attempt_ids",
    "auto_evidence",
    "collab_status",
)
STATUS_SEVERITY: dict[str, int] = {
    "failed": 60,
    "error": 50,
    "blocked": 40,
    "inconclusive": 30,
    "not-run": 20,
    "skipped": 15,
    "passed": 10,
}


class ExcelCaseError(ValueError):
    """Raised when an Excel workbook cannot be safely parsed or synchronized."""


def _require_openpyxl():
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:
        raise ExcelCaseError("openpyxl is required for Excel operations") from exc
    return openpyxl


def _norm_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value).strip()


def _header_map(ws) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for col_idx in range(1, ws.max_column + 1):
        raw = ws.cell(row=1, column=col_idx).value
        name = _norm_cell(raw)
        if not name:
            continue
        if name in mapping:
            raise ExcelCaseError(f"duplicate header column: {name}")
        mapping[name] = col_idx
    if not mapping:
        raise ExcelCaseError(f"sheet '{ws.title}' has an empty header row")
    return mapping


def _open_sheet(xlsx_path: Path, sheet_name: str | None = None, *, read_values_only: bool = True):
    openpyxl = _require_openpyxl()
    if not Path(xlsx_path).is_file():
        raise ExcelCaseError(f"Excel file not found: {xlsx_path}")
    try:
        wb = openpyxl.load_workbook(xlsx_path, data_only=read_values_only)
    except Exception as exc:
        raise ExcelCaseError(f"failed to open Excel workbook '{xlsx_path}': {exc}") from exc
    if sheet_name:
        if sheet_name not in wb.sheetnames:
            raise ExcelCaseError(f"sheet '{sheet_name}' not found in '{xlsx_path}'")
        ws = wb[sheet_name]
    else:
        ws = wb.active
    return wb, ws


def _canonical_hash(fields: dict[str, str]) -> str:
    encoded = json.dumps(fields, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def extract_case_definitions(
    xlsx_path: Path,
    excel_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = excel_config or {}
    if not isinstance(cfg, dict):
        raise ExcelCaseError("excel_config must be an object")
    sheet_name = cfg.get("sheet")
    id_col = str(cfg.get("id_column") or "case_id").strip()
    raw_fields = cfg.get("definition_fields")
    if raw_fields is None:
        def_fields = list(DEFAULT_DEFINITION_FIELDS)
    elif isinstance(raw_fields, list) and raw_fields and all(isinstance(f, str) and f.strip() for f in raw_fields):
        def_fields = [f.strip() for f in raw_fields]
    else:
        raise ExcelCaseError("definition_fields must be a non-empty list of column names")

    wb, ws = _open_sheet(Path(xlsx_path), sheet_name=sheet_name, read_values_only=True)
    try:
        headers = _header_map(ws)
        missing = [col for col in (id_col, *def_fields) if col not in headers]
        if missing:
            raise ExcelCaseError(f"missing required Excel columns: {', '.join(missing)}")

        hashes: dict[str, str] = {}
        case_ids: list[str] = []
        id_col_idx = headers[id_col]
        field_indices = [(f, headers[f]) for f in def_fields]

        for row_idx in range(2, ws.max_row + 1):
            row_values = [ws.cell(row=row_idx, column=c).value for c in range(1, ws.max_column + 1)]
            if all(_norm_cell(v) == "" for v in row_values):
                continue
            cid = _norm_cell(ws.cell(row=row_idx, column=id_col_idx).value)
            if not cid:
                raise ExcelCaseError(f"empty {id_col} on non-empty row {row_idx}")
            if cid in hashes:
                raise ExcelCaseError(f"duplicate {id_col} '{cid}' on row {row_idx}")
            payload = {fname: _norm_cell(ws.cell(row=row_idx, column=cidx).value) for fname, cidx in field_indices}
            hashes[cid] = _canonical_hash(payload)
            case_ids.append(cid)

        if not hashes:
            raise ExcelCaseError(f"sheet '{ws.title}' contains no case rows")

        return {
            "sheet": ws.title,
            "id_column": id_col,
            "definition_fields": def_fields,
            "case_definition_hashes": hashes,
            "case_ids": case_ids,
        }
    finally:
        wb.close()


def _human_col_config(config: dict[str, Any] | None) -> dict[str, str]:
    cfg = config or {}
    return {
        "id_column": str(cfg.get("id_column") or "case_id").strip(),
        "status_column": str(cfg.get("status_column") or "human_status").strip(),
        "verifier_column": str(cfg.get("verifier_column") or "human_verifier").strip(),
        "checked_at_column": str(cfg.get("checked_at_column") or "human_checked_at").strip(),
        "notes_column": str(cfg.get("notes_column") or "human_notes").strip(),
        "evidence_column": str(cfg.get("evidence_column") or "human_evidence").strip(),
        "build_column": str(cfg.get("build_column") or "human_build").strip(),
    }


def import_human_results(
    xlsx_path: Path,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = config or {}
    cols = _human_col_config(cfg)
    wb, ws = _open_sheet(Path(xlsx_path), sheet_name=cfg.get("sheet"), read_values_only=True)
    try:
        headers = _header_map(ws)
        if cols["id_column"] not in headers:
            raise ExcelCaseError(f"missing id column: {cols['id_column']}")
        if cols["status_column"] not in headers:
            raise ExcelCaseError(f"missing human status column: {cols['status_column']}")

        def _get(row_idx: int, col_name: str) -> str:
            idx = headers.get(col_name)
            if idx is None:
                return ""
            return _norm_cell(ws.cell(row=row_idx, column=idx).value)

        records: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row_idx in range(2, ws.max_row + 1):
            cid = _get(row_idx, cols["id_column"])
            status = _get(row_idx, cols["status_column"]).lower()
            if not cid or not status:
                continue
            if cid in seen:
                raise ExcelCaseError(f"duplicate {cols['id_column']} '{cid}' on row {row_idx}")
            seen.add(cid)
            records.append(
                {
                    "case_id": cid,
                    "status": status,
                    "verifier": _get(row_idx, cols["verifier_column"]),
                    "checked_at": _get(row_idx, cols["checked_at_column"]),
                    "notes": _get(row_idx, cols["notes_column"]),
                    "evidence": _get(row_idx, cols["evidence_column"]),
                    "build": _get(row_idx, cols["build_column"]),
                    "row_number": row_idx,
                }
            )
        return {
            "schema_version": 1,
            "kind": "human-excel-results",
            "sheet": ws.title,
            "record_count": len(records),
            "records": records,
        }
    finally:
        wb.close()


def _aggregate_report_by_case(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    checks = report.get("checks")
    if not isinstance(checks, dict):
        raise ExcelCaseError("report must contain a 'checks' object")
    grouped: dict[str, dict[str, Any]] = {}
    for check in checks.values():
        if not isinstance(check, dict):
            continue
        cid = str(check.get("case_id") or "").strip()
        if not cid:
            continue
        status = str(check.get("status") or "not-run").strip().lower()
        attempt_ids = [str(a) for a in check.get("attempt_ids", []) if a]
        ev_paths = [
            str(e.get("path"))
            for e in check.get("evidence", [])
            if isinstance(e, dict) and e.get("path")
        ]
        bucket = grouped.get(cid)
        if bucket is None:
            grouped[cid] = {
                "status": status,
                "attempt_ids": list(attempt_ids),
                "evidence_paths": list(ev_paths),
            }
        else:
            if STATUS_SEVERITY.get(status, 25) > STATUS_SEVERITY.get(bucket["status"], 0):
                bucket["status"] = status
            for aid in attempt_ids:
                if aid not in bucket["attempt_ids"]:
                    bucket["attempt_ids"].append(aid)
            for ep in ev_paths:
                if ep not in bucket["evidence_paths"]:
                    bucket["evidence_paths"].append(ep)
    return grouped


def sync_excel_results(
    xlsx_path: Path,
    report: dict[str, Any],
    build: str,
    output_path: Path,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    src = Path(xlsx_path)
    out = Path(output_path)
    if src.resolve() == out.resolve():
        raise ExcelCaseError("output path must not overwrite the source Excel workbook in place")
    if not build or not build.strip():
        raise ExcelCaseError("build must be non-empty")

    cfg = config or {}
    cols = _human_col_config(cfg)
    aggregated = _aggregate_report_by_case(report)
    updated_at = datetime.now(timezone.utc).isoformat()

    wb, ws = _open_sheet(src, sheet_name=cfg.get("sheet"), read_values_only=False)
    try:
        headers = _header_map(ws)
        id_col = cols["id_column"]
        if id_col not in headers:
            raise ExcelCaseError(f"missing id column: {id_col}")

        # Ensure dedicated automation/collaboration columns exist without touching human columns.
        next_col = ws.max_column + 1
        for col_name in AUTO_COLUMNS:
            if col_name not in headers:
                ws.cell(row=1, column=next_col, value=col_name)
                headers[col_name] = next_col
                next_col += 1

        id_idx = headers[id_col]
        human_status_idx = headers.get(cols["status_column"])
        human_build_idx = headers.get(cols["build_column"])

        matched_cases: list[str] = []
        conflicts: list[dict[str, Any]] = []
        total_rows = 0

        for row_idx in range(2, ws.max_row + 1):
            cid = _norm_cell(ws.cell(row=row_idx, column=id_idx).value)
            if not cid:
                continue
            total_rows += 1
            h_status = (
                _norm_cell(ws.cell(row=row_idx, column=human_status_idx).value).lower()
                if human_status_idx
                else ""
            )
            h_build = (
                _norm_cell(ws.cell(row=row_idx, column=human_build_idx).value)
                if human_build_idx
                else ""
            )
            auto = aggregated.get(cid)

            if auto is not None:
                matched_cases.append(cid)
                a_status = auto["status"]
                ws.cell(row=row_idx, column=headers["auto_status"], value=a_status)
                ws.cell(row=row_idx, column=headers["auto_build"], value=build)
                ws.cell(row=row_idx, column=headers["auto_updated_at"], value=updated_at)
                ws.cell(row=row_idx, column=headers["auto_attempt_ids"], value=", ".join(auto["attempt_ids"]))
                ws.cell(row=row_idx, column=headers["auto_evidence"], value=", ".join(auto["evidence_paths"]))

                if h_status:
                    if h_status != a_status:
                        collab = f"CONFLICT: review required (human={h_status}, auto={a_status})"
                        conflicts.append(
                            {
                                "case_id": cid,
                                "row_number": row_idx,
                                "type": "STATUS_CONFLICT",
                                "human_status": h_status,
                                "auto_status": a_status,
                                "human_build": h_build,
                                "auto_build": build,
                            }
                        )
                    elif h_build and h_build != build:
                        collab = f"BUILD_MISMATCH: review required (human_build={h_build}, auto_build={build})"
                        conflicts.append(
                            {
                                "case_id": cid,
                                "row_number": row_idx,
                                "type": "BUILD_MISMATCH",
                                "human_status": h_status,
                                "auto_status": a_status,
                                "human_build": h_build,
                                "auto_build": build,
                            }
                        )
                    else:
                        collab = "ALIGNED"
                else:
                    collab = "AUTO_ONLY"
                ws.cell(row=row_idx, column=headers["collab_status"], value=collab)
            elif h_status:
                ws.cell(row=row_idx, column=headers["collab_status"], value="HUMAN_ONLY")

        out.parent.mkdir(parents=True, exist_ok=True)
        wb.save(out)
        unmatched = sorted(set(aggregated) - set(matched_cases))
        return {
            "schema_version": 1,
            "kind": "excel-sync-summary",
            "output": str(out.name),
            "sheet": ws.title,
            "build": build,
            "total_rows": total_rows,
            "matched_cases": len(matched_cases),
            "unmatched_report_cases": unmatched,
            "conflict_count": len(conflicts),
            "conflicts": conflicts,
        }
    finally:
        wb.close()


def _parse_fields(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    fields = [part.strip() for part in raw.split(",") if part.strip()]
    return fields or None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_ext = sub.add_parser("extract-definitions", help="Extract canonical case-definition SHA-256 hashes.")
    p_ext.add_argument("--xlsx", required=True, type=Path)
    p_ext.add_argument("--sheet")
    p_ext.add_argument("--id-col", default="case_id")
    p_ext.add_argument("--fields", help="Comma-separated definition columns.")

    p_imp = sub.add_parser("import-human", help="Import human verification columns from Excel.")
    p_imp.add_argument("--xlsx", required=True, type=Path)
    p_imp.add_argument("--output", required=True, type=Path)
    p_imp.add_argument("--sheet")
    p_imp.add_argument("--id-col", default="case_id")

    p_sync = sub.add_parser("sync-excel", help="Write automation results to separate Excel columns.")
    p_sync.add_argument("--xlsx", required=True, type=Path)
    p_sync.add_argument("--report", required=True, type=Path)
    p_sync.add_argument("--build", required=True)
    p_sync.add_argument("--output", required=True, type=Path)
    p_sync.add_argument("--sheet")
    p_sync.add_argument("--id-col", default="case_id")
    p_sync.add_argument("--fail-on-conflict", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "extract-definitions":
            cfg: dict[str, Any] = {"id_column": args.id_col}
            if args.sheet:
                cfg["sheet"] = args.sheet
            fields = _parse_fields(args.fields)
            if fields:
                cfg["definition_fields"] = fields
            result = extract_case_definitions(args.xlsx, cfg)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        if args.command == "import-human":
            cfg = {"id_column": args.id_col}
            if args.sheet:
                cfg["sheet"] = args.sheet
            result = import_human_results(args.xlsx, cfg)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"output": str(args.output.name), "record_count": result["record_count"]}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-excel":
            if not args.report.is_file():
                raise ExcelCaseError(f"report file not found: {args.report}")
            report = json.loads(args.report.read_text(encoding="utf-8"))
            cfg = {"id_column": args.id_col}
            if args.sheet:
                cfg["sheet"] = args.sheet
            result = sync_excel_results(args.xlsx, report, args.build, args.output, cfg)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if args.fail_on_conflict and result["conflict_count"] > 0:
                return 1
            return 0
    except (ExcelCaseError, OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
