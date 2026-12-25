import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "skills" / "_testspec-shared" / "scripts" / "validate_skill_contracts.py"


class TestValidateSkillContracts(unittest.TestCase):
    def _run_temp_validator(self, temp_root: Path) -> subprocess.CompletedProcess:
        script = temp_root / "skills" / "_testspec-shared" / "scripts" / "validate_skill_contracts.py"
        return subprocess.run(
            [sys.executable, str(script)],
            cwd=temp_root,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def _copy_minimal_repo(self, td: Path) -> Path:
        shutil.copytree(REPO_ROOT / "skills" / "testspec", td / "skills" / "testspec")
        shutil.copytree(REPO_ROOT / "skills" / "testlib", td / "skills" / "testlib")
        shutil.copytree(
            REPO_ROOT / "skills" / "testspec-code-calibrate",
            td / "skills" / "testspec-code-calibrate",
        )
        shutil.copytree(REPO_ROOT / "skills" / "_testspec-shared", td / "skills" / "_testspec-shared")
        shutil.copy(REPO_ROOT / "README.md", td / "README.md")
        return td

    def test_current_repo_contracts_are_valid(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT_PATH)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("OK: skill contracts validated", result.stdout)

    def test_missing_required_script_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._copy_minimal_repo(Path(td))
            (repo / "skills" / "testspec" / "scripts" / "render_views.py").unlink()
            result = self._run_temp_validator(repo)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("缺少必需文件", result.stderr)

    def test_bloated_slim_skill_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._copy_minimal_repo(Path(td))
            skill_md = repo / "skills" / "testspec" / "SKILL.md"
            skill_md.write_text(
                skill_md.read_text(encoding="utf-8") + ("\nextra" * 160),
                encoding="utf-8",
            )
            result = self._run_temp_validator(repo)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("超过瘦身上限", result.stderr)

    def test_missing_readme_explicit_invocation_boundary_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._copy_minimal_repo(Path(td))
            readme = repo / "README.md"
            readme.write_text(
                readme.read_text(encoding="utf-8").replace("requires explicit invocation", "supports invocation"),
                encoding="utf-8",
            )
            result = self._run_temp_validator(repo)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("README 缺少 testspec-code-calibrate 显式调用边界", result.stderr)

    def test_broken_script_reference_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._copy_minimal_repo(Path(td))
            skill_md = repo / "skills" / "testlib" / "SKILL.md"
            skill_md.write_text(
                skill_md.read_text(encoding="utf-8") + "\npython <skill-dir>/scripts/nonexistent.py\n",
                encoding="utf-8",
            )
            result = self._run_temp_validator(repo)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("引用了不存在的脚本", result.stderr)


if __name__ == "__main__":
    unittest.main()
