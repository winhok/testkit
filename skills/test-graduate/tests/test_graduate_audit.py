import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "graduate_audit.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=20,
    )


class TestGraduateAudit(unittest.TestCase):
    def test_detect_stack_finds_ui_and_api_frameworks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(
                json.dumps({"devDependencies": {"@playwright/test": "^1.50.0", "@midscene/web": "^0.1.0"}}),
                encoding="utf-8",
            )
            (root / "playwright.config.ts").write_text("export default {};\n", encoding="utf-8")
            (root / "pyproject.toml").write_text("[project]\ndependencies=['pytest','httpx']\n", encoding="utf-8")
            (root / "api-tests").mkdir()
            (root / "api-tests" / "login.hurl").write_text("GET https://api.example.invalid/health\n", encoding="utf-8")
            (root / "api-tests" / "workflow.yaml").write_text("arazzo: 1.1.0\n", encoding="utf-8")

            res = _run("detect-stack", str(root))
            self.assertEqual(res.returncode, 0, res.stderr)
            info = json.loads(res.stdout)
            self.assertIn("playwright", info["detected_ui_stacks"])
            self.assertIn("midscene", info["detected_ui_stacks"])
            self.assertIn("arazzo", info["detected_api_stacks"])
            self.assertIn("hurl", info["detected_api_stacks"])
            self.assertIn("pytest", info["detected_api_stacks"])

    def test_scan_index_extracts_annotations_and_cross_checks_testlib(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "e2e").mkdir()
            (root / "e2e" / "checkout.spec.ts").write_text(
                "// @testkit-case: CASE-P0-1\n"
                "// @testkit-priority: P0\n"
                "// @testkit-req: REQ-001\n"
                "// @testkit-red-verified: true\n"
                "const token = process.env.API_TOKEN;\n"
                "test('checkout', async () => {});\n",
                encoding="utf-8",
            )
            (root / "api-tests").mkdir()
            (root / "api-tests" / "auth.hurl").write_text(
                "# @testkit-case: CASE-P1-1\n"
                "# @testkit-priority: P1\n"
                "GET https://api.example.invalid/me\n"
                "Authorization: Bearer {{auth_token}}\n",
                encoding="utf-8",
            )
            (root / "tests").mkdir()
            (root / "tests" / "test_orphan.py").write_text(
                "# @testkit-case: CASE-ORPHAN-9\n"
                "# @testkit-priority: P2\n"
                "import os\n"
                "def test_ok():\n"
                "    token = os.environ['API_TOKEN']\n",
                encoding="utf-8",
            )
            (root / "e2e" / "visual.yaml").write_text(
                "testkit_case: CASE-P1-2\n"
                "testkit_priority: P1\n"
                "testkit_red_verified: true\n",
                encoding="utf-8",
            )

            tl = root / "testspec" / "testlib" / "modules" / "shop"
            tl.mkdir(parents=True)
            (tl / "pay.json").write_text(
                json.dumps({
                    "cases": [
                        {"id": "CASE-P0-1", "priority": "P0", "status": "active"},
                        {"id": "CASE-P1-1", "priority": "P1", "status": "active"},
                        {"id": "CASE-P1-2", "priority": "P1", "status": "active"},
                        {"id": "CASE-P1-MISS", "priority": "P1", "status": "active"},
                        {"id": "CASE-DEPRECATED-1", "priority": "P0", "status": "deprecated"},
                    ]
                }),
                encoding="utf-8",
            )

            manifest_path = root / "regression-manifest.json"
            res = _run("scan-index", str(root), "--output", str(manifest_path), "--testlib", str(root / "testspec" / "testlib"))
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["summary"]["asset_files"], 4)
            self.assertEqual(manifest["summary"]["hard_error_count"], 0)
            self.assertEqual(manifest["summary"]["warning_count"], 0)
            cov = manifest["testlib_coverage"]
            self.assertEqual(cov["total_active_cases"], 4)
            self.assertEqual(cov["automated_case_ids"], ["CASE-P0-1", "CASE-P1-1", "CASE-P1-2"])
            self.assertEqual(cov["unautomated_p0_p1_case_ids"], ["CASE-P1-MISS"])
            self.assertEqual(cov["orphan_automation_case_ids"], ["CASE-ORPHAN-9"])

            # Render coverage deterministically & protect manifest overwrite
            md_path = root / "regression-coverage.md"
            r1 = _run("render-coverage", str(manifest_path), "--output", str(md_path))
            self.assertEqual(r1.returncode, 0, r1.stderr)
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("CASE-P0-1", md_text)
            self.assertIn("CASE-P1-MISS", md_text)

            r_bad = _run("render-coverage", str(manifest_path), "--output", str(manifest_path))
            self.assertEqual(r_bad.returncode, 2)

    def test_hardcoded_secret_blocks_and_sleep_warns_under_strict(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad = root / "test_bad.py"
            bad.write_text(
                "# @testkit-case: CASE-BAD-1\n"
                "# @testkit-priority: P0\n"
                "import time\n"
                "password = 'supersecretliteral'\n"
                "time.sleep(3)\n",
                encoding="utf-8",
            )
            out = root / "manifest.json"
            res = _run("scan-index", str(root), "--output", str(out))
            self.assertEqual(res.returncode, 2)
            m = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(m["summary"]["hard_error_count"], 1)
            self.assertEqual(m["hard_errors"][0]["type"], "HARDCODED_SECRET")
            self.assertGreaterEqual(m["summary"]["warning_count"], 2)  # sleep + P0 red unverified

            # Sleep-only passes normally, fails under --strict
            bad.write_text(
                "# @testkit-case: CASE-SLEEP-1\n"
                "# @testkit-priority: P1\n"
                "import time\n"
                "time.sleep(1)\n",
                encoding="utf-8",
            )
            self.assertEqual(_run("scan-index", str(root), "--output", str(out)).returncode, 0)
            self.assertEqual(_run("scan-index", str(root), "--output", str(out), "--strict").returncode, 2)

            # Refuse overwriting a scanned test file
            self.assertEqual(_run("scan-index", str(root), "--output", str(bad)).returncode, 2)

    def test_safe_repo_dir_and_multi_case_annotations(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            spec = root / "checkout.spec.ts"
            spec.write_text(
                "// @testkit-case: CASE-P0-VERIFIED\n"
                "// @testkit-priority: P0\n"
                "// @testkit-req: REQ-001\n"
                "// @testkit-red-verified: true\n"
                "test('verified', async () => {});\n\n"
                "// @testkit-case: CASE-P0-UNVERIFIED\n"
                "// @testkit-priority: P0\n"
                "// @testkit-req: REQ-002\n"
                "// @testkit-red-verified: false\n"
                "test('unverified', async () => {});\n\n"
                "// @testkit-case: CASE-P2-1\n"
                "// @testkit-priority: P2\n"
                "test('minor', async () => {});\n",
                encoding="utf-8",
            )
            det = json.loads(_run("detect-stack", str(root)).stdout)
            self.assertFalse(det["repo_dir"].startswith("/"))
            self.assertNotIn("/Users/", det["repo_dir"])

            out = root / "manifest.json"
            res = _run("scan-index", str(root), "--output", str(out))
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            manifest = json.loads(out.read_text(encoding="utf-8"))
            self.assertFalse(manifest["repo_dir"].startswith("/"))
            self.assertNotIn("/Users/", manifest["repo_dir"])

            asset = manifest["assets"][0]
            self.assertEqual(asset["priority"], "P0")
            self.assertFalse(asset["red_verified"])
            by_id = {c["id"]: c for c in asset["cases"]}
            self.assertTrue(by_id["CASE-P0-VERIFIED"]["red_verified"])
            self.assertFalse(by_id["CASE-P0-UNVERIFIED"]["red_verified"])
            self.assertEqual(by_id["CASE-P2-1"]["priority"], "P2")
            p0_warns = [w for w in manifest["warnings"] if w["type"] == "P0_RED_NOT_VERIFIED"]
            self.assertEqual(len(p0_warns), 1)
            self.assertEqual(p0_warns[0]["case_ids"], ["CASE-P0-UNVERIFIED"])

            md_path = root / "cov.md"
            self.assertEqual(_run("render-coverage", str(out), "--output", str(md_path)).returncode, 0)
            md = md_path.read_text(encoding="utf-8")
            self.assertIn("| `checkout.spec.ts` | CASE-P0-VERIFIED | `P0` | REQ-001 | yes |", md)
            self.assertIn("| `checkout.spec.ts` | CASE-P0-UNVERIFIED | `P0` | REQ-002 | no |", md)
            self.assertIn("| `checkout.spec.ts` | CASE-P2-1 | `P2` | - | no |", md)


if __name__ == "__main__":
    unittest.main()
