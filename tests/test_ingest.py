import os
import unittest

from fin_agent import db, ingest

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "data", "samples",
                      "general_journal.csv")


class IngestTest(unittest.TestCase):
    def setUp(self):
        self.db_path = "test_ing.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.conn = db.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_dedupe_idempotent(self):
        r1 = ingest.ingest_file(self.conn, SAMPLE)
        self.assertGreater(r1.lines, 0)
        before = self.conn.execute("SELECT COUNT(*) FROM journal_lines").fetchone()[0]
        r2 = ingest.ingest_file(self.conn, SAMPLE)
        after = self.conn.execute("SELECT COUNT(*) FROM journal_lines").fetchone()[0]
        self.assertEqual(before, after)
        self.assertEqual(r2.lines, 0)
        self.assertEqual(r2.duplicates, r1.lines)

    def test_result_report(self):
        r = ingest.ingest_file(self.conn, SAMPLE)
        d = r.to_dict()
        for key in ("files", "entries", "lines", "duplicates", "warnings"):
            self.assertIn(key, d)
        self.assertGreaterEqual(d["lines"], d["entries"])

    def test_unsupported_type(self):
        with self.assertRaises(ValueError):
            ingest.ingest_file(self.conn, "x.txt")


if __name__ == "__main__":
    unittest.main()
