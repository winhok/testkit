import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import render_views  # noqa: E402


class TestRenderViews(unittest.TestCase):
    def _sample_cases(self):
        return {
            "schema_version": 2,
            "testcases": [
                {
                    "id": "SYN-001",
                    "feature": "登录",
                    "title": "登录_凭据_有效账号登录成功",
                    "priority": "P0",
                    "type": "冒烟",
                    "preconditions": "1、已注册有效测试账号",
                    "steps": "1、输入正确账号密码并提交",
                    "expected_result": "1、进入首页且会话建立",
                    "tp_refs": ["TP_LOGIN_CRED_001"],
                },
                {
                    "id": "SYN-002",
                    "feature": "优惠券",
                    "title": "优惠券_门槛_满100临界值校验",
                    "priority": "P1",
                    "type": "边界",
                    "preconditions": "1、账户持有一张满100减20有效券",
                    "steps": "1、下单金额99.99与100.00分别尝试使用",
                    "expected_result": "1、99.99拒绝；100.00应付80.00；[待确认观察] 报错文案以实际为准",
                    "tp_refs": ["TP_COUPON_MIN_101"],
                },
                {
                    "id": "SYN-003",
                    "feature": "优惠券",
                    "title": "优惠券_状态_无映射参考用例",
                    "priority": "P2",
                    "type": "异常",
                    "preconditions": "1、已过期优惠券",
                    "steps": "1、选择过期券提交",
                    "expected_result": "1、拒绝使用",
                    "tp_refs": [],
                },
            ],
        }

    def test_deterministic_views_and_p0_support(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "testcases.json"
            src.write_text(json.dumps(self._sample_cases(), ensure_ascii=False), encoding="utf-8")
            out1 = root / "views1"
            out2 = root / "views2"
            render_views.render_views(str(src), str(out1))
            render_views.render_views(str(src), str(out2))

            tp1 = (out1 / "testpoints-view.md").read_text(encoding="utf-8")
            tp2 = (out2 / "testpoints-view.md").read_text(encoding="utf-8")
            cov1 = (out1 / "coverage-summary.md").read_text(encoding="utf-8")
            cov2 = (out2 / "coverage-summary.md").read_text(encoding="utf-8")

            self.assertEqual(tp1, tp2)
            self.assertEqual(cov1, cov2)
            self.assertIn("`TP_LOGIN_CRED_001`", tp1)
            self.assertIn("`UNMAPPED`", tp1)
            self.assertIn("`P0` | 1", cov1)
            self.assertIn("`P1` | 1", cov1)
            self.assertIn("`P2` | 1", cov1)
            self.assertIn("含待确认观察标记用例：**1**", cov1)
            self.assertIn("未映射 `tp_refs` 用例：**1**", cov1)

    def test_refuses_to_overwrite_source_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "testpoints-view.md"
            src.write_text(json.dumps(self._sample_cases(), ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                render_views.render_views(str(src), str(root))


if __name__ == "__main__":
    unittest.main()
