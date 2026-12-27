import os
import sqlite3
import unittest

from fin_agent import agent, db, export, ingest, reports

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "data", "samples",
                      "general_journal.csv")


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.db_path = "test_ledger.db"
        for f in (self.db_path,):
            if os.path.exists(f):
                os.remove(f)
        self.conn = db.connect(self.db_path)
        ingest.ingest_file(self.conn, SAMPLE)

    def tearDown(self):
        self.conn.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_ingest_balance(self):
        total_debit = self.conn.execute("SELECT SUM(debit) FROM journal_lines").fetchone()[0]
        total_credit = self.conn.execute("SELECT SUM(credit) FROM journal_lines").fetchone()[0]
        self.assertEqual(total_debit, total_credit)
        n = self.conn.execute("SELECT COUNT(*) FROM journal_lines").fetchone()[0]
        self.assertGreater(n, 0)

    def test_trial_balance(self):
        tb = reports.trial_balance(self.conn)
        self.assertAlmostEqual(tb["debit"].sum(), tb["credit"].sum())

    def test_pl(self):
        _, summary = reports.profit_and_loss(self.conn, "2026-04-01", "2026-04-30")
        rows = {r["Metric"]: r["Value"] for _, r in summary.iterrows()}
        self.assertAlmostEqual(rows["Total Revenue"], 120000.0)
        self.assertAlmostEqual(rows["Total Expenses"], 137000.0)
        self.assertAlmostEqual(rows["Net Profit"], -17000.0)

    def test_balance_sheet_balances(self):
        _, summary = reports.balance_sheet(self.conn, "2026-06-30")
        rows = {r["Item"]: r["Value"] for _, r in summary.iterrows()}
        self.assertAlmostEqual(rows["Assets"], rows["Liabilities + Equity"])

    def test_fallback_question(self):
        sql, df = agent.ask(self.conn, "show me the trial balance")
        self.assertFalse(df.empty)
        sql2, df2 = agent.ask(self.conn, "top 3 expense accounts")
        self.assertEqual(len(df2), 3)

    def test_readonly_guard(self):
        with self.assertRaises(ValueError):
            agent._validate_readonly("DELETE FROM journal_lines")

    def test_export_pack(self):
        paths = export.export_powerbi_pack(self.conn, "test_exports")
        for p in paths.values():
            self.assertTrue(os.path.exists(p))
            os.remove(p)

    def test_ledger(self):
        df = reports.account_ledger(self.conn, "1000")
        self.assertFalse(df.empty)


if __name__ == "__main__":
    unittest.main()
