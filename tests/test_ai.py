"""AI 整理模块的自动验证：离线替身、台账校验与失败处理。"""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from borrow import ai, db, seed


class ExtractionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "test.db")
        self.addCleanup(self.conn.close)
        seed.seed(self.conn, deliver=False)

    def test_offline_prefers_corrected_asset(self):
        text = (
            "周乐恒：定时采样用的 ESP32 想借 DK-07，下周一还。"
            "打错了，DK-01，贴纸尾号是 01。"
        )
        result = ai.extract(text, self.conn, base_date=date(2026, 12, 14), use_llm=False)
        self.assertTrue(result.ok)
        self.assertEqual(result.asset_id, "DK-01")
        self.assertEqual(result.borrower, "周乐恒")
        self.assertEqual(result.due_date, "2026-12-21")
        self.assertTrue(any("多个编号" in note for note in result.notes))

    def test_offline_model_name_gives_candidates_not_success(self):
        """漏洞一：ESP32 有八块，只报型号不能直接借出。"""
        text = "林嘉禾：想借一台 ESP32 做串口调试，可以吗？"
        result = ai.extract(text, self.conn, base_date=date(2026, 12, 18), use_llm=False)
        self.assertFalse(result.ok)
        self.assertIsNone(result.asset_id)
        self.assertEqual(len(result.candidates), 8)
        self.assertIn("DK-01", result.candidates)
        self.assertIn("8 台", result.error)

    def test_offline_unparsable_text_fails(self):
        result = ai.extract("随便看看", self.conn, base_date=date(2026, 12, 18), use_llm=False)
        self.assertFalse(result.ok)
        self.assertIsNone(result.asset_id)

    def test_offline_return_sentence_is_not_a_borrow(self):
        result = ai.extract(
            "韦可欣：DK-08 放在值班台上了，请老师看一下。",
            self.conn,
            base_date=date(2026, 12, 18),
            use_llm=False,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.action, "return")
        self.assertIn("归还", result.error)

    def test_offline_due_date_can_be_empty(self):
        result = ai.extract("我是林嘉禾，想借 DK-01。", self.conn,
                            base_date=date(2026, 12, 18), use_llm=False)
        self.assertTrue(result.ok)
        self.assertEqual(result.asset_id, "DK-01")
        self.assertEqual(result.borrower, "林嘉禾")
        self.assertIsNone(result.due_date)

    def test_llm_result_is_grounded(self):
        with mock.patch(
            "borrow.ai._call_llm",
            return_value={
                "asset_id": "DK-01",
                "borrower": "周乐恒",
                "purpose": "定时采样",
                "due_date": "2026-12-21",
            },
        ):
            result = ai.extract("任意原话", self.conn,
                                base_date=date(2026, 12, 14), use_llm=True)
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "llm")
        self.assertEqual(result.asset_id, "DK-01")

    def test_llm_hallucinated_asset_is_rejected(self):
        with mock.patch(
            "borrow.ai._call_llm",
            return_value={
                "asset_id": "DK-99",
                "borrower": "周乐恒",
                "purpose": "",
                "due_date": None,
            },
        ):
            result = ai.extract("任意原话", self.conn,
                                base_date=date(2026, 12, 14), use_llm=True)
        self.assertFalse(result.ok)
        self.assertIsNone(result.asset_id)
        self.assertIn("不在设备台账", result.error)

    def test_llm_failure_is_not_success(self):
        with mock.patch("borrow.ai._call_llm", side_effect=RuntimeError("网络或接口异常")):
            result = ai.extract("任意原话", self.conn,
                                base_date=date(2026, 12, 14), use_llm=True)
        self.assertFalse(result.ok)
        self.assertEqual(result.provider, "llm")
        self.assertIn("没有产生任何借出记录", result.error)

    def test_llm_missing_borrower_fails(self):
        with mock.patch(
            "borrow.ai._call_llm",
            return_value={"asset_id": "DK-01", "borrower": None,
                          "purpose": "", "due_date": None},
        ):
            result = ai.extract("任意原话", self.conn,
                                base_date=date(2026, 12, 14), use_llm=True)
        self.assertFalse(result.ok)
        self.assertIn("借用人", result.error)

    def test_llm_non_json_fails(self):
        with mock.patch("borrow.ai._call_llm", return_value="不是 JSON"):
            result = ai.extract("任意原话", self.conn,
                                base_date=date(2026, 12, 14), use_llm=True)
        self.assertFalse(result.ok)
        self.assertIn("JSON", result.error)

    def test_empty_text_fails(self):
        result = ai.extract("   ", self.conn, use_llm=False)
        self.assertFalse(result.ok)
        self.assertIn("请先", result.error)


if __name__ == "__main__":
    unittest.main()
