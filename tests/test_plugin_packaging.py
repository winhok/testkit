import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import skill_registry as reg  # noqa: E402


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class TestPluginPackaging(unittest.TestCase):
    def test_codex_plugin_manifest_is_complete(self):
        manifest_path = REPO_ROOT / ".codex-plugin" / "plugin.json"
        manifest = _load_json(manifest_path)

        self.assertEqual(manifest["name"], "testkit")
        self.assertEqual(manifest["version"], reg.VERSION)
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertEqual(manifest["author"]["name"], "winhok")

        interface = manifest["interface"]
        self.assertEqual(interface["displayName"], "TestKit")
        self.assertEqual(interface["category"], "Developer Tools")
        self.assertEqual(interface["developerName"], "winhok")
        self.assertGreaterEqual(len(interface["defaultPrompt"]), 1)
        self.assertLessEqual(len(interface["defaultPrompt"]), 3)

        for asset_key in ("composerIcon", "logo"):
            asset_path = REPO_ROOT / interface[asset_key]
            self.assertTrue(asset_path.exists(), f"missing asset: {asset_path}")

    def test_codex_marketplace_points_to_repo_plugin(self):
        marketplace_path = REPO_ROOT / ".agents" / "plugins" / "marketplace.json"
        marketplace = _load_json(marketplace_path)

        self.assertEqual(marketplace["name"], "testkit-marketplace")
        self.assertEqual(marketplace["interface"]["displayName"], "TestKit Local Plugins")

        [plugin] = [entry for entry in marketplace["plugins"] if entry["name"] == "testkit"]
        self.assertEqual(plugin["source"], {"source": "local", "path": "./plugins/testkit"})
        self.assertEqual(
            plugin["policy"],
            {
                "installation": "AVAILABLE",
                "authentication": "ON_INSTALL",
            },
        )
        self.assertEqual(plugin["category"], "Developer Tools")

        plugin_root = REPO_ROOT / "plugins" / "testkit"
        self.assertTrue((plugin_root / ".codex-plugin" / "plugin.json").exists())
        self.assertTrue((plugin_root / "skills").exists())
        self.assertTrue((plugin_root / "skills" / "_test-run-shared" / "scripts" / "test_run.py").is_file())

    def test_readme_documents_codex_installation(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

        self.assertIn("### Claude Code", readme)
        self.assertIn("/plugin install testkit@testkit", readme)
        self.assertIn("### Codex", readme)
        self.assertIn("### Other Agent Skills clients", readme)
        guide = (REPO_ROOT / "docs" / "installation.md").read_text(encoding="utf-8")
        self.assertIn(".codex-plugin/plugin.json", guide)
        self.assertIn(".agents/plugins/marketplace.json", guide)
        self.assertIn("codex plugin marketplace add winhok/testkit", readme)
        self.assertIn("codex plugin add testkit@testkit-marketplace", readme)
        self.assertIn("python scripts/test_all.py", readme)

    def test_readme_links_every_public_capability_to_user_documentation(self):
        readme = (REPO_ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
        capability_guides = {
            "API 工具产物": "generate-api-artifacts",
            "跨端运行测试": "app-test",
            "无源码 Web 分析": "web-app-reverse",
            "日志诊断": "log-analysis",
            "SQL 审查": "sql-safety-review",
            "Android 静态分析": "android-static-app-reverse",
            "缺陷复测": "defect-verification",
            "录屏转问题单": "video-to-issue",
            "测试验收": "test-acceptance",
        }

        for capability, skill_name in capability_guides.items():
            guide = REPO_ROOT / "docs" / f"{skill_name}.md"
            self.assertTrue(guide.is_file(), f"missing user guide: {guide}")
            self.assertIn(
                f"[{capability}](docs/{skill_name}.md) | `{skill_name}`",
                readme,
                f"README must link {skill_name} through its capability label",
            )
            self.assertIn(
                f"../skills/{skill_name}/SKILL.md",
                guide.read_text(encoding="utf-8"),
                f"{guide.relative_to(REPO_ROOT)} must link its skill contract",
            )

        testspec_guide = (REPO_ROOT / "docs" / "testspec.md").read_text(encoding="utf-8")
        for sname in ("testspec", "testlib", "testspec-code-calibrate"):
            self.assertIn(f"../skills/{sname}/SKILL.md", testspec_guide)

    def test_sync_specs_check_passes(self):
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "sync_specs.py"), "--check"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_perfspec_full_plugin_dependencies_and_guides(self):
        skill_names = [f"perfspec-{stage}" for stage in
                       ("analysis", "plan", "generate", "run", "evaluate")]
        plugin_root = REPO_ROOT / "plugins" / "testkit"
        guide = (REPO_ROOT / "docs" / "perfspec.md").read_text(encoding="utf-8")
        for name in skill_names:
            self.assertTrue((plugin_root / "skills" / name / "SKILL.md").is_file())
            self.assertIn(f"../skills/{name}/SKILL.md", guide)
        self.assertTrue((plugin_root / "skills" / "_perfspec-shared" /
                         "references" / "execution.md").is_file())
        for filename in ("README.md", "README.zh-CN.md"):
            self.assertIn("docs/perfspec.md", (REPO_ROOT / filename).read_text(encoding="utf-8"))

    def test_installation_guide_uses_current_entrypoints(self):
        guide = (REPO_ROOT / "docs" / "installation.md").read_text(encoding="utf-8")

        self.assertIn("/plugin install testkit@testkit", guide)
        self.assertIn("/reload-plugins", guide)
        self.assertIn("claude plugin update testkit@testkit", guide)
        self.assertIn("gh skill preview winhok/testkit", guide)
        self.assertIn("uv pip install -r requirements.txt", guide)
        self.assertNotIn("Rules → Add Rule → Remote Rule", guide)

    def test_public_skills_declare_repository_license(self):
        skill_files = sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))
        self.assertTrue(skill_files, "no public skills found")

        for skill_file in skill_files:
            frontmatter = skill_file.read_text(encoding="utf-8").split("---", 2)[1]
            self.assertIn(
                "\nlicense: MIT\n",
                f"\n{frontmatter.strip()}\n",
                f"{skill_file.relative_to(REPO_ROOT)} missing MIT license metadata",
            )

    def test_manifest_versions_and_descriptions_are_synchronized(self):
        claude = _load_json(REPO_ROOT / ".claude-plugin" / "marketplace.json")["plugins"][0]
        codex = _load_json(REPO_ROOT / ".codex-plugin" / "plugin.json")

        self.assertEqual(claude["version"], codex["version"], "claude vs codex version mismatch")

        for manifest, label in [(claude, "claude"), (codex, "codex")]:
            self.assertTrue(
                manifest.get("description", "").strip(),
                f"{label} manifest missing description",
            )

    def test_repository_test_runner_executes_packaging_check(self):
        if os.environ.get("TESTKIT_TEST_ALL_CHILD") == "1":
            self.skipTest("avoid recursive test_all invocation")

        runner = REPO_ROOT / "scripts" / "test_all.py"
        self.assertTrue(runner.exists())

        result = subprocess.run(
            [sys.executable, str(runner), "--only", "packaging"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("packaging", result.stdout)


if __name__ == "__main__":
    unittest.main()
