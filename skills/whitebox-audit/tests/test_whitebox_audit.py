#!/usr/bin/env python3
"""Unit tests for skills/whitebox-audit/scripts/whitebox_audit.py."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "whitebox_audit.py"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


class WhiteboxAuditTests(unittest.TestCase):
    def test_coverage_formats_and_diff_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # LCOV + diff
            diff_lcov = root / "lcov.diff"
            diff_lcov.write_text(
                "diff --git a/src/pricing.ts b/src/pricing.ts\n"
                "+++ b/src/pricing.ts\n"
                "@@ -10,0 +11,4 @@\n"
                "+a\n+b\n+c\n+d\n",
                encoding="utf-8",
            )
            lcov = root / "lcov.info"
            lcov.write_text(
                "SF:src/pricing.ts\nDA:11,1\nDA:12,0\nDA:13,0\nDA:14,2\nend_of_record\n",
                encoding="utf-8",
            )
            out_lcov = root / "ev-lcov.json"
            self.assertEqual(
                _run_cli("collect", "--diff", str(diff_lcov), "--coverage", str(lcov), "--output", str(out_lcov)).returncode,
                0,
            )
            ev = json.loads(out_lcov.read_text(encoding="utf-8"))
            self.assertEqual(ev["detected_audit_level"], "L1")
            self.assertEqual(ev["coverage_summary"]["diff_coverable_lines"], 4)
            self.assertEqual(ev["coverage_summary"]["diff_covered_lines"], 2)
            self.assertEqual(ev["coverage_summary"]["uncovered_diff_files"][0]["uncovered_ranges"], ["12-13"])

            # Cobertura XML + diff
            cob = root / "cobertura.xml"
            cob.write_text(
                '<coverage><packages><package><classes>'
                '<class filename="src/pricing.ts"><lines>'
                '<line number="11" hits="3"/><line number="12" hits="0"/>'
                '</lines></class></classes></package></packages></coverage>\n',
                encoding="utf-8",
            )
            out_cob = root / "ev-cob.json"
            self.assertEqual(
                _run_cli("collect", "--diff", str(diff_lcov), "--coverage", str(cob), "--output", str(out_cob)).returncode,
                0,
            )
            ev_cob = json.loads(out_cob.read_text(encoding="utf-8"))
            self.assertEqual(ev_cob["coverage_summary"]["diff_covered_lines"], 1)
            self.assertEqual(ev_cob["coverage_summary"]["diff_coverable_lines"], 2)

            # JaCoCo XML suffix reconciliation (com/example/OrderService.java vs src/main/java/...)
            diff_java = root / "java.diff"
            diff_java.write_text(
                "+++ b/src/main/java/com/example/OrderService.java\n"
                "@@ -1,0 +20,2 @@\n+x\n+y\n",
                encoding="utf-8",
            )
            jacoco = root / "jacoco.xml"
            jacoco.write_text(
                '<report name="demo"><package name="com/example">'
                '<sourcefile name="OrderService.java">'
                '<line nr="20" mi="0" ci="3"/><line nr="21" mi="2" ci="0"/>'
                '</sourcefile></package></report>\n',
                encoding="utf-8",
            )
            out_java = root / "ev-java.json"
            self.assertEqual(
                _run_cli("collect", "--diff", str(diff_java), "--coverage", str(jacoco), "--output", str(out_java)).returncode,
                0,
            )
            ev_java = json.loads(out_java.read_text(encoding="utf-8"))
            self.assertEqual(ev_java["coverage_summary"]["formats"], ["jacoco"])
            self.assertEqual(ev_java["coverage_summary"]["diff_coverable_lines"], 2)
            self.assertEqual(ev_java["coverage_summary"]["diff_covered_lines"], 1)

            # Go coverprofile suffix reconciliation (example.com/app/pkg/billing.go vs pkg/billing.go)
            diff_go = root / "go.diff"
            diff_go.write_text(
                "+++ b/pkg/billing.go\n@@ -1,0 +10,3 @@\n+a\n+b\n+c\n",
                encoding="utf-8",
            )
            go_cov = root / "cover.out"
            go_cov.write_text(
                "mode: set\n"
                "example.com/app/pkg/billing.go:10.1,11.5 2 1\n"
                "example.com/app/pkg/billing.go:12.1,12.5 1 0\n",
                encoding="utf-8",
            )
            out_go = root / "ev-go.json"
            self.assertEqual(
                _run_cli("collect", "--diff", str(diff_go), "--coverage", str(go_cov), "--output", str(out_go)).returncode,
                0,
            )
            ev_go = json.loads(out_go.read_text(encoding="utf-8"))
            self.assertEqual(ev_go["coverage_summary"]["formats"], ["go-coverprofile"])
            self.assertEqual(ev_go["coverage_summary"]["diff_coverable_lines"], 3)
            self.assertEqual(ev_go["coverage_summary"]["diff_covered_lines"], 2)

    def test_four_mutation_formats_and_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diff = root / "multi.diff"
            diff.write_text(
                "+++ b/src/coupon.ts\n@@ -1,0 +12,2 @@\n+a\n+b\n"
                "+++ b/src/main/java/com/example/Pay.java\n@@ -1,0 +30,1 @@\n+c\n"
                "+++ b/src/lib.rs\n@@ -1,0 +40,1 @@\n+d\n"
                "+++ b/app/refund.py\n@@ -1,0 +50,1 @@\n+e\n",
                encoding="utf-8",
            )

            stryker = root / "stryker.json"
            stryker.write_text(
                json.dumps(
                    {
                        "files": {
                            "src/coupon.ts": {
                                "mutants": [
                                    {
                                        "id": "S-1",
                                        "mutatorName": "ConditionalExpression",
                                        "location": {"start": {"line": 12}},
                                        "status": "Survived",
                                        "replacement": "subtotal >= 0",
                                        "description": "secret formula snippet",
                                    },
                                    {
                                        "id": "S-2",
                                        "mutatorName": "ArithmeticOperator",
                                        "location": {"start": {"line": 13}},
                                        "status": "Killed",
                                    },
                                ]
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            pitest = root / "mutations.xml"
            pitest.write_text(
                '<mutations>'
                '<mutation status="SURVIVED">'
                '<sourceFile>Pay.java</sourceFile>'
                '<mutatedClass>com.example.Pay</mutatedClass>'
                '<mutatedMethod>charge</mutatedMethod>'
                '<lineNumber>30</lineNumber>'
                '<mutator>ConditionalsBoundaryMutator</mutator>'
                '<description>changed conditional boundary</description>'
                '</mutation></mutations>\n',
                encoding="utf-8",
            )

            cargo = root / "outcomes.json"
            cargo.write_text(
                json.dumps(
                    {
                        "outcomes": [
                            {
                                "scenario": {
                                    "Mutant": {
                                        "file": "src/lib.rs",
                                        "span": {"start": {"line": 40}},
                                        "name": "replace > with >=",
                                        "genre": "BinaryOperator",
                                        "replacement": ">=",
                                    }
                                },
                                "summary": "MissedMutant",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            generic = root / "mutmut.json"
            generic.write_text(
                json.dumps(
                    {
                        "mutants": [
                            {
                                "id": "G-1",
                                "file": "app/refund.py",
                                "line": 50,
                                "mutator": "boundary",
                                "status": "no_coverage",
                                "replacement": "amount - 1",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            out = root / "evidence.json"
            proc = _run_cli(
                "collect",
                "--diff", str(diff),
                "--mutation", str(stryker),
                "--mutation", str(pitest),
                "--mutation", str(cargo),
                "--mutation", str(generic),
                "--redact-source",
                "--output", str(out),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            ev = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(ev["redacted"])
            self.assertEqual(ev["detected_audit_level"], "L2")
            ms = ev["mutation_summary"]
            self.assertEqual(ms["total"], 5)
            self.assertEqual(ms["killed"], 1)
            self.assertEqual(ms["survived"], 3)
            self.assertEqual(ms["no_coverage"], 1)
            self.assertEqual(ms["in_diff_total"], 5)
            self.assertEqual(len(ev["actionable_mutants"]), 4)
            for m in ev["actionable_mutants"]:
                self.assertTrue(m["in_diff"])
                self.assertNotIn("replacement", m)
                self.assertNotIn("description", m)

    def test_l3_test_hygiene_scanner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tdir = root / "tests"
            tdir.mkdir()
            (tdir / "order.spec.ts").write_text(
                "test.skip('ignored case', () => {\n"
                "  const a = jest.fn(); const b = jest.fn(); const c = jest.fn(); const d = jest.fn();\n"
                "  expect(a).toHaveBeenCalled();\n"
                "});\n",
                encoding="utf-8",
            )
            (tdir / "test_empty.py").write_text(
                "@pytest.mark.skip(reason='later')\ndef test_noop():\n    x = 1 + 1\n",
                encoding="utf-8",
            )
            (tdir / "OrderTest.java").write_text(
                "@Disabled\nvoid testMockHeavy() {\n"
                "  Mockito.when(a).thenReturn(1);\n"
                "  Mockito.when(b).thenReturn(2);\n"
                "  assertTrue(true);\n"
                "}\n",
                encoding="utf-8",
            )
            out = root / "ev-l3.json"
            proc = _run_cli("collect", "--test-dir", str(tdir), "--output", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            ev = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(ev["detected_audit_level"], "L3")
            by_name = {Path(item["file"]).name: item["signals"] for item in ev["test_hygiene_signals"]}
            self.assertIn("SKIPPED_TEST", by_name["order.spec.ts"])
            self.assertIn("HIGH_MOCK_TO_ASSERT_RATIO", by_name["order.spec.ts"])
            self.assertIn("SKIPPED_TEST", by_name["test_empty.py"])
            self.assertIn("ZERO_ASSERTIONS_IN_TEST_FILE", by_name["test_empty.py"])
            self.assertIn("SKIPPED_TEST", by_name["OrderTest.java"])
            self.assertIn("HIGH_MOCK_TO_ASSERT_RATIO", by_name["OrderTest.java"])

    def test_validate_and_render_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evidence = {
                "schema_version": 1,
                "redacted": True,
                "detected_audit_level": "L2",
                "coverage_summary": {
                    "overall_coverable_lines": 100,
                    "overall_covered_lines": 80,
                    "overall_line_rate": 0.8,
                    "diff_coverable_lines": 10,
                    "diff_covered_lines": 6,
                    "diff_line_rate": 0.6,
                },
                "mutation_summary": {
                    "mutation_score": 0.5,
                    "survived": 1,
                    "no_coverage": 0,
                    "in_diff_mutation_score": 0.5,
                    "in_diff_survived": 1,
                    "in_diff_no_coverage": 0,
                },
                "actionable_mutants": [
                    {"id": "S-1", "file": "src/coupon.ts", "line": 12, "in_diff": True, "status": "survived"}
                ],
            }
            ev_path = root / "evidence.json"
            ev_path.write_text(json.dumps(evidence), encoding="utf-8")

            # Missing in_diff mutant -> blocked
            dropped = {
                "schema_version": 1,
                "audit_level": "L2",
                "verdict": "pass",
                "invariant_coverage": [],
                "unit_test_findings": [],
                "mutant_triage": [],
                "dev_rework_items": [],
                "qa_targeted_regression": [],
            }
            dropped_path = root / "dropped.json"
            dropped_path.write_text(json.dumps(dropped), encoding="utf-8")
            self.assertEqual(_run_cli("validate", str(dropped_path), "--evidence", str(ev_path)).returncode, 2)

            # P0 blocker with verdict=pass under --strict -> blocked
            bad_pass = {
                **dropped,
                "mutant_triage": [
                    {
                        "mutant_id": "S-1",
                        "priority": "P0",
                        "disposition": "both",
                        "rationale": "门槛 >= 变成 > 会误拒满减券",
                    }
                ],
            }
            bad_pass_path = root / "bad-pass.json"
            bad_pass_path.write_text(json.dumps(bad_pass, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(
                _run_cli("validate", str(bad_pass_path), "--evidence", str(ev_path), "--strict").returncode,
                2,
            )

            # User-home path leak -> blocked
            leak = {**bad_pass, "verdict": "block", "dev_rework_items": ["/Users/alice/secret/a.ts"]}
            leak_path = root / "leak.json"
            leak_path.write_text(json.dumps(leak, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(
                _run_cli("validate", str(leak_path), "--evidence", str(ev_path), "--strict").returncode,
                2,
            )

            # Valid block verdict -> passes and renders cleanly
            good = {
                **bad_pass,
                "verdict": "block",
                "invariant_coverage": [
                    {"invariant_id": "INV-001", "priority": "P0", "status": "partial", "evidence": "S-1 survived"}
                ],
                "dev_rework_items": [
                    {"priority": "P0", "summary": "补齐满 100.00 边界单测", "target": "src/coupon.ts:12"}
                ],
                "qa_targeted_regression": [
                    {"priority": "P0", "summary": "黑盒回归 99.99 / 100.00 / 100.01 门槛", "source": "S-1"}
                ],
            }
            good_path = root / "good.json"
            good_path.write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(
                _run_cli("validate", str(good_path), "--evidence", str(ev_path), "--strict").returncode,
                0,
            )
            md_path = root / "audit.md"
            self.assertEqual(
                _run_cli("render", str(good_path), "--evidence", str(ev_path), "--output", str(md_path)).returncode,
                0,
            )
            md = md_path.read_text(encoding="utf-8")
            self.assertIn("`block`", md)
            self.assertIn("6/10", md)
            self.assertIn("补齐满 100.00 边界单测", md)
            self.assertIn("黑盒回归 99.99 / 100.00 / 100.01 门槛", md)

    def test_mutant_id_collision_missing_paths_ab_dirs_and_l1_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Cross-file Stryker ID collision ("1" in src/a.ts and src/b.ts) + two PITest XMLs (PIT-1)
            diff = root / "col.diff"
            diff.write_text(
                "+++ b/src/a.ts\n@@ -1,0 +10,1 @@\n+a\n"
                "+++ b/src/b.ts\n@@ -1,0 +20,1 @@\n+b\n"
                "+++ b/a/service.py\n@@ -1,0 +5,2 @@\n+x\n+y\n",
                encoding="utf-8",
            )
            stryker = root / "stryker.json"
            stryker.write_text(
                json.dumps(
                    {
                        "files": {
                            "src/a.ts": {
                                "mutants": [
                                    {"id": "1", "mutatorName": "Cond", "location": {"start": {"line": 10}}, "status": "Survived"}
                                ]
                            },
                            "src/b.ts": {
                                "mutants": [
                                    {"id": "1", "mutatorName": "Cond", "location": {"start": {"line": 20}}, "status": "Survived"}
                                ]
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )
            pit1 = root / "pit1.xml"
            pit2 = root / "pit2.xml"
            for pit_file, cls in ((pit1, "com.example.One"), (pit2, "com.example.Two")):
                pit_file.write_text(
                    f'<mutations><mutation status="SURVIVED"><sourceFile>{cls.split(".")[-1]}.java</sourceFile>'
                    f'<mutatedClass>{cls}</mutatedClass><lineNumber>10</lineNumber>'
                    f'<mutator>Math</mutator></mutation></mutations>\n',
                    encoding="utf-8",
                )
            ev_path = root / "ev-col.json"
            proc = _run_cli(
                "collect", "--diff", str(diff), "--mutation", str(stryker),
                "--mutation", str(pit1), "--mutation", str(pit2), "--output", str(ev_path),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            ev = json.loads(ev_path.read_text(encoding="utf-8"))
            ids = [m["id"] for m in ev["actionable_mutants"]]
            self.assertEqual(len(ids), 4)
            self.assertEqual(len(set(ids)), 4)

            # Triaging only one colliding mutant must fail validation
            partial_audit = root / "partial.json"
            partial_audit.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "audit_level": "L2",
                        "verdict": "block",
                        "invariant_coverage": [],
                        "unit_test_findings": [],
                        "mutant_triage": [
                            {"mutant_id": ids[0], "priority": "P1", "disposition": "must-fix-unit-test", "rationale": "only one"}
                        ],
                        "dev_rework_items": [],
                        "qa_targeted_regression": [],
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("validate", str(partial_audit), "--evidence", str(ev_path)).returncode, 2)

            # Explicit missing --evidence / --invariants must fail fast (exit 2)
            self.assertEqual(
                _run_cli("validate", str(partial_audit), "--evidence", str(root / "typo.json")).returncode, 2
            )
            self.assertEqual(
                _run_cli("validate", str(partial_audit), "--invariants", str(root / "typo-inv.json")).returncode, 2
            )
            self.assertEqual(
                _run_cli("render", str(partial_audit), "--evidence", str(root / "typo.json"), "--output", str(root / "out.md")).returncode, 2
            )

            # Top-level a/ directory is NOT stripped by _normalize_path
            lcov_a = root / "a.info"
            lcov_a.write_text("SF:a/service.py\nDA:5,1\nDA:6,0\nend_of_record\n", encoding="utf-8")
            ev_a_path = root / "ev-a.json"
            self.assertEqual(
                _run_cli("collect", "--diff", str(diff), "--coverage", str(lcov_a), "--output", str(ev_a_path)).returncode,
                0,
            )
            ev_a = json.loads(ev_a_path.read_text(encoding="utf-8"))
            self.assertEqual(ev_a["coverage_summary"]["diff_coverable_lines"], 2)
            self.assertEqual(ev_a["coverage_summary"]["diff_covered_lines"], 1)
            self.assertEqual(ev_a["coverage_summary"]["uncovered_diff_files"][0]["file"], "a/service.py")

            # Pure L1 uncovered diff + empty invariant_coverage + pass under --strict -> blocked
            l1_pass = root / "l1-pass.json"
            l1_pass.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "audit_level": "L1",
                        "verdict": "pass",
                        "invariant_coverage": [],
                        "unit_test_findings": [],
                        "mutant_triage": [],
                        "dev_rework_items": [],
                        "qa_targeted_regression": [],
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                _run_cli("validate", str(l1_pass), "--evidence", str(ev_a_path), "--strict").returncode, 2
            )

            # Non-redacted --test-dir outside cwd must not leak /Users/ or /home/
            tdir = root / "abs_tests"
            tdir.mkdir()
            (tdir / "test_demo.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
            ev_hyg_path = root / "ev-hyg.json"
            self.assertEqual(
                _run_cli("collect", "--test-dir", str(tdir.resolve()), "--output", str(ev_hyg_path)).returncode, 0
            )
            ev_hyg = json.loads(ev_hyg_path.read_text(encoding="utf-8"))
            rel_file = ev_hyg["test_hygiene_signals"][0]["file"]
            self.assertFalse(rel_file.startswith("/"))
            self.assertNotIn("/Users/", rel_file)
            self.assertNotIn("/home/", rel_file)

    def test_p0_uncovered_invariant_blocks_pass_under_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p0_payload = {
                "schema_version": 1,
                "audit_level": "L1",
                "verdict": "pass",
                "invariant_coverage": [
                    {"invariant_id": "INV-001", "priority": "P0", "status": "uncovered", "evidence": "no test"}
                ],
                "unit_test_findings": [],
                "mutant_triage": [],
                "dev_rework_items": [],
                "qa_targeted_regression": [],
            }
            p0_path = root / "p0-uncov.json"
            p0_path.write_text(json.dumps(p0_payload), encoding="utf-8")
            self.assertEqual(_run_cli("validate", str(p0_path), "--strict").returncode, 2)

            p1_payload = {
                **p0_payload,
                "invariant_coverage": [
                    {"invariant_id": "INV-002", "priority": "P1", "status": "uncovered", "evidence": "deferred"}
                ],
            }
            p1_path = root / "p1-uncov.json"
            p1_path.write_text(json.dumps(p1_payload), encoding="utf-8")
            self.assertEqual(_run_cli("validate", str(p1_path), "--strict").returncode, 0)


if __name__ == "__main__":
    unittest.main()
