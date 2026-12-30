#!/usr/bin/env python3
"""Render read-only Markdown views from canonical artifacts/testcases.json.

Single-source principle: testcases.json is the canonical truth; generated views
must never be hand-edited as a competing source of truth.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path
from typing import Any

try:
    from utils import configure_logging, load_and_validate_testcases, protect_source
except ImportError:
    from .utils import configure_logging, load_and_validate_testcases, protect_source

PRIORITY_ORDER = ["P0", "P1", "P2", "P3"]
TYPE_ORDER = ["冒烟", "正向", "负向", "边界", "异常", "其他"]
PENDING_MARKERS = ("待确认", "[TBD]", "TODO", "pending")


def _is_pending(tc: dict[str, Any]) -> bool:
    blob = " ".join(
        str(tc.get(k, ""))
        for k in ("title", "preconditions", "steps", "expected_result", "notes")
    )
    return any(m in blob for m in PENDING_MARKERS)


def render_testpoints_view(cases: list[dict[str, Any]]) -> str:
    by_feature: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for tc in cases:
        feat = str(tc.get("feature") or "未分类").strip() or "未分类"
        by_feature[feat].append(tc)

    lines = [
        "# 测试点只读视图（由 `testcases.json` 自动生成）",
        "",
        "> 请勿手工编辑本文件。修改用例后重新运行 `render_views.py`。",
        "",
        f"- 用例总数：**{len(cases)}**",
        f"- 功能模块数：**{len(by_feature)}**",
        "",
    ]

    for feat in sorted(by_feature):
        items = by_feature[feat]
        tp_groups: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for tc in items:
            refs = tc.get("tp_refs") or []
            if isinstance(refs, list) and refs:
                for ref in refs:
                    tp_groups[str(ref)].append(tc)
            else:
                tp_groups["UNMAPPED"].append(tc)
        lines.append(f"## {feat}（{len(items)} 条用例）")
        lines.append("")
        lines.append("| 测试点引用 (`tp_refs`) | 用例数 | 优先级分布 | 类型分布 | 待确认 |")
        lines.append("| :--- | ---: | :--- | :--- | ---: |")
        for ref in sorted(tp_groups):
            grp = tp_groups[ref]
            pc = collections.Counter(str(x.get("priority") or "未分级") for x in grp)
            tc_cnt = collections.Counter(str(x.get("type") or "其他") for x in grp)
            p_str = " / ".join(f"{k}:{pc[k]}" for k in sorted(pc))
            t_str = " / ".join(f"{k}:{tc_cnt[k]}" for k in sorted(tc_cnt))
            pend = sum(1 for x in grp if _is_pending(x))
            lines.append(f"| `{ref}` | {len(grp)} | {p_str} | {t_str} | {pend} |")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_coverage_summary(cases: list[dict[str, Any]]) -> str:
    pc = collections.Counter(str(tc.get("priority") or "未分级") for tc in cases)
    tc_cnt = collections.Counter(str(tc.get("type") or "其他") for tc in cases)
    all_tps: set[str] = set()
    unmapped = 0
    pending_count = 0
    for tc in cases:
        refs = tc.get("tp_refs")
        if isinstance(refs, list) and refs:
            all_tps.update(str(r) for r in refs)
        else:
            unmapped += 1
        if _is_pending(tc):
            pending_count += 1

    lines = [
        "# 覆盖与风险摘要（由 `testcases.json` 自动生成）",
        "",
        "> 只读派生视图；以 `artifacts/testcases.json` 为唯一真源。",
        "",
        "## 总体统计",
        "",
        f"- 用例总数：**{len(cases)}**",
        f"- 关联测试点（unique `tp_refs`）：**{len(all_tps)}**",
        f"- 未映射 `tp_refs` 用例：**{unmapped}**",
        f"- 含待确认观察标记用例：**{pending_count}**",
        "",
        "## 优先级分布（P0–P3）",
        "",
        "| 优先级 | 数量 | 占比 |",
        "| :--- | ---: | ---: |",
    ]
    total = len(cases) or 1
    seen_p: list[str] = []
    for p in PRIORITY_ORDER + sorted(k for k in pc if k not in PRIORITY_ORDER):
        if p in pc and p not in seen_p:
            seen_p.append(p)
            lines.append(f"| `{p}` | {pc[p]} | {100.0 * pc[p] / total:.1f}% |")

    lines += [
        "",
        "## 用例类型分布",
        "",
        "| 类型 | 数量 | 占比 |",
        "| :--- | ---: | ---: |",
    ]
    seen_t: list[str] = []
    for t in TYPE_ORDER + sorted(k for k in tc_cnt if k not in TYPE_ORDER):
        if t in tc_cnt and t not in seen_t:
            seen_t.append(t)
            lines.append(f"| {t} | {tc_cnt[t]} | {100.0 * tc_cnt[t] / total:.1f}% |")

    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_views(input_path: str, out_dir: str) -> dict[str, str]:
    target_dir = Path(out_dir)
    tp_out = target_dir / "testpoints-view.md"
    cov_out = target_dir / "coverage-summary.md"
    protect_source(input_path, str(tp_out))
    protect_source(input_path, str(cov_out))

    cases = load_and_validate_testcases(input_path)
    target_dir.mkdir(parents=True, exist_ok=True)
    tp_md = render_testpoints_view(cases)
    cov_md = render_coverage_summary(cases)
    tp_out.write_text(tp_md, encoding="utf-8")
    cov_out.write_text(cov_md, encoding="utf-8")
    return {"testpoints_view": str(tp_out), "coverage_summary": str(cov_out)}


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", "-i", required=True, help="Path to canonical testcases.json")
    parser.add_argument("--out-dir", "-o", required=True, help="Output directory for read-only Markdown views")
    args = parser.parse_args(argv)
    try:
        result = render_views(args.input, args.out_dir)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
