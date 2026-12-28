import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from vdc import workflow
from vdc.cli import main

from .test_scope import ServiceCase


class ScopePageTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.build()

    def page(self, *options, code=0):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["reconcile", str(self.task), "--page", *options]), code)
        result = json.loads(out.getvalue())
        path = Path(result["page"])
        self.assertEqual(path.parent, self.task / "previews")
        html = path.read_text()
        self.assertIn("default-src 'none'", html)
        self.assertEqual(html.count('class="vdc-sky"'), 1)
        self.assertEqual(html.count('class="vdc-brand"'), 1)
        self.assertNotIn("__VDC_", html)
        self.assertNotIn('<link rel="stylesheet"', html)
        for word in (
            "<script",
            "<iframe",
            "http://",
            "https://",
            "WO-000001",
            "199.0000",
            "ZZZ9000",
            "测试路",
            "回访电话",
            "synthetic-test",
            "DEMO-ONLY",
        ):
            self.assertNotIn(word, html)
        return path, html

    def test_snapshot_is_repeatable_and_has_no_customer_values(self):
        path, page = self.page()
        self.assertEqual(self.page()[0], path)
        for label in (
            "申请",
            "批准",
            "实际输出",
            "车机重启",
            "有效期",
            "同一车辆",
            "等待复核",
            "业务复核人",
            "合规复核人",
            "未执行",
            self.digest,
        ):
            self.assertIn(label, page)
        self.approve()
        other, reviewed = self.page()
        self.assertNotEqual(path, other)
        self.assertIn("双人已复核", reviewed)
        self.assertEqual(workflow.verify(self.task)["state"], "REVIEWED")

    def test_difference_can_be_read_without_touching_live_approval(self):
        raw = self.scope.read_bytes()
        self.narrow(requested=False)
        alternative = self.root / "proposed.json"
        alternative.write_bytes(self.scope.read_bytes())
        self.scope.write_bytes(raw)
        _, page = self.page("--scope", str(alternative), code=3)
        self.assertIn("试算", page)
        self.assertIn("orders.note", page)
        self.assertIn("工单表的故障描述超出试算范围", page)
        self.assertIn("计划片段替换，批准要求删除整列", page)
        self.assertIn("符合原计划的动作记录", page)
        self.assertIn("重新生成副本并复核", page)
        self.assertIn("实际输出超出范围", page)
        self.assertEqual(workflow.verify(self.task)["reviews"], {})

    def test_review_page_will_not_follow_symlinks_or_replace_edited_files(self):
        path, _ = self.page()
        path.write_text("manually edited")
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            self.assertEqual(main(["reconcile", str(self.task), "--page"]), 2)
        self.assertFalse(out.getvalue())
        self.assertEqual(path.read_text(), "manually edited")
        path.unlink()
        path.symlink_to(self.scope)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["reconcile", str(self.task), "--page"]), 2)
        self.assertTrue(path.is_symlink())
