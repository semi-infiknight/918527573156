"""Format corpus: verify ingestion against realistic exports from the
major accounting software families (QuickBooks, Xero, Zoho Books, Tally,
Sage 50), plus parser unit tests and failure-mode tests."""
import os
import unittest

from fin_agent import beancount_bridge, db, ingest
from fin_agent.ingest import (_detect_day_first, _num,
                                  _parse_date)

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "data", "samples")

# (file, expected lines) — each of these books must balance after ingest
BALANCED_CORPUS = [
    ("quickbooks_journal.csv", 8),   # US dates, $ amounts, quoted CSV
    ("xero_export.csv", 8),          # signed single Amount column, no-space headers
    ("zoho_books.csv", 8),           # Indian ISO exports, empty-string debit cells
    ("tally_export.tsv", 10),        # TSV, DD-MM-YY dates, Indian digit grouping
    ("sage50_export.csv", 8),        # UK dates, £ amounts, nominal A/C refs
]


class FormatCorpusTest(unittest.TestCase):
    def setUp(self):
        self.db_path = "test_corpus.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.conn = db.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        for f in (self.db_path, self.db_path + "-wal", self.db_path + "-shm"):
            if os.path.exists(f):
                os.remove(f)

    def test_balanced_books_from_every_format(self):
        for filename, expected_lines in BALANCED_CORPUS:
            with self.subTest(file=filename):
                result = ingest.ingest_file(
                    self.conn, os.path.join(SAMPLES, filename))
                self.assertGreaterEqual(result.lines, expected_lines)
                self.assertEqual(result.warnings, [], result.warnings)
        # The combined multi-software ledger must balance and pass
        # beancount's validation.
        ok, errors = beancount_bridge.validate(self.conn)
        self.assertTrue(ok, errors)

    def test_each_format_solo_balances(self):
        for filename, _ in BALANCED_CORPUS:
            with self.subTest(file=filename):
                db_path = f"test_solo.db"
                for f in (db_path, db_path + "-wal", db_path + "-shm"):
                    if os.path.exists(f):
                        os.remove(f)
                conn = db.connect(db_path)
                try:
                    result = ingest.ingest_file(conn, os.path.join(SAMPLES, filename))
                    self.assertEqual(result.warnings, [])
                    ok, errors = beancount_bridge.validate(conn)
                    self.assertTrue(ok, f"{filename}: {errors}")
                finally:
                    conn.close()
                    for f in (db_path, db_path + "-wal", db_path + "-shm"):
                        if os.path.exists(f):
                            os.remove(f)

    def test_broken_file_is_partial_not_fatal(self):
        result = ingest.ingest_file(self.conn, os.path.join(SAMPLES, "wave_broken.csv"))
        self.assertGreater(len(result.warnings), 0)
        # the good row still lands; the broken one is reported
        self.assertGreaterEqual(result.lines, 1)
        ok, _errors = beancount_bridge.validate(self.conn)
        self.assertFalse(ok, "single-sided entry must fail validation")

    def test_audit_trail_recorded(self):
        ingest.ingest_file(self.conn, os.path.join(SAMPLES, "zoho_books.csv"))
        rows = self.conn.execute(
            "SELECT source, status FROM ingest_runs ORDER BY id").fetchall()
        self.assertGreaterEqual(len(rows), 1)
        self.assertEqual(rows[-1]["status"], "ok")
        self.assertEqual(rows[-1]["source"], "zoho_books.csv")

    def test_failed_ingest_is_atomic(self):
        before = self.conn.execute(
            "SELECT COUNT(*) FROM journal_lines").fetchone()[0]
        # a .csv whose columns cannot be mapped -> ValueError, rollback
        bad = "bad_mapping.csv"
        with open(bad, "w") as f:
            f.write("fruit,quantity,price\napple,3,12.0\n")
        try:
            with self.assertRaises(ValueError):
                ingest.ingest_file(self.conn, bad)
        finally:
            os.remove(bad)
        after = self.conn.execute(
            "SELECT COUNT(*) FROM journal_lines").fetchone()[0]
        self.assertEqual(before, after)
        run = self.conn.execute(
            "SELECT status, error FROM ingest_runs ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(run["status"], "failed")
        self.assertTrue(run["error"])


class ParserTest(unittest.TestCase):
    def test_amounts(self):
        self.assertEqual(_num("₹1,23,456.78"), 123456.78)
        self.assertEqual(_num("$1,500.00"), 1500.0)
        self.assertEqual(_num("(500.00)"), -500.0)
        self.assertEqual(_num("1.234,56"), 1234.56)
        self.assertEqual(_num("-42"), -42.0)
        self.assertEqual(_num("—"), 0.0)
        self.assertEqual(_num(None), 0.0)
        self.assertEqual(_num(1.5), 1.5)
        self.assertEqual(_num("£2,500.00"), 2500.0)

    def test_dates(self):
        iso, _ = _parse_date("2026-04-01")
        self.assertEqual(iso, "2026-04-01")
        us, _ = _parse_date("4/5/2026")
        self.assertEqual(us, "2026-04-05")
        uk, _ = _parse_date("15/04/2026")
        self.assertEqual(uk, "2026-04-15")
        abbr, _ = _parse_date("15-Apr-2026")
        self.assertEqual(abbr, "2026-04-15")
        short, _ = _parse_date("01-04-26", day_first=True)
        self.assertEqual(short, "2026-04-01")
        us_short, _ = _parse_date("01-04-26", day_first=False)
        self.assertEqual(us_short, "2026-01-04")
        self.assertTrue(_detect_day_first(["05/04/2026", "15/04/2026"]))
        self.assertFalse(_detect_day_first(["04/05/2026", "04/15/2026"]))
        compact, _ = _parse_date("20260401")
        self.assertEqual(compact, "2026-04-01")
        serial, _ = _parse_date(46113)  # 2026-04-01 as Excel serial
        self.assertEqual(serial, "2026-04-01")
        err_date, err = _parse_date("not-a-date")
        self.assertIsNone(err_date)
        self.assertIn("unparseable", err)


class AgentGuardTest(unittest.TestCase):
    def test_bound_result_appends_limit(self):
        from fin_agent import agent
        bounded = agent._bound_result("SELECT * FROM journal_lines")
        self.assertIn("LIMIT", bounded)
        already = agent._bound_result("SELECT * FROM journal_lines LIMIT 5")
        self.assertEqual(already, "SELECT * FROM journal_lines LIMIT 5")

    def test_balance_of_rule_escapes_quotes(self):
        from fin_agent import agent
        sql = agent._rule_sql(None, "balance of O'Brien Ltd")
        self.assertIn("o''brien", sql.lower())
        self.assertNotIn("o'brien", sql.replace("o''brien", ""))


if __name__ == "__main__":
    unittest.main()
