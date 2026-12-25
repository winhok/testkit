#!/usr/bin/env python3
"""Unit tests for skills/spec-verify/scripts/spec_verify.py."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "spec_verify.py"

WALLET_MODEL = '''"""Synthetic wallet state-machine model checked via stdlib BFS."""
from collections import deque

def main() -> None:
    max_balance = 100
    initial = (100, frozenset())  # (balance, processed_req_ids)
    queue = deque([initial])
    seen = {initial}
    reqs = [("r1", 40), ("r2", 70)]

    while queue:
        balance, done = queue.popleft()
        # INV-001: balance must never go negative
        assert balance >= 0, f"negative balance: {balance}"
        for rid, amt in reqs:
            # Guard 1: idempotency check (INV-002)
            if rid in done:
                continue
            # Guard 2: sufficient funds check (INV-001)
            if balance >= amt:
                nxt = (balance - amt, done | {rid})
                assert nxt[0] <= max_balance
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)

if __name__ == "__main__":
    main()
'''


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


class SpecVerifyTests(unittest.TestCase):
    def test_detect_engines_reports_expected_keys(self):
        proc = _run_cli("detect-engines")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        for key in ("tlc", "alloy", "java", "python_z3", "python_hypothesis", "python_bfs"):
            self.assertIn(key, data["engines"])
        self.assertTrue(data["engines"]["python_bfs"]["available"])
        self.assertIn(
            data["recommended_engine"],
            {"tlc", "python-z3", "python-hypothesis", "python-bfs"},
        )

    def test_run_mutations_kills_real_mutants_and_detects_survivor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root / "wallet.py"
            model.write_text(WALLET_MODEL, encoding="utf-8")
            original_bytes = model.read_bytes()

            mutations = root / "mutations.json"
            mutations.write_text(
                json.dumps(
                    {
                        "mutations": [
                            {
                                "id": "SM-1",
                                "invariant_id": "INV-001",
                                "description": "Drop sufficient funds guard",
                                "target": "if balance >= amt:",
                                "replacement": "if True:",
                            },
                            {
                                "id": "SM-2",
                                "invariant_id": "INV-001",
                                "description": "Relax balance assertion to allow overdraft",
                                "target": "if balance >= amt:\n                nxt = (balance - amt, done | {rid})",
                                "replacement": "if balance + 10 >= amt:\n                nxt = (balance - amt, done | {rid})",
                            },
                            {
                                "id": "SM-3",
                                "invariant_id": "INV-002",
                                "description": "Weak no-op upper bound change (should survive)",
                                "target": "max_balance = 100",
                                "replacement": "max_balance = 120",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            report_path = root / "mut-report.json"

            cmd = f"{sys.executable} {{model}}"
            proc_lenient = _run_cli(
                "run-mutations",
                "--model",
                str(model),
                "--mutations",
                str(mutations),
                "--cmd",
                cmd,
                "--output",
                str(report_path),
            )
            self.assertEqual(proc_lenient.returncode, 0, proc_lenient.stdout + proc_lenient.stderr)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertTrue(report["baseline_passed"])
            self.assertEqual(report["total"], 3)
            self.assertEqual(report["killed"], 2)
            self.assertEqual(report["survived"], 1)
            self.assertEqual(report["apply_error"], 0)
            self.assertAlmostEqual(report["kill_rate"], 0.6667, places=4)
            self.assertEqual(model.read_bytes(), original_bytes)

            proc_strict = _run_cli(
                "run-mutations",
                "--model",
                str(model),
                "--mutations",
                str(mutations),
                "--cmd",
                cmd,
                "--strict",
            )
            self.assertEqual(proc_strict.returncode, 2)

    def test_validate_and_render_valid_invariants(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prd = root / "requirements.md"
            prd.write_text("# Synthetic Wallet PRD\nR1: Balance >= 0.\n", encoding="utf-8")
            sha = hashlib.sha256(prd.read_bytes()).hexdigest()

            payload = {
                "schema_version": 1,
                "change_id": "wallet-refund",
                "source_file": "testspec/changes/wallet-refund/requirements.md",
                "source_sha256": f"sha256:{sha}",
                "engine": "python-bfs",
                "verification_mode": "tool-verified",
                "open_questions": [
                    {
                        "id": "Q-1",
                        "question": "部分退款后再次全额退款是否应拒绝？",
                    }
                ],
                "invariants": [
                    {
                        "id": "INV-001",
                        "title": "余额非负",
                        "rule": "任何并发扣减后账户余额必须 >= 0。",
                        "category": "financial",
                        "priority": "P0",
                        "verification_status": "verified",
                        "spec_mutation": {"total": 2, "killed": 2},
                    },
                    {
                        "id": "INV-002",
                        "title": "累计退款不超实付",
                        "rule": "同一订单累计退款金额 <= 实付金额。",
                        "category": "idempotency",
                        "priority": "P0",
                        "verification_status": "counterexample-found",
                        "counterexample": {
                            "summary": "并发两次部分退款可突破实付上限。",
                            "trace": ["pay(100)", "refund(60)", "refund(60)"],
                            "handoff": "product-question",
                            "question_id": "Q-1",
                        },
                    },
                ],
                "p0_test_points": [
                    {"invariant_id": "INV-001", "summary": "余额 100 并发两次扣减 70 只允许一次成功。"}
                ],
            }
            inv_path = root / "invariants.json"
            inv_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

            mut_report_path = root / "spec-mutation-report.json"
            mut_report_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "baseline_passed": True,
                        "by_invariant": {
                            "INV-001": {"total": 2, "killed": 2, "survived": 0, "timeout": 0, "apply_error": 0}
                        },
                    }
                ),
                encoding="utf-8",
            )

            proc = _run_cli(
                "validate",
                str(inv_path),
                "--canonical",
                str(prd),
                "--mutation-report",
                str(mut_report_path),
                "--strict",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(json.loads(proc.stdout)["valid"])

            # --strict rejects 'verified' without --mutation-report
            no_rep = _run_cli("validate", str(inv_path), "--canonical", str(prd), "--strict")
            self.assertEqual(no_rep.returncode, 2)
            # missing --mutation-report path fails fast
            missing_rep = _run_cli(
                "validate", str(inv_path), "--canonical", str(prd), "--mutation-report", str(root / "typo.json"), "--strict"
            )
            self.assertEqual(missing_rep.returncode, 2)
            # baseline_passed=false rejected
            bad_base_path = root / "bad-base.json"
            bad_base_path.write_text(
                json.dumps({"baseline_passed": False, "by_invariant": {}}), encoding="utf-8"
            )
            self.assertEqual(
                _run_cli("validate", str(inv_path), "--mutation-report", str(bad_base_path), "--strict").returncode, 2
            )
            # killed/total mismatch rejected
            mismatch_path = root / "mismatch.json"
            mismatch_path.write_text(
                json.dumps(
                    {
                        "baseline_passed": True,
                        "by_invariant": {"INV-001": {"total": 2, "killed": 1, "survived": 1, "apply_error": 0}},
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                _run_cli("validate", str(inv_path), "--mutation-report", str(mismatch_path), "--strict").returncode, 2
            )

            md_path = root / "invariants.md"
            ren = _run_cli("render", str(inv_path), "--output", str(md_path))
            self.assertEqual(ren.returncode, 0, ren.stderr)
            md = md_path.read_text(encoding="utf-8")
            self.assertIn("INV-001", md)
            self.assertIn("2/2", md)
            self.assertIn("Q-1", md)
            self.assertIn("余额 100 并发两次扣减 70", md)

    def test_validate_rejects_honesty_violations_and_privacy_leaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prd = root / "requirements.md"
            prd.write_text("# PRD\n", encoding="utf-8")
            sha = hashlib.sha256(prd.read_bytes()).hexdigest()

            bad_cases = [
                # static-only claiming verified
                {
                    "schema_version": 1,
                    "change_id": "fake-verified",
                    "source_file": "requirements.md",
                    "source_sha256": sha,
                    "engine": "static-only",
                    "verification_mode": "unverified-static",
                    "invariants": [
                        {
                            "id": "INV-001",
                            "title": "t",
                            "rule": "r",
                            "category": "financial",
                            "priority": "P0",
                            "verification_status": "verified",
                            "spec_mutation": {"total": 1, "killed": 1},
                        }
                    ],
                },
                # 0 killed mutants claiming verified
                {
                    "schema_version": 1,
                    "change_id": "zero-killed",
                    "source_file": "requirements.md",
                    "source_sha256": sha,
                    "engine": "python-bfs",
                    "verification_mode": "tool-verified",
                    "invariants": [
                        {
                            "id": "INV-001",
                            "title": "t",
                            "rule": "r",
                            "category": "boundary",
                            "priority": "P0",
                            "verification_status": "verified",
                            "spec_mutation": {"total": 1, "killed": 0},
                        }
                    ],
                },
                # missing Q-1 reference
                {
                    "schema_version": 1,
                    "change_id": "missing-q",
                    "source_file": "requirements.md",
                    "source_sha256": sha,
                    "engine": "python-bfs",
                    "verification_mode": "tool-verified",
                    "open_questions": [],
                    "invariants": [
                        {
                            "id": "INV-001",
                            "title": "t",
                            "rule": "r",
                            "category": "concurrency",
                            "priority": "P0",
                            "verification_status": "counterexample-found",
                            "counterexample": {
                                "summary": "race",
                                "trace": ["s1", "s2"],
                                "handoff": "product-question",
                                "question_id": "Q-1",
                            },
                        }
                    ],
                },
                # user-home path leak
                {
                    "schema_version": 1,
                    "change_id": "path-leak",
                    "source_file": "/Users/alice/repo/requirements.md",
                    "source_sha256": sha,
                    "engine": "python-bfs",
                    "verification_mode": "unverified-static",
                    "invariants": [
                        {
                            "id": "INV-001",
                            "title": "t",
                            "rule": "r",
                            "category": "permission",
                            "priority": "P1",
                            "verification_status": "unverified-static",
                        }
                    ],
                },
            ]

            for idx, payload in enumerate(bad_cases):
                path = root / f"bad-{idx}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                proc = _run_cli("validate", str(path), "--canonical", str(prd))
                self.assertEqual(proc.returncode, 2, f"case {idx} should fail: {proc.stdout}")
                self.assertFalse(json.loads(proc.stdout)["valid"])

    def test_syntax_error_duplicate_target_and_companion_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Sibling companion config & module read relative to model directory
            (root / "model.cfg").write_text("LIMIT=100\n", encoding="utf-8")
            (root / "helper.py").write_text("MIN_BAL = 0\n", encoding="utf-8")
            model = root / "model.py"
            model.write_text(
                "from pathlib import Path\n"
                "from helper import MIN_BAL\n"
                "limit = int(Path('model.cfg').read_text().split('=')[1])\n"
                "x = 1\n"
                "y = 1\n"
                "assert limit >= MIN_BAL and x + y == 2\n",
                encoding="utf-8",
            )
            mutations = root / "mutations.json"
            mutations.write_text(
                json.dumps(
                    {
                        "mutations": [
                            {
                                "id": "SM-SYN",
                                "invariant_id": "INV-001",
                                "description": "Broken Python syntax must not count as killed",
                                "target": "assert limit >= MIN_BAL and x + y == 2",
                                "replacement": "assert limit >= (",
                            },
                            {
                                "id": "SM-DUP",
                                "invariant_id": "INV-001",
                                "description": "Ambiguous duplicate target must be apply-error",
                                "target": "= 1",
                                "replacement": "= 2",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            proc = _run_cli(
                "run-mutations",
                "--model",
                str(model),
                "--mutations",
                str(mutations),
                "--cmd",
                f"{sys.executable} {{model}}",
            )
            self.assertEqual(proc.returncode, 2)
            report = json.loads(proc.stdout)
            self.assertTrue(report["baseline_passed"])
            self.assertEqual(report["killed"], 0)
            self.assertEqual(report["apply_error"], 2)
            statuses = {r["id"]: r["status"] for r in report["results"]}
            self.assertEqual(statuses, {"SM-SYN": "apply-error", "SM-DUP": "apply-error"})

    def test_detect_engines_recommends_alloy_when_tlc_missing(self):
        spec = importlib.util.spec_from_file_location("spec_verify_mod", SCRIPT)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        def fake_which(name: str):
            if name == "alloy":
                return "/usr/local/bin/alloy"
            return None

        with (
            mock.patch.object(mod.shutil, "which", side_effect=fake_which),
            mock.patch.object(mod, "_detect_jar", return_value=None),
        ):
            data = mod.detect_engines()
            self.assertTrue(data["engines"]["alloy"]["available"])
            self.assertFalse(data["engines"]["tlc"]["available"])
            self.assertEqual(data["recommended_engine"], "alloy")


if __name__ == "__main__":
    unittest.main()
