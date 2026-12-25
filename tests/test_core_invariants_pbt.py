#!/usr/bin/env python3
"""Lightweight Hypothesis property-based tests for TestKit's 4 core gate scripts."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from hypothesis import given, settings, strategies as st

    HAS_HYPOTHESIS = True
except ImportError:  # pragma: no cover - optional fallback when hypothesis absent
    HAS_HYPOTHESIS = False

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "skills" / "_test-run-shared" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills" / "whitebox-audit" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills" / "test-graduate" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills" / "spec-verify" / "scripts"))

import graduate_audit  # noqa: E402
import joint_assert  # noqa: E402
import spec_verify  # noqa: E402
import test_run  # noqa: E402
import whitebox_audit  # noqa: E402

BASE_TIME = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)


def _make_check(check_id: str, required: bool) -> dict:
    return {
        "id": check_id,
        "case_id": f"CASE-{check_id}",
        "source_id": "src",
        "requirement_refs": [],
        "oracle": "ok",
        "target_id": "web",
        "required": required,
        "effect": "read",
        "cleanup": "not-required",
        "depends_on": [],
        "capability_ids": ["cap"],
        "binding": {"runner": "observation", "selector": "/assertion"},
    }


def _make_attempt(idx: int, check_id: str, kind: str) -> dict:
    start = (BASE_TIME + timedelta(seconds=idx * 2)).isoformat()
    end = (BASE_TIME + timedelta(seconds=idx * 2 + 1)).isoformat()
    base = {
        "id": f"a-{idx}",
        "check_id": check_id,
        "target": {"id": "web", "platform": "web", "build": "b1", "environment": "test"},
        "started_at": start,
        "finished_at": end,
        "cleanup_status": "not-required",
        "reason": "pbt",
        "evidence": [],
    }
    if kind == "passed":
        base["status"] = "passed"
        base["action_initiated"] = True
    elif kind == "failed":
        base["status"] = "failed"
        base["action_initiated"] = True
    elif kind == "blocked-pre":
        base["status"] = "blocked"
        base["action_initiated"] = False
    elif kind == "blocked-post":
        base["status"] = "blocked"
        base["action_initiated"] = True
    elif kind == "blocked-legacy":
        base["status"] = "blocked"
    elif kind == "error":
        base["status"] = "error"
    else:
        base["status"] = "inconclusive"
    return base


@unittest.skipUnless(HAS_HYPOTHESIS, "hypothesis is not installed")
class CoreInvariantsPropertyTests(unittest.TestCase):
    @settings(max_examples=35, deadline=None)
    @given(
        seq=st.lists(
            st.sampled_from(["passed", "failed", "blocked-pre", "blocked-post", "blocked-legacy", "error", "inconclusive"]),
            min_size=1,
            max_size=6,
        ).filter(lambda xs: "failed" in xs)
    )
    def test_failed_attempt_never_resolves_to_passed(self, seq):
        checks = {"c1": _make_check("c1", True)}
        attempts = [_make_attempt(i, "c1", k) for i, k in enumerate(seq)]
        prov = {a["id"]: [] for a in attempts}
        res = test_run._aggregate_checks(checks, attempts, prov)
        self.assertNotEqual(res["c1"]["status"], "passed")

    @settings(max_examples=35, deadline=None)
    @given(
        prefix=st.lists(
            st.sampled_from(["blocked-pre", "blocked-post", "blocked-legacy"]),
            min_size=1,
            max_size=4,
        ),
        include_pass_count=st.integers(min_value=1, max_value=2),
    )
    def test_unsuperseded_blocked_plus_passed_never_passes(self, prefix, include_pass_count):
        checks = {"c1": _make_check("c1", True)}
        seq = prefix + ["passed"] * include_pass_count
        attempts = [_make_attempt(i, "c1", k) for i, k in enumerate(seq)]
        prov = {a["id"]: [] for a in attempts}
        res = test_run._aggregate_checks(checks, attempts, prov)
        self.assertNotEqual(res["c1"]["status"], "passed")

    @settings(max_examples=35, deadline=None)
    @given(
        req_flags=st.lists(st.booleans(), min_size=1, max_size=8).filter(any),
        per_check=st.lists(
            st.lists(
                st.sampled_from(["passed", "failed", "blocked-pre", "blocked-post", "blocked-legacy", "error", "inconclusive"]),
                min_size=0,
                max_size=3,
            ),
            min_size=1,
            max_size=8,
        ),
    )
    def test_coverage_breakdown_conservation_laws(self, req_flags, per_check):
        checks = {f"c{i}": _make_check(f"c{i}", flag) for i, flag in enumerate(req_flags)}
        attempts = []
        seq_id = 0
        for i, cid in enumerate(checks):
            kinds = per_check[i % len(per_check)]
            for kind in kinds:
                attempts.append(_make_attempt(seq_id, cid, kind))
                seq_id += 1
        prov = {a["id"]: [] for a in attempts}
        res = test_run._aggregate_checks(checks, attempts, prov)
        bd = test_run._compute_coverage_breakdown(checks, res, attempts)

        self.assertEqual(bd["recorded_count"] + bd["unrecorded_count"], bd["required_total"])
        status_sum = (
            bd["passed_count"]
            + bd["failed_count"]
            + bd["blocked_count"]
            + bd["inconclusive_count"]
            + bd["error_count"]
            + bd["not_run_count"]
        )
        self.assertEqual(status_sum, bd["required_total"])
        action_sum = (
            bd["action_initiated_count"]
            + bd["action_uninitiated_count"]
            + bd["action_initiation_unknown_count"]
        )
        self.assertEqual(action_sum, bd["recorded_count"])

    @settings(max_examples=35, deadline=None)
    @given(
        entries=st.lists(
            st.tuples(
                st.sampled_from(["1", "2", "PIT-1", "STRYKER-1"]),
                st.sampled_from(["src/a.ts", "src/b.ts", "pkg/pay.go"]),
                st.integers(min_value=1, max_value=50),
            ),
            min_size=1,
            max_size=25,
        )
    )
    def test_whitebox_mutant_ids_always_globally_unique(self, entries):
        mutants = [{"id": raw_id, "file": fp, "line": ln} for raw_id, fp, ln in entries]
        whitebox_audit._disambiguate_mutant_ids(mutants)
        ids = [m["id"] for m in mutants]
        self.assertEqual(len(ids), len(set(ids)))

    @settings(max_examples=35, deadline=None)
    @given(
        prefix=st.sampled_from(["a/", "b/"]),
        segment=st.from_regex(r"[a-z][a-z0-9_]{0,10}", fullmatch=True),
        filename=st.from_regex(r"[a-z][a-z0-9_]{0,8}\.(py|ts|go)", fullmatch=True),
    )
    def test_normalize_path_preserves_real_ab_dirs(self, prefix, segment, filename):
        raw = f"{prefix}{segment}/{filename}"
        norm = whitebox_audit._normalize_path(raw)
        self.assertTrue(norm.startswith(prefix), f"{raw} -> {norm}")

    @settings(max_examples=35, deadline=None)
    @given(
        count=st.integers(min_value=1, max_value=8),
        drop_idx=st.integers(min_value=0, max_value=7),
    )
    def test_missing_in_diff_mutant_triage_always_blocks(self, count, drop_idx):
        drop = drop_idx % count
        ids = [f"M-{i}" for i in range(count)]
        evidence = {
            "schema_version": 1,
            "redacted": True,
            "detected_audit_level": "L2",
            "actionable_mutants": [{"id": mid, "in_diff": True, "status": "survived"} for mid in ids],
        }
        triage = [
            {"mutant_id": mid, "priority": "P1", "disposition": "must-fix-unit-test", "rationale": "ok"}
            for i, mid in enumerate(ids)
            if i != drop
        ]
        audit = {
            "schema_version": 1,
            "audit_level": "L2",
            "verdict": "block",
            "invariant_coverage": [],
            "unit_test_findings": [],
            "mutant_triage": triage,
            "dev_rework_items": [],
            "qa_targeted_regression": [],
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ev_p = root / "ev.json"
            au_p = root / "au.json"
            ev_p.write_text(json.dumps(evidence), encoding="utf-8")
            au_p.write_text(json.dumps(audit), encoding="utf-8")
            res, code = whitebox_audit.validate_audit(au_p, evidence_path=ev_p)
            self.assertEqual(code, 2)
            self.assertFalse(res["valid"])

    @settings(max_examples=35, deadline=None)
    @given(
        secret_body=st.from_regex(r"[A-Za-z0-9]{12,20}", fullmatch=True),
        key_name=st.sampled_from(["token", "password", "phone", "secret", "api_key"]),
        use_bearer=st.booleans(),
    )
    def test_joint_assert_never_leaks_sensitive_values(self, secret_body, key_name, use_bearer):
        marker = f"SECVAL{secret_body}"
        stored = f"Bearer {marker}" if use_bearer else marker
        spec = {
            "correlation_key": "biz_id",
            "correlation_value": "BIZ-1",
            "layers": {
                "api": {
                    "correlation_value": "BIZ-1",
                    "data": {"nested": [{key_name: stored, "note": f"sk-{marker}"}]},
                }
            },
            "assertions": [
                {"id": "a1", "layer": "api", "path": f"nested.0.{key_name}", "op": "exists"},
                {"id": "a2", "layer": "api", "path": "nested.0.note", "op": "exists"},
            ],
        }
        obs = joint_assert.evaluate_joint_assertion(spec)
        serialized = json.dumps(obs, ensure_ascii=False)
        self.assertNotIn(marker, serialized)

    @settings(max_examples=25, deadline=None)
    @given(
        cases=st.lists(
            st.tuples(
                st.sampled_from(["P0", "P1", "P2", "P3"]),
                st.booleans(),
            ),
            min_size=1,
            max_size=6,
        )
    )
    def test_graduate_audit_p0_red_and_no_abs_path(self, cases):
        lines = []
        for idx, (prio, red) in enumerate(cases, start=1):
            lines.extend(
                [
                    f"// @testkit-case: CASE-{idx}",
                    f"// @testkit-priority: {prio}",
                    f"// @testkit-red-verified: {'true' if red else 'false'}",
                    f"test('t{idx}', async () => {{}});",
                ]
            )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "multi.spec.ts").write_text("\n".join(lines) + "\n", encoding="utf-8")
            manifest, _ = graduate_audit.scan_index(root)
            self.assertFalse(manifest["repo_dir"].startswith("/"))
            self.assertNotIn("/Users/", manifest["repo_dir"])
            self.assertNotIn("/home/", manifest["repo_dir"])
            expect_warn = any(p == "P0" and not r for p, r in cases)
            has_warn = any(w["type"] == "P0_RED_NOT_VERIFIED" for w in manifest["warnings"])
            self.assertEqual(has_warn, expect_warn)

    @settings(max_examples=35, deadline=None)
    @given(
        violation=st.sampled_from(["static-only", "unverified-static", "zero-killed", "strict-no-report"]),
        inv_id=st.from_regex(r"INV-[1-9][0-9]{0,2}", fullmatch=True),
    )
    def test_spec_verify_anti_hallucination_gate(self, violation, inv_id):
        sha = hashlib.sha256(b"prd").hexdigest()
        engine = "static-only" if violation == "static-only" else "python-bfs"
        mode = "unverified-static" if violation in {"static-only", "unverified-static"} else "tool-verified"
        killed = 0 if violation == "zero-killed" else 1
        strict = violation == "strict-no-report"
        payload = {
            "schema_version": 1,
            "change_id": "pbt-change",
            "source_file": "requirements.md",
            "source_sha256": sha,
            "engine": engine,
            "verification_mode": mode,
            "invariants": [
                {
                    "id": inv_id,
                    "title": "rule",
                    "rule": "x >= 0",
                    "category": "boundary",
                    "priority": "P0",
                    "verification_status": "verified",
                    "spec_mutation": {"total": 1, "killed": killed},
                }
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "invariants.json"
            p.write_text(json.dumps(payload), encoding="utf-8")
            res, code = spec_verify.validate_invariants(p, strict=strict)
            self.assertEqual(code, 2)
            self.assertFalse(res["valid"])


class MutationSpotcheckSmokeTests(unittest.TestCase):
    def test_mutation_spotcheck_kills_boundary_mutant_and_emits_whitebox_json(self):
        spotcheck = REPO_ROOT / "scripts" / "run_mutation_spotcheck.py"
        wb_script = REPO_ROOT / "skills" / "whitebox-audit" / "scripts" / "whitebox_audit.py"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod = root / "discount.py"
            mod.write_text(
                "def eligible(amount: int) -> bool:\n"
                "    return amount >= 100\n",
                encoding="utf-8",
            )
            original_bytes = mod.read_bytes()
            test_file = root / "test_discount.py"
            test_file.write_text(
                "from discount import eligible\n"
                "assert eligible(100) is True\n"
                "assert eligible(99) is False\n",
                encoding="utf-8",
            )
            report = root / "spotcheck.json"
            proc = subprocess.run(
                [sys.executable, str(spotcheck), "--source", str(mod), "--test", str(test_file), "--output", str(report)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(mod.read_bytes(), original_bytes)
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertTrue(data["baseline_passed"])
            self.assertEqual(data["summary"]["killed"], 1)
            self.assertEqual(data["summary"]["survived"], 0)

            ev_out = root / "wb-ev.json"
            wb_proc = subprocess.run(
                [sys.executable, str(wb_script), "collect", "--mutation", str(report), "--output", str(ev_out)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(wb_proc.returncode, 0, wb_proc.stderr)
            ev = json.loads(ev_out.read_text(encoding="utf-8"))
            self.assertEqual(ev["mutation_summary"]["formats"], ["generic-json"])
            self.assertEqual(ev["mutation_summary"]["killed"], 1)


if __name__ == "__main__":
    unittest.main()
