import os
import unittest

from fin_agent import agent, db, ingest, reports, semantic

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "data", "samples",
                      "general_journal.csv")


class SemanticMemoryTest(unittest.TestCase):
    def setUp(self):
        self.db_path = "test_sem.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.conn = db.connect(self.db_path)
        ingest.ingest_file(self.conn, SAMPLE)

    def tearDown(self):
        self.conn.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_semantic_terms_load(self):
        defs = semantic.load_definitions()
        self.assertGreaterEqual(len(defs), 5)

    def test_semantic_match_net_profit(self):
        sql, df = agent.ask(self.conn, "what is our net profit?")
        self.assertIn("net_profit", sql)
        self.assertEqual(df["net_profit"].iloc[0], -5000.0)

    def test_semantic_match_cash_position(self):
        sql, df = agent.ask(self.conn, "show me the cash position")
        self.assertFalse(df.empty)

    def test_few_shot_retrieval(self):
        self.conn.execute(
            "INSERT INTO question_sql_pairs (question, sql_text) VALUES (?,?)",
            ("which month had the highest travel spend",
             "SELECT month FROM m"))
        block = agent._few_shots(self.conn, "highest travel spend by month")
        self.assertIn("Previously answered", block)
        self.assertIn("travel", block)

    def test_custom_report_save_and_run(self):
        sql = agent.save_custom_report(self.conn, "receivables_now",
                                       "what are receivables?")
        self.assertIn("Receivable", sql)
        question, sql2, df = agent.run_custom_report(self.conn, "receivables_now")
        self.assertEqual(question, "what are receivables?")
        self.assertFalse(df.empty)
        # upsert path
        agent.save_custom_report(self.conn, "receivables_now", "receivables?")
        question, _, _ = agent.run_custom_report(self.conn, "receivables_now")
        self.assertEqual(question, "receivables?")

    def test_custom_report_unknown(self):
        with self.assertRaises(KeyError):
            agent.run_custom_report(self.conn, "nope")

    def test_unbalanced_report(self):
        cur = self.conn.execute(
            "INSERT INTO journal_entries (entry_date, memo) VALUES ('2026-07-01','solo')")
        self.conn.execute(
            "INSERT INTO journal_lines (entry_id, account_code, debit, credit) "
            "VALUES (?,?,?,?)", (cur.lastrowid, "1000", 999.0, 0))
        self.conn.commit()
        df = reports.unbalanced_entries(self.conn)
        self.assertEqual(len(df), 1)
        self.assertAlmostEqual(df["difference"].iloc[0], 999.0)


if __name__ == "__main__":
    unittest.main()
