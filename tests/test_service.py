"""业务规则的自动验证：导入、借出、点收、查询与两处漏洞。"""
import tempfile
import unittest
from datetime import date
from pathlib import Path

from borrow import db, seed, service


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "test.db")
        self.addCleanup(self.conn.close)
        self.report = seed.seed(self.conn, deliver=False)

    def loan_id_of(self, register_ref: str) -> int:
        row = self.conn.execute(
            "SELECT id FROM loans WHERE register_ref = ?", (register_ref,)
        ).fetchone()
        self.assertIsNotNone(row)
        return int(row["id"])

    def test_seed_counts(self):
        self.assertFalse(self.report["skipped"])
        self.assertEqual(self.report["devices"], 36)
        self.assertEqual(self.report["loans"], 72)
        self.assertEqual(self.report["open"], 7)

    def test_seed_open_assets_match_register(self):
        assets = {r["asset_id"] for r in service.list_out(self.conn)}
        self.assertEqual(
            assets,
            {"RB-03", "US-04", "DK-01", "MT-01", "UG-02", "TH-04", "DK-06"},
        )

    def test_seed_is_idempotent(self):
        again = seed.seed(self.conn, deliver=False)
        self.assertTrue(again["skipped"])
        self.assertEqual(again["loans"], 72)

    def test_due_date_may_be_empty(self):
        us04 = service.active_loan(self.conn, "US-04")
        self.assertIsNotNone(us04)
        self.assertIsNone(us04["due_date"])

    def test_overdue_is_not_returned(self):
        rows = {r["asset_id"]: r for r in service.list_out(self.conn, today=date(2026, 12, 18))}
        self.assertTrue(rows["MT-01"]["overdue"])  # 12-17 到期，仍未点收
        self.assertFalse(rows["RB-03"]["overdue"])  # 12-18 当天到期
        self.assertIsNone(rows["MT-01"]["return_time"])

    def test_cannot_lend_device_that_is_still_out(self):
        with self.assertRaises(service.DeviceNotAvailable) as ctx:
            service.lend(
                self.conn,
                asset_id="RB-03",
                borrower="测试同学",
                teacher="陈佑楷",
                at="2026-12-18 17:10",
            )
        self.assertIn("未点收", str(ctx.exception))

    def test_return_with_wrong_asset_is_rejected(self):
        """漏洞二：同学说还的是 MT-01，实际门口那台是 MT-03。"""
        loan_id = self.loan_id_of("06-03")
        with self.assertRaises(service.ReturnMismatch) as ctx:
            service.return_loan(
                self.conn,
                loan_id=loan_id,
                asset_id="MT-03",
                teacher="陈佑楷",
                at="2026-12-18 17:05",
            )
        self.assertIn("不一致", str(ctx.exception))
        loan = service.get_loan(self.conn, loan_id)
        self.assertIsNone(loan["return_time"])
        self.assertIsNotNone(service.active_loan(self.conn, "MT-01"))

    def test_correct_return_then_lend_again(self):
        loan_id = self.loan_id_of("06-03")
        returned = service.return_loan(
            self.conn,
            loan_id=loan_id,
            asset_id="MT-01",
            teacher="陈佑楷",
            at="2026-12-18 17:30",
        )
        self.assertEqual(returned["return_time"], "2026-12-18 17:30")
        self.assertIsNone(service.active_loan(self.conn, "MT-01"))
        again = service.lend(
            self.conn,
            asset_id="MT-01",
            borrower="测试同学",
            teacher="陈佑楷",
            at="2026-12-18 18:00",
        )
        self.assertEqual(again["borrower"], "测试同学")
        self.assertEqual(len(service.history(self.conn, "MT-01")), 4)

    def test_return_before_lend_is_rejected(self):
        loan_id = self.loan_id_of("06-03")
        with self.assertRaises(service.ValidationError):
            service.return_loan(
                self.conn,
                loan_id=loan_id,
                asset_id="MT-01",
                teacher="陈佑楷",
                at="2026-12-14 15:00",
            )

    def test_double_return_is_rejected(self):
        loan_id = self.loan_id_of("06-12")
        with self.assertRaises(service.ValidationError) as ctx:
            service.return_loan(
                self.conn,
                loan_id=loan_id,
                asset_id="LS-04",
                teacher="周未",
                at="2026-12-18 17:10",
            )
        self.assertIn("重复归还", str(ctx.exception))

    def test_delivery_lend_rb04(self):
        self.assertIsNone(service.active_loan(self.conn, "RB-04"))
        loan = service.lend(
            self.conn,
            asset_id="RB-04",
            borrower="林嘉禾",
            teacher="陈佑楷",
            at="2026-12-18 17:20",
            source="delivery",
        )
        self.assertEqual(loan["asset_id"], "RB-04")
        self.assertEqual(len(service.list_out(self.conn)), 8)
        with self.assertRaises(service.DeviceNotAvailable):
            service.lend(
                self.conn,
                asset_id="RB-04",
                borrower="另一位同学",
                teacher="陈佑楷",
                at="2026-12-18 17:30",
            )

    def test_lend_without_borrower_is_rejected(self):
        with self.assertRaises(service.ValidationError):
            service.lend(
                self.conn,
                asset_id="RB-04",
                borrower="  ",
                teacher="陈佑楷",
                at="2026-12-18 17:20",
            )

    def test_unknown_asset_is_rejected(self):
        with self.assertRaises(service.DeviceNotFound):
            service.lend(
                self.conn,
                asset_id="DK-99",
                borrower="测试同学",
                teacher="陈佑楷",
                at="2026-12-18 17:20",
            )

    def test_due_before_lend_is_rejected(self):
        with self.assertRaises(service.ValidationError):
            service.lend(
                self.conn,
                asset_id="RB-04",
                borrower="测试同学",
                teacher="陈佑楷",
                due_date="2026-12-17",
                at="2026-12-18 17:20",
            )

    def test_history_keeps_old_records(self):
        rows = service.history(self.conn, "DK-01")
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["lend_time"] for r in rows],
                         sorted(r["lend_time"] for r in rows))
        self.assertEqual(rows[-1]["return_time"], None)
        self.assertEqual(rows[0]["register_ref"], "01-01")

    def test_search_by_asset(self):
        rows = service.search(self.conn, "MT-01")
        self.assertGreaterEqual(len(rows), 3)
        self.assertTrue(all(r["asset_id"] == "MT-01" for r in rows))

    def test_summary(self):
        stats = service.summary(self.conn, today=date(2026, 12, 18))
        self.assertEqual(stats["devices"], 36)
        self.assertEqual(stats["loans"], 72)
        self.assertEqual(stats["out"], 7)
        self.assertEqual(stats["overdue"], 1)


if __name__ == "__main__":
    unittest.main()
