#!/usr/bin/env python3
"""Synchronize or drift-check plugin manifests and README tables from skill_registry.py.

Usage:
    python scripts/sync_specs.py --write
    python scripts/sync_specs.py --check
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import skill_registry as reg  # noqa: E402

BEGIN_MARKER = "<!-- BEGIN:TESTKIT_CAPABILITIES -->"
END_MARKER = "<!-- END:TESTKIT_CAPABILITIES -->"
BLOCK_RE = re.compile(
    re.escape(BEGIN_MARKER) + r"\n.*?\n" + re.escape(END_MARKER),
    re.DOTALL,
)


def _discover_public_skills() -> list[str]:
    skills_dir = ROOT / "skills"
    return sorted(
        p.name
        for p in skills_dir.iterdir()
        if p.is_dir() and not p.name.startswith("_") and (p / "SKILL.md").is_file()
    )


def _json_text(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _replace_marker_block(text: str, rendered: str, rel_path: str) -> str:
    if BEGIN_MARKER not in text or END_MARKER not in text:
        raise ValueError(f"{rel_path}: missing {BEGIN_MARKER} / {END_MARKER} markers")
    replacement = f"{BEGIN_MARKER}\n{rendered}\n{END_MARKER}"
    updated, count = BLOCK_RE.subn(replacement, text, count=1)
    if count != 1:
        raise ValueError(f"{rel_path}: malformed capabilities marker block")
    return updated


def compute_expected_files() -> dict[Path, str]:
    expected: dict[Path, str] = {
        ROOT / ".claude-plugin" / "plugin.json": _json_text(reg.build_claude_plugin_manifest()),
        ROOT / ".claude-plugin" / "marketplace.json": _json_text(reg.build_claude_marketplace_manifest()),
        ROOT / ".codex-plugin" / "plugin.json": _json_text(reg.build_codex_plugin_manifest()),
    }
    readme_en = ROOT / "README.md"
    readme_zh = ROOT / "README.zh-CN.md"
    expected[readme_en] = _replace_marker_block(
        readme_en.read_text(encoding="utf-8"), reg.render_capabilities_en(), "README.md"
    )
    expected[readme_zh] = _replace_marker_block(
        readme_zh.read_text(encoding="utf-8"), reg.render_capabilities_zh(), "README.zh-CN.md"
    )
    return expected


def check_registry_matches_disk() -> list[str]:
    errors: list[str] = []
    on_disk = set(_discover_public_skills())
    declared = set(reg.PUBLIC_SKILLS)
    if len(reg.PUBLIC_SKILLS) != len(declared):
        errors.append("scripts/skill_registry.py: PUBLIC_SKILLS contains duplicates")
    extra_disk = sorted(on_disk - declared)
    extra_reg = sorted(declared - on_disk)
    if extra_disk:
        errors.append(f"skills/ has undeclared public skills: {', '.join(extra_disk)}")
    if extra_reg:
        errors.append(f"skill_registry.py declares missing skills: {', '.join(extra_reg)}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Write generated files from skill_registry.py")
    mode.add_argument("--check", action="store_true", help="Fail if generated files drift from skill_registry.py")
    args = parser.parse_args(argv)

    reg_errors = check_registry_matches_disk()
    if reg_errors:
        for err in reg_errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 1

    try:
        expected = compute_expected_files()
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    drifted: list[str] = []
    for path, content in expected.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current != content:
            rel = str(path.relative_to(ROOT))
            if args.write:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
                print(f"UPDATED: {rel}")
            else:
                drifted.append(rel)

    if args.check:
        if drifted:
            for rel in drifted:
                print(f"DRIFT: {rel} (run: python scripts/sync_specs.py --write)", file=sys.stderr)
            return 1
        print(f"PASS: specs synchronized ({len(reg.PUBLIC_SKILLS)} public skills, {len(expected)} generated files)")
    else:
        print(f"OK: synced {len(expected)} files for {len(reg.PUBLIC_SKILLS)} public skills")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
