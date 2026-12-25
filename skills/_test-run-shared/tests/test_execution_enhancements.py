#!/usr/bin/env python3
"""Unit tests for TestKit execution & acceptance enhancements (Behaviors 01-03 + Enhancements #1-#4)."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import openpyxl
from openpyxl.comments import Comment

SHARED_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SHARED_SCRIPTS))

from excel_cases import ExcelCaseError, import_human_results, sync_excel_results
from joint_assert import evaluate_joint_assertion
from test_run import ContractError, evaluate, freeze, load, plan_data, record, run_status, write_new


def _iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).isoformat()


class ExecutionEnhancementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        write_new(self.root / "check.json", {"expected": "confirmed"})
        self.base_scope = {
            "run_id": "enh-run",
            "mode": "local",
            "sources": [{"id": "source", "kind": "local-check", "path": "check.json"}],
            "targets": [{"id": "web", "platform": "web", "build": "build-1", "environment": "test"}],
            "capabilities": [
                {
                    "id": "browser",
                    "target_id": "web",
                    "availability": "available",
                    "authorization": "granted",
                    "actions": ["read", "write"],
                    "scope": "synthetic",
                    "basis": "local test",
                    "checked_at": _iso(),
                }
            ],
            "checks": [
                {
                    "id": "check-1",
                    "case_id": "CASE-1",
                    "source_id": "source",
                    "requirement_refs": [],
                    "oracle": "confirmed",
                    "target_id": "web",
                    "required": True,
                    "effect": "read",
                    "cleanup": "not-required",
                    "depends_on": [],
                    "capability_ids": ["browser"],
                    "binding": {"runner": "observation", "selector": "/assertion"},
                }
            ],
        }
        self.counter = 0

    def _freeze(self, name: str = "run", scope: dict | None = None) -> Path:
        draft = self.root / f"{name}-draft.json"
        write_new(draft, copy.deepcopy(scope or self.base_scope))
        run_dir = self.root / name
        freeze(draft, self.root, run_dir)
        return run_dir

    def _make_attempt(
        self,
        run_dir: Path,
        status: str = "passed",
        check_id: str = "check-1",
        *,
        action_initiated: bool | None = None,
        supersedes: list[str] | None = None,
        unblock_basis: str | None = None,
        reason: str = "synthetic reason",
        raw_payload: dict | None = None,
        offset_ms: int = 0,
    ) -> Path:
        self.counter += 1
        aid = f"attempt-{self.counter}"
        start = _iso()
        raw_name = f"{aid}-raw.json"
        if raw_payload is None:
            raw_payload = {
                "assertion": {
                    "status": status,
                    "actual": f"actual-{status}",
                    "basis": "synthetic",
                    "method": "tool",
                }
            }
        write_new(self.root / raw_name, raw_payload)
        end = _iso()
        scope = load(run_dir / "scope.json")
        draft: dict = {
            "id": aid,
            "check_id": check_id,
            "target": scope["targets"][0],
            "started_at": start,
            "finished_at": end,
            "status": status,
            "cleanup_status": "not-required",
            "reason": reason,
            "evidence": [{"path": raw_name, "collector": "synthetic", "collected_at": end}],
        }
        if action_initiated is not None:
            draft["action_initiated"] = action_initiated
        if supersedes is not None:
            draft["supersedes_attempt_ids"] = supersedes
        if unblock_basis is not None:
            draft["unblock_basis"] = unblock_basis
        path = self.root / f"{aid}-draft.json"
        write_new(path, draft)
        return path

    def _eval(self, run_dir: Path) -> dict:
        return evaluate(self.root, run_dir, load(run_dir / "scope.json")["targets"])

    # ---- Behavior 01: pre-action blocked -> passed explicit unblock ----
    def test_pre_action_blocked_then_explicit_unblock_passes(self):
        run_dir = self._freeze("unblock-ok")
        b = record(
            self._make_attempt(run_dir, "blocked", action_initiated=False, reason="test account locked before click"),
            self.root,
            run_dir,
        )
        p = record(
            self._make_attempt(
                run_dir,
                "passed",
                action_initiated=True,
                supersedes=[b["id"]],
                unblock_basis="account unlocked; same build and conditions",
            ),
            self.root,
            run_dir,
        )
        res = self._eval(run_dir)
        self.assertEqual(res["acceptance_status"], "passed")
        chk = res["checks"]["check-1"]
        self.assertEqual(chk["status"], "passed")
        self.assertEqual(chk["attempt_ids"], [b["id"], p["id"]])
        self.assertEqual(chk["resolved_blocked_attempt_ids"], [b["id"]])
        self.assertEqual(chk["unblock_bases"], ["account unlocked; same build and conditions"])

    def test_blocked_with_action_initiated_legacy_or_failed_stays_inconclusive(self):
        # 1) action_initiated=True cannot be superseded
        r1 = self._freeze("unblock-act-true")
        b1 = record(self._make_attempt(r1, "blocked", action_initiated=True), self.root, r1)
        with self.assertRaises(ContractError):
            record(
                self._make_attempt(r1, "passed", supersedes=[b1["id"]], unblock_basis="retry"),
                self.root,
                r1,
            )
        record(self._make_attempt(r1, "passed", action_initiated=True), self.root, r1)
        self.assertEqual(self._eval(r1)["acceptance_status"], "inconclusive")

        # 2) Legacy blocked without action_initiated stays inconclusive
        r2 = self._freeze("unblock-legacy")
        record(self._make_attempt(r2, "blocked"), self.root, r2)
        record(self._make_attempt(r2, "passed"), self.root, r2)
        self.assertEqual(self._eval(r2)["acceptance_status"], "inconclusive")

        # 3) failed -> passed cannot be superseded and stays inconclusive
        r3 = self._freeze("unblock-failed")
        f3 = record(self._make_attempt(r3, "failed", action_initiated=True), self.root, r3)
        with self.assertRaises(ContractError):
            record(
                self._make_attempt(r3, "passed", supersedes=[f3["id"]], unblock_basis="rerun"),
                self.root,
                r3,
            )
        record(self._make_attempt(r3, "passed", action_initiated=True), self.root, r3)
        self.assertEqual(self._eval(r3)["acceptance_status"], "inconclusive")

    # ---- Behavior 02: Excel case-definition snapshot ----
    def test_excel_comment_does_not_stale_but_definition_change_does(self):
        xlsx = self.root / "cases.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Cases"
        ws.append(["case_id", "preconditions", "steps", "expected", "exec_notes"])
        ws.append(["CASE-1", "logged in", "click buy", "order created", ""])
        ws.append(["CASE-2", "guest", "open cart", "empty cart", ""])
        wb.save(xlsx)

        scope = copy.deepcopy(self.base_scope)
        scope["sources"] = [
            {
                "id": "cases_xlsx",
                "kind": "local-check",
                "path": "cases.xlsx",
                "staleness_policy": "case-definitions",
                "excel_config": {
                    "sheet": "Cases",
                    "id_column": "case_id",
                    "definition_fields": ["preconditions", "steps", "expected"],
                },
            }
        ]
        scope["checks"][0]["source_id"] = "cases_xlsx"
        scope["checks"].append({**copy.deepcopy(scope["checks"][0]), "id": "check-2", "case_id": "CASE-2"})

        run_dir = self._freeze("excel-def", scope)
        # Add comment to A1 and edit non-definition column exec_notes
        wb2 = openpyxl.load_workbook(xlsx)
        wb2["Cases"]["A1"].comment = Comment("reviewer note", "qa")
        wb2["Cases"]["E2"] = "checked in staging"
        wb2.save(xlsx)

        ev1 = self._eval(run_dir)
        self.assertNotEqual(ev1["acceptance_status"], "stale")
        self.assertEqual(ev1["stale_sources"], [])
        self.assertEqual(ev1["non_definition_modified_sources"], ["cases_xlsx"])
        # record() still succeeds when only comment/notes changed
        record(self._make_attempt(run_dir, "passed", check_id="check-1", action_initiated=True), self.root, run_dir)

        # Modify CASE-1 steps -> stale with exact affected_case_ids / affected_check_ids
        wb3 = openpyxl.load_workbook(xlsx)
        wb3["Cases"]["C2"] = "click buy twice"
        wb3.save(xlsx)
        ev2 = self._eval(run_dir)
        self.assertEqual(ev2["acceptance_status"], "stale")
        detail = ev2["stale_details"]["cases_xlsx"]
        self.assertEqual(detail["modified_case_ids"], ["CASE-1"])
        self.assertEqual(detail["affected_check_ids"], ["check-1"])

        # Delete CASE-2 row -> reported in deleted_case_ids
        wb4 = openpyxl.load_workbook(xlsx)
        wb4["Cases"].delete_rows(3)
        wb4.save(xlsx)
        ev3 = self._eval(run_dir)
        self.assertEqual(ev3["stale_details"]["cases_xlsx"]["deleted_case_ids"], ["CASE-2"])

        # Corrupt workbook -> conservative stale fallback
        xlsx.write_bytes(b"not-a-valid-xlsx")
        ev4 = self._eval(run_dir)
        self.assertEqual(ev4["acceptance_status"], "stale")
        self.assertEqual(ev4["stale_details"]["cases_xlsx"]["reason"], "unparseable-excel-conservative-stale")

    def test_default_file_hash_policy_still_stales_on_excel_comment(self):
        xlsx = self.root / "plain.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["case_id", "steps"])
        ws.append(["CASE-1", "step 1"])
        wb.save(xlsx)

        scope = copy.deepcopy(self.base_scope)
        scope["sources"] = [{"id": "source", "kind": "local-check", "path": "plain.xlsx"}]
        run_dir = self._freeze("excel-default", scope)

        wb2 = openpyxl.load_workbook(xlsx)
        wb2.active["A1"].comment = Comment("note", "qa")
        wb2.save(xlsx)
        self.assertEqual(self._eval(run_dir)["acceptance_status"], "stale")

    # ---- Behavior 03: coverage_breakdown ----
    def test_coverage_breakdown_distinguishes_recorded_vs_executed(self):
        run_dir = self._freeze("cov-bd")
        record(self._make_attempt(run_dir, "blocked", action_initiated=False), self.root, run_dir)
        res = self._eval(run_dir)
        self.assertEqual(res["coverage_status"], "complete")
        self.assertEqual(res["acceptance_status"], "blocked")
        bd = res["coverage_breakdown"]
        self.assertEqual(bd["required_total"], 1)
        self.assertEqual(bd["recorded_count"], 1)
        self.assertEqual(bd["unrecorded_count"], 0)
        self.assertEqual(bd["action_initiated_count"], 0)
        self.assertEqual(bd["action_uninitiated_count"], 1)
        self.assertEqual(bd["action_initiation_unknown_count"], 0)
        self.assertEqual(bd["blocked_count"], 1)

        # Legacy attempt without action_initiated reports unknown
        r2 = self._freeze("cov-unknown")
        record(self._make_attempt(r2, "blocked"), self.root, r2)
        self.assertEqual(self._eval(r2)["coverage_breakdown"]["action_initiation_unknown_count"], 1)

    # ---- Enhancement #1: human + automation Excel collaborative sync ----
    def test_excel_human_import_and_sync_conflict_detection(self):
        xlsx = self.root / "collab.xlsx"
        out_xlsx = self.root / "collab-synced.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append([
            "case_id", "steps", "human_status", "human_verifier", "human_checked_at",
            "human_notes", "human_evidence", "human_build",
        ])
        ws.append(["CASE-1", "s1", "passed", "alice", "2026-12-25T10:00:00Z", "looks good", "shot1.png", "build-2"])
        ws.append(["CASE-2", "s2", "passed", "bob", "2026-12-25T10:05:00Z", "ok", "shot2.png", "build-1"])
        ws.append(["CASE-3", "s3", "blocked", "carol", "2026-12-25T10:10:00Z", "env down", "", "build-2"])
        wb.save(xlsx)

        imported = import_human_results(xlsx)
        self.assertEqual(imported["record_count"], 3)
        self.assertEqual(imported["records"][0]["verifier"], "alice")

        report = {
            "checks": {
                "c1": {"case_id": "CASE-1", "status": "failed", "attempt_ids": ["a1"], "evidence": [{"path": "e1.json"}]},
                "c2": {"case_id": "CASE-2", "status": "passed", "attempt_ids": ["a2"], "evidence": [{"path": "e2.json"}]},
            }
        }
        # Refuse in-place overwrite
        with self.assertRaises(ExcelCaseError):
            sync_excel_results(xlsx, report, "build-2", xlsx)

        summary = sync_excel_results(xlsx, report, "build-2", out_xlsx)
        self.assertEqual(summary["matched_cases"], 2)
        self.assertEqual(summary["conflict_count"], 2)
        conflict_types = {c["case_id"]: c["type"] for c in summary["conflicts"]}
        self.assertEqual(conflict_types["CASE-1"], "STATUS_CONFLICT")
        self.assertEqual(conflict_types["CASE-2"], "BUILD_MISMATCH")

        wb_out = openpyxl.load_workbook(out_xlsx)
        ws_out = wb_out.active
        headers = {ws_out.cell(row=1, column=c).value: c for c in range(1, ws_out.max_column + 1)}
        # Human notes untouched
        self.assertEqual(ws_out.cell(row=2, column=headers["human_notes"]).value, "looks good")
        self.assertEqual(ws_out.cell(row=2, column=headers["auto_status"]).value, "failed")
        self.assertIn("CONFLICT", ws_out.cell(row=2, column=headers["collab_status"]).value)
        self.assertEqual(ws_out.cell(row=4, column=headers["collab_status"]).value, "HUMAN_ONLY")

        # CLI --fail-on-conflict returns exit 1
        rep_path = self.root / "rep.json"
        write_new(rep_path, report)
        proc = subprocess.run(
            [
                sys.executable, str(SHARED_SCRIPTS / "excel_cases.py"),
                "sync-excel", "--xlsx", str(xlsx), "--report", str(rep_path),
                "--build", "build-2", "--output", str(self.root / "cli-out.xlsx"),
                "--fail-on-conflict",
            ],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, 1)

    # ---- Enhancement #2: read-only status query ----
    def test_status_reports_progress_and_pending_checks(self):
        scope = copy.deepcopy(self.base_scope)
        scope["checks"].append({
            **copy.deepcopy(scope["checks"][0]),
            "id": "check-2",
            "case_id": "CASE-2",
            "depends_on": ["check-1"],
        })
        run_dir = self._freeze("status-run", scope)
        record(self._make_attempt(run_dir, "blocked", check_id="check-1", action_initiated=False, reason="waiting otp"), self.root, run_dir)
        st = run_status(self.root, run_dir)
        self.assertEqual(st["coverage_breakdown"]["required_total"], 2)
        self.assertEqual(st["coverage_breakdown"]["blocked_count"], 1)
        self.assertEqual(st["coverage_breakdown"]["not_run_count"], 1)
        pending = {p["check_id"]: p for p in st["pending_required_checks"]}
        self.assertTrue(pending["check-1"]["ready_to_run"])
        self.assertEqual(pending["check-1"]["blocked_reasons"], ["waiting otp"])
        self.assertFalse(pending["check-2"]["ready_to_run"])
        self.assertEqual(pending["check-2"]["unmet_dependencies"], ["check-1"])
        self.assertIn("check-1", st["evidence_index"])

    # ---- Enhancement #3: data dependency summary ----
    def test_plan_data_summarizes_reusable_consumable_and_conflicts(self):
        scope = copy.deepcopy(self.base_scope)
        scope["capabilities"].append({
            "id": "blocked-cap",
            "target_id": "web",
            "availability": "unavailable",
            "authorization": "granted",
            "actions": ["read"],
            "scope": "admin",
            "basis": "no vpn",
            "checked_at": _iso(),
        })
        scope["checks"][0]["data_requirements"] = [
            {"id": "user_vip", "kind": "reusable", "description": "VIP account"},
            {"id": "coupon_20", "kind": "consumable", "description": "20 CNY coupon", "exclusive_group": "wallet-1"},
        ]
        scope["checks"].append({
            **copy.deepcopy(scope["checks"][0]),
            "id": "check-2",
            "case_id": "CASE-2",
            "data_requirements": [
                {"id": "user_vip", "kind": "reusable", "description": "VIP account"},
                {"id": "coupon_20", "kind": "consumable", "description": "20 CNY coupon", "exclusive_group": "wallet-1", "available": False},
            ],
        })
        scope["checks"].append({
            **copy.deepcopy(scope["checks"][0]),
            "id": "check-3",
            "case_id": "CASE-3",
            "capability_ids": ["blocked-cap"],
            "data_requirements": [],
        })
        run_dir = self._freeze("data-plan", scope)
        plan = plan_data(self.root, run_dir=run_dir)
        self.assertEqual(plan["reusable_data"][0]["id"], "user_vip")
        self.assertEqual(plan["consumable_data"][0]["required_quantity"], 2)
        self.assertEqual(plan["exclusive_conflicts"][0]["exclusive_group"], "wallet-1")
        self.assertEqual(plan["runnable_now_check_ids"], ["check-1"])
        blocked_ids = {b["check_id"] for b in plan["blocked_by_prerequisites"]}
        self.assertEqual(blocked_ids, {"check-2", "check-3"})

    # ---- Enhancement #4: cross-platform joint assertion ----
    def test_joint_assert_lottery_end_to_end_and_failures(self):
        t0 = datetime.now(timezone.utc)
        spec = {
            "correlation_key": "draw_id",
            "correlation_value": "DRAW-1001",
            "async_window": {"action_at": _iso(t0), "max_wait_seconds": 10},
            "layers": {
                "before": {
                    "correlation_value": "DRAW-1001",
                    "observed_at": _iso(t0),
                    "data": {"chances": 3, "stock": 10, "points": 100},
                },
                "ui": {
                    "correlation_value": "DRAW-1001",
                    "observed_at": _iso(t0 + timedelta(seconds=1)),
                    "data": {"prize_name": "50 Points", "phone": "13800138000"},
                },
                "api": {
                    "correlation_value": "DRAW-1001",
                    "observed_at": _iso(t0 + timedelta(seconds=1)),
                    "data": {"chances": 2, "token": "Bearer abcdefghijklmnop123456"},
                },
                "readonly_query": {
                    "correlation_value": "DRAW-1001",
                    "observed_at": _iso(t0 + timedelta(seconds=3)),
                    "authorization_basis": "approved read-only replica ticket-1",
                    "data": {"stock": 9, "points": 150, "ledger_reason": "draw DRAW-1001"},
                },
            },
            "assertions": [
                {"id": "prize", "layer": "ui", "path": "prize_name", "op": "eq", "expected": "50 Points"},
                {"id": "chances-dec", "layer": "api", "path": "chances", "op": "delta_eq", "baseline_layer": "before", "baseline_path": "chances", "expected": -1},
                {"id": "stock-dec", "layer": "readonly_query", "path": "stock", "op": "delta_eq", "baseline_layer": "before", "baseline_path": "stock", "expected": -1},
                {"id": "points-inc", "layer": "readonly_query", "path": "points", "op": "delta_eq", "baseline_layer": "before", "baseline_path": "points", "expected": 50},
                {"id": "phone-redacted", "layer": "ui", "path": "phone", "op": "exists"},
            ],
        }
        obs = evaluate_joint_assertion(spec)
        self.assertEqual(obs["assertion"]["status"], "passed")
        self.assertGreaterEqual(obs["joint_details"]["redacted_fields_count"], 2)
        phone_diff = next(d for d in obs["joint_details"]["diffs"] if d["id"] == "phone-redacted")
        self.assertEqual(phone_diff["actual"], "[REDACTED]")

        # Feeds directly into test_run.py record + evaluate
        run_dir = self._freeze("joint-run")
        record(self._make_attempt(run_dir, "passed", action_initiated=True, raw_payload=obs), self.root, run_dir)
        self.assertEqual(self._eval(run_dir)["acceptance_status"], "passed")

        # Correlation mismatch + async timeout + delta mismatch -> failed
        bad_spec = copy.deepcopy(spec)
        bad_spec["layers"]["api"]["correlation_value"] = "DRAW-9999"
        bad_spec["layers"]["readonly_query"]["observed_at"] = _iso(t0 + timedelta(seconds=30))
        bad_spec["layers"]["readonly_query"]["data"]["stock"] = 10
        bad_obs = evaluate_joint_assertion(bad_spec)
        self.assertEqual(bad_obs["assertion"]["status"], "failed")
        self.assertFalse(bad_obs["joint_details"]["correlation_matched"])
        self.assertFalse(bad_obs["joint_details"]["async_within_window"])
        self.assertEqual(bad_obs["joint_details"]["checks_failed"], 1)

        # Missing readonly authorization_basis -> inconclusive
        no_auth_spec = copy.deepcopy(spec)
        del no_auth_spec["layers"]["readonly_query"]["authorization_basis"]
        self.assertEqual(evaluate_joint_assertion(no_auth_spec)["assertion"]["status"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
