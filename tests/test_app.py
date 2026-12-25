"""界面层的自动验证：概览数字、AI 预填、借出与错台归还。"""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


class AppFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.db_file = Path(self.tmp.name) / "ui.db"
        self.env = mock.patch.dict(os.environ, {"BORROW_DB": str(self.db_file)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def start(self) -> AppTest:
        at = AppTest.from_file(str(APP_PATH), default_timeout=30)
        at.run()
        self.assertFalse(at.exception)
        return at

    def query(self, sql: str, params=()):
        con = sqlite3.connect(self.db_file)
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def test_overview_metrics(self):
        at = self.start()
        metrics = {m.label: m.value for m in at.metric}
        self.assertEqual(metrics["在册设备"], "36")
        self.assertEqual(metrics["当前在外"], "8")
        self.assertEqual(metrics["其中逾期"], "1")
        self.assertEqual(metrics["登记总数"], "73")

    def test_ai_prefill_with_self_correction(self):
        at = self.start()
        at.radio[0].set_value("智能借出")
        at.run()
        at.text_area[0].set_value(
            "周乐恒：定时采样用的 ESP32 想借 DK-07，下周一还。"
            "打错了，DK-01，贴纸尾号是 01。"
        )
        next(b for b in at.button if b.label == "用离线替身整理").click()
        at.run()
        self.assertFalse(at.exception)

        result = at.session_state["ai_result"]
        self.assertTrue(result.ok)
        self.assertEqual(result.asset_id, "DK-01")
        self.assertEqual(at.selectbox[0].value, "DK-01")
        values = {t.label: t.value for t in at.text_input}
        self.assertEqual(values["借用人（虚构化名）"], "周乐恒")
        self.assertTrue(any("多个编号" in note for note in result.notes))

    def test_wrong_asset_return_is_rejected_in_ui(self):
        at = self.start()
        at.radio[0].set_value("办理归还")
        at.run()
        loan_id = self.query(
            "SELECT id FROM loans WHERE asset_id = 'MT-01' AND return_time IS NULL"
        )[0][0]
        at.selectbox[0].set_value(loan_id)
        at.selectbox[1].set_value("MT-03")
        next(b for b in at.button if b.label == "确认点收").click()
        at.run()
        self.assertFalse(at.exception)
        errors = " ".join(e.value for e in at.error)
        self.assertIn("不一致", errors)
        self.assertIn("未写入归还", errors)
        still_open = self.query(
            "SELECT return_time FROM loans WHERE id = ?", (loan_id,)
        )[0][0]
        self.assertIsNone(still_open)

    def test_correct_return_is_written_in_ui(self):
        at = self.start()
        at.radio[0].set_value("办理归还")
        at.run()
        loan_id = self.query(
            "SELECT id FROM loans WHERE asset_id = 'MT-01' AND return_time IS NULL"
        )[0][0]
        at.selectbox[0].set_value(loan_id)
        at.selectbox[1].set_value("MT-01")
        next(b for b in at.button if b.label == "确认点收").click()
        at.run()
        self.assertFalse(at.exception)
        returned = self.query(
            "SELECT return_time FROM loans WHERE id = ?", (loan_id,)
        )[0][0]
        self.assertIsNotNone(returned)

    def test_lend_from_ui_writes_only_on_submit(self):
        at = self.start()
        at.radio[0].set_value("智能借出")
        at.run()
        before = self.query(
            "SELECT COUNT(*) FROM loans WHERE asset_id = 'WK-02' AND return_time IS NULL"
        )[0][0]
        self.assertEqual(before, 0)

        at.selectbox[0].set_value("WK-02")
        at.text_input[0].set_value("测试同学")
        next(b for b in at.button if b.label == "提交借出").click()
        at.run()
        self.assertFalse(at.exception)
        rows = self.query(
            "SELECT borrower, source FROM loans "
            "WHERE asset_id = 'WK-02' AND return_time IS NULL"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "测试同学")


if __name__ == "__main__":
    unittest.main()
